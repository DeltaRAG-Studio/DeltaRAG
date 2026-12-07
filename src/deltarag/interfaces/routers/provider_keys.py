from __future__ import annotations

from typing import Literal
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field, SecretStr, field_validator

from deltarag.engine.demo_mode import reject_in_demo_mode
from deltarag.engine.service import DeltaRAGService
from deltarag.interfaces.deps import RequestAccess
from deltarag.security import validate_provider_base_url


class ProviderKeyInput(BaseModel):
    provider: Literal["openai_compat", "dashscope", "deepseek", "jina", "vllm"]
    base_url: str = Field(min_length=1, max_length=300)
    label: str = Field(min_length=1, max_length=120)
    models: list[str] = Field(default_factory=list, max_length=100)
    enabled: bool = True
    key: SecretStr = SecretStr("")

    @field_validator("models")
    @classmethod
    def clean_models(cls, items: list[str]) -> list[str]:
        return list(dict.fromkeys(value.strip() for value in items if value.strip()))


def create_router(svc: DeltaRAGService, access: RequestAccess) -> APIRouter:
    router = APIRouter(prefix="/api/v1/platform/settings/provider-keys")
    pool = svc.provider_keys

    @router.get("")
    async def list_keys(request: Request):
        await access.require_settings_access(request)
        await pool.refresh()
        return pool.views()

    async def write(spec: ProviderKeyInput, key_id: str | None = None):
        try:
            fields = spec.model_dump(exclude={"key"})
            fields["base_url"] = validate_provider_base_url(
                spec.base_url, allow_local=svc.cfg.server.allow_local_provider_urls,
            ).rstrip("/")
            parsed = urlsplit(fields["base_url"])
            if parsed.username or parsed.password or parsed.query or parsed.fragment:
                raise ValueError("The model endpoint cannot include credentials, a query or a fragment.")
            fields["label"] = spec.label.strip()
            if not fields["label"]:
                raise ValueError("Enter a key label.")
            key = spec.key.get_secret_value().strip()
            if len(key) > 4096 or any(not 33 <= ord(char) <= 126 for char in key):
                raise ValueError("The API key must use printable ASCII without whitespace.")
            if key:
                fields["encrypted"] = svc.secret_box.encrypt(key)
            await pool.save(key_id, fields, require_existing=key_id is not None)
            return pool.views()
        except KeyError as exc:
            raise HTTPException(404, "Provider key not found.") from exc
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(409, str(exc)) from exc

    @router.post("")
    async def create_key(request: Request, spec: ProviderKeyInput):
        reject_in_demo_mode(svc, "Provider API key management")
        await access.require_settings_access(request)
        return await write(spec)

    @router.put("/{key_id}")
    async def update_key(request: Request, key_id: str, spec: ProviderKeyInput):
        reject_in_demo_mode(svc, "Provider API key management")
        await access.require_settings_access(request)
        return await write(spec, key_id)

    @router.delete("/{key_id}")
    async def delete_key(request: Request, key_id: str):
        reject_in_demo_mode(svc, "Provider API key management")
        await access.require_settings_access(request)
        try:
            await pool.save(key_id, None)
        except KeyError as exc:
            raise HTTPException(404, "Provider key not found.") from exc
        except RuntimeError as exc:
            raise HTTPException(409, str(exc)) from exc
        return pool.views()

    return router
