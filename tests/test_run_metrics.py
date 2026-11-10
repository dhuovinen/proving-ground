import csv
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from run_metrics import MetricsStore, TokenCounter, code_only
from model_client import ModelRuns
from hill_climb import HillClimb
import test_hill_climb as climbs
import test_model_client as client


class WordCounter(TokenCounter):
    """Counts words as tokens, so tests need no tokenizer files."""

    def __init__(self):
        super().__init__(folders=[])

    def tokenizer(self, model):
        return "words", "words", True

    def count(self, text, model):
        return len((text or "").split())


SOURCE = '''"""Module docstring
over two lines."""
import json  # a trailing comment

# a whole-line comment


def solve(value):
    """Docstring."""
    text = "# not a comment"
    return text
'''


class CodeOnlyTests(unittest.TestCase):
    def test_leaves_out_comments_docstrings_and_blank_lines(self):
        self.assertEqual(code_only(SOURCE), 'import json\ndef solve(value):\n    text = "# not a comment"\n    return text\n')

    def test_code_that_does_not_parse_loses_whole_line_comments_only(self):
        self.assertEqual(code_only("def f(:\n    # gone\n    x = 1  # stays\n\n"), "def f(:\n    x = 1  # stays\n")

    def test_the_real_tokenizer_counts_when_one_is_installed(self):
        counter = TokenCounter()
        if counter.tokenizer("any-model")[0] is None:
            self.skipTest("no tokenizers package or tokenizer.json on this machine")
        self.assertGreater(counter.count("def solve(value):\n    return value\n", "any-model"), 3)


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.store = MetricsStore(self.base / "metrics" / "model_calls.json", counter=WordCounter())

    def test_a_call_row_reports_server_prompt_tokens_and_counts_thinking_answer_and_code(self):
        content = "APPROACH: x\n```python\n" + SOURCE + "```\n"
        row = self.store.measure(log_id="20261109-000000-aaaaaa", model="m", prompt="one two three", reasoning="think a b",
                                 content=content, code=SOURCE, usage={"prompt_tokens": 99, "completion_tokens": 7})
        self.assertEqual((row["prompt_tokens"], row["prompt_tokens_source"], row["completion_tokens"]), (99, "reported", 7))
        self.assertEqual((row["thinking_chars"], row["thinking_tokens"]), (9, 3))
        self.assertEqual(row["answer_tokens"], len(content.split()))
        self.assertEqual((row["reply_code_kind"], row["reply_code_lines"], row["reply_code_all_lines"]), ("module", 4, 11))
        self.assertEqual(row["reply_code_tokens"], len(code_only(SOURCE).split()))
        counted = self.store.measure(log_id="x", model="m", prompt="one two three", reasoning="", content="", code="")
        self.assertEqual((counted["prompt_tokens"], counted["prompt_tokens_source"], counted["reply_code_kind"]), (3, "counted", "none"))

    def test_an_answer_that_repeats_the_thinking_counts_only_what_it_adds(self):
        row = self.store.measure(log_id="x", model="m", prompt="p", reasoning="think a b", content="think a b then c",
                                 code="", usage={"completion_tokens": 5})
        self.assertEqual((row["answer_repeats_thinking"], row["answer_tokens"], row["thinking_tokens"]), (True, 2, 3))

    def test_edit_blocks_are_measured_as_the_reply_code(self):
        content = "APPROACH: y\n<<<<<<< SEARCH\nx = 1\n=======\nx = 2  # new\n>>>>>>> REPLACE\n"
        row = self.store.measure(log_id="x", model="m", prompt="p", reasoning="", content=content, code="")
        self.assertEqual(row["reply_code_kind"], "edits")

    def test_rows_are_saved_as_json_and_csv_and_can_be_removed(self):
        self.store.record_call(self.log("20261109-000000-aaaaaa"))
        self.store.record_call(self.log("20261109-000000-bbbbbb", origin="climb"))
        saved = json.loads(self.store.path.read_text())
        self.assertEqual(sorted(saved["calls"]), ["20261109-000000-aaaaaa", "20261109-000000-bbbbbb"])
        self.assertEqual(saved["calls"]["20261109-000000-aaaaaa"]["role"], "manual")
        self.assertEqual(saved["calls"]["20261109-000000-bbbbbb"]["role"], "climb")
        self.assertEqual(saved["calls"]["20261109-000000-aaaaaa"]["thinking"], "on")
        with open(self.store.path.with_suffix(".csv"), newline="") as handle:
            rows = list(csv.DictReader(handle))
        self.assertEqual([r["log_id"] for r in rows], ["20261109-000000-aaaaaa", "20261109-000000-bbbbbb"])
        self.assertEqual(rows[0]["prompt_tokens"], "12")
        self.assertEqual(self.store.remove(["20261109-000000-aaaaaa", "unknown"]), 1)
        self.assertEqual(list(MetricsStore(self.store.path, counter=WordCounter()).rows), ["20261109-000000-bbbbbb"])

    def test_a_climb_tag_survives_the_call_being_measured_again(self):
        self.store.record_call(self.log("20261109-000000-aaaaaa", origin="climb"))
        record = {"loop": 3, "run_id": "r", "outcome": "worse", "version_number": 7, "model_log_id": "20261109-000000-aaaaaa"}
        self.store.record_loop(record, final_code=SOURCE, final_from="reply")
        self.store.record_call(self.log("20261109-000000-aaaaaa", origin="climb"))
        row = self.store.rows["20261109-000000-aaaaaa"]
        self.assertEqual((row["role"], row["loop"], row["version_number"], row["final_code_lines"]), ("loop", 3, 7, 4))

    def test_rebuild_measures_logs_and_tags_climb_loops_from_their_folders(self):
        logs, climbs_dir, versions = self.base / "llm_logs", self.base / "climbs", self.base / "versions"
        logs.mkdir()
        (logs / "20261109-000000-aaaaaa.json").write_text(json.dumps(self.log("20261109-000000-aaaaaa")))
        (logs / "20261109-000000-cccccc.json").write_text(json.dumps({"id": "20261109-000000-cccccc", "response": None}))
        versions.mkdir()
        earlier = "def solve(value):\n    return 'earlier'\n"
        (versions / "v.py").write_text(earlier)
        loops = [{"loop": 1, "outcome": "worse", "model_log_id": "20261109-000000-aaaaaa", "change": {"kind": "rewrite"}},
                 # This loop's model log is gone: it is measured from the texts its folder keeps.
                 {"loop": 2, "outcome": "duplicate", "model_log_id": "20261109-000000-dddddd", "change": {"kind": "edit"},
                  "sha256": hashlib.sha256(earlier.encode()).hexdigest(), "usage": {"prompt_tokens": 5}},
                 {"loop": 3, "outcome": "no_code", "model_log_id": "20261109-000000-eeeeee", "change": {"kind": "rewrite"}}]
        for record in loops:
            record.update(run_id="r1", model="m")
            folder = climbs_dir / "r1" / f"loop-{record['loop']:03d}"
            folder.mkdir(parents=True)
            (folder / "prompt.txt").write_text("a prompt")
            (folder / "reply.txt").write_text("no code here")
        (climbs_dir / "r1" / "loop-001" / "solver.py").write_text(SOURCE)
        (climbs_dir / "r1" / "run.json").write_text(json.dumps({"id": "r1", "model": {"model": "m"}, "loops": loops}))
        counts = self.store.rebuild(logs, climbs_dir, versions)
        self.assertEqual(counts, {"calls": 3, "loops": 3, "tagged": 3})
        rows = self.store.rows
        self.assertEqual((rows["20261109-000000-aaaaaa"]["final_code_lines"], rows["20261109-000000-aaaaaa"]["final_code_from"]), (4, "reply"))
        gone = rows["20261109-000000-dddddd"]
        self.assertEqual((gone["prompt_tokens"], gone["prompt_tokens_source"], gone["final_code_lines"]), (5, "reported", 2))
        self.assertEqual(gone["final_code_from"], "edits applied to the best")
        self.assertEqual((rows["20261109-000000-eeeeee"]["final_code_lines"], rows["20261109-000000-eeeeee"]["final_code_from"]), (0, None))

    @staticmethod
    def log(log_id, origin=None):
        return {"id": log_id, "started_at": "2026-11-09T00:00:00+00:00", "provider": "ollama", "model": "m",
                **({"origin": origin} if origin else {}), "outcome": "done", "elapsed_seconds": 2.0,
                "request": {"body": {"messages": [{"role": "system", "content": "be brief"},
                                                  {"role": "user", "content": "improve the solver please"}],
                                     "chat_template_kwargs": {"enable_thinking": True}}},
                "response": {"content": "```python\n" + SOURCE + "```\n", "reasoning": "hmm let me think",
                             "usage": {"prompt_tokens": 12, "completion_tokens": 30}, "finish_reason": "stop",
                             "extracted_code": SOURCE}}


