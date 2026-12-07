"""Automated hill climbing: prompt -> model -> solver -> objective score -> keep or reject.

The rule is the same on every loop. The first valid solver becomes the current best, and
a later one replaces it only if it scores strictly better. No person decides. Every loop
gets its own folder under .runtime/climbs/<run id>/ and valid code also becomes an
immutable saved version, so it can be compared with every earlier baseline.

The loop knows nothing about the problem itself. It needs a problem object providing
prompt(), run_benchmark(), scores(), benchmark_report(), conditions() and versions, and
that object's score must be a dict with solved and total_moves.

As a command, this file asks the running reviewer to start a run and follows its progress.
The reviewer owns the version registry, so runs always execute inside it.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import difflib
import hashlib
import json
from pathlib import Path
import re
import shutil
import sys
import threading
import time
import traceback
import uuid
import zipfile
from urllib.error import HTTPError, URLError
from urllib.request import ProxyHandler, Request, build_opener

from contextlib import contextmanager

from candidate_versions import validate_source
from model_client import extract_considered, is_loopback
from review_workflow import LEGACY_TIME_LIMIT, TIME_LIMITS

ROOT = Path(__file__).resolve().parent
# Where Move puts bundles of climbs by default: outside .runtime, so the app no longer sees them.
EXPORT_DIR = ROOT / "exported_climbs"
RUN_ID = re.compile(r"\d{8}-\d{6}-[0-9a-f]{6}")
MAX_LOOPS = 1000
INFRASTRUCTURE_TRIES = 3  # A failing model endpoint or service is retried, then the run pauses.
RETRY_WAIT_SECONDS = (5, 30)
DEFAULT_STAGNATION_AFTER = 3
# Words that show a model has recognised the domain. Recorded for study, never scored.
DOMAIN_TERMS = re.compile(r"rubik|\bcube\b|cubie|facelet|sticker|kociemba|thistlethwaite|singmaster|god'?s number|\bcfop\b", re.I)
MODEL_FIELDS = ("provider", "model", "base_url", "thinking", "temperature", "max_tokens", "thinking_budget", "timeout_seconds",
                "system", "extra")
OUTCOME_TEXT = {"first": "became the current best", "improved": "improved the score and became the current best",
                "tied": "tied the current best, so did not replace it", "worse": "scored worse, so was rejected",
                "no_code": "returned no usable code", "invalid_code": "returned code that was not valid",
                "duplicate": "returned code identical to an earlier attempt",
                "crashed": "crashed on an example problem even after a repair attempt, so was not scored",
                "trial_improved": "improved on a trial solution, but not on the overall best",
                "trial_tied": "tied a trial solution, so did not replace it",
                "trial_worse": "scored worse than a trial solution, so was rejected"}
# How each loop is carried out. All are off unless asked for, so older climbs are unchanged.
# repair: a quick check on example problems, then one model call to fix a failure.
# edit_mode: ask for edit blocks against the current best (a full module is still allowed).
# compact_history: older attempts that did not become the best are shortened in prompts.
# confirm_margin_seconds: an improvement with a hidden problem solved this close to the time
#   limit is benchmarked again and kept only if both runs improve; 0 turns this off.
# samples: model calls per loop on the same prompt; each valid one is benchmarked and the best counts.
# escalation: the invitation to be creative grows in steps the longer the stretch goes without
#   improving (ESCALATION_LEVELS); off, it is the single invitation it always was.
# escalate_temperature: with escalation and a set temperature, each step adds TEMPERATURE_STEP.
# sample_temperatures: one temperature per sample (as many as samples), in place of the model's
#   temperature, so each loop mixes careful and adventurous replies; empty uses the model's.
#   With escalate_temperature each one still rises by TEMPERATURE_STEP per level.
# trial_loops: a scored attempt that is worse but substantially different from the best (code
#   similarity below TRIAL_SIMILARITY, at least one hidden problem solved) gets this many loops of
#   its own, compared with its own best; it replaces the best only by beating it. 0 turns this off.
# exploration_map: prior attempts shown as approach families (code similarity at least
#   FAMILY_SIMILARITY) with the example problems each solved, alternatives weighed but not built
#   (each reply's CONSIDERED: line, which the prompt then asks for), and the latest attempts in full.
# brief_tie: a tie is shown by its approach, examples and a short difference, not its whole code.
# tie_diff_lines: with brief_tie, the difference is shown only when it is at most this many lines;
#   0 never shows it, so a small fix can't simply be copied again.
PROCESS_DEFAULTS = {"repair": False, "edit_mode": False, "compact_history": False, "confirm_margin_seconds": 0,
                    "samples": 1, "escalation": False, "escalate_temperature": False, "trial_loops": 0,
                    "exploration_map": False, "brief_tie": False,
                    "sample_temperatures": [], "tie_diff_lines": 80}
FAMILY_SIMILARITY = 0.4
FAMILY_COMPARE = 3  # An attempt is compared with each family's latest members, so families can drift.
MAX_SAMPLES = 8
MAX_TRIAL_LOOPS = 20
MAX_TIE_DIFF_LINES = 400
# 1 invites creativity; 2 asks for several strategies to be weighed first; 3 also puts recent
# unimproving approaches off limits; 4 leaves out the best's code and asks for a fresh start.
ESCALATION_LEVELS = 4
TRIED_SHOWN = 12  # Recent unimproving approaches named at level 3 and above.
TEMPERATURE_STEP, MAX_TEMPERATURE = 0.1, 1.5
TRIAL_SIMILARITY = 0.4
KEEP_RECENT = 8
BROKEN_RESULTS = ("execution_error", "invalid_output", "target_not_reached", "solution_too_long")
EDIT_BLOCK = re.compile(r"^<{5,9} ?SEARCH[^\n]*\n(.*?)^={5,9}[ \t]*\n(.*?)^>{5,9} ?REPLACE[^\n]*$", re.M | re.S)


def process_from(params, current=None):
    """Validated process options: current ones (or the defaults) with any given in params changed."""
    process = {**PROCESS_DEFAULTS, **(current or {})}
    for name in ("repair", "edit_mode", "compact_history", "escalation", "escalate_temperature", "exploration_map",
                 "brief_tie"):
        if params.get(name) is not None:
            if type(params[name]) is not bool:
                raise ValueError(f"{name} must be true or false")
            process[name] = params[name]
    margin = params.get("confirm_margin_seconds")
    if margin is not None:
        if type(margin) not in (int, float) or not 0 <= margin <= 60:
            raise ValueError("confirm_margin_seconds must be a number from 0 to 60; 0 turns it off")
        process["confirm_margin_seconds"] = margin
    for name, top, text in (("samples", MAX_SAMPLES, f"samples must be a whole number from 1 to {MAX_SAMPLES}"),
                            ("tie_diff_lines", MAX_TIE_DIFF_LINES,
                             f"tie_diff_lines must be a whole number from 0 to {MAX_TIE_DIFF_LINES}; 0 never shows the difference"),
                            ("trial_loops", MAX_TRIAL_LOOPS,
                             f"trial_loops must be a whole number from 0 to {MAX_TRIAL_LOOPS}; 0 turns trials off")):
        value = params.get(name)
        if value is not None:
            if type(value) is not int or not (1 if name == "samples" else 0) <= value <= top:
                raise ValueError(text)
            process[name] = value
    spread = params.get("sample_temperatures")
    if spread is not None:
        if type(spread) is not list or any(type(t) not in (int, float) or not 0 <= t <= MAX_TEMPERATURE for t in spread):
            raise ValueError(f"sample_temperatures must be a list of numbers from 0 to {MAX_TEMPERATURE}")
        process["sample_temperatures"] = [float(t) for t in spread]
    if process["sample_temperatures"] and len(process["sample_temperatures"]) != process["samples"]:
        raise ValueError(f"sample_temperatures needs one temperature per sample ({process['samples']}); "
                         "leave it empty to use the model's temperature")
    return process


def similarity(a, b):
    """How much of two solvers' code is shared, from 0 (nothing) to 1 (identical), line by line."""
    return round(difflib.SequenceMatcher(None, a.splitlines(), b.splitlines()).ratio(), 3)


def apply_edits(code, edits):
    """Apply (search, replace) pairs in order. Each search must match exactly one place."""
    for number, (search, replace) in enumerate(edits, 1):
        if not search.strip():
            raise ValueError(f"Edit {number} has an empty SEARCH part")
        count = code.count(search)
        if count == 1:
            code = code.replace(search, replace, 1)
            continue
        if count > 1:
            raise ValueError(f"Edit {number}'s SEARCH part matches {count} places in the current best solution")
        # Allow trailing-space differences only; indentation must match.
        lines, wanted = code.splitlines(keepends=True), [l.rstrip() for l in search.splitlines()]
        found = [i for i in range(len(lines) - len(wanted) + 1)
                 if [l.rstrip() for l in lines[i:i + len(wanted)]] == wanted]
        if len(found) != 1:
            first = next((l.strip() for l in search.splitlines() if l.strip()), "")
            where = "was not found in" if not found else f"matches {len(found)} places in"
            raise ValueError(f"Edit {number}'s SEARCH part (starting \"{first[:60]}\") {where} the current best solution")
        start = found[0]
        replacement = replace if replace.endswith("\n") or not replace else replace + "\n"
        code = "".join(lines[:start]) + replacement + "".join(lines[start + len(wanted):])
    return code


