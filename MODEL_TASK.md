THE PROBLEM
Find a sequence of function calls that transforms a start state into a target state.
Every state is exactly 54 characters, with nine copies each of A, B, C, D, E and F.
The target state is always:
$TARGET_STATE
A solution exists for every problem.

THE INTERFACE
Write a Python module with a module-level function solve(value: str) -> str.
Its input is a JSON-encoded object with start_state, target_state and max_time_seconds.
Its output is a JSON-encoded object such as:
{"solved":true,"solution":[7,3,14,2],"statistics":{"states_examined":15000,"function_calls":45000}}
The sequence above illustrates the format and is not an answer to any problem.
The solution lists function IDs, applied left to right. Counters must be nonnegative
integers. On failure return solved:false, solution:[] and the actual counters. If the
start equals the target, return a successful empty solution.

from transformations import apply
next_state = apply(state, function_id)

function_id is an integer from 0 to $LAST_FUNCTION_ID. The functions are fixed and reversible, and each
one rearranges the positions of a state's symbols without changing their counts. Their
implementation is private. You may call apply on any correctly formatted state.
Use only this interface: do not read other files or contact other services.
Python 3.12's standard library and sympy are available. Keep import-time work minimal
and do not print to stdout.

HOW SOLUTIONS ARE SCORED
An independent judge replays each returned sequence on the real functions, and a solution
of more than $UNSOLVED_MOVES moves is rejected. Solvers are ranked on $SCORED_PROBLEMS undisclosed problems:
first by problems solved, then by fewest total moves, with an unsolved problem counting
as $UNSOLVED_MOVES moves. Each problem has a limit of $TIME_LIMIT seconds, which includes process start,
imports and function calls. A run over the limit counts as unsolved, and finishing early
earns nothing.

FEEDBACK FOR LATER ATTEMPTS
Later attempts can only learn from what this code reports, so build reporting in from the start.
statistics may also contain diagnostics: a short string saying what the algorithm did and
where it stopped, such as the phase reached, the closest it got to the target, and why it
gave up. Only the first $EVIDENCE_LIMIT characters are kept, so lead with what matters most.
On an unsolved problem, the last $EVIDENCE_LIMIT characters written to stderr are kept too.
A run that exceeds the time limit returns nothing, so stop early and return solved:false
with diagnostics instead. Counters, diagnostics and stderr are passed to later attempts for
the example problems only. Later attempts see the undisclosed problems only as totals.
