"""Read-only, provider-aware normalization of local AI conversation files.

This module deliberately has no server or credential dependency. Both the
installed SeedBridge companion and the in-app local connector use it.
"""
from __future__ import annotations

from email import policy as email_policy
from email.parser import BytesParser
from email.utils import parsedate_to_datetime
import html
from html.parser import HTMLParser
import io
import json
import hashlib
import os
import re
import sys
import warnings
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

try:
    from compression import zstd as _stdlib_zstd
except ImportError:
    _stdlib_zstd = None

try:
    import zstandard as _thirdparty_zstd
except ImportError:
    _thirdparty_zstd = None

try:
    import ijson
except ImportError:
    ijson = None


def _decompress_zst(raw: bytes) -> bytes:
    if _stdlib_zstd is not None:
        return _stdlib_zstd.decompress(raw)
    if _thirdparty_zstd is not None:
        return _thirdparty_zstd.ZstdDecompressor().decompress(raw)
    raise RuntimeError("Zstandard decompression requires Python 3.14+ or the zstandard package")


def _iter_jsonl_lines(path: Path):
    if path.name.lower().endswith(".jsonl.zst"):
        text = _decompress_zst(path.read_bytes()).decode("utf-8-sig", errors="replace")
        for line in text.splitlines():
            yield line
        return
    with path.open("r", encoding="utf-8-sig") as stream:
        for line in stream:
            yield line

CONVERSATION_SUFFIXES = {".json", ".jsonl"}
WORK_DOC_SUFFIXES = {".md", ".markdown", ".txt", ".rst", ".csv", ".pdf", ".docx"}
PROVIDER_SUFFIXES = {
    "aider": {".md"},
    "antigravity_docs": {".md"},
    "exports": {".json", ".zip", ".html", ".ics", ".mbox", ".pdf", ".md"},
    "folder": CONVERSATION_SUFFIXES | WORK_DOC_SUFFIXES,
}
_SKIP_DIR_NAMES = {
    "node_modules", ".git", "__pycache__", "browser_evidence", "scratch", "steps", ".user_uploaded",
    "dist", "dist-embed", "build", "venv", ".venv", "target", ".next", ".cache", "vendor",
}
_EXPORT_SUBDIR_HINTS = (
    "takeout", "google ai studio", "ai studio", "my activity", "gemini",
    "drive", "calendar", "keep", "mail", "gmail", "chatgpt", "openai", "claude", "anthropic", "grok",
)
_MAX_WORK_DOC_BYTES = 5 * 1024 * 1024
_MAX_WORK_PDF_BYTES = 50 * 1024 * 1024
_MAX_WORK_DOCX_BYTES = 25 * 1024 * 1024
_SKIP_FOLDER_FILENAMES = frozenset({
    "package-lock.json", "package.json", "tsconfig.json", "jsconfig.json", "composer.json",
    "yarn.lock", "pnpm-lock.yaml", "license.txt", "license.md", ".eslintrc.json", "manifest.json",
})
_MAX_MBOX_MSG_BYTES = 2 * 1024 * 1024
_MAX_MBOX_STREAM_BYTES = 50 * 1024 * 1024 * 1024
_MEDIA_AND_BINARY_EXTS = frozenset({
    ".jpg", ".jpeg", ".png", ".gif", ".webp", ".heic", ".heif", ".bmp", ".tif", ".tiff", ".svg", ".raw", ".cr2", ".nef", ".dng",
    ".mp4", ".mov", ".avi", ".mkv", ".webm", ".m4v", ".3gp", ".wmv", ".flv",
    ".mp3", ".wav", ".m4a", ".ogg", ".flac", ".aac", ".opus",
    ".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx",
    ".exe", ".dll", ".msi", ".dmg", ".pkg", ".iso", ".bin", ".apk", ".ipa", ".so", ".dylib",
    ".zip", ".tar", ".gz", ".7z", ".rar", ".sqlite", ".db",
})


class _HTMLTextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self._parts: list[str] = []
        self._skip = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        if t in {"script", "style"}:
            self._skip = True
        elif t in {"br", "p", "div", "li", "tr", "h1", "h2", "h3", "h4"}:
            self._parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in {"script", "style"}:
            self._skip = False
        elif t in {"p", "div", "li", "tr"}:
            self._parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self._skip and data:
            self._parts.append(data)

    def get_text(self) -> str:
        raw = html.unescape("".join(self._parts))
        lines = [" ".join(ln.split()) for ln in raw.splitlines()]
        return "\n".join(ln for ln in lines if ln).strip()


def _html_to_text(raw_html: str) -> str:
    parser = _HTMLTextExtractor()
    try:
        parser.feed(raw_html or "")
        parser.close()
        return parser.get_text()
    except Exception:
        cleaned = re.sub(r"<[^>]+>", " ", raw_html or "")
        return re.sub(r"\s+", " ", html.unescape(cleaned)).strip()


def provider_catalog() -> dict[str, dict[str, Any]]:
    home = Path.home()
    appdata = Path(os.environ["APPDATA"]) if os.environ.get("APPDATA") else None
    localappdata = Path(os.environ["LOCALAPPDATA"]) if os.environ.get("LOCALAPPDATA") else None
    codex_home = Path(os.environ.get("CODEX_HOME", str(home / ".codex")))
    claude_home = Path(os.environ.get("CLAUDE_CONFIG_DIR", str(home / ".claude")))
    cowork = [p for p in (
        appdata / "Claude" if appdata else None,
        localappdata / "AnthropicClaude" if localappdata else None,
        home / "Library" / "Application Support" / "Claude" if sys.platform == "darwin" else None,
    ) if p]
    cursor = [p for p in (
        appdata / "Cursor" / "User" / "workspaceStorage" if appdata else None,
        home / "Library" / "Application Support" / "Cursor" / "User" / "workspaceStorage" if sys.platform == "darwin" else None,
    ) if p]
    opencode_paths = [p for p in (
        home / ".local" / "share" / "opencode",
        home / ".opencode",
        localappdata / "opencode" if localappdata else None,
        appdata / "opencode" if appdata else None,
    ) if p]
    antigravity_paths = [home / ".gemini" / "antigravity" / "brain"]
    downloads_paths = [home / "Downloads"]
    ai_studio_candidates = [
        home / "Downloads" / "Google AI Studio",
        home / "Google Drive" / "My Drive" / "Google AI Studio",
        home / "Google Drive" / "Google AI Studio",
        home / "My Drive" / "Google AI Studio",
    ]
    if os.name == "nt":
        for drive_letter in ("G", "H", "I", "D", "E"):
            ai_studio_candidates.append(Path(f"{drive_letter}:\\My Drive\\Google AI Studio"))
    elif sys.platform == "darwin":
        cloud_root = home / "Library" / "CloudStorage"
        try:
            if cloud_root.is_dir():
                for child in cloud_root.iterdir():
                    if child.name.startswith("GoogleDrive-"):
                        ai_studio_candidates.append(child / "My Drive" / "Google AI Studio")
        except OSError:
            pass
    return {
        "antigravity": {"name": "Antigravity (Chats)", "paths": antigravity_paths},
        "antigravity_docs": {"name": "Antigravity Docs & Blueprints", "paths": antigravity_paths},
        "codex": {"name": "Codex", "paths": [codex_home / "sessions", codex_home / "archived_sessions"]},
        "claude_code": {"name": "Claude Code", "paths": [claude_home / "projects"]},
        "claude_cowork": {"name": "Claude Cowork", "paths": cowork},
        "cursor": {"name": "Cursor", "paths": cursor},
        "gemini_cli": {"name": "Gemini CLI", "paths": [home / ".gemini" / "tmp"]},
        "google_ai_studio": {"name": "Google AI Studio (Drive / Local)", "paths": ai_studio_candidates},
        "opencode": {"name": "OpenCode", "paths": opencode_paths},
        "jan": {"name": "Jan", "paths": [p for p in (
            appdata / "Jan" / "data" / "threads" if appdata else None,
            home / "Library" / "Application Support" / "Jan" / "data" / "threads" if sys.platform == "darwin" else None,
            home / ".local" / "share" / "Jan" / "data" / "threads" if os.name != "nt" else None,
        ) if p]},
        "exports": {"name": "ChatGPT, Claude, Gemini & Google Takeout Exports (Downloads)", "paths": downloads_paths},
        "aider": {"name": "Aider", "paths": []},
        "open_webui": {"name": "Open WebUI export", "paths": []},
        "librechat": {"name": "LibreChat export", "paths": []},
        "anythingllm": {"name": "AnythingLLM export", "paths": []},
        "folder": {"name": "AI or work folder", "paths": []},
    }


def _looks_like_ai_export_json(path: Path) -> bool:
    try:
        with path.open("rb") as fh:
            head = fh.read(8192).decode("utf-8", errors="ignore")
    except OSError:
        return False
    return any(
        marker in head
        for marker in (
            '"mapping"',
            '"chat_messages"',
            '"chunkedPrompt"',
            '"runSettings"',
            '"safeHtmlItem"',
            '"conversations"',
            '"Gemini Apps"',
            '"textContent"',
            '"responses"',
        )
    )


def _zip_member_kind(member_name: str) -> str | None:
    """Classify a ZIP member path without reading its payload. Returns kind or None if ignored."""
    norm = member_name.replace("\\", "/")
    low = norm.lower()
    base = Path(norm).name.lower()
    if not base or base.startswith(".") or "__macosx" in low:
        return None
    suffix = Path(base).suffix.lower()
    if suffix in _MEDIA_AND_BINARY_EXTS:
        return None
    if base in {"conversations.json", "chat.json", "chats.json", "prod-grok-backend.json"}:
        return "export_json"
    if suffix == ".json" and re.match(r"^conversations[-_]\d+\.json$", base):
        return "export_json"
    if suffix == ".json" and any(k in base for k in ("conversation", "chatgpt", "claude_export", "grok", "perplexity", "deepseek")) and not any(skip in low for skip in ("/.claude/", "/node_modules/", "/test", "/fixture", "settings.json", "package.json")):
        return "export_json"
    if "gemini" in low and suffix == ".json":
        return "takeout_gemini_json"
    if "gemini" in low and suffix == ".html" and ("myactivity" in base or "activity" in base or "gemini" in base):
        return "takeout_gemini_html"
    if "google ai studio" in low and suffix in {"", ".json", ".prompt"}:
        return "ai_studio_prompt"
    if ("takeout/calendar/" in low or "/calendar/" in low) and suffix == ".ics":
        return "takeout_calendar_ics"
    if ("takeout/keep/" in low or "/keep/" in low) and suffix == ".json":
        return "takeout_keep_json"
    if ("takeout/mail/" in low or "/mail/" in low or "gmail" in low) and suffix == ".mbox":
        return "takeout_mail_mbox"
    return None


