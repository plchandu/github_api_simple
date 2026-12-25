"""Unit tests for GitHub App OAuth Device Authorization Flow."""

from unittest.mock import MagicMock

import pytest
import requests

from github_client.github_auth import (
    AuthenticationError,
    AuthorizationDeclinedError,
    AuthToken,
    DeviceCodeExpiredError,
    GitHubDeviceAuth,
    SecureTokenStore,
)


def _mock_response(payload: dict, status_code: int = 200) -> MagicMock:
    resp = MagicMock()
    resp.status_code = status_code
    resp.json.return_value = payload
    resp.raise_for_status.return_value = None
    return resp


def test_device_flow_pending_slowdown_then_success():
    session = MagicMock()
    session.post.side_effect = [
        _mock_response(
            {
                "device_code": "dev123",
                "user_code": "ABCD-1234",
                "verification_uri": "https://github.com/login/device",
                "expires_in": 900,
                "interval": 5,
            }
        ),
        _mock_response({"error": "authorization_pending"}),
        _mock_response({"error": "slow_down", "interval": 10}),
        _mock_response(
            {
                "access_token": "ghu_testtoken",
                "token_type": "bearer",
                "expires_in": 28800,
                "refresh_token": "ghr_refreshtoken",
            }
        ),
    ]

    opened_urls: list[str] = []
    sleeps: list[float] = []
    auth = GitHubDeviceAuth(
        client_id="Iv1.testclientid",
        token_store=SecureTokenStore(enabled=False),
        session=session,
        browser_opener=lambda url: opened_urls.append(url) or True,
        sleep_fn=lambda s: sleeps.append(s),
        output_fn=lambda _: None,
    )

    token = auth.authenticate()
    assert token.access_token == "ghu_testtoken"
    assert token.refresh_token == "ghr_refreshtoken"
    assert opened_urls == ["https://github.com/login/device"]
    assert sleeps == [5, 5, 10]


def test_device_flow_access_denied():
    session = MagicMock()
    session.post.side_effect = [
        _mock_response(
            {
                "device_code": "dev123",
                "user_code": "ABCD-1234",
                "verification_uri": "https://github.com/login/device",
                "expires_in": 900,
                "interval": 1,
            }
        ),
        _mock_response({"error": "access_denied"}),
    ]

    auth = GitHubDeviceAuth(
        client_id="Iv1.testclientid",
        token_store=SecureTokenStore(enabled=False),
        session=session,
        browser_opener=lambda _: True,
        sleep_fn=lambda _: None,
        output_fn=lambda _: None,
    )

    with pytest.raises(AuthorizationDeclinedError):
        auth.authenticate()


def test_device_flow_expired_token():
    session = MagicMock()
    session.post.side_effect = [
        _mock_response(
            {
                "device_code": "dev123",
                "user_code": "ABCD-1234",
                "verification_uri": "https://github.com/login/device",
                "expires_in": 900,
                "interval": 1,
            }
        ),
        _mock_response({"error": "expired_token"}),
    ]

    auth = GitHubDeviceAuth(
        client_id="Iv1.testclientid",
        token_store=SecureTokenStore(enabled=False),
        session=session,
        browser_opener=lambda _: True,
        sleep_fn=lambda _: None,
        output_fn=lambda _: None,
    )

    with pytest.raises(DeviceCodeExpiredError):
        auth.authenticate()


def test_device_flow_network_error_recovery():
    session = MagicMock()
    session.post.side_effect = [
        _mock_response(
            {
                "device_code": "dev123",
                "user_code": "ABCD-1234",
                "verification_uri": "https://github.com/login/device",
                "expires_in": 900,
                "interval": 1,
            }
        ),
        requests.ConnectionError("temporary network blip"),
        _mock_response({"access_token": "ghu_recovered", "token_type": "bearer"}),
    ]

    auth = GitHubDeviceAuth(
        client_id="Iv1.testclientid",
        token_store=SecureTokenStore(enabled=False),
        session=session,
        browser_opener=lambda _: True,
        sleep_fn=lambda _: None,
        output_fn=lambda _: None,
    )

    token = auth.authenticate()
    assert token.access_token == "ghu_recovered"


def test_token_refresh_when_stored_token_expired():
    store = MagicMock()
    store.load.return_value = AuthToken(
        access_token="expired_token",
        expires_at=1.0,
        refresh_token="valid_refresh",
    )

    session = MagicMock()
    session.post.return_value = _mock_response(
        {"access_token": "new_token", "token_type": "bearer", "expires_in": 3600}
    )

    auth = GitHubDeviceAuth(
        client_id="Iv1.testclientid",
        token_store=store,
        session=session,
        browser_opener=lambda _: True,
        sleep_fn=lambda _: None,
        output_fn=lambda _: None,
    )

    token = auth.authenticate()
    assert token.access_token == "new_token"
    store.save.assert_called()


def test_missing_client_id_raises():
    auth = GitHubDeviceAuth(
        client_id="YOUR_GITHUB_APP_CLIENT_ID",
        token_store=SecureTokenStore(enabled=False),
    )
    with pytest.raises(AuthenticationError):
        auth.authenticate()


def test_oauth_app_scope_sent_when_configured():
    session = MagicMock()
    session.post.return_value = _mock_response(
        {
            "device_code": "dev123",
            "user_code": "ABCD-1234",
            "verification_uri": "https://github.com/login/device",
            "expires_in": 900,
            "interval": 5,
        }
    )

    auth = GitHubDeviceAuth(
        client_id="Ov23liTestOAuthApp",
        scope="repo read:org",
        token_store=SecureTokenStore(enabled=False),
        session=session,
    )
    auth.request_device_code()
    _, kwargs = session.post.call_args
    assert kwargs["data"] == {"client_id": "Ov23liTestOAuthApp", "scope": "repo read:org"}
