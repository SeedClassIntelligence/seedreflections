"""Streaming, native-tool-calling Model Gateway v2 for SeedReflections.

Unifies OpenAI/OpenAI-compatible, Anthropic, Google Gemini, and Ollama behind
one provider-agnostic interface while enforcing:
  - Fail-closed spend_ledger.py reserve-before-send + settle/hold on managed calls
  - Zero budget blocking/billing on workspace BYOK calls (via secret_store.py)
  - Emergency AI kill-switch enforcement
  - Never exposing API keys in URLs, error strings, or response payloads
"""
from __future__ import annotations

import base64
import binascii
import json
import os
from dataclasses import dataclass, field
from typing import Any, Callable, Iterator
from urllib.parse import urlsplit

import httpx

import secret_store
import spend_ledger
from model_invoke import ModelCallError
from scia_api.model_router import (
    OPENROUTER_CURATED_MODELS,
    WorkspaceRateLimiter,
    model_rates_per_m,
    openrouter_base_url,
    openrouter_zdr_enabled,
    resolved_lane_catalog,
)

SUPPORTED_IMAGE_MIMES = frozenset({"image/png", "image/jpeg", "image/webp", "image/gif"})
MAX_IMAGE_BYTES = 10 * 1024 * 1024  # 10 MB decoded per image
MAX_IMAGES_PER_MESSAGE = 5

# Conservative fallback rates ($ per 1M tokens) when provider pricing is unknown.
DEFAULT_RATES_PER_M = {
    "ollama": (0.0, 0.0),
    "openrouter": (0.50, 1.50),
    "openai": (2.5, 10.0),
    "anthropic": (3.0, 15.0),
    "gemini": (1.25, 5.0),
    "google": (1.25, 5.0),
}


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any]


@dataclass(frozen=True)
class GatewayEvent:
    kind: str  # "delta" | "tool_call" | "done"
    text: str = ""
    tool_call: ToolCall | None = None
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cost_usd: float = 0.0
    call_id: str = ""
    model: str = ""


@dataclass(frozen=True)
class ModelRoute:
    provider: str
    model: str
    api_url: str = ""
    api_key: str = ""
    billed: str = "platform"  # "platform" | "own_key"
    max_tokens: int = 4096
    timeout: float = 90.0
    fallback_models: tuple[str, ...] = ()
    zdr: bool = True


def estimate_cost_usd(provider: str, prompt_tokens: int, completion_tokens: int, model: str = "") -> float:
    p = (provider or "ollama").lower()
    exact = model_rates_per_m(p, model)
    in_rate, out_rate = exact if exact is not None else DEFAULT_RATES_PER_M.get(p, (2.5, 10.0))
    return round((prompt_tokens * in_rate + completion_tokens * out_rate) / 1_000_000.0, 6)


def normalize_message_images(raw_images: Any) -> list[dict[str, str]]:
    """Validate and normalize multimodal image payloads attached to a message."""
    if not raw_images or not isinstance(raw_images, list):
        return []
    normalized: list[dict[str, str]] = []
    for item in raw_images[:MAX_IMAGES_PER_MESSAGE]:
        if not isinstance(item, dict):
            continue
        mime = str(item.get("mime_type") or item.get("media_type") or "").strip().lower()
        if mime == "image/jpg":
            mime = "image/jpeg"
        if mime not in SUPPORTED_IMAGE_MIMES:
            raise ModelCallError(
                f"Unsupported image media type '{mime or 'unknown'}'. Use PNG, JPEG, WebP, or GIF."
            )
        raw_b64 = str(item.get("data_b64") or item.get("data") or "").strip()
        if raw_b64.startswith("data:") and "," in raw_b64:
            raw_b64 = raw_b64.split(",", 1)[1].strip()
        if not raw_b64:
            continue
        try:
            decoded = base64.b64decode(raw_b64, validate=True)
        except (binascii.Error, ValueError):
            raise ModelCallError("Attached image contains invalid base64 data.") from None
        if not decoded:
            continue
        if len(decoded) > MAX_IMAGE_BYTES:
            raise ModelCallError(f"Attached image exceeds the {MAX_IMAGE_BYTES // (1024 * 1024)} MB limit.")
        normalized.append(
            {
                "mime_type": mime,
                "data_b64": base64.b64encode(decoded).decode("ascii"),
                "filename": str(item.get("filename") or "image")[:120],
            }
        )
    return normalized


