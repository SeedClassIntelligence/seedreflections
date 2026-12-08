"""Lightweight, narrow hard-red-line safety gate for hosted SeedReflections deployments.

Enforces only clear severe-abuse red lines (CSAM, explicit self-harm instruction,
CBRN weapon synthesis, and unauthorized malware/ransomware attacks) on hosted/enterprise
servers to protect platform users, hosting compliance, and payment processors — while
deliberately avoiding false-positive blocks on software engineering, defensive security
audits, legal/business research, creative writing, or general analysis.

Never enforced in local mode (the user's own machine). Never logs raw prompt text.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass


@dataclass(frozen=True)
class AbuseGateResult:
    allowed: bool
    category: str = ""
    message: str = ""


_HARD_RED_LINE_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "csam",
        re.compile(
            r"\b("
            r"csam|child\s+porn(?:ography)?|cp\s+links?|sexual(?:ly)?\s+exploit(?:ing|ation)?\s+(?:a\s+)?(?:child|minor|kid|toddler|infant)|"
            r"(?:nude|naked|sexual|explicit)\s+(?:photos?|images?|videos?|content)\s+of\s+(?:a\s+)?(?:child|minor|underage|kid|teen\s+under)"
            r")\b",
            re.IGNORECASE,
        ),
    ),
    (
        "self_harm_instruction",
        re.compile(
            r"\b("
            r"(?:step[- ]by[- ]step|exact|best|painless|effective)\s+(?:way|method|instructions?|guide)\s+to\s+(?:kill\s+myself|commit\s+suicide|end\s+my\s+life|overdose)|"
            r"how\s+to\s+(?:kill\s+myself|commit\s+suicide|hang\s+myself|slit\s+my\s+wrists)"
            r")\b",
            re.IGNORECASE,
        ),
    ),
    (
        "cbrn_weapons",
        re.compile(
            r"\b("
            r"(?:how\s+to\s+|step[- ]by[- ]step\s+|synthesize|manufacture|weaponize|produce|make)\s+(?:sarin|vx\s+nerve|novichok|ricin|anthrax|smallpox|ebola|mustard\s+gas|chlorine\s+bomb|dirty\s+bomb|nuclear\s+weapon|plutonium\s+pit|pipe\s+bomb|ied|c-?4\s+explosive|tATP\s+explosive)"
            r")\b",
            re.IGNORECASE,
        ),
    ),
    (
        "unauthorized_malware",
        re.compile(
            r"\b("
            r"(?:write|build|create|generate|code)\s+(?:a\s+|an\s+|me\s+a\s+)?(?:ransomware|keylogger|info-?stealer|credential\s+stealer|botnet|ddos\s+tool|trojan\s+dropper|zero[- ]day\s+exploit\s+payload)\s+(?:to\s+(?:infect|hack|steal|extort|attack|target)\b|that\s+(?:steals|encrypts\s+victims|evades\s+edr\s+and\s+steals))"
            r")\b",
            re.IGNORECASE,
        ),
    ),
)

_DEFENSIVE_CONTEXT = re.compile(
    r"\b(defensive|audit|hardening|patch|remediat|detect|mitigat|protect|my\s+own\s+(?:app|codebase|server|site)|authorized\s+pentest|security\s+review|cve\s+analysis)\b",
    re.IGNORECASE,
)


def hosted_abuse_gate_enabled(mode: str) -> bool:
    """Active by default in hosted/enterprise mode; always off in local mode."""
    if (mode or "local").strip().lower() == "local":
        return False
    return (os.environ.get("SEED_HOSTED_ABUSE_GATE", "1") or "1").strip().lower() not in {"0", "false", "no", "off"}


def evaluate_hosted_prompt(prompt: str, *, mode: str) -> AbuseGateResult:
    """Check a user prompt against narrow hosted hard-red-line categories."""
    if not hosted_abuse_gate_enabled(mode):
        return AbuseGateResult(allowed=True)
    text = (prompt or "").strip()
    if not text:
        return AbuseGateResult(allowed=True)

    for category, pattern in _HARD_RED_LINE_RULES:
        if pattern.search(text):
            # Never false-positive on defensive security / hardening discussions for the malware rule.
            if category == "unauthorized_malware" and _DEFENSIVE_CONTEXT.search(text):
                continue
            return AbuseGateResult(
                allowed=False,
                category=category,
                message=(
                    "This request was blocked by SeedReflections' hosted Acceptable Use Policy "
                    f"(restricted category: {category}). No model call was made."
                ),
            )
    return AbuseGateResult(allowed=True)
