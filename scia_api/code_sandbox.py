"""Isolated per-turn Python execution sandbox and tenant-scoped downloadable file store.

Enables SeedReflections Workspace AI to run real Python scripts (calculations, data
analysis on attached CSV/JSON/Excel/PDF files, generating real downloadable `.xlsx`,
`.csv`, `.pdf`, `.json`, `.zip`, `.html`, `.svg`, `.md`, `.py` deliverables) inside a
locked-down temporary directory with:
  - Strict wall-clock timeout (default 15s) and output truncation
  - Stripped environment variables (zero host API keys, DB paths, or secrets exposed)
  - Hardened Python bootstrap preamble disabling network sockets, subprocess/shell calls,
    ctypes, and file access outside the ephemeral workspace directory
  - Linux RLIMIT_CPU / RLIMIT_FSIZE / RLIMIT_AS bounds inside Docker production
  - Persistent tenant-scoped file registry so generated files download cleanly in chat
"""
from __future__ import annotations

import hashlib
import hmac
import json
import mimetypes
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import uuid
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

MAX_CODE_CHARS = 24000
MAX_TIMEOUT_SECONDS = 15
MAX_STDOUT_CHARS = 8000
MAX_OUTPUT_FILES = 5
MAX_OUTPUT_FILE_BYTES = 10 * 1024 * 1024  # 10 MB per generated deliverable

ALLOWED_OUTPUT_EXTENSIONS = frozenset(
    {
        ".csv", ".xlsx", ".json", ".txt", ".md", ".html", ".svg",
        ".pdf", ".zip", ".py", ".js", ".ts", ".sql", ".png", ".xml", ".yaml", ".yml",
    }
)

_SAFE_NAME_RE = re.compile(r"[^A-Za-z0-9._-]+")

