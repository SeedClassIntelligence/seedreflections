"""Unified outbound-polling Local Companion Worker for SeedReflections.

Polls SeedReflections over HTTPS (or loopback in local mode) using a paired
device token (srdevice_*), claims queued jobs, dispatches to the requested
RuntimeAdapter (OpenCode, Goose, or test adapter), relays exact permission
cards back to the Workspace UI, waits for human Allow/Deny, and submits
quote-verified drafts back to SeedReflections.
"""
from __future__ import annotations

import argparse
import json
import os
import tempfile
import time
from pathlib import Path
from typing import Any, Callable

import httpx

from scia_runtime.base import PermissionPrompt, RuntimeAdapter, TaskRequest
from scia_runtime.goose_adapter import GooseAdapter
from scia_runtime.opencode_adapter import OpenCodeAdapter
from scia_runtime.profiles import validate_profile_and_scope
from scia_runtime.seed_coder import SeedCoderAdapter


class CompanionWorker:
    """Runner-agnostic outbound companion daemon."""

    def __init__(
        self,
        server_url: str,
        device_token: str,
        *,
        adapters: dict[str, RuntimeAdapter] | None = None,
        client: httpx.Client | None = None,
        poll_interval: float = 0.2,
        permission_timeout: float = 120.0,
        project_dir: Path | None = None,
        profile_id: str = "archive_analyst",
        model_provider: str = "ollama",
        model_id: str = "qwen2.5:7b",
        model_base_url: str = "http://127.0.0.1:11434/v1",
    ):
        self.server_url = server_url.rstrip("/")
        self.device_token = device_token
        self.adapters: dict[str, RuntimeAdapter] = adapters or {
            "seed_coder": SeedCoderAdapter(),
            "opencode": OpenCodeAdapter(binary=os.environ.get("SEED_OPENCODE_BIN", "opencode")),
            "goose": GooseAdapter(binary=os.environ.get("SEED_GOOSE_BIN", "goose")),
        }
        self._owns_client = client is None
        is_loopback = any(h in self.server_url.lower() for h in ("://127.0.0.1", "://localhost", "://[::1]"))
        self.client = client or httpx.Client(base_url=self.server_url, timeout=30.0, trust_env=not is_loopback)
        self.poll_interval = poll_interval
        self.permission_timeout = permission_timeout
        self.project_dir = project_dir
        self.profile_id = profile_id
        self.model_provider = model_provider
        self.model_id = model_id
        self.model_base_url = model_base_url

    def close(self) -> None:
        if self._owns_client:
            self.client.close()

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.device_token}"}

    def _request_and_wait_permission(
        self,
        job_id: str,
        prompt: PermissionPrompt,
        *,
        on_waiting: Callable[[dict[str, Any]], None] | None = None,
    ) -> bool:
        resp = self.client.post(
            f"/api/v2/companion/device/jobs/{job_id}/permission-request",
            headers=self._headers(),
            json={
                "request_id": prompt.request_id,
                "tool": prompt.tool,
                "target": prompt.target,
                "summary": prompt.summary,
            },
        )
        if resp.status_code != 200:
            raise RuntimeError(f"Permission request rejected ({resp.status_code}): {resp.text}")
        job_snapshot = resp.json()["job"]
        if on_waiting:
            on_waiting(job_snapshot)

        deadline = time.monotonic() + self.permission_timeout
        while time.monotonic() < deadline:
            poll = self.client.get(f"/api/v2/companion/device/jobs/{job_id}", headers=self._headers())
            if poll.status_code != 200:
                return False
            data = poll.json()
            state = data["job"]["state"]
            if state == "running":
                events = data.get("events") or []
                for ev in reversed(events):
                    if ev["kind"] == "permission_decision" and ev["payload"].get("request_id") == prompt.request_id:
                        return ev["payload"].get("behavior") == "allow"
                return False
            if state in {"cancelled", "failed", "expired", "completed"}:
                return False
            time.sleep(self.poll_interval)
        return False

    def poll_once(self, *, on_waiting_permission: Callable[[dict[str, Any]], None] | None = None) -> dict[str, Any] | None:
        """Check for one queued job, claim, execute via its adapter, and submit result."""
        nxt = self.client.get("/api/v2/companion/device/next", headers=self._headers())
        if nxt.status_code != 200:
            raise RuntimeError(f"Device poll failed ({nxt.status_code})")
        job = nxt.json().get("job")
        if not job:
            return None

        job_id = job["id"]
        claimed = self.client.post(f"/api/v2/companion/device/jobs/{job_id}/claim", headers=self._headers())
        if claimed.status_code != 200:
            return {"job_id": job_id, "status": "claim_skipped", "code": claimed.status_code}
        claim_data = claimed.json()
        running_job = claim_data["job"]
        source_grant_token = claim_data["source_grant_token"]
        runner_id = running_job["runner"]

        adapter = self.adapters.get(runner_id)
        if adapter is None:
            self.client.post(
                f"/api/v2/companion/device/jobs/{job_id}/fail",
                headers=self._headers(),
                json={"error": f"No local adapter registered for runner '{runner_id}'"},
            )
            return {"job_id": job_id, "status": "failed", "reason": "missing_adapter"}

        job_scope = running_job.get("capability_scope", "archive_read_draft")
        job_profile = running_job.get("profile_id") or self.profile_id
        try:
            validated_profile = validate_profile_and_scope(job_profile, job_scope)
        except ValueError as exc:
            self.client.post(
                f"/api/v2/companion/device/jobs/{job_id}/fail",
                headers=self._headers(),
                json={"error": str(exc)[:200]},
            )
            return {"job_id": job_id, "status": "failed", "reason": "invalid_profile_or_scope", "error": str(exc)}

        task = TaskRequest(
            job_id=job_id,
            workspace_id=running_job["workspace_id"],
            conversation_id=running_job["conversation_id"],
            prompt=running_job["prompt"],
            runner=runner_id,
            capability_scope=job_scope,
            mcp_url=f"{self.server_url}/mcp",
            mcp_bearer_token=source_grant_token,
            model_provider="server_proxy" if runner_id == "seed_coder" and self.model_provider == "ollama" else self.model_provider,
            model_id="auto" if runner_id == "seed_coder" and self.model_id == "qwen2.5:7b" else self.model_id,
            model_base_url=self.model_base_url,
            project_dir=self.project_dir,
            profile_id=validated_profile.id,
            workspace_path=running_job.get("workspace_path") or "",
            project_id=running_job.get("project_id"),
            device_token=self.device_token,
            server_url=self.server_url,
        )

        def _send_progress(_kind: str, payload: dict[str, Any]) -> None:
            try:
                self.client.post(
                    f"/api/v2/companion/device/jobs/{job_id}/progress",
                    headers=self._headers(),
                    json=payload,
                )
            except Exception:
                pass

        with tempfile.TemporaryDirectory(prefix=f"scia-job-{job_id[:8]}-") as tmp:
            try:
                result = adapter.execute(
                    task,
                    Path(tmp),
                    on_permission=lambda p: self._request_and_wait_permission(job_id, p, on_waiting=on_waiting_permission),
                    on_event=_send_progress if job_scope == "project_sandbox" else None,
                )
            except PermissionError:
                return {"job_id": job_id, "status": "denied"}
            except Exception as exc:
                self.client.post(
                    f"/api/v2/companion/device/jobs/{job_id}/fail",
                    headers=self._headers(),
                    json={"error": str(exc)[:200]},
                )
                return {"job_id": job_id, "status": "failed", "error": str(exc)}

        complete_payload: dict[str, Any] = {"draft_text": result.draft_text}
        if job_scope == "project_sandbox":
            complete_payload["diff_text"] = result.diff_text
            complete_payload["changed_files"] = result.changed_files
            complete_payload["command_results"] = result.command_results
        else:
            complete_payload["source_message"] = result.source_message
            complete_payload["quote"] = result.quote

        done = self.client.post(
            f"/api/v2/companion/device/jobs/{job_id}/complete",
            headers=self._headers(),
            json=complete_payload,
        )
        return {"job_id": job_id, "status": "completed" if done.status_code == 200 else "rejected", "code": done.status_code, "body": done.json()}


