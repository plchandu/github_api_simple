"""GitHub App OAuth Device Authorization Flow and secure token storage."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import json
import logging
import time
from typing import Callable, Optional
import webbrowser

import requests

try:
    import keyring
    from keyring.errors import KeyringError
except ImportError:  # pragma: no cover - optional fallback
    keyring = None
    KeyringError = Exception

logger = logging.getLogger(__name__)

_KEYRING_SERVICE = "github_python_package_inventory"
_DEVICE_GRANT_TYPE = "urn:ietf:params:oauth:grant-type:device_code"


class AuthenticationError(RuntimeError):
    """Base error for GitHub Device Flow authentication failures."""


class AuthorizationDeclinedError(AuthenticationError):
    """Raised when the user declines authorization in the browser."""


class DeviceCodeExpiredError(AuthenticationError):
    """Raised when the device code expires before authorization completes."""


@dataclass
class AuthToken:
    """OAuth access token (and optional refresh token) returned by GitHub."""

    access_token: str
    token_type: str = "bearer"
    expires_at: Optional[float] = None
    refresh_token: Optional[str] = None
    refresh_token_expires_at: Optional[float] = None

    def is_expired(self, skew_seconds: int = 60) -> bool:
        if self.expires_at is None:
            return False
        return time.time() >= (self.expires_at - skew_seconds)

    def can_refresh(self) -> bool:
        if not self.refresh_token:
            return False
        if self.refresh_token_expires_at is None:
            return True
        return time.time() < (self.refresh_token_expires_at - 60)


class SecureTokenStore:
    """Stores and retrieves tokens securely via OS keyring (never in files or logs)."""

    def __init__(self, enabled: bool = True) -> None:
        self.enabled = enabled and keyring is not None

    @staticmethod
    def _account_key(web_base_url: str, client_id: str) -> str:
        return f"{web_base_url.rstrip('/')}|{client_id}"

    def load(self, web_base_url: str, client_id: str) -> Optional[AuthToken]:
        if not self.enabled:
            return None
        try:
            raw = keyring.get_password(_KEYRING_SERVICE, self._account_key(web_base_url, client_id))
            if not raw:
                return None
            return AuthToken(**json.loads(raw))
        except (KeyringError, json.JSONDecodeError, TypeError) as exc:
            logger.debug("Secure token store read unavailable: %s", exc)
            return None

    def save(self, web_base_url: str, client_id: str, token: AuthToken) -> None:
        if not self.enabled:
            return
        try:
            payload = json.dumps(asdict(token))
            keyring.set_password(
                _KEYRING_SERVICE,
                self._account_key(web_base_url, client_id),
                payload,
            )
        except KeyringError as exc:
            logger.debug("Secure token store write unavailable: %s", exc)

    def clear(self, web_base_url: str, client_id: str) -> None:
        if not self.enabled:
            return
        try:
            keyring.delete_password(_KEYRING_SERVICE, self._account_key(web_base_url, client_id))
        except KeyringError:
            pass


class GitHubDeviceAuth:
    """Handles browser-based GitHub App OAuth Device Authorization Flow."""

    def __init__(
        self,
        client_id: str,
        web_base_url: str = "https://github.com",
        scope: str = "",
        timeout_seconds: int = 20,
        token_store: Optional[SecureTokenStore] = None,
        session: Optional[requests.Session] = None,
        browser_opener: Callable[[str], bool] = webbrowser.open,
        sleep_fn: Callable[[float], None] = time.sleep,
        output_fn: Callable[[str], None] = print,
    ) -> None:
        self.client_id = (client_id or "").strip()
        self.web_base_url = web_base_url.rstrip("/")
        self.scope = (scope or "").strip()
        self.timeout_seconds = timeout_seconds
        self.token_store = token_store or SecureTokenStore(enabled=True)
        self.session = session or requests.Session()
        self.browser_opener = browser_opener
        self.sleep_fn = sleep_fn
        self.output_fn = output_fn

    def _store_client_key(self) -> str:
        return f"{self.client_id}|{self.scope}" if self.scope else self.client_id

    def _validate_client_id(self) -> None:
        if not self.client_id or self.client_id == "YOUR_GITHUB_APP_CLIENT_ID":
            raise AuthenticationError(
                "GitHub App Client ID is not configured. Set 'github.client_id' in "
                "config/config.yaml or set the GITHUB_APP_CLIENT_ID environment variable."
            )

    def authenticate(self, force_login: bool = False) -> AuthToken:
        """Return a valid access token, reusing or refreshing stored tokens when possible."""
        self._validate_client_id()

        if not force_login:
            stored = self.token_store.load(self.web_base_url, self._store_client_key())
            if stored:
                if not stored.is_expired():
                    logger.info("Reusing valid token from secure storage.")
                    return stored
                if stored.can_refresh():
                    logger.info("Stored token expired; attempting token refresh.")
                    try:
                        refreshed = self.refresh_access_token(stored.refresh_token or "")
                        self.token_store.save(self.web_base_url, self._store_client_key(), refreshed)
                        return refreshed
                    except AuthenticationError as exc:
                        logger.warning("Token refresh failed (%s); starting new browser login.", exc)

        token = self.login_with_device_flow()
        self.token_store.save(self.web_base_url, self._store_client_key(), token)
        return token

    def request_device_code(self) -> dict:
        """Step 1: Request device_code, user_code, and verification_uri from GitHub."""
        self._validate_client_id()
        url = f"{self.web_base_url}/login/device/code"
        payload = {"client_id": self.client_id}
        if self.scope:
            payload["scope"] = self.scope
        try:
            response = self.session.post(
                url,
                data=payload,
                headers={"Accept": "application/json"},
                timeout=self.timeout_seconds,
            )
            response.raise_for_status()
            data = response.json()
        except (requests.RequestException, ValueError) as exc:
            raise AuthenticationError(f"Failed to request GitHub device code: {exc}") from exc

        if "error" in data:
            raise AuthenticationError(
                data.get("error_description") or f"GitHub device code error: {data['error']}"
            )

        required = ("device_code", "user_code", "verification_uri")
        if not all(k in data for k in required):
            raise AuthenticationError("Incomplete device authorization response from GitHub.")
        return data

    def login_with_device_flow(self) -> AuthToken:
        """Run full interactive browser-based Device Authorization Flow."""
        device_data = self.request_device_code()
        device_code = device_data["device_code"]
        user_code = device_data["user_code"]
        verification_uri = device_data["verification_uri"]
        interval = int(device_data.get("interval", 5))
        expires_in = int(device_data.get("expires_in", 900))

        self.output_fn("\n=== GitHub Browser Authentication ===")
        self.output_fn(f"1. Verification URL : {verification_uri}")
        self.output_fn(f"2. User Code        : {user_code}")
        self.output_fn("Opening your default web browser to authorize the application...")

        try:
            opened = self.browser_opener(verification_uri)
            if not opened:
                self.output_fn("Could not open browser automatically. Please open the URL above manually.")
        except Exception:
            self.output_fn("Could not open browser automatically. Please open the URL above manually.")

        self.output_fn("Waiting for authorization in GitHub...")
        return self._poll_for_token(device_code, interval=interval, expires_in=expires_in)

    def _poll_for_token(self, device_code: str, interval: int, expires_in: int) -> AuthToken:
        url = f"{self.web_base_url}/login/oauth/access_token"
        deadline = time.monotonic() + expires_in
        poll_interval = max(1, interval)
        consecutive_network_errors = 0

        while time.monotonic() < deadline:
            self.sleep_fn(poll_interval)

            try:
                response = self.session.post(
                    url,
                    data={
                        "client_id": self.client_id,
                        "device_code": device_code,
                        "grant_type": _DEVICE_GRANT_TYPE,
                    },
                    headers={"Accept": "application/json"},
                    timeout=self.timeout_seconds,
                )
                response.raise_for_status()
                payload = response.json()
                consecutive_network_errors = 0
            except (requests.RequestException, ValueError) as exc:
                consecutive_network_errors += 1
                logger.warning("Network error while polling GitHub auth (%s).", exc)
                if consecutive_network_errors >= 5:
                    raise AuthenticationError(
                        "Repeated network errors while waiting for GitHub authorization."
                    ) from exc
                continue

            if "access_token" in payload:
                logger.info("GitHub Device Flow authorization succeeded.")
                return self._parse_token_payload(payload)

            error = payload.get("error", "")
            if error == "authorization_pending":
                continue
            if error == "slow_down":
                poll_interval = int(payload.get("interval", poll_interval + 5))
                logger.debug("Received slow_down; polling interval is now %ss.", poll_interval)
                continue
            if error == "access_denied":
                raise AuthorizationDeclinedError("GitHub authorization was declined by the user.")
            if error == "expired_token":
                raise DeviceCodeExpiredError("GitHub device code expired. Please try again.")

            description = payload.get("error_description") or error or "Unknown authorization error"
            raise AuthenticationError(f"GitHub authorization failed: {description}")

        raise DeviceCodeExpiredError("GitHub device code expired before authorization completed.")

    def refresh_access_token(self, refresh_token: str) -> AuthToken:
        """Refresh an expiring GitHub App user-to-server token when supported."""
        if not refresh_token:
            raise AuthenticationError("No refresh token available.")

        url = f"{self.web_base_url}/login/oauth/access_token"
        try:
            response = self.session.post(
                url,
                data={
                    "client_id": self.client_id,
                    "grant_type": "refresh_token",
                    "refresh_token": refresh_token,
                },
                headers={"Accept": "application/json"},
                timeout=self.timeout_seconds,
            )
            response.raise_for_status()
            payload = response.json()
        except (requests.RequestException, ValueError) as exc:
            raise AuthenticationError(f"Failed to refresh access token: {exc}") from exc

        if "access_token" not in payload:
            msg = payload.get("error_description") or payload.get("error") or "Refresh rejected"
            raise AuthenticationError(f"Token refresh failed: {msg}")

        token = self._parse_token_payload(payload)
        self.token_store.save(self.web_base_url, self._store_client_key(), token)
        return token

    @staticmethod
    def _parse_token_payload(payload: dict) -> AuthToken:
        now = time.time()
        expires_in = payload.get("expires_in")
        refresh_expires_in = payload.get("refresh_token_expires_in")
        return AuthToken(
            access_token=payload["access_token"],
            token_type=payload.get("token_type", "bearer"),
            expires_at=(now + int(expires_in)) if expires_in else None,
            refresh_token=payload.get("refresh_token"),
            refresh_token_expires_at=(now + int(refresh_expires_in)) if refresh_expires_in else None,
        )
