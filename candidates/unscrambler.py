#!/usr/bin/env python3
# /// script
# requires-python = ">=3.12,<3.13"
# dependencies = ["sympy==1.14.0"]
# ///
"""Learn fixed permutations through the public API; solve by group factorization.

No private engine, geometric model, case answers, or puzzle algorithm is used.
Run with uv; see MODEL_INSTRUCTIONS.md and README.md in this directory.
"""
from __future__ import annotations

import argparse
import json
import math
import time
import sys
from collections import defaultdict, deque

SYMBOLS = "ABCDEF"
SIZE = 54
MOVE_COUNT = 27
IDENTITY = tuple(range(SIZE))
DEFAULT_TARGET = "".join(c * 9 for c in SYMBOLS)
MAX_SOLUTION_MOVES = 10_000  # Current judge's documented acceptance limit.


class DeadlineExceeded(Exception):
    pass


class UnreachableState(Exception):
    pass


class Budget:
    def __init__(self, seconds, oracle):
        # Leave margin for serialization and the evaluator's process startup.
        self.started = time.monotonic()
        self.deadline = self.started + max(0, seconds * 0.95 - 0.05)
        self.oracle = oracle
        self.calls = 0
        self.examined = 0
        self.word_bound = 0

    def check(self):
        if time.monotonic() >= self.deadline:
            raise DeadlineExceeded("execution budget exhausted")

    def apply(self, state, move):
        self.check()
        self.calls += 1
        result = self.oracle(state, move)
        validate_state(result)
        self.examined += 1
        self.check()
        return result


def validate_state(state):
    if not isinstance(state, str) or len(state) != SIZE:
        raise ValueError("a state must be a 54-character string")
    if any(state.count(c) != 9 for c in SYMBOLS):
        raise ValueError("a state must contain exactly nine copies of A..F")


def compose(first, second):
    """Source->destination permutations: execute first, then second."""
    return tuple(second[i] for i in first)


def inverse(p):
    result = [0] * SIZE
    for source, destination in enumerate(p):
        result[destination] = source
    return tuple(result)


