# Proving Ground

Proving Ground is a general exploration of how well AI models hill climb: solve a problem,
then keep improving the solution across successive loops. Many problem areas could be
tackled this way, and each one needs an objective score. The current problem is a Rubik's
cube described only in abstract terms. Details are held back so that a model can't reach
for a domain-specific method, which exercises general problem solving and tests its
flexibility and creativity. See *Hill climbing* below.

The name refers to the Aberdeen Proving Ground in Maryland, where ENIAC was moved after it
was built at the University of Pennsylvania. AI models are a new technology in the same way,
and this lab puts them through their paces under fixed, fair conditions so their results can
be compared. The project was first called Algorithm 54 (after the 54 symbols in a state), so
the folder, file names, saved formats and browser storage keys still use `algorithm54`. The frozen engine
(`trusted_engine.py`) and the move service keep the old name in their comments, so the
engine's hash, and with it every climb's recorded conditions, stays the same.

**[See how it works, with a two-minute video](https://dhuovinen.github.io/proving-ground/explainer/)**

# WARNING -- THE FOLLOWING IS THE BIGGEST AI SLOP README YOU CAN IMAGINE... 

## Before you use it

- **The "hidden" problems are public.** They are hidden from the model's prompt, not from the
  world: `fixtures/` holds all 20 with the scrambles that made them. A model trained on this
  repository could have seen them. For a new study, change the seed in
  `fixtures/generate_cases.py`, run it, and update `fixtures/case_histories.json` to match.
- **Generated code runs on your computer without a sandbox.** Each solver gets its own timed
  process, but it can read your files and use your network. Run models you trust, or use a
  separate machine or account.
- **Nothing is sent anywhere except to the model endpoint you choose.** Keys stay in `.env`.

## The private transformation service

This service executes 27 reversible moves behind an HTTP interface. The solver
receives only the client wrapper; the real engine stays on the trusted service
host. A separate tester-only endpoint replays proposed solutions and returns
correctness, solution length, and externally measured elapsed time.

`END_TO_END.md` is out of date and is being left as is while the approach evolves. This
README describes the current application: a timed candidate runner (`evaluate.py`), a
reviewer-only page (`review_server.py`, http://127.0.0.1:3071) and automated hill climbing
(`hill_climb.py`). The model's interface stays abstract. The reviewer is registered
separately as `algorithm-54-reviewer`. `MODEL_TASK.md` is the problem statement that every
prompt is built from.

Python 3.12. The engine and HTTP API use the standard library; the included live
unscrambler uses pinned `sympy==1.14.0`, installed automatically by `uv run`.
No database or Docker setup is needed.
The backend-only application is registered as `algorithm-54-service`, port 8030.

Version 2 adds nine middle-layer moves while retaining the original IDs and
permutations for F0-F17. M/M2/M′ are F18/F19/F20; E/E2/E′ are F21/F22/F23;
S/S2/S′ are F24/F25/F26. M follows L, E follows D, and S follows F. Each outer
layer has nine visible pieces; each middle layer has eight visible pieces plus
the hidden core. Middle turns move center facelets in the fixed reference frame.
The public client and `MODEL_TASK.md` expose only F0-F26, without this geometry.
The active engine reports profile `2.0-27` at /health.

`fixtures/transformations.py` remains the 18-move
reference used to reproduce the original cases. The active service engine is
`trusted_engine.py`; candidates use only the public HTTP
client. Existing cases remain reachable, but results from the 18- and 27-move
profiles must be recorded as different experiment configurations.

## How to run

From this directory:

```sh
uv run server.py
```

Default address: **http://127.0.0.1:8030**.
Readiness endpoint: **GET /health**.
Stop with Ctrl+C. No environment configuration is needed for a local start.
The first start creates a tester-only token in `.runtime/judge-token`, with
owner-only file permissions. This file is excluded from the downloadable ZIP.

With the engine running, open the reviewer in another terminal, then start a hill
climbing run from **Generations → Hill climb → New climb**, or from a third terminal:

```sh
uv run review_server.py
```

```sh
uv run hill_climb.py --loops 10 --provider ollama --model qwen3.5:9b
```

To evaluate one solver file without the reviewer:

```sh
uv run evaluate.py --candidate examples/bounded_search.py
```

Visit http://127.0.0.1:3071. The reviewer is a **hill climbing lab** with five
screens. A header toggle switches every move label between cube notation (U, R2,
M′ …) and the AI's function IDs (F0–F26); the other notation is shown underneath.

**Scoring.** The 20 fixed problems in `fixtures/hidden_cases.json` are split in
`benchmark_split.json` into 10 **example** and 10 **hidden** problems, alternating
by scramble depth so both sets span easy to hard. Every benchmark runs all 20, but a
solver is ranked on the hidden 10 only: first by problems solved, then by total
moves across them. The example score is shown alongside and never ranks. An
unsolved problem counts as 10,000 moves (the judge's limit), so totals always
compare. A problem not named in `benchmark_split.json` counts as hidden. Benchmarks
are stored per source hash in `.runtime/benchmarks.json`, so identical code (for
example a reproducibility copy) shares one result. Results recorded against a
different case set or engine are marked outdated and are not ranked. On first
start the reviewer imports `.runtime/latest_run.json` (from `evaluate.py`) as the
benchmark for that source.

- **Overview** — the experiment in one screen: the scrambled and solved cube (drawn
  by the Cube lab's renderer from an example problem and the target state; hidden on
  phones), what the AI is asked and not told, how solvers are scored, best and latest
  solver, total moves by generation, a leaderboard and how it works.
- **Benchmark** — two or three solvers side by side, picked in the column headers
  (the first is the baseline; others show their difference). The hidden 10 and
  their score come first, then the 10 examples and their total.
  Run or rerun a version's benchmark here. Click any result to replay it.
- **Head-to-head** — make a scramble (or take the Cube lab state), tick solvers and
  run them all on it. Saved scrambles show which solvers have run each one, with
  Run missing. Each solver receives only the current state, never the scramble
  history. These runs never affect the benchmark ranking. The filter box narrows the
  solver list to labels containing the typed phrase (for example `27b989` or `loop 5`);
  **Select shown**, **Unselect shown** and **Select only shown** act on what it shows.

- **Generations** — three views, so settings for one use never appear preselected in
  another. **Hill climb**: each line of climbs from its starting point, as a timeline (one
  row per climb, one cell per loop, coloured by outcome) and two score charts (best so far
  as a line, every scored attempt as a dot); start a new climb, continue or branch one,
  follow it live and open any loop's full record. **Manual draft**: one generation by hand
  in six steps (build prompt → invoke model → returned code → save → benchmark → compare).
  **Versions**: every saved solver with its code, notes, score and journal, and buttons to
  climb or draft from it.
- **Cube lab** — what the solver sees (the 54-symbol string) beside the six-face
  net, scramble and apply functions, replay any solution with Previous/Next/Play,
  Speed (1×–10×) and Jump to move, and inspect every step and state. The animated
  3D cube is collapsed by default and remembers your choice. Replaying a benchmark
  or head-to-head result also offers how that problem was scrambled (reviewer only).

The **?** button at the top right of every screen opens a detailed help overview.

Benchmarks and head-to-head runs execute in the background, one at a time, with a
progress banner at the top of the page. Each case runs the immutable saved source
in a fresh timed process and is independently judged, as in `evaluate.py`.

Construction history is replayed against the real transformation service and saved
with head-to-head results in `.runtime/interactive_runs.json` only after solving
returns. Frozen-case construction witnesses are reviewer-only
`fixtures/case_histories.json`. Frozen case JSON, engine mappings and candidate
input contracts are unchanged.

Optionally choose an initial Python source and the default time limit when starting the
reviewer for the first time:

```sh
uv run review_server.py --candidate candidates/unscrambler.py --solve-seconds 30
```

### Time limit per problem: 5 or 30 seconds

The box **Max solve time is 5 sec (uncheck for 30 sec max)** at the top of the reviewer is
checked by default. It sets the limit for benchmarks, head-to-head runs and generated
prompts, and picks which results the Overview and Benchmark screens show. The solver is
told the limit in its input (`max_time_seconds`) and the prompt states it, so a solver can
plan for it. The case file is unchanged: a benchmark at 5 s runs the same 20 problems with
only the limit replaced.

Results at the two limits are never mixed, because they don't compare. Benchmark reports
are stored per source hash and limit: 30 s reports keep the bare hash (every earlier
report was at 30 s), and 5 s reports use `<hash>@5s`. Each report records
`time_limit_seconds`.

A climb picks its limit in the New climb form (also checked for 5 s by default) and keeps
it for its whole run. It is one of the climb's fixed conditions, like the engine and the
case set, so a Continue can't change it. Every benchmark, quick check, repair prompt and
loop prompt in the climb uses that limit. Climbs started before this option ran at 30 s.
The close-call re-check margin defaults to 1 s at 5 s and 3 s at 30 s.

The candidate must implement the existing solve contract and have its dependencies
installed in the reviewer environment. This remains the existing process-separation
model; strict host/filesystem isolation is still a deployment responsibility.

### What the model is given

Every prompt is built from `MODEL_TASK.md`, which holds the problem statement and is
hashed into each run's record. Around it the harness adds:

| Part | When |
| --- | --- |
| The objective: improve the current best, making whatever change it judges best | When a best solution exists. Otherwise: write the best solver you can |
| The current best solution's code and score | When a best solution exists |
| The 10 example problems, with the current best's result on each | Optional, on by default |
| A short description and the score of each prior attempt | Optional, on by default. A run's own loops, or a version's lineage in the manual flow |
| Example-problem detail, including diagnostics, for the latest three solvers | With attempt summaries and examples |
| Any tied solution's code and its difference from the current best | After a tie |
| An invitation to show creativity | After the chosen number of loops without improvement |

A first prompt therefore rests only on the problem statement and the examples. The
prompt says nothing about the domain, or about known methods either way, so that it
can't act as a hint. Function results, scramble histories and reviewer notes are never
included. Hidden problems appear only as totals: text a solver writes is only ever taken
from example problems, and a prompt containing any hidden start state is refused.

### Invoking a model (step 2)

Step 2 sends the prompt to any **OpenAI v1 chat-completions** endpoint and streams
the reply into the page. The Python code block that defines `solve` is placed in
step 3 automatically, and the provider, model and request settings are recorded
with the version. Providers:

- **Ollama** (local): `OLLAMA_BASE_URL`, default `http://127.0.0.1:11434/v1`. Add
  `OLLAMA_API_KEY` if your server asks for a key. Without a key, the endpoint can
  also be edited in the form.
- **OpenRouter**: needs `OPENROUTER_API_KEY`.
- **Other OpenAI-compatible** (LM Studio, vLLM, OpenAI …): `LLM_BASE_URL` and,
  if needed, `LLM_API_KEY`.

Put these in `.env` in this directory (copy the model section of `.env.example`).
The reviewer reads `.env` on every call, so no restart is needed. Keys stay on the
server and are only ever sent to the endpoint named in `.env`. `*_MODEL` sets the
model shown by default; **List models** fills the picker from the endpoint.

**Thinking** has three settings. **Server default** sends no switch, so the server
decides. oMLX leaves Qwen models such as Qwen-AgentWorld-35B-A3B without thinking, so
for them "default" means no thinking: none of the 74 calls made that way returned any.
**On** sends `reasoning_effort: "medium"` plus `chat_template_kwargs: {"enable_thinking": true}`.
With it, that model returned 14,577 characters of thinking for a short coding request,
in its own `reasoning_content` stream field, which is shown and logged apart from the reply.
Expect calls to be several times slower and to use far more tokens, so leave room in
max tokens. **Off** sends `reasoning_effort: "none"`, which Ollama, OpenRouter and
OpenAI all honour, plus `chat_template_kwargs: {"enable_thinking": false}` for servers
that ignore it, such as oMLX. The template switch is left out for OpenRouter and
`api.openai.com`. With Ollama, `qwen3.5:9b` took 0.2 s instead of 10.7 s on a short
question. A model that requires reasoning will refuse "off". If thinking comes back with
it off, or none comes back with it on, the status line says so. Each climb loop records
`reasoning_chars`, and its detail says how much thinking came back. Request options cover
temperature, max tokens, timeout, the system message, and extra JSON fields merged
into the request body (for example
`{"chat_template_kwargs": {"enable_thinking": false}}` for vLLM). The step 1 prompt
is refused if it contains any hidden problem's state.

**Thinking budget.** A model with thinking on can spend its whole max tokens thinking and
never write code. In E2.4, 31 of Qwen4-35B-A3B-oQ4e-mtp's 60 samples used all 65,536 tokens
on thinking and came back with no code, about 16 minutes each, while its best sample
thought for about 26,500 tokens. Set **Thinking budget** (step 2, or `thinking_budget` in
the API) to cap the thinking. The call then runs in up to two passes:

1. **First pass.** It is the normal request with `max_tokens` set to the budget, so the
   server counts the tokens and the cut is exact for any model. A reply that finishes
   inside the budget is used as it is, with no second call.
2. **Follow-up, only when the first pass is cut off** (`finish_reason: "length"`). A second
   request has thinking off and the rest of max tokens (max tokens minus the budget). It
   carries the same messages, then the thinking so far as an assistant message of notes
   (and the reply so far, when thinking had already ended), then a user message saying the
   budget is used up and asking for the complete reply in the required format.

The prompt also tells the model about the budget in a `THINKING BUDGET` section (climb
loops and repairs), so it can settle on an approach in time. The section names only the
token count and what happens at it, never the problem. The budget needs thinking on or the
server default, at least 1,000 tokens, and, with max tokens set, at least 2,000 tokens of
max tokens left for the reply. The first pass's cap counts every token, so with a model
that does not think (for example oMLX Qwen with thinking on the server default), a reply
longer than the budget is cut and written again by the follow-up from the part already
written. Use thinking on with a budget. A `max_tokens` in the extra fields counts as the max
tokens here too, and the follow-up keeps any other `chat_template_kwargs` from them. For example, with max tokens 65,536, a budget of 40,000
leaves 25,536 for the reply. Both requests go in one log file: `request` is the first
pass, `budget.follow_up_request` the second, and `response.raw` holds both streams. The
stream file marks the second with `--- after thinking budget: reply ---`. The call's
`usage` adds up the token counts of both passes, and `budget` records the budget, whether
it stopped the first pass, and that pass's finish reason, usage and sizes. Each climb loop
records `budget_stopped`, and the budget is a stretch setting like max tokens.

**Logging.** Every call writes `.runtime/llm_logs/<timestamp>-<id>.json`, holding
the request as sent (URL, headers with the key redacted, full body) and the
response: HTTP status and headers, the raw bytes as received, the assembled reply,
any thinking text, usage, finish reason and the extracted code. The file is written
before the request goes out, so a crash still leaves a record. The response is added
when the call ends. A streamed reply is also appended as it arrives to
`.runtime/llm_logs/<timestamp>-<id>.stream.txt`, with `--- thinking ---` and
`--- reply ---` headings, so a crash mid-call keeps the text so far. Follow it with
`tail -f`. The reviewer console prints one line per call. Open **Model call log** in step 2 to browse the logs.


To run from the original workspace root:

```sh
uv run --directory outputs/algorithm54-service server.py
```

To check the implementation (stop both running services first, since tests use
the same registered ports 8030 and 3071):

```sh
uv run -m unittest discover -s tests -v
```

The reviewer geometry test additionally uses Node.js to compare every animated
facelet endpoint with the original engine's permutations. Node is needed only
for this development check, not for running the service or viewer.

The fixed problems, the script that generates them and the original 18-move engine are in
`fixtures/`, so the tests run from a fresh clone.

## Transformation request

```sh
curl --fail-with-body http://127.0.0.1:8030/v1/transform \
  -H 'Content-Type: application/json' \
  -d '{"state":"AAAAAAAAABBBBBBBBBCCCCCCCCCDDDDDDDDDEEEEEEEEEFFFFFFFFF","function":"F7"}'
```

Response:

```json
{"state":"AAAAAADDDEBBEBBEBBCCCCCCCCCAAADDDDDDEEBEEBEEBFFFFFFFFF"}
```

You can instead send `"function_id":7`. IDs range from 0 through 26. Send exactly one of `function` or
`function_id`. Every state must have 54 characters with nine each of A-F.
Each request returns only the transformed state. Invalid requests return a
sanitized JSON error with an HTTP status; there are no source or file routes.

## Candidate integration and starter files

Use **fixtures/starter_files_black_box.json** in Optional starter files. It maps `transformations.py` to the complete public
HTTP client. Its contents include no engine, permutations, hidden cases, or
judge credential.

Install only `client/transformations.py` in the candidate's Python import path:

```python
from transformations import apply, F0, F7

next_state = apply(current_state, 7)
another_state = F7(current_state)
```

The existing `solve(value: str) -> str` contract stays unchanged. The wrapper
also exposes `transform(state, "F7")` and `configure(base_url=..., token=...,
timeout_seconds=...)`. It has no local transformation fallback.

Candidate environment variables:

| Variable | Default | Purpose |
| --- | --- | --- |
| `ALGORITHM54_URL` | `http://127.0.0.1:8030` | Transformation service address |
| `ALGORITHM54_API_TOKEN` | empty | Optional move-call bearer token |
| `ALGORITHM54_REQUEST_TIMEOUT` | `5` | Timeout of one HTTP request, in seconds |

The request timeout is not the solver's overall 30-second budget. The tester
must terminate a solver that exceeds that budget; `evaluate.py` implements
this with a fresh process group per case. Its wall-clock timing includes process
startup, candidate import, search and HTTP calls, excluding independent scoring.
Preserve this timing convention across comparisons.

## Trusted scoring integration

The evaluator imports `judge_client.py`; candidates must not receive it or its
token. The helper reads the private token file, or `ALGORITHM54_JUDGE_TOKEN`.

```python
from judge_client import judge

# The tester runs solve(value), measures elapsed time, and enforces termination.
# It then sends the original input and the candidate's returned JSON string:
verdict = judge(value, result, elapsed_seconds)
```

Equivalent HTTP request: **POST /v1/judge**, with `Authorization: Bearer <judge
token>`, and JSON containing:

```json
{"value":"<original solve input JSON string>","result":"<returned solve output JSON string>","elapsed_seconds":0.5}
```

Example verdict for a correct solution within the input time limit:

```json
{"valid_output":true,"verified":true,"correctness_score":1,"solution_length":4,"elapsed_seconds":0.5,"within_time_limit":true,"statistics_reported":{"states_examined":15000,"function_calls":45000},"reason":"solved"}
```

`correctness_score` is 1 only if the output meets the contract, the move sequence
reaches the exact target through trusted replay, and elapsed time is within the
input limit. Otherwise it is 0. Failure reasons distinguish invalid output,
no solution, wrong target, excessive solution length, and exceeded time limit.
The server permits at most 10,000 solution moves and a 256,000-byte request body.
Malformed tester requests return HTTP 400; malformed candidate output strings
return a normal zero-score verdict.

Both required diagnostic counters must be nonnegative integers. They are
reported under `statistics_reported` because the service cannot verify a
candidate's search counters or associate calls with a run without added run
tracking. Correctness, solution length, and replay do not rely on those claims.
The elapsed time is trusted because only the tester can call this endpoint;
the tester must measure it, never copy a candidate-reported duration.

Aggregate a study by first maximizing verified case count. For ties, compare
elapsed time and solution length using the study's chosen rules. No arbitrary
weighting is built into this service.

## Private engine deployment

The API separates the public client from the trusted engine. To satisfy source
privacy, place the server and `trusted_engine.py` outside the model's and
candidate's accessible files and process memory. A service on the same computer
does not restrict a candidate that already has read access to the server's
directory. Use a separate service host or an evaluator environment with enforced
filesystem/process access controls. The code does not itself create that sandbox.

For a tester on another machine on the private network, set an API token and
explicitly enable the network listener:

```sh
ALGORITHM54_HOST=0.0.0.0 ALGORITHM54_API_TOKEN='<move-call token>' uv run server.py
```

Then set the candidate's `ALGORITHM54_URL` to the service machine's address and
its `ALGORITHM54_API_TOKEN` to the move-call token. The judge token must be
different and stays with the tester. This lightweight implementation targets
local/private testing; use HTTPS and an appropriate deployment server before
exposing credentials across an untrusted network. Python's
[HTTP server documentation](https://docs.python.org/3.12/library/http.server.html)
describes the standard-library server's deployment limits.

No candidate model, generation prompt, or starter package should receive this
service's source, trusted engine, evaluator reference mapping, entire hidden
set, or case generator. Calls can still reveal behavior through experimentation;
that is part of the black-box study.

## Speed cube training (separate section)

The reviewer's **Speed cube training** tab (http://127.0.0.1:3071/#speedcube) is a
separate tool for learning to solve a real Rubik's cube by hand. It shares only the
reviewer's page shell and 3D cube styling with Proving Ground. Its code lives in
`speedcube/` (Python) and `reviewer/speedcube*.js|css`. Nothing in the prompt builder
(`hill_climb.py`, `review_workflow.py`), the candidate environment, `server.py` or
`transformations.py` imports or mentions it, and `tests/test_speedcube.py` enforces that.

1. **Your cube.** Enter the colours on an unfolded net (pick a colour, tap stickers), paste
   54 letters, generate a random practice scramble, or scan the cube with the camera.
   Scanning shows a 3×3 grid over the live video. Capture the six faces in the order shown
   (white on top and green in front for the four sides, then the top and bottom). Each
   capture is matched against the scanned centre colours, and every colour is used exactly
   9 times. Tap any sticker to fix it. If the camera is unavailable, "use a photo" reads
   one picture per face.
   **Last-layer scramble** gives practice on the final layer only. The white cross, the
   four F2L pairs and the middle layer are solved, and only the top layer is left. It is
   built from undone OLL and PLL algorithms and comes with setup moves to do on a real
   cube held with yellow on top and blue in front. A cube you scan or enter in that state
   is recognised too: the solution then shows only the last-layer steps.
2. **Validation** runs on every edit. It checks colour counts and centres, finds impossible
   or mirrored pieces and duplicates, and checks edge-flip, corner-twist and swap parity.
   Each error is explained in plain words and its stickers are outlined.
3. **Solution.** The CFOP breakdown:
   - The rotation to hold the cube with the cross colour on the bottom.
   - The optimal cross (an exact 190,080-state distance table).
   - Four F2L pairs, each found by IDA\* using only U/R/L/F turns. The slot is first
     turned to the front right with `y`, and the quickest pair is taken first.
   - OLL and PLL from standard algorithm tables, with case numbers and names, plus
     U setup and finishing turns.

   **Last layer** sets how the top layer is solved: *Full OLL + PLL* (two looks, 78
   algorithms) or *Beginner 2-look* (four looks, 10 algorithms: cross, corners up, corners
   in place with T or Y perm, edges with Ua, Ub, H or Z).
   Every step says what it does and why. A Kociemba two-phase solution (`kociemba` package)
   is shown alongside for comparison. Cross colour can be white, any other colour, or
   "any — shortest cross".
4. **Practise.** Play either solution on the 3D cube move by move or step by step, with
   speed control, a scrubber, arrow keys, and the option to pause after each step. Click a
   move to jump to it.

Assumptions: standard colour scheme (white opposite yellow, green opposite blue, red
opposite orange) and centres fixed as white top and green front. Notation is standard:
U R F D L B, M E S, wide r l u d f b, and rotations x y z (rotations are not counted as moves).

Routes (POST, localhost only): `/api/speedcube/validate` and `/api/speedcube/solve` take
`{"colors": "<54 letters WYROGB>"}`. Solve also takes an optional `cross_color` (a letter
or `"auto"`) and `last_layer` (`"1look"` or `"2look"`). `/api/speedcube/scramble` returns a
random scramble; pass `{"kind": "last_layer"}` for a last-layer-only one. A solve takes about 0.05 s.

## Files

- `server.py`: private HTTP transformation API and scoring endpoint.
- `trusted_engine.py`: active 27-move engine, retaining the original 18 permutations.
- `client/transformations.py`: the only Python file candidates receive.
- `judge_client.py`: trusted tester helper.
- `tests/test_service.py`: live HTTP checks for all 27 moves and 20 cases.
- `fixtures/`: the 20 fixed problems, their scrambles and generator, the 18-move engine and the starter package.
- `.env.example`: configuration reference. The engine does not load `.env`; the
  reviewer reads only the model settings from it.
- `model_client.py`: OpenAI v1 model calls, `.env` keys and call logging.
- `hill_climb.py`: the automated loop, its records and its command.
- `MODEL_TASK.md`: the problem statement used in every prompt.
- `speedcube/`: speed cube training (cube model, validation, CFOP and Kociemba solving, routes).

## Hill climbing

A run needs a model and a number of loops, and can start with no code. Each loop builds
a prompt, calls the model, benchmarks the returned solver on all 20 problems, and applies
one rule with no human decision:

- The first valid solver becomes the current best.
- After that, only a strictly better score replaces it: more hidden problems solved, or
  the same number in fewer total moves.
- A tie does not replace it. The next prompt supplies both solutions and their
  difference, so the model can build on either to try to get unstuck.

| What happened | Uses a loop? | Result |
| --- | --- | --- |
| Better, worse or tied solver | Yes | Decided by the rule above |
| No code, invalid code, or code identical to an earlier attempt | Yes | Rejected and recorded (invalid code first gets a repair call when quick check and repair is on) |
| Endpoint or service failure | No | Retried up to 3 times, then the run pauses for you to fix and resume |
| Engine, case set, problem statement or time limit changed | No | The run pauses, and can't resume until they match, because its scores would no longer compare |

**Ending a climb sooner.** **End at loop…** (on the status row or the climb's detail) lowers the
number of loops a running climb will do. The loop in progress always finishes and is kept, so the
earliest choice is the current loop. Only the loop count changes, never a setting. **Stop**, by
contrast, ends the climb at once and drops the loop in progress.

**Several climbs at once.** Climbs can run side by side, for example a local model and an
OpenRouter model, or two branches. Each climb has its own loop and its own model calls. What
they share is this machine, and a score is only fair if the solver had the machine to itself
while it was timed. So:

- **Timed work runs one at a time.** Benchmarks, re-checks and quick checks queue in turn.
- **A benchmark never runs while a model on this machine is generating.** A waiting
  benchmark lets in-flight local calls finish and goes before any new one starts.
- **Cloud model calls never wait**, because they use nothing here.

While a climb waits, its status line says so ("Queued: waiting for another climb's
benchmark…"). Two climbs on the same local model also share it and each runs slower.
The reviewer's own benchmarks, head-to-heads and model step wait until no climb is running.
`/api/climbs` lists every running climb in `running`.

**Experiments, branches and loops.** Every climb is one line of an experiment, and every
label has three parts, experiment.branch.loop:

- A climb from **no code**, or from a **manual version**, starts a new experiment, E8. Its
  first line is **E8.1**, with loops **E8.1.1, E8.1.2…** Hand-edited code always starts a new
  experiment, even when it was edited from a climb's code, so an automated line never
  contains a human edit. Its origin still names the code it came from.
- **Continue** adds loops to the same line: E7.1.1–E7.1.20 continued by 10 adds
  E7.1.21–E7.1.30. A climb that finished, stopped, paused or is still running can be
  continued, and it keeps its best, its tie, its attempt history and its count of loops
  without improvement. A climb that isn't running may continue with new model settings or
  process options as a new stretch; a running climb only gets extra loops on its current
  settings (see "Settings are fixed while a climb runs" below). Each stretch is recorded in
  `segments` with its settings, and each loop records the settings it ran on.
- **Branch** starts a new climb from the code any loop produced. It becomes the
  experiment's next branch, whichever line that loop was on: from E7.1.15 it is **E7.2**,
  with loops **E7.2.1, E7.2.2…**, and a branch from E7.2.6 is **E7.3**. Every line records
  its origin ("from E7.1.15", "from M3", "from no code"), shown on the line and its first loop.
  By default its prompts carry the history of the lines it came from, up to that loop
  (`inherit_history`). The prompts still number attempts from the experiment's start, as before.
- Code from a climb loop is named by its loop (E7.2.4). Manual versions are **M1, M2…**
  Experiment, branch and M numbers are never reused after a deletion. The old v-numbers
  remain in the data as a secondary reference. Climbs and manual versions saved before this
  scheme were numbered on first start, in creation order (`climbs/numbering.json` holds the
  counters, and each run.json its `line`).

**Settings are fixed while a climb runs.** This is a deliberate design rule, because
comparing how each setting affects a climb depends on it. Every stretch of loops
(`segments[]`) runs on one fixed set of settings: model, thinking, max tokens, thinking budget and the four
process options below. A running climb can be given extra loops only with the settings it
already has; any change is refused. To change settings, stop the climb and continue it,
which starts a new stretch. A continue that is refused (for example because another climb
is running) changes nothing. Before each loop, the climb checks that it is about to run on
exactly its stretch's recorded settings and pauses if not, and every loop records the
settings it ran on.

**How each loop runs.** Four options change the loop's process without changing the
model, the problems, the prompt's problem statement or the rule. Each has its own on/off
switch (the re-check also takes a number of seconds), is off unless asked for, and is
recorded on the run, on each stretch of loops (`segments[].process`) and on every loop
(`record.process`). Each can be switched on or off independently when a climb is
continued, so one line can run, say, edits off, then on, then off again, as separate
stretches.

- **Quick check and repair** (`repair`). New code is first run on the first 2 example
  problems. If it can't load, or doesn't reach the target on one of them, the model gets
  one repair call: the problem statement, the failing code, the check result and a short
  review checklist, with no history and nothing from the hidden problems. The check also
  runs the last check problem with a 1 s limit, so the solver gives up at once and its
  give-up path runs. A crash there would otherwise show only after the full limit, or never
  when the check problems are solved; not solving that run is expected and is not a failure.
  The repaired code is scored if it's valid, crashes no more often than the original and
  fails no more check problems; otherwise the original goes on. Code that still crashes or
  gives a malformed answer on the check after the repair attempt is rejected without
  scoring, as outcome `crashed`, with the error in `record.crash`. The loop keeps its own approach; the repair is recorded in
  `record.repair`, with `solver_original.py`, `repair_prompt.txt`, `repair_reply.txt` and, when the model
  sent any, `repair_reasoning.txt`
  in the loop folder.
- **Re-check close calls** (`confirm_margin_seconds`, 0 = off). When a solver improves
  on the best and a hidden problem was solved within that many seconds of the time limit,
  it's benchmarked again. The lower of the two scores counts, so the improvement must hold
  on both runs. Both reports are kept (`benchmark.json`, `benchmark-confirm.json`) and the
  result is in `record.confirmation`.
- **Edits to the best** (`edit_mode`). The prompt asks for SEARCH/REPLACE edit blocks
  against the current best, and still allows a whole module. Each SEARCH must match
  exactly one place (trailing spaces aside). Edits that don't apply make the loop's code
  invalid, or go to the repair call when that is on. `record.change` says whether the
  loop edited (and how many lines changed), rewrote, or wrote the first module.
- **Compact history** (`compact_history`). Prompts show in full every attempt that
  became the best and the last 8; older attempts keep only their outcome and the start of
  their approach.

Three more options are for climbs that have stalled:

- **Samples** (`samples`, 1–8, 1 = off). Each loop asks the model that many times with the
  same prompt. Each valid reply is checked (and repaired, when that's on) and scored as its
  own version. The best score counts as the loop's result; ties go to the earlier sample.
  The samples' files are in `loop-NNN/sample-<n>/`, and the counted sample's files are
  also copied to the loop folder. `record.sample` says which sample counted;
  `record.samples` holds every sample's record. Samples the loop didn't count are labelled
  `E7.1.4 sample 2`.
- **Escalation** (`escalation`, with `escalate_temperature`). Without it, the creativity
  invitation is one paragraph, the same every time. With it, the invitation grows in steps,
  counted from the start of the stretch, for n = `stagnation_after`:
  - after n loops without improvement, it invites creativity;
  - after 2n, it also asks the model to weigh three to five fundamentally different
    strategies before writing code;
  - after 3n, it also lists the approaches of the last 12 unimproved attempts as off limits;
  - after 4n and later, it leaves out the best's code and asks for a fresh start, giving
    only the score to beat.

  With `escalate_temperature` and a temperature set, each step adds 0.1 to the
  temperature, up to 1.5. `record.escalation_level` and `record.temperature` show what each
  loop used.
- **Temperature per sample** (`sample_temperatures`, a list with one number from 0 to 1.5
  per sample, empty = off). Each sample uses its own temperature in place of the model's,
  for example `[0.6, 0.9, 1.2]` with three samples, so every loop has a careful reply and an
  adventurous one. With `escalate_temperature` each one still rises 0.1 per level, up to 1.5.
  Each sample's `temperature` is kept in `record.samples`, so you can see which ones win.
- **Trials** (`trial_loops`, 0–20, 0 = off). An attempt can score worse than the best but
  still be substantially different from it: it shares less than 40% of its lines with the
  best (`record.similarity_to_parent`) and solves at least one hidden problem. Such an
  attempt becomes a trial solution for that many loops (`record.trial_started`; with
  samples, the best such sample, even when another sample tied the best).
  - Trial loops build on the trial solution and are compared with its score (outcomes
    `trial_improved`, `trial_tied` and `trial_worse`). They get no creativity invitations,
    and the prompt says the solution is on trial.
  - The overall best is unchanged until an attempt scores strictly better than it. That
    attempt becomes the best (`improved`) at once and the trial ends.
  - Otherwise the trial is dropped once its loops are used up, and the climb carries on
    from the best.
  - Trial loops count as loops without improvement. `run.trial` is the trial in progress,
    and `run.trials` lists finished ones with their result (`adopted` or `discarded`).

Two options keep prompts short while still showing what has been explored:

- **Exploration map** (`exploration_map`). This replaces the list of prior attempts.
  - Scored attempts are grouped into approach families. An attempt joins the family whose
    latest 3 members it shares the most code with, if that's at least 40%.
  - Each family gets one line: how many attempts it has, its strongest member's approach,
    and which example problems every member, some members or no member solved.
  - The map also lists the last 8 alternatives that replies weighed but didn't build. Each
    reply is asked for a `CONSIDERED:` line, which is kept in `record.considered`.
  - The latest 6 attempts are shown in full, each with the example problems it solved, e.g.
    "solved P1–P5 (3–10 moves); time limit P6–P10".
  - Only example-problem results appear in the map. The score on the unshown problems is
    given once, with the current best's code, as the bar to beat.
- **Brief ties** (`brief_tie`). A tied solution is shown by its approach, its example
  results and its difference from the best when that's at most 80 lines, not its whole
  code. On 6 Nov the climb was set to supply both codes on a tie; this option turns that
  off for a stretch. `tie_diff_lines` (0–400, default 80) sets that limit; 0 never shows the
  difference, only how many lines changed, so a small fix can't simply be copied again.

The re-check only protects the score. The other options change how the model is asked, so
compare them as their own stretch of loops or branch, not mixed into an earlier stretch.

**Records.** Each run has `.runtime/climbs/<run id>/run.json` with its model, settings,
options and the hashes of its conditions. Each loop has a `loop-NNN/` folder with
`prompt.txt`, `reply.txt`, `reasoning.txt`, `solver.py`, `benchmark.json` and
`record.json` (the decision, reason, scores before and after, and timings). The full
request and response are also in `.runtime/llm_logs/`. Valid code becomes an immutable
saved version, so it appears in Benchmark, Head-to-head and the leaderboard next to every
earlier baseline. Runs use the same 20 fixed problems, which keeps them comparable with
those baselines. Since the hidden 10 steer selection and appear as totals in prompts,
their scores show how well a model climbs rather than an unbiased test of generalisation.

**Domain words.** Each loop records any words in the model's reply or code that show it
has recognised the domain, such as "cube". This is for study and never affects a decision.

**Isolation.** Solvers written by a model run unattended as your user, with process
separation only. They could read local files, including `.env`, the judge token and the
hidden problems. The prompt tells them not to, but nothing enforces it.

From the command line, the reviewer must be running because it owns the version registry:

```sh
uv run hill_climb.py --loops 10 --provider openrouter --model some/model --label "first try"
```

To continue a climb, give its id and the number of loops to add:

```sh
uv run hill_climb.py --continue 20261107-081847-40242c --loops 20
```

Add `--start-version <id>`, `--stagnation-after <n>` (0 turns the creativity invitation
off), `--no-attempts`, `--no-examples`, `--thinking on|off|default` (`--thinking-off` still works), `--temperature`, `--max-tokens`,
`--thinking-budget <tokens>` or `--timeout` as needed. The process options are `--repair`, `--edit-mode`,
`--compact-history`, `--escalation`, `--escalate-temperature`, `--exploration-map`, `--brief-tie`
(each with a `--no-` form),
`--confirm-margin <seconds>`, `--samples <n>`, `--sample-temperatures 0.6,0.9,1.2` (`none` clears
it), `--tie-diff-lines <n>` and `--trial-loops <n>`; with
`--continue` they change only the options given. `--solve-seconds 5|30` (default 5) sets a
new climb's time limit per problem; a continued climb keeps its own. Ctrl+C stops following; the run continues in the reviewer. While
a run is going, the reviewer refuses manual benchmarks, head-to-head runs and model calls.

Reviewer API: `GET /api/climbs`, `/api/climb/<id>`, `/api/climb/<id>/loop/<n>`; POST
`/api/climb-start` (`loops`, `provider`, `model`, optional `label`, `base_url`,
`start_version_id`, `stagnation_after`, `include_attempts`, `include_examples` and the
model settings, `inherit_history`, `repair`, `edit_mode`, `compact_history`,
`confirm_margin_seconds`, `samples`, `escalation`, `escalate_temperature`, `trial_loops`, `exploration_map`, `brief_tie`, `tie_diff_lines`, `sample_temperatures` and `max_time_seconds`, 5 or 30, default 30), `/api/climb-continue` (`run_id`, `loops`, optional
`model_settings` and `process`, an object with any of those twelve options),
`/api/climb-stop` (`run_id`), `/api/climb-resume` (`run_id`), `/api/climb-archive` (`run_id`
or `run_ids`, optional `archived`, default true), `/api/climb-delete` (`run_id` or `run_ids`), `/api/climb-move` (`run_id` or `run_ids`, optional absolute `destination` folder; returns `moved_to`). Run summaries include
`line_label` (E7.2), `origin_text`, `offset`, `root_id`, `parent`, `foundation`, `segments`, `process`, `time_limit_seconds`, the best-so-far
`curve` and every loop's `points`, each with `at` (its loop counted from the starting
point), `change`, `repaired`, `repair_tried` and `confirmed`.

## Manual generations and Python versions

Open **Generations → Manual draft** in the reviewer to make one version by hand. It follows the same
steps and rule as a hill climbing loop. Provider, model and settings record provenance
and are filled in by a step 2 model call.

1. **Build prompt** from a parent (the best solver by default) or from scratch.
2. **Invoke model** — send the prompt to Ollama, OpenRouter or another
   OpenAI-compatible endpoint (see *Invoking a model* above), or use a model
   elsewhere and record its provider and model under *Recorded with the version*.
3. **Returned code** — paste or upload the complete `.py` source.
4. **Save** with a title, change notes, hypothesis and dependency notes. Syntax and
   the synchronous `solve(value)` signature are checked; saving never executes
   code. Dependencies must already be installed in the service's environment.
5. **Benchmark** — runs automatically after saving unless unticked.
6. **Compare** — shows whether it scores strictly better than its parent, and opens the
   Benchmark comparison. Journal notes are for you and never reach a prompt.

Each saved version has a downloadable `.py`, source hash, parent, timestamp and
immutable generation metadata. A change requires a new version. Creation,
activation and your notes are recorded in an append-only journal. Older
interactive tests without version IDs are matched by source hash to the first
matching version. Head-to-head results are spot checks; only the fixed benchmark
ranks solvers. Infrastructure failures are reported, and such benchmarks are not
eligible for comparison.


### Where run records live, and archiving or deleting climbs

Everything is under `.runtime/` (excluded from the service ZIP):

- `climbs/<run id>/run.json` is a climb: settings, stretches, conditions, best and a record of
  every loop. Each `loop-NNN/` folder holds `prompt.txt`, `reply.txt`, `reasoning.txt` (the
  model's thinking, when it sent any), `solver.py`, `benchmark.json`, `record.json`, and
  the repair and re-check files when those ran.
- `llm_logs/<id>.json` is every model call in full (request, raw response, reply, thinking,
  usage), with `<id>.stream.txt` for streamed calls.
- `candidate_versions/` holds the version registry and each version's `.py`;
  `benchmarks.json` every benchmark report; `interactive_runs.json` head-to-head and
  Cube lab solves; `prompts/` prompts built by hand for download.
- `metrics/model_calls.json`, with a CSV copy `metrics/model_calls.csv`, is the shared store of
  sizes for every model call (see below).

### Model call metrics: prompt, thinking and code sizes

Every model call, from a climb or a manual generation, gets one row in
`.runtime/metrics/model_calls.json`, keyed by its model log id. The same rows are rewritten to
`model_calls.csv` each time, for spreadsheets and other systems. **Metrics (CSV)** on the
Climbs card downloads it, and `/api/metrics` returns the rows as JSON. Each row holds:

- **Prompt tokens:** the count the server reported, or counted here if it reported none
  (`prompt_tokens_source`).
- **Thinking and answer tokens:** counted with the model's own tokenizer. Servers report
  thinking and answer together as `completion_tokens`, which is kept alongside for comparison.
  The two counted values add up to the reported total, usually exactly or within a few tokens.
  If a model never closes its thinking, the server can send the thinking again as the answer.
  In that case only what the answer adds is counted, and `answer_repeats_thinking` is true.
- **Code size:** lines, characters and tokens of code only, with comments, docstrings and
  blank lines left out. `*_all_lines` keeps the full line count.
  - `reply_code_*` is the code in the reply: a module, or the edit blocks in edit mode.
  - For climb loops, `final_code_*` is the code the loop went on with, after edits were
    applied and any repair. `final_code_from` says whether that was the reply, the edits or
    the repair.
- **Climb tags:** `role` (`loop`, `repair` or `manual`), `run_id`, `loop`, `loop_outcome` and
  `version_number`.

Tokenizers are read from each model's `tokenizer.json` under `~/.omlx/models`. Set
`ALGORITHM54_TOKENIZER_DIRS` to other folders, separated by `:`. A model with no tokenizer
there is counted with another Qwen tokenizer, and `tokenizer_exact` is false. Counting needs
the `tokenizers` package, which is a project dependency.

A climb's card shows average sizes per loop, the loops table has a **Sizes** column, and a
loop's **View** gives the full figures, with the repair call's when there was one. Delete removes
a climb's rows; Move puts them in the zip as `metrics.json`.

To rebuild the store from every model log and climb loop, run this from the project folder:

```bash
uv run run_metrics.py
```

The reviewer also rebuilds it on start when the store is missing. A loop whose model log is gone
is measured from the prompt, reply and thinking files in its loop folder.

To tidy up, tick climbs in the **Climbs** table (the header box ticks every climb shown, so a
whole line at once) and use the bar that appears: **Archive** hides them from the lists and charts
and can be undone (tick **Show archived** to see them; **Unarchive** brings them back).
**Delete…** removes them for good after a confirmation: their folders, model call logs and every
version they saved, with those versions' head-to-head results and benchmark reports (a report is
kept while another version with identical code still uses it). Version numbers are not reused. A
single climb's card also has **Archive** and **Delete…**. A running climb can't be archived or
deleted. A climb that another climb continues from is deleted only together with, or after, that
climb, because it numbers its loops and draws history from it. Deleting waits while a benchmark
or head-to-head is running.

**Move…** (in the bar and on a climb's card) is for analysis elsewhere: it bundles the climbs into
one zip file in a folder you name (default `exported_climbs/` next to this README; the last folder
used is remembered), then removes them from the app exactly as Delete does. The zip holds
`manifest.json` (what's inside, each climb's model, conditions and stretches, and counts),
`climbs/<id>/` (run.json and every loop folder), `model_logs/` (every call in full),
`versions.json` with `versions/<id>.py`, `benchmarks.json` (reports for that code, keyed as in
the app), `head_to_head.json` and `metrics.json` (each model call's sizes). It is written as `.zip.part`, read back and checked, and only
then renamed and the climbs removed, so a failed move leaves the app unchanged. The same rules as
Delete apply: not while running, and a line moves together.

Storage: `.runtime/candidate_versions/registry.json` and never-edited `<id>.py` files,
plus `.runtime/interactive_runs.json`, `.runtime/benchmarks.json` and model call
logs in `.runtime/llm_logs/`. Back up `.runtime` to retain local research
history; it is intentionally excluded from the downloadable service ZIP. A new registry starts empty unless you pass `--candidate`, which imports that file as
the first version. On an existing registry `--candidate` changes nothing.

Reviewer-only API: `GET /api/admin`, `/api/benchmarks` (optional `?max_time_seconds=5`), `/api/job`,
`/api/candidate-version/<id>`, `/api/candidate-download/<id>`; POST
`/api/candidate-save` (code and metadata), `/api/candidate-activate` (`version_id`),
`/api/benchmark-start` (`version_id`), `/api/benchmark-result` (`sha256`, `name`),
`/api/headtohead-start` (`state`, `version_ids`, optional `history`),
`/api/candidate-review` (`version_id`, observations, decision, next_steps).
The benchmark, head-to-head, `/api/unscramble` and `/api/improvement-prompt` routes take an
optional `max_time_seconds` of 5 or 30; without it the reviewer's `--solve-seconds`
default (30) applies. The reviewer screens always send it.
Model calls: `GET /api/llm-providers`, `/api/generation` (the current call),
`/api/llm-logs`, `/api/llm-log/<id>`; POST `/api/llm-models` (`provider`, optional
`base_url`), `/api/generation-start` (`provider`, `model`, `prompt`, `thinking`
`on`/`off`/`default`, optional `base_url`, `system`, `temperature`, `max_tokens`,
`thinking_budget`, `timeout_seconds`, `extra`), `/api/generation-stop`. The
older `/api/unscramble`, `/api/candidate-retry` and `/api/candidate-comparison`
remain available. Same-origin/local-host restrictions apply.

## License

Proving Ground is released under the MIT License (see `LICENSE`). Its dependencies keep their
own licenses. One of them, `kociemba` (used only for the short computer solution in speed cube
training), is GPLv2.
