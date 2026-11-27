"""Invoke a generation model through an OpenAI v1 chat-completions endpoint.

Keys come from .env and never reach the browser. Every exchange is logged in full
to .runtime/llm_logs: the request as sent (key redacted) and the raw response bytes.
"""
from __future__ import annotations

from datetime import datetime, timezone
import ipaddress
import json
import math
import os
import re
import socket
import threading
import time
import uuid
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import ProxyHandler, Request, build_opener

ROOT = Path(__file__).resolve().parent


class StreamFile:
    """Appends a reply to disk as it streams, so a crash keeps what the model had said.

    A failed write is reported once and must never end the model call.
    """
    SYNC_SECONDS = 1.0

    def __init__(self, path):
        self.path, self.handle, self.kind, self.synced, self.failed = path, None, None, time.monotonic(), False

    def add(self, kind, text):
        if self.failed:
            return
        try:
            if self.handle is None:
                self.handle = open(self.path, "a", encoding="utf-8")
            if kind != self.kind:
                self.handle.write(("\n" if self.kind else "") + f"--- {kind} ---\n")
                self.kind = kind
            self.handle.write(text)
            self.handle.flush()  # Survives the reviewer crashing.
            if time.monotonic() - self.synced >= self.SYNC_SECONDS:
                os.fsync(self.handle.fileno())  # Survives the machine going down.
                self.synced = time.monotonic()
        except (OSError, ValueError) as failure:
            self.failed = True
            print(f"[model] could not save streamed text to {self.path}: {failure}", flush=True)

    def close(self):
        if self.handle is None:
            return
        try:
            self.handle.flush()
            os.fsync(self.handle.fileno())
            self.handle.close()
        except (OSError, ValueError) as failure:
            print(f"[model] could not finish saving {self.path}: {failure}", flush=True)


# Without a key the endpoint can be edited in the form; with one it is fixed to the URL
# in .env, so a key is never sent somewhere the .env file did not name.
PROVIDERS = {
    "ollama": {"label": "Ollama", "base_url": "http://127.0.0.1:11434/v1", "base_env": "OLLAMA_BASE_URL",
               "key_env": "OLLAMA_API_KEY", "model_env": "OLLAMA_MODEL"},
    "openrouter": {"label": "OpenRouter", "base_url": "https://openrouter.ai/api/v1", "base_env": "OPENROUTER_BASE_URL",
                   "key_env": "OPENROUTER_API_KEY", "model_env": "OPENROUTER_MODEL", "key_required": True},
    "custom": {"label": "Other OpenAI-compatible", "base_url": "", "base_env": "LLM_BASE_URL",
               "key_env": "LLM_API_KEY", "model_env": "LLM_MODEL"},
}
DEFAULT_SYSTEM = ("Follow the response format in the request. Put the complete Python module in a single "
                  "```python code block and do not include any other code blocks.")
THINK = re.compile(r"<think>.*?(</think>|$)", re.S)
FENCE = re.compile(r"```[ \t]*(?:python|py)?[^\n]*\n(.*?)(?:```|\Z)", re.S)
# An approach ends at a blank line or at the CONSIDERED: line some prompts ask for next.
APPROACH = re.compile(r"^[\s>*#_-]*approach[\s*_]*:[\s*_]*(.+?)(?=\n\s*\n|\n[\s>*#_-]*considered[\s*_]*:|\Z)",
                      re.I | re.M | re.S)
CONSIDERED = re.compile(r"^[\s>*#_-]*considered[\s*_]*:[\s*_]*(.+?)(?=\n\s*\n|\n[\s>*#_-]*approach[\s*_]*:|\Z)",
                        re.I | re.M | re.S)
MAX_PROMPT = 240_000
# "default" sends no thinking switch, so the server decides; "on" and "off" ask for it explicitly.
THINKING = (None, "default", "on", "off")


def load_env(path):
    """KEY=VALUE lines; real environment variables take precedence."""
    values = {}
    path = Path(path)
    if path.exists():
        for line in path.read_text().splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.removeprefix("export ").split("=", 1)
            value = value.strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
                value = value[1:-1]
            values[key.strip()] = value
    known = {spec[k] for spec in PROVIDERS.values() for k in ("base_env", "key_env", "model_env") if spec[k]}
    return {**values, **{k: os.environ[k] for k in known | set(values) if k in os.environ}}


