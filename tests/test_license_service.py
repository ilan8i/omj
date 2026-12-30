import time

import pytest

from module.license import constants
from module.license import client as client_mod
from module.license import service as service_mod
from module.license.errors import (
    LICENSE_REVOKED,
    NETWORK_ERROR,
    SERVER_ERROR,
    TOKEN_EXPIRED,
    TOKEN_INVALID,
    LicenseError,
)
from module.license.state import LicenseState

MACHINE_CODE = "sha256:" + "a" * 64


def _claims(token_exp: int, license_exp: int) -> dict:
    now = int(time.time())
    return {
        "sub": "lic-1",
        "mch": "a" * 16,
        "plan": "month_30d",
        "tok_exp": token_exp,
        "lic_exp": license_exp,
        "iat": now - 10,
        "jti": "jti-1",
        "perms": ["switch_account", "assist_battle"],
    }


def _response(now: int) -> dict:
    return {
        "token": "test-token",
        "token_exp": now + 3600,
        "license_exp": now + 86400,
        "plan": "month_30d",
        "server_time": now,
    }


@pytest.fixture()
def svc(monkeypatch):
    state = {"claims": _claims(int(time.time()) + 3600, int(time.time()) + 86400)}

    monkeypatch.setattr(service_mod, "get_machine_code", lambda: MACHINE_CODE)
    monkeypatch.setattr(
        service_mod, "verify_token", lambda *args, **kwargs: dict(state["claims"])
    )
    monkeypatch.setattr(service_mod.cache, "save", lambda data: None)
    monkeypatch.setattr(service_mod.cache, "clear", lambda: None)
    monkeypatch.setattr(service_mod.cache, "load", lambda: None)
    monkeypatch.setattr(
        service_mod.constants, "get_server_url", lambda: "https://license.test"
    )
    monkeypatch.setattr(
        service_mod.constants, "get_app_version", lambda: "1.0.0"
    )

    return service_mod.LicenseService(), state


def test_activate_success(svc, monkeypatch):
    license_service, state = svc
    now = int(time.time())
    monkeypatch.setattr(
        service_mod.client, "activate", lambda *args, **kwargs: _response(now)
    )
    status = license_service.activate("OMJ-KEY")
    assert status.state == LicenseState.ACTIVE
    assert status.plan == "month_30d"
    assert license_service.has_permission("switch_account")
    assert license_service.has_permission("assist_battle")
    assert not license_service.has_permission("unknown")
    assert "switch_account" in status.to_dict()["permissions"]


def test_heartbeat_network_error_keeps_active(svc, monkeypatch):
    license_service, state = svc
    now = int(time.time())
    monkeypatch.setattr(
        service_mod.client, "activate", lambda *args, **kwargs: _response(now)
    )
    license_service.activate("OMJ-KEY")

    def _fail(*args, **kwargs):
        raise LicenseError(NETWORK_ERROR, "offline")

    monkeypatch.setattr(service_mod.client, "heartbeat", _fail)
    status = license_service.heartbeat()
    assert status.state == LicenseState.ACTIVE


def test_heartbeat_network_error_enters_grace(svc, monkeypatch):
    license_service, state = svc
    now = int(time.time())
    monkeypatch.setattr(
        service_mod.client, "activate", lambda *args, **kwargs: _response(now)
    )
    license_service.activate("OMJ-KEY")

    state["claims"] = _claims(now - 1, now + 86400)

    def _fail(*args, **kwargs):
        raise LicenseError(NETWORK_ERROR, "offline")

    monkeypatch.setattr(service_mod.client, "heartbeat", _fail)
    status = license_service.heartbeat()
    assert status.state == LicenseState.GRACE


def test_heartbeat_network_error_expires_beyond_grace(svc, monkeypatch):
    license_service, state = svc
    now = int(time.time())
    monkeypatch.setattr(
        service_mod.client, "activate", lambda *args, **kwargs: _response(now)
    )
    license_service.activate("OMJ-KEY")

    state["claims"] = _claims(now - 1, now + 86400)
    license_service._last_ok_at = (
        now - constants.OFFLINE_GRACE_SECONDS - 10
    )

    def _fail(*args, **kwargs):
        raise LicenseError(NETWORK_ERROR, "offline")

    monkeypatch.setattr(service_mod.client, "heartbeat", _fail)
    status = license_service.heartbeat()
    assert status.state == LicenseState.EXPIRED


