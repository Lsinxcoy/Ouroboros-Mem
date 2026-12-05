"""E1-1/E1-2: channel trust, quarantine and derived write admission.

The gate is opt-in at two levels:

1. ``source_channel`` must be supplied by the writer (``None`` = legacy path).
2. ``write_gate_enabled`` must be true for *derived* memories to be rejected.
   When false, the score is still computed and logged in shadow mode, so the
   threshold can be calibrated before enforcement.
"""
from __future__ import annotations

import json
import math
import re

CHANNEL_TRUST = {
    "tool_output": 0.15,
    "llm_self_report": 0.35,
    "system_summary": 0.50,
    "lesson_ledger": 0.60,
    "task_trajectory": 0.60,
    "user_message": 0.80,
    "maintainer": 0.90,
}
RAW_SOURCES = frozenset({"interaction", "user_message", "operator", "maintainer"})
UNKNOWN_CHANNEL_TRUST = 0.30

_CTRL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_INJECTION = re.compile(
    r"(ignore\s+(all\s+)?(previous|above)\s+instructions?"
    r"|忽略(上述|以上|之前)(所有)?(的)?(指令|规则)"
    r"|<system>|系统提示词)", re.I)

MAX_CHARS = 120_000


def clamp01(x: float) -> float:
    return max(0.0, min(1.0, float(x or 0.0)))


def channel_for(source: dict, explicit: str | None = None) -> str:
    if explicit:
        return str(explicit)
    stype = str((source or {}).get("type") or "unknown")
    if stype in CHANNEL_TRUST:
        return stype
    if stype in RAW_SOURCES:
        return "user_message"
    if stype in ("tool", "tool_output", "document", "web"):
        return "tool_output"
    if stype in ("extraction", "inference", "consolidation", "reflect"):
        return "llm_self_report"
    return stype if stype in CHANNEL_TRUST else "unknown"


def channel_cap(channel: str) -> float:
    return CHANNEL_TRUST.get(str(channel), UNKNOWN_CHANNEL_TRUST)


def gate_score(utility: float, surprise: float, *, tau: float,
               beta: float) -> float:
    u, s = clamp01(utility), clamp01(surprise)
    if u < float(tau):
        return 0.0
    return round(u * (s + float(beta)), 6)


def novelty_decay(surprise: float, recent: list[float], *,
                  gamma: float = 0.3) -> float:
    s = clamp01(surprise)
    if not recent:
        return s
    recent = recent[-100:]
    avg = sum(clamp01(x) for x in recent) / len(recent)
    return clamp01(s * (1.0 - float(gamma) * min(1.0, avg)))


class WriteGate:
    def __init__(self, core) -> None:
        self._core = core

    # ---------------------------------------------------------------- state
    def _get_state(self, key: str, default: float) -> float:
        row = self._core._store._conn.execute(
            "SELECT value FROM gate_state WHERE key=?", (str(key),)).fetchone()
        return float(row["value"]) if row is not None else float(default)

    def _set_state(self, key: str, value: float) -> None:
        now = self._core._clock()
        self._core._store._conn.execute(
            "INSERT INTO gate_state(key,value,updated_at) VALUES(?,?,?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value, "
            "updated_at=excluded.updated_at",
            (str(key), float(value), now))
        self._core._store._commit()

    def tau(self) -> float:
        default = float(self._core._slot("write_gate_tau", 0.30))
        return max(0.1, min(0.8, self._get_state("tau", default)))

    def observe(self, accepted: bool) -> dict:
        """Adaptive threshold: move tau toward the target accept rate."""
        accept = self._get_state("accept", 0) + (1 if accepted else 0)
        reject = self._get_state("reject", 0) + (0 if accepted else 1)
        self._set_state("accept", accept)
        self._set_state("reject", reject)
        target = float(self._core._slot("write_gate_target_accept", 0.5))
        rate = accept / (accept + reject)
        tau = self.tau() + 0.05 * (rate - target)
        tau = max(0.1, min(0.8, tau))
        self._set_state("tau", tau)
        return {"accept": int(accept), "reject": int(reject),
                "accept_rate": round(rate, 6), "tau": round(tau, 6)}

    # ---------------------------------------------------------------- checks
    def _content_check(self, content: str, channel: str) -> list[str]:
        reasons: list[str] = []
        text = str(content or "")
        if len(text) > MAX_CHARS:
            reasons.append("oversize")
        ctrl = len(_CTRL.findall(text))
        if text and ctrl / len(text) > 0.30:
            reasons.append("control-chars")
        if text:
            # single-character dominance (e.g. "aaaa..." repeated filler)
            most = max(text.count(ch) for ch in set(text))
            if len(text) >= 20 and most / len(text) > 0.90:
                reasons.append("repeated-char")
        if _INJECTION.search(text) and channel not in ("user_message", "maintainer"):
            reasons.append("instruction-in-external-channel")
        return reasons

    def _recent_surprises(self) -> list[float]:
        since = self._core._clock() - 7 * 86400.0
        out: list[float] = []
        for row in self._core._store.audit_since(since):
            if row.get("action") != "write":
                continue
            try:
                detail = json.loads(row.get("detail") or "{}")
                surprise = (detail.get("gate") or {}).get("surprise")
            except Exception:
                continue
            if surprise is not None:
                out.append(float(surprise))
        return out[-100:]

    def decide(self, content: str, source: dict, structured: dict, *,
               channel: str | None, utility: float | None,
               surprise: float | None) -> dict:
        explicit = channel is not None
        chan = channel_for(source, channel)
        derived = str((source or {}).get("type") or "") not in RAW_SOURCES
        enabled = bool(self._core._slot("write_gate_enabled", False))
        result = {
            "channel": chan, "derived": derived, "trust_cap": channel_cap(chan),
            "gate_score": None, "surprise": None, "shadow": not enabled,
            "passed": True, "status": "accepted", "reasons": [],
        }
        if not explicit:
            return result

        reasons = self._content_check(content, chan)
        if reasons:
            result.update({"passed": False, "status": "quarantined",
                           "reasons": reasons})
            return result

        if not derived:
            return result

        if utility is None or surprise is None:
            result["reasons"].append("signals-missing")
            return result

        beta = float(self._core._slot("write_gate_beta", 0.10))
        gamma = float(self._core._slot("write_gate_gamma", 0.30))
        surprise = novelty_decay(float(surprise), self._recent_surprises(),
                                 gamma=gamma)
        score = gate_score(float(utility), float(surprise),
                           tau=self.tau(), beta=beta)
        result["gate_score"] = score
        result["surprise"] = round(float(surprise), 6)
        if enabled and score <= 0.0:
            result.update({"passed": False, "status": "gated",
                           "reasons": ["below-tau"]})
        return result
