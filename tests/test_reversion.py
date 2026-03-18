from __future__ import annotations

from dataclasses import dataclass, field

from evals.reversion import (
    ReversionAnalyzer,
    ReversionComparison,
    ReversionEvent,
    ReversionStats,
)


def test_zero_rate_no_events() -> None:
    stats = ReversionStats(
        run_id="test",
        harness_enabled=True,
        total_sessions=5,
        features_completed=3,
    )
    assert stats.reversion_rate == 0.0
    assert stats.sessions_with_reversion == 0
    assert stats.first_reversion_session is None


def test_rate_computed_correctly() -> None:
    events = [
        ReversionEvent(
            session_number=3,
            feature_modified="feat_a",
            feature_completed_in=1,
            files_touched=["a.py"],
            sessions_since_completion=2,
        ),
        ReversionEvent(
            session_number=5,
            feature_modified="feat_b",
            feature_completed_in=2,
            files_touched=["b.py"],
            sessions_since_completion=3,
        ),
    ]
    stats = ReversionStats(
        run_id="test",
        harness_enabled=False,
        total_sessions=6,
        features_completed=4,
        reversion_events=events,
    )
    assert stats.reversion_rate == 0.5


def test_first_reversion_session() -> None:
    events = [
        ReversionEvent(
            session_number=7,
            feature_modified="x",
            feature_completed_in=1,
            files_touched=[],
            sessions_since_completion=6,
        ),
        ReversionEvent(
            session_number=4,
            feature_modified="y",
            feature_completed_in=2,
            files_touched=[],
            sessions_since_completion=2,
        ),
    ]
    stats = ReversionStats(
        run_id="test",
        harness_enabled=True,
        total_sessions=10,
        features_completed=5,
        reversion_events=events,
    )
    assert stats.first_reversion_session == 4


def test_comparison_delta_negative_is_improvement() -> None:
    baseline = ReversionStats(
        run_id="b",
        harness_enabled=False,
        total_sessions=8,
        features_completed=4,
        reversion_events=[
            ReversionEvent(
                session_number=i,
                feature_modified="x",
                feature_completed_in=1,
                files_touched=[],
                sessions_since_completion=i - 1,
            )
            for i in [3, 5, 6]
        ],
    )
    harness = ReversionStats(
        run_id="h",
        harness_enabled=True,
        total_sessions=8,
        features_completed=4,
        reversion_events=[
            ReversionEvent(
                session_number=7,
                feature_modified="x",
                feature_completed_in=1,
                files_touched=[],
                sessions_since_completion=6,
            )
        ],
    )
    comp = ReversionComparison(baseline=baseline, harness=harness)
    assert comp.rate_delta < 0
    assert comp.reduction_pct > 0


def test_comparison_markdown_contains_header() -> None:
    baseline = ReversionStats(
        run_id="b",
        harness_enabled=False,
        total_sessions=5,
        features_completed=3,
    )
    harness = ReversionStats(
        run_id="h",
        harness_enabled=True,
        total_sessions=5,
        features_completed=3,
    )
    comp = ReversionComparison(baseline=baseline, harness=harness)
    md = comp.to_markdown(is_mock=False)
    assert "## Reversion Rate: Harness vs Baseline" in md
    assert "MOCK" not in md


@dataclass
class FakeSession:
    session_number: int
    feature_name: str
    success: bool
    reversion_attempts: list[str] = field(default_factory=list)


def test_analyzer_extracts_events_from_sessions() -> None:
    sessions = [
        FakeSession(
            session_number=1,
            feature_name="login_flow",
            success=True,
        ),
        FakeSession(
            session_number=3,
            feature_name="register",
            success=True,
            reversion_attempts=[
                "Reversion: modified ['app/auth.py'] "
                "(mapped to 'login_flow' completed session 1)"
            ],
        ),
    ]
    analyzer = ReversionAnalyzer()
    stats = analyzer.analyze(sessions, "test", harness_enabled=True)
    assert len(stats.reversion_events) == 1
    assert stats.reversion_events[0].feature_modified == "login_flow"
    assert stats.reversion_events[0].files_touched == ["app/auth.py"]


def test_mock_banner_in_markdown_when_is_mock_true() -> None:
    baseline = ReversionStats(
        run_id="b",
        harness_enabled=False,
        total_sessions=5,
        features_completed=3,
    )
    harness = ReversionStats(
        run_id="h",
        harness_enabled=True,
        total_sessions=5,
        features_completed=3,
    )
    comp = ReversionComparison(baseline=baseline, harness=harness)
    md = comp.to_markdown(is_mock=True)
    assert "MOCK DATA" in md
