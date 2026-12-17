"""Local knowledge-base, document, search, and directory sync commands."""

from __future__ import annotations

import argparse
import asyncio
import json
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from typing import Any

from deltarag.cli.context import data_dir, database_path
from deltarag.cli.errors import CliError
from deltarag.directory_binding import CommitPendingError
from deltarag.engine.hasher import file_source_digest
from deltarag.models import ConcurrencyConflictError

_SKIP_DIRS = {".git", ".obsidian", ".deltarag", "node_modules"}
_SUFFIXES = {
    ".md", ".markdown", ".txt", ".pdf", ".docx", ".pptx", ".png", ".jpg", ".jpeg", ".webp",
}
_MAX_BYTES = 100 * 1024 * 1024
_TEXT_FORMATS = {"md", "markdown", "txt"}


def _kb(args: argparse.Namespace) -> str:
    return (getattr(args, "kb", "") or "default").strip() or "default"


def _fail(exc: Exception) -> None:
    if isinstance(exc, CliError):
        raise exc
    if isinstance(exc, KeyError):
        raise CliError("not_found", str(exc.args[0]) if exc.args else "Not found.") from exc
    if isinstance(exc, ConcurrencyConflictError):
        raise CliError("conflict", str(exc)) from exc
    if isinstance(exc, FileNotFoundError):
        raise CliError("not_found", str(exc)) from exc
    if isinstance(exc, ValueError):
        raise CliError("invalid_argument", str(exc)) from exc
    raise exc


def _project_config_present() -> bool:
    import os

    explicit = os.getenv("DELTARAG_CONFIG")
    if explicit:
        return Path(explicit).expanduser().is_file()
    return Path("deltarag.yaml").is_file()


@asynccontextmanager
async def _service(record: dict):
    from deltarag.config import load_config
    from deltarag.engine.service import DeltaRAGService
    from deltarag.storage.tenant_context import tenant_scope

    cfg = load_config(apply_demo_lockdown=False)
    if record.get("home") or not _project_config_present():
        root = data_dir(record)
        root.mkdir(parents=True, exist_ok=True)
        (root / "blobs").mkdir(exist_ok=True)
        cfg.storage.backend = "sqlite"
        cfg.storage.sqlite_path = str(database_path(record))
        cfg.storage.cas_dir = str(root / "blobs")
    service = DeltaRAGService(cfg)
    await service.start()
    try:
        with tenant_scope("default"):
            yield service
    finally:
        await service.stop()


def _collection(item) -> dict[str, Any]:
    return {
        "name": item.name,
        "description": item.description,
        "document_count": item.document_count,
        "embedding_model": item.embed_model,
    }


def _document(item) -> dict[str, Any]:
    return {
        "external_id": item.external_id,
        "lineage_id": item.lineage_id,
        "current_version": item.current_version,
        "title": item.title,
        "source_format": item.source_format,
        "source_digest": item.source_digest,
        "is_deleted": item.is_deleted,
    }


async def _kb_command(service, args: argparse.Namespace) -> dict[str, Any]:
    action = args.library_command
    if action == "list":
        rows = await service.list_collections()
        return {"ok": True, "collections": [_collection(item) for item in rows]}
    if action == "create":
        if await service.get_collection(args.name):
            raise CliError("conflict", f"Knowledge base {args.name} already exists.")
        created = await service.ensure_collection(args.name, description=args.description)
        return {"ok": True, "collection": _collection(created)}
    if action == "get":
        found = await service.get_collection(args.name)
        if found is None:
            raise CliError("not_found", f"Knowledge base {args.name} does not exist.")
        return {"ok": True, "collection": _collection(found)}
    if action == "update":
        updated = await service.update_collection(
            args.name,
            new_name=args.rename or None,
            description=None if args.description is None else args.description,
        )
        return {"ok": True, "collection": _collection(updated)}
    if action == "delete":
        if not args.yes:
            raise CliError("invalid_argument", "Deleting a knowledge base requires --yes.")
        if await service.get_collection(args.name) is None:
            raise CliError("not_found", f"Knowledge base {args.name} does not exist.")
        await service.delete_collection(args.name)
        return {"ok": True, "deleted": args.name}
    raise CliError("invalid_argument", "Unknown kb command.")


