"""Reconcile retained ChatGPT ZIP members across imports, within one workspace."""
import hashlib
import re
import zipfile
from collections import Counter
from pathlib import Path

import work_package_store as packages

ASSET = re.compile(r"(file[-_][a-zA-Z0-9_-]+)\.dat$")
MAX_BYTES = 100 * 1024**2


def reconcile(workspace):
    local = workspace == "local"
    root = packages._db_path().parent
    trusted = (root / "sources" if local else root / "tenant_sources" / workspace).resolve()
    stats = Counter()
    packages.initialize()
    with packages._connect() as db:
        rows = (db.execute("SELECT source_path,sha256 FROM source_files WHERE source_path IS NOT NULL")
                if local else db.execute("SELECT source_path,sha256 FROM tenant_source_files WHERE workspace_id=?", (workspace,)))
        sources = {r["sha256"]: Path(r["source_path"]) for r in rows if r["source_path"] and
                   Path(r["source_path"]).suffix.lower() == ".zip"}
        if not sources:
            return {}
        table = "conversations" if local else "tenant_conversations"
        condition = "" if local else " AND c.workspace_id=a.workspace_id"
        missing = list(db.execute(f"""SELECT a.id,a.provider_file_id,a.expected_byte_size,a.filename,a.mime_type
            FROM work_package_attachments a JOIN {table} c ON a.conversation_id=c.id {condition}
            WHERE a.workspace_id=? AND c.platform='chatgpt' AND a.status='reference_only_missing'
            AND a.blob_path IS NULL AND a.sha256 IS NULL AND a.provider_file_id<>''""", (workspace,)))
    if not missing:
        return {}
    wanted = {row["provider_file_id"] for row in missing}
    candidates = {}
    unavailable = False
    for digest, path in sources.items():
        if path.resolve().parent != trusted or not path.is_file() or path.is_symlink():
            unavailable = True
            continue
        try:
            with zipfile.ZipFile(path) as z:
                for member in z.infolist():
                    match = ASSET.fullmatch(Path(member.filename).name)
                    if match and match[1] in wanted:
                        candidates.setdefault(match[1], []).append((digest, member))
        except (OSError, zipfile.BadZipFile):
            unavailable = True
    if unavailable:
        return {"incomplete_inventory": 1}
    quota = None if local else {"used": packages.hosted_storage_used_bytes(workspace),
                                "limit": int(packages.HOSTED_STORAGE_BYTES)}
    verified = set()
    for ref in missing:
        matches = candidates.get(ref["provider_file_id"], [])
        if len(matches) != 1:
            stats["ambiguous" if matches else "unavailable"] += 1
            continue
        digest, member = matches[0]
        if not 0 < member.file_size <= MAX_BYTES or member.file_size != ref["expected_byte_size"]:
            stats["size_unverified"] += 1
            continue
        with sources[digest].open("rb") as handle:
            if digest not in verified:
                if hashlib.file_digest(handle, "sha256").hexdigest() != digest:
                    raise ValueError("Retained source checksum mismatch")
                verified.add(digest)
                handle.seek(0)
            with zipfile.ZipFile(handle) as z:
                data = z.read(member)
        mime, ext = packages.sniff_mime_and_ext(data[:64], ref["filename"], ref["mime_type"])
        sha, blob, size = packages._store_blob_bytes(workspace, data, ext, quota_state=quota)
        with open(blob, "rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != sha:
                raise ValueError("Recovered attachment checksum mismatch")
        with packages._connect() as db:
            changed = db.execute("""UPDATE work_package_attachments SET status='recovered_bytes',
                sha256=?,blob_path=?,byte_size=?,mime_type=?,updated_at=?,
                metadata_json=json_set(metadata_json,'$.recovered_from_sha256',?,'$.recovered_member',?)
                WHERE id=? AND workspace_id=? AND status='reference_only_missing'
                AND blob_path IS NULL AND sha256 IS NULL""",
                (sha,blob,size,mime,packages._now(),digest,member.filename,ref["id"],workspace)).rowcount
            stats["repaired"] += changed
    return dict(stats)
