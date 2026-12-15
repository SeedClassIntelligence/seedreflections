"""Run a synthetic reconstruction probe against a disposable local archive."""
import argparse
import json
import sys
import tempfile
import time
import tracemalloc
import zipfile
from pathlib import Path
from unittest.mock import patch

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import archive_store
import tenant_archive_store as tenant
import work_package_store as packages

WS = "synthetic_baseline"
DATA = b"violet manuscript"
ASSET = "file-PRIMARY0000001"


def fixture(path):
    def node(key, parent, children, role, text, second, files=()):
        return dict(id=key, parent=parent, children=children, message=dict(
            id="msg-" + key, author=dict(role=role), create_time=1700000000 + second,
            content=dict(content_type="text", parts=[text]), metadata=dict(attachments=files)))

    linked = dict(id=ASSET, name="notes.txt", size=len(DATA), mimeType="text/plain")
    missing = dict(id="file-ABSENT00000001", name="absent.pdf", size=58)
    branch = dict(id="fork", title="Orchard", current_node="chosen", mapping={
        "root": node("root", None, ["old", "chosen"], "user", "Find amberquartz", 1, [missing]),
        "old": node("old", "root", [], "assistant", "Discarded draft", 2),
        "chosen": node("chosen", "root", [], "assistant", "Approved draft", 3),
    })
    upload = dict(id="upload", title="Orchard", current_node="end", mapping={
        "file": node("file", None, ["end"], "user", "", 4, [linked]),
        "end": node("end", "file", [], "assistant", "Received", 5),
    })
    with zipfile.ZipFile(path, "w") as out:
        for i, thread in enumerate([branch, upload]):
            out.writestr(f"conversations-{i:03}.json", json.dumps([thread]))
        out.writestr("conversation_asset_file_names.json", json.dumps({ASSET + ".dat": "notes.txt"}))
        out.writestr(ASSET + ".dat", DATA)


def probe(root):
    path = root / "fixture.zip"
    fixture(path)
    archive_store.initialize()
    tenant.initialize()
    packages.initialize()
    start = time.perf_counter()
    result = tenant.import_document_path(WS, path, path.name)
    imported = time.perf_counter()
    checks = {}

    def check(label, expected, actual):
        checks[label] = dict(expected=expected, actual=actual, passed=actual == expected)

    check("shards", 2, result["coverage"]["shards"])
    check("threads", 2, tenant.count_conversations(WS))
    check("workspace_isolation", 0, tenant.count_conversations("other"))
    for source, expected in [("fork", ["msg-root", "msg-chosen"]), ("upload", ["msg-file", "msg-end"])]:
        cid = packages.resolve_conversation_by_source_id(WS, source, "chatgpt")
        conversation = tenant.get_conversation(WS, cid) if cid else None
        ids = [m["source_id"] for m in conversation["messages"]] if conversation else []
        check(source + "_default_path", expected, ids)
        files = packages.get_thread_attachments(WS, cid, include_text=True)["attachments"] if cid else []
        if source == "fork":
            check("missing_reference", ["reference_only_missing"],
                  [f["status"] for f in files if f["filename"] == "absent.pdf"])
        else:
            check("file_only_attachment", ["recovered_bytes"],
                  [f["status"] for f in files if f["filename"] == "notes.txt"])
    start_search = time.perf_counter()
    matches = tenant.list_conversations(WS, query="amberquartz")
    search_ms = (time.perf_counter() - start_search) * 1000
    check("unique_passage", ["fork"], [m["source_id"] for m in matches])
    tenant.import_document_path(WS, path, path.name)
    check("repeat_thread_count", 2, tenant.count_conversations(WS))
    return dict(checks=checks, failures=[k for k, v in checks.items() if not v["passed"]],
                import_ms=round((imported-start)*1000, 2), search_ms=round(search_ms, 2),
                directory_bytes=sum(p.stat().st_size for p in root.rglob("*") if p.is_file()))


def run():
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        db = root / "archive.db"
        with patch.object(archive_store, "DB_PATH", db), patch.object(tenant, "DB_PATH", db):
            return probe(root)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--strict", action="store_true", help="Exit 1 for unmet reconstruction targets")
    args = parser.parse_args()
    tracemalloc.start()
    report = run()
    report["peak_python_bytes"] = tracemalloc.get_traced_memory()[1]
    print(json.dumps(report, indent=2))
    sys.exit(int(args.strict and bool(report["failures"])))
