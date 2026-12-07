from __future__ import annotations

import asyncio
import json
import socket
from pathlib import Path

import httpx
import pytest
import yaml
from fastapi.testclient import TestClient

from deltarag.config import DeltaRAGConfig, EmbeddingModelConfig, RerankerModelConfig
from deltarag.engine.service import DeltaRAGService
from deltarag.interfaces.api import create_app
from deltarag.providers import local_net
from deltarag.providers.base import ModalInput
from deltarag.providers.factory import create_embedder, create_reranker
from deltarag.security import validate_provider_base_url

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("hostname", ["localhost", "127.0.0.1", "[::1]"])
def test_docker_candidates_preserve_port_prefix_and_query(monkeypatch, hostname) -> None:
    monkeypatch.setenv("DELTARAG_IN_DOCKER", "1")
    assert local_net.is_running_in_docker()
    base_url = f"http://{hostname}:8001/proxy/v1?trace=1"
    assert local_net.candidate_base_urls_for_runtime(base_url) == (
        base_url, "http://host.docker.internal:8001/proxy/v1?trace=1",
    )
    assert local_net.candidate_base_urls_for_runtime(base_url, allow_local=False) == (base_url,)
    monkeypatch.setattr(local_net, "is_running_in_docker", lambda: False)
    assert local_net.candidate_base_urls_for_runtime(base_url) == (base_url,)


@pytest.mark.parametrize(
    ("url", "local"),
    [
        ("http://localhost:8001", True),
        ("http://[::1]:8001", True),
        ("http://host.docker.internal:8001", True),
        ("http://vllm-embedding:8000", True),
        ("http://ollama.local:11434", True),
        ("http://192.168.2.1:8001", True),
        ("http://10.0.0.1:8001", True),
        ("http://[fd12::1]:8001", True),
        ("https://api.example.com/v1", False),
        ("https://1.1.1.1", False),
    ],
)
def test_proxy_policy(monkeypatch, url, local) -> None:
    monkeypatch.setattr(local_net, "is_running_in_docker", lambda: False)
    assert local_net.is_local_or_private_url(url) is local
    assert local_net.runtime_model_http_options(url) == {"trust_env": not local}


@pytest.mark.parametrize("hostname", ["host.docker.internal", "HOST.DOCKER.INTERNAL."])
def test_docker_gateway_respects_local_url_policy(hostname) -> None:
    url = f"http://{hostname}:8001/v1"
    assert validate_provider_base_url(url, allow_local=True) == url
    with pytest.raises(ValueError, match="allow_local_provider_urls=false"):
        validate_provider_base_url(url, allow_local=False)