def _looks_like_ai_export_zip(path: Path) -> bool:
    """Inspect full ZIP central directory (never reads media payloads — <10ms even on 2GB Takeout ZIPs)."""
    name_low = path.name.lower()
    if name_low.startswith(("seedreflections-readable-library", "seedreflections-seedbridge", "seedreflections-capture", "seedreflections-browser-clipper")):
        return False
    try:
        with zipfile.ZipFile(path) as zf:
            for name in zf.namelist():
                if _zip_member_kind(name) is not None:
                    return True
            return False
    except Exception:
        return False


def _looks_like_takeout_gemini_html(path: Path) -> bool:
    low = str(path).replace("\\", "/").lower()
    if "gemini" not in low:
        return False
    try:
        with path.open("rb") as fh:
            head = fh.read(8192).decode("utf-8", errors="ignore")
    except OSError:
        return False
    return "content-cell" in head and ("Gemini" in head or "Prompted" in head)


_AI_PDF_MAX_BYTES = 50 * 1024 * 1024
_AI_MD_MAX_BYTES = 25 * 1024 * 1024
_AI_PDF_DETECT_CACHE: dict[tuple[str, int, int], str | None] = {}
_AI_PDF_RAW_HINTS = (
    b"skia/pdf", b"chrome", b"chromium", b"mozilla", b"safari", b"firefox",
    b"quartz pdfcontext", b"webkit", b"chatgpt", b"claude", b"gemini",
    b"deepseek", b"perplexity", b"grok", b"seedreflections", b"take your curiosity",
)
_AI_PDF_PRINT_NOISE = (
    re.compile(r"(?im)^\s*Take your curiosity further\s*$"),
    re.compile(r"(?im)^\s*Scan to get the ChatGPT app\s*$"),
    re.compile(r"(?im)^\s*\d+\s*/\s*\d+\s*$"),
)


def _detect_ai_chat_pdf_platform(path: Path) -> str | None:
    """Return canonical AI platform if path is a browser-printed AI conversation PDF; otherwise None.
    Fast-filters by PDF trailer/header bytes and inspects only the first 2 pages so unrelated PDFs are skipped in <1ms.
    """
    try:
        st = path.stat()
        if st.st_size < 512 or st.st_size > _AI_PDF_MAX_BYTES:
            return None
        cache_key = (str(path), st.st_mtime_ns, st.st_size)
        if cache_key in _AI_PDF_DETECT_CACHE:
            return _AI_PDF_DETECT_CACHE[cache_key]
        # Fast <1ms byte pre-filter: browser-printed PDFs carry browser/AI markers in head or trailer metadata
        if st.st_size > 128 * 1024:
            with path.open("rb") as fh:
                head_b = fh.read(4096)
                fh.seek(max(0, st.st_size - 16384))
                tail_b = fh.read(16384)
            probe = (head_b + b"\n" + tail_b).lower()
            if not any(h in probe for h in _AI_PDF_RAW_HINTS):
                _AI_PDF_DETECT_CACHE[cache_key] = None
                return None
    except OSError:
        return None
    try:
        import logging
        logging.getLogger("pypdf").setLevel(logging.ERROR)
        from pypdf import PdfReader
    except Exception:
        return None
    try:
        reader = PdfReader(str(path), strict=False)
        if not reader.pages:
            _AI_PDF_DETECT_CACHE[cache_key] = None
            return None
        samples = []
        for idx in range(min(2, len(reader.pages))):
            try:
                samples.append((reader.pages[idx].extract_text() or "")[:2000])
            except Exception:
                continue
        head = "\n".join(samples)
    except Exception:
        _AI_PDF_DETECT_CACHE[cache_key] = None
        return None
    low = head.lower()
    detected: str | None = None
    if ("take your curiosity further" in low and "scan to get the chatgpt app" in low) or "chatgpt.com/c/" in low or "chat.openai.com/c/" in low:
        detected = "chatgpt"
    elif "claude.ai/chat/" in low:
        detected = "claude"
    elif "gemini.google.com/app/" in low:
        detected = "gemini"
    elif "chat.deepseek.com/" in low:
        detected = "deepseek"
    elif "perplexity.ai/search/" in low:
        detected = "perplexity"
    elif "grok.com/c/" in low or "grok.com/chat/" in low:
        detected = "grok"
    else:
        # SeedReflections Clean Print PDF ("Source: ChatGPT · 40 messages ...")
        sr_match = re.search(r"source:\s*(chatgpt|claude|gemini|deepseek|perplexity|grok)\b", low)
        if sr_match and ("captured:" in low or "messages" in low):
            detected = sr_match.group(1)
    _AI_PDF_DETECT_CACHE[cache_key] = detected
    return detected


def _detect_ai_chat_markdown_platform(path: Path) -> str | None:
    """Return canonical AI platform if a Downloads .md file is a saved AI conversation transcript; otherwise None."""
    try:
        st = path.stat()
        if st.st_size < 40 or st.st_size > _AI_MD_MAX_BYTES:
            return None
        with path.open("rb") as fh:
            head = fh.read(8192).decode("utf-8-sig", errors="ignore")
    except OSError:
        return None
    # 1) SeedReflections Capture .md header: "- **Source:** ChatGPT (https://chatgpt.com/c/...)"
    src_m = re.search(r"(?im)^-\s+\*\*Source:\*\*\s*(ChatGPT|Claude|Gemini|DeepSeek|Perplexity|Grok)\b", head)
    if src_m:
        return src_m.group(1).lower()
    # 2) Explicit multi-speaker Markdown chat transcript ("## You" + "## ChatGPT/Claude/Gemini/...")
    has_you = bool(re.search(r"(?im)^#{1,3}\s+You\s*$", head))
    ai_m = re.search(r"(?im)^#{1,3}\s+(ChatGPT|Claude|Gemini|DeepSeek|Perplexity|Grok|Assistant)\s*$", head)
    if has_you and ai_m:
        label = ai_m.group(1).lower()
        return "generic" if label == "assistant" else label
    return None


def _parse_ai_chat_markdown(path: Path, root: Path) -> dict[str, Any] | None:
    """Parse a captured AI conversation .md file (e.g. from SeedReflections Capture) into clean user/assistant turns."""
    platform = _detect_ai_chat_markdown_platform(path)
    if not platform:
        return None
    try:
        text = path.read_text(encoding="utf-8-sig", errors="replace").replace("\r\n", "\n")
    except OSError:
        return None
    relative = path.relative_to(root).as_posix()
    title = ""
    url = ""
    source_id = ""
    for line in text.splitlines()[:20]:
        s = line.strip()
        if not title and s.startswith("# "):
            title = s[2:].strip()
        if not url:
            um = re.search(r"\((https?://[^)\s]+)\)", s)
            if um:
                url = um.group(1)
                idm = re.search(r"/(?:c|chat|app|search|s)/([0-9a-zA-Z._-]{6,})", url)
                if idm:
                    source_id = idm.group(1)
    if not title:
        title = _humanize_doc_title(path, text)

    role_map = {
        "you": "user", "user": "user", "human": "user",
        "chatgpt": "assistant", "claude": "assistant", "gemini": "assistant",
        "deepseek": "assistant", "perplexity": "assistant", "grok": "assistant",
        "assistant": "assistant", "model": "assistant",
    }
    messages: list[dict[str, Any]] = []
    cur_role: str | None = None
    buf: list[str] = []
    in_fence = False
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("```"):
            in_fence = not in_fence
            if cur_role is not None:
                buf.append(line)
            continue
        if not in_fence:
            hm = re.match(r"^#{1,3}\s+([A-Za-z][A-Za-z0-9 _-]{0,24})\s*$", stripped)
            if hm and hm.group(1).strip().lower() in role_map:
                if cur_role is not None:
                    body = "\n".join(buf).strip()
                    body = re.sub(r"\n---\s*$", "", body).strip()
                    if body:
                        messages.append({"id": f"md-{len(messages) + 1}", "role": cur_role, "content": body})
                cur_role = role_map[hm.group(1).strip().lower()]
                buf = []
                continue
            if stripped == "---" and cur_role is None:
                continue
        if cur_role is not None:
            buf.append(line)
    if cur_role is not None:
        body = "\n".join(buf).strip()
        body = re.sub(r"\n---\s*$", "", body).strip()
        if body:
            messages.append({"id": f"md-{len(messages) + 1}", "role": cur_role, "content": body})
    if not messages:
        return None
    digest = hashlib.sha256(f"{platform}|{relative}|{len(messages)}|{messages[0]['content'][:80]}".encode("utf-8", errors="replace")).hexdigest()[:16]
    rec_id = f"md-{platform}-{source_id}" if source_id else f"md-{platform}-{digest}"
    mtime_iso = datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).isoformat()
    out: dict[str, Any] = {
        "id": rec_id,
        "title": title[:160],
        "source_platform": platform,
        "source_path": relative,
        "created_at": mtime_iso,
        "updated_at": mtime_iso,
        "messages": messages,
    }
    if url:
        out["url"] = url
    return out


