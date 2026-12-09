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
