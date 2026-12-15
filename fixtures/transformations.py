#!/usr/bin/env python3
"""Frozen Algorithm-54 transformations. Python 3.12; standard library only.

Each F0..F17 accepts/returns a 54-character state with nine copies of A..F.
apply(state, id) is the candidate-facing API. No case data or solver is included.
Permutations use destination -> source indexing; states are never mutated.
See README.md for the trusted evaluator's representation and move mapping.
"""
from __future__ import annotations

import argparse
import json
import math
from collections.abc import Iterable

SYMBOLS = "ABCDEF"
TARGET_STATE = "".join(symbol * 9 for symbol in SYMBOLS)
_IDENTITY = tuple(range(54))
_BASE_PERMUTATIONS = (
    (6, 3, 0, 7, 4, 1, 8, 5, 2, 45, 46, 47, 12, 13, 14, 15, 16, 17, 9, 10, 11, 21, 22, 23, 24, 25, 26, 27, 28, 29, 30, 31, 32, 33, 34, 35, 18, 19, 20, 39, 40, 41, 42, 43, 44, 36, 37, 38, 48, 49, 50, 51, 52, 53),
    (0, 1, 20, 3, 4, 23, 6, 7, 26, 15, 12, 9, 16, 13, 10, 17, 14, 11, 18, 19, 29, 21, 22, 32, 24, 25, 35, 27, 28, 51, 30, 31, 48, 33, 34, 45, 36, 37, 38, 39, 40, 41, 42, 43, 44, 8, 46, 47, 5, 49, 50, 2, 52, 53),
    (0, 1, 2, 3, 4, 5, 44, 41, 38, 6, 10, 11, 7, 13, 14, 8, 16, 17, 24, 21, 18, 25, 22, 19, 26, 23, 20, 15, 12, 9, 30, 31, 32, 33, 34, 35, 36, 37, 27, 39, 40, 28, 42, 43, 29, 45, 46, 47, 48, 49, 50, 51, 52, 53),
    (0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 24, 25, 26, 18, 19, 20, 21, 22, 23, 42, 43, 44, 33, 30, 27, 34, 31, 28, 35, 32, 29, 36, 37, 38, 39, 40, 41, 51, 52, 53, 45, 46, 47, 48, 49, 50, 15, 16, 17),
    (53, 1, 2, 50, 4, 5, 47, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 0, 19, 20, 3, 22, 23, 6, 25, 26, 18, 28, 29, 21, 31, 32, 24, 34, 35, 42, 39, 36, 43, 40, 37, 44, 41, 38, 45, 46, 33, 48, 49, 30, 51, 52, 27),
    (11, 14, 17, 3, 4, 5, 6, 7, 8, 9, 10, 35, 12, 13, 34, 15, 16, 33, 18, 19, 20, 21, 22, 23, 24, 25, 26, 27, 28, 29, 30, 31, 32, 36, 39, 42, 2, 37, 38, 1, 40, 41, 0, 43, 44, 51, 48, 45, 52, 49, 46, 53, 50, 47),
)

def _compose(first: tuple[int, ...], second: tuple[int, ...]) -> tuple[int, ...]:
    return tuple(first[second[i]] for i in range(54))


