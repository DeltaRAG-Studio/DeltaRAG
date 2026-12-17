"""Phase-2 CLI: local knowledge bases, documents, search, and directory sync."""

from __future__ import annotations

import json
import sqlite3

from deltarag.cli.main import main
from deltarag.storage.migrations import LATEST_SCHEMA_VERSION


def _json(capsys, code: int) -> dict:
    out, err = capsys.readouterr()
    assert code == 0, err
    assert err == ""
    return json.loads(out)


def _prepare(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DELTARAG_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("DELTARAG_EMBED_PROVIDER", "mock")
    monkeypatch.setenv("DELTARAG_RERANK_PROVIDER", "none")
    monkeypatch.delenv("DELTARAG_CONFIG", raising=False)
    monkeypatch.delenv("DELTARAG_SQLITE_PATH", raising=False)
    monkeypatch.delenv("DELTARAG_API_KEY", raising=False)


def _version(home, external_id: str) -> tuple[int, str]:
    db = sqlite3.connect(home / "deltarag.db")
    row = db.execute(
        "SELECT current_version, lineage_id, source_digest FROM doc_lineages WHERE external_id = ?",
        (external_id,),
    ).fetchone()
    db.close()
    assert row is not None
    return int(row[0]), str(row[1])


def test_local_library_sync_and_historical_search(tmp_path, monkeypatch, capsys):
    _prepare(monkeypatch, tmp_path)
    home = tmp_path / "home"
    vault = tmp_path / "vault"
    vault.mkdir()
    (vault / "keep.md").write_text("# Keep\n\nAlpha token stays.\n", encoding="utf-8")
    (vault / "change.md").write_text("# Change\n\nOriginal token.\n", encoding="utf-8")
    (vault / ".git").mkdir()
    (vault / ".git" / "hidden.md").write_text("ignore me", encoding="utf-8")

    assert main(["kb", "create", "notes"]) == 0
    capsys.readouterr()
    assert main(["kb", "create", "notes"]) == 3
    capsys.readouterr()

    added = _json(capsys, main(["--json", "doc", "add", str(vault / "keep.md"), "--kb", "notes"]))
    assert added["version"] == 1
    assert main(["doc", "add", str(vault / "keep.md"), "--external-id", "keep.md", "--kb", "notes"]) == 3
    capsys.readouterr()
    updated = _json(
        capsys,
        main(["--json", "doc", "update", "keep.md", "--text", "# Keep\n\nAlpha token stays.\n", "--kb", "notes"]),
    )
    assert updated["version"] == 1

    first = _json(capsys, main(["--json", "sync", str(vault), "--kb", "notes"]))
    assert first["updated"] >= 1
    assert first["errors"] == []
    keep_version, keep_lineage = _version(home, "keep.md")
    change_version, _change_lineage = _version(home, "change.md")

    second = _json(capsys, main(["--json", "sync", str(vault), "--kb", "notes"]))
    assert second["updated"] == 0
    assert second["skipped"] >= 2
    assert _version(home, "keep.md")[0] == keep_version
    assert _version(home, "change.md")[0] == change_version

    manifest = home / "sync" / "notes.json"
    manifest.unlink()
    restored = _json(capsys, main(["--json", "sync", str(vault), "--kb", "notes"]))
    assert restored["updated"] == 0
    assert _version(home, "keep.md")[0] == keep_version

    (vault / "change.md").write_text("# Change\n\nReplacement token.\n", encoding="utf-8")
    changed = _json(capsys, main(["--json", "sync", str(vault), "--kb", "notes"]))
    assert changed["updated"] == 1
    assert _version(home, "change.md")[0] == change_version + 1
    assert _version(home, "keep.md")[0] == keep_version

    latest = _json(capsys, main(["--json", "search", "Replacement", "--kb", "notes"]))
    assert any(hit["text"].find("Replacement") >= 0 and hit["version"] == change_version + 1 for hit in latest["hits"])
    old = _json(
        capsys,
        main(["--json", "search", "Original", "--kb", "notes", "--version", str(change_version), "--lineage", _change_lineage]),
    )
    assert any("Original" in hit["text"] and hit["version"] == change_version for hit in old["hits"])
    assert "degradations" in latest

    moved = vault / "renamed.md"
    (vault / "keep.md").rename(moved)
    renamed = _json(capsys, main(["--json", "sync", str(vault), "--kb", "notes"]))
    assert renamed["renamed"] == 1
    assert _version(home, "renamed.md") == (keep_version, keep_lineage)

    assert main(["search", "Replacement", "--version", "1"]) == 1
    capsys.readouterr()
    remote = _json(capsys, main(["--json", "context", "create", "team", "--host", "https://example.test"]))
    assert remote["context"]["kind"] == "remote"
    assert main(["context", "use", "team"]) == 0
    capsys.readouterr()

    before = _version(home, "renamed.md")
    assert main(["--json", "sync", str(vault)]) == 4
    err = capsys.readouterr().err
    assert "error: unauthorized:" in err
    assert _version(home, "renamed.md") == before
    assert LATEST_SCHEMA_VERSION >= 8


def test_symlink_outside_the_directory_is_rejected(tmp_path, monkeypatch, capsys):
    _prepare(monkeypatch, tmp_path)
    vault = tmp_path / "vault"
    vault.mkdir()
    (vault / "note.md").write_text("inside\n", encoding="utf-8")
    outside = tmp_path / "secret.md"
    outside.write_text("outside\n", encoding="utf-8")
    (vault / "linked.md").symlink_to(outside)
    assert main(["kb", "create", "notes"]) == 0
    capsys.readouterr()
    assert main(["sync", str(vault), "--kb", "notes"]) == 1
    assert "points outside the directory" in capsys.readouterr().err


def test_commit_pending_exits_partial_and_keeps_the_manifest(tmp_path, monkeypatch, capsys):
    from deltarag.directory_binding import CommitPendingError
    from deltarag.engine.service import DeltaRAGService

    _prepare(monkeypatch, tmp_path)
    home = tmp_path / "home"
    vault = tmp_path / "vault"
    vault.mkdir()
    note = vault / "note.md"
    note.write_text("one\n", encoding="utf-8")
    assert main(["kb", "create", "notes"]) == 0
    capsys.readouterr()
    assert main(["sync", str(vault), "--kb", "notes"]) == 0
    capsys.readouterr()
    version, lineage = _version(home, "note.md")
    note.write_text("two\n", encoding="utf-8")

    async def pending(self, **_kwargs):
        raise CommitPendingError("stored")

    monkeypatch.setattr(DeltaRAGService, "upsert_file", pending)
    assert main(["sync", str(vault), "--kb", "notes"]) == 7
    assert "version was not confirmed" in capsys.readouterr().err
    assert _version(home, "note.md") == (version, lineage)


def test_line_endings_do_not_create_a_version(tmp_path, monkeypatch, capsys):
    _prepare(monkeypatch, tmp_path)
    home = tmp_path / "home"
    vault = tmp_path / "vault"
    vault.mkdir()
    (vault / "note.md").write_bytes(b"Hello\n")
    assert main(["kb", "create", "notes"]) == 0
    capsys.readouterr()
    assert main(["sync", str(vault), "--kb", "notes"]) == 0
    capsys.readouterr()
    version, lineage = _version(home, "note.md")
    (vault / "note.md").write_bytes(b"Hello\r\n")
    assert main(["sync", str(vault), "--kb", "notes"]) == 0
    capsys.readouterr()
    assert _version(home, "note.md") == (version, lineage)


def test_pull_restores_the_stored_original_file(tmp_path, monkeypatch, capsys):
    from deltarag.storage.cas import LocalCAS

    _prepare(monkeypatch, tmp_path)
    home = tmp_path / "home"
    vault = tmp_path / "vault"
    vault.mkdir()
    (vault / "note.md").write_text("one\n", encoding="utf-8")
    assert main(["kb", "create", "notes"]) == 0
    capsys.readouterr()
    assert main(["sync", str(vault), "--kb", "notes"]) == 0
    capsys.readouterr()
    uri, _digest, _size = LocalCAS(home / "blobs").put_bytes(b"%PDF-binary", ext="pdf")
    database = sqlite3.connect(home / "deltarag.db")
    database.execute(
        "UPDATE doc_lineages SET source_blob_uri = ?, source_digest = ? WHERE external_id = ?",
        (uri, "remote-digest", "note.md"),
    )
    database.commit()
    database.close()
    assert main(["sync", str(vault), "--kb", "notes", "--pull"]) == 0
    assert (vault / "note.md").read_bytes() == b"%PDF-binary"
