import httpx
import pytest
import test_storage_contract
from dulwich.errors import GitProtocolError, NotGitRepository
from dulwich.web import HTTPGitApplication
from test_usage_api_interop import _register_admin

from deltarag.interfaces.api import create_app

service = test_storage_contract.service


@pytest.mark.parametrize(("failure", "status"), [
    ("none", 200), ("repository", 404), ("protocol", 400), ("close", 503), ("backend", 503),
])
async def test_git_response_boundary(service, monkeypatch, failure, status):
    await service.ensure_collection("default")
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app(service), raise_app_exceptions=False),
        base_url="http://test",
    ) as client:
        await _register_admin(client)
        issued = await client.post("/api/v1/workspaces/default/api-keys", json={
            "name": "Reader", "scopes": ["docs:read"],
        })
        assert issued.status_code == 200, issued.text
        auth = httpx.BasicAuth("git", issued.json()["plaintext"])

        class Result:
            def __iter__(self):
                yield b"private partial output"
                if failure == "protocol":
                    raise GitProtocolError("private detail")

            def close(self):
                if failure == "close":
                    raise OSError("private detail")

        def failing_application(self, environ, start_response):
            if failure == "repository":
                raise NotGitRepository("private path")
            if failure == "backend":
                raise RuntimeError("private detail")
            start_response("200 OK", [("X-Partial", "private")])
            return Result()

        if failure != "none":
            monkeypatch.setattr(HTTPGitApplication, "__call__", failing_application)
        url = "/git/default.git/info/refs?service=git-upload-pack"
        assert (await client.get(url)).status_code == 401
        result = await client.get(url, auth=auth)
        assert result.status_code == status
        assert "private" not in result.text and "Traceback" not in result.text
        assert "X-Partial" not in result.headers


async def test_ingest_failure_is_not_a_successful_push(service, monkeypatch):
    await service.ensure_collection("default")

    async def broken(*_args, **_kwargs):
        raise RuntimeError("secret token")

    monkeypatch.setattr("deltarag.interfaces.routers.git_http.sync_repository", broken)
    monkeypatch.setattr(
        "deltarag.interfaces.routers.git_http._call_git",
        lambda *_args, **_kwargs: ("200 OK", {}, b"unpack ok"),
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app(service), raise_app_exceptions=False),
        base_url="http://test",
    ) as client:
        await _register_admin(client)
        issued = await client.post("/api/v1/workspaces/default/api-keys", json={
            "name": "Writer", "scopes": ["ingest:write"],
        })
        assert issued.status_code == 200, issued.text
        result = await client.post(
            "/git/default.git/git-receive-pack",
            content=b"pack",
            auth=httpx.BasicAuth("git", issued.json()["plaintext"]),
        )
    assert result.status_code == 500
    assert "did not finish" in result.text
    assert "secret" not in result.text
