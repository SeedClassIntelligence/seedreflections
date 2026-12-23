"""Plan recovery from a ChatGPT export without reimporting or modifying its conversations.

Input lines: SHA256 link_id(conversation, message, file), space, expected bytes
(0 if unknown). Use a private list from one workspace. No fuzzy name matches.
Optional --output creates a new directory for restore_matched_assets.py.
"""
from collections import Counter
import argparse
import json
from pathlib import Path
import re
import sys
from zipfile import ZipFile


def inventory(database, workspace):
    """Emit only hashed exact source links and expected byte counts."""
    from contextlib import closing
    import hashlib
    import sqlite3
    if not workspace or workspace == "local":
        raise ValueError("Specify a hosted workspace")
    with closing(sqlite3.connect(database.resolve().as_uri()+"?mode=ro", uri=True)) as db:
        for sid, mid, fid, size in db.execute("""
            SELECT t.source_id, a.message_source_id, a.provider_file_id, a.expected_byte_size
            FROM work_package_attachments a JOIN tenant_conversations t
            ON a.conversation_id=t.id AND a.workspace_id=t.workspace_id
            WHERE a.workspace_id=? AND a.status='reference_only_missing'
              AND a.source_origin='export_json' AND t.platform='chatgpt'
              AND a.provider_file_id GLOB 'file[-_]*'""",(workspace,)):
            if sid and mid and fid:
                identity = json.dumps([sid,mid,fid],separators=(',',':')).encode()
                yield hashlib.sha256(identity).hexdigest(), size or 0


def prepare(source, manifest, output=None):
    from scripts.restore_matched_assets import link_id, wp
    expected = {}
    blocked = set()
    stats = Counter()
    for line in manifest.read_text().splitlines():
        key, size = line.split()
        if not re.fullmatch('[a-f0-9]{64}', key) or not size.isdecimal():
            raise ValueError('Invalid recovery manifest')
        if key in expected:
            blocked.add(key)
        expected[key] = int(size)
        stats['references'] += 1
    stats['duplicate_rows'] = stats['references'] - len(expected)
    plan = {}
    with ZipFile(source) as z:
        names = z.namelist()
        if len(set(names)) != len(names):
            raise ValueError('Duplicate ZIP members')
        assets = wp._build_chatgpt_asset_lookup(names)
        for name in names:
            if not wp._is_chatgpt_conv_shard(name):
                continue
            if z.getinfo(name).file_size > 512 * 1024**2:
                raise ValueError('Shard exceeds recovery memory limit')
            for conv in json.loads(z.read(name).decode('utf-8-sig')):
                if not isinstance(conv, dict) or not isinstance(conv.get('mapping'), dict):
                    continue
                stats['conversations'] += 1
                for r in wp._extract_chatgpt_attachments(conv, []):
                    sid, mid, fid = (r.get(k) for k in ('conversation_source_id','message_source_id','provider_file_id'))
                    if not sid or not mid or not re.fullmatch('file[-_][a-zA-Z0-9_-]+',fid or ''):
                        continue
                    key = link_id(sid, mid, fid)
                    if key not in expected:
                        continue
                    member = assets.get(fid)
                    if key in plan or not member or Path(member).name != fid + '.dat':
                        blocked.add(key)
                        continue
                    size = z.getinfo(member).file_size
                    if not 0 < size <= 100*1024**2 or expected[key] not in (0,size) or r.get('expected_byte_size') not in (None,size):
                        blocked.add(key)
                        continue
                    plan[key] = member
        plan = {k:v for k,v in plan.items() if k not in blocked}
        members = sorted(set(plan.values()))
        stats.update(matches=len(plan), unresolved=stats['references']-len(plan), files=len(members),
                     bytes=sum(z.getinfo(m).file_size for m in members))
        if output and plan:
            output.mkdir(mode=0o700, exist_ok=False)
            with ZipFile(output/'files.zip','x') as out:
                for m in members:
                    out.writestr(Path(m).name,z.read(m))
            with ZipFile(output/'files.zip') as check:
                if check.testzip() is not None:
                    raise ValueError('Bundle verification failed')
            (output/'links').write_text('\n'.join(sorted(plan))+'\n')
        else:
            # Read every selected member through EOF for CRC verification.
            for m in members:
                with z.open(m) as f:
                    while f.read(1024*1024):
                        pass
    return dict(stats)


if __name__ == '__main__':
    import os
    import tempfile
    parser = argparse.ArgumentParser(description=__doc__)
    if sys.argv[1:2] == ['--inventory']:
        parser.add_argument('--inventory', type=Path, required=True)
        parser.add_argument('--workspace', required=True)
        options = parser.parse_args()
        for key, size in inventory(options.inventory, options.workspace):
            print(key, size)
        raise SystemExit(0)
    parser.add_argument('source',type=Path)
    parser.add_argument('manifest',type=Path)
    parser.add_argument('--output',type=Path)
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
    with tempfile.TemporaryDirectory() as scratch:
        os.environ['SEED_REFLECTIONS_DATA_DIR'] = scratch
        print(json.dumps(prepare(**vars(parser.parse_args()))))
