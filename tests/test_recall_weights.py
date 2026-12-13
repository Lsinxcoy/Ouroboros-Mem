"""F7: beam/adaptive/confident 权重可注入，默认逐字不变。"""
from ouroboros_mem import MemoryCore


def _src():
    return {"type": "interaction", "trust": 0.9, "session": "f7"}


def test_beam_weights_injectable_defaults_unchanged(tmp_path):
    m = MemoryCore(str(tmp_path / "b.db"))
    m.write("semantic", "deploy friday alpha", _src())
    m.write("semantic", "deploy saturday beta", _src())
    r_def = m.recall("deploy", k=3, mode="beam")
    assert r_def.meta["weights"] == [0.5, 0.3, 0.2]
    r_custom = m.recall("deploy", k=3, mode="beam",
                        beam_weights=(0.1, 0.1, 0.8))
    assert r_custom.meta["weights"] == [0.1, 0.1, 0.8]


def test_adaptive_boosts_injectable(tmp_path):
    m = MemoryCore(str(tmp_path / "a.db"))
    m.write("semantic", "deploy friday alpha", _src())
    r_def = m.recall("how to deploy", k=3, mode="adaptive")
    assert r_def.meta.get("activation", {}).get("intent") == "procedural"
    custom = {"procedural": {"procedure": 2.0}}
    r_custom = m.recall("how to deploy", k=3, mode="adaptive",
                        intent_boosts=custom)
    assert r_custom.meta.get("activation", {}).get("boosted_n") is not None


def test_confident_thresholds_documented(tmp_path):
    m = MemoryCore(str(tmp_path / "c.db"))
    m.write("semantic", "deploy friday alpha", _src())
    res = m.recall("deploy", k=3, mode="confident")
    assert res.meta["thresholds"] == [0.9, 0.7, 0.4]
    assert res.meta["confidence_semantics"] == "importance_label_not_probability"
