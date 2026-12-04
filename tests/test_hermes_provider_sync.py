import importlib.util
from pathlib import Path


_SOURCE = Path(__file__).resolve().parents[1] / "scripts" / "sync_hermes_provider.py"


def _load():
    spec = importlib.util.spec_from_file_location("sync_hermes_provider_test", _SOURCE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_sync_check_detects_drift(tmp_path):
    module = _load()
    src = tmp_path / "src"
    dest = tmp_path / "dest"
    src.mkdir()
    dest.mkdir()
    (src / "__init__.py").write_text("x")
    (dest / "__init__.py").write_text("y")

    result = module.sync_hermes_provider(src, dest, check=True)

    assert result["clean"] is False
    assert result["changed"] == ["__init__.py"]
