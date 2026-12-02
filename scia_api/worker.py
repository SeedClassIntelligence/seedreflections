"""Durable background worker for async archive imports and two-pass extraction.

Runs heavy archive normalization, Pass-1 transparent rule detection, optional
Pass-2 span-verified LLM candidate extraction (quarantining ungrounded quotes),
and bounded relationship indexing off the HTTP request thread while streaming
progress events onto WorkspaceEventBus.
"""
from __future__ import annotations

import json
import uuid
from concurrent.futures import Future, ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

import archive_store as _legacy_parsers
from scia_api.event_bus import WorkspaceEventBus
from scia_store import UnifiedArchiveRepository


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def normalize_export_bytes(raw_bytes: bytes, filename: str = "export.json") -> tuple[str, list[dict[str, Any]]]:
    """Normalize ChatGPT, Claude, Gemini, or generic conversation JSON into canonical dicts."""
    payload = json.loads(raw_bytes.decode("utf-8"))
    raw_items: list[Any]
    if isinstance(payload, list):
        raw_items = payload
    elif isinstance(payload, dict):
        if isinstance(payload.get("conversations"), list):
            raw_items = payload["conversations"]
        elif isinstance(payload.get("conversation"), dict):
            raw_items = [payload["conversation"]]
        else:
            raw_items = [payload]
    else:
        raise ValueError("Unsupported JSON archive root; expected list or object")

    platform = _legacy_parsers._platform(raw_items, filename)
    normalized: list[dict[str, Any]] = []
    for idx, item in enumerate(raw_items):
        if not isinstance(item, dict):
            normalized.append({"title": f"Unreadable item {idx + 1}", "platform": platform or "unknown", "messages": []})
            continue
        source_id = _legacy_parsers._source_id(item, idx)
        title = str(item.get("title") or item.get("name") or item.get("subject") or f"Conversation {idx + 1}")
        msgs = _legacy_parsers._messages(item, source_id)
        item_platform = str(item.get("platform") or platform or "generic")
        normalized.append({
            "id": source_id,
            "title": title,
            "platform": item_platform,
            "created_at": _legacy_parsers._timestamp(item.get("create_time") or item.get("created_at")),
            "updated_at": _legacy_parsers._timestamp(item.get("update_time") or item.get("updated_at")),
            "messages": msgs,
        })
    return platform or "generic", normalized