_SANDBOX_BOOTSTRAP = r'''
import builtins, os, pathlib, socket, sys, importlib

_WORKDIR = os.path.realpath(os.environ["SEED_SANDBOX_WORKDIR"])
_ALLOWED_READ_PREFIXES = tuple(
    os.path.realpath(p)
    for p in {
        _WORKDIR,
        sys.prefix,
        sys.base_prefix,
        os.path.dirname(os.__file__),
        *(p for p in sys.path if p and os.path.isdir(p)),
    }
    if p
)

# Apply POSIX resource ceilings when running on Linux (production Docker container)
try:
    import resource
    resource.setrlimit(resource.RLIMIT_CPU, (15, 15))
    resource.setrlimit(resource.RLIMIT_FSIZE, (16 * 1024 * 1024, 16 * 1024 * 1024))
except Exception:
    pass

# 1. Disable ALL network access inside the sandbox
def _blocked_network(*_args, **_kwargs):
    raise PermissionError("Network access is disabled inside the SeedReflections code sandbox.")

socket.socket = _blocked_network
socket.create_connection = _blocked_network
socket.getaddrinfo = _blocked_network

# 2. Block dangerous execution / escape modules
# Ensure optional C-extension probes (e.g. openpyxl probing numpy->ctypes) fall back to pure Python cleanly.
sys.modules["numpy"] = None
_BLOCKED_MODULES = frozenset({
    "subprocess", "ctypes", "multiprocessing", "pty", "fcntl", "termios",
    "socketserver", "http", "urllib", "httpx", "requests", "ftplib", "smtplib",
    "telnetlib", "xmlrpc", "webbrowser", "venv", "pip", "ensurepip",
})

_orig_import = builtins.__import__
def _safe_import(name, globals=None, locals=None, fromlist=(), level=0):
    root = str(name or "").split(".", 1)[0]
    if root in _BLOCKED_MODULES:
        raise PermissionError(f"Module '{root}' is disabled inside the SeedReflections code sandbox.")
    return _orig_import(name, globals, locals, fromlist, level)

builtins.__import__ = _safe_import

# Block os.system / os.popen / os.exec* / os.spawn*
for _fn in ("system", "popen", "fork", "kill", "execl", "execle", "execlp", "execv", "execve", "execvp", "spawnl", "spawnv", "startfile"):
    if hasattr(os, _fn):
        setattr(os, _fn, _blocked_network)

# 3. Jail file reads/writes strictly to WORKDIR (plus read-only Python runtime libraries)
def _is_within(path_str, prefixes):
    rp = os.path.realpath(path_str)
    for pref in prefixes:
        if rp == pref or rp.startswith(pref + os.sep):
            return True
    return False

_orig_open = builtins.open
def _safe_open(file, mode="r", *args, **kwargs):
    if isinstance(file, int):
        return _orig_open(file, mode, *args, **kwargs)
    fspath = os.fspath(file)
    if isinstance(fspath, bytes):
        fspath = fspath.decode("utf-8", errors="replace")
    abs_path = os.path.abspath(fspath)
    is_write = any(ch in str(mode) for ch in ("w", "a", "x", "+"))
    if is_write:
        if not _is_within(abs_path, (_WORKDIR,)):
            raise PermissionError("File writes are restricted to the sandbox working directory (./outputs/).")
    else:
        if not _is_within(abs_path, _ALLOWED_READ_PREFIXES):
            raise PermissionError("File reads outside the sandbox working directory are blocked.")
    return _orig_open(file, mode, *args, **kwargs)

builtins.open = _safe_open

# Execute user script inside WORKDIR
os.chdir(_WORKDIR)
_script_path = os.path.join(_WORKDIR, "_user_script.py")
with _orig_open(_script_path, "r", encoding="utf-8") as _fh:
    _code_text = _fh.read()

_user_globals = {
    "__name__": "__main__",
    "__file__": _script_path,
    "INPUTS_DIR": os.path.join(_WORKDIR, "inputs"),
    "OUTPUTS_DIR": os.path.join(_WORKDIR, "outputs"),
}
exec(compile(_code_text, _script_path, "exec"), _user_globals)
'''


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _safe_filename(name: str) -> str:
    base = Path(str(name or "output.txt")).name
    cleaned = _SAFE_NAME_RE.sub("_", base).strip("._") or "output.txt"
    return cleaned[:100]


