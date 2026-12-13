"""Task-aware multi-model Auto Router, ZDR lane catalog, and per-user throttler for SeedReflections.

Designed around OpenRouter's unified OpenAI-compatible API with strict Zero Data Retention (ZDR)
so SeedReflections can automatically route each Workspace turn to the best-fit model across
GLM, Gemini, and DeepSeek while protecting a tight platform budget with:
  - 4 configurable task lanes (fast, balanced, coding, reasoning)
  - Automatic vision safety (never routes image turns to text-only models)
  - Per-user sliding-window RPM burst limits
  - Per-user daily turn caps and soft step-down to the ultra-cheap fast lane
  - Full BYOK bypass (user-paid keys are never platform-throttled or stepped down)
"""
from __future__ import annotations

import os
import re
import sqlite3
import threading
import time
from collections import deque
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from model_invoke import ModelCallError

# Verified live OpenRouter slugs with ZDR=True, tools=True (Dec 2026).
# Every lane is overridable via environment variables so models can be swapped in seconds.
DEFAULT_OPENROUTER_LANES: dict[str, dict[str, Any]] = {
    "fast": {
        "label": "Fast & Archive Extraction (Qwen 4)",
        "description": "Quick Q&A, verbatim archive extraction, summaries, Free tier, and soft-cap step-down",
        "env_model": "SEED_OPENROUTER_MODEL_FAST",
        "env_fallback": "SEED_OPENROUTER_FALLBACK_FAST",
        "default_model": "qwen/qwen4-35b-a3b",
        "default_fallback": "z-ai/glm-5.3-flash",
        "vision_model": "z-ai/glm-5.3-flash",
        "supports_vision": True,
        "rates_per_m": (0.06, 0.36),
    },
    "balanced": {
        "label": "Balanced & Multimodal",
        "description": "Everyday Workspace turns, archive tool loops, screenshots, and long PDFs",
        "env_model": "SEED_OPENROUTER_MODEL_BALANCED",
        "env_fallback": "SEED_OPENROUTER_FALLBACK_BALANCED",
        "default_model": "openai/gpt-5.6-luna",
        "default_fallback": "qwen/qwen4-35b-a3b",
        "vision_model": "openai/gpt-5.6-luna",
        "supports_vision": True,
        "rates_per_m": (0.20, 1.20),
    },
    "coding": {
        "label": "Coding & Live Canvas",
        "description": "Code architecture, UI & Web Design, interactive HTML/React apps, and debugging",
        "env_model": "SEED_OPENROUTER_MODEL_CODING",
        "env_fallback": "SEED_OPENROUTER_FALLBACK_CODING",
        "default_model": "openai/gpt-5.3-codex",
        "default_fallback": "z-ai/glm-5.4",
        "vision_model": "openai/gpt-5.3-codex",
        "supports_vision": True,
        "rates_per_m": (1.75, 14.00),
    },
    "reasoning": {
        "label": "Deep Synthesis & Strategy (Neon)",
        "description": "Multi-conversation synthesis, executive briefs, audits, and frontier reasoning",
        "env_model": "SEED_OPENROUTER_MODEL_REASONING",
        "env_fallback": "SEED_OPENROUTER_FALLBACK_REASONING",
        "default_model": "google/gemini-4-neon",
        "default_fallback": "anthropic/claude-sonnet-5.5",
        "vision_model": "google/gemini-4-neon",
        "supports_vision": True,
        "rates_per_m": (3.00, 15.00),
    },
}

