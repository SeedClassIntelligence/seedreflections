"""User-authorized local AI-work connectors with incremental synchronization."""
from __future__ import annotations

import hashlib, json, os, sqlite3, uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from archive_store import DB_PATH, import_json
from document_ingest import import_document_path
from cli.cli_anything.seedreflections.core.source_formats import (
    conversation_message_count, eligible_file, iter_conversations_from_file,
    provider_catalog as shared_provider_catalog,
)

ARCHIVE_SUFFIXES={".json",".jsonl"}
DOCUMENT_SUFFIXES={".pdf",".docx",".xlsx",".xlsm",".html",".htm",".rtf",".txt",".md",".csv",".tsv",".log",".xml",".zip"}
SUPPORTED_SUFFIXES=ARCHIVE_SUFFIXES | DOCUMENT_SUFFIXES
MAX_CONVERSATION_FILE_BYTES=2*1024*1024*1024
MAX_DOCUMENT_FILE_BYTES=250*1024*1024
ADAPTER_OPERATIONS=("discover","authorize","enumerate","preview","import","sync","reconcile","disconnect","health")
BRIDGE_NAME="SeedBridge"
BRIDGE_VERSION="1.0"
PROVIDERS=shared_provider_catalog()

def bridge_manifest(workspace_id="local"):
    """Describe the installed bridge without implying unsupported cloud access."""
    connected=list_connectors(workspace_id)
    discovered=discover()
    return {
        "name":BRIDGE_NAME,"version":BRIDGE_VERSION,"mode":"local_desktop",
        "status":"ready","read_only":True,"consent_required":True,
        "operations":list(ADAPTER_OPERATIONS),"adapters":adapter_catalog(),
        "discovered":discovered,"connectors":connected,
        "capabilities":{
            "local_discovery":True,"preview_before_import":True,
            "incremental_sync":True,"content_hash_deduplication":True,
            "source_mutation":False,"cloud_history_bypass":False,
        },
    }

def _now(): return datetime.now(timezone.utc).replace(microsecond=0).isoformat()

def _file_sha256(path):
    digest=hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda:stream.read(1024*1024),b""): digest.update(block)
    return digest.hexdigest()

def _file_limit(path,provider):
    return MAX_CONVERSATION_FILE_BYTES if path.suffix.lower()==".json" and eligible_file(path,provider) else MAX_DOCUMENT_FILE_BYTES

@contextmanager
def _connect():
    DB_PATH.parent.mkdir(parents=True,exist_ok=True)
    db=sqlite3.connect(DB_PATH,timeout=30)
    db.row_factory=sqlite3.Row
    db.execute("PRAGMA journal_mode=WAL")
    try:
        yield db
        db.commit()
    finally:
        db.close()

def initialize():
    with _connect() as db:
        db.executescript("""
        CREATE TABLE IF NOT EXISTS source_connectors(
          id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, provider TEXT NOT NULL,
          root_path TEXT NOT NULL, auto_sync INTEGER NOT NULL DEFAULT 1,
          status TEXT NOT NULL, last_sync_at TEXT, last_error TEXT,
          created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
          UNIQUE(workspace_id,provider,root_path));
        CREATE TABLE IF NOT EXISTS source_connector_files(
          connector_id TEXT NOT NULL, relative_path TEXT NOT NULL, sha256 TEXT NOT NULL,
          byte_count INTEGER NOT NULL, modified_ns INTEGER NOT NULL, synced_at TEXT NOT NULL,
          PRIMARY KEY(connector_id,relative_path));
        CREATE TABLE IF NOT EXISTS source_connector_previews(
          id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, provider TEXT NOT NULL,
          root_path TEXT NOT NULL, manifest_json TEXT NOT NULL,
          created_at TEXT NOT NULL, expires_at TEXT NOT NULL);
        """)
        columns={row[1] for row in db.execute("PRAGMA table_info(source_connectors)")}
        if "scope_json" not in columns: db.execute("ALTER TABLE source_connectors ADD COLUMN scope_json TEXT NOT NULL DEFAULT '{\"mode\":\"all\",\"paths\":[]}'")

