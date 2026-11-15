"""Human CFOP solutions (cross, F2L, OLL, PLL) and a short Kociemba solution."""
from __future__ import annotations

import threading
import time

from . import model as m
from .algorithms import OLL, PLL
from .validate import COLOR_NAMES, validate

FACE_MOVES = [f + p for f in "URFDLB" for p in ("", "2", "'")]
F2L_MOVES = [f + p for f in "URLF" for p in ("", "2", "'")]
AUF = [[], ["U"], ["U2"], ["U'"]]
OPPOSITE = {"U": "D", "D": "U", "R": "L", "L": "R", "F": "B", "B": "F"}
# Rotation that brings the face currently at the key position to the bottom.
TO_BOTTOM = {"D": [], "U": ["x2"], "F": ["x'"], "B": ["x"], "R": ["z"], "L": ["z'"]}
SLOT_NAMES = {"FR": "front-right", "FL": "front-left", "BL": "back-left", "BR": "back-right"}
# y turns that bring each slot to the front right.
SLOT_TO_FR = {"FR": [], "BR": ["y"], "BL": ["y2"], "FL": ["y'"]}

_EDGE_CODE = {f: k for k, f in enumerate(m.EDGE_FACELETS)}
_CORNER_CODE = {f: k for k, f in enumerate(m.CORNER_FACELETS)}
_FACELET_AT = {}  # (face, row, col) -> index
for _i in range(54):
    _FACELET_AT[(m.FACES[_i // 9], (_i % 9) // 3, _i % 3)] = _i


def _at(face, row, col):
    return _FACELET_AT[(face, row, col)]


# Cross edges (bottom sticker, side sticker) and F2L slots (corner bottom sticker,
# corner side stickers, edge stickers), as facelet indices in the solving frame.
CROSS = [(_at("D", 0, 1), _at("F", 2, 1)), (_at("D", 1, 2), _at("R", 2, 1)),
         (_at("D", 2, 1), _at("B", 2, 1)), (_at("D", 1, 0), _at("L", 2, 1))]
SLOTS = {
    "FR": (_at("D", 0, 2), (_at("F", 2, 2), _at("R", 2, 0)), (_at("F", 1, 2), _at("R", 1, 0))),
    "FL": (_at("D", 0, 0), (_at("F", 2, 0), _at("L", 2, 2)), (_at("F", 1, 0), _at("L", 1, 2))),
    "BL": (_at("D", 2, 0), (_at("B", 2, 2), _at("L", 2, 0)), (_at("B", 1, 2), _at("L", 1, 0))),
    "BR": (_at("D", 2, 2), (_at("B", 2, 0), _at("R", 2, 2)), (_at("B", 1, 0), _at("R", 1, 2))),
}


def _destinations(token):
    src = m.move_source(token)
    dest = [0] * 54
    for j, i in enumerate(src):
        dest[i] = j
    return dest


_TABLES = {}


def _tables(token):
    if token not in _TABLES:
        dest = _destinations(token)
        _TABLES[token] = (tuple(_EDGE_CODE[dest[f]] for f in m.EDGE_FACELETS),
                          tuple(_CORNER_CODE[dest[f]] for f in m.CORNER_FACELETS))
    return _TABLES[token]


def _locate(state, colors, ref_color, pieces):
    wanted = set(colors)
    for piece in pieces:
        if {state[i] for i in piece} == wanted:
            return next(i for i in piece if state[i] == ref_color)
    raise ValueError("piece not found")


# --- cross distance table ---------------------------------------------------------------
_CROSS_LOCK = threading.Lock()
_CROSS_DIST: bytearray | None = None
_CROSS_GOAL = tuple(_EDGE_CODE[d] for d, _s in CROSS)


def _cross_index(a, b, c, d):
    return ((a * 24 + b) * 24 + c) * 24 + d


def cross_table() -> bytearray:
    """Exact move counts to solve the four bottom-cross edges, for every arrangement."""
    global _CROSS_DIST
    with _CROSS_LOCK:
        if _CROSS_DIST is None:
            dist = bytearray(b"\xff") * (24 ** 4)
            tables = [_tables(t)[0] for t in FACE_MOVES]
            goal = _cross_index(*_CROSS_GOAL)
            dist[goal] = 0
            frontier, depth = [goal], 0
            while frontier:
                depth += 1
                nxt = []
                for index in frontier:
                    rest, d = divmod(index, 24)
                    rest, c = divmod(rest, 24)
                    a, b = divmod(rest, 24)
                    for t in tables:
                        n = ((t[a] * 24 + t[b]) * 24 + t[c]) * 24 + t[d]
                        if dist[n] == 255:
                            dist[n] = depth
                            nxt.append(n)
                frontier = nxt
            _CROSS_DIST = dist
    return _CROSS_DIST


_PAIR_DIST = {}


def _pair_table(slot):
    """Moves (with the F2L move set) to solve one corner/edge pair, ignoring everything else."""
    if slot not in _PAIR_DIST:
        corner_ref, _sides, edge = SLOTS[slot]
        goal = _CORNER_CODE[corner_ref] * 24 + _EDGE_CODE[edge[0]]
        dist = bytearray(b"\xff") * 576
        dist[goal] = 0
        frontier, depth = [goal], 0
        tables = [_tables(t) for t in F2L_MOVES]
        while frontier:
            depth += 1
            nxt = []
            for index in frontier:
                c, e = divmod(index, 24)
                for et, ct in tables:
                    n = ct[c] * 24 + et[e]
                    if dist[n] == 255:
                        dist[n] = depth
                        nxt.append(n)
            frontier = nxt
        _PAIR_DIST[slot] = dist
    return _PAIR_DIST[slot]


# --- stages ---------------------------------------------------------------------------------
def _solve_cross(state):
    dist = cross_table()
    solved = m.solved_state(m.centers(state))
    codes = [_EDGE_CODE[_locate(state, (solved[d], solved[s]), solved[d], m.EDGES)] for d, s in CROSS]
    moves, last = [], None
    tables = [(t, _tables(t)[0]) for t in FACE_MOVES]
    while dist[_cross_index(*codes)]:
        here = dist[_cross_index(*codes)]
        for token, table in tables:
            if token[0] == last:
                continue
            nxt = [table[c] for c in codes]
            if dist[_cross_index(*nxt)] == here - 1:
                moves.append(token)
                codes, last = nxt, token[0]
                break
    return moves


class _PairSearch:
    """IDA* for one F2L pair at the front-right slot, keeping the cross and solved pairs."""

    def __init__(self, state, solved_slots, node_limit=400_000):
        solved = m.solved_state(m.centers(state))
        self.edges, self.corners, self.pair_slots = [], [], []
        for d, s in CROSS:
            self.edges.append(_EDGE_CODE[_locate(state, (solved[d], solved[s]), solved[d], m.EDGES)])
        for slot in ["FR", *solved_slots]:
            corner_ref, sides, edge = SLOTS[slot]
            colors = (solved[corner_ref], solved[sides[0]], solved[sides[1]])
            self.corners.append(_CORNER_CODE[_locate(state, colors, solved[corner_ref], m.CORNERS)])
            self.edges.append(_EDGE_CODE[_locate(state, (solved[edge[0]], solved[edge[1]]), solved[edge[0]], m.EDGES)])
            self.pair_slots.append(_pair_table(slot))
        self.cross = cross_table()
        self.moves = [(t, *_tables(t)) for t in F2L_MOVES]
        self.nodes, self.node_limit = 0, node_limit

    def h(self, edges, corners):
        value = self.cross[_cross_index(edges[0], edges[1], edges[2], edges[3])]
        for k, table in enumerate(self.pair_slots):
            v = table[corners[k] * 24 + edges[4 + k]]
            if v > value:
                value = v
        return value

    def run(self, bound):
        self.path = []
        return self._dfs(self.edges, self.corners, bound, None)

    def _dfs(self, edges, corners, remaining, last):
        h = self.h(edges, corners)
        if h == 0:
            return True
        if h > remaining:
            return False
        self.nodes += 1
        if self.nodes > self.node_limit:
            raise TimeoutError
        for token, et, ct in self.moves:
            face = token[0]
            if face == last or (last == OPPOSITE[face] and face in "LB"):
                continue
            self.path.append(token)
            if self._dfs([et[e] for e in edges], [ct[c] for c in corners], remaining - 1, face):
                return True
            self.path.pop()
        return False


def _pair_names(state, slot):
    solved = m.solved_state(m.centers(state))
    corner_ref, sides, edge = SLOTS[slot]
    corner = [solved[corner_ref], solved[sides[0]], solved[sides[1]]]
    return ("–".join(COLOR_NAMES[c] for c in corner), "–".join(COLOR_NAMES[solved[i]] for i in edge))


def _slot_solved(state, slot):
    corner_ref, sides, edge = SLOTS[slot]
    solved = m.solved_state(m.centers(state))
    return all(state[i] == solved[i] for i in (corner_ref, *sides, *edge))


def _slot_colors(state, slot):
    _corner_ref, sides, _edge = SLOTS[slot]
    return frozenset(state[9 * (i // 9) + 4] for i in sides)


def _solve_f2l(state, deadline):
    """Greedy: at each step insert whichever pair has the shortest solution."""
    steps = []
    while True:
        open_slots = [s for s in SLOTS if not _slot_solved(state, s)]
        if not open_slots:
            return steps, state
        # Each candidate: rotate so the slot is front-right, then search.
        candidates = []
        for slot in open_slots:
            rotation = SLOT_TO_FR[slot]
            turned = m.apply(state, rotation)
            solved_now = [s for s in SLOTS if s != "FR" and _slot_solved(turned, s)]
            candidates.append((slot, rotation, turned, _PairSearch(turned, solved_now)))
        found = None
        for bound in range(0, 20):
            for slot, rotation, turned, search in candidates:
                try:
                    if search.run(bound):
                        found = (slot, rotation, turned, list(search.path))
                        break
                except TimeoutError:
                    continue
                if time.monotonic() > deadline:
                    raise TimeoutError("F2L search took too long")
            if found:
                break
        if not found:
            raise RuntimeError("no F2L solution found")
        slot, rotation, turned, path = found
        corner, edge = _pair_names(turned, "FR")
        steps.append({"slot": slot, "rotation": rotation, "moves": path, "corner": corner, "edge": edge})
        state = m.apply(turned, path)


def _solve_oll(state):
    if all(c == state[4] for c in state[:9]):
        return None, []
    best = None
    for pre in AUF:
        for number, group, alg in OLL:
            tokens = m.parse(alg)
            after = m.apply(state, pre + tokens)
            if all(c == after[4] for c in after[:9]):
                if best is None or len(pre) + len(tokens) < len(best[1]) + len(best[2]):
                    best = ((number, group), pre, tokens)
    if best is None:
        raise RuntimeError("OLL case not recognised")
    return best[0], best[1] + best[2]


def _solve_pll(state):
    for post in AUF:
        if m.is_solved(m.apply(state, post)):
            return None, post
    best = None
    for pre in AUF:
        for name, effect, alg in PLL:
            tokens = m.parse(alg)
            after = m.apply(state, pre + tokens)
            for post in AUF:
                if m.is_solved(m.apply(after, post)):
                    total = pre + tokens + post
                    if best is None or len(total) < len(best[1]):
                        best = ((name, effect), total, pre, post)
    if best is None:
        raise RuntimeError("PLL case not recognised")
    return best[0], best[1], best[2], best[3]


def _last_layer_one_look(state):
    """Full OLL then full PLL: two algorithms, 78 to learn."""
    steps = []
    oll_case, oll_moves = _solve_oll(state)
    top = _color(state[4])
    if oll_case is None:
        steps.append(_step("oll", "OLL skip", [], state,
                           f"The top is already all {top}, so there is nothing to orient. Lucky!", case=None))
    else:
        number, group = oll_case
        setup = next((p for p in AUF[1:] if oll_moves[:len(p)] == p), [])
        setup_text = f"First turn the top ({setup[0]}) so the case is held the way the algorithm expects. " if setup else ""
        steps.append(_step("oll", f"OLL {number} · {group}", oll_moves, state,
                           f"{setup_text}Orient the last layer: one algorithm turns every {top} sticker to the top "
                           f"without disturbing the first two layers. Recognise the case by the {top} pattern on "
                           f"top and on the sides; this one is OLL {number}, from the {group.lower()} group.",
                           case={"set": "OLL", "number": number, "name": f"OLL {number}", "group": group}))
        state = m.apply(state, oll_moves)

    pll = _solve_pll(state)
    if pll[0] is None:
        auf = pll[1]
        text = "Every piece is already in place." + (f" Finish by turning the top ({auf[0]})." if auf else "")
        steps.append(_step("pll", "PLL skip", auf, state, text, case=None))
        state = m.apply(state, auf)
    else:
        (name, effect), tokens, pre, post = pll
        parts = []
        if pre:
            parts.append(f"turn the top ({pre[0]}) to set up the case")
        parts.append(f"run the {name} permutation, which {effect}")
        if post:
            parts.append(f"finish with {post[0]} to line up the top layer")
        steps.append(_step("pll", f"PLL · {name} perm", tokens, state,
                           "Permute the last layer: the top is all one colour but the pieces are in the wrong places. "
                           + "; ".join(parts).capitalize() + ". Recognise PLLs by the \"headlights\" (matching "
                           "corner stickers) and edge colours on the sides.",
                           case={"set": "PLL", "name": f"{name} perm"}))
        state = m.apply(state, tokens)
    return steps, state


def _best(state, algs, goal, posts=([],)):
    """Shortest pre-AUF + algorithm (+ post-AUF) from ``algs`` [(label, tokens)] that reaches ``goal``."""
    best = None
    for pre in AUF:
        for label, tokens in algs:
            after = m.apply(state, pre + tokens)
            for post in posts:
                if goal(m.apply(after, post) if post else after):
                    total = pre + tokens + post
                    if best is None or len(total) < len(best[1]):
                        best = (label, total, pre, post)
    if best is None:
        raise RuntimeError("last-layer case not recognised")
    return best


def _edges_oriented(state):
    return all(state[i] == state[4] for i in (1, 3, 5, 7))


def _top_oriented(state):
    return all(c == state[4] for c in state[:9])


def _corners_permuted(state):
    """Top corners in place relative to each other: some U turn lines them all up."""
    for post in AUF:
        after = m.apply(state, post)
        if all(after[9 * f] == after[9 * f + 4] == after[9 * f + 2] for f in (1, 2, 4, 5)):
            return True
    return False


def _last_layer_two_look(state):
    """Beginner last layer: cross, corners up, corners in place, edges in place (10 algorithms)."""
    from .algorithms import TWO_LOOK_OLL_CORNERS, TWO_LOOK_OLL_EDGES, TWO_LOOK_PLL_CORNERS, TWO_LOOK_PLL_EDGES

    steps, top = [], _color(state[4])

    def setup_text(pre):
        return f"First turn the top ({pre[0]}) so the case is held the way the algorithm expects. " if pre else ""

    if _edges_oriented(state):
        steps.append(_step("oll", f"OLL 1 of 2 · {top} cross", [], state,
                           f"The {top} cross is already on top, so go straight to the corners.", case=None))
    else:
        label, tokens, pre, _ = _best(state, [(n, m.parse(a)) for n, a in TWO_LOOK_OLL_EDGES], _edges_oriented)
        steps.append(_step("oll", f"OLL 1 of 2 · {top} cross ({label})", tokens, state,
                           f"{setup_text(pre)}Make a {top} cross on top. Look only at the four {top} edge stickers on "
                           f"top: a dot (none), an L shape (two next to each other, held at the back and left) or a "
                           f"line (held left to right). This case is the {label.lower()}.",
                           case={"set": "2-look OLL", "name": label}))
        state = m.apply(state, tokens)

    if _top_oriented(state):
        steps.append(_step("oll", "OLL 2 of 2 · corners", [], state,
                           f"All the {top} corners already face up.", case=None))
    else:
        label, tokens, pre, _ = _best(state, [(n, m.parse(a)) for n, a in TWO_LOOK_OLL_CORNERS], _top_oriented)
        steps.append(_step("oll", f"OLL 2 of 2 · corners ({label})", tokens, state,
                           f"{setup_text(pre)}Turn the {top} corners up. With the cross made there are 7 cases, "
                           f"named after the {top} stickers on the sides; this one is the {label}. Sune and "
                           "Anti-Sune come up most, so learn them first.",
                           case={"set": "2-look OLL", "name": label}))
        state = m.apply(state, tokens)

    if _corners_permuted(state):
        steps.append(_step("pll", "PLL 1 of 2 · corners", [], state,
                           "The corners are already in the right places relative to each other "
                           "(headlights on every side).", case=None))
    else:
        algs = [(f"{name}|{perm}", m.parse(a)) for name, perm, a in TWO_LOOK_PLL_CORNERS]
        label, tokens, pre, _ = _best(state, algs, _corners_permuted)
        name, perm = label.split("|")
        where = ("Hold the side with the headlights (two matching corner stickers) on the left"
                 if perm == "T" else "No side has headlights, so two diagonal corners need swapping")
        steps.append(_step("pll", f"PLL 1 of 2 · corners ({perm} perm)", tokens, state,
                           f"{setup_text(pre)}Put the corners in place. {where}, then do the {perm} perm. "
                           f"Case: {name.lower()}.",
                           case={"set": "2-look PLL", "name": f"{perm} perm"}))
        state = m.apply(state, tokens)

    if m.is_solved(state):
        steps.append(_step("pll", "PLL 2 of 2 · edges", [], state, "Solved: the edges were already in place.", case=None))
    else:
        algs = [(n, m.parse(a)) for n, a in TWO_LOOK_PLL_EDGES] + [("AUF", [])]
        label, tokens, pre, post = _best(state, algs, m.is_solved, posts=AUF)
        finish = f" Finish with {post[0]} to line up the top layer." if post else ""
        if label == "AUF":
            steps.append(_step("pll", "PLL 2 of 2 · edges", tokens, state,
                               f"The edges are already in place: just turn the top ({tokens[0]}).", case=None))
        else:
            steps.append(_step("pll", f"PLL 2 of 2 · edges ({label} perm)", tokens, state,
                               f"{setup_text(pre)}Cycle the edges with the {label} perm. Look for a side whose "
                               "edge already matches its corners (the solved bar) and hold it at the back for Ua "
                               f"and Ub; H and Z have no solved bar.{finish}",
                               case={"set": "2-look PLL", "name": f"{label} perm"}))
        state = m.apply(state, tokens)
    return steps, state


def _turn_count(tokens):
    return sum(1 for t in tokens if not m.is_rotation(t))


def _step(stage, title, tokens, start, explanation, **extra):
    states = m.states_after(start, tokens)
    return {"stage": stage, "title": title, "moves": tokens, "notation": " ".join(tokens),
            "turns": _turn_count(tokens), "explanation": explanation, "start": start,
            "states": states, **extra}


def _color(c):
    return COLOR_NAMES[c]


def cfop(colors: str, cross_color: str = "W", time_limit: float = 20.0, last_layer: str = "1look") -> dict:
    """Step-by-step CFOP solution for a validated colour layout.

    ``cross_color`` is a colour letter, or "auto" for the colour with the shortest cross.
    ``last_layer`` is "1look" (full OLL and PLL) or "2look" (the beginner 10-algorithm set).
    """
    if last_layer not in ("1look", "2look"):
        raise ValueError("last_layer must be '1look' or '2look'")
    deadline = time.monotonic() + time_limit
    if cross_color == "auto":
        options = []
        for c in m.centers(colors):
            face = m.FACES[m.centers(colors).index(c)]
            options.append((len(_solve_cross(m.apply(colors, TO_BOTTOM[face]))), c))
        cross_color = min(options)[1]
    center_colors = m.centers(colors)
    if cross_color not in center_colors:
        raise ValueError("cross colour must be one of the centre colours")
    steps = []
    hold = TO_BOTTOM[m.FACES[center_colors.index(cross_color)]]
    state = colors
    after_hold = m.apply(state, hold)
    held = m.centers(after_hold)
    hold_text = (f"Hold the cube with {_color(held[3])} on the bottom, {_color(held[0])} on top and "
                 f"{_color(held[2])} facing you. CFOP builds the first two layers from the bottom up, so the "
                 f"{_color(cross_color)} cross starts on the bottom where you can see the side colours line up.")
    steps.append(_step("hold", "Hold the cube", hold, state, hold_text))
    state = after_hold

    last_layer_only = all(_slot_solved(state, slot) for slot in SLOTS) and not _solve_cross(state)
    cross = _solve_cross(state)
    steps.append(_step("cross", f"Cross · {_color(cross_color)}", cross, state,
                       f"Bring the four {_color(cross_color)} edges to the bottom so each one's side colour matches "
                       f"its side centre. This is the shortest possible cross ({len(cross)} moves); plan it during "
                       "the 15-second inspection. Watch the side colours, not just the top colour."))
    state = m.apply(state, cross)

    pairs, state_after = _solve_f2l(state, deadline)
    for n, pair in enumerate(pairs, 1):
        tokens = pair["rotation"] + pair["moves"]
        turn = (f"Turn the whole cube ({' '.join(pair['rotation'])}) so the {SLOT_NAMES[pair['slot']]} slot is at "
                "the front right. " if pair["rotation"] else "")
        steps.append(_step("f2l", f"F2L pair {n}", tokens, state,
                           f"{turn}Join the {pair['corner']} corner with the {pair['edge']} edge and insert them "
                           f"together into the front-right slot ({len(pair['moves'])} moves). This is the shortest "
                           "insertion that keeps the cross and the earlier pairs intact; pairs are taken in the "
                           "order that is quickest, which is how good solvers choose during look-ahead.",
                           slot=pair["slot"], pair=[pair["corner"], pair["edge"]]))
        state = m.apply(state, tokens)
    assert state == state_after

    ll_steps, state = (_last_layer_two_look if last_layer == "2look" else _last_layer_one_look)(state)
    steps.extend(ll_steps)
    if not m.is_solved(state):
        raise RuntimeError("CFOP solution did not solve the cube")
    all_moves = [t for s in steps for t in s["moves"]]
    return {"method": "CFOP", "cross_color": cross_color, "last_layer": last_layer,
            "last_layer_only": last_layer_only, "steps": steps,
            "turns": _turn_count(all_moves), "moves": all_moves}


def short_solution(colors: str, faces: str) -> dict:
    """A near-optimal two-phase (Kociemba) solution, for comparison."""
    import kociemba

    tokens = [] if m.is_solved(colors) else m.parse(kociemba.solve(faces))
    state = m.apply(colors, tokens)
    if not m.is_solved(state):
        raise RuntimeError("short solution did not solve the cube")
    return {"method": "Kociemba two-phase", "moves": tokens, "notation": " ".join(tokens),
            "turns": len(tokens), "start": colors, "states": m.states_after(colors, tokens)}


def solve(colors: str, cross_color: str = "W", last_layer: str = "1look") -> dict:
    colors = (colors or "").strip().upper()
    check = validate(colors)
    if not check["valid"]:
        return {"valid": False, "errors": check["errors"]}
    return {"valid": True, "errors": [], "start": colors,
            "cfop": cfop(colors, cross_color, last_layer=last_layer), "short": short_solution(colors, check["faces"])}
