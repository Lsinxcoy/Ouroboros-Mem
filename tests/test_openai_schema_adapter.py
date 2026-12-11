"""Host-side schema adapter tests; HTTP is stubbed, never called."""
import json

from ouroboros_mem.intelligence.contracts import IngestTurn, SchemaUnitView


def test_extractor_drops_malformed_output(monkeypatch=None):
    from integrations.schema.openai_schema import OpenAISchemaExtractor
    adapter = OpenAISchemaExtractor(base_url="http://127.0.0.1:1", model="x")
    adapter._chat = lambda messages: '{"not": "a list"}'
    assert adapter.extract(IngestTurn("我住在上海", "", 1000.0)) == []
    assert adapter.last_error


def test_linker_returns_only_supplied_candidate_ids():
    from integrations.schema.openai_schema import OpenAISchemaLinker
    units = [SchemaUnitView("M-a", "Evan loses keys", ("keys",), (), None, (),
                            ("M-raw",), "default", False)]
    candidates = [SchemaUnitView("M-b", "Evan misplaced keys", ("keys",), (), None, (),
                                 ("M-raw",), "default", False)]
    adapter = OpenAISchemaLinker(base_url="http://127.0.0.1:1", model="x")
    adapter._chat = lambda messages: (
        '{"links":[{"from_id":"M-a","to_id":"M-b","relation":"schema_link",'
        '"confidence":0.9,"reason":"same entity"},'
        '{"from_id":"M-a","to_id":"M-z","relation":"schema_link",'
        '"confidence":0.9,"reason":"unknown"}]}')
    links = adapter.link(units, candidates)
    assert [link.to_id for link in links] == ["M-b"]


def test_extractor_accepts_bare_json_list():
    from integrations.schema.openai_schema import OpenAISchemaExtractor
    adapter = OpenAISchemaExtractor(base_url="http://127.0.0.1:1", model="x")
    adapter._chat = lambda messages: (
        '[{"content":"Mel is a person","evidence":"Hey Mel!",'
        '"confidence":0.9,"keywords":["Mel"],"tags":["person"]}]')
    out = adapter.extract(IngestTurn("Hey Mel!", "", 1000.0))
    assert len(out) == 1
    assert out[0].proposition.content == "Mel is a person"


def test_extractor_batches_concurrently():
    from integrations.schema.openai_schema import OpenAISchemaExtractor
    adapter = OpenAISchemaExtractor(base_url="http://127.0.0.1:1", model="x")

    def chat(messages):
        payload = json.loads(messages[1]["content"])
        return json.dumps({"turns": [
            {"id": row["id"], "propositions": [
                {"content": f"fact {row['id']}", "evidence": row["user"],
                 "confidence": 0.9}]}
            for row in payload["turns"]]})

    adapter._chat = chat
    turns = [IngestTurn(f"turn {i}", "", 1000.0) for i in range(9)]
    out = adapter.extract_many(turns, batch_size=3, concurrency=3)
    assert set(out) == set(range(9))
    assert all(out[i][0].proposition.content == f"fact {i}" for i in range(9))


def test_extractor_retries_malformed_json_and_recovers():
    from integrations.schema.openai_schema import OpenAISchemaExtractor
    adapter = OpenAISchemaExtractor(base_url="http://127.0.0.1:1", model="x",
                                    max_retries=2, backoff=0.0)
    replies = iter([
        '{"propositions": [{"content": "truncated',
        '{"propositions": [{"content": "Mel is a person", "evidence": "Hey Mel!",'
        ' "confidence": 0.9, "keywords": ["Mel"], "tags": ["person"]}]}',
    ])
    adapter._chat = lambda messages: next(replies)
    out = adapter.extract(IngestTurn("Hey Mel!", "", 1000.0))
    assert len(out) == 1
    assert adapter.stats()["calls"] == 2
    assert adapter.stats()["json_retries"] == 1
    assert adapter.stats()["parse_failures"] == 0
    assert adapter.stats()["errors"] == 0


def test_extractor_reports_final_parse_failure():
    from integrations.schema.openai_schema import OpenAISchemaExtractor
    adapter = OpenAISchemaExtractor(base_url="http://127.0.0.1:1", model="x",
                                    max_retries=2, backoff=0.0)
    adapter._chat = lambda messages: "not json at all"
    assert adapter.extract(IngestTurn("Hey", "", 1000.0)) == []
    stats = adapter.stats()
    assert stats["calls"] == 3
    assert stats["json_retries"] == 2
    assert stats["parse_failures"] == 1
    assert stats["errors"] == 1


def test_extractor_stats_count_turns_units_and_batches():
    from integrations.schema.openai_schema import OpenAISchemaExtractor
    adapter = OpenAISchemaExtractor(base_url="http://127.0.0.1:1", model="x",
                                    max_retries=1, backoff=0.0)

    def chat(messages):
        payload = json.loads(messages[1]["content"])
        return json.dumps({"turns": [
            {"id": row["id"], "propositions": [
                {"content": f"fact {row['id']}", "evidence": row["user"],
                 "confidence": 0.9}]}
            for row in payload["turns"]]})

    adapter._chat = chat
    out = adapter.extract_many([IngestTurn(f"turn {i}", "", 1000.0) for i in range(5)],
                               batch_size=2, concurrency=1)
    stats = adapter.stats()
    assert stats["units"] == 5
    assert stats["turns"] == 5
    assert stats["batches"] == 3
    assert len(out) == 5
