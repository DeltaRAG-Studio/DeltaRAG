"""Terms required for new accounts created by an OAuth provider."""

from typing import Any

TERMS_VERSION = "2026-12-06"


def required_terms(user: dict[str, Any]) -> str | None:
    return TERMS_VERSION if user.get("oauth_terms_pending") else None
