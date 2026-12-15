"""Trusted case runner: fresh processes, deadlines, private replay and saved evidence."""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time
from urllib.request import ProxyHandler, build_opener

from judge_client import judge
from server import decode_json
from trusted_engine import parse_input

ROOT = Path(__file__).resolve().parent
LOG_LIMIT = 16_000


def model_feedback(report: dict) -> dict:
    """Allowlist aggregate feedback; no case strings, names, paths, logs or answers."""
    reasons = Counter(result["reason"] for result in report["results"])
    permitted_reasons = ("solved", "no_solution", "target_not_reached", "invalid_output",
                         "solution_too_long", "time_limit_exceeded", "execution_error",
                         "judge_unavailable", "move_service_unavailable")
    return {"move_count": report.get("move_count",18),
            "case_count": report["case_count"], "verified_count": report["verified_count"],
            "success_rate": report["success_rate"],
            "total_elapsed_seconds": report["total_elapsed_seconds"],
            "successful_elapsed_seconds": report["successful_elapsed_seconds"],
            "successful_solution_moves": report["successful_solution_moves"],
            "eligible_for_comparison": report["eligible_for_comparison"],
            "termination_counts": {reason: reasons[reason] for reason in permitted_reasons if reasons[reason]}}


def service_health(base_url: str) -> dict:
    with build_opener(ProxyHandler({})).open(base_url.rstrip("/") + "/health", timeout=3) as response:
        return decode_json(response.read().decode())


def terminate(process):
    if os.name == "posix":
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    elif process.poll() is None:
        process.kill()
    process.wait()


def run_case(source: str, case: dict, *, base_url: str, judge_token: str | None = None,
             api_token: str = "", budget_cap: float | None = None) -> dict:
    value = case["input"]
    payload = parse_input(value)
    budget = payload["max_time_seconds"]
    if budget_cap is not None:
        budget = min(budget, budget_cap)
    record = {"name": case["name"], "input": value, "result": None,
              "elapsed_seconds": 0, "timed_out": False, "return_code": None,
              "verified": False, "correctness_score": 0, "reason": "execution_error",
              "execution_budget_seconds": budget}
    with tempfile.TemporaryDirectory(prefix="algorithm54-candidate-") as directory:
        candidate_dir = Path(directory)
        (candidate_dir / "candidate.py").write_text(source, encoding="utf-8")
        for src, name in ((ROOT / "candidate_bootstrap.py", "bootstrap.py"),
                          (ROOT / "client" / "transformations.py", "transformations.py")):
            (candidate_dir / name).write_bytes(src.read_bytes())
        environment = {key: os.environ[key] for key in ("PATH", "SYSTEMROOT", "TMPDIR", "LANG")
                       if key in os.environ}
        environment.update(ALGORITHM54_URL=base_url, ALGORITHM54_API_TOKEN=api_token,
                           ALGORITHM54_REQUEST_TIMEOUT=str(min(5, budget)))
        # Only the input and public proxy enter this process. This is process
        # separation, not a host filesystem sandbox; see END_TO_END.md.
        with tempfile.TemporaryFile() as stdout, tempfile.TemporaryFile() as stderr:
            started = time.perf_counter()
            process = subprocess.Popen([sys.executable, "-I", "bootstrap.py"], cwd=directory,
                                       stdin=subprocess.PIPE, stdout=stdout, stderr=stderr,
                                       env=environment, start_new_session=(os.name == "posix"))
            try:
                remaining = max(0.001, budget - (time.perf_counter() - started))
                process.communicate(json.dumps({"value": value}).encode(), timeout=remaining)
            except subprocess.TimeoutExpired:
                record.update(timed_out=True, reason="time_limit_exceeded")
            finally:
                terminate(process)
            record["elapsed_seconds"] = time.perf_counter() - started
            record["return_code"] = process.returncode
            stderr.seek(0)
            record["stderr"] = stderr.read(LOG_LIMIT).decode("utf-8", errors="replace")
            stdout.seek(0)
            raw = stdout.read(256_001)
    if record["timed_out"] or record["return_code"] != 0:
        try:
            service_health(base_url)
        except Exception:
            record["reason"] = "move_service_unavailable"
        return record
    if record["elapsed_seconds"] > budget:
        record.update(timed_out=True, reason="time_limit_exceeded")
        return record
    try:
        result = decode_json(raw.decode("utf-8"))["result"]
        if not isinstance(result, str):
            raise ValueError("result must be a string")
        record["result"] = result
    except (ValueError, TypeError, KeyError, RecursionError):
        record["reason"] = "invalid_output"
        return record
    try:
        verdict = judge(value, result, record["elapsed_seconds"], base_url=base_url,
                        judge_token=judge_token)
    except Exception:
        # A scoring outage is infrastructure failure, not evidence of a weak solver.
        record["reason"] = "judge_unavailable"
        return record
    record.update(verdict)
    return record


