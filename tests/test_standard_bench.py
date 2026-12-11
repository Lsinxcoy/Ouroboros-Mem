"""E6 tests: dataset loaders, materialization and standard benchmark smoke."""
from __future__ import annotations

import json
import os

import pytest

from ouroboros_mem import MemoryCore
from ouroboros_mem.intelligence.fakes import FakeEmbedder
import ouroboros_mem.intelligence.standard_bench as standard_bench
from ouroboros_mem.intelligence.standard_bench import (
    load_locomo,
    load_longmemeval,
    materialize,
    run_standard,
    write_report,
)


def _write(tmp_path, obj, name="data.json"):
    path = tmp_path / name
    path.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")
    return str(path)


def _locomo_obj(evidence):
    return [{
        "sample_id": "s1",
        "conversation": {
            "speaker_a": "A", "speaker_b": "B",
            "session_1_date_time": "2024-01-01",
            "session_1": [
                {"speaker": "A", "dia_id": "D1:1", "text": "alpha fact"},
                {"speaker": "B", "dia_id": "D1:2", "text": "beta fact"},
            ],
        },
        "qa": [{"question": "what is alpha?",
                "answer": "alpha fact", "evidence": evidence, "category": 1}],
    }]


def test_load_locomo_list_evidence(tmp_path):
    path = _write(tmp_path, _locomo_obj(["D1:1"]))
    samples = load_locomo(path)
    assert len(samples) == 1
    assert [t["id"] for t in samples[0].turns] == ["s1/1:1", "s1/1:2"]
    assert samples[0].cases[0]["gold"] == ["s1/1:1"]
    assert samples[0].cases[0]["gold_answer"] == "alpha fact"


def test_load_locomo_stringified_evidence(tmp_path):
    path = _write(tmp_path, _locomo_obj("['D1:2']"))
    samples = load_locomo(path)
    assert samples[0].cases[0]["gold"] == ["s1/1:2"]


def test_load_longmemeval_turn_flags(tmp_path):
    obj = [{
        "question_id": "q1",
        "question_type": "single-session-user",
        "question": "what is alpha?",
        "answer": "alpha",
        "haystack_session_ids": ["sess-1", "sess-2"],
        "haystack_dates": ["2024-01-01", "2024-01-02"],
        "haystack_sessions": [
            [{"role": "user", "content": "alpha fact", "has_answer": True},
             {"role": "assistant", "content": "noted"}],
            [{"role": "user", "content": "unrelated"}],
        ],
        "answer_session_ids": ["sess-1"],
    }]
    path = _write(tmp_path, obj)
    samples = load_longmemeval(path)
    assert samples[0].sample_id == "q1"
    assert samples[0].cases[0]["gold"] == ["q1/sess-1/t0"]
    assert len(samples[0].turns) == 3


def test_materialize_maps_external_ids(tmp_path):
    core = MemoryCore(str(tmp_path / "mem.db"),
                      embedder=FakeEmbedder(dim=8),
                      config={"intelligence_enabled": True})
    try:
        sample = load_locomo(_write(tmp_path, _locomo_obj(["D1:1"])))[0]
        cases, id_map = materialize(core, sample)
        assert set(id_map) == {"s1/1:1", "s1/1:2"}
        assert cases[0]["gold_evidence_ids"] == [id_map["s1/1:1"]]
        item = core.get_item(id_map["s1/1:1"])
        assert item is not None
        assert item["content"].startswith("[s1/1:1]")
    finally:
        core.close()


def test_run_standard_smoke(tmp_path):
    path = _write(tmp_path, _locomo_obj(["D1:1"]))
    result = run_standard("locomo", path, FakeEmbedder(dim=8),
                          limit=1, k=2, n_boot=50)
    assert result["dataset"] == "locomo"
    assert result["model_id"] == "fake-embedder-v1"
    assert result["n_samples"] == 1
    assert result["baseline"]["metrics"]["n_cases"] == 1
    assert result["baseline"]["metrics"]["recall_at_5"] is not None
    assert isinstance(result["gate"]["eligible"], bool)
    markdown = write_report(str(tmp_path / "report.md"), result)
    assert "recall_at_5" in open(markdown, encoding="utf-8").read()


def test_unlabeled_case_returns_none(tmp_path):
    path = _write(tmp_path, _locomo_obj([]))
    result = run_standard("locomo", path, FakeEmbedder(dim=8),
                          limit=1, k=2, n_boot=50)
    assert result["baseline"]["metrics"]["recall_at_5"] is None
    assert result["baseline"]["metrics"]["n_unlabeled"] == 1


def test_unknown_dataset_raises(tmp_path):
    path = _write(tmp_path, _locomo_obj(["D1:1"]))
    with pytest.raises(ValueError, match="unknown dataset"):
        run_standard("unknown", path, FakeEmbedder(dim=8), limit=1)


def test_run_standard_checkpoint_resume_skips_completed(tmp_path, monkeypatch):
    path = _write(tmp_path, _locomo_obj(["D1:1"]))
    ckpt = str(tmp_path / "ckpt")
    first = run_standard("locomo", path, FakeEmbedder(dim=8), limit=1, k=2,
                         n_boot=50, checkpoint_dir=ckpt)
    assert os.path.exists(os.path.join(ckpt, "sample-0.json"))
    assert os.path.exists(os.path.join(ckpt, "manifest.json"))

    calls = {"n": 0}

    def boom(*args, **kwargs):
        calls["n"] += 1
        raise AssertionError("completed samples must not be re-run")

    monkeypatch.setattr(standard_bench, "run_sample", boom)
    second = run_standard("locomo", path, FakeEmbedder(dim=8), limit=1, k=2,
                          n_boot=50, checkpoint_dir=ckpt)
    assert calls["n"] == 0
    assert second["n_samples"] == 1
    assert (second["baseline"]["metrics"]["recall_at_5"]
            == first["baseline"]["metrics"]["recall_at_5"])


def test_run_standard_checkpoint_manifest_mismatch_raises(tmp_path):
    path = _write(tmp_path, _locomo_obj(["D1:1"]))
    ckpt = str(tmp_path / "ckpt")
    run_standard("locomo", path, FakeEmbedder(dim=8), limit=1, k=2,
                 n_boot=50, checkpoint_dir=ckpt)
    with pytest.raises(ValueError, match="manifest mismatch"):
        run_standard("locomo", path, FakeEmbedder(dim=8), limit=1, k=3,
                     n_boot=50, checkpoint_dir=ckpt)


def test_run_standard_checkpoint_recomputes_corrupt_entry(tmp_path):
    path = _write(tmp_path, _locomo_obj(["D1:1"]))
    ckpt = str(tmp_path / "ckpt")
    run_standard("locomo", path, FakeEmbedder(dim=8), limit=1, k=2,
                 n_boot=50, checkpoint_dir=ckpt)
    sample_file = os.path.join(ckpt, "sample-0.json")
    with open(sample_file, "w", encoding="utf-8") as fh:
        fh.write("{not valid json")
    rebuilt = run_standard("locomo", path, FakeEmbedder(dim=8), limit=1, k=2,
                           n_boot=50, checkpoint_dir=ckpt)
    with open(sample_file, encoding="utf-8") as fh:
        cached = json.load(fh)
    assert cached["sample_id"] == "s1"
    assert rebuilt["n_samples"] == 1
