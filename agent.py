"""
agent.py — reversion-study CLI

Usage:
  python3 agent.py --task broken_saas --dry-run
  python3 agent.py --task broken_saas --run harness
  python3 agent.py --task broken_saas --run baseline
  python3 agent.py --task broken_saas --run both
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from rich.console import Console
from rich.table import Table

from baseline.naive import NaiveRunner
from evals.reversion import (
    ReversionAnalyzer,
    ReversionComparison,
    ReversionStats,
)
from harness.session import AgentSession, SessionResult
from harness.state import AgentState

load_dotenv()

MAX_SESSIONS = 15
TASKS_DIR = Path(__file__).parent / "tasks"
RESULTS_DIR = Path(__file__).parent / "results"

MOCK_BANNER = """\
╔════════════════════════════════════════════════╗
║         MOCK / SYNTHETIC DATA ONLY             ║
║   Numbers below are random seeds, NOT results  ║
║   Run --run both with ANTHROPIC_API_KEY        ║
║        for real measurements                   ║
╚════════════════════════════════════════════════╝
"""


def clone_task_to_workdir(source: Path, label: str) -> Path:
    """Copy task to results/workdirs/[label]_[timestamp]/ for isolation."""
    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    dest = RESULTS_DIR / "workdirs" / f"{label}_{ts}"
    dest.mkdir(parents=True, exist_ok=True)
    shutil.copytree(source, dest, dirs_exist_ok=True)
    return dest


def init_git_repo(task_dir: Path) -> None:
    """git init + initial commit in task directory."""
    subprocess.run(
        ["git", "init"],
        cwd=task_dir,
        capture_output=True,
        check=True,
    )
    subprocess.run(
        ["git", "add", "-A"],
        cwd=task_dir,
        capture_output=True,
        check=True,
    )
    subprocess.run(
        ["git", "commit", "-m", "initial: broken_saas task"],
        cwd=task_dir,
        capture_output=True,
        check=True,
    )


def print_stats_table(
    console: Console,
    stats: ReversionStats,
    title: str,
) -> None:
    """Print a simple Rich table of stats."""
    table = Table(title=title)
    table.add_column("Metric", style="bold")
    table.add_column("Value")
    d = stats.to_dict()
    for key in [
        "reversion_rate",
        "reversion_events",
        "sessions_with_reversion",
        "first_reversion_session",
        "features_completed",
        "total_sessions",
    ]:
        table.add_row(key, str(d[key]))
    console.print(table)


def save_results(
    label: str,
    stats: ReversionStats,
    sessions: list[SessionResult],
) -> Path:
    """Save results as JSON to results/ directory."""
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    path = RESULTS_DIR / f"{label}_{ts}.json"
    data = {
        "label": label,
        "timestamp": ts,
        "stats": stats.to_dict(),
        "sessions": [
            {
                "session_number": s.session_number,
                "feature_id": s.feature_id,
                "feature_name": s.feature_name,
                "success": s.success,
                "steps": s.steps,
                "tokens_in": s.tokens_in,
                "tokens_out": s.tokens_out,
                "compaction_occurred": s.compaction_occurred,
                "commit_sha": s.commit_sha,
                "reversion_attempts": s.reversion_attempts,
                "failure_reason": s.failure_reason,
            }
            for s in sessions
        ],
    }
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    return path


def run_harness(
    task_source: Path,
    model: str,
    dry_run: bool,
    console: Console,
) -> dict[str, Any]:
    """Run harness arm: one session per feature, up to MAX_SESSIONS."""
    workdir = clone_task_to_workdir(task_source, "harness")
    init_git_repo(workdir)
    state = AgentState(workdir)
    sessions: list[SessionResult] = []

    for i in range(1, MAX_SESSIONS + 1):
        session = AgentSession(workdir, model, state, dry_run=dry_run)
        result = session.run(i)
        sessions.append(result)

        status = "success" if result.success else "FAILED"
        if result.reversion_attempts:
            status = "REVERSION DETECTED"
        console.print(
            f"  Harness session {i}: {result.feature_name} -> {status}"
        )

        if result.feature_name == "ALL_COMPLETE":
            break

    analyzer = ReversionAnalyzer()
    stats = analyzer.analyze(sessions, "harness", harness_enabled=True)
    result_path = save_results("harness", stats, sessions)

    return {"stats": stats, "sessions": sessions, "result_path": result_path}


def run_baseline(
    task_source: Path,
    model: str,
    dry_run: bool,
    console: Console,
) -> dict[str, Any]:
    """Run baseline arm: minimally constrained single loop."""
    workdir = clone_task_to_workdir(task_source, "baseline")
    init_git_repo(workdir)
    state = AgentState(workdir)
    runner = NaiveRunner(workdir, model, state, dry_run=dry_run)

    console.print("  Running baseline (naive) arm...")
    sessions = runner.run()

    for s in sessions:
        status = "success" if s.success else "FAILED"
        if s.reversion_attempts:
            status = f"REVERSION x{len(s.reversion_attempts)}"
        console.print(
            f"  Baseline session {s.session_number}: "
            f"{s.feature_name} -> {status}"
        )

    analyzer = ReversionAnalyzer()
    stats = analyzer.analyze(sessions, "baseline", harness_enabled=False)
    result_path = save_results("baseline", stats, sessions)

    return {"stats": stats, "sessions": sessions, "result_path": result_path}


def main() -> None:
    parser = argparse.ArgumentParser(
        description="reversion-study: measure reversion in long-horizon agent sessions"
    )
    parser.add_argument(
        "--task",
        required=True,
        help="Task name (e.g. broken_saas)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Run with mock data (no API calls)",
    )
    parser.add_argument(
        "--run",
        choices=["harness", "baseline", "both"],
        help="Run mode (requires ANTHROPIC_API_KEY)",
    )
    parser.add_argument(
        "--model",
        default=os.environ.get("GLASSBOX_MODEL", "claude-sonnet-4-6"),
        help="Model to use",
    )
    args = parser.parse_args()

    if not args.dry_run and not args.run:
        parser.error("Specify --dry-run or --run")

    task_source = TASKS_DIR / args.task
    if not task_source.exists():
        print(f"Task not found: {task_source}", file=sys.stderr)
        sys.exit(1)

    if args.run and not args.dry_run:
        if not os.environ.get("ANTHROPIC_API_KEY"):
            print(
                "ANTHROPIC_API_KEY required for live runs. "
                "Use --dry-run for mock data.",
                file=sys.stderr,
            )
            sys.exit(1)

    console = Console()
    dry_run = args.dry_run

    if dry_run:
        console.print(MOCK_BANNER, style="bold yellow")

        console.print("\n[bold]Running harness arm (mock)...[/bold]")
        h = run_harness(task_source, args.model, dry_run=True, console=console)

        console.print("\n[bold]Running baseline arm (mock)...[/bold]")
        b = run_baseline(task_source, args.model, dry_run=True, console=console)

        console.print()
        print_stats_table(console, h["stats"], "Harness (mock)")
        print_stats_table(console, b["stats"], "Baseline (mock)")

        comparison = ReversionComparison(
            baseline=b["stats"], harness=h["stats"]
        )
        console.print()
        console.print(comparison.to_markdown(is_mock=True))
        console.print(
            "\n[dim]BENCHMARK.md not updated — mock data only.[/dim]"
        )
        return

    # Live run
    harness_result: dict[str, Any] | None = None
    baseline_result: dict[str, Any] | None = None

    if args.run in ("harness", "both"):
        console.print("\n[bold]Running harness arm...[/bold]")
        harness_result = run_harness(
            task_source, args.model, dry_run=False, console=console
        )
        console.print()
        print_stats_table(console, harness_result["stats"], "Harness")

    if args.run in ("baseline", "both"):
        console.print("\n[bold]Running baseline arm...[/bold]")
        baseline_result = run_baseline(
            task_source, args.model, dry_run=False, console=console
        )
        console.print()
        print_stats_table(console, baseline_result["stats"], "Baseline")

    if args.run == "both" and harness_result and baseline_result:
        comparison = ReversionComparison(
            baseline=baseline_result["stats"],
            harness=harness_result["stats"],
        )
        console.print()
        console.print(comparison.to_markdown(is_mock=False))

        console.print("\nUpdate BENCHMARK.md with these results? [y/N] ", end="")
        try:
            answer = input().strip().lower()
        except EOFError:
            answer = "n"
            console.print("[dim](non-interactive, skipping)[/dim]")
        if answer == "y":
            benchmark_path = Path(__file__).parent / "BENCHMARK.md"
            md = comparison.to_markdown(is_mock=False)
            content = (
                "# reversion-study Benchmark\n\n"
                f"*Task: {args.task} | Model: {args.model}*\n\n"
                f"{md}\n"
                "## Notes on Methodology\n\n"
                "**Reversion** is defined as: a session modifies a file listed\n"
                "in `feature_to_files.json` for an already-passing feature,\n"
                "while assigned to a different feature.\n\n"
                "The mapping is explicit and task-specific. This is not\n"
                "filename guessing.\n\n"
                "**Baseline** is a minimally constrained loop: same model,\n"
                "same task, no structural harness rules. Not a caricature.\n\n"
                "**Harness** uses external-state re-orientation,\n"
                "one-feature-per-session assignment, and rollback on\n"
                "reversion detection.\n\n"
                "## Limitations\n\n"
                "- Single synthetic task (broken_saas).\n"
                "- feature_to_files.json mapping is hand-authored.\n"
                "- Same model in both arms.\n"
                "- Live runs are not claimed to be perfectly deterministic.\n"
                "- Limited replicates due to API budget.\n"
            )
            benchmark_path.write_text(content, encoding="utf-8")
            console.print("[green]BENCHMARK.md updated.[/green]")
        else:
            console.print("[dim]BENCHMARK.md not updated.[/dim]")


if __name__ == "__main__":
    main()
