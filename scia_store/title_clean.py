"""Clean, human-recognizable conversation title extraction and normalization.

Prevents noisy ingestion titles like 'AGENTS.md instructions for ...',
'pick up where we left off...', raw file paths, or mid-word clips while
preserving already-clean user/platform titles intact.
"""
from __future__ import annotations

import re
from typing import Any

_BOILERPLATE_RE = re.compile(
    r"^(?:#+\s*)?(?:AGENTS\.md|CLAUDE\.md|CODEX\.md|SYSTEM:?|INSTRUCTIONS:?|<INSTRUCTIONS>|<USER_REQUEST>|<CONTEXT_SUMMARY>|"
    r"You are (?:Antigravity|a helpful|an AI|ChatGPT|Claude)|"
    r"pick up where we left off|continue from where we left off|let'?s pick up|"
    r"check the repo\b|untitled(?:\s+conversation)?\b|new\s+chat\b|"
    r"session\s+[0-9a-f-]{6,}|[0-9a-f]{8,})",
    re.IGNORECASE,
)

_PATH_PROJECT_RE = re.compile(
    r"(?:SeedClassIntelligence[/\\]|Documents[/\\]|Downloads[/\\]|Projects[/\\]|repos[/\\]|workspace[/\\])([A-Za-z0-9][A-Za-z0-9._ -]{1,42})",
    re.IGNORECASE,
)

_STOP_BOILERPLATE_LINES = (
    "agents.md",
    "claude.md",
    "<instructions>",
    "</instructions>",
    "<environment_context>",
    "<user_request>",
    "<context_summary>",
    "you are antigravity",
    "you are codex",
    "you are a helpful",
)


def is_noisy_title(title: str) -> bool:
    t = " ".join((title or "").split()).strip()
    if not t or len(t) < 3:
        return True
    if _BOILERPLATE_RE.search(t):
        return True
    if t.startswith(("C:\\", "c:\\", "/Users/", "/home/", "/opt/", "http://", "https://")):
        return True
    if t.endswith("...") and len(t) > 55:
        return True
    if re.fullmatch(r"[0-9a-fA-F_-]{8,}", t):
        return True
    return False


def _truncate_clean(text: str, max_len: int = 68) -> str:
    clean = " ".join((text or "").split()).strip(" \t\r\n-–—:;|\"'`#*_")
    if len(clean) <= max_len:
        return clean
    cut = clean[:max_len]
    if " " in cut:
        cut = cut.rsplit(" ", 1)[0]
    return cut.rstrip(" ,;:-–—/")


def _extract_project_tag(text: str) -> str:
    m = _PATH_PROJECT_RE.search(text or "")
    if not m:
        return ""
    raw = m.group(1).strip(" .\\/-_")
    # Trim trailing file extensions or sub-paths
    raw = re.split(r"[/\\]", raw)[0].strip()
    if raw.lower() in {"codex", "claude", "gemini", "antigravity", "users", "temp", "tmp"}:
        return ""
    return raw[:36]


def _pick_meaningful_line(text: str) -> str:
    for raw_line in (text or "").splitlines():
        line = re.sub(r"^[#>*\-\d\.\s]+", "", raw_line).strip()
        if not line or len(line) < 6:
            continue
        low = line.lower()
        if any(tok in low for tok in _STOP_BOILERPLATE_LINES):
            continue
        if line.startswith(("<", "{", "[", "```", "http://", "https://", "C:\\", "/Users/", "/opt/")):
            continue
        if _BOILERPLATE_RE.search(line):
            continue
        # Strip leading filler phrases
        line = re.sub(
            r"^(?:hey|hi|hello|please|can you|could you|i want to|i need to|let'?s|help me)\s+",
            "",
            line,
            flags=re.IGNORECASE,
        ).strip()
        if len(line) >= 6:
            # Take first sentence if very long
            sent = re.split(r"(?<=[.!?])\s+", line, maxsplit=1)[0]
            return _truncate_clean(sent, 64)
    return ""


def clean_conversation_title(
    raw_title: str,
    *,
    messages: list[dict[str, Any]] | None = None,
    snippet: str = "",
    platform: str = "",
    fallback_index: int | None = None,
) -> str:
    """Return a clean, recognizable human title, preserving good titles and fixing boilerplate/clipped ones."""
    t = " ".join((raw_title or "").split()).strip()
    if t and not is_noisy_title(t):
        return _truncate_clean(t, 80)

    # Scan raw title + first few user messages for a recognizable project tag & core topic
    user_texts: list[str] = []
    if messages:
        for m in messages[:8]:
            if not isinstance(m, dict):
                continue
            role = str(m.get("role") or "").lower()
            content = str(m.get("content") or "").strip()
            if not content:
                continue
            if role in {"user", "human"}:
                user_texts.append(content)
        if not user_texts:
            for m in messages[:4]:
                if isinstance(m, dict) and str(m.get("content") or "").strip():
                    user_texts.append(str(m.get("content") or "").strip())

    combined_probe = "\n".join([t, snippet or "", *user_texts[:3]])
    project_tag = _extract_project_tag(combined_probe)

    topic = ""
    for body in [*user_texts, snippet or "", t]:
        topic = _pick_meaningful_line(body)
        if topic:
            break

    if project_tag and topic:
        if project_tag.lower() in topic.lower():
            return _truncate_clean(topic, 72)
        return _truncate_clean(f"{project_tag} — {topic}", 72)
    if topic:
        return _truncate_clean(topic, 72)
    if project_tag:
        return _truncate_clean(f"{project_tag} Session", 72)
    if t:
        cleaned = re.sub(r"^(?:AGENTS\.md instructions(?: for)?|CLAUDE\.md)\s*[:/\-]*\s*", "", t, flags=re.IGNORECASE).strip()
        if cleaned:
            return _truncate_clean(cleaned, 72)

    plat = (platform or "Conversation").replace("_", " ").title()
    return f"{plat} Conversation {fallback_index}" if fallback_index else f"{plat} Conversation"
