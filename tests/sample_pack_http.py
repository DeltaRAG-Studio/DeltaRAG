"""Install a local stand-in for the release-tag sample reader."""

from pathlib import Path

import pytest

from deltarag.engine import sample_download

ROOT = Path(__file__).resolve().parents[1] / "release" / "public-samples"


def isolate_cache(monkeypatch: pytest.MonkeyPatch, cache: Path, reader) -> None:
    monkeypatch.setattr(sample_download, "cache_dir", lambda: cache)
    monkeypatch.setattr(sample_download, "_reader", reader)


def release_bytes(calls: list[str]):
    def reader(url: str) -> bytes:
        calls.append(url)
        sample_download.assert_allowed(url)
        return (ROOT / url.rsplit("/", 1)[-1]).read_bytes()

    return reader
