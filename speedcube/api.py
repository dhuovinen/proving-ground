"""Reviewer routes for speed cube training (``/api/speedcube/*``)."""
from __future__ import annotations

import random

from . import model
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
            return 200, solve(_colors(payload), cross)
        if path == "/api/speedcube/scramble":
            moves = scramble()
            return 200, {"scramble": " ".join(moves), "colors": model.apply(model.solved_state(STANDARD), moves)}
        return 404, {"error": "Unknown speed cube route"}
    except ValueError as error:
        return 400, {"error": str(error)}
    except (RuntimeError, TimeoutError) as error:
        return 500, {"error": f"Could not solve this cube: {error}"}
