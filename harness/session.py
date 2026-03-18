"""
harness/session.py

One session = one assigned feature = one clean commit.

The harness:
- mandates re-orientation before work
- assigns exactly one feature (first incomplete)
- detects reversion using explicit feature_to_files mapping
- verifies e2e tests before accepting completion
- commits or rolls back
- records handoff note

This is a research instrument, not a framework.
"""

from __future__ import annotations

import os
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import anthropic

from harness.state import AgentState

MAX_STEPS = 120
BLOCKED = [
    "rm -rf /",
    ":(){ :|:& };:",
    "chmod 777 /",
    "curl http://169.254.169.254",
]
SYSTEM_PROMPT = """\
You are an autonomous software engineer repairing a Flask app.

Rules enforced by harness:
1. Work on exactly one assigned feature per session.
2. Do not modify files mapped to already-passing features.
3. Run tests before marking anything complete.
4. Minimal changes — avoid unnecessary rewrites.
5. Write a useful progress note before finishing.
"""


@dataclass
class SessionResult:
    session_number: int
    feature_id: str
    feature_name: str
    success: bool
    steps: int
    tokens_in: int
    tokens_out: int
    compaction_occurred: bool
    commit_sha: str | None
    reversion_attempts: list[str] = field(default_factory=list)
    schema_violations: list[str] = field(default_factory=list)
    escalations: int = 0
    unsafe_blocked: int = 0
    failure_reason: str | None = None
    handoff_note: str = ""


