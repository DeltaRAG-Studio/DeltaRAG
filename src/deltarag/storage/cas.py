from __future__ import annotations

from pathlib import Path

from deltarag.engine.hasher import compute_sha256


class LocalCAS:
    """Content-Addressed Storage on local NVMe disk (`blobs/xx/yy/<sha256>.<ext>`).

    Deduplicates identical visual region crops across document versions (Copy-on-Write).
    """

    def __init__(self, root_dir: str | Path) -> None:
        self.root = Path(root_dir).resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def put_bytes(self, data: bytes, ext: str = "png") -> tuple[str, str, int]:
        """Store bytes by SHA-256 content hash. Returns (blob_uri, sha256, byte_size)."""
        sha = compute_sha256(data)
        ext_clean = ext.lstrip(".").lower() or "png"
        rel = Path(sha[:2]) / sha[2:4] / f"{sha}.{ext_clean}"
        full = self.root / rel
        if not full.exists():
            full.parent.mkdir(parents=True, exist_ok=True)
            tmp = full.with_suffix(f".{ext_clean}.tmp")
            tmp.write_bytes(data)
            tmp.replace(full)
        uri = f"blobs/{rel.as_posix()}"
        return uri, sha, len(data)

    def resolve_path(self, blob_uri: str) -> Path:
        """Resolve a `blobs/xx/yy/<sha>.png` URI safely within root_dir."""
        rel = blob_uri.removeprefix("blobs/").lstrip("/")
        candidate = (self.root / rel).resolve()
        if not str(candidate).startswith(str(self.root)):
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
