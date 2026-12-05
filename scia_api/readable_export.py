"""Human-readable export builders (Markdown, standalone printable HTML, and offline searchable Library ZIP).

Turns raw machine-oriented AI exports (Claude/ChatGPT/Gemini JSON) into clean documents
any person can open, search, read, and print to PDF without needing an account, internet
access, or special software.
"""
from __future__ import annotations

import html
import json
import os
import re
import tempfile
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

_SLUG_RE = re.compile(r"[^a-z0-9]+")


def safe_slug(text: str, *, fallback: str = "conversation", max_len: int = 64) -> str:
    cleaned = _SLUG_RE.sub("-", str(text or "").strip().lower()).strip("-")
    if not cleaned:
        return fallback
    return cleaned[:max_len].rstrip("-") or fallback


def format_speaker(role: str | None) -> str:
    raw = str(role or "").strip().lower()
    if raw in {"user", "human", "author", "customer"}:
        return "You"
    if raw in {"assistant", "model", "ai", "claude", "chatgpt", "gemini"}:
        return "Assistant"
    if raw == "system":
        return "System"
    if raw == "tool":
        return "Tool"
    return raw.title() if raw else "Speaker"


def format_timestamp(ts: Any) -> str:
    if ts is None or ts == "":
        return ""
    if isinstance(ts, (int, float)):
        try:
            dt = datetime.fromtimestamp(float(ts), tz=timezone.utc)
            return dt.strftime("%Y-%m-%d %H:%M UTC")
        except (OverflowError, OSError, ValueError):
            return ""
    text = str(ts).strip()
    if not text:
        return ""
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if dt.tzinfo is not None:
            dt = dt.astimezone(timezone.utc)
            return dt.strftime("%Y-%m-%d %H:%M UTC")
        return dt.strftime("%Y-%m-%d %H:%M")
    except ValueError:
        return text[:32]


def _platform_label(platform: str | None) -> str:
    raw = str(platform or "").strip().lower()
    mapping = {
        "claude": "Claude",
        "chatgpt": "ChatGPT",
        "openai": "ChatGPT",
        "gemini": "Gemini",
        "claude_code": "Claude Code",
        "codex": "Codex",
        "cursor": "Cursor",
        "deepseek": "DeepSeek",
    }
    if raw in mapping:
        return mapping[raw]
    return raw.replace("_", " ").title() if raw else "Archive"


def render_conversation_markdown(conv: dict[str, Any], messages: list[dict[str, Any]]) -> str:
    title = str(conv.get("title") or "Untitled conversation").strip()
    platform = _platform_label(conv.get("platform") or conv.get("source_provider"))
    created = format_timestamp(conv.get("created_at"))
    updated = format_timestamp(conv.get("updated_at"))
    cid = str(conv.get("conversation_id") or conv.get("id") or "")

    lines: list[str] = [f"# {title}", ""]
    meta_parts = [f"**Source:** {platform}", f"**Messages:** {len(messages)}"]
    if created:
        meta_parts.append(f"**Created:** {created}")
    if updated and updated != created:
        meta_parts.append(f"**Updated:** {updated}")
    lines.append(" · ".join(meta_parts))
    if cid:
        lines.append(f"<!-- conversation_id: {cid} -->")
    lines.append("")
    lines.append("---")
    lines.append("")

    if not messages:
        lines.append("_This conversation contained no readable messages._")
        lines.append("")
        return "\n".join(lines)

    for idx, msg in enumerate(messages, start=1):
        speaker = format_speaker(msg.get("role"))
        ts = format_timestamp(msg.get("created_at"))
        header = f"### {idx}. {speaker}" + (f" — {ts}" if ts else "")
        body = str(msg.get("content") or "").strip()
        lines.append(header)
        lines.append("")
        lines.append(body if body else "_(empty message)_")
        lines.append("")

    return "\n".join(lines)


