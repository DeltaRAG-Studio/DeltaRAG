"""Provision the workspace owned by a new account within the RBAC transaction."""

from __future__ import annotations

import re
import uuid
from typing import Any


def provision_home_workspace(
    state: dict[str, Any], user: dict[str, Any], *, name: str = "", use_default: bool = False,
) -> None:
    display_name = (name.strip() or user["username"])[:60]
    if use_default:
        home = next(tenant for tenant in state["tenants"] if tenant["tenant_id"] == "default")
        if name.strip():
            home["name"] = display_name
    else:
        suffix = uuid.uuid4().hex[:10]
        stem = re.sub(r"[^a-z0-9]+", "-", display_name.lower()).strip("-")[:24].rstrip("-")
        home = {
            "tenant_id": f"tn_{suffix}",
            "name": display_name,
            "slug": f"{stem or 'workspace'}-{suffix}",
            "plan": "personal",
            "created_at": user["created_at"],
        }
        state["tenants"].append(home)
    home["owner_user_id"] = user["user_id"]
    home_id = home["tenant_id"]
    membership = user.get("tenant_id")
    user["home_tenant_id"] = home_id
    user["tenant_id"] = membership or home_id
    memberships = user.get("tenant_ids") or ([membership] if membership else [])
    user["tenant_ids"] = list(dict.fromkeys([home_id, *filter(None, memberships)]))
    user.setdefault("tenant_roles", {})[home_id] = "admin"
