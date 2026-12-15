import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from model_client import ModelRuns, extract_approach, extract_code, load_env
from review_workflow import ReviewWorkflow
import trusted_engine as engine


class FakeModel(BaseHTTPRequestHandler):
    """An OpenAI v1 endpoint that streams a fixed reply, or stalls when asked to."""
    received = []

    def log_message(self, *args):
        pass

    def do_GET(self):
        FakeModel.received.append({"path": self.path, "headers": dict(self.headers)})
        if self.path.startswith("/moved"):
            self.send_response(302)
            self.send_header("Location", f"http://localhost:{self.server.server_port}/elsewhere")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        body = json.dumps({"data": [{"id": "b-model"}, {"id": "a-model"}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        FakeModel.received.append({"headers": dict(self.headers), "body": body})
        if self.path.startswith("/moved"):
            self.send_response(302)
            self.send_header("Location", f"http://localhost:{self.server.server_port}/elsewhere")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if body["model"] == "broken-error":  # Promises an error body, then drops the connection.
            self.send_response(500)
            self.send_header("Content-Length", "5000")
            self.end_headers()
            self.wfile.write(b"x")
            return
        if body["model"] == "stalled-error":  # Promises an error body, then goes quiet.
            self.send_response(500)
            self.send_header("Content-Length", "5000")
            self.end_headers()
            self.wfile.flush()
            time.sleep(8)
            return
        if body["model"] == "missing":
            reply = json.dumps({"error": {"message": "model 'missing' not found"}}).encode()
            self.send_response(404)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(reply)))
            self.end_headers()
            self.wfile.write(reply)
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        if body["model"] == "overthinker":  # Thinks until cut off; with thinking off it replies at once.
            if body.get("chat_template_kwargs", {}).get("enable_thinking") is False:
                pieces = [{"delta": {"content": "APPROACH: From my notes.\n```python\ndef solve(value):\n    return 2\n```\n"}},
                          {"delta": {}, "finish_reason": "stop"}]
                usage = {"prompt_tokens": 5000, "completion_tokens": 30, "total_tokens": 5030,
                         "completion_tokens_details": {"reasoning_tokens": 0}, "tokens_per_second": 50.0}
            else:
                pieces = [{"delta": {"reasoning": "Option A, "}}, {"delta": {"reasoning": "or maybe option B"}},
                          {"delta": {}, "finish_reason": "length"}]
                usage = {"prompt_tokens": 100, "completion_tokens": body["max_tokens"], "total_tokens": 100 + body["max_tokens"],
                         "completion_tokens_details": {"reasoning_tokens": body["max_tokens"]}, "tokens_per_second": 70.0}
            for piece in pieces:
                self.wfile.write(f"data: {json.dumps({'choices': [piece]})}\n\n".encode())
            self.wfile.write(f"data: {json.dumps({'choices': [], 'usage': usage})}\n\ndata: [DONE]\n\n".encode())
            return
        if body["model"] == "cut-off":
            self.wfile.write(b'data: {"choices":[{"delta":{"content":"partial"}}]}\n\n')
            return
        if body["model"] == "slow":
            self.wfile.write(b'data: {"choices":[{"delta":{"content":"partial"}}]}\n\n')
            self.wfile.flush()
            time.sleep(5)
            return
        pieces = [{"delta": {"reasoning": "Consider BFS. "}}, {"delta": {"content": "Here:\n```python\n"}},
                  {"delta": {"content": "def solve(value):\n    return value\n```\n"}},
                  {"delta": {}, "finish_reason": "stop"}]
        self.wfile.write(b": keep-alive\n\n")
        for piece in pieces:
            self.wfile.write(f"data: {json.dumps({'choices': [piece]})}\n\n".encode())
        self.wfile.write(b'data: {"choices":[],"usage":{"completion_tokens":21}}\n\ndata: [DONE]\n\n')


class ModelClientTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), FakeModel)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.url = f"http://127.0.0.1:{self.server.server_port}/v1"
        self.env = Path(self.temp.name) / ".env"
        self.env.write_text(f"LLM_BASE_URL={self.url}\nLLM_API_KEY='secret-key'\nOLLAMA_BASE_URL={self.url}\n")
        self.logs = Path(self.temp.name) / "llm_logs"
        self.runs = ModelRuns(env_path=self.env, log_dir=self.logs)
        FakeModel.received = []
        environ = patch.dict(os.environ, {}, clear=False)
        environ.start()
        self.addCleanup(environ.stop)
        for name in ("LLM_BASE_URL", "LLM_API_KEY", "OLLAMA_BASE_URL", "OLLAMA_API_KEY", "OPENROUTER_API_KEY"):
            os.environ.pop(name, None)

    def wait(self):
        for _ in range(200):
            run = self.runs.status()
            if run["status"] != "running":
                return run
            time.sleep(0.02)
        self.fail("model call did not finish")

    def test_streams_reply_extracts_code_and_logs_both_directions(self):
        self.runs.start({"provider": "custom", "model": "m1", "prompt": "Improve this.", "thinking": "off",
                         "temperature": 0.2, "max_tokens": 900})
        run = self.wait()
        self.assertEqual(run["status"], "done")
        self.assertEqual(run["code"], "def solve(value):\n    return value\n")
        self.assertEqual(run["reasoning"], "Consider BFS. ")
        self.assertEqual(run["usage"], {"completion_tokens": 21})
        self.assertEqual(run["finish_reason"], "stop")
        sent = FakeModel.received[0]
        self.assertEqual(sent["headers"]["Authorization"], "Bearer secret-key")
        self.assertEqual(sent["body"]["reasoning_effort"], "none")
        self.assertEqual(sent["body"]["chat_template_kwargs"], {"enable_thinking": False})
        self.assertEqual(sent["body"]["messages"][-1], {"role": "user", "content": "Improve this."})
        self.assertEqual((sent["body"]["temperature"], sent["body"]["max_tokens"]), (0.2, 900))
        log = self.runs.log(run["id"])
        self.assertEqual(log["request"]["body"], sent["body"])
        self.assertEqual(log["request"]["headers"]["Authorization"], "Bearer [redacted]")
        self.assertNotIn("secret-key", (self.logs / f"{run['id']}.json").read_text())
        self.assertIn(": keep-alive", log["response"]["raw"])
        self.assertIn("data: [DONE]", log["response"]["raw"])
        self.assertEqual(log["outcome"], "done")
        self.assertEqual(self.runs.logs()["logs"][0]["completion_tokens"], 21)

    def test_a_redirect_is_refused_and_the_key_is_not_sent_on(self):
        self.env.write_text(f"LLM_BASE_URL={self.url.replace('/v1', '/moved')}\nLLM_API_KEY=secret-key\n")
        with self.assertRaisesRegex(ValueError, "Redirects are not followed"):
            self.runs.models("custom")
        self.runs.start({"provider": "custom", "model": "m1", "prompt": "Improve this."})
        run = self.wait()
        self.assertEqual(run["status"], "failed")
        self.assertIn("Redirects are not followed", run["error"])
        self.assertNotIn("/elsewhere", [r.get("path") for r in FakeModel.received])

    def test_an_error_reply_that_drops_or_stalls_still_ends_the_call(self):
        self.runs.start({"provider": "custom", "model": "broken-error", "prompt": "Improve this."})
        run = self.wait()
        self.assertEqual(run["status"], "failed")
        self.assertIn("HTTP 500", run["error"])
        run = self.runs.begin({"provider": "custom", "model": "stalled-error", "prompt": "Improve this.", "timeout_seconds": 5})
        deadline = time.monotonic() + 7.5
        while run["status"] == "running" and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertEqual(run["status"], "failed")

    def test_a_reply_cut_off_by_the_connection_fails_instead_of_counting_as_done(self):
        self.runs.start({"provider": "custom", "model": "cut-off", "prompt": "Improve this."})
        run = self.wait()
        self.assertEqual((run["status"], run["content"]), ("failed", "partial"))
        self.assertIn("before the reply was finished", run["error"])

    def test_thinking_budget_cuts_the_first_pass_and_asks_for_the_reply_with_thinking_off(self):
        self.runs.start({"provider": "custom", "model": "overthinker", "prompt": "Improve this.", "thinking": "on",
                         "max_tokens": 10_000, "thinking_budget": 6_000})
        run = self.wait()
        self.assertEqual(run["status"], "done")
        first, second = [r["body"] for r in FakeModel.received]
        self.assertEqual(first["max_tokens"], 6_000)
        self.assertEqual(first["chat_template_kwargs"], {"enable_thinking": True})
        self.assertEqual(second["max_tokens"], 4_000)  # The rest of max_tokens.
        self.assertEqual((second["reasoning_effort"], second["chat_template_kwargs"]), ("none", {"enable_thinking": False}))
        self.assertEqual(second["messages"][:2], first["messages"])
        self.assertEqual(second["messages"][2]["role"], "assistant")
        self.assertIn("Option A, or maybe option B", second["messages"][2]["content"])
        self.assertNotIn("cut off before it was finished", second["messages"][2]["content"])
        self.assertIn("thinking budget is used up", second["messages"][3]["content"])
        self.assertEqual(run["code"], "def solve(value):\n    return 2\n")
        self.assertEqual(run["approach"], "From my notes.")
        self.assertEqual(run["reasoning"], "Option A, or maybe option B")
        self.assertEqual(run["finish_reason"], "stop")
        self.assertEqual(run["usage"]["completion_tokens"], 6_030)
        self.assertEqual(run["usage"]["prompt_tokens"], 5_100)
        self.assertEqual(run["usage"]["completion_tokens_details"], {"reasoning_tokens": 6_000})
        self.assertEqual(run["usage"]["tokens_per_second"], 50.0)  # Rates are not added up.
        self.assertEqual(run["budget"], {"thinking_budget": 6_000, "stopped": True, "first_pass": {
            "finish_reason": "length", "usage": run["budget"]["first_pass"]["usage"], "reasoning_chars": 27, "reply_chars": 0}})
        self.assertEqual((run["settings"]["max_tokens"], run["settings"]["thinking_budget"]), (10_000, 6_000))
        log = self.runs.log(run["id"])
        self.assertEqual(log["request"]["body"], first)
        self.assertEqual(log["budget"]["follow_up_request"]["body"], second)
        self.assertTrue(log["response"]["budget"]["stopped"])
        self.assertIn("follow-up after the thinking budget", log["response"]["raw"])
        self.assertEqual((self.logs / f"{run['id']}.stream.txt").read_text(),
                         "--- thinking ---\nOption A, or maybe option B\n--- after thinking budget: reply ---\n"
                         "APPROACH: From my notes.\n```python\ndef solve(value):\n    return 2\n```\n")

    def test_a_reply_inside_the_thinking_budget_needs_no_second_call(self):
        self.runs.start({"provider": "custom", "model": "m1", "prompt": "Improve this.", "thinking": "on",
                         "max_tokens": 10_000, "thinking_budget": 6_000})
        run = self.wait()
        self.assertEqual(len(FakeModel.received), 1)
        self.assertEqual(run["code"], "def solve(value):\n    return value\n")
        self.assertEqual(run["budget"], {"thinking_budget": 6_000, "stopped": False})
        self.assertEqual(run["usage"], {"completion_tokens": 21})

    def test_a_reply_cut_off_at_the_budget_is_handed_back_with_the_notes(self):
        run = {"reasoning": "Plan it.", "content": "APPROACH: half"}
        body = self.runs.request_body({"model": "m", "prompt": "P", "thinking": "on", "max_tokens": 9_000,
                                       "thinking_budget": 5_000}, self.url)
        follow = self.runs.follow_up_body({"max_tokens": 9_000}, self.url, body, run)
        self.assertIn("Plan it.", follow["messages"][-2]["content"])
        self.assertIn("cut off before it was finished:\n\nAPPROACH: half", follow["messages"][-2]["content"])
        self.assertEqual(follow["max_tokens"], 4_000)

    def test_the_follow_up_keeps_extra_template_settings_and_an_extra_max_tokens(self):
        params = {"model": "m", "prompt": "P", "thinking": "on", "thinking_budget": 5_000,
                  "extra": {"max_tokens": 9_000, "chat_template_kwargs": {"enable_thinking": True, "keep": 1}}}
        body = self.runs.request_body(params, self.url)
        self.assertEqual(body["max_tokens"], 5_000)
        follow = self.runs.follow_up_body(params, self.url, body, {"reasoning": "R", "content": ""})
        self.assertEqual(follow["max_tokens"], 4_000)
        self.assertEqual(follow["chat_template_kwargs"], {"enable_thinking": False, "keep": 1})

    def test_thinking_budget_is_checked(self):
        def body(**fields):
            return self.runs.request_body({"model": "m", "prompt": "P", **fields}, self.url)
        with self.assertRaisesRegex(ValueError, "thinking on or the server default"):
            body(thinking="off", thinking_budget=5_000)
        with self.assertRaisesRegex(ValueError, "leave at least 2,000"):
            body(thinking="on", max_tokens=6_000, thinking_budget=5_000)
        with self.assertRaisesRegex(ValueError, "Thinking budget must be a number from 1000"):
            body(thinking="on", thinking_budget=500)
        self.assertEqual(body(thinking="on", max_tokens=8_000, thinking_budget=5_000)["max_tokens"], 5_000)
        self.assertEqual(body(thinking="default", thinking_budget=5_000)["max_tokens"], 5_000)
        self.assertEqual(body(thinking="on", max_tokens=8_000)["max_tokens"], 8_000)

    def test_streamed_text_is_saved_under_headings(self):
        self.runs.start({"provider": "custom", "model": "m1", "prompt": "Improve this."})
        run = self.wait()
        path = self.logs / f"{run['id']}.stream.txt"
        self.assertEqual(path.read_text(), "--- thinking ---\nConsider BFS. \n--- reply ---\n"
                                           "Here:\n```python\ndef solve(value):\n    return value\n```\n")
        self.assertEqual(self.runs.log(run["id"])["stream_file"], str(path))
        self.assertEqual(run["stream_file"], str(path))
        self.assertEqual([entry["id"] for entry in self.runs.logs()["logs"]], [run["id"]])

    def test_streamed_text_is_on_disk_before_the_call_ends(self):
        run = self.runs.start({"provider": "custom", "model": "slow", "prompt": "Improve this."})
        path = self.logs / f"{run['id']}.stream.txt"
        for _ in range(200):
            if path.exists() and path.read_text().endswith("partial"):
                break
            time.sleep(0.02)
        self.assertEqual(path.read_text(), "--- reply ---\npartial")
        self.assertEqual(self.runs.status()["status"], "running")
        self.assertIsNone(self.runs.log(run["id"])["response"])
        self.runs.stop()
        self.assertEqual(self.wait()["status"], "stopped")

    def test_failing_to_save_streamed_text_does_not_end_the_call(self):
        with patch("model_client.open", side_effect=OSError("disk full"), create=True), patch("builtins.print") as printed:
            self.runs.start({"provider": "custom", "model": "m1", "prompt": "Improve this."})
            run = self.wait()
        self.assertEqual((run["status"], run["code"]), ("done", "def solve(value):\n    return value\n"))
        self.assertEqual(sum("could not save" in str(call) for call in printed.call_args_list), 1)
        self.assertFalse((self.logs / f"{run['id']}.stream.txt").exists())

    def test_thinking_left_to_model_by_default(self):
        self.runs.start({"provider": "ollama", "model": "m1", "prompt": "p", "system": ""})
        self.wait()
        body = FakeModel.received[0]["body"]
        self.assertNotIn("reasoning_effort", body)
        self.assertNotIn("chat_template_kwargs", body)
        self.assertNotIn("Authorization", FakeModel.received[0]["headers"])
        self.assertEqual(body["messages"], [{"role": "user", "content": "p"}])

    def test_ollama_sends_its_key_when_env_has_one(self):
        self.assertTrue({p["id"]: p for p in self.runs.providers()["providers"]}["ollama"]["base_url_editable"])
        with self.env.open("a") as env:
            env.write("OLLAMA_API_KEY=ollama-secret\n")
        self.runs.start({"provider": "ollama", "model": "m1", "prompt": "p"})
        run = self.wait()
        self.assertEqual(FakeModel.received[0]["headers"]["Authorization"], "Bearer ollama-secret")
        self.assertEqual(self.runs.log(run["id"])["request"]["headers"]["Authorization"], "Bearer [redacted]")
        self.assertNotIn("ollama-secret", (self.logs / f"{run['id']}.json").read_text())
        info = {p["id"]: p for p in self.runs.providers()["providers"]}["ollama"]
        self.assertTrue(info["key_set"])
        self.assertFalse(info["base_url_editable"])
        self.assertNotIn("ollama-secret", json.dumps(self.runs.providers()))
        with self.assertRaisesRegex(ValueError, "OLLAMA_BASE_URL"):
            self.runs.start({"provider": "ollama", "base_url": "http://127.0.0.1:1/v1", "model": "m", "prompt": "p"})

    def test_key_only_goes_to_the_endpoint_named_in_env(self):
        with self.assertRaisesRegex(ValueError, "LLM_BASE_URL"):
            self.runs.start({"provider": "custom", "base_url": "http://127.0.0.1:1/v1", "model": "m", "prompt": "p"})
        with self.assertRaisesRegex(ValueError, "OPENROUTER_API_KEY"):
            self.runs.start({"provider": "openrouter", "model": "m", "prompt": "p"})
        self.assertEqual(FakeModel.received, [])
        providers = {p["id"]: p for p in self.runs.providers()["providers"]}
        self.assertTrue(providers["custom"]["key_set"])
        self.assertFalse(providers["openrouter"]["key_set"])
        self.assertNotIn("secret-key", json.dumps(self.runs.providers()))

    def test_lists_models_and_reports_http_errors(self):
        self.assertEqual(self.runs.models("ollama")["models"], ["a-model", "b-model"])
        self.runs.start({"provider": "ollama", "model": "missing", "prompt": "p"})
        run = self.wait()
        self.assertEqual(run["status"], "failed")
        self.assertIn("model 'missing' not found", run["error"])
        self.assertIn("not found", self.runs.log(run["id"])["response"]["raw"])

    def test_stop_ends_a_stalled_call_and_one_call_at_a_time(self):
        self.runs.start({"provider": "ollama", "model": "slow", "prompt": "p"})
        for _ in range(100):
            if self.runs.status()["content"]:
                break
            time.sleep(0.02)
        with self.assertRaises(BlockingIOError):
            self.runs.start({"provider": "ollama", "model": "m", "prompt": "p"})
        started = time.time()
        self.runs.stop()
        run = self.wait()
        self.assertEqual(run["status"], "stopped")
        self.assertLess(time.time() - started, 3)
        self.assertEqual(self.runs.log(run["id"])["outcome"], "stopped")

    def test_thinking_off_leaves_template_switch_out_where_it_is_not_understood(self):
        params = {"model": "m", "prompt": "p", "thinking": "off"}
        self.assertIn("chat_template_kwargs", self.runs.request_body({**params, "provider": "ollama"}, "http://127.0.0.1:8090/v1"))
        self.assertNotIn("chat_template_kwargs", self.runs.request_body({**params, "provider": "openrouter"}, "https://openrouter.ai/api/v1"))
        self.assertNotIn("chat_template_kwargs", self.runs.request_body({**params, "provider": "custom"}, "https://api.openai.com/v1"))

    def test_thinking_on_asks_for_it(self):
        params = {"model": "m", "prompt": "p", "thinking": "on"}
        body = self.runs.request_body({**params, "provider": "ollama"}, "http://127.0.0.1:8090/v1")
        self.assertEqual((body["chat_template_kwargs"], body["reasoning_effort"]), ({"enable_thinking": True}, "medium"))
        body = self.runs.request_body({**params, "provider": "openrouter"}, "https://openrouter.ai/api/v1")
        self.assertNotIn("chat_template_kwargs", body)
        self.assertEqual(body["reasoning_effort"], "medium")
        with self.assertRaisesRegex(ValueError, "'on', 'off' or 'default'"):
            self.runs.request_body({**params, "thinking": "max", "provider": "ollama"}, "http://127.0.0.1:8090/v1")

    def test_extract_approach(self):
        code = "```python\n# approach: not this one\ndef solve(value):\n    return 1\n```"
        self.assertEqual(extract_approach(f"<think>approach: hidden</think>APPROACH: Bidirectional search.\nWith pruning.\n\n{code}"),
                         "Bidirectional search. With pruning.")
        self.assertEqual(extract_approach(f"**Approach:** Beam search.\n\n{code}"), "Beam search.")
        self.assertEqual(extract_approach(f"I used a pattern table.\n\nSecond paragraph.\n\n{code}"), "I used a pattern table.")
        self.assertEqual(extract_approach(code), "")

    def test_extract_code(self):
        self.assertEqual(extract_code("<think>```python\ndef solve(x): pass\n```</think>no code"), "")
        two = "```python\nimport os\n```\nthen\n```python\ndef solve(value):\n    return 1\n```"
        self.assertEqual(extract_code(two), "def solve(value):\n    return 1\n")
        self.assertEqual(extract_code("```py\ndef solve(value):\n    return 1"), "def solve(value):\n    return 1\n")
        self.assertEqual(extract_code("def solve(value):\n    return 2\n"), "def solve(value):\n    return 2\n")

    def test_env_file_parsing_and_environment_precedence(self):
        self.env.write_text("# comment\nexport OPENROUTER_API_KEY=\"from-file\"\nOLLAMA_MODEL=qwen\nbroken line\n")
        self.assertEqual(load_env(self.env), {"OPENROUTER_API_KEY": "from-file", "OLLAMA_MODEL": "qwen"})
        os.environ["OPENROUTER_API_KEY"] = "from-shell"
        self.assertEqual(load_env(self.env)["OPENROUTER_API_KEY"], "from-shell")