def test_heartbeat_server_revoked(svc, monkeypatch):
    license_service, state = svc
    now = int(time.time())
    monkeypatch.setattr(
        service_mod.client, "activate", lambda *args, **kwargs: _response(now)
    )
    license_service.activate("OMJ-KEY")

    def _revoked(*args, **kwargs):
        raise LicenseError(LICENSE_REVOKED, "revoked", server_denied=True)

    monkeypatch.setattr(service_mod.client, "heartbeat", _revoked)
    status = license_service.heartbeat()
    assert status.state == LicenseState.REVOKED


def test_clock_rollback(svc):
    license_service, state = svc
    now = int(time.time())
    license_service._token = "test-token"
    license_service._last_server_time = now + 3600
    status = license_service.refresh_local()
    assert status.state == LicenseState.CLOCK_ROLLBACK


def test_heartbeat_token_expired_reactivates(svc, monkeypatch):
    license_service, state = svc
    now = int(time.time())
    calls = {"activate": 0}

    def _activate(*args, **kwargs):
        calls["activate"] += 1
        return _response(now)

    monkeypatch.setattr(service_mod.client, "activate", _activate)
    license_service.activate("OMJ-KEY")
    assert calls["activate"] == 1

    def _expired(*args, **kwargs):
        raise LicenseError(TOKEN_EXPIRED, "expired", server_denied=True)

    monkeypatch.setattr(service_mod.client, "heartbeat", _expired)
    status = license_service.heartbeat()
    assert calls["activate"] == 2
    assert status.state == LicenseState.ACTIVE


def test_deactivate_clears_permissions(svc, monkeypatch):
    license_service, state = svc
    now = int(time.time())
    monkeypatch.setattr(
        service_mod.client, "activate", lambda *args, **kwargs: _response(now)
    )
    license_service.activate("OMJ-KEY")
    assert license_service.has_permission("switch_account")

    license_service.deactivate()
    assert not license_service.has_permission("switch_account")
    assert license_service.status_dict()["state"] == LicenseState.UNLICENSED.value


class _FakeResponse:
    def __init__(self, status_code=200, text="", headers=None,
                 json_value=None, json_error=None):
        self.status_code = status_code
        self.text = text
        self.headers = headers or {}
        self._json_value = json_value
        self._json_error = json_error

    def json(self):
        if self._json_error is not None:
            raise self._json_error
        return self._json_value


def test_post_non_json_2xx_raises_server_error(monkeypatch):
    warnings = []
    response = _FakeResponse(
        status_code=200,
        text=(
            "<html><body>gateway</body></html> "
            '{"token":"tok_short_123"} '
            "OMJ-AAAA-BBBB-CCCC-DDDD-EEEE-FFFF "
            "eyJzdWIiOiIxMjM0NTY3ODkwIn0.c2lnbmF0dXJlMTIzNDU2Nzg5MA "
            + "x" * 300
        ),
        headers={"Content-Type": "text/html; charset=utf-8"},
        json_error=ValueError("Expecting value"),
    )
    monkeypatch.setattr(
        client_mod.requests, "post", lambda *args, **kwargs: response
    )
    monkeypatch.setattr(
        client_mod.logger,
        "warning",
        lambda message, *args, **kwargs: warnings.append(str(message)),
    )

    with pytest.raises(LicenseError) as excinfo:
        client_mod.activate(
            "https://license.test", "OMJ-SECRET-SECRET", MACHINE_CODE, "1.0.0"
        )

    assert excinfo.value.code == SERVER_ERROR
    assert excinfo.value.message == "授权服务返回非 JSON 响应"
    assert len(warnings) == 1
    line = warnings[0]
    assert "status=200" in line
    assert "text/html" in line
    assert "OMJ-AAAA-BBBB-CCCC-DDDD-EEEE-FFFF" not in line
    assert "eyJzdWIiOiIxMjM0NTY3ODkwIn0" not in line
    assert "tok_short_123" not in line
    assert "<redacted>" in line
    assert "OMJ-SECRET-SECRET" not in line
    assert len(line) < 300