def adapter_catalog():
    return [{"provider":provider,"name":definition["name"],"transport":"local_filesystem",
        "operations":list(ADAPTER_OPERATIONS),"formats":[suffix.lstrip(".") for suffix in sorted(SUPPORTED_SUFFIXES)],"read_only":True,
        "conversation_formats":["json","jsonl"]+(["md"] if provider=="aider" else []),
        "canonical_contract_version":"1.0",
        "availability":"format_supported" if provider in {"antigravity","codex","claude_code","gemini_cli","opencode","jan","exports","aider","open_webui","folder"} else "requires_sample_validation"}
        for provider,definition in PROVIDERS.items()]

def discover():
    """Report where each tool usually keeps its history and whether that folder exists on this computer."""
    found=[]
    for provider,definition in PROVIDERS.items():
        if not definition["paths"]: continue
        paths=[]; checked=[]
        candidates=list(definition["paths"])
        if provider=="claude_code" and os.environ.get("CLAUDE_CONFIG_DIR"): candidates.insert(0,Path(os.environ["CLAUDE_CONFIG_DIR"])/"projects")
        for candidate in candidates:
            try:
                if not candidate.is_absolute(): continue          # an unset variable leaves a relative stub; never look in the working folder
                exists=candidate.is_dir()
                checked.append({"path":str(candidate),"exists":exists})
                if exists: paths.append(str(candidate.resolve()))
            except OSError: pass
        found.append({"provider":provider,"name":definition["name"],"detected":bool(paths),"paths":paths,"checked":checked})
    return found

def list_connectors(workspace_id="local"):
    initialize()
    with _connect() as db: rows=db.execute("SELECT * FROM source_connectors WHERE workspace_id=? ORDER BY created_at",(workspace_id,)).fetchall()
    result=[]
    for row in rows:
        item={**dict(row),"auto_sync":bool(row["auto_sync"])}
        item["scope"]=json.loads(item.pop("scope_json") or '{"mode":"all","paths":[]}')
        result.append(item)
    return result

def add_connector(provider,root_path,auto_sync=True,workspace_id="local",scope=None):
    initialize()
    if provider not in PROVIDERS: raise ValueError("Unsupported connector provider")
    root=Path(str(root_path or "")).expanduser().resolve()
    if not root.is_dir(): raise ValueError("The selected source folder does not exist")
    if root==Path(root.anchor) or root==Path.home().resolve(): raise ValueError("Choose the specific AI application data folder, not an entire drive or home folder")
    connector_id=uuid.uuid4().hex; now=_now(); scope=scope or {"mode":"all","paths":[]}; encoded_scope=json.dumps(scope,sort_keys=True)
    with _connect() as db:
        prior=db.execute("SELECT id FROM source_connectors WHERE workspace_id=? AND provider=? AND root_path=?",(workspace_id,provider,str(root))).fetchone()
        if prior: connector_id=prior["id"]; db.execute("UPDATE source_connectors SET auto_sync=?,scope_json=?,status='connected',last_error=NULL,updated_at=? WHERE id=?",(int(bool(auto_sync)),encoded_scope,now,connector_id))
        else: db.execute("""INSERT INTO source_connectors
          (id,workspace_id,provider,root_path,auto_sync,status,last_sync_at,last_error,created_at,updated_at,scope_json)
          VALUES(?,?,?,?,?,?,?,?,?,?,?)""",(connector_id,workspace_id,provider,str(root),int(bool(auto_sync)),"connected",None,None,now,now,encoded_scope))
    return next(item for item in list_connectors(workspace_id) if item["id"]==connector_id)

def remove_connector(connector_id,workspace_id="local"):
    initialize()
    with _connect() as db:
        changed=db.execute("DELETE FROM source_connectors WHERE id=? AND workspace_id=?",(connector_id,workspace_id)).rowcount
        db.execute("DELETE FROM source_connector_files WHERE connector_id=?",(connector_id,))
    if not changed: raise KeyError("Connector not found")
    return {"status":"disconnected"}

def _candidate_files(root,provider="folder"):
    files=[]
    for path in root.rglob("*"):
        if path.is_file() and (eligible_file(path,provider) or path.suffix.lower() in DOCUMENT_SUFFIXES):
            try: inside=root in path.resolve().parents
            except OSError: inside=False
            if not inside: continue   # a link that points outside the chosen folder is never read
            files.append(path)
            if len(files)>10000: raise ValueError("This folder has more than 10,000 supported files; choose a narrower source folder")
    return files

