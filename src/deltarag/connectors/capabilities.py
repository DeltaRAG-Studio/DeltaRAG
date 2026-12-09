"""Frontend provider schema and the import handoff."""

from __future__ import annotations

from typing import Any

from deltarag.connectors.models import CONFIGS, ENV_FIELDS

_FIELDS: dict[str, list[dict[str, object]]] = {
    "github": [
        {"name": "owner", "type": "string", "required": True},
        {"name": "repo", "type": "string", "required": True},
        {"name": "ref", "type": "string", "required": True},
        {"name": "docs_path", "type": "path", "required": False},
        {"name": "allow_repo_root", "type": "boolean", "required": False},
    ],
    "google_drive": [{"name": "folder_id", "type": "string", "required": True}],
    "microsoft_graph": [
        {"name": "drive_id", "type": "string", "required": True},
        {"name": "account_host", "type": "sharepoint_host", "required": True},
        {"name": "directory_id", "type": "guid", "required": False},
        {"name": "folder_id", "type": "string", "required": False},
    ],
    "notion": [{"name": "root_page_id", "type": "string", "required": True}],
    "feishu": [
        {"name": "region", "type": "feishu_or_lark", "required": False},
        {"name": "folder_token", "type": "string", "required": True},
    ],
    "confluence": [
        {"name": "site", "type": "atlassian_site", "required": True},
        {"name": "root_page_id", "type": "string", "required": True},
        {"name": "email", "type": "email", "required": True},
    ],
}
_SECRETS = {
    "github": ["token"],
    "google_drive": ["token", "refresh_token", "client_id", "client_secret"],
    "microsoft_graph": ["token", "refresh_token", "client_id", "client_secret"],
    "notion": ["token"],
    "feishu": ["app_id", "app_secret"],
    "confluence": ["api_token"],
}
_PREFIXES = {
    "github": {"GITHUB"},
    "google_drive": {"GOOGLE"},
    "microsoft_graph": {"GRAPH"},
    "notion": {"NOTION"},
    "feishu": {"FEISHU", "LARK"},
    "confluence": {"CONFLUENCE"},
}
_HOSTS = {
    "github": ["api.github.com"],
    "google_drive": ["oauth2.googleapis.com", "www.googleapis.com"],
    "microsoft_graph": ["graph.microsoft.com", "login.microsoftonline.com"],
    "notion": ["api.notion.com"],
    "feishu": ["open.feishu.cn", "open.larksuite.com"],
    "confluence": ["{site}.atlassian.net"],
}
_LABELS = {
    "github": "GitHub",
    "google_drive": "Google Drive",
    "microsoft_graph": "Microsoft SharePoint / OneDrive",
    "notion": "Notion",
    "feishu": "Feishu / Lark",
    "confluence": "Confluence Cloud",
}
_SITES = {
    "github": "https://github.com/settings/personal-access-tokens",
    "google_drive": "https://console.cloud.google.com/apis/credentials",
    "microsoft_graph": "https://portal.azure.com/#view/Microsoft_AAD_RegisteredApps/ApplicationsListBlade",
    "notion": "https://www.notion.so/profile/integrations",
    "feishu": "https://open.feishu.cn/app",
    "confluence": "https://id.atlassian.com/manage-profile/security/api-tokens",
}
# GitHub has a recorded upstream check. The other providers are usable, but
# they have not had a real-account import, poll, and revoke pass.
_MATURITY = {
    "github": "ga",
    "google_drive": "beta",
    "microsoft_graph": "beta",
    "notion": "beta",
    "feishu": "beta",
    "confluence": "beta",
}


def provider_label(record: dict[str, Any]) -> str:
    provider = record["provider"]
    config = record["config"]
    if provider == "microsoft_graph":
        return "OneDrive" if config.get("account_host") == "api.onedrive.com" else "SharePoint / OneDrive"
    if provider == "feishu":
        return "Lark" if config.get("region") == "lark" else "飞书"
    return _LABELS[provider]


IMPORT_METHOD = {
    "fetch_items": "deltarag.connectors.fetch_items",
    "download_item": "deltarag.connectors.download_item",
    "admit_import": "deltarag.connectors.admit_import",
    "enqueue": "DeltaRAGService.enqueue_file_ingest",
    "queue": "IngestWorker.enqueue",
    "storage": "StorageBackend.create_ingest_job",
    "external_id_field": "external_id",
    "source_identity_field": "source_identity",
    "upstream_fingerprint_field": "fingerprint",
    "content_fingerprint_field": "content_fingerprint",
}


def provider_catalog() -> dict[str, Any]:
    providers = []
    for name in CONFIGS:
        env = sorted(
            item
            for items in ENV_FIELDS.values()
            for item in items
            if item.split("_")[0] in _PREFIXES[name]
        )
        providers.append(
            {
                "id": name,
                "label": _LABELS[name],
                "maturity": _MATURITY[name],
                "read_only": True,
                "capabilities": ["list", "download", "poll"],
                "config_fields": _FIELDS[name],
                "secret_fields": _SECRETS[name],
                "env": env,
                "hosts": _HOSTS[name],
                "site_url": _SITES[name],
            }
        )
    return {"import_method": IMPORT_METHOD, "providers": providers}