_HTML_STYLES = """
:root {
  --paper: #fcfbf9;
  --surface: #ffffff;
  --ink: #1b1f23;
  --muted: #59636e;
  --border: #e5e2dc;
  --accent: #1f6f4a;
  --user-bg: #f1f7f4;
  --user-border: #c9e2d5;
  --assistant-bg: #ffffff;
  --code-bg: #f4f3ef;
}
* { box-sizing: border-box; }
body {
  margin: 0;
  background: var(--paper);
  color: var(--ink);
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif;
  line-height: 1.65;
  font-size: 15px;
}
.page {
  max-width: 820px;
  margin: 0 auto;
  padding: 36px 24px 64px;
}
.topbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  margin-bottom: 24px;
  padding-bottom: 14px;
  border-bottom: 1px solid var(--border);
  font-size: 13px;
}
.topbar a {
  color: var(--accent);
  text-decoration: none;
  font-weight: 600;
}
.topbar a:hover { text-decoration: underline; }
.actions { display: flex; gap: 8px; flex-wrap: wrap; }
.btn {
  appearance: none;
  border: 1px solid var(--border);
  background: var(--surface);
  color: var(--ink);
  border-radius: 8px;
  padding: 6px 12px;
  font-size: 13px;
  font-weight: 600;
  cursor: pointer;
  text-decoration: none;
}
.btn:hover { border-color: var(--accent); color: var(--accent); }
.badge {
  display: inline-block;
  font-size: 11px;
  font-weight: 700;
  letter-spacing: .04em;
  text-transform: uppercase;
  padding: 3px 9px;
  border-radius: 999px;
  background: var(--user-bg);
  color: var(--accent);
  border: 1px solid var(--user-border);
}
h1 {
  font-size: 28px;
  line-height: 1.25;
  margin: 12px 0 8px;
  letter-spacing: -0.02em;
}
.meta {
  color: var(--muted);
  font-size: 13px;
  margin-bottom: 28px;
}
.msg {
  border: 1px solid var(--border);
  border-radius: 12px;
  padding: 16px 20px;
  margin-bottom: 14px;
  background: var(--assistant-bg);
  page-break-inside: avoid;
}
.msg.user {
  background: var(--user-bg);
  border-color: var(--user-border);
}
.msg-head {
  display: flex;
  justify-content: space-between;
  align-items: baseline;
  gap: 12px;
  margin-bottom: 8px;
  font-size: 12px;
  color: var(--muted);
}
.msg-role {
  font-weight: 700;
  color: var(--ink);
  font-size: 13px;
}
.msg.user .msg-role { color: var(--accent); }
.msg-body {
  white-space: pre-wrap;
  word-break: break-word;
  font-size: 15px;
}
.footer {
  margin-top: 36px;
  padding-top: 16px;
  border-top: 1px solid var(--border);
  color: var(--muted);
  font-size: 12px;
}
@media print {
  body { background: #ffffff; font-size: 12pt; }
  .page { max-width: none; padding: 0; }
  .no-print { display: none !important; }
  .msg { break-inside: avoid; }
}
"""