def extract_code(text):
    """The longest fenced Python block defining solve(); tolerates a truncated last fence."""
    text = THINK.sub("", text or "")
    blocks = [b.strip() for b in FENCE.findall(text)]
    blocks = [b for b in blocks if "def solve" in b] or blocks
    if blocks:
        return max(blocks, key=len) + "\n"
    return text.strip() + "\n" if "def solve" in text else ""


def extract_approach(text):
    """The reply's APPROACH: line, else its first paragraph outside the code."""
    prose = FENCE.sub("\n\n", THINK.sub("", text or ""))
    prose = re.split(r"^<{5,9} ?SEARCH", prose, maxsplit=1, flags=re.M)[0].strip()  # Edit blocks are code, not prose.
    match = APPROACH.search(prose)
    found = match.group(1) if match else prose.split("\n\n")[0]
    return " ".join(found.replace("*", "").split())[:1000]


def extract_considered(text):
    """The reply's CONSIDERED: line (alternatives weighed but not built), or "" when it has none."""
    prose = FENCE.sub("\n\n", THINK.sub("", text or ""))
    prose = re.split(r"^<{5,9} ?SEARCH", prose, maxsplit=1, flags=re.M)[0]
    match = CONSIDERED.search(prose)
    return " ".join(match.group(1).replace("*", "").split())[:600] if match else ""


def is_loopback(url):
    host = urlsplit(url).hostname or ""
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def number(value, name, low, high, *, integer=False):
    if value is None or value == "":
        return None
    if type(value) not in (int, float) or not math.isfinite(value) or not low <= value <= high \
            or (integer and value != int(value)):
        raise ValueError(f"{name} must be a number from {low} to {high}")
    return int(value) if integer else value


