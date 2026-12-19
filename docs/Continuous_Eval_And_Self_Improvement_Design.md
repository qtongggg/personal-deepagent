# Design: Continuous Testing, Task Logging & Self-Improvement Loop

**Goal:** Automatically discover unknown bugs in *Personal DeepAgent*, log every agent run in structured JSONL, and turn failures into permanent regression tests and safe, verified improvements.

---

## 1. High-Level Architecture

```mermaid
flowchart LR
    T["1. Continuous Test Runner<br/>(Golden + Adversarial Probes)"] --> A["Personal DeepAgent<br/>(src/agent.py)"]
    U["Live User Queries"] --> A
    A --> L["2. Structured Task Logger<br/>(logs/agent_runs.jsonl)"]
    L --> M["3. Bug Miner & Triage<br/>(Cluster Failures + Root Cause)"]
    M --> R["Auto-Generated Regression Test<br/>(tests/regressions/)"]
    M --> P["4. Fix Proposal<br/>(Quarantine Chunk / Update SKILL.md / Prompt)"]
    P --> G["Safety Gate: Run Full Pytest + Eval<br/>(Human Approval Before Merge)"]
    G --> T
```

---

## 2. Component 1 — Structured Task Execution Log (`TaskTraceLog`)

Extend `AgentResponse` in `src/utils/schemas.py` with a dedicated **`TaskTraceLog`** Pydantic model written as **append-only JSONL** (`logs/agent_runs.jsonl`, 1 JSON object per run):

```json
{
  "run_id": "run_20261214_122001_a8f3",
  "timestamp": "2026-12-14T12:20:01+08:00",
  "source": "continuous_eval",
  "query": "How many papers on Waqf were published in 2020?",
  "skills_loaded": ["catalog"],
  "tool_calls": [
    {
      "tool": "query_catalog_sql",
      "args": {"sql": "SELECT COUNT(*) FROM catalog WHERE ..."},
      "latency_ms": 6.4,
      "status": "ok",
      "error": null
    }
  ],
  "retrieved_chunk_ids": [],
  "decision_engine": "laya",
  "decision_elapsed_ms": 28.5,
  "faithfulness_score": 0.96,
  "self_healing_applied": false,
  "citation_verified": true,
  "total_latency_ms": 1420.0,
  "total_tokens": 980,
  "status": "pass",
  "failure_category": null
}
```

**Why JSONL?**
- Easy to stream/append without corrupting a giant JSON array.
- Can be queried directly with **DuckDB** (`SELECT failure_category, COUNT(*) FROM read_json_auto('logs/agent_runs.jsonl') GROUP BY 1`)—reusing your existing stack!

---

## 3. Component 2 — Continuous Testing Engine (`scripts/continuous_eval.py`)

Runs periodically (e.g., nightly or before every release) across **4 test buckets** to catch bugs you didn't anticipate:

1. **Golden Regression Suite:** Existing HotpotQA + Cross-Paper + DuckDB SQL cases (must stay 100%).
2. **Adversarial & Edge-Case Probes:**
   - **Unanswerable / Out-of-Scope Queries:** Verify the agent says *"I don't have evidence"* instead of hallucinating.
   - **Conflicting / Noisy PDFs:** Test malformed tables, pipe characters (`|`), and OCR typos.
   - **Ambiguous Count vs. Semantic Queries:** Ensure SQL routing triggers when needed.
3. **Synthetic Chunk Probes:** Reuse `generate_section_probes()` on a **10–20% sample** of newly ingested chunks.
4. **Chaos / Fault Injection:** Simulate Laya timeout (verify Jev fallback) or empty Chroma results (verify graceful response).

---

## 4. Component 3 — Unknown-Bug Miner (`BugMiner`)

Scans `logs/agent_runs.jsonl` for any run matching failure/warning signals:
- `status == "fail"` or unhandled exception in `tool_calls`
- `faithfulness_score < 0.80`
- `self_healing_applied == true` *(even if healed, it means the first draft had a bug!)*
- `citation_verified == false`
- `total_latency_ms > threshold` or `loops > max_steps`

Each flagged run is classified into a root-cause bucket:
- `retrieval_miss` (right chunk exists in DB, wasn't in top-$k$)
- `bad_chunk` (chunk was fragmented/corrupted at ingestion)
- `tool_error` (SQL syntax error, schema mismatch, API timeout)
- `hallucination` (draft invented facts not in context)
- `planner_loop` (agent repeated the same tool call or skipped a `to_do`)

**Key Output:** Automatically appends the failing `(query, expected_behavior, trace_id)` as a **new permanent test case** in `tests/regressions/auto_cases.json` so the same bug can never return silently.

---

## 5. Component 4 — Safe Self-Improvement Gate (Why Human-in-the-Loop Matters)

In production (especially banking like **Bank Muamalat R.A.C.E.**), an agent should **never silently modify its own production code**. Instead:

1. **Auto-Action (Safe):**
   - Quarantine flagged bad chunks (`bad_chunk`) in Chroma metadata.
   - Add newly discovered failing queries to the regression suite.
2. **Proposed Fix (Human-Approved):**
   - Generate a candidate patch (e.g., update `SKILL.md` routing instructions, add a SQL alias/validation rule, or tune chunk overlap).
   - Run the **full Pytest + Continuous Eval suite** in isolation.
   - Output a diff + before/after pass-rate report for an engineer to review and approve.
