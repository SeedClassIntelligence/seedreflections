"""Provider-neutral OAuth 2.0 + PKCE connector framework for SeedReflections.

Implements CONNECTOR_ARCHITECTURE.md:
  - Live capability probing (never claims an unconfigured catalog entry is live)
  - PKCE (S256) + state bound to (user_id, workspace_id, provider, redirect_uri)
  - Single-use 10-minute transactions preventing CSRF and replay
  - Encrypted token persistence via secret_store.py (never returned to browsers)
  - Clean disconnect revoking tokens without deleting already-imported evidence
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import sqlite3
import time
import urllib.parse
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

import httpx

import secret_store

TX_TTL_SECONDS = 600


@dataclass(frozen=True)
class ConnectorCapability:
    provider_id: str
    display_name: str
    transport: str
    auth_method: str
    status: str  # available | configuration_required | authorization_required | connected | limited | unavailable
    scopes: tuple[str, ...]
    data_types: tuple[str, ...]
    detail: str
    connected_at: str | None = None
    granted_scopes: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "provider_id": self.provider_id,
            "display_name": self.display_name,
            "transport": self.transport,
            "auth_method": self.auth_method,
            "status": self.status,
            "scopes": list(self.scopes),
            "granted_scopes": list(self.granted_scopes),
            "data_types": list(self.data_types),
            "detail": self.detail,
            "connected_at": self.connected_at,
        }


def pkce_challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


class OAuthStateStore:
    """SQLite-backed PKCE transaction & connection metadata store."""

    def __init__(self, db_path: str | Path):
        self.db_path = Path(db_path)

    def _connect(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.db_path, timeout=15)
        conn.row_factory = sqlite3.Row
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS oauth_transactions (
                state_digest TEXT PRIMARY KEY,
                workspace_id TEXT NOT NULL,
                user_id TEXT NOT NULL,
                provider_id TEXT NOT NULL,
                code_verifier TEXT NOT NULL,
                redirect_uri TEXT NOT NULL,
                scopes_json TEXT NOT NULL,
                expires_at INTEGER NOT NULL,
                consumed_at INTEGER
            );
            CREATE TABLE IF NOT EXISTS oauth_connections (
                workspace_id TEXT NOT NULL,
                provider_id TEXT NOT NULL,
                account_label TEXT NOT NULL DEFAULT '',
                granted_scopes_json TEXT NOT NULL DEFAULT '[]',
                expires_at INTEGER,
                connected_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (workspace_id, provider_id)
            );
            """
        )
        return conn

    def create_transaction(
        self,
        workspace_id: str,
        user_id: str,
        provider_id: str,
        redirect_uri: str,
        scopes: tuple[str, ...],
    ) -> tuple[str, str]:
        state = "sroauth_" + secrets.token_urlsafe(24)
        verifier = secrets.token_urlsafe(48)
        now = int(time.time())
        with closing(self._connect()) as conn, conn:
            conn.execute(
                """INSERT INTO oauth_transactions(
                       state_digest, workspace_id, user_id, provider_id,
                       code_verifier, redirect_uri, scopes_json, expires_at
                   ) VALUES(?, ?, ?, ?, ?, ?, ?, ?)""",
                (_digest(state), workspace_id, user_id, provider_id, verifier, redirect_uri, json.dumps(list(scopes)), now + TX_TTL_SECONDS),
            )
        return state, verifier

    def consume_transaction(
        self,
        state: str,
        workspace_id: str,
        user_id: str,
        provider_id: str,
    ) -> dict[str, Any] | None:
        if not isinstance(state, str) or not state.startswith("sroauth_"):
            return None
        digest = _digest(state)
        now = int(time.time())
        with closing(self._connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT * FROM oauth_transactions WHERE state_digest = ?",
                (digest,),
            ).fetchone()
            if not row or not hmac.compare_digest(row["state_digest"], digest):
                return None
            if row["consumed_at"] is not None or int(row["expires_at"]) <= now:
                return None
            if row["workspace_id"] != workspace_id or row["user_id"] != user_id or row["provider_id"] != provider_id:
                return None
            conn.execute("UPDATE oauth_transactions SET consumed_at = ? WHERE state_digest = ?", (now, digest))
            return {
                "code_verifier": row["code_verifier"],
                "redirect_uri": row["redirect_uri"],
                "scopes": json.loads(row["scopes_json"]),
            }

    def save_connection_meta(
        self,
        workspace_id: str,
        provider_id: str,
        *,
        account_label: str = "",
        granted_scopes: list[str] | None = None,
        expires_at: int | None = None,
    ) -> None:
        now_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        with closing(self._connect()) as conn, conn:
            conn.execute(
                """INSERT INTO oauth_connections(workspace_id, provider_id, account_label, granted_scopes_json, expires_at, connected_at, updated_at)
                   VALUES(?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(workspace_id, provider_id) DO UPDATE SET
                     account_label = excluded.account_label,
                     granted_scopes_json = excluded.granted_scopes_json,
                     expires_at = excluded.expires_at,
                     updated_at = excluded.updated_at""",
                (workspace_id, provider_id, account_label, json.dumps(granted_scopes or []), expires_at, now_iso, now_iso),
            )

    def get_connection_meta(self, workspace_id: str, provider_id: str) -> dict[str, Any] | None:
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT * FROM oauth_connections WHERE workspace_id = ? AND provider_id = ?",
                (workspace_id, provider_id),
            ).fetchone()
        if not row:
            return None
        d = dict(row)
        d["granted_scopes"] = json.loads(d.pop("granted_scopes_json") or "[]")
        return d

    def delete_connection_meta(self, workspace_id: str, provider_id: str) -> bool:
        with closing(self._connect()) as conn, conn:
            return (
                conn.execute(
                    "DELETE FROM oauth_connections WHERE workspace_id = ? AND provider_id = ?",
                    (workspace_id, provider_id),
                ).rowcount
                > 0
            )


