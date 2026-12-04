from pathlib import Path

from integrations.hermes_memory_provider.migrate import (
    migrate_hermes_memory,
    parse_memory_file,
)
from ouroboros_mem import MemoryCore


def _home(tmp_path: Path) -> Path:
    home = tmp_path / "home"
    memories = home / "memories"
    memories.mkdir(parents=True)
    (memories / "MEMORY.md").write_bytes(
        b"\xef\xbb\xbfalpha\r\n\xc2\xa7\r\nbeta\r\n"
    )
    (memories / "USER.md").write_text(
        "user-pref\r\n§\r\nuser-fact\r\n", encoding="utf-8"
    )
    return home


def test_parse_memory_file_handles_bom_crlf_and_delimiter(tmp_path):
    path = tmp_path / "MEMORY.md"
    path.write_bytes(b"\xef\xbb\xbfone\r\n\xc2\xa7\r\ntwo\r\n")

    assert parse_memory_file(path) == ["one", "two"]


def test_migration_is_idempotent_and_scopes_user_entries(tmp_path):
    home = _home(tmp_path)
    db = tmp_path / "m.db"

    first = migrate_hermes_memory(home, db, dry_run=False, backup=True)
    second = migrate_hermes_memory(home, db, dry_run=False, backup=False)

    assert first["parsed"] == 4
    assert first["written"] == 4
    assert second["written"] == 0
    assert second["merged"] == 4

    core = MemoryCore(str(db))
    assert [r["content"] for r in core.list_items(scope="user")] == [
        "user-pref", "user-fact"
    ]
    assert {r["content"] for r in core.list_items()} >= {"alpha", "beta"}


def test_dry_run_does_not_create_db(tmp_path):
    home = _home(tmp_path)
    db = tmp_path / "dry.db"

    result = migrate_hermes_memory(home, db, dry_run=True, backup=False)

    assert result["parsed"] == 4
    assert result["written"] == 0
    assert not db.exists()