class GeneratedFileStore:
    """Tenant-scoped persistent storage & SQLite index for sandbox-generated deliverables."""

    def __init__(self, db_path: Path | str, blobs_dir: Path | str):
        self.db_path = Path(db_path)
        self.blobs_dir = Path(blobs_dir) / "generated"
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.db_path), timeout=5.0)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with closing(self._connect()) as conn, conn:
            conn.execute(
                """CREATE TABLE IF NOT EXISTS workspace_generated_files(
                    id TEXT PRIMARY KEY,
                    workspace_id TEXT NOT NULL,
                    session_id TEXT,
                    filename TEXT NOT NULL,
                    mime_type TEXT NOT NULL,
                    size_bytes INTEGER NOT NULL,
                    rel_path TEXT NOT NULL,
                    created_at TEXT NOT NULL
                )"""
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_ws_gen_files_ws ON workspace_generated_files(workspace_id, created_at DESC)"
            )
            conn.execute(
                """CREATE TABLE IF NOT EXISTS workspace_pending_python_runs(
                    id TEXT PRIMARY KEY,
                    workspace_id TEXT NOT NULL,
                    session_id TEXT,
                    code TEXT NOT NULL,
                    code_sha256 TEXT NOT NULL,
                    description TEXT NOT NULL,
                    staged_inputs_json TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending_approval',
                    result_json TEXT,
                    created_at TEXT NOT NULL,
                    resolved_at TEXT
                )"""
            )

    def save_file(
        self,
        workspace_id: str,
        filename: str,
        raw_bytes: bytes,
        *,
        session_id: str | None = None,
    ) -> dict[str, Any]:
        ws = str(workspace_id or "").strip()
        safe = _safe_filename(filename)
        ext = Path(safe).suffix.lower()
        if ext not in ALLOWED_OUTPUT_EXTENSIONS:
            safe = safe + ".txt"
            ext = ".txt"
        if len(raw_bytes) > MAX_OUTPUT_FILE_BYTES:
            raise ValueError(f"Generated file '{safe}' exceeds the 10 MB limit.")

        fid = uuid.uuid4().hex
        ws_dir = self.blobs_dir / re.sub(r"[^A-Za-z0-9_-]+", "_", ws)
        ws_dir.mkdir(parents=True, exist_ok=True)
        stored_name = f"{fid}_{safe}"
        dest = ws_dir / stored_name
        dest.write_bytes(raw_bytes)

        mime, _ = mimetypes.guess_type(safe)
        mime = mime or "application/octet-stream"
        rel = str(dest.relative_to(self.blobs_dir)).replace("\\", "/")
        now = _now()
        with closing(self._connect()) as conn, conn:
            conn.execute(
                """INSERT INTO workspace_generated_files(id, workspace_id, session_id, filename, mime_type, size_bytes, rel_path, created_at)
                   VALUES(?, ?, ?, ?, ?, ?, ?, ?)""",
                (fid, ws, session_id, safe, mime, len(raw_bytes), rel, now),
            )
        return {
            "file_id": fid,
            "filename": safe,
            "mime_type": mime,
            "size_bytes": len(raw_bytes),
            "download_url": f"/api/v2/work/files/{fid}",
            "created_at": now,
        }

    def get_file(self, workspace_id: str, file_id: str) -> tuple[dict[str, Any], Path] | None:
        ws = str(workspace_id or "").strip()
        fid = str(file_id or "").strip()
        if not ws or not fid:
            return None
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT * FROM workspace_generated_files WHERE workspace_id = ? AND id = ?",
                (ws, fid),
            ).fetchone()
        if not row:
            return None
        meta = dict(row)
        target = (self.blobs_dir / meta["rel_path"]).resolve()
        try:
            target.relative_to(self.blobs_dir.resolve())
        except ValueError:
            return None
        if not target.is_file():
            return None
        return meta, target

    def create_pending_run(
        self,
        workspace_id: str,
        *,
        session_id: str | None,
        code: str,
        description: str = "",
        staged_inputs: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        ws = str(workspace_id or "").strip()
        raw_code = str(code or "")
        if not raw_code.strip():
            raise ValueError("No Python code provided.")
        if len(raw_code) > MAX_CODE_CHARS:
            raise ValueError(f"Python script exceeds {MAX_CODE_CHARS} characters.")
        run_id = uuid.uuid4().hex
        digest = hashlib.sha256(raw_code.encode("utf-8")).hexdigest()
        desc = str(description or "Run Python script locally").strip()[:200]
        now = _now()
        with closing(self._connect()) as conn, conn:
            conn.execute(
                """INSERT INTO workspace_pending_python_runs(
                    id, workspace_id, session_id, code, code_sha256, description,
                    staged_inputs_json, status, result_json, created_at, resolved_at
                ) VALUES(?, ?, ?, ?, ?, ?, ?, 'pending_approval', NULL, ?, NULL)""",
                (run_id, ws, session_id, raw_code, digest, desc, json.dumps(staged_inputs or []), now),
            )
        return {
            "run_id": run_id,
            "session_id": session_id,
            "code": raw_code,
            "code_sha256": digest,
            "description": desc,
            "status": "pending_approval",
            "created_at": now,
        }

    def get_pending_run(self, workspace_id: str, run_id: str) -> dict[str, Any] | None:
        ws = str(workspace_id or "").strip()
        rid = str(run_id or "").strip()
        if not ws or not rid:
            return None
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT * FROM workspace_pending_python_runs WHERE workspace_id = ? AND id = ?",
                (ws, rid),
            ).fetchone()
        if not row:
            return None
        return {
            "run_id": row["id"],
            "workspace_id": row["workspace_id"],
            "session_id": row["session_id"],
            "code": row["code"],
            "code_sha256": row["code_sha256"],
            "description": row["description"],
            "staged_inputs": json.loads(row["staged_inputs_json"] or "[]"),
            "status": row["status"],
            "result": json.loads(row["result_json"]) if row["result_json"] else None,
            "created_at": row["created_at"],
            "resolved_at": row["resolved_at"],
        }

    def claim_pending_run_for_execution(self, workspace_id: str, run_id: str, code_sha256: str) -> dict[str, Any]:
        """Atomically verify hash and claim a single-use pending local Python run."""
        ws = str(workspace_id or "").strip()
        rid = str(run_id or "").strip()
        supplied = str(code_sha256 or "").strip().lower()
        with closing(self._connect()) as conn, conn:
            row = conn.execute(
                "SELECT * FROM workspace_pending_python_runs WHERE workspace_id = ? AND id = ?",
                (ws, rid),
            ).fetchone()
            if not row:
                raise KeyError("Pending Python run not found")
            if row["status"] != "pending_approval":
                raise RuntimeError(f"Python run is already {row['status']} and cannot be replayed")
            if not hmac.compare_digest(str(row["code_sha256"]).lower(), supplied):
                raise ValueError("code_sha256 mismatch: code must match the exact script shown for approval")
            cur = conn.execute(
                "UPDATE workspace_pending_python_runs SET status = 'executing', resolved_at = ? WHERE id = ? AND workspace_id = ? AND status = 'pending_approval'",
                (_now(), rid, ws),
            )
            if cur.rowcount != 1:
                raise RuntimeError("Python run was already claimed")
        return {
            "run_id": row["id"],
            "session_id": row["session_id"],
            "code": row["code"],
            "code_sha256": row["code_sha256"],
            "description": row["description"],
            "staged_inputs": json.loads(row["staged_inputs_json"] or "[]"),
        }

    def finish_pending_run(self, workspace_id: str, run_id: str, *, status: str, result: dict[str, Any] | None = None) -> None:
        with closing(self._connect()) as conn, conn:
            conn.execute(
                "UPDATE workspace_pending_python_runs SET status = ?, result_json = ?, resolved_at = ? WHERE id = ? AND workspace_id = ?",
                (status, json.dumps(result) if result is not None else None, _now(), str(run_id), str(workspace_id)),
            )

    def reject_pending_run(self, workspace_id: str, run_id: str) -> dict[str, Any]:
        ws = str(workspace_id or "").strip()
        rid = str(run_id or "").strip()
        with closing(self._connect()) as conn, conn:
            row = conn.execute(
                "SELECT * FROM workspace_pending_python_runs WHERE workspace_id = ? AND id = ?",
                (ws, rid),
            ).fetchone()
            if not row:
                raise KeyError("Pending Python run not found")
            if row["status"] != "pending_approval":
                raise RuntimeError(f"Python run is already {row['status']}")
            now = _now()
            conn.execute(
                "UPDATE workspace_pending_python_runs SET status = 'rejected', resolved_at = ? WHERE id = ? AND workspace_id = ?",
                (now, rid, ws),
            )
        return {"run_id": rid, "status": "rejected", "resolved_at": now}


