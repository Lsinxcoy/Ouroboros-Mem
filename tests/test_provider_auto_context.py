"""F8: provider 上下文透传槽 recall_auto_context（默认关）。

关槽：prefetch 仍硬编码 mode="by_query"（逐字现行）。
开槽：prefetch 从 working_state 读当前 state，mode=None + goal/session/working_state 透传，
core.recall 走自动路由；无 state 时 state_grounded 的 degraded 标记兜底（不冒充激活）。
"""
import json
from types import SimpleNamespace

from ouroboros_mem import MemoryCore
from integrations.hermes_memory_provider import OuroborosMemoryProvider


def _prov_with_core(db_path, slot_on):
    p = OuroborosMemoryProvider()
    p._core = MemoryCore(db_path)
    p._session_id = "sess-f8"
    p._primary = True
    p._use_hybrid_v2 = False
    p._embedder = None
    p._slot_config = {"recall_auto_context": True} if slot_on else {}
    p._pending_utility = None
    p._last_recall_count = None
    p._metrics_path = None
    p._user_char_limit = 1375
    return p


def _capture_recall(p):
    calls = []
    orig = p._core.recall

    def wrapped(q="", k=8, **kw):
        calls.append((q, k, dict(kw)))
        return orig(q, k=k, **kw)

    p._core.recall = wrapped
    return calls


def test_prefetch_slot_off_keeps_by_query(tmp_path):
    p = _prov_with_core(str(tmp_path / "off.db"), slot_on=False)
    p._core.write("semantic", "deploy friday alpha",
                  {"type": "interaction", "trust": 0.9, "session": "s"})
    calls = _capture_recall(p)
    p.prefetch("deploy", session_id="sess-f8")
    assert calls and calls[0][2].get("mode") == "by_query"
    assert "goal" not in calls[0][2]


def test_prefetch_slot_on_no_state_degrades(tmp_path):
    p = _prov_with_core(str(tmp_path / "on0.db"), slot_on=True)
    p._core.write("semantic", "deploy friday alpha",
                  {"type": "interaction", "trust": 0.9, "session": "s"})
    calls = _capture_recall(p)
    p.prefetch("deploy", session_id="sess-f8")
    # 开槽走自动路由：mode=None（不硬编码），但请求里不得伪造 state
    assert calls and calls[0][2].get("mode") is None


def test_prefetch_slot_on_with_state_passes_context(tmp_path):
    p = _prov_with_core(str(tmp_path / "on1.db"), slot_on=True)
    p._core.write("semantic", "deploy friday alpha",
                  {"type": "interaction", "trust": 0.9, "session": "s"})
    p._core.update_working_state("sess-f8", goal="ship it")
    calls = _capture_recall(p)
    p.prefetch("deploy", session_id="sess-f8")
    assert calls
    kw = calls[0][2]
    assert kw.get("mode") is None
    assert kw.get("goal") == "ship it"
    assert kw.get("session") == "sess-f8"
    assert isinstance(kw.get("working_state"), dict)


def test_tool_recall_slot_off_default_by_query(tmp_path):
    p = _prov_with_core(str(tmp_path / "t0.db"), slot_on=False)
    p._core.write("semantic", "deploy friday alpha",
                  {"type": "interaction", "trust": 0.9, "session": "s"})
    out = json.loads(p.handle_tool_call("ouro_memory_recall", {"q": "deploy"}))
    assert out["meta"]["mode"] == "by_query"


def test_slot_config_passthrough_list():
    # initialize 的槽位透传面必须含 recall_auto_context（开 config 不传参=没开的历史坑）
    import pathlib
    src = pathlib.Path(__file__).parent.parent.joinpath(
        "integrations", "hermes_memory_provider", "__init__.py").read_text(encoding="utf-8")
    assert "recall_auto_context" in src