def _parse_ai_chat_pdf(path: Path, root: Path) -> dict[str, Any] | None:
    """Parse a browser-printed AI conversation PDF (e.g. ChatGPT MIKH.pdf) into structured, searchable archive messages."""
    platform = _detect_ai_chat_pdf_platform(path)
    if not platform:
        return None
    try:
        from pypdf import PdfReader
    except Exception:
        return None
    try:
        reader = PdfReader(str(path))
    except Exception:
        return None
    raw_pages: list[tuple[int, str]] = []
    for idx, page in enumerate(reader.pages, 1):
        try:
            raw_pages.append((idx, page.extract_text() or ""))
        except Exception:
            raw_pages.append((idx, ""))
    banner_hits = sum(1 for _, t in raw_pages if "Take your curiosity further" in t or "Scan to get the ChatGPT app" in t)
    strip_chrome = banner_hits >= 2
    cleaned_pages: list[str] = []
    for idx, raw_t in raw_pages:
        t = str(raw_t or "").replace("\r\n", "\n")
        if strip_chrome:
            for pat in _AI_PDF_PRINT_NOISE:
                t = pat.sub("", t)
        t = re.sub(r"\n{3,}", "\n\n", t).strip()
        if t:
            cleaned_pages.append(f"[Page {idx}]\n{t}")
    if not cleaned_pages:
        return None

    full_text = "\n\n".join(cleaned_pages)
    meta = reader.metadata or {}
    meta_title = str(meta.get("/Title") or "").strip()
    if meta_title.lower() in {"", "(anonymous)", "untitled", "chatgpt", "claude", "gemini"}:
        title = path.stem.strip() or "AI Conversation PDF"
    else:
        title = meta_title

    # Extract conversation URL/ID if present in the printed text
    url = ""
    source_id = ""
    um = re.search(r"https?://(?:chatgpt\.com|chat\.openai\.com|claude\.ai|gemini\.google\.com|chat\.deepseek\.com|perplexity\.ai|grok\.com)/[^\s)]+", full_text[:4000], flags=re.I)
    if um:
        url = um.group(0).rstrip(".,;")
        idm = re.search(r"/(?:c|chat|app|search|s)/([0-9a-zA-Z._-]{6,})", url)
        if idm:
            source_id = idm.group(1)

    # Chunk cleanly into ~6,000-char readable segments with speaker-turn splitting where explicit markers exist
    role_map = {"you": "user", "user": "user", "chatgpt": "assistant", "claude": "assistant", "gemini": "assistant", "deepseek": "assistant", "grok": "assistant", "assistant": "assistant"}
    messages: list[dict[str, Any]] = []
    cur_role = "assistant"
    buf: list[str] = []
    cur_len = 0
    max_chunk = 6000
    for line in full_text.splitlines():
        s = line.strip()
        low_s = s.lower()
        # Handle both ChatGPT standalone speaker lines ("You" / "ChatGPT") and SeedReflections Clean Print ("YOU · #1" / "CHATGPT · #2")
        sp_match = re.match(r"^(you|chatgpt|claude|gemini|deepseek|perplexity|grok|assistant)(?:\s*·\s*#\d+)?$", low_s)
        if sp_match and sp_match.group(1) in role_map:
            if buf:
                body = "\n".join(buf).strip()
                if body:
                    messages.append({"id": f"pdf-{len(messages) + 1}", "role": cur_role, "content": body})
                buf = []
                cur_len = 0
            cur_role = role_map[sp_match.group(1)]
            continue
        buf.append(line)
        cur_len += len(line) + 1
        if cur_len >= max_chunk and (not s or s.startswith("[Page ")):
            body = "\n".join(buf).strip()
            if body:
                messages.append({"id": f"pdf-{len(messages) + 1}", "role": cur_role, "content": body})
            buf = []
            cur_len = 0
    if buf:
        body = "\n".join(buf).strip()
        if body:
            messages.append({"id": f"pdf-{len(messages) + 1}", "role": cur_role, "content": body})
    if not messages:
        return None

    relative = path.relative_to(root).as_posix()
    digest = hashlib.sha256(f"{platform}|pdf|{relative}|{len(reader.pages)}|{full_text[:200]}".encode("utf-8", errors="replace")).hexdigest()[:16]
    rec_id = f"pdf-{platform}-{source_id}" if source_id else f"pdf-{platform}-{digest}"
    mtime_iso = datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).isoformat()
    out: dict[str, Any] = {
        "id": rec_id,
        "title": title[:160],
        "source_platform": platform,
        "source_path": relative,
        "created_at": mtime_iso,
        "updated_at": mtime_iso,
        "messages": messages,
    }
    if url:
        out["url"] = url
    return out


def eligible_file(path: Path, provider: str) -> bool:
    if provider == "antigravity":
        return path.name == "transcript.jsonl"
    if provider == "antigravity_docs":
        if path.suffix.lower() != ".md":
            return False
        parts_low = {p.lower() for p in path.parts}
        if ".system_generated" in parts_low or "scratch" in parts_low or "browser_evidence" in parts_low:
            return False
        try:
            st = path.stat()
            return 40 <= st.st_size <= _MAX_WORK_DOC_BYTES
        except OSError:
            return False
    if provider == "codex":
        return path.suffix.lower() in CONVERSATION_SUFFIXES or path.name.lower().endswith(".jsonl.zst")
    if provider == "aider":
        return path.name == ".aider.chat.history.md" or path.suffix.lower() in CONVERSATION_SUFFIXES
    if provider == "google_ai_studio":
        suffix = path.suffix.lower()
        if suffix in _MEDIA_AND_BINARY_EXTS:
            return False
        if suffix in {"", ".json", ".prompt"}:
            return _looks_like_ai_export_json(path)
        return False
    if provider == "exports":
        suffix = path.suffix.lower()
        if suffix == ".zip":
            return _looks_like_ai_export_zip(path)
        if suffix == ".json":
            return _looks_like_ai_export_json(path)
        if suffix == ".html":
            return _looks_like_takeout_gemini_html(path)
        if suffix == ".ics":
            low = str(path).replace("\\", "/").lower()
            return "takeout" in low or "calendar" in low
        if suffix == ".mbox":
            low = str(path).replace("\\", "/").lower()
            return "takeout" in low or "mail" in low or "gmail" in low
        if suffix == ".pdf":
            return _detect_ai_chat_pdf_platform(path) is not None
        if suffix == ".md":
            return _detect_ai_chat_markdown_platform(path) is not None
        if suffix == "":
            low = str(path).replace("\\", "/").lower()
            if "google ai studio" in low:
                return _looks_like_ai_export_json(path)
        return False
    if provider == "folder" or provider.startswith("folder:"):
        suffix = path.suffix.lower()
        name_low = path.name.lower()
        if name_low in _SKIP_FOLDER_FILENAMES or name_low.startswith("~$"):
            return False
        if suffix in CONVERSATION_SUFFIXES:
            try:
                st = path.stat()
                return 2 <= st.st_size <= _MAX_WORK_PDF_BYTES
            except OSError:
                return False
        if suffix in WORK_DOC_SUFFIXES:
            try:
                st = path.stat()
                if suffix == ".pdf":
                    return 64 <= st.st_size <= _MAX_WORK_PDF_BYTES
                if suffix == ".docx":
                    return 64 <= st.st_size <= _MAX_WORK_DOCX_BYTES
                return 20 <= st.st_size <= _MAX_WORK_DOC_BYTES
            except OSError:
                return False
        return False
    return path.suffix.lower() in CONVERSATION_SUFFIXES


def candidate_conversation_files(root: Path, provider: str, max_files: int = 5000) -> list[Path]:
    """Safely enumerate eligible conversation files under root without following symlinks outside root."""
    files: list[Path] = []
    max_depth = 5 if provider == "exports" else 8
    root_resolved = root.resolve()
    for dirpath, dirnames, filenames in os.walk(root_resolved):
        cur = Path(dirpath)
        try:
            depth = len(cur.relative_to(root_resolved).parts)
        except ValueError:
            continue
        if provider == "antigravity":
            dirnames[:] = [d for d in dirnames if d not in _SKIP_DIR_NAMES]
        elif provider == "exports":
            if depth == 0:
                # Only recurse into recognized Takeout / AI export folders inside Downloads
                dirnames[:] = [
                    d for d in dirnames
                    if d not in _SKIP_DIR_NAMES
                    and not d.startswith(".")
                    and any(h in d.lower() for h in _EXPORT_SUBDIR_HINTS)
                ]
            else:
                dirnames[:] = [d for d in dirnames if d not in _SKIP_DIR_NAMES and not d.startswith(".")]
        else:
            dirnames[:] = [d for d in dirnames if d not in _SKIP_DIR_NAMES and not d.startswith(".")]
        if depth >= max_depth:
            dirnames[:] = []
        for fname in filenames:
            path = cur / fname
            if not eligible_file(path, provider):
                continue
            try:
                resolved = path.resolve()
                if root_resolved != resolved and root_resolved not in resolved.parents:
                    continue
            except OSError:
                continue
            files.append(path)
            if len(files) >= max_files:
                return files
    return files


def conversation_message_count(conversation: dict[str, Any]) -> int | None:
    messages = conversation.get("messages") or conversation.get("chat_messages") or conversation.get("turns")
    if isinstance(messages, list):
        return len(messages)
    mapping = conversation.get("mapping")
    if isinstance(mapping, dict):
        return sum(1 for node in mapping.values() if isinstance(node, dict) and isinstance(node.get("message"), dict)
                   and _text(node["message"].get("content")).strip())
    return None


def _text(value: Any) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return "\n".join(filter(None, (_text(part) for part in value)))
    if isinstance(value, dict):
        for key in ("text", "value", "content", "parts"):
            if key in value:
                found = _text(value[key])
                if found:
                    return found
    return ""


def _record_message(record: dict[str, Any]) -> tuple[dict[str, Any], str]:
    payload = record.get("payload") if isinstance(record.get("payload"), dict) else None
    message = record.get("message") if isinstance(record.get("message"), dict) else None
    if message is None and payload and payload.get("type") == "message":
        message = payload
    if message is None and record.get("type") == "response_item" and payload:
        message = payload
    message = message or record
    role = str(message.get("role") or record.get("role") or "unknown").lower()
    if role in {"human", "model"}:
        role = "user" if role == "human" else "assistant"
    return message, role


_USER_REQ_RE = re.compile(r"<USER_REQUEST>\s*(.*?)\s*</USER_REQUEST>", re.DOTALL)


def _clean_antigravity_user(text: str) -> str:
    raw = str(text or "").strip()
    if not raw:
        return ""
    match = _USER_REQ_RE.search(raw)
    if match:
        return match.group(1).strip()
    if "<CONTEXT_SUMMARY>" in raw or "<SYSTEM_MESSAGE>" in raw:
        return ""
    return raw


