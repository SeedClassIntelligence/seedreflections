"""Read-only local inventory. No extraction, uploads, model calls or archive DB."""
import argparse
import hashlib
import json
import re
import time
import zipfile
import zlib
from collections import Counter
from pathlib import Path

MANIFESTS = {"export_manifest.json", "library_files.json", "conversation_asset_file_names.json"}


def signature(head):
    for prefix, kind in [(b"PK\x03\x04", "zip"), (b"PK\x07\x08", "possible_split_zip"),
                         (b"\x28\xb5\x2f\xfd", "zstd"), (b"%PDF", "pdf"),
                         (b"\x89PNG", "png"), (b"\xff\xd8\xff", "jpeg"),
                         (b"RIFF", "riff"), (b"\x1f\x8b", "gzip")]:
        if head.startswith(prefix):
            return kind
    if head.lstrip().startswith((b"[", b"{")):
        return "json_like"
    return "unknown"


def count_records(stream, counts):
    import ijson
    for item in ijson.items(stream, "item"):
        if not isinstance(item, dict):
            counts["unknown"] += 1
        elif isinstance(item.get("mapping"), dict):
            counts["chatgpt"] += 1
            nodes = [node for node in item["mapping"].values() if isinstance(node, dict)]
            parents = Counter(node.get("parent") for node in nodes if node.get("parent"))
            if any(n > 1 for n in parents.values()) or any(len(n.get("children") or []) > 1 for n in nodes):
                counts["forked"] += 1
            for node in nodes:
                message = node.get("message")
                if not message:
                    continue
                counts["chatgpt_messages"] += 1
                files = (message.get("metadata") or {}).get("attachments") or []
                counts["attachment_entries"] += len(files)
                parts = (message.get("content") or {}).get("parts") or []
                if files and not any(isinstance(p, str) and p.strip() for p in parts):
                    counts["attachments_without_text_part"] += 1
        elif isinstance(item.get("chat_messages"), list):
            counts["claude"] += 1
            counts["claude_messages"] += len(item["chat_messages"])
        else:
            counts["unknown"] += 1


def inspect_part(path, detail, records):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        head = stream.read(64)
        digest.update(head)
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    row = dict(bytes=path.stat().st_size, sha256=digest.hexdigest(), kind=signature(head))
    def read_records(stream):
        import ijson
        try:
            count_records(stream, row.setdefault("records", Counter()))
        except (ijson.JSONError, TypeError, ValueError, AttributeError, OverflowError,
                zipfile.BadZipFile, RuntimeError, OSError, EOFError, zlib.error):
            row["records_incomplete"] = True

    if detail:
        row["name"] = path.name
    match = re.fullmatch(r"takeout-(\d+T\d+Z-\d+)-(\d+)\.zip", path.name, re.I)
    if match:
        row.update(series=match[1], part=int(match[2]))
    if path.suffix.lower() != ".zip" and row["kind"] != "zip":
        row["status"] = "individual_file"
        if records and path.suffix.lower() == ".json":
            with path.open("rb") as stream:
                read_records(stream)
        return row
    counts, products, types = Counter(), Counter(), Counter()
    row.update(status="directory_read", members=0, expanded_bytes=0, categories=counts,
               google_products=products, dat_signatures=types, unreadable_headers=0)
    if detail:
        row["entries"] = []
    try:
        with zipfile.ZipFile(path) as archive:
            for member in archive.infolist():
                if member.is_dir():
                    continue
                row["members"] += 1
                row["expanded_bytes"] += member.file_size
                parts = member.filename.replace("\\", "/").split("/")
                if parts[0].lower() == "takeout" and len(parts) >= 3:
                    products[parts[1]] += 1
                name = parts[-1].lower()
                category = ("shards" if re.fullmatch(r"conversations(?:-\d+)?\.json", name)
                            else name if name in MANIFESTS else "dat" if name.endswith(".dat") else "other")
                counts[category] += 1
                if records and category == "shards":
                    with archive.open(member) as src:
                        read_records(src)
                kind = "unprobed"
                if category == "dat" or detail:
                    try:
                        with archive.open(member) as src:
                            kind = signature(src.read(64))
                    except (OSError, RuntimeError, EOFError, zipfile.BadZipFile, ValueError, zlib.error):
                        kind = "unreadable"
                        row["unreadable_headers"] += 1
                    if category == "dat":
                        types[kind] += 1
                if detail:
                    row["entries"].append(dict(path=member.filename, bytes=member.file_size,
                                               crc32=member.CRC, signature=kind))
    except (zipfile.BadZipFile, OSError, EOFError, ValueError):
        row["status"] = "unreadable_or_split"
    return row


def inventory(paths, expected=None, detail=False, records=False):
    start = time.monotonic()
    rows, seen = [], {}
    for i, path in enumerate(paths, 1):
        try:
            row = inspect_part(path, detail, records)
        except (OSError, EOFError, RuntimeError, ValueError, zipfile.BadZipFile, zlib.error) as exc:
            row = dict(status="unreadable", error=type(exc).__name__)
        if "sha256" in row:
            row["duplicate_of"] = seen.get(row["sha256"])
            seen.setdefault(row["sha256"], i)
        rows.append(dict(index=i, **row))
    return dict(selected=len(rows), distinct_file_digests=len(seen), expected=expected,
                minimum_shortfall=max(0, expected-len(seen)) if expected is not None else None,
                completeness="unverified", seconds=round(time.monotonic()-start, 3), parts=rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("files", type=Path, nargs="+")
    parser.add_argument("--expected", type=int)
    parser.add_argument("--detail", action="store_true", help="Includes private file names and paths")
    parser.add_argument("--records", action="store_true", help="Count ChatGPT and Claude array records with optional ijson")
    args = parser.parse_args()
    print(json.dumps(inventory(args.files, args.expected, args.detail, args.records), indent=2))
