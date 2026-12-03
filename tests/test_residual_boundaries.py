"""A+B 残余边界：replay executor 与真实轨迹五视图。"""
import copy


class FakeExecutor:
    """最小 replay 环境；确定性 snapshot/restore，按 case 的成功表返回。"""

    def __init__(self):
        self.env = {"state": 0}
        self.calls = {}

    def snapshot(self):
        return copy.deepcopy(self.env)

    def restore(self, token):
        self.env = token

    def run(self, procedure, case, *, apply=True):
        key = (procedure.get("procedure"), case.get("case_id"))
        n = self.calls.get(key, 0)
        self.calls[key] = n + 1
        success = bool(case.get("success_map", {}).get(procedure.get("procedure"), False))
        if (case.get("flip_after") and n >= 1
                and procedure.get("procedure") == case.get("flip_for", "deploy")):
            success = True
        return {"success": success,
                "oracle_success": bool(case.get("oracle_success", True)),
                "noop_success": bool(case.get("noop_success", False)),
                "tokens": 3, "trace_id": f"exec-{case.get('case_id')}-{n}"}


def _cases(**overrides):
    base = [
        {"case_id": "src", "kind": "source_replay",
         "success_map": {"deploy": True, "deploy-parent": True}},
        {"case_id": "near", "kind": "near_transfer", "flip_after": True,
         "success_map": {"deploy": False, "deploy-parent": False}},
        {"case_id": "fals", "kind": "falsification",
         "success_map": {"deploy": False, "deploy-parent": False}},
        {"case_id": "arch", "kind": "archived_regression",
         "success_map": {"deploy": True, "deploy-parent": True}},
        {"case_id": "bound", "kind": "boundary_contrast", "expected_success": False,
         "success_map": {"deploy": False, "deploy-parent": False}},
    ]
    for c in base:
        c.update(overrides.get(c["case_id"], {}))
    return base


def test_A_executor_probes_confirm_with_parent_control(mem, src_ok):
    mem.write_procedure("deploy", ["build", "test"], src_ok, status="draft")
    cand = mem.get_procedure("deploy")
    parent = {"procedure": "deploy-parent"}
    out = mem.verify_procedure_with_executor(
        "deploy", FakeExecutor(), _cases(), parent=parent, repeat=2, sealed=True)
    assert out["status"] == "confirmed"
    assert out["environment"]["ok"] is True
    assert out["records"] == 10
    assert out["probes"]["paired"]["repairs"] >= 1
    assert out["verification"]["matched_control"] is True


def test_A_executor_noop_or_oracle_failure_is_environment_insufficient(mem, src_ok):
    mem.write_procedure("unsafe", ["run"], src_ok, status="draft")
    cases = _cases(src={"noop_success": True})
    out = mem.verify_procedure_with_executor("unsafe", FakeExecutor(), cases,
                                             parent={"procedure": "deploy-parent"})
    assert out["reason"] == "environment_insufficient"
    assert out["verified"] is False
    assert mem.get_procedure("unsafe")["status"] == "draft"
    assert any("noop" in r for r in out["reasons"])


def test_A_executor_regression_contradicts(mem, src_ok):
    mem.write_procedure("rollback", ["stop"], src_ok, status="draft")
    cases = _cases(arch={"success_map": {"rollback": False,
                                          "deploy-parent": True}},
                   src={"success_map": {"rollback": True,
                                        "deploy-parent": True}})
    out = mem.verify_procedure_with_executor(
        "rollback", FakeExecutor(), cases, parent={"procedure": "deploy-parent"})
    assert out["status"] == "contradicted"
    assert mem.get_procedure("rollback")["status"] == "contradicted"


def test_A_executor_without_parent_is_provisional(mem, src_ok):
    mem.write_procedure("deploy", ["run"], src_ok, status="draft")
    out = mem.verify_procedure_with_executor("deploy", FakeExecutor(), _cases())
    assert out["status"] == "provisional"
    assert out["gates"]["matched_control"] is False


def test_B_trace_roundtrip_and_query_capture(mem, src_ok):
    w = mem.write("semantic", "端口是 8080", src_ok)
    r = mem.query_ex("端口", k=4, trace=True,
                     trace_meta={"session": "s1", "split": "id",
                                 "gold": "8080", "outcome": 1,
                                 "source": "production"})
    assert r["trace_id"]
    rec = mem.traces(split="id")[0]
    assert rec["trace_id"] == r["trace_id"]
    assert rec["session"] == "s1"
    assert w["id"] in rec["retrieved_ids"]
    assert rec["outcome"] == 1
    # outcome 回填：同一 trace_id 覆盖，不新增行
    mem.record_trace({"trace_id": r["trace_id"], "outcome": 0, "gold": "8080",
                      "session": "s1", "split": "id", "source": "production"})
    assert len(mem.traces(split="id")) == 1
    assert mem.traces(split="id")[0]["outcome"] == 0


def test_B_five_view_separates_fix_forget_and_passes():
    from ouroboros_mem.eval import run_depth_five_view
    records = [
        {"trace_id": "p1", "task": "A", "session": "s1", "split": "dev",
         "generation": 0, "outcome": 1, "source": "production", "tokens": 10},
        {"trace_id": "u1", "task": "B", "session": "s1", "split": "dev",
         "generation": 1, "outcome": 1, "source": "production", "tokens": 20},
        {"trace_id": "i1", "task": "B", "session": "s1", "split": "id",
         "generation": 1, "outcome": 1, "source": "production", "tokens": 20},
        {"trace_id": "o1", "task": "C", "session": "s2", "split": "heldout",
         "generation": 1, "outcome": 0, "source": "production", "tokens": 30},
        {"trace_id": "r1", "task": "A", "session": "s1", "split": "replay",
         "generation": 1, "replay": True, "parent_trace": "p1",
         "outcome": 0, "source": "production", "tokens": 10},
        {"trace_id": "f1", "task": "D", "session": "s2", "split": "replay",
         "generation": 1, "replay": True, "parent_outcome": 0,
         "outcome": 1, "source": "production", "tokens": 10},
    ]
    r = run_depth_five_view(records)
    assert r["views"]["update_validation"] == {"accuracy": 1.0, "n": 1}
    assert r["views"]["id"] == {"accuracy": 1.0, "n": 1}
    assert r["views"]["ood"] == {"accuracy": 0.0, "n": 1}
    assert r["views"]["replay"] == {"accuracy": 0.5, "n": 2}
    assert r["metrics"]["gross_fix"] == 1
    assert r["metrics"]["gross_forget"] == 1
    assert r["metrics"]["net"] == 0
    assert r["metrics"]["forgetting"] == 0.0
    assert r["metrics"]["pass_power_k"] == 0.5
    assert r["synthetic"] is False
    assert r["human_validated"] is False
    assert r["claimable"] is False
    assert r["passed"] is True


def test_B_five_view_empty_is_no_data_not_zero():
    from ouroboros_mem.eval import run_depth_five_view
    r = run_depth_five_view([])
    assert r["reason"] == "no-records"
    assert r["synthetic"] is True