def _parse_antigravity_jsonl(path: Path, root: Path) -> dict[str, Any] | None:
    """Parse Antigravity compact transcript.jsonl files into clean user/assistant turns."""
    messages: list[dict[str, Any]] = []
    title = None
    with path.open("r", encoding="utf-8-sig", errors="replace") as stream:
        for line_number, raw_line in enumerate(stream, 1):
            if not raw_line.strip():
                continue
            try:
                record = json.loads(raw_line)
            except json.JSONDecodeError:
                continue
            if not isinstance(record, dict):
                continue
            rec_type = str(record.get("type") or "")
            if rec_type == "USER_INPUT":
                content = _clean_antigravity_user(_text(record.get("content")))
                if not content:
                    continue
                messages.append({
                    "id": f"step-{record.get('step_index', line_number)}",
                    "role": "user",
                    "content": content,
                    "created_at": record.get("created_at"),
                })
                if not title:
                    title = " ".join(content.split())[:100]
            elif rec_type == "PLANNER_RESPONSE":
                content = _text(record.get("content")).strip()
                if not content:
                    continue
                messages.append({
                    "id": f"step-{record.get('step_index', line_number)}",
                    "role": "assistant",
                    "content": content,
                    "created_at": record.get("created_at"),
                })
    if not messages:
        return None
    relative = path.relative_to(root).as_posix()
    conv_folder = relative.split("/", 1)[0] if "/" in relative else path.parent.name
    return {
        "id": f"antigravity:{conv_folder}",
        "title": title or f"Antigravity session {conv_folder[:8]}",
        "source_platform": "antigravity",
        "source_path": relative,
        "messages": messages,
        "updated_at": datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).isoformat(),
    }


def parse_jsonl_conversation(path: Path, root: Path, provider: str) -> dict[str, Any] | None:
    if provider == "antigravity":
        return _parse_antigravity_jsonl(path, root)
    if provider == "gemini_cli":
        return _parse_gemini_jsonl(path, root)
    messages: list[dict[str, Any]] = []
    session_id = None
    title = None
    cwd = None
    for line_number, raw_line in enumerate(_iter_jsonl_lines(path), 1):
        if not raw_line.strip():
            continue
        try:
            record = json.loads(raw_line)
        except json.JSONDecodeError as exc:
            raise ValueError(f"Invalid JSONL at line {line_number}") from exc
        if not isinstance(record, dict):
            continue
        payload = record.get("payload") if isinstance(record.get("payload"), dict) else None
        session_id = session_id or record.get("sessionId") or record.get("session_id")
        cwd = cwd or record.get("cwd")
        if payload and record.get("type") == "session_meta":
            session_id = session_id or payload.get("id")
            cwd = cwd or payload.get("cwd")
        message, role = _record_message(record)
        if role not in {"user", "assistant", "system", "tool"}:
            continue
        content = _text(message.get("content") or message.get("text") or record.get("content"))
        if not content.strip():
            continue
        messages.append({
            "id": str(record.get("uuid") or record.get("id") or message.get("id") or f"line-{line_number}"),
            "parent_source_id": record.get("parentUuid") or record.get("parent_id") or message.get("parentId"),
            "role": role,
            "content": content,
            "created_at": record.get("timestamp") or record.get("created_at") or message.get("created_at"),
        })
        if not title and role == "user":
            title = " ".join(content.split())[:100]
    if not messages:
        return None
    relative = path.relative_to(root).as_posix()
    return {
        "id": str(session_id or f"{provider}:{relative}"),
        "title": title or path.stem,
        "source_platform": provider,
        "source_path": relative,
        "project_path": cwd,
        "messages": messages,
        "updated_at": datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).isoformat(),
    }


def _parse_gemini_jsonl(path: Path, root: Path) -> dict[str, Any] | None:
    """Replay Gemini CLI's append, patch, checkpoint, and rewind records."""
    metadata: dict[str, Any] = {}
    messages: dict[str, dict[str, Any]] = {}

    def add_message(value: Any) -> None:
        if isinstance(value, dict) and value.get("type") in {"user", "gemini"} and value.get("id") is not None:
            messages[str(value["id"])] = dict(value)

    def apply_patch(value: Any) -> None:
        if not isinstance(value, dict) or value.get("id") is None:
            return
        message = messages.get(str(value["id"]))
        if message is not None and "content" in value:
            message["content"] = value["content"]

    with path.open("r", encoding="utf-8-sig") as stream:
        for line_number, raw_line in enumerate(stream, 1):
            if not raw_line.strip():
                continue
            try:
                record = json.loads(raw_line)
            except json.JSONDecodeError as exc:
                raise ValueError(f"Invalid Gemini CLI JSONL at line {line_number}") from exc
            if not isinstance(record, dict):
                continue
            if "$set" in record:
                update = record["$set"]
                if not isinstance(update, dict):
                    raise ValueError(f"Invalid Gemini CLI metadata at line {line_number}")
                if isinstance(update.get("messages"), list):
                    messages.clear()
                    for item in update["messages"]:
                        add_message(item)
                metadata.update({key: value for key, value in update.items() if key != "messages"})
            elif "$rewindTo" in record:
                rewind_id = str(record["$rewindTo"])
                ordered = list(messages)
                if rewind_id in messages:
                    for message_id in ordered[ordered.index(rewind_id):]:
                        del messages[message_id]
                else:
                    messages.clear()
            elif "$patch" in record:
                change = record["$patch"]
                if not isinstance(change, dict):
                    raise ValueError(f"Invalid Gemini CLI patch at line {line_number}")
                apply_patch(change)
                for update in change.get("updates") or []:
                    apply_patch(update)
                for message_id in change.get("removeIds") or []:
                    messages.pop(str(message_id), None)
                order = [str(item) for item in change.get("orderIds") or []]
                if order:
                    ordered = {key: value for key, value in messages.items() if key not in order}
                    ordered.update({key: messages[key] for key in order if key in messages})
                    messages = ordered
            elif record.get("type") in {"user", "gemini"}:
                add_message(record)
            elif isinstance(record.get("sessionId"), str):
                metadata.update({key: value for key, value in record.items() if key != "messages"})
                for item in record.get("messages") or []:
                    add_message(item)

    normalized = []
    for item in messages.values():
        content = _text(item.get("content"))
        if not content.strip():
            continue
        normalized.append({
            "id": str(item["id"]),
            "role": "user" if item["type"] == "user" else "assistant",
            "content": content,
            "created_at": item.get("timestamp"),
        })
    if not normalized:
        return None
    relative = path.relative_to(root).as_posix()
    first_user = next((message["content"] for message in normalized if message["role"] == "user"), None)
    return {
        "id": str(metadata.get("sessionId") or f"gemini_cli:{relative}"),
        "title": " ".join(first_user.split())[:100] if first_user else path.stem,
        "source_platform": "gemini_cli",
        "source_path": relative,
        "messages": normalized,
        "updated_at": metadata.get("lastUpdated") or datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).isoformat(),
    }


_AIDER_START = re.compile(r"^# aider chat started at (.+)$")


def parse_aider_history(path: Path, root: Path) -> list[dict[str, Any]]:
    """Parse Aider's documented Markdown history, retaining its session breaks."""
    relative = path.relative_to(root).as_posix()
    conversations: list[dict[str, Any]] = []
    messages: list[dict[str, Any]] = []
    current_role: str | None = None
    current_lines: list[str] = []
    start = None
    title = None

    def flush_message() -> None:
        nonlocal current_lines, title
        content = "\n".join(current_lines).strip()
        if current_role and content:
            messages.append({"id": f"m{len(messages) + 1}", "role": current_role, "content": content})
            if current_role == "user" and title is None:
                title = " ".join(content.split())[:100]
        current_lines = []

    def flush_session() -> None:
        nonlocal messages, start, title
        flush_message()
        if messages:
            index = len(conversations) + 1
            conversations.append({
                "id": f"aider:{relative}:{index}",
                "title": title or f"Aider session {index}",
                "source_platform": "aider",
                "source_path": relative,
                "created_at": start,
                "messages": messages,
            })
        messages = []
        title = None

    for line in path.read_text(encoding="utf-8-sig").splitlines():
        marker = _AIDER_START.match(line)
        if marker:
            flush_session()
            start = marker.group(1)
            current_role = None
            continue
        if line.startswith("#### "):
            if current_role != "user":
                flush_message()
                current_lines = []
            current_role = "user"
            current_lines.append(line[5:])
        elif line.startswith("> "):
            if current_role != "tool":
                flush_message()
            current_role = "tool"
            current_lines.append(line[2:])
        elif line.startswith("# "):
            continue
        elif current_role == "user":
            if line.strip():
                flush_message()
                current_role = "assistant"
                current_lines = [line]
        elif current_role == "tool" and line.strip():
            flush_message()
            current_role = "assistant"
            current_lines = [line]
        elif current_role in {"assistant", "tool"}:
            current_lines.append(line)
    flush_session()
    return conversations


def _open_webui_conversation(item: dict[str, Any], index: int) -> dict[str, Any] | None:
    chat = item.get("chat") if isinstance(item.get("chat"), dict) else item
    history = chat.get("history") if isinstance(chat.get("history"), dict) else {}
    nodes = history.get("messages")
    if not isinstance(nodes, dict):
        return None
    messages = []
    for key, node in nodes.items():
        if not isinstance(node, dict):
            continue
        role = str(node.get("role") or "unknown")
        content = _text(node.get("content"))
        if content.strip():
            messages.append({
                "id": str(node.get("id") or key), "parent_source_id": node.get("parentId"),
                "role": role, "content": content,
                "created_at": node.get("timestamp"),
            })
    if not messages:
        return None
    def order(message: dict[str, Any]) -> tuple[float, str]:
        value = message.get("created_at")
        try:
            when = float(value)
        except (TypeError, ValueError):
            try:
                when = datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
            except (TypeError, ValueError):
                when = 0.0
        return when, message["id"]

    messages.sort(key=order)
    return {
        "id": str(item.get("id") or chat.get("id") or f"open-webui-{index}"),
        "title": chat.get("title") or item.get("title") or f"Conversation {index}",
        "source_platform": "open_webui", "messages": messages,
        "models": chat.get("models") or [],
    }


