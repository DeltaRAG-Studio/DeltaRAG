from __future__ import annotations

import httpx
import pytest
from test_usage_api_interop import _make_service, _register_admin

from deltarag.engine.resource_scopes import scope_key
from deltarag.engine.scoped_skills import PLATFORM_SKILLS, SkillScope
from deltarag.identity import default_identity_config, save_identity
from deltarag.interfaces.api import create_app
from deltarag.providers.key_pool import SETTING as PROVIDER_KEY_POOL_SETTING


@pytest.mark.asyncio
async def test_platform_config_export_requires_admin_session_and_removes_credentials(tmp_path, monkeypatch):
    svc = _make_service(tmp_path)
    svc.cfg.models.embedding.api_key = "private-embedding-value"
    svc.cfg.models.embedding.base_url = "https://name:private-url-value@models.example/v1?token=private-query-value"
    svc.cfg.storage.postgres_dsn = "postgresql://dbuser:private-db-value@db.example:5432/delta?sslmode=require"
    svc.cfg.lab.login_prism_stage = False
    monkeypatch.setenv(svc.cfg.server.admin_token_env, "deployment-token")
    await svc.start()
    try:
        # Use the normal persisted identity and scoped-resource stores.
        identity = default_identity_config()
        identity["oauth"]["github"].update(enabled=True, client_id="github-app", client_secret="private-oauth-value")
        identity["smtp"].update(enabled=True, host="mail.example", password="private-smtp-value")
        await save_identity(svc.storage, identity)
        await svc.storage.put_setting(scope_key(PLATFORM_SKILLS, "models"), {"items": [{
            "id": "platform-model", "name": "Platform model", "model": "shared-model",
            "url": "https://models.example/v1?private-model-query", "secret": "private-model-secret",
        }]})
        await svc.storage.put_setting(scope_key(PLATFORM_SKILLS, "mcp"), {"items": [{
            "id": "platform-mcp", "name": "MCP server", "transport": "http",
            "url": "https://mcp.example/private-mcp-path", "args": ["private-mcp-argument"],
        }]})
        await svc.storage.put_setting(scope_key(SkillScope("workspace", "default"), "models"), {
            "items": [{"id": "private-workspace-model"}],
        })
        await svc.storage.put_setting(PROVIDER_KEY_POOL_SETTING, {"items": [{
            "id": "key-id", "label": "Shared model credential", "base_url": "https://models.example/v1",
            "encrypted": "private-key-ciphertext",
        }]})
        transport = httpx.ASGITransport(app=create_app(svc))
        path = "/api/v1/system/settings/export"
        async with (
            httpx.AsyncClient(transport=transport, base_url="http://test") as client,
            httpx.AsyncClient(transport=transport, base_url="http://test") as outsider,
        ):
            assert (await outsider.get(path)).status_code == 401
            assert (await outsider.get(path, headers={"X-DeltaRAG-Admin-Token": "deployment-token"})).status_code == 401
            await _register_admin(client)
            user, token = await svc.rbac.register(
                email="member@example.com", username="workspace-admin", password="testpassword",
            )
            await svc.rbac.update_user(user["user_id"], tenant_roles={"default": "admin"})
            assert (await outsider.get(path, headers={"Authorization": f"Bearer {token}"})).status_code == 403
            response = await client.get(path)
            assert response.status_code == 200, response.text
            assert response.headers["cache-control"] == "no-store"
            assert response.headers["content-disposition"].startswith('attachment; filename="deltarag-platform-config-')
            assert "private-" not in response.text
            assert "deployment-token" not in response.text
            settings = response.json()["settings"]
            assert settings["models"]["embedding"]["base_url"] == "https://models.example/v1"
            assert settings["storage"]["postgres_dsn"] == "postgresql://db.example:5432/delta"
            assert settings["lab"]["login_prism_stage"] is False
            assert settings["identity"]["oauth"]["github"]["client_id"] == "github-app"
            assert settings["identity"]["smtp"]["host"] == "mail.example"
            resources = response.json()["platform_resources"]
            assert [item["id"] for item in resources["models"]] == ["platform-model"]
            assert resources["mcp"][0]["endpoint_origin"] == "https://mcp.example"
            assert resources["provider_key_pool"][0]["label"] == "Shared model credential"
            svc.cfg.demo.enabled = True
            assert (await client.get(path)).status_code == 403
    finally:
        await svc.stop()