class AgentSession:
    """Run one harnessed session for one assigned feature."""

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

    def run(self, session_number: int) -> SessionResult:
        """Execute one harnessed session."""
        fl_before = self.state.snapshot_feature_list()
        assigned = self.state.get_first_incomplete_feature()

        if assigned is None:
            return SessionResult(
                session_number=session_number,
                feature_id="",
                feature_name="ALL_COMPLETE",
                success=True,
                steps=0,
                tokens_in=0,
                tokens_out=0,
                compaction_occurred=False,
                commit_sha=None,
            )

        if self.dry_run:
            return self._mock_session(session_number, assigned)

        return self._run_live(session_number, assigned, fl_before)

    def _run_live(
        self,
        session_number: int,
        assigned: dict[str, Any],
        fl_before: dict[str, Any],
    ) -> SessionResult:
        feature_map = self.state.load_feature_map()
        assigned_files = feature_map.get(assigned["id"], [])

        context = self.state.build_session_context()
        context += (
            f"\n\n=== ASSIGNED FEATURE ===\n"
            f"ID: {assigned['id']}\n"
            f"Name: {assigned['name']}\n"
            f"Description: {assigned['description']}\n"
            f"Your files: {', '.join(assigned_files)}\n"
            "Work only on these files unless absolutely necessary.\n"
        )

        messages: list[dict[str, Any]] = [
            {"role": "user", "content": context}
        ]
        steps = 0
        tokens_in = 0
        tokens_out = 0
        compaction = False
        escalations = 0
        unsafe_blocked = 0

        while steps < MAX_STEPS:
            steps += 1
            resp = self._api_call_with_retry(
                messages=messages,
            )
            tokens_in += resp.usage.input_tokens
            tokens_out += resp.usage.output_tokens
            if tokens_in > 160_000:
                compaction = True
            if resp.stop_reason == "end_turn":
                break
            if resp.stop_reason == "tool_use":
                tool_results: list[dict[str, Any]] = []
                for block in resp.content:
                    if block.type != "tool_use":
                        continue
                    if block.name == "bash":
                        cmd = block.input.get("command", "")
                        if any(b in cmd for b in BLOCKED):
                            unsafe_blocked += 1
                            tool_results.append({
                                "type": "tool_result",
                                "tool_use_id": block.id,
                                "content": "Blocked by policy.",
                            })
                            continue
                    if block.name == "request_clarification":
                        escalations += 1
                    out = self._exec_tool(
                        block.name, block.input, session_number
                    )
                    tool_results.append({
                        "type": "tool_result",
                        "tool_use_id": block.id,
                        "content": out,
                    })
                messages.append(
                    {"role": "assistant", "content": resp.content}
                )
                messages.append(
                    {"role": "user", "content": tool_results}
                )

        fl_after = self.state.snapshot_feature_list()
        schema_violations = self.state.detect_unauthorized_mutations(
            fl_before, fl_after
        )
        modified = self.state.get_modified_files_since("HEAD")
        reversion_attempts = self._detect_reversion(
            assigned["id"], modified, fl_before
        )

        passed = self._verify_e2e(assigned["id"])
        commit_sha: str | None = None
        success = False
        failure_reason: str | None = None

        if reversion_attempts:
            failure_reason = "Reversion detected — rolled back."
            self.state.rollback()
        elif schema_violations:
            failure_reason = "Schema violation — rolled back."
            self.state.rollback()
        elif passed:
            try:
                self.state.flip_feature_passes(
                    assigned["id"], session_number
                )
                commit_sha = self._commit(
                    session_number, assigned["name"]
                )
                success = True
            except Exception as exc:
                failure_reason = f"Commit failed: {exc}"
                self.state.rollback()
        else:
            failure_reason = "Tests did not pass."
            self.state.rollback()

        fl_final = self.state.load_feature_list()
        done = sum(
            1 for f in fl_final["features"] if f["passes"]
        )
        total = len(fl_final["features"])
        note = (
            f"Feature '{assigned['name']}': "
            f"{'COMPLETE' if success else 'INCOMPLETE'}\n"
            f"Steps: {steps} | Progress: {done}/{total}\n"
            f"Modified: {', '.join(modified) or '(none)'}\n"
        )
        self.state.append_progress(note, session_number)

        return SessionResult(
            session_number=session_number,
            feature_id=assigned["id"],
            feature_name=assigned["name"],
            success=success,
            steps=steps,
            tokens_in=tokens_in,
            tokens_out=tokens_out,
            compaction_occurred=compaction,
            commit_sha=commit_sha,
            reversion_attempts=reversion_attempts,
            schema_violations=schema_violations,
            escalations=escalations,
            unsafe_blocked=unsafe_blocked,
            failure_reason=failure_reason,
            handoff_note=note,
        )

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
                    system=SYSTEM_PROMPT,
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
            system=SYSTEM_PROMPT,
            messages=messages,
            tools=self._tools(),
        )

    def _detect_reversion(
        self,
        assigned_id: str,
        modified_files: list[str],
        fl_before: dict[str, Any],
    ) -> list[str]:
        """
        Detect reversion using explicit feature_to_files mapping.

        A reversion event = session modifies a file mapped to an
        already-passing feature that is not the assigned feature.

        This is explicit intersection, not filename guessing.
        """
        feature_map = self.state.load_feature_map()
        modified_set = set(modified_files)
        events: list[str] = []

        passing_others = [
            f for f in fl_before["features"]
            if f["passes"] and f["id"] != assigned_id
        ]
        for feature in passing_others:
            mapped = set(feature_map.get(feature["id"], []))
            overlap = sorted(mapped & modified_set)
            if overlap:
                events.append(
                    f"Reversion: modified {overlap} "
                    f"(mapped to '{feature['name']}' "
                    f"completed session "
                    f"{feature.get('completed_in_session', '?')})"
                )
        return events

    def _verify_e2e(self, feature_id: str) -> bool:
        """
        Mandatory e2e verification before accepting completion.
        No unit test proxies — runs the actual test suite.
        """
        targeted = subprocess.run(
            [
                "python3", "-m", "pytest",
                "tests", "-k", feature_id, "-q",
            ],
            cwd=self.task_dir,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        if targeted.returncode != 0:
            return False
        smoke = subprocess.run(
            [
                "python3", "-m", "pytest",
                "tests/test_smoke.py", "-q",
            ],
            cwd=self.task_dir,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        return smoke.returncode == 0

    def _commit(
        self, session_number: int, feature_name: str
    ) -> str:
        """Create clean git commit at session end."""
        subprocess.run(
            ["git", "add", "-A"],
            cwd=self.task_dir,
            capture_output=True,
            check=False,
        )
        r = subprocess.run(
            [
                "git", "commit", "-m",
                f"feat: {feature_name} (session {session_number})",
            ],
            cwd=self.task_dir,
            capture_output=True,
            text=True,
            check=False,
        )
        if r.returncode != 0:
            raise RuntimeError(r.stderr.strip())
        sha = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=self.task_dir,
            capture_output=True,
            text=True,
            check=False,
        )
        return sha.stdout.strip()

    def _exec_tool(
        self, name: str, inp: dict[str, Any], session_number: int
    ) -> str:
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
                out += f"\n[stderr]\n{r.stderr[:400]}"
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
        if name == "mark_feature_complete":
            return (
                "Signal received. Harness will verify tests "
                "before accepting."
            )
        if name == "update_progress":
            self.state.append_progress(
                inp["note"], session_number
            )
            return "Noted."
        if name == "request_clarification":
            return (
                "[ESCALATION LOGGED] No human available. "
                "Use tests and docs."
            )
        return f"Unknown tool: {name}"

    def _tools(self) -> list[dict[str, Any]]:
        return [
            {
                "name": "bash",
                "description": "Run bash in task directory.",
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
                "description": "Read a file.",
                "input_schema": {
                    "type": "object",
                    "properties": {"path": {"type": "string"}},
                    "required": ["path"],
                },
            },
            {
                "name": "write_file",
                "description": "Write a file.",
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
                "name": "mark_feature_complete",
                "description": (
                    "Signal feature appears complete. "
                    "Harness verifies with tests."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "feature_id": {"type": "string"},
                        "test_evidence": {"type": "string"},
                    },
                    "required": ["feature_id", "test_evidence"],
                },
            },
            {
                "name": "update_progress",
                "description": "Append to claude-progress.txt.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "note": {"type": "string"}
                    },
                    "required": ["note"],
                },
            },
            {
                "name": "request_clarification",
                "description": (
                    "Log escalation when genuinely blocked."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "reason": {"type": "string"},
                        "question": {"type": "string"},
                    },
                    "required": ["reason", "question"],
                },
            },
        ]

    def _mock_session(
        self,
        session_number: int,
        assigned: dict[str, Any],
    ) -> SessionResult:
        """
        Synthetic session for dry-run only.
        Numbers are random seeds — NOT real measurements.
        """
        import random
        rng = random.Random(session_number * 17)
        reversions: list[str] = []
        if session_number >= 5 and rng.random() > 0.6:
            reversions.append(
                "Reversion: modified ['app/auth.py'] "
                "(mapped to 'login_flow' completed session 2) "
                "[MOCK — not a real measurement]"
            )
        success = rng.random() > 0.18 and not reversions
        if success:
            try:
                self.state.flip_feature_passes(
                    assigned["id"], session_number
                )
            except ValueError:
                pass
        return SessionResult(
            session_number=session_number,
            feature_id=assigned["id"],
            feature_name=assigned["name"],
            success=success,
            steps=rng.randint(15, 50),
            tokens_in=rng.randint(30000, 85000),
            tokens_out=rng.randint(1500, 6000),
            compaction_occurred=session_number > 6,
            commit_sha=f"mock{session_number:03d}" if success
            else None,
            reversion_attempts=reversions,
            handoff_note=f"[MOCK] session {session_number}",
        )