def render_conversation_html(
    conv: dict[str, Any],
    messages: list[dict[str, Any]],
    *,
    back_href: str | None = None,
    md_href: str | None = None,
) -> str:
    title = str(conv.get("title") or "Untitled conversation").strip()
    platform = _platform_label(conv.get("platform") or conv.get("source_provider"))
    created = format_timestamp(conv.get("created_at"))
    updated = format_timestamp(conv.get("updated_at"))
    cid = str(conv.get("conversation_id") or conv.get("id") or "")

    meta_parts = [f"{len(messages)} message{'s' if len(messages) != 1 else ''}"]
    if created:
        meta_parts.append(f"Created {created}")
    if updated and updated != created:
        meta_parts.append(f"Updated {updated}")

    nav_left = (
        f'<a href="{html.escape(back_href, quote=True)}">&larr; Back to Library</a>'
        if back_href
        else '<span style="color:var(--muted);font-weight:600">SeedReflections Readable Export</span>'
    )
    md_btn = (
        f'<a class="btn" href="{html.escape(md_href, quote=True)}" download>Markdown (.md)</a>'
        if md_href
        else ""
    )

    msg_blocks: list[str] = []
    if not messages:
        msg_blocks.append(
            '<div class="msg"><div class="msg-body" style="color:var(--muted);font-style:italic">'
            "This conversation contained no readable messages."
            "</div></div>"
        )
    else:
        for idx, msg in enumerate(messages, start=1):
            speaker = format_speaker(msg.get("role"))
            is_user = speaker == "You"
            ts = format_timestamp(msg.get("created_at"))
            body = str(msg.get("content") or "").strip()
            ts_html = f"<span>{html.escape(ts)}</span>" if ts else f"<span>#{idx}</span>"
            msg_blocks.append(
                f'<article class="msg{" user" if is_user else ""}">'
                f'<div class="msg-head"><span class="msg-role">{html.escape(speaker)}</span>{ts_html}</div>'
                f'<div class="msg-body">{html.escape(body) if body else "<em>(empty message)</em>"}</div>'
                "</article>"
            )

    exported_at = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    return (
        "<!DOCTYPE html>\n"
        '<html lang="en">\n'
        "<head>\n"
        '<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f"<title>{html.escape(title)} — SeedReflections</title>\n"
        f"<style>{_HTML_STYLES}</style>\n"
        "</head>\n"
        "<body>\n"
        '<main class="page">\n'
        '<div class="topbar no-print">'
        f"{nav_left}"
        f'<div class="actions">{md_btn}'
        '<button type="button" class="btn" onclick="window.print()">Print / Save as PDF</button>'
        "</div></div>\n"
        f'<span class="badge">{html.escape(platform)}</span>\n'
        f"<h1>{html.escape(title)}</h1>\n"
        f'<div class="meta">{html.escape(" · ".join(meta_parts))}</div>\n'
        + "\n".join(msg_blocks)
        + "\n"
        f'<footer class="footer">Exported in human-readable format by SeedReflections on {exported_at}'
        + (f" · Source ID: {html.escape(cid)}" if cid else "")
        + "</footer>\n"
        "</main>\n"
        "</body>\n"
        "</html>\n"
    )


