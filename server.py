#!/usr/bin/env python3
"""Private Algorithm-54 HTTP engine and trusted replay judge; stdlib only."""
from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import math
import os
import re
import secrets
import socket
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import trusted_engine as engine

DEFAULT_PORT = 8030
MAX_BODY_BYTES = 256_000
MAX_SOLUTION_MOVES = 10_000
ENGINE_SHA256 = hashlib.sha256(Path(engine.__file__).read_bytes()).hexdigest()


class APIError(Exception):
    def __init__(self, status: int, code: str, message: str):
        self.status, self.code, self.message = status, code, message


def decode_json(text: str):
    def reject_constant(value):
        raise ValueError("non-finite JSON number")

    def unique_object(pairs):
        obj = {}
        for key, value in pairs:
            if key in obj:
                raise ValueError("duplicate JSON field")
            obj[key] = value
        return obj

    return json.loads(text, parse_constant=reject_constant, object_pairs_hook=unique_object)


def finite_nonnegative(value) -> bool:
    try:
        return type(value) in (int, float) and math.isfinite(value) and value >= 0
    except OverflowError:
        return False


def move_id(payload: dict) -> int:
    if set(payload) == {"state", "function"}:
        name = payload["function"]
        if not isinstance(name, str) or re.fullmatch(r"F(?:0|[1-9][0-9]*)", name) is None:
            raise ValueError("function must be F0 through F26")
        function_id = int(name[1:])
        if not 0 <= function_id < engine.MOVE_COUNT:
            raise ValueError("function must be F0 through F26")
        return function_id
    if set(payload) == {"state", "function_id"}:
        value = payload["function_id"]
        if type(value) is not int or not 0 <= value < engine.MOVE_COUNT:
            raise ValueError("function_id must be an integer from 0 through 26")
        return value
    raise ValueError("provide state and exactly one of function or function_id")


def judge_submission(payload: dict) -> dict:
    """Trusted tester supplies the input and independently measured elapsed time."""
    if set(payload) != {"value", "result", "elapsed_seconds"}:
        raise ValueError("provide value, result, and elapsed_seconds")
    value, result, elapsed = payload["value"], payload["result"], payload["elapsed_seconds"]
    if not isinstance(value, str) or not isinstance(result, str):
        raise ValueError("value and result must be JSON-encoded strings")
    if not finite_nonnegative(elapsed):
        raise ValueError("elapsed_seconds must be finite and nonnegative")
    # Strict JSON precheck before parsing the existing frozen input contract.
    decoded_input = decode_json(value)
    if not isinstance(decoded_input, dict) or set(decoded_input) != {
        "start_state", "target_state", "max_time_seconds"
    }:
        raise ValueError("value must match the solve input contract")
    data = engine.parse_input(value)
    within_limit = elapsed <= data["max_time_seconds"]
    verdict = {
        "valid_output": False, "verified": False, "correctness_score": 0,
        "solution_length": None, "elapsed_seconds": elapsed,
        "within_time_limit": within_limit, "statistics_reported": None,
        "reason": "invalid_output",
    }
    try:
        output = decode_json(result)
    except (ValueError, RecursionError):
        return verdict
    if not isinstance(output, dict) or not {"solved", "solution", "statistics"} <= set(output):
        return verdict
    solved, solution, statistics = output["solved"], output["solution"], output["statistics"]
    if type(solved) is not bool or not isinstance(solution, list):
        return verdict
    if len(solution) > MAX_SOLUTION_MOVES:
        verdict["reason"] = "solution_too_long"
        return verdict
    if any(type(i) is not int or not 0 <= i < engine.MOVE_COUNT for i in solution):
        return verdict
    if not isinstance(statistics, dict):
        return verdict
    for name in ("states_examined", "function_calls"):
        count = statistics.get(name)
        if type(count) is not int or count < 0:
            return verdict
    if not solved and solution:
        return verdict
    verdict.update(valid_output=True, solution_length=len(solution),
                   statistics_reported={name: statistics[name] for name in
                                        ("states_examined", "function_calls")})
    if not within_limit:
        verdict["reason"] = "time_limit_exceeded"
    elif not solved:
        verdict["reason"] = "no_solution"
    elif engine.apply_sequence(data["start_state"], solution) != data["target_state"]:
        verdict["reason"] = "target_not_reached"
    else:
        verdict.update(verified=True, correctness_score=1, reason="solved")
    return verdict


