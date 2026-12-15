"""Offline Phase 0 measurements. Only aggregate statistics leave these functions."""
import argparse
import hashlib
import json
import time
import zipfile
from collections import Counter
from pathlib import Path


def codex_inventory(folder):
    try:
        from compression import zstd
    except ImportError:
        import zstandard as zstd
    stats = Counter()
    for path in folder.rglob("*.jsonl*"):
        if not path.name.endswith((".jsonl", ".jsonl.zst")):
            continue
        compressed = path.suffix == ".zst"
        stats["compressed" if compressed else "plain"] += 1
        try:
            with (zstd.open if compressed else open)(path, "rb") as stream:
                while line := stream.readline(16 * 1024 * 1024):
                    if len(line) == 16 * 1024 * 1024 and not line.endswith(b"\n"):
                        stats["oversize_events"] += 1
                        while line and not line.endswith(b"\n"):
                            line = stream.readline(1024 * 1024)
                        continue
                    try:
                        event = json.loads(line)
                    except (ValueError, UnicodeError, RecursionError):
                        stats["invalid_events"] += 1
                        continue
                    stats["events"] += 1
                    payload = event.get("payload") if isinstance(event, dict) else None
                    if isinstance(payload, dict) and event.get("type") == "response_item" and payload.get("type") == "message":
                        stats["message_events"] += 1
        except (OSError, EOFError, zstd.ZstdError):
            stats["failed_files"] += 1
    return stats


def reconcile(path):
    stats = Counter()
    with zipfile.ZipFile(path) as z:
        members = [m for m in z.infolist() if not m.is_dir()]
        actual = Counter((m.filename, m.file_size) for m in members)
        stats["members"] = len(members)
        stats["duplicate_paths"] = len(members) - len({m.filename for m in members})
        for m in members:
            name = Path(m.filename).name
            if name not in ("export_manifest.json", "conversation_asset_file_names.json", "library_files.json"):
                continue
            if m.file_size > 32 * 1024**2:
                stats["oversize_manifests"] += 1
                continue
            data = json.loads(z.read(m))
            if name == "library_files.json":
                stats["library_entries"] += len(data)
            elif name == "conversation_asset_file_names.json":
                stats["asset_map_entries"] += len(data)
                names = Counter(Path(item.filename).name for item in members)
                stats["asset_unique_name_candidates"] += sum(names[key] == 1 for key in data)
            else:
                for key in ("omissions", "redactions", "inventory_warnings", "incomplete_corpora", "artifacts", "logical_files"):
                    stats[key] += len(data.get(key, []))
                if "export_files" in data:
                    expected = Counter((e["path"], e["size_bytes"]) for e in data["export_files"])
                    available = actual.copy()
                    available[m.filename, m.file_size] -= 1
                    stats["manifest_entries"] += expected.total()
                    stats["exact_path_size"] += (expected & available).total()
                    stats["missing_or_wrong_size"] += (expected - available).total()
                    stats["unlisted"] += (available - expected).total()
    return stats


def text_stats(paths):
    import ijson
    import re
    seen = set()
    stats = Counter()

    def consume(stream):
        for item in ijson.items(stream, "item"):
            if "mapping" in item:
                messages = (node.get("message") for node in item["mapping"].values() if node)
            else:
                messages = item.get("chat_messages", [])
            for message in messages:
                if not message:
                    continue
                content = message.get("content")
                parts = content.get("parts", []) if isinstance(content, dict) else []
                text = "\n".join(p for p in parts if isinstance(p, str)) or message.get("text")
                if not text or not isinstance(text, str):
                    stats["no_plain_text"] += 1
                    continue
                key = hashlib.sha256(text.encode("utf-8", "surrogatepass")).digest()
                words = sum(1 for _ in re.finditer(r"\S+", text))
                stats["plain_text_words"] += words
                stats["markdown_quote_words"] += sum(len(line.split()) for line in text.splitlines() if line.lstrip().startswith(">"))
                if key in seen:
                    stats["repeat_messages"] += 1
                else:
                    seen.add(key)
                    stats["unique_text_words"] += words
    for path in paths:
        if zipfile.is_zipfile(path):
            with zipfile.ZipFile(path) as z:
                for m in z.infolist():
                    if re.fullmatch(r"conversations(?:-\d+)?\.json", Path(m.filename).name):
                        with z.open(m) as stream:
                            consume(stream)
        else:
            with path.open("rb") as stream:
                consume(stream)
    return stats


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--codex", type=Path)
    parser.add_argument("--manifest", type=Path)
    parser.add_argument("--texts", type=Path, nargs="+")
    args = parser.parse_args()
    for metric, value in [(reconcile, args.manifest), (codex_inventory, args.codex), (text_stats, args.texts)]:
        if value:
            start = time.monotonic()
            print(json.dumps({metric.__name__: metric(value), "seconds": round(time.monotonic()-start, 2)}), flush=True)
