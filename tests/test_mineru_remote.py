"""Remote MinerU: official cloud by default, and a container that speaks /file_parse."""

from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path

import httpx
import pytest

import deltarag.engine.service  # noqa: F401  # service must load before the parsers package
from deltarag.config import MINERU_CLOUD_BASE_URL, ParserConfig, normalize_mineru_base_url
from deltarag.parsers.mineru_parser import MinerUParser
from deltarag.parsers.mineru_remote import MinerURemoteError, parse_remote_markdown


def _zip(markdown: str) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("full.md", markdown)
    return buffer.getvalue()


def test_empty_base_url_uses_the_official_cloud() -> None:
    assert normalize_mineru_base_url("") == MINERU_CLOUD_BASE_URL
    assert normalize_mineru_base_url("https://mineru.net/api/v4/") == MINERU_CLOUD_BASE_URL
    with pytest.raises(ValueError):
        normalize_mineru_base_url("http://user:secret@mineru.example/api")


def test_cloud_upload_returns_markdown_and_rejects_a_foreign_upload_host(tmp_path: Path) -> None:
    source = tmp_path / "demo.pdf"
    source.write_bytes(b"%PDF-1.4 remote")
    seen: list[str] = []

    def respond(request: httpx.Request) -> httpx.Response:
        seen.append(f"{request.method} {request.url}")
        if request.url.path.endswith("/file-urls/batch"):
            assert request.headers["authorization"] == "Bearer cloud-token"
            return httpx.Response(200, json={
                "code": 0,
                "data": {
                    "batch_id": "batch-1",
                    "file_urls": ["https://mineru.oss-cn-shanghai.aliyuncs.com/api-upload/demo.pdf"],
                },
            })
        if request.method == "PUT":
            return httpx.Response(200)
        if request.url.path.endswith("/extract-results/batch/batch-1"):
            return httpx.Response(200, json={
                "code": 0,
                "data": {"extract_result": [{
                    "state": "done",
                    "full_zip_url": "https://cdn-mineru.openxlab.org.cn/pdf/demo.zip",
                }]},
            })
        if request.url.host == "cdn-mineru.openxlab.org.cn":
            return httpx.Response(200, content=_zip("# Cloud\n\nOfficial MinerU markdown body."))
        raise AssertionError(str(request.url))

    client = httpx.Client(transport=httpx.MockTransport(respond))
    markdown = parse_remote_markdown(
        source, MINERU_CLOUD_BASE_URL, token="cloud-token", client=client, timeout_seconds=1
    )
    assert "Official MinerU markdown" in markdown
    assert not any("evil.example" in item for item in seen)

    def evil(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/file-urls/batch"):
            return httpx.Response(200, json={
                "code": 0,
                "data": {"batch_id": "batch-1", "file_urls": ["https://evil.example/steal"]},
            })
        raise AssertionError("upload must not leave MinerU")

    with pytest.raises(MinerURemoteError, match="upload URL"):
        parse_remote_markdown(
            source,
            MINERU_CLOUD_BASE_URL,
            token="cloud-token",
            client=httpx.Client(transport=httpx.MockTransport(evil)),
            timeout_seconds=1,
        )


def test_cloud_without_a_token_does_not_call_the_network(tmp_path: Path) -> None:
    source = tmp_path / "demo.pdf"
    source.write_bytes(b"%PDF")

    def respond(request: httpx.Request) -> httpx.Response:
        raise AssertionError(str(request.url))

    with pytest.raises(MinerURemoteError, match="API key"):
        parse_remote_markdown(
            source,
            "",
            token="",
            client=httpx.Client(transport=httpx.MockTransport(respond)),
        )


def test_container_base_url_uses_file_parse(tmp_path: Path) -> None:
    source = tmp_path / "scan.pdf"
    source.write_bytes(b"%PDF container")

    def respond(request: httpx.Request) -> httpx.Response:
        assert request.url == "http://mineru:8000/file_parse"
        assert b"scan.pdf" in request.content
        return httpx.Response(200, json={"results": {"scan": {"md_content": "# Scan\n\nContainer text."}}})

    markdown = parse_remote_markdown(
        source,
        "http://mineru:8000",
        client=httpx.Client(transport=httpx.MockTransport(respond)),
    )
    assert markdown == "# Scan\n\nContainer text."


def test_parser_keeps_remote_markdown_and_falls_back_without_a_token(tmp_path: Path, monkeypatch) -> None:
    source = tmp_path / "note.md"
    source.write_text("# Note\n\n" + ("A remote paragraph. " * 8), encoding="utf-8")
    monkeypatch.setenv("MINERU_API_TOKEN", "tok")

    def remote(path: Path, base: str, *, token: str) -> str:
        if not token:
            raise MinerURemoteError("MinerU cloud requires MINERU_API_TOKEN.")
        assert path == source
        assert base == "http://mineru:8000"
        assert token == "tok"
        return "# Note\n\n" + ("Parsed remotely. " * 8)

    monkeypatch.setattr("deltarag.parsers.mineru_parser.parse_remote_markdown", remote)
    parsed = MinerUParser(ParserConfig(backend="mineru", mineru_base_url="http://mineru:8000")).parse_file(source)
    assert parsed.parser_used == "mineru-remote"
    assert any("Parsed remotely" in unit.text_content for unit in parsed.units)

    monkeypatch.delenv("MINERU_API_TOKEN")
    fallback = MinerUParser(ParserConfig(backend="mineru")).parse_file(source)
    assert fallback.parser_used.startswith("mineru-fallback")

    def studio(path: Path, base: str, *, token: str) -> str:
        assert token == "studio-key"
        assert base == "https://mineru.net/api/v4"
        return "# Note\n\n" + ("Parsed remotely. " * 8)

    monkeypatch.setattr("deltarag.parsers.mineru_parser.parse_remote_markdown", studio)
    studio_parsed = MinerUParser(ParserConfig(
        backend="mineru", mineru_api_key="studio-key",
    )).parse_file(source)
    assert studio_parsed.parser_used == "mineru-remote"


@pytest.mark.asyncio
async def test_studio_mineru_key_is_encrypted_and_container_skips_it(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("MINERU_API_TOKEN", raising=False)
    monkeypatch.delenv("DELTARAG_MINERU_API_TOKEN", raising=False)
    from deltarag.config import DeltaRAGConfig
    from deltarag.engine.service import DeltaRAGService
    from deltarag.models import ParserSettingsView, SystemSettingsUpdateRequest

    cfg = DeltaRAGConfig()
    cfg.storage.sqlite_path = str(tmp_path / "mineru.db")
    cfg.storage.cas_dir = str(tmp_path / "blobs")
    service = DeltaRAGService(cfg)
    await service.start()
    try:
        secret = "mineru-cloud-secret-key"
        saved = await service.update_settings(SystemSettingsUpdateRequest(parser=ParserSettingsView(
            backend="mineru",
            mineru_base_url="https://mineru.net/api/v4",
            mineru_api_key=secret,
        )))
        assert saved.parser.mineru_api_key == ""
        assert saved.parser.mineru_requires_api_key is True
        assert saved.parser.mineru_api_key_source == "ui"
        assert secret not in saved.parser.mineru_api_key_masked
        row = await service.storage.get_setting("runtime_config")
        assert row is not None and secret not in json.dumps(row[0])
        kept = await service.update_settings(SystemSettingsUpdateRequest(parser=ParserSettingsView(
            backend="mineru",
            mineru_base_url="https://mineru.net/api/v4",
        )))
        assert kept.parser.mineru_has_api_key is True
        container = await service.update_settings(SystemSettingsUpdateRequest(parser=ParserSettingsView(
            backend="mineru",
            mineru_base_url="http://mineru:8000",
        )))
        assert container.parser.mineru_requires_api_key is False
    finally:
        await service.stop()
