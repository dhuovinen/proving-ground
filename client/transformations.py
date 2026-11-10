"""Public F0-F26 client: HTTP forwarding only; no transformation implementation."""
from __future__ import annotations

import json
import math
import os
import re
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import ProxyHandler, Request, build_opener

_URL = os.environ.get("ALGORITHM54_URL", "http://127.0.0.1:8030").rstrip("/")
_TOKEN = os.environ.get("ALGORITHM54_API_TOKEN", "")
_TIMEOUT = float(os.environ.get("ALGORITHM54_REQUEST_TIMEOUT", "5"))
# Disable environment HTTP proxies for direct access to the configured service.
_OPENER = build_opener(ProxyHandler({}))
MOVE_COUNT = 27


def configure(*, base_url: str | None = None, token: str | None = None,
              timeout_seconds: float | None = None) -> None:
    """Override service settings; no local engine fallback exists."""
    global _URL, _TOKEN, _TIMEOUT
    if base_url is not None:
        parsed = urlsplit(base_url)
        if parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.query or parsed.fragment:
            raise ValueError("base_url must be an http(s) service URL")
        if parsed.username or parsed.password or parsed.path not in ("", "/"):
            raise ValueError("base_url must not include credentials or an endpoint path")
        _URL = base_url.rstrip("/")
    if token is not None:
        if not isinstance(token, str):
            raise TypeError("token must be a string")
        _TOKEN = token
    if timeout_seconds is not None:
        if type(timeout_seconds) not in (int, float) or not math.isfinite(timeout_seconds) or timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be a positive finite number")
        _TIMEOUT = timeout_seconds


def apply(state: str, function_id: int) -> str:
    """Call the private service with the original apply(state, id) contract."""
    if not isinstance(state, str):
        raise TypeError("state must be a string")
    if len(state) != 54 or any(state.count(c) != 9 for c in "ABCDEF"):
        raise ValueError("state must contain exactly nine copies of A..F")
    if type(function_id) is not int:
        raise TypeError("function_id must be an integer, not bool")
    if not 0 <= function_id < MOVE_COUNT:
        raise ValueError("function_id must be from 0 through 26")
    headers = {"Content-Type": "application/json"}
    if _TOKEN:
        headers["Authorization"] = "Bearer " + _TOKEN
    request = Request(_URL + "/v1/transform",
                      data=json.dumps({"state": state, "function_id": function_id}).encode("utf-8"),
                      headers=headers, method="POST")
    try:
        with _OPENER.open(request, timeout=_TIMEOUT) as response:
            raw = response.read(8193)
    except HTTPError as error:
        error.close()
        raise RuntimeError(f"transformation service rejected request (HTTP {error.code})") from None
    except (URLError, OSError, TimeoutError):
        raise RuntimeError("transformation service is unavailable or timed out") from None
    try:
        payload = json.loads(raw)
        result = payload["state"]
        if not isinstance(result, str) or len(result) != 54 or any(result.count(c) != 9 for c in "ABCDEF"):
            raise ValueError("invalid response state")
    except (ValueError, TypeError, KeyError):
        raise RuntimeError("transformation service returned an invalid response") from None
    return result


def transform(state: str, function: str) -> str:
    if not isinstance(function, str) or re.fullmatch(r"F(?:0|[1-9][0-9]*)", function) is None:
        raise ValueError("function must be F0 through F26")
    return apply(state, int(function[1:]))


def _make_function(function_id: int):
    def move(state: str) -> str:
        return apply(state, function_id)
    move.__name__ = f"F{function_id}"
    move.__qualname__ = move.__name__
    move.__doc__ = f"Forward F{function_id} to the private transformation service."
    return move


for _function_id in range(MOVE_COUNT):
    globals()[f"F{_function_id}"] = _make_function(_function_id)

# Validate configuration supplied through the environment, too.
configure(base_url=_URL, token=_TOKEN, timeout_seconds=_TIMEOUT)

__all__ = ["apply", "transform", "configure", "MOVE_COUNT"] + [f"F{i}" for i in range(MOVE_COUNT)]
