# Personal DeepAgent: Multi-Agent Self-Healing RAG System

[![Python 3.11+](https://img.shields.io/badge/python-3.11+-blue.svg)](https://www.python.org/downloads/)
[![LangChain deepagents](https://img.shields.io/badge/LangChain-deepagents-green.svg)](https://github.com/langchain-ai/deepagents)
[![LangGraph](https://img.shields.io/badge/State-LangGraph-orange.svg)](https://github.com/langchain-ai/langgraph)
[![Tests: 190+ Passed](https://img.shields.io/badge/tests-190%2B%20passed-brightgreen.svg)](tests/)
[![Universal Skills Repo](https://img.shields.io/badge/Companion-agent--skills-881337.svg)](https://github.com/qtongggg/agent-skills)

An end-to-end **Self-Healing Agentic RAG & Harness Engineering** system built with **LangGraph**, **DuckDB**, **ChromaDB + BM25 + FlashRank**, and **Zero-Output-Token Verification Models** (**Gemini Decision 2** / **Jev** / local **Laya ModernBERT**).

Unlike standard RAG pipelines that blindly split text and only evaluate *after* hallucinations happen, **Personal DeepAgent** enforces quality at every stage — from **pre-index chunk verification** to **hard runtime budget guards**, **in-flight self-healing**, and **offline 3-agent QA & auto-patching**.

---

## Live Arena Demo: Naive RAG vs. Personal DeepAgent

Side-by-side execution where **Naive RAG** fails on multi-paper synthesis (misses *Reflexion* completely), while **Personal DeepAgent** runs parallel multi-hop retrieval, hybrid reranking, runtime skill tracking, and closed-loop claim verification:

<p align="center">
  <img src="data/videos/demo_arena_showcase.gif" alt="Live Arena Demo: Naive RAG vs DeepAgent" width="100%" />
</p>

> Recorded via Playwright & headless Chromium ([`data/videos/demo_arena_showcase.webm`](data/videos/demo_arena_showcase.webm)). Includes the live **Runtime Skills & Guardrails** drawer and **Parallel Claim Audit** inspector in [`src/templates/viewer.html`](src/templates/viewer.html).

---

## End-to-End Pipeline (From Chunking to Self-Improvement)

```mermaid
flowchart LR
    S1["1. Pre-Eval Ingestion<br/>Section-Aware Chunking<br/>+ Staging Chroma Gate"] --> S2["2. Multi-Hop Retrieval<br/>SKILL.md + DuckDB SQL<br/>+ Hybrid BM25/FlashRank<br/>+ Budget Guards"]
    S2 --> S3["3. In-Flight Self-Healing<br/>Gemini Decision 2 / Laya<br/>Claim Audit (>= 0.80)<br/>+ Grounded Rewrite"]
    S3 --> S4["4. Offline 3-Agent QA<br/>Trace Auditor & Ledger<br/>Spec Cards -> Worktree<br/>Draft PRs"]
```

---

## Stage 1: Section-Aware Chunking & Pre-Index Quality Gate

Most RAG systems dump blind 500-character splits straight into a vector store and only discover broken tables or dangling references after users see bad answers. **Personal DeepAgent shifts evaluation left into ingestion** ([`src/skills/ingestion/`](src/skills/ingestion/)):

1. **Hierarchical Markdown Parsing (`parser.py`)**: Converts PDFs into structured Markdown preserving heading hierarchy and atomic Markdown tables.
2. **Section-Aware Chunking (`chunker.py`)**:
   - Splits by Markdown headers (`#`–`######`) up to **`max_words = 800`** (~1K tokens), coalescing tiny stubs (`min_words = 10`).
   - Oversized sections split cleanly at paragraph breaks (`\n\n`) with **`overlap_paragraphs = 1`** and an overflow safety guard.
   - Re-attaches `[Document: Title | Section: H1 > H2]` breadcrumbs to every chunk and keeps `| ... |` tables intact.
3. **Ephemeral Pre-Index Quality Gate (`evaluator.py`)**:
   - Before touching production `.chroma/`, stages candidate chunks in an **in-memory `chromadb.EphemeralClient()`**.
   - Auto-generates **3 synthetic probe questions per chunk** to score **Recall@3** (vector distance `<= 1.8`) and **per-section hit rate**.
   - Runs parallel **zero-output-token chunk integrity verification** (`completeness` + `boundary` average `>= 0.50`) to catch dangling references and mid-sentence cutoffs. Failing sections are refined or quarantined before indexing.

### Pre-Eval Ingestion A/B Ablation *(ReAct, Reflexion, Toolformer — 12 Ground-Truth Queries)*

> Full per-query breakdown and concrete failure examples in [`data/pre_eval_ablation.md`](data/pre_eval_ablation.md) · Reproduce: `python scripts/benchmark_pre_eval_ablation.py`

| Metric | Without Pre-Eval *(Naive 500-char)* | **With Pre-Eval *(Section-Aware + Gate)*** | Delta |
| :--- | :---: | :---: | :---: |
| **Chunks Indexed** | `291` | **`48`** | **`-83.5%` index bloat** |
| **Recall@3 / Recall@4** *(12 queries)* | `25.0%` / `50.0%` | **`91.7%` / `100.0%`** | **`+66.7` / `+50.0 pts`** |
| **Broken Markdown Tables** | `78.8%` | **`0.0%`** | **`-78.8 pts`** |
| **Mid-Sentence Cutoffs** | `95.2%` | **`12.5%`** | **`-82.7 pts`** |
| **Chunk Integrity Pass Rate** (`gemini_decision_2`) | `0.0%` | **`83.3%`** (`boundary = 0.848`) | **`+83.3 pts`** |

---

## Stage 2: Multi-Hop Orchestration, Hybrid Retrieval & Budget Guards

When a user query arrives, **Agent 1 (`src/agent.py`)** routes deterministically across modular runtime skills:

- **Dynamic Skill Discovery (`SKILL.md`)**: Starts with a lean ~250-token manifest instead of stuffing monolithic tool schemas into every turn.
- **Deterministic DuckDB SQL (`catalog_skill`)**: Inventory counts and paper listings bypass vector search completely and execute ANSI SQL over `data/catalog.csv` in sub-10ms (eliminating chunk-counting hallucinations).
- **Two-Stage Hybrid Retrieval (`retriever_skill`)**: Fuses dense Chroma (`all-MiniLM-L6-v2`) + cached sparse Okapi BM25 (`_BM25_CACHE`, **`-39.3%` Stage 1 latency**) via **RRF** (`candidate_k = 25`), then reranks locally with **FlashRank (`ms-marco-TinyBERT-L-2-v2`)** to return `top_k = 4` chunks.
- **Hard Python Budget & Abstention Guards (`ContextVar`)**:
  - **`MAX_RETRIEVAL_CALLS = 5`**: Prevents multi-paper retrieval spirals — cut 3-paper synthesis (`S5`) tokens **`47.4%`** (`94.3K → 49.7K`) and steps **`9 → 5`**.
  - **`MAX_TODO_WRITES = 1`**: Stops redundant closing planner turns — cut 2-paper comparison (`S2`) steps **`9 → 6`** and tokens **`32.2%`** (`87.2K → 59.1K`).
  - **Early-Stop Abstention Guard**: Cuts unanswerable-query latency **`65%`** (`22.68s → 7.99s`) and tokens **`72%`** (`129K → 35.5K`).

---

## Stage 3: In-Flight Verification & Closed-Loop Self-Healing

Before delivering any answer to the user, [`src/utils/rag_evaluator.py`](src/utils/rag_evaluator.py) and [`src/utils/self_healing.py`](src/utils/self_healing.py) run fast, non-generative verification:

- **Unified Non-Generative Verification Layer (`src/utils/decision_engine.py`)**: Supports **Google Gemini Decision 2 (`$0` output tokens)**, **Jev Cloud**, and local **Laya ModernBERT** (sub-40ms local inference) with automatic fallback.
- **Pre-Synthesis Evidence & Conflict Gate**: Checks evidence sufficiency and cross-source contradictions before synthesis.
- **Atomic Claim Faithfulness Audit (`>= 0.80`) & Relevance Gate (`>= 0.60`)**: Splits the draft answer deterministically into atomic claims and verifies each claim in parallel (`fully_substantiated`, `subtle_extrapolation`, `unsupported_hallucination`, `direct_contradiction`, `safe_refusal_or_meta` — **`6/6` vs. Jev `4/6`** on real-claim calibration).
- **Closed-Loop Self-Healing**: If faithfulness drops below `0.80`, the engine triggers an in-flight **Evidence-Grounded Rewrite** or **CRAG Re-Retrieval** and re-audits until grounded, plus runs Markdown table-pipe and verbatim catalog URL sanitizers (`src/utils/sanitizer.py`).

---

## Stage 4: Offline 3-Agent QA, Auto-Healer & Trace Auditing

To permanently fix recurring edge cases without adding live latency, **Personal DeepAgent** separates live serving from offline QA and isolated PR healing via a shared `memory/` harness:

<p align="center">
  <img src="docs/images/multiagent_harness_architecture.svg" alt="3-Agent Self-Improving RAG and Harness Architecture" width="100%" />
</p>

> Interactive diagram: [`docs/MultiAgent_Harness_Architecture.html`](docs/MultiAgent_Harness_Architecture.html) · Design Spec: [`docs/superpowers/specs/2026-12-19-decoupled-qa-self-improving-architecture-design.md`](docs/superpowers/specs/2026-12-19-decoupled-qa-self-improving-architecture-design.md)

| Agent / Component | Key Files | Responsibility |
| :--- | :--- | :--- |
| **Agent 1: Live Query Agent** | `src/agent.py`, `src/utils/kb_sync.py` | Serves live queries with learned overlays (`query_hints.json`, `chunk_enrichments.json`) and logs structured traces to `logs/agent_runs.jsonl`. |
| **Agent 2: Independent QA Agent** | `scripts/qa_agent.py`, `memory/ticket_index.md` | Audits new traces offline (`--real-bugs-only`), flags latency/faithfulness/table defects, exports cumulative regressions (`tests/regressions/auto_cases.json`), and writes `<=45`-line Spec Cards (**`8/8` tickets `VERIFIED`, `0` OPEN**). |
| **Agent 3: Self-Improving Debugger** | `scripts/self_improve_agent.py`, `scripts/run_all_gates.py` | Resolves tickets in isolated **git worktrees + cloned temp `.chroma/`**, enforces L1–L4 gates (`<=50`-line diff cap + full `pytest`), and opens GitHub **Draft PRs**. |
| **Cross-Run Trace Auditor** | [`audit_ledger.jsonl`](audit_ledger.jsonl) · [`agent-skills`](https://github.com/qtongggg/agent-skills) | Tracks before-vs-after step & loop deltas across agent versions (`v1-baseline → v4-todo-capped`). |

---

## Live Benchmark Summary (5-Scenario Arena & HotpotQA)

> Reproducible 5-scenario run in [`data/benchmark_results.json`](data/benchmark_results.json) & [`data/benchmark_results.md`](data/benchmark_results.md).

| Scenario | **Naive RAG** *(1-shot vector)* | **Personal DeepAgent** *(Multi-Hop + SQL + Gemini Decision 2)* | Winner |
| :--- | :--- | :--- | :---: |
| **1. Direct Factual** *(Toolformer Sec. 3)* | Missed Section 3 completely | `11.74s` · **`faith = 1.000`** · Complete grounded answer | **DeepAgent** |
| **2. 2-Paper Compare** *(ReAct vs. Reflexion)* | Missed Reflexion (*"cannot compare"*) | **6 steps** · `59.1K tok` (`-32%` v4) · **`faith = 0.833–0.864`** | **DeepAgent** |
| **3. Exact Count & List** *(Catalog inventory)* | Hallucinated `256,227 papers` | **`4.65s`** · DuckDB SQL · **Exact `29 papers`** + URLs | **DeepAgent** |
| **4. Unanswerable** *(Toolformer GPU/hours)* | Clean abstention (`1.06s`) | Clean abstention (`7.99s`, Early-Stop: `-65%` time, `-72%` tok) | **Tie** |
| **5. 3-Paper Synthesis** *(ReAct + Reflexion + Toolformer)* | Missed ReAct | **5 steps** · `49.7K tok` (`-47%` v3) · **`faith = 0.824`** | **DeepAgent** |

- **Task Completion:** **`5/5`** vs. Naive RAG missing papers or hallucinating counts on 4/5 scenarios.
- **HotpotQA Multi-Hop Benchmark:** **`100.0%` Recall / `100.0%` EM** (`5/5`) vs. `60.0%` single-pass baseline.

---

## Modular Skills Directory

- **Runtime Agent Skills (`src/skills/`)** — loaded dynamically by `SkillRegistry`:
  - `catalog` (DuckDB SQL) · `retriever` (Hybrid Chroma + BM25 + FlashRank) · `ingestion` (Pre-Eval Chunking Pipeline) · `memory` (Mem0) · `code_dissector` (Python AST tracing)
- **Repo Ops Skills (`.agents/skills/`)** — developer QA & profiling playbooks:
  - `live-arena-qa` (Playwright SSE/UI smoke gate) · `profiling-arena-latency` (stage-level wall-clock profiler) · `self-healing-loop` (continuous eval & Draft PR workflow)
- **Universal Platform-Agnostic Skills** — published separately at **[`qtongggg/agent-skills`](https://github.com/qtongggg/agent-skills)** (`agent-output-auditor`, `issue-solving-procedure`).

---

## Quickstart

### 1. Install & Configure
```bash
git clone https://github.com/qtongggg/personal-deepagent.git
cd personal-deepagent

python -m venv .venv
source .venv/bin/activate  # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
```

Create `.env` from `.env.example`:
```env
DEEPSEEK_API_KEY=sk-...          # or OPENAI_API_KEY / ANTHROPIC_API_KEY / GOOGLE_API_KEY
DEFAULT_MODEL=deepseek-chat
DECISION_ENGINE=gemini           # gemini | jev | laya | auto
GEMINI_API_KEY=...               # optional: Gemini Decision 2 ($0 output tokens)
JEV_API_KEY=...                  # optional: Jev Cloud fallback
MEM0_API_KEY=...                 # optional: cross-session memory
```

### 2. Run Tests, Benchmarks & Live Arena
```bash
# Run unit & regression test suite
pytest -q

# Start Live Arena & Runtime Skills UI on http://127.0.0.1:8000
uvicorn src.api:app --host 127.0.0.1 --port 8000

# Reproduce Pre-Eval Ingestion A/B Ablation (in-memory EphemeralClient, prod DB untouched)
python scripts/benchmark_pre_eval_ablation.py

# Run Offline QA Agent (Agent 2) & Self-Improving Debugger dry-run (Agent 3)
python scripts/qa_agent.py audit
python scripts/self_improve_agent.py --dry-run
```

---

## License

Copyright © 2026–2027 Mah Qing Tong (QT). All Rights Reserved. See [LICENSE](LICENSE) for terms.