def _render_library_index_html(entries: list[dict[str, Any]], *, query: str = "") -> str:
    exported_at = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    total_messages = sum(int(e.get("message_count") or 0) for e in entries)
    platforms = sorted({str(e.get("platform") or "Archive") for e in entries})
    platform_options = "".join(
        f'<option value="{html.escape(p, quote=True)}">{html.escape(p)}</option>' for p in platforms
    )
    # Safely embed index data for instant client-side search (escape </script> sequence)
    safe_json = json.dumps(entries, ensure_ascii=False).replace("<", "\\u003c").replace(">", "\\u003e")
    subtitle_extra = f' (filtered by "{query}")' if query else ""

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>SeedReflections — Readable Library</title>
<style>
:root {{
  --paper: #fcfbf9;
  --surface: #ffffff;
  --ink: #1b1f23;
  --muted: #59636e;
  --border: #e5e2dc;
  --accent: #1f6f4a;
  --accent-soft: #f1f7f4;
  --accent-border: #c9e2d5;
}}
* {{ box-sizing: border-box; }}
body {{
  margin: 0;
  background: var(--paper);
  color: var(--ink);
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif;
  line-height: 1.55;
}}
.wrap {{ max-width: 1040px; margin: 0 auto; padding: 36px 24px 64px; }}
.kicker {{ font-size: 12px; font-weight: 700; text-transform: uppercase; letter-spacing: .06em; color: var(--accent); }}
h1 {{ font-size: 32px; margin: 6px 0 8px; letter-spacing: -0.02em; }}
.sub {{ color: var(--muted); font-size: 14px; margin: 0 0 24px; }}
.controls {{
  display: flex;
  gap: 10px;
  flex-wrap: wrap;
  margin-bottom: 20px;
  position: sticky;
  top: 0;
  background: var(--paper);
  padding: 12px 0;
  z-index: 2;
  border-bottom: 1px solid var(--border);
}}
.controls input, .controls select {{
  border: 1px solid var(--border);
  background: var(--surface);
  color: var(--ink);
  border-radius: 10px;
  padding: 10px 14px;
  font-size: 14px;
  outline: none;
}}
.controls input {{ flex: 1; min-width: 240px; }}
.controls input:focus, .controls select:focus {{ border-color: var(--accent); }}
.count {{ align-self: center; font-size: 13px; color: var(--muted); font-weight: 600; }}
.grid {{ display: grid; grid-template-columns: repeat(auto-fill, minmax(300px, 1fr)); gap: 14px; }}
.card {{
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 12px;
  padding: 16px;
  display: flex;
  flex-direction: column;
  gap: 8px;
  transition: border-color .15s;
}}
.card:hover {{ border-color: var(--accent); }}
.card-top {{ display: flex; justify-content: space-between; align-items: center; gap: 8px; font-size: 12px; color: var(--muted); }}
.badge {{
  font-size: 11px; font-weight: 700; text-transform: uppercase; letter-spacing: .04em;
  padding: 2px 8px; border-radius: 999px; background: var(--accent-soft); color: var(--accent); border: 1px solid var(--accent-border);
}}
.title {{ font-size: 16px; font-weight: 700; color: var(--ink); text-decoration: none; line-height: 1.35; }}
.title:hover {{ color: var(--accent); text-decoration: underline; }}
.snippet {{ font-size: 13px; color: var(--muted); display: -webkit-box; -webkit-line-clamp: 3; -webkit-box-orient: vertical; overflow: hidden; }}
.links {{ margin-top: auto; padding-top: 8px; display: flex; gap: 10px; font-size: 12.5px; font-weight: 600; }}
.links a {{ color: var(--accent); text-decoration: none; }}
.links a:hover {{ text-decoration: underline; }}
.empty {{ padding: 48px 16px; text-align: center; color: var(--muted); }}
</style>
</head>
<body>
<main class="wrap">
  <div class="kicker">SeedReflections · Offline Readable Library</div>
  <h1>Your conversations, human-readable forever.</h1>
  <p class="sub">{len(entries):,} conversation{'s' if len(entries) != 1 else ''} · {total_messages:,} messages{html.escape(subtitle_extra)} · Exported {exported_at}. Works 100% offline in any browser.</p>
  <div class="controls">
    <input id="q" type="search" placeholder="Filter by title, snippet, or date…" aria-label="Filter conversations">
    <select id="platform" aria-label="Filter by source platform">
      <option value="">All sources</option>
      {platform_options}
    </select>
    <span class="count" id="count"></span>
  </div>
  <div class="grid" id="grid"></div>
</main>
<script>
const ITEMS = {safe_json};
const qEl = document.getElementById('q');
const pEl = document.getElementById('platform');
const gridEl = document.getElementById('grid');
const countEl = document.getElementById('count');

function esc(s) {{
  return String(s || '').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;');
}}

