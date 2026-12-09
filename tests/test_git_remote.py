"""Git remotes accept the same commands a developer runs against GitHub."""

from __future__ import annotations

import base64
import os
import socket
import subprocess
import threading
import time
import urllib.request
from pathlib import Path

import httpx
import pytest
import uvicorn
from test_usage_api_interop import _make_service

from deltarag.interfaces.api import create_app


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _wait_until_ready(port: int) -> None:
    deadline = time.time() + 15
    last = ""
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(
                f"http://127.0.0.1:{port}/api/v1/system/health", timeout=0.4,
            ) as response:
                if response.status == 200:
                    return
        except Exception as exc:
            last = str(exc)
            time.sleep(0.1)
    raise RuntimeError(f"Git test server did not start: {last}")


def _git(args: list[str], cwd: Path, env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-c", "credential.helper=", "-c", "protocol.version=1", *args],
        cwd=cwd,
        env=env,
        check=False,
        capture_output=True,
        text=True,
    )


def test_git_commands_clone_pull_and_push(tmp_path: Path) -> None:
    git = subprocess.run(["git", "--version"], check=False, capture_output=True, text=True)
    if git.returncode != 0:
        pytest.skip("git is not installed")
    app = create_app(_make_service(tmp_path))
    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    server.install_signal_handlers = False
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    _wait_until_ready(port)
    try:
        with httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=30) as client:
            registered = client.post("/api/v1/auth/register", json={
                "email": "git@example.test",
                "username": "gituser",
                "password": "password123",
            })
            assert registered.status_code == 200, registered.text
            account = registered.json()
            session = {"Authorization": f"Bearer {account['token']}"}
            home = account["user"]["home_tenant_id"]
            collection = client.get("/api/v1/collections", headers=session).json()[0]["name"]
            created = client.post(f"/api/v1/workspaces/{home}/api-keys", headers=session, json={
                "name": "Git", "scopes": ["docs:read", "ingest:write"],
            })
            assert created.status_code == 200, created.text
            secret = created.json()["plaintext"]
            reader = client.post(f"/api/v1/workspaces/{home}/api-keys", headers=session, json={
                "name": "Read", "scopes": ["docs:read"],
            }).json()["plaintext"]
            saved = client.post(
                f"/api/v1/collections/{collection}/documents/upsert-text",
                headers=session,
                json={
                    "external_id": "notes/hello.md",
                    "title": "Hello",
                    "content": "hello from studio\n",
                    "source_format": "md",
                },
            )
            assert saved.status_code == 200, saved.text

            bare = client.get(f"/git/{collection}.git/info/refs", params={"service": "git-upload-pack"})
            assert bare.status_code == 401
            assert "Basic" in bare.headers.get("www-authenticate", "")
            cookie = client.cookies
            anonymous = httpx.Client(base_url=client.base_url, timeout=30)
            anonymous.cookies = cookie
            with anonymous:
                assert anonymous.get(
                    f"/git/{collection}.git/info/refs", params={"service": "git-upload-pack"},
                ).status_code == 401
            user_token = base64.b64encode(f"{secret}:".encode()).decode()
            named = client.get(
                f"/git/{collection}.git/info/refs",
                params={"service": "git-upload-pack"},
                headers={"Authorization": f"Basic {user_token}"},
            )
            assert named.status_code == 200, named.text
            refused = client.get(
                f"/git/{collection}.git/info/refs",
                params={"service": "git-receive-pack"},
                headers={"Authorization": "Basic " + base64.b64encode(f"git:{reader}".encode()).decode()},
            )
            assert refused.status_code == 403

        origin = f"http://git:{secret}@127.0.0.1:{port}/git/{collection}.git"
        checkout = tmp_path / "checkout"
        env = os.environ.copy()
        env["GIT_TERMINAL_PROMPT"] = "0"
        cloned = _git(["clone", origin, str(checkout)], tmp_path, env)
        assert cloned.returncode == 0, cloned.stderr
        assert (checkout / "notes" / "hello.md").read_text(encoding="utf-8") == "hello from studio\n"
        note = checkout / "notes" / "hello.md"
        note.write_text("hello from git\n", encoding="utf-8")
        assert _git(["add", "notes/hello.md"], checkout, env).returncode == 0
        committed = _git(
            ["-c", "user.name=Tester", "-c", "user.email=tester@example.test", "commit", "-m", "Edit notes"],
            checkout,
            env,
        )
        assert committed.returncode == 0, committed.stderr
        pushed = _git(["push", "origin", "HEAD:main"], checkout, env)
        assert pushed.returncode == 0, pushed.stderr

        with httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=30) as client:
            content = client.get(
                f"/api/v1/collections/{collection}/documents/notes/hello.md/content",
                headers=session,
            )
            assert content.status_code == 200, content.text
            assert "hello from git" in content.json()["content"]
            studio = client.post(
                f"/api/v1/collections/{collection}/documents/upsert-text",
                headers=session,
                json={
                    "external_id": "notes/from-studio.md",
                    "title": "Studio",
                    "content": "written in studio\n",
                    "source_format": "md",
                },
            )
            assert studio.status_code == 200, studio.text

        pulled = _git(["pull", "origin", "main"], checkout, env)
        assert pulled.returncode == 0, pulled.stderr
        assert (checkout / "notes" / "from-studio.md").read_text(encoding="utf-8") == "written in studio\n"
        removed = _git(["rm", "notes/hello.md"], checkout, env)
        assert removed.returncode == 0, removed.stderr
        assert _git(
            ["-c", "user.name=Tester", "-c", "user.email=tester@example.test", "commit", "-m", "Remove notes"],
            checkout,
            env,
        ).returncode == 0
        assert _git(["push", "origin", "HEAD:main"], checkout, env).returncode == 0
        with httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=30) as client:
            documents = client.get(
                f"/api/v1/collections/{collection}/documents",
                params={"include_deleted": True},
                headers=session,
            ).json()
            match = next(item for item in documents if item["external_id"] == "notes/hello.md")
            assert match["is_deleted"] is True

        readonly = tmp_path / "readonly"
        read_origin = f"http://git:{reader}@127.0.0.1:{port}/git/{collection}.git"
        assert _git(["clone", read_origin, str(readonly)], tmp_path, env).returncode == 0
        (readonly / "notes" / "from-studio.md").write_text("nope\n", encoding="utf-8")
        _git(["add", "notes/from-studio.md"], readonly, env)
        _git(
            ["-c", "user.name=Tester", "-c", "user.email=tester@example.test", "commit", "-m", "Denied"],
            readonly,
            env,
        )
        denied = _git(["push", "origin", "HEAD:main"], readonly, env)
        assert denied.returncode != 0
    finally:
        server.should_exit = True
        thread.join(timeout=8)
