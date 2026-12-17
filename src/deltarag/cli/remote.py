"""Remote kb/doc/search calls. Failures stay on the remote host."""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

from deltarag.cli.credentials import load_key
from deltarag.cli.errors import CliError
from deltarag.cli.http import build_request
from deltarag.cli.library import (
    _MAX_BYTES,
    _TEXT_FORMATS,
    _load_manifest,
    _manifest_path,
    _save_manifest,
    _scan,
)
from deltarag.engine.hasher import file_source_digest

_TEXT = {".md", ".markdown", ".txt"}


def _detail(payload: Any) -> str:
    if isinstance(payload, dict):
        detail = payload.get("detail")
        if isinstance(detail, str):
            return detail
        if detail is not None:
            return json.dumps(detail)[:400]
    return ""


def _send(host: str, key: str, method: str, path: str, body: Any, params: dict | None) -> tuple[int, Any]:
    query = ("?" + urlencode(params)) if params else ""
    data = None if body is None else json.dumps(body).encode("utf-8")
    headers = {"Authorization": f"Bearer {key}", "Accept": "application/json"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    request = build_request(
        host.rstrip("/") + path + query, data=data, method=method, headers=headers,
    )
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            raw = response.read().decode("utf-8")
            return response.status, json.loads(raw) if raw else {}
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            payload = json.loads(raw) if raw else {}
        except json.JSONDecodeError:
            payload = {"detail": exc.reason}
        return exc.code, payload
    except (OSError, urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
        raise CliError("unavailable", "The remote service did not answer.") from exc


class RemoteClient:
    def __init__(self, host: str, api_key: str) -> None:
        self.host = host.rstrip("/")
        self.api_key = api_key

    def call(self, method: str, path: str, *, body: Any = None, params: dict | None = None) -> Any:
        status, payload = _send(self.host, self.api_key, method, path, body, params)
        if status == 401:
            raise CliError("unauthorized", _detail(payload) or "The API key was rejected. Run deltarag login.")
        if status == 403:
            raise CliError("forbidden", _detail(payload) or "The API key cannot do that.")
        if status == 404:
            raise CliError("not_found", _detail(payload) or "Not found.")
        if status == 409:
            raise CliError("conflict", _detail(payload) or "The remote resource is in conflict.")
        if status >= 500:
            raise CliError("unavailable", "The remote service failed.")
        if status >= 400:
            raise CliError("invalid_argument", _detail(payload) or f"The remote service returned HTTP {status}.")
        return payload

    def get_bytes(self, path: str, *, params: dict | None = None) -> bytes:
        query = ("?" + urlencode(params)) if params else ""
        request = build_request(
            self.host + path + query,
            method="GET",
            headers={"Authorization": f"Bearer {self.api_key}"},
        )
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                return response.read()
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8", errors="replace")
            try:
                payload = json.loads(raw) if raw else {}
            except json.JSONDecodeError:
                payload = {}
            if exc.code == 404:
                raise CliError("not_found", _detail(payload) or "This document has no stored original file.") from exc
            raise CliError("unavailable", "The remote service did not return the original file.") from exc
        except (OSError, urllib.error.URLError, TimeoutError) as exc:
            raise CliError("unavailable", "The remote service did not answer.") from exc


def client_for(record: dict) -> RemoteClient:
    host = str(record.get("host") or "")
    key = os.environ.get("DELTARAG_API_KEY", "").strip() or load_key(host)
    if not key:
        raise CliError("unauthorized", "Run deltarag login or set DELTARAG_API_KEY.")
    return RemoteClient(host, key)


def _remote_write(args) -> bool:
    action = getattr(args, "library_command", "")
    if args.command == "search":
        return False
    if args.command == "kb" and action in {"list", "get"}:
        return False
    if args.command == "doc" and action in {"list", "get", "history", "diff"}:
        return False
    if args.command == "sync" and (args.pull or args.dry_run):
        return False
    return args.command in {"kb", "doc", "sync"}


def run_remote(record: dict, args) -> dict[str, Any]:
    from deltarag.cli.versioning import assert_write_compatible

    client = client_for(record)
    if _remote_write(args):
        health = client.call("GET", "/api/v1/system/health")
        assert_write_compatible(
            str(health.get("version") or ""),
            allow_skew=bool(getattr(args, "allow_version_skew", False)),
        )
    if args.command == "kb":
        return _kb(client, args)
    if args.command == "doc":
        return _doc(client, args)
    if args.command == "search":
        return _search(client, args)
    if args.command == "sync":
        return _sync(client, record, args)
    raise CliError("invalid_argument", f"Unknown command {args.command}.")


def _kb_name(args) -> str:
    return (getattr(args, "kb", "") or "default").strip() or "default"


def _collections(client: RemoteClient) -> list[dict]:
    payload = client.call("GET", "/api/v1/tools/collections")
    rows = payload.get("collections") if isinstance(payload, dict) else None
    return rows if isinstance(rows, list) else []


def _kb(client: RemoteClient, args) -> dict[str, Any]:
    action = args.library_command
    if action == "list":
        return {"ok": True, "host": client.host, "collections": _collections(client)}
    if action == "get":
        found = next((row for row in _collections(client) if row.get("name") == args.name), None)
        if found is None:
            raise CliError("not_found", f"Knowledge base {args.name} does not exist.")
        return {"ok": True, "host": client.host, "collection": found}
    if action == "create":
        if any(row.get("name") == args.name for row in _collections(client)):
            raise CliError("conflict", f"Knowledge base {args.name} already exists.")
        created = client.call(
            "POST", "/api/v1/tools/collections",
            body={"name": args.name, "description": args.description},
        )
        return {"ok": True, "host": client.host, "collection": created}
    if action == "update":
        updated = client.call(
            "PATCH", "/api/v1/tools/collections",
            body={"name": args.name, "description": "" if args.description is None else args.description},
        )
        return {"ok": True, "host": client.host, "collection": updated}
    if action == "delete":
        if not args.yes:
            raise CliError("invalid_argument", "Deleting a knowledge base requires --yes.")
        client.call("DELETE", "/api/v1/tools/collections", params={"name": args.name})
        return {"ok": True, "host": client.host, "deleted": args.name}
    raise CliError("invalid_argument", "Unknown kb command.")


def _read_text(path: Path) -> str:
    if path.suffix.lower() not in _TEXT:
        raise CliError("invalid_argument", "Remote text commands accept Markdown or plain text.")
    return path.read_text(encoding="utf-8")


def _doc(client: RemoteClient, args) -> dict[str, Any]:
    action = args.library_command
    kb = _kb_name(args)
    if action == "list":
        payload = client.call("GET", "/api/v1/tools/documents", params={
            "collection": kb, "include_deleted": "true" if args.include_deleted else "false",
        })
        rows = payload.get("documents") or []
        window = rows[args.offset: args.offset + args.limit]
        return {
            "ok": True,
            "host": client.host,
            "kb": kb,
            "documents": [
                {
                    "external_id": item.get("external_id"),
                    "lineage_id": item.get("lineage_id"),
                    "current_version": item.get("version"),
                    "title": item.get("title"),
                    "is_deleted": item.get("deleted"),
                }
                for item in window
            ],
        }
    if action == "get":
        params = {"collection": kb, "external_id": args.external_id}
        if args.version:
            params["version"] = str(args.version)
        content = client.call("GET", "/api/v1/tools/document", params=params)
        return {"ok": True, "host": client.host, **content}
    if action in {"add", "update"}:
        if action == "add":
            text = _read_text(Path(args.file))
            external_id = args.external_id or Path(args.file).name
        else:
            text = args.text or (_read_text(Path(args.file)) if args.file else "")
            external_id = args.external_id
            if not text:
                raise CliError("invalid_argument", "doc update needs --text or --file.")
        body = {
            "collection": kb,
            "external_id": external_id,
            "content": text,
            "source_format": "md",
        }
        if action == "update":
            current = client.call("GET", "/api/v1/tools/document", params={
                "collection": kb, "external_id": external_id,
            })
            body["expect_version"] = args.expect_version or current.get("version")
        receipt = client.call("POST", "/api/v1/tools/ingest-text", body=body)
        return {
            "ok": True,
            "host": client.host,
            "external_id": receipt.get("external_id", external_id),
            "lineage_id": receipt.get("lineage_id"),
            "version": receipt.get("version"),
        }
    if action == "delete":
        if args.purge and not args.yes:
            raise CliError("invalid_argument", "Permanent deletion requires --yes.")
        client.call("DELETE", "/api/v1/tools/documents", params={
            "collection": kb,
            "external_id": args.external_id,
            "hard_delete": "true" if args.purge else "false",
        })
        return {"ok": True, "host": client.host, "deleted": args.external_id, "purged": bool(args.purge)}
    if action == "history":
        payload = client.call("GET", "/api/v1/tools/history", params={
            "collection": kb, "external_id": args.external_id,
        })
        return {"ok": True, "host": client.host, **payload}
    if action == "diff":
        params = {"collection": kb, "external_id": args.external_id}
        if args.from_version:
            params["version_a"] = str(args.from_version)
        if args.to_version:
            params["version_b"] = str(args.to_version)
        compared = client.call("GET", "/api/v1/tools/compare-versions", params=params)
        return {
            "ok": True,
            "host": client.host,
            "external_id": compared.get("external_id"),
            "lineage_id": compared.get("lineage_id"),
            "version_a": compared.get("version_a"),
            "version_b": compared.get("version_b"),
            "summary": compared.get("summary"),
        }
    if action == "restore":
        if not args.yes:
            raise CliError("invalid_argument", "Restoring a version requires --yes.")
        content = client.call("GET", "/api/v1/tools/document", params={
            "collection": kb, "external_id": args.external_id, "version": str(args.version),
        })
        text = str(content.get("content") or "")
        if not text:
            raise CliError("invalid_argument", "This version has no text body to restore.")
        receipt = client.call("POST", "/api/v1/tools/ingest-text", body={
            "collection": kb,
            "external_id": args.external_id,
            "content": text,
            "source_format": "md",
        })
        return {
            "ok": True,
            "host": client.host,
            "external_id": args.external_id,
            "version": receipt.get("version"),
        }
    raise CliError("invalid_argument", "Unknown doc command.")


def _search(client: RemoteClient, args) -> dict[str, Any]:
    if args.top_k < 1 or args.top_k > 50:
        raise CliError("invalid_argument", "--top-k must be from 1 to 50.")
    if args.version:
        raise CliError(
            "invalid_argument",
            "Remote search reads a past snapshot with --at-time and --as-known-at. "
            "Copy those clocks from deltarag doc history.",
        )
    body: dict[str, Any] = {
        "collection": _kb_name(args),
        "query": args.query,
        "top_k": args.top_k,
    }
    if args.lineage:
        body["lineage_ids"] = [args.lineage]
    if args.at_time:
        body["at_time"] = args.at_time
        body["temporal_mode"] = "point_in_time"
    if args.as_known_at:
        body["at_tx_time"] = args.as_known_at
    payload = client.call("POST", "/api/v1/tools/search", body=body)
    health = payload.get("retrieval_health") if isinstance(payload.get("retrieval_health"), dict) else {}
    codes = [
        str(item["code"])
        for item in health.get("degradations") or []
        if isinstance(item, dict) and item.get("code")
    ]
    hits = []
    for item in payload.get("results") or []:
        if not isinstance(item, dict):
            continue
        hits.append({
            "external_id": item.get("external_id"),
            "lineage_id": item.get("lineage_id"),
            "version": item.get("version"),
            "section_path": item.get("section"),
            "page_num": item.get("page"),
            "text": str(item.get("text") or "")[:240],
            "score": item.get("score"),
        })
    return {
        "ok": True,
        "host": client.host,
        "kb": _kb_name(args),
        "result_status": health.get("result_status") or "",
        "index_freshness": payload.get("index_freshness") or "ready",
        "degradations": codes,
        "hits": hits,
    }


def _remote_documents(client: RemoteClient, kb: str) -> dict[str, dict]:
    try:
        payload = client.call("GET", "/api/v1/tools/documents", params={
            "collection": kb, "include_deleted": "false",
        })
    except CliError as exc:
        if exc.code != "not_found":
            raise
        client.call("POST", "/api/v1/tools/collections", body={"name": kb, "description": ""})
        payload = {"documents": []}
    rows = payload.get("documents") if isinstance(payload, dict) else []
    return {str(item.get("external_id")): item for item in rows or [] if item.get("external_id")}


def _sync(client: RemoteClient, record: dict, args) -> dict[str, Any]:
    if args.pull and args.prune:
        raise CliError("invalid_argument", "Pull and prune are separate commands.")
    if args.prune and not args.yes and not args.dry_run:
        raise CliError("invalid_argument", "Pruning deleted files requires --yes.")
    kb = _kb_name(args)
    root = Path(args.path).expanduser().resolve()
    present = _scan(root)
    manifest_file = _manifest_path(record, kb)
    manifest = _load_manifest(manifest_file)
    if manifest.get("root") and Path(manifest["root"]).resolve() != root:
        raise CliError("conflict", "This knowledge base is already synced from a different directory.")
    counts = {
        "updated": 0, "skipped": 0, "renamed": 0, "pruned": 0,
        "conflicts": 0, "uploaded_bytes": 0, "errors": [],
    }
    files = dict(manifest.get("files") or {})
    digests: dict[str, str] = {}
    for relative, path in present.items():
        if path.stat().st_size > _MAX_BYTES:
            counts["errors"].append(f"{relative} is larger than 100 MiB.")
            continue
        digests[relative] = file_source_digest(path.read_bytes(), path.suffix)
    remote = _remote_documents(client, kb)
    if args.pull:
        _pull_remote(client, kb, present, files, digests, remote, counts, args.dry_run)
    else:
        _push_remote(client, kb, present, files, digests, remote, counts, args)
    if counts["conflicts"]:
        raise CliError("conflict", "Both sides changed a file. The remote copy was left as it was.")
    if not args.dry_run:
        manifest["root"] = str(root)
        manifest["files"] = files
        _save_manifest(manifest_file, manifest)
    if counts["errors"]:
        raise CliError("partial", f"{len(counts['errors'])} file(s) failed. {counts['errors'][0]}")
    return {
        "ok": True, "host": client.host, "kb": kb,
        **{key: value for key, value in counts.items() if key != "errors"},
        "errors": [],
    }


def _changed(recorded: dict, local_digest: str, remote_doc: dict | None) -> tuple[bool, bool]:
    base = str(recorded.get("digest") or "")
    remote_digest = str((remote_doc or {}).get("source_digest") or "")
    remote_version = int((remote_doc or {}).get("version") or 0)
    recorded_version = int(recorded.get("version") or 0)
    local_changed = bool(base) and local_digest != base
    remote_changed = bool(remote_doc) and (
        (bool(remote_digest) and remote_digest not in {base, local_digest})
        or (recorded_version and remote_version > recorded_version and remote_digest != local_digest)
    )
    return local_changed, remote_changed


def _push_remote(client, kb, present, files, digests, remote, counts, args) -> None:
    planned: list[tuple[str, str]] = []
    for relative, digest in digests.items():
        recorded = files.get(relative) or {}
        remote_doc = remote.get(relative)
        local_changed, remote_changed = _changed(recorded, digest, remote_doc)
        if local_changed and remote_changed:
            counts["conflicts"] += 1
            continue
        remote_digest = str((remote_doc or {}).get("source_digest") or "")
        same_digest = remote_digest and remote_digest in {digest, str(recorded.get("digest") or "")}
        same_version = int((remote_doc or {}).get("version") or 0) == int(recorded.get("version") or 0)
        if remote_doc and not local_changed and (same_digest or (recorded and same_version)):
            counts["skipped"] += 1
            continue
        suffix = Path(relative).suffix.lower().lstrip(".")
        if suffix not in _TEXT_FORMATS:
            counts["errors"].append(f"{relative} is not a text file the remote sync can upload.")
            continue
        planned.append((relative, digest))
    if counts["conflicts"]:
        return
    for relative, digest in planned:
        text = (present[relative]).read_text(encoding="utf-8")
        if args.dry_run:
            counts["updated"] += 1
            counts["uploaded_bytes"] += len(text.encode("utf-8"))
            continue
        receipt = client.call("POST", "/api/v1/tools/ingest-text", body={
            "collection": kb,
            "external_id": relative,
            "content": text,
            "source_format": Path(relative).suffix.lower().lstrip(".") or "md",
            "source_digest": digest,
        })
        files[relative] = {
            "digest": digest,
            "lineage_id": receipt.get("lineage_id"),
            "version": receipt.get("version"),
        }
        counts["updated"] += 1
        counts["uploaded_bytes"] += len(text.encode("utf-8"))
    if args.prune:
        for relative in [item for item in list(files) if item not in present]:
            if args.dry_run:
                counts["pruned"] += 1
                continue
            client.call("DELETE", "/api/v1/tools/documents", params={
                "collection": kb, "external_id": relative, "hard_delete": "false",
            })
            files.pop(relative, None)
            counts["pruned"] += 1


def _pull_remote(client, kb, present, files, digests, remote, counts, dry_run: bool) -> None:
    writes: list[tuple[str, Path, bool]] = []
    for relative, recorded in list(files.items()):
        path = present.get(relative)
        remote_doc = remote.get(relative)
        local = digests.get(relative, "")
        if path is None or remote_doc is None:
            counts["errors"].append(f"{relative} is missing on one side. Pull does not create or delete files.")
            continue
        local_changed, remote_changed = _changed(recorded, local, remote_doc)
        if local_changed and remote_changed:
            counts["conflicts"] += 1
            continue
        remote_digest = str(remote_doc.get("source_digest") or "")
        if remote_digest == local or (not remote_changed and local == recorded.get("digest")):
            counts["skipped"] += 1
            continue
        binary = Path(relative).suffix.lower().lstrip(".") not in _TEXT_FORMATS
        if binary and not remote_doc.get("has_source_blob"):
            counts["errors"].append(f"{relative} has no stored original file.")
            continue
        writes.append((relative, path, binary))
    if counts["conflicts"]:
        return
    for relative, path, binary in writes:
        if dry_run:
            counts["updated"] += 1
            continue
        if binary:
            payload = client.get_bytes("/api/v1/tools/source", params={
                "collection": kb, "external_id": relative,
            })
            version = (remote.get(relative) or {}).get("version")
            lineage_id = (remote.get(relative) or {}).get("lineage_id")
        else:
            content = client.call("GET", "/api/v1/tools/document", params={
                "collection": kb, "external_id": relative,
            })
            payload = str(content.get("content") or "").encode("utf-8")
            version = content.get("version")
            lineage_id = content.get("lineage_id")
        temporary = path.with_suffix(path.suffix + ".deltarag-tmp")
        temporary.write_bytes(payload)
        temporary.replace(path)
        written = file_source_digest(path.read_bytes(), path.suffix)
        files[relative] = {
            **(files.get(relative) or {}),
            "digest": written,
            "version": version,
            "lineage_id": lineage_id or (files.get(relative) or {}).get("lineage_id"),
        }
        counts["updated"] += 1
