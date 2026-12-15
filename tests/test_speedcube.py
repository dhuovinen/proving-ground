"""Speed cube training: cube model, validation, CFOP solver, API and separation checks."""
import json
import random
import re
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from speedcube import model as m  # noqa: E402
from speedcube import solver  # noqa: E402
from speedcube.algorithms import OLL, PLL  # noqa: E402
from speedcube.api import handle, last_layer_scramble, scramble, STANDARD  # noqa: E402
from speedcube.algorithms import TWO_LOOK_OLL_CORNERS, TWO_LOOK_OLL_EDGES, TWO_LOOK_PLL_CORNERS, TWO_LOOK_PLL_EDGES  # noqa: E402
from speedcube.validate import validate  # noqa: E402

SOLVED = m.solved_state(STANDARD)
TOP = [i for i in range(54) if m.pose(i)[0][1] == 1]
BELOW_TOP = [i for i in range(54) if i not in TOP]


def scrambled(seed, length=25):
    return m.apply(SOLVED, scramble(length, random.Random(seed)))


_LAST_LAYER_STATES = None


def last_layer_states():
    """Every state with the first two layers solved (62,208 of them)."""
    global _LAST_LAYER_STATES
    if _LAST_LAYER_STATES is None:
        generators = [m.parse(s) for s in ["U", "R U R' U R U2 R'", "R U R' U' R' F R2 U' R' U' R U R' F'",
                                           "F R U R' U' F'"]]
        seen, frontier = {SOLVED}, [SOLVED]
        while frontier:
            frontier = [t for s in frontier for g in generators if (t := m.apply(s, g)) not in seen and not seen.add(t)]
        _LAST_LAYER_STATES = seen
    return _LAST_LAYER_STATES


def orientation_cases():
    patterns = {}
    for state in last_layer_states():
        patterns.setdefault(tuple(state[i] == "W" for i in TOP), state)
    return list(patterns.values())


class ModelTests(unittest.TestCase):
    def test_r_moves_front_stickers_up(self):
        after = m.apply(m.solved_state("URFDLB"), "R")
        self.assertEqual([after[i] for i in (2, 5, 8)], ["F", "F", "F"])
        self.assertEqual(after[9:18], "R" * 9)

    def test_sequences_have_known_orders_and_identities(self):
        self.assertEqual(m.apply(SOLVED, "R U R' U' " * 6), SOLVED)
        self.assertEqual(m.apply(SOLVED, "x"), m.apply(SOLVED, "R M' L'"))
        self.assertEqual(m.apply(SOLVED, "y"), m.apply(SOLVED, "U E' D'"))
        self.assertEqual(m.apply(SOLVED, "z"), m.apply(SOLVED, "F S B'"))
        self.assertEqual(m.apply(SOLVED, "r"), m.apply(SOLVED, "Rw"))
        self.assertEqual(m.parse("R2' U’ (F)"), ["R2", "U'", "F"])
        with self.assertRaises(ValueError):
            m.parse("Q")

    def test_kociemba_notation_matches_the_model(self):
        import kociemba

        state = scrambled(1)
        faces = validate(state)["faces"]
        self.assertTrue(m.is_solved(m.apply(state, kociemba.solve(faces))))

    def test_piece_tables(self):
        self.assertEqual(len(m.CORNERS), 8)
        self.assertEqual(len(m.EDGES), 12)
        self.assertEqual(m.CORNERS[0], (0, 36, 47))  # U1, L1, B3: the ULB corner, clockwise


class AlgorithmTests(unittest.TestCase):
    def test_algorithms_keep_first_two_layers_and_centres(self):
        for name, alg in [(f"OLL {n}", a) for n, _g, a in OLL] + [(f"PLL {n}", a) for n, _e, a in PLL]:
            after = m.apply(SOLVED, alg)
            self.assertEqual([after[i] for i in BELOW_TOP], [SOLVED[i] for i in BELOW_TOP], name)
        for name, _effect, alg in PLL:
            self.assertEqual(m.apply(SOLVED, alg)[:9], SOLVED[:9], f"PLL {name} must keep the top oriented")

    def test_sets_cover_every_last_layer_case(self):
        seen = last_layer_states()
        self.assertEqual(len(seen), 62208)  # every last-layer state with F2L solved
        patterns = {}
        for state in seen:
            patterns.setdefault(tuple(state[i] == "W" for i in TOP), state)
        self.assertEqual(len(patterns), 216)
        for state in patterns.values():
            case, moves = solver._solve_oll(state)
            self.assertTrue(all(c == "W" for c in m.apply(state, moves)[:9]))
        used = set()
        for state in (s for s in seen if s[:9] == "W" * 9):
            result = solver._solve_pll(state)
            self.assertTrue(m.is_solved(m.apply(state, result[1])))
            if result[0]:
                used.add(result[0][0])
        self.assertEqual(used, {name for name, _e, _a in PLL})
        self.assertEqual(len({n for n, _g, _a in OLL}), 57)


