"""Local candidate sources (never edited; removed only with the climb that made them) and a reviewer journal."""
from __future__ import annotations

import ast
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import threading
import uuid


def now():
    return datetime.now(timezone.utc).isoformat()


def text_field(value, name, limit=16000):
    if not isinstance(value, str) or len(value) > limit:
        raise ValueError(f"{name} must be text, at most {limit} characters")
    return value.strip()


def validate_source(source):
    if not isinstance(source, str) or not source.strip() or len(source.encode()) > 180000:
        raise ValueError("Provide Python source (maximum 180 KB)")
    try:
        tree = ast.parse(source)
        compile(tree, "candidate.py", "exec")
    except (SyntaxError, ValueError) as error:
        raise ValueError(f"Python syntax error: {error}") from None
    functions = [node for node in tree.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                 and node.name == "solve"]
    if len(functions) != 1 or not isinstance(functions[0], ast.FunctionDef):
        raise ValueError("Define exactly one synchronous top-level solve(value) function")
    args = functions[0].args
    if len(args.posonlyargs + args.args) != 1 or args.vararg or args.kwarg or args.kwonlyargs:
        raise ValueError("solve must accept exactly one positional input: solve(value: str) -> str")
    return hashlib.sha256(source.encode()).hexdigest()


class CandidateVersions:
    def __init__(self, directory, baseline_path):
        self.directory = Path(directory)
        self.file = self.directory / "registry.json"
        self.lock = threading.RLock()
        if self.file.exists():
            self.data = json.loads(self.file.read_text())
            # Manual versions (any not made by a climb loop) are numbered M1, M2… in creation order.
            unnumbered = [v for v in self.data["versions"] if self.is_manual(v) and not v.get("manual_number")]
            for version in sorted(unnumbered, key=lambda v: v["number"]):
                version["manual_number"] = self.next_manual_number()
            if unnumbered:
                self._save()
        else:
            self.data = {"versions": [], "active_id": None, "journal": []}
            if baseline_path and Path(baseline_path).exists():
                version = self.create({"title": "Imported baseline", "code": Path(baseline_path).read_text(),
                            "changes": "Existing configured solver imported without changing its source."})
                self.activate(version["id"])

    @staticmethod
    def is_manual(version):
        return not (version.get("settings") or {}).get("run_id")

    def next_manual_number(self):
        """Like version numbers, M numbers follow the highest ever given and are never reused."""
        return max([v.get("manual_number") or 0 for v in self.data["versions"]]
                   + [self.data.get("last_manual_number", 0)]) + 1

    def _save(self):
        self.directory.mkdir(parents=True, exist_ok=True)
        temporary = self.file.with_suffix(".tmp")
        temporary.write_text(json.dumps(self.data, indent=2, allow_nan=False) + "\n")
        temporary.replace(self.file)

    def _find(self, version_id):
        version = next((v for v in self.data["versions"] if v["id"] == version_id), None)
        if version is None:
            raise ValueError("Unknown candidate version")
        return version

    def snapshot(self):
        with self.lock:
            return json.loads(json.dumps(self.data))

    def get(self, version_id=None):
        with self.lock:
            version_id = version_id or self.data["active_id"]
            if version_id is None:
                return {"id": None, "code": "", "sha256": None, "title": "No active candidate"}
            version = dict(self._find(version_id))
            if re.fullmatch(r"[0-9a-f]{32}", version["id"]) is None:
                raise ValueError("Invalid stored candidate identifier")
            with (self.directory / (version["id"] + ".py")).open(encoding="utf-8", newline="") as source_file:
                source = source_file.read()
            if hashlib.sha256(source.encode()).hexdigest() != version["sha256"]:
                raise ValueError("Stored candidate source hash mismatch")
            return {**version, "code": source}

    def create(self, payload):
        if not isinstance(payload, dict):
            raise ValueError("Provide a version object")
        source = payload.get("code")
        digest = validate_source(source)
        title = text_field(payload.get("title", ""), "title", 120)
        if not title:
            raise ValueError("Give this version a title")
        settings = payload.get("settings", {})
        if not isinstance(settings, dict):
            raise ValueError("Generation settings must be a JSON object")
        try:
            if len(json.dumps(settings, allow_nan=False)) > 16000:
                raise ValueError("Generation settings are too large")
        except (TypeError, ValueError):
            raise ValueError("Generation settings must be a finite JSON object, at most 16000 characters") from None
        metadata = {field: text_field(payload.get(field, ""), field, 240000 if field == "prompt" else 16000)
                    for field in ("changes", "hypothesis", "provider", "model", "settings_notes", "prompt")}
        with self.lock:
            parent = payload.get("parent_id") or None
            if parent is not None:
                self._find(parent)
            # Numbers follow the highest ever kept, so a number is never reused after a deletion.
            number = max([v["number"] for v in self.data["versions"]] + [self.data.get("last_number", 0)]) + 1
            version = {"id": uuid.uuid4().hex, "number": number,
                       "title": title, "sha256": digest, "created_at": now(),
                       "parent_id": parent, "settings": settings, **metadata}
            if self.is_manual(version):
                version["manual_number"] = self.next_manual_number()
            self.directory.mkdir(parents=True, exist_ok=True)
            # Never modify an existing source; every save receives a new identity.
            with (self.directory / (version["id"] + ".py")).open("x", encoding="utf-8") as output:
                output.write(source)
            self.data["versions"].append(version)
            self.data["journal"].append({"id": uuid.uuid4().hex, "created_at": now(),
                         "version_id": version["id"], "kind": "created", "text": metadata["changes"] or title})
            self._save()
            return dict(version)

    def remove(self, version_ids):
        """Delete versions for good: their sources, records and journal entries. Only climb deletion
        calls this, to take a climb's versions with it. Returns the removed versions."""
        ids = set(version_ids)
        with self.lock:
            removed = [v for v in self.data["versions"] if v["id"] in ids]
            if not removed:
                return []
            self.data["last_number"] = max([v["number"] for v in self.data["versions"]] + [self.data.get("last_number", 0)])
            self.data["last_manual_number"] = self.next_manual_number() - 1
            self.data["versions"] = [v for v in self.data["versions"] if v["id"] not in ids]
            self.data["journal"] = [e for e in self.data["journal"] if e.get("version_id") not in ids]
            for version in self.data["versions"]:
                if version.get("parent_id") in ids:
                    version["parent_id"] = None
            if self.data["active_id"] in ids:
                self.data["active_id"] = self.data["versions"][-1]["id"] if self.data["versions"] else None
            self._save()
            for version in removed:
                if re.fullmatch(r"[0-9a-f]{32}", version["id"]):
                    (self.directory / (version["id"] + ".py")).unlink(missing_ok=True)
            return removed

    def activate(self, version_id):
        with self.lock:
            version = self.get(version_id)  # Check the source integrity before activation.
            if version["id"] is None:
                raise ValueError("Choose a candidate version")
            self.data["active_id"] = version["id"]
            self.data["journal"].append({"id": uuid.uuid4().hex, "created_at": now(),
                      "version_id": version["id"], "kind": "activated", "text": version["title"]})
            self._save()
            return {k: v for k, v in version.items() if k != "code"}

    def review(self, payload):
        with self.lock:
            self._find(payload["version_id"])
            entry = {"id": uuid.uuid4().hex, "created_at": now(), "kind": "review",
                     "version_id": payload["version_id"],
                     **{field: text_field(payload.get(field, ""), field)
                        for field in ("observations", "next_steps", "decision")}}
            if not entry["observations"]:
                raise ValueError("Add review observations")
            self.data["journal"].append(entry)
            self._save()
            return dict(entry)
