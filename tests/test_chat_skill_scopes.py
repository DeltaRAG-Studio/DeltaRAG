from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from test_scoped_settings_and_mcp import make_config, register

from deltarag.config import LLMModelConfig, PurposeModelConfig
from deltarag.engine.service import DeltaRAGService
from deltarag.interfaces.api import create_app

PLATFORM = "/api/v1/platform/settings"
WORKSPACE = "/api/v1/workspaces/default/settings"
PERSONAL = "/api/v1/me/settings"


def _marker(name: str) -> str:
    return f"scope-fixture-prompt-{name}."


@dataclass
class SkillFixture:
    client: TestClient
    admin: dict[str, str]
    alice: dict[str, str]
    other_workspace: str
    ids: dict[str, str]

    def meta(self) -> dict[str, dict]:
        response = self.client.get("/api/v1/chat/meta", headers=self.alice)
        assert response.is_success, response.text
        return {skill["id"]: skill for skill in response.json()["skills"]}

    def assert_custom_skills(self, *expected: str) -> None:
        assert {
            skill_id for skill_id, skill in self.meta().items() if not skill["builtin"]
        } == {self.ids[name] for name in expected}


@pytest.fixture
def skill_fixture(tmp_path: Path) -> Iterator[SkillFixture]:
    cfg = make_config(tmp_path)
    cfg.models.llm = LLMModelConfig(
        provider="ollama",
        model="fixture-chat",
        base_url="http://127.0.0.1:11434",
        purposes={name: PurposeModelConfig(enabled=False) for name in ("title", "follow_ups")},
    )
    with TestClient(create_app(DeltaRAGService(cfg))) as client:
        admin = register(client, "owner")
        alice = register(client, "alice")
        bob = register(client, "bob")
        response = client.post("/api/v1/tenants", headers=admin, json={"name": "Second workspace"})
        assert response.is_success, response.text
        other_workspace = response.json()["tenant_id"]
        other_settings = f"/api/v1/workspaces/{other_workspace}/settings"
        alice_user_id = client.get("/api/v1/auth/status", headers=alice).json()["current_user"]["user_id"]
        response = client.patch(
            f"/api/v1/admin/users/{alice_user_id}",
            headers=admin,
            json={"tenant_ids": ["default", other_workspace]},
        )
        assert response.is_success, response.text

        response = client.post("/api/v1/auth/switch-tenant", headers=alice, json={"tenant_id": "default"})
        assert response.is_success, response.text

        ids = {}
        for name, path, headers in (
            ("platform", PLATFORM, admin),
            ("workspace", WORKSPACE, admin),
            ("other-workspace", other_settings, admin),
            ("personal", PERSONAL, alice),
            ("other-personal", PERSONAL, bob),
            ("disabled-platform", PLATFORM, admin),
            ("disabled-workspace", WORKSPACE, admin),
            ("disabled-personal", PERSONAL, alice),
        ):
            if name == "platform":
                response = client.post(
                    f"{path}/skills/upload",
                    headers=headers,
                    files={
                        "file": (
                            "audit.md",
                            f"---\nname: audit\ndescription: Review source evidence\n---\n{_marker(name)}",
                        )
                    },
                )
            else:
                response = client.post(
                    f"{path}/skills",
                    headers=headers,
                    json={"name": name, "prompt": _marker(name), "enabled": not name.startswith("disabled")},
                )
            assert response.is_success, response.text
            ids[name] = response.json()["id"]

        yield SkillFixture(client, admin, alice, other_workspace, ids)


