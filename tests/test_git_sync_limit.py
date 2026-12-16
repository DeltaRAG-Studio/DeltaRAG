"""The import budget is not a deletion boundary."""

from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from test_usage_api_interop import _make_service

from deltarag import git_ingest as git


def _files(path: Path) -> dict[str, str]:
    manifest = git.read_sync(path)
    assert manifest is not None
    return manifest["files"]


async def test_sync_preserves_live_documents_outside_import_window(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(git, "MAX_GIT_FILES", 2)
    path = tmp_path / "notes.git"
    last = "note-002.md"
    git.apply_worktree(path, "note-001.md", b"First note")
    git.apply_worktree(path, last, b"Last note")
    svc = _make_service(tmp_path)
    await svc.start()
    try:
        initial = await git.sync_repository(svc, "default", path)
        assert initial["updated"] == git.MAX_GIT_FILES
        original = _files(path)[last]

        git.apply_worktree(path, "a.md", b"First")
        overflow = await git.sync_repository(svc, "default", path)
        assert overflow["removed"] == 0
        assert overflow["updated"] == 1
        assert overflow["skipped"] == git.MAX_GIT_FILES - 1
        assert any("Only the first" in e["error"] for e in overflow["errors"])
        assert _files(path)[last] == original
        live = await svc.list_documents("default", include_deleted=False)
        assert last in {doc.external_id for doc in live}

        new_sha = git.apply_worktree(path, last, b"Deferred update")
        git.apply_worktree(path, "z.md", b"Deferred addition")
        repeat = await git.sync_repository(svc, "default", path)
        assert repeat["removed"] == repeat["updated"] == 0
        assert _files(path)[last] == original != new_sha
        assert "z.md" not in _files(path)

        # Still over budget: one real deletion frees a slot for the modified file.
        git.apply_worktree(path, "a.md", None)
        resumed = await git.sync_repository(svc, "default", path)
        assert resumed["removed"] == resumed["updated"] == 1
        assert _files(path)[last] == new_sha
        assert "a.md" not in _files(path)
        assert "z.md" not in _files(path)
        docs = await svc.list_documents("default", include_deleted=True)
        assert {doc.external_id for doc in docs if doc.is_deleted} == {"a.md"}
        assert (await svc.document_editor_content("default", last))["content"] == "Deferred update"
        again = await git.sync_repository(svc, "default", path)
        assert again["updated"] == again["removed"] == 0
    finally:
        await svc.stop()


async def test_sync_retries_failed_update_without_advancing_manifest(tmp_path: Path) -> None:
    path = tmp_path / "notes.git"
    svc = AsyncMock()
    old = git.apply_worktree(path, "note.md", b"Old")
    await git.sync_repository(svc, "default", path)
    new = git.apply_worktree(path, "note.md", b"New")
    svc.upsert_text.side_effect = [ValueError("temporary"), None]
    failed = await git.sync_repository(svc, "default", path)
    assert failed["errors"] == [{"path": "note.md", "error": "temporary"}]
    assert _files(path) == {"note.md": old}
    assert (await git.sync_repository(svc, "default", path))["updated"] == 1
    assert _files(path) == {"note.md": new}
    svc.delete_document.assert_not_awaited()
