#!/usr/bin/env python3
"""Trusted evaluator tool: generate/validate exactly 20 frozen hidden cases.

Keep this file and hidden_cases.json outside candidate prompts and runtime access.
The seed and generation rules reveal the cases and their inverse solutions.
Python 3.12, standard library only; put beside transformations.py.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import random
from collections import Counter
from pathlib import Path

import transformations as engine

SEED = 54001820
DEPTHS = (
    ("basic", (1, 3)),
    ("easy", (4, 5, 6, 7)),
    ("moderate", (8, 9, 10, 10, 11, 12)),
    ("difficult", (13, 14, 16, 17, 19, 20)),
    ("advanced", (21, 30)),
)

# Independent source->destination reference data, unlike engine's pull indexing.
# https://kociemba.org/math/CubeDefs.htm : FaceletMove, U/R/F/D/L/B order.
REFERENCE_QUARTERS = (
    "U3 U6 U9 U2 U5 U8 U1 U4 U7 F1 F2 F3 R4 R5 R6 R7 R8 R9 L1 L2 L3 F4 F5 F6 F7 F8 F9 D1 D2 D3 D4 D5 D6 D7 D8 D9 B1 B2 B3 L4 L5 L6 L7 L8 L9 R1 R2 R3 B4 B5 B6 B7 B8 B9",
    "U1 U2 B7 U4 U5 B4 U7 U8 B1 R3 R6 R9 R2 R5 R8 R1 R4 R7 F1 F2 U3 F4 F5 U6 F7 F8 U9 D1 D2 F3 D4 D5 F6 D7 D8 F9 L1 L2 L3 L4 L5 L6 L7 L8 L9 D9 B2 B3 D6 B5 B6 D3 B8 B9",
    "U1 U2 U3 U4 U5 U6 R1 R4 R7 D3 R2 R3 D2 R5 R6 D1 R8 R9 F3 F6 F9 F2 F5 F8 F1 F4 F7 L3 L6 L9 D4 D5 D6 D7 D8 D9 L1 L2 U9 L4 L5 U8 L7 L8 U7 B1 B2 B3 B4 B5 B6 B7 B8 B9",
    "U1 U2 U3 U4 U5 U6 U7 U8 U9 R1 R2 R3 R4 R5 R6 B7 B8 B9 F1 F2 F3 F4 F5 F6 R7 R8 R9 D3 D6 D9 D2 D5 D8 D1 D4 D7 L1 L2 L3 L4 L5 L6 F7 F8 F9 B1 B2 B3 B4 B5 B6 L7 L8 L9",
    "F1 U2 U3 F4 U5 U6 F7 U8 U9 R1 R2 R3 R4 R5 R6 R7 R8 R9 D1 F2 F3 D4 F5 F6 D7 F8 F9 B9 D2 D3 B6 D5 D6 B3 D8 D9 L3 L6 L9 L2 L5 L8 L1 L4 L7 B1 B2 U7 B4 B5 U4 B7 B8 U1",
    "L7 L4 L1 U4 U5 U6 U7 U8 U9 R1 R2 U1 R4 R5 U2 R7 R8 U3 F1 F2 F3 F4 F5 F6 F7 F8 F9 D1 D2 D3 D4 D5 D6 R9 R6 R3 D7 L2 L3 D8 L5 L6 D9 L8 L9 B3 B6 B9 B2 B5 B8 B1 B4 B7",
)


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def reference_tests() -> None:
    labels = [face + str(i) for face in "URFDLB" for i in range(1, 10)]
    index = {label: i for i, label in enumerate(labels)}
    for face, reference in enumerate(REFERENCE_QUARTERS):
        destinations = [index[label] for label in reference.split()]
        require(sorted(destinations) == list(range(54)), "invalid reference")
        pull = [None] * 54
        for source, destination in enumerate(destinations):
            pull[destination] = source
        require(tuple(pull) == engine.PERMUTATIONS[face * 3], "reference turn mismatch")
        # Also validate every power with a separate push-style replay algorithm.
        positions = list(range(54))
        for power in range(3):
            moved = [None] * 54
            for source, destination in enumerate(destinations):
                moved[destination] = positions[source]
            positions = moved
            require(tuple(positions) == engine.PERMUTATIONS[face * 3 + power],
                    "reference power mismatch")


def make_cases() -> tuple[list[dict], list[dict]]:
    rng = random.Random(SEED)
    cases, witnesses, seen = [], [], set()
    for category, depths in DEPTHS:
        for ordinal, depth in enumerate(depths, 1):
            for _ in range(1000):
                scramble = []
                for _ in range(depth):
                    choices = [i for i in range(18)
                               if not scramble or i // 3 != scramble[-1] // 3]
                    scramble.append(rng.choice(choices))
                start = engine.apply_sequence(engine.TARGET_STATE, scramble)
                if start != engine.TARGET_STATE and start not in seen:
                    break
            else:
                raise RuntimeError("could not generate unique nontrivial state")
            seen.add(start)
            name = f"{category}_{ordinal:02d}_depth_{depth:02d}"
            payload = {"start_state": start, "target_state": engine.TARGET_STATE,
                       "max_time_seconds": 30}
            cases.append({"name": name, "input": json.dumps(payload, separators=(",", ":"))})
            witnesses.append({"name": name, "depth": depth, "scramble": scramble,
                              "solution": engine.inverse_sequence(scramble)})
    return cases, witnesses


def rejection_tests() -> None:
    invalid_states = [None, [], "", "A" * 54, engine.TARGET_STATE[:-1],
                      "G" + engine.TARGET_STATE[1:]]
    for state in invalid_states:
        try:
            engine.apply(state, 0)
        except (TypeError, ValueError):
            pass
        else:
            raise AssertionError("invalid state accepted")
    for move in (-1, 18, True, False, 1.0, "0", None):
        try:
            engine.apply(engine.TARGET_STATE, move)
        except (TypeError, ValueError):
            pass
        else:
            raise AssertionError("invalid identifier accepted")
    for limit in (0, -1, True, "30", float("inf"), float("nan")):
        payload = {"start_state": engine.TARGET_STATE, "target_state": engine.TARGET_STATE,
                   "max_time_seconds": limit}
        try:
            engine.parse_input(json.dumps(payload))
        except (TypeError, ValueError):
            pass
        else:
            raise AssertionError("invalid time limit accepted")
    for value in ("[]", "null", "{}", "not JSON"):
        try:
            engine.parse_input(value)
        except (TypeError, ValueError):
            pass
        else:
            raise AssertionError("invalid solve input accepted")


def validate_cases(cases: list[dict], witnesses: list[dict]) -> None:
    require(len(cases) == len(witnesses) == 20, "must have exactly 20 cases")
    require(len({c["name"] for c in cases}) == 20, "duplicate case name")
    starts = set()
    for case, witness in zip(cases, witnesses):
        require(set(case) == {"name", "input"}, "unexpected outer case fields")
        payload = engine.parse_input(case["input"])
        require(set(payload) == {"start_state", "target_state", "max_time_seconds"},
                "unexpected input fields")
        start, target = payload["start_state"], payload["target_state"]
        require(target == engine.TARGET_STATE and payload["max_time_seconds"] == 30,
                "target/time mismatch")
        require(start != target and start not in starts, "duplicate/trivial case")
        starts.add(start)
        require(engine.apply_sequence(target, witness["scramble"]) == start,
                "scramble failed to reach start")
        require(engine.apply_sequence(start, witness["solution"]) == target,
                "inverse failed to reach target")
        result = json.dumps({"solved": True, "solution": witness["solution"],
                             "statistics": {"states_examined": 0, "function_calls": 0}})
        require(engine.verify_solution(case["input"], result), "contract replay failed")
        for move in range(18):
            state = engine.apply(start, move)
            require(Counter(state) == Counter(start), "symbol count changed")
            require(engine.FUNCTIONS[move](start) == state, "named API mismatch")
            require(engine.apply(state, engine.inverse_id(move)) == start,
                    "case move round trip failed")
        for bad in ("not JSON", "null", "[]", None,
                    '{"solved":false,"solution":[]}',
                    '{"solved":true,"solution":[]}',
                    '{"solved":true,"solution":[true]}',
                    '{"solved":true,"solution":[18]}',
                    '{"solved":true,"solution":"0"}'):
            require(not engine.verify_solution(case["input"], bad), "invalid result accepted")
    solved_input = json.dumps({"start_state": engine.TARGET_STATE,
                              "target_state": engine.TARGET_STATE, "max_time_seconds": 30})
    require(engine.verify_solution(solved_input, '{"solved":true,"solution":[]}'),
            "already-solved input failed")


def serialized(cases: list[dict]) -> str:
    return json.dumps(cases, indent=2) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--output", type=Path, help="write generated cases")
    action.add_argument("--check", type=Path, help="verify an existing frozen file")
    parser.add_argument("--report", type=Path, help="save a validation report without solutions")
    args = parser.parse_args()
    engine.self_test()
    reference_tests()
    rejection_tests()
    cases, witnesses = make_cases()
    text = serialized(cases)
    require(text == serialized(make_cases()[0]), "generation is not deterministic")
    if args.check:
        loaded = json.loads(args.check.read_text())
        require(loaded == cases, "file does not match the frozen seeded cases")
        validate_cases(loaded, witnesses)
    else:
        validate_cases(cases, witnesses)
        output = args.output or Path(__file__).with_name("hidden_cases.json")
        output.write_text(text)
    report = {
        "status": "passed", "seed": SEED, "case_count": len(cases),
        "counts_by_category": {category: len(depths) for category, depths in DEPTHS},
        "generation_depths": {category: list(depths) for category, depths in DEPTHS},
        "target_state": engine.TARGET_STATE, "max_time_seconds": 30,
        "standard_reference": "https://kociemba.org/math/CubeDefs.htm",
        "checks": ["18 distinct bijections on all 54 positions",
                   "18 standard turn permutations match independent reference",
                   "inverse composition in both orders; move powers; fixed centers",
                   "20 facelets moved per turn; exact A-F multiplicities",
                   "20 unique nontrivial starts; exact solve input schema",
                   "forward and inverse witness replay for all 20 cases",
                   "360 move/inverse round trips on the hidden states",
                   "named F0-F17 match apply; malformed inputs/results rejected",
                   "deterministic generation and result-contract replay"],
        "sha256": {
            "transformations.py": hashlib.sha256(Path(engine.__file__).read_bytes()).hexdigest(),
            "hidden_cases.json_canonical": hashlib.sha256(text.encode()).hexdigest(),
        },
        "limitations": ["Generation depth is not the optimal solution length.",
                        "Reachability is certified by witness replay, not solver performance.",
                        "30 seconds is input metadata; the evaluation harness enforces it."]
    }
    if args.report:
        args.report.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps({"status": "passed", "cases": 20, "moves": 18,
                      "reachable_cases": 20, "seed": SEED}))


if __name__ == "__main__":
    main()
