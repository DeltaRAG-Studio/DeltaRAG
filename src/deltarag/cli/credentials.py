"""Remote API keys for the CLI.

The system keychain is preferred. When it is unavailable, the key is written to
``credentials/keys.json`` with mode 0600. The context file never stores a key.
"""

from __future__ import annotations

import contextlib
import json
import os
from pathlib import Path
from urllib.parse import urlsplit

from deltarag.cli.context import home_root, validate_remote_host
from deltarag.cli.errors import CliError

_SERVICE = "deltarag-cli"


def login_host(host: str) -> str:
    """HTTPS is required. Loopback may use http so a local instance can sign in."""
    normalized = validate_remote_host(host)
    parsed = urlsplit(normalized)
    loopback = parsed.hostname in {"127.0.0.1", "localhost", "::1"}
    if parsed.scheme != "https" and not loopback:
        raise CliError("invalid_argument", "A remote host must use https. Loopback may use http.")
    return normalized


def credential_path() -> Path:
    return home_root() / "credentials" / "keys.json"


def _keychain():
    if os.environ.get("PYTEST_CURRENT_TEST") or os.environ.get("DELTARAG_CREDENTIAL_STORE") == "file":
        return None
    try:
        import keyring
    except ImportError:
        return None
    try:
        ring = keyring.get_keyring()
    except Exception:
        return None
    if getattr(ring, "priority", 0) <= 0:
        return None
    return keyring


def _read_file() -> dict:
    path = credential_path()
    if not path.is_file():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return raw if isinstance(raw, dict) else {}


def _write_file(data: dict) -> None:
    path = credential_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".json.tmp")
    blob = (json.dumps(data) + "\n").encode("utf-8")
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(descriptor, blob)
    finally:
        os.close(descriptor)
    os.chmod(temporary, 0o600)
    os.replace(temporary, path)
    os.chmod(path, 0o600)


def using_file_store() -> bool:
    return credential_path().is_file()


def keychain_available() -> bool:
    return _keychain() is not None


def credential_file_mode() -> int | None:
    path = credential_path()
    if not path.is_file():
        return None
    return path.stat().st_mode & 0o777


def load_key(host: str) -> str:
    ring = _keychain()
    if ring is not None:
        try:
            stored = ring.get_password(_SERVICE, host)
        except Exception:
            stored = None
        if stored:
            return stored
    entry = _read_file().get(host)
    if isinstance(entry, dict):
        return str(entry.get("api_key") or "")
    return ""


def save_key(host: str, api_key: str) -> None:
    ring = _keychain()
    if ring is not None:
        with contextlib.suppress(Exception):
            ring.set_password(_SERVICE, host, api_key)
            return
    data = _read_file()
    data[host] = {"api_key": api_key}
    _write_file(data)


def delete_key(host: str) -> None:
    ring = _keychain()
    if ring is not None:
        with contextlib.suppress(Exception):
            ring.delete_password(_SERVICE, host)
    data = _read_file()
    if host not in data:
        return
    data.pop(host, None)
    if data:
        _write_file(data)
    elif credential_path().is_file():
        credential_path().unlink()
