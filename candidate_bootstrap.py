"""Public execution adapter. Runs in the candidate directory without judge data."""
import contextlib
import importlib.util
import json
import sys

sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parent))
value = json.loads(sys.stdin.read())["value"]
with contextlib.redirect_stdout(sys.stderr):
    spec = importlib.util.spec_from_file_location("candidate", "candidate.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    result = module.solve(value)
if not isinstance(result, str):
    raise TypeError("solve must return a JSON-encoded string")
sys.stdout.write(json.dumps({"result": result}))