def test_post_json_non_dict_2xx_raises_format_error(monkeypatch):
    warnings = []
    response = _FakeResponse(
        status_code=200,
        text="[1, 2, 3]",
        headers={"Content-Type": "application/json"},
        json_value=[1, 2, 3],
    )
    monkeypatch.setattr(
        client_mod.requests, "post", lambda *args, **kwargs: response
    )
    monkeypatch.setattr(
        client_mod.logger,
        "warning",
        lambda message, *args, **kwargs: warnings.append(str(message)),
    )

    with pytest.raises(LicenseError) as excinfo:
        client_mod.heartbeat(
            "https://license.test", "test-token", MACHINE_CODE, "1.0.0"
        )

    assert excinfo.value.code == SERVER_ERROR
    assert excinfo.value.message == "授权服务返回格式错误"
    assert warnings


def test_post_error_status_still_maps_body_code(monkeypatch):
    response = _FakeResponse(
        status_code=400,
        text='{"code": "INVALID_KEY", "message": "密钥不存在"}',
        headers={"Content-Type": "application/json"},
        json_value={"code": "INVALID_KEY", "message": "密钥不存在"},
    )
    monkeypatch.setattr(
        client_mod.requests, "post", lambda *args, **kwargs: response
    )

    with pytest.raises(LicenseError) as excinfo:
        client_mod.activate(
            "https://license.test", "OMJ-KEY", MACHINE_CODE, "1.0.0"
        )

    assert excinfo.value.code == "INVALID_KEY"
    assert excinfo.value.message == "密钥不存在"
    assert excinfo.value.server_denied is True


def test_post_error_status_non_json_body(monkeypatch):
    response = _FakeResponse(
        status_code=502,
        text="<html>bad gateway</html>",
        headers={"Content-Type": "text/html"},
        json_error=ValueError("Expecting value"),
    )
    monkeypatch.setattr(
        client_mod.requests, "post", lambda *args, **kwargs: response
    )

    with pytest.raises(LicenseError) as excinfo:
        client_mod.activate(
            "https://license.test", "OMJ-KEY", MACHINE_CODE, "1.0.0"
        )

    assert excinfo.value.code == SERVER_ERROR
    assert excinfo.value.message == "授权服务返回 502"
    assert excinfo.value.server_denied is False


def test_heartbeat_missing_token_keeps_active(svc, monkeypatch):
    license_service, state = svc
    now = int(time.time())
    monkeypatch.setattr(
        service_mod.client, "activate", lambda *args, **kwargs: _response(now)
    )
    license_service.activate("OMJ-KEY")
    assert license_service.status_dict()["state"] == LicenseState.ACTIVE.value

    warnings = []
    monkeypatch.setattr(
        service_mod.logger,
        "warning",
        lambda message, *args, **kwargs: warnings.append(str(message)),
    )
    monkeypatch.setattr(service_mod.client, "heartbeat", lambda *args, **kwargs: {})

    status = license_service.heartbeat()
    assert status.state == LicenseState.ACTIVE
    assert status.message == ""
    assert license_service.can_run()
    assert warnings


def test_heartbeat_missing_token_keeps_grace(svc, monkeypatch):
    license_service, state = svc
    now = int(time.time())
    monkeypatch.setattr(
        service_mod.client, "activate", lambda *args, **kwargs: _response(now)
    )
    license_service.activate("OMJ-KEY")

    state["claims"] = _claims(now - 1, now + 86400)
    license_service._last_ok_at = now
    monkeypatch.setattr(
        service_mod.client, "heartbeat", lambda *args, **kwargs: {"token": ""}
    )

    status = license_service.heartbeat()
    assert status.state == LicenseState.GRACE
    assert license_service.can_run()


