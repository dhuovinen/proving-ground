import json
import zipfile
from pathlib import Path
import re
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from hill_climb import HillClimb, MachineGate, Stopped, compare
from model_client import extract_approach, extract_code
from review_workflow import ReviewWorkflow
import trusted_engine as engine

HIDDEN = ("h1", "h2", "h3")
PRACTICE = ("p1",)
STATES = {name: engine.apply(engine.TARGET_STATE, i) for i, name in enumerate(HIDDEN + PRACTICE)}


def source(solved, moves=5, note=""):
    """A solver whose marker tells the fake benchmark what it scores."""
    return f"# solved={solved} moves={moves} {note}\ndef solve(value):\n    return '{{}}'\n"


def reply(solved=None, moves=5, approach="Some approach.", note="", content=None, reasoning=""):
    if content is None:
        content = f"APPROACH: {approach}\n```python\n{source(solved, moves, note)}```\n"
    return {"id": "20261107-000000-abcdef", "status": "done", "content": content, "reasoning": reasoning,
            "code": extract_code(content), "approach": extract_approach(content), "usage": None, "error": None,
            "finish_reason": "stop", "elapsed_seconds": 1.0}


def failure(text="HTTP 507: out of memory"):
    return {**reply(content=""), "status": "failed", "error": text}


class FakeModels:
    def __init__(self, replies):
        self.replies, self.prompts, self.params = list(replies), [], []

    def endpoint(self, provider, base_url=None):
        return {"label": "Fake"}, "http://fake/v1", {}

    def request_body(self, params, url=""):
        return {}

    def status(self):
        return None

    def log_files(self, log_ids):
        return []

    def delete_logs(self, log_ids):
        self.deleted_logs = list(log_ids)
        return len(set(log_ids))

    def call(self, params, *, should_stop=None):
        self.prompts.append(params["prompt"])
        self.params.append(params)
        if not self.replies:
            raise AssertionError("More model calls than scripted replies")
        result = self.replies.pop(0)
        if callable(result):
            return result()
        return result


def fake_case(code, case, **_):
    solved, moves = map(int, re.search(r"solved=(\d+) moves=(\d+)", code).groups())
    index = HIDDEN.index(case["name"]) if case["name"] in HIDDEN else 0
    won = index < solved
    return {"name": case["name"], "input": case["input"], "result": None, "verified": won,
            "reason": "solved" if won else "no_solution", "elapsed_seconds": .1,
            "solution_length": moves if won else None}


class HillClimbTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        cases = [{"name": name, "input": json.dumps({"start_state": state, "target_state": engine.TARGET_STATE,
                                                     "max_time_seconds": 30})} for name, state in STATES.items()]
        (self.base / "cases.json").write_text(json.dumps(cases))
        (self.base / "split.json").write_text(json.dumps({"practice": list(PRACTICE)}))
        self.health = {"engine_sha256": "engine", "engine_version": "test"}
        for target, kwargs in (("review_workflow.service_health", {"side_effect": lambda url: self.health}),
                               ("review_workflow.run_case", {"side_effect": fake_case})):
            started = patch(target, **kwargs)
            self.run_case = started.start()
            self.addCleanup(started.stop)
        self.workflow = self.make_workflow()

    def make_workflow(self):
        return ReviewWorkflow(forward=None, base_url="http://x", api_token="", store_path=self.base / "runs.json",
                              cases_path=self.base / "cases.json", split_path=self.base / "split.json")

    def climb(self, replies, loops=None, **params):
        self.models = FakeModels(replies)
        self.engine = HillClimb(self.workflow, self.models, self.base / "climbs", retry_waits=(0, 0))
        summary = self.engine.start({"loops": loops or len(replies), "provider": "fake", "model": "m", **params})
        self.engine.thread.join(10)
        self.assertIsNone(self.engine.active)
        return self.engine.runs[summary["id"]]

    def stop_running(self):
        for worker in self.engine.workers.values():
            worker["stop"].set()

    def outcomes(self, run):
        return [record["outcome"] for record in run["loops"]]

    def test_the_rule_is_more_solved_then_fewer_moves_and_equal_is_a_tie(self):
        low = {"solved": 1, "total_moves": 50}
        self.assertEqual(compare(low, None), "first")
        self.assertEqual(compare({"solved": 2, "total_moves": 99999}, low), "improved")
        self.assertEqual(compare({"solved": 1, "total_moves": 49}, low), "improved")
        self.assertEqual(compare({"solved": 1, "total_moves": 50}, low), "tied")
        self.assertEqual(compare({"solved": 1, "total_moves": 51}, low), "worse")
        self.assertEqual(compare({"solved": 0, "total_moves": 1}, low), "worse")

    def test_a_run_starts_with_no_code_and_ignores_every_earlier_solver(self):
        self.workflow.versions.create({"title": "EARLIER-SOLVER", "code": source(3, 1), "changes": "EARLIER-APPROACH"})
        run = self.climb([reply(1)])
        prompt = self.models.prompts[0]
        for absent in ("EARLIER", "CURRENT BEST SOLUTION", "PRIOR ATTEMPTS", "PROGRESS"):
            self.assertNotIn(absent, prompt)
        self.assertIn("Write the best solver you can", prompt)
        self.assertIn("EXAMPLE PROBLEMS (1)", prompt)
        self.assertIn(STATES["p1"], prompt)
        self.assertEqual(self.outcomes(run), ["first"])

    def test_prompts_contain_no_domain_or_method_hints(self):
        self.climb([reply(1), reply(2)])
        for prompt in self.models.prompts:
            for word in ("cube", "rubik", "puzzle", "scrambl", "geometry", "known", "not been tried", "must differ", "depth"):
                self.assertNotIn(word, prompt.lower())

    def test_only_a_strictly_better_score_replaces_the_best(self):
        run = self.climb([reply(1, 5, "One."), reply(0, 1, "Two."), reply(2, 9, "Three."), reply(2, 8, "Four."), reply(2, 9, "Five.", note="x")])
        self.assertEqual(self.outcomes(run), ["first", "worse", "improved", "improved", "worse"])
        self.assertEqual([r["decision"] for r in run["loops"]], ["accepted", "rejected", "accepted", "accepted", "rejected"])
        self.assertEqual(run["best"]["loop"], 4)
        self.assertEqual(run["best"]["score"]["total_moves"], 16 + 10_000)
        parents = [r["parent_version_id"] for r in run["loops"]]
        ids = [r["version_id"] for r in run["loops"]]
        self.assertEqual(parents, [None, ids[0], ids[0], ids[2], ids[3]])

    def test_every_loop_is_fully_recorded_and_valid_code_becomes_a_version(self):
        run = self.climb([reply(1, approach="Search."), reply(content="no code here")])
        folder = self.base / "climbs" / run["id"]
        saved = json.loads((folder / "run.json").read_text())
        self.assertEqual((saved["status"], len(saved["loops"])), ("completed", 2))
        self.assertEqual(saved["conditions"]["cases_sha256"], self.workflow.cases()[1])
        first, second = folder / "loop-001", folder / "loop-002"
        for name in ("prompt.txt", "reply.txt", "solver.py", "benchmark.json", "record.json"):
            self.assertTrue((first / name).exists(), name)
        self.assertEqual(json.loads((first / "record.json").read_text())["decision"], "accepted")
        self.assertTrue((second / "record.json").exists())
        self.assertFalse((second / "solver.py").exists())
        version = self.workflow.versions.get(run["loops"][0]["version_id"])
        self.assertEqual(version["code"], source(1))
        self.assertEqual(version["changes"], "Search.")
        self.assertEqual(version["settings"]["run_id"], run["id"])
        self.assertEqual(self.models.prompts[0].strip(), version["prompt"])

    def test_benchmarks_of_each_loop_survive_a_later_rerun(self):
        run = self.climb([reply(1)])
        path = self.base / "climbs" / run["id"] / "loop-001" / "benchmark.json"
        recorded = json.loads(path.read_text())["created_at"]
        self.workflow.run_benchmark(run["loops"][0]["version_id"])
        rerun = self.workflow.benchmark_report(run["loops"][0]["sha256"])["created_at"]
        self.assertNotEqual(rerun, recorded)
        self.assertEqual(json.loads(path.read_text())["created_at"], recorded)

    def test_replies_without_runnable_new_code_use_a_loop_and_change_nothing(self):
        run = self.climb([reply(1), reply(content="only words"), reply(content="```python\ndef solve(:\n```"), reply(1)])
        self.assertEqual(self.outcomes(run), ["first", "no_code", "invalid_code", "duplicate"])
        self.assertEqual(len(self.workflow.versions.snapshot()["versions"]), 1)
        self.assertEqual(self.run_case.call_count, len(STATES))  # The duplicate was not run again.
        self.assertEqual(run["best"]["loop"], 1)
        self.assertEqual(run["stale_loops"], 3)

    def test_a_tie_keeps_the_best_and_the_next_prompt_supplies_both_with_their_difference(self):
        run = self.climb([reply(1, 5), reply(1, 5, note="variant"), reply(2, 5)])
        self.assertEqual(self.outcomes(run), ["first", "tied", "improved"])
        self.assertEqual(run["loops"][1]["decision"], "rejected")
        self.assertEqual(run["loops"][2]["parent_version_id"], run["loops"][0]["version_id"])
        self.assertTrue(run["loops"][2]["tie_supplied"])
        prompt = self.models.prompts[2]
        self.assertIn("TIED SOLUTION", prompt)
        self.assertIn(source(1), prompt)
        self.assertIn(source(1, 5, "variant"), prompt)
        self.assertIn("-# solved=1 moves=5 \n+# solved=1 moves=5 variant", prompt)
        self.assertNotIn("TIED SOLUTION", self.models.prompts[1])
        self.assertIsNone(run["tie"])  # Cleared once a solver improves.

    def test_a_solver_may_tie_after_later_ties_and_only_the_latest_is_supplied(self):
        self.climb([reply(1), reply(1, note="a"), reply(1, note="b"), reply(1, note="c")])
        self.assertIn("Attempt 3 scored exactly the same", self.models.prompts[3])
        self.assertNotIn("Attempt 2 scored exactly the same", self.models.prompts[3])

    def test_attempt_summaries_are_short_scored_and_optional(self):
        long_text = "Search widely. " * 60
        self.climb([reply(1, approach=long_text), reply(0, approach="Second idea."), reply(content="nothing"), reply(2)])
        prompt = self.models.prompts[3]
        self.assertIn("PRIOR ATTEMPTS (3, oldest first)", prompt)
        self.assertIn("Attempt 2 (scored worse, so was rejected): Second idea.\nScore: 0/3 solved, 30000 total moves", prompt)
        self.assertIn("Attempt 1 (became the current best): Search widely.", prompt)
        self.assertLess(prompt.index("Attempt 1"), prompt.index("Attempt 2"))
        self.assertNotIn(long_text.strip(), prompt)
        self.assertIn("Attempt 3 (returned no usable code)", prompt)
        self.assertNotIn(STATES["h1"], prompt)
        off = self.climb([reply(1), reply(2)], include_attempts=False)
        self.assertNotIn("PRIOR ATTEMPTS", self.models.prompts[1])
        self.assertIn("CURRENT BEST SOLUTION\nScore: 1/3 solved", self.models.prompts[1])
        self.assertFalse(off["options"]["include_attempts"])

    def test_examples_are_optional(self):
        self.climb([reply(1), reply(2)], include_examples=False)
        for prompt in self.models.prompts:
            self.assertNotIn("EXAMPLE PROBLEMS", prompt)
            self.assertNotIn(STATES["p1"], prompt)

    def test_creativity_is_invited_only_after_loops_without_improvement(self):
        run = self.climb([reply(1), reply(0, note="a"), reply(0, note="b"), reply(2), reply(0, note="c"), reply(0, note="d"), reply(0, note="e")],
                         stagnation_after=2)
        self.assertEqual([r["creativity_invited"] for r in run["loops"]], [False, False, False, True, False, False, True])
        self.assertIn("Be willing to show creativity", self.models.prompts[3])
        self.assertIn("The last 2 attempts have not improved", self.models.prompts[3])
        self.assertNotIn("Be willing to show creativity", self.models.prompts[4])
        self.assertIn("Improve it, making whatever change you judge best", self.models.prompts[4])

    def test_the_creativity_invitation_can_be_turned_off(self):
        self.climb([reply(1), reply(0, note="a"), reply(0, note="b"), reply(0, note="c")], stagnation_after=0)
        self.assertFalse(any("creativity" in prompt for prompt in self.models.prompts))

    def test_a_model_failure_is_retried_without_using_a_loop(self):
        run = self.climb([failure(), reply(1)], loops=1)
        self.assertEqual((run["status"], self.outcomes(run)), ("completed", ["first"]))

    def test_persistent_model_failure_pauses_and_resume_continues(self):
        run = self.climb([failure(), failure(), failure()], loops=2)
        self.assertEqual((run["status"], len(run["loops"])), ("paused", 0))
        self.assertIn("out of memory", run["pause_reason"])
        self.models.replies.extend([reply(1), reply(2)])
        self.engine.resume(run["id"])
        self.engine.thread.join(10)
        self.assertEqual((run["status"], self.outcomes(run)), ("completed", ["first", "improved"]))
        self.assertIsNone(run["pause_reason"])

    def test_infrastructure_failures_in_a_benchmark_never_score_a_solver(self):
        def broken(code, case, **_):
            return {**fake_case(code, case), "verified": False, "reason": "move_service_unavailable"}
        self.run_case.side_effect = broken
        run = self.climb([reply(1)])
        self.assertEqual((run["status"], run["loops"], run["best"]), ("paused", [], None))
        self.assertIn("service failure", run["pause_reason"])

    def test_changed_conditions_pause_a_run_and_refuse_a_resume(self):
        def change_engine():
            self.health = {"engine_sha256": "different", "engine_version": "test"}
            return reply(1)
        run = self.climb([change_engine, reply(2)], loops=2)
        self.assertEqual((run["status"], len(run["loops"])), ("paused", 1))
        self.assertIn("engine_sha256", run["pause_reason"])
        with self.assertRaisesRegex(ValueError, "Conditions changed"):
            self.engine.resume(run["id"])

    def test_a_prompt_that_would_show_a_hidden_problem_pauses_the_run(self):
        leaked = f"APPROACH: Copied.\n```python\n# solved=1 moves=5 {STATES['h1']}\ndef solve(value):\n    return '{{}}'\n```\n"
        run = self.climb([reply(content=leaked), reply(2)], loops=2)
        self.assertEqual((run["status"], len(run["loops"])), ("paused", 1))
        self.assertIn("hidden problem h1", run["pause_reason"])

    def test_a_stopped_run_records_finished_loops_and_can_resume(self):
        def stop_after_this():
            self.stop_running()
            return reply(1)
        run = self.climb([stop_after_this], loops=3)
        self.assertEqual(run["status"], "stopped")
        self.assertEqual(run["loops"], [])  # Stopped before scoring, so that loop starts again.
        self.models.replies.extend([reply(1), reply(2), reply(3)])
        self.engine.resume(run["id"])
        self.engine.thread.join(10)
        self.assertEqual((run["status"], [r["loop"] for r in run["loops"]]), ("completed", [1, 2, 3]))

    def test_stopping_during_a_benchmark_scores_nothing(self):
        def stop_during(code, case, **_):
            self.stop_running()
            return fake_case(code, case)
        self.run_case.side_effect = stop_during
        run = self.climb([reply(1)], loops=2)
        self.assertEqual((run["status"], run["loops"], run["best"]), ("stopped", [], None))
        self.assertEqual(self.run_case.call_count, 1)

    def test_a_run_cut_off_by_a_restart_is_marked_and_resumable(self):
        run = self.climb([reply(1)], loops=1)
        path = self.base / "climbs" / run["id"] / "run.json"
        path.write_text(json.dumps({**json.loads(path.read_text()), "status": "running", "loops_requested": 2}))
        reloaded = HillClimb(self.workflow, FakeModels([reply(2)]), self.base / "climbs", retry_waits=(0, 0))
        self.assertEqual(reloaded.runs[run["id"]]["status"], "interrupted")
        reloaded.resume(run["id"])
        reloaded.thread.join(10)
        final = reloaded.runs[run["id"]]
        self.assertEqual((final["status"], self.outcomes(final)), ("completed", ["first", "improved"]))

    def test_starting_from_a_saved_solver_measures_it_first(self):
        version = self.workflow.versions.create({"title": "Seed", "code": source(1), "changes": "Seed idea."})
        run = self.climb([reply(1, note="other"), reply(2)], start_version_id=version["id"])
        self.assertEqual((run["best"]["loop"], self.outcomes(run)), (2, ["tied", "improved"]))
        self.assertIn(source(1), self.models.prompts[0])
        self.assertIn("Improve it", self.models.prompts[0])

    def test_domain_words_are_recorded_but_never_affect_the_decision(self):
        run = self.climb([reply(1, approach="Treat it as a Rubik's cube."), reply(0, note="sticker"), reply(0, note="plain", reasoning="plain")])
        self.assertEqual(run["loops"][0]["domain_terms"], ["cube", "rubik"])
        self.assertEqual(run["loops"][0]["decision"], "accepted")
        self.assertEqual(run["loops"][1]["domain_terms"], ["sticker"])
        self.assertEqual(run["loops"][2]["domain_terms"], [])

    def test_overview_gives_the_comparison_figures(self):
        run = self.climb([reply(content="nothing"), reply(1), reply(0, note="a"), reply(2)])
        summary = self.engine.overview()["runs"][0]
        self.assertEqual(summary["first_valid_loop"], 2)
        self.assertEqual(summary["improvements"], 1)
        self.assertEqual(summary["outcomes"], {"no_code": 1, "first": 1, "worse": 1, "improved": 1})
        self.assertEqual([c.get("solved") for c in summary["curve"]], [None, 1, 1, 2])
        detail = self.engine.loop_detail(run["id"], 2)
        self.assertEqual(detail["code"], source(1))
        with self.assertRaises(ValueError):
            self.engine.loop_detail(run["id"], 99)
        with self.assertRaises(ValueError):
            self.engine.detail("../../etc")

    def test_max_tokens_is_sent_on_every_call_and_recorded_with_the_run(self):
        run = self.climb([reply(1), reply(2)], max_tokens=65536)
        self.assertEqual([params["max_tokens"] for params in self.models.params], [65536, 65536])
        self.assertEqual(self.engine.detail(run["id"])["model_settings"]["max_tokens"], 65536)
        saved = json.loads((self.base / "climbs" / run["id"] / "run.json").read_text())
        self.assertEqual(saved["model"]["max_tokens"], 65536)

    def test_without_max_tokens_the_limit_is_left_to_the_server(self):
        run = self.climb([reply(1)], max_tokens=None)
        self.assertNotIn("max_tokens", self.models.params[0])
        self.assertNotIn("max_tokens", run["model"])

    def test_bad_settings_are_refused_before_a_run_starts(self):
        for params in ({"loops": 0}, {"loops": 1.5}, {"loops": 2, "include_attempts": "yes"}, {"loops": 2, "stagnation_after": -1}):
            with self.assertRaises(ValueError):
                HillClimb(self.workflow, FakeModels([]), self.base / "climbs").start({"provider": "fake", "model": "m", **params})

    def continue_run(self, run, replies, loops=None, **params):
        self.models.replies.extend(replies)
        self.engine.extend({"run_id": run["id"], "loops": loops or len(replies), **params})
        self.engine.thread.join(10)
        self.assertIsNone(self.engine.active)
        return run

    def test_a_finished_climb_continues_with_numbering_best_and_history_carried_on(self):
        run = self.climb([reply(1, approach="One."), reply(0, approach="Two."), reply(1, note="t", approach="Three.")])
        self.continue_run(run, [reply(0, note="four", approach="Four."), reply(2, approach="Five.")])
        self.assertEqual([r["loop"] for r in run["loops"]], [1, 2, 3, 4, 5])
        self.assertEqual((run["status"], run["loops_requested"]), ("completed", 5))
        self.assertEqual(self.outcomes(run), ["first", "worse", "tied", "worse", "improved"])
        self.assertEqual(run["loops"][3]["parent_version_id"], run["loops"][0]["version_id"])
        self.assertEqual(run["loops"][3]["stale_loops_before"], 2)  # The no-improvement count carries on.
        self.assertIn("Attempt 3", self.models.prompts[3])
        self.assertTrue(run["loops"][3]["tie_supplied"])
        self.assertEqual([(s["first_loop"], s["last_loop"]) for s in run["segments"]], [(1, 3), (4, 5)])
        summary = self.engine.summary(run)
        self.assertEqual([c["at"] for c in summary["curve"]], [1, 2, 3, 4, 5])
        self.assertEqual([p.get("solved") for p in summary["points"]], [1, 0, 1, 0, 2])

    def test_a_stopped_climb_continues_from_its_last_finished_loop(self):
        def stop_after_this():
            self.stop_running()
            return reply(2)
        run = self.climb([reply(1), stop_after_this], loops=5)
        self.assertEqual((run["status"], len(run["loops"])), ("stopped", 1))
        self.continue_run(run, [reply(2), reply(3)], loops=2)
        self.assertEqual((run["loops_requested"], [r["loop"] for r in run["loops"]]), (3, [1, 2, 3]))
        self.assertEqual([(s["first_loop"], s["last_loop"]) for s in run["segments"]], [(1, 1), (2, 3)])

    def test_a_running_climb_can_end_sooner_but_not_before_the_loop_it_is_on(self):
        refused = []
        def end_at_this_loop():
            run_id = next(iter(self.engine.workers))
            for bad in (1, 5, 6, "3"):
                with self.assertRaises(ValueError):
                    self.engine.finish_at({"run_id": run_id, "last_loop": bad})
                refused.append(bad)
            self.engine.finish_at({"run_id": run_id, "last_loop": 2})
            return reply(2)
        run = self.climb([reply(1), end_at_this_loop, reply(3)], loops=5)
        self.assertEqual(len(refused), 4)
        self.assertEqual((run["status"], run["loops_requested"], [r["loop"] for r in run["loops"]]), ("completed", 2, [1, 2]))
        self.assertEqual([(s["first_loop"], s["last_loop"]) for s in run["segments"]], [(1, 2)])
        with self.assertRaises(ValueError):  # A finished climb has nothing left to drop.
            self.engine.finish_at({"run_id": run["id"], "last_loop": 1})

    def test_a_continuation_may_change_model_settings_and_records_them(self):
        run = self.climb([reply(1)], max_tokens=100)
        self.continue_run(run, [reply(2)], model_settings={"provider": "fake", "model": "other", "max_tokens": 200})
        self.assertEqual([p["model"] for p in self.models.params], ["m", "other"])
        self.assertEqual([r["model"] for r in run["loops"]], ["m", "other"])
        self.assertEqual([s["max_tokens"] for s in run["segments"]], [100, 200])

    def test_a_thinking_budget_is_sent_shown_in_the_prompt_and_recorded_per_stretch(self):
        budgeted = {**reply(2), "budget": {"thinking_budget": 40000, "stopped": True}}
        run = self.climb([reply(1)], max_tokens=65536)
        self.assertNotIn("THINKING BUDGET", self.models.prompts[0])
        self.continue_run(run, [budgeted], model_settings={"provider": "fake", "model": "m", "thinking": "on",
                                                           "max_tokens": 65536, "thinking_budget": 40000})
        self.assertNotIn("thinking_budget", self.models.params[0])
        self.assertEqual(self.models.params[1]["thinking_budget"], 40000)
        self.assertIn("THINKING BUDGET\nYou may think for about 40,000 tokens", self.models.prompts[1])
        self.assertEqual([s["thinking_budget"] for s in run["segments"]], [None, 40000])
        self.assertEqual([r["budget_stopped"] for r in run["loops"]], [False, True])
        self.assertEqual(self.engine.summary(run)["thinking_budget"], 40000)
        version = self.workflow.versions.get(run["loops"][1]["version_id"])
        self.assertEqual(version["settings"]["thinking_budget"], 40000)
        self.assertTrue(version["settings"]["budget"]["stopped"])

    def test_a_stretch_with_thinking_on_records_what_came_back(self):
        run = self.climb([reply(1)])
        self.continue_run(run, [reply(2, reasoning="Try a deeper search.")],
                          model_settings={"provider": "fake", "model": "m", "thinking": "on"})
        self.assertEqual([s["thinking"] for s in run["segments"]], ["default", "on"])
        self.assertEqual([(r["thinking"], r["reasoning_chars"]) for r in run["loops"]], [("default", 0), ("on", 20)])
        self.assertEqual(self.models.params[1]["thinking"], "on")

    def test_continuing_refuses_bad_loops_and_changed_conditions(self):
        run = self.climb([reply(1)])
        for loops in (0, -1, 1.5, "3"):
            with self.assertRaises(ValueError):
                self.engine.extend({"run_id": run["id"], "loops": loops})
        self.health = {"engine_sha256": "changed", "engine_version": "test"}
        with self.assertRaises(ValueError):
            self.engine.extend({"run_id": run["id"], "loops": 1})

    def test_loops_can_be_added_to_a_running_climb(self):
        def add_two():
            self.engine.extend({"run_id": self.engine.active["id"], "loops": 2})
            return reply(1)
        run = self.climb([add_two, reply(2), reply(3)], loops=1)
        self.assertEqual((run["status"], len(run["loops"]), run["loops_requested"]), ("completed", 3, 3))

    def test_a_climb_from_another_climbs_loop_continues_its_line_and_history(self):
        first = self.climb([reply(1, approach="Alpha."), reply(2, approach="Beta."), reply(0, approach="Gamma.")])
        branch = self.climb([reply(3, approach="Delta.")], start_version_id=first["loops"][1]["version_id"])
        self.assertEqual((branch["start"]["from_run"], branch["start"]["from_loop"]), (first["id"], 2))
        summary = self.engine.summary(branch)
        self.assertEqual((summary["offset"], summary["root_id"], summary["parent"]), (2, first["id"], {"run_id": first["id"], "loop": 2}))
        self.assertEqual([c["at"] for c in summary["curve"]], [2, 3])  # Its starting point, then its loop 1.
        self.assertEqual(summary["curve"][0]["solved"], 2)
        prompt = self.models.prompts[0]
        self.assertIn("Attempt 1", prompt)
        self.assertIn("Beta.", prompt)
        self.assertNotIn("Gamma.", prompt)  # Loops after the branch point belong to the other line.
        self.assertEqual(summary["foundation"], {"kind": "scratch"})

    def test_history_inheritance_can_be_turned_off(self):
        first = self.climb([reply(1, approach="Alpha.")])
        self.climb([reply(2)], start_version_id=first["loops"][0]["version_id"], inherit_history=False)
        self.assertNotIn("PRIOR ATTEMPTS", self.models.prompts[0])
        self.climb([reply(2, note="b")], start_version_id=first["loops"][0]["version_id"])
        self.assertIn("PRIOR ATTEMPTS (1", self.models.prompts[0])

    # Stall breakers: several samples per loop, escalating invitations, trials of different approaches

    @staticmethod
    def different(solved, moves=5, tag="t"):
        """A solver sharing almost no lines with source(), so it counts as a different approach."""
        lines = "".join(f"step_{tag}_{i} = {i}\n" for i in range(12))
        content = f"APPROACH: Other {tag}.\n```python\n# solved={solved} moves={moves}\n{lines}def solve(value):\n    return '{{}}'\n```\n"
        return reply(content=content)

    def test_samples_score_each_reply_and_the_best_one_counts(self):
        run = self.climb([reply(1, approach="A."), reply(0, note="a"), reply(2, approach="B."), reply(2, approach="B.")],
                         loops=2, samples=2)
        self.assertEqual(self.outcomes(run), ["first", "improved"])
        first, second = run["loops"]
        self.assertEqual((first["sample"], second["sample"]), (1, 1))
        self.assertEqual([s["outcome"] for s in first["samples"]], ["first", "first"])
        self.assertEqual([s["outcome"] for s in second["samples"]], ["improved", "duplicate"])
        self.assertIn("another sample", second["samples"][1]["reason"])
        self.assertEqual(run["best"]["score"]["solved"], 2)
        folder = self.base / "climbs" / run["id"] / "loop-001"
        for name in ("sample-1/reply.txt", "sample-2/solver.py", "solver.py", "reply.txt", "record.json"):
            self.assertTrue((folder / name).exists(), name)
        self.assertEqual((folder / "solver.py").read_text(), source(1))
        self.assertEqual(self.models.prompts[0], self.models.prompts[1])  # Every sample gets the same prompt.
        labels = sorted(self.engine.version_label(v) for v in self.workflow.versions.snapshot()["versions"])
        line = self.engine.line_label(run)
        self.assertEqual(labels, [f"{line}.1", f"{line}.1 sample 2", f"{line}.2"])
        self.assertEqual(len(self.engine.log_ids([run])), 4)

    def test_escalation_climbs_a_level_for_each_stretch_of_loops_without_improvement(self):
        run = self.climb([reply(1)] + [reply(0, note=str(i), approach=f"Idea {i}.") for i in range(6)],
                         stagnation_after=1, escalation=True, escalate_temperature=True, temperature=0.5)
        self.assertEqual([r["escalation_level"] for r in run["loops"]], [0, 0, 1, 2, 3, 4, 4])
        self.assertEqual([p.get("temperature") for p in self.models.params], [0.5, 0.5, 0.6, 0.7, 0.8, 0.9, 0.9])
        prompts = self.models.prompts[1:]  # From here prompts[n] is at level n.
        self.assertIn("Be willing to show creativity", prompts[1])
        self.assertNotIn("fundamentally different strategies", prompts[1])
        self.assertIn("fundamentally different strategies", prompts[2])
        self.assertNotIn("off limits", prompts[2])
        self.assertIn("Treat them as off limits", prompts[3])
        self.assertIn("- Attempt 3: Idea 1.", prompts[3])
        self.assertIn("CURRENT BEST SOLUTION", prompts[3])
        self.assertNotIn("CURRENT BEST SOLUTION", prompts[4])
        self.assertIn("starting from scratch", prompts[4])
        self.assertIn("1/3 solved", prompts[4])  # The score to beat, without its code.
        self.assertNotIn(source(1), prompts[4])
        for prompt in prompts:
            for word in ("cube", "rubik", "puzzle", "scrambl", "geometry", "known", "not been tried", "must differ", "depth"):
                self.assertNotIn(word, prompt.lower())

    def test_each_sample_can_have_its_own_temperature(self):
        run = self.climb([reply(1, approach="A."), reply(0, note="a"), reply(2, approach="B."), reply(0, note="b")],
                         loops=2, samples=2, sample_temperatures=[0.6, 1.2], temperature=0.9)
        self.assertEqual([p.get("temperature") for p in self.models.params], [0.6, 1.2, 0.6, 1.2])
        self.assertEqual([s["temperature"] for s in run["loops"][1]["samples"]], [0.6, 1.2])
        self.assertEqual(run["loops"][1]["temperature"], 0.6)  # The sample that counted.

    def test_sample_temperatures_rise_with_escalation(self):
        run = self.climb([reply(1), reply(0, note="x"), reply(0, note="a"), reply(0, note="b"), reply(0, note="c"),
                          reply(0, note="d")], loops=3, samples=2, sample_temperatures=[0.6, 1.0], stagnation_after=1, escalation=True,
                         escalate_temperature=True)
        self.assertEqual([r["escalation_level"] for r in run["loops"]], [0, 0, 1])
        self.assertEqual([p.get("temperature") for p in self.models.params], [0.6, 1.0, 0.6, 1.0, 0.7, 1.1])

    def test_sample_temperatures_need_one_per_sample(self):
        for bad in ({"samples": 3, "sample_temperatures": [0.6, 0.9]}, {"samples": 2, "sample_temperatures": [0.6, 1.6]},
                    {"samples": 2, "sample_temperatures": "0.6,0.9"}):
            with self.assertRaises(ValueError):
                self.climb([], loops=1, **bad)

    def test_without_escalation_the_single_invitation_is_unchanged(self):
        run = self.climb([reply(1)] + [reply(0, note=str(i)) for i in range(4)], stagnation_after=1, temperature=0.5,
                         escalate_temperature=True)
        self.assertEqual([r["escalation_level"] for r in run["loops"]], [0, 0, 1, 1, 1])
        self.assertEqual({p.get("temperature") for p in self.models.params}, {0.5})
        self.assertFalse(any("strategies" in p or "off limits" in p for p in self.models.prompts))

    def test_escalation_starts_again_in_a_new_stretch(self):
        run = self.climb([reply(1)] + [reply(0, note=str(i)) for i in range(3)], stagnation_after=1, escalation=True)
        self.assertEqual(run["loops"][-1]["escalation_level"], 2)
        self.models.replies.extend([reply(0, note="x"), reply(0, note="y")])
        self.engine.extend({"run_id": run["id"], "loops": 2, "process": {"repair": False}})
        self.engine.thread.join(10)
        self.assertEqual([r["escalation_level"] for r in run["loops"][4:]], [0, 1])

    def test_a_different_approach_gets_a_trial_and_replaces_the_best_by_beating_it(self):
        run = self.climb([reply(2), self.different(1), self.different(1, 4, "u"), self.different(3, 5, "v")], trial_loops=2)
        self.assertEqual(self.outcomes(run), ["first", "worse", "trial_improved", "improved"])
        self.assertTrue(run["loops"][1]["trial_started"])
        self.assertLess(run["loops"][1]["similarity_to_parent"], 0.4)
        self.assertEqual(run["loops"][2]["parent_version_id"], run["loops"][1]["version_id"])
        self.assertEqual(run["loops"][3]["parent_version_id"], run["loops"][2]["version_id"])
        self.assertEqual(run["loops"][2]["trial"], {"from_loop": 2, "attempt": 1, "of": 2})
        prompt = self.models.prompts[2]
        self.assertIn("TRIAL SOLUTION", prompt)
        self.assertIn("2 more attempts (of 2)", prompt)
        self.assertIn("overall best solution, which scores 2/3 solved", prompt)
        self.assertIn(self.different(1)["code"].strip(), prompt)
        self.assertEqual(run["best"]["loop"], 4)
        self.assertEqual(run["stale_loops"], 0)
        self.assertIsNone(run["trial"])
        self.assertEqual([(t["result"], t["loops_used"]) for t in run["trials"]], [("adopted", 2)])

    def test_a_trial_that_never_beats_the_best_is_discarded(self):
        run = self.climb([reply(2), self.different(1), self.different(1, 4, "u"), self.different(0, 5, "v"), reply(1, note="z")],
                         trial_loops=2, stagnation_after=1)
        self.assertEqual(self.outcomes(run), ["first", "worse", "trial_improved", "trial_worse", "worse"])
        self.assertEqual([r["escalation_level"] for r in run["loops"]], [0, 0, 0, 0, 1])  # No invitations in a trial.
        self.assertEqual(run["best"]["loop"], 1)
        self.assertEqual(run["loops"][4]["parent_version_id"], run["loops"][0]["version_id"])
        self.assertEqual(run["stale_loops"], 4)
        self.assertEqual([(t["result"], t["loops_used"], t["best"]["loop"]) for t in run["trials"]], [("discarded", 2, 3)])
        self.assertNotIn("TRIAL SOLUTION", self.models.prompts[4])

    def test_a_similar_worse_attempt_or_one_solving_nothing_starts_no_trial(self):
        run = self.climb([reply(2), reply(1, note="close"), self.different(0)], trial_loops=2)
        self.assertEqual(self.outcomes(run), ["first", "worse", "worse"])
        self.assertIsNone(run.get("trial"))

    def test_a_different_sample_gets_a_trial_even_when_another_sample_tied(self):
        run = self.climb([reply(2), reply(content="nothing"), reply(2, note="same"), self.different(1),
                          self.different(1, 4, "u"), reply(0, note="z")], loops=3, samples=2, trial_loops=2)
        self.assertEqual(run["loops"][1]["outcome"], "tied")
        self.assertEqual(run["loops"][1]["trial_started"]["sample"], 2)
        self.assertEqual(run["tie"]["loop"], 2)  # The tie is still remembered for the main line.
        self.assertEqual(run["loops"][2]["trial"], {"from_loop": 2, "attempt": 1, "of": 2})
        self.assertIn("TRIAL SOLUTION", self.models.prompts[4])

    def test_samples_repair_and_trials_work_together(self):
        run = self.climb([reply(2), reply(content="nothing"), self.different(1), reply(1, note="near"),
                          self.different(1, 4, "u"), self.different(0, 9, "w"), reply(content="no fix")],
                         loops=3, samples=2, repair=True, trial_loops=1)
        self.assertEqual(self.outcomes(run), ["first", "worse", "trial_improved"])
        self.assertEqual(run["loops"][0]["samples"][1]["outcome"], "no_code")
        self.assertEqual(run["loops"][1]["trial_started"]["sample"], 1)
        self.assertTrue(run["loops"][2]["samples"][1]["repair"]["triggered"])  # The repair call belongs to its sample.
        self.assertEqual(run["trials"][0]["result"], "discarded")
        self.assertEqual(json.loads((self.base / "climbs" / run["id"] / "run.json").read_text())["trials"], run["trials"])

    def test_the_exploration_map_groups_attempts_and_describes_examples_only(self):
        considered = reply(content=f"APPROACH: Faster.\nCONSIDERED: A table of moves, too slow to build.\n```python\n{source(1, 4)}```\n")
        run = self.climb([reply(1, approach="Search."), considered, self.different(0, tag="q"), reply(content="words"),
                          reply(1, 3, note="last")], exploration_map=True)
        self.assertEqual(run["loops"][1]["considered"], "A table of moves, too slow to build.")
        self.assertEqual(run["loops"][1]["approach"], "Faster.")
        prompt = self.models.prompts[4]
        self.assertIn("EXPLORATION SO FAR (4 attempts)", prompt)
        self.assertNotIn("PRIOR ATTEMPTS", prompt)
        self.assertIn("Family A: 2 attempts (Attempt 1 to Attempt 2, 2 became the best)", prompt)
        self.assertIn("Family B: 1 attempt (Attempt 3 to Attempt 3)", prompt)
        self.assertIn("Examples (2 measured at this time limit): every one solved P1", prompt)
        self.assertIn("Not scored: 1 attempt (1 returned no usable code)", prompt)
        self.assertIn("- Attempt 2: A table of moves, too slow to build.", prompt)
        self.assertIn("Attempt 2 (improved the score and became the current best), family A: Faster.\n  Examples: solved P1 (4 moves)", prompt)
        self.assertIn("Attempt 3 (scored worse, so was rejected), family B", prompt)
        self.assertIn('2. One line starting "CONSIDERED:"', prompt)
        self.assertIn("3. The complete Python module", prompt)
        exploration = prompt[prompt.index("EXPLORATION SO FAR"):prompt.index("CURRENT BEST SOLUTION")]
        self.assertNotIn("/3 solved", exploration)  # Unshown-problem scores stay out of the map.
        self.assertIn("CURRENT BEST SOLUTION\nScore: 1/3 solved", prompt)  # The bar to beat is still given once.

    def test_without_the_map_replies_are_not_asked_for_alternatives(self):
        run = self.climb([reply(1), reply(2)])
        self.assertNotIn("CONSIDERED", self.models.prompts[1])
        self.assertEqual(run["loops"][1]["considered"], "")

    def test_a_brief_tie_shows_its_approach_and_short_difference_but_not_its_code(self):
        self.climb([reply(1, 5), reply(1, 5, note="variant", approach="Same idea."), reply(2)], brief_tie=True)
        prompt = self.models.prompts[2]
        self.assertIn("TIED SOLUTION\nAttempt 2 scored exactly the same", prompt)
        self.assertIn("Its approach: Same idea.", prompt)
        self.assertIn("Examples: solved P1 (5 moves)", prompt)
        self.assertIn("-# solved=1 moves=5 \n+# solved=1 moves=5 variant", prompt)
        self.assertNotIn("```python\n" + source(1, 5, "variant"), prompt)
        long = "".join(f"line_{i} = {i}\n" for i in range(120))
        self.climb([reply(1, 5), reply(content=f"APPROACH: Long.\n```python\n# solved=1 moves=5\n{long}def solve(v):\n    return '{{}}'\n```\n"),
                    reply(2)], brief_tie=True)
        self.assertIn("is not shown; submitting it again would not count", self.models.prompts[2])
        self.assertNotIn("line_119", self.models.prompts[2])

    def test_a_brief_tie_can_leave_out_even_a_short_difference(self):
        self.climb([reply(1, 5), reply(1, 5, note="variant", approach="Same idea."), reply(2)], brief_tie=True,
                   tie_diff_lines=0)
        prompt = self.models.prompts[2]
        self.assertIn("Its approach: Same idea.", prompt)
        self.assertIn("in 2 changed lines and is not shown; submitting it again would not count", prompt)
        self.assertNotIn("variant", prompt.split("TIED SOLUTION")[1])

    def test_stall_breaker_settings_are_checked(self):
        for bad in ({"samples": 0}, {"samples": 9}, {"trial_loops": 21}, {"trial_loops": True}, {"escalation": "yes"},
                    {"tie_diff_lines": -1}, {"tie_diff_lines": 401}, {"tie_diff_lines": 1.5}):
            with self.assertRaises(ValueError):
                self.climb([], loops=1, **bad)

    # Process options: quick check and repair, edits to the best, compact history, confirming re-runs

    def edit(self, search, replace, approach="Edited."):
        return reply(content=f"APPROACH: {approach}\n<<<<<<< SEARCH\n{search}\n=======\n{replace}\n>>>>>>> REPLACE\n")

    def test_process_options_are_off_by_default_and_change_nothing(self):
        run = self.climb([reply(1), reply(0)])
        self.assertEqual(self.engine.summary(run)["process"],
                         {"repair": False, "edit_mode": False, "compact_history": False, "confirm_margin_seconds": 0,
                          "samples": 1, "escalation": False, "escalate_temperature": False, "trial_loops": 0,
                          "exploration_map": False, "brief_tie": False, "sample_temperatures": [], "tie_diff_lines": 80})
        self.assertEqual(self.run_case.call_count, 8)  # Two benchmarks of four problems; no quick check.
        self.assertNotIn("repair", run["loops"][1])
        self.assertNotIn("SEARCH", self.models.prompts[1])

    def test_bad_process_options_are_refused(self):
        for params in ({"repair": "yes"}, {"confirm_margin_seconds": -1}, {"confirm_margin_seconds": True},
                       {"confirm_margin_seconds": 61}):
            with self.assertRaises(ValueError):
                HillClimb(self.workflow, FakeModels([]), self.base / "climbs").start(
                    {"loops": 1, "provider": "fake", "model": "m", **params})

    def test_a_solver_that_fails_the_quick_check_gets_one_repair_call(self):
        run = self.climb([reply(1), reply(0, approach="Broken."), reply(2, approach="Fixed the loop exit.")], loops=2,
                         repair=True)
        self.assertEqual(len(self.models.prompts), 3)
        repair_prompt = self.models.prompts[2]
        for text in ("QUICK CHECK RESULT", "P1: " + STATES["p1"], "solved=0", "REVIEW BEFORE REPLYING"):
            self.assertIn(text, repair_prompt)
        for absent in ("PRIOR ATTEMPTS", STATES["h1"], STATES["h2"], STATES["h3"]):
            self.assertNotIn(absent, repair_prompt)
        record = run["loops"][1]
        self.assertEqual((record["outcome"], record["repair"]["used"]), ("improved", "repaired"))
        self.assertEqual(record["approach"], "Broken.")  # The loop's own idea; the fix is recorded with the repair.
        self.assertEqual(record["repair"]["approach"], "Fixed the loop exit.")
        self.assertEqual([(c["problem"], c["verified"]) for c in record["repair"]["checked"]], [("P1", False), ("P1 at 1 s", False)])
        self.assertEqual([c["verified"] for c in record["repair"]["checked_after"]], [True, True])
        self.assertEqual(record["repair"]["failed"], ["P1"])  # Not solving the 1 s give-up run is expected.
        detail = self.engine.loop_detail(run["id"], 2)
        self.assertIn("solved=0", detail["original_code"])
        self.assertIn("solved=2", detail["code"])
        self.assertIn("QUICK CHECK", detail["repair_prompt"])
        self.assertTrue(self.engine.summary(run)["points"][1]["repaired"])
        self.assertTrue(self.workflow.versions.get(record["version_id"])["settings"]["repaired"])

    def test_code_that_passes_the_quick_check_is_scored_without_a_repair_call(self):
        run = self.climb([reply(1), reply(2)], repair=True)
        self.assertEqual(len(self.models.prompts), 2)
        self.assertEqual(run["loops"][1]["repair"], {"checked": [
            {"problem": "P1", "verified": True, "reason": "solved", "moves": 5, "seconds": 0.1},
            {"problem": "P1 at 1 s", "verified": True, "reason": "solved", "moves": 5, "seconds": 0.1, "give_up_check": True}],
            "triggered": False})

    def test_missing_a_check_problem_the_best_also_misses_is_not_a_failure(self):
        run = self.climb([reply(0), reply(0, note="fix"), reply(0, note="other")], loops=2, repair=True)
        self.assertTrue(run["loops"][0]["repair"]["triggered"])  # No best yet: any unsolved check problem counts.
        self.assertFalse(run["loops"][1]["repair"]["triggered"])
        self.assertEqual(len(self.models.prompts), 3)
        crash = lambda code, case, **kw: {**fake_case(code, case), "reason": "execution_error"} if "crash" in code else fake_case(code, case)
        self.run_case.side_effect = crash
        run = self.climb([reply(0), reply(0, note="fix2"), reply(0, note="crash"), reply(0, note="fixed")], loops=2, repair=True)
        self.assertEqual(run["loops"][1]["repair"]["failed"], ["P1", "P1 at 1 s"])  # A crash is a failure whatever the best does.
        self.assertIn("<- FAILED", self.models.prompts[3])

    def crash_when(self, test):
        """Make solvers whose code contains a marker crash, on the runs the test picks (by time limit)."""
        def run(code, case, **kw):
            limit = json.loads(case["input"])["max_time_seconds"]
            result = fake_case(code, case)
            return {**result, "verified": False, "reason": "execution_error",
                    "stderr": "UnboundLocalError: current_h"} if test(code, limit) else result
        self.run_case.side_effect = run

    def test_a_crash_only_when_giving_up_is_caught_in_about_a_second(self):
        self.crash_when(lambda code, limit: "giveup-bug" in code and limit == 1)
        run = self.climb([reply(1), reply(2, note="giveup-bug"), reply(2, approach="Defined current_h first.")],
                         loops=2, repair=True)
        repair = run["loops"][1]["repair"]
        self.assertEqual(repair["failed"], ["P1 at 1 s"])  # P1 itself was solved; only giving up crashed.
        self.assertIn("P1 with a 1 s limit", self.models.prompts[2])
        self.assertIn("UnboundLocalError", self.models.prompts[2])  # The repair call sees the error.
        self.assertEqual((repair["used"], run["loops"][1]["outcome"]), ("repaired", "improved"))

    def test_repaired_code_that_crashes_where_the_original_did_not_is_not_used(self):
        # The original fails P1 by not solving it; the "repair" solves P1 but crashes when giving up.
        self.crash_when(lambda code, limit: "crashy" in code and limit == 1)
        run = self.climb([reply(1), reply(0, note="weak"), reply(1, note="crashy")], loops=2, repair=True)
        repair = run["loops"][1]["repair"]
        self.assertEqual(repair["used"], "original")
        self.assertIn("crashed on the quick check where the original did not", repair["rejected"])
        self.assertEqual(run["loops"][1]["outcome"], "worse")  # The original was scored as usual.

    def test_code_that_still_crashes_after_repair_is_rejected_unscored(self):
        self.crash_when(lambda code, limit: "crashy" in code)
        run = self.climb([reply(1), reply(2, note="crashy"), reply(2, note="still crashy")], loops=2, repair=True)
        record = run["loops"][1]
        self.assertEqual((record["outcome"], record["decision"], record["version_id"]), ("crashed", "rejected", None))
        self.assertIn("UnboundLocalError", record["crash"])
        self.assertEqual(len(self.workflow.versions.snapshot()["versions"]), 1)  # Only loop 1 was saved.
        self.assertEqual(run["stale_loops"], 1)

    def test_code_that_cannot_load_is_repaired_and_a_failed_repair_keeps_the_original_outcome(self):
        broken = reply(content="APPROACH: Typo.\n```python\ndef solve(value:\n    return 1\n```\n")
        run = self.climb([broken, reply(1, approach="Fixed the syntax."), broken, broken], repair=True, loops=2)
        self.assertEqual(self.outcomes(run), ["first", "invalid_code"])
        self.assertIn("could not be loaded", self.models.prompts[1])
        self.assertEqual(run["loops"][0]["repair"]["used"], "repaired")
        self.assertEqual(run["loops"][1]["repair"]["used"], "original")
        self.assertIn("rejected", run["loops"][1]["repair"])

    def test_edit_mode_applies_edits_to_the_current_best(self):
        run = self.climb([reply(1, approach="Base."), self.edit("# solved=1 moves=5 ", "# solved=2 moves=5 ")], edit_mode=True)
        self.assertNotIn("<<<<<<< SEARCH", self.models.prompts[0])  # Nothing to edit yet.
        self.assertIn("<<<<<<< SEARCH", self.models.prompts[1])
        self.assertEqual(self.outcomes(run), ["first", "improved"])
        self.assertEqual(run["loops"][0]["change"], {"kind": "new"})
        self.assertEqual(run["loops"][1]["change"], {"kind": "edit", "edits": 1, "lines_changed": 2})
        self.assertEqual(run["loops"][1]["approach"], "Edited.")  # The edit blocks are not part of the approach.
        code = self.engine.loop_detail(run["id"], 2)["code"]
        self.assertTrue(code.startswith("# solved=2 moves=5 \ndef solve(value):"))

    def test_edit_mode_still_accepts_a_whole_module(self):
        run = self.climb([reply(1), reply(2)], edit_mode=True)
        self.assertEqual(run["loops"][1]["change"], {"kind": "rewrite"})
        self.assertEqual(self.outcomes(run), ["first", "improved"])

    def test_edits_that_do_not_apply_are_invalid_or_repaired(self):
        run = self.climb([reply(1), self.edit("not in the code", "x")], edit_mode=True)
        self.assertEqual(run["loops"][1]["outcome"], "invalid_code")
        self.assertIn("was not found", run["loops"][1]["reason"])
        run = self.climb([reply(1), self.edit("not in the code", "x"), reply(3, approach="Whole module.")],
                         edit_mode=True, repair=True, loops=2)
        repair_prompt = self.models.prompts[2]
        self.assertIn("THE EDITS THAT COULD NOT BE APPLIED", repair_prompt)
        self.assertIn("not in the code", repair_prompt)
        self.assertIn("CURRENT BEST SOLUTION", repair_prompt)
        self.assertEqual((run["loops"][1]["outcome"], run["loops"][1]["repair"]["used"]), ("improved", "repaired"))

    def test_apply_edits_rules(self):
        from hill_climb import apply_edits
        code = "a = 1\nb = 2  \nc = 3\n"
        self.assertEqual(apply_edits(code, [("a = 1\n", "a = 9\n"), ("b = 2\n", "b = 8\n")]), "a = 9\nb = 8\nc = 3\n")
        with self.assertRaisesRegex(ValueError, "matches 2 places"):
            apply_edits("x\nx\n", [("x\n", "y\n")])
        with self.assertRaisesRegex(ValueError, "empty"):
            apply_edits(code, [("\n", "y")])
        with self.assertRaisesRegex(ValueError, "not found"):
            apply_edits(code, [("  a = 1\n", "y\n")])  # Indentation must match.

    def test_compact_history_keeps_improvements_and_recent_attempts_in_full(self):
        replies = [reply(1, approach="KEEP-FIRST.")] + [reply(0, note=str(i), approach=f"Old-{i}. " + "x" * 200)
                                                        for i in range(10)] + [reply(1)]
        self.climb(replies, compact_history=True)
        prompt = self.models.prompts[-1]
        self.assertIn("PRIOR ATTEMPTS (11", prompt)
        self.assertIn("Shown in full: every attempt that became the current best and the last 8", prompt)
        self.assertIn("Attempt 1 (became the current best): KEEP-FIRST.", prompt)
        brief = re.search(r"Attempt 2 \(scored worse, so was rejected\): (.*)\n", prompt).group(1)
        self.assertLess(len(brief), 115)
        self.assertNotIn("Old-0. " + "x" * 200, prompt)
        self.assertIn("Old-9. " + "x" * 200, prompt)
        self.climb(replies)
        self.assertNotIn("Shown in full", self.models.prompts[-1])

    def near_limit_case(self, flaky):
        """Hidden problem h2 is solved in 29.5 s; when flaky, a second run of the same code misses it."""
        seen = {}

        def run(code, case, **kw):
            result = fake_case(code, case)
            if case["name"] == "h2" and result["verified"]:
                seen[code] = seen.get(code, 0) + 1
                if flaky and seen[code] > 1:
                    return {**result, "verified": False, "reason": "time_limit_exceeded", "elapsed_seconds": 30.0,
                            "solution_length": None}
                return {**result, "elapsed_seconds": 29.5}
            return result
        self.run_case.side_effect = run

    def test_an_improvement_close_to_the_time_limit_must_hold_on_a_second_run(self):
        self.near_limit_case(flaky=True)
        run = self.climb([reply(1), reply(2)], confirm_margin_seconds=2)
        record = run["loops"][1]
        self.assertEqual(record["outcome"], "tied")
        self.assertEqual(record["confirmation"]["near_limit"], ["h2"])
        self.assertFalse(record["confirmation"]["passed"])
        self.assertEqual((record["confirmation"]["first_score"]["solved"], record["confirmation"]["second_score"]["solved"]), (2, 1))
        self.assertEqual(record["score"]["solved"], 1)
        self.assertEqual(self.workflow.scores(self.workflow.benchmark_report(record["sha256"])["results"])["solved"], 1)
        self.assertEqual(run["best"]["loop"], 1)
        self.assertIn("re-check did not improve", record["reason"])
        self.assertFalse(self.engine.summary(run)["points"][1]["confirmed"])

    def test_a_confirmed_improvement_is_kept_and_far_from_the_limit_needs_no_rerun(self):
        self.near_limit_case(flaky=False)
        run = self.climb([reply(1), reply(2)], confirm_margin_seconds=2)
        self.assertEqual(run["loops"][1]["outcome"], "improved")
        self.assertTrue(run["loops"][1]["confirmation"]["passed"])
        self.near_limit_case(flaky=True)
        run = self.climb([reply(1), reply(2, note="b")], confirm_margin_seconds=0.2)  # 29.5 s is not within 0.2 s.
        self.assertEqual((run["loops"][1]["outcome"], run["loops"][1]["confirmation"]), ("improved", None))

    def test_a_continuation_may_change_process_options_and_records_them(self):
        run = self.climb([reply(1)])
        self.continue_run(run, [reply(0), reply(2)], loops=1, process={"repair": True})
        self.assertEqual([s["process"]["repair"] for s in run["segments"]], [False, True])
        self.assertEqual([r["process"]["repair"] for r in run["loops"]], [False, True])
        self.assertEqual(len(self.models.prompts), 3)  # Loop 2's failed check used one repair call.
        with self.assertRaises(ValueError):
            self.engine.extend({"run_id": run["id"], "loops": 1, "process": {"edit_mode": "on"}})

    def test_process_options_cannot_change_on_a_running_climb(self):
        errors = []

        def try_change():
            try:
                self.engine.extend({"run_id": self.engine.active["id"], "loops": 1, "process": {"repair": True}})
            except BlockingIOError as error:
                errors.append(error)
            return reply(1)
        self.climb([try_change])
        self.assertEqual(len(errors), 1)

    # A running climb's settings are immutable: each stretch of loops runs on one fixed set.

    def settings_of(self, run):
        return json.dumps({k: run[k] for k in ("options", "model", "segments", "loops_requested")}, sort_keys=True)

    def test_a_running_climb_refuses_any_settings_change_and_keeps_its_settings(self):
        refused = []

        def try_changes():
            before = self.settings_of(self.engine.active)
            for change in ({"process": {"edit_mode": True}}, {"process": {"compact_history": True}},
                           {"process": {"repair": True}}, {"process": {"confirm_margin_seconds": 2}},
                           {"model_settings": {"provider": "fake", "model": "other"}}):
                try:
                    self.engine.extend({"run_id": self.engine.active["id"], "loops": 1, **change})
                except BlockingIOError as error:
                    refused.append(str(error))
            refused.append(before == self.settings_of(self.engine.active))
            return reply(1)
        run = self.climb([try_changes])
        self.assertEqual(len(refused), 6)
        self.assertTrue(refused[-1])  # Nothing about the running climb changed.
        self.assertIn("settings are fixed", refused[0])
        self.assertEqual(len(run["segments"]), 1)

    def test_a_refused_continue_changes_nothing(self):
        run = self.climb([reply(1)])
        before = self.settings_of(run)
        run["status"] = "running"  # As if another reviewer were running it.
        with self.assertRaises(BlockingIOError):
            self.engine.extend({"run_id": run["id"], "loops": 3, "process": {"edit_mode": True},
                                "model_settings": {"provider": "fake", "model": "other"}})
        run["status"] = "completed"
        self.assertEqual(self.settings_of(run), before)

    def test_edits_and_compact_history_toggle_independently_per_stretch(self):
        run = self.climb([reply(1)])
        stretches = [{"edit_mode": True}, {"compact_history": True}, {"edit_mode": False}, {"compact_history": False}]
        for number, change in enumerate(stretches, 2):
            self.continue_run(run, [reply(0, note=str(number))], process=change)
        expected = [(False, False), (True, False), (True, True), (False, True), (False, False)]
        self.assertEqual([(s["process"]["edit_mode"], s["process"]["compact_history"]) for s in run["segments"]], expected)
        self.assertEqual([(r["process"]["edit_mode"], r["process"]["compact_history"]) for r in run["loops"]], expected)
        self.assertEqual(["<<<<<<< SEARCH" in p for p in self.models.prompts], [False, True, True, False, False])
        for record in run["loops"]:  # Every loop ran on exactly its stretch's settings.
            stretch = next(s for s in run["segments"] if s["first_loop"] <= record["loop"] <= s["last_loop"])
            self.assertEqual(record["process"], stretch["process"])
            self.assertEqual(record["model"], stretch["model"])

    def test_a_loop_whose_settings_differ_from_its_stretch_is_not_run(self):
        def tamper():
            self.engine.active["options"]["edit_mode"] = True  # Bypasses the API on purpose.
            return reply(1)
        run = self.climb([tamper, reply(2)])
        self.assertEqual((run["status"], len(run["loops"])), ("paused", 1))
        self.assertIn("differ from its stretch", run["pause_reason"])
        self.assertEqual(len(self.models.prompts), 1)

    def test_climbs_run_side_by_side_and_their_timed_work_never_overlaps(self):
        both_asking, timed_now, most = threading.Barrier(2, timeout=5), [0], [0]

        def meet():
            both_asking.wait()  # Both climbs are in a model call at once.
            return reply(1)

        def counted(code, case, **kwargs):
            timed_now[0] += 1
            most[0] = max(most[0], timed_now[0])
            time.sleep(0.01)
            timed_now[0] -= 1
            return fake_case(code, case, **kwargs)
        self.run_case.side_effect = counted
        self.models = FakeModels([meet, meet])
        self.engine = HillClimb(self.workflow, self.models, self.base / "climbs", retry_waits=(0, 0))
        first = self.engine.start({"loops": 1, "provider": "fake", "model": "m"})
        second = self.engine.start({"loops": 1, "provider": "fake", "model": "m"})
        self.assertEqual(self.engine.overview()["running"], [first["id"], second["id"]])
        with self.assertRaises(BlockingIOError):
            self.engine.ensure_idle()  # The reviewer's own benchmarks wait for climbs.
        with self.assertRaisesRegex(BlockingIOError, "already running"):
            self.engine.launch(self.engine.runs[first["id"]])
        for worker in list(self.engine.workers.values()):
            worker["thread"].join(10)
        runs = [self.engine.runs[first["id"]], self.engine.runs[second["id"]]]
        self.assertEqual([(r["status"], len(r["loops"])) for r in runs], [("completed", 1), ("completed", 1)])
        self.assertEqual([self.engine.line_label(r) for r in runs], ["E1.1", "E2.1"])
        self.assertEqual(most[0], 1)
        self.assertEqual(self.engine.overview()["running"], [])

    def test_timed_work_waits_for_local_model_calls_and_goes_before_new_ones(self):
        gate, stop, order = MachineGate(), threading.Event(), []
        call_open, release = threading.Event(), threading.Event()

        def model(name):
            with gate.model_call(True, stop):
                order.append(name)
                call_open.set()
                release.wait(5)

        def timed():
            with gate.timed(stop):
                order.append("timed")
        first = threading.Thread(target=model, args=("call 1",))
        first.start()
        call_open.wait(5)
        bench = threading.Thread(target=timed)
        bench.start()
        time.sleep(0.2)
        second = threading.Thread(target=model, args=("call 2",))
        second.start()
        time.sleep(0.2)
        with gate.model_call(False, stop):  # A cloud model call never waits.
            order.append("cloud")
        self.assertEqual(order, ["call 1", "cloud"])
        release.set()
        for thread in (first, bench, second):
            thread.join(5)
        self.assertEqual(order, ["call 1", "cloud", "timed", "call 2"])
        waiting = threading.Event()
        waiting.set()
        with gate.model_call(True, stop):
            with self.assertRaises(Stopped):  # A stop request ends the wait.
                with gate.timed(waiting):
                    pass


    def test_a_climb_keeps_the_time_limit_it_started_with(self):
        limits = []
        original = fake_case

        def recording(code, case, **kwargs):
            limits.append(json.loads(case["input"])["max_time_seconds"])
            return original(code, case)
        self.run_case.side_effect = recording
        run = self.climb([reply(1)], max_time_seconds=5, repair=True)
        self.assertEqual(run["conditions"]["time_limit_seconds"], 5)
        self.assertEqual(self.engine.summary(run)["time_limit_seconds"], 5)
        self.assertEqual(set(limits), {5, 1})  # Quick check and benchmark ran at 5 s; the give-up check at 1 s.
        self.assertIn("a limit of 5 seconds", self.models.prompts[0])
        self.assertIsNotNone(self.workflow.benchmark_report(run["best"]["sha256"], 5))
        self.assertIsNone(self.workflow.benchmark_report(run["best"]["sha256"], 30))
        with self.assertRaisesRegex(ValueError, "time limit is fixed"):
            self.engine.extend({"run_id": run["id"], "loops": 1, "max_time_seconds": 30})
        self.continue_run(run, [reply(2)], max_time_seconds=5)  # Naming the same limit is fine.
        self.continue_run(run, [reply(0, note="x"), reply(0, note="repaired")], loops=1)  # Fails the check: repaired.
        self.assertEqual(run["loops"][-1]["repair"]["used"], "repaired")
        self.assertIn("a limit of 5 seconds", self.models.prompts[-1])  # The repair prompt too.
        self.assertEqual(set(limits), {5, 1})
        self.assertEqual(self.outcomes(run), ["first", "improved", "worse"])

    def test_a_climb_with_no_limit_given_and_old_climbs_use_30_seconds(self):
        run = self.climb([reply(1)])
        self.assertEqual(run["conditions"]["time_limit_seconds"], 30)
        self.assertIn("a limit of 30 seconds", self.models.prompts[0])
        del run["conditions"]["time_limit_seconds"]  # A climb recorded before the option existed.
        self.assertEqual(self.engine.limit(run), 30)
        with self.assertRaisesRegex(ValueError, "5 or 30 seconds"):
            self.climb([reply(1)], max_time_seconds=10)

    def test_archiving_hides_a_climb_and_can_be_undone_without_removing_anything(self):
        run = self.climb([reply(1)])
        folder = self.base / "climbs" / run["id"]
        summary = self.engine.archive(run["id"])
        self.assertIsNotNone(summary["archived_at"])
        reloaded = HillClimb(self.workflow, self.models, self.base / "climbs")
        self.assertIsNotNone(reloaded.runs[run["id"]].get("archived_at"))  # Saved with the run.
        self.assertIsNone(self.engine.archive(run["id"], False)["archived_at"])
        self.assertTrue((folder / "loop-001" / "solver.py").exists())
        with self.assertRaises(ValueError):
            self.engine.archive(run["id"], "yes")
        self.engine.workers[run["id"]] = {"run": run}
        with self.assertRaisesRegex(BlockingIOError, "Stop .* before archiving"):
            self.engine.archive(run["id"])
        del self.engine.workers[run["id"]]

    def test_deleting_a_climb_removes_its_records_versions_and_their_results(self):
        run = self.climb([reply(0, note="broken"), reply(1)], loops=1, repair=True)
        folder = self.base / "climbs" / run["id"]
        self.assertTrue(folder.exists())
        version_id = run["loops"][0]["version_id"]
        sha = self.workflow.versions.get(version_id)["sha256"]
        self.assertTrue(any(r["candidate_sha256"] == sha for r in self.workflow.benchmarks.values()))
        self.workflow.solve(next(iter(STATES.values())), version_id=version_id)  # A head-to-head result.
        manual = self.workflow.versions.create({"title": "Manual", "code": "def solve(value):\n    return value\n"})
        result = self.engine.delete(run["id"])  # No need to archive first.
        self.assertEqual((result["deleted"], result["loops"], result["versions"], result["head_to_head_runs"]),
                         ([run["id"]], 1, 1, 1))
        self.assertGreaterEqual(result["benchmark_reports"], 1)
        self.assertFalse(folder.exists())
        self.assertNotIn(run["id"], self.engine.runs)
        self.assertEqual(self.models.deleted_logs, ["20261107-000000-abcdef"] * 2)  # The loop's call and its repair call.
        self.assertNotIn(run["id"], HillClimb(self.workflow, self.models, self.base / "climbs").runs)
        with self.assertRaisesRegex(ValueError, "Unknown candidate version"):
            self.workflow.versions.get(version_id)
        self.assertFalse((self.workflow.versions.directory / f"{version_id}.py").exists())
        self.assertFalse(any(r["candidate_sha256"] == sha for r in self.workflow.benchmarks.values()))
        self.assertEqual(self.workflow.records, [])
        self.assertEqual([v["id"] for v in self.workflow.versions.snapshot()["versions"]], [manual["id"]])
        later = self.workflow.versions.create({"title": "Later", "code": "def solve(value):\n    return 'x'\n"})
        self.assertEqual(later["number"], manual["number"] + 1)  # Numbers are never reused.
        with self.assertRaisesRegex(ValueError, "Unknown hill climbing run"):
            self.engine.delete(run["id"])

    def test_a_benchmark_report_shared_with_a_kept_version_stays(self):
        run = self.climb([reply(1)])
        code = self.workflow.versions.get(run["loops"][0]["version_id"])["code"]
        twin = self.workflow.versions.create({"title": "Same code", "code": code})
        reports = len(self.workflow.benchmarks)
        result = self.engine.delete(run["id"])
        self.assertEqual((result["versions"], result["benchmark_reports"]), (1, 0))
        self.assertEqual(len(self.workflow.benchmarks), reports)
        self.assertEqual(self.workflow.versions.get(twin["id"])["code"], code)

    def test_deleting_waits_for_a_running_benchmark(self):
        run = self.climb([reply(1)])
        self.workflow.job = {"status": "running"}
        with self.assertRaisesRegex(BlockingIOError, "running benchmark"):
            self.engine.delete(run["id"])
        self.assertIn(run["id"], self.engine.runs)
        self.workflow.job = None

    def test_versions_left_by_climbs_deleted_earlier_are_removed(self):
        run = self.climb([reply(1)])
        self.engine.runs.pop(run["id"])  # As if deleted before deletion took versions along.
        self.assertEqual(self.engine.remove_orphan_versions()["versions"], 1)
        self.assertEqual(self.workflow.versions.snapshot()["versions"], [])

    def test_moving_climbs_bundles_everything_then_removes_it(self):
        run = self.climb([reply(1)])
        version_id = run["loops"][0]["version_id"]
        self.workflow.solve(next(iter(STATES.values())), version_id=version_id)
        log = self.base / "logs" / "20261107-000000-abcdef.json"
        log.parent.mkdir()
        log.write_text("{}")
        self.models.log_files = lambda ids: [log]
        result = self.engine.move(run["id"], str(self.base / "out"))
        bundle = Path(result["moved_to"])
        self.assertEqual(bundle.parent, self.base / "out")
        with zipfile.ZipFile(bundle) as z:
            names = set(z.namelist())
            manifest = json.loads(z.read("manifest.json"))
            self.assertEqual(json.loads(z.read("versions.json"))[0]["id"], version_id)
            self.assertEqual(len(json.loads(z.read("head_to_head.json"))), 1)
            self.assertTrue(json.loads(z.read("benchmarks.json")))
        self.assertIn(f"climbs/{run['id']}/run.json", names)
        self.assertIn(f"climbs/{run['id']}/loop-001/record.json", names)
        self.assertIn(f"versions/{version_id}.py", names)
        self.assertIn("model_logs/20261107-000000-abcdef.json", names)
        self.assertEqual(manifest["counts"]["versions"], 1)
        self.assertEqual((result["deleted"], result["versions"], result["head_to_head_runs"]), ([run["id"]], 1, 1))
        self.assertNotIn(run["id"], self.engine.runs)
        self.assertEqual(self.workflow.versions.snapshot()["versions"], [])
        self.assertFalse(list((self.base / "out").glob("*.part")))

    def test_moving_refuses_without_removing_anything(self):
        first = self.climb([reply(1)])
        branch = self.climb([reply(2)], start_version_id=first["loops"][0]["version_id"])
        with self.assertRaisesRegex(ValueError, "full folder path"):
            self.engine.move(first["id"], "relative/folder")
        with self.assertRaisesRegex(ValueError, "continue the line"):
            self.engine.move(first["id"], str(self.base / "out"))
        blocked = self.base / "file"
        blocked.write_text("not a folder")
        with self.assertRaises(OSError):
            self.engine.move([first["id"], branch["id"]], str(blocked))
        self.assertEqual(set(self.engine.runs), {first["id"], branch["id"]})
        self.assertEqual(len(self.workflow.versions.snapshot()["versions"]), 2)

    def test_versions_are_marked_when_their_climb_is_archived(self):
        kept, other = self.climb([reply(1)]), self.climb([reply(1)])
        self.engine.archive(kept["id"])
        versions = [{"number": 1, "settings": {"run_id": kept["id"], "loop": 1}}, {"number": 2, "settings": {"run_id": other["id"], "loop": 1}},
                    {"number": 3, "settings": {}, "manual_number": 4}, {"number": 5}]
        self.engine.mark_versions(versions)
        self.assertEqual([v.get("climb_archived") for v in versions], [True, None, None, None])
        self.assertEqual([v["label"] for v in versions], ["E1.1.1", "E2.1.1", "M4", "v5"])

    def test_experiments_branches_and_loops_are_labelled_and_numbers_never_reused(self):
        e1 = self.climb([reply(1), reply(2)])
        self.assertEqual(self.engine.summary(e1)["line_label"], "E1.1")
        self.assertEqual(self.engine.summary(e1)["origin_text"], "from no code")
        self.assertTrue(self.workflow.versions.get(e1["loops"][1]["version_id"])["title"].startswith("E1.1.2 · "))
        # A branch from any loop is the experiment's next branch, whichever line the loop was on.
        b2 = self.climb([reply(3)], start_version_id=e1["loops"][1]["version_id"])
        b3 = self.climb([reply(3)], start_version_id=e1["loops"][0]["version_id"])
        b4 = self.climb([reply(4)], start_version_id=b2["loops"][0]["version_id"])
        self.assertEqual([(self.engine.line_label(r), r["line"]["origin"]) for r in (b2, b3, b4)],
                         [("E1.2", "from E1.1.2"), ("E1.3", "from E1.1.1"), ("E1.4", "from E1.2.1")])
        # Manual code, even edited from a climb's code, starts a new experiment.
        manual = self.workflow.versions.create({"title": "hand edit", "code": source(5),
                                                "parent_id": e1["loops"][1]["version_id"]})
        self.assertEqual(manual["manual_number"], 1)
        e2 = self.climb([reply(6)], start_version_id=manual["id"])
        self.assertEqual((self.engine.line_label(e2), e2["line"]["origin"]), ("E2.1", "from M1"))
        # Continuing adds loops to the same line.
        self.engine.models = FakeModels([reply(8)])
        self.engine.extend({"run_id": e2["id"], "loops": 1})
        self.engine.thread.join(10)
        self.assertEqual(self.engine.loop_label(e2, len(e2["loops"])), "E2.1.2")
        # Deleting the newest branch and experiment does not free their numbers.
        self.models = FakeModels([reply(7), reply(7)])
        self.engine.models = self.models
        self.engine.delete([b4["id"]])
        self.engine.delete([e2["id"]])
        again = self.engine.start({"loops": 1, "provider": "fake", "model": "m", "start_version_id": e1["loops"][0]["version_id"]})
        self.engine.thread.join(10)
        fresh = self.engine.start({"loops": 1, "provider": "fake", "model": "m"})
        self.engine.thread.join(10)
        self.assertEqual((again["line_label"], fresh["line_label"]), ("E1.5", "E3.1"))
        # A reviewer restart keeps every label.
        reloaded = HillClimb(self.workflow, self.models, self.base / "climbs")
        self.assertEqual(sorted(reloaded.line_label(r) for r in reloaded.runs.values()), ["E1.1", "E1.2", "E1.3", "E1.5", "E3.1"])

    def test_climbs_from_before_numbering_are_labelled_parents_first(self):
        first = self.climb([reply(1)])
        branch = self.climb([reply(2)], start_version_id=first["loops"][0]["version_id"])
        for run in (first, branch):
            run.pop("line")
            (self.base / "climbs" / run["id"] / "run.json").write_text(json.dumps(run))
        (self.base / "climbs" / "numbering.json").unlink()
        reloaded = HillClimb(self.workflow, self.models, self.base / "climbs")
        self.assertEqual([reloaded.line_label(reloaded.runs[r["id"]]) for r in (first, branch)], ["E1.1", "E1.2"])
        self.assertEqual(reloaded.runs[branch["id"]]["line"]["origin"], "from E1.1.1")

    def test_a_climb_others_continue_from_cannot_be_deleted_until_they_are(self):
        first = self.climb([reply(1)])
        branch = self.climb([reply(2)], start_version_id=first["loops"][0]["version_id"])
        with self.assertRaisesRegex(ValueError, "continue the line"):
            self.engine.delete(first["id"])
        self.assertTrue((self.base / "climbs" / first["id"]).exists())
        self.engine.delete(branch["id"])
        self.engine.delete(first["id"])
        self.assertEqual(self.engine.runs, {})

    def test_a_whole_line_of_climbs_is_deleted_at_once_and_several_are_archived_at_once(self):
        first = self.climb([reply(1)])
        branch = self.climb([reply(2)], start_version_id=first["loops"][0]["version_id"])
        other = self.climb([reply(1, note="other")])
        summaries = self.engine.archive([first["id"], branch["id"]])
        self.assertTrue(all(s["archived_at"] for s in summaries))
        self.assertIsNone(other.get("archived_at"))
        self.engine.archive([first["id"]], False)
        self.assertIsNone(first.get("archived_at"))
        result = self.engine.delete([first["id"], branch["id"]])  # Parent and child together.
        self.assertEqual(sorted(result["deleted"]), sorted([first["id"], branch["id"]]))
        self.assertEqual((result["loops"], list(self.engine.runs)), (2, [other["id"]]))
        for bad in ([], "", [1], None):
            with self.assertRaises(ValueError):
                self.engine.delete(bad)
        self.engine.workers[other["id"]] = {"run": other}
        with self.assertRaisesRegex(BlockingIOError, "Stop"):
            self.engine.delete([other["id"]])
        del self.engine.workers[other["id"]]
        self.assertIn(other["id"], self.engine.runs)

    def test_the_thinking_of_a_repair_call_is_kept(self):
        run = self.climb([reply(0, note="broken"), reply(1, reasoning="Thought about the fix.")], loops=1, repair=True)
        detail = self.engine.loop_detail(run["id"], 1)
        self.assertEqual(detail["repair_reasoning"], "Thought about the fix.")
        self.assertEqual(run["status"], "completed")

if __name__ == "__main__":
    unittest.main()