# Curated direct-pick OpenRouter catalog (all ZDR=True, tools=True) so users can also pick explicitly.
OPENROUTER_CURATED_MODELS: list[dict[str, Any]] = [
    {"id": "auto", "label": "Auto · Best model per task (ZDR)", "tier": "auto"},
    {"id": "qwen/qwen4-35b-a3b", "label": "Qwen 4 35B-A3B · Best Value Archive & Verbatim (1M ctx)", "tier": "fast"},
    {"id": "openai/gpt-5.6-luna", "label": "OpenAI GPT-5.6 Luna · Everyday (1M ctx)", "tier": "balanced"},
    {"id": "google/gemini-4-hydrogen", "label": "Gemini 4 Hydrogen · Fast Frontier (1M ctx)", "tier": "balanced"},
    {"id": "google/gemini-4-neon", "label": "Gemini 4 Neon · Flagship Deep Synthesis (1M ctx)", "tier": "reasoning"},
    {"id": "anthropic/claude-sonnet-5.5", "label": "Claude Sonnet 5.5 · Coding & Writing (1M ctx)", "tier": "reasoning"},
    {"id": "openai/gpt-5.3-codex", "label": "OpenAI GPT-5.3 Codex · Coding & Build", "tier": "coding"},
    {"id": "openai/gpt-5.1-codex-mini", "label": "OpenAI GPT-5.1 Codex Mini · Fast Coding", "tier": "fast"},
    {"id": "z-ai/glm-5.4", "label": "GLM-5.4 · Open-Weight Coding (MIT · 1M ctx)", "tier": "coding"},
    {"id": "deepseek/deepseek-v4-pro", "label": "DeepSeek V4 Pro · Open-Weight Reasoning (MIT · 1M ctx)", "tier": "reasoning"},
    {"id": "z-ai/glm-5.3-flash", "label": "GLM-5.3 Flash · Ultra-Fast (MIT · 1M ctx)", "tier": "fast"},
    {"id": "deepseek/deepseek-v4.1-flash", "label": "DeepSeek V4.1 Flash · Fast (MIT · 1M ctx)", "tier": "fast"},
]

# Model-level pricing table ($ per 1M input / output tokens) for accurate spend_ledger accounting.
OPENROUTER_MODEL_RATES_PER_M: dict[str, tuple[float, float]] = {
    "google/gemini-4-neon": (3.00, 15.00),
    "google/gemini-4-hydrogen": (1.50, 7.50),
    "google/gemini-4-carbon": (4.00, 20.00),
    "google/gemini-3.1-flash-lite": (0.25, 1.50),
    "google/gemini-3.8-flash": (0.83, 4.12),
    "google/gemini-2.5-flash-lite": (0.10, 0.40),
    "google/gemini-2.5-flash": (0.30, 2.50),
    "google/gemini-2.5-pro": (1.25, 10.00),
    "google/gemini-2.5-pro-preview": (1.25, 10.00),
    "anthropic/claude-sonnet-5.5": (2.00, 10.00),
    "anthropic/claude-sonnet-4.6": (3.00, 15.00),
    "anthropic/claude-opus-5.5": (4.00, 20.00),
    "openai/gpt-5.3-codex": (1.75, 14.00),
    "openai/gpt-5.2-codex": (1.75, 14.00),
    "openai/gpt-5.1-codex": (1.25, 10.00),
    "openai/gpt-5.1-codex-mini": (0.25, 2.00),
    "openai/gpt-5.6-luna": (0.20, 1.20),
    "openai/gpt-5.6-terra": (2.00, 12.00),
    "openai/gpt-5.4": (2.50, 15.00),
    "z-ai/glm-5.3-flash": (0.04, 0.08),
    "z-ai/glm-4.7-flash": (0.06, 0.40),
    "z-ai/glm-4.7": (0.40, 1.75),
    "z-ai/glm-5": (1.00, 3.20),
    "z-ai/glm-5.4": (1.40, 4.40),
    "deepseek/deepseek-v4.1-flash": (0.05, 0.48),
    "deepseek/deepseek-v4-flash": (0.09, 0.18),
    "deepseek/deepseek-v4-pro": (0.89, 1.51),
    "deepseek/deepseek-v3.2": (0.28, 0.42),
    "deepseek/deepseek-chat-v3.1": (0.25, 0.95),
    "deepseek/deepseek-r1-0528": (0.50, 2.15),
    "qwen/qwen4-35b-a3b": (0.06, 0.36),
    "qwen/qwen3-coder-next": (0.12, 0.80),
}

_CODING_PATTERNS = re.compile(
    r"\b("
    r"code|coding|refactor|debug|bug|traceback|stack\s*trace|exception|syntax|"
    r"python|typescript|javascript|react|html|css|sql|postgres|sqlite|api|endpoint|"
    r"dockerfile|script|regex|component|widget|interactive|canvas|landing\s*page|"
    r"dashboard|ui\b|ux\b|frontend|backend|schema|migration|unit\s*test|pytest"
    r")\b",
    re.IGNORECASE,
)

