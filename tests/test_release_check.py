import asyncio

import httpx

from deltarag.interfaces import release_check


def test_rc_can_upgrade_to_the_matching_stable_release(monkeypatch):
    monkeypatch.setattr(release_check, "__version__", "0.3.0-rc.1")
    assert release_check._result("ok", {"tag_name": "v0.3.0"})["has_update"]
    assert not release_check._result("ok", {"tag_name": "v0.2.9"})["has_update"]


async def test_rate_limit_uses_public_latest_link_and_shares_the_result(monkeypatch):
    calls = []
    original_client = httpx.AsyncClient

    def respond(request):
        calls.append(request.method)
        if request.url.host == "raw.githubusercontent.com":
            return httpx.Response(200, text="## [Unreleased]\nDraft\n## [9.0.0] - 2026-12-06\n### Added\n- New notes\n## [8.0.0]\n- Old notes")
        if request.method == "GET":
            return httpx.Response(429)
        return httpx.Response(302, headers={"Location": f"{release_check.RELEASES_URL}/tag/v9.0.0"})

    monkeypatch.setattr(
        release_check.httpx,
        "AsyncClient",
        lambda **kwargs: original_client(transport=httpx.MockTransport(respond), **kwargs),
    )
    checker = release_check.ReleaseChecker()
    first, second = await asyncio.gather(checker.check(), checker.check())
    assert first == second
    assert first["status"] == "ok" and first["has_update"]
    assert first["release_tag"] == "v9.0.0"
    assert first["release_body"] == "### Added\n- New notes"
    assert calls == ["GET", "HEAD", "GET"]


async def test_release_check_marks_stale_metadata_and_retries_after_backoff(monkeypatch):
    now = 0
    attempts = 0

    async def fetch():
        nonlocal attempts
        attempts += 1
        if attempts == 2:
            raise httpx.ConnectError("offline")
        return release_check._result("ok", {"tag_name": "v9.0.0", "body": "Notes"})

    monkeypatch.setattr(release_check, "monotonic", lambda: now)
    monkeypatch.setattr(release_check, "_fetch_latest", fetch)
    checker = release_check.ReleaseChecker()
    assert not (await checker.check())["stale"]
    now = 1801
    result = await checker.check()
    assert result["stale"] and result["release_body"] == "Notes"
    assert await checker.check() == result
    assert attempts == 2
    now += 121
    assert not (await checker.check())["stale"]