def test_chat_skill_metadata_tracks_active_workspace_and_policies(skill_fixture: SkillFixture) -> None:
    fixture = skill_fixture
    fixture.assert_custom_skills("platform", "workspace", "personal")
    rows = fixture.meta()
    assert rows[fixture.ids["platform"]] == {
        "id": fixture.ids["platform"],
        "builtin": False,
        "scope_type": "platform",
        "name_zh": "audit",
        "name_en": "audit",
        "desc_zh": "Review source evidence",
        "desc_en": "Review source evidence",
        "source_filename": "audit.md",
    }
    assert rows[fixture.ids["workspace"]]["scope_type"] == "workspace"
    assert rows[fixture.ids["personal"]]["scope_type"] == "personal"
    assert rows["kb_researcher"]["builtin"] is True
    assert rows["kb_researcher"]["scope_type"] == "platform"
    assert "prompt" not in rows["kb_researcher"]

    response = fixture.client.post(
        "/api/v1/auth/switch-tenant",
        headers=fixture.alice,
        json={"tenant_id": fixture.other_workspace},
    )
    assert response.is_success, response.text
    fixture.assert_custom_skills("platform", "other-workspace", "personal")

    response = fixture.client.put(
        f"/api/v1/workspaces/{fixture.other_workspace}/settings/policy",
        headers=fixture.admin,
        json={"allow_personal": False, "blocked_ids": ["kb_researcher", fixture.ids["other-workspace"]]},
    )
    assert response.is_success, response.text
    fixture.assert_custom_skills("platform")
    assert "kb_researcher" not in fixture.meta()

    response = fixture.client.put(
        f"{PLATFORM}/policy", headers=fixture.admin, json={"disabled_resources": ["skills"]},
    )
    assert response.is_success, response.text
    assert fixture.meta() == {}


def test_chat_stream_only_applies_visible_selected_skills(skill_fixture: SkillFixture, monkeypatch: pytest.MonkeyPatch) -> None:
    fixture = skill_fixture
    captured_prompts: list[str] = []

    @asynccontextmanager
    async def mock_chat_response(client, url, headers, payload):
        captured_prompts.append(payload["messages"][0]["content"])
        yield httpx.Response(200, text='data: {"choices":[{"delta":{"content":"OK"}}]}\n\ndata: [DONE]\n\n')

    monkeypatch.setattr("deltarag.engine.chat_engine._chat_response", mock_chat_response)

    def turn(*expected: str, explicit: bool = True) -> None:
        data = {"message": "Review the policy.", "enabled_tools": "[]"}
        if explicit:
            data["enabled_skills"] = json.dumps([*fixture.ids.values(), "unknown-skill", "kb_researcher"])
        response = fixture.client.post(
            f"/api/v1/chat/conversations/{uuid4()}/stream",
            headers=fixture.alice,
            data=data,
        )
        assert response.is_success, response.text
        events = [
            json.loads(line.removeprefix("data: "))
            for line in response.text.splitlines() if line.startswith("data: ")
        ]
        assert events[-1]["type"] == "done", events
        system_prompt = captured_prompts[-1]
        assert {name for name in fixture.ids if _marker(name) in system_prompt} == set(expected)
        assert ("Ground every factual claim" in system_prompt) == bool(expected)

    turn("platform", "workspace", "personal")
    turn("platform", "workspace", "personal", explicit=False)
    blocked = fixture.client.put(
        f"{WORKSPACE}/policy",
        headers=fixture.admin,
        json={"allow_personal": False, "blocked_ids": [fixture.ids["platform"]]},
    )
    assert blocked.is_success, blocked.text
    turn("workspace")
    disabled = fixture.client.put(
        f"{PLATFORM}/policy", headers=fixture.admin, json={"disabled_resources": ["skills"]},
    )
    assert disabled.is_success, disabled.text
    turn()
    assert len(captured_prompts) == 4


@pytest.mark.parametrize("raw", ["broken JSON", '{"skill":true}', "[{}]"])
def test_malformed_chat_skill_selections_are_rejected_before_start(
    skill_fixture: SkillFixture, raw: str,
) -> None:
    fixture = skill_fixture
    conversation_id = str(uuid4())
    response = fixture.client.post(
        f"/api/v1/chat/conversations/{conversation_id}/stream",
        headers=fixture.alice,
        data={"message": "Review the policy.", "enabled_skills": raw},
    )
    assert response.status_code == 422
    response = fixture.client.get("/api/v1/chat/conversations", headers=fixture.alice)
    assert response.is_success, response.text
    assert all(row["conversation_id"] != conversation_id for row in response.json())
