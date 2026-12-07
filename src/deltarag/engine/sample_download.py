"""Fetch pinned overview sample packs from the DeltaRAG release tag.

Listing never calls this module's network reader. Import does, and only for
an allowlisted URL. Bytes are hash-checked before an atomic cache replace.
"""

from __future__ import annotations

import hashlib
import os
import tempfile
from collections.abc import Callable
from pathlib import Path
from urllib.parse import urlsplit

from deltarag import __version__

RELEASE_TAG = f"v{__version__}"
ALLOWED_HOST = "raw.githubusercontent.com"
REPO_PATH = f"/DeltaRAG-Studio/DeltaRAG/{RELEASE_TAG}/release/public-samples"
MAX_BYTES = 256 * 1024
TIMEOUT_SECONDS = 20.0

# sha256 of the source-controlled pack, and its document count.
REMOTE_PACKS: dict[str, tuple[str, int]] = {
    "beir_scifact": ("b58e4de0bb7783c79d82a3b1b4692f1dd85f483e1a4b08f93b9cfc79a7d1284b", 15),
    "beir_nfcorpus": ("ed09e3f9442de49bf2fd04a49e940e763800d12f335139e87ffc24a74c6f1c51", 20),
    "beir_fiqa": ("f501cc20bc206e6fb529dae21f3a9fb0782498114bb464ad53e83950c79847ea", 17),
    "hotpotqa_distractor": ("1654f8d9511d173df0d9a45cc04d87a5a5340876a962609e18779b65f880236c", 30),
}

Reader = Callable[[str], bytes]
_reader: Reader | None = None


class SampleFetchError(ValueError):
    """User-facing failure. The cache and database are left unchanged."""


def pack_url(dataset: str) -> str:
    if dataset not in REMOTE_PACKS:
        raise SampleFetchError(f"{dataset} is not a published sample pack.")
    return f"https://{ALLOWED_HOST}{REPO_PATH}/{dataset}.json"


def assert_allowed(url: str) -> str:
    parts = urlsplit(url)
    allowed = {pack_url(name) for name in REMOTE_PACKS}
    if (
        parts.scheme != "https"
        or parts.hostname != ALLOWED_HOST
        or parts.username
        or parts.password
        or parts.query
        or parts.fragment
        or parts.port not in (None, 443)
        or url not in allowed
    ):
        raise SampleFetchError("Sample URL is not on the release allowlist.")
    return url.rsplit("/", 1)[-1].removesuffix(".json")


def cache_dir() -> Path:
    if override := os.getenv("DELTARAG_PUBLIC_SAMPLE_CACHE"):
        return Path(override).expanduser().resolve()
    sqlite = os.getenv("DELTARAG_SQLITE_PATH", "./data/deltarag.db")
    return Path(sqlite).expanduser().resolve().parent / "public-sample-cache"


def cache_path(dataset: str) -> Path:
    if dataset not in REMOTE_PACKS:
        raise SampleFetchError(f"{dataset} is not a published sample pack.")
    root = cache_dir()
    path = (root / f"{dataset}.json").resolve()
    if not path.is_relative_to(root):
        raise SampleFetchError("Cache path escaped the sample cache.")
    return path


def _digest(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def read_cached(dataset: str) -> bytes | None:
    path = cache_path(dataset)
    try:
        with path.open("rb") as cached:
            payload = cached.read(MAX_BYTES + 1)
    except OSError:
        return None
    expected = REMOTE_PACKS[dataset][0]
    if len(payload) > MAX_BYTES or _digest(payload) != expected:
        return None
    return payload


def _write_atomic(path: Path, payload: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".partial")
    tmp = Path(name)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    except Exception:
        tmp.unlink(missing_ok=True)
        raise


def _read_bounded(url: str) -> bytes:
    import httpx

    assert_allowed(url)
    chunks: list[bytes] = []
    total = 0
    try:
        with (
            httpx.Client(timeout=TIMEOUT_SECONDS, follow_redirects=False) as client,
            client.stream("GET", url) as response,
        ):
            if response.status_code != 200:
                raise SampleFetchError(
                    f"Could not download the sample pack (HTTP {response.status_code})."
                )
            declared = response.headers.get("content-length")
            if declared:
                try:
                    if int(declared) > MAX_BYTES:
                        raise SampleFetchError("Sample response exceeds the size limit.")
                except ValueError as exc:
                    raise SampleFetchError("Sample response has an invalid length.") from exc
            for chunk in response.iter_bytes():
                total += len(chunk)
                if total > MAX_BYTES:
                    raise SampleFetchError("Sample response exceeds the size limit.")
                chunks.append(chunk)
    except SampleFetchError:
        raise
    except Exception as exc:
        raise SampleFetchError(f"Could not download the sample pack ({exc.__class__.__name__}).") from exc
    return b"".join(chunks)


def fetch_pack(dataset: str) -> bytes:
    url = pack_url(dataset)
    assert_allowed(url)
    reader = _reader or _read_bounded
    try:
        payload = reader(url)
    except SampleFetchError:
        raise
    except Exception as exc:
        raise SampleFetchError(
            f"Could not download {dataset}. It is still downloadable from {url}."
        ) from exc
    if not isinstance(payload, (bytes, bytearray)) or len(payload) > MAX_BYTES:
        raise SampleFetchError(f"{dataset} response exceeds the size limit. Nothing was saved.")
    body = bytes(payload)
    if _digest(body) != REMOTE_PACKS[dataset][0]:
        raise SampleFetchError(f"{dataset} did not match the pinned SHA-256. The download was discarded.")
    try:
        _write_atomic(cache_path(dataset), body)
    except OSError as exc:
        raise SampleFetchError(f"Could not write the sample cache for {dataset}.") from exc
    return body
