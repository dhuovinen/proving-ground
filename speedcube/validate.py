"""Check that a scanned colour layout is a cube that can actually be solved."""
from __future__ import annotations

from collections import Counter

from .model import CORNERS, EDGES, FACES

COLORS = "WYROGB"
COLOR_NAMES = {"W": "white", "Y": "yellow", "R": "red", "O": "orange", "G": "green", "B": "blue"}
FACE_NAMES = {"U": "top", "R": "right", "F": "front", "D": "bottom", "L": "left", "B": "back"}


def facelet_name(index: int) -> str:
    return f"{FACE_NAMES[FACES[index // 9]]} face, sticker {index % 9 + 1}"


def _names(colors) -> str:
    return "/".join(COLOR_NAMES.get(c, c) for c in colors)


def _error(code: str, message: str, facelets=()):
    return {"code": code, "message": message, "facelets": sorted(set(facelets))}


def _parity(permutation) -> int:
    seen, parity = set(), 0
    for start in range(len(permutation)):
        if start in seen:
            continue
        length, k = 0, start
        while k not in seen:
            seen.add(k)
            k = permutation[k]
            length += 1
        parity ^= (length - 1) & 1
    return parity


def validate(colors: str) -> dict:
    """Return {"valid": bool, "errors": [...], "faces": str|None}.

    ``colors`` lists 54 colour letters (W Y R O G B) in URFDLB facelet order.
    ``faces`` is the same layout written as face letters (for kociemba) when valid.
    """
    if not isinstance(colors, str) or len(colors) != 54:
        return {"valid": False, "faces": None,
                "errors": [_error("length", "A cube needs exactly 54 stickers.")]}
    unknown = [i for i, c in enumerate(colors) if c not in COLORS]
    if unknown:
        return {"valid": False, "faces": None,
                "errors": [_error("unset", f"{len(unknown)} sticker{'s' if len(unknown) != 1 else ''} "
                                  "still need a colour.", unknown)]}

    errors = []
    counts = Counter(colors)
    wrong = {c: counts.get(c, 0) for c in COLORS if counts.get(c, 0) != 9}
    if wrong:
        detail = ", ".join(f"{COLOR_NAMES[c]} {n}" for c, n in wrong.items())
        errors.append(_error("counts", f"Each colour must appear exactly 9 times. Found: {detail}.",
                             [i for i, c in enumerate(colors) if c in wrong and wrong[c] > 9]))
    center_colors = [colors[9 * f + 4] for f in range(6)]
    if len(set(center_colors)) != 6:
        repeats = [c for c, n in Counter(center_colors).items() if n > 1]
        errors.append(_error("centers", f"Every face needs a different centre colour; {_names(repeats)} "
                             "appears on more than one centre.",
                             [9 * f + 4 for f in range(6) if center_colors[f] in repeats]))
        return {"valid": False, "faces": None, "errors": errors}

    face_of = {c: FACES[f] for f, c in enumerate(center_colors)}
    faces = "".join(face_of[c] for c in colors)
    home_corners = {tuple(FACES[i // 9] for i in piece): j for j, piece in enumerate(CORNERS)}
    home_corner_sets = {frozenset(k): j for k, j in home_corners.items()}
    home_edges = {tuple(FACES[i // 9] for i in piece): j for j, piece in enumerate(EDGES)}

    corner_perm, corner_twist, seen_corners = [], 0, {}
    for position, piece in enumerate(CORNERS):
        looks = [faces[i] for i in piece]
        shown = _names(colors[i] for i in piece)
        ud = [k for k, f in enumerate(looks) if f in "UD"]
        if len(ud) != 1 or frozenset(looks) not in home_corner_sets:
            errors.append(_error("corner", f"No corner has the colours {shown} "
                                 f"(at the {_corner_place(piece)} corner).", piece))
            continue
        k = ud[0]
        turned = tuple(looks[k:] + looks[:k])
        if turned not in home_corners:
            errors.append(_error("mirror", f"The {shown} corner at {_corner_place(piece)} is a mirror image: "
                                 "two of its stickers are swapped, so it was probably misread.", piece))
            continue
        piece_id = home_corners[turned]
        if piece_id in seen_corners:
            errors.append(_error("duplicate", f"The {shown} corner appears twice.", piece + CORNERS[seen_corners[piece_id]]))
            continue
        seen_corners[piece_id] = position
        corner_perm.append(piece_id)
        corner_twist += k

    edge_perm, edge_flip, seen_edges = [], 0, {}
    for position, piece in enumerate(EDGES):
        looks = tuple(faces[i] for i in piece)
        shown = _names(colors[i] for i in piece)
        if looks in home_edges:
            piece_id, flip = home_edges[looks], 0
        elif looks[::-1] in home_edges:
            piece_id, flip = home_edges[looks[::-1]], 1
        else:
            errors.append(_error("edge", f"No edge has the colours {shown} (at the {_edge_place(piece)} edge).", piece))
            continue
        if piece_id in seen_edges:
            errors.append(_error("duplicate", f"The {shown} edge appears twice.", piece + EDGES[seen_edges[piece_id]]))
            continue
        seen_edges[piece_id] = position
        edge_perm.append(piece_id)
        edge_flip += flip

    if not errors:
        if edge_flip % 2:
            errors.append(_error("flip", "One edge is flipped. A real cube cannot reach this by turning, so "
                                 "a sticker pair was probably read the wrong way round (or an edge was popped out)."))
        if corner_twist % 3:
            errors.append(_error("twist", "One corner is twisted. A real cube cannot reach this by turning, so "
                                 "check the corner stickers (or the cube was reassembled with a twisted corner)."))
        if _parity(corner_perm) != _parity(edge_perm):
            errors.append(_error("parity", "Two pieces are swapped. A real cube cannot reach this by turning, so "
                                 "two stickers were probably read on the wrong pieces."))
    return {"valid": not errors, "errors": errors, "faces": faces if not errors else None}


def _corner_place(piece) -> str:
    return "-".join(FACE_NAMES[FACES[i // 9]] for i in piece)


def _edge_place(piece) -> str:
    return "-".join(FACE_NAMES[FACES[i // 9]] for i in piece)
