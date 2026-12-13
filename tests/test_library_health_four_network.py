"""N1 轻量版：四系计数进库健康周报（four_network_counts），只读不改库。"""
import subprocess
import sys
import pathlib

from ouroboros_mem import MemoryCore


def _src():
    return {"type": "interaction", "trust": 0.9, "session": "n1"}


def test_library_health_includes_four_network_counts(tmp_path):
    db = str(tmp_path / "lh.db")
    m = MemoryCore(db)
    m.write("semantic", "deploy friday alpha", _src())
    m.write("episodic", "deploy saturday beta", _src())
    m.write("procedural", "how to deploy steps", _src())
    m.close()
    script = pathlib.Path(__file__).parent.parent / "scripts" / "library_health.py"
    env = dict(**__import__("os").environ)
    sep = ";" if sys.platform.startswith("win") else ":"
    env["PYTHONPATH"] = sep.join(["src", ".", "integrations"])
    out = subprocess.run(
        [sys.executable, str(script), "--db", db],
        capture_output=True, text=True, cwd=str(pathlib.Path(__file__).parent.parent),
        env=env, timeout=120)
    assert out.returncode == 0, out.stderr
    import json
    rep = json.loads(out.stdout)
    counts = rep.get("four_network_counts")
    assert isinstance(counts, dict), rep.keys()
    total = sum(int(v or 0) for v in counts.values())
    assert total >= 3
    for net in ("experience", "semantic", "procedural", "episodic"):
        assert net in counts, counts
