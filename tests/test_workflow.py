import http.client
import json
from pathlib import Path
import secrets
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import evaluate
import review_server
import server
import trusted_engine as engine


class WorkflowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.token = secrets.token_urlsafe(32)
        cls.api_token = secrets.token_urlsafe(32)
        cls.backend = server.Service(("127.0.0.1", 8030), judge_token=cls.token, api_token=cls.api_token)
        cls.backend_thread = threading.Thread(target=cls.backend.serve_forever, daemon=True)
        cls.backend_thread.start()
        cls.temp = tempfile.TemporaryDirectory()
        cls.run_file = Path(cls.temp.name) / "run.json"
        cls.reviewer = review_server.Reviewer(("127.0.0.1", 3071), api_token=cls.api_token,
                                              run_file=cls.run_file, judge_token=cls.token,
                                              candidate_path=ROOT / "candidates/unscrambler.py")
        cls.review_thread = threading.Thread(target=cls.reviewer.serve_forever, daemon=True)
        cls.review_thread.start()
        cls.hidden = json.loads((ROOT / "fixtures" / "hidden_cases.json").read_text())

    @classmethod
    def tearDownClass(cls):
        cls.reviewer.shutdown(); cls.reviewer.server_close(); cls.review_thread.join(timeout=2)
        cls.backend.shutdown(); cls.backend.server_close(); cls.backend_thread.join(timeout=2)
        cls.temp.cleanup()

    def case(self):
        return {"name": "solved", "input": json.dumps({"start_state": engine.TARGET_STATE,
                "target_state": engine.TARGET_STATE, "max_time_seconds": 30})}

    def run_source(self, source, case=None, budget=2):
        return evaluate.run_case(source, case or self.case(), base_url="http://127.0.0.1:8030",
                                 api_token=self.api_token, judge_token=self.token, budget_cap=budget)

    def request(self, method, path, data=None, origin=None):
        conn = http.client.HTTPConnection("127.0.0.1", 3071, timeout=5)
        headers = {"Content-Type": "application/json"}
        if origin:
            headers["Origin"] = origin
        try:
            conn.request(method, path, body=json.dumps(data).encode() if data is not None else None,
                         headers=headers)
            response = conn.getresponse()
            return response.status, response.read(), response.getheader("Content-Type")
        finally:
            conn.close()

    def test_real_candidate_process_finds_shallow_solution(self):
        source = (ROOT / "examples" / "bounded_search.py").read_text()
        for case in (self.case(), self.hidden[0]):
            record = self.run_source(source, case)
            self.assertTrue(record["verified"], record)
            self.assertEqual(record["correctness_score"], 1)

    def test_admin_save_activate_retry_review_and_download_real_python(self):
        original = self.reviewer.workflow.candidate()
        previous = self.reviewer.workflow.solve(engine.TARGET_STATE)
        source = '''import json
def solve(value: str) -> str:
    data = json.loads(value)
    assert set(data) == {"start_state", "target_state", "max_time_seconds"}
    return json.dumps({"solved": data["start_state"] == data["target_state"], "solution": [],
                       "statistics": {"states_examined": 1, "function_calls": 0}})
'''
        try:
            status, body, _ = self.request("POST", "/api/candidate-save", {"title": "Contract test",
                 "code": source, "parent_id": original["id"], "model": "manual", "settings": {"seed": 1}})
            self.assertEqual(status, 200, body)
            version = json.loads(body)
            self.assertEqual(self.reviewer.workflow.candidate()["id"], original["id"])
            self.assertEqual(self.request("POST", "/api/candidate-activate", {"version_id": version["id"]})[0], 200)
            status, body, _ = self.request("POST", "/api/candidate-retry", {"version_id": version["id"]})
            self.assertEqual(status, 200, body)
            comparison = json.loads(body)
            self.assertTrue(comparison["record"]["verified"], comparison)
            self.assertTrue(comparison["comparable"])
            self.assertEqual(comparison["record"]["candidate_version_id"], version["id"])
            self.assertEqual(comparison["record"]["input"], previous["input"])
            self.assertEqual(self.request("GET", "/api/candidate-download/" + version["id"])[1].decode(), source)
            self.assertEqual(self.request("GET", "/api/candidate-download/../../server.py")[0], 404)
            self.assertEqual(self.request("POST", "/api/candidate-save", {"title": "bad", "code": "bad syntax!"})[0], 400)
            status, body, _ = self.request("POST", "/api/candidate-review", {"version_id": version["id"],
                                                   "observations": "Verified solved target; general solving untested"})
            self.assertEqual(status, 200, body)
            status, body, _ = self.request("GET", "/api/admin")
            data = json.loads(body)
            self.assertEqual(data["active_id"], version["id"])
            self.assertEqual(data["journal"][-1]["kind"], "review")
            self.assertEqual(data["latest_comparison"]["record"]["id"], comparison["record"]["id"])
            self.assertNotIn(self.token, body.decode())
        finally:
            self.reviewer.workflow.versions.activate(original["id"])

    def test_deadline_kills_hanging_process(self):
        record = self.run_source("def solve(value):\n    while True: pass\n", budget=0.15)
        self.assertTrue(record["timed_out"])
        self.assertLess(record["elapsed_seconds"], 1)
        self.assertEqual(record["reason"], "time_limit_exceeded")

    def test_crash_and_wrong_return_type(self):
        for source in ('def solve(value):\n    raise ValueError("candidate failed")\n',
                       'def solve(value):\n    return {}\n'):
            record = self.run_source(source)
            self.assertFalse(record["verified"])
            self.assertEqual(record["reason"], "execution_error")

    def test_candidate_gets_only_public_environment_and_files(self):
        source = '''import json, os
def solve(value):
    assert "ALGORITHM54_JUDGE_TOKEN" not in os.environ
    assert "trusted_engine.py" not in os.listdir(".")
    assert "hidden_cases.json" not in os.listdir(".")
    assert "name" not in json.loads(value)
    print("debug output is kept away from the result protocol")
    return json.dumps({"solved": True, "solution": [], "statistics": {"states_examined": 0, "function_calls": 0}})
'''
        record = self.run_source(source)
        self.assertTrue(record["verified"], record)
        self.assertIn("debug output", record["stderr"])

    def test_saved_evidence_is_replayable_and_hashed(self):
        source = ROOT / "examples" / "bounded_search.py"
        cases_file = Path(self.temp.name) / "cases.json"
        cases_file.write_text(json.dumps([self.case(), self.hidden[0]]))
        report = evaluate.evaluate(source, cases_file, self.run_file, judge_token=self.token,
                                   api_token=self.api_token, budget_cap=2)
        self.assertEqual(report["verified_count"], 2)
        self.assertTrue(report["eligible_for_comparison"])
        self.assertEqual(report["engine_sha256"], server.ENGINE_SHA256)
        self.assertEqual(json.loads(self.run_file.read_text()), report)
        status, data, _ = self.request("GET", "/api/bootstrap")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(data)["run"]["verified_count"], 2)

    def test_reviewer_assets_and_no_source_routes(self):
        for path, content_type in (("/", "text/html"), ("/app.js", "text/javascript"), ("/admin.js", "text/javascript"),
                                   ("/cube-geometry.js", "text/javascript"),
                                   ("/styles.css", "text/css"), ("/favicon.svg", "image/svg+xml")):
            status, body, actual_type = self.request("GET", path)
            self.assertEqual(status, 200)
            self.assertTrue(actual_type.startswith(content_type))
            self.assertTrue(body)
        for path in ("/trusted_engine.py", "/.runtime/judge-token", "/../server.py"):
            self.assertEqual(self.request("GET", path)[0], 404)
        status, body, _ = self.request("GET", "/api/bootstrap")
        data = json.loads(body)
        self.assertEqual(len(data["cases"]), 20)
        self.assertNotIn(self.token, body.decode())
        self.assertNotIn(self.api_token, body.decode())

    def test_prompt_download_returns_only_the_generated_text(self):
        status, body, _ = self.request("POST", "/api/improvement-prompt", {"from_scratch": True})
        self.assertEqual(status, 200)
        prompt = json.loads(body)
        connection = http.client.HTTPConnection("127.0.0.1", 3071, timeout=5)
        try:
            connection.request("GET", prompt["download_url"])
            response = connection.getresponse()
            self.assertEqual(response.status, 200)
            self.assertIn("attachment", response.getheader("Content-Disposition"))
            self.assertEqual(response.read().decode(), prompt["prompt"])
        finally:
            connection.close()
        self.assertEqual(self.request("GET", "/api/prompt-download/../judge-token")[0], 404)

    def test_reviewer_moves_and_replay_use_private_service(self):
        status, body, _ = self.request("POST", "/api/transform",
                                       {"state": engine.TARGET_STATE, "function_id": 0})
        changed = json.loads(body)["state"]
        self.assertEqual(status, 200)
        self.assertEqual(changed, engine.F0(engine.TARGET_STATE))
        status, body, _ = self.request("POST", "/api/replay",
                                       {"start_state": changed, "solution": [2]})
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["states"], [changed, engine.TARGET_STATE])
        self.assertEqual(self.request("POST", "/api/replay",
                                      {"start_state": "bad", "solution": []})[0], 400)
        self.assertEqual(self.request("POST", "/api/transform",
                                      {"state": engine.TARGET_STATE, "function_id": 0},
                                      origin="https://example.invalid")[0], 403)

    def test_reviewer_replays_solutions_longer_than_200_moves(self):
        moves = [0, 2] * 125
        status, body, _ = self.request("POST", "/api/replay",
                         {"start_state": engine.TARGET_STATE, "solution": moves})
        self.assertEqual(status, 200)
        states = json.loads(body)["states"]
        self.assertEqual(len(states), 251)
        self.assertEqual(states[-1], engine.TARGET_STATE)

    def test_reviewer_accepts_judge_limit_and_rejects_bad_moves_before_replay(self):
        with patch.object(self.reviewer, "forward", side_effect=lambda state, move:
                          {"state": engine.apply(state, move)}) as forward:
            status, body, _ = self.request("POST", "/api/replay",
                         {"start_state": engine.TARGET_STATE, "solution": [0, 2] * 5000})
            self.assertEqual(status, 200)
            self.assertEqual(len(json.loads(body)["states"]), 10001)
            self.assertEqual(json.loads(body)["states"][-1], engine.TARGET_STATE)
            self.assertEqual(forward.call_count, 10000)
            forward.reset_mock()
            for moves in ([0] * 10001, [0, 27], [0, True], [0, "1"], [0, -1]):
                self.assertEqual(self.request("POST", "/api/replay",
                            {"start_state": engine.TARGET_STATE, "solution": moves})[0], 400)
            forward.assert_not_called()

    def test_state_only_unscramble_and_saved_construction_history(self):
        state = engine.apply(engine.TARGET_STATE, 0)
        self.assertEqual(self.request("POST", "/api/unscramble",
                    {"state": state, "moves": [0]})[0], 400)
        status, body, _ = self.request("POST", "/api/unscramble", {"state": state})
        self.assertEqual(status, 200, body)
        record = json.loads(body)
        self.assertTrue(record["verified"], record)
        self.assertNotIn("reviewer_history", record)
        self.assertEqual(set(json.loads(record["input"])),
                         {"start_state", "target_state", "max_time_seconds"})
        status, body, _ = self.request("POST", "/api/record-history",
                    {"record_id": record["id"], "start_state": engine.TARGET_STATE, "moves": [0]})
        self.assertEqual(status, 200, body)
        self.assertEqual(json.loads(body)["states"], [engine.TARGET_STATE, state])
        status, body, _ = self.request("GET", "/api/bootstrap")
        saved = next(r for r in json.loads(body)["interactive_runs"] if r["id"] == record["id"])
        self.assertTrue(saved["has_history"])
        self.assertNotIn("reviewer_history", saved)

    def test_hill_climb_routes(self):
        status, body, _ = self.request("GET", "/api/climbs")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["active"], None)
        self.assertEqual(self.request("GET", "/climb.js")[0], 200)
        self.assertEqual(self.request("GET", "/api/climb/../../etc")[0], 404)
        self.assertEqual(self.request("GET", "/api/climb/20260101-000000-abcdef")[0], 404)
        self.assertEqual(self.request("POST", "/api/climb-start", {"loops": 0, "provider": "ollama", "model": "m"})[0], 400)
        # A climb counts as running while it has a worker; `active` is derived from the workers.
        climbs = self.reviewer.climbs
        climbs.workers["busy"] = {"run": {"id": "busy"}}
        try:
            self.assertEqual(climbs.active, {"id": "busy"})
            self.assertEqual(self.request("POST", "/api/benchmark-start", {"version_id": "x"})[0], 409)
        finally:
            climbs.workers.pop("busy", None)
        self.assertIsNone(climbs.active)

    def test_reviewer_case_trace_and_generation_prompt(self):
        status, body, _ = self.request("POST", "/api/case-history", {"name": self.hidden[0]["name"]})
        self.assertEqual(status, 200, body)
        self.assertEqual(json.loads(body)["current_state"], json.loads(self.hidden[0]["input"])["start_state"])
        status, body, _ = self.request("POST", "/api/improvement-prompt", {"include_attempts": False})
        self.assertEqual(status, 200, body)
        prompt = json.loads(body)
        self.assertIn("CURRENT BEST SOLUTION", prompt["prompt"])
        self.assertNotIn("PRIOR ATTEMPTS", prompt["prompt"])
        self.assertNotIn(self.token, body.decode())
        self.assertNotIn(self.api_token, body.decode())


if __name__ == "__main__":
    unittest.main()
