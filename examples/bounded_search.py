"""Abstract, shallow search baseline for exercising the pipeline, not a full solver."""
import json
import time
from collections import deque
from transformations import apply, MOVE_COUNT


def solve(value: str) -> str:
    data = json.loads(value)
    start, target = data["start_state"], data["target_state"]
    deadline = time.monotonic() + min(1.0, data["max_time_seconds"] * 0.8)
    queue, seen, calls = deque([(start, [])]), {start}, 0
    solution = None
    while queue and time.monotonic() < deadline:
        state, path = queue.popleft()
        if state == target:
            solution = path
            break
        if len(path) >= 2:
            continue
        for move in range(MOVE_COUNT):
            if time.monotonic() >= deadline:
                break
            next_state = apply(state, move)
            calls += 1
            if next_state == target:
                solution = path + [move]
                break
            if next_state not in seen:
                seen.add(next_state)
                queue.append((next_state, path + [move]))
        if solution is not None:
            break
    return json.dumps({"solved": solution is not None, "solution": solution or [],
                       "statistics": {"states_examined": len(seen), "function_calls": calls}})