def preview_source(provider,root_path,workspace_id="local"):
    if provider not in PROVIDERS: raise ValueError("Unsupported connector provider")
    root=Path(str(root_path or "")).expanduser().resolve()
    if not root.is_dir(): raise ValueError("The selected source folder does not exist")
    if root==Path(root.anchor) or root==Path.home().resolve(): raise ValueError("Choose the specific AI application data folder, not an entire drive or home folder")
    items=[]; total_bytes=0; unreadable=[]; unreadable_reasons={}
    for path in _candidate_files(root,provider):
        try:
            stat=path.stat(); relative=path.relative_to(root).as_posix(); total_bytes+=stat.st_size
            if stat.st_size>_file_limit(path,provider):
                unreadable.append(relative); unreadable_reasons[relative]="File exceeds the configured size limit"; continue
            title=path.stem; conversation_count=1; message_count=None
            if eligible_file(path,provider):
                conversation_count=0; message_count=0
                for item in iter_conversations_from_file(path,root,provider):
                    if conversation_count==0: title=str(item.get("title") or path.stem)
                    conversation_count+=1
                    counted=conversation_message_count(item)
                    message_count=None if counted is None or message_count is None else message_count+counted
                if not conversation_count:
                    unreadable.append(relative); unreadable_reasons[relative]="No readable conversations found"; continue
            else:
                conversation_count=1
            items.append({"path":relative,"title":title,"format":path.suffix.lower().lstrip("."),"byte_count":stat.st_size,
                "modified_at":datetime.fromtimestamp(stat.st_mtime,timezone.utc).isoformat(),"conversation_count":conversation_count,
                "message_count":message_count,"sha256":_file_sha256(path)})
        except Exception as exc:
            relative=str(path.relative_to(root)); unreadable.append(relative); unreadable_reasons[relative]=str(exc)
    preview_id=uuid.uuid4().hex; created=datetime.now(timezone.utc); expires=created.timestamp()+1800
    manifest={"items":items,"unreadable":unreadable,"unreadable_reasons":unreadable_reasons,"total_bytes":total_bytes}
    initialize()
    with _connect() as db:
        db.execute("DELETE FROM source_connector_previews WHERE expires_at<?",(_now(),))
        db.execute("INSERT INTO source_connector_previews VALUES(?,?,?,?,?,?,?)",(preview_id,workspace_id,provider,str(root),json.dumps(manifest),created.replace(microsecond=0).isoformat(),datetime.fromtimestamp(expires,timezone.utc).replace(microsecond=0).isoformat()))
    return {"preview_id":preview_id,"provider":provider,"root_path":str(root),**manifest,"expires_in_seconds":1800}

def connect_preview(preview_id,selected_paths=None,include_new=True,auto_sync=True,workspace_id="local"):
    initialize()
    with _connect() as db: row=db.execute("SELECT * FROM source_connector_previews WHERE id=? AND workspace_id=? AND expires_at>=?",(preview_id,workspace_id,_now())).fetchone()
    if not row: raise KeyError("Source preview expired or was not found")
    manifest=json.loads(row["manifest_json"]); allowed={item["path"] for item in manifest["items"]}; selected=list(dict.fromkeys(selected_paths or []))
    if any(path not in allowed for path in selected): raise ValueError("Selection contains a file that was not in the source preview")
    root=Path(row["root_path"]); authorized=manifest["items"] if include_new else [item for item in manifest["items"] if item["path"] in selected]
    for item in authorized:
        candidate=(root/item["path"]).resolve()
        if root not in candidate.parents or not candidate.is_file(): raise ValueError("A previewed source item is no longer available; review the source again")
        if _file_sha256(candidate)!=item["sha256"]: raise ValueError("Source content changed after preview; review it again before importing")
    scope={"mode":"all" if include_new else "selected","paths":selected}
    connector=add_connector(row["provider"],row["root_path"],auto_sync,workspace_id,scope)
    return {"connector":connector,"sync":sync_connector(connector["id"],workspace_id)}