def pair_device(server_url: str, code: str, device_name: str, *, client: httpx.Client | None = None) -> dict[str, Any]:
    """Exchange a one-time pairing code for a revocable device token."""
    owns = client is None
    base = server_url.rstrip("/")
    is_loopback = any(h in base.lower() for h in ("://127.0.0.1", "://localhost", "://[::1]"))
    http = client or httpx.Client(base_url=base, timeout=20.0, trust_env=not is_loopback)
    try:
        resp = http.post("/api/v2/companion/pair/claim", json={"code": code, "name": device_name})
        if resp.status_code != 201:
            raise RuntimeError(f"Pairing failed ({resp.status_code}): {resp.text}")
        return resp.json()
    finally:
        if owns:
            http.close()


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="SeedReflections Unified Local Companion Worker")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_pair = sub.add_parser("pair", help="Claim a one-time pairing code from SeedReflections Workspace")
    p_pair.add_argument("--server", required=True)
    p_pair.add_argument("--code", required=True)
    p_pair.add_argument("--name", default="My Computer")

    p_run = sub.add_parser("run", help="Poll SeedReflections for queued companion jobs")
    p_run.add_argument("--server", required=True)
    p_run.add_argument("--runner", choices=["seed_coder", "opencode", "goose", "all"], default="all")
    p_run.add_argument("--pair-code", default="", help="Optional one-time pairing code to claim before polling.")
    p_run.add_argument("--name", default="My Computer", help="Device label when claiming --pair-code.")
    p_run.add_argument("--project-dir", "--workspace-dir", dest="project_dir", default="")
    p_run.add_argument("--profile", default="archive_analyst", help="SeedReflections agent profile ID.")
    p_run.add_argument("--binary", default="", help="Optional explicit executable path for the selected runner.")
    p_run.add_argument("--model-provider", default="ollama", help="Model provider ID (e.g. ollama, localtest, anthropic, openai).")
    p_run.add_argument("--model", dest="model_id", default="qwen2.5:7b", help="Model identifier.")
    p_run.add_argument("--model-base-url", default="http://127.0.0.1:11434/v1", help="OpenAI-compatible base URL for local/custom providers.")
    p_run.add_argument("--once", action="store_true")

    args = parser.parse_args(argv)
    if args.cmd == "pair":
        claimed = pair_device(args.server, args.code, args.name)
        print(json.dumps({"device_id": claimed["device_id"], "expires_at": claimed["expires_at"], "note": "Save SEED_COMPANION_DEVICE_TOKEN securely in your environment."}))
        return

    token = os.environ.get("SEED_COMPANION_DEVICE_TOKEN", "").strip()
    if args.pair_code:
        claimed = pair_device(args.server, args.pair_code, args.name)
        token = claimed["token"]
    if not token:
        raise SystemExit("Pass --pair-code <code> or set SEED_COMPANION_DEVICE_TOKEN before starting the worker.")

    oc_bin = args.binary if (args.binary and args.runner == "opencode") else os.environ.get("SEED_OPENCODE_BIN", "opencode")
    goose_bin = args.binary if (args.binary and args.runner == "goose") else os.environ.get("SEED_GOOSE_BIN", "goose")
    adapters: dict[str, RuntimeAdapter] = {}
    if args.runner in {"seed_coder", "all"}:
        adapters["seed_coder"] = SeedCoderAdapter()
    if args.runner in {"opencode", "all"}:
        adapters["opencode"] = OpenCodeAdapter(binary=oc_bin)
    if args.runner in {"goose", "all"}:
        adapters["goose"] = GooseAdapter(binary=goose_bin)

    worker = CompanionWorker(
        args.server,
        token,
        adapters=adapters,
        project_dir=Path(args.project_dir) if args.project_dir else None,
        profile_id=args.profile,
        model_provider=args.model_provider,
        model_id=args.model_id,
        model_base_url=args.model_base_url,
    )
    try:
        if args.once:
            print(json.dumps(worker.poll_once() or {"status": "idle"}))
            return
        while True:
            worker.poll_once()
            time.sleep(1.5)
    finally:
        worker.close()


if __name__ == "__main__":
    main()
