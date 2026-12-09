"""Concrete OAuthConnector adapters proving provider-neutral portability.

Google Drive, Google Calendar, and GitHub share the exact same PKCE/state/encrypted-token
lifecycle from OAuthConnector with zero duplicated authentication code. GitHub also supports
an encrypted read-only Personal Access Token (PAT) fallback so workspaces can inspect their
repositories immediately without waiting for a server-wide GitHub OAuth app.
"""
from __future__ import annotations

import json
import os
from typing import Any, Callable

import httpx

import secret_store
from scia_connectors.base import ConnectorCapability, OAuthConnector, OAuthStateStore, TokenExchangeFn

GitHubVerifyFn = Callable[[str], dict[str, Any]]


def _google_drive_client_id() -> str:
    return (
        os.environ.get("GOOGLE_DRIVE_CLIENT_ID", "").strip()
        or os.environ.get("SEED_REFLECTIONS_GOOGLE_CLIENT_ID", "").strip()
    )


def _google_drive_client_secret() -> str:
    return (
        os.environ.get("GOOGLE_DRIVE_CLIENT_SECRET", "").strip()
        or os.environ.get("SEED_REFLECTIONS_GOOGLE_CLIENT_SECRET", "").strip()
    )


def _google_calendar_client_id() -> str:
    return (
        os.environ.get("GOOGLE_CALENDAR_CLIENT_ID", "").strip()
        or _google_drive_client_id()
    )


def _google_calendar_client_secret() -> str:
    return (
        os.environ.get("GOOGLE_CALENDAR_CLIENT_SECRET", "").strip()
        or _google_drive_client_secret()
    )


class GoogleDriveConnector(OAuthConnector):
    provider_id = "google_drive"
    display_name = "Google Drive"
    authorize_url = "https://accounts.google.com/o/oauth2/v2/auth"
    token_url = "https://oauth2.googleapis.com/token"
    default_scopes = ("https://www.googleapis.com/auth/drive.readonly",)
    data_types = ("documents", "pdfs", "markdown", "exports")
    extra_auth_params = {"access_type": "offline", "prompt": "consent"}

    def __init__(self, *, token_exchange_fn: TokenExchangeFn | None = None):
        super().__init__(
            client_id_fn=_google_drive_client_id,
            client_secret_fn=_google_drive_client_secret,
            token_exchange_fn=token_exchange_fn,
        )


class GoogleCalendarConnector(OAuthConnector):
    provider_id = "google_calendar"
    display_name = "Google Calendar"
    authorize_url = "https://accounts.google.com/o/oauth2/v2/auth"
    token_url = "https://oauth2.googleapis.com/token"
    default_scopes = ("https://www.googleapis.com/auth/calendar.readonly",)
    data_types = ("events", "meetings", "schedules")
    extra_auth_params = {"access_type": "offline", "prompt": "consent"}

    def __init__(self, *, token_exchange_fn: TokenExchangeFn | None = None):
        super().__init__(
            client_id_fn=_google_calendar_client_id,
            client_secret_fn=_google_calendar_client_secret,
            token_exchange_fn=token_exchange_fn,
        )


def _default_github_verify(token: str) -> dict[str, Any]:
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "SeedReflections-Workspace/2.0",
    }
    with httpx.Client(timeout=15.0) as client:
        resp = client.get("https://api.github.com/user", headers=headers)
    if resp.status_code == 401:
        raise ValueError("GitHub rejected this token (HTTP 401). Check that the Personal Access Token is valid and not expired.")
    if resp.status_code == 403:
        raise ValueError("GitHub denied access for this token (HTTP 403). Check token scopes or rate limits.")
    if resp.status_code >= 400:
        raise RuntimeError(f"GitHub verification failed with HTTP {resp.status_code}.")
    data = resp.json() if resp.content else {}
    login = str(data.get("login") or "").strip()
    if not login:
        raise ValueError("GitHub did not return an account login for this token.")
    raw_scopes = str(resp.headers.get("X-OAuth-Scopes") or "").strip()
    scopes = [s.strip() for s in raw_scopes.split(",") if s.strip()] if raw_scopes else ["personal_access_token"]
    return {"login": login, "name": str(data.get("name") or "").strip(), "scopes": scopes}


