# reversion-study Benchmark

*Task: broken_saas | Model: claude-sonnet-4-6*

## Reversion Rate: Harness vs Baseline

**No results yet. Run real experiments to generate numbers.**

To generate:
python3 agent.py --task broken_saas --run both

When prompted, confirm to update this file.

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