class MachineGate:
    """Keeps timed solver runs alone on this machine while climbs run side by side.

    Timed work (a benchmark or quick check) runs one at a time and never while a model on this
    machine is generating, because either would slow the solver and its score would not compare.
    Local model calls may overlap each other; a cloud model call uses nothing here, so it is free.
    Timed work that is waiting goes first: no new local call starts until it has run.
    """
    def __init__(self):
        self.condition = threading.Condition()
        self.local_calls, self.timed_running, self.timed_waiting = 0, False, 0

    def wait_for(self, ready, stop, on_wait):
        waited = False
        while not ready():
            if not waited:
                on_wait()
                waited = True
            if stop.is_set():
                raise Stopped
            self.condition.wait(0.5)

    @contextmanager
    def model_call(self, local, stop, on_wait=lambda: None):
        if not local:
            yield
            return
        with self.condition:
            self.wait_for(lambda: not self.timed_running and not self.timed_waiting, stop, on_wait)
            self.local_calls += 1
        try:
            yield
        finally:
            with self.condition:
                self.local_calls -= 1
                self.condition.notify_all()

    @contextmanager
    def timed(self, stop, on_wait=lambda: None):
        with self.condition:
            self.timed_waiting += 1
            try:
                self.wait_for(lambda: not self.timed_running and not self.local_calls, stop, on_wait)
            finally:
                self.timed_waiting -= 1
            self.timed_running = True
        try:
            yield
        finally:
            with self.condition:
                self.timed_running = False
                self.condition.notify_all()


class Paused(Exception):
    """The infrastructure or conditions need attention; no loop was consumed."""


class Stopped(Exception):
    """Someone stopped the run."""


def now():
    return datetime.now(timezone.utc).isoformat()


def compare(new, best):
    """The objective rule: more problems solved, then fewer total moves. Equal is a tie."""
    if best is None:
        return "first"
    if (new["solved"], -new["total_moves"]) > (best["solved"], -best["total_moves"]):
        return "improved"
    if (new["solved"], new["total_moves"]) == (best["solved"], best["total_moves"]):
        return "tied"
    return "worse"


def write_json(path, data):
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(data, indent=2) + "\n")
    temporary.replace(path)