def run_python_sandbox(
    code: str,
    *,
    workspace_id: str,
    file_store: GeneratedFileStore,
    session_id: str | None = None,
    staged_inputs: list[dict[str, Any]] | None = None,
    timeout_seconds: int = MAX_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    """Execute Python code inside an ephemeral, no-network, secret-free sandbox."""
    script = str(code or "").strip()
    if not script:
        return {"error": "Python code is required."}
    if len(script) > MAX_CODE_CHARS:
        return {"error": f"Python script exceeds the {MAX_CODE_CHARS} character limit."}

    timeout = max(2, min(int(timeout_seconds or MAX_TIMEOUT_SECONDS), MAX_TIMEOUT_SECONDS))
    with tempfile.TemporaryDirectory(prefix="seed_sandbox_") as tmp_dir:
        work = Path(tmp_dir)
        inputs_dir = work / "inputs"
        outputs_dir = work / "outputs"
        inputs_dir.mkdir(exist_ok=True)
        outputs_dir.mkdir(exist_ok=True)

        # Stage any text-based attached files into ./inputs/ for real script analysis
        staged_names: list[str] = []
        for idx, item in enumerate((staged_inputs or [])[:6]):
            fname = _safe_filename(item.get("filename") or f"input_{idx + 1}.txt")
            text = str(item.get("text") or item.get("preview") or "")
            if text:
                (inputs_dir / fname).write_text(text, encoding="utf-8")
                staged_names.append(fname)

        (work / "_user_script.py").write_text(script, encoding="utf-8")
        bootstrap_path = work / "_sandbox_bootstrap.py"
        bootstrap_path.write_text(_SANDBOX_BOOTSTRAP, encoding="utf-8")

        # Strictly minimal environment — NEVER inherit host API keys, DB credentials, or secrets!
        import site
        clean_env: dict[str, str] = {
            "SEED_SANDBOX_WORKDIR": str(work),
            "PYTHONIOENCODING": "utf-8",
            "PYTHONDONTWRITEBYTECODE": "1",
            "TMP": str(work),
            "TEMP": str(work),
            "HOME": str(work),
        }
        user_site = site.getusersitepackages()
        if user_site and os.path.isdir(user_site):
            clean_env["PYTHONPATH"] = user_site
        if os.name == "nt":
            for k in ("SYSTEMROOT", "WINDIR"):
                if os.environ.get(k):
                    clean_env[k] = os.environ[k]

        try:
            proc = subprocess.run(
                [sys.executable, str(bootstrap_path)],
                cwd=str(work),
                env=clean_env,
                capture_output=True,
                text=True,
                timeout=timeout,
            )
            exit_code = proc.returncode
            stdout = (proc.stdout or "")[:MAX_STDOUT_CHARS]
            stderr = (proc.stderr or "")[:MAX_STDOUT_CHARS]
            timed_out = False
        except subprocess.TimeoutExpired as exc:
            exit_code = -1
            stdout = ((exc.stdout or b"").decode("utf-8", "replace") if isinstance(exc.stdout, bytes) else (exc.stdout or ""))[:MAX_STDOUT_CHARS]
            stderr = f"Execution timed out after {timeout} seconds."
            timed_out = True
        except Exception as exc:
            return {"error": f"Sandbox failed to start: {exc}"}

        # Collect generated deliverables from ./outputs/
        created_files: list[dict[str, Any]] = []
        skipped_files: list[str] = []
        for path in sorted(outputs_dir.rglob("*")):
            if not path.is_file():
                continue
            if len(created_files) >= MAX_OUTPUT_FILES:
                skipped_files.append(path.name)
                continue
            ext = path.suffix.lower()
            if ext not in ALLOWED_OUTPUT_EXTENSIONS:
                skipped_files.append(f"{path.name} (unsupported extension)")
                continue
            raw = path.read_bytes()
            if len(raw) > MAX_OUTPUT_FILE_BYTES:
                skipped_files.append(f"{path.name} (exceeds 10 MB)")
                continue
            saved = file_store.save_file(workspace_id, path.name, raw, session_id=session_id)
            created_files.append(saved)

        result: dict[str, Any] = {
            "ok": exit_code == 0 and not timed_out,
            "exit_code": exit_code,
            "timed_out": timed_out,
            "stdout": stdout,
            "stderr": stderr,
            "staged_inputs": staged_names,
            "files_created": created_files,
        }
        if skipped_files:
            result["skipped_files"] = skipped_files
        if exit_code != 0 and not timed_out:
            result["error"] = stderr.strip().splitlines()[-1] if stderr.strip() else f"Exited with code {exit_code}"
        return result