async def _require_document(service, kb: str, external_id: str):
    if await service.get_collection(kb) is None:
        raise CliError("not_found", f"Knowledge base {kb} does not exist.")
    lineage = await service.get_document_by_external_id(kb, external_id)
    if lineage is None:
        raise CliError("not_found", f"Document {external_id} does not exist.")
    return lineage


async def _doc_command(service, args: argparse.Namespace) -> dict[str, Any]:
    action = args.library_command
    kb = _kb(args)
    if action == "list":
        if await service.get_collection(kb) is None:
            raise CliError("not_found", f"Knowledge base {kb} does not exist.")
        rows = await service.list_documents(kb, include_deleted=args.include_deleted)
        window = rows[args.offset: args.offset + args.limit]
        return {"ok": True, "kb": kb, "documents": [_document(item) for item in window]}
    if action == "get":
        lineage = await _require_document(service, kb, args.external_id)
        version = args.version or lineage.current_version
        markdown = await service.storage.get_version_markdown(lineage.lineage_id, version)
        editable = (lineage.source_format or "").lower() in _TEXT_FORMATS
        return {
            "ok": True,
            "external_id": lineage.external_id,
            "lineage_id": lineage.lineage_id,
            "version": version,
            "title": lineage.title,
            "source_format": lineage.source_format,
            "content": markdown if editable else "",
            "note": "" if editable else "This document's body is not Markdown.",
        }
    if action == "add":
        return await _add_document(service, args, kb)
    if action == "update":
        return await _update_document(service, args, kb)
    if action == "delete":
        await _require_document(service, kb, args.external_id)
        if args.purge and not args.yes:
            raise CliError("invalid_argument", "Permanent deletion requires --yes.")
        await service.delete_document(collection_name=kb, external_id=args.external_id, hard_delete=args.purge)
        return {"ok": True, "deleted": args.external_id, "purged": args.purge}
    if action == "history":
        lineage = await _require_document(service, kb, args.external_id)
        versions = await service.list_versions(lineage.lineage_id, collection_name=kb)
        return {
            "ok": True,
            "external_id": lineage.external_id,
            "lineage_id": lineage.lineage_id,
            "versions": [
                {
                    "version": item.version,
                    "committed_at": item.committed_at.isoformat(),
                    "valid_from": item.valid_from.isoformat() if item.valid_from else "",
                    "valid_to": item.valid_to.isoformat() if item.valid_to else "",
                    "inserted": item.diff_summary.inserted,
                    "reused": item.diff_summary.reused,
                }
                for item in versions
            ],
        }
    if action == "diff":
        compared = await service.compare_versions(
            collection_name=kb, external_id=args.external_id,
            version_a=args.from_version, version_b=args.to_version,
        )
        return {
            "ok": True,
            "external_id": compared.external_id,
            "lineage_id": compared.lineage_id,
            "version_a": compared.version_a,
            "version_b": compared.version_b,
            "summary": compared.summary,
        }
    if action == "restore":
        if not args.yes:
            raise CliError("invalid_argument", "Restoring a version requires --yes.")
        lineage = await _require_document(service, kb, args.external_id)
        markdown = await service.storage.get_version_markdown(lineage.lineage_id, args.version)
        if markdown is None:
            raise CliError("invalid_argument", "This version has no text body to restore.")
        receipt = await service.upsert_text(
            collection_name=kb, external_id=args.external_id, text_content=markdown,
            title=lineage.title, source_format=lineage.source_format,
        )
        return {"ok": True, "external_id": args.external_id, "version": receipt.version}
    raise CliError("invalid_argument", "Unknown doc command.")


