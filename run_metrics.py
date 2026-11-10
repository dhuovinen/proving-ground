"""Size metrics for every model call, kept in one shared store for later analysis.

One row per model call, keyed by its model log id, in .runtime/metrics/model_calls.json, with
a CSV copy (model_calls.csv) rewritten alongside it for spreadsheets and other systems.

Each row holds:
  prompt tokens      as the server reported them (usage.prompt_tokens), else counted here
  thinking tokens    counted here from the thinking text with the model's own tokenizer:
                     servers report thinking and answer together as completion tokens
  answer tokens      counted here from the visible reply
  code size          lines, characters and tokens of code only: comments, docstrings and
                     blank lines are left out. Both the code in the reply and, for climb
                     loops, the final code the loop went on with (after edits and repair).

Counts need the `tokenizers` package and the model's tokenizer.json, looked for under the
folders in ALGORITHM54_TOKENIZER_DIRS (default ~/.omlx/models). A model with no tokenizer of
its own is counted with another Qwen tokenizer found there and marked as approximate.

As a command, `python run_metrics.py` rebuilds the store from every model log and climb.
"""
from __future__ import annotations

import ast
import csv
import io
import json
import os
import re
import threading
import tokenize
from datetime import datetime, timezone
from pathlib import Path

try:
    from tokenizers import Tokenizer
except ImportError:  # Sizes in characters and lines still work without it.
    Tokenizer = None

ROOT = Path(__file__).resolve().parent
LOG_ID = re.compile(r"\d{8}-\d{6}-[0-9a-f]{6}")
EDIT_BLOCK = re.compile(r"^<{5,9} ?SEARCH[^\n]*\n.*?^>{5,9} ?REPLACE[^\n]*$", re.M | re.S)
COLUMNS = ("log_id", "started_at", "model", "provider", "thinking", "outcome", "finish_reason", "elapsed_seconds",
           "role", "run_id", "loop", "loop_outcome", "version_number",
           "prompt_chars", "prompt_tokens", "prompt_tokens_source", "completion_tokens",
           "thinking_chars", "thinking_tokens", "answer_chars", "answer_tokens", "answer_repeats_thinking",
           "reply_code_kind", "reply_code_lines", "reply_code_chars", "reply_code_tokens", "reply_code_all_lines",
           "final_code_from", "final_code_lines", "final_code_chars", "final_code_tokens", "final_code_all_lines",
           "tokenizer", "tokenizer_exact")


def code_only(source):
    """The source with comments, docstrings and blank lines removed; trailing spaces trimmed."""
    lines = source.splitlines()
    dropped, cut = set(), {}
    try:
        for node in ast.walk(ast.parse(source)):
            if (isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant)
                    and isinstance(node.value.value, str)):
                dropped.update(range(node.lineno, node.end_lineno + 1))  # Docstrings and other bare strings.
        for token in tokenize.generate_tokens(io.StringIO(source).readline):
            if token.type == tokenize.COMMENT:
                cut[token.start[0]] = token.start[1]
    except (SyntaxError, ValueError, tokenize.TokenError):
        # Not parseable Python (edit blocks, a truncated reply): drop whole-line comments only.
        dropped = {n for n, line in enumerate(lines, 1) if line.lstrip().startswith("#")}
        cut = {}
    kept = []
    for number, line in enumerate(lines, 1):
        if number in dropped:
            continue
        line = line[:cut[number]] if number in cut else line
        if line.strip():
            kept.append(line.rstrip())
    return "\n".join(kept) + "\n" if kept else ""


class TokenCounter:
    """Counts tokens with each model's own tokenizer, loaded once from its tokenizer.json."""

    def __init__(self, folders=None):
        if folders is None:
            folders = os.environ.get("ALGORITHM54_TOKENIZER_DIRS") or str(Path.home() / ".omlx" / "models")
            folders = [Path(p).expanduser() for p in folders.split(os.pathsep) if p]
        self.folders, self.loaded, self.lock = [Path(f) for f in folders], {}, threading.Lock()

    def files(self):
        found = {}
        for folder in self.folders:
            if folder.is_dir():
                for path in sorted(folder.glob("**/tokenizer.json")):
                    found.setdefault(path.parent.name, path)
        return found

    def tokenizer(self, model):
        """(tokenizer, its name, exact) for this model; another Qwen tokenizer when it has none."""
        if Tokenizer is None:
            return None, None, False
        with self.lock:
            if model not in self.loaded:
                files = self.files()
                name = (model or "").split("/")[-1]
                exact = name in files
                if not exact:
                    family = [n for n in files if n.lower().startswith("qwen")] or list(files)
                    name = family[0] if family else None
                self.loaded[model] = (Tokenizer.from_file(str(files[name])) if name else None, name, exact)
            return self.loaded[model]

    def count(self, text, model):
        tokenizer = self.tokenizer(model)[0]
        if tokenizer is None:
            return None
        return len(tokenizer.encode(text or "", add_special_tokens=False).ids) if text else 0


