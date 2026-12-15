# Idea: split each loop into a planner and a coder

**Status:** idea only, for later review. Nothing has been built.
**Recorded:** 5 Dec 2026, during the E2.3 gemma4 branch
**Related:** `hill_climb.py` (one prompt per sample now), the samples, trials, escalation and
exploration map features, and the E2.2 and E2.3 results

## The idea

Today each sample is one prompt. The same model reads the history, picks a strategy and
writes the full module in one reply. The idea is to split that into two steps:

1. **Planner.** It reviews the prior runs: what was tried, what scored well or badly, and the
   exploration map. It may also read the current best code. From that, it picks the strategy
   for this loop and writes it down as a short plan.
2. **Coder.** It gets the plan and the current code, and writes the module.
   - It could be the same model at a different temperature, for example a cooler coder that
     carries out a bolder plan.
   - Or it could be a different model that is stronger at writing code.

## Why it might help

- **Reasoning and coding compete in one reply.** Long thinking about strategy uses up the
  token budget, and several samples in E2.2 put reasoning text where the approach line or
  code should be. Gemma4's early samples (loops 1–2) returned broken code or no code at all
  in 2 of 6 tries.
- **Strategy and code could get their own settings.** The planner could run hot for variety,
  and the coder could run cool for correct code.
- **Different models are good at different things.** One model might plan well but code
  poorly, and the opposite for another.
- **Plans are easier to steer.** The plans could be kept and deduplicated before any code is
  written, so samples don't spend a full loop on the same idea. Today duplicates are found
  only after benchmarking.
- **Plans are easier to study.** A short written plan per loop would make it easier to see
  which strategies help.

## Open questions to assess

- **Does it beat a single prompt at the same cost?** Two calls cost more time per loop. A fair
  test fixes the time or token budget and compares hidden score and moves.
- **Should the planner read the code?** That gives it more context, but the prompt is longer,
  and it may only make small tuning suggestions. One option is to compare a planner that sees
  only history and scores with one that also sees the code.
- **How detailed should the plan be?** One line ("swap greedy deep-dive for a 5-wide beam")
  versus a step-by-step design. A vague plan leaves the coder guessing. A very detailed plan
  is nearly code already.
- **Can the coder disagree?** It might need to say that a plan won't work, or report back when
  it can't carry it out.
- **How does it fit with samples?** Choices include one plan with 3 coder samples, 3 plans with
  1 coder sample each, or a mix. Trials and escalation would then act on plans, not just code.
- **Which pairings to test?** Candidates include the same model for both (with different
  temperatures), 27B planning with a coding model writing, and gemma4 or Qwen4 in either role.
- **Domain-hint rule.** The planner prompt must stay free of domain hints, the same as today's
  prompt. Its plans should also be checked for domain terms the same way samples are now.
- **Lineage and labels.** It would be a new process option on a stretch, so it can be compared
  stretch against stretch. If the planner is a different model, the record must show both
  models.

## A possible first test

Branch from a fixed version (for example E2.2.135, v394) and run two stretches with matching
loop counts and time budgets:

- **A:** today's single prompt, 3 samples.
- **B:** the planner writes 3 different plans, and the coder writes one sample per plan.

Compare improvements, hidden score and moves, broken or missing code, duplicates, and time per
loop.
