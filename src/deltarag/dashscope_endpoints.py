"""Endpoint and credential routing for the two public DashScope regions."""

from urllib.parse import urlsplit

DASHSCOPE_CN_HOST = "dashscope.aliyuncs.com"
DASHSCOPE_INTL_HOST = "dashscope-intl.aliyuncs.com"
DASHSCOPE_HOSTS = frozenset({DASHSCOPE_CN_HOST, DASHSCOPE_INTL_HOST})


def dashscope_host(url: str) -> str | None:
    endpoint = urlsplit(url)
    if endpoint.scheme == "https" and endpoint.hostname in DASHSCOPE_HOSTS:
        return endpoint.hostname
    return None


def dashscope_compatible_url(url: str) -> str:
    if "/compatible-mode/" in urlsplit(url).path:
        return url
    return f"https://{dashscope_host(url) or DASHSCOPE_CN_HOST}/compatible-mode/v1"


def compatible_model_base(url: str) -> str:
    """Use the OpenAI-compatible endpoint for models and chat on official native URLs."""
    path = urlsplit(url).path.rstrip("/")
    if dashscope_host(url) and (path == "/api/v1" or path.startswith("/api/v1/")):
        return dashscope_compatible_url(url)
    return url


def saved_model_endpoint_matches(
    provider: str, url: str, saved_provider: str, saved_url: str,
) -> bool:
    if provider == saved_provider and url.rstrip("/") == saved_url.rstrip("/"):
        return True
    host = dashscope_host(url)
    return bool(
        host and host == dashscope_host(saved_url)
        and {provider, saved_provider} <= {"dashscope", "openai_compat"}
    )


def dashscope_endpoint_changed(url: str, saved_url: str) -> bool:
    return dashscope_host(url) != dashscope_host(saved_url)


def dashscope_key_env(url: str, configured: str) -> str:
    if configured == "DASHSCOPE_API_KEY":
        host = dashscope_host(url)
        if host == DASHSCOPE_INTL_HOST:
            return "DASHSCOPE_INTL_API_KEY"
        if host != DASHSCOPE_CN_HOST:
            return ""
    if configured == "DASHSCOPE_INTL_API_KEY" and dashscope_host(url) != DASHSCOPE_INTL_HOST:
        return ""
    return configured
