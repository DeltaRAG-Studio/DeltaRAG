"""PKCE helpers for `deltarag login`.

The callback state is checked before any token request. A mismatch does not
contact the server and therefore cannot issue a key.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
import urllib.error
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qsl, urlencode, urlsplit

from deltarag.cli.credentials import save_key
from deltarag.cli.errors import CliError

CLIENT_ID = "deltarag-cli"


def pkce() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(48)
    digest = hashlib.sha256(verifier.encode("utf-8")).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return verifier, challenge


def require_matching_state(expected: str, received: str) -> None:
    if not expected or not received or not hmac.compare_digest(expected, received):
        raise CliError("unauthorized", "The login callback state did not match. No key was issued.")


def _prefix(key: str) -> str:
    return key[:4] + "…" if len(key) >= 8 else ""


def exchange(
    host: str,
    *,
    code: str,
    verifier: str,
    redirect_uri: str,
    state: str,
    expected_state: str,
) -> dict:
    require_matching_state(expected_state, state)
    body = json.dumps({
        "grant_type": "authorization_code",
        "client_id": CLIENT_ID,
        "code": code,
        "redirect_uri": redirect_uri,
        "code_verifier": verifier,
        "state": state,
    }).encode("utf-8")
    request = urllib.request.Request(
        host.rstrip("/") + "/api/v1/oauth/cli/token",
        data=body,
        method="POST",
        headers={"Content-Type": "application/json", "Accept": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise CliError("unauthorized", _refused(exc)) from exc
    except (OSError, urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
        raise CliError("unavailable", "The remote service did not answer.") from exc
    token = str(payload.get("access_token") or "")
    if not token:
        raise CliError("unauthorized", "The server did not return an API key.")
    return payload


def browser_login(host: str) -> dict:
    """Open the instance consent page and wait for the loopback callback."""
    if not _oauth_available(host):
        raise CliError(
            "invalid_argument",
            "This server has no CLI login. Pass --api-key from Studio, or set DELTARAG_API_KEY.",
        )
    verifier, challenge = pkce()
    state = secrets.token_urlsafe(24)
    box: dict[str, str] = {}

    class _Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            parsed = urlsplit(self.path)
            if parsed.path != "/callback":
                self.send_error(404)
                return
            box.update(dict(parse_qsl(parsed.query)))
            body = b"DeltaRAG login finished. You can close this tab."
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, _format: str, *_args) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    port = server.server_address[1]
    redirect_uri = f"http://127.0.0.1:{port}/callback"
    deadline = time.monotonic() + 180
    query = urlencode({
        "response_type": "code",
        "client_id": CLIENT_ID,
        "redirect_uri": redirect_uri,
        "state": state,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "scope": "docs:read,tree:read,search:read,time_travel:read,ingest:write,docs:delete",
    })
    webbrowser.open(host.rstrip("/") + "/api/v1/oauth/cli/authorize?" + query)
    while "code" not in box and time.monotonic() < deadline:
        server.timeout = max(1, int(deadline - time.monotonic()))
        server.handle_request()
    server.server_close()
    if "code" not in box:
        raise CliError("unauthorized", "The browser login did not finish. No key was issued.")
    payload = exchange(
        host,
        code=box.get("code", ""),
        verifier=verifier,
        redirect_uri=redirect_uri,
        state=box.get("state", ""),
        expected_state=state,
    )
    save_key(host, payload["access_token"])
    return {
        "ok": True,
        "host": host,
        "key_prefix": _prefix(payload["access_token"]),
        "workspace": payload.get("workspace", ""),
    }


def _refused(exc: urllib.error.HTTPError) -> str:
    raw = exc.read().decode("utf-8", errors="replace")
    detail = ""
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        payload = None
    if isinstance(payload, dict) and isinstance(payload.get("detail"), str):
        detail = payload["detail"]
    if detail:
        return f"The server refused the login code. {detail}"
    return "The server refused the login code."


def _oauth_available(host: str) -> bool:
    request = urllib.request.Request(host.rstrip("/") + "/api/v1/oauth/cli/authorize", method="GET")
    try:
        urllib.request.urlopen(request, timeout=5)
    except urllib.error.HTTPError as exc:
        return exc.code != 404
    except (OSError, urllib.error.URLError, TimeoutError) as exc:
        raise CliError("unavailable", "The remote service did not answer.") from exc
    return True
