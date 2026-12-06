from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest
from pydantic import ValidationError

from deltarag.config import load_config
from deltarag.storage.qdrant_projection import QdrantProjection


@pytest.mark.parametrize(
    ("initial_config", "env_override", "expected_writes"),
    [
        (None, False, ["PUT"]),
        ({"deleted_threshold": 0.2, "vacuum_min_vector_number": 1000}, True, ["PATCH"]),
        ({"deleted_threshold": 0.12, "vacuum_min_vector_number": 384}, True, []),
    ],
)
async def test_qdrant_projection_syncs_optimizer_config(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    initial_config: dict[str, float | int] | None,
    env_override: bool,
    expected_writes: list[str],
) -> None:
    threshold_env = "DELTARAG_QDRANT_DELETED_THRESHOLD"
    minimum_env = "DELTARAG_QDRANT_VACUUM_MIN_VECTOR_NUMBER"
    monkeypatch.delenv(threshold_env, raising=False)
    monkeypatch.delenv(minimum_env, raising=False)
    config_path = tmp_path / "settings.yaml"
    if env_override:
        config_path.write_text(
            "storage:\n  qdrant_deleted_threshold: 0.2\n  qdrant_vacuum_min_vector_number: 1024\n"
        )
        monkeypatch.setenv(threshold_env, "0.12")
        monkeypatch.setenv(minimum_env, "384")

    cfg = load_config(config_path).storage
    expected = (
        {"deleted_threshold": 0.12, "vacuum_min_vector_number": 384}
        if env_override
        else {"deleted_threshold": 0.1, "vacuum_min_vector_number": 256}
    )
    proj = QdrantProjection(cfg)
    requests: list[tuple[str, dict]] = []
    optimizer_config = initial_config

    def handle(request: httpx.Request) -> httpx.Response:
        nonlocal optimizer_config
        assert request.url.path == "/collections/deltarag_active_test_384"
        if request.method == "GET":
            if optimizer_config is None:
                return httpx.Response(404)
            return httpx.Response(
                200, json={"result": {"config": {"optimizer_config": optimizer_config}}}
            )
        payload = json.loads(request.content)
        requests.append((request.method, payload))
        optimizer_config = payload["optimizers_config"]
        return httpx.Response(200, json={"result": True})

    original_client = httpx.AsyncClient
    transport = httpx.MockTransport(handle)
    monkeypatch.setattr(
        "deltarag.storage.adapters.httpx.AsyncClient",
        lambda **kwargs: original_client(transport=transport, **kwargs),
    )
    name = proj.name("test", 384)
    await proj.adapter.ensure_collection(name, 384)
    await proj.adapter.ensure_collection(name, 384)

    assert [method for method, _ in requests] == expected_writes
    for method, payload in requests:
        expected_payload = {"optimizers_config": expected}
        if method == "PUT":
            expected_payload["vectors"] = {"size": 384, "distance": "Cosine"}
        assert payload == expected_payload


@pytest.mark.parametrize(
    ("env", "value"),
    [
        ("DELTARAG_QDRANT_DELETED_THRESHOLD", "1.1"),
        ("DELTARAG_QDRANT_VACUUM_MIN_VECTOR_NUMBER", "0"),
    ],
)
def test_invalid_qdrant_optimizer_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, env: str, value: str
) -> None:
    monkeypatch.setenv(env, value)
    with pytest.raises(ValidationError, match=env.removeprefix("DELTARAG_").lower()):
        load_config(tmp_path / "settings.yaml")