class ClimbMetricsTests(climbs.HillClimbTests):
    """Runs the climb with a metrics store attached; only the tests below, not the inherited ones."""

    def climb(self, replies, loops=None, **params):
        self.models = climbs.FakeModels(replies)
        self.store = MetricsStore(self.base / "metrics" / "model_calls.json", counter=WordCounter())
        self.engine = HillClimb(self.workflow, self.models, self.base / "climbs", retry_waits=(0, 0), metrics=self.store)
        summary = self.engine.start({"loops": loops or len(replies), "provider": "fake", "model": "m", **params})
        self.engine.thread.join(10)
        self.assertIsNone(self.engine.active)
        return self.engine.runs[summary["id"]]

    def test_each_loop_is_tagged_with_its_climb_loop_and_final_code(self):
        replies = [{**climbs.reply(solved=1), "id": "20261109-000000-00000a"},
                   {**climbs.reply(solved=2, reasoning="think hard"), "id": "20261109-000000-00000b"},
                   {**climbs.reply(content="no code at all"), "id": "20261109-000000-00000c"}]
        run = self.climb(replies)
        rows = self.store.rows
        first, second, empty = (rows[r["id"]] for r in replies)
        self.assertEqual([(r["role"], r["run_id"], r["loop"]) for r in (first, second)], [("loop", run["id"], 1), ("loop", run["id"], 2)])
        self.assertEqual((second["loop_outcome"], second["version_number"]), ("improved", run["loops"][1]["version_number"]))
        self.assertEqual((second["final_code_lines"], second["final_code_all_lines"], second["final_code_from"]), (2, 3, "reply"))
        self.assertEqual(second["thinking_tokens"], 2)
        self.assertEqual((empty["loop_outcome"], empty["final_code_lines"], empty["final_code_from"]), ("no_code", 0, None))
        detail = self.engine.detail(run["id"])
        self.assertEqual(detail["loops"][1]["metrics"]["call"]["log_id"], "20261109-000000-00000b")
        self.assertEqual(self.engine.loop_detail(run["id"], 1)["metrics"]["call"]["loop"], 1)
        self.engine.delete([run["id"]])
        self.assertEqual(self.store.rows, {})

    def test_moved_climbs_take_their_metrics_with_them(self):
        run = self.climb([{**climbs.reply(solved=1), "id": "20261109-000000-00000a"}])
        moved = self.engine.move([run["id"]], str(self.base / "out"))
        import zipfile
        with zipfile.ZipFile(moved["moved_to"]) as bundle:
            calls = json.loads(bundle.read("metrics.json"))
        self.assertEqual([c["log_id"] for c in calls], ["20261109-000000-00000a"])
        self.assertEqual(self.store.rows, {})


