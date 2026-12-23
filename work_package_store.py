"""Work-package thread reconstruction for SeedReflections.

Preserves and reconstructs complete AI threads as unified work packages:
  - conversation turns (via archive_store / tenant_archive_store)
  - uploaded files & images (ChatGPT metadata.attachments + .dat blobs, Claude attachments/files, Antigravity .user_uploaded)
  - pasted documents (Claude inline extracted_content, pasted docs)
  - AI-generated files & artifacts (Claude tool_use artifacts with create/update/rewrite reconstruction,
    ChatGPT sandbox:/mnt/data/* outputs & generated asset_pointers, Antigravity session artifacts)
  - honest per-thread file coverage (referenced / recovered / missing) — never silently drops references
    and never marks a thread complete when referenced file bytes are absent.

All queries and blob writes are strictly scoped by `workspace_id` ("local" for local mode,
tenant workspace ID for hosted/enterprise mode).
"""

from __future__ import annotations

import hashlib
import json
import mimetypes
import os
import re
import shutil
import sqlite3
import tempfile
import zipfile
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable
import uuid

import archive_store

_TEXT_EXTENSIONS = {
    ".txt", ".md", ".markdown", ".csv", ".tsv", ".log", ".xml", ".json", ".jsonl",
    ".yaml", ".yml", ".toml", ".ini", ".cfg", ".conf", ".env",
    ".py", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".html", ".htm", ".css", ".scss",
    ".sql", ".sh", ".bash", ".ps1", ".bat", ".cmd",
    ".java", ".kt", ".go", ".rs", ".c", ".h", ".cpp", ".hpp", ".cs", ".rb", ".php", ".swift",
    ".r", ".tex", ".rst", ".svg", ".mermaid",
}
_EXTRACTABLE_DOC_EXTENSIONS = {".pdf", ".docx", ".xlsx", ".xlsm", ".rtf", ".html", ".htm"}
_IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".svg", ".ico", ".avif"}
_MAX_EXTRACT_BYTES = 25 * 1024 * 1024
_MAX_STORED_TEXT_CHARS = 500_000
HOSTED_STORAGE_BYTES = int(os.environ.get("SEED_REFLECTIONS_HOSTED_STORAGE_BYTES", str(5 * 1024 * 1024 * 1024)))


class StorageQuotaExceededError(Exception):
    """Raised before writing a blob when a hosted workspace would exceed its storage quota."""


class StorageUsageUnavailableError(Exception):
    """Raised when hosted workspace storage usage cannot be verified (fail closed)."""

_STATUS_RANK = {
    "failed": 0,
    "reference_only_missing": 1,
    "inline_text_recovered": 2,
    "recovered_bytes": 3,
}

_SANDBOX_LINK_RE = re.compile(r"sandbox:/mnt/data/([^\s\)\]\">\'`]+)")

_CLAUDE_TYPE_EXT = {
    "text/markdown": ".md",
    "text/plain": ".txt",
    "text/html": ".html",
    "text/css": ".css",
    "text/csv": ".csv",
    "image/svg+xml": ".svg",
    "application/json": ".json",
    "application/vnd.ant.mermaid": ".mmd",
    "application/vnd.ant.react": ".tsx",
    "application/javascript": ".js",
    "text/javascript": ".js",
    "text/x-python": ".py",
}
_LANG_EXT = {
    "python": ".py", "py": ".py", "javascript": ".js", "js": ".js",
    "typescript": ".ts", "ts": ".ts", "tsx": ".tsx", "jsx": ".jsx",
    "html": ".html", "css": ".css", "json": ".json", "yaml": ".yaml", "yml": ".yml",
    "markdown": ".md", "md": ".md", "sql": ".sql", "bash": ".sh", "sh": ".sh",
    "powershell": ".ps1", "svg": ".svg", "mermaid": ".mmd", "rust": ".rs", "go": ".go",
    "java": ".java", "c": ".c", "cpp": ".cpp", "csharp": ".cs", "ruby": ".rb", "php": ".php",
}


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _db_path() -> Path:
    return Path(archive_store.DB_PATH)


@contextmanager
def _connect():
    db_file = _db_path()
    db_file.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(db_file, timeout=30)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA journal_mode=WAL")
    try:
        yield db
        db.commit()
    finally:
        db.close()


def initialize() -> None:
    with _connect() as db:
        db.executescript(
            """
            CREATE TABLE IF NOT EXISTS work_package_attachments(
              id TEXT PRIMARY KEY,
              workspace_id TEXT NOT NULL,
              conversation_id TEXT NOT NULL,
              conversation_source_id TEXT,
              message_source_id TEXT,
              message_ordinal INTEGER NOT NULL DEFAULT -1,
              provider_file_id TEXT,
              direction TEXT NOT NULL DEFAULT 'uploaded',
              kind TEXT NOT NULL DEFAULT 'file',
              filename TEXT NOT NULL,
              mime_type TEXT NOT NULL DEFAULT 'application/octet-stream',
              byte_size INTEGER NOT NULL DEFAULT 0,
              expected_byte_size INTEGER,
              sha256 TEXT,
              blob_path TEXT,
              extracted_text TEXT,
              status TEXT NOT NULL DEFAULT 'reference_only_missing',
              source_origin TEXT NOT NULL DEFAULT 'export_json',
              version_label TEXT,
              metadata_json TEXT NOT NULL DEFAULT '{}',
              created_at TEXT NOT NULL,
              updated_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS wp_att_ws_conv
              ON work_package_attachments(workspace_id, conversation_id, message_ordinal);
            CREATE INDEX IF NOT EXISTS wp_att_ws_src
              ON work_package_attachments(workspace_id, conversation_source_id);
            CREATE INDEX IF NOT EXISTS wp_att_ws_pfid
              ON work_package_attachments(workspace_id, provider_file_id);
            CREATE INDEX IF NOT EXISTS wp_att_ws_status
              ON work_package_attachments(workspace_id, status);
            """
        )
        from thread_paths import watch_evidence
        watch_evidence(db, 'work_package_attachments')


