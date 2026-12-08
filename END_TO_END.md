# Proving Ground end-to-end research approach

> **Out of date (noted 2026-11-06).** Parts of this document no longer match the
> application, and it has been left as is while the overall approach evolves. Treat
> it as historical until it is reviewed and updated.

## Experiment and ownership

Current action profile: **2.0-27**, with 27 abstract operations F0-F26. The original 18 operations retain their IDs and permutations. Record the engine version/hash and move count with each run; do not compare results across action profiles as the same experiment. The archived 18-move engine remains available only for reproducing the original hidden cases. The unchanged 20-case set uses original outer-move scrambles; dedicated tests exercise the nine added middle-layer operations. A future holdout set should also include mixed middle-layer scrambles.

The generation model designs Python algorithms. Each candidate algorithm searches
for a sequence of F0-F26 that transforms the supplied start into the supplied
target. The trusted service performs every transformation. The tester enforces
execution limits, and the private judge replays the proposed answer. A reviewer
sees the same state as a Rubik's cube and can replay the result.

The default experiment keeps the cube representation **reviewer-only**. Giving
the generation model cube names, geometry, color layout or established solving
methods changes the experiment into an informed cube-solving study and should
be tracked as a separate condition.

## Where each kind of logic resides

| Component | Owns | Receives | Must not receive |
| --- | --- | --- | --- |
| Generation model | Strategy selection; candidate Python; interpretation of feedback | Abstract statement, callable contract, public examples, public HTTP client, prior strategy, permitted aggregate metrics | Engine source/tables, cube geometry, frozen hidden cases or witnesses, reviewer access, judge credentials |
| Candidate process | Search, state comparison, bookkeeping, returned sequence | One input JSON string; F0-F26 wrappers; move API address and optional move token | Hidden suite, case identifier or scramble depth, judge token, private engine files |
| Move service | Frozen reversible permutations | Current state and integer ID or F-name | No candidate search logic is installed here |
| Trusted tester | Per-case execution, deadline, environment, manifests and reports | Candidate file, frozen case suite, service configuration, judge credential | Does not substitute the generator's witnesses for candidate solutions |
| Private judge | Output validation and independent sequence replay | Original input, candidate's returned JSON string, tester-measured elapsed time | Does not trust claimed success, search counts or candidate-reported time |
| Reviewer UI | Cube rendering, unfold/net view, move inspection and replay | Stored inputs, returned solutions, verdicts and metrics | No solving algorithm or locally executed permutations |
| Research coordinator | Champion/challenger selection and subsequent iteration prompts | Stored strategies and permitted performance summaries | Must not feed per-case states, witness paths, reviewer markup or engine internals back into the model |

Files: `examples/bounded_search.py` demonstrates candidate search;
`client/transformations.py` forwards moves; `server.py` and `trusted_engine.py`
form the private engine/judge; `evaluate.py` and `candidate_bootstrap.py` execute
candidates; `review_server.py` and `reviewer/` present human review.

## One evaluation, from start to finish

1. Freeze and hash the engine, wrapper, case suite, candidate, time limit, and
   execution settings. The existing 20 hidden cases stay unchanged; the v2 engine retains the original F0-F17 permutations and adds F18-F26.
2. Give the generation model an abstract problem statement and public callable
   contract. Generate a module-level `solve(value: str) -> str` implementation.
3. The tester creates a fresh candidate directory and process for each case. It
   supplies the candidate, public wrapper, public bootstrap, and just that case's
   input string on stdin. Judge credentials are omitted from the environment.
4. Calls such as `apply(state, 7)` or `F7(state)` become HTTP requests to the private
   service on port 8030. The response contains only the resulting 54-symbol state.
5. The tester measures wall-clock time including process startup, candidate import,
   search and HTTP calls. It kills the process group at the case deadline. A
   timeout, crash or malformed return is recorded as a failure.
6. For a completed return, the tester sends the original input, exact returned
   string, and measured time to the tester-authenticated judge. The judge parses
   the answer and replays its moves using the original frozen engine.
7. The tester saves all per-case verdicts and a run manifest. The reviewer loads
   the manifest on port 3071, selects a result, and replays it as a cube.
8. Only an approved aggregate summary goes back to the research coordinator.
   Subsequent algorithm versions run against the same frozen suite. Keep an
   additional untouched holdout set for measuring generalization.

The standalone package now implements steps 3-7 and an allowlisted aggregate
feedback export. `MODEL_TASK.md` supplies the model-safe generation prompt;
`.runtime/model_feedback.json` is the permitted results payload, separate from
the private per-case run report. Live LLM generation, prompt
filtering, automatic champion promotion and the existing study application's
grader integration are not implemented in this package. The example candidate
is a shallow abstract search baseline for validating the plumbing, not a full
cube solver. No claim is made that it solves the advanced cases.

