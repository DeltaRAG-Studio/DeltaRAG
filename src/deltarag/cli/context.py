"""Named local and remote contexts stored under DELTARAG_HOME."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from urllib.parse import urlsplit

from deltarag.cli.errors import CliError

_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,31}")
OFFICIAL_CLOUD_HOST = "https://app.deltarag.org"


def home_root() -> Path:
    return Path(os.environ.get("DELTARAG_HOME", Path.home() / ".deltarag")).expanduser()


def contexts_path() -> Path:
    return home_root() / "contexts.json"


def _blank() -> dict:
    return {"current": "local", "contexts": {"local": {"kind": "local", "home": ""}}}


def load_store() -> dict:
    path = contexts_path()
    if not path.is_file():
        return _blank()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise CliError("invalid_argument", "The context file could not be read.") from exc
    if not isinstance(raw, dict) or not isinstance(raw.get("contexts"), dict):
        raise CliError("invalid_argument", "The context file is not a context map.")
    contexts = raw["contexts"]
    contexts.setdefault("local", {"kind": "local", "home": ""})
    current = raw.get("current") or "local"
    if current not in contexts:
        current = "local"
    return {"current": current, "contexts": contexts}


def save_store(store: dict) -> None:
    path = contexts_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(store, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def validate_name(name: str) -> str:
    if not _NAME.fullmatch(name):
        raise CliError(
            "invalid_argument",
            "A context name starts with a letter and uses up to 32 letters, digits, _ or -.",
        )
    return name


def validate_remote_host(host: str) -> str:
    parsed = urlsplit(host.strip())
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
    ):
        raise CliError("invalid_argument", "A remote host must be an http(s) URL without credentials.")
    path = parsed.path.rstrip("/")
    return f"{parsed.scheme}://{parsed.netloc}{path}"


def data_dir(record: dict) -> Path:
    home = str(record.get("home") or "")
    if home:
        return Path(home).expanduser()
    return home_root()


def database_path(record: dict) -> Path:
    if not str(record.get("home") or "") and os.environ.get("DELTARAG_SQLITE_PATH"):
        return Path(os.environ["DELTARAG_SQLITE_PATH"]).expanduser()
    return data_dir(record) / "deltarag.db"


def pin_local_storage(record: dict) -> None:
    """Point this process at the context database when it is not using a project config."""
    explicit = os.getenv("DELTARAG_CONFIG")
    configured = Path(explicit).expanduser().is_file() if explicit else Path("deltarag.yaml").is_file()
    if record.get("home") or not configured:
        root = data_dir(record)
        root.mkdir(parents=True, exist_ok=True)
        (root / "blobs").mkdir(exist_ok=True)
        os.environ["DELTARAG_SQLITE_PATH"] = str(database_path(record))
        os.environ["DELTARAG_CAS_DIR"] = str(root / "blobs")
        os.environ["DELTARAG_STORAGE_BACKEND"] = "sqlite"
        os.environ["DELTARAG_CONFIG"] = str(root / "absent.yaml")


def resolve(name: str = "", host: str = "") -> tuple[str, dict]:
    """Pick a context. --host is one-shot and is not written to the context file."""
    if host and name:
        raise CliError("invalid_argument", "Pass either --host or --context.")
    if host:
        return "", {"kind": "remote", "host": validate_remote_host(host)}
    store = load_store()
    chosen = name or os.environ.get("DELTARAG_CONTEXT", "") or store["current"]
    record = store["contexts"].get(chosen)
    if not isinstance(record, dict) or record.get("kind") not in {"local", "remote"}:
        raise CliError("not_found", f"Context {chosen} does not exist.")
    if os.environ.get("DELTARAG_API_KEY") and record["kind"] != "remote":
        raise CliError("invalid_argument", "DELTARAG_API_KEY needs --host or a remote context.")
    return chosen, record


def public_record(name: str, record: dict, *, current: str) -> dict:
    view = {"name": name, "kind": record["kind"], "current": name == current}
    if record["kind"] == "remote":
        view["host"] = record.get("host", "")
    else:
        view["data_dir"] = str(data_dir(record))
    return view
