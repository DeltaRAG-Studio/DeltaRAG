from __future__ import annotations

import base64
import hashlib
import ipaddress
import os
from pathlib import Path
from typing import Literal
from urllib.parse import urlparse

from cryptography.fernet import Fernet, InvalidToken

ENC_PREFIX = "enc:v1:"

# Cloud instance metadata hostnames & IPs (AWS, GCP, Azure, Alibaba Cloud ECS)
_BLOCKED_METADATA_HOSTS = frozenset(
    {
        "169.254.169.254",
        "100.100.100.200",
        "metadata.google.internal",
        "metadata.goog",
        "metadata",
        "instance-data",
        "fd00:ec2::254",
    }
)

_METADATA_NETWORKS = (
    ipaddress.ip_network("169.254.0.0/16"),
    ipaddress.ip_network("100.100.100.200/32"),
    ipaddress.ip_network("fe80::/10"),
    ipaddress.ip_network("fd00:ec2::/32"),
)


def _derive_fernet_key(raw: str) -> bytes:
    """Accept a valid Fernet key directly, or derive a 32-byte URL-safe key via SHA-256."""
    encoded = raw.strip().encode("utf-8")
    try:
        Fernet(encoded)
        return encoded
    except Exception:
        digest = hashlib.sha256(encoded).digest()
        return base64.urlsafe_b64encode(digest)


def mask_secret(plain: str | None) -> str:
    """Return a non-reversible masked preview of an API key for UI display."""
    if not plain:
        return ""
    s = plain.strip()
    if not s:
        return ""
    if len(s) <= 8:
        return "•" * len(s)
    if s.startswith("sk-"):
        return f"sk-••••••{s[-4:]}"
    return f"{s[:3]}••••••{s[-4:]}"


class SecretBox:
    """Fernet (AES-128-CBC + HMAC-SHA256) secret encryption helper for UI-managed API keys."""

    def __init__(
        self,
        key_path: str | Path = "./data/.master.key",
        env_var: str = "DELTARAG_MASTER_KEY",
    ) -> None:
        self.key_path = Path(key_path)
        self.env_var = env_var
        self._fernet: Fernet | None = None
        self._source: Literal["env", "file"] = "file"

    @property
    def source(self) -> Literal["env", "file"]:
        self._ensure_fernet()
        return self._source

    def _ensure_fernet(self) -> Fernet:
        if self._fernet is not None:
            return self._fernet

        env_val = os.getenv(self.env_var, "").strip()
        if env_val:
            self._fernet = Fernet(_derive_fernet_key(env_val))
            self._source = "env"
            return self._fernet

        self.key_path.parent.mkdir(parents=True, exist_ok=True)
        if self.key_path.exists():
            key_bytes = self.key_path.read_bytes().strip()
            self._fernet = Fernet(key_bytes)
        else:
            key_bytes = Fernet.generate_key()
            flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
            fd = os.open(str(self.key_path), flags, 0o600)
            try:
                os.write(fd, key_bytes + b"\n")
            finally:
                os.close(fd)
            try:
                os.chmod(self.key_path, 0o600)
            except OSError:
                pass
            self._fernet = Fernet(key_bytes)
        self._source = "file"
        return self._fernet

    def encrypt(self, plain: str) -> str:
        """Encrypt a plaintext secret with `enc:v1:` prefix. Empty strings stay empty."""
        val = plain.strip()
        if not val:
            return ""
        if val.startswith(ENC_PREFIX):
            return val
        token = self._ensure_fernet().encrypt(val.encode("utf-8")).decode("ascii")
        return f"{ENC_PREFIX}{token}"

    def decrypt(self, stored: str | None) -> str:
        """Decrypt an `enc:v1:` token, or return raw value if unencrypted."""
        if not stored:
            return ""
        val = stored.strip()
        if not val:
            return ""
        if not val.startswith(ENC_PREFIX):
            return val
        token = val[len(ENC_PREFIX) :].encode("ascii")
        try:
            return self._ensure_fernet().decrypt(token).decode("utf-8")
        except InvalidToken as exc:
            raise ValueError(
                "Failed to decrypt stored API key. Ensure DELTARAG_MASTER_KEY or "
                f"{self.key_path} matches the key used to encrypt settings."
            ) from exc


def validate_provider_base_url(url: str, *, allow_local: bool = True) -> str:
    """Validate provider `base_url` against scheme abuse and cloud-metadata SSRF attacks."""
    cleaned = url.strip()
    if not cleaned:
        raise ValueError("Provider base_url cannot be empty.")

    parsed = urlparse(cleaned)
    if parsed.scheme not in {"http", "https"}:
        raise ValueError(
            f"Unsupported URL scheme '{parsed.scheme}'. Only http:// and https:// are allowed."
        )
    if not parsed.hostname:
        raise ValueError(f"Invalid provider base_url (missing host): {cleaned}")

    host = parsed.hostname.lower().rstrip(".")
    if host in _BLOCKED_METADATA_HOSTS:
        raise ValueError(f"Blocked cloud metadata host in base_url: {host}")

    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        ip = None

    if ip is not None:
        for net in _METADATA_NETWORKS:
            if ip in net:
                raise ValueError(f"Blocked link-local / metadata IP in base_url: {ip}")
        if not allow_local and (
            ip.is_loopback or ip.is_private or ip.is_link_local or ip.is_unspecified
        ):
            raise ValueError(
                f"Local/private IP '{ip}' is disabled when allow_local_provider_urls=false."
            )
    elif not allow_local and host in {"localhost", "localhost.localdomain", "host.docker.internal"}:
        raise ValueError(f"Local host '{host}' is disabled when allow_local_provider_urls=false.")

    return cleaned.rstrip("/")
