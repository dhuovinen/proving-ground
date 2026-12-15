"""Reviewer-only cube view and evidence browser, separate from the candidate API."""
from __future__ import annotations

import argparse
import json
import os
import math
from datetime import datetime, timezone
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.error import URLError, HTTPError
from urllib.parse import parse_qs, urlsplit
from urllib.request import ProxyHandler, Request, build_opener
from review_workflow import ReviewWorkflow, trace
from model_client import ModelRuns
from hill_climb import HillClimb
from run_metrics import MetricsStore
from speedcube import api as speedcube_api

ROOT = Path(__file__).resolve().parent
TARGET = "".join(c * 9 for c in "ABCDEF")
MAX_REPLAY_MOVES = 10_000
BUSY_DURING_CLIMB = {"/api/unscramble", "/api/candidate-retry", "/api/generation-start",
                     "/api/benchmark-start", "/api/headtohead-start"}


class Reviewer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address, *, base_url="http://127.0.0.1:8030", api_token="", run_file=None,
                 candidate_path=None, judge_token=None, seconds=30, env_path=None):
        if type(seconds) not in (int, float) or not math.isfinite(seconds) or seconds <= 0:
            raise ValueError("solve time must be a positive finite number")
        self.base_url, self.api_token = base_url.rstrip("/"), api_token
        self.run_file = run_file or ROOT / ".runtime" / "latest_run.json"
        self.opener = build_opener(ProxyHandler({}))
        self.workflow = ReviewWorkflow(forward=lambda state, move: self.forward(state, move),
                        base_url=self.base_url, api_token=api_token,
                        store_path=self.run_file.parent / "interactive_runs.json",
                        candidate_path=candidate_path, judge_token=judge_token, seconds=seconds,
                        legacy_run=self.run_file)
        runtime = self.run_file.parent
        self.metrics = MetricsStore(runtime / "metrics" / "model_calls.json")
        if not self.metrics.path.exists():  # First start with metrics: measure everything recorded so far.
            self.metrics.rebuild(runtime / "llm_logs", runtime / "climbs", runtime / "candidate_versions")
        self.models = ModelRuns(env_path=env_path or ROOT / ".env", log_dir=runtime / "llm_logs", metrics=self.metrics)
        self.climbs = HillClimb(self.workflow, self.models, runtime / "climbs", metrics=self.metrics)
        super().__init__(address, Handler)

    def forward(self, state, move):
        headers = {"Content-Type": "application/json"}
        if self.api_token:
            headers["Authorization"] = "Bearer " + self.api_token
        request = Request(self.base_url + "/v1/transform", method="POST", headers=headers,
                          data=json.dumps({"state": state, "function_id": move}).encode())
        with self.opener.open(request, timeout=5) as response:
            return json.loads(response.read(8192))


