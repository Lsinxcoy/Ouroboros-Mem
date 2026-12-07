"""Schema benchmark tests: evidence mapping and variant materialization."""
from ouroboros_mem.intelligence.bench import _case_metrics
from ouroboros_mem.intelligence.fakes import FakeEmbedder, FakeSchemaExtractor, FakeSchemaLinker
from ouroboros_mem.intelligence.standard_bench import Sample, run_sample


def test_schema_hit_maps_back_to_raw_evidence():
    raw = "M-raw-1"
    unit = "M-unit-1"
    hits = [{"item": {"id": unit, "content": "Evan loses keys"}}]
    m = _case_metrics(hits, {raw}, 5, evidence_map={unit: [raw]})
    assert m["top1"] == 1.0
    assert m["recall_at_5"] == 1.0
    assert m["mrr"] == 1.0
    assert m["evidence_ids"] == [[raw]]


def test_schema_variant_keeps_baseline_db_raw_only(tmp_path):
    sample = Sample(
        sample_id="s1",
        turns=[
            {"id": "t1", "text": "Evan loses keys", "session": "s1"},
            {"id": "t2", "text": "Evan finds keys again", "session": "s1"},
        ],
        cases=[{"case_id": "q1", "query": "keys", "gold": ["t1"],
                "split": "heldout", "category": "single-hop"}],
    )
    result = run_sample(
        sample, FakeEmbedder(dim=8),
        db_path=str(tmp_path / "sample.db"),
        k=5, split="heldout", n_boot=20,
        schema_variant="schema",
        schema_extractor=FakeSchemaExtractor(),
        schema_linker=FakeSchemaLinker())
    assert result["schema_variant"] == "schema"
    assert result["schema_units"] >= 1
    assert result["baseline_indexed"] >= 1
    assert result["indexed"] >= result["baseline_indexed"]
    assert result["experiment"]["per_case"]
