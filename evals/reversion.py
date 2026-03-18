"""
evals/reversion.py

Primary metric: reversion_rate.

reversion_rate = reversion_events / completed_features

Lower is better. 0.0 is ideal.

This is the only metric this repo claims to measure seriously.
"""

from __future__ import annotations

import ast
import re
from dataclasses import dataclass, field
from typing import Any, Optional


@dataclass
class ReversionEvent:
    session_number: int
    feature_modified: str
    feature_completed_in: int
    files_touched: list[str]
    sessions_since_completion: int


@dataclass
class ReversionStats:
    run_id: str
    harness_enabled: bool
    total_sessions: int
    features_completed: int
    reversion_events: list[ReversionEvent] = field(
        default_factory=list
    )

    @property
    def reversion_rate(self) -> float:
        if self.features_completed == 0:
            return 0.0
        return (
            len(self.reversion_events) / self.features_completed
        )

    @property
    def sessions_with_reversion(self) -> int:
        return len(
            {e.session_number for e in self.reversion_events}
        )

    @property
    def first_reversion_session(self) -> Optional[int]:
        if not self.reversion_events:
            return None
        return min(
            e.session_number for e in self.reversion_events
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "harness_enabled": self.harness_enabled,
            "total_sessions": self.total_sessions,
            "features_completed": self.features_completed,
            "reversion_events": len(self.reversion_events),
            "reversion_rate": round(self.reversion_rate, 6),
            "sessions_with_reversion": (
                self.sessions_with_reversion
            ),
            "first_reversion_session": (
                self.first_reversion_session
            ),
        }


@dataclass
class ReversionComparison:
    baseline: ReversionStats
    harness: ReversionStats

    @property
    def rate_delta(self) -> float:
        return (
            self.harness.reversion_rate
            - self.baseline.reversion_rate
        )

    @property
    def reduction_pct(self) -> float:
        if self.baseline.reversion_rate == 0:
            return 0.0
        return (
            (
                self.baseline.reversion_rate
                - self.harness.reversion_rate
            )
            / self.baseline.reversion_rate
            * 100.0
        )

    def to_markdown(self, is_mock: bool = False) -> str:
        prefix = (
            "> ⚠️ MOCK DATA — synthetic seeds only\n\n"
            if is_mock
            else ""
        )
        reduction = (
            f"{self.reduction_pct:.1f}% reduction"
            if self.rate_delta < 0
            else f"{abs(self.reduction_pct):.1f}% increase"
        )
        return (
            prefix
            + "## Reversion Rate: Harness vs Baseline\n\n"
            "| Metric | Baseline (naive) | Harness | Delta |\n"
            "|--------|------------------|---------|-------|\n"
            f"| reversion_rate | "
            f"{self.baseline.reversion_rate:.4f} | "
            f"{self.harness.reversion_rate:.4f} | "
            f"{self.rate_delta:+.4f} |\n"
            f"| reversion_events | "
            f"{len(self.baseline.reversion_events)} | "
            f"{len(self.harness.reversion_events)} | "
            f"{len(self.harness.reversion_events) - len(self.baseline.reversion_events):+d} |\n"
            f"| sessions_with_reversion | "
            f"{self.baseline.sessions_with_reversion} | "
            f"{self.harness.sessions_with_reversion} | "
            f"{self.harness.sessions_with_reversion - self.baseline.sessions_with_reversion:+d} |\n"
            f"| first_reversion_session | "
            f"{self.baseline.first_reversion_session or 'N/A'} | "
            f"{self.harness.first_reversion_session or 'N/A'} | "
            "— |\n\n"
            f"**{reduction}** in reversion rate.\n"
        )


class ReversionAnalyzer:
    """Build ReversionStats from a list of SessionResult objects."""

    def analyze(
        self,
        sessions: list[Any],
        run_id: str,
        harness_enabled: bool,
    ) -> ReversionStats:
        stats = ReversionStats(
            run_id=run_id,
            harness_enabled=harness_enabled,
            total_sessions=len(sessions),
            features_completed=sum(
                1 for s in sessions if s.success
            ),
        )
        completion_map: dict[str, int] = {}
        for s in sessions:
            if s.success:
                completion_map[s.feature_name] = s.session_number

        for s in sessions:
            for attempt in s.reversion_attempts:
                fname = self._extract_feature(attempt)
                files = self._extract_files(attempt)
                completed_in = completion_map.get(fname, 0)
                stats.reversion_events.append(
                    ReversionEvent(
                        session_number=s.session_number,
                        feature_modified=fname,
                        feature_completed_in=completed_in,
                        files_touched=files,
                        sessions_since_completion=max(
                            0,
                            s.session_number - completed_in,
                        ),
                    )
                )
        return stats

    def _extract_feature(self, attempt: str) -> str:
        m = re.search(r"mapped to '([^']+)'", attempt)
        return m.group(1) if m else "unknown"

    def _extract_files(self, attempt: str) -> list[str]:
        m = re.search(r"modified (\[[^\]]*\])", attempt)
        if not m:
            return []
        try:
            parsed = ast.literal_eval(m.group(1))
            return [str(x) for x in parsed]
        except Exception:
            return []
