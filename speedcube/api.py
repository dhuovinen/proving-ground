"""Reviewer routes for speed cube training (``/api/speedcube/*``)."""
from __future__ import annotations

import random

from . import model
from .algorithms import OLL, PLL
from .solver import solve
from .validate import COLORS, validate

STANDARD = "WRGYOB"  # centres: white top, red right, green front, yellow bottom, orange left, blue back
AXIS = {"U": 0, "D": 0, "R": 1, "L": 1, "F": 2, "B": 2}


def scramble(length: int = 20, rng=random) -> list[str]:
    """Random face turns, never turning the same face twice or one axis three times in a row."""
    moves: list[str] = []
    while len(moves) < length:
        face = rng.choice("URFDLB")
        if moves and moves[-1][0] == face:
            continue
        if len(moves) >= 2 and AXIS[moves[-1][0]] == AXIS[moves[-2][0]] == AXIS[face]:
            continue
        moves.append(face + rng.choice(["", "2", "'"]))
    return moves


def _colors(payload) -> str:
    colors = payload.get("colors")
    if not isinstance(colors, str):
        raise ValueError("Provide colors as a 54-letter string")
    return colors.strip().upper()


def _merge(tokens: list[str]) -> list[str]:
    """Combine neighbouring turns of the same face (U U2 -> U')."""
    out: list[str] = []
    for token in tokens:
        if out and out[-1][0] == token[0]:
            quarter = {"": 1, "2": 2, "'": 3}
            total = (quarter[out.pop()[1:]] + quarter[token[1:]]) % 4
            if total:
                out.append(token[0] + {1: "", 2: "2", 3: "'"}[total])
        else:
            out.append(token)
    return out


def last_layer_scramble(rng=random) -> list[str]:
    """Setup moves, done with yellow on top, that leave only the last layer unsolved.

    Built from undone OLL and PLL algorithms, so the first two layers stay solved; one in
    twenty-two has no PLL and one in fifty-eight has no OLL, as on a real solve.
    """
    auf = lambda: [rng.choice(["", "U", "U2", "U'"])] if rng.random() < 0.75 else [""]
    pll = rng.choice([None, *PLL])
    oll = rng.choice([None, *OLL])
    tokens = auf()
    if pll:
        tokens += model.invert(model.parse(pll[2])) + auf()
    if oll:
        tokens += model.invert(model.parse(oll[2])) + auf()
    tokens = _merge([t for t in tokens if t])
    if not tokens or all(t[0] == "U" for t in tokens):
        return last_layer_scramble(rng)  # already solved apart from a U turn: try again
    return tokens


def handle(path: str, payload: dict):
    """Return (status, body) for a speed cube POST route."""
    try:
        if path == "/api/speedcube/validate":
            result = validate(_colors(payload))
            result.pop("faces", None)
            return 200, result
        if path == "/api/speedcube/solve":
            cross = payload.get("cross_color", "W")
            if cross != "auto" and cross not in COLORS:
                raise ValueError("cross_color must be a colour letter or 'auto'")
            last_layer = payload.get("last_layer", "1look")
            if last_layer not in ("1look", "2look"):
                raise ValueError("last_layer must be '1look' or '2look'")
            return 200, solve(_colors(payload), cross, last_layer)
        if path == "/api/speedcube/scramble":
            if payload.get("kind") == "last_layer":
                # Done holding yellow on top and blue in front; the net shows white on top, so turn back.
                moves = last_layer_scramble()
                colors = model.apply(model.solved_state(STANDARD), ["x2", *moves, "x2"])
                return 200, {"scramble": " ".join(moves), "colors": colors, "kind": "last_layer",
                             "hold": "yellow on top, blue in front"}
            moves = scramble()
            return 200, {"scramble": " ".join(moves), "colors": model.apply(model.solved_state(STANDARD), moves),
                         "kind": "full", "hold": "white on top, green in front"}
        return 404, {"error": "Unknown speed cube route"}
    except ValueError as error:
        return 400, {"error": str(error)}
    except (RuntimeError, TimeoutError) as error:
        return 500, {"error": f"Could not solve this cube: {error}"}
