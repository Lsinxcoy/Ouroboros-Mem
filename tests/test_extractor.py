"""E3-2: extraction validation and raw-first ingestion."""

from ouroboros_mem import MemoryCore
from ouroboros_mem.intelligence import FakeExtractor, MemoryCandidate
from ouroboros_mem.intelligence.extractor import validate_candidates


def _cand(content="用户住在上海", evidence="我住在上海", confidence=0.9):
    return MemoryCandidate(kind="semantic", content=content,
                           evidence=evidence, confidence=confidence)


def test_evidence_must_be_verbatim():
    ok, rejected = validate_candidates("完全无关的原文", [_cand()], {})
    assert not ok
    assert rejected[0]["reason"] == "evidence-not-verbatim"


def test_low_confidence_rejected():
    ok, rejected = validate_candidates("我住在上海", [_cand(confidence=0.2)],
                                      {"min_confidence": 0.5})
    assert not ok
    assert rejected[0]["reason"] == "low-confidence"


def test_candidate_cap():
    cands = [_cand(evidence="我住在上海") for _ in range(3)]
    ok, rejected = validate_candidates("我住在上海", cands,
                                      {"max_candidates_per_turn": 2})
    assert len(ok) == 2
    assert rejected[0]["reason"] == "over-cap"


def test_secret_rejected():
    cand = _cand(content="key sk-" + "a" * 30, evidence="我住在上海")
    ok, rejected = validate_candidates("我住在上海", [cand], {})
    assert not ok
    assert rejected[0]["reason"] == "secret"


def test_authority_inferred_and_taint_inherited(tmp_path):
    core = MemoryCore(str(tmp_path / "m.db"), config={"intelligence_enabled": True})
    r = core.ingest_turn(
        "我住在上海", "记住",
        extractor=FakeExtractor([_cand()]),
        source={"type": "interaction", "trust": 0.9, "tainted": 1},
        inline=True)
    assert r["ingest_status"] == "ok"
    item = core._store.get(r["written"][0])
    assert item["authority"] == "inferred"
    assert int(item["tainted"]) == 1


def test_extract_failure_keeps_raw(tmp_path):
    class BadExtractor:
        model_id = "bad"
        prompt_version = "p1"

        def extract(self, turn):
            raise RuntimeError("boom")

    core = MemoryCore(str(tmp_path / "m.db"), config={"intelligence_enabled": True})
    r = core.ingest_turn("我住在上海", "记住", extractor=BadExtractor(),
                         inline=True)
    assert r["ingest_status"] == "failed"
    assert len(r["raw_ids"]) == 2
    for iid in r["raw_ids"]:
        assert core._store.get(iid) is not None
