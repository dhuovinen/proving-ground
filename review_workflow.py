"""Trusted reviewer workflow. Candidate inputs never contain construction history."""
from __future__ import annotations

from datetime import datetime, timezone
import difflib
import hashlib
import json
import re
from pathlib import Path
from string import Template
import threading
import uuid
import sys

from evaluate import run_case, service_health, model_feedback
from candidate_versions import CandidateVersions
from model_client import MAX_PROMPT
from trusted_engine import TARGET_STATE, MOVE_COUNT, validate_state

ROOT = Path(__file__).resolve().parent
MAX_MOVES = 10_000
# An unsolved benchmark problem costs the judge's move limit, so totals always compare.
UNSOLVED_MOVES = MAX_MOVES
EVIDENCE_LIMIT = 300  # Characters of a solver's own diagnostics or stderr kept per practice problem.
DETAILED_ATTEMPTS = 3
ATTEMPT_CHARS = 280  # A prior attempt's approach is a short summary in prompts.
BRIEF_ATTEMPT_CHARS = 110  # In a compact history, attempts not shown in full keep only this much.
TRIED_CHARS = 200  # Each approach put off limits at escalation level 3 and above.
RECENT_SHOWN = 6  # The exploration map shows this many latest attempts in full.
FAMILY_APPROACH_CHARS = 240
IDEA_CHARS, IDEAS_SHOWN = 200, 8  # Alternatives attempts weighed but did not build.
TIE_DIFF_LINES = 80  # A brief tie shows its difference from the best only when it is at most this long.
CONSIDERED_LINE = ('2. One line starting "CONSIDERED:" that names the main alternatives you weighed but did not '
                   "implement, and why,\n   in at most two sentences. Later attempts will see it, so ideas are not lost.")
CHECK_PROBLEMS = 2  # The quick check runs a solver on the first example problems only.
# The quick check also runs the last check problem with this short limit, so a solver gives up at once and
# its give-up path runs: a crash there would otherwise show only after the full limit, or not at all when the
# check problems are solved. Only a crash or a malformed answer counts against this run.
GIVE_UP_SECONDS = 1
# The seconds a solver may take per problem. Every solve, benchmark and prompt names its limit;
# results at different limits never mix. 30 s was the original limit and keeps the bare keys.
TIME_LIMITS = (5, 30)
LEGACY_TIME_LIMIT = 30
REVIEW_CHECKLIST = """\
Act as a skeptical reviewer who did not write this code, then fix what you find:
1. Find the cause of the failure above and fix it. Trace the code by hand on a tiny case.
2. Rely only on what the problem statement guarantees.
3. Every loop must stop as soon as a solution is found or a limit is reached. Check the time
   limit inside the longest-running loops, with enough margin to always return in time.
4. Do not hide failures with silent fallbacks or bare except. Check any table you derive
   against apply before relying on it.
5. Before returning a solution, replay it with apply and confirm it reaches the target;
   otherwise return solved:false with diagnostics.
6. Keep the change as small as possible. Do not restructure or rewrite parts that work.
   Make sure the module is valid Python with exactly the required interface."""
EDIT_FORMAT = """\
2. Your change to the current best solution, as one or more edit blocks in this form:
<<<<<<< SEARCH
lines copied exactly from the current best solution
=======
the lines that replace them
>>>>>>> REPLACE
   Each SEARCH part must match exactly one place in the current best solution, including
   indentation. Keep it short but unique. Edits are applied in order. Prefer focused edits
   that keep what already works. If you decide to replace most of the solution, give the
   complete Python module in a single ```python code block instead of edit blocks."""
TASK_PATH = ROOT / "MODEL_TASK.md"
INFRASTRUCTURE = ("judge_unavailable", "move_service_unavailable")
REASONS = ("no_solution", "target_not_reached", "invalid_output", "solution_too_long",
           "time_limit_exceeded", "execution_error") + INFRASTRUCTURE


def clip(text, limit):
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[:limit - 1] + "…"


def benchmark_score(results):
    solved = [r for r in results if r.get("verified")]
    return {"solved": len(solved), "cases": len(results),
            "total_moves": sum(r.get("solution_length") or 0 for r in solved)
                           + UNSOLVED_MOVES * (len(results) - len(solved))}


def subset_report(report, names):
    """The report restricted to the named problems, with its aggregates recomputed."""
    results = [r for r in report["results"] if r["name"] in names]
    verified = [r for r in results if r.get("verified")]
    return {**report, "results": results, "case_count": len(results), "verified_count": len(verified),
            "success_rate": len(verified) / len(results) if results else 0,
            "total_elapsed_seconds": sum(r["elapsed_seconds"] for r in results),
            "successful_elapsed_seconds": sum(r["elapsed_seconds"] for r in verified),
            "successful_solution_moves": sum(r.get("solution_length") or 0 for r in verified)}


def report_key(sha, seconds):
    """Benchmarks are kept per source hash and time limit; 30 s reports keep the bare hash."""
    return sha if seconds == LEGACY_TIME_LIMIT else f"{sha}@{seconds:g}s"


def report_limit(report):
    return report.get("time_limit_seconds", LEGACY_TIME_LIMIT)


def case_input(case, seconds):
    """A benchmark problem's input with the time limit it runs under."""
    payload = json.loads(case["input"])
    if payload.get("max_time_seconds") == seconds:
        return case["input"]
    payload["max_time_seconds"] = seconds
    return json.dumps(payload, separators=(",", ":"))


def scramble_id(value):
    return hashlib.sha256(json.loads(value)["start_state"].encode()).hexdigest()[:8]


def trace(forward, start, moves):
    validate_state(start)
    if not isinstance(moves, list) or len(moves) > MAX_MOVES:
        raise ValueError("sequence must contain at most 10000 moves")
    if any(type(i) is not int or not 0 <= i < MOVE_COUNT for i in moves):
        raise ValueError("invalid move identifier")
    states = [start]
    for move in moves:
        state = forward(states[-1], move)["state"]
        validate_state(state)
        states.append(state)
    return {"start_state": start, "moves": moves, "states": states,
            "current_state": states[-1]}


