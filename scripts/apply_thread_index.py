"""Copy only verified thread paths to one workspace. Dry run unless --apply is set."""
import argparse
import json
import sqlite3
from contextlib import closing
from pathlib import Path


def install(live, rebuilt, workspace=None, apply=False):
    if live.resolve() == rebuilt.resolve():
        raise ValueError("Two different databases required")
    mode = "rw" if apply else "ro"
    with closing(sqlite3.connect(live.resolve().as_uri()+"?mode="+mode, uri=True,timeout=15)) as db:
        db.execute("ATTACH DATABASE ? AS rebuilt", (rebuilt.resolve().as_uri()+"?mode=ro",))
        if db.execute("PRAGMA rebuilt.quick_check").fetchall() != [("ok",)]:
            raise RuntimeError("Rebuilt archive integrity check failed")
        if not workspace:
            scopes = db.execute("SELECT DISTINCT workspace_id FROM main.tenant_conversations LIMIT 2").fetchall()
            if len(scopes) != 1:
                raise ValueError("Explicit workspace required")
            workspace = scopes[0][0]
        if workspace == "local":
            raise ValueError("Hosted archive required")
        args = (workspace,)
        with db:
            # A large archive can take minutes to compare. Let other writers proceed.
            # WAL refuses the eventual insert if the read snapshot has become stale.
            db.execute("BEGIN")
            # Verify the exact inputs that the branch ordinals and recovered variants depend on.
            for table,keys in (("tenant_conversations",["id","source_id","platform","raw_json"]),
                               ("tenant_messages",["id","conversation_id","ordinal","source_id","role","content","parent_source_id"])):
                n = db.execute(f"SELECT count(*) FROM main.{table} WHERE workspace_id=?",args).fetchone()[0]
                expected = db.execute(f"SELECT count(*) FROM rebuilt.{table} WHERE workspace_id=?",args).fetchone()[0]
                mismatch = " OR ".join(f"a.{k} IS NOT b.{k}" for k in keys)
                if not n or n != expected or db.execute(f"""SELECT 1 FROM main.{table} a
                    LEFT JOIN rebuilt.{table} b ON a.id=b.id AND a.workspace_id=b.workspace_id
                    WHERE a.workspace_id=? AND ({mismatch}) LIMIT 1""",args).fetchone():
                    raise RuntimeError("Source changed since rehearsal. Rehearse again.")
            count = db.execute("SELECT count(*) FROM rebuilt.thread_paths WHERE workspace_id=?",args).fetchone()[0]
            invalid = db.execute("""SELECT 1 FROM rebuilt.thread_paths p LEFT JOIN main.tenant_conversations c
                ON c.id=p.conversation_id AND p.workspace_id=c.workspace_id
                WHERE p.workspace_id=? AND (c.id IS NULL OR NOT json_valid(p.graph)
                    OR json_extract(p.graph,'$.bad') IS NOT 0) LIMIT 1""",args).fetchone()
            if invalid or not count:
                raise RuntimeError("Invalid or empty recovery")
            if db.execute("""SELECT 1 FROM main.thread_paths a JOIN rebuilt.thread_paths b
                    USING(workspace_id,conversation_id) WHERE a.workspace_id=? AND a.graph<>b.graph LIMIT 1""",
                    args).fetchone():
                raise RuntimeError("An existing path differs. No replacement allowed.")
            pending = db.execute("""SELECT count(*) FROM rebuilt.thread_paths b
                    WHERE workspace_id=? AND NOT EXISTS (SELECT 1 FROM main.thread_paths a
                    WHERE a.workspace_id=b.workspace_id AND a.conversation_id=b.conversation_id)""",args).fetchone()[0]
            if apply and pending:
                written = db.execute("""INSERT INTO main.thread_paths(workspace_id,conversation_id,graph)
                    SELECT workspace_id,conversation_id,graph FROM rebuilt.thread_paths b
                    WHERE workspace_id=? AND NOT EXISTS (SELECT 1 FROM main.thread_paths a
                    WHERE a.workspace_id=b.workspace_id AND a.conversation_id=b.conversation_id)""",args).rowcount
                if written != pending:
                    raise RuntimeError("Incomplete insert")
        return dict(verified=count, pending_before=pending, inserted=pending if apply else 0)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("live", type=Path)
    parser.add_argument("rebuilt", type=Path)
    parser.add_argument("--workspace")
    parser.add_argument("--apply", action="store_true")
    print(json.dumps(install(**vars(parser.parse_args()))))