def estimate_reservation_usd(route: ModelRoute, messages: list[dict[str, Any]]) -> float:
    if route.billed != "platform" or route.provider.lower() == "ollama":
        return 0.0
    text_tokens = sum(len(str(m.get("content") or "")) for m in messages) // 3
    image_count = sum(len(m.get("images") or []) for m in messages if isinstance(m.get("images"), list))
    approx_prompt_tokens = max(64, text_tokens + (image_count * 1600))
    return max(0.0005, estimate_cost_usd(route.provider, approx_prompt_tokens, route.max_tokens, route.model))


def _openai_endpoint(api_url: str) -> str:
    base = (api_url or "https://api.openai.com").rstrip("/")
    if base.endswith("/chat/completions"):
        return base
    return base + "/chat/completions" if base.endswith("/v1") else base + "/v1/chat/completions"


def build_provider_request(
    route: ModelRoute,
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]] | None = None,
    *,
    stream: bool = True,
) -> tuple[str, dict[str, str], dict[str, Any]]:
    """Build exact (url, headers, json_payload) for any supported provider with native tools & vision."""
    provider = (route.provider or "ollama").lower()
    tools = tools or []

    if provider == "ollama":
        base = (route.api_url or "http://127.0.0.1:11434").rstrip("/")
        ollama_messages: list[dict[str, Any]] = []
        for m in messages:
            imgs = normalize_message_images(m.get("images"))
            entry: dict[str, Any] = {"role": m["role"], "content": str(m.get("content") or "")}
            if imgs:
                entry["images"] = [img["data_b64"] for img in imgs]
            ollama_messages.append(entry)
        payload: dict[str, Any] = {
            "model": route.model,
            "messages": ollama_messages,
            "stream": stream,
        }
        if tools:
            payload["tools"] = [
                {"type": "function", "function": {"name": t["name"], "description": t.get("description", ""), "parameters": t.get("inputSchema", {"type": "object", "properties": {}})}}
                for t in tools
            ]
        return f"{base}/api/chat", {"Content-Type": "application/json"}, payload

    if not route.api_key:
        raise ModelCallError("No API key is configured for this provider.")

    if provider == "anthropic":
        system = "\n\n".join(str(m.get("content") or "") for m in messages if m.get("role") == "system")
        turns: list[dict[str, Any]] = []
        for m in messages:
            if m.get("role") == "system":
                continue
            imgs = normalize_message_images(m.get("images"))
            text = str(m.get("content") or "")
            if imgs:
                blocks: list[dict[str, Any]] = [
                    {
                        "type": "image",
                        "source": {
                            "type": "base64",
                            "media_type": img["mime_type"],
                            "data": img["data_b64"],
                        },
                    }
                    for img in imgs
                ]
                if text:
                    blocks.append({"type": "text", "text": text})
                turns.append({"role": m["role"], "content": blocks})
            else:
                turns.append({"role": m["role"], "content": m["content"]})
        base = (route.api_url or "https://api.anthropic.com").rstrip("/")
        payload = {
            "model": route.model,
            "max_tokens": route.max_tokens,
            "messages": turns,
            "stream": stream,
        }
        if system:
            payload["system"] = system
        if tools:
            payload["tools"] = [
                {"name": t["name"], "description": t.get("description", ""), "input_schema": t.get("inputSchema", {"type": "object", "properties": {}})}
                for t in tools
            ]
        headers = {
            "Content-Type": "application/json",
            "x-api-key": route.api_key,
            "anthropic-version": "2023-06-01",
        }
        return f"{base}/v1/messages", headers, payload

    if provider in {"gemini", "google"}:
        system = "\n\n".join(str(m.get("content") or "") for m in messages if m.get("role") == "system")
        contents: list[dict[str, Any]] = []
        for m in messages:
            if m.get("role") == "system":
                continue
            imgs = normalize_message_images(m.get("images"))
            parts: list[dict[str, Any]] = [
                {"inlineData": {"mimeType": img["mime_type"], "data": img["data_b64"]}}
                for img in imgs
            ]
            parts.append({"text": str(m.get("content") or "")})
            contents.append({"role": "model" if m.get("role") == "assistant" else "user", "parts": parts})
        base = (route.api_url or "https://generativelanguage.googleapis.com").rstrip("/")
        action = "streamGenerateContent?alt=sse" if stream else "generateContent"
        payload = {
            "contents": contents,
            "generationConfig": {"maxOutputTokens": route.max_tokens},
        }
        if system:
            payload["system_instruction"] = {"parts": [{"text": system}]}
        if tools:
            payload["tools"] = [{
                "functionDeclarations": [
                    {"name": t["name"], "description": t.get("description", ""), "parameters": t.get("inputSchema", {"type": "object", "properties": {}})}
                    for t in tools
                ]
            }]
        # API key stays strictly in header, never in URL.
        headers = {"Content-Type": "application/json", "x-goog-api-key": route.api_key}
        return f"{base}/v1beta/models/{route.model}:{action}", headers, payload

    # Default: OpenAI / OpenAI-compatible
    openai_messages: list[dict[str, Any]] = []
    for m in messages:
        imgs = normalize_message_images(m.get("images"))
        if imgs:
            content_parts: list[dict[str, Any]] = [{"type": "text", "text": str(m.get("content") or "")}]
            for img in imgs:
                content_parts.append(
                    {
                        "type": "image_url",
                        "image_url": {"url": f"data:{img['mime_type']};base64,{img['data_b64']}"},
                    }
                )
            openai_messages.append({"role": m["role"], "content": content_parts})
        else:
            entry: dict[str, Any] = {"role": m["role"], "content": m.get("content", "")}
            if m.get("tool_calls"):
                entry["tool_calls"] = m["tool_calls"]
            if m.get("tool_call_id"):
                entry["tool_call_id"] = m["tool_call_id"]
            if m.get("name"):
                entry["name"] = m["name"]
            openai_messages.append(entry)
    payload = {
        "model": route.model,
        "messages": openai_messages,
        "max_tokens": route.max_tokens,
        "stream": stream,
    }
    if stream:
        payload["stream_options"] = {"include_usage": True}
    if tools:
        payload["tools"] = [
            {"type": "function", "function": {"name": t["name"], "description": t.get("description", ""), "parameters": t.get("inputSchema", {"type": "object", "properties": {}})}}
            for t in tools
        ]
    headers = {"Content-Type": "application/json", "Authorization": f"Bearer {route.api_key}"}
    if provider == "openrouter":
        public_origin = (os.environ.get("SEED_REFLECTIONS_PUBLIC_ORIGIN") or "https://seedreflections.com").strip()
        headers["HTTP-Referer"] = public_origin
        headers["X-Title"] = "SeedReflections"
        if route.zdr and openrouter_zdr_enabled():
            payload["provider"] = {"zdr": True, "data_collection": "deny"}
        if route.fallback_models:
            deduped = [route.model] + [m for m in route.fallback_models if m and m != route.model]
            payload["models"] = deduped[:3]
        return _openai_endpoint(route.api_url or openrouter_base_url()), headers, payload
    return _openai_endpoint(route.api_url), headers, payload


