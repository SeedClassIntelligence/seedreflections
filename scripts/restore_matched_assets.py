"""Restore only allowlisted ChatGPT message attachments. Dry run by default."""
import argparse
import hashlib
import json
import re
import shutil
import sqlite3
import sys
from collections import Counter
from contextlib import closing
from pathlib import Path
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
if __name__ == '__main__':
    # archive_store initializes on import. Run that side effect away from the live file.
    import os
    import tempfile
    root = Path(os.environ['SEED_REFLECTIONS_DATA_DIR'])
    with tempfile.TemporaryDirectory() as scratch:
        os.environ['SEED_REFLECTIONS_DATA_DIR'] = scratch
        import archive_store as archive
        os.environ['SEED_REFLECTIONS_DATA_DIR'] = str(root)
        archive.DB_PATH = root / 'archive.db'
else:
    import archive_store as archive
import work_package_store as wp


def link_id(sid, mid, fid):
    return hashlib.sha256(json.dumps([sid, mid, fid], separators=(',', ':')).encode()).hexdigest()


def recover(bundle, links, apply=False):
    allowed = set(links.read_text().splitlines())
    if not allowed or not all(re.fullmatch('[0-9a-f]{64}', k) for k in allowed):
        raise ValueError("Expected SHA256 link list")
    mode = 'rw' if apply else 'ro'
    stats = Counter()
    with ZipFile(bundle) as z, closing(sqlite3.connect(
            Path(archive.DB_PATH).resolve().as_uri() + '?mode=' + mode, uri=True, timeout=15)) as db:
        db.row_factory = sqlite3.Row
        scopes = db.execute("SELECT DISTINCT workspace_id FROM tenant_conversations LIMIT 2").fetchall()
        if len(scopes) != 1 or not scopes[0][0] or scopes[0][0] == 'local':
            raise ValueError("Requires one populated hosted workspace")
        ws = scopes[0][0]
        names = z.namelist()
        if len(names) != len(set(names)):
            raise ValueError("Duplicate ZIP entries")
        metadata = "conversation_asset_file_names.json"
        assets = json.loads(z.read(metadata)) if metadata in names else {}
        members = set(names) - {metadata}
        plan = {}
        seen = set()
        for cid, sid, raw in db.execute("""SELECT id,source_id,raw_json FROM tenant_conversations
                WHERE workspace_id=? AND platform='chatgpt'""", (ws,)):
            c = json.loads(raw)
            if not isinstance(c.get('mapping'), dict) or not sid:
                continue
            fingerprint = hashlib.sha256(raw.encode()).digest()
            for rec in wp._extract_chatgpt_attachments(c, archive._messages(c, sid), asset_file_names=assets):
                mid, fid = rec.get('message_source_id'), rec.get('provider_file_id')
                if not mid or not re.fullmatch('file[-_][a-zA-Z0-9_-]+', fid or ''):
                    continue
                key = link_id(sid, mid, fid)
                member = fid + '.dat'
                if key not in allowed or member not in members:
                    continue
                size = z.getinfo(member).file_size
                expected = rec.get('expected_byte_size')
                if not 0 < size <= 100 * 1024**2 or (expected is not None and int(expected) != size):
                    continue
                if key in plan and plan[key][0] != cid:
                    raise ValueError("Ambiguous conversation")
                plan[key] = (cid, sid, fingerprint, rec)
                seen.add(member)
        if set(plan) != allowed or seen != members:
            raise ValueError(f"Unverified bundle. Confirmed {len(plan)}/{len(allowed)} links and {len(seen)}/{len(members)} files")
        stats.update(files=len(seen), links=len(plan))
        quota = dict(used=wp.hosted_storage_used_bytes(ws), limit=int(wp.HOSTED_STORAGE_BYTES)) if apply else None
        if apply and shutil.disk_usage(Path(archive.DB_PATH).parent).free < sum(
                z.getinfo(n).file_size for n in seen) + 1024**3:
            raise RuntimeError("Insufficient free space")
        previous = None
        for cid, sid, fingerprint, rec in plan.values():
            mid, fid = rec['message_source_id'], rec['provider_file_id']
            data = z.read(fid + '.dat')
            digest = hashlib.sha256(data).hexdigest()
            mime, ext = wp.sniff_mime_and_ext(data[:64], rec.get('filename') or fid, rec.get('mime_type') or '')
            if previous != cid:
                db.commit()
                db.execute("BEGIN IMMEDIATE" if apply else "BEGIN")
                row = db.execute("""SELECT raw_json FROM tenant_conversations WHERE workspace_id=?
                    AND id=? AND source_id=? AND platform='chatgpt'""", (ws, cid, sid)).fetchone()
                if not row or hashlib.sha256(row[0].encode()).digest() != fingerprint:
                    raise RuntimeError("Source changed")
                ordinals = dict(db.execute("""SELECT source_id,ordinal FROM tenant_messages
                    WHERE workspace_id=? AND conversation_id=?""", (ws, cid)))
                previous = cid
            rows = db.execute("""SELECT id,status,sha256,blob_path,expected_byte_size FROM work_package_attachments
                WHERE workspace_id=? AND conversation_id=? AND message_source_id=? AND provider_file_id=?""",
                              (ws, cid, mid, fid)).fetchall()
            if len(rows) == 1 and rows[0]['sha256'] == digest and rows[0]['blob_path']:
                if hashlib.sha256(Path(rows[0]['blob_path']).read_bytes()).hexdigest() != digest:
                    raise RuntimeError("Stored bytes differ")
                stats['verified_existing'] += 1
                continue
            if rows and (len(rows) != 1 or rows[0]['status'] != 'reference_only_missing'
                         or rows[0]['sha256'] or rows[0]['blob_path']
                         or rows[0]['expected_byte_size'] not in (None, len(data))):
                stats['preserved_conflict'] += 1
                continue
            stats['upgrade' if rows else 'insert'] += 1
            if not apply:
                continue
            sha, path, size = wp._store_blob_bytes(ws, data, ext, quota_state=quota)
            if sha != digest or hashlib.sha256(Path(path).read_bytes()).hexdigest() != digest:
                raise RuntimeError("Blob verification failed")
            # Preserve existing extracts, and make restored plain text searchable.
            # No heavy document parsers run during bulk recovery.
            text = wp._extract_text_for_attachment(data, rec.get('filename') or fid, mime,
                                                    allow_heavy_docs=False) or None
            if rows:
                db.execute("""UPDATE work_package_attachments SET extracted_text=coalesce(nullif(extracted_text,''),?),status='recovered_bytes',
                    sha256=?,blob_path=?,byte_size=?,mime_type=?,updated_at=? WHERE workspace_id=? AND id=?""",
                           (text, sha, path, size, mime, wp._now(), ws, rows[0]['id']))
            else:
                rec.update(extracted_text=text, message_ordinal=ordinals.get(mid, -1), sha256=sha, blob_path=path,
                           byte_size=size, mime_type=mime, status='recovered_bytes')
                if wp.upsert_attachment(db, ws, cid, rec)['action'] != 'inserted':
                    raise RuntimeError("Unexpected update")
        db.commit()
    return dict(stats, applied=apply)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('bundle', type=Path)
    parser.add_argument('links', type=Path)
    parser.add_argument('--apply', action='store_true')
    print(json.dumps(recover(**vars(parser.parse_args()))))