def _safe_ws_segment(workspace_id: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", str(workspace_id or "local")).strip("._")
    return cleaned[:96] or "local"


def _safe_filename(name: str, fallback: str = "attachment.bin") -> str:
    base = Path(str(name or "").replace("\\", "/")).name
    base = re.sub(r"[\x00-\x1f<>:\"/\\|?*]+", "_", base).strip()
    return base[:180] or fallback


def _slug_filename(title: str, ext: str = ".md") -> str:
    slug = re.sub(r"[^A-Za-z0-9._-]+", "_", str(title or "").strip()).strip("_.")
    slug = slug[:120] or "artifact"
    if not ext.startswith("."):
        ext = f".{ext}" if ext else ".txt"
    if not slug.lower().endswith(ext.lower()):
        slug = f"{slug}{ext}"
    return slug


def sniff_mime_and_ext(header: bytes, filename: str = "", declared_mime: str = "") -> tuple[str, str]:
    """Detect real MIME type and file extension from magic bytes, filename, or declared MIME."""
    h = bytes(header or b"")[:32]
    ext_from_name = Path(filename or "").suffix.lower()
    if ext_from_name == ".dat":
        ext_from_name = ""

    if h.startswith(b"%PDF-"):
        return "application/pdf", ".pdf"
    if h.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png", ".png"
    if h.startswith(b"\xff\xd8\xff"):
        return "image/jpeg", ".jpg"
    if h.startswith(b"GIF87a") or h.startswith(b"GIF89a"):
        return "image/gif", ".gif"
    if len(h) >= 12 and h[:4] == b"RIFF" and h[8:12] == b"WEBP":
        return "image/webp", ".webp"
    if len(h) >= 12 and h[:4] == b"RIFF" and h[8:12] == b"WAVE":
        return "audio/wav", ".wav"
    if h.startswith(b"OggS"):
        return "audio/ogg", ".ogg"
    if h.startswith(b"ID3") or (len(h) >= 2 and h[0] == 0xFF and (h[1] & 0xE0) == 0xE0):
        return "audio/mpeg", ".mp3"
    if h.startswith(b"PK\x03\x04"):
        if ext_from_name in {".docx", ".xlsx", ".xlsm", ".pptx"}:
            guessed = mimetypes.guess_type(f"x{ext_from_name}")[0] or "application/zip"
            return guessed, ext_from_name
        if declared_mime and "wordprocessingml" in declared_mime:
            return declared_mime, ".docx"
        if declared_mime and "spreadsheetml" in declared_mime:
            return declared_mime, ".xlsx"
        return "application/zip", ".zip"
    if h.startswith(b"{\\rtf"):
        return "application/rtf", ".rtf"

    if declared_mime and declared_mime != "application/octet-stream":
        ext = ext_from_name or (mimetypes.guess_extension(declared_mime) or "")
        return declared_mime, ext or ".bin"

    if ext_from_name:
        guessed = mimetypes.guess_type(f"x{ext_from_name}")[0]
        if guessed:
            return guessed, ext_from_name
        if ext_from_name in _TEXT_EXTENSIONS:
            return "text/plain", ext_from_name

    # Check if header looks like UTF-8 text/JSON/HTML/SVG
    if h and b"\x00" not in h:
        try:
            sample = h.decode("utf-8", errors="strict").lstrip()
            if sample.startswith("<svg") or "<svg" in sample[:64]:
                return "image/svg+xml", ".svg"
            if sample.startswith("<!DOCTYPE html") or sample.startswith("<html"):
                return "text/html", ".html"
            if sample.startswith("{") or sample.startswith("["):
                return "application/json", ".json"
            return "text/plain", ".txt"
        except UnicodeDecodeError:
            pass

    return "application/octet-stream", ext_from_name or ".bin"


def _extract_text_for_attachment(
    content_bytes: bytes,
    filename: str,
    mime_type: str,
    *,
    allow_heavy_docs: bool = True,
) -> str:
    """Best-effort text extraction for search and Workspace AI reading. Never raises."""
    if not content_bytes or len(content_bytes) > _MAX_EXTRACT_BYTES:
        return ""
    ext = Path(filename or "").suffix.lower()
    if mime_type.startswith("image/") and ext != ".svg":
        return ""
    if mime_type.startswith(("audio/", "video/")):
        return ""
    try:
        if ext in _TEXT_EXTENSIONS or mime_type.startswith("text/") or mime_type in {"application/json", "application/xml"}:
            if b"\x00" in content_bytes[:4096]:
                return ""
            text = content_bytes.decode("utf-8-sig", errors="replace").strip()
            return text[:_MAX_STORED_TEXT_CHARS]
        if not allow_heavy_docs:
            return ""
        if ext in _EXTRACTABLE_DOC_EXTENSIONS or mime_type in {
            "application/pdf",
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            "application/rtf",
        }:
            from document_ingest import extract_document
            effective_name = filename
            if not Path(effective_name).suffix:
                _, inferred_ext = sniff_mime_and_ext(content_bytes[:32], filename, mime_type)
                effective_name = f"{filename}{inferred_ext}"
            extracted = extract_document(content_bytes, effective_name, allow_zip=False)
            text = str((extracted or {}).get("text") or "").strip()
            return text[:_MAX_STORED_TEXT_CHARS]
    except Exception:
        return ""
    return ""


def _blob_dir(workspace_id: str) -> Path:
    return _db_path().parent / "work_package_blobs" / _safe_ws_segment(workspace_id)


def workspace_blob_bytes(workspace_id: str) -> int:
    """Return total distinct bytes stored on disk for a workspace's work-package blobs.

    Raises StorageUsageUnavailableError on filesystem errors (never silently returns a partial count).
    """
    bdir = _blob_dir(workspace_id)
    if not bdir.exists():
        return 0
    if not bdir.is_dir():
        raise StorageUsageUnavailableError(f"Blob directory is not a directory: {bdir}")
    total = 0
    try:
        for entry in bdir.iterdir():
            if entry.is_file() and not entry.name.startswith("."):
                total += entry.stat().st_size
    except OSError as exc:
        raise StorageUsageUnavailableError(f"Unable to measure workspace blob storage: {exc}") from exc
    return total


def hosted_storage_used_bytes(workspace_id: str) -> int:
    """Return exact hosted storage bytes used (preserved source files + distinct attachment blobs).

    Fails closed with StorageUsageUnavailableError if either source usage or blob disk usage cannot be read.
    """
    if str(workspace_id or "local") == "local":
        return 0
    try:
        import tenant_archive_store
        u = tenant_archive_store.usage(workspace_id)
        if not isinstance(u, dict) or "source_bytes" not in u:
            raise StorageUsageUnavailableError("Workspace usage record is incomplete")
        source_bytes = int(u["source_bytes"])
        blob_bytes = int(u["attachment_blob_bytes"]) if "attachment_blob_bytes" in u else workspace_blob_bytes(workspace_id)
        if source_bytes < 0 or blob_bytes < 0:
            raise StorageUsageUnavailableError("Workspace usage returned negative bytes")
        return source_bytes + blob_bytes
    except StorageUsageUnavailableError:
        raise
    except Exception as exc:
        raise StorageUsageUnavailableError(f"Unable to read hosted workspace storage usage: {exc}") from exc


def enforce_hosted_storage_quota(
    workspace_id: str,
    bytes_needed: int,
    *,
    limit_bytes: int | None = None,
) -> None:
    """Enforce hosted workspace storage quota at the shared blob-write boundary.

    Fails closed if usage cannot be verified. Raises StorageQuotaExceededError before writing to disk.
    """
    if str(workspace_id or "local") == "local" or int(bytes_needed or 0) <= 0:
        return
    limit = int(limit_bytes) if limit_bytes is not None else int(HOSTED_STORAGE_BYTES)
    used = hosted_storage_used_bytes(workspace_id)
    if (used + int(bytes_needed)) > limit:
        raise StorageQuotaExceededError(
            f"Workspace storage quota exceeded ({used + int(bytes_needed):,} bytes would exceed {limit:,}-byte limit)"
        )


def quota_bytes_needed(workspace_id: str, content_bytes: bytes, filename: str = "", mime_type: str = "") -> int:
    """Return incremental disk bytes needed for content_bytes (0 if identical blob is already deduplicated on disk)."""
    if not content_bytes:
        return 0
    _, ext = sniff_mime_and_ext(content_bytes[:64], filename, mime_type)
    safe_ext = re.sub(r"[^A-Za-z0-9.]+", "", ext or ".bin")[:16]
    if not safe_ext.startswith("."):
        safe_ext = f".{safe_ext}" if safe_ext else ".bin"
    digest = hashlib.sha256(content_bytes).hexdigest()
    target = _blob_dir(workspace_id) / f"{digest}{safe_ext}"
    if target.is_file():
        return 0
    return len(content_bytes)


def _store_blob_bytes(
    workspace_id: str,
    content_bytes: bytes,
    ext: str = ".bin",
    *,
    limit_bytes: int | None = None,
    quota_state: dict[str, int] | None = None,
) -> tuple[str, str, int]:
    """Write content-addressed blob under workspace directory after enforcing hosted storage quota.

    Returns (sha256, blob_path_str, byte_size).
    """
    digest = hashlib.sha256(content_bytes).hexdigest()
    safe_ext = re.sub(r"[^A-Za-z0-9.]+", "", ext or ".bin")[:16]
    if not safe_ext.startswith("."):
        safe_ext = f".{safe_ext}" if safe_ext else ".bin"
    blob_dir = _blob_dir(workspace_id)
    target = blob_dir / f"{digest}{safe_ext}"
    if not target.is_file():
        if quota_state is not None and str(workspace_id or "local") != "local":
            if (quota_state["used"] + len(content_bytes)) > quota_state["limit"]:
                raise StorageQuotaExceededError(
                    f"Workspace storage quota exceeded ({quota_state['used'] + len(content_bytes):,} bytes would exceed {quota_state['limit']:,}-byte limit)"
                )
        else:
            enforce_hosted_storage_quota(workspace_id, len(content_bytes), limit_bytes=limit_bytes)
        blob_dir.mkdir(parents=True, exist_ok=True)
        tmp = blob_dir / f".{digest}.{uuid.uuid4().hex[:8]}.tmp"
        try:
            tmp.write_bytes(content_bytes)
            tmp.replace(target)
            if quota_state is not None and str(workspace_id or "local") != "local":
                quota_state["used"] += len(content_bytes)
        except Exception:
            tmp.unlink(missing_ok=True)
            raise
    return digest, str(target), len(content_bytes)


def _store_blob_stream(
    workspace_id: str,
    stream,
    ext: str = ".bin",
    *,
    limit_bytes: int | None = None,
) -> tuple[str, str, int, bytes]:
    """Stream bytes from a file-like object to content-addressed blob with fail-closed hosted quota enforcement."""
    is_hosted = str(workspace_id or "local") != "local"
    remaining_budget: int | None = None
    if is_hosted:
        limit = int(limit_bytes) if limit_bytes is not None else int(HOSTED_STORAGE_BYTES)
        used = hosted_storage_used_bytes(workspace_id)
        remaining_budget = max(0, limit - used)
    blob_dir = _blob_dir(workspace_id)
    blob_dir.mkdir(parents=True, exist_ok=True)
    tmp = blob_dir / f".stream.{uuid.uuid4().hex}.tmp"
    hasher = hashlib.sha256()
    total = 0
    header = bytearray()
    try:
        with tmp.open("wb") as out_f:
            while True:
                chunk = stream.read(256 * 1024)
                if not chunk:
                    break
                if len(header) < 64:
                    header.extend(chunk[: 64 - len(header)])
                hasher.update(chunk)
                total += len(chunk)
                if remaining_budget is not None and total > remaining_budget:
                    raise StorageQuotaExceededError("Workspace storage quota exceeded while streaming attachment")
                out_f.write(chunk)
        digest = hasher.hexdigest()
        safe_ext = re.sub(r"[^A-Za-z0-9.]+", "", ext or ".bin")[:16]
        if not safe_ext.startswith("."):
            safe_ext = f".{safe_ext}" if safe_ext else ".bin"
        target = blob_dir / f"{digest}{safe_ext}"
        if target.is_file():
            tmp.unlink(missing_ok=True)
        else:
            enforce_hosted_storage_quota(workspace_id, total, limit_bytes=limit_bytes)
            tmp.replace(target)
        return digest, str(target), total, bytes(header)
    except Exception:
        tmp.unlink(missing_ok=True)
        raise


def _normalize_row(row: sqlite3.Row, *, include_text: bool = False) -> dict[str, Any]:
    item = dict(row)
    meta_raw = item.pop("metadata_json", "{}")
    try:
        item["metadata"] = json.loads(meta_raw) if meta_raw else {}
    except Exception:
        item["metadata"] = {}
    text = item.get("extracted_text") or ""
    item["has_text"] = bool(text)
    item["text_length"] = len(text)
    item["has_blob"] = bool(item.get("blob_path") and Path(str(item["blob_path"])).is_file())
    item["downloadable"] = bool(item["has_blob"] or item["has_text"])
    if not include_text:
        item.pop("extracted_text", None)
    item.pop("blob_path", None)
    return item


def upsert_attachment(
    db: sqlite3.Connection,
    workspace_id: str,
    conversation_id: str,
    record: dict[str, Any],
) -> dict[str, Any]:
    """Insert or upgrade an attachment record inside an existing DB transaction."""
    now = _now()
    conv_source_id = str(record.get("conversation_source_id") or "")
    msg_source_id = str(record.get("message_source_id") or "")
    msg_ordinal = int(record.get("message_ordinal") if record.get("message_ordinal") is not None else -1)
    pfid = str(record.get("provider_file_id") or "").strip()
    direction = str(record.get("direction") or "uploaded").strip().lower()
    if direction not in {"uploaded", "generated", "pasted"}:
        direction = "uploaded"
    kind = str(record.get("kind") or "file").strip().lower()
    filename = _safe_filename(str(record.get("filename") or pfid or "attachment.bin"))
    mime_type = str(record.get("mime_type") or "application/octet-stream").strip()
    byte_size = int(record.get("byte_size") or 0)
    expected_byte_size = record.get("expected_byte_size")
    if expected_byte_size is not None:
        try:
            expected_byte_size = int(expected_byte_size)
        except (TypeError, ValueError):
            expected_byte_size = None
    sha256 = str(record.get("sha256") or "").strip() or None
    blob_path = str(record.get("blob_path") or "").strip() or None
    extracted_text = record.get("extracted_text")
    if isinstance(extracted_text, str):
        extracted_text = extracted_text[:_MAX_STORED_TEXT_CHARS]
    else:
        extracted_text = None
    status = str(record.get("status") or "reference_only_missing").strip().lower()
    if status not in _STATUS_RANK:
        status = "reference_only_missing"
    source_origin = str(record.get("source_origin") or "export_json").strip()
    version_label = str(record.get("version_label") or "").strip() or None
    meta = record.get("metadata") if isinstance(record.get("metadata"), dict) else {}

    existing = None
    if pfid:
        existing = db.execute(
            """SELECT * FROM work_package_attachments
               WHERE workspace_id=? AND conversation_id=? AND provider_file_id=?
                 AND COALESCE(version_label,'')=COALESCE(?,'')
                 AND (COALESCE(message_source_id,'')=? OR ?='')
                 AND (sha256 IS NULL OR ? IS NULL OR sha256=?)
               ORDER BY sha256 IS NULL, id LIMIT 1""",
            (workspace_id, conversation_id, pfid, version_label,
             msg_source_id, msg_source_id, sha256, sha256),
        ).fetchone()
    if not pfid and not sha256 and status == "reference_only_missing" and msg_source_id:
        # Replay the very same unresolved reference without treating a filename as proof of bytes.
        existing = db.execute(
            """SELECT * FROM work_package_attachments
               WHERE workspace_id=? AND conversation_id=? AND message_source_id=?
                 AND COALESCE(provider_file_id,'')='' AND status='reference_only_missing'
                 AND filename=? AND direction=? AND kind=? AND expected_byte_size IS ?
                 AND COALESCE(version_label,'')=COALESCE(?,'') AND source_origin=?
                 AND metadata_json=? LIMIT 1""",
            (workspace_id, conversation_id, msg_source_id, filename, direction, kind,
             expected_byte_size, version_label, source_origin, json.dumps(meta, ensure_ascii=False)),
        ).fetchone()
    if not existing and sha256 and not pfid:
        existing = db.execute(
            """SELECT * FROM work_package_attachments
               WHERE workspace_id=? AND conversation_id=? AND sha256=? AND message_ordinal=? AND COALESCE(provider_file_id,'')=''
               LIMIT 1""",
            (workspace_id, conversation_id, sha256, msg_ordinal),
        ).fetchone()
    if not existing and not pfid and status != "recovered_bytes":
        existing = db.execute(
            """SELECT * FROM work_package_attachments
               WHERE workspace_id=? AND conversation_id=? AND message_ordinal=?
                 AND LOWER(filename)=LOWER(?) AND direction=? AND COALESCE(provider_file_id,'')=''
                 AND COALESCE(version_label,'')=COALESCE(?,'')
                 AND NOT (status='reference_only_missing' AND expected_byte_size IS NULL)
               LIMIT 1""",
            (workspace_id, conversation_id, msg_ordinal, filename, direction, version_label),
        ).fetchone()

    if existing:
        old_rank = _STATUS_RANK.get(str(existing["status"]), 0)
        new_rank = _STATUS_RANK.get(status, 0)
        keep_status = status if new_rank >= old_rank else existing["status"]
        keep_blob = blob_path or existing["blob_path"]
        keep_sha = sha256 or existing["sha256"]
        keep_size = byte_size if byte_size > 0 else int(existing["byte_size"] or 0)
        keep_expected = expected_byte_size if expected_byte_size is not None else existing["expected_byte_size"]
        keep_text = extracted_text if (extracted_text and len(extracted_text) >= len(existing["extracted_text"] or "")) else existing["extracted_text"]
        keep_mime = mime_type if (mime_type and mime_type != "application/octet-stream") else existing["mime_type"]
        keep_pfid = pfid or existing["provider_file_id"]
        # Prefer a real filename over a bare file-id stem
        old_fn = str(existing["filename"] or "")
        keep_fn = filename if (old_fn.startswith(("file-", "file_")) and not filename.startswith(("file-", "file_"))) else (old_fn or filename)
        keep_ord = msg_ordinal if msg_ordinal >= 0 else int(existing["message_ordinal"])
        keep_msrc = msg_source_id or existing["message_source_id"]
        keep_origin = source_origin if new_rank > old_rank else existing["source_origin"]
        try:
            merged_meta = json.loads(existing["metadata_json"] or "{}")
        except Exception:
            merged_meta = {}
        merged_meta.update(meta)
        db.execute(
            """UPDATE work_package_attachments
               SET conversation_source_id=COALESCE(NULLIF(?,''),conversation_source_id),
                   message_source_id=?, message_ordinal=?, provider_file_id=?,
                   filename=?, mime_type=?, byte_size=?, expected_byte_size=?,
                   sha256=?, blob_path=?, extracted_text=?, status=?, source_origin=?,
                   metadata_json=?, updated_at=?
               WHERE id=? AND workspace_id=?""",
            (
                conv_source_id, keep_msrc, keep_ord, keep_pfid,
                keep_fn, keep_mime, keep_size, keep_expected,
                keep_sha, keep_blob, keep_text, keep_status, keep_origin,
                json.dumps(merged_meta, ensure_ascii=False), now,
                existing["id"], workspace_id,
            ),
        )
        return {"id": existing["id"], "status": keep_status, "action": "updated"}

    att_id = f"att_{uuid.uuid4().hex[:16]}"
    db.execute(
        """INSERT INTO work_package_attachments(
             id, workspace_id, conversation_id, conversation_source_id,
             message_source_id, message_ordinal, provider_file_id,
             direction, kind, filename, mime_type, byte_size, expected_byte_size,
             sha256, blob_path, extracted_text, status, source_origin,
             version_label, metadata_json, created_at, updated_at
           ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            att_id, workspace_id, conversation_id, conv_source_id,
            msg_source_id or None, msg_ordinal, pfid or None,
            direction, kind, filename, mime_type, byte_size, expected_byte_size,
            sha256, blob_path, extracted_text, status, source_origin,
            version_label, json.dumps(meta, ensure_ascii=False), now, now,
        ),
    )
    return {"id": att_id, "status": status, "action": "inserted"}


def _is_natively_text_item(att: dict[str, Any]) -> bool:
    """Return True when the item itself is a native text/code object (artifact or pasted text) with no separate binary file."""
    return str(att.get("kind") or "").lower() in {"artifact", "pasted_doc"}


def thread_coverage_summary(attachments: list[dict[str, Any]]) -> dict[str, Any]:
    """Compute honest per-thread file/artifact coverage.

    Separates `original_files_preserved` (raw bytes preserved on disk, or natively-text artifacts/pasted notes)
    from `readable_text_only` (e.g. a Claude PDF whose extracted text survived in JSON but whose original PDF bytes
    are missing). Never reports `complete=True` when any original file bytes are missing.
    """
    total = len(attachments)
    recovered_bytes = sum(1 for a in attachments if a.get("status") == "recovered_bytes")
    inline_text_total = sum(1 for a in attachments if a.get("status") == "inline_text_recovered")
    inline_native_text = sum(
        1 for a in attachments if a.get("status") == "inline_text_recovered" and _is_natively_text_item(a)
    )
    readable_text_only = sum(
        1 for a in attachments if a.get("status") == "inline_text_recovered" and not _is_natively_text_item(a)
    )
    readable_text_recovered = sum(
        1
        for a in attachments
        if a.get("status") == "inline_text_recovered"
        or (a.get("status") == "recovered_bytes" and (a.get("has_text") or a.get("extracted_text")))
    )
    original_files_preserved = recovered_bytes + inline_native_text
    missing = sum(1 for a in attachments if a.get("status") == "reference_only_missing")
    missing_outputs = sum(1 for a in attachments if a.get("status") == "reference_only_missing"
                          and a.get("kind") == "sandbox_output")
    failed = sum(1 for a in attachments if a.get("status") == "failed")
    uploaded = sum(1 for a in attachments if a.get("direction") == "uploaded")
    generated = sum(1 for a in attachments if a.get("direction") == "generated")
    pasted = sum(1 for a in attachments if a.get("direction") == "pasted")

    # Complete ONLY when every referenced item has its original bytes (or is a natively text-only artifact/paste)
    complete = (missing == 0 and failed == 0 and readable_text_only == 0)
    if total == 0:
        label = "No files referenced"
        coverage_status = "no_files"
    elif complete:
        label = f"{total} file reference{'s' if total != 1 else ''} · all {original_files_preserved} preserved"
        coverage_status = "complete"
    elif missing == 0 and failed == 0 and readable_text_only > 0:
        parts = [f"{total} file reference{'s' if total != 1 else ''}"]
        if original_files_preserved > 0:
            parts.append(f"{original_files_preserved} preserved")
        parts.append(f"{readable_text_only} text only (original file missing)")
        label = " · ".join(parts)
        coverage_status = "partial_text_only"
    elif original_files_preserved > 0 or readable_text_only > 0:
        parts = [f"{total} file reference{'s' if total != 1 else ''}"]
        if original_files_preserved > 0:
            parts.append(f"{original_files_preserved} preserved")
        if readable_text_only > 0:
            parts.append(f"{readable_text_only} text only")
        if missing + failed > 0:
            parts.append(f"{missing + failed} missing")
        label = " · ".join(parts)
        coverage_status = "partial"
    else:
        label = f"{total} file reference{'s' if total != 1 else ''} · 0 preserved · {missing + failed} missing"
        coverage_status = "missing"

    if missing_outputs:
        label += f" · {missing_outputs} missing generated output link(s) require the original files"

    return {
        "missing_generated_links": missing_outputs,
        "missing_other_references": missing - missing_outputs,
        "total": total,
        "referenced": total,
        "distinct_recovered_hashes": len({a["sha256"] for a in attachments
                                          if a.get("status") == "recovered_bytes" and a.get("sha256")}),
        "recovered": original_files_preserved,
        "original_files_preserved": original_files_preserved,
        "recovered_bytes": recovered_bytes,
        "inline_text_recovered": inline_text_total,
        "readable_text_recovered": readable_text_recovered,
        "readable_text_only": readable_text_only,
        "missing": missing,
        "failed": failed,
        "uploaded": uploaded,
        "generated": generated,
        "pasted": pasted,
        "complete": complete,
        "status": coverage_status,
        "label": label,
    }


def get_thread_attachments(
    workspace_id: str,
    conversation_id: str,
    *,
    include_text: bool = False,
) -> dict[str, Any]:
    initialize()
    with _connect() as db:
        rows = db.execute(
            """SELECT * FROM work_package_attachments
               WHERE workspace_id=? AND conversation_id=?
               ORDER BY CASE WHEN message_ordinal < 0 THEN 999999 ELSE message_ordinal END ASC,
                        created_at ASC, filename ASC""",
            (workspace_id, conversation_id),
        ).fetchall()
    items = [_normalize_row(r, include_text=include_text) for r in rows]
    return {
        "conversation_id": conversation_id,
        "coverage": thread_coverage_summary(items),
        "attachments": items,
    }


def get_attachment_for_download(
    workspace_id: str,
    conversation_id: str,
    attachment_id: str,
) -> dict[str, Any] | None:
    initialize()
    with _connect() as db:
        row = db.execute(
            """SELECT * FROM work_package_attachments
               WHERE workspace_id=? AND conversation_id=? AND id=?""",
            (workspace_id, conversation_id, attachment_id),
        ).fetchone()
    if not row:
        return None
    item = dict(row)
    try:
        item["metadata"] = json.loads(item.pop("metadata_json", "{}") or "{}")
    except Exception:
        item["metadata"] = {}
    return item


def read_attachment_text(
    workspace_id: str,
    conversation_id: str,
    attachment_id: str,
    *,
    char_offset: int = 0,
    max_chars: int = 8000,
) -> dict[str, Any] | None:
    """Return paged readable text from a linked attachment (inline text, artifact, or extracted file text)."""
    row = get_attachment_for_download(workspace_id, conversation_id, attachment_id)
    if not row:
        return None
    text = str(row.get("extracted_text") or "")
    # Lazily extract from blob if text wasn't cached yet
    if not text and row.get("blob_path") and Path(str(row["blob_path"])).is_file():
        blob_file = Path(str(row["blob_path"]))
        if blob_file.stat().st_size <= _MAX_EXTRACT_BYTES:
            text = _extract_text_for_attachment(blob_file.read_bytes(), str(row["filename"]), str(row["mime_type"]))
            if text:
                with _connect() as db:
                    db.execute(
                        "UPDATE work_package_attachments SET extracted_text=?, updated_at=? WHERE id=? AND workspace_id=?",
                        (text[:_MAX_STORED_TEXT_CHARS], _now(), attachment_id, workspace_id),
                    )
    offset = max(0, int(char_offset or 0))
    budget = min(20000, max(500, int(max_chars or 8000)))
    total_chars = len(text)
    if row["status"] == "reference_only_missing" and not text:
        return {
            "attachment_id": row["id"],
            "conversation_id": conversation_id,
            "filename": row["filename"],
            "direction": row["direction"],
            "kind": row["kind"],
            "status": row["status"],
            "expected_byte_size": row.get("expected_byte_size"),
            "readable": False,
            "notice": (
                f"'{row['filename']}' was referenced in this thread, but its file bytes were not included "
                "in the export. Ask the user to recover it via the thread's Attach Missing Files control, "
                "Seed Clipper on the live page, or SeedBridge local folder matching."
            ),
            "content": "",
            "total_chars": 0,
            "has_more": False,
        }
    if not text:
        return {
            "attachment_id": row["id"],
            "conversation_id": conversation_id,
            "filename": row["filename"],
            "mime_type": row["mime_type"],
            "direction": row["direction"],
            "kind": row["kind"],
            "status": row["status"],
            "byte_size": row["byte_size"],
            "readable": False,
            "notice": f"Binary file '{row['filename']}' ({row['mime_type']}) is preserved for download, but has no extractable plain text.",
            "content": "",
            "total_chars": 0,
            "has_more": False,
        }
    piece = text[offset : offset + budget]
    end_pos = offset + len(piece)
    has_more = end_pos < total_chars
    out: dict[str, Any] = {
        "attachment_id": row["id"],
        "conversation_id": conversation_id,
        "filename": row["filename"],
        "mime_type": row["mime_type"],
        "direction": row["direction"],
        "kind": row["kind"],
        "status": row["status"],
        "version_label": row.get("version_label"),
        "message_ordinal": row.get("message_ordinal"),
        "readable": True,
        "content": piece,
        "char_offset": offset,
        "total_chars": total_chars,
        "has_more": has_more,
    }
    if has_more:
        out["next_char_offset"] = end_pos
    return out


# ─────────────────────────────────────────────────────────────────────────────
# Provider-Specific Work-Package Extractors (ChatGPT, Claude, Generic/Clipper)
# ─────────────────────────────────────────────────────────────────────────────

def _extract_chatgpt_attachments(
    raw: dict[str, Any],
    messages: list[dict[str, Any]],
    *,
    asset_file_names: dict[str, str] | None = None,
    source_origin: str = "export_json",
) -> list[dict[str, Any]]:
    mapping = raw.get("mapping")
    if not isinstance(mapping, dict):
        return []
    asset_map = asset_file_names or {}
    conv_source_id = str(raw.get("id") or raw.get("conversation_id") or "")

    # Map message source_id -> ordinal from normalized messages
    ordinal_by_src = {str(m.get("source_id") or ""): int(m.get("ordinal", i)) for i, m in enumerate(messages)}

    # Sort mapping nodes chronologically just like archive_store._messages()
    nodes_sorted = []
    for node_id, node in mapping.items():
        if not isinstance(node, dict):
            continue
        msg = node.get("message")
        if not isinstance(msg, dict):
            continue
        created = msg.get("create_time")
        nodes_sorted.append((created if isinstance(created, (int, float)) else 0, str(node_id), msg))
    nodes_sorted.sort(key=lambda item: (item[0], item[1]))

    records: list[dict[str, Any]] = []

    for _, node_id, msg in nodes_sorted:
        msg_id = str(msg.get("id") or node_id)
        if msg_id in ordinal_by_src:
            msg_ordinal = ordinal_by_src[msg_id]
        else:
            msg_ordinal = -1

        role = str((msg.get("author") or {}).get("role") or "unknown").lower()
        default_dir = "generated" if role in {"assistant", "tool"} else "uploaded"
        meta = msg.get("metadata") if isinstance(msg.get("metadata"), dict) else {}

        # 1) metadata.attachments[]
        seen_in_msg: set[str] = set()
        raw_atts = meta.get("attachments") or []
        if isinstance(raw_atts, list):
            for att in raw_atts:
                if not isinstance(att, dict):
                    continue
                fid = str(att.get("id") or "").strip()
                raw_name = str(att.get("name") or "").strip()
                mapped_name = asset_map.get(f"{fid}.dat") or asset_map.get(fid) or ""
                fname = raw_name if (raw_name and not raw_name.startswith(("file-", "file_"))) else (mapped_name or raw_name or fid or "attachment.bin")
                mime = str(att.get("mimeType") or att.get("mime_type") or "").strip()
                if not mime:
                    mime = mimetypes.guess_type(fname)[0] or "application/octet-stream"
                expected_size = att.get("size")
                kind = "image" if (mime.startswith("image/") or Path(fname).suffix.lower() in _IMAGE_EXTENSIONS) else "file"
                if fid:
                    seen_in_msg.add(fid)
                records.append({
                    "conversation_source_id": conv_source_id,
                    "message_source_id": msg_id,
                    "message_ordinal": msg_ordinal,
                    "provider_file_id": fid,
                    "direction": default_dir,
                    "kind": kind,
                    "filename": fname,
                    "mime_type": mime,
                    "expected_byte_size": expected_size,
                    "status": "reference_only_missing",
                    "source_origin": source_origin,
                    "metadata": {"chatgpt_role": role, "origin_field": "metadata.attachments"},
                })

        # 2) content.parts[] asset_pointer (including nested audio/video pointers) + sandbox:/mnt/data/ links
        content_obj = msg.get("content") if isinstance(msg.get("content"), dict) else {}
        parts = content_obj.get("parts") or []
        if isinstance(parts, list):
            for pt in parts:
                if isinstance(pt, dict):
                    ptr_objs = []
                    if pt.get("asset_pointer"):
                        ptr_objs.append(pt)
                    for nested_key in ("audio_asset_pointer", "video_asset_pointer", "image_asset_pointer"):
                        sub = pt.get(nested_key)
                        if isinstance(sub, dict) and sub.get("asset_pointer"):
                            ptr_objs.append(sub)
                    for pobj in ptr_objs:
                        ptr = str(pobj["asset_pointer"]).strip()
                        fid = ptr.split("://", 1)[-1].strip()
                        if not fid or fid in seen_in_msg:
                            continue
                        seen_in_msg.add(fid)
                        ct = str(pobj.get("content_type") or "")
                        mapped_name = asset_map.get(f"{fid}.dat") or asset_map.get(fid) or ""
                        if mapped_name:
                            fname = mapped_name
                        elif "image" in ct:
                            fname = f"{fid}.png"
                        elif "audio" in ct:
                            fname = f"{fid}.wav"
                        else:
                            fname = fid
                        mime = mimetypes.guess_type(fname)[0] or (
                            "image/png" if "image" in ct else ("audio/wav" if "audio" in ct else "application/octet-stream")
                        )
                        kind = "image" if ("image" in ct or mime.startswith("image/")) else "file"
                        records.append({
                            "conversation_source_id": conv_source_id,
                            "message_source_id": msg_id,
                            "message_ordinal": msg_ordinal,
                            "provider_file_id": fid,
                            "direction": default_dir,
                            "kind": kind,
                            "filename": fname,
                            "mime_type": mime,
                            "expected_byte_size": pobj.get("size_bytes"),
                            "status": "reference_only_missing",
                            "source_origin": source_origin,
                            "metadata": {"chatgpt_role": role, "asset_pointer": ptr, "content_type": ct},
                        })
                elif isinstance(pt, str) and "sandbox:/mnt/data/" in pt:
                    for rel in _SANDBOX_LINK_RE.findall(pt):
                        clean_rel = rel.rstrip(".,;:!?")
                        fname = Path(clean_rel).name
                        pfid = f"sandbox:{clean_rel}"
                        if pfid in seen_in_msg:
                            continue
                        seen_in_msg.add(pfid)
                        mime = mimetypes.guess_type(fname)[0] or "application/octet-stream"
                        records.append({
                            "conversation_source_id": conv_source_id,
                            "message_source_id": msg_id,
                            "message_ordinal": msg_ordinal,
                            "provider_file_id": pfid,
                            "direction": "generated",
                            "kind": "sandbox_output",
                            "filename": fname,
                            "mime_type": mime,
                            "status": "reference_only_missing",
                            "source_origin": source_origin,
                            "metadata": {"chatgpt_role": role, "sandbox_path": f"/mnt/data/{clean_rel}"},
                        })

        # 3) metadata.citations / content_references referencing file://my_files/<file_id>
        raw_cites = []
        for ckey in ("citations", "content_references", "conversation_context_citation_metadata"):
            cval = meta.get(ckey)
            if isinstance(cval, list):
                raw_cites.extend((ref, "metadata." + ckey) for ref in cval)
                for ref in cval:
                    if isinstance(ref, dict) and isinstance(ref.get("sources"), list):
                        raw_cites.extend((source, "metadata." + ckey + ".sources") for source in ref["sources"])
        for cite, origin_field in raw_cites:
            if not isinstance(cite, dict):
                continue
            inner = cite.get("citation") if isinstance(cite.get("citation"), dict) else cite
            url = str(inner.get("url") or cite.get("url") or "").strip()
            if not url and re.fullmatch(r"file[-_][a-zA-Z0-9_-]+", str(inner.get("id") or "")):
                # Only explicit file references with an exported asset map entry.
                key = inner["id"]
                if key in asset_map or key + ".dat" in asset_map:
                    url = "file://my_files/" + key
            if not url.startswith("file://my_files/"):
                continue
            fid = url.split("file://my_files/", 1)[1].strip().split("/", 1)[0]
            if not fid or fid in seen_in_msg:
                continue
            seen_in_msg.add(fid)
            title_fn = str(inner.get("title") or cite.get("title") or "").strip()
            fname = title_fn or asset_map.get(f"{fid}.dat") or asset_map.get(fid) or fid
            mime = mimetypes.guess_type(fname)[0] or "application/octet-stream"
            kind = "image" if mime.startswith("image/") else "file"
            records.append({
                "conversation_source_id": conv_source_id,
                "message_source_id": msg_id,
                "message_ordinal": msg_ordinal,
                "provider_file_id": fid,
                "direction": "uploaded",
                "kind": kind,
                "filename": fname,
                "mime_type": mime,
                "status": "reference_only_missing",
                "source_origin": source_origin,
                "metadata": {"chatgpt_role": role, "origin_field": origin_field, "file_url": inner.get("url") or cite.get("url") or ""},
            })

        # Also catch sandbox links inside tool output `content.text`
        if isinstance(content_obj.get("text"), str) and "sandbox:/mnt/data/" in content_obj["text"]:
            for rel in _SANDBOX_LINK_RE.findall(content_obj["text"]):
                clean_rel = rel.rstrip(".,;:!?")
                fname = Path(clean_rel).name
                pfid = f"sandbox:{clean_rel}"
                if pfid in seen_in_msg:
                    continue
                seen_in_msg.add(pfid)
                mime = mimetypes.guess_type(fname)[0] or "application/octet-stream"
                records.append({
                    "conversation_source_id": conv_source_id,
                    "message_source_id": msg_id,
                    "message_ordinal": msg_ordinal,
                    "provider_file_id": pfid,
                    "direction": "generated",
                    "kind": "sandbox_output",
                    "filename": fname,
                    "mime_type": mime,
                    "status": "reference_only_missing",
                    "source_origin": source_origin,
                    "metadata": {"chatgpt_role": role, "sandbox_path": f"/mnt/data/{clean_rel}"},
                })

    return records


def _extract_claude_attachments(
    raw: dict[str, Any],
    messages: list[dict[str, Any]],
    *,
    source_origin: str = "export_json",
) -> list[dict[str, Any]]:
    chat_messages = raw.get("chat_messages")
    if not isinstance(chat_messages, list):
        return []
    conv_source_id = str(raw.get("uuid") or raw.get("id") or "")
    ordinal_by_src = {str(m.get("source_id") or ""): int(m.get("ordinal", i)) for i, m in enumerate(messages)}

    records: list[dict[str, Any]] = []
    # Track Claude artifacts by artifact_id across turns so `update` commands reconstruct evolved versions!
    artifact_state: dict[str, dict[str, Any]] = {}

    for idx, msg in enumerate(chat_messages):
        if not isinstance(msg, dict):
            continue
        msg_id = str(msg.get("uuid") or msg.get("id") or f"{conv_source_id}-{idx}")
        msg_ordinal = ordinal_by_src.get(msg_id, idx)

        # Build file_uuid lookup from msg.files[] by filename so we can enrich attachments[] without duplicating
        files_by_name: dict[str, str] = {}
        raw_files = msg.get("files") or []
        if isinstance(raw_files, list):
            for fobj in raw_files:
                if isinstance(fobj, dict) and fobj.get("file_name"):
                    files_by_name[str(fobj["file_name"]).strip().lower()] = str(fobj.get("file_uuid") or "").strip()

        matched_file_names: set[str] = set()

        # 1) msg.attachments[] (99.6% contain full extracted_content inline!)
        raw_atts = msg.get("attachments") or []
        if isinstance(raw_atts, list):
            for a_idx, att in enumerate(raw_atts):
                if not isinstance(att, dict):
                    continue
                fname = str(att.get("file_name") or f"attachment-{a_idx + 1}.txt").strip()
                matched_file_names.add(fname.lower())
                fsize = att.get("file_size")
                ftype = str(att.get("file_type") or "").strip()
                extracted = str(att.get("extracted_content") or "")
                pfid = files_by_name.get(fname.lower()) or f"claude-att:{msg_id}:{a_idx}"
                mime = mimetypes.guess_type(fname)[0] or (
                    f"application/{ftype}" if ftype in {"pdf", "json", "xml"} else "text/plain" if extracted else "application/octet-stream"
                )
                is_pasted = fname.lower().startswith("pasted") or ftype.lower() == "txt" and fname.lower() == "pasted.txt"
                direction = "pasted" if is_pasted else "uploaded"
                kind = "pasted_doc" if is_pasted else ("image" if mime.startswith("image/") else "file")
                if extracted.strip():
                    enc = extracted.encode("utf-8")
                    records.append({
                        "conversation_source_id": conv_source_id,
                        "message_source_id": msg_id,
                        "message_ordinal": msg_ordinal,
                        "provider_file_id": pfid,
                        "direction": direction,
                        "kind": kind,
                        "filename": fname,
                        "mime_type": mime,
                        "byte_size": len(enc),
                        "expected_byte_size": fsize,
                        "sha256": hashlib.sha256(enc).hexdigest(),
                        "extracted_text": extracted,
                        "status": "inline_text_recovered",
                        "source_origin": source_origin,
                        "metadata": {"claude_file_type": ftype, "origin_field": "chat_messages.attachments"},
                    })
                else:
                    records.append({
                        "conversation_source_id": conv_source_id,
                        "message_source_id": msg_id,
                        "message_ordinal": msg_ordinal,
                        "provider_file_id": pfid,
                        "direction": direction,
                        "kind": kind,
                        "filename": fname,
                        "mime_type": mime,
                        "expected_byte_size": fsize,
                        "status": "reference_only_missing",
                        "source_origin": source_origin,
                        "metadata": {"claude_file_type": ftype, "origin_field": "chat_messages.attachments"},
                    })

        # 2) Remaining msg.files[] not already covered by attachments[]
        if isinstance(raw_files, list):
            for fobj in raw_files:
                if not isinstance(fobj, dict):
                    continue
                fname = str(fobj.get("file_name") or "").strip()
                fuuid = str(fobj.get("file_uuid") or "").strip()
                if not fname and not fuuid:
                    continue
                if fname.lower() in matched_file_names:
                    continue
                mime = mimetypes.guess_type(fname)[0] or "application/octet-stream"
                kind = "image" if mime.startswith("image/") else "file"
                records.append({
                    "conversation_source_id": conv_source_id,
                    "message_source_id": msg_id,
                    "message_ordinal": msg_ordinal,
                    "provider_file_id": fuuid or f"claude-file:{msg_id}:{fname}",
                    "direction": "uploaded",
                    "kind": kind,
                    "filename": fname or fuuid,
                    "mime_type": mime,
                    "status": "reference_only_missing",
                    "source_origin": source_origin,
                    "metadata": {"origin_field": "chat_messages.files"},
                })

        # 3) msg.content[] Claude Artifact tool_use blocks (create / rewrite / update)
        content_blocks = msg.get("content")
        if isinstance(content_blocks, list):
            for b_idx, blk in enumerate(content_blocks):
                if not isinstance(blk, dict) or blk.get("type") != "tool_use":
                    continue
                tool_name = str(blk.get("name") or "").lower()
                if "artifact" not in tool_name:
                    continue
                inp = blk.get("input") if isinstance(blk.get("input"), dict) else {}
                art_id = str(inp.get("id") or f"artifact_{msg_id}_{b_idx}").strip()
                cmd = str(inp.get("command") or ("create" if inp.get("content") else "update")).strip().lower()
                ver_uuid = str(inp.get("version_uuid") or "").strip()

                prev = artifact_state.get(art_id)
                title = str(inp.get("title") or (prev["title"] if prev else art_id)).strip()
                art_type = str(inp.get("type") or (prev["type"] if prev else "text/markdown")).strip()
                lang = str(inp.get("language") or (prev["language"] if prev else "")).strip().lower()
                ext = _LANG_EXT.get(lang) or _CLAUDE_TYPE_EXT.get(art_type) or ".md"
                mime = art_type if ("/" in art_type and not art_type.startswith("application/vnd.ant.")) else (
                    mimetypes.guess_type(f"x{ext}")[0] or "text/markdown"
                )

                text_body = ""
                patch_applied = False
                if isinstance(inp.get("content"), str) and inp["content"]:
                    text_body = inp["content"]
                    patch_applied = True
                elif cmd == "update" and isinstance(inp.get("new_str"), str):
                    old_str = str(inp.get("old_str") or "")
                    new_str = str(inp.get("new_str") or "")
                    if prev and prev.get("content") and old_str and old_str in prev["content"]:
                        text_body = prev["content"].replace(old_str, new_str, 1)
                        patch_applied = True
                    else:
                        text_body = new_str
                        patch_applied = False

                if not text_body.strip():
                    continue

                ver_num = (prev["version"] + 1) if prev else 1
                artifact_state[art_id] = {
                    "title": title,
                    "type": art_type,
                    "language": lang,
                    "content": text_body,
                    "version": ver_num,
                }
                fname = _slug_filename(title, ext)
                enc = text_body.encode("utf-8")
                ver_label = f"v{ver_num}" + (f"-{ver_uuid[:6]}" if ver_uuid else "")
                records.append({
                    "conversation_source_id": conv_source_id,
                    "message_source_id": msg_id,
                    "message_ordinal": msg_ordinal,
                    "provider_file_id": f"claude-artifact:{art_id}",
                    "direction": "generated",
                    "kind": "artifact",
                    "filename": fname,
                    "mime_type": mime,
                    "byte_size": len(enc),
                    "expected_byte_size": len(enc),
                    "sha256": hashlib.sha256(enc).hexdigest(),
                    "extracted_text": text_body,
                    "status": "inline_text_recovered",
                    "source_origin": source_origin,
                    "version_label": ver_label,
                    "metadata": {
                        "artifact_id": art_id,
                        "artifact_title": title,
                        "artifact_type": art_type,
                        "command": cmd,
                        "patch_applied": patch_applied,
                        "version_uuid": ver_uuid,
                    },
                })

    return records


def _extract_generic_attachments(
    raw: dict[str, Any],
    messages: list[dict[str, Any]],
    *,
    source_origin: str = "export_json",
) -> list[dict[str, Any]]:
    """Extract normalized attachments_inventory / attachments attached by Seed Clipper, SeedBridge, or Antigravity."""
    records: list[dict[str, Any]] = []
    conv_source_id = str(raw.get("id") or raw.get("uuid") or raw.get("conversation_id") or "")

    raw_list = raw.get("attachments_inventory") or raw.get("attachments") or []
    if isinstance(raw_list, list):
        for idx, item in enumerate(raw_list):
            if not isinstance(item, dict):
                continue
            fname = str(item.get("filename") or item.get("name") or f"file-{idx + 1}").strip()
            mime = str(item.get("mime_type") or item.get("mimeType") or mimetypes.guess_type(fname)[0] or "application/octet-stream")
            text_body = item.get("extracted_text") or item.get("content") or ""
            status = str(item.get("status") or ("inline_text_recovered" if text_body else "reference_only_missing"))
            rec: dict[str, Any] = {
                "conversation_source_id": conv_source_id,
                "message_source_id": str(item.get("message_source_id") or ""),
                "message_ordinal": int(item.get("message_ordinal") if item.get("message_ordinal") is not None else -1),
                "provider_file_id": str(item.get("provider_file_id") or item.get("providerFileId") or item.get("id") or ""),
                "direction": str(item.get("direction") or "uploaded"),
                "kind": str(item.get("kind") or ("image" if mime.startswith("image/") else "file")),
                "filename": fname,
                "mime_type": mime,
                "expected_byte_size": item.get("expected_byte_size") or item.get("byte_size") or item.get("size"),
                "status": status,
                "source_origin": str(item.get("source_origin") or source_origin),
                "version_label": item.get("version_label"),
                "metadata": item.get("metadata") if isinstance(item.get("metadata"), dict) else {},
            }
            if text_body:
                enc = str(text_body).encode("utf-8")
                rec["extracted_text"] = str(text_body)
                rec["byte_size"] = len(enc)
                rec["sha256"] = hashlib.sha256(enc).hexdigest()
            records.append(rec)

    # Also check per-message attachments on raw.messages[]
    raw_msgs = raw.get("messages") or []
    if isinstance(raw_msgs, list):
        for m_idx, m in enumerate(raw_msgs):
            if not isinstance(m, dict):
                continue
            m_atts = m.get("attachments") or []
            if not isinstance(m_atts, list):
                continue
            for a_idx, att in enumerate(m_atts):
                if not isinstance(att, dict):
                    continue
                fname = str(att.get("filename") or att.get("name") or f"attachment-{a_idx + 1}").strip()
                mime = str(att.get("mime_type") or att.get("mimeType") or mimetypes.guess_type(fname)[0] or "application/octet-stream")
                text_body = att.get("extracted_text") or att.get("content") or ""
                records.append({
                    "conversation_source_id": conv_source_id,
                    "message_source_id": str(m.get("id") or f"{conv_source_id}-{m_idx}"),
                    "message_ordinal": int(att.get("message_ordinal") if att.get("message_ordinal") is not None else m_idx),
                    "provider_file_id": str(att.get("provider_file_id") or att.get("providerFileId") or att.get("id") or ""),
                    "direction": str(att.get("direction") or ("generated" if str(m.get("role", "")).lower() == "assistant" else "uploaded")),
                    "kind": str(att.get("kind") or ("image" if mime.startswith("image/") else "file")),
                    "filename": fname,
                    "mime_type": mime,
                    "byte_size": len(str(text_body).encode("utf-8")) if text_body else 0,
                    "expected_byte_size": att.get("expected_byte_size") or att.get("size"),
                    "sha256": hashlib.sha256(str(text_body).encode("utf-8")).hexdigest() if text_body else None,
                    "extracted_text": str(text_body) if text_body else None,
                    "status": "inline_text_recovered" if text_body else str(att.get("status") or "reference_only_missing"),
                    "source_origin": str(att.get("source_origin") or source_origin),
                    "metadata": att.get("metadata") if isinstance(att.get("metadata"), dict) else {},
                })

    return records


def extract_conversation_attachments(
    raw: dict[str, Any],
    messages: list[dict[str, Any]],
    *,
    asset_file_names: dict[str, str] | None = None,
    source_origin: str = "export_json",
) -> list[dict[str, Any]]:
    """Auto-detect provider format and extract all referenced/inline attachments & artifacts."""
    if not isinstance(raw, dict):
        return []
    out: list[dict[str, Any]] = []
    if isinstance(raw.get("mapping"), dict):
        out.extend(_extract_chatgpt_attachments(raw, messages, asset_file_names=asset_file_names, source_origin=source_origin))
    if isinstance(raw.get("chat_messages"), list):
        out.extend(_extract_claude_attachments(raw, messages, source_origin=source_origin))
    out.extend(_extract_generic_attachments(raw, messages, source_origin=source_origin))
    return out


def index_conversation_attachments(
    workspace_id: str,
    conversation_id: str,
    raw: dict[str, Any],
    messages: list[dict[str, Any]],
    *,
    asset_file_names: dict[str, str] | None = None,
    blob_resolver: Callable[[str, str], tuple[bytes, str] | None] | None = None,
    source_origin: str = "export_json",
    allow_heavy_docs: bool = True,
    db: sqlite3.Connection | None = None,
    quota_state: dict[str, int] | None = None,
) -> dict[str, Any]:
    """Extract and persist all attachments for one conversation, resolving blobs when available."""
    if db is None:
        initialize()
    extracted = extract_conversation_attachments(
        raw, messages, asset_file_names=asset_file_names, source_origin=source_origin
    )
    if not extracted:
        return thread_coverage_summary([])

    def _run_with_conn(conn: sqlite3.Connection) -> dict[str, Any]:
        for rec in extracted:
            pfid = str(rec.get("provider_file_id") or "")
            fname = str(rec.get("filename") or "")
            if blob_resolver is not None and rec.get("status") == "reference_only_missing":
                resolved = blob_resolver(pfid, fname)
                if resolved is not None:
                    raw_bytes, resolved_origin_name = resolved
                    mime, ext = sniff_mime_and_ext(raw_bytes[:64], fname or resolved_origin_name, rec.get("mime_type") or "")
                    # Restore real extension if filename lacked one or ended with .dat
                    eff_name = fname or resolved_origin_name
                    if eff_name.lower().endswith(".dat"):
                        eff_name = eff_name[:-4] + ext
                    elif not Path(eff_name).suffix and ext:
                        eff_name = eff_name + ext
                    sha, bpath, bsize = _store_blob_bytes(workspace_id, raw_bytes, ext, quota_state=quota_state)
                    text = _extract_text_for_attachment(raw_bytes, eff_name, mime, allow_heavy_docs=allow_heavy_docs)
                    rec["filename"] = eff_name
                    rec["mime_type"] = mime
                    rec["byte_size"] = bsize
                    rec["sha256"] = sha
                    rec["blob_path"] = bpath
                    rec["extracted_text"] = text or None
                    rec["status"] = "recovered_bytes"
                    rec["kind"] = "image" if mime.startswith("image/") else rec.get("kind", "file")
            upsert_attachment(conn, workspace_id, conversation_id, rec)
        rows = conn.execute(
            """SELECT * FROM work_package_attachments
               WHERE workspace_id=? AND conversation_id=?
               ORDER BY CASE WHEN message_ordinal < 0 THEN 999999 ELSE message_ordinal END ASC,
                        created_at ASC, filename ASC""",
            (workspace_id, conversation_id),
        ).fetchall()
        return thread_coverage_summary([_normalize_row(r, include_text=False) for r in rows])

    if db is not None:
        return _run_with_conn(db)
    with _connect() as conn:
        return _run_with_conn(conn)


# ─────────────────────────────────────────────────────────────────────────────
# Manual Attach / Clipper File Upload / Backfill / Exact Local Recovery
# ─────────────────────────────────────────────────────────────────────────────

def attach_file_to_conversation(
    workspace_id: str,
    conversation_id: str,
    *,
    filename: str,
    content_bytes: bytes,
    mime_type: str = "",
    direction: str = "uploaded",
    kind: str = "",
    message_ordinal: int = -1,
    message_source_id: str = "",
    provider_file_id: str = "",
    attachment_id: str = "",
    conversation_source_id: str = "",
    source_origin: str = "manual_attach",
    metadata: dict[str, Any] | None = None,
    limit_bytes: int | None = None,
) -> dict[str, Any]:
    """Attach real file bytes to a conversation (upgrading a missing reference if matched)."""
    initialize()
    safe_name = _safe_filename(filename)
    real_mime, ext = sniff_mime_and_ext(content_bytes[:64], safe_name, mime_type)
    if not Path(safe_name).suffix and ext:
        safe_name = safe_name + ext
    sha, bpath, bsize = _store_blob_bytes(workspace_id, content_bytes, ext, limit_bytes=limit_bytes)
    extracted = _extract_text_for_attachment(content_bytes, safe_name, real_mime)
    eff_kind = kind or ("image" if real_mime.startswith("image/") else "file")
    now = _now()

    with _connect() as db:
        # 1) Explicit attachment_id upgrade (user-confirmed)
        target = None
        if attachment_id:
            target = db.execute(
                "SELECT * FROM work_package_attachments WHERE workspace_id=? AND conversation_id=? AND id=?",
                (workspace_id, conversation_id, attachment_id),
            ).fetchone()
        # 2) Exact provider_file_id match
        if not target and provider_file_id:
            target = db.execute(
                "SELECT * FROM work_package_attachments WHERE workspace_id=? AND conversation_id=? AND provider_file_id=? LIMIT 1",
                (workspace_id, conversation_id, provider_file_id),
            ).fetchone()
        # 3) Exact SHA-256 content match on the same conversation
        if not target:
            target = db.execute(
                "SELECT * FROM work_package_attachments WHERE workspace_id=? AND conversation_id=? AND sha256=? LIMIT 1",
                (workspace_id, conversation_id, sha),
            ).fetchone()
        # 4) Exact (filename, verified expected_byte_size) match on a missing/text-only reference.
        # NEVER auto-match when expected_byte_size IS NULL — propose for user confirmation instead.
        if not target:
            target = db.execute(
                """SELECT * FROM work_package_attachments
                   WHERE workspace_id=? AND conversation_id=?
                     AND status IN ('reference_only_missing', 'inline_text_recovered')
                     AND LOWER(filename)=LOWER(?)
                     AND expected_byte_size IS NOT NULL AND expected_byte_size > 0
                     AND expected_byte_size=?
                   LIMIT 1""",
                (workspace_id, conversation_id, safe_name, bsize),
            ).fetchone()

        proposed_matches: list[dict[str, Any]] = []
        if not target:
            sizeless_rows = db.execute(
                """SELECT id, filename, message_ordinal, status, direction FROM work_package_attachments
                   WHERE workspace_id=? AND conversation_id=?
                     AND status IN ('reference_only_missing', 'inline_text_recovered')
                     AND LOWER(filename)=LOWER(?)
                     AND (expected_byte_size IS NULL OR expected_byte_size <= 0)""",
                (workspace_id, conversation_id, safe_name),
            ).fetchall()
            for sr in sizeless_rows:
                proposed_matches.append({
                    "attachment_id": sr["id"],
                    "filename": sr["filename"],
                    "message_ordinal": sr["message_ordinal"],
                    "status": sr["status"],
                    "direction": sr["direction"],
                    "reason": "Same filename has no recorded byte size; pass attachment_id explicitly to confirm replacement.",
                })

        if target:
            try:
                merged_meta = json.loads(target["metadata_json"] or "{}")
            except Exception:
                merged_meta = {}
            if metadata:
                merged_meta.update(metadata)
            db.execute(
                """UPDATE work_package_attachments
                   SET filename=?, mime_type=?, byte_size=?, sha256=?, blob_path=?,
                       extracted_text=COALESCE(NULLIF(?,''),extracted_text),
                       status='recovered_bytes', source_origin=?, metadata_json=?, updated_at=?
                   WHERE id=? AND workspace_id=?""",
                (
                    safe_name, real_mime, bsize, sha, bpath,
                    extracted, source_origin, json.dumps(merged_meta, ensure_ascii=False),
                    now, target["id"], workspace_id,
                ),
            )
            att_row = db.execute(
                "SELECT * FROM work_package_attachments WHERE id=? AND workspace_id=?",
                (target["id"], workspace_id),
            ).fetchone()
            return {
                "attachment": _normalize_row(att_row),
                "recovered_missing": target["status"] in {"reference_only_missing", "inline_text_recovered"},
                "duplicate": bool(target["sha256"] and target["sha256"] == sha and target["status"] == "recovered_bytes"),
                "proposed_matches": [],
            }

        res = upsert_attachment(
            db,
            workspace_id,
            conversation_id,
            {
                "conversation_source_id": conversation_source_id,
                "message_source_id": message_source_id,
                "message_ordinal": message_ordinal,
                "provider_file_id": provider_file_id,
                "direction": direction,
                "kind": eff_kind,
                "filename": safe_name,
                "mime_type": real_mime,
                "byte_size": bsize,
                "expected_byte_size": bsize,
                "sha256": sha,
                "blob_path": bpath,
                "extracted_text": extracted or None,
                "status": "recovered_bytes",
                "source_origin": source_origin,
                "metadata": metadata or {},
            },
        )
        att_row = db.execute(
            "SELECT * FROM work_package_attachments WHERE id=? AND workspace_id=?",
            (res["id"], workspace_id),
        ).fetchone()
        return {
            "attachment": _normalize_row(att_row),
            "recovered_missing": False,
            "duplicate": res["action"] == "updated",
            "proposed_matches": proposed_matches,
        }


def confirm_proposed_attachment_match(
    workspace_id: str,
    conversation_id: str,
    source_attachment_id: str,
    target_attachment_id: str,
) -> dict[str, Any]:
    """Explicitly confirm linking an uploaded attachment onto a sizeless missing/text-only reference.

    Atomically copies the preserved blob/text/hash from `source_attachment_id` onto `target_attachment_id`
    (preserving the target's message_ordinal, message_source_id, and provider_file_id) and removes the
    unlinked temporary source record so there are no duplicate entries.
    """
    initialize()
    if source_attachment_id == target_attachment_id:
        raise ValueError("Source and target attachment IDs must differ")
    now = _now()
    with _connect() as db:
        src = db.execute(
            "SELECT * FROM work_package_attachments WHERE workspace_id=? AND conversation_id=? AND id=?",
            (workspace_id, conversation_id, source_attachment_id),
        ).fetchone()
        if not src:
            raise KeyError("Uploaded attachment not found")
        tgt = db.execute(
            "SELECT * FROM work_package_attachments WHERE workspace_id=? AND conversation_id=? AND id=?",
            (workspace_id, conversation_id, target_attachment_id),
        ).fetchone()
        if not tgt:
            raise KeyError("Target missing reference not found")
        if src["status"] != "recovered_bytes" or not src["blob_path"]:
            raise ValueError("Source attachment does not contain preserved file bytes")
        if tgt["status"] not in {"reference_only_missing", "inline_text_recovered"}:
            raise ValueError("Target reference is already preserved")

        try:
            tgt_meta = json.loads(tgt["metadata_json"] or "{}")
        except Exception:
            tgt_meta = {}
        tgt_meta["confirmed_from_attachment_id"] = source_attachment_id
        tgt_meta["confirmed_at"] = now

        db.execute(
            """UPDATE work_package_attachments
               SET mime_type=?, byte_size=?, sha256=?, blob_path=?,
                   extracted_text=COALESCE(NULLIF(?,''),extracted_text),
                   status='recovered_bytes', source_origin='manual_confirm',
                   metadata_json=?, updated_at=?
               WHERE id=? AND workspace_id=?""",
            (
                src["mime_type"],
                int(src["byte_size"] or 0),
                src["sha256"],
                src["blob_path"],
                src["extracted_text"] or "",
                json.dumps(tgt_meta, ensure_ascii=False),
                now,
                target_attachment_id,
                workspace_id,
            ),
        )
        db.execute(
            "DELETE FROM work_package_attachments WHERE id=? AND workspace_id=? AND conversation_id=?",
            (source_attachment_id, workspace_id, conversation_id),
        )
        updated = db.execute(
            "SELECT * FROM work_package_attachments WHERE id=? AND workspace_id=?",
            (target_attachment_id, workspace_id),
        ).fetchone()
    return {
        "confirmed": True,
        "recovered_missing": True,
        "attachment": _normalize_row(updated),
        "removed_source_id": source_attachment_id,
    }


def _resolve_imported_revision(db, ws, source_id, raw, items):
    encoded = json.dumps(raw, ensure_ascii=False, sort_keys=True)
    key = source_id + "#revision-" + hashlib.sha256(encoded.encode()).hexdigest()
    if key in items:
        return items[key]
    if source_id in items:
        return items[source_id]
    # Replaying an already committed shard may return only counts.
    table = "conversations" if ws == "local" else "tenant_conversations"
    scope = "" if ws == "local" else " AND workspace_id=?"
    args = (source_id, key, encoded) + (() if ws == "local" else (ws,))
    rows = db.execute(f"SELECT id FROM {table} WHERE source_id IN (?,?) AND raw_json=?{scope} LIMIT 2", args).fetchall()
    return rows[0][0] if len(rows) == 1 else None


def resolve_conversation_by_source_id(
    workspace_id: str,
    conversation_source_id: str,
    platform: str = "",
) -> str | None:
    """Look up internal conversation_id in local or tenant store from source_id (or ext-<platform>-<id>)."""
    sid = str(conversation_source_id or "").strip()
    if not sid:
        return None
    plat = str(platform or "").strip().lower()
    candidates = [sid]
    if plat and not sid.startswith(f"ext-{plat}-"):
        candidates.append(f"ext-{plat}-{sid}")
    if sid.startswith("ext-") and "-" in sid[4:]:
        # Also allow matching canonical source_id stripped of ext-<platform>-
        parts = sid.split("-", 2)
        if len(parts) == 3 and parts[2]:
            candidates.append(parts[2])

    with _connect() as db:
        table = "conversations" if workspace_id == "local" else "tenant_conversations"
        for cand in candidates:
            if workspace_id == "local":
                row = db.execute(
                    f"SELECT id FROM {table} WHERE id=? OR source_id=? ORDER BY COALESCE(updated_at,created_at) DESC LIMIT 1",
                    (cand, cand),
                ).fetchone()
            else:
                row = db.execute(
                    f"SELECT id FROM {table} WHERE workspace_id=? AND (id=? OR source_id=?) ORDER BY COALESCE(updated_at,created_at) DESC LIMIT 1",
                    (workspace_id, cand, cand),
                ).fetchone()
            if row:
                return str(row["id"])
    return None


def backfill_workspace_attachments(workspace_id: str, *, limit: int = 500, offset: int = 0) -> dict[str, Any]:
    """Scan existing conversations' raw_json in bounded batches and index all attachments & Claude artifacts."""
    initialize()
    is_local = workspace_id == "local"
    conv_table = "conversations" if is_local else "tenant_conversations"
    msg_table = "messages" if is_local else "tenant_messages"

    scanned = 0
    with_files = 0
    total_refs = 0
    total_recovered = 0
    total_missing = 0

    with _connect() as db:
        if is_local:
            total_convs = db.execute(f"SELECT COUNT(*) FROM {conv_table}").fetchone()[0]
            rows = db.execute(
                f"SELECT id, source_id, platform, raw_json FROM {conv_table} ORDER BY COALESCE(updated_at,created_at) DESC LIMIT ? OFFSET ?",
                (max(1, min(int(limit), 2000)), max(0, int(offset))),
            ).fetchall()
        else:
            total_convs = db.execute(
                f"SELECT COUNT(*) FROM {conv_table} WHERE workspace_id=?", (workspace_id,)
            ).fetchone()[0]
            rows = db.execute(
                f"SELECT id, source_id, platform, raw_json FROM {conv_table} WHERE workspace_id=? ORDER BY COALESCE(updated_at,created_at) DESC LIMIT ? OFFSET ?",
                (workspace_id, max(1, min(int(limit), 2000)), max(0, int(offset))),
            ).fetchall()

        for row in rows:
            scanned += 1
            try:
                raw = json.loads(row["raw_json"] or "{}")
            except Exception:
                continue
            if not isinstance(raw, dict):
                continue
            if is_local:
                mrows = db.execute(
                    f"SELECT source_id, ordinal, role, content FROM {msg_table} WHERE conversation_id=? ORDER BY ordinal ASC",
                    (row["id"],),
                ).fetchall()
            else:
                mrows = db.execute(
                    f"SELECT source_id, ordinal, role, content FROM {msg_table} WHERE workspace_id=? AND conversation_id=? ORDER BY ordinal ASC",
                    (workspace_id, row["id"]),
                ).fetchall()
            messages = [dict(m) for m in mrows]
            extracted = extract_conversation_attachments(raw, messages, source_origin="backfill")
            if not extracted:
                continue
            with_files += 1
            for rec in extracted:
                res = upsert_attachment(db, workspace_id, row["id"], rec)
                total_refs += 1
                if res["status"] in {"recovered_bytes", "inline_text_recovered"}:
                    total_recovered += 1
                elif res["status"] == "reference_only_missing":
                    total_missing += 1

    return {
        "workspace_id": workspace_id,
        "total_conversations": int(total_convs),
        "scanned": scanned,
        "offset": offset,
        "has_more": (offset + scanned) < int(total_convs),
        "conversations_with_files": with_files,
        "files_indexed": total_refs,
        "files_recovered": total_recovered,
        "files_missing": total_missing,
    }


def match_missing_files_in_directories(
    workspace_id: str,
    directories: list[str | Path],
    *,
    conversation_id: str | None = None,
    dry_run: bool = True,
) -> dict[str, Any]:
    """Recover `reference_only_missing` attachments strictly by exact (lowercase filename, expected_byte_size)
    inside explicitly user-authorized local directories. Never matches on filename alone when size is missing
    or mismatched.
    """
    initialize()
    with _connect() as db:
        if conversation_id:
            missing_rows = db.execute(
                """SELECT * FROM work_package_attachments
                   WHERE workspace_id=? AND conversation_id=? AND status='reference_only_missing'
                     AND expected_byte_size IS NOT NULL AND expected_byte_size > 0""",
                (workspace_id, conversation_id),
            ).fetchall()
        else:
            missing_rows = db.execute(
                """SELECT * FROM work_package_attachments
                   WHERE workspace_id=? AND status='reference_only_missing'
                     AND expected_byte_size IS NOT NULL AND expected_byte_size > 0""",
                (workspace_id,),
            ).fetchall()

    if not missing_rows:
        return {"dry_run": dry_run, "missing_checked": 0, "matched": 0, "recovered": 0, "items": []}

    wanted: dict[tuple[str, int], list[dict[str, Any]]] = {}
    for row in missing_rows:
        key = (str(row["filename"] or "").strip().lower(), int(row["expected_byte_size"]))
        wanted.setdefault(key, []).append(dict(row))

    found_paths: dict[tuple[str, int], Path] = {}
    for raw_dir in directories:
        d = Path(raw_dir)
        if not d.is_dir():
            continue
        for root, _dirs, files in os.walk(d):
            for fn in files:
                low = fn.lower()
                # Fast pre-check before stat()
                if not any(k[0] == low for k in wanted):
                    continue
                fp = Path(root) / fn
                try:
                    sz = fp.stat().st_size
                except OSError:
                    continue
                key = (low, sz)
                if key in wanted and key not in found_paths:
                    found_paths[key] = fp

    matched_items = []
    recovered_count = 0
    for key, rows in wanted.items():
        fp = found_paths.get(key)
        if not fp:
            continue
        raw_bytes = None if dry_run else fp.read_bytes()
        for r in rows:
            matched_items.append({
                "attachment_id": r["id"],
                "conversation_id": r["conversation_id"],
                "filename": r["filename"],
                "expected_byte_size": r["expected_byte_size"],
                "matched_path": str(fp),
            })
            if not dry_run and raw_bytes is not None:
                attach_file_to_conversation(
                    workspace_id,
                    r["conversation_id"],
                    filename=r["filename"],
                    content_bytes=raw_bytes,
                    mime_type=str(r.get("mime_type") or ""),
                    attachment_id=r["id"],
                    source_origin="seedbridge_local_match",
                    metadata={"matched_local_path": str(fp)},
                )
                recovered_count += 1

    return {
        "dry_run": bool(dry_run),
        "missing_checked": len(missing_rows),
        "matched": len(matched_items),
        "recovered": recovered_count,
        "items": matched_items[:200],
    }


# ─────────────────────────────────────────────────────────────────────────────
# Streaming Export Package Importers (ChatGPT Sharded ZIP/Dir, Claude ZIP/Dir, Antigravity)
# ─────────────────────────────────────────────────────────────────────────────

def _build_chatgpt_asset_lookup(names: list[str]) -> dict[str, str]:
    """Map provider file IDs (`file-XYZ`, `file_0000...`) to member path / relative path."""
    lookup = {}
    ambiguous = set()
    for member in names:
        base = Path(member).name
        if not base.startswith(("file-", "file_")):
            continue
        stem = Path(base).stem
        keys = {stem, base}
        match = re.fullmatch(r"(file[-_][A-Za-z0-9]+)(?:[-_].+)?", stem)
        if match:
            keys.add(match.group(1))
        for key in keys:
            if key in lookup:
                ambiguous.add(key)
            lookup[key] = member
    # Keep ambiguous keys blocked, including their .dat fallback.
    return {key: value for key, value in lookup.items()
            if key not in ambiguous and Path(key).stem not in ambiguous}


def _is_chatgpt_conv_shard(member_name: str) -> bool:
    base = Path(member_name).name.lower()
    return base == "conversations.json" or bool(re.fullmatch(r"conversations-\d+\.json", base))


def _import_claude_projects_json(
    workspace_id: str,
    projects_data: list[dict[str, Any]],
    *,
    source_origin: str = "export_zip",
) -> dict[str, int]:
    """Import Claude projects.json knowledge docs as work-package conversations + attachments."""
    import tenant_archive_store

    convs_added = 0
    docs_added = 0
    for proj in projects_data:
        if not isinstance(proj, dict):
            continue
        docs = proj.get("docs") or []
        if not isinstance(docs, list) or not docs:
            continue
        puuid = str(proj.get("uuid") or uuid.uuid4().hex)
        pname = str(proj.get("name") or "Claude Project").strip()
        pdesc = str(proj.get("description") or "").strip()
        created_at = proj.get("created_at") or _now()
        msgs = []
        atts_inv = []
        for idx, doc in enumerate(docs):
            if not isinstance(doc, dict):
                continue
            fn = str(doc.get("filename") or f"project-doc-{idx + 1}.md").strip()
            body = str(doc.get("content") or "")
            if not body.strip():
                continue
            msgs.append({
                "id": str(doc.get("uuid") or f"{puuid}-doc-{idx}"),
                "role": "user",
                "content": f"[Claude Project Document: {fn}]\n\n{body}",
                "created_at": doc.get("created_at") or created_at,
            })
            atts_inv.append({
                "provider_file_id": str(doc.get("uuid") or f"claude-proj-doc:{puuid}:{idx}"),
                "filename": fn,
                "direction": "uploaded",
                "kind": "pasted_doc",
                "message_ordinal": idx,
                "extracted_text": body,
                "status": "inline_text_recovered",
                "source_origin": source_origin,
            })
            docs_added += 1
        if not msgs:
            continue
        payload = json.dumps(
            [{
                "id": f"claude-project-{puuid}",
                "title": f"Claude Project: {pname}",
                "source_platform": "claude",
                "created_at": created_at,
                "description": pdesc,
                "messages": msgs,
                "attachments_inventory": atts_inv,
            }],
            ensure_ascii=False,
        )
        if workspace_id == "local":
            archive_store.import_json(payload, f"claude-project-{puuid[:8]}.json")
        else:
            tenant_archive_store.import_json(workspace_id, payload, f"claude-project-{puuid[:8]}.json")
        convs_added += 1
    return {"projects_imported": convs_added, "project_docs": docs_added}


def import_export_zip(
    workspace_id: str,
    zip_path: str | Path,
    filename: str = "export.zip",
    *,
    progress_cb: Callable[[int, int], None] | None = None,
) -> dict[str, Any] | None:
    """Detect and stream-import a ChatGPT or Claude full export ZIP (including sharded conversations-*.json,
    extensionless file-*.dat blobs, conversation_asset_file_names.json, and Claude projects.json).

    Returns None if the ZIP is NOT a recognized AI export package (so callers can fall back to generic ZIP text extraction).
    Low-RAM safe: streams each shard to a temp file and reads individual .dat members on demand.
    """
    import tenant_archive_store

    zp = Path(zip_path)
    if not zp.is_file() or not zipfile.is_zipfile(zp):
        return None

    initialize()
    with zipfile.ZipFile(zp, "r") as zf:
        members = [info.filename for info in zf.infolist() if not info.is_dir()]
        conv_shards = sorted([m for m in members if _is_chatgpt_conv_shard(m)])
        if not conv_shards:
            from archive_parts import ASSET
            if not any(ASSET.fullmatch(Path(name).name) for name in members):
                return None
            # Preserve a standalone asset part for exact matching after other parts arrive.
            if any(not ASSET.fullmatch(Path(name).name) and Path(name).name not in
                   {"export_manifest.json", "conversation_asset_file_names.json", "library_files.json"}
                   for name in members):
                return None

        # Check if this is ChatGPT or Claude by inspecting member names
        has_asset_map = next((m for m in members if Path(m).name.lower() == "conversation_asset_file_names.json"), None)
        has_projects_json = next((m for m in members if Path(m).name.lower() == "projects.json"), None)
        import_errors: list[dict[str, str]] = []
        asset_file_names: dict[str, str] = {}
        if has_asset_map:
            try:
                raw_map = json.loads(zf.read(has_asset_map).decode("utf-8-sig", errors="replace"))
                if isinstance(raw_map, dict):
                    asset_file_names = {str(k): str(v) for k, v in raw_map.items()}
                else:
                    import_errors.append({"member": has_asset_map, "error": "Expected a JSON object mapping asset filenames"})
            except Exception as exc:
                import_errors.append({"member": has_asset_map, "error": f"Failed reading asset filename map: {exc}"})

        member_lookup = _build_chatgpt_asset_lookup(members)
        dat_members = {m for m in members if Path(m).suffix.lower() == ".dat"}
        matched_members: set[str] = set()
        blob_dir_before = _blob_dir(workspace_id)
        existing_blobs_before = (
            {p.name for p in blob_dir_before.iterdir() if p.is_file()}
            if blob_dir_before.is_dir()
            else set()
        )

        def _zip_blob_resolver(pfid: str, fname: str) -> tuple[bytes, str] | None:
            cand = None
            if pfid and pfid in member_lookup:
                cand = member_lookup[pfid]
            elif pfid and f"{pfid}.dat" in member_lookup:
                cand = member_lookup[f"{pfid}.dat"]
            if not cand:
                return None
            try:
                info = zf.getinfo(cand)
                if info.file_size > 100 * 1024 * 1024:
                    return None
                matched_members.add(cand)
                return zf.read(cand), Path(cand).name
            except Exception:
                return None

        total_convs = 0
        total_msgs = 0
        total_files_ref = 0
        total_files_rec = 0
        total_files_text_only = 0
        total_files_miss = 0
        last_import_id = ""
        if not conv_shards:
            with zp.open("rb") as handle:
                digest = hashlib.file_digest(handle, "sha256").hexdigest()
            last_import_id = "asset-part-" + digest
            if workspace_id == "local":
                with archive_store._connect() as local_db:
                    local_db.execute("INSERT OR IGNORE INTO imports VALUES(?,?,?,?,?,?,?)",
                                     (last_import_id, Path(filename).name, "chatgpt", digest, 0, 0, _now()))
        detected_platform = "chatgpt" if (len(conv_shards) != 1 or has_asset_map) else "archive"
        all_items: list[dict[str, Any]] = []

        quota_state: dict[str, int] | None = None
        if str(workspace_id or "local") != "local":
            quota_state = {"used": hosted_storage_used_bytes(workspace_id), "limit": int(HOSTED_STORAGE_BYTES)}

        try:
            for shard_idx, shard_member in enumerate(conv_shards):
                if progress_cb:
                    try:
                        progress_cb(shard_idx, max(1, len(conv_shards)))
                    except Exception:
                        pass

                # Stream shard JSON out of ZIP to a temp file so we never duplicate a huge JSON in RAM
                fd, tmp_str = tempfile.mkstemp(prefix="sr_shard_", suffix=".json")
                os.close(fd)
                tmp_shard = Path(tmp_str)
                try:
                    with zf.open(shard_member, "r") as src_stream, tmp_shard.open("wb") as dst_stream:
                        shutil.copyfileobj(src_stream, dst_stream, length=1024 * 1024)

                    if workspace_id == "local":
                        res = archive_store.import_json_path(tmp_shard, Path(shard_member).name, skip_work_package_index=True)
                        shard_items = res.get("conversations") or []
                    else:
                        res = tenant_archive_store.import_json_path(workspace_id, tmp_shard, Path(shard_member).name, skip_work_package_index=True)
                        shard_items = res.get("items") or []

                    last_import_id = str(res.get("import_id") or last_import_id)
                    if res.get("platform"):
                        detected_platform = str(res["platform"])
                    total_convs += len(shard_items) if isinstance(shard_items, list) else int(res.get("conversations") or 0)
                    total_msgs += int(res.get("message_count") or res.get("messages") or 0)
                    if isinstance(shard_items, list):
                        all_items.extend(shard_items)

                    # Now resolve attachments & blobs for every conversation in this shard inside one SQLite transaction
                    conv_id_by_source = {
                        str(it.get("source_id") or ""): str(it.get("id") or "")
                        for it in (shard_items if isinstance(shard_items, list) else [])
                        if isinstance(it, dict) and it.get("id")
                    }
                    with _connect() as shard_db:
                        for idx, raw_conv in enumerate(archive_store.iter_json_array(tmp_shard)):
                            if not isinstance(raw_conv, dict):
                                continue
                            src_id = archive_store._source_id(raw_conv, idx)
                            cid = _resolve_imported_revision(shard_db, workspace_id, src_id, raw_conv, conv_id_by_source)
                            if not cid:
                                continue
                            msgs = archive_store._messages(raw_conv, src_id)
                            cov = index_conversation_attachments(
                                workspace_id,
                                cid,
                                raw_conv,
                                msgs,
                                asset_file_names=asset_file_names,
                                blob_resolver=_zip_blob_resolver,
                                source_origin="export_zip",
                                allow_heavy_docs=False,
                                db=shard_db,
                                quota_state=quota_state,
                            )
                            total_files_ref += cov["referenced"]
                            total_files_rec += cov["original_files_preserved"]
                            total_files_text_only += cov["readable_text_only"]
                            total_files_miss += cov["missing"] + cov["failed"]
                finally:
                    tmp_shard.unlink(missing_ok=True)
        except (StorageQuotaExceededError, StorageUsageUnavailableError):
            # Roll back any newly written blobs from this rejected export so disk usage stays within quota
            if blob_dir_before.is_dir():
                for p in blob_dir_before.iterdir():
                    if p.is_file() and p.name not in existing_blobs_before:
                        p.unlink(missing_ok=True)
            raise

        # Import Claude projects.json if present (never swallow errors silently)
        projects_stats = {"projects_imported": 0, "project_docs": 0}
        projects_error = ""
        if has_projects_json:
            try:
                proj_data = json.loads(zf.read(has_projects_json).decode("utf-8-sig", errors="replace"))
                if not isinstance(proj_data, list):
                    raise ValueError("projects.json root is not a JSON array")
                if proj_data:
                    projects_stats = _import_claude_projects_json(workspace_id, proj_data, source_origin="export_zip")
                    total_convs += projects_stats["projects_imported"]
                    total_files_ref += projects_stats["project_docs"]
                    total_files_rec += projects_stats["project_docs"]
            except Exception as exc:
                projects_error = f"Failed reading {has_projects_json}: {exc}"
                import_errors.append({"member": has_projects_json, "error": projects_error})

    if progress_cb:
        try:
            progress_cb(len(conv_shards), max(1, len(conv_shards)))
        except Exception:
            pass

    unassigned_dats = sorted(dat_members - matched_members)
    file_cov_complete = (total_files_miss == 0 and total_files_text_only == 0 and not import_errors and not unassigned_dats)
    cov_status = "complete" if file_cov_complete else "partial"
    summary_parts = [f"{total_convs} conversations", f"{total_files_ref} file references", f"{total_files_rec} preserved"]
    if total_files_text_only > 0:
        summary_parts.append(f"{total_files_text_only} readable text only")
    summary_parts.append(f"{total_files_miss} missing")
    if unassigned_dats:
        summary_parts.append(f"{len(unassigned_dats)} unassigned export file(s)")
    if import_errors:
        summary_parts.append(f"{len(import_errors)} member error(s)")
    coverage = {
        "unit": "work_package",
        "detected": total_convs,
        "processed": total_convs,
        "shards": len(conv_shards),
        "unreadable": [e["member"] for e in import_errors],
        "errors": import_errors,
        "files_referenced": total_files_ref,
        "files_recovered": total_files_rec,
        "original_files_preserved": total_files_rec,
        "readable_text_only": total_files_text_only,
        "files_missing": total_files_miss,
        "unassigned_files_count": len(unassigned_dats),
        "unassigned_files_sample": unassigned_dats[:50],
        "projects_imported": projects_stats["projects_imported"],
        "project_docs": projects_stats["project_docs"],
        "status": cov_status,
        "summary": " · ".join(summary_parts),
    }
    if projects_error:
        coverage["projects_error"] = projects_error
    reasons = []
    if import_errors:
        reasons.append("; ".join(f"{e['member']}: {e['error']}" for e in import_errors))
    if total_files_text_only > 0:
        reasons.append(f"{total_files_text_only} file(s) had readable text extracted in the export, but the original binary file bytes were absent.")
    if total_files_miss > 0:
        reasons.append(
            f"{total_files_miss} referenced file(s) had no binary contents in this export archive "
            "and are marked missing so you can recover them from the live thread or local folders."
        )
    if reasons:
        coverage["reason"] = " ".join(reasons)

    return {
        "import_id": last_import_id or uuid.uuid4().hex,
        "platform": detected_platform,
        "conversations": total_convs,
        "messages": total_msgs,
        "message_count": total_msgs,
        "items": all_items,
        "duplicate": False,
        "work_package": True,
        "coverage": coverage,
        "filename": Path(filename).name,
    }


def import_export_directory(
    workspace_id: str,
    directory: str | Path,
    *,
    progress_cb: Callable[[int, str], None] | None = None,
) -> dict[str, Any]:
    """Stream-import an unzipped ChatGPT (`CHAT GPT/`), Claude (`CLAUDE DATA/`), or Antigravity brain session folder."""
    import tenant_archive_store

    root = Path(directory)
    if not root.is_dir():
        raise ValueError(f"Export directory not found: {directory}")

    initialize()
    # Check for Antigravity session folder (.system_generated/logs/transcript.jsonl + .user_uploaded/)
    transcript = root / ".system_generated" / "logs" / "transcript.jsonl"
    if transcript.is_file():
        return import_antigravity_session_directory(workspace_id, root)

    # Otherwise check for ChatGPT / Claude conversations*.json
    conv_shards = sorted([p for p in root.iterdir() if p.is_file() and _is_chatgpt_conv_shard(p.name)])
    if not conv_shards:
        raise ValueError(f"No conversations.json or conversations-*.json shards found in {root}")

    import_errors: list[dict[str, str]] = []
    asset_file_names: dict[str, str] = {}
    map_path = root / "conversation_asset_file_names.json"
    if map_path.is_file():
        try:
            raw_map = json.loads(map_path.read_text(encoding="utf-8-sig", errors="replace"))
            if isinstance(raw_map, dict):
                asset_file_names = {str(k): str(v) for k, v in raw_map.items()}
            else:
                import_errors.append({"member": map_path.name, "error": "Expected a JSON object mapping asset filenames"})
        except Exception as exc:
            import_errors.append({"member": map_path.name, "error": f"Failed reading asset filename map: {exc}"})

    rel_files = [str(p.relative_to(root)).replace("\\", "/") for p in root.rglob("*") if p.is_file()]
    member_lookup = _build_chatgpt_asset_lookup(rel_files)
    dat_members = {m for m in rel_files if Path(m).suffix.lower() == ".dat"}
    matched_members: set[str] = set()
    blob_dir_before = _blob_dir(workspace_id)
    existing_blobs_before = (
        {p.name for p in blob_dir_before.iterdir() if p.is_file()}
        if blob_dir_before.is_dir()
        else set()
    )

    def _dir_blob_resolver(pfid: str, fname: str) -> tuple[bytes, str] | None:
        cand = None
        if pfid and pfid in member_lookup:
            cand = member_lookup[pfid]
        elif pfid and f"{pfid}.dat" in member_lookup:
            cand = member_lookup[f"{pfid}.dat"]
        if not cand:
            return None
        fp = root / cand
        if not fp.is_file() or fp.stat().st_size > 100 * 1024 * 1024:
            return None
        matched_members.add(cand)
        return fp.read_bytes(), fp.name

    total_convs = 0
    total_msgs = 0
    total_files_ref = 0
    total_files_rec = 0
    total_files_text_only = 0
    total_files_miss = 0
    detected_platform = "chatgpt" if (len(conv_shards) > 1 or map_path.is_file()) else "archive"
    last_import_id = ""

    quota_state: dict[str, int] | None = None
    if str(workspace_id or "local") != "local":
        quota_state = {"used": hosted_storage_used_bytes(workspace_id), "limit": int(HOSTED_STORAGE_BYTES)}

    try:
        for shard_idx, shard_path in enumerate(conv_shards):
            if progress_cb:
                pct = 10 + int(80 * (shard_idx / max(1, len(conv_shards))))
                progress_cb(pct, f"Importing {shard_path.name} ({shard_idx + 1}/{len(conv_shards)})...")
            if workspace_id == "local":
                res = archive_store.import_json_path(shard_path, shard_path.name, skip_work_package_index=True)
                shard_items = res.get("conversations") or []
            else:
                res = tenant_archive_store.import_json_path(workspace_id, shard_path, shard_path.name, skip_work_package_index=True)
                shard_items = res.get("items") or []
            last_import_id = str(res.get("import_id") or last_import_id)
            if res.get("platform"):
                detected_platform = str(res["platform"])
            total_convs += len(shard_items) if isinstance(shard_items, list) else int(res.get("conversations") or 0)
            total_msgs += int(res.get("message_count") or res.get("messages") or 0)
            conv_id_by_source = {
                str(it.get("source_id") or ""): str(it.get("id") or "")
                for it in (shard_items if isinstance(shard_items, list) else [])
                if isinstance(it, dict) and it.get("id")
            }
            with _connect() as shard_db:
                for idx, raw_conv in enumerate(archive_store.iter_json_array(shard_path)):
                    if not isinstance(raw_conv, dict):
                        continue
                    src_id = archive_store._source_id(raw_conv, idx)
                    cid = _resolve_imported_revision(shard_db, workspace_id, src_id, raw_conv, conv_id_by_source)
                    if not cid:
                        continue
                    msgs = archive_store._messages(raw_conv, src_id)
                    cov = index_conversation_attachments(
                        workspace_id,
                        cid,
                        raw_conv,
                        msgs,
                        asset_file_names=asset_file_names,
                        blob_resolver=_dir_blob_resolver,
                        source_origin="export_dir",
                        allow_heavy_docs=False,
                        db=shard_db,
                        quota_state=quota_state,
                    )
                    total_files_ref += cov["referenced"]
                    total_files_rec += cov["original_files_preserved"]
                    total_files_text_only += cov["readable_text_only"]
                    total_files_miss += cov["missing"] + cov["failed"]
    except (StorageQuotaExceededError, StorageUsageUnavailableError):
        if blob_dir_before.is_dir():
            for p in blob_dir_before.iterdir():
                if p.is_file() and p.name not in existing_blobs_before:
                    p.unlink(missing_ok=True)
        raise

    projects_stats = {"projects_imported": 0, "project_docs": 0}
    projects_error = ""
    proj_path = root / "projects.json"
    if proj_path.is_file():
        try:
            proj_data = json.loads(proj_path.read_text(encoding="utf-8-sig", errors="replace"))
            if not isinstance(proj_data, list):
                raise ValueError("projects.json root is not a JSON array")
            if proj_data:
                projects_stats = _import_claude_projects_json(workspace_id, proj_data, source_origin="export_dir")
                total_convs += projects_stats["projects_imported"]
                total_files_ref += projects_stats["project_docs"]
                total_files_rec += projects_stats["project_docs"]
        except Exception as exc:
            projects_error = f"Failed reading {proj_path.name}: {exc}"
            import_errors.append({"member": proj_path.name, "error": projects_error})

    unassigned_dats = sorted(dat_members - matched_members)
    dir_complete = (total_files_miss == 0 and total_files_text_only == 0 and not import_errors and not unassigned_dats)
    summary_parts = [f"{total_convs} conversations", f"{total_files_ref} file references", f"{total_files_rec} preserved"]
    if total_files_text_only > 0:
        summary_parts.append(f"{total_files_text_only} readable text only")
    summary_parts.append(f"{total_files_miss} missing")
    if unassigned_dats:
        summary_parts.append(f"{len(unassigned_dats)} unassigned export file(s)")
    if import_errors:
        summary_parts.append(f"{len(import_errors)} member error(s)")
    dir_cov: dict[str, Any] = {
        "unit": "work_package",
        "detected": total_convs,
        "processed": total_convs,
        "shards": len(conv_shards),
        "unreadable": [e["member"] for e in import_errors],
        "errors": import_errors,
        "files_referenced": total_files_ref,
        "files_recovered": total_files_rec,
        "original_files_preserved": total_files_rec,
        "readable_text_only": total_files_text_only,
        "files_missing": total_files_miss,
        "unassigned_files_count": len(unassigned_dats),
        "unassigned_files_sample": unassigned_dats[:50],
        "projects_imported": projects_stats["projects_imported"],
        "project_docs": projects_stats["project_docs"],
        "status": "complete" if dir_complete else "partial",
        "summary": " · ".join(summary_parts),
    }
    if projects_error:
        dir_cov["projects_error"] = projects_error
    return {
        "import_id": last_import_id or uuid.uuid4().hex,
        "platform": detected_platform,
        "conversations": total_convs,
        "messages": total_msgs,
        "work_package": True,
        "coverage": dir_cov,
    }


def extract_antigravity_session_files(session_dir: str | Path) -> list[dict[str, Any]]:
    """Inventory uploaded (.user_uploaded/*) and generated root artifacts for an Antigravity brain session."""
    root = Path(session_dir)
    if not root.is_dir():
        return []
    found: list[dict[str, Any]] = []
    uploaded_dir = root / ".user_uploaded"
    if uploaded_dir.is_dir():
        for fp in sorted(uploaded_dir.iterdir()):
            if fp.is_file() and not fp.name.startswith("."):
                found.append({
                    "path": fp,
                    "filename": fp.name,
                    "direction": "uploaded",
                    "kind": "image" if fp.suffix.lower() in _IMAGE_EXTENSIONS else "file",
                    "provider_file_id": f"antigravity-upload:{root.name}:{fp.name}",
                })
    # Generated artifacts at session root (skip hidden/system/scratch dirs and metadata sidecars)
    for fp in sorted(root.iterdir()):
        if not fp.is_file():
            continue
        if fp.name.startswith(".") or fp.name.endswith(".metadata.json") or ".resolved" in fp.name:
            continue
        if fp.suffix.lower() in {".md", ".json", ".png", ".jpg", ".jpeg", ".webp", ".html", ".svg", ".pdf", ".docx", ".csv", ".txt", ".py"}:
            found.append({
                "path": fp,
                "filename": fp.name,
                "direction": "generated",
                "kind": "image" if fp.suffix.lower() in _IMAGE_EXTENSIONS else "artifact",
                "provider_file_id": f"antigravity-artifact:{root.name}:{fp.name}",
            })
    return found


def import_antigravity_session_directory(workspace_id: str, session_dir: str | Path) -> dict[str, Any]:
    """Import an Antigravity brain/<session-uuid> folder as a complete work package (transcript + uploads + artifacts)."""
    import tenant_archive_store

    root = Path(session_dir)
    transcript = root / ".system_generated" / "logs" / "transcript.jsonl"
    messages: list[dict[str, Any]] = []
    session_id = root.name

    if transcript.is_file():
        with transcript.open("r", encoding="utf-8", errors="replace") as f:
            for line_no, raw_line in enumerate(f):
                raw_line = raw_line.strip()
                if not raw_line:
                    continue
                try:
                    entry = json.loads(raw_line)
                except Exception:
                    continue
                role = str(entry.get("role") or entry.get("author") or entry.get("type") or "").lower()
                if role not in {"user", "assistant", "model", "human"}:
                    continue
                norm_role = "user" if role in {"user", "human"} else "assistant"
                content = entry.get("content") or entry.get("text") or entry.get("message") or ""
                if isinstance(content, list):
                    content = "\n".join(
                        str(p.get("text") or p.get("content") or "") if isinstance(p, dict) else str(p)
                        for p in content
                    )
                text = str(content or "").strip()
                if not text:
                    continue
                messages.append({
                    "id": str(entry.get("id") or f"{session_id}-{line_no}"),
                    "role": norm_role,
                    "content": text,
                    "created_at": entry.get("timestamp") or entry.get("created_at"),
                })

    title = f"Antigravity Session {session_id[:8]}"
    for m in messages:
        if m["role"] == "user" and len(m["content"]) > 4:
            title = m["content"].splitlines()[0][:96]
            break

    if not messages:
        messages = [{"id": f"{session_id}-0", "role": "user", "content": f"Antigravity session {session_id}"}]

    payload = json.dumps(
        [{
            "id": f"antigravity-{session_id}",
            "title": title,
            "source_platform": "antigravity",
            "created_at": _now(),
            "messages": messages,
        }],
        ensure_ascii=False,
    )
    if workspace_id == "local":
        res = archive_store.import_json(payload, f"antigravity-{session_id[:8]}.json")
        convs = res.get("conversations") or []
        cid = convs[0]["id"] if convs else resolve_conversation_by_source_id(workspace_id, f"antigravity-{session_id}", "antigravity")
    else:
        res = tenant_archive_store.import_json(workspace_id, payload, f"antigravity-{session_id[:8]}.json")
        convs = res.get("items") or []
        cid = convs[0]["id"] if convs else resolve_conversation_by_source_id(workspace_id, f"antigravity-{session_id}", "antigravity")

    files = extract_antigravity_session_files(root)
    recovered = 0
    if cid and files:
        for fmeta in files:
            fp: Path = fmeta["path"]
            if fp.stat().st_size > 100 * 1024 * 1024:
                continue
            # Pin to exact message ordinal if filename appears in a turn
            ordinal = -1
            for idx, m in enumerate(messages):
                if fmeta["filename"] in m["content"]:
                    ordinal = idx
                    break
            attach_file_to_conversation(
                workspace_id,
                cid,
                filename=fmeta["filename"],
                content_bytes=fp.read_bytes(),
                direction=fmeta["direction"],
                kind=fmeta["kind"],
                message_ordinal=ordinal,
                provider_file_id=fmeta["provider_file_id"],
                conversation_source_id=f"antigravity-{session_id}",
                source_origin="export_dir",
                metadata={"antigravity_session": session_id},
            )
            recovered += 1

    cov = get_thread_attachments(workspace_id, cid)["coverage"] if cid else thread_coverage_summary([])
    return {
        "import_id": res.get("import_id"),
        "conversation_id": cid,
        "platform": "antigravity",
        "conversations": 1,
        "messages": len(messages),
        "work_package": True,
        "coverage": cov,
        "files_recovered": recovered,
    }
