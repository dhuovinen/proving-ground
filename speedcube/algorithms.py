"""Last-layer algorithms for CFOP, with the usual case numbers and names.

Every algorithm here is checked by ``tests/test_speedcube.py``: it must keep the first
two layers and the centres intact, and together the sets must cover every OLL and PLL
case, so a typo cannot slip through unnoticed.
"""
from __future__ import annotations

# (number, shape group, algorithm). Numbering follows the common SpeedSolving wiki list.
OLL = [
    (1, "Dot", "R U2 R2 F R F' U2 R' F R F'"),
    (2, "Dot", "F R U R' U' F' f R U R' U' f'"),
    (3, "Dot", "f R U R' U' f' U' F R U R' U' F'"),
    (4, "Dot", "f R U R' U' f' U F R U R' U' F'"),
    (5, "Square", "r' U2 R U R' U r"),
    (6, "Square", "r U2 R' U' R U' r'"),
    (7, "Small lightning bolt", "r U R' U R U2 r'"),
    (8, "Small lightning bolt", "l' U' L U' L' U2 l"),
    (9, "Fish", "R U R' U' R' F R2 U R' U' F'"),
    (10, "Fish", "R U R' U R' F R F' R U2 R'"),
    (11, "Small lightning bolt", "r U R' U R' F R F' R U2 r'"),
    (12, "Small lightning bolt", "M' R' U' R U' R' U2 R U' R r'"),
    (13, "Knight move", "F U R U' R2 F' R U R U' R'"),
    (14, "Knight move", "R' F R U R' F' R F U' F'"),
    (15, "Knight move", "r' U' r R' U' R U r' U r"),
    (16, "Knight move", "r U r' R U R' U' r U' r'"),
    (17, "Dot", "R U R' U R' F R F' U2 R' F R F'"),
    (18, "Dot", "r U R' U R U2 r2 U' R U' R' U2 r"),
    (19, "Dot", "r' R U R U R' U' M' R' F R F'"),
    (20, "Dot", "r U R' U' M2 U R U' R' U' M'"),
    (21, "Cross (H)", "R U2 R' U' R U R' U' R U' R'"),
    (22, "Cross (Pi)", "R U2 R2 U' R2 U' R2 U2 R"),
    (23, "Cross (Headlights)", "R2 D' R U2 R' D R U2 R"),
    (24, "Cross (Chameleon)", "r U R' U' r' F R F'"),
    (25, "Cross (Bowtie)", "F' r U R' U' r' F R"),
    (26, "Cross (Anti-Sune)", "R U2 R' U' R U' R'"),
    (27, "Cross (Sune)", "R U R' U R U2 R'"),
    (28, "Corners oriented", "r U R' U' r' R U R U' R'"),
    (29, "Awkward", "R U R' U' R U' R' F' U' F R U R'"),
    (30, "Awkward", "F R' F R2 U' R' U' R U R' F2"),
    (31, "P shape", "R' U' F U R U' R' F' R"),
    (32, "P shape", "L U F' U' L' U L F L'"),
    (33, "T shape", "R U R' U' R' F R F'"),
    (34, "C shape", "R U R2 U' R' F R U R U' F'"),
    (35, "Fish", "R U2 R2 F R F' R U2 R'"),
    (36, "W shape", "L' U' L U' L' U L U L F' L' F"),
    (37, "Fish", "F R' F' R U R U' R'"),
    (38, "W shape", "R U R' U R U' R' U' R' F R F'"),
    (39, "Big lightning bolt", "L F' L' U' L U F U' L'"),
    (40, "Big lightning bolt", "R' F R U R' U' F' U R"),
    (41, "Awkward", "R U R' U R U2 R' F R U R' U' F'"),
    (42, "Awkward", "R' U' R U' R' U2 R F R U R' U' F'"),
    (43, "P shape", "F' U' L' U L F"),
    (44, "P shape", "F U R U' R' F'"),
    (45, "T shape", "F R U R' U' F'"),
    (46, "C shape", "R' U' R' F R F' U R"),
    (47, "Small L shape", "R' U' R' F R F' R' F R F' U R"),
    (48, "Small L shape", "F R U R' U' R U R' U' F'"),
    (49, "Small L shape", "r U' r2 U r2 U r2 U' r"),
    (50, "Small L shape", "r' U r2 U' r2 U' r2 U r'"),
    (51, "Line (I shape)", "F U R U' R' U R U' R' F'"),
    (52, "Line (I shape)", "R U R' U R U' B U' B' R'"),
    (53, "Small L shape", "l' U2 L U L' U' L U L' U l"),
    (54, "Small L shape", "r U2 R' U' R U R' U' R U' r'"),
    (55, "Line (I shape)", "R' F R U R U' R2 F' R2 U' R' U R U R'"),
    (56, "Line (I shape)", "r' U' r U' R' U R U' R' U R r' U r"),
    (57, "Corners oriented", "R U R' U' M' U R U' r'"),
]