class LastLayerTests(unittest.TestCase):
    def test_two_look_covers_every_case_and_uses_every_algorithm(self):
        labels = set()
        cases = orientation_cases() + [s for s in last_layer_states() if s[:9] == "W" * 9]
        for state in cases:
            steps, after = solver._last_layer_two_look(state)
            self.assertTrue(m.is_solved(after))
            self.assertEqual(len(steps), 4)
            current = state
            for step in steps:
                self.assertEqual(step["start"], current)
                current = m.apply(current, step["moves"])
                if step["case"]:
                    labels.add((step["case"]["set"], step["case"]["name"]))
        expected = ({("2-look OLL", n) for n, _ in TWO_LOOK_OLL_EDGES + TWO_LOOK_OLL_CORNERS}
                    | {("2-look PLL", f"{p} perm") for _n, p, _a in TWO_LOOK_PLL_CORNERS}
                    | {("2-look PLL", f"{n} perm") for n, _a in TWO_LOOK_PLL_EDGES})
        self.assertEqual(labels, expected)

    def test_two_look_algorithms_keep_first_two_layers(self):
        algs = [a for _n, a in TWO_LOOK_OLL_EDGES] + [a for _n, _p, a in TWO_LOOK_PLL_CORNERS]
        for alg in algs:
            after = m.apply(SOLVED, alg)
            self.assertEqual([after[i] for i in BELOW_TOP], [SOLVED[i] for i in BELOW_TOP], alg)

    def test_last_layer_scrambles_leave_only_the_top_layer(self):
        rng = random.Random(11)
        for _ in range(40):
            moves = last_layer_scramble(rng)
            held = m.apply(m.apply(SOLVED, "x2"), moves)  # yellow on top, blue in front
            self.assertEqual([held[i] for i in BELOW_TOP], [m.apply(SOLVED, "x2")[i] for i in BELOW_TOP])
            self.assertFalse(any(m.is_solved(m.apply(held, a)) for a in solver.AUF), "needs more than a U turn")
            colors = m.apply(SOLVED, ["x2", *moves, "x2"])
            for method in ("1look", "2look"):
                cfop = solver.cfop(colors, "W", last_layer=method)
                self.assertTrue(cfop["last_layer_only"])
                self.assertEqual([s["moves"] for s in cfop["steps"][:2]], [["x2"], []])
                self.assertTrue(all(not s["moves"] for s in cfop["steps"] if s["stage"] == "f2l"))
                self.assertTrue(m.is_solved(m.apply(colors, cfop["moves"])))

    def test_full_scrambles_are_not_last_layer_only(self):
        self.assertFalse(solver.cfop(scrambled(1))["last_layer_only"])
        with self.assertRaises(ValueError):
            solver.cfop(SOLVED, last_layer="3look")