def thinking_setting(body):
    switch = (body.get("chat_template_kwargs") or {}).get("enable_thinking")
    effort = body.get("reasoning_effort")
    if switch is True or (switch is None and effort not in (None, "none")):
        return "on"
    return "off" if switch is False or effort == "none" else "default"


class MetricsStore:
    def __init__(self, path=ROOT / ".runtime" / "metrics" / "model_calls.json", counter=None):
        self.path, self.counter = Path(path), counter or TokenCounter()
        self.lock = threading.Lock()
        self.rows = self.load()

    def load(self):
        try:
            return json.loads(self.path.read_text()).get("calls", {})
        except (OSError, ValueError):
            return {}

    def save(self):
        """Write the JSON store and its CSV copy; each replaces the old file only when complete."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        rows = sorted(self.rows.values(), key=lambda r: r["log_id"])
        data = {"format": "algorithm54-model-call-metrics/1", "updated_at": datetime.now(timezone.utc).isoformat(),
                "columns": COLUMNS, "notes": __doc__.split("\n\n")[2].strip(), "calls": {r["log_id"]: r for r in rows}}
        temporary = self.path.with_suffix(".tmp")
        temporary.write_text(json.dumps(data, indent=1))
        temporary.replace(self.path)
        table = self.path.with_suffix(".csv")
        temporary = table.with_suffix(".csv.tmp")
        with open(temporary, "w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, COLUMNS, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(rows)
        temporary.replace(table)

    def code_size(self, prefix, source, model):
        source = source or ""
        kept = code_only(source)
        return {f"{prefix}_lines": kept.count("\n"), f"{prefix}_chars": len(kept),
                f"{prefix}_tokens": self.counter.count(kept, model), f"{prefix}_all_lines": len(source.splitlines())}

    def measure(self, *, log_id, model, prompt, reasoning, content, code, usage=None, extra=None):
        """One row from the texts of a call; usage is the server's own token report, if any."""
        usage = usage or {}
        tokenizer, name, exact = self.counter.tokenizer(model)
        reported = usage.get("prompt_tokens")
        edits = EDIT_BLOCK.findall(content or "")
        # A model that never closes its thinking can have the server send it again as the answer.
        # Only what the answer adds is counted as answer, so thinking + answer match the server's total.
        repeats = bool(reasoning and (content or "").startswith(reasoning))
        content = content[len(reasoning):] if repeats else content
        row = {"log_id": log_id, "model": model, "prompt_chars": len(prompt or ""),
               "prompt_tokens": reported if reported is not None else self.counter.count(prompt, model),
               "prompt_tokens_source": "reported" if reported is not None else ("counted" if tokenizer else None),
               "completion_tokens": usage.get("completion_tokens"),
               "thinking_chars": len(reasoning or ""), "thinking_tokens": self.counter.count(reasoning, model),
               "answer_chars": len(content or ""), "answer_tokens": self.counter.count(content, model),
               "answer_repeats_thinking": repeats,
               "reply_code_kind": "edits" if edits else ("module" if code else "none"),
               **self.code_size("reply_code", "\n".join(edits) if edits else code, model),
               "tokenizer": name, "tokenizer_exact": exact if tokenizer else None}
        return {**row, **(extra or {})}

    def from_log(self, log):
        request = (log.get("request") or {}).get("body") or {}
        response = log.get("response") or {}
        prompt = "\n".join(m.get("content") or "" for m in request.get("messages") or [])
        return self.measure(log_id=log["id"], model=log.get("model"), prompt=prompt, reasoning=response.get("reasoning"),
                            content=response.get("content"), code=response.get("extracted_code"), usage=response.get("usage"),
                            extra={"started_at": log.get("started_at"), "provider": log.get("provider"),
                                   "thinking": thinking_setting(request), "outcome": log.get("outcome"),
                                   "finish_reason": response.get("finish_reason"), "elapsed_seconds": log.get("elapsed_seconds"),
                                   # A climb's calls are tagged loop or repair once their loop ends.
                                   "role": "climb" if log.get("origin") == "climb" else "manual"})

    def record_call(self, log):
        """Add or refresh a finished call's row, keeping what a climb has tagged it with."""
        row = self.from_log(log)
        with self.lock:
            kept = {k: v for k, v in self.rows.get(row["log_id"], {}).items()
                    if k in ("role", "run_id", "loop", "loop_outcome", "version_number") or k.startswith("final_code")}
            self.rows[row["log_id"]] = {**row, **kept}
            self.save()

    def record_loop(self, record, *, final_code, final_from, folder=None, model=None, save=True):
        """Tag a climb loop's model calls with their climb and loop, and the loop's call with its final code."""
        with self.lock:
            calls = [(record.get("model_log_id"), "loop", "", None),
                     ((record.get("repair") or {}).get("model_log_id"), "repair", "repair_", record.get("repair"))]
            for log_id, role, prefix, part in calls:
                if not log_id:
                    continue
                row = self.rows.get(log_id)
                if row is None and folder is not None:
                    row = self.from_folder(record, folder, prefix, log_id, part)
                if row is None:
                    continue
                row.update(role=role, run_id=record.get("run_id"), loop=record.get("loop"),
                           loop_outcome=record.get("outcome"), version_number=record.get("version_number"))
                if role == "loop":
                    row.update(final_code_from=final_from,
                               **self.code_size("final_code", final_code, model or row.get("model")))
                self.rows[log_id] = row
            if save:
                self.save()

    def from_folder(self, record, folder, prefix, log_id, part):
        """A row from the texts a loop folder keeps, for calls whose model log is gone."""
        def text(name):
            path = Path(folder) / name
            return path.read_text(encoding="utf-8") if path.exists() else ""
        source = part if prefix else record
        content = text(prefix + "reply.txt")
        if not content and not text(prefix + "prompt.txt"):
            return None
        from model_client import extract_code
        return self.measure(log_id=log_id, model=record.get("model"), prompt=text(prefix + "prompt.txt"),
                            reasoning=text(prefix + "reasoning.txt"), content=content, code=extract_code(content),
                            usage=source.get("usage"),
                            extra={"started_at": record.get("started_at"), "thinking": record.get("thinking"),
                                   "outcome": "done", "finish_reason": source.get("finish_reason"),
                                   "elapsed_seconds": source.get("model_seconds"), "note": "model log gone; measured from the loop folder"})

    def remove(self, log_ids):
        with self.lock:
            gone = [i for i in log_ids if self.rows.pop(i, None) is not None]
            if gone:
                self.save()
        return len(gone)

    def for_logs(self, log_ids):
        with self.lock:
            return [dict(self.rows[i]) for i in log_ids if i in self.rows]

    def loop_metrics(self, record):
        """The loop's call row (with its final code) and its repair call's row, if any."""
        with self.lock:
            main = self.rows.get(record.get("model_log_id"))
            repair = self.rows.get((record.get("repair") or {}).get("model_log_id"))
            return {"call": dict(main) if main else None, "repair": dict(repair) if repair else None}

    def rebuild(self, log_dir, climbs_dir, versions_dir=None):
        """Measure every model log, then tag the calls of every climb loop. Returns counts."""
        known = saved_code(*(f for f in (versions_dir, climbs_dir) if f))
        rows = {}
        for path in sorted(Path(log_dir).glob("*.json")):
            if not LOG_ID.fullmatch(path.stem):
                continue
            try:
                log = json.loads(path.read_text())
            except (OSError, ValueError):
                continue
            if log.get("response") is not None:
                rows[log["id"]] = self.from_log(log)
        with self.lock:
            self.rows = rows
        loops = 0
        for run_file in sorted(Path(climbs_dir).glob("*/run.json")):
            run = json.loads(run_file.read_text())
            for record in run.get("loops", []):
                folder = run_file.parent / f"loop-{record['loop']:03d}"
                final, source = final_code(record, folder, known)
                self.record_loop(record, final_code=final, final_from=source, folder=folder,
                                 model=record.get("model") or run["model"]["model"], save=False)
                loops += 1
        with self.lock:
            self.save()
            return {"calls": len(self.rows), "loops": loops,
                    "tagged": sum(1 for r in self.rows.values() if r.get("run_id"))}