## What is presented

The candidate input stays:

```json
{"start_state":"<54-character state>","target_state":"<54-character state>","max_time_seconds":30}
```

The returned string encodes `solved`, the ordered integer `solution`, and
nonnegative integer `states_examined`/`function_calls` under `statistics`.
Failure returns `solved:false` and an empty solution. Correct sequences can
differ; exact JSON-string equality is never a correctness test.

The reviewer sees the start and target as colored 3×3×3 facelet representations,
all six unfolded faces, abstract symbols, human turn names and step-by-step
playback. A display rotation changes the camera, not the stored state. There is
one authoritative state string throughout; the UI maps its positions to tiles
and asks the service to perform moves. It contains no client-side move tables.
The display uses 26 solid pieces. Each requested move temporarily groups its
nine-piece outer layer or eight-piece visible middle layer and animates the physical turn, highlights the affected plane,
and then renders the service-returned state. Playback and undo use the same
animation. Geometry is reviewer-only; the v2 candidate wrapper exposes IDs 0 through 26 without cube semantics.

The fixed human mapping follows U/R/F/D/L/B face order, row-major viewed from
outside each face. Symbols A/B/C/D/E/F are rendered white/red/green/yellow/orange/
blue. U/D, R/L and F/B are opposite pairs. Each group of three function IDs is
clockwise quarter, half, then inverse quarter turn. This table is reviewer data:

| Face | Quarter | Half | Inverse |
| --- | --- | --- | --- |
| U / A / white | F0 | F1 | F2 |
| R / B / red | F3 | F4 | F5 |
| F / C / green | F6 | F7 | F8 |
| D / D / yellow | F9 | F10 | F11 |
| L / E / orange | F12 | F13 | F14 |
| B / F / blue | F15 | F16 | F17 |
| M / middle left-right | F18 | F19 | F20 |
| E / middle top-bottom | F21 | F22 | F23 |
| S / middle front-back | F24 | F25 | F26 |

