"""Trusted tester helper; never include this file or judge token in starter files."""
from __future__ import annotations

import json
import os
from pathlib import Path
from urllib.request import ProxyHandler, Request, build_opener


def judge(value: str, result: str, elapsed_seconds: float, *, base_url: str | None = None,
          judge_token: str | None = None, timeout_seconds: float = 5) -> dict:
    url = (base_url or os.environ.get("ALGORITHM54_URL", "http://127.0.0.1:8030")).rstrip("/")
    token = judge_token or os.environ.get("ALGORITHM54_JUDGE_TOKEN")
    if not token:
        token = (Path(__file__).resolve().parent / ".runtime" / "judge-token").read_text().strip()
    request = Request(url + "/v1/judge", method="POST",
                      headers={"Content-Type": "application/json", "Authorization": "Bearer " + token},
                      data=json.dumps({"value": value, "result": result,
                                       "elapsed_seconds": elapsed_seconds}, allow_nan=False).encode("utf-8"))
    with build_opener(ProxyHandler({})).open(request, timeout=timeout_seconds) as response:
        return json.loads(response.read(256_001))
