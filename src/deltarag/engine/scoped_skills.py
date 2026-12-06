"""Scope-owned Skill records with version-checked writes."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal

from deltarag.engine.extensions import parse_uploaded_skill_file
from deltarag.models import CustomSkillCreateRequest, CustomSkillView
from deltarag.storage.base import StorageBackend

ScopeType = Literal["platform", "workspace", "personal"]


@dataclass(frozen=True)
class SkillScope:
    type: ScopeType
    id: str

    @property
    def key(self) -> str:
        if self.type == "platform":
            return "custom_skills"
        return f"custom_skills:{self.type}:{self.id}"


PLATFORM_SKILLS = SkillScope("platform", "platform")


class StaleSkillError(Exception):
    """The supplied version no longer matches the stored Skill."""


class ConcurrentSkillWriteError(Exception):
    """The scope changed repeatedly before a write could be committed."""


class ScopedSkills:
    def __init__(self, storage: StorageBackend):
        self.storage = storage

    async def _load(self, scope: SkillScope) -> tuple[list[dict[str, Any]], datetime | None]:
        row = await self.storage.get_setting(scope.key)
        if row is None:
            return [], None
        data, updated = row
        raw = data.get("items", []) if isinstance(data, dict) else data
        return [item for item in raw if isinstance(item, dict)] if isinstance(raw, list) else [], updated

    def _view(self, scope: SkillScope, item: dict[str, Any]) -> CustomSkillView:
        return CustomSkillView.model_validate({**item, "scope_type": scope.type, "scope_id": scope.id})

    async def list(self, scope: SkillScope) -> list[CustomSkillView]:
        items, _ = await self._load(scope)
        return [self._view(scope, item) for item in items]

    async def effective(self, workspace_id: str = "", user_id: str = "") -> list[CustomSkillView]:
        scopes = [PLATFORM_SKILLS]
        if workspace_id:
            scopes.append(SkillScope("workspace", workspace_id))
        if user_id:
            scopes.append(SkillScope("personal", user_id))
        return [skill for scope in scopes for skill in await self.list(scope)]

    async def create(
        self, scope: SkillScope, req: CustomSkillCreateRequest, *, source_filename: str = ""
    ) -> CustomSkillView:
        result = await self._append(scope, [(req, source_filename)])
        return result[0]

    async def _append(
        self, scope: SkillScope, entries: list[tuple[CustomSkillCreateRequest, str]],
        *, deduplicate: bool = False,
    ) -> list[CustomSkillView]:
        new_items = []
        for req, filename in entries:
            if not req.name.strip() or not req.prompt.strip():
                raise ValueError("A Skill needs a name and prompt.")
            new_items.append({
                **req.model_dump(exclude={"id", "source_filename"}),
                "id": f"skill_{uuid.uuid4().hex[:10]}",
                "name": req.name.strip(),
                "description": req.description.strip(),
                "prompt": req.prompt.strip(),
                "source_filename": filename,
                "updated_at": datetime.now(UTC).isoformat(),
                "version": 1,
            })
        for _ in range(8):
            items, updated = await self._load(scope)
            existing = {item.get("source_filename") for item in items} if deduplicate else set()
            added = [item for item in new_items if item["source_filename"] not in existing]
            if not added:
                return []
            if await self.storage.compare_and_put_setting(scope.key, {"items": [*items, *added]}, updated):
                return [self._view(scope, item) for item in added]
        raise ConcurrentSkillWriteError

    @staticmethod
    def _parse(filename: str, text: str) -> CustomSkillCreateRequest:
        name, description, prompt = parse_uploaded_skill_file(filename, text)
        return CustomSkillCreateRequest(name=name[:120], description=description[:240], prompt=prompt[:12000])

    async def upload(self, scope: SkillScope, filename: str, text: str) -> CustomSkillView:
        return await self.create(scope, self._parse(filename, text), source_filename=filename)

    async def import_github(self, scope: SkillScope, files: list[tuple[str, str]]) -> list[CustomSkillView]:
        from pathlib import PurePosixPath

        entries = [(self._parse(f"{PurePosixPath(path).parent.name}.md", text), path) for path, text in files]
        return await self._append(scope, entries, deduplicate=True)

    async def change(
        self, scope: SkillScope, skill_id: str, patch: dict[str, Any] | None, *, version: int | None = None
    ) -> CustomSkillView:
        for _ in range(8):
            items, updated = await self._load(scope)
            index = next((i for i, item in enumerate(items) if item.get("id") == skill_id), None)
            if index is None:
                raise KeyError(skill_id)
            item = items[index]
            current = item.get("version", 1)
            if version is not None and current != version:
                raise StaleSkillError
            if patch is None:
                del items[index]
            else:
                item = {**item, **patch, "updated_at": datetime.now(UTC).isoformat(), "version": current + 1}
                items[index] = item
            if await self.storage.compare_and_put_setting(scope.key, {"items": items}, updated):
                return self._view(scope, item)
        raise ConcurrentSkillWriteError