def final_code(record, folder, known=None):
    """The code a finished loop went on with, read back from its folder, and where it came from.

    known maps sha256 to saved code, for a duplicate whose code was not written again.
    """
    folder = Path(folder)
    repaired = (record.get("repair") or {}).get("used") == "repaired"
    kind = (record.get("change") or {}).get("kind")
    origin = "repair" if repaired else ("edits applied to the best" if kind == "edit" else "reply")
    for name in ("solver.py",) + (() if repaired else ("solver_original.py",)):
        if (folder / name).exists():
            return (folder / name).read_text(encoding="utf-8"), origin
    if record.get("outcome") in ("no_code", "invalid_code"):
        return "", None
    if (known or {}).get(record.get("sha256")):
        return known[record["sha256"]], origin
    reply = folder / ("repair_reply.txt" if repaired else "reply.txt")
    if kind != "edit" or repaired:
        from model_client import extract_code
        return (extract_code(reply.read_text(encoding="utf-8")) if reply.exists() else ""), origin
    return "", None  # Edits that were neither scored nor kept: nothing left to measure.


def saved_code(*folders):
    """sha256 -> code for every saved version and loop solver under these folders."""
    import hashlib
    known = {}
    for folder in folders:
        for path in Path(folder).glob("**/*.py"):
            code = path.read_text(encoding="utf-8")
            known.setdefault(hashlib.sha256(code.encode()).hexdigest(), code)
    return known


def main():
    runtime = ROOT / ".runtime"
    store = MetricsStore(runtime / "metrics" / "model_calls.json")
    counts = store.rebuild(runtime / "llm_logs", runtime / "climbs", runtime / "candidate_versions")
    print(f"Measured {counts['calls']} model calls; {counts['tagged']} belong to {counts['loops']} climb loops.")
    print(f"Saved to {store.path} and {store.path.with_suffix('.csv')}")


if __name__ == "__main__":
    main()