def probe_states():
    """Three balanced, valid states give all 54 positions unique signatures."""
    states = (
        "".join(SYMBOLS[i % 6] for i in range(SIZE)),
        "".join(SYMBOLS[(i // 6 + i % 6) % 6] for i in range(SIZE)),
        "".join(SYMBOLS[i // 9] for i in range(SIZE)),
    )
    return states


def learn_permutations(budget):
    probes = probe_states()
    signatures = {tuple(s[i] for s in probes): i for i in range(SIZE)}
    if len(signatures) != SIZE:
        raise AssertionError("probe signatures are not unique")
    permutations = []
    for move in range(MOVE_COUNT):
        responses = [budget.apply(s, move) for s in probes]
        p = [None] * SIZE
        for destination in range(SIZE):
            signature = tuple(s[destination] for s in responses)
            if signature not in signatures:
                raise ValueError("oracle is inconsistent with a fixed permutation")
            source = signatures[signature]
            if p[source] is not None:
                raise ValueError("oracle is not a position permutation")
            p[source] = destination
        if sorted(p) != list(IDENTITY):
            raise ValueError("oracle did not return a complete permutation")
        permutations.append(tuple(p))
    return permutations


def position_orbits(permutations):
    remaining = set(IDENTITY)
    result = []
    while remaining:
        root = min(remaining)
        orbit, queue = {root}, deque([root])
        while queue:
            point = queue.popleft()
            for p in permutations:
                image = p[point]
                if image not in orbit:
                    orbit.add(image)
                    queue.append(image)
        remaining.difference_update(orbit)
        result.append(sorted(orbit))
    return result


def invariant_partition(orbit, permutations, pair, budget):
    """Smallest invariant equivalence relation containing the supplied pair."""
    parent = {i: i for i in orbit}

    def root(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def union(a, b):
        a, b = root(a), root(b)
        if a == b:
            return False
        parent[b] = a
        return True

    if pair is not None:
        union(*pair)
    while True:
        budget.check()
        groups = defaultdict(list)
        for i in orbit:
            groups[root(i)].append(i)
        changed = False
        for block in groups.values():
            for p in permutations:
                for b in block[1:]:
                    changed = union(p[block[0]], p[b]) or changed
        if not changed:
            return sorted(groups.values())


def identifiable_blocks(orbit, permutations, target, budget):
    # Singleton classes suffice when all colors in this orbit are distinct.
    candidates = [invariant_partition(orbit, permutations, None, budget)]
    candidates.extend(invariant_partition(orbit, permutations, (orbit[0], j), budget)
                      for j in orbit[1:])
    for blocks in sorted(candidates, key=lambda bs: len(bs[0])):
        signatures = [tuple(sorted(target[i] for i in b)) for b in blocks]
        if (len(set(signatures)) == len(blocks)
                and all(len(set(sig)) == len(sig) for sig in signatures)):
            return blocks
    raise ValueError("this transformation system lacks target-identifiable blocks")


def required_permutation(start, target, permutations, budget):
    """Lift repeated symbols to unique positions using learned invariant blocks."""
    wanted = [None] * SIZE
    all_blocks = []
    for orbit in position_orbits(permutations):
        blocks = identifiable_blocks(orbit, permutations, target, budget)
        all_blocks.extend(blocks)
        lookup = {tuple(sorted(target[i] for i in b)): b for b in blocks}
        used = set()
        for block in blocks:
            signature = tuple(sorted(start[i] for i in block))
            if signature not in lookup or signature in used:
                raise UnreachableState("start has incompatible invariant-block symbols")
            used.add(signature)
            destinations = {target[i]: i for i in lookup[signature]}
            for source in block:
                wanted[source] = destinations[start[source]]
    # Seed the base with one representative per block; Schreier-Sims extends it
    # if needed. Larger blocks first keeps factorization words short.
    base = [b[0] for b in sorted(all_blocks, key=lambda b: (-len(b), b[0]))]
    return tuple(wanted), base


class WordReducer:
    """Simplify adjacent operations using only learned permutation products."""
    def __init__(self, permutations):
        lookup = {p: i for i, p in enumerate(permutations)}
        self.products = {}
        self.inverses = {}
        for i, p in enumerate(permutations):
            inv = inverse(p)
            if inv not in lookup:
                raise ValueError("every operation must have a callable inverse")
            self.inverses[i] = lookup[inv]
            for j, q in enumerate(permutations):
                product = compose(p, q)
                if product == IDENTITY:
                    self.products[i, j] = -1
                elif product in lookup:
                    self.products[i, j] = lookup[product]

    def reduce(self, word):
        result = []
        for move in word:
            while result and (result[-1], move) in self.products:
                move = self.products[result.pop(), move]
                if move == -1:
                    break
            if move != -1:
                result.append(move)
        return tuple(result)

    def invert(self, word):
        return tuple(self.inverses[i] for i in reversed(word))


def factor(permutations, wanted, base, budget):
    # This is general permutation-group machinery, not puzzle-specific logic.
    from sympy.combinatorics import Permutation, PermutationGroup

    reducer = WordReducer(permutations)
    originals = [Permutation(list(p)) for p in permutations]
    group = PermutationGroup(originals)
    budget.check()
    base, strong, expressions = group.schreier_sims_incremental(
        base=base, slp_dict=True)
    budget.check()
    words = {g: (i,) for i, g in enumerate(originals)}
    active = set()

    def expand(g):
        budget.check()
        if g.is_identity:
            return ()
        if g in words:
            return words[g]
        inv = ~g
        if inv in words:
            return reducer.invert(words[inv])
        if g not in expressions:
            if inv not in expressions:
                raise ValueError("missing strong-generator expression")
            return reducer.invert(expand(inv))
        if g in active:
            raise ValueError("cyclic strong-generator expression")
        active.add(g)
        # SymPy's SLP lists factors in reverse execution order.
        word = reducer.reduce(i for part in reversed(expressions[g])
                              for i in expand(part))
        active.remove(g)
        words[g] = word
        return word

    strong_moves = [(tuple(g.array_form), expand(g)) for g in strong]
    # Verify each expression against the learned permutations before using it.
    for p, word in strong_moves:
        check = IDENTITY
        for i in word:
            check = compose(check, permutations[i])
        if check != p:
            raise AssertionError("strong-generator expression mismatch")

    residual = wanted
    factors = []
    fixed = []
    for point in base:
        budget.check()
        moves = [(p, word) for p, word in strong_moves
                 if all(p[i] == i for i in fixed)]
        # Orbit transversals of the point stabilizer.
        transversals = {point: (IDENTITY, ())}
        queue = deque([point])
        while queue:
            budget.check()
            at = queue.popleft()
            path, word = transversals[at]
            for p, extra in moves:
                image = p[at]
                if image not in transversals:
                    transversals[image] = (
                        compose(path, p), reducer.reduce((*word, *extra)))
                    queue.append(image)
        budget.word_bound += max(len(word) for _, word in transversals.values())
        image = residual[point]
        if image not in transversals:
            raise UnreachableState("required permutation is outside the generated group")
        transversal, word = transversals[image]
        residual = compose(residual, inverse(transversal))
        budget.examined += 1
        factors.append(word)
        fixed.append(point)
    if residual != IDENTITY:
        raise UnreachableState("required permutation is outside the generated group")
    solution = reducer.reduce(i for word in reversed(factors) for i in word)
    check = IDENTITY
    for i in solution:
        check = compose(check, permutations[i])
    if check != wanted:
        raise AssertionError("factorization does not equal the required permutation")
    budget.check()
    if len(solution) > MAX_SOLUTION_MOVES:
        raise ValueError("solution exceeds the current judge's 10000-move limit")
    return list(solution)


def solve_with_oracle(value, oracle, *, diagnostic=None):
    """Injectable API for testing; production solve() supplies only public apply."""
    payload = json.loads(value)
    if not isinstance(payload, dict):
        raise ValueError("input must be a JSON object encoded as a string")
    start, target = payload["start_state"], payload["target_state"]
    validate_state(start)
    validate_state(target)
    seconds = payload["max_time_seconds"]
    if type(seconds) not in (float, int) or not math.isfinite(seconds) or seconds <= 0:
        raise ValueError("max_time_seconds must be a positive finite number")
    budget = Budget(seconds, oracle)
    solution = []
    solved = start == target
    reason = "already_solved" if solved else "not_started"
    try:
        if not solved:
            permutations = learn_permutations(budget)
            wanted, base = required_permutation(start, target, permutations, budget)
            proposed = factor(permutations, wanted, base, budget)
            # Every actual change to the input state goes through the oracle.
            current = start
            for move in proposed:
                current = budget.apply(current, move)
            if current != target:
                raise ValueError("oracle replay did not reach the target")
            solution, solved, reason = proposed, True, "solved"
    except (DeadlineExceeded, UnreachableState, ValueError, RuntimeError) as error:
        reason = f"{type(error).__name__}: {error}"
    if diagnostic is not None:
        diagnostic.update(reason=reason, elapsed_seconds=time.monotonic() - budget.started,
                          factorization_word_bound=budget.word_bound)
    return json.dumps({"solved": solved, "solution": solution,
                       "statistics": {"states_examined": budget.examined,
                                      "function_calls": budget.calls}},
                      separators=(",", ":"))


def solve(value: str) -> str:
    """Candidate entry point: JSON string in, JSON string out."""
    from transformations import apply, configure

    payload = json.loads(value)
    seconds = payload.get("max_time_seconds", 30) if isinstance(payload, dict) else 30
    # Bound each remote call; the evaluator remains the hard process deadline.
    if type(seconds) in (float, int) and math.isfinite(seconds) and seconds > 0:
        configure(timeout_seconds=max(0.001, min(2.0, seconds * 0.05)))
    return solve_with_oracle(value, apply)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start", help="54-character starting state; otherwise read JSON from stdin")
    parser.add_argument("--target", default=DEFAULT_TARGET)
    parser.add_argument("--max-time", type=float, default=30)
    parser.add_argument("--base-url", help="transformation service URL; alternatively ALGORITHM54_URL")
    args = parser.parse_args()
    from transformations import configure
    if args.base_url:
        configure(base_url=args.base_url)
    value = (json.dumps({"start_state": args.start, "target_state": args.target,
                         "max_time_seconds": args.max_time})
             if args.start is not None else sys.stdin.read())
    print(solve(value))


if __name__ == "__main__":
    main()
