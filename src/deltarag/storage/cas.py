from __future__ import annotations

import asyncio
import hashlib
import uuid
from pathlib import Path
from typing import TYPE_CHECKING

from deltarag.config import StorageConfig
from deltarag.storage.adapters import RustFSBlobStore
from deltarag.storage.tenant_context import system_rls_bypass

if TYPE_CHECKING:
    from deltarag.storage.base import StorageBackend


class LocalCAS:
    backend_name = "local"

    """Content-Addressed Storage on local NVMe disk (`blobs/xx/yy/<sha256>.<ext>`).

    Deduplicates identical visual region crops across document versions (Copy-on-Write).
    """

    def __init__(self, root_dir: str | Path) -> None:
        self.root = Path(root_dir).resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def address(data: bytes, ext: str) -> tuple[str, str]:
        sha = hashlib.sha256(data).hexdigest()
        suffix = ext.lstrip(".").lower() or "png"
        return f"blobs/{sha[:2]}/{sha[2:4]}/{sha}.{suffix}", sha

    def put_bytes(self, data: bytes, ext: str = "png") -> tuple[str, str, int]:
        """Store bytes by SHA-256 content hash. Returns (blob_uri, sha256, byte_size)."""
        uri, sha = self.address(data, ext)
        full = self.resolve_path(uri)
        if not full.exists():
            full.parent.mkdir(parents=True, exist_ok=True)
            tmp = full.with_suffix(f"{full.suffix}.{uuid.uuid4().hex}.tmp")
            try:
                tmp.write_bytes(data)
                tmp.replace(full)
            finally:
                tmp.unlink(missing_ok=True)
        return uri, sha, len(data)

    def resolve_path(self, blob_uri: str) -> Path:
        """Resolve a `blobs/xx/yy/<sha>.png` URI safely within root_dir."""
        rel = blob_uri.removeprefix("blobs/").lstrip("/")
        candidate = (self.root / rel).resolve()
        if not candidate.is_relative_to(self.root):
            raise ValueError(f"Invalid blob_uri path traversal: {blob_uri}")
        return candidate

    def read_bytes(self, blob_uri: str) -> bytes | None:
        path = self.resolve_path(blob_uri)
        if not path.exists():
            return None
        return path.read_bytes()

    def delete_blob(self, blob_uri: str) -> bool:
        path = self.resolve_path(blob_uri)
        if path.exists():
            path.unlink()
            return True
        return False

    def stats(self) -> tuple[int, int]:
        """Return (file_count, total_bytes)."""
        count = 0
        total = 0
        for p in self.root.rglob("*"):
            if p.is_file() and p.name != ".gitkeep":
                count += 1
                total += p.stat().st_size
        return count, total


class MirroredRustFSCAS(LocalCAS):
    """Use RustFS for blob reads and writes, retaining a local copy for rollback."""

    backend_name = "rustfs_s3"

    def __init__(self, cfg: StorageConfig) -> None:
        super().__init__(cfg.cas_dir)
        self.remote = RustFSBlobStore(
            endpoint_url=cfg.s3_endpoint_url,
            bucket=cfg.s3_bucket,
            access_key=cfg.resolved_s3_access_key(),
            secret_key=cfg.resolved_s3_secret_key(),
            region=cfg.s3_region,
        )

    def put_bytes(self, data: bytes, ext: str = "png") -> tuple[str, str, int]:
        uri, digest, size = super().put_bytes(data, ext)
        self.remote.put_at_uri(uri, data)
        return uri, digest, size

    def read_bytes(self, blob_uri: str) -> bytes | None:
        self.resolve_path(blob_uri)
        data = self.remote.read_bytes(blob_uri)
        return data if data is not None else super().read_bytes(blob_uri)

    def delete_blob(self, blob_uri: str) -> bool:
        self.resolve_path(blob_uri)
        remote_deleted = self.remote.delete_blob(blob_uri)
        local_deleted = super().delete_blob(blob_uri)
        return remote_deleted or local_deleted

    def sync_existing(self) -> int:
        """Copy hash-verified source objects at their existing URIs, preserving database references."""
        paths = sorted(self.root.glob("[0-9a-f][0-9a-f]/[0-9a-f][0-9a-f]/*"))
        count = 0
        for path in paths:
            if not path.is_file() or not path.resolve().is_relative_to(self.root):
                continue
            digest = path.stem
            if len(digest) != 64 or path.parent.parent.name + path.parent.name != digest[:4]:
                continue
            uri = f"blobs/{path.relative_to(self.root).as_posix()}"
            data = path.read_bytes()
            if hashlib.sha256(data).hexdigest() != digest:
                raise ValueError(f"Local blob checksum mismatch: {uri}")
            existing = self.remote.read_bytes(uri)
            if existing is None:
                self.remote.put_at_uri(uri, data)
                existing = self.remote.read_bytes(uri)
            if existing is None or hashlib.sha256(existing).hexdigest() != digest:
                raise ValueError(f"RustFS blob checksum mismatch: {uri}")
            count += 1
        return count


async def purge_unreferenced_blob(storage: StorageBackend, cas: LocalCAS, uri: str) -> bool:
    with system_rls_bypass("Check all workspaces for references to a shared CAS blob"):
        if await storage.list_blob_acls(uri):
            return False
    return await asyncio.to_thread(cas.delete_blob, uri)


def create_cas(cfg: StorageConfig) -> LocalCAS:
    if cfg.object_store_backend == "rustfs_s3":
        return MirroredRustFSCAS(cfg)
    return LocalCAS(cfg.cas_dir)
