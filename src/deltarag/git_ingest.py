"""Receive a Git push and ingest the supported files on main.

The bare repository lives beside the blob store. Document ids are the
repository-relative paths, so a later push of the same path creates a new
version. A path that disappears from main is archived and keeps its history.
"""

from __future__ import annotations

import json
import stat
import threading
import time
from contextvars import ContextVar
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any

from dulwich.objects import Blob, Commit, Tree
from dulwich.repo import Repo

from deltarag.config import DeltaRAGConfig
from deltarag.engine.service import DeltaRAGService

MAX_GIT_FILE_BYTES = 100 * 1024 * 1024
MAX_GIT_FILES = 5000
_TEXT = {".md", ".markdown", ".txt"}
_FILES = {".pdf", ".docx", ".pptx", ".png", ".jpg", ".jpeg", ".webp"}
_LOCKS: dict[str, threading.Lock] = {}
_LOCK_GUARD = threading.Lock()
_FROM_GIT: ContextVar[bool] = ContextVar("deltarag_git_ingest", default=False)
_AUTHOR = b"DeltaRAG <git@deltarag.local>"


def git_root(cfg: DeltaRAGConfig) -> Path:
    return Path(cfg.storage.cas_dir).expanduser().resolve().parent / "git"


def repo_lock(tenant_id: str, collection: str) -> threading.Lock:
    key = f"{tenant_id}/{collection}"
    with _LOCK_GUARD:
        return _LOCKS.setdefault(key, threading.Lock())


def repo_path(cfg: DeltaRAGConfig, tenant_id: str, collection: str) -> Path:
    return git_root(cfg) / _segment(tenant_id) / f"{_segment(collection)}.git"


def _segment(value: str) -> str:
    if (
        not value
        or value in {".", ".."}
        or any(char in value for char in "/\\\x00")
    ):
        raise ValueError("Invalid repository name.")
    return value


def ensure_repo(path: Path) -> Repo:
    if (path / "HEAD").is_file():
        return Repo(str(path))
    path.parent.mkdir(parents=True, exist_ok=True)
    return Repo.init_bare(str(path), mkdir=True, default_branch=b"main")


def _manifest_path(path: Path) -> Path:
    return path.with_suffix(".sync.json")