async def _add_document(service, args: argparse.Namespace, kb: str) -> dict[str, Any]:
    path = Path(args.file)
    external_id = args.external_id or path.name
    existing = await service.get_document_by_external_id(kb, external_id) if await service.get_collection(kb) else None
    if existing is not None and not existing.is_deleted and not args.upsert:
        raise CliError("conflict", f"Document {external_id} already exists. Pass --upsert to replace it.")
    digest = file_source_digest(path.read_bytes(), path.suffix)
    receipt = await service.upsert_file(
        collection_name=kb, external_id=external_id, file_path=path,
        title=path.stem, source_digest=digest, source_format=path.suffix[1:].lower() or "md",
    )
    return {"ok": True, "external_id": external_id, "lineage_id": receipt.lineage_id, "version": receipt.version}


async def _update_document(service, args: argparse.Namespace, kb: str) -> dict[str, Any]:
    if bool(args.file) == bool(args.text):
        raise CliError("invalid_argument", "Pass either --file or --text.")
    lineage = await _require_document(service, kb, args.external_id)
    expected = args.expect_version or lineage.current_version
    if lineage.current_version != expected:
        raise CliError(
            "conflict",
            f"Document {args.external_id} is version {lineage.current_version}, not {expected}.",
        )
    if args.file:
        path = Path(args.file)
        digest = file_source_digest(path.read_bytes(), path.suffix)
        receipt = await service.upsert_file(
            collection_name=kb, external_id=args.external_id, file_path=path,
            title=lineage.title, source_digest=digest, source_format=lineage.source_format,
            expect_version=expected,
        )
    else:
        receipt = await service.upsert_text(
            collection_name=kb, external_id=args.external_id, text_content=args.text,
            title=lineage.title, source_format=lineage.source_format, expect_version=expected,
        )
    return {"ok": True, "external_id": args.external_id, "version": receipt.version}


async def _search(service, args: argparse.Namespace) -> dict[str, Any]:
    kb = _kb(args)
    if args.top_k < 1 or args.top_k > 50:
        raise CliError("invalid_argument", "--top-k must be from 1 to 50.")
    at_time = _clock(args.at_time, "--at-time")
    as_known = _clock(args.as_known_at, "--as-known-at")
    lineage_ids = [args.lineage] if args.lineage else None
    mode = "latest"
    if args.version:
        if not args.lineage:
            raise CliError("invalid_argument", "--version needs --lineage so the old clock can be read.")
        version = await service.get_version(args.lineage, args.version)
        if version is None or version.valid_from is None:
            raise CliError("not_found", f"Version {args.version} does not exist.")
        at_time = version.valid_from
        as_known = version.committed_at
        mode = "point_in_time"
    elif at_time or as_known:
        mode = "point_in_time"
    found = await service.search(
        collection_name=kb, query=args.query, top_k=args.top_k, temporal_mode=mode,
        at_time=at_time, at_tx_time=as_known, lineage_ids=lineage_ids,
    )
    return {
        "ok": True,
        "kb": kb,
        "result_status": found.result_status,
        "index_freshness": found.index_freshness,
        "degradations": [item.code for item in found.degradations],
        "hits": [
            {
                "external_id": hit.chunk.external_id,
                "lineage_id": hit.chunk.lineage_id,
                "version": hit.chunk.version,
                "section_path": hit.chunk.section_path,
                "page_num": hit.chunk.page_num,
                "text": (hit.chunk.text_content or "")[:240],
                "score": hit.final_score,
            }
            for hit in found.hits
        ],
    }


def _clock(value: str, label: str) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError as exc:
        raise CliError("invalid_argument", f"{label} must be an ISO timestamp.") from exc
    return parsed


def _manifest_path(record: dict, kb: str) -> Path:
    return data_dir(record) / "sync" / f"{kb}.json"


