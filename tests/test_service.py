"""Live HTTP verification of the public client and trusted replay judge."""
import copy
import http.client
import importlib.util
import json
import secrets
import sys
import threading
import unittest
from unittest.mock import patch
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import server
import trusted_engine as engine
from judge_client import judge


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


proxy = load_module("public_proxy", ROOT / "client" / "transformations.py")
# Trusted test setup obtains generator witnesses without exposing them to clients.
previous = sys.modules.get("transformations")
sys.modules["transformations"] = engine
try:
    generator = load_module("trusted_case_generator", ROOT / "fixtures" / "generate_cases.py")
finally:
    if previous is None:
        del sys.modules["transformations"]
    else:
        sys.modules["transformations"] = previous


class ServiceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.api_token, cls.judge_token = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        cls.service = server.Service(("127.0.0.1", server.DEFAULT_PORT),
                                     api_token=cls.api_token, judge_token=cls.judge_token)
        cls.thread = threading.Thread(target=cls.service.serve_forever, daemon=True)
        cls.thread.start()
        cls.url = f"http://127.0.0.1:{server.DEFAULT_PORT}"
        proxy.configure(base_url=cls.url, token=cls.api_token, timeout_seconds=2)
        cls.cases = json.loads((ROOT / "fixtures" / "hidden_cases.json").read_text())
        generated, cls.witnesses = generator.make_cases()
        if cls.cases != generated:
            raise AssertionError("frozen hidden cases changed")

    @classmethod
    def tearDownClass(cls):
        cls.service.shutdown()
        cls.service.server_close()
        cls.thread.join(timeout=2)

    def request(self, method, path, data=None, token=None, raw=None, headers=None):
        connection = http.client.HTTPConnection("127.0.0.1", server.DEFAULT_PORT, timeout=2)
        request_headers = {"Content-Type": "application/json"}
        if token:
            request_headers["Authorization"] = "Bearer " + token
        if headers:
            request_headers.update(headers)
        body = raw if raw is not None else (json.dumps(data).encode() if data is not None else None)
        try:
            connection.request(method, path, body=body, headers=request_headers)
            response = connection.getresponse()
            return response.status, json.loads(response.read())
        finally:
            connection.close()

    @staticmethod
    def successful_result(witness):
        return json.dumps({"solved": True, "solution": witness["solution"],
                           "statistics": {"states_examined": 10, "function_calls": 20}})

    def test_health_and_no_file_or_source_routes(self):
        status, payload = self.request("GET", "/health")
        self.assertEqual(status, 200)
        self.assertEqual(payload["move_count"], 27)
        self.assertEqual(payload["engine_version"], engine.ENGINE_VERSION)
        self.assertEqual(payload["engine_sha256"], server.ENGINE_SHA256)
        for path in ("/", "/server.py", "/trusted_engine.py", "/../trusted_engine.py",
                     "/hidden_cases.json", "/v1/permutations", "/v1/source"):
            self.assertEqual(self.request("GET", path)[0], 404)
        source = (ROOT / "client" / "transformations.py").read_text()
        self.assertNotIn("PERMUTATIONS", source)
        self.assertNotIn("trusted_engine", source)
        self.assertNotIn("start_state", source)

    def test_every_move_and_named_wrapper_on_all_hidden_states(self):
        for case in self.cases:
            state = json.loads(case["input"])["start_state"]
            for move in range(engine.MOVE_COUNT):
                with self.subTest(case=case["name"], move=move):
                    actual = proxy.apply(state, move)
                    self.assertEqual(actual, engine.apply(state, move))
                    self.assertEqual(proxy.apply(actual, engine.inverse_id(move)), state)
                    self.assertEqual(getattr(proxy, f"F{move}")(state), actual)

    def test_named_http_requests(self):
        for move in range(engine.MOVE_COUNT):
            status, payload = self.request("POST", "/v1/transform",
                                           {"state": engine.TARGET_STATE, "function": f"F{move}"},
                                           token=self.api_token)
            self.assertEqual(status, 200)
            self.assertEqual(payload, {"state": engine.apply(engine.TARGET_STATE, move)})
        self.assertEqual(proxy.transform(engine.TARGET_STATE, "F7"), engine.F7(engine.TARGET_STATE))

    def test_all_twenty_solutions_replayed_by_service(self):
        for case, witness in zip(self.cases, self.witnesses):
            with self.subTest(case=case["name"]):
                # Execute the witness through only the public HTTP client.
                state = json.loads(case["input"])["start_state"]
                for move in witness["solution"]:
                    state = proxy.apply(state, move)
                self.assertEqual(state, engine.TARGET_STATE)
                verdict = judge(case["input"], self.successful_result(witness), 0.5,
                                base_url=self.url, judge_token=self.judge_token)
                self.assertTrue(verdict["verified"])
                self.assertEqual(verdict["correctness_score"], 1)
                self.assertEqual(verdict["solution_length"], witness["depth"])
                self.assertEqual(verdict["statistics_reported"]["function_calls"], 20)

    def test_authentication_is_separate_for_transform_and_judge(self):
        transform = {"state": engine.TARGET_STATE, "function_id": 0}
        submission = {"value": self.cases[0]["input"],
                      "result": self.successful_result(self.witnesses[0]), "elapsed_seconds": 1}
        for token in (None, "incorrect", self.judge_token):
            self.assertEqual(self.request("POST", "/v1/transform", transform, token=token)[0], 401)
        for token in (None, "incorrect", self.api_token):
            self.assertEqual(self.request("POST", "/v1/judge", submission, token=token)[0], 401)

    def test_malformed_transform_requests_have_sanitized_errors(self):
        valid = {"state": engine.TARGET_STATE, "function_id": 0}
        bad_requests = [[], {}, {**valid, "extra": 1}, {**valid, "function": "F0"}]
        bad_requests += [{**valid, "function_id": i} for i in (-1, 27, True, 1.0, "F0")]
        bad_requests += [{**valid, "state": s} for s in ("", "A" * 54, None)]
        bad_requests += [{"state": engine.TARGET_STATE, "function": f}
                         for f in ("F27", "F00", "F-1", "f0", "__import__", 0)]
        for data in bad_requests:
            status, payload = self.request("POST", "/v1/transform", data, token=self.api_token)
            self.assertEqual(status, 400)
            self.assertNotIn("Traceback", json.dumps(payload))
            self.assertNotIn(str(ROOT), json.dumps(payload))
        for raw in (b"not JSON", b"\xff", b'{"state":null,"state":null,"function_id":0}',
                    b'{"state":NaN,"function_id":0}'):
            self.assertEqual(self.request("POST", "/v1/transform", raw=raw,
                                          token=self.api_token)[0], 400)
        self.assertEqual(self.request("POST", "/v1/transform", raw=b"{}",
                                      token=self.api_token, headers={"Content-Type": "text/plain"})[0], 415)
        # Verify early header rejection without racing a large socket upload.
        self.assertEqual(self.request("POST", "/v1/transform", raw=b"",
                                      token=self.api_token,
                                      headers={"Content-Length": str(server.MAX_BODY_BYTES + 1)})[0], 413)

    def test_judge_protocol_failures_and_wrong_solutions(self):
        case, witness = self.cases[0], self.witnesses[0]
        valid_output = json.loads(self.successful_result(witness))
        for update in ({"solved": 1}, {"solution": [True]}, {"solution": [27]},
                       {"solution": "F0"}, {"statistics": {}},
                       {"statistics": {"states_examined": -1, "function_calls": 0}},
                       {"statistics": {"states_examined": True, "function_calls": 0}},
                       {"solved": False}):
            output = {**copy.deepcopy(valid_output), **update}
            verdict = judge(case["input"], json.dumps(output), 1, base_url=self.url,
                            judge_token=self.judge_token)
            self.assertFalse(verdict["valid_output"])
            self.assertEqual(verdict["correctness_score"], 0)
        for result in ("not JSON", "null", "[]", '{"solved":true,"solution":[]}'):
            verdict = judge(case["input"], result, 1, base_url=self.url, judge_token=self.judge_token)
            self.assertFalse(verdict["valid_output"])
        valid_output["solution"] = []
        verdict = judge(case["input"], json.dumps(valid_output), 1, base_url=self.url,
                        judge_token=self.judge_token)
        self.assertEqual(verdict["reason"], "target_not_reached")
        self.assertFalse(verdict["verified"])
        valid_output["solved"] = False
        verdict = judge(case["input"], json.dumps(valid_output), 1, base_url=self.url,
                        judge_token=self.judge_token)
        self.assertTrue(verdict["valid_output"])
        self.assertEqual(verdict["reason"], "no_solution")

    def test_time_limit_and_already_solved(self):
        value = json.dumps({"start_state": engine.TARGET_STATE, "target_state": engine.TARGET_STATE,
                            "max_time_seconds": 30})
        output = json.dumps({"solved": True, "solution": [],
                             "statistics": {"states_examined": 0, "function_calls": 0}}, indent=4)
        for elapsed, verified in ((0, True), (30, True), (30.01, False)):
            verdict = judge(value, output, elapsed, base_url=self.url, judge_token=self.judge_token)
            self.assertEqual(verdict["verified"], verified)
            self.assertEqual(verdict["within_time_limit"], verified)
        for elapsed in (-1, True, "30", None):
            self.assertEqual(self.request("POST", "/v1/judge",
                                          {"value": value, "result": output, "elapsed_seconds": elapsed},
                                          token=self.judge_token)[0], 400)

    def test_client_errors_and_connection_failure(self):
        for state, move in (("bad", 0), (engine.TARGET_STATE, True), (engine.TARGET_STATE, 27)):
            with self.assertRaises((ValueError, TypeError)):
                proxy.apply(state, move)
        proxy.configure(token="incorrect")
        try:
            with self.assertRaisesRegex(RuntimeError, "HTTP 401"):
                proxy.F0(engine.TARGET_STATE)
        finally:
            proxy.configure(token=self.api_token)
        with patch.object(proxy._OPENER, "open", side_effect=TimeoutError):
            with self.assertRaisesRegex(RuntimeError, "unavailable or timed out"):
                proxy.F0(engine.TARGET_STATE)

    def test_exact_packaged_starter_module(self):
        package = json.loads((ROOT / "fixtures" / "starter_files_black_box.json").read_text())
        self.assertEqual(set(package), {"transformations.py"})
        self.assertEqual(package["transformations.py"], (ROOT / "client" / "transformations.py").read_text())
        namespace = {"__name__": "packaged_client"}
        exec(compile(package["transformations.py"], "transformations.py", "exec"), namespace)
        namespace["configure"](base_url=self.url, token=self.api_token)
        self.assertEqual(namespace["F7"](engine.TARGET_STATE), engine.F7(engine.TARGET_STATE))

    def test_local_mode_without_move_token(self):
        self.service.api_token = ""
        try:
            status, payload = self.request("POST", "/v1/transform",
                                           {"state": engine.TARGET_STATE, "function": "F0"})
            self.assertEqual(status, 200)
            self.assertEqual(payload["state"], engine.F0(engine.TARGET_STATE))
            self.assertEqual(self.request("POST", "/v1/judge", {})[0], 401)
        finally:
            self.service.api_token = self.api_token

    def test_judge_accepts_all_nine_middle_slice_solutions(self):
        for move in range(18,27):
            start=proxy.apply(engine.TARGET_STATE,move)
            value=json.dumps({"start_state":start,"target_state":engine.TARGET_STATE,"max_time_seconds":30})
            result=json.dumps({"solved":True,"solution":[engine.inverse_id(move)],
                               "statistics":{"states_examined":1,"function_calls":1}})
            verdict=judge(value,result,0.1,base_url=self.url,judge_token=self.judge_token)
            self.assertTrue(verdict["verified"],(move,verdict))
            self.assertEqual(verdict["solution_length"],1)


if __name__ == "__main__":
    unittest.main()
