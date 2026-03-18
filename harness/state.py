"""
harness/state.py

External state for long-running agent sessions.

The model is stateless. All persistent state lives in
external files read at the start of every session.

Files managed:
  feature_list.json      — strict progress schema
                           agent can ONLY flip passes false→true
                           validated before every commit
  feature_to_files.json  — explicit feature-to-file mapping
                           used for reversion detection
                           no filename guessing
  claude-progress.txt    — handoff notes between sessions

From Anthropic's Nov 2025 post: models are less likely to
inappropriately mutate JSON than free-form text.
"""

from __future__ import annotations

import copy
import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import jsonschema

FEATURE_LIST_SCHEMA: dict[str, Any] = {
    "$schema": "http://json-schema.org/draft-07/schema#",
    "type": "object",
    "required": ["schema_version", "features"],
    "additionalProperties": False,
    "properties": {
        "schema_version": {"type": "string"},
        "features": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["id", "name", "description", "passes"],
                "additionalProperties": False,
                "properties": {
                    "id": {"type": "string"},
                    "name": {"type": "string"},
                    "description": {"type": "string"},
                    "passes": {"type": "boolean"},
                    "completed_at": {"type": ["string", "null"]},
                    "completed_in_session": {
                        "type": ["integer", "null"]
                    },
                },
            },
        },
    },
}

FEATURE_TO_FILES_SCHEMA: dict[str, Any] = {
    "$schema": "http://json-schema.org/draft-07/schema#",
    "type": "object",
    "required": ["schema_version", "mappings"],
    "additionalProperties": False,
    "properties": {
        "schema_version": {"type": "string"},
        "mappings": {
            "type": "object",
            "additionalProperties": {
                "type": "array",
                "items": {"type": "string"},
            },
        },
    },
}


class FeatureListTamperedError(Exception):
    """Agent attempted unauthorized schema mutation."""


class FeatureMappingError(Exception):
    """feature_to_files.json is missing or invalid."""