class BackgroundJobWorker:
    """Thread-pool worker persisting job state in UnifiedArchiveRepository + SSE events."""

    def __init__(self, repo: UnifiedArchiveRepository, event_bus: WorkspaceEventBus, max_workers: int = 2):
        self.repo = repo
        self.event_bus = event_bus
        self._pool = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="scia-worker")

    def shutdown(self) -> None:
        self._pool.shutdown(wait=True, cancel_futures=False)

    def create_import_job(self, workspace_id: str, filename: str, source_kind: str = "upload") -> str:
        job_id = uuid.uuid4().hex
        now = _now()
        with self.repo.db.connect() as conn:
            conn.execute(
                """INSERT INTO import_jobs(
                       id, workspace_id, filename, source_kind, status, stage, progress,
                       total_items, processed_items, failed_items, created_at, updated_at
                   ) VALUES(?, ?, ?, ?, 'queued', 'received', 5, 0, 0, 0, ?, ?)""",
                (job_id, workspace_id, Path(filename).name, source_kind, now, now),
            )
        self.event_bus.publish(workspace_id, "import.queued", {"job_id": job_id, "filename": Path(filename).name})
        return job_id

    def get_import_job(self, workspace_id: str, job_id: str) -> dict[str, Any] | None:
        with self.repo.db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM import_jobs WHERE workspace_id = ? AND id = ?",
                (workspace_id, job_id),
            ).fetchone()
        if not row:
            return None
        out = dict(row)
        out["result"] = json.loads(out.pop("result_json") or "null")
        return out

    def list_import_jobs(self, workspace_id: str, limit: int = 25) -> list[dict[str, Any]]:
        with self.repo.db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM import_jobs WHERE workspace_id = ? ORDER BY created_at DESC LIMIT ?",
                (workspace_id, max(1, min(int(limit), 100))),
            ).fetchall()
        items = []
        for row in rows:
            item = dict(row)
            item["result"] = json.loads(item.pop("result_json") or "null")
            items.append(item)
        return items

    def _update_import_job(self, workspace_id: str, job_id: str, **fields: Any) -> None:
        cols, vals = [], []
        for key in ("status", "stage", "progress", "total_items", "processed_items", "failed_items", "error"):
            if key in fields and fields[key] is not None:
                cols.append(f"{key} = ?")
                vals.append(fields[key])
        if "result" in fields and fields["result"] is not None:
            cols.append("result_json = ?")
            vals.append(json.dumps(fields["result"], ensure_ascii=False))
        cols.append("updated_at = ?")
        vals.append(_now())
        vals.extend([workspace_id, job_id])
        with self.repo.db.connect() as conn:
            conn.execute(f"UPDATE import_jobs SET {', '.join(cols)} WHERE workspace_id = ? AND id = ?", vals)

    def submit_import_json(self, workspace_id: str, raw_bytes: bytes, filename: str = "export.json") -> tuple[str, Future]:
        job_id = self.create_import_job(workspace_id, filename)
        future = self._pool.submit(self._run_import_json, workspace_id, job_id, raw_bytes, filename)
        return job_id, future

    def _run_import_json(self, workspace_id: str, job_id: str, raw_bytes: bytes, filename: str) -> dict[str, Any]:
        try:
            self._update_import_job(workspace_id, job_id, status="running", stage="normalizing", progress=25)
            self.event_bus.publish(workspace_id, "import.progress", {"job_id": job_id, "stage": "normalizing", "progress": 25})
            platform, conversations = normalize_export_bytes(raw_bytes, filename)
            self._update_import_job(
                workspace_id, job_id, stage="indexing", progress=60, total_items=len(conversations)
            )
            self.event_bus.publish(workspace_id, "import.progress", {"job_id": job_id, "stage": "indexing", "progress": 60, "total": len(conversations)})
            result = self.repo.import_conversations(
                workspace_id, conversations, filename=filename, platform=platform, raw_bytes=raw_bytes
            )
            cov = result["coverage"]
            self._update_import_job(
                workspace_id, job_id,
                status="completed", stage="complete", progress=100,
                total_items=cov["detected"], processed_items=cov["processed"], failed_items=cov["unreadable_count"],
                result=result,
            )
            self.event_bus.publish(workspace_id, "import.completed", {"job_id": job_id, "coverage": cov, "import_id": result["import_id"]})
            return result
        except Exception as exc:
            self._update_import_job(workspace_id, job_id, status="failed", stage="failed", progress=100, error=str(exc))
            self.event_bus.publish(workspace_id, "import.failed", {"job_id": job_id, "error": str(exc)})
            raise

    def run_two_pass_analysis(
        self,
        workspace_id: str,
        *,
        pass2_extractor: Callable[[dict[str, Any]], list[dict[str, Any]]] | None = None,
    ) -> dict[str, Any]:
        """Run Pass-1 rule detection + optional Pass-2 verbatim-span-verified extraction."""
        convs = self.repo.list_conversations(workspace_id, limit=2000)
        job_id = uuid.uuid4().hex
        now = _now()
        with self.repo.db.connect() as conn:
            conn.execute(
                "INSERT INTO analysis_jobs(id, workspace_id, status, total, created_at, updated_at) VALUES(?, ?, 'running', ?, ?, ?)",
                (job_id, workspace_id, len(convs), now, now),
            )
        self.event_bus.publish(workspace_id, "analysis.started", {"job_id": job_id, "total": len(convs)})

        pass1_created = 0
        pass2_accepted = 0
        pass2_quarantined = 0

        for idx, summary in enumerate(convs, 1):
            res = self.repo.analyze_conversation(workspace_id, summary["id"])
            pass1_created += res["created"]
            if pass2_extractor is not None:
                full_conv = self.repo.get_conversation(workspace_id, summary["id"])
                if full_conv and full_conv["messages"]:
                    proposed = pass2_extractor(full_conv) or []
                    for item in proposed:
                        try:
                            self.repo.add_verified_candidate(
                                workspace_id,
                                summary["id"],
                                int(item["message_ordinal"]),
                                kind=str(item.get("kind") or "idea"),
                                title=str(item.get("title") or "Candidate"),
                                interpretation=str(item.get("interpretation") or ""),
                                exact_quote=str(item.get("exact_quote") or ""),
                                extraction_method="llm_span_verified",
                                rationale=str(item.get("rationale") or ""),
                            )
                            pass2_accepted += 1
                        except (KeyError, TypeError, ValueError):
                            # Any hallucinated or non-verbatim quote is strictly quarantined.
                            pass2_quarantined += 1
            if idx % 25 == 0 or idx == len(convs):
                self.event_bus.publish(workspace_id, "analysis.progress", {"job_id": job_id, "processed": idx, "total": len(convs)})

        links_created = self.repo.generate_relationships(workspace_id)
        with self.repo.db.connect() as conn:
            conn.execute(
                """UPDATE analysis_jobs
                   SET status = 'completed', processed = ?, candidates_created = ?, updated_at = ?
                   WHERE workspace_id = ? AND id = ?""",
                (len(convs), pass1_created + pass2_accepted, _now(), workspace_id, job_id),
            )
        summary_out = {
            "job_id": job_id,
            "processed": len(convs),
            "pass1_created": pass1_created,
            "pass2_accepted": pass2_accepted,
            "pass2_quarantined": pass2_quarantined,
            "links_created": links_created,
        }
        self.event_bus.publish(workspace_id, "analysis.completed", summary_out)
        return summary_out
