"""evidence 只追加证据，不改基础候选（P1 Task 18）。"""
from ouroboros_mem import MemoryCore
from ouroboros_mem.recall.contracts import RecallRequest
from ouroboros_mem.recall.evidence import EvidenceRecall


def _src():
    return {"type": "interaction", "trust": 0.9, "session": "s"}


def test_evidence_appends_ids(tmp_path):
    mem = MemoryCore(str(tmp_path / "ev.db"))
    a = mem.write("semantic", "evidence alpha", _src(),
                  structured={"evidence_ids": ["E-1"], "negative_evidence": ["N-1"]})
    b = mem.write("semantic", "evidence beta", _src())
    res = EvidenceRecall().run(mem, RecallRequest(q="evidence", k=5))
    assert {h["item"]["id"] for h in res.hits} >= {a["id"]}
    assert res.meta["evidence"]["ids"] == ["E-1"]
    assert res.meta["evidence"]["negative"] == ["N-1"]
    assert res.meta["evidence"]["appended"] is True