def _parse_ai_studio_prompt(item: dict[str, Any], relative: str, title_hint: str = "") -> dict[str, Any] | None:
    """Normalize a Google AI Studio prompt JSON (from Drive, Takeout, or local folder)."""
    prompt = item.get("chunkedPrompt")
    chunks = prompt.get("chunks") if isinstance(prompt, dict) else None
    if not isinstance(chunks, list):
        return None
    messages: list[dict[str, Any]] = []
    fallback_thoughts: list[dict[str, Any]] = []
    for idx, chunk in enumerate(chunks):
        if not isinstance(chunk, dict):
            continue
        text = str(chunk.get("text") or chunk.get("content") or "").strip()
        if not text:
            continue
        role_raw = str(chunk.get("role") or "user").lower()
        role = "assistant" if role_raw == "model" else ("user" if role_raw == "human" else role_raw)
        entry = {"id": f"ais-{idx}", "role": role, "content": text}
        if chunk.get("isThought"):
            fallback_thoughts.append(entry)
        else:
            messages.append(entry)
    if not messages:
        messages = fallback_thoughts
    if not messages:
        return None
    base_name = Path(title_hint or relative.split("!")[-1]).stem.strip()
    first_user = next((m["content"] for m in messages if m["role"] == "user"), "")
    title = base_name if base_name and base_name.lower() not in {"prompt", "untitled", "export"} else (" ".join(first_user.split())[:100] or "Google AI Studio Prompt")
    digest = hashlib.sha256((relative + "\0" + title + "\0" + messages[0]["content"][:200]).encode("utf-8")).hexdigest()[:14]
    return {
        "id": f"aistudio:{digest}",
        "title": title,
        "source_platform": "google_ai_studio",
        "source_path": relative,
        "messages": messages,
    }


def _parse_takeout_gemini_entry(item: dict[str, Any], relative: str, index: int) -> dict[str, Any] | None:
    """Normalize a single Google Takeout Gemini Apps MyActivity.json record."""
    header = str(item.get("header") or "")
    if "safeHtmlItem" not in item and not header.lower().startswith("gemini"):
        return None
    raw_title = str(item.get("title") or "").strip()
    prompt_text = re.sub(r"^(Prompted|Asked|Said|Used Gemini Apps:?)\s*", "", raw_title, flags=re.I).strip()
    html_parts: list[str] = []
    for sub in item.get("safeHtmlItem") or []:
        if isinstance(sub, dict) and sub.get("html"):
            html_parts.append(_html_to_text(str(sub["html"])))
        elif isinstance(sub, str) and sub.strip():
            html_parts.append(_html_to_text(sub))
    answer_text = "\n\n".join(p for p in html_parts if p).strip()
    if not prompt_text and not answer_text:
        return None
    ts = item.get("time")
    messages: list[dict[str, Any]] = []
    if prompt_text:
        messages.append({"id": f"gem-{index}-u", "role": "user", "content": prompt_text, "created_at": ts})
    if answer_text:
        messages.append({"id": f"gem-{index}-a", "role": "assistant", "content": answer_text, "created_at": ts})
    digest = hashlib.sha256(f"{ts}|{prompt_text[:200]}|{answer_text[:200]}".encode("utf-8")).hexdigest()[:14]
    return {
        "id": f"gemini-takeout:{digest}",
        "title": " ".join((prompt_text or answer_text).split())[:100],
        "source_platform": "gemini",
        "source_path": relative,
        "created_at": ts,
        "updated_at": ts,
        "messages": messages,
    }


_TAKEOUT_CELL_RE = re.compile(
    r'<div[^>]+class="[^"]*content-cell[^"]*mdl-cell--6-col[^"]*"[^>]*>(.*?)</div>',
    re.DOTALL | re.IGNORECASE,
)


def _iter_takeout_gemini_html(raw_bytes: bytes, relative: str):
    """Parse Google Takeout Gemini Apps MyActivity.html into clean user/assistant turns."""
    doc = raw_bytes.decode("utf-8-sig", errors="replace")
    cells = _TAKEOUT_CELL_RE.findall(doc)
    for idx, cell_html in enumerate(cells, 1):
        text = _html_to_text(cell_html)
        if not text:
            continue
        lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
        if not lines:
            continue
        first = lines[0]
        if not re.match(r"^(Prompted|Asked|Said)\b", first, flags=re.I) and "gemini" not in relative.lower():
            continue
        prompt_text = re.sub(r"^(Prompted|Asked|Said)\s+", "", first, flags=re.I).strip()
        created_at = None
        body_start = 1
        if len(lines) > 1 and re.search(r"\b(?:20\d{2}|19\d{2})\b", lines[1]) and len(lines[1]) <= 64:
            created_at = lines[1]
            body_start = 2
        answer_text = "\n".join(lines[body_start:]).strip()
        if not prompt_text and not answer_text:
            continue
        messages: list[dict[str, Any]] = []
        if prompt_text:
            messages.append({"id": f"gemhtml-{idx}-u", "role": "user", "content": prompt_text, "created_at": created_at})
        if answer_text:
            messages.append({"id": f"gemhtml-{idx}-a", "role": "assistant", "content": answer_text, "created_at": created_at})
        digest = hashlib.sha256(f"{created_at}|{prompt_text[:200]}|{answer_text[:200]}".encode("utf-8")).hexdigest()[:14]
        yield {
            "id": f"gemini-html:{digest}",
            "title": " ".join((prompt_text or answer_text).split())[:100],
            "source_platform": "gemini",
            "source_path": relative,
            "created_at": created_at,
            "updated_at": created_at,
            "messages": messages,
        }


def _parse_takeout_keep_json(item: dict[str, Any], relative: str, title_hint: str = "") -> dict[str, Any] | None:
    """Normalize a Google Keep JSON note from Google Takeout."""
    if item.get("isTrashed"):
        return None
    if "textContent" not in item and "listContent" not in item:
        return None
    title = str(item.get("title") or "").strip()
    body_parts: list[str] = []
    if item.get("textContent"):
        body_parts.append(str(item["textContent"]).strip())
    if isinstance(item.get("listContent"), list):
        for entry in item["listContent"]:
            if isinstance(entry, dict) and entry.get("text"):
                mark = "[x]" if entry.get("isChecked") else "[ ]"
                body_parts.append(f"- {mark} {entry['text']}")
    labels = [str(lb.get("name")) for lb in (item.get("labels") or []) if isinstance(lb, dict) and lb.get("name")]
    if labels:
        body_parts.append(f"Labels: {', '.join(labels)}")
    body = "\n".join(p for p in body_parts if p).strip()
    if not title and not body:
        return None
    ts_iso = None
    usec = item.get("userEditedTimestampUsec") or item.get("createdTimestampUsec")
    if isinstance(usec, (int, float)) and usec > 0:
        try:
            ts_iso = datetime.fromtimestamp(float(usec) / 1_000_000.0, timezone.utc).isoformat()
        except (ValueError, OSError, OverflowError):
            ts_iso = None
    final_title = title or Path(title_hint or relative.split("!")[-1]).stem or " ".join(body.split())[:80]
    digest = hashlib.sha256(f"keep|{final_title}|{body[:200]}".encode("utf-8")).hexdigest()[:14]
    return {
        "id": f"google-keep:{digest}",
        "title": final_title[:120],
        "source_platform": "google_keep",
        "source_path": relative,
        "created_at": ts_iso,
        "updated_at": ts_iso,
        "messages": [{"id": f"keep-{digest}", "role": "user", "content": f"# {final_title}\n\n{body}".strip(), "created_at": ts_iso}],
    }


def _iter_ics_calendar(raw_bytes: bytes, relative: str, title_hint: str = ""):
    """Parse RFC 5545 Google Calendar .ics exports into clean, searchable schedule records."""
    text = raw_bytes.decode("utf-8-sig", errors="replace")
    # RFC 5545 line unfolding (CRLF/LF followed by space or tab)
    unfolded = re.sub(r"\r?\n[ \t]", "", text)
    cal_name = Path(title_hint or relative.split("!")[-1]).stem.strip() or "Google Calendar"
    events: list[dict[str, str]] = []
    in_event = False
    cur: dict[str, str] = {}
    for raw_line in unfolded.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("X-WR-CALNAME:") and not in_event:
            val = line.split(":", 1)[1].strip()
            if val:
                cal_name = val
        elif line == "BEGIN:VEVENT":
            in_event = True
            cur = {}
        elif line == "END:VEVENT" and in_event:
            in_event = False
            if cur.get("SUMMARY") or cur.get("DTSTART"):
                events.append(cur)
            cur = {}
        elif in_event and ":" in line:
            k_part, v_part = line.split(":", 1)
            key = k_part.split(";", 1)[0].upper()
            if key in {"SUMMARY", "DTSTART", "DTEND", "LOCATION", "DESCRIPTION", "STATUS"}:
                cleaned = v_part.replace("\\n", " ").replace("\\,", ",").replace("\\;", ";").strip()
                if cleaned:
                    cur[key] = cleaned
    if not events:
        return
    events.sort(key=lambda e: e.get("DTSTART", ""))
    chunk_size = 200
    for chunk_idx in range(0, len(events), chunk_size):
        slice_ev = events[chunk_idx:chunk_idx + chunk_size]
        lines_out = [f"Calendar: {cal_name} ({len(slice_ev)} events)"]
        for ev in slice_ev:
            dt = ev.get("DTSTART", "")
            if len(dt) >= 8 and dt[:8].isdigit():
                dt_fmt = f"{dt[0:4]}-{dt[4:6]}-{dt[6:8]}" + (f" {dt[9:11]}:{dt[11:13]}" if len(dt) >= 13 and dt[8:9] == "T" else "")
            else:
                dt_fmt = dt
            summary = ev.get("SUMMARY", "(No title)")
            loc = f" · Location: {ev['LOCATION']}" if ev.get("LOCATION") else ""
            desc = f" — {ev['DESCRIPTION'][:180]}" if ev.get("DESCRIPTION") else ""
            lines_out.append(f"- [{dt_fmt}] {summary}{loc}{desc}")
        part_label = f" (Part {chunk_idx // chunk_size + 1})" if len(events) > chunk_size else ""
        title = f"Google Calendar · {cal_name}{part_label}"
        digest = hashlib.sha256(f"gcal|{cal_name}|{chunk_idx}|{len(slice_ev)}".encode("utf-8")).hexdigest()[:14]
        yield {
            "id": f"gcal:{digest}",
            "title": title[:120],
            "source_platform": "google_calendar",
            "source_path": relative,
            "messages": [{"id": f"gcal-{digest}", "role": "user", "content": "\n".join(lines_out)}],
        }