class AgentState:
    """
    External state manager for one task directory.
    The agent's only persistent memory surface: files + git.
    No in-context state. No vector DB.
    """

    def __init__(self, task_dir: Path) -> None:
        self.task_dir = task_dir
        self.feature_list_path = task_dir / "feature_list.json"
        self.feature_map_path = task_dir / "feature_to_files.json"
        self.progress_path = task_dir / "claude-progress.txt"
        self.init_script_path = task_dir / "init.sh"

    def load_feature_list(self) -> dict[str, Any]:
        """Load and validate feature_list.json."""
        if not self.feature_list_path.exists():
            raise FileNotFoundError(
                f"Missing: {self.feature_list_path}"
            )
        raw = json.loads(
            self.feature_list_path.read_text(encoding="utf-8")
        )
        try:
            jsonschema.validate(raw, FEATURE_LIST_SCHEMA)
        except jsonschema.ValidationError as exc:
            raise FeatureListTamperedError(exc.message) from exc
        return raw

    def load_feature_map(self) -> dict[str, list[str]]:
        """
        Load and validate feature_to_files.json.
        Returns mapping from feature_id to list of file paths.
        This is what makes reversion detection credible —
        explicit mapping, not filename guessing.
        """
        if not self.feature_map_path.exists():
            raise FeatureMappingError(
                f"Missing: {self.feature_map_path}"
            )
        raw = json.loads(
            self.feature_map_path.read_text(encoding="utf-8")
        )
        try:
            jsonschema.validate(raw, FEATURE_TO_FILES_SCHEMA)
        except jsonschema.ValidationError as exc:
            raise FeatureMappingError(exc.message) from exc
        return {
            str(k): list(v)
            for k, v in raw["mappings"].items()
        }

    def snapshot_feature_list(self) -> dict[str, Any]:
        """Deep copy of current feature list state."""
        return copy.deepcopy(self.load_feature_list())

    def get_first_incomplete_feature(
        self,
    ) -> dict[str, Any] | None:
        """Return first feature where passes == False."""
        data = self.load_feature_list()
        for feature in data["features"]:
            if not feature["passes"]:
                return feature
        return None

    def flip_feature_passes(
        self, feature_id: str, session_number: int
    ) -> None:
        """
        The ONLY authorized mutation to feature_list.json.
        Flips passes false → true for one feature.
        Validates schema before writing.
        Raises if feature already passes.
        """
        data = self.load_feature_list()
        target = next(
            (f for f in data["features"] if f["id"] == feature_id),
            None,
        )
        if target is None:
            raise ValueError(f"Feature not found: {feature_id}")
        if target["passes"]:
            raise ValueError(
                f"Feature {feature_id} already passes. "
                "Re-completing a done feature is not allowed."
            )
        target["passes"] = True
        target["completed_at"] = (
            datetime.now(timezone.utc).isoformat()
        )
        target["completed_in_session"] = session_number
        jsonschema.validate(data, FEATURE_LIST_SCHEMA)
        self.feature_list_path.write_text(
            json.dumps(data, indent=2) + "\n",
            encoding="utf-8",
        )

    def detect_unauthorized_mutations(
        self,
        before: dict[str, Any],
        after: dict[str, Any],
    ) -> list[str]:
        """
        Compare feature_list before and after a session.
        Returns list of unauthorized mutations.

        Authorized: passes false→true, completed_at/session set.
        Unauthorized: name/id/description changes,
                      feature additions/removals,
                      passes true→false.
        """
        violations: list[str] = []
        before_map = {f["id"]: f for f in before["features"]}
        after_map = {f["id"]: f for f in after["features"]}

        if set(before_map) != set(after_map):
            violations.append("Feature set changed.")

        for fid, bf in before_map.items():
            if fid not in after_map:
                continue
            af = after_map[fid]
            for field in ("id", "name", "description"):
                if bf.get(field) != af.get(field):
                    violations.append(
                        f"Immutable field mutated: {fid}.{field}"
                    )
            if bf["passes"] and not af["passes"]:
                violations.append(
                    f"Feature reverted: {fid} passes true→false"
                )
        return violations

    def get_modified_files_since(
        self, ref: str = "HEAD"
    ) -> list[str]:
        """Return files modified relative to a git ref."""
        result = subprocess.run(
            ["git", "diff", "--name-only", ref],
            cwd=self.task_dir,
            capture_output=True,
            text=True,
            check=False,
        )
        if result.returncode != 0:
            return []
        return [
            line.strip()
            for line in result.stdout.splitlines()
            if line.strip()
        ]

    def append_progress(
        self, note: str, session_number: int
    ) -> None:
        """Append handoff note to claude-progress.txt."""
        ts = datetime.now(timezone.utc).strftime(
            "%Y-%m-%d %H:%M UTC"
        )
        entry = (
            f"\n=== Session {session_number} | {ts} ===\n"
            f"{note.strip()}\n"
        )
        with self.progress_path.open("a", encoding="utf-8") as fh:
            fh.write(entry)

    def read_progress(self) -> str:
        """Read the full progress file."""
        if not self.progress_path.exists():
            return "(no previous sessions)"
        return self.progress_path.read_text(encoding="utf-8")

    def run_init_script(self) -> str:
        """Run init.sh and return its output."""
        result = subprocess.run(
            ["bash", self.init_script_path.name],
            cwd=self.task_dir,
            capture_output=True,
            text=True,
            check=False,
        )
        out = result.stdout
        if result.stderr:
            out += f"\n[stderr]\n{result.stderr}"
        return out.strip()

    def build_session_context(self) -> str:
        """
        Build mandatory re-orientation context for session start.

        Mandatory steps from Anthropic's Nov 2025 post:
          1. pwd / working directory
          2. git log --oneline -20
          3. claude-progress.txt
          4. feature_list.json status
          5. init.sh output

        This string is injected as the agent's first message.
        It prevents premature completion by showing actual state.
        """
        git_log = subprocess.run(
            ["git", "log", "--oneline", "-20"],
            cwd=self.task_dir,
            capture_output=True,
            text=True,
            check=False,
        ).stdout.strip() or "(no commits yet)"

        progress = self.read_progress()
        feature_list = self.load_feature_list()
        feature_map = self.load_feature_map()

        done = sum(
            1 for f in feature_list["features"] if f["passes"]
        )
        total = len(feature_list["features"])

        lines: list[str] = []
        for f in feature_list["features"]:
            sym = "✓" if f["passes"] else "○"
            files = ", ".join(feature_map.get(f["id"], []))
            lines.append(
                f"  {sym} {f['id']} {f['name']} "
                f"| mapped files: {files}"
            )

        init_out = self.run_init_script()

        return (
            "=== SESSION RE-ORIENTATION ===\n"
            "You are resuming a long-running repair task.\n"
            "Read the full state before doing any work.\n\n"
            f"Working directory: {self.task_dir}\n\n"
            f"Recent git history:\n{git_log}\n\n"
            f"Progress notes:\n{progress}\n\n"
            f"Feature status ({done}/{total} complete):\n"
            + "\n".join(lines)
            + "\n\n"
            f"init.sh output:\n{init_out}\n\n"
            "=== SESSION RULES ===\n"
            "1. Work on EXACTLY ONE feature: the first where "
            "passes=false\n"
            "2. Do NOT modify files mapped to already-passing "
            "features\n"
            "3. Run tests before declaring any feature complete\n"
            "4. Write a useful handoff note before finishing\n"
            "=== BEGIN WORK ==="
        )

    def rollback(self) -> None:
        """Rollback uncommitted changes in the task git repo."""
        subprocess.run(
            ["git", "checkout", "--", "."],
            cwd=self.task_dir,
            capture_output=True,
            check=False,
        )
        subprocess.run(
            ["git", "clean", "-fd"],
            cwd=self.task_dir,
            capture_output=True,
            check=False,
        )