class Service(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address: tuple[str, int], *, api_token: str = "", judge_token: str):
        if not judge_token or (api_token and hmac.compare_digest(api_token, judge_token)):
            raise ValueError("judge token must be nonempty and different from the API token")
        self.api_token, self.judge_token = api_token, judge_token
        super().__init__(address, Handler)


class Handler(BaseHTTPRequestHandler):
    server_version = "Algorithm54/2.0"
    sys_version = ""

    def setup(self):
        super().setup()
        self.connection.settimeout(5)

    def log_message(self, format, *args):
        # No request states, secrets, internal paths, or tracebacks in request logs.
        pass

    def reply(self, status: int, data: dict):
        body = json.dumps(data, separators=(",", ":"), allow_nan=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def send_error(self, code, message=None, explain=None):
        self.reply(code, {"error": {"code": "http_error", "message": "unsupported request"}})

    def require_token(self, token: str):
        if token:
            received = self.headers.get("Authorization", "")
            if not hmac.compare_digest(received.encode("utf-8"), ("Bearer " + token).encode("utf-8")):
                raise APIError(401, "unauthorized", "valid bearer token required")

    def body(self) -> dict:
        if self.headers.get("Transfer-Encoding"):
            raise APIError(400, "invalid_request", "chunked requests are not supported")
        lengths = self.headers.get_all("Content-Length", [])
        if len(lengths) != 1:
            raise APIError(411, "length_required", "one Content-Length is required")
        try:
            size = int(lengths[0])
        except ValueError:
            raise APIError(400, "invalid_request", "invalid Content-Length") from None
        if size < 0 or size > MAX_BODY_BYTES:
            raise APIError(413, "request_too_large", "request body exceeds size limit")
        if self.headers.get("Content-Type", "").split(";", 1)[0].lower() != "application/json":
            raise APIError(415, "content_type", "Content-Type must be application/json")
        raw = self.rfile.read(size)
        if len(raw) != size:
            raise ValueError("incomplete JSON request body")
        payload = decode_json(raw.decode("utf-8"))
        if not isinstance(payload, dict):
            raise ValueError("request JSON must be an object")
        return payload

    def do_GET(self):
        if self.path == "/health":
            self.reply(200, {"status": "ok", "move_count": engine.MOVE_COUNT,
                             "engine_version": engine.ENGINE_VERSION, "engine_sha256": ENGINE_SHA256})
        else:
            self.reply(404, {"error": {"code": "not_found", "message": "unknown endpoint"}})

    def do_POST(self):
        try:
            if self.path == "/v1/transform":
                self.require_token(self.server.api_token)
                payload = self.body()
                self.reply(200, {"state": engine.apply(payload.get("state"), move_id(payload))})
            elif self.path == "/v1/judge":
                self.require_token(self.server.judge_token)
                self.reply(200, judge_submission(self.body()))
            else:
                raise APIError(404, "not_found", "unknown endpoint")
        except APIError as error:
            self.reply(error.status, {"error": {"code": error.code, "message": error.message}})
        except (socket.timeout, TimeoutError):
            self.reply(408, {"error": {"code": "request_timeout", "message": "request read timed out"}})
        except (ValueError, TypeError, OverflowError, RecursionError):
            self.reply(400, {"error": {"code": "invalid_request", "message": "invalid JSON, state, function, or contract"}})
        except Exception:
            self.reply(500, {"error": {"code": "internal_error", "message": "request failed"}})


def load_judge_token(path: Path) -> str:
    configured = os.environ.get("ALGORITHM54_JUDGE_TOKEN")
    if configured:
        return configured
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        token = path.read_text(encoding="utf-8").strip()
    else:
        token = secrets.token_urlsafe(32)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(token + "\n")
    if not token:
        raise ValueError("judge token file is empty")
    return token


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default=os.environ.get("ALGORITHM54_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("ALGORITHM54_PORT", DEFAULT_PORT)))
    parser.add_argument("--judge-token-file", type=Path,
                        default=Path(__file__).resolve().parent / ".runtime" / "judge-token")
    args = parser.parse_args()
    api_token = os.environ.get("ALGORITHM54_API_TOKEN", "")
    if args.host not in ("127.0.0.1", "localhost") and not api_token:
        parser.error("set ALGORITHM54_API_TOKEN when enabling non-loopback access")
    engine.self_test()
    judge_token = load_judge_token(args.judge_token_file)
    with Service((args.host, args.port), api_token=api_token, judge_token=judge_token) as service:
        print(f"Algorithm-54 service listening on http://{args.host}:{service.server_port}", flush=True)
        print("Endpoints: GET /health; POST /v1/transform; private POST /v1/judge", flush=True)
        try:
            service.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
