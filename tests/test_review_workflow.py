import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from review_workflow import ReviewWorkflow, trace
import trusted_engine as engine

BASELINE = ROOT / "candidates/unscrambler.py"


class ReviewWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store = Path(self.temp.name) / "interactive.json"
        self.calls = []
        self.workflow = self.make()
        health = patch("review_workflow.service_health", return_value={"engine_sha256": "test-engine", "engine_version": "test"})
        health.start()
        self.addCleanup(health.stop)

    def tearDown(self):
        self.temp.cleanup()

    def forward(self, state, move):
        self.calls.append((state, move))
        return {"state": engine.apply(state, move)}

    def make(self):
        return ReviewWorkflow(forward=self.forward, base_url="http://127.0.0.1:8030",
                              api_token="public-test", store_path=self.store,
                              judge_token="private-test", candidate_path=BASELINE)

    def record(self, state):
        def fake_run(source, case, **kwargs):
            self.assertNotIn("case_histories", source)
            self.assertNotIn("private-test", source)
            payload = json.loads(case["input"])
            self.assertEqual(set(payload), {"start_state", "target_state", "max_time_seconds"})
            self.assertEqual(payload["start_state"], state)
            self.assertEqual(payload["target_state"], engine.TARGET_STATE)
            self.assertEqual(set(case), {"name", "input"})
            return {"name": case["name"], "input": case["input"], "result": None,
                    "verified": False, "reason": "no_solution", "elapsed_seconds": .1,
                    "solution_length": 0}
        with patch("review_workflow.run_case", side_effect=fake_run) as run:
            result = self.workflow.solve(state)
        self.assertEqual(run.call_count, 1)
        return result

    def test_state_only_execution_and_persisted_record(self):
        state = engine.apply(engine.TARGET_STATE, 0)
        record = self.record(state)
        self.assertEqual(self.calls, [])  # No construction is inspected before solving.
        self.assertNotIn("reviewer_history", record)
        self.assertEqual(self.make().public_records()[0]["id"], record["id"])

    def test_attach_history_after_solve_and_lazy_read(self):
        moves = [0, 3, 18, 26]
        state = engine.apply_sequence(engine.TARGET_STATE, moves)
        record = self.record(state)
        history = self.workflow.attach_history(record["id"], engine.TARGET_STATE, moves)
        self.assertEqual(len(history["states"]), 5)
        self.assertEqual(history["current_state"], state)
        self.assertEqual(self.make().history(record["id"]), history)
        public = self.workflow.public_records()[0]
        self.assertTrue(public["has_history"])
        self.assertNotIn("reviewer_history", public)

    def test_mismatched_history_rejected(self):
        record = self.record(engine.apply(engine.TARGET_STATE, 0))
        with self.assertRaises(ValueError):
            self.workflow.attach_history(record["id"], engine.TARGET_STATE, [3])
        self.assertFalse(self.workflow.public_records()[0]["has_history"])

    def test_prompt_holds_the_best_solution_and_no_function_results(self):
        result = self.workflow.prompt()
        self.assertEqual(self.calls, [])
        self.assertIn(self.workflow.candidate()["code"].rstrip(), result["prompt"])
        self.assertIn("Improve it, making whatever change you judge best", result["prompt"])
        self.assertNotIn("apply('", result["prompt"])
        self.assertEqual(result["template_sha256"], self.workflow.template_sha256())

    def test_all_twenty_case_histories_reach_the_frozen_inputs(self):
        cases = json.loads((ROOT / "fixtures" / "hidden_cases.json").read_text())
        for case in cases:
            history = self.workflow.case_history(case["name"])
            self.assertEqual(history["current_state"], json.loads(case["input"])["start_state"])
            self.assertEqual(len(history["states"]), len(history["moves"]) + 1)
        before = len(self.calls)
        self.workflow.case_history(cases[0]["name"])
        self.assertEqual(before, len(self.calls))

    def test_bad_inputs_are_rejected_before_remote_calls(self):
        for moves in ([True], [27], [0] * 10001):
            with self.assertRaises(ValueError):
                trace(self.forward, engine.TARGET_STATE, moves)
        with self.assertRaises(ValueError):
            self.workflow.solve("bad")
        with self.assertRaises(ValueError):
            self.workflow.prompt(include_examples="yes")
        self.assertEqual(self.calls, [])

    def test_concurrent_solve_rejected_without_second_candidate(self):
        self.workflow.solve_lock.acquire()
        try:
            with patch("review_workflow.run_case") as run:
                with self.assertRaises(BlockingIOError):
                    self.workflow.solve(engine.TARGET_STATE)
                run.assert_not_called()
        finally:
            self.workflow.solve_lock.release()

    def test_version_activation_pins_source_and_retry_reuses_exact_input(self):
        previous = self.record(engine.apply(engine.TARGET_STATE, 0))
        self.workflow.attach_history(previous["id"], engine.TARGET_STATE, [0])
        source = 'def solve(value):\n    return "{}"\n'
        version = self.workflow.versions.create({"title": "Trial", "code": source,
                                                "parent_id": self.workflow.candidate()["id"]})
        self.workflow.versions.activate(version["id"])
        # Changing the legacy candidate file cannot change a stored version.
        with patch("review_workflow.run_case", return_value={**previous, "verified": True,
                    "reason": "solved", "elapsed_seconds": .05}) as run:
            result = self.workflow.retry(version["id"])
        self.assertEqual(run.call_args.args[0], source)
        self.assertEqual(run.call_args.args[1]["input"], previous["input"])
        self.assertEqual(result["record"]["candidate_version_id"], version["id"])
        self.assertEqual(result["record"]["retry_of"], previous["id"])
        self.assertTrue(result["comparable"])
        self.assertNotIn("reviewer_history", result["record"])
        self.assertEqual(self.workflow.history(result["record"]["id"])["moves"], [0])
        self.assertEqual(self.make().candidate()["id"], version["id"])

    def test_a_new_registry_needs_no_code_and_journal_notes_never_reach_a_prompt(self):
        empty = ReviewWorkflow(forward=None, base_url="", api_token="", store_path=Path(self.temp.name) / "empty" / "runs.json")
        self.assertEqual(empty.versions.snapshot()["versions"], [])
        prompt = empty.prompt()["prompt"]
        self.assertIn("No earlier solution is provided", prompt)
        self.assertNotIn("CURRENT BEST SOLUTION", prompt)
        candidate = self.workflow.candidate()
        self.workflow.versions.review({"version_id": candidate["id"], "observations": "Reduce repeated calls"})
        self.assertNotIn("Reduce repeated calls", self.workflow.prompt()["prompt"])
        scratch = self.workflow.prompt(from_scratch=True)["prompt"]
        self.assertNotIn(candidate["code"], scratch)
        self.assertNotIn("PRIOR ATTEMPTS", scratch)

    def test_the_prompt_says_nothing_about_the_domain_or_about_methods(self):
        for prompt in (self.workflow.prompt()["prompt"], self.workflow.prompt(from_scratch=True)["prompt"]):
            body = prompt.replace(self.workflow.candidate()["code"].rstrip(), "")
            for word in ("cube", "rubik", "puzzle", "scrambl", "geometry", "not been tried", "known"):
                self.assertNotIn(word, body.lower())

    def test_unproven_legacy_run_not_claimed_comparable(self):
        previous = self.record(engine.TARGET_STATE)
        self.workflow.records[-1].pop("runtime_sha256")
        with patch("review_workflow.run_case", return_value=previous):
            result = self.workflow.retry(self.workflow.candidate()["id"])
        self.assertFalse(result["comparable"])

    def write_cases(self):
        cases = [{"name": name, "input": json.dumps({"start_state": engine.apply(engine.TARGET_STATE, move),
                  "target_state": engine.TARGET_STATE, "max_time_seconds": 30})} for name, move in (("one", 0), ("two", 3))]
        path = Path(self.temp.name) / "cases.json"
        path.write_text(json.dumps(cases))
        return path

    def fake_case(self, source, case, **kwargs):
        solved = case["name"] == "one"
        return {"name": case["name"], "input": case["input"], "result": None, "verified": solved,
                "reason": "solved" if solved else "time_limit_exceeded", "elapsed_seconds": .2,
                "solution_length": 7 if solved else None}

    def test_only_hidden_problems_score_and_only_practice_ones_reach_the_prompt(self):
        split = Path(self.temp.name) / "split.json"
        split.write_text(json.dumps({"practice": ["one"]}))
        cases = self.write_cases()
        workflow = ReviewWorkflow(forward=self.forward, base_url="http://127.0.0.1:8030", api_token="",
                                  store_path=self.store, cases_path=cases, split_path=split, candidate_path=BASELINE)
        candidate = workflow.candidate()
        with patch("review_workflow.run_case", side_effect=self.fake_case):
            score = workflow.run_benchmark(candidate["id"])
        # "one" is solved but only practice; "two" is the hidden set and unsolved.
        self.assertEqual(score, {"solved": 0, "cases": 1, "total_moves": 10_000,
                                 "practice": {"solved": 1, "cases": 1, "total_moves": 7}})
        summary = workflow.benchmark_summary()
        self.assertEqual((summary["practice_cases"], summary["hidden_cases"]), (["one"], ["two"]))
        practice_state, hidden_state = (json.loads(c["input"])["start_state"] for c in json.loads(cases.read_text()))
        prompt = workflow.prompt()["prompt"]
        self.assertIn(f"P1: {practice_state} -> solved in 7 moves, 0.20 s", prompt)
        self.assertIn("then by fewest total moves", prompt)
        self.assertIn("the score comes from 1 different problems", prompt)
        self.assertNotIn(hidden_state, prompt)
        self.assertIn("Score: 0/1 solved, 10000 total moves (time_limit_exceeded 1)", prompt)
        workflow.check_prompt(practice_state)
        with self.assertRaisesRegex(ValueError, "hidden problem two"):
            workflow.check_prompt(hidden_state)

    def test_benchmark_scores_unsolved_at_move_limit_and_keys_by_source(self):
        workflow = ReviewWorkflow(forward=self.forward, base_url="http://127.0.0.1:8030", api_token="",
                                  store_path=self.store, cases_path=self.write_cases(), candidate_path=BASELINE)
        candidate = workflow.candidate()
        with patch("review_workflow.run_case", side_effect=self.fake_case):
            score = workflow.run_benchmark(candidate["id"])
        self.assertEqual(score, {"solved": 1, "cases": 2, "total_moves": 7 + 10_000,
                                 "practice": {"solved": 0, "cases": 0, "total_moves": 0}})
        summary = workflow.benchmark_summary()
        report = summary["reports"][candidate["sha256"]]
        self.assertEqual((report["solved"], report["total_moves"], report["current"]), (1, 10_007, True))
        self.assertEqual(summary["cases"], ["one", "two"])
        self.assertNotIn("input", report["results"][0])  # Full records load one at a time.
        self.assertEqual(workflow.benchmark_result(candidate["sha256"], "one")["solution_length"], 7)
        reloaded = ReviewWorkflow(forward=self.forward, base_url="", api_token="", store_path=self.store,
                                  cases_path=self.write_cases())
        self.assertIn(candidate["sha256"], reloaded.benchmark_summary()["reports"])

    def test_legacy_run_imported_and_prompt_gets_aggregate_only(self):
        legacy = Path(self.temp.name) / "latest_run.json"
        candidate = self.workflow.candidate()
        results = [self.fake_case("", {"name": "secret_case_name", "input": "{}"})]
        legacy.write_text(json.dumps({"candidate_sha256": candidate["sha256"], "created_at": "2026-10-31",
                                      "case_count": 1, "verified_count": 1, "success_rate": 1.0,
                                      "total_elapsed_seconds": .2, "successful_elapsed_seconds": .2,
                                      "successful_solution_moves": 7, "eligible_for_comparison": True,
                                      "results": results}))
        workflow = ReviewWorkflow(forward=self.forward, base_url="", api_token="", store_path=self.store,
                                  legacy_run=legacy, candidate_path=BASELINE)
        self.assertIn(candidate["sha256"], workflow.benchmarks)
        prompt = workflow.prompt()["prompt"]
        self.assertIn("CURRENT BEST SOLUTION\nScore:", prompt)
        self.assertNotIn("secret_case_name", prompt)

    def test_prompt_summarises_the_lineage_and_never_a_hidden_problems_text(self):
        split = Path(self.temp.name) / "split.json"
        split.write_text(json.dumps({"practice": ["one"]}))
        workflow = ReviewWorkflow(forward=self.forward, base_url="http://127.0.0.1:8030", api_token="",
                                  store_path=self.store, cases_path=self.write_cases(), split_path=split, candidate_path=BASELINE)
        first = workflow.candidate()
        second = workflow.versions.create({"title": "Beam", "code": first["code"] + "\n# beam\n", "changes": "Beam search over states.", "parent_id": first["id"]})
        third = workflow.versions.create({"title": "Table", "code": first["code"] + "\n# table\n", "changes": "Pattern table.", "parent_id": second["id"]})
        other = workflow.versions.create({"title": "Unrelated", "code": first["code"] + "\n# other\n", "changes": "UNRELATED-LINE."})

        def noisy(source, case, **options):
            record = self.fake_case(source, case, **options)
            note = "HIDDEN-NOTE" if case["name"] == "two" else "PRACTICE-NOTE"
            record.update(stderr=note + "-STDERR", statistics_reported={"states_examined": 40, "function_calls": 12},
                          result=json.dumps({"statistics": {"diagnostics": note}}))
            return record
        with patch("review_workflow.run_case", side_effect=noisy):
            workflow.run_benchmark(second["id"])
        prompt = workflow.prompt(version_id=third["id"])["prompt"]
        self.assertIn("PRIOR ATTEMPTS (3, oldest first)", prompt)
        self.assertIn(f"Version {second['number']}: Beam search over states.\nScore: 0/1 solved, 10000 total moves", prompt)
        self.assertIn("Example problems: 1/1 solved, 7 total moves", prompt)
        self.assertIn("P1: solved in 7 moves, 0.20 s, 40 states examined, 12 function calls; diagnostics: PRACTICE-NOTE", prompt)
        self.assertIn(f"Version {third['number']}: Pattern table.", prompt)
        self.assertNotIn("UNRELATED-LINE", prompt)
        self.assertIn("APPROACH:", prompt)
        self.assertNotIn("HIDDEN-NOTE", prompt)
        self.assertNotIn("PRIOR ATTEMPTS", workflow.prompt(version_id=third["id"], include_attempts=False)["prompt"])
        self.assertNotIn("EXAMPLE PROBLEMS", workflow.prompt(version_id=third["id"], include_examples=False)["prompt"])

    def test_head_to_head_runs_each_version_on_one_scramble(self):
        state = engine.apply(engine.TARGET_STATE, 4)
        second = self.workflow.versions.create({"title": "Second", "code": 'def solve(value):\n    return "{}"\n'})
        ids = [self.workflow.candidate()["id"], second["id"]]
        with patch("review_workflow.run_case", side_effect=lambda source, case, **kw: {
                "name": "x", "input": case["input"], "result": None, "verified": False,
                "reason": "no_solution", "elapsed_seconds": .1, "solution_length": 0}):
            result = self.workflow.head_to_head(state, ids, {"start_state": engine.TARGET_STATE, "moves": [4]})
        records = self.workflow.public_records()
        self.assertEqual([r["candidate_version_id"] for r in records], ids)
        self.assertEqual({r["scramble_id"] for r in records}, {result["scramble_id"]})
        self.assertTrue(all(r["has_history"] for r in records))

    def test_only_one_background_job_at_a_time(self):
        import threading
        release, finished = threading.Event(), threading.Event()

        def task(progress):
            release.wait(5)
            progress(1)
            finished.set()
            return {"ok": True}
        self.workflow.start_job("test", "First job", 1, task)
        with self.assertRaises(BlockingIOError):
            self.workflow.start_job("test", "Second job", 1, task)
        release.set()
        finished.wait(5)
        for _ in range(50):
            if self.workflow.job_status()["status"] != "running":
                break
            threading.Event().wait(.02)
        self.assertEqual(self.workflow.job_status()["status"], "done")
        self.assertEqual(self.workflow.job_status()["result"], {"ok": True})


    def test_benchmarks_at_5_and_30_seconds_run_and_are_kept_apart(self):
        split = Path(self.temp.name) / "split.json"
        split.write_text(json.dumps({"practice": ["one"]}))
        workflow = ReviewWorkflow(forward=self.forward, base_url="http://127.0.0.1:8030", api_token="",
                                  store_path=self.store, cases_path=self.write_cases(), split_path=split,
                                  candidate_path=BASELINE)
        sha, limits = workflow.candidate()["sha256"], []

        def timed(source, case, **kwargs):
            seconds = json.loads(case["input"])["max_time_seconds"]
            limits.append(seconds)
            return {**self.fake_case(source, case), "elapsed_seconds": .3 if seconds == 5 else .2}
        with patch("review_workflow.run_case", side_effect=timed):
            workflow.run_benchmark(workflow.candidate()["id"])
            workflow.run_benchmark(workflow.candidate()["id"], seconds=5)
        self.assertEqual(limits, [30, 30, 5, 5])  # The solver is told the limit it runs under.
        self.assertEqual(set(workflow.benchmarks), {sha, sha + "@5s"})  # 30 s results keep the bare key.
        for seconds, elapsed in ((30, .2), (5, .3)):
            summary = workflow.benchmark_summary(seconds)
            self.assertEqual(summary["time_limit_seconds"], seconds)
            self.assertEqual(list(summary["reports"]), [sha])
            self.assertEqual(summary["reports"][sha]["results"][0]["elapsed_seconds"], elapsed)
            record = workflow.benchmark_result(sha, "one", seconds)
            self.assertEqual(json.loads(record["input"])["max_time_seconds"], seconds)
            self.assertEqual(workflow.benchmark_report(sha, seconds)["time_limit_seconds"], seconds)
        self.assertEqual(workflow.benchmark_summary()["time_limit_seconds"], 30)  # The server default.
        # A prompt states its limit and shows the best's practice results measured at that limit.
        fast, slow = workflow.prompt(seconds=5), workflow.prompt(seconds=30)
        self.assertIn("a limit of 5 seconds", fast["prompt"])
        self.assertIn("solved in 7 moves, 0.30 s", fast["prompt"])
        self.assertIn("a limit of 30 seconds", slow["prompt"])
        self.assertIn("solved in 7 moves, 0.20 s", slow["prompt"])
        self.assertEqual(fast["template_sha256"], slow["template_sha256"])  # Same template, filled differently.

    def test_only_5_or_30_second_limits_are_accepted(self):
        for bad in (7, 0, -5, True, "5", 5.5):
            with self.assertRaisesRegex(ValueError, "5 or 30 seconds"):
                self.workflow.time_limit(bad)
        with patch("review_workflow.run_case") as run:
            with self.assertRaises(ValueError):
                self.workflow.solve(engine.apply(engine.TARGET_STATE, 0), seconds=10)
            with self.assertRaises(ValueError):
                self.workflow.start_benchmark(self.workflow.candidate()["id"], 60)
        run.assert_not_called()
        self.assertEqual(self.workflow.time_limit(5.0), 5)

    def test_a_solve_and_a_head_to_head_use_the_chosen_limit(self):
        state = engine.apply(engine.TARGET_STATE, 0)
        seen = []
        with patch("review_workflow.run_case", side_effect=lambda source, case, **kw: seen.append(
                json.loads(case["input"])["max_time_seconds"]) or {"name": case["name"], "input": case["input"],
                "result": None, "verified": False, "reason": "no_solution", "elapsed_seconds": .1}):
            self.workflow.solve(state, seconds=5)
            self.workflow.solve(state)
            self.workflow.head_to_head(state, [self.workflow.candidate()["id"]], seconds=5)
        self.assertEqual(seen, [5, 30, 5])

    def test_close_calls_are_judged_against_the_reports_own_limit(self):
        split = Path(self.temp.name) / "split.json"
        split.write_text(json.dumps({"practice": []}))
        workflow = ReviewWorkflow(forward=self.forward, base_url="", api_token="", store_path=self.store,
                                  cases_path=self.write_cases(), split_path=split, candidate_path=BASELINE)
        result = {"name": "one", "verified": True, "elapsed_seconds": 4.2}
        self.assertEqual(workflow.near_limit({"time_limit_seconds": 5, "results": [result]}, 1), ["one"])
        self.assertEqual(workflow.near_limit({"results": [result]}, 1), [])  # An old report: 30 s.

if __name__ == "__main__":
    unittest.main()