def test_heartbeat_invalid_token_response_keeps_active(svc, monkeypatch):
    license_service, state = svc
    now = int(time.time())
    monkeypatch.setattr(
        service_mod.client, "activate", lambda *args, **kwargs: _response(now)
    )
    license_service.activate("OMJ-KEY")

    def _verify(token, *args, **kwargs):
        if token == "bad-token":
            raise LicenseError(TOKEN_INVALID, "授权令牌格式错误")
        return dict(state["claims"])

    monkeypatch.setattr(service_mod, "verify_token", _verify)
    monkeypatch.setattr(
        service_mod.client,
        "heartbeat",
        lambda *args, **kwargs: {"token": "bad-token"},
    )

    status = license_service.heartbeat()
    assert status.state == LicenseState.ACTIVE
    assert license_service.can_run()


def test_heartbeat_non_json_error_keeps_active(svc, monkeypatch):
    license_service, state = svc
    now = int(time.time())
    monkeypatch.setattr(
        service_mod.client, "activate", lambda *args, **kwargs: _response(now)
    )
    license_service.activate("OMJ-KEY")

    def _fail(*args, **kwargs):
        raise LicenseError(SERVER_ERROR, "授权服务返回非 JSON 响应")

    monkeypatch.setattr(service_mod.client, "heartbeat", _fail)
    status = license_service.heartbeat()
    assert status.state == LicenseState.ACTIVE
    assert license_service.can_run()


def test_heartbeat_reactivate_bad_response_keeps_active(svc, monkeypatch):
    license_service, state = svc
    now = int(time.time())
    monkeypatch.setattr(
        service_mod.client, "activate", lambda *args, **kwargs: _response(now)
    )
    license_service.activate("OMJ-KEY")

    def _expired(*args, **kwargs):
        raise LicenseError(TOKEN_EXPIRED, "expired", server_denied=True)

    monkeypatch.setattr(service_mod.client, "heartbeat", _expired)
    monkeypatch.setattr(service_mod.client, "activate", lambda *args, **kwargs: {})

    status = license_service.heartbeat()
    assert status.state == LicenseState.ACTIVE
    assert license_service.can_run()


def test_activate_bad_response_raises_but_keeps_active(svc, monkeypatch):
    license_service, state = svc
    now = int(time.time())
    monkeypatch.setattr(
        service_mod.client, "activate", lambda *args, **kwargs: _response(now)
    )
    license_service.activate("OMJ-KEY")

    monkeypatch.setattr(service_mod.client, "activate", lambda *args, **kwargs: {})
    with pytest.raises(LicenseError) as excinfo:
        license_service.activate("OMJ-KEY")

    assert excinfo.value.code == SERVER_ERROR
    assert excinfo.value.message == "授权服务未返回令牌"
    assert license_service.status_dict()["state"] == LicenseState.ACTIVE.value
    assert license_service.can_run()


def test_activate_missing_token_without_cache_sets_server_error(svc, monkeypatch):
    license_service, state = svc
    monkeypatch.setattr(service_mod.client, "activate", lambda *args, **kwargs: {})

    with pytest.raises(LicenseError) as excinfo:
        license_service.activate("OMJ-KEY")

    assert excinfo.value.code == SERVER_ERROR
    status = license_service.status_dict()
    assert status["state"] == LicenseState.SERVER_ERROR.value
    assert status["message"] == "授权服务未返回令牌"
    assert not license_service.can_run()


def test_heartbeat_bad_response_with_expired_cache_sets_server_error(
    svc, monkeypatch
):
    license_service, state = svc
    now = int(time.time())
    monkeypatch.setattr(
        service_mod.client, "activate", lambda *args, **kwargs: _response(now)
    )
    license_service.activate("OMJ-KEY")

    state["claims"] = _claims(now - 1, now + 86400)
    license_service._last_ok_at = now - constants.OFFLINE_GRACE_SECONDS - 10
    monkeypatch.setattr(service_mod.client, "heartbeat", lambda *args, **kwargs: {})

    status = license_service.heartbeat()
    assert status.state == LicenseState.SERVER_ERROR
    assert status.message == "授权服务未返回令牌"
    assert not license_service.can_run()