TokenExchangeFn = Callable[[str, dict[str, str]], dict[str, Any]]


class OAuthConnector:
    """Reusable OAuth 2.0 + PKCE connector base class."""

    provider_id: str = ""
    display_name: str = ""
    authorize_url: str = ""
    token_url: str = ""
    default_scopes: tuple[str, ...] = ()
    data_types: tuple[str, ...] = ()
    extra_auth_params: dict[str, str] = {}

    def __init__(
        self,
        *,
        client_id_fn: Callable[[], str],
        client_secret_fn: Callable[[], str],
        token_exchange_fn: TokenExchangeFn | None = None,
    ):
        self._client_id_fn = client_id_fn
        self._client_secret_fn = client_secret_fn
        self._token_exchange_fn = token_exchange_fn

    def is_configured(self) -> bool:
        return bool(self._client_id_fn().strip() and self._client_secret_fn().strip())

    def _secret_key_name(self) -> str:
        return f"oauth:{self.provider_id}"

    def probe(self, state_store: OAuthStateStore, workspace_id: str) -> ConnectorCapability:
        if not self.is_configured():
            return ConnectorCapability(
                provider_id=self.provider_id,
                display_name=self.display_name,
                transport="oauth2_pkce",
                auth_method="oauth2_authorization_code_pkce",
                status="configuration_required",
                scopes=self.default_scopes,
                data_types=self.data_types,
                detail=f"Set {self.display_name} OAuth client credentials on the server to enable.",
            )
        meta = state_store.get_connection_meta(workspace_id, self.provider_id)
        cred_status = secret_store.credential_status(workspace_id, self._secret_key_name())
        if meta and cred_status.get("credential_configured"):
            return ConnectorCapability(
                provider_id=self.provider_id,
                display_name=self.display_name,
                transport="oauth2_pkce",
                auth_method="oauth2_authorization_code_pkce",
                status="connected",
                scopes=self.default_scopes,
                granted_scopes=tuple(meta.get("granted_scopes") or ()),
                data_types=self.data_types,
                detail=f"Connected ({meta.get('account_label') or self.display_name}).",
                connected_at=meta.get("connected_at"),
            )
        return ConnectorCapability(
            provider_id=self.provider_id,
            display_name=self.display_name,
            transport="oauth2_pkce",
            auth_method="oauth2_authorization_code_pkce",
            status="authorization_required",
            scopes=self.default_scopes,
            data_types=self.data_types,
            detail="Configured on server; sign in to authorize scoped access.",
        )

    def start_authorization(
        self,
        state_store: OAuthStateStore,
        workspace_id: str,
        user_id: str,
        redirect_uri: str,
    ) -> dict[str, Any]:
        if not self.is_configured():
            raise RuntimeError(f"{self.display_name} OAuth credentials are not configured on this deployment")
        state, verifier = state_store.create_transaction(
            workspace_id, user_id, self.provider_id, redirect_uri, self.default_scopes
        )
        params = {
            "client_id": self._client_id_fn().strip(),
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": " ".join(self.default_scopes),
            "state": state,
            "code_challenge": pkce_challenge(verifier),
            "code_challenge_method": "S256",
            **self.extra_auth_params,
        }
        return {
            "provider_id": self.provider_id,
            "state": state,
            "authorize_url": f"{self.authorize_url}?{urllib.parse.urlencode(params)}",
            "scopes": list(self.default_scopes),
        }

    def finish_authorization(
        self,
        state_store: OAuthStateStore,
        workspace_id: str,
        user_id: str,
        *,
        state: str,
        code: str,
        deployment_mode: str = "local",
    ) -> ConnectorCapability:
        if not self.is_configured():
            raise RuntimeError(f"{self.display_name} OAuth credentials are not configured")
        tx = state_store.consume_transaction(state, workspace_id, user_id, self.provider_id)
        if not tx:
            raise ValueError("OAuth state is invalid, expired, foreign, or already used")

        form = {
            "client_id": self._client_id_fn().strip(),
            "client_secret": self._client_secret_fn().strip(),
            "code": code.strip(),
            "redirect_uri": tx["redirect_uri"],
            "grant_type": "authorization_code",
            "code_verifier": tx["code_verifier"],
        }
        token_payload = self._exchange(form)
        access_token = str(token_payload.get("access_token") or "").strip()
        if not access_token:
            raise RuntimeError("OAuth provider did not return an access_token")

        bundle = json.dumps(
            {
                "access_token": access_token,
                "refresh_token": str(token_payload.get("refresh_token") or ""),
                "token_type": str(token_payload.get("token_type") or "Bearer"),
            },
            separators=(",", ":"),
        )
        secret_store.set_credential(workspace_id, self._secret_key_name(), bundle, deployment_mode=deployment_mode)

        granted_raw = str(token_payload.get("scope") or "").replace(",", " ").split()
        granted = granted_raw or list(tx["scopes"])
        expires_in = token_payload.get("expires_in")
        expires_at = int(time.time()) + int(expires_in) if isinstance(expires_in, (int, float)) else None
        state_store.save_connection_meta(
            workspace_id,
            self.provider_id,
            account_label=str(token_payload.get("account_label") or self.display_name),
            granted_scopes=granted,
            expires_at=expires_at,
        )
        return self.probe(state_store, workspace_id)

    def disconnect(self, state_store: OAuthStateStore, workspace_id: str) -> bool:
        removed_secret = secret_store.delete_credential(workspace_id, self._secret_key_name())
        removed_meta = state_store.delete_connection_meta(workspace_id, self.provider_id)
        return removed_secret or removed_meta

    def _exchange(self, form: dict[str, str]) -> dict[str, Any]:
        if self._token_exchange_fn is not None:
            return self._token_exchange_fn(self.token_url, form)
        with httpx.Client(timeout=20.0) as client:
            resp = client.post(
                self.token_url,
                data=form,
                headers={"Accept": "application/json"},
            )
            if resp.status_code >= 400:
                raise RuntimeError(f"OAuth token exchange failed with HTTP {resp.status_code}")
            return resp.json()
