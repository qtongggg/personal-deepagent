---
name: live-arena-qa
description: >-
  Run automated end-to-end QA for Personal DeepAgent's Live Arena, SSE streaming,
  and Laya/Jev System-1 decision engine. Use after modifying src/api.py,
  src/templates/viewer.html, src/utils/decision_engine.py, src/utils/rag_evaluator.py,
  src/skills/retriever_skill.py, or scripts/benchmark_comparison.py, or when asked to run QA.
---

# Live Arena & Decision-Engine QA

Automated verification runbook to catch live API, schema, streaming, and UI regressions
before manual browser testing.

## Steps

1. **Static & Unit Gate**
   - Validate `data/benchmark_results.json` parses cleanly.
   - Run `node --check` on the inline `<script>` in `src/templates/viewer.html`.
   - Run `.venv\Scripts\python.exe -m pytest tests/test_api.py tests/test_benchmark.py tests/test_decision_engine.py tests/test_decision_reranker.py tests/test_rag_evaluator_score.py tests/test_self_healing.py -q`.

2. **Live Decision-Engine & Browser Smoke Check**
   - Run [qa_arena_smoke.py](./scripts/qa_arena_smoke.py):
     ```powershell
     .venv\Scripts\python.exe .agents/skills/live-arena-qa/scripts/qa_arena_smoke.py
     ```
   - Verify:
     - `predict_jev` (when `JEV_API_KEY` is set) succeeds without `HTTP 422` using `choice.criteria` as a `{label: description}` dict.
     - Zero browser console errors and zero failed HTTP requests.
     - `POST /api/arena/stream` completes cleanly.
     - All 5 stepper stages (`1. To-Do Planner` through `5. Parallel Eval & Heal`), `Faithfulness %`, `Engine` (`Jev Cloud` or `Laya Local`), and the `Parallel Claim Audit` drawers render in both cards.

## Invariants to Verify on Any Failure

- **Jev `422`:** `choice` questions must use `criteria` as a `dict[str, str]`, never `options` or `list`.
- **Low multi-paper faithfulness:** Ensure `retrieved_contexts` is sliced per-chunk rather than truncated at a small prefix.
- **Self-healing meta-talk:** Reflection prompts must instruct the model to output only the revised self-contained answer.
