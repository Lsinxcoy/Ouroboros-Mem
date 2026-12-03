"""程序记忆的 replay 执行器协议与探针汇总。

设计依据：`2609.04148` Terminal-Universe §3 —— 先把已有轨迹重放成环境，
再用「确定性重放 + agent 补全 + 充分性过滤」三道门；`2609.04128` 要求
no-op 必须失败；`2611.23651` 要求 candidate 与 parent 在同一 case 上对照。

本模块只定义**接口与判定**，不假装拥有宿主环境：
宿主实现 `ProcedureExecutor`，记忆核负责把执行结果汇成 FGSE 探针。
"""
from typing import Protocol


class ProcedureExecutor(Protocol):
    """宿主提供的任务环境适配器（snapshot/restore/run 必须确定性）。"""

    def snapshot(self) -> str:
        ...

    def restore(self, token: str) -> None:
        ...

    def run(self, procedure: dict, case: dict, *, apply: bool = True) -> dict:
        """执行一次 procedure。

        必须返回：
        - `success`：本 case 是否通过；
        - `oracle_success`：参考解是否通过（source case 必填）；
        - `noop_success`：不做动作是否通过（必须为 False）；
        - 可选 `checkpoints/tokens/trace_id/verifier_log`。
        """
        ...


def _success(rec: dict) -> bool:
    return bool(rec.get("success"))


def _mean(values: list[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def collect_procedure_probes(executor: ProcedureExecutor, procedure: dict,
                             cases: list[dict], *, parent: dict | None = None,
                             repeat: int = 2, sealed: bool = True) -> dict:
    """在同 case 上跑 candidate/parent，汇总成 `_procedure_verdict` 认得的探针。

    `parent` 是父版本 procedure；没有 parent 时无法形成 matched control，
    结果会被 `_procedure_verdict` 判成 provisional（不是 confirmed）。
    """
    reps = max(1, int(repeat or 1))
    valid = [c for c in (cases or []) if isinstance(c, dict)]
    if not valid:
        return {"probes": {"repeat": reps, "sealed": False,
                           "matched_control": False},
                "records": [], "environment": {"ok": False,
                                               "reasons": ["no-cases"]}}

    records: list[dict] = []
    for rep in range(reps):
        for case in valid:
            cid = str(case.get("case_id") or case.get("id") or
                      f"{case.get('kind', 'source_replay')}-{len(records)}")
            token = executor.snapshot()
            try:
                cand = executor.run(procedure, case, apply=True)
            finally:
                executor.restore(token)
            parent_res = None
            if parent is not None:
                token = executor.snapshot()
                try:
                    parent_res = executor.run(parent, case, apply=True)
                finally:
                    executor.restore(token)
            records.append({"rep": rep, "case_id": cid,
                            "kind": str(case.get("kind") or "source_replay"),
                            "case": case, "candidate": cand or {},
                            "parent": parent_res or {}})

    env_reasons: list[str] = []
    source = [r for r in records if r["kind"] == "source_replay"]
    for r in source:
        case = r["case"]
        cand = r["candidate"]
        if bool(case.get("require_oracle", True)) and cand.get("oracle_success") is not True:
            env_reasons.append(f"source-oracle-missing:{r['case_id']}")
        if bool(case.get("require_noop", True)) and cand.get("noop_success") is not False:
            env_reasons.append(f"source-noop-not-failing:{r['case_id']}")
    # 非 source case 若报告 no-op 成功，同样说明环境不充分。
    for r in records:
        if r["candidate"].get("noop_success") is True:
            env_reasons.append(f"noop-succeeded:{r['case_id']}")

    def by_kind(kind: str) -> list[dict]:
        return [r for r in records if r["kind"] == kind]

    source_ok = bool(source) and all(_success(r["candidate"]) for r in source)

    near = by_kind("near_transfer")
    if near:
        cand_rate = _mean([1.0 if _success(r["candidate"]) else 0.0 for r in near])
        if parent is not None:
            base_rate = _mean([1.0 if _success(r["parent"]) else 0.0 for r in near])
        else:
            base_rate = _mean([float(r["case"].get("baseline_success", 0.0)) for r in near])
        near_gain = cand_rate - base_rate
    else:
        near_gain = 0.0

    fals = by_kind("falsification")
    # 反例上「成功」= 没被证伪，即 failure_rate 高。
    failure_rate = _mean([1.0 if _success(r["candidate"]) else 0.0 for r in fals]) if fals else None

    archived = by_kind("archived_regression")
    regression_damage = (1.0 - _mean([1.0 if _success(r["candidate"]) else 0.0
                                     for r in archived])) if archived else None

    boundary = by_kind("boundary_contrast")
    boundary_ok = bool(boundary) and all(
        _success(r["candidate"]) == bool(r["case"].get("expected_success", False))
        for r in boundary)

    # paired：同一 case 在重复执行中的翻转；parent 翻转记 no-edit flips。
    grouped: dict[str, list[dict]] = {}
    for r in records:
        grouped.setdefault(r["case_id"], []).append(r)
    repairs = regressions = no_edit_flips = 0
    for rows in grouped.values():
        rows.sort(key=lambda x: x["rep"])
        if len(rows) < 2:
            continue
        first, last = rows[0], rows[-1]
        cf, cl = _success(first["candidate"]), _success(last["candidate"])
        if not cf and cl:
            repairs += 1
        elif cf and not cl:
            regressions += 1
        if parent is not None:
            pf, pl = _success(first["parent"]), _success(last["parent"])
            if pf != pl:
                no_edit_flips += 1

    probes = {
        "source_replay": {"passed": source_ok},
        "near_transfer": {"gain": round(near_gain, 6), "n": len(near)},
        "falsification": ({"failure_rate": round(failure_rate, 6)}
                          if failure_rate is not None else {}),
        "regression": ({"damage": round(regression_damage, 6)}
                       if regression_damage is not None else {}),
        "boundary_contrast": {"passed": boundary_ok},
        "paired": {"repairs": repairs, "regressions": regressions,
                   "no_edit_flips": no_edit_flips},
        "repeat": reps,
        "sealed": bool(sealed),
        "matched_control": bool(parent is not None),
    }
    return {"probes": probes, "records": records,
            "environment": {"ok": not env_reasons, "reasons": env_reasons}}
