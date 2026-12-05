from pathlib import Path

from fastapi.testclient import TestClient

from deltarag.config import DeltaRAGConfig
from deltarag.engine.service import DeltaRAGService
from deltarag.interfaces.api import create_app


def test_only_administrators_can_clear_the_active_workspace_collection(tmp_path: Path) -> None:
    config = DeltaRAGConfig()
    config.storage.sqlite_path = str(tmp_path / "clear.db")
    config.storage.cas_dir = str(tmp_path / "blobs")
    with TestClient(create_app(DeltaRAGService(config))) as client:
        admin = client.post(
            "/api/v1/auth/register",
            json={
                "email": "owner@example.test",
                "username": "Owner",
                "password": "fixture-secret",
            },
        )
        assert admin.status_code == 200
        collection = client.get("/api/v1/collections").json()[0]
        name = collection["name"]
        endpoint = f"/api/v1/collections/{name}"
        assert (
            client.post(
                f"{endpoint}/documents/upsert-text",
                json={"external_id": "retained", "content": "Existing knowledge"},
            ).status_code
            == 200
        )
        member_details = {
            "email": "member@example.test",
            "username": "Member",
            "password": "fixture-secret",
            "role": "member",
        }
        assert client.post("/api/v1/admin/users", json=member_details).status_code == 200
        assert client.post("/api/v1/auth/login", json=member_details).status_code == 200
        assert client.post(f"{endpoint}/clear").status_code == 403
        assert len(client.get(f"{endpoint}/documents").json()) == 1
        assert (
            client.post(
                "/api/v1/auth/login",
                json={"email": "owner@example.test", "password": "fixture-secret"},
            ).status_code
            == 200
        )
        assert client.post("/api/v1/collections/unknown/clear").status_code == 404
        assert client.post(f"{endpoint}/clear").json()["cleared"] == name
        assert client.get(f"{endpoint}/documents").json() == []
        assert (
            client.get("/api/v1/collections").json()[0]["collection_id"]
            == collection["collection_id"]
        )


def test_embedding_warning_follows_workspace_and_clear(tmp_path: Path) -> None:
    from functools import partial

    config = DeltaRAGConfig()
    config.storage.sqlite_path = str(tmp_path / "warnings.db")
    config.storage.cas_dir = str(tmp_path / "blobs")
    svc = DeltaRAGService(config)
    with TestClient(create_app(svc)) as client:
        registered = client.post(
            "/api/v1/auth/register",
            json={"email": "owner@example.test", "username": "Owner", "password": "fixture-secret"},
        )
        assert registered.status_code == 200
        assert client.portal is not None
        client.portal.call(partial(svc.ensure_collection, "other-workspace", tenant_id="other"))
        for name in ("default", "same-workspace", "other-workspace"):
            client.portal.call(
                partial(
                    svc.upsert_text,
                    collection_name=name,
                    external_id="fixture",
                    text_content="An existing embedding.",
                )
            )

        endpoint = "/api/v1/system/settings"
        updated = client.put(
            endpoint,
            json={
                "embedding": {
                    "provider": "mock",
                    "model": "changed-model",
                    "base_url": "local://mock",
                    "dimensions": 384,
                }
            },
        )
        assert updated.status_code == 200

        def warnings(response):
            return {row["collection_name"] for row in response.json()["collection_warnings"]}

        assert warnings(updated) == {"default", "same-workspace"}
        assert warnings(client.get(endpoint)) == {"default", "same-workspace"}
        assert client.post("/api/v1/collections/default/clear").status_code == 200
        assert warnings(client.get(endpoint)) == {"same-workspace"}
        collection = next(
            row for row in client.get("/api/v1/collections").json() if row["name"] == "default"
        )
        assert collection["embed_model"] == "changed-model"
        assert collection["embedding_dim"] == 384
        assert (
            client.post(
                "/api/v1/collections/default/documents/upsert-text",
                json={"external_id": "new-model-fixture", "content": "Text for the new model."},
            ).status_code
            == 200
        )