def sync_connector(connector_id,workspace_id="local"):
    initialize()
    with _connect() as db: row=db.execute("SELECT * FROM source_connectors WHERE id=? AND workspace_id=?",(connector_id,workspace_id)).fetchone()
    if not row: raise KeyError("Connector not found")
    root=Path(row["root_path"]); provider=row["provider"]; scope=json.loads(row["scope_json"] or '{"mode":"all","paths":[]}')
    if not root.is_dir(): raise ValueError("Connected source folder is unavailable")
    scanned=changed=conversations=messages=skipped=0; errors=[]; reconciliation={"added":0,"updated":0,"unchanged":0}
    files=_candidate_files(root,provider)
    if scope.get("mode")=="selected":
        selected=set(scope.get("paths") or []); files=[path for path in files if path.relative_to(root).as_posix() in selected]
    for path in files:
        scanned+=1
        try:
            stat=path.stat()
            if stat.st_size>_file_limit(path,provider): skipped+=1; continue
            relative=path.relative_to(root).as_posix()
            digest=_file_sha256(path)
            with _connect() as db: prior=db.execute("SELECT sha256 FROM source_connector_files WHERE connector_id=? AND relative_path=?",(connector_id,relative)).fetchone()
            if prior and prior["sha256"]==digest: continue
            if eligible_file(path,provider):
                batch=[]; batch_bytes=0; imported=0; message_total=0; totals={"added":0,"updated":0,"unchanged":0}
                def flush_batch():
                    nonlocal batch,batch_bytes,imported,message_total
                    if not batch: return
                    outcome=import_json(json.dumps(batch,ensure_ascii=False),f"{provider}-{path.stem}.json")
                    imported+=len(outcome.get("conversations") or [])
                    message_total+=int(outcome.get("message_count") or 0)
                    for key in totals: totals[key]+=int(outcome.get("reconciliation",{}).get(key,0) or 0)
                    batch=[]; batch_bytes=0
                for record in iter_conversations_from_file(path,root,provider):
                    item_bytes=len(json.dumps(record,ensure_ascii=False).encode("utf-8"))
                    if batch and (len(batch)>=50 or batch_bytes+item_bytes>2*1024*1024): flush_batch()
                    batch.append(record)
                    batch_bytes+=item_bytes
                flush_batch()
                if not imported: skipped+=1; continue
                if _file_sha256(path)!=digest: raise ValueError("Source changed during sync; retry after it settles")
                result={"message_count":message_total,"reconciliation":totals}
                result_conversations=imported
            else:
                result=import_document_path(path,path.name)
                result_conversations=len(result.get("conversations",[]))
            changed+=1; conversations+=result_conversations; messages+=int(result.get("message_count",result.get("messages",0)) or 0)
            for outcome in reconciliation: reconciliation[outcome]+=int(result.get("reconciliation",{}).get(outcome,0) or 0)
            with _connect() as db: db.execute("INSERT OR REPLACE INTO source_connector_files VALUES(?,?,?,?,?,?)",(connector_id,relative,digest,stat.st_size,stat.st_mtime_ns,_now()))
        except Exception as exc:
            skipped+=1
            if len(errors)<20:
                err_entry={"file":str(path.relative_to(root)),"error":str(exc)}
                if getattr(exc,"members",None): err_entry["failed_members"]=list(exc.members)
                errors.append(err_entry)
    now=_now(); status="attention" if errors else "synced"
    with _connect() as db: db.execute("UPDATE source_connectors SET status=?,last_sync_at=?,last_error=?,updated_at=? WHERE id=? AND workspace_id=?",(status,now,json.dumps(errors) if errors else None,now,connector_id,workspace_id))
    return {"connector_id":connector_id,"status":status,"files_scanned":scanned,"files_changed":changed,"files_skipped":skipped,
        "conversations":conversations,"messages":messages,"reconciliation":reconciliation,"errors":errors,"synced_at":now}

def connector_health(connector_id,workspace_id="local"):
    connector=next((item for item in list_connectors(workspace_id) if item["id"]==connector_id),None)
    if not connector: raise KeyError("Connector not found")
    root=Path(connector["root_path"]); available=root.is_dir()
    with _connect() as db:
        tracked=db.execute("SELECT COUNT(*) FROM source_connector_files WHERE connector_id=?",(connector_id,)).fetchone()[0]
    return {"connector_id":connector_id,"healthy":available and connector["status"]!="attention",
        "source_available":available,"status":connector["status"],"last_sync_at":connector["last_sync_at"],
        "tracked_files":tracked,"last_error":connector["last_error"]}

def sync_automatic(workspace_id="local"):
    results=[]
    for item in list_connectors(workspace_id):
        if item["auto_sync"]:
            try: results.append(sync_connector(item["id"],workspace_id))
            except Exception as exc: results.append({"connector_id":item["id"],"status":"error","error":str(exc)})
    return results