class PromptGuardTests(unittest.TestCase):
    def test_refuses_prompts_holding_a_benchmark_state(self):
        with tempfile.TemporaryDirectory() as temp:
            cases = Path(temp) / "cases.json"
            state = "AAAAAADDDEBBEBBEBBCCCCCCCCCAAADDDDDDEEBEEBEEBFFFFFFFFF"
            cases.write_text(json.dumps([{"name": "c1", "input": json.dumps({"start_state": state})}]))
            workflow = ReviewWorkflow(forward=None, base_url="", api_token="", store_path=Path(temp) / "runs.json",
                                      cases_path=cases)
            workflow.check_prompt("a fresh state BBBB")
            with self.assertRaisesRegex(ValueError, "hidden problem c1"):
                workflow.check_prompt(f"apply({state!r}, 0)")

    def test_prompt_from_a_solver_holding_a_benchmark_problem_is_refused(self):
        with tempfile.TemporaryDirectory() as temp:
            cases = Path(temp) / "cases.json"
            near = engine.apply(engine.TARGET_STATE, 7)
            cases.write_text(json.dumps([{"name": "one_move", "input": json.dumps({"start_state": near})}]))
            workflow = ReviewWorkflow(forward=None, base_url="", api_token="", store_path=Path(temp) / "runs.json", cases_path=cases)
            leaky = workflow.versions.create({"title": "Leaky", "code": f"# {near}\ndef solve(value):\n    return '{{}}'\n"})
            with self.assertRaisesRegex(ValueError, "one_move"):
                workflow.prompt(version_id=leaky["id"])


if __name__ == "__main__":
    unittest.main()