PERMUTATIONS = tuple(
    p
    for quarter in _BASE_PERMUTATIONS
    for p in (quarter, _compose(quarter, quarter),
              _compose(_compose(quarter, quarter), quarter))
)
INVERSE_IDS = tuple(3 * (i // 3) + (2, 1, 0)[i % 3] for i in range(18))


def validate_state(state: str) -> None:
    """Validate the representation, not membership of a reachable orbit."""
    if not isinstance(state, str):
        raise TypeError("state must be a string")
    if len(state) != 54 or any(state.count(symbol) != 9 for symbol in SYMBOLS):
        raise ValueError("state must have exactly 54 characters: nine each of A..F")


def _validate_id(function_id: int) -> None:
    if type(function_id) is not int:
        raise TypeError("function_id must be an integer (not bool)")
    if not 0 <= function_id < 18:
        raise ValueError("function_id must be between 0 and 17")


def apply(state: str, function_id: int) -> str:
    """Return the result of one frozen transformation F0..F17."""
    validate_state(state)
    _validate_id(function_id)
    return "".join(state[source] for source in PERMUTATIONS[function_id])


def apply_sequence(state: str, function_ids: Iterable[int]) -> str:
    """Apply identifiers in execution order, validating even an empty sequence."""
    validate_state(state)
    for function_id in function_ids:
        state = apply(state, function_id)
    return state


def inverse_id(function_id: int) -> int:
    _validate_id(function_id)
    return INVERSE_IDS[function_id]


def inverse_sequence(function_ids: Iterable[int]) -> list[int]:
    return [inverse_id(i) for i in reversed(list(function_ids))]


def parse_input(value: str) -> dict:
    """Decode the value passed to solve(value: str) -> str."""
    if not isinstance(value, str):
        raise TypeError("solve input must be a JSON-encoded string")
    payload = json.loads(value)
    if not isinstance(payload, dict):
        raise ValueError("input JSON must be an object")
    for key in ("start_state", "target_state", "max_time_seconds"):
        if key not in payload:
            raise ValueError(f"missing input field: {key}")
    validate_state(payload["start_state"])
    validate_state(payload["target_state"])
    limit = payload["max_time_seconds"]
    if type(limit) not in (int, float) or not math.isfinite(limit) or limit <= 0:
        raise ValueError("max_time_seconds must be a positive finite number")
    return payload


def verify_solution(value: str, result: str) -> bool:
    """Replay a solve() result. Return False for failure or malformed output.

    Timing and reported diagnostic counters are not verified here; an external
    evaluation harness must enforce the time limit in an isolated process.
    """
    payload = parse_input(value)
    if not isinstance(result, str):
        return False
    try:
        output = json.loads(result)
        if not isinstance(output, dict) or output.get("solved") is not True:
            return False
        solution = output.get("solution")
        if not isinstance(solution, list):
            return False
        return apply_sequence(payload["start_state"], solution) == payload["target_state"]
    except (TypeError, ValueError):
        return False


def self_test() -> None:
    """Check all 54 positions, even when stickers have repeated symbols."""
    if len(PERMUTATIONS) != 18 or len(set(PERMUTATIONS)) != 18:
        raise AssertionError("expected 18 distinct permutations")
    centers = (4, 13, 22, 31, 40, 49)
    for i, p in enumerate(PERMUTATIONS):
        if tuple(sorted(p)) != _IDENTITY:
            raise AssertionError(f"F{i} is not a permutation")
        if any(p[c] != c for c in centers):
            raise AssertionError(f"F{i} moved a center")
        inverse = PERMUTATIONS[inverse_id(i)]
        if _compose(p, inverse) != _IDENTITY or _compose(inverse, p) != _IDENTITY:
            raise AssertionError(f"F{i} failed inverse round trip")
        order = 2 if i % 3 == 1 else 4
        power = _IDENTITY
        for _ in range(order):
            power = _compose(power, p)
        if power != _IDENTITY:
            raise AssertionError(f"F{i} failed its order test")
        expected_moved = 20
        if sum(a != b for a, b in enumerate(p)) != expected_moved:
            raise AssertionError(f"F{i} must move 20 facelets")
        state = apply(TARGET_STATE, i)
        validate_state(state)
        if apply(state, inverse_id(i)) != TARGET_STATE:
            raise AssertionError(f"F{i} failed state round trip")
    for group in range(6):
        quarter, half, backward = PERMUTATIONS[group * 3:group * 3 + 3]
        if _compose(quarter, quarter) != half or _compose(half, quarter) != backward:
            raise AssertionError("quarter/half/inverse mismatch")


def F0(state: str) -> str:
    return apply(state, 0)


def F1(state: str) -> str:
    return apply(state, 1)


def F2(state: str) -> str:
    return apply(state, 2)


def F3(state: str) -> str:
    return apply(state, 3)


def F4(state: str) -> str:
    return apply(state, 4)


def F5(state: str) -> str:
    return apply(state, 5)


def F6(state: str) -> str:
    return apply(state, 6)


def F7(state: str) -> str:
    return apply(state, 7)


def F8(state: str) -> str:
    return apply(state, 8)


def F9(state: str) -> str:
    return apply(state, 9)


def F10(state: str) -> str:
    return apply(state, 10)


def F11(state: str) -> str:
    return apply(state, 11)


def F12(state: str) -> str:
    return apply(state, 12)


def F13(state: str) -> str:
    return apply(state, 13)


def F14(state: str) -> str:
    return apply(state, 14)


def F15(state: str) -> str:
    return apply(state, 15)


def F16(state: str) -> str:
    return apply(state, 16)


def F17(state: str) -> str:
    return apply(state, 17)


FUNCTIONS = (F0, F1, F2, F3, F4, F5, F6, F7, F8, F9, F10, F11, F12, F13, F14, F15, F16, F17)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--self-test", action="store_true")
    parser.add_argument("--state", help="54-character input state")
    parser.add_argument("--moves", nargs="*", type=int, default=[])
    args = parser.parse_args()
    if args.self_test:
        self_test()
        print("PASS: 18 moves; full permutations, inverses, orders and symbol counts")
    if args.state is not None:
        print(apply_sequence(args.state, args.moves))
    elif not args.self_test:
        parser.error("provide --self-test or --state")


if __name__ == "__main__":
    main()
