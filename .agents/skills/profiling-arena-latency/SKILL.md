---
name: profiling-arena-latency
description: Use when Live Arena, DeepAgent, or Jev/Laya runs feel slow, after modifying src/agent.py, src/utils/rag_evaluator.py, src/utils/self_healing.py, src/skills/retriever_skill.py, or scripts/benchmark_comparison.py, or when checking for latency regressions.
---

# Profiling Arena Latency

## Overview

Measure per-stage wall-clock latency across DeepAgent setup, LangGraph tool turns, hybrid retrieval, deterministic claim splitting, Jev/Laya batches, and closed-loop healing rewrites to pinpoint bottlenecks and catch regressions.

## Quick Run

```powershell
# Profile warm-cache live DeepAgent run with invariant checks
.venv\Scripts\python.exe .agents/skills/profiling-arena-latency/scripts/profile_arena.py --check

# Profile a custom query or cold startup
.venv\Scripts\python.exe .agents/skills/profiling-arena-latency/scripts/profile_arena.py --query "Compare ReAct and Reflexion" --no-warm

# Fast offline script smoke check (uses MockChatModel, zero API calls)
.venv\Scripts\python.exe .agents/skills/profiling-arena-latency/scripts/profile_arena.py --mock --check
```

Run `--help` for all CLI flags.

## Latency Invariants & Regression Targets

| Stage / Function | Target | Regression Cause if Exceeded |
| :--- | :---: | :--- |
| `create_deep_research_agent` (warm) | `< 0.05s` | `_AGENT_CACHE` bypassed or invalidated every call |
| `extract_atomic_statements` (per pass) | `< 0.05s` | Switched back to LLM splitting (`EXTRACT_CLAIMS_MODE=llm`) |
| `execute_decision` (`score` / `choice`) | Zero `HTTP 422` | Missing list `criteria` on `score` or dict `criteria` on `choice` |
| `compare_approaches` | Parallel | `run_naive_rag` and `run_deepagent_benchmark` serialized |
| `evaluate_faithfulness_jev` batches | Parallel | Multi-batch claim audits serialized instead of concurrent |
| `healing_rewrite_llm` | Direct `model.invoke` | Live rewrite re-entering full `agent.invoke` graph |

## Triage Guide

1. **High `stream_step_* ['model']` total:** Remote LLM turn count or provider speed (check extra `write_file` / `todo_write` turns or `DEFAULT_MODEL`).
2. **High `retrieve_knowledge_chunks`:** Check whether `_get_bm25_for_data` is rebuilding `BM25Okapi` without `_BM25_CACHE`, or cold FlashRank ONNX load.
3. **High `execute_decision_batch`:** Check `jev_cloud` network RTT or whether batches are running sequentially; switch `EVAL_DECISION_ENGINE=laya` if sub-50ms local inference is preferred.
4. **Functional verification after fixes:** Run `live-arena-qa` before finishing.
