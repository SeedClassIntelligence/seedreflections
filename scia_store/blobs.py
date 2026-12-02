"""Content-addressed blob storage for raw source archives, media, and backups.

Local deployments store verified SHA-256 blobs under the workspace's data directory.
Hosted deployments can swap in an S3 / Cloudflare R2 backend implementing the same
BlobStore protocol without changing archive ingestion or backup logic.
"""
from __future__ import annotations

import hashlib
import os
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol


@dataclass(frozen=True)
class StoredBlob:
    uri: str
    sha256: str
    byte_count: int


class BlobStore(Protocol):
    def put_bytes(self, workspace_id: str, data: bytes, suffix: str = "") -> StoredBlob: ...
    def put_file(self, workspace_id: str, source_path: str | Path, suffix: str = "") -> StoredBlob: ...
    def get_bytes(self, uri: str, expected_sha256: str | None = None) -> bytes: ...
    def exists(self, uri: str) -> bool: ...
    def delete(self, uri: str) -> bool: ...


def _safe_segment(value: str) -> str:
    cleaned = "".join(ch for ch in str(value or "") if ch.isalnum() or ch in {"-", "_"})
    if not cleaned:
        raise ValueError("Workspace identifier must contain alphanumeric characters")
    return cleaned


def _safe_suffix(suffix: str) -> str:
    cleaned = "".join(ch for ch in str(suffix or "").lower() if ch.isalnum() or ch == ".")
    if cleaned and not cleaned.startswith("."):
        cleaned = "." + cleaned
    return cleaned[:16]


class LocalBlobStore:
    """Content-addressed local disk store scoped by workspace_id."""

    def __init__(self, root_dir: str | Path):
        self.root_dir = Path(root_dir).resolve()

    def _path_for(self, workspace_id: str, digest: str, suffix: str) -> Path:
        ws = _safe_segment(workspace_id)
        ext = _safe_suffix(suffix)
        return self.root_dir / ws / digest[:2] / f"{digest}{ext}"

    def _resolve_uri(self, uri: str) -> Path:
        if not uri.startswith("local://"):
            raise ValueError("Unsupported local blob URI")
        rel = uri[len("local://"):].lstrip("/")
        candidate = (self.root_dir / rel).resolve()
        if not candidate.is_relative_to(self.root_dir):
            raise ValueError("Blob URI escapes storage root")
        return candidate

    def put_bytes(self, workspace_id: str, data: bytes, suffix: str = "") -> StoredBlob:
        payload = bytes(data)
        digest = hashlib.sha256(payload).hexdigest()
        dest = self._path_for(workspace_id, digest, suffix)
        dest.parent.mkdir(parents=True, exist_ok=True)
        if not dest.exists():
            tmp = dest.with_suffix(dest.suffix + ".tmp")
            tmp.write_bytes(payload)
            os.replace(tmp, dest)
        rel = dest.relative_to(self.root_dir).as_posix()
        return StoredBlob(uri=f"local://{rel}", sha256=digest, byte_count=len(payload))

    def put_file(self, workspace_id: str, source_path: str | Path, suffix: str = "") -> StoredBlob:
        src = Path(source_path)
        hasher = hashlib.sha256()
        total = 0
        with src.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                hasher.update(chunk)
                total += len(chunk)
        digest = hasher.hexdigest()
        dest = self._path_for(workspace_id, digest, suffix or src.suffix)
        dest.parent.mkdir(parents=True, exist_ok=True)
        if not dest.exists():
            tmp = dest.with_suffix(dest.suffix + ".tmp")
            shutil.copyfile(src, tmp)
            os.replace(tmp, dest)
        rel = dest.relative_to(self.root_dir).as_posix()
        return StoredBlob(uri=f"local://{rel}", sha256=digest, byte_count=total)

    def get_bytes(self, uri: str, expected_sha256: str | None = None) -> bytes:
        path = self._resolve_uri(uri)
        data = path.read_bytes()
        if expected_sha256:
            actual = hashlib.sha256(data).hexdigest()
            if actual != expected_sha256:
                raise ValueError("Blob integrity check failed: SHA-256 mismatch")
        return data

    def exists(self, uri: str) -> bool:
        try:
            return self._resolve_uri(uri).is_file()
        except ValueError:
            return False

    def delete(self, uri: str) -> bool:
        path = self._resolve_uri(uri)
        if path.is_file():
            path.unlink()
            return True
        return False