def _parse_grok_conversation(item: dict[str, Any], relative: str, index: int) -> dict[str, Any] | None:
    """Normalize xAI Grok prod-grok-backend.json conversation objects."""
    conv_meta = item.get("conversation") if isinstance(item.get("conversation"), dict) else {}
    responses = item.get("responses")
    if not isinstance(responses, list):
        return None
    messages: list[dict[str, Any]] = []
    for idx, entry in enumerate(responses, 1):
        resp = entry.get("response") if isinstance(entry, dict) and isinstance(entry.get("response"), dict) else entry
        if not isinstance(resp, dict):
            continue
        content = _text(resp.get("message") or resp.get("content") or resp.get("text")).strip()
        if not content:
            continue
        sender = str(resp.get("sender") or resp.get("role") or "user").lower()
        role = "user" if sender in {"human", "user"} else "assistant"
        messages.append({
            "id": str(resp.get("_id") or resp.get("id") or f"grok-{idx}"),
            "role": role,
            "content": content,
            "created_at": resp.get("create_time") or resp.get("created_at"),
        })
    if not messages:
        return None
    title = str(conv_meta.get("title") or "").strip() or " ".join(messages[0]["content"].split())[:100] or f"Grok conversation {index}"
    return {
        "id": str(conv_meta.get("id") or f"grok:{relative}:{index}"),
        "title": title,
        "source_platform": "grok",
        "source_path": relative,
        "created_at": conv_meta.get("create_time"),
        "updated_at": conv_meta.get("modify_time") or conv_meta.get("create_time"),
        "messages": messages,
    }


def _normalize_json_item(item: Any, provider: str, index: int, relative: str) -> dict[str, Any] | None:
    if not isinstance(item, dict):
        return None
    if "chunkedPrompt" in item:
        return _parse_ai_studio_prompt(item, relative)
    if "safeHtmlItem" in item or str(item.get("header") or "").lower().startswith("gemini"):
        return _parse_takeout_gemini_entry(item, relative, index)
    if isinstance(item.get("responses"), list) and (isinstance(item.get("conversation"), dict) or "grok" in relative.lower()):
        return _parse_grok_conversation(item, relative, index)
    if ("textContent" in item or "listContent" in item) and ("keep" in relative.lower() or "isPinned" in item or "userEditedTimestampUsec" in item):
        return _parse_takeout_keep_json(item, relative)
    if provider == "open_webui" or isinstance(item.get("chat"), dict) and isinstance(item["chat"].get("history"), dict):
        item = _open_webui_conversation(item, index)
    elif not (isinstance(item.get("messages"), list) or isinstance(item.get("chat_messages"), list) or isinstance(item.get("mapping"), dict) or isinstance(item.get("turns"), list)):
        return None
    if item is None:
        return None
    if provider == "gemini_cli" and isinstance(item.get("messages"), list):
        item = {**item, "id": item.get("sessionId") or item.get("id"),
                "messages": [{**message, "role": "assistant" if message.get("type") == "gemini" else message.get("type"),
                              "content": _text(message.get("content"))} for message in item["messages"] if isinstance(message, dict) and message.get("type") in {"user", "gemini"}]}
    if provider in {"folder", "exports"}:
        if isinstance(item.get("mapping"), dict):
            platform = "chatgpt"
        elif isinstance(item.get("chat_messages"), list):
            platform = "claude"
        else:
            platform = "generic"
    else:
        platform = provider
    original_id = item.get("id") or item.get("uuid") or item.get("conversation_id")
    if original_id is None:
        digest = hashlib.sha256(json.dumps(item, sort_keys=True, default=str).encode("utf-8")).hexdigest()[:12]
        original_id = f"conversation-{digest}"
    return {**item, "id": original_id, "source_platform": item.get("source_platform") or platform,
            "source_path": relative}


def _iter_json_bytes(raw_bytes: bytes, provider: str, relative: str):
    data = json.loads(raw_bytes.decode("utf-8-sig", errors="replace"))
    if isinstance(data, list):
        for index, item in enumerate(data, 1):
            normalized = _normalize_json_item(item, provider, index, relative)
            if normalized:
                yield normalized
        return
    if isinstance(data, dict):
        for key in ("conversations", "data"):
            if isinstance(data.get(key), list):
                for index, item in enumerate(data[key], 1):
                    normalized = _normalize_json_item(item, provider, index, relative)
                    if normalized:
                        yield normalized
                return
        raw = data.get("conversation") if isinstance(data.get("conversation"), dict) and not isinstance(data.get("responses"), list) else data
        normalized = _normalize_json_item(raw, provider, 1, relative)
        if normalized:
            yield normalized


LAST_ZIP_WARNINGS: list[dict[str, str]] = []


class IncompleteSourceError(Exception):
    """A source file was only partly read. `members` lists each failed/skipped member and why.

    Raised AFTER every readable member has been yielded, so callers deliver what is intact but
    must not mark the file as fully synced.
    """

    def __init__(self, source: str, members: list[dict[str, str]]):
        self.source = source
        self.members = list(members)
        detail = "; ".join(f"{m['member']}: {m['reason']}" for m in self.members[:5])
        extra = f" (+{len(self.members) - 5} more)" if len(self.members) > 5 else ""
        super().__init__(f"{source} was not fully read - {len(self.members)} member(s) failed or were skipped: {detail}{extra}")


def _record_zip_warning(member: str, reason: str) -> None:
    LAST_ZIP_WARNINGS.append({"member": str(member), "reason": str(reason)})
    if len(LAST_ZIP_WARNINGS) > 200:
        del LAST_ZIP_WARNINGS[:-200]
    warnings.warn(f"SeedBridge ZIP member skipped ({member}): {reason}", RuntimeWarning, stacklevel=2)


def _iter_json_stream(text_stream: Any, provider: str, relative: str, chunk_size: int = 1024 * 1024):
    """Incrementally decode a multi-100MB top-level or conversations/data-wrapped JSON array in O(1) RAM."""
    decoder = json.JSONDecoder()
    buffer = ""
    started = False
    ended = False
    wrapped = False
    index = 0
    while not ended:
        chunk = text_stream.read(chunk_size)
        if chunk:
            buffer += chunk
        position = 0
        while True:
            while position < len(buffer) and buffer[position].isspace():
                position += 1
            if not started:
                if position >= len(buffer):
                    break
                if buffer[position] == "[":
                    started = True
                    position += 1
                elif buffer[position] == "{":
                    match = re.search(r'"(?:conversations|data)"\s*:\s*\[', buffer[position:])
                    if not match:
                        if chunk and len(buffer) - position < 2 * 1024 * 1024:
                            break
                        raise ValueError("Large JSON member is not a conversations/data array")
                    position += match.end()
                    started = True
                    wrapped = True
                else:
                    raise ValueError("Large JSON member must start with '[' or '{'")
            while position < len(buffer) and (buffer[position].isspace() or buffer[position] == ","):
                position += 1
            if position < len(buffer) and buffer[position] == "]":
                ended = True
                position += 1
                break
            if position >= len(buffer):
                break
            try:
                value, end = decoder.raw_decode(buffer, position)
            except json.JSONDecodeError:
                break
            index += 1
            normalized = _normalize_json_item(value, provider, index, relative)
            if normalized:
                yield normalized
            position = end
        buffer = buffer[position:]
        if not chunk:
            if not ended:
                raise ValueError("JSON member ended before its conversation array was complete (truncated or damaged)")
            break
    tail = buffer + text_stream.read()
    if wrapped:
        try:
            json.loads('{"_":[]' + tail)
        except json.JSONDecodeError as exc:
            raise ValueError(f"Wrapped JSON member ended before closing its root object (truncated or damaged): {exc}") from None
    elif tail.strip():
        raise ValueError("Unexpected data follows the JSON conversation array")


def _humanize_doc_title(path: Path, text: str) -> str:
    """Derive a clean readable title from the first Markdown heading or filename stem."""
    for line in text.splitlines()[:25]:
        s = line.strip()
        if s.startswith("# "):
            heading = re.sub(r"[*_`]+", "", s[2:]).strip()
            if heading and heading.lower() not in {"task", "tasks", "notes", "readme", "untitled", "overview"} and len(heading) >= 4:
                return heading[:120]
    stem = path.stem.strip()
    if re.match(r"^media_\d+_[a-f0-9]+$", stem, flags=re.I):
        # Media-named .md file: pull first non-empty meaningful line
        for line in text.splitlines()[:20]:
            s = re.sub(r"^[#>*\-\s]+", "", line).strip()
            if len(s) >= 8:
                return s[:110]
    words = re.split(r"[_\-\s]+", stem)
    pretty = []
    for w in words:
        if not w:
            continue
        if w.isupper() and len(w) >= 2:
            pretty.append(w)
        elif w.lower() in {"scia", "mikh", "lihtc", "api", "ai", "ui", "ux", "sql", "mcp", "zdr", "crm", "seo", "pdf", "v1", "v2", "v3"}:
            pretty.append(w.upper() if not w.lower().startswith("v") else w.lower())
        else:
            pretty.append(w.capitalize())
    return (" ".join(pretty) or stem or "Document")[:120]


def _content_fingerprint(text: str) -> str:
    """Deterministic SHA-256 content hash used for cross-folder duplicate detection."""
    norm = re.sub(r"\s+", " ", str(text or "").strip())
    return hashlib.sha256(norm.encode("utf-8", errors="replace")).hexdigest()


def _derive_folder_project(relative: str, project_override: str | None = None, root_name: str = "") -> str:
    """Map a file's folder location inside a user-authorized Knowledge Folder to a clean project label."""
    parts = [p.strip() for p in relative.replace("\\", "/").split("/") if p.strip()]
    if len(parts) >= 2:
        sub = parts[0]
        if sub.lower() not in {"pdf", "pdfs", "word", "docs", "documents", "files", "markdown", "md", "snapshots", "legacy"}:
            return sub[:80]
    if project_override and str(project_override).strip():
        return str(project_override).strip()[:80]
    if len(parts) >= 2:
        return parts[0][:80]
    return (root_name or "Knowledge Folder").strip()[:80]


