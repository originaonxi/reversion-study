from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from harness.state import (
    AgentState,
    FeatureListTamperedError,
    FeatureMappingError,
)


def make_task(tmp_path: Path) -> Path:
    """Create a valid task directory with git repo."""
    task = tmp_path / "task"
    task.mkdir()

    feature_list = {
        "schema_version": "1.0",
        "features": [
            {
                "id": "f1",
                "name": "feature_one",
                "description": "First feature",
                "passes": False,
                "completed_at": None,
                "completed_in_session": None,
            },
            {
                "id": "f2",
                "name": "feature_two",
                "description": "Second feature",
                "passes": True,
                "completed_at": "2025-01-01T00:00:00+00:00",
                "completed_in_session": 1,
            },
        ],
    }
    (task / "feature_list.json").write_text(
        json.dumps(feature_list, indent=2), encoding="utf-8"
    )

    feature_map = {
        "schema_version": "1.0",
        "mappings": {
            "f1": ["app/app.py", "tests/test_app.py"],
            "f2": ["app/auth.py", "tests/test_auth.py"],
        },
    }
    (task / "feature_to_files.json").write_text(
        json.dumps(feature_map, indent=2), encoding="utf-8"
    )

    (task / "claude-progress.txt").write_text(
        "# progress\n", encoding="utf-8"
    )

    (task / "init.sh").write_text(
        '#!/bin/bash\necho "init ok"\n', encoding="utf-8"
    )

    subprocess.run(
        ["git", "init"], cwd=task, capture_output=True, check=True
    )
    subprocess.run(
        ["git", "add", "-A"], cwd=task, capture_output=True, check=True
    )
    subprocess.run(
        ["git", "commit", "-m", "initial"],
        cwd=task,
        capture_output=True,
        check=True,
    )
    return task


def test_load_valid_feature_list(tmp_path: Path) -> None:
    task = make_task(tmp_path)
    state = AgentState(task)
    fl = state.load_feature_list()
    assert fl["schema_version"] == "1.0"
    assert len(fl["features"]) == 2


def test_schema_tamper_rejected(tmp_path: Path) -> None:
    task = make_task(tmp_path)
    fl = json.loads((task / "feature_list.json").read_text())
    fl["features"][0]["extra_field"] = "bad"
    (task / "feature_list.json").write_text(json.dumps(fl))
    state = AgentState(task)
    with pytest.raises(FeatureListTamperedError):
        state.load_feature_list()


def test_flip_passes_works(tmp_path: Path) -> None:
    task = make_task(tmp_path)
    state = AgentState(task)
    state.flip_feature_passes("f1", session_number=3)
    fl = state.load_feature_list()
    f1 = next(f for f in fl["features"] if f["id"] == "f1")
    assert f1["passes"] is True
    assert f1["completed_in_session"] == 3
    assert f1["completed_at"] is not None


def test_flip_already_passing_raises(tmp_path: Path) -> None:
    task = make_task(tmp_path)
    state = AgentState(task)
    with pytest.raises(ValueError, match="already passes"):
        state.flip_feature_passes("f2", session_number=5)


def test_detect_name_change_violation(tmp_path: Path) -> None:
    task = make_task(tmp_path)
    state = AgentState(task)
    before = state.snapshot_feature_list()
    after = state.snapshot_feature_list()
    after["features"][0]["name"] = "renamed"
    violations = state.detect_unauthorized_mutations(before, after)
    assert any("Immutable field mutated" in v for v in violations)


def test_detect_passes_reversion_violation(tmp_path: Path) -> None:
    task = make_task(tmp_path)
    state = AgentState(task)
    before = state.snapshot_feature_list()
    after = state.snapshot_feature_list()
    after["features"][1]["passes"] = False
    violations = state.detect_unauthorized_mutations(before, after)
    assert any("reverted" in v for v in violations)


def test_append_and_read_progress(tmp_path: Path) -> None:
    task = make_task(tmp_path)
    state = AgentState(task)
    state.append_progress("Did some work", session_number=1)
    text = state.read_progress()
    assert "Session 1" in text
    assert "Did some work" in text


def test_build_context_contains_all_sections(tmp_path: Path) -> None:
    task = make_task(tmp_path)
    state = AgentState(task)
    ctx = state.build_session_context()
    assert "SESSION RE-ORIENTATION" in ctx
    assert "Feature status" in ctx
    assert "SESSION RULES" in ctx
    assert "BEGIN WORK" in ctx


def test_load_feature_map_valid(tmp_path: Path) -> None:
    task = make_task(tmp_path)
    state = AgentState(task)
    fm = state.load_feature_map()
    assert "f1" in fm
    assert "f2" in fm
    assert "app/app.py" in fm["f1"]


def test_load_feature_map_missing_raises(tmp_path: Path) -> None:
    task = make_task(tmp_path)
    (task / "feature_to_files.json").unlink()
    state = AgentState(task)
    with pytest.raises(FeatureMappingError):
        state.load_feature_map()
