# Architecture

## Motivation

Anthropic's November 2025 post on building effective agents described a
pattern where the model is treated as stateless and all persistent state
lives in external files. The model reads state at session start, does
work, and writes state at session end. This constrains drift and gives
the harness control over what the model sees and does.

This repo implements a minimal version of that pattern and measures one
narrow thing: **reversion rate**. It does not measure completion speed,
code quality, token efficiency, or any composite score. One metric.

## Reversion

**Definition used here:** a reversion event occurs when a session
modifies a file that is explicitly mapped (via `feature_to_files.json`)
to an already-passing feature, while the session is assigned to work on
a different feature. The feature does not need to break — the
unauthorized modification is the event.

Completion metrics miss this. A run can complete all features while
reverting earlier work multiple times along the way. The final snapshot
looks fine; the trajectory does not. Reversion matters because it wastes
tokens, introduces risk, and signals that the agent's context has
degraded.

The detection method is explicit set intersection: for each passing
feature not assigned this session, check whether any of its mapped files
appear in the session's git diff. No filename guessing, no heuristics,
no embedding similarity.

**Known weaknesses:** the mapping is hand-authored and may be incomplete.
A file not in the mapping can be modified without detection. Shared files
(mapped to multiple features) create ambiguity — a legitimate edit to a
shared file for the assigned feature will also match other features that
map the same file. This is a real limitation, not a fixable bug.

## The Harness

The harness enforces four things:

1. **Schema-validated progress.** `feature_list.json` uses a JSON Schema.
   The only authorized mutation is flipping `passes` from `false` to
   `true` for one feature per session. Name, ID, description changes are
   rejected. Feature additions or removals are rejected. Passes
   true-to-false is rejected. The schema is validated before every write.

2. **Explicit file mapping.** `feature_to_files.json` maps each feature
   ID to a list of file paths. This mapping is the reversion detection
   boundary. It is loaded at session start and used for set intersection
   against git diff output.

3. **Handoff notes.** `claude-progress.txt` is appended at session end
   and read at session start. It provides cross-session continuity
   without relying on in-context memory. The format is timestamped
   plaintext.

4. **One feature per session.** The harness assigns exactly one feature
   (the first where `passes == false`) and rolls back the entire session
   if reversion is detected. This is the structural constraint being
   tested.

Session flow: snapshot feature_list → build re-orientation context →
run agent loop → check for unauthorized mutations → check for reversion
→ verify tests → flip feature passes → commit or rollback → append
progress note.

## Experimental Design

**Task:** `broken_saas` — a small Flask authentication service with 8
deliberate bugs spanning import errors, SQL injection, CVE-pinned
dependencies, JWT misconfiguration, and missing endpoint logic. Each bug
maps to one feature in `feature_list.json`. Tests define what "passes"
means for each feature.

**Harness arm:** runs `AgentSession` in a loop, one session per feature,
with re-orientation, file boundary enforcement, and rollback on
reversion. Up to 15 sessions.

**Baseline arm:** runs `NaiveRunner` — same model, same task, same tools.
No one-feature-per-session rule. No re-orientation mandate. No explicit
"do not touch passing features" instruction. The baseline is minimally
constrained, not deliberately sabotaged.

**Metric:** `reversion_rate = reversion_events / features_completed`.
Lower is better. 0.0 means no reversion events were detected across all
sessions.

**Running:**
```
python3 agent.py --task broken_saas --dry-run      # mock data
python3 agent.py --task broken_saas --run both      # real data
```

Dry-run uses deterministic random seeds and displays a prominent mock
data banner. It does not update BENCHMARK.md. Real runs require
`ANTHROPIC_API_KEY` and offer to update BENCHMARK.md interactively.

## Limitations

- Single synthetic task. Results may not generalize.
- Hand-authored `feature_to_files.json`. Incomplete mappings cause
  false negatives. Shared files cause ambiguity.
- Same model in both arms. The harness effect is confounded with
  prompt differences.
- Not perfectly deterministic. Model outputs vary across runs.
- Limited replicates due to API cost. Statistical significance is
  not claimed.
- Reversion detection is binary (file touched or not). It does not
  measure severity of the modification.
