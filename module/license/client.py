# This Python file uses the following encoding: utf-8
"""授权服务 HTTP 客户端。

本模块不记录任何密钥或令牌内容。
"""
import re
import sys

import requests

from module.license import constants
from module.license.errors import (
    INVALID_KEY,
    INSECURE_SERVER,
    LICENSE_EXPIRED,
    LICENSE_REVOKED,
    MACHINE_MISMATCH,
    NETWORK_ERROR,
    RATE_LIMITED,
    SERVER_ERROR,
    TOKEN_EXPIRED,
    TOKEN_INVALID,
    LicenseError,
)
from module.logger import logger

_ERROR_BY_STATUS = {
    400: INVALID_KEY,
    401: TOKEN_EXPIRED,
    403: LICENSE_REVOKED,
    409: MACHINE_MISMATCH,
    410: LICENSE_EXPIRED,
    429: RATE_LIMITED,
}
_SERVER_DENIED_STATUS = {400, 403, 409, 410}

# 异常响应排查线索：最多保留前 100 字符，记录前先抹掉卡密/令牌样式的内容。
_SUMMARY_LIMIT = 100
_KEY_RE = re.compile(r"(?i)\b(?:omj|oas)-[a-z0-9]{4}(?:-[a-z0-9]{4}){2,}\b")
_TOKEN_RE = re.compile(r"[A-Za-z0-9_-]{16,}\.[A-Za-z0-9_-]{16,}")
_FIELD_RE = re.compile(
    r'(?i)"(token|key|secret|password)"\s*:\s*"[^"]*"'
)
_SPACE_RE = re.compile(r"\s+")


def _safe_summary(text: str, limit: int = _SUMMARY_LIMIT) -> str:
    """把响应体压成单行安全摘要，供日志排查使用。"""
    summary = _FIELD_RE.sub(r'"\1":"<redacted>"', text or "")
    summary = _KEY_RE.sub("<redacted>", summary)
    summary = _TOKEN_RE.sub("<redacted>", summary)
    summary = _SPACE_RE.sub(" ", summary).strip()
    if len(summary) > limit:
        summary = summary[:limit] + "..."
    return summary


def _log_invalid_response(response, message: str) -> None:
    headers = getattr(response, "headers", None) or {}
    content_type = headers.get("Content-Type") or "-"
    text = getattr(response, "text", "") or ""
    logger.warning(
        f"License server invalid response: {message} | "
        f"status={getattr(response, 'status_code', '-')} "
        f"content_type={content_type} body={_safe_summary(text)!r}"
    )


def _post(server: str, path: str, payload: dict) -> dict:
    server = (server or "").strip().rstrip("/")
    if not server:
        raise LicenseError(INSECURE_SERVER, "授权服务未配置")
    if not server.startswith("https://") and not constants.is_dev():
        raise LicenseError(INSECURE_SERVER, "授权服务必须使用 HTTPS")

    url = server + path
    try:
        response = requests.post(url, json=payload, timeout=(5, 10))
    except requests.exceptions.RequestException as exc:
        raise LicenseError(
            NETWORK_ERROR, f"无法连接授权服务: {exc.__class__.__name__}"
        ) from exc

    try:
        body = response.json()
    except ValueError:
        body = None

    if 200 <= response.status_code < 300:
        if not isinstance(body, dict):
            message = (
                "授权服务返回非 JSON 响应"
                if body is None
                else "授权服务返回格式错误"
            )
            _log_invalid_response(response, message)
            raise LicenseError(SERVER_ERROR, message)
        return body

    if not isinstance(body, dict):
        body = {}

    code = _ERROR_BY_STATUS.get(response.status_code, SERVER_ERROR)
    if isinstance(body, dict) and body.get("code") in {
        INVALID_KEY,
        LICENSE_REVOKED,
        MACHINE_MISMATCH,
        LICENSE_EXPIRED,
        RATE_LIMITED,
        SERVER_ERROR,
        TOKEN_EXPIRED,
        TOKEN_INVALID,
    }:
        code = str(body["code"])

    message = ""
    if isinstance(body, dict):
        message = str(body.get("message") or "")
    if not message:
        message = f"授权服务返回 {response.status_code}"

    raise LicenseError(
        code,
        message,
        server_denied=response.status_code in _SERVER_DENIED_STATUS,
    )


def activate(server: str, key: str, machine: str, app_version: str) -> dict:
    return _post(
        server,
        "/v1/activate",
        {
            "key": key,
            "machine": machine,
            "app_version": app_version,
            "os": "windows" if sys.platform.startswith("win") else sys.platform,
        },
    )


def heartbeat(server: str, token: str, machine: str, app_version: str) -> dict:
    return _post(
        server,
        "/v1/heartbeat",
        {
            "token": token,
            "machine": machine,
            "app_version": app_version,
        },
    )