class ModelRuns:
    def __init__(self, *, env_path=ROOT / ".env", log_dir=ROOT / ".runtime" / "llm_logs", opener=None, metrics=None):
        self.env_path, self.log_dir = Path(env_path), Path(log_dir)
        self.opener, self.metrics = opener, metrics  # metrics: a run_metrics.MetricsStore, sized after each call.
        self.run, self.lock = None, threading.Lock()
        self.responses = {}  # Call id -> open response, so a stalled call can be cut off.

    def config(self, provider):
        if provider not in PROVIDERS:
            raise ValueError("Unknown model provider")
        spec, env = PROVIDERS[provider], load_env(self.env_path)
        key = env.get(spec["key_env"], "") if spec["key_env"] else ""
        return {"id": provider, "label": spec["label"], "base_url": (env.get(spec["base_env"]) or spec["base_url"]).rstrip("/"),
                "key_env": spec["key_env"], "key_set": bool(key), "key_required": spec.get("key_required", False),
                "default_model": env.get(spec["model_env"], ""), "base_url_editable": not key and not spec.get("key_required")}, key

    def providers(self):
        return {"providers": [self.config(p)[0] for p in PROVIDERS], "env_file": str(self.env_path),
                "log_dir": str(self.log_dir), "default_system": DEFAULT_SYSTEM}

    def endpoint(self, provider, base_url=None):
        info, key = self.config(provider)
        url = info["base_url"]
        if base_url and base_url.rstrip("/") != url:
            if not info["base_url_editable"]:
                raise ValueError(f"Set {PROVIDERS[provider]['base_env']} in .env to change the {info['label']} endpoint")
            url = base_url.rstrip("/")
        if urlsplit(url).scheme not in ("http", "https") or not urlsplit(url).hostname:
            raise ValueError(f"Set an http(s) endpoint for {info['label']}"
                             + (f" ({PROVIDERS[provider]['base_env']} in .env)" if not info["base_url_editable"] else ""))
        if info["key_required"] and not key:
            raise ValueError(f"Add {info['key_env']} to {self.env_path.name} for {info['label']}")
        headers = {"Content-Type": "application/json", "Accept": "text/event-stream, application/json"}
        if key:
            headers["Authorization"] = "Bearer " + key
        if provider == "openrouter":
            headers["X-Title"] = "Algorithm 54 reviewer"
        return info, url, headers

    def open(self, request, timeout):
        opener = self.opener or build_opener(*([ProxyHandler({})] if is_loopback(request.full_url) else []))
        return opener.open(request, timeout=timeout)

    def models(self, provider, base_url=None):
        info, url, headers = self.endpoint(provider, base_url)
        try:
            with self.open(Request(url + "/models", headers=headers), 20) as response:
                data = json.loads(response.read(8_000_000))
        except HTTPError as failure:
            raise ValueError(f"{info['label']} model list failed: HTTP {failure.code} "
                             + self.error_text(failure.read().decode("utf-8", "replace"))) from None
        return {"provider": provider, "models": sorted(m["id"] for m in data.get("data", []) if isinstance(m, dict) and m.get("id"))}

    def request_body(self, params, url=""):
        prompt = params.get("prompt")
        if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > MAX_PROMPT:
            raise ValueError("Create the prompt in step 1 first")
        model = params.get("model")
        if not isinstance(model, str) or not model.strip() or len(model) > 200:
            raise ValueError("Choose a model")
        system = params.get("system", DEFAULT_SYSTEM)
        if not isinstance(system, str) or len(system) > 4000:
            raise ValueError("System message must be text, at most 4000 characters")
        extra = params.get("extra") or {}
        if not isinstance(extra, dict) or len(json.dumps(extra)) > 4000:
            raise ValueError("Extra request fields must be a JSON object, at most 4000 characters")
        messages = ([{"role": "system", "content": system}] if system.strip() else []) + [{"role": "user", "content": prompt}]
        body = {"model": model.strip(), "messages": messages, "stream": True,
                "stream_options": {"include_usage": True}}
        temperature = number(params.get("temperature"), "Temperature", 0, 2)
        max_tokens = number(params.get("max_tokens"), "Max tokens", 1, 1_000_000, integer=True)
        if temperature is not None:
            body["temperature"] = temperature
        if max_tokens is not None:
            body["max_tokens"] = max_tokens
        thinking = params.get("thinking")
        if thinking not in THINKING:
            raise ValueError("thinking must be 'on', 'off' or 'default'")
        if thinking in ("on", "off"):
            # Honoured by Ollama, OpenRouter and OpenAI alike.
            body["reasoning_effort"] = "medium" if thinking == "on" else "none"
            # oMLX, vLLM and llama.cpp ignore that and read the chat template's own
            # switch. OpenRouter and OpenAI don't use it, and OpenAI rejects unknown fields.
            # oMLX leaves Qwen thinking off unless this switch asks for it.
            if params.get("provider") != "openrouter" and urlsplit(url).hostname != "api.openai.com":
                body["chat_template_kwargs"] = {"enable_thinking": thinking == "on"}
        body.update({k: v for k, v in extra.items() if k not in ("messages", "stream")})
        return body

    def status(self):
        """The latest call started from the reviewer's model step (climb calls are not shown there)."""
        return self.view(self.run)

    def view(self, run):
        with self.lock:
            if not run:
                return None
            run = dict(run)
        run["elapsed_seconds"] = round((run.get("finished") or time.time()) - run["started"], 1)
        return run

    def start(self, params):
        return self.view(self.begin(params))

    def begin(self, params):
        """Start a call and return its live record. Climbs may run calls side by side, each their own;
        the reviewer's model step runs one at a time."""
        origin = params.get("origin", "reviewer")
        info, url, headers = self.endpoint(params.get("provider"), params.get("base_url"))
        body = self.request_body(params, url)
        timeout = number(params.get("timeout_seconds"), "Timeout", 5, 3600) or 600
        now = datetime.now(timezone.utc)
        log_id = now.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6]
        settings = {"base_url": url, "thinking": params.get("thinking") or "default",
                    **{k: body[k] for k in ("temperature", "max_tokens") if k in body},
                    "system": body["messages"][0]["content"] if body["messages"][0]["role"] == "system" else "",
                    "extra": params.get("extra") or {}, "log_id": log_id}
        with self.lock:
            if origin != "climb" and self.run and self.run["status"] == "running":
                raise BlockingIOError("A model call is already running. Stop it or wait.")
            run = {"id": log_id, "origin": origin, "status": "running", "provider": info["id"], "provider_label": info["label"],
                   "model": body["model"], "settings": settings, "content": "", "reasoning": "", "code": "", "approach": "",
                   "usage": None, "finish_reason": None, "error": None, "started": time.time(), "finished": None,
                   "started_at": now.isoformat(), "log_file": str(self.log_dir / f"{log_id}.json"), "stop": False}
            if origin != "climb":
                self.run = run
        redacted = {k: ("Bearer [redacted]" if k == "Authorization" else v) for k, v in headers.items()}
        log = {"id": log_id, "started_at": now.isoformat(), "provider": info["id"], "model": body["model"],
               "origin": params.get("origin", "reviewer"),
               "request": {"method": "POST", "url": url + "/chat/completions", "headers": redacted, "body": body},
               "response": None, "error": None}
        self.write_log(log)
        print(f"[model] {log_id} -> {info['label']} {body['model']} ({len(body['messages'][-1]['content'])} prompt chars)", flush=True)
        request = Request(url + "/chat/completions", method="POST", headers=headers, data=json.dumps(body).encode())
        threading.Thread(target=self.work, args=(run, request, timeout, log), daemon=True).start()
        return run

    def call(self, params, *, should_stop=None, poll_seconds=0.5):
        """Start a model call and wait for it to end; returns the final run."""
        run = self.begin(params)
        while self.view(run)["status"] == "running":
            if should_stop and should_stop():
                self.stop_call(run)
            time.sleep(poll_seconds)
        return self.view(run)

    def stop(self):
        """Stop the reviewer's model step call."""
        if self.run is not None:
            self.stop_call(self.run)
        return self.status()

    def stop_call(self, run):
        with self.lock:
            if run["status"] != "running":
                return
            run["stop"] = True
            response = self.responses.get(run["id"])
            if response is None:
                # Still waiting for response headers: release the caller now; the
                # worker logs the call once the connection ends.
                run.update(status="stopped", error="Stopped by reviewer", finished=time.time())
        # Unblock a read that is waiting on a slow model.
        try:
            response.fp.raw._sock.shutdown(socket.SHUT_RDWR)
        except Exception:
            pass

    def update(self, run, **fields):
        with self.lock:
            run.update(fields)

    def work(self, run, request, timeout, log):
        raw, status, response_headers = [], None, {}
        try:
            with self.open(request, timeout) as response:
                status, response_headers = response.status, dict(response.headers)
                with self.lock:
                    self.responses[run["id"]] = response
                if "text/event-stream" in response.headers.get("Content-Type", ""):
                    stream = StreamFile(self.log_dir / f"{log['id']}.stream.txt")
                    log["stream_file"] = str(stream.path)
                    self.write_log(log)
                    self.update(run, stream_file=str(stream.path))
                    try:
                        self.read_stream(run, response, raw, stream)
                    finally:
                        stream.close()
                else:
                    text = response.read().decode("utf-8", "replace")
                    raw.append(text)
                    self.read_message(run, json.loads(text))
            outcome = "stopped" if run["stop"] else "done"
            error = None if outcome == "done" else "Stopped by reviewer"
        except HTTPError as failure:
            status, response_headers = failure.code, dict(failure.headers or {})
            text = failure.read().decode("utf-8", "replace")
            raw.append(text)
            outcome, error = "failed", f"HTTP {failure.code}: {self.error_text(text)}"
        except Exception as failure:  # Logged and reported; the reviewer keeps running.
            outcome = "stopped" if run["stop"] else "failed"
            error = "Stopped by reviewer" if run["stop"] else (str(failure) or type(failure).__name__)
        with self.lock:
            self.responses.pop(run["id"], None)
            run.update(error=error, finished=time.time(), code=extract_code(run["content"]),
                       approach=extract_approach(run["content"]))
            final = dict(run)
        log["response"] = {"status": status, "headers": response_headers, "raw": "".join(raw),
                           "content": final["content"], "reasoning": final["reasoning"], "usage": final["usage"],
                           "finish_reason": final["finish_reason"], "extracted_code": final["code"],
                           "extracted_approach": final["approach"]}
        log.update(error=error, outcome=outcome, finished_at=datetime.now(timezone.utc).isoformat(),
                   elapsed_seconds=round(final["finished"] - final["started"], 2))
        try:
            self.write_log(log)
            if self.metrics is not None:
                try:
                    self.metrics.record_call(log)
                except Exception as failure:  # Metrics are for study; they must never break a model call.
                    print(f"[metrics] could not measure {log['id']}: {failure}", flush=True)
        finally:
            # Done only now, so whoever waits on the call finds its log and metrics row in place.
            self.update(run, status=outcome)
        print(f"[model] {log['id']} <- {outcome} in {log['elapsed_seconds']}s"
              + (f": {error}" if error else f", {len(final['content'])} chars"), flush=True)

    def read_stream(self, run, response, raw, stream):
        for line in response:
            text = line.decode("utf-8", "replace")
            raw.append(text)
            if run["stop"]:
                break
            text = text.strip()
            if not text.startswith("data:"):
                continue  # Blank separators and keep-alive comments.
            data = text[5:].strip()
            if data == "[DONE]":
                break
            chunk = json.loads(data)
            if chunk.get("error"):
                raise ValueError(self.error_text(json.dumps(chunk)))
            fields = {"usage": chunk["usage"]} if chunk.get("usage") else {}
            choice = (chunk.get("choices") or [{}])[0]
            delta = choice.get("delta") or {}
            if delta.get("content"):
                fields["content"] = run["content"] + delta["content"]
                stream.add("reply", delta["content"])
            thought = delta.get("reasoning") or delta.get("reasoning_content")
            if thought:
                fields["reasoning"] = run["reasoning"] + thought
                stream.add("thinking", thought)
            if choice.get("finish_reason"):
                fields["finish_reason"] = choice["finish_reason"]
            self.update(run, **fields)

    def read_message(self, run, data):
        if data.get("error"):
            raise ValueError(self.error_text(json.dumps(data)))
        choice = (data.get("choices") or [{}])[0]
        message = choice.get("message") or {}
        self.update(run, content=message.get("content") or "", usage=data.get("usage"),
                    reasoning=message.get("reasoning") or message.get("reasoning_content") or "",
                    finish_reason=choice.get("finish_reason"))

    @staticmethod
    def error_text(text):
        try:
            error = json.loads(text).get("error")
            return (error.get("message") if isinstance(error, dict) else str(error))[:500]
        except (ValueError, AttributeError, TypeError):
            return text.strip()[:500] or "no response body"

    def write_log(self, log):
        self.log_dir.mkdir(parents=True, exist_ok=True)
        path = self.log_dir / f"{log['id']}.json"
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(log, indent=2))
        temporary.replace(path)

    def logs(self, limit=30):
        entries = []
        for path in sorted(self.log_dir.glob("*.json"), reverse=True)[:limit]:
            try:
                log = json.loads(path.read_text())
            except (OSError, ValueError):
                continue
            usage = (log.get("response") or {}).get("usage") or {}
            entries.append({"id": log["id"], "started_at": log["started_at"], "provider": log.get("provider"),
                            "model": log.get("model"), "outcome": log.get("outcome", "running"), "error": log.get("error"),
                            "elapsed_seconds": log.get("elapsed_seconds"),
                            "completion_tokens": usage.get("completion_tokens"), "file": str(path)})
        return {"logs": entries, "log_dir": str(self.log_dir)}

    def log(self, log_id):
        if not re.fullmatch(r"\d{8}-\d{6}-[0-9a-f]{6}", log_id or ""):
            raise ValueError("Unknown model log")
        return json.loads((self.log_dir / f"{log_id}.json").read_text())

    def log_files(self, log_ids):
        """The saved files of these model calls (log and stream), for bundling elsewhere."""
        return [path for log_id in dict.fromkeys(log_ids) if re.fullmatch(r"\d{8}-\d{6}-[0-9a-f]{6}", log_id or "")
                for path in (self.log_dir / f"{log_id}.json", self.log_dir / f"{log_id}.stream.txt") if path.exists()]

    def delete_logs(self, log_ids):
        """Remove model call logs and their stream files for good; returns how many logs were removed."""
        removed = 0
        for log_id in log_ids:
            if not re.fullmatch(r"\d{8}-\d{6}-[0-9a-f]{6}", log_id or ""):
                continue
            for path in (self.log_dir / f"{log_id}.json", self.log_dir / f"{log_id}.stream.txt"):
                if path.exists():
                    path.unlink()
                    removed += path.suffix == ".json"
        return removed