def discover_ollama_models(*, api_url: str = "", timeout: float = 1.5) -> list[str]:
    """Query a local/configured Ollama server (/api/tags) and return installed model names."""
    base = (api_url or os.environ.get("OLLAMA_HOST") or "http://127.0.0.1:11434").strip().rstrip("/")
    if not base.startswith(("http://", "https://")):
        base = "http://" + base
    host = (urlsplit(base).hostname or "").lower()
    is_loopback = host in {"127.0.0.1", "localhost", "::1"}
    try:
        with httpx.Client(timeout=timeout, trust_env=not is_loopback) as client:
            resp = client.get(f"{base}/api/tags")
            if resp.status_code != 200:
                return []
            payload = resp.json()
    except Exception:
        return []
    found: list[str] = []
    for item in payload.get("models") or []:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or item.get("model") or "").strip()
        if name and name not in found:
            found.append(name)
    return found


class ModelGatewayV2:
    """Governed streaming & native-tool-calling gateway."""

    def __init__(
        self,
        *,
        monthly_budget_usd: float = 50.0,
        kill_switch_fn: Callable[[], bool] | None = None,
        transport_fn: Callable[[ModelRoute, list[dict[str, Any]], list[dict[str, Any]] | None], Iterator[GatewayEvent]] | None = None,
        rate_limiter: WorkspaceRateLimiter | None = None,
    ):
        self.monthly_budget_usd = float(monthly_budget_usd)
        self._kill_switch_fn = kill_switch_fn or (lambda: os.environ.get("SEED_REFLECTIONS_AI_KILL_SWITCH", "0") == "1")
        self._transport_fn = transport_fn
        self.rate_limiter = rate_limiter or WorkspaceRateLimiter()

    def resolve_workspace_key(self, workspace_id: str, provider: str) -> str:
        """Resolve ONLY the user's encrypted workspace key (never falls back to platform keys)."""
        return secret_store.get_credential(workspace_id, provider)

    def resolve_platform_key(self, provider: str) -> str:
        """Resolve SeedReflections' server-configured platform API key (never reads user keys)."""
        p = (provider or "ollama").strip().lower()
        if p == "ollama":
            return ""
        env_map = {
            "openrouter": ("SEED_REFLECTIONS_OPENROUTER_API_KEY", "OPENROUTER_API_KEY"),
            "gemini": ("SEED_REFLECTIONS_GEMINI_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY"),
            "google": ("SEED_REFLECTIONS_GEMINI_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY"),
            "anthropic": ("SEED_REFLECTIONS_ANTHROPIC_API_KEY", "ANTHROPIC_API_KEY"),
            "openai": ("SEED_REFLECTIONS_OPENAI_API_KEY", "OPENAI_API_KEY"),
        }
        for name in env_map.get(p, ()):
            val = (os.environ.get(name) or "").strip()
            if val:
                return val
        managed_provider = (os.environ.get("SEED_REFLECTIONS_MANAGED_PROVIDER") or "").strip().lower()
        managed_key = (os.environ.get("SEED_REFLECTIONS_MANAGED_API_KEY") or "").strip()
        if managed_key and managed_provider in {p, "google" if p == "gemini" else p}:
            return managed_key
        return ""

    def catalog_status(self, workspace_id: str, *, mode: str = "local") -> dict[str, Any]:
        """Return honest availability for both 'Use SeedReflections AI' and 'Use my own model account'."""
        lanes = resolved_lane_catalog()
        curated_ids = [item["id"] for item in OPENROUTER_CURATED_MODELS]
        openrouter_models = list(
            dict.fromkeys(curated_ids + [ln["model"] for ln in lanes] + [ln["fallback"] for ln in lanes])
        )
        presets = [
            ("openrouter", "Auto · Multi-Model (OpenRouter ZDR)", openrouter_models),
            ("gemini", "Gemini", ["gemini-2.5-flash", "gemini-2.5-pro", "gemini-2.0-flash"]),
            ("anthropic", "Claude", ["claude-sonnet-4-20250514", "claude-3-5-haiku-20241022"]),
            ("openai", "OpenAI", ["gpt-4o-mini", "gpt-4o", "o3-mini"]),
            ("ollama", "Ollama (Local)", ["qwen4:35b-a3b", "qwen2.5:7b", "llama3.1:8b", "deepseek-r1:8b", "mistral:7b"]),
        ]
        platform_providers: list[dict[str, Any]] = []
        own_key_providers: list[dict[str, Any]] = []
        default_provider = ""
        default_model = ""
        ollama_ready = False
        installed_ollama: list[str] = []

        for pid, label, models in presets:
            if pid == "ollama":
                ollama_host = (os.environ.get("OLLAMA_HOST") or "").strip()
                ollama_ready = mode == "local" or bool(ollama_host)
                if ollama_ready:
                    installed_ollama = discover_ollama_models(api_url=ollama_host)
                merged_ollama = list(dict.fromkeys(installed_ollama + models))
                platform_providers.append(
                    {
                        "provider": pid,
                        "label": label,
                        "available": ollama_ready,
                        "models": merged_ollama,
                        "installed_models": installed_ollama,
                        "note": (
                            f"{len(installed_ollama)} local model(s) detected in Ollama"
                            if installed_ollama
                            else ("Local model runtime on this machine" if ollama_ready else "Not configured")
                        ),
                    }
                )
            else:
                has_platform = bool(self.resolve_platform_key(pid))
                platform_providers.append(
                    {
                        "provider": pid,
                        "label": label,
                        "available": has_platform,
                        "models": models,
                        "note": (
                            "Auto-routes across Gemini 4 Neon, Claude, Codex, GLM & DeepSeek (ZDR)"
                            if (pid == "openrouter" and has_platform)
                            else ("Ready via SeedReflections AI" if has_platform else "Not configured on server")
                        ),
                    }
                )
                has_user_key = bool(self.resolve_workspace_key(workspace_id, pid))
                own_key_providers.append(
                    {
                        "provider": pid,
                        "label": "OpenRouter (Multi-Model)" if pid == "openrouter" else label,
                        "connected": has_user_key,
                        "models": models,
                    }
                )

        # Prefer first configured platform cloud provider (OpenRouter Auto first when present);
        # otherwise local Ollama only when actually ready.
        for item in platform_providers:
            if item["provider"] != "ollama" and item["available"]:
                default_provider = item["provider"]
                default_model = item["models"][0]
                break
        if not default_provider and ollama_ready:
            default_provider = "ollama"
            default_model = installed_ollama[0] if installed_ollama else "qwen2.5:7b"

        any_platform_cloud = any(p["provider"] != "ollama" and p["available"] for p in platform_providers)
        platform_available = any_platform_cloud or ollama_ready
        any_own_connected = any(p["connected"] for p in own_key_providers)
        return {
            "platform_ai": {
                "label": "Use SeedReflections AI",
                "available": platform_available,
                "cloud_configured": any_platform_cloud,
                "default_provider": default_provider,
                "default_model": default_model,
                "providers": platform_providers,
                "routing_lanes": lanes,
                "curated_models": OPENROUTER_CURATED_MODELS,
                "zdr_enforced": openrouter_zdr_enabled(),
            },
            "own_key": {
                "label": "Use my own model account",
                "providers": own_key_providers,
                "any_connected": any_own_connected,
            },
            "any_ready": platform_available or any_own_connected,
            "connection_note": (
                "A model key runs new tasks inside SeedReflections; it does not import past chats "
                "from that provider. Use SeedBridge or Upload Doc to bring in history."
            ),
        }

    def _enforce_budget_and_reserve(self, route: ModelRoute, messages: list[dict[str, Any]], caller: str) -> tuple[str, float]:
        if self._kill_switch_fn():
            raise ModelCallError("Outbound AI calls are paused by the emergency kill switch.")
        call_id = spend_ledger.new_call_id()
        if route.billed != "platform":
            return call_id, 0.0

        # Fail closed if prior spend could not be recorded or unresolved pending charges remain.
        if spend_ledger.has_unrecorded():
            if not spend_ledger.flush_held():
                raise ModelCallError("Platform AI spending ledger has unrecorded charges; managed calls are paused.")
        if spend_ledger.pending_calls():
            raise ModelCallError("Platform AI spending ledger has unsettled pending calls; managed calls are paused.")

        try:
            current = spend_ledger.month_total("platform")
        except Exception:
            raise ModelCallError("Platform AI spending ledger is unreadable; managed calls are paused.") from None

        reserved = estimate_reservation_usd(route, messages)
        if self.monthly_budget_usd > 0 and (current["cost_usd"] + reserved) > self.monthly_budget_usd:
            raise ModelCallError("Monthly platform AI budget cap reached. Switch to own-key or local Ollama to continue.")

        try:
            spend_ledger.reserve(call_id, route.provider, route.model, caller, reserved)
        except Exception:
            raise ModelCallError("Could not reserve platform AI spend; call was not sent.") from None
        return call_id, reserved

    def _settle_spend(self, route: ModelRoute, call_id: str, caller: str, prompt_tokens: int, completion_tokens: int) -> float:
        cost = estimate_cost_usd(route.provider, prompt_tokens, completion_tokens, route.model)
        try:
            spend_ledger.settle(
                call_id, prompt_tokens, completion_tokens, cost,
                provider=route.provider, model=route.model, billed=route.billed, caller=caller,
            )
        except Exception:
            if route.billed == "platform":
                spend_ledger.hold(route.provider, route.model, prompt_tokens, completion_tokens, cost, route.billed, caller, call_id=call_id)
        return cost

    def stream_chat(
        self,
        route: ModelRoute,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        *,
        caller: str = "workspace_stream",
    ) -> Iterator[GatewayEvent]:
        """Yield GatewayEvents (delta / tool_call / done) with spend governance."""
        if not route.model:
            raise ModelCallError("No model is selected.")
        call_id, _reserved = self._enforce_budget_and_reserve(route, messages, caller)

        prompt_tokens = 0
        completion_tokens = 0
        candidate_routes = [route] + [
            ModelRoute(
                provider=route.provider,
                model=fb_model,
                api_url=route.api_url,
                api_key=route.api_key,
                billed=route.billed,
                max_tokens=route.max_tokens,
                timeout=route.timeout,
                fallback_models=(),
                zdr=route.zdr,
            )
            for fb_model in route.fallback_models
            if fb_model and fb_model != route.model
        ]
        active_route = route
        actual_model = route.model
        emitted_any = False
        try:
            for idx, cand in enumerate(candidate_routes):
                active_route = cand
                actual_model = cand.model
                try:
                    stream = self._transport_fn(cand, messages, tools) if self._transport_fn else self._http_stream(cand, messages, tools)
                    for event in stream:
                        if event.kind == "done":
                            prompt_tokens = event.prompt_tokens
                            completion_tokens = event.completion_tokens
                            if event.model:
                                actual_model = event.model
                            continue
                        emitted_any = True
                        yield event
                    break
                except ModelCallError as exc:
                    has_next = (idx + 1) < len(candidate_routes)
                    if has_next and not emitted_any and not exc.charge_unknown:
                        continue
                    raise
        except ModelCallError as exc:
            if route.billed == "platform" and not exc.charge_unknown:
                # Request never reached provider or failed cleanly: settle at $0.
                self._settle_spend(active_route, call_id, caller, 0, 0)
            raise
        except Exception:
            raise ModelCallError("The model provider connection failed unexpectedly.", charge_unknown=True) from None

        final_cost = self._settle_spend(active_route, call_id, caller, prompt_tokens, completion_tokens)
        yield GatewayEvent(
            kind="done",
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            cost_usd=final_cost,
            call_id=call_id,
            model=actual_model or active_route.model,
        )

    def _http_stream(
        self,
        route: ModelRoute,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None,
    ) -> Iterator[GatewayEvent]:
        try:
            url, headers, payload = build_provider_request(route, messages, tools, stream=True)
        except ModelCallError:
            raise
        except Exception as exc:
            raise ModelCallError(f"Could not prepare model request: {exc}", charge_unknown=False) from None
        provider = (route.provider or "ollama").lower()
        prompt_tokens = 0
        completion_tokens = 0
        responded_model = route.model
        pending_tool_calls: dict[int, dict[str, str]] = {}

        try:
            with httpx.Client(timeout=route.timeout) as client:
                with client.stream("POST", url, headers=headers, json=payload) as resp:
                    if resp.status_code >= 400:
                        raise ModelCallError(f"The model provider returned HTTP {resp.status_code}.", charge_unknown=False)
                    for raw_line in resp.iter_lines():
                        line = (raw_line or "").strip()
                        if not line:
                            continue
                        if provider == "ollama":
                            chunk = json.loads(line)
                            if chunk.get("model"):
                                responded_model = str(chunk["model"])
                            msg = chunk.get("message") or {}
                            if msg.get("content"):
                                yield GatewayEvent(kind="delta", text=str(msg["content"]))
                            for tc in msg.get("tool_calls") or []:
                                fn = tc.get("function") or {}
                                args = fn.get("arguments")
                                if isinstance(args, str):
                                    args = json.loads(args) if args.strip() else {}
                                yield GatewayEvent(kind="tool_call", tool_call=ToolCall(id=tc.get("id") or "tc", name=str(fn.get("name") or ""), arguments=args if isinstance(args, dict) else {}))
                            if chunk.get("done"):
                                prompt_tokens = int(chunk.get("prompt_eval_count") or 0)
                                completion_tokens = int(chunk.get("eval_count") or 0)
                            continue

                        if not line.startswith("data:"):
                            continue
                        data_str = line[5:].strip()
                        if data_str == "[DONE]":
                            break
                        chunk = json.loads(data_str)

                        if provider == "anthropic":
                            ctype = chunk.get("type")
                            if ctype == "message_start":
                                msg_obj = chunk.get("message") or {}
                                if msg_obj.get("model"):
                                    responded_model = str(msg_obj["model"])
                                usage = msg_obj.get("usage") or {}
                                prompt_tokens = int(usage.get("input_tokens") or 0)
                            elif ctype == "content_block_start":
                                block = chunk.get("content_block") or {}
                                if block.get("type") == "tool_use":
                                    idx = int(chunk.get("index", 0))
                                    pending_tool_calls[idx] = {"id": str(block.get("id") or f"tc_{idx}"), "name": str(block.get("name") or ""), "args": ""}
                            elif ctype == "content_block_delta":
                                delta = chunk.get("delta") or {}
                                if delta.get("type") == "text_delta" and delta.get("text"):
                                    yield GatewayEvent(kind="delta", text=str(delta["text"]))
                                elif delta.get("type") == "input_json_delta":
                                    idx = int(chunk.get("index", 0))
                                    if idx in pending_tool_calls:
                                        pending_tool_calls[idx]["args"] += str(delta.get("partial_json") or "")
                            elif ctype == "message_delta":
                                usage = chunk.get("usage") or {}
                                completion_tokens = int(usage.get("output_tokens") or completion_tokens)
                        elif provider in {"gemini", "google"}:
                            if chunk.get("modelVersion"):
                                responded_model = str(chunk["modelVersion"])
                            for cand in chunk.get("candidates") or []:
                                for part in (cand.get("content") or {}).get("parts") or []:
                                    if part.get("text"):
                                        yield GatewayEvent(kind="delta", text=str(part["text"]))
                                    if part.get("functionCall"):
                                        fc = part["functionCall"]
                                        yield GatewayEvent(kind="tool_call", tool_call=ToolCall(id=f"gem_{fc.get('name', 'call')}", name=str(fc.get("name") or ""), arguments=dict(fc.get("args") or {})))
                            usage = chunk.get("usageMetadata") or {}
                            if usage:
                                prompt_tokens = int(usage.get("promptTokenCount") or prompt_tokens)
                                completion_tokens = int(usage.get("candidatesTokenCount") or completion_tokens)
                        else:
                            # OpenAI / OpenAI-compatible (including OpenRouter — returns actual served model)
                            if chunk.get("model"):
                                responded_model = str(chunk["model"])
                            for choice in chunk.get("choices") or []:
                                delta = choice.get("delta") or {}
                                if delta.get("content"):
                                    yield GatewayEvent(kind="delta", text=str(delta["content"]))
                                for tc in delta.get("tool_calls") or []:
                                    idx = int(tc.get("index", 0))
                                    slot = pending_tool_calls.setdefault(idx, {"id": f"tc_{idx}", "name": "", "args": ""})
                                    if tc.get("id"):
                                        slot["id"] = str(tc["id"])
                                    fn = tc.get("function") or {}
                                    if fn.get("name"):
                                        slot["name"] += str(fn["name"])
                                    if fn.get("arguments"):
                                        slot["args"] += str(fn["arguments"])
                            usage = chunk.get("usage") or {}
                            if usage:
                                prompt_tokens = int(usage.get("prompt_tokens") or prompt_tokens)
                                completion_tokens = int(usage.get("completion_tokens") or completion_tokens)
        except ModelCallError:
            raise
        except httpx.ConnectError:
            raise ModelCallError("The model provider could not be reached.", charge_unknown=False) from None
        except httpx.TimeoutException:
            raise ModelCallError("The model provider did not answer in time.", charge_unknown=True) from None
        except Exception:
            raise ModelCallError("The model provider returned an unreadable stream.", charge_unknown=True) from None

        for idx in sorted(pending_tool_calls):
            slot = pending_tool_calls[idx]
            raw_args = slot["args"].strip()
            if not raw_args:
                parsed: dict[str, Any] = {}
            else:
                try:
                    loaded = json.loads(raw_args)
                    parsed = loaded if isinstance(loaded, dict) else {"__tool_args_error__": "Tool call arguments must be a JSON object."}
                except ValueError:
                    try:
                        loaded = json.loads(raw_args, strict=False)
                        parsed = loaded if isinstance(loaded, dict) else {"__tool_args_error__": "Tool call arguments must be a JSON object."}
                    except ValueError:
                        parsed = {
                            "__tool_args_error__": (
                                f"Tool call arguments for '{slot['name']}' were truncated or malformed JSON "
                                f"({len(raw_args)} chars). Retry with concise, valid JSON."
                            )
                        }
            yield GatewayEvent(
                kind="tool_call",
                tool_call=ToolCall(id=slot["id"], name=slot["name"], arguments=parsed),
            )
        yield GatewayEvent(
            kind="done",
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            model=responded_model,
        )
