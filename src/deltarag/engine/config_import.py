"""Plan imports of portable platform snapshots through the existing settings updater."""

from __future__ import annotations

import hashlib
import json
from typing import TYPE_CHECKING, Any

from pydantic import ValidationError

from deltarag.engine.config_export import _endpoint
from deltarag.models import SystemSettingsUpdateRequest
from deltarag.security import validate_provider_base_url

if TYPE_CHECKING:
    from deltarag.config import DeltaRAGConfig

MAX_IMPORT_BYTES = 1024 * 1024
_CORE = {
    "parser": ("backend", "enable_page_skip", "render_dpi", "min_text_chunk_chars", "max_text_chunk_chars"),
    "engine": ("default_fusion_mode", "default_tree_boost", "default_async_embed"),
    "lab": (),
}
_MODELS = {
    "embedding": ("batch_size", "timeout_seconds"),
    "reranker": ("top_n_candidates", "timeout_seconds"),
    "llm": ("default_model", "purposes", "extra_models", "timeout_seconds"),
    "web_search": ("max_results", "search_depth", "timeout_seconds"),
    "web_fetch": ("fallback_to_builtin", "timeout_seconds"),
}


class StaleConfigImport(ValueError):
    """The preview is no longer applicable to the current platform settings."""


def _object(value: Any, path: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise TypeError(f"{path} must be an object.")
    return value


def plan_config_import(
    cfg: DeltaRAGConfig, snapshot: dict[str, Any],
) -> tuple[SystemSettingsUpdateRequest, dict[str, Any]]:
    if snapshot.get("format") != "deltarag-platform-config" or type(snapshot.get("schema_version")) is not int:
        raise ValueError("Select an exported DeltaRAG platform configuration JSON file.")
    if snapshot["schema_version"] != 1:
        raise ValueError("This platform configuration version is unsupported.")
    settings = _object(snapshot.get("settings"), "settings")
    models = _object(settings.get("models", {}), "settings.models")
    changes: list[dict[str, Any]] = []
    skipped = [
        f"settings.{key}" for key in ("server", "storage", "auth", "demo", "identity") if key in settings
    ]
    if snapshot.get("platform_resources"):
        skipped.append("platform_resources")
    if "profiles" in models:
        skipped.append("settings.models.profiles")
    updates: dict[str, Any] = {}

    def record(path: str, current: dict[str, Any], value: dict[str, Any], fields: tuple[str, ...]) -> dict[str, Any]:
        patch = {}
        for field in fields:
            if field in value and (
                type(value[field]) is not type(current[field]) or value[field] != current[field]
            ):
                patch[field] = value[field]
                changes.append({"path": f"{path}.{field}", "before": current[field], "after": value[field]})
        return patch

    for name, supported in _CORE.items():
        if name not in settings:
            continue
        path = f"settings.{name}"
        supplied = _object(settings[name], path)
        current = getattr(cfg, name).model_dump(mode="json")
        fields = supported or tuple(current)
        if supplied.keys() - set(fields):
            skipped.append(f"{path}.*")
        if changed := record(path, current, supplied, fields):
            if name == "parser":
                merged = {key: changed.get(key, current[key]) for key in fields}
                if (
                    type(merged["render_dpi"]) is not int or not 72 <= merged["render_dpi"] <= 400
                    or type(merged["min_text_chunk_chars"]) is not int
                    or type(merged["max_text_chunk_chars"]) is not int
                    or merged["min_text_chunk_chars"] < 20
                    or merged["max_text_chunk_chars"] < merged["min_text_chunk_chars"] + 100
                ):
                    raise ValueError("Parser settings contain an invalid DPI or chunk size.")
                updates[name] = merged
            elif name == "lab":
                updates[name] = changed
            else:
                updates[name] = current | changed

    for name, fields in _MODELS.items():
        if name not in models:
            continue
        path = f"settings.models.{name}"
        supplied = _object(models[name], path)
        model = getattr(cfg.models, name)
        current = model.model_dump(mode="json", exclude={"api_key"})
        identity = {"provider": current["provider"]}
        if "model" in current:
            identity["model"] = current["model"]
        if "base_url" in current:
            identity["base_url"] = current["base_url"]
        # Reuse target credentials only for the already configured model endpoint.
        expected = identity | ({"base_url": _endpoint(identity["base_url"])} if "base_url" in identity else {})
        if any(supplied.get(key, val) != val for key, val in expected.items()):
            skipped.append(path)
            continue
        unsupported = current.keys() - identity.keys() - set(fields)
        for field in sorted(unsupported):
            if field in supplied and supplied[field] != current[field]:
                skipped.append(f"{path}.{field}")
        if name in {"embedding", "llm"} and identity["provider"] == "ollama":
            # The regular settings writer clears explicit Ollama keys; preserve the target configuration.
            if any(field in supplied and supplied[field] != current[field] for field in fields):
                skipped.append(path)
            continue
        if "base_url" in identity and (
            name != "web_search" and identity["provider"] not in {"mock", "none"}
            or name == "web_search" and identity["provider"] in {"exa", "tavily", "deepseek"}
        ):
            base = model.resolved_base_url() if name == "web_search" else identity["base_url"]
            try:
                validate_provider_base_url(base, allow_local=cfg.server.allow_local_provider_urls)
            except ValueError:
                if any(field in supplied and supplied[field] != current[field] for field in fields):
                    skipped.append(path)
                continue
        if changed := record(path, current, supplied, fields):
            updates[name] = identity | {field: changed.get(field, current[field]) for field in fields}

    try:
        update = SystemSettingsUpdateRequest.model_validate(updates, strict=True)
    except ValidationError as exc:
        fields = ", ".join(sorted({".".join(map(str, error["loc"])) for error in exc.errors()}))
        raise ValueError(f"Invalid values in configuration: {fields}.") from None

    fingerprint = hashlib.sha256(json.dumps(
        [changes, skipped, updates], sort_keys=True, ensure_ascii=True,
    ).encode()).hexdigest()
    return update, {"changes": changes, "skipped": skipped, "revision": fingerprint}