def evaluate(candidate_path: Path, cases_path: Path, output: Path, *,
             base_url="http://127.0.0.1:8030", judge_token=None, api_token="", budget_cap=None):
    if budget_cap is not None and (not isinstance(budget_cap, (int, float)) or budget_cap <= 0):
        raise ValueError("budget_cap must be positive")
    engine_health = service_health(base_url)
    source = candidate_path.read_text(encoding="utf-8")
    raw_cases = cases_path.read_bytes()
    cases = decode_json(raw_cases.decode("utf-8"))
    if not isinstance(cases, list) or not cases:
        raise ValueError("cases must be a nonempty JSON array")
    if len({c["name"] for c in cases}) != len(cases):
        raise ValueError("case names must be unique")
    for case in cases:
        parse_input(case["input"])
    results = [run_case(source, case, base_url=base_url, judge_token=judge_token,
                        api_token=api_token, budget_cap=budget_cap) for case in cases]
    verified = [r for r in results if r["verified"]]
    infrastructure_failures = sum(r["reason"] in ("judge_unavailable", "move_service_unavailable") for r in results)
    report = {
        "schema_version": 1, "created_at": datetime.now(timezone.utc).isoformat(),
        "candidate_sha256": hashlib.sha256(source.encode()).hexdigest(),
        "engine_sha256": engine_health["engine_sha256"],
        "engine_version": engine_health.get("engine_version","1.0-18"),
        "move_count": engine_health["move_count"],
        "cases_sha256": hashlib.sha256(raw_cases).hexdigest(),
        "client_sha256": hashlib.sha256((ROOT / "client" / "transformations.py").read_bytes()).hexdigest(),
        "case_count": len(cases), "verified_count": len(verified),
        "success_rate": len(verified) / len(cases),
        "total_elapsed_seconds": sum(r["elapsed_seconds"] for r in results),
        "successful_elapsed_seconds": sum(r["elapsed_seconds"] for r in verified),
        "successful_solution_moves": sum(r["solution_length"] for r in verified),
        "infrastructure_failures": infrastructure_failures,
        "eligible_for_comparison": infrastructure_failures == 0,
        "timing_scope": "fresh process startup, candidate import, solve and HTTP calls; excludes scoring",
        "results": results,
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_suffix(".tmp")
    temporary.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    temporary.replace(output)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--candidate", type=Path, required=True)
    parser.add_argument("--cases", type=Path, default=ROOT / "fixtures" / "hidden_cases.json")
    parser.add_argument("--output", type=Path, default=ROOT / ".runtime" / "latest_run.json")
    parser.add_argument("--feedback-output", type=Path, default=ROOT / ".runtime" / "model_feedback.json")
    parser.add_argument("--base-url", default=os.environ.get("ALGORITHM54_URL", "http://127.0.0.1:8030"))
    args = parser.parse_args()
    report = evaluate(args.candidate, args.cases, args.output, base_url=args.base_url,
                      api_token=os.environ.get("ALGORITHM54_API_TOKEN", ""))
    args.feedback_output.parent.mkdir(parents=True, exist_ok=True)
    args.feedback_output.write_text(json.dumps(model_feedback(report), indent=2) + "\n")
    print(json.dumps({key: report[key] for key in
                      ("case_count", "verified_count", "success_rate", "eligible_for_comparison")}))


if __name__ == "__main__":
    main()
