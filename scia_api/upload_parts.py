"""Durable, sequential upload with SHA-256 per part and an ordered manifest digest."""
import hashlib
import os
import shutil
import uuid
from pathlib import Path

from fastapi import HTTPException

import archive_store
import import_queue
import tenant_archive_store

PART = 4 * 1024 * 1024


def begin(ws, filename, size, manifest, available):
    name = Path(filename.replace("\\", "/")).name
    if not name or name in (".", "..") or "\x00" in name:
        raise HTTPException(400, "Invalid filename")
    (archive_store if ws == "local" else tenant_archive_store).initialize()
    import_queue.initialize()
    with archive_store._connect() as db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("""CREATE TABLE IF NOT EXISTS upload_parts(
            id TEXT PRIMARY KEY, workspace TEXT NOT NULL, filename TEXT NOT NULL,
            size INTEGER NOT NULL, manifest TEXT NOT NULL, received INTEGER DEFAULT 0,
            hashes TEXT DEFAULT '', job TEXT)""")
        row = db.execute("""SELECT id,received FROM upload_parts WHERE workspace=? AND
            filename=? AND size=? AND manifest=? AND job IS NULL""", (ws,name,size,manifest)).fetchone()
        if row:
            return dict(id=row[0],offset=row[1])
        reserved = db.execute("""SELECT coalesce(sum(received),0) FROM upload_parts
                                 WHERE workspace=? AND job IS NULL""",(ws,)).fetchone()[0]
        if size + reserved > available:
            raise HTTPException(413, "Insufficient storage. Resume a file already in progress.")
        key = uuid.uuid4().hex
        db.execute("INSERT INTO upload_parts(id,workspace,filename,size,manifest) VALUES(?,?,?,?,?)",
                   (key,ws,name,size,manifest))
        return dict(id=key,offset=0)


def accept(ws, key, offset, digest, body, available):
    if hashlib.sha256(body).hexdigest() != digest:
        raise HTTPException(422, "Chunk checksum mismatch")
    with archive_store._connect() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT * FROM upload_parts WHERE id=? AND workspace=?", (key,ws)).fetchone()
        if not row:
            raise HTTPException(404, "Unknown upload")
        if offset % PART or len(body) != min(PART, row["size"]-offset):
            raise HTTPException(400, "Incorrect chunk length or alignment")
        pos = offset // PART * 64
        if offset < row["received"] and row["hashes"][pos:pos+64] == digest:
            return dict(offset=row["received"],job_id=row["job"])
        if offset != row["received"] or row["job"]:
            raise HTTPException(409, "Upload offset mismatch")
        other = db.execute("""SELECT coalesce(sum(received),0) FROM upload_parts
                              WHERE workspace=? AND job IS NULL AND id<>?""", (ws,key)).fetchone()[0]
        root = import_queue.directory()
        if other + row["size"] > available or shutil.disk_usage(root).free < len(body)+256*1024**2:
            raise HTTPException(413, "Upload exceeds available storage")
        end = offset + len(body)
        hashes = row["hashes"] + digest
        final = end == row["size"]
        if final and hashlib.sha256(hashes.encode("ascii")).hexdigest() != row["manifest"]:
            raise HTTPException(422, "File manifest mismatch")
        path = root / ("part_" + key + Path(row["filename"]).suffix[:16])
        if path.is_symlink() or (offset and (not path.is_file() or path.stat().st_size < offset)):
            raise HTTPException(409, "Staging file unavailable")
        job = None
        with path.open("r+b" if path.exists() else "xb") as out:
            out.seek(offset)
            out.write(body)
            out.flush()
            os.fsync(out.fileno())
        if final:
            if path.stat().st_size != end:
                raise HTTPException(409, "Staged size mismatch")
            job = uuid.uuid4().hex
            now = archive_store._now()
            values = (row["filename"],"queued","received",5,None,None,now,now)
            if ws == "local":
                db.execute("INSERT INTO import_jobs VALUES(?,?,?,?,?,?,?,?,?)",(job,*values))
            else:
                db.execute("INSERT INTO tenant_import_jobs VALUES(?,?,?,?,?,?,?,?,?,?)",(job,ws,*values))
            db.execute("INSERT INTO staged_imports VALUES(?,?,?,?,?,0)",(job,ws,row["filename"],path.name,end))
        db.execute("UPDATE upload_parts SET received=?,hashes=?,job=? WHERE id=?", (end,hashes,job,key))
        return dict(offset=end,job_id=job)
