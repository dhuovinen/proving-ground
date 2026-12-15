# Early runs review: manual versions and the first hill climbs

Reviewed 12 Nov 2026 from the app's own records: the version registry
(`.runtime/candidate_versions/registry.json`), the benchmark store
(`.runtime/benchmarks.json`), the model call logs (`.runtime/llm_logs/`), and each
climb's `run.json`. Every number below comes from those files. Nothing was re-run.

## The short answer

There's no discrepancy between runs of the same model. **No Qwen model has ever produced
a solver that scored better than 5 of the 10 scored problems.** The two versions that solve
everything were not written by Qwen:

| Version | Written by | Scored (hidden) problems solved | Moves on those |
| --- | --- | --- | --- |
| M1 (v1) and M2 (v2) | The agent in this Codex workspace, 31 Oct (model not recorded) | **10 / 10** | 16,887 |
| M3 (v3) "Claude_Advanced" | Anthropic Opus 5.5, outside the app | **10 / 10** | 573 |
| M4 (v4) "Qwen35b-a3b-test1" | Qwen-AgentWorld-35B-A3B, thinking off | 1 / 10 | 3 |
| M5 (v106) "Qwen35b-a3b-20261108" | Qwen-AgentWorld-35B-A3B, thinking on | 1 / 10 | 3 |
| E1.1.1 (v5), first climb loop | Qwen3.8-27B, thinking off | 0 / 10 | – |
| Best of any climb (E1.2.47, E2.2.39) | Qwen3.8-27B | 5 / 10 | 34–37 (5 unsolved) |

Qwen did see the working Opus solver twice. On 3 Nov and 6 Nov the full M3 source was
pasted into manual prompts. Neither output was saved as a version or benchmarked, so no
score exists for "Qwen improving M3". The 6 Nov prompt also told the model to use an
approach that hadn't been tried before, so it was asked to throw M3's method away.

Two things make the numbers look further apart than they are:

1. **The benchmark page shows 20 problems; climbs show 10.** The 20 are 10 practice
   problems plus 10 hidden ones. Climbs score only the 10 hidden ones. "20/20" on the
   benchmark page is the same thing as "10/10" in a climb.
2. **Climb totals count each unsolved problem as 10,000 moves.** 5/10 at "50,037 moves"
   means about 37 moves for the five solved problems plus 5 × 10,000.

## The versions one by one

### M1: "Imported baseline" (v1, 31 Oct)

- **Origin:** `candidates/unscrambler.py`, imported unchanged when the version store was
  created. The registry records no model, prompt or settings. The project's working notes
  (`../../PROGRESS.md` and `../../NOTES.md`, 31 Oct entries) show where it came from:
  - It was written in this Codex workspace in the early hours of 31 Oct, when you asked
    for model-ready instructions and an executable solver for any reachable start. The
    timeline:
    - prototype `work/prototype_abstract_solver.py` (00:16);
    - final `outputs/abstract_solver/solver.py` (00:18);
    - copied byte-for-byte to `candidates/unscrambler.py` (11:01);
    - imported as v1 at 17:59 UTC.
  - It was an agent build, not a single prompt. The agent ran it against the live
    service and the real judge, and wrote 11 test groups, including 60 extra random long
    scrambles. Before it was handed over, it had solved 20/20 problems in under 0.82 s
    each.
  - The notes don't name the model. The folder is a Codex project, so it was most likely
    the Codex agent, but no file confirms that.
- **Method:** learns each move's exact permutation by probing, then solves by group
  factorization with sympy (Schreier–Sims). This is a textbook, guaranteed method, but it
  produces very long answers.
- **Results at 30 s:** 20/20 problems, 0.3–0.8 s each. Hidden: 10/10 using 16,887 moves.
  Even a 3-move scramble got a 769-move answer.

### M2: "Baseline reproducibility check" (v2, 31 Oct)

- A byte-for-byte copy of M1 (same SHA-256), made only to test the version workflow.
  Same benchmark as M1.

### M3: "Claude_Advanced" (v3, 31 Oct)

- **Origin:** Anthropic Opus 5.5, produced outside this app. The registry has the provider
  and model but no prompt, settings, thinking mode or token counts. Nothing records whether
  Opus could run and test its code against the service while writing it.
  `docs/claude_advanced_overview.html` describes the method.