def _chunk_text_segments(text: str, prefix: str, rec_id: str, created_at: str | None = None, max_chunk: int = 6000) -> list[dict[str, Any]]:
    """Split a long PDF/DOCX/MD work document into zero-truncation searchable segments."""
    lines = str(text or "").replace("\r\n", "\n").splitlines()
    messages: list[dict[str, Any]] = []
    buf: list[str] = []
    cur_len = 0
    for line in lines:
        s = line.strip()
        buf.append(line)
        cur_len += len(line) + 1
        if cur_len >= max_chunk and (not s or s.startswith("[Page ") or s.startswith("[")):
            body = "\n".join(buf).strip()
            if body:
                head = f"{prefix}\n\n" if not messages and prefix else ""
                messages.append({
                    "id": f"{rec_id}:p{len(messages) + 1}",
                    "role": "user",
                    "content": head + body,
                    "created_at": created_at,
                })
            buf = []
            cur_len = 0
    if buf:
        body = "\n".join(buf).strip()
        if body:
            head = f"{prefix}\n\n" if not messages and prefix else ""
            messages.append({
                "id": f"{rec_id}:p{len(messages) + 1}",
                "role": "user",
                "content": head + body,
                "created_at": created_at,
            })
    return messages


def _parse_folder_docx(path: Path, root: Path, project_name: str | None = None) -> dict[str, Any] | None:
    """Extract text from a Word (.docx) document inside a user-authorized Knowledge Folder (stdlib only)."""
    from xml.etree import ElementTree

    paragraphs: list[str] = []
    try:
        with zipfile.ZipFile(path) as pkg:
            names = [n for n in pkg.namelist() if n.startswith("word/") and n.endswith(".xml")]
            ordered = [n for n in ("word/document.xml", "word/footnotes.xml", "word/endnotes.xml", "word/comments.xml") if n in names]
            ordered += sorted(n for n in names if n.startswith("word/header") or n.startswith("word/footer"))
            for name in ordered:
                try:
                    xml_root = ElementTree.fromstring(pkg.read(name))
                    text = " ".join(node.text or "" for node in xml_root.iter() if node.tag.endswith("}t")).strip()
                    if text:
                        paragraphs.append(text if name == "word/document.xml" else f"[{Path(name).stem}]\n{text}")
                except Exception:
                    continue
    except Exception:
        return None
    full_text = "\n\n".join(paragraphs).strip()
    if len(full_text) < 20:
        return None
    relative = path.relative_to(root).as_posix()
    folder_project = _derive_folder_project(relative, project_name, root.name)
    fp = _content_fingerprint(full_text)
    rec_id = f"workdoc:{fp[:20]}"
    title = _humanize_doc_title(path, full_text)
    mtime_iso = datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).isoformat()
    prefix = f"Project folder: {folder_project} · Source file: {relative}"
    messages = _chunk_text_segments(full_text, prefix, rec_id, created_at=mtime_iso)
    if not messages:
        return None
    return {
        "id": rec_id,
        "title": title,
        "source_platform": "work_folder",
        "source_path": relative,
        "folder_project": folder_project,
        "content_sha256": fp,
        "created_at": mtime_iso,
        "updated_at": mtime_iso,
        "messages": messages,
    }


def _parse_folder_pdf(path: Path, root: Path, project_name: str | None = None) -> dict[str, Any] | None:
    """Extract text from ANY readable PDF inside a user-authorized Knowledge Folder (deduped by content SHA-256)."""
    # If this PDF is a browser-printed AI conversation PDF, preserve its exact AI platform & speaker turns!
    ai_platform = _detect_ai_chat_pdf_platform(path)
    if ai_platform:
        parsed = _parse_ai_chat_pdf(path, root)
        if parsed:
            relative = path.relative_to(root).as_posix()
            parsed["folder_project"] = _derive_folder_project(relative, project_name, root.name)
            joined = "\n".join(str(m.get("content") or "") for m in parsed.get("messages") or [])
            parsed["content_sha256"] = _content_fingerprint(joined)
            return parsed
    try:
        import logging
        logging.getLogger("pypdf").setLevel(logging.ERROR)
        from pypdf import PdfReader
    except Exception:
        return None
    try:
        reader = PdfReader(str(path), strict=False)
    except Exception:
        return None
    raw_pages: list[tuple[int, str]] = []
    for idx, page in enumerate(reader.pages, 1):
        try:
            raw_pages.append((idx, page.extract_text() or ""))
        except Exception:
            raw_pages.append((idx, ""))
    banner_hits = sum(1 for _, t in raw_pages if "Take your curiosity further" in t or "Scan to get the ChatGPT app" in t)
    strip_chrome = banner_hits >= 2
    cleaned_pages: list[str] = []
    for idx, raw_t in raw_pages:
        t = str(raw_t or "").replace("\r\n", "\n")
        if strip_chrome:
            for pat in _AI_PDF_PRINT_NOISE:
                t = pat.sub("", t)
        t = re.sub(r"\n{3,}", "\n\n", t).strip()
        if t:
            cleaned_pages.append(f"[Page {idx}]\n{t}")
    full_text = "\n\n".join(cleaned_pages).strip()
    if len(full_text) < 20:
        return None
    relative = path.relative_to(root).as_posix()
    folder_project = _derive_folder_project(relative, project_name, root.name)
    fp = _content_fingerprint(full_text)
    rec_id = f"workdoc:{fp[:20]}"
    meta = reader.metadata or {}
    meta_title = str(meta.get("/Title") or "").strip()
    if meta_title.lower() in {"", "(anonymous)", "untitled", "microsoft word"}:
        title = _humanize_doc_title(path, full_text)
    else:
        title = meta_title[:120]
    mtime_iso = datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).isoformat()
    prefix = f"Project folder: {folder_project} · Source file: {relative} ({len(cleaned_pages)} pages)"
    messages = _chunk_text_segments(full_text, prefix, rec_id, created_at=mtime_iso)
    if not messages:
        return None
    return {
        "id": rec_id,
        "title": title,
        "source_platform": "work_folder",
        "source_path": relative,
        "folder_project": folder_project,
        "content_sha256": fp,
        "created_at": mtime_iso,
        "updated_at": mtime_iso,
        "messages": messages,
    }


def summarize_knowledge_folder(root: Path, max_files: int = 5000) -> dict[str, Any]:
    """Fast read-only inventory of a user-selected Knowledge Folder: file counts by type, subfolders/projects, and exact duplicate count."""
    files = candidate_conversation_files(root, "folder", max_files=max_files)
    type_counts: dict[str, int] = {}
    subprojects: dict[str, int] = {}
    size_buckets: dict[int, list[Path]] = {}
    for p in files:
        ext = p.suffix.lower().lstrip(".") or "other"
        if ext == "markdown":
            ext = "md"
        type_counts[ext] = type_counts.get(ext, 0) + 1
        try:
            rel = p.relative_to(root).as_posix()
            parts = rel.split("/")
            if len(parts) >= 2:
                subprojects[parts[0]] = subprojects.get(parts[0], 0) + 1
            sz = p.stat().st_size
            size_buckets.setdefault(sz, []).append(p)
        except OSError:
            pass
    # Only hash files that share an identical byte size -> accurate duplicate count in milliseconds
    duplicate_files = 0
    for sz, group in size_buckets.items():
        if len(group) < 2 or sz == 0:
            continue
        seen_hashes: set[str] = set()
        for gp in group:
            try:
                h = hashlib.sha256()
                with gp.open("rb") as fh:
                    for chunk in iter(lambda: fh.read(131072), b""):
                        h.update(chunk)
                dig = h.hexdigest()
                if dig in seen_hashes:
                    duplicate_files += 1
                else:
                    seen_hashes.add(dig)
            except OSError:
                continue
    top_subprojects = [
        {"name": name, "files": cnt}
        for name, cnt in sorted(subprojects.items(), key=lambda kv: kv[1], reverse=True)[:12]
    ]
    return {
        "file_count": len(files),
        "unique_file_count": max(0, len(files) - duplicate_files),
        "duplicate_file_count": duplicate_files,
        "file_types": type_counts,
        "subprojects": top_subprojects,
    }


def _parse_markdown_or_work_doc(path: Path, root: Path, platform_label: str, project_name: str | None = None) -> dict[str, Any] | None:
    """Normalize a local Antigravity documentation artifact or project work doc into an archive record."""
    if platform_label == "work_folder" and path.suffix.lower() in {".md", ".markdown"}:
        # Preserve speaker turns if a Markdown file in a Knowledge Folder is a saved AI chat transcript!
        ai_md = _parse_ai_chat_markdown(path, root)
        if ai_md:
            relative = path.relative_to(root).as_posix()
            ai_md["folder_project"] = _derive_folder_project(relative, project_name, root.name)
            joined = "\n".join(str(m.get("content") or "") for m in ai_md.get("messages") or [])
            ai_md["content_sha256"] = _content_fingerprint(joined)
            return ai_md
    try:
        text = path.read_text(encoding="utf-8-sig", errors="replace").strip()
    except OSError:
        return None
    if len(text) < 20:
        return None
    relative = path.relative_to(root).as_posix()
    title = _humanize_doc_title(path, text)
    fp = _content_fingerprint(text)
    if platform_label == "antigravity_docs":
        conv_folder = relative.split("/", 1)[0] if "/" in relative else path.parent.name
        rec_id = f"antigravity-doc:{conv_folder}:{path.stem}"
        folder_project = ""
    else:
        # Content-addressed ID automatically deduplicates identical copies across folders (e.g. THE-SEED-main (1)/(3))
        rec_id = f"workdoc:{fp[:20]}"
        folder_project = _derive_folder_project(relative, project_name, root.name)
    mtime_iso = datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).isoformat()
    body = text[:200_000]
    prefix = f"Project folder: {folder_project} · Source file: {relative}" if folder_project else f"Source file: {relative}"
    messages = _chunk_text_segments(body, prefix, rec_id, created_at=mtime_iso) if len(body) > 12000 else [
        {
            "id": f"{rec_id}:body",
            "role": "user",
            "content": f"{prefix}\n\n{body}",
            "created_at": mtime_iso,
        }
    ]
    out: dict[str, Any] = {
        "id": rec_id,
        "title": title,
        "source_platform": platform_label,
        "source_path": relative,
        "content_sha256": fp,
        "created_at": mtime_iso,
        "updated_at": mtime_iso,
        "messages": messages,
    }
    if folder_project:
        out["folder_project"] = folder_project
    return out


