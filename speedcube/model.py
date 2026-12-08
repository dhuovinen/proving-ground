"""Facelet model of a real 3x3 cube in standard (Singmaster) notation.

Speed cube training only. Nothing in the Proving Ground prompt builder, candidate
environment or move service may import this package.

Facelets follow the common URFDLB order (the order the ``kociemba`` package uses):
U1..U9, R1..R9, F1..F9, D1..D9, L1..L9, B1..B9, each face read row by row as seen
from outside, with U read with B at the top and D read with F at the top.
"""
from __future__ import annotations

import re
from functools import lru_cache

FACES = "URFDLB"
NORMALS = {"U": (0, 1, 0), "R": (1, 0, 0), "F": (0, 0, 1),
           "D": (0, -1, 0), "L": (-1, 0, 0), "B": (0, 0, -1)}


def pose(index: int):
    """3D position (x right, y up, z towards the viewer) and outward normal of a facelet."""
    face = FACES[index // 9]
    row, col = divmod(index % 9, 3)
    position = {
        "U": (col - 1, 1, row - 1),
        "R": (1, 1 - row, 1 - col),
        "F": (col - 1, 1 - row, 1),
        "D": (col - 1, -1, 1 - row),
        "L": (-1, 1 - row, col - 1),
        "B": (1 - col, 1 - row, -1),
    }[face]
    return position, NORMALS[face]


_POSES = [pose(i) for i in range(54)]
_INDEX = {p: i for i, p in enumerate(_POSES)}


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _quarter(v, axis):
    """Rotate v by 90 degrees clockwise as seen looking at the axis from its positive end."""
    cross = (axis[1] * v[2] - axis[2] * v[1], axis[2] * v[0] - axis[0] * v[2], axis[0] * v[1] - axis[1] * v[0])
    along = _dot(axis, v)
    return tuple(-cross[k] + axis[k] * along for k in range(3))


# family -> (axis, layers turned (as dot product with axis))
_FAMILIES = {face: (normal, {1}) for face, normal in NORMALS.items()}
_FAMILIES.update({
    "M": (NORMALS["L"], {0}), "E": (NORMALS["D"], {0}), "S": (NORMALS["F"], {0}),
    "x": (NORMALS["R"], {-1, 0, 1}), "y": (NORMALS["U"], {-1, 0, 1}), "z": (NORMALS["F"], {-1, 0, 1}),
})
_FAMILIES.update({face.lower(): (normal, {1, 0}) for face, normal in NORMALS.items()})


@lru_cache(maxsize=None)
def _quarter_source(family: str):
    """``src`` list: after the quarter turn, facelet j holds what facelet src[j] held."""
    axis, layers = _FAMILIES[family]
    src = [0] * 54
    for i, (position, normal) in enumerate(_POSES):
        if _dot(position, axis) in layers:
            position, normal = _quarter(position, axis), _quarter(normal, axis)
        src[_INDEX[(position, normal)]] = i
    return tuple(src)


def _compose(first, second):
    """Source list for applying ``first`` then ``second``."""
    return tuple(first[k] for k in second)


TOKEN = re.compile(r"^([URFDLBMESxyzurfdlb])(w?)(2'|2|'|’|′)?$")


def parse(sequence: str | list[str]) -> list[str]:
    """Split and normalise a move sequence ("R U R' U'", "Rw2", "x'") into tokens."""
    tokens = sequence.split() if isinstance(sequence, str) else list(sequence)
    out = []
    for raw in tokens:
        match = TOKEN.match(raw.strip("()"))
        if not match:
            raise ValueError(f"Unknown move {raw!r}")
        family, wide, power = match.groups()
        if wide:
            if family not in FACES:
                raise ValueError(f"Unknown move {raw!r}")
            family = family.lower()
        power = {None: "", "2": "2", "2'": "2", "'": "'", "’": "'", "′": "'"}[power]
        out.append(family + power)
    return out


@lru_cache(maxsize=None)
def move_source(token: str):
    family, power = token[0], token[1:]
    quarter = _quarter_source(family)
    turns = {"": 1, "2": 2, "'": 3}[power]
    src = tuple(range(54))
    for _ in range(turns):
        src = _compose(src, quarter)
    return src


def apply(state: str, sequence) -> str:
    for token in parse(sequence) if isinstance(sequence, str) else sequence:
        src = move_source(token)
        state = "".join(state[k] for k in src)
    return state


def states_after(state: str, tokens: list[str]) -> list[str]:
    out = []
    for token in tokens:
        state = apply(state, [token])
        out.append(state)
    return out


def invert(tokens: list[str]) -> list[str]:
    flip = {"": "'", "'": "", "2": "2"}
    return [t[0] + flip[t[1:]] for t in reversed(tokens)]


def is_rotation(token: str) -> bool:
    return token[0] in "xyz"


def centers(state: str) -> str:
    return "".join(state[9 * f + 4] for f in range(6))


def solved_state(center_colors: str) -> str:
    return "".join(c * 9 for c in center_colors)


def is_solved(state: str) -> bool:
    return all(len(set(state[9 * f:9 * f + 9])) == 1 for f in range(6))


def _cubies():
    by_position: dict[tuple, list[int]] = {}
    for i, (position, _normal) in enumerate(_POSES):
        by_position.setdefault(position, []).append(i)
    corners, edges = [], []
    for position, facelets in by_position.items():
        # Order each piece's facelets U/D first, then clockwise (the kociemba convention).
        if len(facelets) == 3:
            corners.append(_clockwise(position, facelets))
        elif len(facelets) == 2:
            edges.append(tuple(sorted(facelets, key=lambda i: "UDFBRL".index(FACES[i // 9]))))
    return corners, edges


def _clockwise(position, facelets):
    first = next(i for i in facelets if FACES[i // 9] in "UD")
    rest = [i for i in facelets if i != first]
    a, b = _POSES[rest[0]][1], _POSES[rest[1]][1]
    n = _POSES[first][1]
    cross = (n[1] * a[2] - n[2] * a[1], n[2] * a[0] - n[0] * a[2], n[0] * a[1] - n[1] * a[0])
    # Clockwise seen from outside (e.g. U -> R -> F at the URF corner) gives (n x a) . b < 0.
    if _dot(cross, b) > 0:
        rest.reverse()
    return (first, *rest)


CORNERS, EDGES = _cubies()
CORNER_FACELETS = [i for piece in CORNERS for i in piece]
EDGE_FACELETS = [i for piece in EDGES for i in piece]