class Handler(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.connection.settimeout(5)

    def log_message(self, format, *args):
        pass

    def reply(self, status, data, content_type="application/json", download=False):
        body = data if isinstance(data, bytes) else json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        if download:
            filename = download if isinstance(download, str) else "algorithm54-improvement-prompt.txt"
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def do_GET(self):
        if not self.local_host():
            self.reply(403, {"error": "Reviewer is restricted to localhost"})
            return
        assets = {"/": ("index.html", "text/html; charset=utf-8"),
                  "/app.js": ("app.js", "text/javascript; charset=utf-8"),
                  "/admin.js": ("admin.js", "text/javascript; charset=utf-8"),
                  "/model.js": ("model.js", "text/javascript; charset=utf-8"),
                  "/climb.js": ("climb.js", "text/javascript; charset=utf-8"),
                  "/dashboard.js": ("dashboard.js", "text/javascript; charset=utf-8"),
                  "/cube-geometry.js": ("cube-geometry.js", "text/javascript; charset=utf-8"),
                  "/speedcube.js": ("speedcube.js", "text/javascript; charset=utf-8"),
                  "/speedcube-scan.js": ("speedcube-scan.js", "text/javascript; charset=utf-8"),
                  "/speedcube-moves.js": ("speedcube-moves.js", "text/javascript; charset=utf-8"),
                  "/speedcube.css": ("speedcube.css", "text/css; charset=utf-8"),
                  "/styles.css": ("styles.css", "text/css; charset=utf-8"),
                  "/favicon.svg": ("favicon.svg", "image/svg+xml")}
        if self.path in assets:
            file, content_type = assets[self.path]
            self.reply(200, (ROOT / "reviewer" / file).read_bytes(), content_type)
        elif self.path == "/health":
            self.reply(200, {"status": "ok", "audience": "reviewers"})
        elif self.path == "/api/bootstrap":
            cases_path = ROOT / "fixtures" / "hidden_cases.json"
            cases = json.loads(cases_path.read_text()) if cases_path.exists() else []
            run = json.loads(self.server.run_file.read_text()) if self.server.run_file.exists() else None
            self.reply(200, {"target_state": TARGET, "cases": cases, "run": run,
                            "practice_cases": sorted(self.server.workflow.practice_names()),
                            "interactive_runs": self.server.workflow.public_records(),
                            "refreshed_at": datetime.now(timezone.utc).isoformat()})
        elif self.path == "/api/candidate":
            self.reply(200, self.server.workflow.candidate())
        elif self.path == "/api/benchmarks" or self.path.startswith("/api/benchmarks?"):
            query = parse_qs(urlsplit(self.path).query)
            try:
                seconds = int(query["max_time_seconds"][0]) if "max_time_seconds" in query else None
                self.reply(200, self.server.workflow.benchmark_summary(seconds))
            except ValueError as error:
                self.reply(400, {"error": str(error)})
        elif self.path == "/api/job":
            self.reply(200, {"job": self.server.workflow.job_status()})
        elif self.path == "/api/llm-providers":
            self.reply(200, self.server.models.providers())
        elif self.path == "/api/generation":
            self.reply(200, {"run": self.server.models.status()})
        elif self.path == "/api/llm-logs":
            self.reply(200, self.server.models.logs())
        elif self.path.startswith("/api/llm-log/"):
            try:
                self.reply(200, self.server.models.log(self.path.removeprefix("/api/llm-log/")))
            except (ValueError, OSError):
                self.reply(404, {"error": "Model log not found"})
        elif self.path == "/api/climbs":
            self.reply(200, self.server.climbs.overview())
        elif self.path == "/api/metrics.csv":
            metrics = self.server.metrics
            with metrics.lock:
                if not metrics.path.exists():
                    metrics.save()
                body = metrics.path.with_suffix(".csv").read_bytes()
            self.reply(200, body, "text/csv; charset=utf-8", download="algorithm54-model-call-metrics.csv")
        elif self.path == "/api/metrics":
            metrics = self.server.metrics
            with metrics.lock:
                rows = sorted(metrics.rows.values(), key=lambda r: r["log_id"])
            self.reply(200, {"path": str(metrics.path), "csv": str(metrics.path.with_suffix(".csv")), "calls": rows})
        elif self.path.startswith("/api/climb/"):
            parts = self.path.removeprefix("/api/climb/").split("/")
            try:
                if len(parts) == 1:
                    self.reply(200, self.server.climbs.detail(parts[0]))
                elif len(parts) == 3 and parts[1] == "loop" and parts[2].isdecimal():
                    self.reply(200, self.server.climbs.loop_detail(parts[0], int(parts[2])))
                else:
                    self.reply(404, {"error": "Unknown reviewer route"})
            except ValueError as error:
                self.reply(404, {"error": str(error)})
        elif self.path == "/api/admin":
            admin = self.server.workflow.administration()
            self.server.climbs.mark_versions(admin["versions"])
            self.reply(200, admin)
        elif self.path.startswith("/api/candidate-version/"):
            try:
                version = self.server.workflow.versions.get(self.path.removeprefix("/api/candidate-version/"))
                self.reply(200, version)
            except (ValueError, OSError):
                self.reply(404, {"error": "Candidate version not found"})
        elif self.path.startswith("/api/candidate-download/"):
            try:
                version = self.server.workflow.versions.get(self.path.removeprefix("/api/candidate-download/"))
                self.reply(200, version["code"].encode(), "text/x-python; charset=utf-8",
                           download=f'candidate-v{version["number"]}.py')
            except (ValueError, OSError, KeyError):
                self.reply(404, {"error": "Candidate version not found"})
        elif self.path.startswith("/api/prompt-download/"):
            try:
                self.reply(200, self.server.workflow.prompt_file(self.path.removeprefix("/api/prompt-download/")),
                           "text/plain; charset=utf-8", download=True)
            except (ValueError, OSError):
                self.reply(404, {"error": "Prompt download not found"})
        else:
            self.reply(404, {"error": "Unknown reviewer route"})

    def do_POST(self):
        if not self.local_host():
            self.reply(403, {"error": "Reviewer is restricted to localhost"})
            return
        # Same-origin browser requests only; a reviewer can operate the controls.
        origin = self.headers.get("Origin")
        expected = "http://" + self.headers.get("Host", "")
        if origin and origin != expected:
            self.reply(403, {"error": "Reviewer requests must be same-origin"})
            return
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 256_000:
                raise ValueError("invalid request length")
            payload = json.loads(self.rfile.read(size))
            if not isinstance(payload, dict):
                raise ValueError("Provide a JSON object")
            if self.path.startswith("/api/speedcube/"):  # Speed cube training: separate from Proving Ground.
                self.reply(*speedcube_api.handle(self.path, payload))
                return
            if self.path in BUSY_DURING_CLIMB:  # A run's timings and model must not be shared.
                self.server.climbs.ensure_idle()
            if self.path == "/api/climb-start":
                response = self.server.climbs.start(payload)
            elif self.path == "/api/climb-stop":
                response = self.server.climbs.stop(payload["run_id"])
            elif self.path == "/api/climb-continue":
                response = self.server.climbs.extend(payload)
            elif self.path == "/api/climb-finish-at":
                response = self.server.climbs.finish_at(payload)
            elif self.path == "/api/climb-archive":
                response = self.server.climbs.archive(payload.get("run_ids", payload.get("run_id")),
                                                      payload.get("archived", True))
            elif self.path == "/api/climb-delete":
                response = self.server.climbs.delete(payload.get("run_ids", payload.get("run_id")))
            elif self.path == "/api/climb-move":
                response = self.server.climbs.move(payload.get("run_ids", payload.get("run_id")), payload.get("destination"))
            elif self.path == "/api/climb-resume":
                response = self.server.climbs.resume(payload["run_id"])
            elif self.path == "/api/transform":
                response = self.server.forward(payload["state"], payload["function_id"])
            elif self.path == "/api/replay":
                response = trace(self.server.forward, payload["start_state"], payload["solution"])
            elif self.path == "/api/unscramble":
                if not isinstance(payload, dict) or "state" not in payload or not set(payload) <= {"state", "max_time_seconds"}:
                    raise ValueError("Unscramble accepts only the current state and a time limit")
                response = self.server.workflow.solve(payload["state"], seconds=payload.get("max_time_seconds"))
            elif self.path == "/api/record-history":
                response = self.server.workflow.attach_history(payload["record_id"],
                                    payload["start_state"], payload["moves"])
            elif self.path == "/api/interactive-history":
                response = self.server.workflow.history(payload["record_id"])
            elif self.path == "/api/case-history":
                response = self.server.workflow.case_history(payload["name"])
            elif self.path == "/api/improvement-prompt":
                response = self.server.workflow.prompt(from_scratch=payload.get("from_scratch", False),
                            version_id=payload.get("version_id"), include_attempts=payload.get("include_attempts", True),
                            include_examples=payload.get("include_examples", True),
                            seconds=payload.get("max_time_seconds"))
                response["download_url"] = self.server.workflow.save_prompt(response["prompt"])
            elif self.path == "/api/candidate-save":
                response = self.server.workflow.versions.create(payload)
            elif self.path == "/api/candidate-activate":
                response = self.server.workflow.versions.activate(payload["version_id"])
            elif self.path == "/api/candidate-retry":
                response = self.server.workflow.retry(payload["version_id"])
            elif self.path == "/api/candidate-comparison":
                response = self.server.workflow.comparison(payload["record_id"])
            elif self.path == "/api/candidate-review":
                response = self.server.workflow.versions.review(payload)
            elif self.path == "/api/llm-models":
                response = self.server.models.models(payload["provider"], payload.get("base_url"))
            elif self.path == "/api/generation-start":
                self.server.workflow.check_prompt(payload.get("prompt"))
                response = {"run": self.server.models.start(payload)}
            elif self.path == "/api/generation-stop":
                response = {"run": self.server.models.stop()}
            elif self.path == "/api/benchmark-start":
                response = self.server.workflow.start_benchmark(payload["version_id"],
                                                                payload.get("max_time_seconds"))
            elif self.path == "/api/benchmark-result":
                response = self.server.workflow.benchmark_result(payload["sha256"], payload["name"],
                                                                 payload.get("max_time_seconds"))
            elif self.path == "/api/headtohead-start":
                response = self.server.workflow.start_head_to_head(payload["state"], payload["version_ids"],
                                                                   payload.get("history"), payload.get("max_time_seconds"))
            else:
                self.reply(404, {"error": "Unknown reviewer route"})
                return
            self.reply(200, response)
        except HTTPError as error:
            status = error.code
            error.close()
            self.reply(400 if status == 400 else 502, {"error": "Transformation service rejected request"})
        except BlockingIOError as error:
            self.reply(409, {"error": str(error)})
        except (ValueError, TypeError, KeyError) as error:
            self.reply(400, {"error": str(error) or "Invalid reviewer request"})
        except (URLError, TimeoutError, OSError) as error:
            if self.path == "/api/llm-models":
                self.reply(502, {"error": f"Could not reach the model endpoint: {getattr(error, 'reason', error)}"})
            else:
                self.reply(502, {"error": "Start the transformation service on port 8030"})

    def local_host(self):
        return self.headers.get("Host", "") in {
            f"127.0.0.1:{self.server.server_port}", f"localhost:{self.server.server_port}"
        }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=3071)
    parser.add_argument("--run-file", type=Path, default=ROOT / ".runtime" / "latest_run.json")
    parser.add_argument("--candidate", type=Path, help="initial solver for a new registry; omit to start with no code")
    parser.add_argument("--solve-seconds", type=float, default=30)
    args = parser.parse_args()
    with Reviewer(("127.0.0.1", args.port), run_file=args.run_file,
                  base_url=os.environ.get("ALGORITHM54_URL", "http://127.0.0.1:8030"),
                  api_token=os.environ.get("ALGORITHM54_API_TOKEN", ""),
                  candidate_path=args.candidate, seconds=args.solve_seconds) as service:
        print(f"Reviewer-only cube view: http://127.0.0.1:{args.port}", flush=True)
        try:
            service.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
