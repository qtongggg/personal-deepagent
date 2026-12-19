---
name: self-healing-loop
description: >-
  Run Personal DeepAgent's Loop-2 continuous evaluation, BugMiner triage, regression suite,
  and Draft PR self-improvement workflow. Use when testing discovers unexpected errors,
  auditing logs/agent_runs.jsonl, or preparing a verified auto-heal PR.
---

# Continuous Self-Healing & Auto-PR Workflow (Loop 2)

Runbook for turning runtime or testing failures into permanent regression tests and safe, verified Draft PRs.

## Steps

1. **Run Continuous Evaluation & BugMiner**
   ```powershell
   .venv\Scripts\python.exe scripts/continuous_eval.py --sample-size 2
   ```
   - Runs 4 probe buckets (Golden SQL/Retrieval, Adversarial pipe & SQL auto-healing, Synthetic chunk probes, Chaos Laya/Jev outage simulation).
   - Appends structured `TaskTraceLog` records to `logs/agent_runs.jsonl`.
   - Runs `BugMiner` (`src/utils/bug_miner.py`) to classify failures, quarantine `bad_chunk` IDs, and export deduplicated cases to `tests/regressions/auto_cases.json`.

2. **Preview or Run Loop-2 Auto-Patch & Verification Gate**
   ```powershell
   # Dry-run: generate and scope-check patch without creating a git branch
   .venv\Scripts\python.exe scripts/auto_heal_pr.py --dry-run

   # Isolated worktree verification against the full pytest suite
   .venv\Scripts\python.exe scripts/auto_heal_pr.py

   # Push verified branch & open Draft PR (requires GITHUB_TOKEN or gh CLI)
   .venv\Scripts\python.exe scripts/auto_heal_pr.py --create-pr --base-branch dev
   ```

3. **Run Full Regression Gate**
   ```powershell
   .venv\Scripts\python.exe -m pytest -q
   ```

## Safety Invariants
- Never delete existing entries in `tests/regressions/auto_cases.json`—cumulative regression tests prevent oscillating fixes.
- Patches exceeding `max_changed_lines=50` or failing `pytest -q` are rejected automatically (`REJECTED_BY_GATE`).
- All automated PRs must open as **Draft PRs** (`draft: true`) for human review.