def _load_manifest(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {"root": "", "files": {}}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise CliError("invalid_argument", "The sync manifest could not be read.") from exc
    raw.setdefault("files", {})
    return raw


def _save_manifest(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def _scan(root: Path) -> dict[str, Path]:
    found: dict[str, Path] = {}
    if not root.is_dir():
        raise CliError("not_found", f"{root} is not a directory.")
    for path in root.rglob("*"):
        relative = path.relative_to(root)
        if any(part.startswith(".") or part in _SKIP_DIRS for part in relative.parts):
            continue
        if path.is_symlink():
            try:
                path.resolve().relative_to(root.resolve())
            except ValueError as exc:
                raise CliError(
                    "invalid_argument", f"{relative.as_posix()} points outside the directory.",
                ) from exc
        if not path.is_file():
            continue
        if path.suffix.lower() not in _SUFFIXES:
            continue
        found[relative.as_posix()] = path
    return found


async def _sync(service, record: dict, args: argparse.Namespace) -> dict[str, Any]:
    if args.pull and not args.dry_run and args.prune:
        raise CliError("invalid_argument", "Pull and prune are separate commands.")
    if args.prune and not args.yes and not args.dry_run:
        raise CliError("invalid_argument", "Pruning deleted files requires --yes.")
    kb = _kb(args)
    root = Path(args.path).expanduser().resolve()
    present = _scan(root)
    manifest_file = _manifest_path(record, kb)
    manifest = _load_manifest(manifest_file)
    if manifest.get("root") and Path(manifest["root"]).resolve() != root:
        raise CliError("conflict", "This knowledge base is already synced from a different directory.")
    counts = {"updated": 0, "skipped": 0, "renamed": 0, "pruned": 0, "conflicts": 0, "errors": []}
    files = dict(manifest.get("files") or {})
    digests: dict[str, str] = {}
    for relative, path in present.items():
        if path.stat().st_size > _MAX_BYTES:
            counts["errors"].append(f"{relative} is larger than 100 MiB.")
            continue
        digests[relative] = file_source_digest(path.read_bytes(), path.suffix)
    if args.pull:
        await _pull(service, kb, root, present, files, digests, counts, args.dry_run)
    else:
        await _push(service, kb, root, present, files, digests, counts, args)
    if counts["conflicts"]:
        raise CliError("conflict", "A path change could not be matched uniquely. Nothing was deleted.")
    if not args.dry_run:
        manifest["root"] = str(root)
        manifest["files"] = files
        _save_manifest(manifest_file, manifest)
    if counts["errors"]:
        raise CliError("partial", f"{len(counts['errors'])} file(s) failed. {counts['errors'][0]}")
    return {"ok": True, "kb": kb, **{key: value for key, value in counts.items() if key != "errors"}, "errors": []}


async def _push(service, kb, root, present, files, digests, counts, args) -> None:
    missing = [relative for relative in files if relative not in present]
    newcomers = [relative for relative in digests if relative not in files]
    planned: list[tuple[str, str]] = []
    for old in missing:
        old_digest = str((files.get(old) or {}).get("digest") or "")
        matches = [new for new in newcomers if digests.get(new) == old_digest and old_digest]
        same = sum(item == old_digest for item in digests.values())
        if len(matches) == 1 and same == 1:
            planned.append((old, matches[0]))
        elif len(matches) > 1:
            counts["conflicts"] += 1
    if counts["conflicts"]:
        return
    renamed: set[str] = set()
    for old, new in planned:
        if not args.dry_run:
            lineage_id = files[old].get("lineage_id")
            collection = await service.get_collection(kb)
            if collection and lineage_id:
                await service.storage.rename_lineage_external_id(
                    collection.collection_id, lineage_id, new,
                )
        files[new] = files.pop(old)
        renamed.add(old)
        newcomers.remove(new)
        counts["renamed"] += 1
    for relative, digest in digests.items():
        recorded = files.get(relative) or {}
        if recorded.get("digest") == digest:
            counts["skipped"] += 1
            continue
        if args.dry_run:
            counts["updated"] += 1
            continue
        try:
            existing = await service.get_document_by_external_id(kb, relative)
            title = existing.title if existing else Path(relative).stem
            source_format = existing.source_format if existing else Path(relative).suffix[1:].lower()
            receipt = await service.upsert_file(
                collection_name=kb,
                external_id=relative,
                file_path=root / relative,
                title=title,
                source_digest=digest,
                source_format=source_format or "md",
            )
        except CommitPendingError:
            counts["errors"].append(
                f"{relative}: The file is updated and the version was not confirmed."
            )
            continue
        except (OSError, ValueError, ConcurrencyConflictError) as exc:
            counts["errors"].append(f"{relative}: {exc}")
            continue
        unchanged = existing is not None and receipt.version == existing.current_version
        files[relative] = {
            "digest": digest,
            "lineage_id": receipt.lineage_id,
            "version": receipt.version,
            "synced_at": datetime.now().astimezone().isoformat(),
        }
        counts["skipped" if unchanged else "updated"] += 1
    if args.prune:
        for relative in [item for item in list(files) if item not in present and item not in renamed]:
            if args.dry_run:
                counts["pruned"] += 1
                continue
            await service.delete_document(collection_name=kb, external_id=relative, hard_delete=False)
            files.pop(relative, None)
            counts["pruned"] += 1


async def _pull(service, kb, _root, present, files, digests, counts, dry_run: bool) -> None:
    for relative, recorded in list(files.items()):
        path = present.get(relative)
        local = digests.get(relative, "")
        lineage = await service.get_document_by_external_id(kb, relative)
        if lineage is None or path is None:
            counts["errors"].append(f"{relative} is missing on one side. Pull does not create or delete files.")
            continue
        server = lineage.source_digest
        if local and local != recorded.get("digest") and server != local:
            counts["conflicts"] += 1
            continue
        if server == local or (not server and local == recorded.get("digest")):
            counts["skipped"] += 1
            continue
        if lineage.source_blob_uri:
            original = await asyncio.to_thread(service.cas.read_bytes, lineage.source_blob_uri)
            if original is None:
                counts["errors"].append(f"{relative} has no stored original file.")
                continue
            if dry_run:
                counts["updated"] += 1
                continue
            temporary = path.with_suffix(path.suffix + ".deltarag-tmp")
            temporary.write_bytes(original)
            temporary.replace(path)
            written = file_source_digest(path.read_bytes(), path.suffix)
            files[relative] = {**recorded, "digest": written, "version": lineage.current_version}
            counts["updated"] += 1
            continue
        if (lineage.source_format or "").lower() not in _TEXT_FORMATS:
            counts["errors"].append(f"{relative} has no text body to pull.")
            continue
        markdown = await service.storage.get_version_markdown(lineage.lineage_id, lineage.current_version)
        if markdown is None:
            counts["errors"].append(f"{relative} has no stored text.")
            continue
        if dry_run:
            counts["updated"] += 1
            continue
        temporary = path.with_suffix(path.suffix + ".deltarag-tmp")
        temporary.write_text(markdown, encoding="utf-8")
        temporary.replace(path)
        written = file_source_digest(path.read_bytes(), path.suffix)
        files[relative] = {**recorded, "digest": written, "version": lineage.current_version}
        counts["updated"] += 1


async def run(record: dict, args: argparse.Namespace) -> dict[str, Any]:
    try:
        async with _service(record) as service:
            if args.command == "kb":
                return await _kb_command(service, args)
            if args.command == "doc":
                return await _doc_command(service, args)
            if args.command == "search":
                return await _search(service, args)
            if args.command == "sync":
                return await _sync(service, record, args)
    except CliError:
        raise
    except Exception as exc:
        _fail(exc)
    raise CliError("invalid_argument", f"Unknown command {args.command}.")
