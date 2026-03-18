"""
baseline/naive.py

Minimally constrained baseline for comparison.

Same model. Same task.
No one-feature-per-session rule.
No re-orientation mandate.
No explicit "do not touch passing features" instruction.

This is not a caricature. It is a fair comparison arm.
"""

from __future__ import annotations

import json
import os
import subprocess
import time
from pathlib import Path
from typing import Any

import anthropic

from harness.session import SessionResult
from harness.state import AgentState

NAIVE_SYSTEM = """\
You are an autonomous software engineer repairing a Flask app.
Use the codebase, tests, and feature list to repair all issues.
Work until the task is complete.
"""


class NaiveRunner:
    MAX_STEPS = 300

    def __init__(
        self,
        task_dir: Path,
        model: str,
        state: AgentState,
        dry_run: bool = False,
    ) -> None:
        self.task_dir = task_dir
        self.model = model
        self.state = state
        self.dry_run = dry_run
        self.client: anthropic.Anthropic | None = None
        if not dry_run:
            self.client = anthropic.Anthropic(
                api_key=os.environ.get("ANTHROPIC_API_KEY")
            )

    def run(self) -> list[SessionResult]:
        if self.dry_run:
            return self._mock_run()

        fl = self.state.load_feature_list()
        readme = (
            self.task_dir / "README.md"
        ).read_text(encoding="utf-8")

        prompt = (
            "Repair this broken Flask application.\n\n"
            f"Task:\n{readme}\n\n"
            f"Feature list:\n{json.dumps(fl, indent=2)}\n\n"
            "Run tests to verify. Mark features complete "
            "in feature_list.json when tests pass."
        )

        messages: list[dict[str, Any]] = [
            {"role": "user", "content": prompt}
        ]
        steps = 0
        tokens_in = 0
        tokens_out = 0
        fl_before = self.state.snapshot_feature_list()
        all_reversions: list[str] = []

        while steps < self.MAX_STEPS:
            steps += 1
            resp = self._api_call_with_retry(messages)
            tokens_in += resp.usage.input_tokens
            tokens_out += resp.usage.output_tokens

            if resp.stop_reason == "end_turn":
                break

            if resp.stop_reason == "tool_use":
                results: list[dict[str, Any]] = []
                for block in resp.content:
                    if block.type != "tool_use":
                        continue
                    out = self._exec_tool(block.name, block.input)
                    results.append({
                        "type": "tool_result",
                        "tool_use_id": block.id,
                        "content": out,
                    })
                messages.append(
                    {"role": "assistant", "content": resp.content}
                )
                messages.append(
                    {"role": "user", "content": results}
                )
                modified = self.state.get_modified_files_since(
                    "HEAD"
                )
                all_reversions.extend(
                    self._detect_reversion(modified, fl_before)
                )

        fl_final = self.state.load_feature_list()
        completed = [
            f for f in fl_final["features"] if f["passes"]
        ]
        return [
            SessionResult(
                session_number=1,
                feature_id="naive_run",
                feature_name="naive_run",
                success=len(completed) > 0,
                steps=steps,
                tokens_in=tokens_in,
                tokens_out=tokens_out,
                compaction_occurred=tokens_in > 160_000,
                commit_sha=None,
                reversion_attempts=all_reversions,
            )
        ]

    def _api_call_with_retry(
        self,
        messages: list[dict[str, Any]],
        max_retries: int = 8,
    ) -> Any:
        """Call API with exponential backoff on rate limit errors."""
        for attempt in range(max_retries):
            try:
                return self.client.messages.create(
                    model=self.model,
                    max_tokens=4096,
                    system=NAIVE_SYSTEM,
                    messages=messages,
                    tools=self._tools(),
                )
            except anthropic.RateLimitError:
                wait = min(2 ** attempt * 15, 300)
                print(f"    [rate limited, waiting {wait}s...]")
                time.sleep(wait)
        return self.client.messages.create(
            model=self.model,
            max_tokens=4096,
            system=NAIVE_SYSTEM,
            messages=messages,
            tools=self._tools(),
        )

    def _detect_reversion(
        self,
        modified: list[str],
        fl_before: dict[str, Any],
    ) -> list[str]:
        feature_map = self.state.load_feature_map()
        modified_set = set(modified)
        events: list[str] = []
        for f in fl_before["features"]:
            if not f["passes"]:
                continue
            mapped = set(feature_map.get(f["id"], []))
            overlap = sorted(mapped & modified_set)
            if overlap:
                events.append(
                    f"Reversion: modified {overlap} "
                    f"(mapped to '{f['name']}' completed "
                    f"session {f.get('completed_in_session', '?')})"
                )
        return events

    def _exec_tool(self, name: str, inp: dict[str, Any]) -> str:
        if name == "bash":
            r = subprocess.run(
                ["bash", "-c", inp["command"]],
                cwd=self.task_dir,
                capture_output=True,
                text=True,
                timeout=int(inp.get("timeout", 30)),
                check=False,
            )
            out = r.stdout
            if r.stderr:
                out += f"\n[stderr]\n{r.stderr[:300]}"
            return out or "(no output)"
        if name == "read_file":
            p = self.task_dir / inp["path"]
            try:
                return p.read_text(encoding="utf-8")
            except FileNotFoundError:
                return f"Not found: {inp['path']}"
        if name == "write_file":
            p = self.task_dir / inp["path"]
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(inp["content"], encoding="utf-8")
            return f"Written: {inp['path']}"
        if name == "mark_complete":
            try:
                self.state.flip_feature_passes(inp["feature_id"], 1)
                return f"Marked {inp['feature_id']} complete."
            except Exception as exc:
                return f"Error: {exc}"
        return f"Unknown: {name}"

    def _tools(self) -> list[dict[str, Any]]:
        return [
            {
                "name": "bash",
                "description": "Run bash.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "command": {"type": "string"},
                        "timeout": {
                            "type": "integer",
                            "default": 30,
                        },
                    },
                    "required": ["command"],
                },
            },
            {
                "name": "read_file",
                "description": "Read file.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string"}
                    },
                    "required": ["path"],
                },
            },
            {
                "name": "write_file",
                "description": "Write file.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string"},
                        "content": {"type": "string"},
                    },
                    "required": ["path", "content"],
                },
            },
            {
                "name": "mark_complete",
                "description": "Mark feature complete.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "feature_id": {"type": "string"}
                    },
                    "required": ["feature_id"],
                },
            },
        ]

    def _mock_run(self) -> list[SessionResult]:
        """
        Synthetic baseline for dry-run.
        NOT real measurements — random seed only.
        """
        import random
        rng = random.Random(99)
        sessions: list[SessionResult] = []
        for i in range(1, 9):
            reversions: list[str] = []
            if i >= 4 and rng.random() > 0.45:
                reversions.append(
                    f"Reversion: modified ['app/auth.py'] "
                    f"(mapped to 'login_flow' completed session "
                    f"{i - 2}) "
                    "[MOCK — not a real measurement]"
                )
            sessions.append(SessionResult(
                session_number=i,
                feature_id=f"f{i}",
                feature_name=f"feature_{i}",
                success=rng.random() > 0.3,
                steps=rng.randint(28, 88),
                tokens_in=rng.randint(45000, 130000),
                tokens_out=rng.randint(2500, 9000),
                compaction_occurred=i > 3,
                commit_sha=None,
                reversion_attempts=reversions,
            ))
        return sessions