# Only the metrics tests above run from the subclass; the inherited climb tests run in their own module.
for name in [n for n in dir(climbs.HillClimbTests) if n.startswith("test_")]:
    if name not in ClimbMetricsTests.__dict__:
        setattr(ClimbMetricsTests, name, None)


class ModelCallMetricsTests(client.ModelClientTests):
    def setUp(self):
        super().setUp()
        self.store = MetricsStore(Path(self.temp.name) / "metrics" / "model_calls.json", counter=WordCounter())
        self.runs = ModelRuns(env_path=self.env, log_dir=self.logs, metrics=self.store)

    def test_a_finished_call_is_measured_before_it_reports_done(self):
        self.runs.start({"provider": "custom", "model": "m1", "prompt": "Improve this.", "thinking": "on"})
        run = self.wait()
        row = self.store.rows[run["id"]]  # In place the moment the call shows as done.
        self.assertEqual((row["role"], row["thinking"], row["outcome"]), ("manual", "on", "done"))
        self.assertEqual((row["thinking_tokens"], row["reply_code_lines"], row["completion_tokens"]), (2, 2, 21))  # "Consider BFS."
        self.assertEqual(self.runs.log(run["id"])["origin"], "reviewer")


for name in [n for n in dir(client.ModelClientTests) if n.startswith("test_")]:
    if name not in ModelCallMetricsTests.__dict__:
        setattr(ModelCallMetricsTests, name, None)


if __name__ == "__main__":
    unittest.main()