- **Method:** probes all 27 moves (81 calls) to build an exact model. It finds the pieces,
  builds a 4-move lookup table (~230,000 entries), and places pieces greedily with a
  meet-in-the-middle search. It finishes the hard leftovers with commutators, removes wasted
  moves, and replays the answer on the real service before reporting.
- **Size:** 655 lines.
- **Results:** 20/20 at both 30 s and 5 s; the slowest problem took 3.1 s at 30 s.
  Hidden: 10/10 using 573 moves.

### M4: "Qwen35b-a3b-test1" (v4, 6 Nov)

- **Model:** Qwen-AgentWorld-35B-A3B-oQ4 on local oMLX.
- **Parameters:** thinking off (`reasoning_effort: none`). No max_tokens, temperature or
  top_p were sent, so the server defaults applied.
- **Usage:** 2,267 prompt tokens and 1,113 output tokens, generated in 19 s.
- **Prompt:** 6,766 characters, the older manual "Improve an executable Python algorithm…"
  prompt. No code was supplied: it ends "START FROM SCRATCH". It differs from the climb
  prompt in three ways:
  - It lists the output of all 27 moves applied to the solved state.
  - Its "example current scrambled state" is actually the solved state, a quirk of that
    prompt build.
  - It doesn't ask for diagnostics in the output.
- **Output:** 115 lines. Your notes on the version: changes "Brand new", hypothesis
  "Likely poor performance".
- **Results at 30 s:** 2/20 (depth 1 and depth 3 only); everything else timed out.
  Hidden: 1/10.

### M5: "Qwen35b-a3b-20261108" (v106, 8 Nov)

- **Model:** Qwen-AgentWorld-35B-A3B-oQ4.
- **Parameters:** thinking on (`enable_thinking: true`, `reasoning_effort: medium`) and
  max_tokens 65,536. Temperature was not set.
- **Usage:** 1,132 prompt tokens and 10,996 output tokens, most of them thinking (38,432
  thinking characters against 3,287 answer characters). Generated in 172 s.
- **Prompt:** the current from-scratch climb prompt, word for word (3,881 characters).
  No code was supplied.
- **Not saved:** a run two minutes earlier with thinking off (log 20261108-190256) gave a
  190-line A* solver that was never saved or benchmarked.
- **Output:** 99 lines, an A* search on the raw strings that uses Hamming distance.
- **Results:** 3/20 at both 30 s and 5 s, solving depths 1, 3 and 4. Hidden: 1/10.
- This version started experiment E2.

## The first hill climbs

All climbs use the same benchmark, engine and time-limit rules, so their scores compare
with the versions above.

| Climb | Started from | Model | Thinking | Limit | First loop | Best |
| --- | --- | --- | --- | --- | --- | --- |
| **E1.1** (7 Nov, 3 loops) | No code | Qwen3.8-27B-MTPLX-Optimized-Speed | **off** | 30 s | 0/10 | 2/10 (loop 2) |
| E1.2 (7 Nov, 55 loops) | E1.1.3 | Qwen3.8-27B | off | 30 s | 0/10 | 5/10 (loop 47) |
| E1.3 (8 Nov, 10 loops) | E1.2.47 | Qwen3.8-27B | off | 30 s | 0/10 | 5/10 (no gain) |
| **E2.1** (8 Nov, 20 loops) | M5 | Qwen-AgentWorld-35B-A3B | on | **5 s** | 2/10 | 3/10 (loop 11) |
| E2.2 (8–10 Nov, 60 loops) | E2.1.11 | 35B for loops 1–20, then Qwen3.8-27B | on | 30 s | 3/10 (tied) | 5/10 (loop 39) |

Common to every climb so far:

- **Temperature and top_p have never been set**, so the server defaults applied.
- max_tokens was 65,536.
- The 600 s timeout applies per call; long thinking calls still finished because the
  output streams.

### E1.1, loop 1: the first climb's initial version

- **Model:** Qwen3.8-27B-MTPLX-Optimized-Speed with thinking off
  (`enable_thinking: false`, `reasoning_effort: none`).