class ValidationTests(unittest.TestCase):
    def codes(self, colors):
        return [e["code"] for e in validate(colors)["errors"]]

    def test_solved_and_scrambled_cubes_are_valid(self):
        self.assertTrue(validate(SOLVED)["valid"])
        self.assertTrue(validate(scrambled(2))["valid"])

    def test_unset_and_count_errors(self):
        self.assertEqual(self.codes("?" + SOLVED[1:]), ["unset"])
        self.assertIn("counts", self.codes("Y" + SOLVED[1:]))

    def test_twisted_corner(self):
        s = list(SOLVED)
        s[8], s[9], s[20] = s[9], s[20], s[8]  # U9, R1, F3 rotated in place
        self.assertEqual(self.codes("".join(s)), ["twist"])

    def test_flipped_edge(self):
        s = list(SOLVED)
        s[7], s[19] = s[19], s[7]  # U8 / F2
        self.assertEqual(self.codes("".join(s)), ["flip"])

    def test_two_swapped_edges_break_parity(self):
        state = m.apply(SOLVED, "R U R' U' R' F R2 U' R' U' R U R' F'")  # T perm: valid
        self.assertTrue(validate(state)["valid"])
        s = list(SOLVED)
        for a, b in [(7, 5), (19, 10)]:  # swap the UF and UR edges only
            s[a], s[b] = s[b], s[a]
        self.assertEqual(self.codes("".join(s)), ["parity"])

    def test_mirrored_corner_and_impossible_pieces(self):
        s = list(SOLVED)
        s[9], s[20] = s[20], s[9]  # two stickers of one corner swapped
        self.assertIn("mirror", self.codes("".join(s)))
        s = list(SOLVED)
        s[7], s[0] = "Y", "W"  # a white/yellow edge cannot exist
        s[45] = "W"
        self.assertTrue({"edge", "counts"} & set(self.codes("".join(s))))

    def test_error_lists_facelets_to_highlight(self):
        s = list(SOLVED)
        s[9], s[20] = s[20], s[9]
        errors = validate("".join(s))["errors"]
        self.assertEqual(errors[0]["facelets"], [8, 9, 20])


