"""A push imports every supported file, and a repository over the limit changes nothing."""

from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from test_usage_api_interop import _make_service

from deltarag import git_ingest as git


def _files(path: Path) -> dict[str, str]:
    manifest = git.read_sync(path)
    assert manifest is not None
    return manifest["files"]


async def test_sync_imports_every_supported_file(tmp_path: Path) -> None:
    path = tmp_path / "notes.git"
    git.apply_worktree(path, "a.md", b"Alpha")
    git.apply_worktree(path, "m.md", b"Middle")
    git.apply_worktree(path, "z.md", b"Zed")
    svc = _make_service(tmp_path)
    await svc.start()
    try:
        report = await git.sync_repository(svc, "default", path)
        assert report["updated"] == 3
        assert report["errors"] == []
        live = await svc.list_documents("default", include_deleted=False)
        assert {doc.external_id for doc in live} == {"a.md", "m.md", "z.md"}
    finally:
        await svc.stop()


async def test_sync_over_the_limit_changes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(git, "MAX_GIT_FILES", 2)
    path = tmp_path / "notes.git"
    git.apply_worktree(path, "a.md", b"Alpha")
    git.apply_worktree(path, "m.md", b"Middle")
    svc = _make_service(tmp_path)
    await svc.start()
    try:
        first = await git.sync_repository(svc, "default", path)
        assert first["updated"] == 2
        changed = git.apply_worktree(path, "a.md", b"Changed")
        git.apply_worktree(path, "z.md", b"Zed")
        refused = await git.sync_repository(svc, "default", path)
        assert refused["updated"] == refused["removed"] == 0
        assert "Nothing was imported." in refused["errors"][0]["error"]
        assert _files(path)["a.md"] != changed
        text = await svc.document_editor_content("default", "a.md")
        assert text["content"] == "Alpha"
        live = await svc.list_documents("default", include_deleted=False)
        assert "z.md" not in {doc.external_id for doc in live}
    finally:
        await svc.stop()


async def test_line_ending_only_change_keeps_the_document_version(tmp_path: Path) -> None:
    path = tmp_path / "notes.git"
    git.apply_worktree(path, "note.md", b"Hello\n")
    svc = _make_service(tmp_path)
    await svc.start()
    try:
        await git.sync_repository(svc, "default", path)
        first = await svc.get_document_by_external_id("default", "note.md")
        git.apply_worktree(path, "note.md", b"Hello\r\n")
        report = await git.sync_repository(svc, "default", path)
        second = await svc.get_document_by_external_id("default", "note.md")
        assert report["errors"] == []
        assert second is not None and first is not None
        assert second.current_version == first.current_version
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