class HillClimb:
    def __init__(self, problem, models, directory, *, retry_waits=RETRY_WAIT_SECONDS, metrics=None):
        self.problem, self.models, self.directory = problem, models, Path(directory)
        self.metrics = metrics  # A run_metrics.MetricsStore: token and code sizes of each loop's model calls.
        self.retry_waits = retry_waits
        self.lock = threading.Lock()
        # Climbs run side by side, each on its own thread: run id -> {run, progress, stop, thread}.
        self.workers, self.local, self.thread = {}, threading.local(), None
        self.gate = MachineGate()
        self.similar = {}  # (sha, sha) -> similarity of two saved solvers, for approach families.
        self.runs = {}
        for path in sorted(self.directory.glob("*/run.json")):
            run = json.loads(path.read_text())
            if run["status"] == "running":  # The reviewer stopped while this run was going.
                run.update(status="interrupted", pause_reason="The reviewer stopped during this run. Resume to continue.")
                write_json(path, run)
            self.runs[run["id"]] = run
        self.numbering_file = self.directory / "numbering.json"
        try:
            self.numbering = json.loads(self.numbering_file.read_text())
        except (OSError, ValueError):
            self.numbering = {"last_experiment": 0, "last_branch": {}}
        for run in sorted(self.runs.values(), key=lambda r: r["created_at"]):  # Parents before branches.
            if "line" not in run:  # Climbs from before experiment numbering.
                run["line"] = self.assign_line(run)
                write_json(self.directory / run["id"] / "run.json", run)

    # Experiments and branches. Every climb is one line, labelled E<experiment>.<branch>, and its
    # loops E7.1.1, E7.1.2… A climb from no code or a manual version starts a new experiment
    # (hand-edited code always does); a climb from any loop's code is the experiment's next branch,
    # whichever line that loop was on, so labels always have three parts. Numbers are never reused.

    def assign_line(self, run):
        found = self.origin(run)
        parent = self.runs.get(found[0]) if found else None
        numbering = self.numbering
        if parent and parent.get("line"):
            experiment = parent["line"]["experiment"]
            branch = numbering["last_branch"].get(str(experiment), 1) + 1
            origin = "from " + self.loop_label(parent, found[1])
            line = {"experiment": experiment, "branch": branch, "origin": origin,
                    "from_run": parent["id"], "from_loop": found[1]}
        else:
            experiment, branch = numbering["last_experiment"] + 1, 1
            numbering["last_experiment"] = experiment
            line = {"experiment": experiment, "branch": 1, "origin": self.foundation_text(run["start"])}
        numbering["last_branch"][str(experiment)] = branch
        self.directory.mkdir(parents=True, exist_ok=True)
        write_json(self.numbering_file, numbering)
        return line

    def foundation_text(self, start):
        if start["kind"] != "version":
            return "from no code"
        try:
            return "from " + self.version_label(self.problem.versions.get(start["version_id"]))
        except (ValueError, OSError, KeyError):
            return f"from v{start.get('version_number')}"

    @staticmethod
    def line_label(run):
        line = run.get("line")
        return f"E{line['experiment']}.{line['branch']}" if line else f"Climb {run['id'][-6:]}"

    def loop_label(self, run, loop):
        return f"{self.line_label(run)}.{loop}"

    def version_label(self, version):
        """E7.2.4 for code a climb loop made, M3 for a manual version, else its old v-number."""
        found = self.version_origin(version)
        if found:
            label = self.loop_label(self.runs[found[0]], found[1])
            sample, loops = (version.get("settings") or {}).get("sample"), self.runs[found[0]]["loops"]
            counted = loops[found[1] - 1].get("sample") if len(loops) >= found[1] else None
            return f"{label} sample {sample}" if sample and sample != counted else label
        return f"M{version['manual_number']}" if version.get("manual_number") else f"v{version['number']}"

    # Starting and stopping

    def options_from(self, params):
        loops = params.get("loops")
        if type(loops) is not int or not 1 <= loops <= MAX_LOOPS:
            raise ValueError(f"Number of loops must be a whole number from 1 to {MAX_LOOPS}")
        stagnation = params.get("stagnation_after", DEFAULT_STAGNATION_AFTER)
        if type(stagnation) is not int or not 0 <= stagnation <= MAX_LOOPS:
            raise ValueError("Loops without improvement must be a whole number; 0 turns this off")
        options = {"stagnation_after": stagnation}
        for name in ("include_attempts", "include_examples"):
            options[name] = params.get(name, True)
            if type(options[name]) is not bool:
                raise ValueError(f"{name} must be true or false")
        options.update(process_from(params))
        return loops, options

    @staticmethod
    def process(run):
        return {k: run["options"].get(k, v) for k, v in PROCESS_DEFAULTS.items()}

    @staticmethod
    def limit(run):
        """Seconds per problem. Fixed for a climb's whole life: scores at different limits never compare."""
        return run["conditions"].get("time_limit_seconds", LEGACY_TIME_LIMIT)

    @property
    def active(self):
        """The most recently started running climb, if any."""
        with self.lock:
            return list(self.workers.values())[-1]["run"] if self.workers else None

    def worker(self):
        return getattr(self.local, "worker", None)

    def ensure_idle(self):
        if self.workers:
            raise BlockingIOError("A hill climbing run is in progress. Stop it or wait for it to finish.")

    def model_from(self, params):
        model = {k: params[k] for k in MODEL_FIELDS if params.get(k) not in (None, "")}
        info, url, _ = self.models.endpoint(model.get("provider"), model.get("base_url"))
        self.models.request_body({**model, "prompt": "check"}, url)  # Reject bad settings now, not on loop 1.
        return {**model, "provider_label": info["label"], "base_url": url}

    def start(self, params):
        loops, options = self.options_from(params)
        options["inherit_history"] = params.get("inherit_history", True)
        if type(options["inherit_history"]) is not bool:
            raise ValueError("inherit_history must be true or false")
        model = self.model_from(params)
        conditions = self.problem.conditions(params.get("max_time_seconds"))
        start_version = params.get("start_version_id") or None
        start = {"kind": "scratch"}
        if start_version:
            version = self.problem.versions.get(start_version)
            start = {"kind": "version", "version_id": version["id"], "version_number": version["number"]}
            origin = self.version_origin(version)
            if origin:
                start.update(from_run=origin[0], from_loop=origin[1])
        label = str(params.get("label") or "").strip()[:80]
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-")
        created = now()
        run = {"id": stamp + uuid.uuid4().hex[:6], "label": label, "status": "starting", "pause_reason": None,
               "created_at": created, "finished_at": None, "loops_requested": loops, "options": options,
               "model": model, "start": start,
               "segments": [self.segment(1, loops, model, created, self.process({"options": options}))],
               "conditions": conditions, "best": None, "tie": None, "stale_loops": 0, "loops": []}
        # Numbered only once it is sure to start, so a refused start uses up no number.
        self.launch(run, prepare=lambda: run.update(line=self.assign_line(run)))
        return self.summary(run)

    @staticmethod
    def segment(first, last, model, at, process=None):
        """One stretch of loops asked for at once: the start of a run or a later continuation."""
        return {"first_loop": first, "last_loop": last, "added_at": at, "model": model["model"],
                "provider_label": model.get("provider_label"), "thinking": model.get("thinking", "default"),
                "max_tokens": model.get("max_tokens"), "thinking_budget": model.get("thinking_budget"),
                "process": process or dict(PROCESS_DEFAULTS)}

    def segments(self, run):
        return run.get("segments") or [self.segment(1, run["loops_requested"], run["model"], run["created_at"])]

    def extend(self, params):
        """Continue a climb: more loops on the same run, carrying its best, tie, history and stale count.

        Loop numbers carry on from the last finished loop, so 3 loops continued by 10 end at loop 13.
        New model settings or process options, when given, start a new segment (stretch of loops)
        and are recorded on it and on every later loop.

        A running climb's settings are immutable: it can only be given extra loops with the settings
        it already has. Each segment runs on one fixed set of settings, so the effect of a setting can
        be compared stretch against stretch. To change settings, stop the climb, then continue it.
        """
        run = self.get(params.get("run_id"))
        extra = params.get("loops")
        if type(extra) is not int or not 1 <= extra <= MAX_LOOPS:
            raise ValueError(f"Number of loops must be a whole number from 1 to {MAX_LOOPS}")
        settings = params.get("model_settings")
        if settings is not None and not isinstance(settings, dict):
            raise ValueError("model_settings must be an object")
        changes = params.get("process")
        if changes is not None and not isinstance(changes, dict):
            raise ValueError("process must be an object")
        if params.get("max_time_seconds") not in (None, self.limit(run)):
            raise ValueError(f"A climb's time limit is fixed for its whole run ({self.limit(run):g} s per problem), "
                             "because scores at different limits do not compare. Start a new climb to use another limit.")
        process = process_from(changes or {}, self.process(run))
        with self.lock:
            running_here = run["id"] in self.workers
            if running_here:
                if settings or process != self.process(run):
                    raise BlockingIOError("A running climb's settings are fixed, so every loop of a stretch runs on the "
                                          "same settings. Add loops with its current settings, or stop it and continue "
                                          "with new settings as a new stretch.")
                first = run["loops_requested"] + 1
                run["loops_requested"] += extra
                run["segments"] = self.segments(run) + [self.segment(first, run["loops_requested"], run["model"], now(), process)]
                self.save(run)
        if running_here:
            return self.summary(run)
        if run["status"] == "running":
            raise BlockingIOError("That climb is running in a reviewer that is not this one.")
        self.check_conditions(run, ValueError)
        model = self.model_from(settings) if settings else run["model"]
        done = len(run["loops"])
        segments = self.segments(run)
        segments[-1] = {**segments[-1], "last_loop": min(segments[-1]["last_loop"], done)}
        segments = [s for s in segments if s["last_loop"] >= s["first_loop"]]

        def new_stretch():  # Applied only once nothing else is running, so a refused start changes nothing.
            run["options"].update(process)
            run.update(model=model, loops_requested=done + extra,
                       segments=segments + [self.segment(done + 1, done + extra, model, now(), process)])
        self.launch(run, new_stretch)
        return self.summary(run)

    def finish_at(self, params):
        """End a climb sooner: it finishes after loop `last_loop` instead of its requested last loop.

        The mirror of adding loops. Only the number of loops changes, never a setting. A running climb
        cannot end before the loop it is on, so the loop in progress always finishes and is kept.
        """
        run = self.get(params.get("run_id"))
        last = params.get("last_loop")
        with self.lock:
            earliest = len(run["loops"]) + (1 if run["id"] in self.workers else 0)
            if type(last) is not int or not max(earliest, 1) <= last < run["loops_requested"]:
                raise ValueError(f"Choose a last loop from {max(earliest, 1)} to {run['loops_requested'] - 1}"
                                 if earliest < run["loops_requested"] else "This climb has no loops left to drop")
            run["loops_requested"] = last
            run["segments"] = [{**s, "last_loop": min(s["last_loop"], last)}
                               for s in self.segments(run) if s["first_loop"] <= last]
            self.save(run)
        return self.summary(run)

    def launch(self, run, prepare=None):
        with self.lock:
            if run["id"] in self.workers or run["status"] == "running":
                raise BlockingIOError("That climb is already running.")
            job = self.problem.job_status()
            if job and job["status"] == "running":
                raise BlockingIOError(f"{job['label']} is in progress. Wait for it to finish.")
            if prepare:
                prepare()
            self.thread = threading.Thread(target=self.work, args=(run,), daemon=True)
            self.workers[run["id"]] = {"run": run, "progress": {"loop": len(run["loops"]) + 1, "phase": "starting"},
                                       "stop": threading.Event(), "thread": self.thread}
            self.runs[run["id"]] = run
            run.update(status="running", pause_reason=None, finished_at=None)
            self.save(run)
            self.thread.start()

    def stop(self, run_id):
        worker = self.workers.get(run_id)
        if worker is None:
            raise ValueError("That run is not in progress")
        worker["stop"].set()
        return self.summary(worker["run"])

    def resume(self, run_id):
        run = self.get(run_id)
        if run["status"] not in ("paused", "interrupted", "stopped"):
            raise ValueError("Only a paused, interrupted or stopped run can be resumed")
        self.check_conditions(run, ValueError)
        self.launch(run)
        return self.summary(run)

    # The loop

    def work(self, run):
        self.local.worker = self.workers[run["id"]]
        try:
            self.seed(run)
            while len(run["loops"]) < run["loops_requested"]:
                self.check_stop()
                self.check_conditions(run, Paused)
                self.one_loop(run)
            run["status"] = "completed"
        except Stopped:
            run["status"] = "stopped"
        except Paused as reason:
            run.update(status="paused", pause_reason=str(reason))
        except Exception as error:  # Recorded on the run; it can be resumed after a fix.
            traceback.print_exc()
            run.update(status="paused", pause_reason=f"Unexpected error: {error or type(error).__name__}")
        run["finished_at"] = now()
        with self.lock:
            self.save(run)
            self.workers.pop(run["id"], None)
        print(f"[climb] {run['id']} {run['status']} after {len(run['loops'])} loops"
              + (f": {run['pause_reason']}" if run["status"] == "paused" else ""), flush=True)

    def seed(self, run):
        """An optional starting solver becomes the first current best, measured like any other."""
        if run["best"] or run["start"]["kind"] != "version":
            return
        version = self.problem.versions.get(run["start"]["version_id"])
        self.set_progress(phase="benchmark", done=0, total=None)
        report = self.measure(run, version["id"])
        run["best"] = {"version_id": version["id"], "version_number": version["number"], "sha256": version["sha256"],
                       "loop": 0, "approach": version.get("changes") or version["title"],
                       "score": self.problem.scores(report["results"])}
        self.save(run)

    def parent(self, run):
        """What this loop builds on: the trial solution while a trial runs, otherwise the current best."""
        trial = run.get("trial")
        return trial["best"] if trial else run["best"]

    def stretch_of(self, run, number):
        return next((s for s in self.segments(run) if s["first_loop"] <= number <= s["last_loop"]), None)

    def escalation_level(self, run, number, process):
        """0 for no invitation, else the step (1 to ESCALATION_LEVELS) of the invitation to be creative.

        Without escalation this is the single invitation as before: 1 once stagnation_after loops in a
        row have not improved. With it, the count starts again in each stretch, and each further
        stagnation_after loops without improvement goes one step up. A trial never gets one: its
        loops are there to develop its own approach.
        """
        after = run["options"]["stagnation_after"]
        if not after or run.get("trial"):
            return 0
        stale = run["stale_loops"]
        if not process["escalation"]:
            return 1 if stale >= after else 0
        stretch = self.stretch_of(run, number)
        if stretch:
            stale = min(stale, number - stretch["first_loop"])
        return 0 if stale < after else min(ESCALATION_LEVELS, 1 + (stale - after) // after)

    def loop_temperature(self, run, level, process, sample=None):
        spread = process.get("sample_temperatures") or []
        base = spread[(sample or 1) - 1] if spread else run["model"].get("temperature")
        if base is None or not level or not (process["escalation"] and process["escalate_temperature"]):
            return base
        return min(MAX_TEMPERATURE, round(base + TEMPERATURE_STEP * level, 2))

    def one_loop(self, run):
        number = len(run["loops"]) + 1
        started = time.time()
        process = self.process(run)
        self.check_stretch(run, number, process)
        folder = self.directory / run["id"] / f"loop-{number:03d}"
        if folder.exists():  # Left by a loop that was stopped part way; it starts again.
            shutil.rmtree(folder)
        folder.mkdir(parents=True)
        self.set_progress(loop=number, phase="prompt", sample=None, samples=None)
        trial, main = run.get("trial"), run["best"]
        level = self.escalation_level(run, number, process)
        built = self.build_prompt(run, level)
        (folder / "prompt.txt").write_text(built["prompt"], encoding="utf-8")
        count, records, made = process["samples"], [], []
        for sample in range(1, count + 1):
            where = folder if count == 1 else folder / f"sample-{sample}"
            where.mkdir(exist_ok=True)
            if count > 1:
                self.set_progress(sample=sample, samples=count)
            temperature = self.loop_temperature(run, level, process, sample)
            one, code, where = self.attempt(run, number, started, built, where, process, level, temperature,
                                            sample if count > 1 else None, records)
            records.append(one)
            made.append((code, where))
        record = self.pick(records)
        if count > 1:
            for path in (folder / f"sample-{record['sample']}").iterdir():  # The loop folder shows the one that counts.
                if path.is_file():
                    shutil.copy2(path, folder / path.name)
            record = {**record, "samples": [dict(r) for r in records]}
        if trial:
            record["trial"] = {"from_loop": trial["from_loop"], "attempt": trial["of"] - trial["left"] + 1, "of": trial["of"]}
            if record.get("score") and record["outcome"] in ("improved", "tied", "worse"):
                if compare(record["score"], main["score"]) == "improved":
                    record["reason"] = ("Scored strictly better than the overall best during a trial, so it becomes the "
                                        "current best and the trial ends.")
                else:
                    record["outcome"] = "trial_" + record["outcome"]
                    record["reason"] = {"trial_improved": "Improved on the trial solution, which carries on in its place; "
                                                          "the overall best is unchanged.",
                                        "trial_tied": "Same score as the trial solution.",
                                        "trial_worse": "Scored worse than the trial solution."}[record["outcome"]]
        record["decision"] = "accepted" if record["outcome"] in ("first", "improved") else "rejected"
        record["finished_at"] = now()
        if record["decision"] == "accepted":
            run["best"] = self.best_from(record, number)
            run["tie"], run["stale_loops"] = None, 0
            if trial:
                self.end_trial(run, number, "adopted")
        else:
            run["stale_loops"] += 1
            if trial:
                if record["outcome"] == "trial_improved":
                    trial["best"] = self.best_from(record, number)
                trial["left"] -= 1
                if trial["left"] <= 0:
                    self.end_trial(run, number, "discarded")
            else:
                if record["outcome"] == "tied":
                    run["tie"] = {"version_id": record["version_id"], "sha256": record["sha256"], "loop": number}
                if process["trial_loops"]:  # Any worse sample may qualify, even when another sample tied.
                    self.maybe_start_trial(run, record, records, number, process["trial_loops"])
        record["best_score_after"] = run["best"]["score"] if run["best"] else None
        for each, (code, where) in zip(records, made):
            counted = each.get("sample") == record.get("sample")
            self.record_metrics({**each, "outcome": record["outcome"]} if counted else each, code, where)
        write_json(folder / "record.json", record)
        run["loops"].append(record)
        self.save(run)
        score = record["score"]
        print(f"[climb] {run['id']} loop {number}: {record['outcome']}"
              + (f" ({score['solved']}/{score['cases']}, {score['total_moves']} moves)" if score else "")
              + (f" best of {count} samples" if count > 1 else ""), flush=True)

    @staticmethod
    def best_from(record, number):
        return {"version_id": record["version_id"], "version_number": record["version_number"],
                "sha256": record["sha256"], "loop": number, "approach": record["approach"], "score": record["score"]}

    @staticmethod
    def pick(records):
        """The sample that counts: the best score (the first of equals), else the first sample."""
        scored = [r for r in records if r.get("score")]
        if not scored:
            return records[0]
        return max(scored, key=lambda r: (r["score"]["solved"], -r["score"]["total_moves"]))

    def maybe_start_trial(self, run, record, records, number, loops):
        """Give a substantially different attempt that lost to the best some loops of its own."""
        candidates = [r for r in (record.get("samples") or [record])
                      if r.get("score") and r["outcome"] == "worse" and r["score"]["solved"] >= 1
                      and r.get("similarity_to_parent") is not None and r["similarity_to_parent"] < TRIAL_SIMILARITY]
        if not candidates:
            return
        chosen = self.pick(candidates)
        run["trial"] = {"from_loop": number, "sample": chosen.get("sample"), "of": loops, "left": loops,
                        "similarity": chosen["similarity_to_parent"], "start_score": chosen["score"],
                        "best": self.best_from(chosen, number)}
        record["trial_started"] = {"sample": chosen.get("sample"), "loops": loops,
                                   "similarity": chosen["similarity_to_parent"], "version_id": chosen["version_id"]}

    @staticmethod
    def end_trial(run, number, result):
        trial = run.pop("trial")
        run["trial"] = None
        run.setdefault("trials", []).append({**{k: v for k, v in trial.items() if k != "left"}, "ended_loop": number,
                                             "loops_used": trial["of"] - trial["left"] + (1 if result == "adopted" else 0),
                                             "result": result})

    def attempt(self, run, number, started, built, folder, process, level, temperature, sample, siblings):
        """One model call on the loop's prompt, its code checked, repaired if asked, and scored."""
        parent = self.parent(run)
        self.set_progress(phase="model")
        reply = self.call_model(run, built["prompt"], temperature)
        (folder / "reply.txt").write_text(reply["content"], encoding="utf-8")
        if reply["reasoning"]:
            (folder / "reasoning.txt").write_text(reply["reasoning"], encoding="utf-8")
        code, change = self.reply_code(run, reply)
        terms = DOMAIN_TERMS.findall("\n".join((reply["content"], reply["reasoning"])))
        record = {"loop": number, "run_id": run["id"], "started_at": datetime.fromtimestamp(started, timezone.utc).isoformat(),
                  "parent_version_id": parent["version_id"] if parent else None, "parent_loop": parent["loop"] if parent else None,
                  "best_score_before": run["best"]["score"] if run["best"] else None,
                  "prompt_sha256": hashlib.sha256(built["prompt"].encode()).hexdigest(), "prompt_chars": len(built["prompt"]),
                  "creativity_invited": level > 0, "escalation_level": level, "stale_loops_before": run["stale_loops"],
                  "tie_supplied": built["tie_included"], "model": run["model"]["model"],
                  "thinking": run["model"].get("thinking", "default"), "temperature": temperature,
                  "reasoning_chars": len(reply["reasoning"]),  # 0 shows the setting asked for thinking but none came back.
                  "model_log_id": reply["id"], "model_seconds": reply["elapsed_seconds"], "usage": reply["usage"],
                  "finish_reason": reply["finish_reason"], "approach": reply["approach"],
                  "budget_stopped": bool((reply.get("budget") or {}).get("stopped")),
                  "considered": extract_considered(reply["content"]) if process["exploration_map"] else "",
                  "domain_terms": sorted({term.lower() for term in terms}), "version_id": None, "version_number": None,
                  "sha256": None, "score": None, "benchmark_seconds": None, "process": process,
                  "change": {k: v for k, v in change.items() if k != "error"}}
        if sample:
            record["sample"] = sample
        if change.get("error"):
            problem_with_code = {"outcome": "invalid_code", "reason": change["error"]}
        else:
            problem_with_code = self.check_code(run, code, siblings)
        if process["repair"]:
            code, problem_with_code = self.check_and_repair(run, record, code, change, problem_with_code, reply, folder)
        if code.strip() and parent:
            record["similarity_to_parent"] = similarity(self.problem.versions.get(parent["version_id"])["code"], code)
        if problem_with_code:
            record.update(problem_with_code)
        else:
            record.update(self.evaluate(run, record, code, built["prompt"], reply, folder))
        return record, code, folder

    def record_metrics(self, record, code, folder):
        """Tag the loop's model calls in the shared metrics store, with the code the loop went on with."""
        if self.metrics is None:
            return
        unused = record["outcome"] in ("no_code", "invalid_code")
        repaired = (record.get("repair") or {}).get("used") == "repaired"
        origin = None if unused else ("repair" if repaired else
                                      "edits applied to the best" if record["change"].get("kind") == "edit" else "reply")
        try:
            self.metrics.record_loop(record, final_code="" if unused else code, final_from=origin, folder=folder)
        except Exception as failure:  # Metrics are for study; they must never stop a climb.
            print(f"[metrics] could not record loop {record['loop']}: {failure}", flush=True)

    def check_stretch(self, run, number, process):
        """Every loop must run on exactly the settings recorded for its stretch, or comparisons break."""
        stretch = next((s for s in self.segments(run) if s["first_loop"] <= number <= s["last_loop"]), None)
        if stretch is None or "process" not in stretch:  # Climbs from before settings were recorded per stretch.
            return
        model = run["model"]
        recorded = (stretch["model"], stretch["thinking"], stretch["max_tokens"], stretch.get("thinking_budget"),
                    {**PROCESS_DEFAULTS, **stretch["process"]})
        running = (model["model"], model.get("thinking", "default"), model.get("max_tokens"), model.get("thinking_budget"),
                   process)
        if recorded != running:
            raise Paused(f"Loop {number} would run on settings that differ from its stretch's record, so it was "
                         "not run. Stop and continue the climb to start a new stretch.")

    def reply_code(self, run, reply):
        """The code a reply proposes, and how: a new module, a full rewrite, or edits to the best."""
        parent = self.parent(run)
        if not parent:
            return reply["code"], {"kind": "new"}
        edits = EDIT_BLOCK.findall(reply["content"]) if self.process(run)["edit_mode"] else []
        if not edits:
            return reply["code"], {"kind": "rewrite"}
        best = self.problem.versions.get(parent["version_id"])["code"]
        try:
            code = apply_edits(best, edits)
        except ValueError as error:
            return "", {"kind": "edit", "edits": len(edits), "error": f"The edits could not be applied: {error}."}
        changed = sum(1 for line in difflib.unified_diff(best.splitlines(), code.splitlines(), lineterm="", n=0)
                      if line[:1] in "+-" and line[:3] not in ("+++", "---"))
        return code, {"kind": "edit", "edits": len(edits), "lines_changed": changed}

    def check_and_repair(self, run, record, code, change, problem_with_code, reply, folder):
        """Run code on a few example problems before scoring; on a failure, ask once for a minimal fix.

        Only code that could not load (or edits that could not be applied) and code that fails
        the check get a repair call. A failure is a crash or a wrong or malformed answer, or not
        solving a check problem the current best solves; with no best yet, any unsolved check
        problem counts. The repaired code is scored when it is valid and fails no more check
        problems; otherwise the original goes on as usual.
        """
        if problem_with_code and problem_with_code["outcome"] != "invalid_code":
            return code, problem_with_code  # No code at all, or a duplicate: nothing to repair.
        parent = self.parent(run)
        report = self.problem.benchmark_report(parent["sha256"], self.limit(run)) if parent else None
        best_solved = {r["name"] for r in report["results"] if r.get("verified")} if report else set()

        def failures(checked):
            # The short give-up run fails only on a crash or malformed answer; not solving it is expected.
            return [r for r in checked if not r["verified"] and (r["reason"] in BROKEN_RESULTS or (
                    not r.get("give_up_check") and (not parent or r["name"] in best_solved)))]

        def crashes(checked):
            return [r for r in checked or [] if r["reason"] in BROKEN_RESULTS]

        def scored_or_crashed(final, checked):
            """Code that still crashes on a check problem is rejected before scoring: a crash is a bug."""
            broken = crashes(checked)
            if not broken:
                return final, None
            where = ", ".join(f"{r['problem']} ({r['reason'].replace('_', ' ')})" for r in broken)
            return final, {"outcome": "crashed", "reason": f"The code still failed on {where} after the repair attempt.",
                           "crash": next(r["text"] for r in broken)}

        def kept(checked):
            return [{k: v for k, v in r.items() if k not in ("text", "name")} for r in checked]
        checked = None
        repair = {"checked": [], "triggered": False}
        record["repair"] = repair
        if problem_with_code:
            failure = "The code could not be loaded: " + problem_with_code["reason"]
        else:
            self.set_progress(phase="check")
            with self.timed():
                checked = self.problem.quick_check(code, self.limit(run))
            if checked is None:
                repair["note"] = "The service failed during the quick check, so it was skipped."
                return code, None
            repair["checked"] = kept(checked)
            failed = failures(checked)
            if not failed:
                return code, None
            repair["failed"] = [r["problem"] for r in failed]
            failure = "Quick check on example problems:\n" + "\n".join(
                r["text"] + (" <- FAILED" + (" (the current best solves this problem)" if r["name"] in best_solved else "")
                             if r in failed else "") for r in checked)
        repair.update(triggered=True, failure=failure)
        if change.get("error"):
            best = self.problem.versions.get(parent["version_id"])["code"]
            edits = "\n".join(m.group(0) for m in EDIT_BLOCK.finditer(reply["content"]))
            prompt = self.problem.repair_prompt(failure=failure, best_code=best, edits=edits, seconds=self.limit(run),
                                                thinking_budget=run["model"].get("thinking_budget"))
        else:
            prompt = self.problem.repair_prompt(failure=failure, code=code, seconds=self.limit(run),
                                                thinking_budget=run["model"].get("thinking_budget"))
        (folder / "repair_prompt.txt").write_text(prompt, encoding="utf-8")
        if code:
            (folder / "solver_original.py").write_text(code, encoding="utf-8")
        self.set_progress(phase="repair")
        fixed = self.call_model(run, prompt)
        (folder / "repair_reply.txt").write_text(fixed["content"], encoding="utf-8")
        if fixed["reasoning"]:
            (folder / "repair_reasoning.txt").write_text(fixed["reasoning"], encoding="utf-8")
        record["domain_terms"] = sorted(set(record["domain_terms"]) | {t.lower() for t in DOMAIN_TERMS.findall(
            "\n".join((fixed["content"], fixed["reasoning"])))})
        repair.update(model_log_id=fixed["id"], model_seconds=fixed["elapsed_seconds"], usage=fixed["usage"],
                      finish_reason=fixed["finish_reason"], approach=fixed["approach"], used="original")
        fixed_problem = self.check_code(run, fixed["code"])
        if fixed_problem:
            repair["rejected"] = fixed_problem["reason"]
            return (code, problem_with_code) if problem_with_code else scored_or_crashed(code, checked)
        self.set_progress(phase="check")
        with self.timed():
            after = self.problem.quick_check(fixed["code"], self.limit(run))
        repair["checked_after"] = kept(after) if after else None
        # A crash outweighs a problem left unsolved: the repaired code is used only when it crashes no
        # more often than the original and fails no more check problems.
        if problem_with_code or after is None or (len(crashes(after)) <= len(crashes(checked))
                                                  and len(failures(after)) <= len(repair["failed"])):
            repair["used"] = "repaired"
            return scored_or_crashed(fixed["code"], after)
        repair["rejected"] = ("The repaired code crashed on the quick check where the original did not."
                              if len(crashes(after)) > len(crashes(checked)) else
                              "The repaired code did worse on the quick check than the original.")
        return scored_or_crashed(code, checked)

    def build_prompt(self, run, level):
        options, best, tie, trial = run["options"], self.parent(run), None, run.get("trial")
        # A climb started from another climb's loop carries that climb's history up to that loop, and
        # numbers attempts from the foundation. Older runs kept their own numbering; that is unchanged.
        inherit = options.get("inherit_history", False)
        offset = self.offset(run) if inherit else 0
        history = (self.inherited(run) if inherit else []) + [(offset + r["loop"], r) for r in run["loops"]]
        attempts = [{"label": f"Attempt {number}", "outcome": OUTCOME_TEXT[r["outcome"]], "approach": r["approach"],
                     "sha256": r["sha256"] if r["score"] else None, "kept": r["outcome"] in ("first", "improved"),
                     "considered": r.get("considered"), "version_id": r.get("version_id") if r["score"] else None}
                    for number, r in history]
        process = self.process(run)
        families = self.families(attempts) if process["exploration_map"] else None
        if run["tie"] and not trial:
            tied = self.problem.versions.get(run["tie"]["version_id"])
            tie = {"label": f"Attempt {offset + run['tie']['loop']}", "code": tied["code"],
                   "approach": tied.get("changes"), "sha256": tied["sha256"]}
        # Level 3 and above name the recent attempts that did not improve, newest last.
        tried = [(f"Attempt {number}", r["approach"]) for number, r in history
                 if r["outcome"] not in ("first", "improved") and r.get("approach")][-TRIED_SHOWN:] if level >= 3 else None
        try:
            return self.problem.prompt(version_id=best["version_id"] if best else None, from_scratch=not best,
                                       include_examples=options["include_examples"], include_attempts=options["include_attempts"],
                                       attempts=attempts, tie=tie, stale_loops=run["stale_loops"] if level else 0,
                                       edit_mode=process["edit_mode"],
                                       keep_recent=KEEP_RECENT if process["compact_history"] else None,
                                       seconds=self.limit(run), level=level, tried=tried,
                                       trial={"left": trial["left"], "of": trial["of"]} if trial else None,
                                       overall_version_id=run["best"]["version_id"] if run["best"] else None,
                                       families=families, brief_tie=process["brief_tie"],
                                       tie_diff_lines=process["tie_diff_lines"],
                                       thinking_budget=run["model"].get("thinking_budget"))
        except ValueError as error:  # A prompt that would disclose a scoring problem must not be sent.
            raise Paused(str(error)) from None

    def families(self, attempts):
        """Group scored attempts by shared code, oldest first; each attempt gets its family letter.

        An attempt joins the family whose latest members it is most similar to, when that similarity
        is at least FAMILY_SIMILARITY; otherwise it starts a new family. Unscored attempts join none.
        """
        groups = []
        for attempt in attempts:
            if not attempt.get("version_id"):
                continue
            try:
                code = self.problem.versions.get(attempt["version_id"])["code"]
            except (ValueError, KeyError, OSError):
                continue
            attempt["_code"] = code
            closest, chosen = 0, None
            for group in groups:
                for member in group[-FAMILY_COMPARE:]:
                    key = (member["sha256"], attempt["sha256"])
                    if key not in self.similar:
                        self.similar[key] = similarity(member["_code"], code)
                    if self.similar[key] > closest:
                        closest, chosen = self.similar[key], group
            if chosen is not None and closest >= FAMILY_SIMILARITY:
                chosen.append(attempt)
            else:
                groups.append([attempt])
        letters = [chr(ord("A") + i) if i < 26 else f"F{i + 1}" for i in range(len(groups))]
        for letter, group in zip(letters, groups):
            for attempt in group:
                attempt["family"] = letter
        for attempt in attempts:
            attempt.pop("_code", None)
        return groups

    def call_model(self, run, prompt, temperature=None):
        params = {**{k: run["model"][k] for k in MODEL_FIELDS if k in run["model"]}, "prompt": prompt, "origin": "climb"}
        if temperature is not None:
            params["temperature"] = temperature
        failure = None
        for attempt in range(INFRASTRUCTURE_TRIES):
            if attempt:
                self.wait(attempt, f"Model call failed ({failure}). Retrying")
            try:
                stop = self.worker()["stop"]
                local = is_loopback(run["model"].get("base_url") or "")
                with self.gate.model_call(local, stop, lambda: self.set_progress(note="Waiting for another climb's benchmark to finish")):
                    self.set_progress(note=None)
                    reply = self.models.call(params, should_stop=stop.is_set)
            except (ValueError, OSError, BlockingIOError) as error:
                failure = str(error)
                continue
            if stop.is_set() or reply["status"] == "stopped":
                raise Stopped
            if reply["status"] == "done":
                return reply
            failure = reply["error"] or reply["status"]
        raise Paused(f"The model call failed {INFRASTRUCTURE_TRIES} times: {failure}")

    def check_code(self, run, code, siblings=()):
        """A reply with nothing to run still uses up its loop and is recorded."""
        if not code.strip():
            return {"outcome": "no_code", "reason": "The reply held no Python code."}
        try:
            sha = validate_source(code)
        except ValueError as error:
            return {"outcome": "invalid_code", "reason": str(error)}
        earlier = next((r["loop"] for r in run["loops"] for each in [r, *(r.get("samples") or [])]
                        if each.get("sha256") == sha), None)
        parent = self.parent(run)
        if any(each.get("sha256") == sha for each in siblings):
            return {"outcome": "duplicate", "sha256": sha, "reason": "Same code as another sample in this loop; not run again."}
        if earlier is not None or (run["best"] and run["best"]["sha256"] == sha) or (parent and parent["sha256"] == sha):
            where = f"attempt {earlier}" if earlier is not None else "the starting solver"
            return {"outcome": "duplicate", "sha256": sha, "reason": f"Same code as {where}; not run again."}
        return None

    def evaluate(self, run, record, code, prompt, reply, folder):
        (folder / "solver.py").write_text(code, encoding="utf-8")
        name = run["label"] or run["model"]["model"]
        sample = f" · sample {record['sample']}" if record.get("sample") else ""
        title = f"{self.loop_label(run, record['loop'])}{sample} · {name[:80]}"
        version = self.problem.versions.create({
            "title": title, "code": code, "parent_id": record["parent_version_id"], "changes": record["approach"],
            "provider": run["model"]["provider_label"], "model": run["model"]["model"], "prompt": prompt,
            "settings": {"run_id": run["id"], "loop": record["loop"], "log_id": reply["id"],
                         "finish_reason": reply["finish_reason"], "usage": reply["usage"],
                         "change": record["change"]["kind"], "repaired": record.get("repair", {}).get("used") == "repaired",
                         **({"sample": record["sample"], "temperature_used": record.get("temperature")}
                            if record.get("sample") else {}),
                         **{k: run["model"][k] for k in ("thinking", "temperature", "max_tokens", "thinking_budget", "base_url")
                            if k in run["model"]},
                         **({"budget": reply["budget"]} if reply.get("budget") else {})}})
        started = time.time()
        report = self.measure(run, version["id"])
        write_json(folder / "benchmark.json", report)
        score = self.problem.scores(report["results"])
        parent = self.parent(run)  # During a trial, the trial solution; it replaces the best only by beating it.
        best = parent["score"] if parent else None
        outcome = compare(score, best)
        reasons = {"first": "The first valid solver becomes the current best.",
                   "improved": "Scored strictly better than the current best.",
                   "tied": "Same score as the current best; a tie does not replace it, and the next prompt supplies both.",
                   "worse": "Scored worse than the current best."}
        reason, confirmation = reasons[outcome], None
        margin = self.process(run)["confirm_margin_seconds"]
        close = self.problem.near_limit(report, margin) if outcome == "improved" and margin > 0 else []
        if close:
            # A problem solved just inside the time limit may have been luck: measure again and
            # keep the lower of the two scores, so an improvement must hold on both runs.
            second = self.measure(run, version["id"], phase="confirm")
            write_json(folder / "benchmark-confirm.json", second)
            again = self.problem.scores(second["results"])
            lower = report if compare(again, score) == "improved" else second
            self.problem.keep_report(version["sha256"], lower)
            confirmation = {"near_limit": close, "margin_seconds": margin, "first_score": score, "second_score": again,
                            "passed": compare(again, best) == "improved"}
            score = self.problem.scores(lower["results"])
            outcome = compare(score, best)
            if not confirmation["passed"]:
                reason = (f"Improved on the first benchmark, but {len(close)} hidden problem(s) were solved within "
                          f"{margin:g} s of the limit and the re-check did not improve, so the lower score counts: "
                          + reasons[outcome].lower())
            else:
                reason += f" Confirmed by a second benchmark ({len(close)} hidden problem(s) were close to the time limit)."
        return {"version_id": version["id"], "version_number": version["number"], "sha256": version["sha256"],
                "score": score, "outcome": outcome, "reason": reason, "confirmation": confirmation,
                "benchmark_seconds": round(time.time() - started, 2),
                "domain_terms": sorted(set(record["domain_terms"]) | {t.lower() for t in DOMAIN_TERMS.findall(code)})}

    def measure(self, run, version_id, phase="benchmark"):
        """Benchmark a solver at the climb's time limit, retrying when infrastructure (not the solver) failed."""
        seconds = self.limit(run)
        def progress(done):
            self.check_stop()
            self.set_progress(phase=phase, done=done)
        failure = None
        for attempt in range(INFRASTRUCTURE_TRIES):
            if attempt:
                self.wait(attempt, f"Benchmark could not run ({failure}). Retrying")
            try:
                with self.timed():
                    self.problem.run_benchmark(version_id, progress, seconds)
            except OSError as error:
                failure = str(error) or type(error).__name__
                continue
            report = self.problem.benchmark_report(self.problem.versions.get(version_id)["sha256"], seconds)
            if report.get("eligible_for_comparison"):
                return report
            failure = f"{report.get('infrastructure_failures')} problems hit a service failure"
        raise Paused(f"The benchmark failed {INFRASTRUCTURE_TRIES} times: {failure}")

    def wait(self, attempt, message):
        seconds = self.retry_waits[min(attempt - 1, len(self.retry_waits) - 1)]
        self.set_progress(note=f"{message} in {seconds} s")
        if self.worker()["stop"].wait(seconds):
            raise Stopped
        self.set_progress(note=None)

    def check_stop(self):
        if self.worker()["stop"].is_set():
            raise Stopped

    @contextmanager
    def timed(self):
        """Hold the machine for a benchmark or quick check, queueing behind other climbs' timed work."""
        with self.gate.timed(self.worker()["stop"], lambda: self.set_progress(
                note="Queued: waiting for another climb's benchmark or local model call to finish")):
            self.set_progress(note=None)
            yield

    def check_conditions(self, run, error):
        """Scores within a run are only comparable while the engine, cases and prompt stay fixed."""
        try:
            current = self.problem.conditions(self.limit(run))
        except OSError:
            raise error("The move service is not reachable. Start it, then resume.") from None
        changed = [k for k, v in run["conditions"].items() if current.get(k) != v]
        if changed:
            raise error("Conditions changed since this run started, so its scores would not compare: " + ", ".join(changed))

    # Records and views

    def set_progress(self, **fields):
        worker = self.worker()
        with self.lock:
            if worker is not None:
                worker["progress"].update(fields)

    def save(self, run):
        folder = self.directory / run["id"]
        folder.mkdir(parents=True, exist_ok=True)
        write_json(folder / "run.json", run)

    def get(self, run_id):
        if not RUN_ID.fullmatch(run_id or "") or run_id not in self.runs:
            raise ValueError("Unknown hill climbing run")
        return self.runs[run_id]

    # Archiving and deleting. Archiving only hides climbs from the screens and can be undone;
    # deleting removes their folders, model call logs and saved versions (with those versions'
    # benchmark and head-to-head results) for good.

    def descendants(self, run):
        """Climbs that continue this one's line: they number their loops and draw history from it."""
        return [other for other in self.runs.values()
                if other is not run and any(ancestor is run for ancestor, _ in self.chain(other))]

    @staticmethod
    def chosen(run_ids):
        ids = [run_ids] if isinstance(run_ids, str) else run_ids
        if not isinstance(ids, list) or not ids or not all(isinstance(i, str) for i in ids):
            raise ValueError("Choose at least one climb")
        return list(dict.fromkeys(ids))

    def archive(self, run_ids, archived=True):
        """Hide climbs from the screens (or show them again). Nothing is removed."""
        if type(archived) is not bool:
            raise ValueError("archived must be true or false")
        with self.lock:
            runs = [self.get(i) for i in self.chosen(run_ids)]
            if archived:
                for run in runs:
                    if run["id"] in self.workers or run["status"] == "running":
                        raise BlockingIOError(f"Stop {run['label'] or run['id']} before archiving it.")
            for run in runs:
                if archived:
                    run.setdefault("archived_at", now())
                else:
                    run.pop("archived_at", None)
                self.save(run)
        summaries = [self.summary(run) for run in runs]
        return summaries[0] if isinstance(run_ids, str) else summaries

    def removable(self, run_ids, verb):
        """The chosen climbs, if all can leave the app: none running, and no climb outside the
        selection continues their line (it numbers its loops and draws history from them). Caller holds the lock."""
        runs = [self.get(i) for i in self.chosen(run_ids)]
        for run in runs:
            if run["id"] in self.workers or run["status"] == "running":
                raise BlockingIOError(f"Stop {run['label'] or run['id']} before {verb} it.")
        ids = {run["id"] for run in runs}
        for run in runs:
            children = [c for c in self.descendants(run) if c["id"] not in ids]
            if children:
                names = ", ".join(c["label"] or c["id"] for c in children)
                raise ValueError(f"{len(children)} climb(s) continue the line of {run['label'] or run['id']} and use "
                                 f"its loops ({names}). Include them too, or remove them first.")
        return runs

    @staticmethod
    def log_ids(runs):
        # A loop with samples lists each sample's calls; the counted sample's appear once more on the loop.
        logs = []
        for run in runs:
            for record in run["loops"]:
                samples = record.get("samples") or [record]
                logs += [log for r in samples for log in (r.get("model_log_id"), (r.get("repair") or {}).get("model_log_id")) if log]
        return logs

    def delete(self, run_ids, *, verb="deleting"):
        """Remove climbs for good: their folders, model call logs and saved versions, with those
        versions' benchmark and head-to-head results. Several can go at once, so a whole line can be deleted."""
        with self.lock:
            runs = self.removable(run_ids, verb)
            ids = {run["id"] for run in runs}
            found = self.problem.remove_versions(self.versions_of(ids))
            for run in runs:
                del self.runs[run["id"]]
                folder = self.directory / run["id"]
                if folder.exists():
                    shutil.rmtree(folder)
        removed = self.models.delete_logs(self.log_ids(runs))
        if self.metrics is not None:
            self.metrics.remove(self.log_ids(runs))
        return {"deleted": [run["id"] for run in runs], "loops": sum(len(run["loops"]) for run in runs),
                "model_logs": removed, **found}

    def move(self, run_ids, destination=None):
        """Bundle climbs with everything recorded about them into one zip file outside the app, check
        the zip reads back whole, then remove them from the app as delete does. For analysis elsewhere."""
        folder = Path(destination).expanduser() if destination else EXPORT_DIR
        if not folder.is_absolute():
            raise ValueError("Give the destination as a full folder path, for example ~/Documents/climb-exports")
        if self.problem.job and self.problem.job["status"] == "running":
            raise BlockingIOError("Wait for the running benchmark or head-to-head to finish, then move.")
        with self.lock:
            runs = self.removable(run_ids, "moving")
            ids = {run["id"] for run in runs}
            versions = [v for v in self.problem.versions.snapshot()["versions"]
                        if (v.get("settings") or {}).get("run_id") in ids]
        version_ids, shas = {v["id"] for v in versions}, {v["sha256"] for v in versions}
        with self.problem.lock:
            reports = {k: r for k, r in self.problem.benchmarks.items() if r.get("candidate_sha256") in shas}
            records = [r for r in self.problem.records if r.get("candidate_version_id") in version_ids]
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        name = f"climbs-{stamp}-" + "-".join(sorted(i[-6:] for i in ids))[:60]
        folder.mkdir(parents=True, exist_ok=True)
        target, partial = folder / f"{name}.zip", folder / f"{name}.zip.part"
        logs = self.models.log_files(self.log_ids(runs))
        manifest = {"format": "algorithm54-climb-export/1", "exported_at": now(),
                    "climbs": [{"id": r["id"], "label": r["label"], "model": r["model"].get("model"),
                                "loops": len(r["loops"]), "created_at": r["created_at"], "conditions": r.get("conditions"),
                                "segments": self.segments(r)} for r in runs],
                    "contents": {"climbs/<id>/": "run.json and one folder per loop (prompt, reply, thinking, code, benchmark, record)",
                                 "model_logs/": "every model call in full: request, raw response, reply, thinking",
                                 "versions.json": "the saved versions' registry entries", "versions/<id>.py": "their source code",
                                 "benchmarks.json": "benchmark reports for that code, keyed as in the app",
                                 "head_to_head.json": "head-to-head results for those versions",
                                 "metrics.json": "prompt, thinking, answer and code-only sizes of each model call"},
                    "counts": {"climbs": len(runs), "loops": sum(len(r["loops"]) for r in runs), "model_logs": len(logs),
                               "versions": len(versions), "benchmark_reports": len(reports), "head_to_head_runs": len(records)}}
        try:
            with zipfile.ZipFile(partial, "w", zipfile.ZIP_DEFLATED) as bundle:
                bundle.writestr("manifest.json", json.dumps(manifest, indent=2))
                for run in runs:
                    base = self.directory / run["id"]
                    for path in sorted(base.rglob("*")):
                        if path.is_file():
                            bundle.write(path, f"climbs/{run['id']}/{path.relative_to(base)}")
                for path in logs:
                    bundle.write(path, f"model_logs/{path.name}")
                bundle.writestr("versions.json", json.dumps(versions, indent=2))
                for version in versions:
                    source = self.problem.versions.directory / f"{version['id']}.py"
                    if source.exists():
                        bundle.write(source, f"versions/{version['id']}.py")
                bundle.writestr("benchmarks.json", json.dumps(reports, indent=2))
                bundle.writestr("head_to_head.json", json.dumps(records, indent=2))
                calls = self.metrics.for_logs(self.log_ids(runs)) if self.metrics is not None else []
                bundle.writestr("metrics.json", json.dumps(calls, indent=1))
            with zipfile.ZipFile(partial) as bundle:
                if bundle.testzip() is not None:
                    raise OSError("The bundle did not read back whole")
            partial.replace(target)
        except BaseException:
            partial.unlink(missing_ok=True)
            raise
        result = self.delete(sorted(ids), verb="moving")
        return {**result, "moved_to": str(target), "bytes": target.stat().st_size}

    def versions_of(self, run_ids):
        """Ids of the saved versions that these climbs made."""
        return [v["id"] for v in self.problem.versions.snapshot()["versions"]
                if (v.get("settings") or {}).get("run_id") in run_ids]

    def remove_orphan_versions(self):
        """Delete versions left by climbs deleted before deletion took versions along."""
        orphans = [v["id"] for v in self.problem.versions.snapshot()["versions"]
                   if isinstance(run := (v.get("settings") or {}).get("run_id"), str)
                   and RUN_ID.fullmatch(run) and run not in self.runs]
        return self.problem.remove_versions(orphans)

    # Lineage: every climb starts from a foundation (no code, or a saved version). A climb that starts
    # from a version another climb made continues that climb's line from the loop that made it.

    def mark_versions(self, versions):
        """Label every version (E7.2.4, M3) and flag those whose climb is archived, so lists can say so."""
        for version in versions:
            version["label"] = self.version_label(version)
            run_id = (version.get("settings") or {}).get("run_id")
            run = self.runs.get(run_id) if isinstance(run_id, str) else None
            if run and run.get("archived_at"):
                version["climb_archived"] = True
        return versions

    def version_origin(self, version):
        settings = version.get("settings") or {}
        run_id, loop = settings.get("run_id"), settings.get("loop")
        if run_id in self.runs and type(loop) is int and loop >= 1:
            return run_id, loop
        return None

    def origin(self, run):
        start = run["start"]
        if start["kind"] != "version":
            return None
        if start.get("from_run"):
            return (start["from_run"], start["from_loop"]) if start["from_run"] in self.runs else None
        try:  # Runs from before lineage was recorded: the saved version says which loop made it.
            found = self.version_origin(self.problem.versions.get(start["version_id"]))
        except (ValueError, OSError, KeyError):
            return None
        return found if found and found[0] != run["id"] else None

    def chain(self, run):
        """The climbs this one descends from, root first, each with the loop where the next one left it."""
        links, seen, current = [], {run["id"]}, run
        while (found := self.origin(current)) and found[0] not in seen:
            seen.add(found[0])
            current = self.runs[found[0]]
            links.insert(0, (current, found[1]))
        return links

    def offset(self, run):
        """Loops between the foundation and this climb's first loop."""
        return sum(loop for _, loop in self.chain(run))

    def inherited(self, run):
        history, base = [], 0
        for ancestor, upto in self.chain(run):
            history += [(base + r["loop"], r) for r in ancestor["loops"] if r["loop"] <= upto]
            base += upto
        return history

    def summary(self, run):
        """What comparing runs and models needs: the best-so-far curve and acceptance figures.

        "at" is the loop counted from the foundation, so branches and continuations line up.
        """
        loops, curve, points, best = run["loops"], [], [], None
        offset, chain = self.offset(run), self.chain(run)
        seed = None  # The starting version's measured score, drawn at the loop where this climb begins.
        if run["start"]["kind"] == "version":
            if loops:
                seed = loops[0].get("best_score_before")
            elif run["best"] and run["best"]["loop"] == 0:
                seed = run["best"]["score"]
        if seed:
            curve.append({"loop": 0, "at": offset, "solved": seed["solved"], "total_moves": seed["total_moves"],
                          "cases": seed["cases"]})
        for record in loops:
            best = record.get("best_score_after")
            at = offset + record["loop"]
            curve.append({"loop": record["loop"], "at": at, "solved": best["solved"], "total_moves": best["total_moves"],
                          "cases": best["cases"]} if best else {"loop": record["loop"], "at": at})
            score = record.get("score")
            repair, confirmation = record.get("repair") or {}, record.get("confirmation")
            points.append({"loop": record["loop"], "at": at, "outcome": record["outcome"], "version_number": record.get("version_number"),
                           "change": (record.get("change") or {}).get("kind"), "repaired": repair.get("used") == "repaired",
                           "repair_tried": bool(repair.get("triggered")),
                           "confirmed": confirmation["passed"] if confirmation else None,
                           "trial": bool(record.get("trial")), "trial_started": bool(record.get("trial_started")),
                           "samples": len(record.get("samples") or []) or None, "escalation_level": record.get("escalation_level"),
                           **({"solved": score["solved"], "total_moves": score["total_moves"]} if score else {})})
        valid = [r["loop"] for r in loops if r["score"]]
        counts = {}
        for record in loops:
            counts[record["outcome"]] = counts.get(record["outcome"], 0) + 1
        improvements = counts.get("improved", 0)
        with self.lock:
            worker = self.workers.get(run["id"])
            progress = dict(worker["progress"]) if worker else None
        return {key: run[key] for key in ("id", "label", "status", "pause_reason", "created_at", "finished_at",
                                          "loops_requested", "options", "start", "best", "stale_loops")} | {
            "archived_at": run.get("archived_at"),
            "model": run["model"]["model"], "provider": run["model"]["provider_label"], "loops_done": len(loops),
            "curve": curve, "points": points, "outcomes": counts, "improvements": improvements,
            "first_valid_loop": valid[0] if valid else None, "thinking": run["model"].get("thinking", "default"),
            "max_tokens": run["model"].get("max_tokens"), "thinking_budget": run["model"].get("thinking_budget"),
            "domain_term_loops": sum(bool(r.get("domain_terms")) for r in loops), "progress": progress,
            "offset": offset, "root_id": chain[0][0]["id"] if chain else run["id"],
            "parent": {"run_id": chain[-1][0]["id"], "loop": chain[-1][1]} if chain else None,
            "foundation": (chain[0][0] if chain else run)["start"], "segments": self.segments(run),
            "process": self.process(run), "time_limit_seconds": self.limit(run),
            "line_label": self.line_label(run), "origin_text": (run.get("line") or {}).get("origin"),
            "trial": run.get("trial"), "trials": run.get("trials") or []}

    def overview(self):
        runs = sorted(self.runs.values(), key=lambda r: r["created_at"], reverse=True)
        with self.lock:
            running = list(self.workers)
        return {"active": running[-1] if running else None, "running": running, "runs": [self.summary(r) for r in runs],
                "directory": str(self.directory), "export_directory": str(EXPORT_DIR), "numbering": self.numbering}

    def detail(self, run_id):
        run = self.get(run_id)
        loops = run["loops"]
        if self.metrics is not None:
            loops = [{**r, "metrics": self.metrics.loop_metrics(r)} for r in loops]
        return {**self.summary(run), "conditions": run["conditions"], "model_settings": run["model"], "loops": loops}

    def loop_detail(self, run_id, number):
        run = self.get(run_id)
        if not 1 <= number <= len(run["loops"]):
            raise ValueError("Unknown loop")
        folder = self.directory / run_id / f"loop-{number:03d}"

        def text(name):
            path = folder / name
            return path.read_text(encoding="utf-8") if path.exists() else ""
        record = run["loops"][number - 1]
        return {"record": record, "metrics": self.metrics.loop_metrics(record) if self.metrics is not None else None,
                "folder": str(folder), "prompt": text("prompt.txt"), "reply": text("reply.txt"),
                "reasoning": text("reasoning.txt"), "code": text("solver.py"),
                "original_code": text("solver_original.py"), "repair_prompt": text("repair_prompt.txt"),
                "repair_reply": text("repair_reply.txt"), "repair_reasoning": text("repair_reasoning.txt")}


def main():
    parser = argparse.ArgumentParser(description="Start or continue a hill climbing run in the running reviewer and follow it.")
    parser.add_argument("--loops", type=int, required=True, help="how many loops to run (or to add, with --continue)")
    parser.add_argument("--continue", dest="continue_run", metavar="RUN_ID",
                        help="add loops to this climb, keeping its settings; numbering carries on")
    parser.add_argument("--provider", choices=("ollama", "openrouter", "custom"))
    parser.add_argument("--model")
    parser.add_argument("--label", default="")
    parser.add_argument("--base-url", help="model endpoint, when .env does not fix it")
    parser.add_argument("--start-version", help="start from this saved version instead of no code")
    parser.add_argument("--stagnation-after", type=int, default=DEFAULT_STAGNATION_AFTER,
                        help="invite creativity after this many loops without improvement; 0 turns it off")
    parser.add_argument("--no-attempts", action="store_true", help="leave out the summaries of prior attempts")
    parser.add_argument("--no-examples", action="store_true", help="leave out the example problems")
    parser.add_argument("--thinking", choices=("default", "on", "off"), default="default",
                        help="default sends no switch and leaves it to the server; on and off ask for it")
    parser.add_argument("--thinking-off", action="store_true", help="same as --thinking off")
    parser.add_argument("--temperature", type=float)
    parser.add_argument("--max-tokens", type=int)
    parser.add_argument("--thinking-budget", type=int, metavar="TOKENS",
                        help="tokens the model may think before it is asked for its reply (needs --max-tokens room left)")
    parser.add_argument("--timeout", type=float, help="seconds allowed for one model call")
    for name, text in (("repair", "quick check on example problems, then one model call to fix a failure"),
                       ("edit-mode", "ask for edits to the current best instead of a whole new module"),
                       ("compact-history", f"shorten older attempts; keep improvements and the last {KEEP_RECENT} in full"),
                       ("escalation", "let the creativity invitation grow in steps while a stretch goes without improving"),
                       ("escalate-temperature", f"with escalation, add {TEMPERATURE_STEP} to the temperature per step"),
                       ("exploration-map", "show prior attempts as approach families with their example-problem results"),
                       ("brief-tie", "show a tie's approach, examples and a short difference, not its whole code")):
        parser.add_argument("--" + name, action=argparse.BooleanOptionalAction, default=None, help=text)
    parser.add_argument("--confirm-margin", type=float, metavar="SECONDS",
                        help="re-benchmark an improvement when a hidden problem is solved this close to the time limit; 0 = off")
    parser.add_argument("--samples", type=int, help=f"model calls per loop on the same prompt, the best counts (1 to {MAX_SAMPLES})")
    parser.add_argument("--sample-temperatures", metavar="LIST",
                        help="one temperature per sample, comma-separated (e.g. 0.6,0.9,1.2); 'none' clears it")
    parser.add_argument("--tie-diff-lines", type=int,
                        help=f"with --brief-tie, show the difference only up to this many lines (0 to {MAX_TIE_DIFF_LINES}; 0 = never)")
    parser.add_argument("--trial-loops", type=int, help="loops given to a worse but substantially different attempt; 0 = off")
    parser.add_argument("--solve-seconds", type=int, choices=TIME_LIMITS, default=5,
                        help="seconds each solver gets per problem (new climbs only; fixed for the whole climb)")
    parser.add_argument("--reviewer", default="http://127.0.0.1:3071")
    args = parser.parse_args()
    process = {k: v for k, v in (("repair", args.repair), ("edit_mode", args.edit_mode),
                                 ("compact_history", args.compact_history), ("escalation", args.escalation),
                                 ("escalate_temperature", args.escalate_temperature), ("samples", args.samples),
                                 ("trial_loops", args.trial_loops), ("exploration_map", args.exploration_map),
                                 ("brief_tie", args.brief_tie), ("confirm_margin_seconds", args.confirm_margin),
                                 ("tie_diff_lines", args.tie_diff_lines),
                                 ("sample_temperatures", None if args.sample_temperatures is None else
                                  [] if args.sample_temperatures.strip().lower() == "none" else
                                  [float(t) for t in args.sample_temperatures.split(",") if t.strip()]))
               if v is not None}
    opener = build_opener(ProxyHandler({}))

    def call(path, payload=None):
        data = None if payload is None else json.dumps(payload).encode()
        request = Request(args.reviewer + path, data=data, headers={"Content-Type": "application/json"})
        try:
            with opener.open(request, timeout=30) as response:
                return json.loads(response.read())
        except HTTPError as error:
            sys.exit("Refused: " + json.loads(error.read()).get("error", str(error)))
        except URLError:
            sys.exit(f"The reviewer is not running at {args.reviewer}. Start it with: uv run review_server.py")

    if args.continue_run:
        run = call("/api/climb-continue", {"run_id": args.continue_run, "loops": args.loops, "process": process})
        shown = run["loops_done"]
        print(f"Run {run['id']} continues to loop {run['loops_requested']}.", flush=True)
        return follow(call, run, shown)
    if not (args.provider and args.model):
        parser.error("--provider and --model are needed to start a new climb")
    run = call("/api/climb-start", {
        "loops": args.loops, "provider": args.provider, "model": args.model, "label": args.label, "base_url": args.base_url,
        "start_version_id": args.start_version, "stagnation_after": args.stagnation_after, "include_attempts": not args.no_attempts,
        "include_examples": not args.no_examples, "thinking": "off" if args.thinking_off else args.thinking,
        "temperature": args.temperature, "max_tokens": args.max_tokens,
        "thinking_budget": args.thinking_budget, "timeout_seconds": args.timeout,
        "max_time_seconds": args.solve_seconds, **process})
    print(f"Run {run['id']} started. Ctrl+C stops following; the run keeps going in the reviewer.", flush=True)
    follow(call, run, 0)


def follow(call, run, shown):
    try:
        while True:
            run = call("/api/climb/" + run["id"])
            for record in run["loops"][shown:]:
                score = record["score"]
                text = f"{score['solved']}/{score['cases']} solved, {score['total_moves']:,} moves" if score else record["reason"]
                if (record.get("repair") or {}).get("used") == "repaired":
                    text += " · repaired"
                if record.get("confirmation"):
                    text += " · re-checked " + ("and confirmed" if record["confirmation"]["passed"] else "and not confirmed")
                print(f"Loop {record['loop']}: {record['outcome']} · {text}", flush=True)
            shown = len(run["loops"])
            if run["status"] != "running":
                break
            time.sleep(2)
    except KeyboardInterrupt:
        return
    best = run["best"]
    print(f"Run {run['status']}." + (f" {run['pause_reason']}" if run["pause_reason"] else ""))
    if best:
        print(f"Best: v{best['version_number']} from loop {best['loop']}: {best['score']['solved']}/{best['score']['cases']} "
              f"solved, {best['score']['total_moves']:,} moves.")


if __name__ == "__main__":
    main()