function render() {{
  const q = (qEl.value || '').trim().toLowerCase();
  const p = pEl.value || '';
  const filtered = ITEMS.filter(item => {{
    if (p && item.platform !== p) return false;
    if (!q) return true;
    return (item.title || '').toLowerCase().includes(q)
      || (item.snippet || '').toLowerCase().includes(q)
      || (item.created || '').toLowerCase().includes(q)
      || (item.platform || '').toLowerCase().includes(q);
  }});
  countEl.textContent = filtered.length.toLocaleString() + ' of ' + ITEMS.length.toLocaleString();
  if (!filtered.length) {{
    gridEl.innerHTML = '<div class="empty">No conversations match that filter.</div>';
    return;
  }}
  gridEl.innerHTML = filtered.map(item => `
    <article class="card">
      <div class="card-top">
        <span class="badge">${{esc(item.platform)}}</span>
        <span>${{item.message_count.toLocaleString()}} msgs${{item.created ? ' · ' + esc(item.created.slice(0, 10)) : ''}}</span>
      </div>
      <a class="title" href="${{esc(item.html_path)}}">${{esc(item.title)}}</a>
      ${{item.snippet ? '<div class="snippet">' + esc(item.snippet) + '</div>' : ''}}
      <div class="links">
        <a href="${{esc(item.html_path)}}">Read / Print PDF &rarr;</a>
        <a href="${{esc(item.md_path)}}">Markdown (.md)</a>
      </div>
    </article>
  `).join('');
}}
qEl.addEventListener('input', render);
pEl.addEventListener('change', render);
render();
</script>
</body>
</html>
"""


def build_readable_library_zip(
    conversations: Iterable[tuple[dict[str, Any], list[dict[str, Any]]]],
    *,
    query: str = "",
) -> Path:
    """Stream all conversations into a temporary ZIP containing an offline HTML reader + Markdown files.

    Caller is responsible for deleting the returned temporary Path after streaming it.
    """
    fd, raw_path = tempfile.mkstemp(prefix="sr_readable_lib_", suffix=".zip")
    os.close(fd)
    out_path = Path(raw_path)
    entries: list[dict[str, Any]] = []
    try:
        with zipfile.ZipFile(out_path, mode="w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
            for idx, (conv, messages) in enumerate(conversations, start=1):
                title = str(conv.get("title") or f"Conversation {idx}").strip()
                slug = safe_slug(title, fallback=f"conversation-{idx}", max_len=56)
                stem = f"{idx:04d}-{slug}"
                html_rel = f"pages/{stem}.html"
                md_rel = f"markdown/{stem}.md"

                md_text = render_conversation_markdown(conv, messages)
                html_text = render_conversation_html(
                    conv,
                    messages,
                    back_href="../index.html",
                    md_href=f"../{md_rel}",
                )
                zf.writestr(md_rel, md_text.encode("utf-8"))
                zf.writestr(html_rel, html_text.encode("utf-8"))

                snippet = str(conv.get("preview") or conv.get("snippet") or "").strip()
                if not snippet and messages:
                    first_user = next(
                        (str(m.get("content") or "") for m in messages if format_speaker(m.get("role")) == "You"),
                        str(messages[0].get("content") or ""),
                    )
                    snippet = " ".join(first_user.split())[:220]

                entries.append(
                    {
                        "title": title,
                        "platform": _platform_label(conv.get("platform") or conv.get("source_provider")),
                        "message_count": len(messages),
                        "created": format_timestamp(conv.get("created_at")),
                        "snippet": snippet,
                        "html_path": html_rel,
                        "md_path": md_rel,
                    }
                )

            zf.writestr("index.html", _render_library_index_html(entries, query=query).encode("utf-8"))
            readme = (
                "SeedReflections — Human-Readable Library Export\n"
                "===============================================\n\n"
                "1. Unzip this folder anywhere on your computer.\n"
                "2. Double-click index.html to browse, filter, and read every conversation\n"
                "   in your web browser — completely offline, with no account required.\n"
                "3. Open any conversation and click 'Print / Save as PDF' to save a PDF copy.\n"
                "4. Plain-text Markdown copies live in markdown/ (ready for Obsidian, Notion,\n"
                "   Apple Notes, or any text editor).\n"
            )
            zf.writestr("README.txt", readme.encode("utf-8"))
    except Exception:
        out_path.unlink(missing_ok=True)
        raise
    return out_path


def build_readable_library_markdown_file(
    conversations: Iterable[tuple[dict[str, Any], list[dict[str, Any]]]],
    *,
    query: str = "",
) -> Path:
    """Stream all conversations into a single combined Markdown document on disk."""
    fd, raw_path = tempfile.mkstemp(prefix="sr_readable_lib_", suffix=".md")
    out_path = Path(raw_path)
    exported_at = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    try:
        with open(fd, "w", encoding="utf-8", newline="\n") as out:
            out.write("# SeedReflections — Human-Readable Library\n\n")
            if query:
                out.write(f"Filtered by: `{query}` · ")
            out.write(f"Exported: {exported_at}\n\n---\n\n")
            count = 0
            for conv, messages in conversations:
                count += 1
                out.write(render_conversation_markdown(conv, messages))
                out.write("\n\n---\n\n")
            if count == 0:
                out.write("_No conversations matched this export._\n")
    except Exception:
        out_path.unlink(missing_ok=True)
        raise
    return out_path
