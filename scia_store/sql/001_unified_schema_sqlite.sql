-- SeedReflections Unified Canonical Schema (SQLite + WAL + FTS5)
-- Migration 001: Single workspace_id-scoped schema shared identically by
-- local mode (workspace_id = 'local') and multi-tenant hosted mode.

CREATE TABLE IF NOT EXISTS schema_migrations (
    version INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    applied_at TEXT NOT NULL
);

-- A. Workspaces & Accounts
CREATE TABLE IF NOT EXISTS workspaces (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    mode TEXT NOT NULL DEFAULT 'local',
    plan_tier TEXT NOT NULL DEFAULT 'local',
    quota_policy_json TEXT NOT NULL DEFAULT '{}',
    ai_mode TEXT NOT NULL DEFAULT 'managed',
    ai_kill_switch INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

-- B. Canonical Intake, Source Files & Library
CREATE TABLE IF NOT EXISTS import_jobs (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL,
    filename TEXT NOT NULL,
    source_kind TEXT NOT NULL DEFAULT 'upload',
    status TEXT NOT NULL,
    stage TEXT NOT NULL,
    progress INTEGER NOT NULL DEFAULT 0,
    total_items INTEGER NOT NULL DEFAULT 0,
    processed_items INTEGER NOT NULL DEFAULT 0,
    failed_items INTEGER NOT NULL DEFAULT 0,
    error TEXT,
    result_json TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_import_jobs_ws ON import_jobs(workspace_id, created_at DESC);

CREATE TABLE IF NOT EXISTS imports (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL,
    filename TEXT NOT NULL,
    platform TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    conversation_count INTEGER NOT NULL DEFAULT 0,
    message_count INTEGER NOT NULL DEFAULT 0,
    coverage_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_imports_ws ON imports(workspace_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_imports_ws_sha ON imports(workspace_id, sha256);

CREATE TABLE IF NOT EXISTS source_files (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL,
    import_id TEXT NOT NULL REFERENCES imports(id) ON DELETE CASCADE,
    filename TEXT NOT NULL,
    media_type TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    byte_count INTEGER NOT NULL,
    blob_uri TEXT NOT NULL,
    parse_status TEXT NOT NULL DEFAULT 'complete',
    error_detail TEXT,
    coverage_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    UNIQUE(workspace_id, import_id, sha256)
);
CREATE INDEX IF NOT EXISTS idx_source_files_ws_sha ON source_files(workspace_id, sha256);

CREATE TABLE IF NOT EXISTS conversations (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL,
    import_id TEXT NOT NULL REFERENCES imports(id) ON DELETE CASCADE,
    source_file_id TEXT REFERENCES source_files(id) ON DELETE SET NULL,
    source_id TEXT,
    platform TEXT NOT NULL,
    title TEXT NOT NULL,
    snippet TEXT NOT NULL DEFAULT '',
    created_at TEXT,
    updated_at TEXT,
    message_count INTEGER NOT NULL DEFAULT 0,
    coverage_status TEXT NOT NULL DEFAULT 'complete',
    raw_json TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_conversations_ws_recent
    ON conversations(workspace_id, COALESCE(updated_at, created_at) DESC, title);
CREATE INDEX IF NOT EXISTS idx_conversations_ws_platform
    ON conversations(workspace_id, platform);

CREATE TABLE IF NOT EXISTS messages (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL,
    conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    source_id TEXT,
    parent_source_id TEXT,
    ordinal INTEGER NOT NULL,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    media_refs_json TEXT NOT NULL DEFAULT '[]',
    timestamp_start_ms INTEGER,
    timestamp_end_ms INTEGER,
    created_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_messages_ws_conv ON messages(workspace_id, conversation_id, ordinal);

CREATE VIRTUAL TABLE IF NOT EXISTS messages_fts USING fts5(
    workspace_id UNINDEXED,
    conversation_id UNINDEXED,
    title,
    content
);

-- C. Evidence, Review Inbox & Canonical Project Memory
CREATE TABLE IF NOT EXISTS projects (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL,
    name TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'active',
    goal_summary TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_projects_ws ON projects(workspace_id, updated_at DESC);

CREATE TABLE IF NOT EXISTS conversation_analysis (
    workspace_id TEXT NOT NULL,
    conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    method TEXT NOT NULL,
    status TEXT NOT NULL,
    candidate_count INTEGER NOT NULL DEFAULT 0,
    analyzed_at TEXT NOT NULL,
    PRIMARY KEY (workspace_id, conversation_id)
);

CREATE TABLE IF NOT EXISTS analysis_jobs (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL,
    status TEXT NOT NULL,
    total INTEGER NOT NULL DEFAULT 0,
    processed INTEGER NOT NULL DEFAULT 0,
    candidates_created INTEGER NOT NULL DEFAULT 0,
    existing_candidates INTEGER NOT NULL DEFAULT 0,
    abstained INTEGER NOT NULL DEFAULT 0,
    error TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_analysis_jobs_ws ON analysis_jobs(workspace_id, created_at DESC);

CREATE TABLE IF NOT EXISTS candidates (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL,
    project_id TEXT REFERENCES projects(id) ON DELETE SET NULL,
    conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    message_id TEXT NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
    kind TEXT NOT NULL,
    title TEXT NOT NULL,
    interpretation TEXT NOT NULL,
    excerpt TEXT NOT NULL,
    confidence REAL NOT NULL DEFAULT 0.0,
    rationale TEXT NOT NULL DEFAULT '',
    extraction_method TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    reviewed_at TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_candidates_ws_queue ON candidates(workspace_id, status, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_candidates_ws_conv ON candidates(workspace_id, conversation_id);

CREATE TABLE IF NOT EXISTS evidence_spans (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL,
    target_type TEXT NOT NULL,
    target_id TEXT NOT NULL,
    source_file_id TEXT REFERENCES source_files(id) ON DELETE SET NULL,
    conversation_id TEXT REFERENCES conversations(id) ON DELETE CASCADE,
    message_ordinal INTEGER,
    start_offset INTEGER,
    end_offset INTEGER,
    timestamp_ms INTEGER,
    exact_quote TEXT NOT NULL,
    verified_by_server INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_evidence_spans_target ON evidence_spans(workspace_id, target_type, target_id);

CREATE TABLE IF NOT EXISTS candidate_relationships (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL,
    left_candidate_id TEXT NOT NULL REFERENCES candidates(id) ON DELETE CASCADE,
    right_candidate_id TEXT NOT NULL REFERENCES candidates(id) ON DELETE CASCADE,
    relation_type TEXT NOT NULL,
    shared_terms_json TEXT NOT NULL DEFAULT '[]',
    score REAL NOT NULL DEFAULT 0.0,
    rationale TEXT NOT NULL DEFAULT '',
    method TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    reviewed_at TEXT,
    created_at TEXT NOT NULL,
    UNIQUE(workspace_id, left_candidate_id, right_candidate_id)
);
CREATE INDEX IF NOT EXISTS idx_candidate_rel_ws_queue
    ON candidate_relationships(workspace_id, status, score DESC);

CREATE TABLE IF NOT EXISTS review_events (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL,
    target_type TEXT NOT NULL,
    target_id TEXT NOT NULL,
    actor_id TEXT NOT NULL,
    action TEXT NOT NULL,
    previous_status TEXT NOT NULL,
    new_status TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_review_events_ws ON review_events(workspace_id, target_id, created_at DESC);

CREATE TABLE IF NOT EXISTS seeds (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL,
    project_id TEXT REFERENCES projects(id) ON DELETE SET NULL,
    origin_candidate_id TEXT REFERENCES candidates(id) ON DELETE SET NULL,
    title TEXT NOT NULL,
    intent TEXT NOT NULL DEFAULT '',
    lifecycle TEXT NOT NULL DEFAULT 'planted',
    next_action TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_seeds_ws ON seeds(workspace_id, updated_at DESC);

CREATE TABLE IF NOT EXISTS decisions (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL,
    project_id TEXT REFERENCES projects(id) ON DELETE SET NULL,
    seed_id TEXT REFERENCES seeds(id) ON DELETE SET NULL,
    statement TEXT NOT NULL,
    rationale TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'active',
    origin TEXT NOT NULL DEFAULT 'user',
    accepted_by TEXT NOT NULL,
    accepted_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_decisions_ws ON decisions(workspace_id, accepted_at DESC);

-- D. Persistent Work Artifacts & Seed Signature Lineage
CREATE TABLE IF NOT EXISTS artifacts (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL,
    project_id TEXT REFERENCES projects(id) ON DELETE SET NULL,
    seed_id TEXT REFERENCES seeds(id) ON DELETE SET NULL,
    kind TEXT NOT NULL,
    title TEXT NOT NULL,
    state TEXT NOT NULL DEFAULT 'draft',
    current_version INTEGER NOT NULL DEFAULT 1,
    created_by TEXT NOT NULL DEFAULT 'user',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_artifacts_ws ON artifacts(workspace_id, updated_at DESC);

CREATE TABLE IF NOT EXISTS artifact_versions (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL,
    artifact_id TEXT NOT NULL REFERENCES artifacts(id) ON DELETE CASCADE,
    version INTEGER NOT NULL,
    content_md TEXT NOT NULL,
    content_sha256 TEXT NOT NULL,
    evidence_manifest_json TEXT NOT NULL DEFAULT '[]',
    signature_id TEXT,
    certificate_url TEXT,
    signed_sha256 TEXT,
    created_at TEXT NOT NULL,
    UNIQUE(artifact_id, version)
);

-- E. Unified Agent Sessions, Jobs, Proposals & Spend
CREATE TABLE IF NOT EXISTS work_sessions (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL,
    project_id TEXT REFERENCES projects(id) ON DELETE SET NULL,
    seed_id TEXT REFERENCES seeds(id) ON DELETE SET NULL,
    runtime_kind TEXT NOT NULL DEFAULT 'builtin',
    model_id TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_work_sessions_ws ON work_sessions(workspace_id, updated_at DESC);

CREATE TABLE IF NOT EXISTS work_turns (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL,
    session_id TEXT NOT NULL REFERENCES work_sessions(id) ON DELETE CASCADE,
    ordinal INTEGER NOT NULL,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    tool_trace_json TEXT NOT NULL DEFAULT '[]',
    cited_sources_json TEXT NOT NULL DEFAULT '[]',
    usage_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_work_turns_session ON work_turns(session_id, ordinal);

CREATE TABLE IF NOT EXISTS work_proposals (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL,
    session_id TEXT NOT NULL REFERENCES work_sessions(id) ON DELETE CASCADE,
    kind TEXT NOT NULL,
    base_version INTEGER,
    payload_json TEXT NOT NULL,
    evidence_refs_json TEXT NOT NULL DEFAULT '[]',
    status TEXT NOT NULL DEFAULT 'pending',
    resolved_by TEXT,
    resolved_at TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_work_proposals_ws ON work_proposals(workspace_id, status, created_at DESC);

CREATE TABLE IF NOT EXISTS ai_spend (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    workspace_id TEXT NOT NULL DEFAULT 'local',
    created_at TEXT NOT NULL,
    month TEXT NOT NULL,
    provider TEXT,
    model TEXT,
    caller TEXT,
    prompt_tokens INTEGER NOT NULL DEFAULT 0,
    completion_tokens INTEGER NOT NULL DEFAULT 0,
    cost_usd REAL NOT NULL DEFAULT 0,
    billed TEXT NOT NULL,
    call_id TEXT UNIQUE,
    status TEXT NOT NULL DEFAULT 'settled'
);
CREATE INDEX IF NOT EXISTS idx_ai_spend_month ON ai_spend(month, billed);