M follows the L direction, E follows D, and S follows F, using [standard middle-slice notation](https://animcubejs.cubing.net/animcubejs.html). Middle slices rotate four center facelets in the fixed reference frame. The six display faces and symbol/color mapping remain fixed.

Representation reference: [Kociemba's facelet definitions](https://kociemba.org/math/CubeDefs.htm).
Cube display colors are a chosen presentation convention; no numeric IDs or
permutations change. Balanced A-F counts alone do not prove a manually entered
state is reachable. Frozen cases are reachable because their witnesses were
validated privately, not because the viewer can draw them.

## Testing and evidence

| Layer | Verification | Evidence |
| --- | --- | --- |
| Engine | Full 54-position permutations, independent reference, both inverse orders, turn powers, fixed outer-turn centers and correct middle-slice center cycles, symbol counts | Existing engine/case validation report |
| Cases | Exactly 20 deterministic distinct starts; forward/inverse witnesses | Existing frozen JSON, generator and hashes |
| HTTP boundary | All 27 moves on every hidden start; separate move/judge tokens; sanitized errors; no source/file routes | `tests/test_service.py` |
| Candidate execution | Correct shallow answer, crash, invalid output, fresh process, omitted judge secrets, forced deadline | Runner tests |
| Model feedback | Allowlisted aggregates exclude states, names, answers, logs and unknown strings | `tests/test_feedback.py` |
| Scoring | Empty solved case, different valid sequences, wrong target, malformed statistics/IDs, false success, exceeded deadline | Existing replay-judge tests |
| Reviewer | Served assets/icon, API proxy agrees with engine, solution replay reaches target, no cross-origin mutation | Reviewer tests and browser inspection |
| Twist animation | Every rotated facelet endpoint agrees with the frozen engine for all 27 moves; nine outer or eight visible middle pieces rotate per layer | `tests/test_cube_geometry.py` and live browser inspection |
| Full run | Baseline executed against all 20 original hidden cases; successes and failures preserved | `latest_run.json` on reviewer and downloadable demo report |

The reported state/search counts are diagnostics; they are not trusted scoring
inputs. A future per-run request session could count service calls independently.
It is not implemented in this version. Generation depth is not optimal distance.
The 30-second limit includes move-call latency; freeze deployment and network
conditions before comparing algorithms. API outages are infrastructure failures,
not evidence that a candidate's algorithm is weak.

Primary ranking: maximize verified solved cases. Secondary comparison: fewest
total moves, with an unsolved case counting as 10,000. Elapsed time counts only
through the limit. Always retain the raw components. Candidates with
infrastructure failures should not be promoted. Multiple candidates can solve
different subsets; retain per-case results for review and avoid interpreting an
aggregate move-count tie-break as general superiority.

## Deployment and boundaries

- Move API: `http://127.0.0.1:8030`. Candidate-visible abstract API only.
- Reviewer: `http://127.0.0.1:3071`. Loopback-only, for a trusted human. It can
  expose the frozen suite and geometry; never publish it to candidate agents.
- Judge token: private `.runtime/judge-token` or tester environment only.
- Run records: `.runtime/latest_run.json` by default, never starter files.
- Source: service and reviewer files must be outside the candidate's accessible
  environment. A different process or localhost port alone does not provide
  filesystem or memory isolation. The supplied runner executes trusted research
  code and applies process deadlines; it is not a hostile-code sandbox.

For a strict black-box deployment, put the private service and reviewer on a
trusted machine, and run candidates in an environment that can reach only the
move API. Keep the judge endpoint and reviewer restricted to the tester/reviewer
network. HTTP-only separation hides implementation from the public client; it
does not prevent inference of behavior through permitted experiments.

## How to run

Terminal 1:

```sh
uv run server.py
```

Terminal 2:

```sh
uv run evaluate.py --candidate examples/bounded_search.py
uv run review_server.py
```

Open http://127.0.0.1:3071. Use Run evidence to replay a returned solution.

## Interactive workflow implemented

Explore supports mixed random/manual construction, with the exact starting state,
each applied ID and each intermediate state retained by the reviewer. Unscramble
opens a separate test screen and POSTs only `{state}` to `/api/unscramble`.
`ReviewWorkflow` creates the standard solve input using that current state and
the fixed target/time configuration, then calls the existing fresh-process runner
and private replay judge. It never passes construction history into that process.

After the result returns, the browser separately submits construction moves to
`/api/record-history`. The trusted reviewer replays them through the original API
and checks they reach exactly the input that was solved before attaching them.
Interactive results survive reload in `.runtime/interactive_runs.json`. Each
evidence problem can expand its construction and solver traces. Original frozen
construction witnesses live in `fixtures/case_histories.json`; the frozen 20-case
input file and transformations are unchanged.

Refresh results requests uncached saved evidence, exposes an accessible busy
state/spinner, and reports its completion time. It does not reset the explored
state or start a new candidate evaluation.

The test screen can generate an improvement prompt using all 27 observations on
the current state and the currently configured candidate source. The original 18
functions remain included in that active profile. Explicit training opt-in adds
this example's verified construction history only to the generation prompt;
live test inputs stay unchanged. Prompts are copied or downloaded as HTTP text
attachments. No external model generation API is invoked automatically.

Run `uv run review_server.py --candidate candidates/unscrambler.py --solve-seconds 30`
to set the initial candidate and default time budget; subsequent source changes use Generation admin. The included candidate requires the pinned
SymPy dependency now declared in the service project. Strict host isolation and
automatic model iteration remain separate deployment/coordinator work.
Test with both services stopped: `uv run -m unittest discover -s tests -v`.

## Candidate administration

Generation admin implements the manual generation → saved Python → judged trial
→ review loop. The generation model's provider, name, JSON settings and exact
prompt are optional per-version provenance, initially blank. The Python source,
parent, change rationale and hypothesis are saved together. Every source is an
immutable `.py` version, downloadable and independently executable with the public
client and declared runtime dependencies. Save performs static validation; only a
judged trial establishes correctness. Activation changes future runs and can be
rolled back. Trialing a selected version does not change the active version.

The first launch imports the configured solver as baseline. Later launches load
the persisted registry; changing a legacy source file cannot silently replace a
saved version. A blank draft has no parent and generates a from-scratch prompt.
Prompts ask for an approach that has not been tried before. They use the chosen
parent's source and review notes, plus each saved attempt's description and permitted
aggregate test metrics. No external AI provider is contacted.

Retry latest captures the latest interactive input exactly and runs the selected
source through the same fresh-process runner/judge. Candidate inputs remain only
start_state, target_state and max_time_seconds. Reviewer construction evidence is
attached only after execution. Results pin version/source, engine and runtime
fingerprints and the previous run ID. A saved before/after comparison is controlled
only when input, engine and runtime provenance agree and infrastructure is healthy.
Older records are displayed honestly with missing-provenance explanations.

The Research journal appends review analysis, decisions and next steps; automatic
creation and activation events complete the change history. These details and all
source versions persist locally under `.runtime`, excluded from distribution.
See README's Generation admin section for the exact workflow, storage and APIs.
One trial or unpaired per-version totals cannot establish broad improvement;
repeat representative fixed-suite evaluations with the existing evaluator.