_REASONING_PATTERNS = re.compile(
    r"\b("
    r"strategy|roadmap|synthesi[sz]e|compare|comparison|audit|architecture|"
    r"trade-?offs?|decision|conflict|contradict|executive\s*brief|grant|"
    r"proposal|legal|contract|root\s*cause|deep\s*dive|business\s*plan|"
    r"pricing\s*model|prioriti[sz]e|timeline|across\s+(my|all|these)\s+(chats|conversations|threads)"
    r")\b",
    re.IGNORECASE,
)

_FAST_PATTERNS = re.compile(
    r"^\s*(hi|hello|hey|thanks|thank\s+you|tldr|tl;dr|summarize|summary|"
    r"rename|title|list|find|search|what\s+is|who\s+is|when\s+did|quick\s+check)\b",
    re.IGNORECASE,
)

_VERBATIM_EXTRACTION_PATTERNS = re.compile(
    r"\b("
    r"find\s+all|verbatim|exact\s+text|pull\s+(all|out|the)|extract\s+(all|every|the)|"
    r"provide\s+(them|me|all)|give\s+me\s+(all|every|each)|list\s+all\s+(volumes|sections|documents)|"
    r"locate\s+(the|all)|quote\s+(the|exact)"
    r")\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class AutoRouteDecision:
    lane: str
    lane_label: str
    model: str
    fallback_models: tuple[str, ...]
    reason: str
    stepped_down: bool = False
    zdr_enabled: bool = True
    plan_tier: str = "free"


def openrouter_zdr_enabled() -> bool:
    return (os.environ.get("SEED_OPENROUTER_ZDR", "1") or "1").strip().lower() not in {"0", "false", "no", "off"}


def openrouter_base_url() -> str:
    return (os.environ.get("SEED_OPENROUTER_BASE_URL") or "https://openrouter.ai/api/v1").strip().rstrip("/")


def resolved_lane_catalog() -> list[dict[str, Any]]:
    """Return the active 4-lane OpenRouter configuration (reflecting any .env overrides)."""
    zdr = openrouter_zdr_enabled()
    lanes: list[dict[str, Any]] = []
    for lane_id, spec in DEFAULT_OPENROUTER_LANES.items():
        primary = (os.environ.get(spec["env_model"]) or "").strip() or spec["default_model"]
        fallback = (os.environ.get(spec["env_fallback"]) or "").strip() or spec["default_fallback"]
        rates = OPENROUTER_MODEL_RATES_PER_M.get(primary, spec["rates_per_m"])
        lanes.append(
            {
                "lane": lane_id,
                "label": spec["label"],
                "description": spec["description"],
                "model": primary,
                "fallback": fallback,
                "supports_vision": bool(spec["supports_vision"]),
                "zdr": zdr,
                "input_per_m": rates[0],
                "output_per_m": rates[1],
            }
        )
    return lanes


def model_rates_per_m(provider: str, model: str = "") -> tuple[float, float] | None:
    slug = (model or "").strip().lower()
    if slug in OPENROUTER_MODEL_RATES_PER_M:
        return OPENROUTER_MODEL_RATES_PER_M[slug]
    if (provider or "").lower() == "openrouter":
        for key, rate in OPENROUTER_MODEL_RATES_PER_M.items():
            if slug.startswith(key):
                return rate
    return None


def classify_task_lane(
    prompt: str,
    *,
    skill_ids: list[str] | None = None,
    skill_categories: list[str] | None = None,
    has_images: bool = False,
    attachment_chars: int = 0,
    attached_count: int = 0,
) -> tuple[str, str]:
    """Deterministically select the optimal lane (fast | balanced | coding | reasoning)."""
    text = (prompt or "").strip()
    skills_blob = " ".join([*(skill_ids or []), *(skill_categories or [])]).lower()

    if any(tok in skills_blob for tok in ("code", "software", "engineer", "design", "ui", "web", "frontend", "architect")):
        return "coding", "Specialist coding/design skill active"
    if any(tok in skills_blob for tok in ("strategy", "research", "brief", "legal", "audit", "grant", "product")):
        return "reasoning", "Specialist strategy/research skill active"

    if _CODING_PATTERNS.search(text):
        return "coding", "Code, UI, or interactive build request"
    if (
        not has_images
        and attached_count <= 1
        and _VERBATIM_EXTRACTION_PATTERNS.search(text)
        and not re.search(r"\b(synthesi[sz]e|compare|contradict|strategy|roadmap|audit)\b", text, re.IGNORECASE)
    ):
        return "fast", "Verbatim lookup & document extraction (Qwen 4)"
    if re.search(
        r"\b(archive|archieve|all my|across my|most discussed|most frequent|most mentioned|"
        r"which project|what project|inventory|breakdown|tally|rank|how many conversations|across all)\b",
        text,
        re.IGNORECASE,
    ):
        return "reasoning", "Archive-wide analysis and project synthesis"
    if _REASONING_PATTERNS.search(text) or attached_count >= 2 or attachment_chars >= 14000:
        reason = (
            "Multi-source or long-document synthesis"
            if (attached_count >= 2 or attachment_chars >= 14000)
            else "Deep planning, comparison, or audit request"
        )
        return "reasoning", reason

    if has_images:
        return "balanced", "Visual/screenshot analysis"

    if len(text) <= 180 and attachment_chars < 2500 and not skill_ids and (len(text) <= 60 or _FAST_PATTERNS.search(text)):
        return "fast", "Quick lookup or lightweight turn"

    return "balanced", "Standard Workspace task"


def _env_int(name: str, default: int) -> int:
    raw = (os.environ.get(name) or "").strip()
    try:
        val = int(raw)
        return val if val > 0 else default
    except ValueError:
        return default


def plan_throttle_policy(plan_tier: str) -> dict[str, int | bool]:
    """Return RPM burst cap, daily turn cap, and soft premium step-down threshold per plan."""
    tier = (plan_tier or "free").strip().lower()
    if tier in {"master", "enterprise", "team", "admin"}:
        return {
            "rpm": _env_int("SEED_AI_RPM_MASTER", 30),
            "daily_turns": _env_int("SEED_AI_DAILY_TURNS_MASTER", 300),
            "soft_premium_daily": _env_int("SEED_AI_SOFT_PREMIUM_MASTER", 120),
            "fast_only": False,
        }
    if tier in {"pro", "local"}:
        return {
            "rpm": _env_int("SEED_AI_RPM_PRO", 15),
            "daily_turns": _env_int("SEED_AI_DAILY_TURNS_PRO", 120),
            "soft_premium_daily": _env_int("SEED_AI_SOFT_PREMIUM_PRO", 40),
            "fast_only": False,
        }
    # Free tier: generous enough for testers to try the Workspace while costing fractions of a cent.
    return {
        "rpm": _env_int("SEED_AI_RPM_FREE", 6),
        "daily_turns": _env_int("SEED_AI_DAILY_TURNS_FREE", 25),
        "soft_premium_daily": _env_int("SEED_AI_SOFT_PREMIUM_FREE", 5),
        "fast_only": os.environ.get("SEED_AI_FREE_FAST_ONLY", "0") == "1",
    }


class WorkspaceRateLimiter:
    """Sliding-window RPM limiter + persistent SQLite daily turn counter for platform AI calls."""

    def __init__(self, db_path: Path | str | None = None):
        self._lock = threading.Lock()
        self._rpm_buckets: dict[str, deque[float]] = {}
        self._db_path = Path(db_path) if db_path else None
        if self._db_path is not None:
            self._init_db()

    def _connect(self) -> sqlite3.Connection:
        assert self._db_path is not None
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self._db_path), timeout=5.0)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with closing(self._connect()) as conn, conn:
            conn.execute(
                """CREATE TABLE IF NOT EXISTS workspace_ai_daily_usage(
                    day_utc TEXT NOT NULL,
                    actor_key TEXT NOT NULL,
                    total_turns INTEGER NOT NULL DEFAULT 0,
                    premium_turns INTEGER NOT NULL DEFAULT 0,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY(day_utc, actor_key)
                )"""
            )

    @staticmethod
    def _today_utc() -> str:
        return datetime.now(timezone.utc).strftime("%Y-%m-%d")

    def _get_daily_counts(self, actor_key: str) -> tuple[int, int]:
        if self._db_path is None:
            return 0, 0
        day = self._today_utc()
        try:
            with closing(self._connect()) as conn:
                row = conn.execute(
                    "SELECT total_turns, premium_turns FROM workspace_ai_daily_usage WHERE day_utc = ? AND actor_key = ?",
                    (day, actor_key),
                ).fetchone()
                if row:
                    return int(row["total_turns"]), int(row["premium_turns"])
        except Exception:
            return 0, 0
        return 0, 0

    def _increment_daily(self, actor_key: str, *, is_premium: bool) -> None:
        if self._db_path is None:
            return
        day = self._today_utc()
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        prem = 1 if is_premium else 0
        try:
            with closing(self._connect()) as conn, conn:
                conn.execute(
                    """INSERT INTO workspace_ai_daily_usage(day_utc, actor_key, total_turns, premium_turns, updated_at)
                       VALUES(?, ?, 1, ?, ?)
                       ON CONFLICT(day_utc, actor_key) DO UPDATE SET
                           total_turns = total_turns + 1,
                           premium_turns = premium_turns + excluded.premium_turns,
                           updated_at = excluded.updated_at""",
                    (day, actor_key, prem, now),
                )
        except Exception:
            pass

    def check_and_decide_lane(
        self,
        *,
        workspace_id: str,
        user_id: str,
        plan_tier: str,
        desired_lane: str,
        desired_reason: str,
        has_images: bool = False,
    ) -> AutoRouteDecision:
        """Enforce RPM & daily caps, apply graceful soft step-down, and return exact OpenRouter route."""
        actor_key = f"{workspace_id}:{user_id or 'owner'}"
        policy = plan_throttle_policy(plan_tier)
        now_mono = time.monotonic()

        with self._lock:
            bucket = self._rpm_buckets.setdefault(actor_key, deque())
            cutoff = now_mono - 60.0
            while bucket and bucket[0] < cutoff:
                bucket.popleft()
            if len(bucket) >= int(policy["rpm"]):
                raise ModelCallError(
                    f"Rate limit reached ({policy['rpm']} AI requests/min on your {plan_tier} plan). "
                    "Wait a few seconds or connect your own API key in Settings.",
                    charge_unknown=False,
                )
            total_today, premium_today = self._get_daily_counts(actor_key)
            if total_today >= int(policy["daily_turns"]):
                raise ModelCallError(
                    f"Daily SeedReflections AI allowance reached ({policy['daily_turns']} turns/day on {plan_tier}). "
                    "Add your own API key in Settings to keep going with no platform cap.",
                    charge_unknown=False,
                )

            effective_lane = desired_lane
            reason = desired_reason
            stepped_down = False
            if policy["fast_only"] and effective_lane != "fast":
                effective_lane = "fast"
                reason = f"{desired_reason} (Free plan fast lane)"
                stepped_down = True
            elif effective_lane in {"coding", "reasoning"} and premium_today >= int(policy["soft_premium_daily"]):
                effective_lane = "fast"
                reason = f"Stepped down to Fast lane after {premium_today} deep turns today"
                stepped_down = True

            # Record request reservation in RPM bucket + daily counter
            bucket.append(now_mono)
            self._increment_daily(actor_key, is_premium=effective_lane in {"coding", "reasoning"})

        spec = DEFAULT_OPENROUTER_LANES.get(effective_lane, DEFAULT_OPENROUTER_LANES["balanced"])
        primary = (os.environ.get(spec["env_model"]) or "").strip() or spec["default_model"]
        fallback = (os.environ.get(spec["env_fallback"]) or "").strip() or spec["default_fallback"]
        fast_model = (os.environ.get(DEFAULT_OPENROUTER_LANES["fast"]["env_model"]) or "").strip() or DEFAULT_OPENROUTER_LANES["fast"]["default_model"]

        # Vision safety: never route an image turn to a text-only model.
        if has_images and not spec["supports_vision"]:
            primary = spec["vision_model"]
            fallback = DEFAULT_OPENROUTER_LANES["balanced"]["default_model"]
            reason = f"{reason} (vision-capable route)"

        fallbacks: list[str] = []
        for cand in (fallback, fast_model):
            if cand and cand != primary and cand not in fallbacks:
                # If images are attached, only include vision-capable fallbacks
                if has_images and cand in {"z-ai/glm-4.7", "deepseek/deepseek-v4-pro", "qwen/qwen3-coder-next"}:
                    continue
                fallbacks.append(cand)

        return AutoRouteDecision(
            lane=effective_lane,
            lane_label=spec["label"],
            model=primary,
            fallback_models=tuple(fallbacks),
            reason=reason,
            stepped_down=stepped_down,
            zdr_enabled=openrouter_zdr_enabled(),
            plan_tier=plan_tier,
        )