class GitHubConnector(OAuthConnector):
    provider_id = "github"
    display_name = "GitHub"
    authorize_url = "https://github.com/login/oauth/authorize"
    token_url = "https://github.com/login/oauth/access_token"
    default_scopes = ("read:user", "repo:status")
    data_types = ("repositories", "issues", "pull_requests", "markdown")
    extra_auth_params = {}

    def __init__(
        self,
        *,
        token_exchange_fn: TokenExchangeFn | None = None,
        github_verify_fn: GitHubVerifyFn | None = None,
    ):
        super().__init__(
            client_id_fn=lambda: os.environ.get("GITHUB_OAUTH_CLIENT_ID", ""),
            client_secret_fn=lambda: os.environ.get("GITHUB_OAUTH_CLIENT_SECRET", ""),
            token_exchange_fn=token_exchange_fn,
        )
        self._github_verify_fn = github_verify_fn

    def probe(self, state_store: OAuthStateStore, workspace_id: str) -> ConnectorCapability:
        meta = state_store.get_connection_meta(workspace_id, self.provider_id)
        cred_status = secret_store.credential_status(workspace_id, self._secret_key_name())
        if meta and cred_status.get("credential_configured"):
            granted = tuple(meta.get("granted_scopes") or ())
            is_pat = (not self.is_configured()) or ("personal_access_token" in granted)
            account = str(meta.get("account_label") or self.display_name).strip()
            label = f"@{account}" if account and account != self.display_name and not account.startswith("@") else account
            return ConnectorCapability(
                provider_id=self.provider_id,
                display_name=self.display_name,
                transport="rest_api_pat" if is_pat else "oauth2_pkce",
                auth_method="personal_access_token" if is_pat else "oauth2_authorization_code_pkce",
                status="connected",
                scopes=self.default_scopes,
                granted_scopes=granted,
                data_types=self.data_types,
                detail=f"Connected ({label}) · read-only repository tools active.",
                connected_at=meta.get("connected_at"),
            )
        return super().probe(state_store, workspace_id)

    def connect_personal_token(
        self,
        state_store: OAuthStateStore,
        workspace_id: str,
        token: str,
        *,
        deployment_mode: str = "local",
    ) -> ConnectorCapability:
        cleaned = (token or "").strip()
        if len(cleaned) < 10 or any(ch.isspace() for ch in cleaned):
            raise ValueError("Provide a valid GitHub Personal Access Token (no spaces or newlines).")
        verify = self._github_verify_fn or _default_github_verify
        info = verify(cleaned)
        login = str(info.get("login") or "").strip() or "github-user"
        scopes = [str(s).strip() for s in (info.get("scopes") or ["personal_access_token"]) if str(s).strip()]
        if "personal_access_token" not in scopes:
            scopes.append("personal_access_token")
        bundle = json.dumps(
            {
                "access_token": cleaned,
                "refresh_token": "",
                "token_type": "Bearer",
                "auth_method": "personal_access_token",
                "account_label": login,
            },
            separators=(",", ":"),
        )
        secret_store.set_credential(workspace_id, self._secret_key_name(), bundle, deployment_mode=deployment_mode)
        state_store.save_connection_meta(
            workspace_id,
            self.provider_id,
            account_label=login,
            granted_scopes=scopes,
            expires_at=None,
        )
        return self.probe(state_store, workspace_id)


def default_connectors(
    *,
    token_exchange_fn: TokenExchangeFn | None = None,
    github_verify_fn: GitHubVerifyFn | None = None,
) -> dict[str, OAuthConnector]:
    drive = GoogleDriveConnector(token_exchange_fn=token_exchange_fn)
    calendar = GoogleCalendarConnector(token_exchange_fn=token_exchange_fn)
    github = GitHubConnector(token_exchange_fn=token_exchange_fn, github_verify_fn=github_verify_fn)
    return {
        drive.provider_id: drive,
        calendar.provider_id: calendar,
        github.provider_id: github,
    }
