"""Typed path, cursor, and account-host checks. These never accept a fetch URL."""

from __future__ import annotations

import re

from deltarag.connectors.errors import ProviderFailure

_SEGMENT = re.compile(r"[\w. -]{1,120}")
_CURSOR = re.compile(r"^[A-Za-z0-9+/=_.~-]{1,2048}$")
_SHA = re.compile(r"[0-9a-f]{40}")
_GUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
_SHAREPOINT = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,40}[a-z0-9])?(?:-my)?\.sharepoint(?:-df)?\.com")
_SITE = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
_NOTION = re.compile(r"[0-9a-f]{8}-?[0-9a-f]{4}-?[0-9a-f]{4}-?[0-9a-f]{4}-?[0-9a-f]{12}")


def safe_docs_path(value: str) -> str:
    if value == "":
        return ""
    if value.startswith("/") or "\\" in value or "\x00" in value:
        raise ValueError("Connector configuration is invalid.")
    parts = [part for part in value.split("/") if part != ""]
    if not parts or any(part in {".", ".."} or not _SEGMENT.fullmatch(part) for part in parts):
        raise ValueError("Connector configuration is invalid.")
    return "/".join(parts)


def clean_cursor(value: str | None) -> str:
    if value is None or value == "":
        return ""
    if ".." in value or "://" in value or not _CURSOR.fullmatch(value):
        raise ProviderFailure("validation")
    return value


def require_git_ref(value: str) -> str:
    if _SHA.fullmatch(value):
        return value
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_./-]{0,99}", value) or any(
        not part or part.startswith(".") or part.endswith((".", ".lock"))
        for part in value.split("/")
    ) or ".." in value:
        raise ValueError("Connector configuration is invalid.")
    return value


def require_guid(value: str) -> str:
    lowered = value.lower()
    if not _GUID.fullmatch(lowered):
        raise ValueError("Connector configuration is invalid.")
    return lowered


def require_sharepoint_host(value: str) -> str:
    host = value.strip().rstrip(".").lower()
    if host != "api.onedrive.com" and not _SHAREPOINT.fullmatch(host):
        raise ValueError("Connector configuration is invalid.")
    return host


def sharepoint_download_hosts(account_host: str) -> set[str]:
    hosts = {account_host}
    label, _, rest = account_host.partition(".")
    if rest in {"sharepoint.com", "sharepoint-df.com"}:
        base = label.removesuffix("-my")
        hosts.add(f"{base}.{rest}")
        hosts.add(f"{base}-my.{rest}")
    return hosts


def require_site(value: str) -> str:
    site = value.strip().lower()
    if not _SITE.fullmatch(site):
        raise ValueError("Connector configuration is invalid.")
    return site


def require_notion_id(value: str) -> str:
    if not _NOTION.fullmatch(value):
        raise ProviderFailure("validation")
    return value


def google_download_host(host: str) -> bool:
    return host == "www.googleapis.com" or (
        host.endswith(".googleusercontent.com") and host.count(".") >= 2
    )
