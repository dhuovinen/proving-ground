import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from evaluate import model_feedback
import evaluate


class FeedbackTests(unittest.TestCase):
    def test_private_inputs_answers_names_and_logs_do_not_reach_model_feedback(self):
        private = "PRIVATE_CASE_OR_IMPLEMENTATION"
        report = {"case_count": 1, "verified_count": 1, "success_rate": 1,
                  "total_elapsed_seconds": 0.1, "successful_elapsed_seconds": 0.1,
                  "successful_solution_moves": 3, "eligible_for_comparison": True,
                  "extra_secret": private,
                  "results": [{"name": private, "input": private, "result": private,
                               "stderr": private, "reason": "solved"},
                              {"reason": private}]}
        feedback = model_feedback(report)
        self.assertNotIn(private, json.dumps(feedback))
        self.assertEqual(feedback["termination_counts"], {"solved": 1})
        self.assertNotIn("results", feedback)

    def test_move_service_outage_is_distinct_from_candidate_failure(self):
        value = json.dumps({"start_state": "".join(c*9 for c in "ABCDEF"),
                            "target_state": "".join(c*9 for c in "ABCDEF"), "max_time_seconds": 30})
        with patch.object(evaluate, "service_health", side_effect=OSError("offline")):
            record = evaluate.run_case('def solve(value):\n    raise RuntimeError("offline")\n',
                                       {"name": "test", "input": value}, base_url="http://127.0.0.1:8030")
        self.assertEqual(record["reason"], "move_service_unavailable")
        self.assertFalse(record["verified"])