@pytest.mark.asyncio
async def test_platform_import_previews_before_applying_and_keeps_destination_secrets(tmp_path):
    svc = _make_service(tmp_path)
    svc.cfg.models.embedding.api_key = "destination-key"
    await svc.start()
    try:
        transport = httpx.ASGITransport(app=create_app(svc))
        path = "/api/v1/system/settings/import"
        async with (
            httpx.AsyncClient(transport=transport, base_url="http://test") as client,
            httpx.AsyncClient(transport=transport, base_url="http://test") as outsider,
        ):
            assert (await outsider.post(path, json={"snapshot": {}})).status_code == 401
            await _register_admin(client)
            member, token = await svc.rbac.register(
                email="member@example.com", username="workspace-admin", password="testpassword",
            )
            await svc.rbac.update_user(member["user_id"], tenant_roles={"default": "admin"})
            assert (await outsider.post(path, json={"snapshot": {}}, headers={
                "Authorization": f"Bearer {token}",
            })).status_code == 403
            export = await client.get("/api/v1/system/settings/export")
            snapshot = export.json()
            settings = snapshot["settings"]
            settings["lab"]["login_prism_stage"] = False
            settings["models"]["embedding"]["batch_size"] = 16
            settings["models"]["embedding"]["api_key"] = "foreign-key"
            settings["models"]["llm"]["base_url"] = "https://different.example/v1"
            settings["server"]["port"] = 12345

            preview = await client.post(path, json={"snapshot": snapshot})
            assert preview.status_code == 200, preview.text
            plan = preview.json()
            assert not plan["applied"] and svc.cfg.lab.login_prism_stage is True
            assert svc.cfg.models.embedding.batch_size == 8
            assert {change["path"] for change in plan["changes"]} == {
                "settings.lab.login_prism_stage", "settings.models.embedding.batch_size",
            }
            assert {"settings.server", "settings.models.llm"} <= set(plan["skipped"])
            assert "destination-key" not in preview.text and "foreign-key" not in preview.text

            snapshot["settings"]["engine"]["default_async_embed"] = True
            stale = await client.post(path, json={"snapshot": snapshot, "revision": plan["revision"]})
            assert stale.status_code == 409 and svc.cfg.lab.login_prism_stage is True
            plan = (await client.post(path, json={"snapshot": snapshot})).json()
            applied = await client.post(path, json={"snapshot": snapshot, "revision": plan["revision"]})
            assert applied.status_code == 200, applied.text
            assert applied.json()["applied"]
            assert svc.cfg.lab.login_prism_stage is False
            assert svc.cfg.models.embedding.batch_size == 16
            assert svc.cfg.models.embedding.api_key == "destination-key"
            assert svc.cfg.engine.default_async_embed is True
            assert svc.cfg.server.port != 12345
            assert svc.cfg.models.llm.base_url != "https://different.example/v1"

            invalid = await client.post(path, json={"snapshot": snapshot | {"schema_version": 2}})
            assert invalid.status_code == 422
            settings["lab"]["login_prism_stage"] = "false"
            invalid_field = await client.post(path, json={"snapshot": snapshot})
            assert invalid_field.status_code == 422
            assert svc.cfg.lab.login_prism_stage is False
    finally:
        await svc.stop()

    restarted = _make_service(tmp_path)
    await restarted.start()
    try:
        assert restarted.cfg.lab.login_prism_stage is False
        assert restarted.cfg.models.embedding.batch_size == 16
        assert restarted.cfg.models.embedding.api_key == "destination-key"
    finally:
        await restarted.stop()
