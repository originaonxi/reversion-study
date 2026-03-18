# reversion-study Benchmark

*Task: broken_saas | Model: claude-sonnet-4-6*

## Reversion Rate: Harness vs Baseline

*Run 1 — 2026-03-18*

| Metric | Baseline (naive) | Harness | Delta |
|--------|------------------|---------|-------|
| reversion_rate | 0.0000 | 0.0000 | +0.0000 |
| reversion_events | 0 | 0 | +0 |
| sessions_with_reversion | 0 | 0 | +0 |
| first_reversion_session | N/A | N/A | — |
| features_completed | 1 | 9 | +8 |
| total_sessions | 1 | 9 | +8 |

Neither arm produced reversion events in this single trial.
The baseline ran as one long session (by design), limiting
its opportunity window for reversion. Additional replicates
needed before drawing conclusions.

## Notes on Methodology

**Reversion** is defined as: a session modifies a file listed
in `feature_to_files.json` for an already-passing feature,
while assigned to a different feature.

The mapping is explicit and task-specific. This is not
filename guessing.

**Baseline** is a minimally constrained loop: same model,
same task, no structural harness rules. Not a caricature.

**Harness** uses external-state re-orientation,
one-feature-per-session assignment, and rollback on
reversion detection.

## Limitations

- Single synthetic task (broken_saas).
- feature_to_files.json mapping is hand-authored.
- Same model in both arms.
- Live runs are not claimed to be perfectly deterministic.
- Limited replicates due to API budget.