def read_sync(path: Path) -> dict[str, Any] | None:
    manifest = _manifest_path(path)
    if not manifest.is_file():
        return None
    try:
        loaded = json.loads(manifest.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return loaded if isinstance(loaded, dict) else None


def _write_manifest(path: Path, files: dict[str, str], report: dict[str, Any]) -> None:
    payload = {"files": files, "last_sync": report}
    target = _manifest_path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_suffix(".tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    temporary.replace(target)


def _head_tree(repo: Repo) -> Tree | None:
    for name in (b"refs/heads/main", b"refs/heads/master"):
        try:
            sha = repo.refs[name]
        except KeyError:
            continue
        commit = repo[sha]
        if isinstance(commit, Commit):
            tree = repo[commit.tree]
            if isinstance(tree, Tree):
                return tree
    return None


def _walk(repo: Repo, tree: Tree, prefix: str = "") -> list[tuple[str, str, bytes]]:
    found: list[tuple[str, str, bytes]] = []
    for entry in tree.iteritems():
        name = entry.path.decode("utf-8", errors="replace")
        relative = f"{prefix}/{name}" if prefix else name
        kind = entry.mode & 0o170000
        if kind == stat.S_IFDIR:
            child = repo[entry.sha]
            if isinstance(child, Tree):
                found.extend(_walk(repo, child, relative))
            continue
        if kind != stat.S_IFREG:
            continue
        blob = repo[entry.sha]
        if isinstance(blob, Blob):
            found.append((relative, entry.sha.hex(), blob.data))
    return found


def _safe_path(relative: str) -> bool:
    if not relative or len(relative) > 512 or "\\" in relative or relative.startswith("/"):
        return False
    parts = PurePosixPath(relative).parts
    return bool(parts) and all(part not in {"", ".", ".."} for part in parts)


def ingesting_from_git() -> bool:
    return _FROM_GIT.get()


def _indexed_files(repo: Repo) -> dict[str, tuple[int, bytes]]:
    tree = _head_tree(repo)
    found: dict[str, tuple[int, bytes]] = {}
    if tree is None:
        return found

    def walk(node: Tree, prefix: str) -> None:
        for entry in node.iteritems():
            name = entry.path.decode("utf-8", errors="replace")
            relative = f"{prefix}/{name}" if prefix else name
            if (entry.mode & 0o170000) == stat.S_IFDIR:
                child = repo[entry.sha]
                if isinstance(child, Tree):
                    walk(child, relative)
                continue
            found[relative] = (entry.mode, entry.sha)

    walk(tree, "")
    return found


def _build_tree(repo: Repo, files: dict[str, tuple[int, bytes]]) -> Tree:
    grouped: dict[str, dict[str, Any] | tuple[int, bytes]] = {}
    for path, item in files.items():
        node = grouped
        parts = path.split("/")
        for part in parts[:-1]:
            child = node.get(part)
            if not isinstance(child, dict):
                child = {}
                node[part] = child
            node = child
        if parts:
            node[parts[-1]] = item

    def build(level: dict[str, dict[str, Any] | tuple[int, bytes]]) -> Tree:
        tree = Tree()
        for name, item in level.items():
            if isinstance(item, dict):
                child = build(item)
                repo.object_store.add_object(child)
                tree.add(name.encode("utf-8"), stat.S_IFDIR, child.id)
            else:
                mode, sha = item
                tree.add(name.encode("utf-8"), mode, sha)
        return tree

    return build(grouped)


def _commit(repo: Repo, tree: Tree, message: str) -> None:
    repo.object_store.add_object(tree)
    commit = Commit()
    commit.tree = tree.id
    commit.message = message.encode("utf-8")
    if not commit.message.endswith(b"\n"):
        commit.message += b"\n"
    commit.author = commit.committer = _AUTHOR
    now = int(time.time())
    commit.author_time = commit.commit_time = now
    commit.author_timezone = commit.commit_timezone = 0
    try:
        commit.parents = [repo.refs[b"refs/heads/main"]]
    except KeyError:
        commit.parents = []
    repo.object_store.add_object(commit)
    repo.refs[b"refs/heads/main"] = commit.id
    repo.refs.set_symbolic_ref(b"HEAD", b"refs/heads/main")


def apply_worktree(path: Path, relative: str, payload: bytes | None) -> str | None:
    """Write or remove one file on main. Returns the blob sha when the file remains."""
    repo = ensure_repo(path)
    files = _indexed_files(repo)
    if payload is None:
        if relative not in files:
            return None
        del files[relative]
        _commit(repo, _build_tree(repo, files), f"Remove {relative}")
        return None
    blob = Blob.from_string(payload)
    repo.object_store.add_object(blob)
    current = files.get(relative)
    if current is not None and current[1] == blob.id:
        return blob.id.hex()
    files[relative] = (0o100644, blob.id)
    _commit(repo, _build_tree(repo, files), f"Update {relative}")
    return blob.id.hex()


def remember_file(path: Path, relative: str, sha: str | None) -> None:
    current = read_sync(path) or {}
    files = current.get("files") if isinstance(current.get("files"), dict) else {}
    files = {str(key): str(value) for key, value in files.items()}
    if sha is None:
        files.pop(relative, None)
    else:
        files[relative] = sha
    report = current.get("last_sync") if isinstance(current.get("last_sync"), dict) else {
        "at": datetime.now(UTC).isoformat(),
        "updated": 0,
        "removed": 0,
        "skipped": 0,
        "errors": [],
    }
    _write_manifest(path, files, report)


async def mirror_document(
    service: DeltaRAGService,
    collection: str,
    external_id: str,
    payload: bytes | None,
) -> None:
    """Publish a Studio write onto main so a later git pull sees it."""
    if ingesting_from_git() or service.cfg.demo.enabled or not _safe_path(external_id):
        return
    if PurePosixPath(external_id).suffix.lower() not in _TEXT | _FILES:
        return
    if payload is not None and (not payload or len(payload) > MAX_GIT_FILE_BYTES):
        return
    from deltarag.storage.tenant_context import current_tenant_context

    tenant = current_tenant_context().tenant_id or "default"
    path = repo_path(service.cfg, tenant, collection)
    lock = repo_lock(tenant, collection)

    def publish() -> None:
        with lock:
            sha = apply_worktree(path, external_id, payload)
            remember_file(path, external_id, sha)

    import asyncio

    await asyncio.to_thread(publish)


async def materialize_text(service: DeltaRAGService, collection: str, path: Path) -> None:
    """Put existing text documents on main before the first clone."""
    state = read_sync(path) or {}
    report = state.get("last_sync") if isinstance(state.get("last_sync"), dict) else {}
    if report.get("materialized"):
        return
    documents = await service.list_documents(collection, include_deleted=False)
    for document in documents:
        if document.is_deleted or not _safe_path(document.external_id):
            continue
        if PurePosixPath(document.external_id).suffix.lower() not in _TEXT:
            continue
        try:
            content = await service.document_editor_content(collection, document.external_id)
        except KeyError:
            continue
        text = content.get("content") or ""
        if not str(text).strip():
            continue
        apply_worktree(path, document.external_id, str(text).encode("utf-8"))
        blob = Blob.from_string(str(text).encode("utf-8"))
        remember_file(path, document.external_id, blob.id.hex())
    current = read_sync(path) or {}
    files = current.get("files") if isinstance(current.get("files"), dict) else {}
    last = current.get("last_sync") if isinstance(current.get("last_sync"), dict) else {
        "at": datetime.now(UTC).isoformat(),
        "updated": 0,
        "removed": 0,
        "skipped": 0,
        "errors": [],
    }
    _write_manifest(path, {str(k): str(v) for k, v in files.items()}, {**last, "materialized": True})


async def sync_repository(
    service: DeltaRAGService,
    collection: str,
    path: Path,
) -> dict[str, Any]:
    """Make the knowledge base match the supported files on main."""
    token = _FROM_GIT.set(True)
    try:
        return await _sync_repository(service, collection, path)
    finally:
        _FROM_GIT.reset(token)


async def _sync_repository(
    service: DeltaRAGService,
    collection: str,
    path: Path,
) -> dict[str, Any]:
    repo = Repo(str(path))
    previous = read_sync(path) or {}
    known = previous.get("files") if isinstance(previous.get("files"), dict) else {}
    known = {str(key): str(value) for key, value in known.items()}
    tree = _head_tree(repo)
    present = _walk(repo, tree) if tree is not None else []
    supported = [
        item for item in present
        if _safe_path(item[0]) and PurePosixPath(item[0]).suffix.lower() in _TEXT | _FILES
    ]
    supported.sort(key=lambda item: item[0])
    if len(supported) > MAX_GIT_FILES:
        return {
            "at": datetime.now(UTC).isoformat(),
            "updated": 0,
            "removed": 0,
            "skipped": 0,
            "errors": [{
                "path": "",
                "error": (
                    f"This repository has {len(supported)} supported files. "
                    f"The limit is {MAX_GIT_FILES}. Nothing was imported."
                ),
            }],
            "materialized": False,
        }
    updated = 0
    skipped = 0
    errors: list[dict[str, str]] = []
    # A failed upsert keeps the last indexed SHA. Over the file limit, the
    # caller returns before this loop, so nothing is imported or deleted.
    seen = {relative: known[relative] for relative, _, _ in supported if relative in known}
    for relative, sha, payload in supported:
        if known.get(relative) == sha:
            skipped += 1
            continue
        if len(payload) > MAX_GIT_FILE_BYTES:
            errors.append({"path": relative, "error": "File is larger than 100 MiB."})
            continue
        if not payload:
            skipped += 1
            continue
        try:
            await _upsert(service, collection, relative, payload)
        except Exception as exc:
            errors.append({"path": relative, "error": str(exc) or exc.__class__.__name__})
            continue
        seen[relative] = sha
        updated += 1
    removed = 0
    for relative in sorted(set(known) - set(seen)):
        try:
            await service.delete_document(
                collection_name=collection, external_id=relative, hard_delete=False,
            )
        except KeyError:
            pass
        except Exception as exc:
            errors.append({"path": relative, "error": str(exc) or exc.__class__.__name__})
            seen[relative] = known[relative]
            continue
        removed += 1
    previous_report = previous.get("last_sync") if isinstance(previous.get("last_sync"), dict) else {}
    report = {
        "at": datetime.now(UTC).isoformat(),
        "updated": updated,
        "removed": removed,
        "skipped": skipped,
        "errors": errors[:20],
        "materialized": bool(previous_report.get("materialized")),
    }
    _write_manifest(path, seen, report)
    return report


async def _upsert(
    service: DeltaRAGService, collection: str, relative: str, payload: bytes,
) -> None:
    suffix = PurePosixPath(relative).suffix.lower()
    title = PurePosixPath(relative).stem or relative
    if suffix in _TEXT:
        text = payload.decode("utf-8")
        if not text.strip():
            raise ValueError("Text file is empty.")
        from deltarag.engine.hasher import compute_text_exact_hash

        await service.upsert_text(
            collection_name=collection,
            external_id=relative,
            text_content=text,
            title=title,
            source_format=suffix.lstrip(".") or "md",
            source_digest=compute_text_exact_hash(text),
            async_embed=True,
        )
        return
    import tempfile

    with tempfile.TemporaryDirectory(prefix="deltarag_git_") as tmp:
        dest = Path(tmp) / f"doc{suffix}"
        dest.write_bytes(payload)
        await service.upsert_file(
            collection_name=collection,
            external_id=relative,
            file_path=dest,
            title=title,
            async_embed=True,
        )