def budget_text(tokens):
    """The prompt's note on a thinking budget, so the model can pace its thinking; empty without one."""
    if not tokens:
        return ""
    return (f"\nTHINKING BUDGET\nYou may think for about {tokens:,} tokens before replying. If your thinking reaches "
            "that, it is cut off and you are asked to write your reply straight away from your thinking so far, with "
            "no more thinking. Settle on an approach well before then and leave room to check it.\n")


class ReviewWorkflow:
    def __init__(self, *, forward, base_url, api_token, store_path,
                 candidate_path=None, judge_token=None, seconds=30, cases_path=None, legacy_run=None,
                 split_path=None):
        self.forward, self.base_url, self.api_token = forward, base_url, api_token
        self.store_path = Path(store_path)
        # Without an explicit source a new registry starts empty: no code is required.
        self.candidate_path = Path(candidate_path) if candidate_path else None
        self.judge_token, self.seconds = judge_token, seconds
        self.lock, self.solve_lock = threading.Lock(), threading.Lock()
        self.records = json.loads(self.store_path.read_text()) if self.store_path.exists() else []
        self.case_cache = {}
        self.versions = CandidateVersions(self.store_path.parent / "candidate_versions", self.candidate_path)
        self.cases_path = Path(cases_path or ROOT / "fixtures" / "hidden_cases.json")
        # Practice problems are shown to the model; the rest are hidden and alone score.
        self.split_path = Path(split_path or ROOT / "benchmark_split.json")
        # Benchmark reports are keyed by source hash: identical code shares one result.
        self.benchmark_path = self.store_path.parent / "benchmarks.json"
        self.benchmarks = json.loads(self.benchmark_path.read_text()) if self.benchmark_path.exists() else {}
        self.job, self.job_lock = None, threading.Lock()
        legacy = Path(legacy_run) if legacy_run else None
        if legacy and legacy.exists():
            report = json.loads(legacy.read_text())
            if report.get("candidate_sha256") and report["candidate_sha256"] not in self.benchmarks:
                self.benchmarks[report["candidate_sha256"]] = report
                self.save_benchmarks()

    def save_benchmarks(self):
        self.benchmark_path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.benchmark_path.with_suffix(".tmp")
        temporary.write_text(json.dumps(self.benchmarks, indent=2) + "\n")
        temporary.replace(self.benchmark_path)

    def time_limit(self, seconds=None):
        """The per-problem time limit a request asks for; none given means the server's default."""
        if seconds is None:
            return self.seconds
        if type(seconds) not in (int, float) or seconds not in TIME_LIMITS:
            raise ValueError("The time limit must be 5 or 30 seconds per problem")
        return int(seconds)

    def cases(self):
        raw = self.cases_path.read_bytes()
        return json.loads(raw), hashlib.sha256(raw).hexdigest()

    def practice_names(self):
        if not self.split_path.exists():
            return set()
        return set(json.loads(self.split_path.read_text()).get("practice", []))

    def scores(self, results):
        """Ranking uses the hidden problems only; the practice score is shown alongside."""
        practice = self.practice_names()
        return {**benchmark_score([r for r in results if r["name"] not in practice]),
                "practice": benchmark_score([r for r in results if r["name"] in practice])}

    def benchmark_summary(self, seconds=None):
        """Benchmark reports at one time limit, keyed by source hash."""
        seconds = self.time_limit(seconds)
        cases, cases_sha = self.cases() if self.cases_path.exists() else ([], None)
        try:
            engine = service_health(self.base_url).get("engine_sha256")
        except Exception:
            engine = None
        reports = {}
        with self.lock:
            for report in self.benchmarks.values():
                if report_limit(report) != seconds:
                    continue
                sha = report["candidate_sha256"]
                results = [{key: r.get(key) for key in ("name", "verified", "reason", "solution_length", "elapsed_seconds")}
                           for r in report["results"]]
                reports[sha] = {"created_at": report["created_at"], "results": results,
                                "engine_sha256": report.get("engine_sha256"),
                                "cases_sha256": report.get("cases_sha256"),
                                "total_elapsed_seconds": report.get("total_elapsed_seconds"),
                                "eligible_for_comparison": report.get("eligible_for_comparison", False),
                                "current": report.get("cases_sha256") == cases_sha
                                           and (engine is None or report.get("engine_sha256") == engine),
                                **self.scores(report["results"])}
        practice = self.practice_names()
        return {"cases": [c["name"] for c in cases], "cases_sha256": cases_sha, "engine_sha256": engine,
                "practice_cases": [c["name"] for c in cases if c["name"] in practice],
                "hidden_cases": [c["name"] for c in cases if c["name"] not in practice],
                "unsolved_moves": UNSOLVED_MOVES, "reports": reports, "job": self.job_status(),
                "time_limit_seconds": seconds}

    def benchmark_result(self, sha, name, seconds=None):
        with self.lock:
            report = self.benchmarks.get(report_key(sha, self.time_limit(seconds)))
            record = next((r for r in report["results"] if r["name"] == name), None) if report else None
        if record is None:
            raise ValueError("No benchmark result for that version and problem")
        return dict(record)

    def run_benchmark(self, version_id, progress=lambda done: None, seconds=None):
        seconds = self.time_limit(seconds)
        candidate = self.versions.get(version_id)
        if not candidate["id"]:
            raise ValueError("Choose a saved candidate version")
        cases, cases_sha = self.cases()
        health = service_health(self.base_url)
        results = []
        for case in cases:
            with self.solve_lock:  # Serialize with any interactive test.
                results.append(run_case(candidate["code"], {"name": case["name"], "input": case_input(case, seconds)},
                                        base_url=self.base_url, api_token=self.api_token,
                                        judge_token=self.judge_token))
            progress(len(results))
        failures = sum(r["reason"] in INFRASTRUCTURE for r in results)
        verified = [r for r in results if r["verified"]]
        report = {"schema_version": 1, "created_at": datetime.now(timezone.utc).isoformat(),
                  "candidate_sha256": candidate["sha256"], "candidate_version_id": candidate["id"],
                  "engine_sha256": health.get("engine_sha256"), "engine_version": health.get("engine_version"),
                  "move_count": health.get("move_count", MOVE_COUNT), "cases_sha256": cases_sha,
                  "time_limit_seconds": seconds,
                  "case_count": len(cases), "verified_count": len(verified),
                  "success_rate": len(verified) / len(cases),
                  "total_elapsed_seconds": sum(r["elapsed_seconds"] for r in results),
                  "successful_elapsed_seconds": sum(r["elapsed_seconds"] for r in verified),
                  "successful_solution_moves": sum(r.get("solution_length") or 0 for r in verified),
                  "infrastructure_failures": failures, "eligible_for_comparison": failures == 0,
                  "timing_scope": "fresh process startup, candidate import, solve and HTTP calls; excludes scoring",
                  "results": results}
        with self.lock:
            self.benchmarks[report_key(candidate["sha256"], seconds)] = report
            self.save_benchmarks()
        return self.scores(results)

    def check_problems(self):
        """The example problems the quick check uses, with their prompt numbers (P1, P2, ...)."""
        cases, practice = self.cases()[0], self.practice_names()
        shown = [c for c in cases if c["name"] in practice]
        return [(number, case) for number, case in enumerate(shown, 1)][:CHECK_PROBLEMS]

    def quick_check(self, code, seconds=None):
        """Run code on the first example problems only. Hidden problems are never used here.

        Returns one entry per problem, or None when the service failed (nothing is learned).
        """
        seconds = self.time_limit(seconds)
        problems = self.check_problems()
        runs = [(number, case, seconds, False) for number, case in problems]
        if problems and GIVE_UP_SECONDS < seconds:
            runs.append((*problems[-1], GIVE_UP_SECONDS, True))
        results = []
        for number, case, limit, probe in runs:
            with self.solve_lock:
                result = run_case(code, {"name": case["name"], "input": case_input(case, limit)}, base_url=self.base_url,
                                  api_token=self.api_token, judge_token=self.judge_token)
            if result["reason"] in INFRASTRUCTURE:
                return None
            label = f"P{number} with a {limit:g} s limit (checks that giving up works)" if probe else f"P{number}"
            entry = {"problem": f"P{number} at {limit:g} s" if probe else f"P{number}",
                     "name": case["name"] + (f"@{limit:g}s" if probe else ""), "verified": bool(result.get("verified")),
                     "reason": result["reason"], "moves": result.get("solution_length"),
                     "seconds": round(result["elapsed_seconds"], 2),
                     "text": f"{label}: " + json.loads(case["input"])["start_state"] + " -> " + self.practice_result(result)}
            if probe:
                entry["give_up_check"] = True
            results.append(entry)
        return results

    def repair_prompt(self, *, failure, code=None, best_code=None, edits=None, seconds=None, thinking_budget=None):
        """Ask for a minimal fix after a failed quick check. It carries no history and no hidden problem."""
        head = ("Write an executable Python algorithm.\n\nOBJECTIVE\nThe solver below failed a quick check before "
                "scoring. Fix it with the smallest change that makes it work, keeping its approach.\n")
        body = "\n" + self.task_statement(seconds) + "\n\nQUICK CHECK RESULT\n" + failure.rstrip() + "\n"
        if code is not None:
            body += "\nTHE SOLVER\n```python\n" + code.rstrip("\n") + "\n```\n"
        else:  # Edits that could not be applied: show what they were meant to change.
            body += ("\nCURRENT BEST SOLUTION\n```python\n" + best_code.rstrip("\n") + "\n```\n"
                     "\nTHE EDITS THAT COULD NOT BE APPLIED\n" + edits.strip() + "\n")
        response = ("\nREVIEW BEFORE REPLYING\n" + REVIEW_CHECKLIST + "\n\nRESPONSE FORMAT\n"
                    "Reply in exactly this order, with nothing else:\n"
                    "1. One line starting \"APPROACH:\" that says what you fixed, in at most two sentences.\n"
                    "2. The complete corrected Python module in a single ```python code block.\n"
                    + budget_text(thinking_budget))
        prompt = head + body + response
        self.check_prompt(prompt)
        return prompt

    def near_limit(self, report, margin):
        """Hidden problems solved within margin seconds of the time limit: luck can decide these."""
        practice = self.practice_names()
        return sorted(r["name"] for r in report["results"] if r["name"] not in practice and r.get("verified")
                      and r["elapsed_seconds"] >= report_limit(report) - margin)

    def keep_report(self, sha, report):
        """Make report the one a solver is known by at its time limit (used after a confirming re-run)."""
        with self.lock:
            self.benchmarks[report_key(sha, report_limit(report))] = report
            self.save_benchmarks()

    def job_status(self):
        with self.job_lock:
            return dict(self.job) if self.job else None

    def start_job(self, kind, label, total, task):
        with self.job_lock:
            if self.job and self.job["status"] == "running":
                raise BlockingIOError(f"{self.job['label']} is still running. Please wait.")
            job = {"id": uuid.uuid4().hex, "kind": kind, "label": label, "total": total, "done": 0,
                   "status": "running", "error": None, "result": None,
                   "started_at": datetime.now(timezone.utc).isoformat(), "finished_at": None}
            self.job = job

        def progress(done):
            with self.job_lock:
                job["done"] = done

        def work():
            try:
                result = task(progress)
                outcome = {"status": "done", "result": result}
            except Exception as error:  # Reported to the reviewer; the server keeps running.
                outcome = {"status": "failed", "error": str(error) or type(error).__name__}
            with self.job_lock:
                job.update(outcome, finished_at=datetime.now(timezone.utc).isoformat())

        threading.Thread(target=work, daemon=True).start()
        return dict(job)

    def start_benchmark(self, version_id, seconds=None):
        seconds = self.time_limit(seconds)
        version = self.versions.get(version_id)
        total = len(self.cases()[0])
        return self.start_job("benchmark", f"Benchmark v{version['number']} ({seconds:g} s limit)", total,
                              lambda progress: {"version_id": version_id, "time_limit_seconds": seconds,
                                                **self.run_benchmark(version_id, progress, seconds)})

    def head_to_head(self, state, version_ids, history=None, progress=lambda done: None, seconds=None):
        records = []
        for version_id in version_ids:
            records.append(self.solve(state, version_id=version_id, seconds=seconds)["id"])
            progress(len(records))
        if history:
            verified = self.attach_history(records[0], history["start_state"], history["moves"])
            with self.lock:
                for record_id in records[1:]:
                    self.find(record_id)["reviewer_history"] = verified
                self.save()
        return {"record_ids": records, "scramble_id": scramble_id(json.dumps({"start_state": state}))}

    def start_head_to_head(self, state, version_ids, history=None, seconds=None):
        seconds = self.time_limit(seconds)
        validate_state(state)
        if not isinstance(version_ids, list) or not version_ids or len(version_ids) > 12:
            raise ValueError("Choose between one and twelve solver versions")
        version_ids = list(dict.fromkeys(version_ids))
        for version_id in version_ids:
            self.versions.get(version_id)
        if history is not None and (not isinstance(history, dict) or set(history) != {"start_state", "moves"}):
            raise ValueError("history must contain start_state and moves")
        return self.start_job("head_to_head", f"Head-to-head ({len(version_ids)} solvers, {seconds:g} s limit)",
                              len(version_ids),
                              lambda progress: self.head_to_head(state, version_ids, history, progress, seconds))

    def candidate(self):
        return {**self.versions.get(),
                "target_state": TARGET_STATE, "max_time_seconds": self.seconds,
                "time_limits": list(TIME_LIMITS), "move_count": MOVE_COUNT}

    def administration(self):
        records = self.public_records()
        latest = self.comparison(records[-1]["id"]) if records and records[-1].get("retry_of") else None
        return {**self.versions.snapshot(), "runs": records, "latest_comparison": latest,
                "max_time_seconds": self.seconds, "time_limits": list(TIME_LIMITS), "move_count": MOVE_COUNT}

    def remove_versions(self, version_ids):
        """Delete versions with everything recorded about them: head-to-head runs, and benchmark
        reports that no remaining version shares (identical code shares one report)."""
        ids = set(version_ids)
        if not ids:
            return {"versions": 0, "head_to_head_runs": 0, "benchmark_reports": 0}
        if self.job and self.job["status"] == "running":
            raise BlockingIOError("Wait for the running benchmark or head-to-head to finish, then delete.")
        removed = self.versions.remove(ids)
        kept = {v["sha256"] for v in self.versions.snapshot()["versions"]}
        gone = {v["sha256"] for v in removed} - kept
        with self.lock:
            records = [r for r in self.records if r.get("candidate_version_id") not in ids]
            runs = len(self.records) - len(records)
            if runs:
                self.records = records
                self.save()
            keys = [k for k, r in self.benchmarks.items() if r.get("candidate_sha256") in gone]
            for key in keys:
                del self.benchmarks[key]
            if keys:
                self.save_benchmarks()
        return {"versions": len(removed), "head_to_head_runs": runs, "benchmark_reports": len(keys)}

    def save_prompt(self, prompt):
        key = uuid.uuid4().hex
        directory = self.store_path.parent / "prompts"
        directory.mkdir(parents=True, exist_ok=True)
        (directory / (key + ".txt")).write_text(prompt, encoding="utf-8")
        return "/api/prompt-download/" + key

    def prompt_file(self, key):
        if re.fullmatch(r"[0-9a-f]{32}", key) is None:
            raise ValueError("invalid prompt download")
        return (self.store_path.parent / "prompts" / (key + ".txt")).read_bytes()

    def save(self):
        # Caller owns lock. Runtime data never enters the downloadable package.
        self.store_path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.store_path.with_suffix(".tmp")
        temporary.write_text(json.dumps(self.records, indent=2) + "\n")
        temporary.replace(self.store_path)

    def public_records(self):
        with self.lock:
            return [{k: v for k, v in record.items() if k != "reviewer_history"}
                    | {"has_history": "reviewer_history" in record, "scramble_id": scramble_id(record["input"])}
                    for record in self.records]

    def solve(self, state, *, version_id=None, retry_of=None, input_value=None, seconds=None):
        seconds = self.time_limit(seconds)
        validate_state(state)
        if not self.solve_lock.acquire(blocking=False):
            raise BlockingIOError("An unscramble test is already running. Please wait.")
        try:
            candidate = self.versions.get(version_id)
            if not candidate["id"]:
                raise ValueError("Save and activate an executable Python candidate first")
            health = service_health(self.base_url)
            # Only the current state plus fixed runtime settings enter run_case.
            # No reviewer history is supplied or consulted before execution.
            value = input_value or json.dumps({"start_state": state, "target_state": TARGET_STATE,
                                "max_time_seconds": seconds}, separators=(",", ":"))
            record = run_case(candidate["code"], {"name": "interactive_test", "input": value},
                              base_url=self.base_url, api_token=self.api_token,
                              judge_token=self.judge_token)
            record = {**record, "id": uuid.uuid4().hex,
                      "created_at": datetime.now(timezone.utc).isoformat(),
                      "candidate_sha256": candidate["sha256"],
                      "candidate_version_id": candidate["id"],
                      "candidate_title": candidate["title"], "candidate_number": candidate["number"],
                      "engine_sha256": health.get("engine_sha256"),
                      "engine_version": health.get("engine_version"), "retry_of": retry_of,
                      "runtime_sha256": hashlib.sha256((sys.version + sys.executable).encode()
                           + (ROOT / "uv.lock").read_bytes()
                           + (ROOT / "client/transformations.py").read_bytes()).hexdigest()}
            record["name"] = "Interactive " + record["id"][:8]
            with self.lock:
                self.records.append(record)
                self.save()
            return dict(record)
        finally:
            self.solve_lock.release()

    def retry(self, version_id):
        # Select the immutable version and latest input before execution. Activation
        # is independent, so a trial need not replace the active version.
        self.versions.get(version_id)
        with self.lock:
            if not self.records:
                raise ValueError("Run an Unscramble test first; there is no latest problem to retry")
            previous = dict(self.records[-1])
        payload = json.loads(previous["input"])
        result = self.solve(payload["start_state"], version_id=version_id,
                            retry_of=previous["id"], input_value=previous["input"])
        if "reviewer_history" in previous:
            # Attach already-verified reviewer evidence only after the trial.
            with self.lock:
                self.find(result["id"])["reviewer_history"] = previous["reviewer_history"]
                self.save()
        return self.comparison(result["id"])

    def comparison(self, record_id):
        with self.lock:
            result = self.find(record_id)
            previous = self.find(result.get("retry_of")) if result else None
            if previous is None:
                raise ValueError("This test has no prior comparison")
            result, previous = (dict(r) for r in (result, previous))
        comparable = (previous["input"] == result["input"] and bool(previous.get("engine_sha256"))
                      and bool(previous.get("runtime_sha256"))
                      and previous.get("engine_sha256") == result.get("engine_sha256")
                      and previous.get("runtime_sha256") == result.get("runtime_sha256")
                      and all(r.get("reason") not in ("judge_unavailable", "move_service_unavailable")
                              for r in (previous, result)))
        return {"record": {k: v for k, v in result.items() if k != "reviewer_history"},
                "previous": {k: v for k, v in previous.items() if k != "reviewer_history"},
                "comparable": comparable,
                "note": "Same input and time budget; one trial does not establish general improvement."
                        if comparable else "Same input; runtime/engine provenance differs or is unavailable, or infrastructure failed. Rerun both versions for a controlled comparison."}

    def find(self, record_id):
        return next((r for r in self.records if r["id"] == record_id), None)

    def attach_history(self, record_id, start, moves):
        with self.lock:
            record = self.find(record_id)
            if record is None:
                raise ValueError("unknown test")
            expected = json.loads(record["input"])["start_state"]
        history = trace(self.forward, start, moves)
        if history["current_state"] != expected:
            raise ValueError("construction history does not match the solver's input state")
        with self.lock:
            self.find(record_id)["reviewer_history"] = history
            self.save()
        return history

    def history(self, record_id):
        with self.lock:
            record = self.find(record_id)
            if record is None or "reviewer_history" not in record:
                raise ValueError("no recorded construction history for this test")
            return record["reviewer_history"]

    def case_history(self, name):
        if name in self.case_cache:
            return self.case_cache[name]
        histories = json.loads((ROOT / "fixtures/case_histories.json").read_text())
        if name not in histories:
            raise ValueError("no recorded construction history for this problem")
        witness = histories[name]
        history = trace(self.forward, witness["start_state"], witness["moves"])
        if history["current_state"] != witness["current_state"]:
            raise ValueError("construction history verification failed")
        self.case_cache[name] = history
        return history

    def check_prompt(self, text):
        """Refuse text that would show a hidden scoring problem to a generation model."""
        if isinstance(text, str) and self.cases_path.exists():
            practice = self.practice_names()
            for case in self.cases()[0]:
                if case["name"] not in practice and json.loads(case["input"])["start_state"] in text:
                    raise ValueError(f"The prompt would show the model hidden problem {case['name']}'s state "
                                     "(for example in the function observations). "
                                     "Scramble a fresh state in the Cube lab and rebuild the prompt.")

    def practice_result(self, result):
        """One practice problem's outcome and the solver's own evidence. Never used for hidden problems."""
        moves = result.get("solution_length")
        text = (f"solved in {moves} move{'s' if moves != 1 else ''}" if result.get("verified") else
                "not solved (" + (result["reason"] if result["reason"] in REASONS else "failed") + ")")
        text += f", {result['elapsed_seconds']:.2f} s"
        counters = result.get("statistics_reported")
        if counters:
            text += f", {counters['states_examined']} states examined, {counters['function_calls']} function calls"
        try:
            note = json.loads(result["result"])["statistics"]["diagnostics"]
        except (ValueError, TypeError, KeyError, RecursionError):
            note = ""
        if note:
            text += "; diagnostics: " + clip(note if isinstance(note, str) else json.dumps(note), EVIDENCE_LIMIT)
        log = " ".join(str(result.get("stderr") or "").split())
        if log and not result.get("verified"):
            text += "; stderr ends: " + log[-EVIDENCE_LIMIT:]
        return text

    def conditions(self, seconds=None):
        """What must stay fixed for scores to be comparable within a hill climbing run."""
        health = service_health(self.base_url)
        return {"engine_sha256": health.get("engine_sha256"), "engine_version": health.get("engine_version"),
                "cases_sha256": self.cases()[1], "template_sha256": self.template_sha256(),
                "split_sha256": hashlib.sha256(self.split_path.read_bytes()).hexdigest() if self.split_path.exists() else None,
                "time_limit_seconds": self.time_limit(seconds)}

    def template_sha256(self):
        return hashlib.sha256(TASK_PATH.read_bytes()).hexdigest()

    def benchmark_report(self, sha, seconds=None):
        with self.lock:
            return self.benchmarks.get(report_key(sha, self.time_limit(seconds)))

    def hidden_text(self, report):
        """Allowlisted totals over the undisclosed problems: no names, states or answers."""
        hidden = subset_report(report, {r["name"] for r in report["results"]} - self.practice_names())
        score = benchmark_score(hidden["results"])
        ends = ", ".join(f"{k} {v}" for k, v in model_feedback(hidden)["termination_counts"].items())
        return f"{score['solved']}/{score['cases']} solved, {score['total_moves']} total moves ({ends})"

    def lineage(self, version_id):
        """A saved version and its ancestors, oldest first, as prior attempts."""
        by_id, chain = {v["id"]: v for v in self.versions.snapshot()["versions"]}, []
        version = by_id.get(version_id)
        while version and version not in chain:
            chain.insert(0, version)
            version = by_id.get(version.get("parent_id"))
        return [{"label": f"Version {v['number']}", "approach": v.get("changes") or v["title"], "sha256": v["sha256"]}
                for v in chain]

    def example_outcomes(self, sha, seconds=None):
        """{example number: (solved, moves, reason)} for a scored solver, from its benchmark at this limit."""
        seconds = self.time_limit(seconds)
        report = self.benchmark_report(sha, seconds) if sha else None
        if not report or not self.cases_path.exists():
            return {}
        practice = self.practice_names()
        shown = [c for c in self.cases()[0] if c["name"] in practice]
        results = {r["name"]: r for r in report["results"]}
        found = {}
        for number, case in enumerate(shown, 1):
            result = results.get(case["name"])
            if result and result.get("input") == case_input(case, seconds):
                found[number] = (bool(result.get("verified")), result.get("solution_length"), result.get("reason"))
        return found

    @staticmethod
    def ranges(numbers):
        """[1, 2, 3, 5] -> "P1–P3, P5"."""
        numbers, parts, start = sorted(numbers), [], None
        for i, n in enumerate(numbers):
            start = n if start is None else start
            if i + 1 == len(numbers) or numbers[i + 1] != n + 1:
                parts.append(f"P{start}" if start == n else f"P{start}–P{n}")
                start = None
        return ", ".join(parts)

    def example_pattern(self, outcomes):
        """One line: which examples a solver solved (with the move range) and why the rest were not."""
        if not outcomes:
            return "examples not measured"
        solved = [n for n, (ok, _, _) in outcomes.items() if ok]
        moves = [m for n, (ok, m, _) in outcomes.items() if ok and m is not None]
        parts = []
        if solved:
            span = f" ({min(moves)}–{max(moves)} moves)" if moves and min(moves) != max(moves) else (
                f" ({moves[0]} moves)" if moves else "")
            parts.append(f"solved {self.ranges(solved)}{span}")
        failed = {}
        for n, (ok, _, reason) in outcomes.items():
            if not ok:
                why = "time limit" if reason == "time_limit_exceeded" else (reason or "failed").replace("_", " ")
                failed.setdefault(why, []).append(n)
        parts += [f"{why} {self.ranges(ns)}" for why, ns in failed.items()]
        return "; ".join(parts) if parts else "no examples solved"

    def exploration_block(self, attempts, families, seconds=None):
        """Prior attempts as a map: approach families with their example-problem patterns, the
        alternatives attempts weighed but did not build, and the latest attempts in full.

        attempts: as for attempts_block, plus optional considered (text) and family (letter).
        families: lists of attempts that share much of their code, oldest family first.
        Only example-problem results are described; undisclosed problems appear nowhere here.
        """
        if not attempts:
            return ""
        seconds = self.time_limit(seconds)
        outcomes = {a["sha256"]: self.example_outcomes(a["sha256"], seconds) for a in attempts if a.get("sha256")}
        text = (f"\n\nEXPLORATION SO FAR ({len(attempts)} attempts)\n"
                "Results below are on the example problems only (P1–P10 above). The score that decides is on the "
                "unshown problems; the current best's score on those is given with its code.\n")
        if families:
            text += "\nApproach families (attempts grouped by how much of their code they share):\n"
        for family in families:
            letter = family[0]["family"]
            measured = [a for a in family if outcomes.get(a["sha256"])]

            def strength(a):
                found = outcomes.get(a["sha256"]) or {}
                return (sum(ok for ok, _, _ in found.values()), -sum(m or 0 for ok, m, _ in found.values() if ok))
            lead = max(family, key=lambda a: (bool(a.get("kept")), strength(a)))
            kept = sum(bool(a.get("kept")) for a in family)
            solved_by = {}
            for a in measured:
                for n, (ok, _, _) in outcomes[a["sha256"]].items():
                    solved_by.setdefault(n, 0)
                    solved_by[n] += ok
            numbers = sorted(solved_by)
            always = [n for n in numbers if solved_by[n] == len(measured)]
            never = [n for n in numbers if solved_by[n] == 0]
            some = [n for n in numbers if 0 < solved_by[n] < len(measured)]
            pattern = "; ".join(p for p in (always and f"every one solved {self.ranges(always)}",
                                            some and "some solved " + ", ".join(f"P{n} ({solved_by[n]})" for n in some),
                                            never and f"none solved {self.ranges(never)}") if p)
            best_examples = strength(lead)[0] if outcomes.get(lead["sha256"]) else None
            text += (f"Family {letter}: {len(family)} attempt{'s' if len(family) != 1 else ''} "
                     f"({family[0]['label']} to {family[-1]['label']}"
                     + (f", {kept} became the best" if kept else "") + ")"
                     + (f"; strongest {lead['label']}, {best_examples}/{len(outcomes[lead['sha256']])} examples" if best_examples is not None else "")
                     + f"\n  Approach ({lead['label']}): {clip(lead.get('approach'), FAMILY_APPROACH_CHARS) or 'no description'}\n"
                     + (f"  Examples ({len(measured)} measured at this time limit): {pattern}\n" if pattern else ""))
        unscored = [a for a in attempts if not a.get("sha256")]
        if unscored:
            kinds = {}
            for a in unscored:
                kinds[a.get("outcome") or "not scored"] = kinds.get(a.get("outcome") or "not scored", 0) + 1
            text += (f"Not scored: {len(unscored)} attempt{'s' if len(unscored) != 1 else ''} ("
                     + "; ".join(f"{n} {k}" for k, n in kinds.items()) + ").\n")
        ideas, seen = [], set()
        for a in reversed(attempts):
            idea = " ".join((a.get("considered") or "").split())
            if idea and idea.lower() not in seen:
                seen.add(idea.lower())
                ideas.append((a["label"], idea))
            if len(ideas) == IDEAS_SHOWN:
                break
        if ideas:
            text += "\nAlternatives weighed but not built (most recent first):\n" + "".join(
                f"- {label}: {clip(idea, IDEA_CHARS)}\n" for label, idea in ideas)
        text += f"\nLatest {min(RECENT_SHOWN, len(attempts))} attempts:\n"
        for a in attempts[-RECENT_SHOWN:]:
            outcome = f" ({a['outcome']})" if a.get("outcome") else ""
            family = f", family {a['family']}" if a.get("family") else ""
            text += f"{a['label']}{outcome}{family}: {clip(a.get('approach'), ATTEMPT_CHARS) or 'no description'}\n"
            if a.get("sha256") and outcomes.get(a["sha256"]):
                text += f"  Examples: {self.example_pattern(outcomes[a['sha256']])}\n"
            if a.get("considered"):
                text += f"  Considered: {clip(a['considered'], IDEA_CHARS)}\n"
        return text

    def attempts_block(self, attempts, *, best_sha=None, details=True, keep_recent=None, seconds=None):
        """Each prior attempt's short description and score, with recent example-problem detail.

        attempts: dicts with label, approach, optional outcome, optional sha256 and optional
        kept (it became the current best). With keep_recent, only kept attempts and the last
        keep_recent are shown in full; the rest keep a one-line gist without scores.
        Text a solver wrote is only taken from example problems, never undisclosed ones.
        """
        if not attempts:
            return ""
        seconds = self.time_limit(seconds)
        cases, practice = self.cases()[0] if self.cases_path.exists() else [], self.practice_names()
        numbers = {c["name"]: i for i, c in enumerate((c for c in cases if c["name"] in practice), 1)}
        inputs = {c["name"]: case_input(c, seconds) for c in cases}
        full = set(range(len(attempts)))
        if keep_recent is not None and len(attempts) > keep_recent:
            full = {i for i, a in enumerate(attempts) if a.get("kept")} | set(range(len(attempts) - keep_recent, len(attempts)))
        scored = [a["sha256"] for i, a in enumerate(attempts)
                  if i in full and a.get("sha256") and self.benchmark_report(a["sha256"], seconds)]
        detailed = list(dict.fromkeys(reversed(scored)))[:DETAILED_ATTEMPTS] if details else []
        text, shown_detail = f"\n\nPRIOR ATTEMPTS ({len(attempts)}, oldest first)\n", set()
        if len(full) < len(attempts):
            text += (f"Shown in full: every attempt that became the current best and the last {keep_recent}. "
                     f"The other {len(attempts) - len(full)} are shortened to their outcome and the start of their approach.\n")
        for index, attempt in enumerate(attempts):
            outcome = f" ({attempt['outcome']})" if attempt.get("outcome") else ""
            if index not in full:
                text += f"{attempt['label']}{outcome}: {clip(attempt.get('approach'), BRIEF_ATTEMPT_CHARS) or 'no description'}\n"
                continue
            text += f"\n{attempt['label']}{outcome}: {clip(attempt.get('approach'), ATTEMPT_CHARS) or 'no description'}\n"
            sha = attempt.get("sha256")
            report = self.benchmark_report(sha, seconds) if sha else None
            if not report:
                continue
            text += f"Score: {self.hidden_text(report)}.\n"
            shown = subset_report(report, {r["name"] for r in report["results"]} & practice)["results"]
            if shown:
                totals = benchmark_score(shown)
                text += f"Example problems: {totals['solved']}/{totals['cases']} solved, {totals['total_moves']} total moves.\n"
            if sha in detailed and sha != best_sha and sha not in shown_detail:
                shown_detail.add(sha)
                for result in sorted(shown, key=lambda r: numbers.get(r["name"], 0)):
                    if result.get("input") == inputs.get(result["name"]):
                        text += f"P{numbers[result['name']]}: {self.practice_result(result)}\n"
        return text

    def practice_block(self, best=None, seconds=None):
        """The example problems, with the current best solution's result on each when benchmarked."""
        if not self.cases_path.exists():
            return ""
        seconds = self.time_limit(seconds)
        cases, practice = self.cases()[0], self.practice_names()
        shown = [c for c in cases if c["name"] in practice]
        if not shown:
            return ""
        report = self.benchmark_report(best["sha256"], seconds) if best else None
        results = {r["name"]: r for r in report["results"]} if report else {}
        text = (f"\n\nEXAMPLE PROBLEMS ({len(shown)})\n"
                "Your solver needs to solve problems like these. They are examples and are not scored: "
                f"the score comes from {len(cases) - len(shown)} different problems of similar difficulty.\n")
        if report:
            text += "Each line ends with the current best solution's result on that problem.\n"
        for number, case in enumerate(shown, 1):
            line = f"P{number}: " + json.loads(case["input"])["start_state"]
            result = results.get(case["name"])
            if result and result.get("input") == case_input(case, seconds):
                line += " -> " + self.practice_result(result)
            text += line + "\n"
        return text

    def task_statement(self, seconds=None):
        cases, practice = self.cases()[0] if self.cases_path.exists() else [], self.practice_names()
        scored = sum(c["name"] not in practice for c in cases)
        return Template(TASK_PATH.read_text()).substitute(
            TARGET_STATE=TARGET_STATE, LAST_FUNCTION_ID=MOVE_COUNT - 1, UNSOLVED_MOVES=UNSOLVED_MOVES,
            SCORED_PROBLEMS=scored, TIME_LIMIT=f"{self.time_limit(seconds):g}", EVIDENCE_LIMIT=EVIDENCE_LIMIT).strip()

    def prompt(self, *, version_id=None, from_scratch=False, include_examples=True, include_attempts=True,
               attempts=None, tie=None, stale_loops=0, edit_mode=False, keep_recent=None, seconds=None,
               level=None, tried=None, trial=None, overall_version_id=None, families=None, brief_tie=False,
               tie_diff_lines=TIE_DIFF_LINES, thinking_budget=None):
        """Build a generation prompt: the problem, the current best solution and its score, and evidence.

        With no best solution it rests on the problem statement and the examples alone.
        attempts overrides the prior attempts (a hill climbing run passes its own loops);
        tie is a solver that matched the best score without replacing it; stale_loops > 0
        says that many attempts in a row have not improved, inviting a creative change.
        edit_mode asks for edit blocks against the current best (a full module stays allowed);
        keep_recent shortens older attempts that did not become the best.

        level is the escalation step when improvement has stalled (see ESCALATION_LEVELS): 1 is the
        plain invitation, 2 asks for several strategies to be weighed first, 3 also puts the recent
        unimproving approaches (tried: labelled approach texts) off limits, 4 leaves out the best's
        code (overall_version_id names it, for its score) and asks for a fresh start. Left out, it
        is 1 whenever stale_loops > 0, as before. trial ({"left", "of"}) marks version_id as a trial
        solution: a different approach given extra attempts, scored against its own best while the
        overall best (overall_version_id) stays as it is. families (lists of attempts, see
        exploration_block) replaces the attempt list with an exploration map and asks each reply for a
        CONSIDERED: line. brief_tie shows a tie's approach, examples and only a short difference.
        thinking_budget (tokens) tells the model how long it may think before it is asked for its reply.
        """
        for name, value in (("from_scratch", from_scratch), ("include_examples", include_examples),
                            ("include_attempts", include_attempts)):
            if type(value) is not bool:
                raise ValueError(f"{name} must be boolean")
        if level is None:
            level = 1 if stale_loops > 0 else 0
        seconds = self.time_limit(seconds)
        overall = self.versions.get(overall_version_id) if overall_version_id else None
        overall_report = self.benchmark_report(overall["sha256"], seconds) if overall else None
        overall_text = self.hidden_text(overall_report) if overall_report else "a score not measured yet"
        best = None
        if not from_scratch and level < 4:
            candidate = self.versions.get(version_id)
            best = candidate if candidate["code"] else None
        if best and trial:
            objective = (f"Below is a trial solution and its score. It takes a substantially different approach from the "
                         f"overall best solution, which scores {overall_text}. The trial solution has {trial['left']} "
                         f"more attempt{'' if trial['left'] == 1 else 's'} (of {trial['of']}) to show what its approach "
                         "can do: during the trial a new solution is compared with the trial solution's score, and it "
                         "replaces the overall best as soon as it scores strictly better than the overall best. Improve "
                         "the trial solution while keeping its core approach.")
        elif best:
            objective = ("Below is the current best solution and its score. Improve it, making whatever change you judge "
                         "best. A new solution replaces the current best only if it scores strictly better.")
        elif level >= 4 and overall:
            objective = (f"Write a new solver for the problem below, starting from scratch. The current best solution "
                         f"scores {overall_text}; its code is left out on purpose, so that you are not anchored to it. "
                         "A new solution replaces the current best only if it scores strictly better.")
        else:
            objective = "Write the best solver you can for the problem below. No earlier solution is provided."
        head = f"Write an executable Python algorithm.\n\nOBJECTIVE\n{objective}\n"
        if level > 0 and stale_loops > 0:
            attempt_word = "attempt has" if stale_loops == 1 else f"{stale_loops} attempts have"
            head += (f"\nPROGRESS\nThe last {attempt_word} not improved on the current best, so more of the same may not "
                     "be enough. Be willing to show creativity: if you judge it more promising, try something "
                     "substantially different rather than another refinement.\n")
            if level >= 2:
                head += ("Before writing any code, think through three to five fundamentally different strategies for "
                         "this problem, weigh how far each could go, and implement the one you judge most promising "
                         "that is not a refinement of an earlier attempt.\n")
            if level >= 3 and tried:
                head += ("These approaches were used by recent attempts that did not improve. Treat them as off limits: "
                         "do not submit another refinement of any of them.\n"
                         + "".join(f"- {label}: {clip(text, TRIED_CHARS)}\n" for label, text in tried))
        if level >= 4 and overall:
            head += "Write a complete new module. Reuse nothing from earlier attempts unless you judge it essential.\n"
        body = "\n" + self.task_statement(seconds) + "\n"
        if include_examples:
            body += self.practice_block(best, seconds)
        if include_attempts and families is not None:
            body += self.exploration_block(attempts or [], families, seconds)
        elif include_attempts:
            if attempts is None:
                attempts = self.lineage(best["id"]) if best else []
            body += self.attempts_block(attempts, best_sha=best["sha256"] if best else None, details=include_examples,
                                        keep_recent=keep_recent, seconds=seconds)
        if best:
            report = self.benchmark_report(best["sha256"], seconds)
            body += ("\n\n" + ("TRIAL SOLUTION" if trial else "CURRENT BEST SOLUTION") + "\nScore: " + (self.hidden_text(report) if report else "not measured yet")
                     + ".\n```python\n" + best["code"].rstrip("\n") + "\n```\n")
        second = EDIT_FORMAT if edit_mode and best else "2. The complete Python module in a single ```python code block."
        if families is not None:
            second = CONSIDERED_LINE + "\n3." + second[2:]
        response = f"""
RESPONSE FORMAT
Reply in exactly this order, with nothing else:
1. One line starting "APPROACH:" that succinctly describes the approach you implemented,
   in at most three sentences. Later attempts will see it next to this attempt's score.
{second}
""" + budget_text(thinking_budget)
        tie_block = self.tie_block(best, tie, brief=brief_tie, seconds=seconds,
                                                          diff_lines=tie_diff_lines) if best and tie else ""
        prompt = head + body + tie_block + response
        tie_included = bool(tie_block)
        if len(prompt) > MAX_PROMPT and tie_block:  # Very long solvers: the required parts still fit.
            prompt, tie_included = head + body + response, False
        self.check_prompt(prompt)
        return {"prompt": prompt, "candidate_sha256": best["sha256"] if best else None,
                "template_sha256": self.template_sha256(), "tie_included": tie_included,
                "time_limit_seconds": seconds}

    def tie_block(self, best, tie, brief=False, seconds=None, diff_lines=TIE_DIFF_LINES):
        code = tie["code"].rstrip("\n")
        diff = "\n".join(difflib.unified_diff(best["code"].splitlines(), code.splitlines(),
                                              "current_best.py", "tied_solution.py", lineterm=""))
        if brief:
            changed = sum(1 for line in diff.splitlines() if line[:1] in "+-" and line[:3] not in ("+++", "---"))
            outcomes = self.example_outcomes(tie.get("sha256"), seconds)
            text = (f"\n\nTIED SOLUTION\n{tie['label']} scored exactly the same as the current best, so it did not replace "
                    f"it. Its approach: {clip(tie.get('approach'), ATTEMPT_CHARS) or 'no description'}\n"
                    + (f"Examples: {self.example_pattern(outcomes)}\n" if outcomes else ""))
            if diff_lines and len(diff.splitlines()) <= diff_lines:
                return text + f"Its difference from the current best:\n```diff\n{diff}\n```\n"
            return text + (f"Its code differs from the current best in {changed} changed lines and is not shown; "
                           "submitting it again would not count as a new attempt.\n")
        return (f"\n\nTIED SOLUTION\n{tie['label']} scored exactly the same as the current best. A tie does not replace "
                "the current best, so its code and its difference from the current best are below. "
                "You may build on either one if you think it could help make progress.\n"
                f"```python\n{code}\n```\nDifference from the current best:\n```diff\n{diff}\n```\n")
