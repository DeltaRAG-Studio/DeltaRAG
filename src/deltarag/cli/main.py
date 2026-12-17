"""Phase-1 commands: context, whoami, doctor, serve, and version."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import platform
import sqlite3
import sys
import urllib.error
import urllib.request
from typing import Any

from deltarag import __version__
from deltarag.cli.context import (
    OFFICIAL_CLOUD_HOST,
    data_dir,
    database_path,
    home_root,
    load_store,
    public_record,
    resolve,
    save_store,
    validate_name,
    validate_remote_host,
)
from deltarag.cli.errors import CliError
from deltarag.cli.http import build_request
from deltarag.storage.migrations import LATEST_SCHEMA_VERSION


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        raise CliError("invalid_argument", message)


def _parser() -> _Parser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--context", default="")
    common.add_argument("--host", dest="remote_host", default="")
    common.add_argument("--allow-version-skew", action="store_true")
    common.add_argument("--json", action="store_true")
    common.add_argument("--quiet", action="store_true")

    flags = argparse.ArgumentParser(add_help=False)
    flags.add_argument("--context", default=argparse.SUPPRESS)
    flags.add_argument("--json", action="store_true", default=argparse.SUPPRESS)
    flags.add_argument("--quiet", action="store_true", default=argparse.SUPPRESS)
    remote = argparse.ArgumentParser(add_help=False, parents=[flags])
    remote.add_argument("--host", dest="remote_host", default=argparse.SUPPRESS)

    parser = _Parser(
        prog="deltarag",
        parents=[common],
        description="DeltaRAG command line.",
        epilog="deltarag -v prints this client version. deltarag man <command> prints one command.",
    )
    parser.set_defaults(command="")
    commands = parser.add_subparsers(dest="command", parser_class=_Parser)

    context = commands.add_parser("context", parents=[flags], help="List and switch local or remote contexts.")
    actions = context.add_subparsers(dest="context_command", required=True, parser_class=_Parser)
    actions.add_parser("list", parents=[flags])
    use = actions.add_parser("use", parents=[flags])
    use.add_argument("name")
    show = actions.add_parser("show", parents=[flags])
    show.add_argument("name", nargs="?")
    create = actions.add_parser("create", parents=[flags])
    create.add_argument("name")
    create.add_argument("--home", default="")
    create.add_argument("--host", dest="create_host", default="")
    delete = actions.add_parser("delete", parents=[flags])
    delete.add_argument("name")
    delete.add_argument("--delete-data", action="store_true")
    delete.add_argument("--yes", action="store_true")

    commands.add_parser("whoami", parents=[remote], help="Show the current context and key prefix.")
    login = commands.add_parser("login", parents=[remote], help="Sign in to the official cloud or a --host.")
    login.add_argument("--api-key", default="")
    login.add_argument(
        "--device", action="store_true",
        help="Sign in with a device code when the browser cannot call back to this machine.",
    )
    commands.add_parser("logout", parents=[remote], help="Forget the saved key and revoke it when the server answers.")
    _add_library_commands(commands, flags)
    commands.add_parser("doctor", parents=[remote], help="Check the local home or the remote health endpoint.")
    mcp = commands.add_parser("mcp", parents=[flags], help="Serve the local MCP endpoint.")
    mcp.add_argument("--print-config", action="store_true")
    commands.add_parser("version", parents=[remote], help="Print the client version and the remote version.")
    manual = commands.add_parser("man", parents=[flags], help="Show this manual.")
    manual.add_argument("topic", nargs="*")
    guide = commands.add_parser("help", parents=[flags], help="Show this manual.")
    guide.add_argument("topic", nargs="*")
    evaluated = commands.add_parser("eval", parents=[remote], help="Score a local corpus and write a receipt.")
    evaluated.add_argument("corpus")
    evaluated.add_argument("questions")
    evaluated.add_argument("--output", default="deltarag-eval.json")
    evaluated.add_argument("--keep-home", default="")
    evaluated.add_argument("--keep-collection", default="")
    evaluated.add_argument("--top-k", type=int, default=5)
    evaluated.add_argument("--seed", default="")
    serve = commands.add_parser("serve", parents=[flags], help="Start local Studio.")
    serve.add_argument("--host", dest="listen_host", default="", help="Local listen address.")
    serve.add_argument(
        "--port", "-p", type=int, default=0,
        help="Local listen port. Overrides the config file.",
    )
    serve.add_argument("--no-browser", action="store_true")
    serve.add_argument("--home", default="")
    return parser


def _add_library_commands(commands: argparse._SubParsersAction, flags: argparse.ArgumentParser) -> None:
    kb = commands.add_parser("kb", parents=[flags], help="Create and list knowledge bases.")
    kb_actions = kb.add_subparsers(dest="library_command", required=True, parser_class=_Parser)
    kb_actions.add_parser("list", parents=[flags])
    created = kb_actions.add_parser("create", parents=[flags])
    created.add_argument("name")
    created.add_argument("--description", default="")
    fetched = kb_actions.add_parser("get", parents=[flags])
    fetched.add_argument("name")
    updated = kb_actions.add_parser("update", parents=[flags])
    updated.add_argument("name")
    updated.add_argument("--description", default=None)
    updated.add_argument("--rename", default="")
    deleted = kb_actions.add_parser("delete", parents=[flags])
    deleted.add_argument("name")
    deleted.add_argument("--yes", action="store_true")

    doc = commands.add_parser("doc", parents=[flags], help="Read and write documents.")
    doc_scope = argparse.ArgumentParser(add_help=False)
    doc_scope.add_argument("--kb", default="")
    doc_parents = [flags, doc_scope]
    doc_actions = doc.add_subparsers(dest="library_command", required=True, parser_class=_Parser)
    listed = doc_actions.add_parser("list", parents=doc_parents)
    listed.add_argument("--include-deleted", action="store_true")
    listed.add_argument("--limit", type=int, default=100)
    listed.add_argument("--offset", type=int, default=0)
    got = doc_actions.add_parser("get", parents=doc_parents)
    got.add_argument("external_id")
    got.add_argument("--version", type=int, default=0)
    added = doc_actions.add_parser("add", parents=doc_parents)
    added.add_argument("file")
    added.add_argument("--external-id", default="")
    added.add_argument("--upsert", action="store_true")
    changed = doc_actions.add_parser("update", parents=doc_parents)
    changed.add_argument("external_id")
    changed.add_argument("--file", default="")
    changed.add_argument("--text", default="")
    changed.add_argument("--expect-version", type=int, default=0)
    removed = doc_actions.add_parser("delete", parents=doc_parents)
    removed.add_argument("external_id")
    removed.add_argument("--purge", action="store_true")
    removed.add_argument("--yes", action="store_true")
    history = doc_actions.add_parser("history", parents=doc_parents)
    history.add_argument("external_id")
    compared = doc_actions.add_parser("diff", parents=doc_parents)
    compared.add_argument("external_id")
    compared.add_argument("--from", dest="from_version", type=int, default=None)
    compared.add_argument("--to", dest="to_version", type=int, default=None)
    restored = doc_actions.add_parser("restore", parents=doc_parents)
    restored.add_argument("external_id")
    restored.add_argument("--version", type=int, required=True)
    restored.add_argument("--yes", action="store_true")

    search = commands.add_parser("search", parents=[flags], help="Search the current context.")
    search.add_argument("query")
    search.add_argument("--kb", default="")
    search.add_argument("--top-k", type=int, default=5)
    search.add_argument("--version", type=int, default=0)
    search.add_argument("--lineage", default="")
    search.add_argument("--at-time", default="")
    search.add_argument("--as-known-at", default="")

    sync = commands.add_parser("sync", parents=[flags], help="Sync a directory with a knowledge base.")
    sync.add_argument("path", nargs="?", default=".")
    sync.add_argument("--kb", default="")
    sync.add_argument("--prune", action="store_true")
    sync.add_argument("--pull", action="store_true")
    sync.add_argument("--dry-run", action="store_true")
    sync.add_argument("--yes", action="store_true")


def _emit(payload: dict[str, Any], *, as_json: bool, quiet: bool) -> int:
    if as_json:
        sys.stdout.write(json.dumps(payload) + "\n")
    elif not quiet:
        sys.stdout.write(_human(payload) + "\n")
    return 0


def _human(payload: dict[str, Any]) -> str:
    if "version" in payload and "metrics" not in payload:
        lines = [str(payload["version"])]
        if payload.get("server_version"):
            state = "compatible" if payload.get("compatible") else "different"
            lines.append(f"server {payload['server_version']} ({state})")
        if set(payload) <= {
            "ok", "version", "python", "platform", "storage_backend", "server_version", "compatible",
        }:
            return "\n".join(lines)
    if "contexts" in payload:
        lines = []
        for item in payload["contexts"]:
            mark = "*" if item["current"] else " "
            detail = item.get("host") or item.get("data_dir", "")
            lines.append(f"{mark} {item['name']}  {item['kind']}  {detail}")
        return "\n".join(lines)
    if "context" in payload and isinstance(payload["context"], dict):
        item = payload["context"]
        lines = [f"{key}: {value}" for key, value in item.items()]
        return "\n".join(lines)
    lines = []
    for key, value in payload.items():
        if key == "ok":
            continue
        rendered = json.dumps(value, ensure_ascii=False) if isinstance(value, (dict, list)) else value
        lines.append(f"{key}: {rendered}")
    return "\n".join(lines)


def _fail(exc: CliError, *, as_json: bool) -> int:
    sys.stderr.write(f"error: {exc.code}: {exc.message}\n")
    if as_json:
        body = {"ok": False, "error": {"code": exc.code, "message": exc.message}}
        sys.stdout.write(json.dumps(body) + "\n")
    return exc.exit_code


def _local_profile() -> dict[str, str]:
    from deltarag.config import load_config

    cfg = load_config(apply_demo_lockdown=False)
    return {
        "parser": cfg.parser.backend,
        "embedding_provider": cfg.models.embedding.provider,
        "embedding_model": cfg.models.embedding.model,
    }


def _remote_health(host: str) -> dict[str, Any]:
    url = host.rstrip("/") + "/api/v1/system/health"
    try:
        with urllib.request.urlopen(build_request(url, method="GET"), timeout=5) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except (OSError, urllib.error.URLError, json.JSONDecodeError, TimeoutError) as exc:
        raise CliError("unavailable", "The remote service did not answer /api/v1/system/health.") from exc
    if not isinstance(payload, dict) or not str(payload.get("version") or ""):
        raise CliError("incompatible", "The remote health response has no version.")
    return {"status": payload.get("status", ""), "version": payload["version"]}


def _remote_api_key(host: str) -> str:
    from deltarag.cli.credentials import load_key

    env_key = os.environ.get("DELTARAG_API_KEY", "").strip()
    return env_key or load_key(host)


def _key_prefix(key: str = "") -> str:
    if len(key) < 8:
        return ""
    return key[:4] + "…"


def _whoami(name: str, record: dict) -> dict[str, Any]:
    if record["kind"] == "remote":
        health = _remote_health(str(record["host"]))
        key = _remote_api_key(str(record["host"]))
        return {
            "ok": True,
            "context": name,
            "kind": "remote",
            "host": record["host"],
            "server_version": health["version"],
            "authenticated": bool(_key_prefix(key)),
            "key_prefix": _key_prefix(key),
        }
    profile = _local_profile()
    payload = {
        "ok": True,
        "context": name or "local",
        "kind": "local",
        "data_dir": str(data_dir(record)),
        "version": __version__,
        **profile,
    }
    cloud_key = _remote_api_key(OFFICIAL_CLOUD_HOST)
    if cloud_key:
        payload["cloud_host"] = OFFICIAL_CLOUD_HOST
        payload["cloud_key_prefix"] = _key_prefix(cloud_key)
    return payload


def _schema_version(path) -> int:
    if not path.is_file():
        raise CliError("invalid_argument", "The local database has not been created. Run deltarag serve once.")
    try:
        connection = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
        try:
            row = connection.execute("SELECT MAX(version) FROM schema_migrations").fetchone()
        finally:
            connection.close()
    except sqlite3.Error as exc:
        raise CliError("invalid_argument", "The local database has no migration history.") from exc
    version = int(row[0] or 0) if row else 0
    if version > LATEST_SCHEMA_VERSION:
        raise CliError(
            "incompatible",
            f"The local database schema is {version}; this package expects {LATEST_SCHEMA_VERSION}.",
        )
    if version != LATEST_SCHEMA_VERSION:
        raise CliError(
            "invalid_argument",
            f"The local database schema is {version}; this package expects {LATEST_SCHEMA_VERSION}. Run deltarag serve once.",
        )
    return version


def _doctor(name: str, record: dict) -> dict[str, Any]:
    root = home_root()
    writable = os.access(root if root.exists() else root.parent, os.W_OK)
    if not writable:
        raise CliError("invalid_argument", "The DeltaRAG home directory is not writable.")
    from deltarag.config import discover_config_file
    from deltarag.interfaces.api import resolve_studio_dist

    found = discover_config_file()
    report: dict[str, Any] = {
        "ok": True,
        "version": __version__,
        "python": sys.version.split()[0],
        "context": name or "local",
        "kind": record["kind"],
        "home_writable": True,
        "studio": resolve_studio_dist() is not None,
        "config_file": str(found) if found else "",
    }
    if record["kind"] == "local":
        profile = _local_profile()
        report.update(profile)
        report["data_dir"] = str(data_dir(record))
        report["schema_version"] = _schema_version(database_path(record))
        report["schema_expected"] = LATEST_SCHEMA_VERSION
        report["warnings"] = _local_warnings(record)
    else:
        report["host"] = record["host"]
        report["remote"] = _remote_health(str(record["host"]))
        report["warnings"] = _credential_warnings()
    return report


def _credential_warnings() -> list[str]:
    from deltarag.cli.credentials import credential_file_mode, keychain_available, using_file_store

    warnings: list[str] = []
    if using_file_store() and not keychain_available():
        warnings.append("API keys are stored in a local file because the system keychain is unavailable.")
    elif using_file_store():
        warnings.append("A local credential file is present. The system keychain is checked first.")
    mode = credential_file_mode()
    if mode is not None and mode & 0o077:
        warnings.append("The credential file is readable by users other than the owner.")
    return warnings


def _local_warnings(record: dict) -> list[str]:
    root = data_dir(record)
    warnings = [
        "deltarag serve is for this machine. Publishing its port, including an SSH tunnel, exposes the local owner.",
        *_credential_warnings(),
    ]
    sync_dir = root / "sync"
    git_dir = root / "git" / "default"
    if sync_dir.is_dir():
        for manifest in sorted(sync_dir.glob("*.json")):
            if (git_dir / f"{manifest.stem}.git" / "HEAD").is_file():
                warnings.append(
                    f"{manifest.stem} has both a directory sync and a Git mirror. They are not merged."
                )
    if database_path(record).is_file():
        warnings.append(
            "Back up this home while no command is writing, or use SQLite's online backup API."
        )
    pid_file = root / "serve.pid"
    if pid_file.is_file():
        try:
            other = int(pid_file.read_text(encoding="utf-8").strip())
        except ValueError:
            other = 0
        if other and other != os.getpid():
            try:
                os.kill(other, 0)
            except OSError:
                other = 0
            if other:
                warnings.append("Another process is serving this database.")
    return warnings


def _create(args: argparse.Namespace) -> dict[str, Any]:
    name = validate_name(args.name)
    home = args.home.strip()
    host = args.create_host.strip()
    if bool(home) == bool(host):
        raise CliError("invalid_argument", "Pass either --home or --host.")
    store = load_store()
    if name in store["contexts"]:
        raise CliError("conflict", f"Context {name} already exists.")
    if host:
        store["contexts"][name] = {"kind": "remote", "host": validate_remote_host(host)}
    else:
        path = data_dir({"home": home}).resolve()
        store["contexts"][name] = {"kind": "local", "home": str(path)}
    save_store(store)
    return {"ok": True, "context": public_record(name, store["contexts"][name], current=store["current"])}


def _delete(args: argparse.Namespace) -> dict[str, Any]:
    name = validate_name(args.name)
    if name == "local":
        raise CliError("invalid_argument", "The local context cannot be deleted.")
    store = load_store()
    record = store["contexts"].get(name)
    if not isinstance(record, dict):
        raise CliError("not_found", f"Context {name} does not exist.")
    if args.delete_data and not args.yes:
        raise CliError("invalid_argument", "Deleting context data requires --yes.")
    if args.delete_data:
        if record.get("kind") != "local":
            raise CliError("invalid_argument", "A remote context has no local data to delete.")
        target = data_dir(record).resolve()
        root = home_root().resolve()
        if target == root or root.is_relative_to(target):
            raise CliError("invalid_argument", "Refusing to delete the directory that stores contexts.")
        if target.exists():
            import shutil

            shutil.rmtree(target)
    del store["contexts"][name]
    if store["current"] == name:
        store["current"] = "local"
    save_store(store)
    return {"ok": True, "deleted": name, "current": store["current"]}


def _context(args: argparse.Namespace) -> dict[str, Any]:
    action = args.context_command
    store = load_store()
    if action == "list":
        items = [
            public_record(name, record, current=store["current"])
            for name, record in store["contexts"].items()
            if isinstance(record, dict)
        ]
        return {"ok": True, "current": store["current"], "contexts": items}
    if action == "show":
        name = args.name or store["current"]
        record = store["contexts"].get(name)
        if not isinstance(record, dict):
            raise CliError("not_found", f"Context {name} does not exist.")
        return {"ok": True, "context": public_record(name, record, current=store["current"])}
    if action == "use":
        validate_name(args.name)
        if args.name not in store["contexts"]:
            raise CliError("not_found", f"Context {args.name} does not exist.")
        store["current"] = args.name
        save_store(store)
        return {"ok": True, "current": args.name}
    if action == "create":
        return _create(args)
    if action == "delete":
        return _delete(args)
    raise CliError("invalid_argument", "Unknown context command.")


def _version_report(args: argparse.Namespace) -> dict[str, Any]:
    from deltarag.cli.credentials import login_host
    from deltarag.cli.versioning import versions_compatible

    payload: dict[str, Any] = {"ok": True, "version": __version__}
    if args.json:
        payload["python"] = sys.version.split()[0]
        payload["platform"] = platform.platform()
        payload["storage_backend"] = _storage_capability()
    host = getattr(args, "remote_host", "") or ""
    if host:
        normalized = login_host(host)
        health = _remote_health(normalized)
        payload["server_version"] = health["version"]
        payload["compatible"] = versions_compatible(__version__, health["version"])
    return payload


def _storage_capability() -> str:
    from deltarag.config import load_config

    try:
        return load_config(apply_demo_lockdown=False).storage.backend
    except (OSError, ValueError):
        return "sqlite"


def _login_host(record: dict) -> str:
    """Official cloud unless this command names a remote context or --host."""
    from deltarag.cli.credentials import login_host

    if record.get("kind") == "remote":
        return login_host(str(record["host"]))
    return OFFICIAL_CLOUD_HOST


def _login(name: str, record: dict, args: argparse.Namespace) -> dict[str, Any]:
    from deltarag.cli.credentials import save_key
    from deltarag.engine.api_keys import looks_like_api_key

    host = _login_host(record)
    context_name = name if record.get("kind") == "remote" else ""
    key = (args.api_key or os.environ.get("DELTARAG_API_KEY") or "").strip()
    if not key:
        if args.device:
            from deltarag.cli.oauth import device_login

            return device_login(host)
        if not sys.stdin.isatty():
            raise CliError(
                "invalid_argument",
                "Browser login needs a terminal. Pass --api-key or --device, or set DELTARAG_API_KEY.",
            )
        from deltarag.cli.oauth import browser_login

        return browser_login(host)
    if not looks_like_api_key(key):
        raise CliError("invalid_argument", "An API key starts with dr_.")
    _remote_health(host)
    save_key(host, key)
    return {"ok": True, "context": context_name, "host": host, "key_prefix": _key_prefix(key)}


def _logout(record: dict) -> dict[str, Any]:
    from deltarag.cli.credentials import delete_key

    host = _login_host(record)
    from deltarag.cli.credentials import load_key

    key = os.environ.get("DELTARAG_API_KEY", "").strip() or load_key(host)
    server_revoked = _revoke_remote(host, key) if key else False
    delete_key(host)
    return {"ok": True, "host": host, "server_revoked": server_revoked}


def _revoke_remote(host: str, key: str) -> bool:
    from deltarag.cli.remote import RemoteClient

    try:
        RemoteClient(host, key).call("POST", "/api/v1/oauth/cli/revoke")
    except CliError as exc:
        if exc.code in {"unauthorized", "not_found", "unavailable"}:
            return False
        raise
    return True


def _mcp_config(record: dict) -> dict[str, Any]:
    if record["kind"] == "remote":
        return {
            "ok": True,
            "transport": "http",
            "url": str(record["host"]).rstrip("/") + "/mcp",
            "note": (
                "Set DELTARAG_API_KEY in the client from the saved credential. "
                "This output does not include the key."
            ),
        }
    return {"ok": True, "transport": "stdio", "command": "deltarag", "args": ["mcp"]}


def _serve(args: argparse.Namespace) -> int:
    if getattr(args, "remote_host", ""):
        raise CliError("invalid_argument", "serve starts the local process. Use serve --host as the listen address.")
    store = load_store()
    chosen = args.context or os.environ.get("DELTARAG_CONTEXT", "") or store["current"]
    record = store["contexts"].get(chosen)
    if not isinstance(record, dict):
        raise CliError("not_found", f"Context {chosen} does not exist.")
    if record.get("kind") == "remote":
        raise CliError("invalid_argument", "The current context is remote. Switch to a local context before serve.")
    from deltarag.quickstart import serve_process

    serve_process(
        listen_host=args.listen_host, port=args.port, no_browser=args.no_browser, home=args.home,
    )
    return 0


def _child_parser(parser: argparse.ArgumentParser, name: str) -> argparse.ArgumentParser | None:
    if parser._subparsers is None:
        return None
    for action in parser._subparsers._group_actions:
        found = action.choices.get(name) if isinstance(action, argparse._SubParsersAction) else None
        if isinstance(found, argparse.ArgumentParser):
            return found
    return None


def _manual(parser: argparse.ArgumentParser, topic: list[str]) -> str:
    current = parser
    for name in topic:
        found = _child_parser(current, name)
        if found is None:
            raise CliError("invalid_argument", f"Unknown command {name}.")
        current = found
    return current.format_help()


def _version_only(argv: list[str]) -> bool:
    if not argv or not any(item in {"-v", "-V", "--version"} for item in argv):
        return False
    return all(item in {"-v", "-V", "--version", "--json", "--quiet"} for item in argv)


def main(argv: list[str] | None = None) -> int:
    parser = _parser()
    try:
        raw = list(sys.argv[1:] if argv is None else argv)
        if _version_only(raw):
            payload = {"ok": True, "version": __version__}
            return _emit(payload, as_json="--json" in raw, quiet="--quiet" in raw)
        args = parser.parse_args(raw)
        if not args.command:
            raise CliError("invalid_argument", "Choose a command. `deltarag` with no arguments starts local Studio.")
        as_json = bool(getattr(args, "json", False))
        quiet = bool(getattr(args, "quiet", False))
        if args.command in {"man", "help"}:
            text = _manual(parser, list(getattr(args, "topic", []) or []))
            if as_json:
                return _emit({"ok": True, "manual": text}, as_json=True, quiet=quiet)
            sys.stdout.write(text if text.endswith("\n") else text + "\n")
            return 0
        if args.command == "version":
            return _emit(_version_report(args), as_json=as_json, quiet=quiet)
        if args.command == "context":
            return _emit(_context(args), as_json=as_json, quiet=quiet)
        if args.command == "serve":
            return _serve(args)
        if args.command == "mcp" and getattr(args, "print_config", False):
            _name, record = resolve(getattr(args, "context", ""), getattr(args, "remote_host", ""))
            return _emit(_mcp_config(record), as_json=as_json, quiet=quiet)
        if args.command == "mcp":
            os.environ.pop("DELTARAG_API_KEY", None)
            _name, record = resolve(getattr(args, "context", ""), getattr(args, "remote_host", ""))
            if record["kind"] == "remote":
                raise CliError(
                    "invalid_argument",
                    "Local MCP reads this machine. Point the client at the instance /mcp URL for a remote workspace.",
                )
            from deltarag.cli.context import pin_local_storage

            pin_local_storage(record)
            os.environ["DELTARAG_LOOPBACK_OWNER"] = "1"
            from deltarag.interfaces.mcp_server import main as mcp_main

            mcp_main()
            return 0
        name, record = resolve(getattr(args, "context", ""), getattr(args, "remote_host", ""))
        if args.command in {"kb", "doc", "search", "sync"}:
            if record["kind"] == "remote":
                from deltarag.cli.remote import run_remote

                return _emit(run_remote(record, args), as_json=as_json, quiet=quiet)
            from deltarag.cli.library import run

            return _emit(asyncio.run(run(record, args)), as_json=as_json, quiet=quiet)
        if args.command == "eval":
            if record.get("kind") == "remote" and not getattr(args, "remote_host", ""):
                raise CliError(
                    "invalid_argument",
                    "eval needs an explicit --host. The current remote context is not used.",
                )
            from deltarag.cli.eval import run_eval

            return _emit(run_eval(record, args), as_json=as_json, quiet=quiet)
        if args.command == "login":
            return _emit(_login(name, record, args), as_json=as_json, quiet=quiet)
        if args.command == "logout":
            return _emit(_logout(record), as_json=as_json, quiet=quiet)
        if args.command == "whoami":
            return _emit(_whoami(name, record), as_json=as_json, quiet=quiet)
        if args.command == "doctor":
            return _emit(_doctor(name, record), as_json=as_json, quiet=quiet)
        raise CliError("invalid_argument", f"Unknown command {args.command}.")
    except CliError as exc:
        as_json = bool(getattr(args, "json", False)) if "args" in locals() else False
        return _fail(exc, as_json=as_json)
    except SystemExit as exc:
        code = exc.code
        if code in {None, 0}:
            return 0
        if isinstance(code, int):
            return code
        sys.stderr.write(f"error: invalid_argument: {code}\n")
        return 1