def _extract_email_body(msg: Any) -> str:
    """Extract clean plain-text body from an email.message.EmailMessage, skipping binary attachments."""
    plain_parts: list[str] = []
    html_parts: list[str] = []
    if msg.is_multipart():
        for part in msg.walk():
            if part.is_multipart():
                continue
            disp = str(part.get_content_disposition() or "").lower()
            if disp == "attachment":
                continue
            ctype = str(part.get_content_type() or "").lower()
            if ctype not in {"text/plain", "text/html"}:
                continue
            try:
                payload = part.get_payload(decode=True)
                if not payload:
                    continue
                charset = part.get_content_charset() or "utf-8"
                decoded = payload.decode(charset, errors="replace").strip()
                if not decoded:
                    continue
                if ctype == "text/plain":
                    plain_parts.append(decoded[:24000])
                else:
                    html_parts.append(_html_to_text(decoded[:40000]))
            except Exception:
                continue
    else:
        ctype = str(msg.get_content_type() or "text/plain").lower()
        if ctype in {"text/plain", "text/html"}:
            try:
                payload = msg.get_payload(decode=True)
                if payload:
                    charset = msg.get_content_charset() or "utf-8"
                    decoded = payload.decode(charset, errors="replace").strip()
                    if ctype == "text/plain":
                        plain_parts.append(decoded[:24000])
                    else:
                        html_parts.append(_html_to_text(decoded[:40000]))
            except Exception:
                pass
    text = "\n\n".join(p for p in plain_parts if p).strip()
    if not text:
        text = "\n\n".join(p for p in html_parts if p).strip()
    return text[:24000]


def _parse_single_mbox_message(raw_bytes: bytes, relative: str, index: int) -> dict[str, Any] | None:
    if not raw_bytes.strip():
        return None
    try:
        msg = BytesParser(policy=email_policy.default).parsebytes(raw_bytes)
    except Exception:
        return None
    raw_labels = str(msg.get("X-Gmail-Labels") or "")
    label_set = {lb.strip().strip('"').lower() for lb in raw_labels.split(",") if lb.strip()}
    if label_set & {"spam", "trash"}:
        return None
    subject = " ".join(str(msg.get("Subject") or "").split()).strip()
    sender = " ".join(str(msg.get("From") or "").split()).strip()
    recipient = " ".join(str(msg.get("To") or "").split()).strip()
    raw_date = str(msg.get("Date") or "").strip()
    iso_date = None
    if raw_date:
        try:
            dt = parsedate_to_datetime(raw_date)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            iso_date = dt.astimezone(timezone.utc).replace(microsecond=0).isoformat()
        except Exception:
            iso_date = None
    body = _extract_email_body(msg)
    if not subject and not body:
        return None
    msg_id = str(msg.get("Message-ID") or "").strip().strip("<>")
    key_seed = msg_id or f"{iso_date or raw_date}|{sender}|{subject}|{index}"
    digest = hashlib.sha256(key_seed.encode("utf-8", errors="replace")).hexdigest()[:16]
    header_lines = [
        f"Subject: {subject or '(No Subject)'}",
        f"From: {sender}" if sender else "",
        f"To: {recipient}" if recipient else "",
        f"Date: {iso_date or raw_date}" if (iso_date or raw_date) else "",
        f"Labels: {raw_labels}" if raw_labels else "",
    ]
    full_content = "\n".join(ln for ln in header_lines if ln) + ("\n\n" + body if body else "")
    title = subject[:120] if subject else f"Email from {sender[:60] or 'Unknown'}"
    return {
        "id": f"gmail:{digest}",
        "title": title,
        "source_platform": "gmail",
        "source_path": relative,
        "created_at": iso_date,
        "updated_at": iso_date,
        "messages": [
            {
                "id": f"gmail-{digest}",
                "role": "user",
                "content": full_content,
                "created_at": iso_date,
            }
        ],
    }


def _iter_mbox_stream(binary_stream: Any, relative: str):
    """Stream a multi-GB Google Takeout Gmail .mbox file in O(1) RAM, skipping Spam/Trash and heavy attachments."""
    buf = bytearray()
    capturing = True
    index = 0
    for raw_line in binary_stream:
        if raw_line.startswith(b"From ") and (buf or not capturing):
            index += 1
            parsed = _parse_single_mbox_message(bytes(buf), relative, index)
            if parsed:
                yield parsed
            buf = bytearray()
            capturing = True
            continue
        if capturing:
            if len(buf) + len(raw_line) <= _MAX_MBOX_MSG_BYTES:
                buf.extend(raw_line)
            else:
                capturing = False
    if buf:
        index += 1
        parsed = _parse_single_mbox_message(bytes(buf), relative, index)
        if parsed:
            yield parsed


def iter_conversations_from_file(path: Path, root: Path, provider: str, project_name: str | None = None):
    """Yield one conversation at a time from large JSON arrays, multi-GB Takeout/AI ZIPs, .mbox mail, PDFs, DOCX, docs, HTML/ICS exports, and known logs."""
    relative = path.relative_to(root).as_posix()
    suffix = path.suffix.lower()
    is_folder = provider == "folder" or provider.startswith("folder:")
    if provider == "antigravity_docs" and suffix == ".md":
        doc = _parse_markdown_or_work_doc(path, root, "antigravity_docs")
        if doc:
            yield doc
        return
    if is_folder and suffix == ".pdf":
        doc = _parse_folder_pdf(path, root, project_name=project_name)
        if doc:
            yield doc
        return
    if is_folder and suffix == ".docx":
        doc = _parse_folder_docx(path, root, project_name=project_name)
        if doc:
            yield doc
        return
    if is_folder and suffix in WORK_DOC_SUFFIXES:
        doc = _parse_markdown_or_work_doc(path, root, "work_folder", project_name=project_name)
        if doc:
            yield doc
        return
    if provider == "aider" and path.name == ".aider.chat.history.md":
        yield from parse_aider_history(path, root)
        return
    if suffix == ".zip" and provider == "exports":
        LAST_ZIP_WARNINGS.clear()
        zip_failures: list[dict[str, str]] = []

        def _fail_member(member_rel: str, reason: str) -> None:
            zip_failures.append({"member": str(member_rel), "reason": str(reason)})
            _record_zip_warning(member_rel, reason)

        with zipfile.ZipFile(path) as zf:
            for info in zf.infolist():
                if info.is_dir():
                    continue
                kind = _zip_member_kind(info.filename)
                if not kind:
                    continue
                member_rel = f"{relative}!{info.filename}"
                if kind == "takeout_mail_mbox":
                    if info.file_size > _MAX_MBOX_STREAM_BYTES:
                        _fail_member(member_rel, f"mbox size {info.file_size} exceeds 50 GB cap")
                        continue
                    try:
                        with zf.open(info, "r") as mbox_stream:
                            yield from _iter_mbox_stream(mbox_stream, member_rel)
                    except Exception as exc:
                        _fail_member(member_rel, f"failed reading mbox stream: {exc}")
                        continue
                    continue
                if info.file_size > 250 * 1024 * 1024:
                    if kind in {"export_json", "takeout_gemini_json"}:
                        try:
                            with zf.open(info, "r") as member_stream:
                                text_stream = io.TextIOWrapper(member_stream, encoding="utf-8-sig", errors="replace")
                                yield from _iter_json_stream(text_stream, provider, member_rel)
                        except Exception as exc:
                            _fail_member(member_rel, f"failed streaming large JSON member ({info.file_size} bytes): {exc}")
                    else:
                        _fail_member(member_rel, f"member size {info.file_size} exceeds 250 MB in-memory limit for {kind}")
                    continue
                try:
                    raw_member = zf.read(info)
                    if kind == "takeout_gemini_html":
                        yield from _iter_takeout_gemini_html(raw_member, member_rel)
                    elif kind == "takeout_calendar_ics":
                        yield from _iter_ics_calendar(raw_member, member_rel, title_hint=Path(info.filename).name)
                    elif kind in {"export_json", "takeout_gemini_json", "ai_studio_prompt", "takeout_keep_json"}:
                        yield from _iter_json_bytes(raw_member, provider, member_rel)
                except Exception as exc:
                    _fail_member(member_rel, f"failed reading {kind} member: {exc}")
                    continue
        if zip_failures:
            # Every intact member has been yielded; refuse to report the archive as fully synced.
            raise IncompleteSourceError(relative, zip_failures)
        return
    if suffix == ".mbox" and provider == "exports":
        with path.open("rb") as mbox_stream:
            yield from _iter_mbox_stream(mbox_stream, relative)
        return
    if suffix == ".html" and provider == "exports":
        yield from _iter_takeout_gemini_html(path.read_bytes(), relative)
        return
    if suffix == ".ics" and provider == "exports":
        yield from _iter_ics_calendar(path.read_bytes(), relative, title_hint=path.name)
        return
    if suffix == ".pdf" and provider == "exports":
        conv = _parse_ai_chat_pdf(path, root)
        if conv:
            yield conv
        return
    if suffix == ".md" and provider == "exports":
        conv = _parse_ai_chat_markdown(path, root)
        if conv:
            yield conv
        return
    if suffix == ".jsonl" or path.name.lower().endswith(".jsonl.zst"):
        conv = parse_jsonl_conversation(path, root, provider)
        if conv:
            yield conv
        return
    if suffix not in {".json", ".prompt", ""}:
        return
    if suffix in {".prompt", ""}:
        # Extensionless Google AI Studio prompt files from Drive / Takeout
        try:
            yield from _iter_json_bytes(path.read_bytes(), provider, relative)
        except Exception:
            return
        return
    if ijson is None:
        yield from _iter_json_bytes(path.read_bytes(), provider, relative)
        return
    with path.open("rb") as stream:
        lead = stream.read(64).lstrip(b"\xef\xbb\xbf \t\r\n")
        first = lead[:1]
    if first == b"[":
        prefixes = ["item"]
    elif first == b"{":
        prefixes = ["conversations.item", "data.item"]
    else:
        raise ValueError("JSON must start with an array or object")
    found = False
    for prefix in prefixes:
        with path.open("rb") as stream:
            for index, item in enumerate(ijson.items(stream, prefix, use_float=True), 1):
                found = True
                normalized = _normalize_json_item(item, provider, index, relative)
                if normalized:
                    yield normalized
        if found:
            return
    if first == b"{":
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        raw = data.get("conversation") if isinstance(data, dict) and isinstance(data.get("conversation"), dict) and not isinstance(data.get("responses"), list) else data
        normalized = _normalize_json_item(raw, provider, 1, relative)
        if normalized:
            yield normalized


def conversations_from_file(path: Path, root: Path, provider: str, project_name: str | None = None) -> list[dict[str, Any]]:
    return list(iter_conversations_from_file(path, root, provider, project_name=project_name))