@pytest.fixture
def network(monkeypatch):
    """Replace the network boundary while exercising the real HTTP client and fallback."""
    monkeypatch.setenv("DELTARAG_IN_DOCKER", "1")
    monkeypatch.setenv("HTTP_PROXY", "http://proxy.invalid:8080")
    requests: list[httpx.Request] = []

    async def handle(_, request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.host != local_net.DOCKER_HOST:
            raise httpx.ConnectError("local model connection refused", request=request)
        assert request.headers["host"] == f"{local_net.DOCKER_HOST}:8001"
        body = json.loads(await request.aread()) if request.method == "POST" else {}
        if request.url.path == "/api/embed":
            response = {"embeddings": [[0.125] * body["dimensions"] for _ in body["input"]]}
        elif request.url.path == "/v1/embeddings":
            response = {"data": [{"index": 0, "embedding": [0.125] * 64}]}
        elif request.url.path == "/v1/rerank":
            response = {"results": [{"index": 0, "relevance_score": 0.9}]}
        elif request.url.path == "/v1/chat/completions":
            response = {"choices": [{"message": {"content": "OK"}}]}
            if body.get("stream"):
                response = {"choices": [{"delta": {"content": "Host chat works"}}]}
                return httpx.Response(200, text=f"data: {json.dumps(response)}\n\ndata: [DONE]\n\n")
        elif request.url.path == "/api/tags":
            response = {"models": [{"name": "host-model"}]}
        else:
            raise AssertionError(f"unexpected URL {request.url}")
        return httpx.Response(200, json=response)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", handle)
    return requests


@pytest.mark.parametrize("provider", ["vllm", "ollama", "openai_compat"])
async def test_embedding_runtime_uses_host_fallback(network, provider) -> None:
    model = create_embedder(EmbeddingModelConfig(
        provider=provider, model="local-embedding", dimensions=64, supports_vision=False,
        base_url="http://localhost:8001/v1",
    ))
    try:
        assert len(await model.embed_query(ModalInput(text="document"))) == 64
    finally:
        await model.close()
    assert [r.url.host for r in network] == ["localhost", local_net.DOCKER_HOST]
    want_path = "/api/embed" if provider == "ollama" else "/v1/embeddings"
    assert [r.url.path for r in network] == [want_path, want_path]


@pytest.mark.parametrize("provider", ["vllm", "openai_compat"])
async def test_reranker_runtime_uses_host_fallback(network, provider) -> None:
    model = create_reranker(RerankerModelConfig(
        provider=provider, model="local-ranker", base_url="http://127.0.0.1:8001/v1",
    ))
    try:
        result = await model.rerank(ModalInput(text="query"), [ModalInput(text="doc")], 1)
        assert result[0].score == 0.9
    finally:
        await model.close()
    assert [r.url.host for r in network] == ["127.0.0.1", local_net.DOCKER_HOST]


def test_settings_connection_probes_use_runtime_fallback(tmp_path, monkeypatch, network) -> None:
    monkeypatch.delenv("DELTARAG_ADMIN_TOKEN", raising=False)
    cfg = DeltaRAGConfig()
    cfg.storage.sqlite_path = str(tmp_path / "local-models.db")
    cfg.storage.cas_dir = str(tmp_path / "blobs")
    with TestClient(create_app(DeltaRAGService(cfg))) as client:
        for provider, role in (
            ("vllm", "embedding"), ("vllm", "reranker"), ("vllm", "llm"),
            ("ollama", "embedding"), ("ollama", "llm"),
        ):
            result = client.post("/api/v1/system/settings/test-connection", json={
                "provider": provider, "role": role, "model": "local-model",
                "base_url": "http://[::1]:8001/v1", "dimensions": 64,
            })
            assert result.status_code == 200
            assert result.json()["ok"], result.json()
    assert [r.url.host for r in network] == ["::1", local_net.DOCKER_HOST] * 5


def test_host_model_discovery_and_chat_use_runtime_fallback(tmp_path, monkeypatch, network) -> None:
    monkeypatch.delenv("DELTARAG_ADMIN_TOKEN", raising=False)
    cfg = DeltaRAGConfig()
    cfg.storage.sqlite_path = str(tmp_path / "local-models.db")
    cfg.storage.cas_dir = str(tmp_path / "blobs")
    settings = {"provider": "ollama", "model": "host-model", "base_url": "http://localhost:8001"}
    with TestClient(create_app(DeltaRAGService(cfg))) as client:
        catalog = client.post("/api/v1/system/settings/fetch-models", json=settings)
        assert catalog.status_code == 200
        assert [model["id"] for model in catalog.json()["models"]] == ["host-model"]
        saved = client.put("/api/v1/system/settings", json={"llm": settings})
        assert saved.status_code == 200
        conversation = client.post("/api/v1/chat/conversations", json={"title": "Host model"})
        result = client.post(
            f"/api/v1/chat/conversations/{conversation.json()['conversation_id']}/stream",
            data={"message": "Hello", "enabled_tools": "[]"},
        )
        assert result.status_code == 200
        assert "Host chat works" in result.text
    assert [r.url.host for r in network[:4]] == ["localhost", local_net.DOCKER_HOST] * 2


@pytest.mark.parametrize("mode", ["unavailable", "http_error", "read_error", "disabled"])
async def test_fallback_outcomes(monkeypatch, mode) -> None:
    monkeypatch.setenv("DELTARAG_IN_DOCKER", "1")
    monkeypatch.setenv("HTTP_PROXY", "http://proxy.invalid:8080")
    hosts = []

    async def handle(_, request: httpx.Request) -> httpx.Response:
        hosts.append(request.url.host)
        if mode == "http_error":
            return httpx.Response(503)
        if mode == "read_error":
            raise httpx.ReadError("connection dropped after write", request=request)
        raise httpx.ConnectError("connection refused", request=request)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", handle)
    url = "http://localhost:8001/v1"
    async with local_net.runtime_model_client(url, timeout=5, allow_local=mode != "disabled") as client:
        if mode == "http_error":
            assert (await client.post(url)).status_code == 503
        elif mode == "read_error":
            with pytest.raises(httpx.ReadError):
                await client.post(url)
        elif mode == "disabled":
            with pytest.raises(ValueError, match="public host"):
                await client.post(url)
        else:
            with pytest.raises(httpx.ConnectError, match=r"vLLM: --host 0\.0\.0\.0"):
                await client.post(url)
    if mode == "disabled":
        assert hosts == []
    else:
        assert hosts == (["localhost", local_net.DOCKER_HOST] if mode == "unavailable" else ["localhost"])


@pytest.mark.parametrize("suffix", ["", ".lite", ".transition", ".demo"])
def test_compose_gateway_mapping_and_jina_env(suffix) -> None:
    data = yaml.safe_load((ROOT / f"docker-compose{suffix}.yml").read_text())
    app = data["services"]["app"]
    assert app["environment"]["JINA_API_KEY"] == "${JINA_API_KEY:-}"
    if suffix == ".demo":
        assert not app.get("extra_hosts")
    else:
        assert "host.docker.internal:host-gateway" in app["extra_hosts"]


async def test_restricted_provider_transport_checks_dns_and_pins_public_addresses(monkeypatch):
    loop = asyncio.get_running_loop()
    address = "192.168.10.10"
    outbound = []

    async def resolve(host, port, **kwargs):
        assert host == "provider.example"
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, port))]

    async def send(_, request):
        outbound.append((request.url.host, request.headers["Host"], request.extensions["sni_hostname"]))
        return httpx.Response(200)

    monkeypatch.setattr(loop, "getaddrinfo", resolve)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", send)
    url = "https://provider.example:8443/v1/embeddings"
    async with local_net.runtime_model_client(url, timeout=5, allow_local=False) as client:
        with pytest.raises(ValueError, match="public IP addresses"):
            await client.post(url)
        assert not outbound
        address = "1.1.1.1"
        assert (await client.post(url)).status_code == 200
    assert outbound == [("1.1.1.1", "provider.example:8443", "provider.example")]


@pytest.mark.parametrize("provider", ["tavily", "exa", "deepseek"])
async def test_restricted_web_search_never_calls_a_private_resolution(monkeypatch, provider):
    from deltarag.config import WebSearchConfig
    from deltarag.engine.extensions import execute_web_search

    async def resolve(_host, port, **kwargs):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("192.168.10.10", port))]

    async def unexpected_request(_, request):
        pytest.fail(f"Made an unexpected network request to {request.url.host}")

    monkeypatch.setattr(asyncio.get_running_loop(), "getaddrinfo", resolve)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", unexpected_request)
    result = await execute_web_search(
        WebSearchConfig(provider=provider, api_key="test-key", base_url="https://provider.example"),
        "test query",
        allow_local=False,
    )
    assert not result["ok"]
    assert "public IP addresses" in result["error"]
