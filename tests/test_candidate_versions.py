import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from candidate_versions import CandidateVersions

SOURCE = 'def solve(value: str) -> str:\n    return "{}"\n'


class VersionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name) / "versions"
        self.missing = Path(self.temp.name) / "no-baseline.py"
        self.versions = CandidateVersions(self.directory, self.missing)

    def test_empty_start_and_immutable_versions_persist_with_provenance(self):
        self.assertIsNone(self.versions.get()["id"])
        one = self.versions.create({"title": "First", "code": SOURCE, "provider": "Manual", "model": "",
                                    "settings": {"temperature": .2}, "hypothesis": "Validate interface"})
        self.assertIsNone(self.versions.get()["id"])  # Saving does not activate.
        two = self.versions.create({"title": "Next", "code": SOURCE + "# next\n", "parent_id": one["id"]})
        self.versions.activate(two["id"])
        self.versions.review({"version_id": two["id"], "observations": "Not tested yet", "next_steps": "Run judge"})
        restored = CandidateVersions(self.directory, self.missing)
        self.assertEqual(restored.get()["id"], two["id"])
        self.assertEqual(restored.get(one["id"])["code"], SOURCE)
        self.assertEqual(restored.get(one["id"])["settings"], {"temperature": .2})
        self.assertEqual(restored.snapshot()["journal"][-1]["observations"], "Not tested yet")
        self.assertEqual(len(restored.snapshot()["versions"]), 2)

    def test_manual_versions_are_numbered_m1_m2_and_numbers_are_never_reused(self):
        one = self.versions.create({"title": "One", "code": SOURCE})
        climb = self.versions.create({"title": "Loop", "code": SOURCE + "# c\n", "settings": {"run_id": "r", "loop": 1}})
        two = self.versions.create({"title": "Two", "code": SOURCE + "# 2\n"})
        self.assertEqual((one["manual_number"], two["manual_number"]), (1, 2))
        self.assertNotIn("manual_number", climb)
        self.versions.remove([two["id"]])
        self.assertEqual(self.versions.create({"title": "Three", "code": SOURCE + "# 3\n"})["manual_number"], 3)

    def test_manual_versions_from_before_m_numbers_get_them_in_creation_order(self):
        for title in ("A", "B"):
            self.versions.create({"title": title, "code": SOURCE + f"# {title}\n"})
        data = json.loads((self.directory / "registry.json").read_text())
        for version in data["versions"]:
            version.pop("manual_number")
        (self.directory / "registry.json").write_text(json.dumps(data))
        restored = CandidateVersions(self.directory, self.missing).snapshot()["versions"]
        self.assertEqual([(v["title"], v["manual_number"]) for v in restored], [("A", 1), ("B", 2)])

    def test_invalid_source_or_metadata_cannot_replace_active_version(self):
        first = self.versions.create({"title": "Good", "code": SOURCE})
        self.versions.activate(first["id"])
        for source in ("", "bad syntax!", "x = 1", "async def solve(value): pass", "def solve(a,b): pass", "def solve(*args): pass"):
            with self.assertRaises(ValueError):
                self.versions.create({"title": "Bad", "code": source})
        for extra in ({"parent_id": "../missing"}, {"settings": []}, {"settings": {"temperature": float("nan")}}):
            with self.assertRaises(ValueError):
                self.versions.create({"title": "Bad", "code": SOURCE, **extra})
        self.assertEqual(self.versions.get()["id"], first["id"])
        self.assertEqual(len(self.versions.snapshot()["versions"]), 1)

    def test_integrity_failure_and_invalid_lookup_cannot_be_activated(self):
        version = self.versions.create({"title": "Source", "code": SOURCE})
        (self.directory / (version["id"] + ".py")).write_text(SOURCE + "# changed")
        for key in (version["id"], "../../secret"):
            with self.assertRaises(ValueError):
                self.versions.activate(key)
        self.assertIsNone(self.versions.snapshot()["active_id"])

    def test_crlf_source_round_trips_and_import_runs_only_once(self):
        baseline = Path(self.temp.name) / "baseline.py"
        baseline.write_text(SOURCE)
        imported = CandidateVersions(self.directory, baseline)
        first_id = imported.get()["id"]
        baseline.write_text("bad")
        restored = CandidateVersions(self.directory, baseline)
        self.assertEqual(restored.get()["id"], first_id)
        self.assertEqual(restored.get()["code"], SOURCE)
        source = SOURCE.replace("\n", "\r\n")
        version = restored.create({"title": "CRLF", "code": source})
        self.assertEqual(restored.get(version["id"])["code"], source)


if __name__ == "__main__":
    unittest.main()