# (name, what it does, algorithm)
PLL = [
    ("Ua", "cycles three edges", "M2 U M U2 M' U M2"),
    ("Ub", "cycles three edges", "M2 U' M U2 M' U' M2"),
    ("H", "swaps opposite edges", "M2 U M2 U2 M2 U M2"),
    ("Z", "swaps adjacent edge pairs", "M' U M2 U M2 U M' U2 M2"),
    ("Aa", "cycles three corners", "x R' U R' D2 R U' R' D2 R2 x'"),
    ("Ab", "cycles three corners", "x R2 D2 R U R' D2 R U' R x'"),
    ("E", "swaps two pairs of corners", "x' R U' R' D R U R' D' R U R' D R U' R' D' x"),
    ("T", "swaps two corners and two edges", "R U R' U' R' F R2 U' R' U' R U R' F'"),
    ("F", "swaps two corners and two edges", "R' U' F' R U R' U' R' F R2 U' R' U' R U R' U R"),
    ("Ja", "swaps two corners and two edges", "L' U' L F L' U' L U L F' L2 U L"),
    ("Jb", "swaps two corners and two edges", "R U R' F' R U R' U' R' F R2 U' R'"),
    ("Ra", "swaps two corners and two edges", "R U' R' U' R U R D R' U' R D' R' U2 R'"),
    ("Rb", "swaps two corners and two edges", "R2 F R U R U' R' F' R U2 R' U2 R"),
    ("V", "swaps diagonal corners and two edges", "R' U R' U' B' R' B2 U' B' U B' R B R"),
    ("Y", "swaps diagonal corners and two edges", "F R U' R' U' R U R' F' R U R' U' R' F R F'"),
    ("Na", "swaps diagonal corners and two edges", "R U R' U R U R' F' R U R' U' R' F R2 U' R' U2 R U' R'"),
    ("Nb", "swaps diagonal corners and two edges", "R' U R U' R' F' U' F R U R' F R' F' R U' R"),
    ("Ga", "cycles three corners and three edges", "R2 U R' U R' U' R U' R2 U' D R' U R D'"),
    ("Gb", "cycles three corners and three edges", "R' U' R U D' R2 U R' U R U' R U' R2 D"),
    ("Gc", "cycles three corners and three edges", "R2 U' R U' R U R' U R2 U D' R U' R' D"),
    ("Gd", "cycles three corners and three edges", "R U R' U' D R2 U' R U' R' U R' U R2 D'"),
]

# Beginner "2-look" last layer: 10 algorithms instead of 78. Each set is applied with a
# U turn before (and for edges, after) as needed; tests check every case is covered.
TWO_LOOK_OLL_EDGES = [  # step 1: make the cross on top (look at the edge stickers only)
    ("Line", "F R U R' U' F'"),
    ("L shape", "f R U R' U' f'"),
    ("Dot", "F R U R' U' F' f R U R' U' f'"),
]
TWO_LOOK_OLL_CORNERS = [(group.split("(")[1].rstrip(")"), alg) for n, group, alg in OLL if 21 <= n <= 27]
TWO_LOOK_PLL_CORNERS = [  # step 3: put the corners in place
    ("Headlights on one side", "T", "R U R' U' R' F R2 U' R' U' R U R' F'"),
    ("No headlights (diagonal swap)", "Y", "F R U' R' U' R U R' F' R U R' U' R' F R F'"),
]
TWO_LOOK_PLL_EDGES = [(name, alg) for name, _effect, alg in PLL if name in ("Ua", "Ub", "H", "Z")]