- **Prompt:** the from-scratch prompt, the same text M5 later used (3,881 characters,
  1,134 tokens). It states that no earlier solution is provided, and that's true: no code
  was supplied. It gives the interface, the scoring rules, a request for diagnostics and
  the 10 practice problems. It doesn't include the 27 move observations M4's prompt had.
- **Usage:** 3,896 output tokens, generated in 388 s.
- **Output:** a plain two-way breadth-first search ("Bidirectional BFS with 27 generators").
- **Result:** 0/20. Hidden: 0/10. Every problem above 1 move timed out.
- **Loop 2:** a randomized two-way search that reached 2/10 hidden (5/20 overall), still
  only the shallow problems.

### What the climbs found after that

- **Qwen keeps rediscovering search, not the group-theory approach.** Every Qwen solver is
  some form of search (BFS, beam, A* or annealing) on the raw states. That is the 5/10
  ceiling. Both best climb versions (E1.2.47 and E2.2.39) solve exactly the five hidden
  problems scrambled with 3 to 10 moves. They fail all five scrambled with 11 to 21 moves.
- M1 and M3 succeed because they first learn each move as an exact permutation and then
  use group structure: a factorization in M1, pieces and commutators in M3. No search can
  reach depth 20 in 30 s in pure Python.
- Thinking on (E2) didn't break the ceiling. E2.2 also reached 5/10, at much higher cost
  per loop (25–70 min against about 15 min with thinking off).

## Where the 10/10 code was shown to Qwen

| Date | Model | Supplied code | What the prompt asked | Kept? |
| --- | --- | --- | --- | --- |
| 3 Nov | qwen3.5:9b (Ollama), thinking off | **M3, all 656 lines** | "EXISTING CANDIDATE CODE — improve this" | No. A 286-line answer, never saved or benchmarked. |
| 6 Nov | Qwen3.8-27B, thinking off | **M3, all 656 lines** as "parent code" | "Pick an approach that has not been tried before" | No. A 375-line greedy beam search, never saved or benchmarked. |

Climbs never start from M1 or M3. E1 started from no code and E2 from M5. Of the inputs that
can make a big difference, the strong existing solver has been in front of Qwen only twice,
in manual tests, and was never scored.

## Differences between the runs that matter

| Factor | M4 | M5 | E1.1.1 | E2.1.1 |
| --- | --- | --- | --- | --- |
| Model | 35B-A3B | 35B-A3B | 27B | 35B-A3B |
| Thinking | off | on (medium) | off | on (medium) |
| max_tokens | server default | 65,536 | 65,536 | 65,536 |
| Temperature | default | default | default | default |
| Prompt | old "Improve…" with 27 move observations | from-scratch climb prompt | same as M5 | climb prompt plus M5's code and results |
| Code supplied | no | no | no | yes (M5) |
| Output tokens | 1,113 | 10,996 | 3,896 | 14,993 |
| Hidden solved | 1/10 | 1/10 | 0/10 | 2/10 |

## Conclusions

1. **You're remembering the scores correctly but not who wrote them.** The 20/20 (10/10)
   results belong to M1 (the Codex workspace agent's sympy factorization solver) and M3 (Opus 5.5). Every
   Qwen-written version has scored 0–3/10 from scratch and at most 5/10 after many loops.
2. **The model and the thinking setting have mattered far less than the approach.** Both
   Qwen models, with thinking on or off, land on search and hit the same depth wall.
3. **Some inputs have never been tried in a scored run:**
   - **Starting a climb from M3 or M1:** "make this shorter" for M1, or "keep this method
     and cut moves" for M3. This is the most direct test of whether Qwen can improve
     strong code rather than invent it.
   - **Temperature:** never set in any run.
   - **A prompt that names the methods that work:** probe for exact permutations, then use
     group structure. The current prompt deliberately avoids puzzle knowledge, which is
     reasonable, but it means Qwen never hears of the method that wins.
4. **Some useful records are missing.** M3 has no stored prompt or settings. M1's
   origin is known only from the workspace notes, which don't name its model. Two good manual Qwen outputs (3 Nov and 6 Nov) were never saved, so
   they can't be benchmarked now except from the logs.
