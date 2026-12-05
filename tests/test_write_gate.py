"""E1-2: derived write admission — raw passes, derived gated, fail-open."""

import pytest

from ouroboros_mem import MemoryCore


@pytest.fixture
def gated(tmp_path):
    return MemoryCore(str(tmp_path / "m.db"),
                      config={"write_gate_enabled": True, "trust_threshold": 0.2})


def test_raw_source_always_passes(gated):
    r = gated.write("semantic", "user says alpha",
                    {"type": "interaction", "trust": 0.9},
                    source_channel="user_message",
                    gate_utility=0.1, gate_surprise=0.0)
    assert r["status"] == "accepted"


def test_derived_below_tau_rejected(gated):
    r = gated.write("semantic", "derived alpha",
                    {"type": "extraction", "trust": 0.9},
                    source_channel="llm_self_report",
                    gate_utility=0.2, gate_surprise=0.1)
    assert r["id"] is None
    assert r["status"] == "gated"
    assert r["gate_score"] == 0.0


def test_adaptive_tau_moves_toward_target(gated):
    gate = gated._write_gate
    before = gate.tau()
    for _ in range(10):
        gate.observe(False)
    after_reject = gate.tau()
    for _ in range(20):
        gate.observe(True)
    after_accept = gate.tau()
    assert after_reject < before
    assert after_accept > after_reject


def test_missing_signals_fail_open(gated):
    r = gated.write("semantic", "derived alpha",
                    {"type": "extraction", "trust": 0.9},
                    source_channel="llm_self_report")
    assert r["status"] in ("accepted", "quarantined")
    assert r["id"] is not None


def test_gate_records_effect_and_audit(gated):
    gated.write("semantic", "derived alpha",
                {"type": "extraction", "trust": 0.9},
                source_channel="llm_self_report",
                gate_utility=0.1, gate_surprise=0.0)
    effects = gated._store._conn.execute(
        "SELECT * FROM mechanism_effects WHERE name='write.gate'").fetchall()
    assert len(effects) == 1
    audit = gated._store.audit_since(0)
    assert any(a["action"] == "write.gate" for a in audit)
    assert gated.write_stats()["gate_reject"] == 1


def test_novelty_decay_reduces_repeated_surprise(gated):
    from ouroboros_mem.writegate import novelty_decay

    first = novelty_decay(0.8, [], gamma=0.3)
    second = novelty_decay(0.8, [0.8, 0.8, 0.8], gamma=0.3)
    assert first == 0.8
    assert second < first
