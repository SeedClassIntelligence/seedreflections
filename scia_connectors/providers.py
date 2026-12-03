"""Concrete OAuthConnector adapters proving provider-neutral portability.

Both Google Drive and GitHub share the exact same PKCE/state/encrypted-token
lifecycle from OAuthConnector with zero duplicated authentication code.
"""
from __future__ import annotations

import os

from scia_connectors.base import OAuthConnector, TokenExchangeFn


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
            client_id_fn=lambda: os.environ.get("GOOGLE_DRIVE_CLIENT_ID", ""),
            client_secret_fn=lambda: os.environ.get("GOOGLE_DRIVE_CLIENT_SECRET", ""),
            token_exchange_fn=token_exchange_fn,
        )


class GitHubConnector(OAuthConnector):
    provider_id = "github"
    display_name = "GitHub"
    authorize_url = "https://github.com/login/oauth/authorize"
    token_url = "https://github.com/login/oauth/access_token"
    default_scopes = ("read:user", "repo:status")
    data_types = ("repositories", "issues", "pull_requests", "markdown")
    extra_auth_params = {}

    def __init__(self, *, token_exchange_fn: TokenExchangeFn | None = None):
        super().__init__(
            client_id_fn=lambda: os.environ.get("GITHUB_OAUTH_CLIENT_ID", ""),
            client_secret_fn=lambda: os.environ.get("GITHUB_OAUTH_CLIENT_SECRET", ""),
            token_exchange_fn=token_exchange_fn,
        )


def default_connectors(*, token_exchange_fn: TokenExchangeFn | None = None) -> dict[str, OAuthConnector]:
    drive = GoogleDriveConnector(token_exchange_fn=token_exchange_fn)
    github = GitHubConnector(token_exchange_fn=token_exchange_fn)
    return {
        drive.provider_id: drive,
        github.provider_id: github,
    }
