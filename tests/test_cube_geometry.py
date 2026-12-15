import json
import importlib.util
from pathlib import Path
import shutil
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
import trusted_engine


class CubeGeometryTests(unittest.TestCase):
    def test_every_animated_facelet_endpoint_matches_frozen_engine(self):
        node=shutil.which("node")
        self.assertIsNotNone(node, "Node.js is required for reviewer geometry tests")
        result=subprocess.run([node,str(ROOT/"tests"/"check_cube_geometry.cjs")],
                              input=json.dumps(trusted_engine.PERMUTATIONS),
                              capture_output=True,text=True,timeout=10)
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)

    def test_original_eighteen_moves_remain_identical(self):
        spec=importlib.util.spec_from_file_location("original_engine",ROOT / "fixtures" / "transformations.py")
        original=importlib.util.module_from_spec(spec)
        spec.loader.exec_module(original)
        self.assertEqual(trusted_engine.PERMUTATIONS[:18],original.PERMUTATIONS)
        trusted_engine.self_test()

    def test_middle_slice_center_cycles_follow_standard_directions(self):
        # Source -> destination centers: M follows L, E follows D, S follows F.
        for move,cycle in [(18,[4,22,31,49]),(21,[22,13,49,40]),(24,[4,13,31,40])]:
            for source,destination in zip(cycle,cycle[1:]+cycle[:1]):
                self.assertEqual(trusted_engine.PERMUTATIONS[move][destination],source)