class SolverTests(unittest.TestCase):
    def test_cross_table_is_complete(self):
        dist = solver.cross_table()
        reached = [d for d in dist if d != 255]
        self.assertEqual(len(reached), 24 * 22 * 20 * 18)
        self.assertEqual(max(reached), 8)

    def test_cfop_solves_random_cubes_step_by_step(self):
        for seed in range(25):
            state = scrambled(seed)
            result = solver.solve(state)
            self.assertTrue(result["valid"])
            cfop = result["cfop"]
            self.assertEqual([s["stage"] for s in cfop["steps"]],
                             ["hold", "cross", "f2l", "f2l", "f2l", "f2l", "oll", "pll"])
            current = state
            for step in cfop["steps"]:
                self.assertEqual(step["start"], current)
                self.assertEqual(len(step["states"]), len(step["moves"]))
                current = step["states"][-1] if step["states"] else current
            self.assertTrue(m.is_solved(current))
            cross = cfop["steps"][1]
            self.assertLessEqual(cross["turns"], 8)
            after_cross = m.apply(cross["start"], cross["moves"])
            self.assertTrue(all(after_cross[d] == after_cross[31] and after_cross[side] == after_cross[9 * (side // 9) + 4]
                                for d, side in solver.CROSS))
            for step in cfop["steps"][2:6]:  # F2L never uses B or D turns
                self.assertFalse(any(t[0] in "BD" for t in step["moves"]), step["moves"])
            self.assertLess(cfop["turns"], 90)
            short = result["short"]
            self.assertLessEqual(short["turns"], 24)
            self.assertTrue(m.is_solved(m.apply(state, short["moves"])))

    def test_oll_and_pll_steps_name_their_cases(self):
        result = solver.solve(scrambled(7))
        oll, pll = result["cfop"]["steps"][-2:]
        if oll["case"]:
            self.assertRegex(oll["title"], r"^OLL \d+ · ")
        if pll["case"]:
            self.assertRegex(pll["title"], r"^PLL · \w+ perm$")
        self.assertTrue(all(s["explanation"] for s in result["cfop"]["steps"]))

    def test_cross_colour_choice(self):
        state = scrambled(3)
        yellow = solver.cfop(state, "Y")
        bottom = m.apply(state, yellow["steps"][0]["moves"])
        self.assertEqual(bottom[31], "Y")
        auto = solver.cfop(state, "auto")
        crosses = []
        for color in STANDARD:
            crosses.append(solver.cfop(state, color)["steps"][1]["turns"])
        self.assertEqual(auto["steps"][1]["turns"], min(crosses))

    def test_solved_cube(self):
        result = solver.solve(SOLVED)
        self.assertEqual(result["short"]["moves"], [])
        self.assertEqual(result["cfop"]["turns"], 0)

    def test_invalid_cube_returns_errors(self):
        result = solver.solve("?" * 54)
        self.assertFalse(result["valid"])
        self.assertTrue(result["errors"])


class ApiTests(unittest.TestCase):
    def test_routes(self):
        status, body = handle("/api/speedcube/validate", {"colors": SOLVED.lower()})
        self.assertEqual((status, body["valid"]), (200, True))
        self.assertNotIn("faces", body)
        status, body = handle("/api/speedcube/solve", {"colors": scrambled(4), "cross_color": "auto"})
        self.assertEqual(status, 200)
        self.assertTrue(body["valid"])
        json.dumps(body)
        status, body = handle("/api/speedcube/scramble", {})
        self.assertEqual(status, 200)
        self.assertEqual(m.apply(SOLVED, body["scramble"]), body["colors"])
        self.assertEqual(handle("/api/speedcube/solve", {"colors": 5})[0], 400)
        self.assertEqual(handle("/api/speedcube/solve", {"colors": SOLVED, "cross_color": "Q"})[0], 400)
        self.assertEqual(handle("/api/speedcube/nope", {})[0], 404)
        status, body = handle("/api/speedcube/scramble", {"kind": "last_layer"})
        self.assertEqual((status, body["kind"]), (200, "last_layer"))
        self.assertEqual(m.apply(SOLVED, ["x2", *body["scramble"].split(), "x2"]), body["colors"])
        status, body = handle("/api/speedcube/solve", {"colors": body["colors"], "last_layer": "2look"})
        self.assertEqual(status, 200)
        self.assertTrue(body["cfop"]["last_layer_only"])
        self.assertEqual(body["cfop"]["last_layer"], "2look")
        self.assertEqual(handle("/api/speedcube/solve", {"colors": SOLVED, "last_layer": "x"})[0], 400)

    def test_scramble_avoids_redundant_turns(self):
        moves = scramble(200, random.Random(5))
        for a, b in zip(moves, moves[1:]):
            self.assertNotEqual(a[0], b[0])


class BrowserCodeTests(unittest.TestCase):
    def node(self, script, data=""):
        node = shutil.which("node")
        self.assertIsNotNone(node, "Node.js is required for reviewer code checks")
        result = subprocess.run([node, str(ROOT / "tests" / script)], input=data,
                                capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_animation_matches_model_for_every_move(self):
        sources = {}
        for family in "URFDLBMESurfdlbxyz":
            for power in ("", "2", "'"):
                token = family + power
                sources[token] = {"forward": list(m.move_source(token)),
                                  "inverse": list(m.move_source(m.invert([token])[0]))}
        self.node("check_speedcube_moves.cjs", json.dumps(sources))

    def test_colour_detection(self):
        self.node("check_speedcube_scan.cjs")


class SeparationTests(unittest.TestCase):
    """The speed cube section must never reach the model-facing side of Proving Ground."""

    MODEL_FACING = ["hill_climb.py", "review_workflow.py", "server.py", "trusted_engine.py", "evaluate.py",
                    "candidate_bootstrap.py", "judge_client.py", "model_client.py", "MODEL_TASK.md",
                    "CALLABLE_CONTRACT.txt"]

    def test_model_facing_code_does_not_mention_speed_cube_code(self):
        paths = [ROOT / name for name in self.MODEL_FACING] + [ROOT / "fixtures" / "transformations.py"]
        paths += list((ROOT / "client").rglob("*.py"))
        # hill_climb.py lists "kociemba" in its filter that keeps domain terms out of prompts, so
        # look for real references: the package, its routes, browser modules or a kociemba import.
        pattern = re.compile(r"speedcube|speed cube|(?:import|from)\s+kociemba", re.IGNORECASE)
        for path in paths:
            if path.exists():
                self.assertIsNone(pattern.search(path.read_text()), f"{path.name} mentions speed cube code")

    def test_speedcube_package_imports_nothing_from_algorithm54(self):
        banned = {"hill_climb", "review_workflow", "server", "transformations", "trusted_engine",
                  "evaluate", "candidate_bootstrap", "judge_client", "model_client", "review_server"}
        for path in (ROOT / "speedcube").glob("*.py"):
            for line in path.read_text().splitlines():
                match = re.match(r"\s*(?:from|import)\s+([\w.]+)", line)
                if match:
                    self.assertNotIn(match.group(1).split(".")[0], banned, f"{path.name}: {line}")


if __name__ == "__main__":
    unittest.main()
