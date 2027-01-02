# Personal DeepAgent — Multi-Agent Self-Healing RAG System

[![Python 3.11+](https://img.shields.io/badge/python-3.11+-blue.svg)](https://www.python.org/downloads/)
[![LangChain deepagents](https://img.shields.io/badge/LangChain-deepagents-green.svg)](https://github.com/langchain-ai/deepagents)
[![LangGraph](https://img.shields.io/badge/State-LangGraph-orange.svg)](https://github.com/langchain-ai/langgraph)
[![Tests: 158 Passed](https://img.shields.io/badge/tests-158%20passed-brightgreen.svg)](tests/)
[![License: Proprietary](https://img.shields.io/badge/License-All_Rights_Reserved-red.svg)](LICENSE)

An autonomous multi-hop research agent built with **LangChain's `deepagents`** harness and **`LangGraph`**, implementing a **Skill-Driven Agent Harness (Paradigm 2)** with dynamic `SKILL.md` discovery, active planning, and virtual scratchpad context management.

---

## 🎬 Live Arena Demo: Naive RAG vs. Personal DeepAgent

Watch head-to-head execution where **Standard Naive RAG** fails (misses *Reflexion* completely), while **Personal DeepAgent** performs parallel multi-hop retrieval, cross-encoder reranking, and synthesizes an 11-dimension comparative matrix:

<p align="center">
  <img src="data/videos/demo_arena_showcase.gif" alt="Live Arena Demo: Naive RAG vs DeepAgent" width="100%" />
</p>

> 💡 *Generated automatically via Playwright & headless Chromium. High-definition recording available at [`data/videos/demo_arena_showcase.webm`](data/videos/demo_arena_showcase.webm).*

---

## 💡 What Personal DeepAgent Does

Traditional RAG simply retrieves top-$k$ text chunks and dumps them into an LLM prompt. On complex, multi-document scientific questions, this fails: single-pass search misses connected facts across papers, token context explodes, LLMs hallucinate metadata counts, and markdown tables break.

**Personal DeepAgent** acts like an autonomous senior research scientist:
1. **Dynamic Skill Discovery (Paradigm 2)**: Starts with an ultra-lean context (~250 tokens) and dynamically discovers modular skills (`catalog`, `retriever`, `memory`, `ingestion`) via `SKILL.md` specifications just-in-time, avoiding prompt bloat.
2. **Active Task Planning**: Maintains an explicit `to_dos` checklist in graph state to systematically plan and execute multi-hop investigations without skipping steps.
3. **Virtual Scratchpad Workspace**: Offloads long retrieved chunks into virtual scratchpad files (`/workspace/notes.md`), keeping prompt memory focused and preventing context dilution.
4. **Two-Stage Hybrid Retrieval & Cross-Encoder**: Fuses dense vector cosine search with sparse Okapi BM25, reranked by a local FlashRank ONNX cross-encoder.
5. **Deterministic Catalog Engine**: Queries structured metadata via in-process DuckDB SQL over `catalog.csv` for deterministic, exact inventory counts.
6. **Autonomous Long-Term Memory**: Proactively persists user identity, research constraints, and investigated topics across sessions via Mem0.
7. **Defensive Guardrails**: Automatically sanitizes table pipes (`|` $\to$ `—`) and verifies canonical URLs verbatim against catalog metadata.

---

## 🧠 3-Agent Self-Improving Architecture & Shared Harness Engineering

To keep live queries fast while fixing bad RAG queries, weak chunks, and code/prompt edge cases permanently over time, **Personal DeepAgent** decouples **live inference (short-term Jev shield)** from **offline QA & step-by-step GitHub PR self-improvement** across a shared **3-Tier Harness**:

<p align="center">
  <img src="docs/images/multiagent_harness_architecture.svg" alt="3-Agent Self-Improving RAG and Harness Architecture" width="100%" />
</p>

> Interactive notebook diagram: [`docs/MultiAgent_Harness_Architecture.html`](docs/MultiAgent_Harness_Architecture.html) · Architecture Spec: [`docs/superpowers/specs/2026-12-19-decoupled-qa-self-improving-architecture-design.md`](docs/superpowers/specs/2026-12-19-decoupled-qa-self-improving-architecture-design.md)

| Agent / Tier | File(s) | Role |
| :--- | :--- | :--- |
| **1. Live Query Agent** *(Short-Term Guard)* | `src/agent.py`, `src/skills/retriever_skill.py`, `src/utils/kb_sync.py` | Applies learned `data/query_hints.json` & `data/chunk_enrichments.json` overlays + `memory/decisions.md` invariants, runs **~0.34s Jev Draft-1 guard** (rewriting inline only if needed), and logs `TaskTraceLog` + `observed_chunks` to `logs/agent_runs.jsonl`. |
| **2. Independent QA Agent** *(Offline Detector)* | `scripts/qa_agent.py`, `data/qa_rubric.json` | Cursor-scans new & Jev-rescued traces outside process time across **5 QA pillars**, deduplicates against `memory/ticket_index.md`, exports regression fixtures to `tests/regressions/auto_cases.json`, and emits `ErrorTicket` + `<=45`-line Spec Cards. |
| **3. Self-Improving Debugger** *(Long-Term Fixer)* | `scripts/self_improve_agent.py`, `scripts/run_all_gates.py` | Resolves **1 ticket per isolated git worktree + cloned temp `.chroma/`** across 4 layers (Query Hint, Chunk Enrichment, Prompt/Skill, or scoped Code `<=50` lines), updates `memory/`, verifies L1–L4 gates, and opens a **GitHub Draft PR**. |
| **Shared 3-Tier Harness** | `src/utils/harness_memory.py`, `memory/` | **Tier 1:** Persistent `decisions.md` & `ticket_index.md`; **Tier 2:** `<=45`-line condensed Spec Cards; **Tier 3:** L1 (JSON/AST/JS & `<=50`L diff guard), L2 (unit overlays), L3 (strict worktree replay + full `pytest`), L4 (non-shrinking `auto_cases.json` / `qa_rubric.json`). |
| **📊 Query Tracker & Harness API** | `src/utils/query_tracker.py`, `src/api.py`, `src/templates/viewer.html` | Interactive clickable stage progress bar showing per-function latency (`ms`) + input/output/total tokens alongside Harness KPI counters and **Run QA Audit** (`GET /api/harness/status`, `POST /api/qa/run`). |

---

## 🔄 The Paradigm Shift: Before vs. After

```mermaid
flowchart LR
    subgraph Before ["❌ Before: Naive RAG (Paradigm 1)"]
        direction TB
        Q1["User Query"] --> SingleHop["Single-Pass Top-K"]
        SingleHop --> BloatedPrompt["Bloated Prompt Context<br/>(Tool Schemas + Raw Chunks)"]
        BloatedPrompt --> FragileOut["Missed Multi-Hop Facts<br/>& Hallucinated Counts"]
    end

    subgraph After ["✅ After: Personal DeepAgent (Paradigm 2)"]
        direction TB
        Q2["User Query"] --> Discover["JIT Skill Discovery<br/>(list_available_skills)"]
        Discover --> Plan["Active Planner (to_dos)"]
        Plan --> MultiHop["Multi-Hop Execution<br/>• DuckDB SQL Catalog<br/>• Hybrid Retriever + Cross-Encoder<br/>• Mem0 Long-Term Memory"]
        MultiHop --> VFS["Virtual Workspace (/workspace/notes.md)"]
        VFS --> Guard["Sanitizers & Guardrails"]
        Guard --> GroundedOut["Grounded Synthesis Matrix<br/>+ Verbatim Citations"]
    end
```

| Architectural Dimension | Before: Standard Naive RAG (Paradigm 1) | After: Personal DeepAgent (Paradigm 2) | Impact Lift |
| :--- | :--- | :--- | :--- |
| **Tool & Skill Loading** | **Monolithic & Eager**: Injects 15–30 raw tool JSON schemas directly into every turn (4,000–8,000 tokens burned). | **Dynamic & JIT**: Discovers skills on-demand via `SkillRegistry` from `SKILL.md`. Initial context is **~250 tokens**. | **95% Token Savings** ⚡ |
| **Reasoning & Planning** | **Single-Pass Blind Hop**: Sends one query to vector search and immediately attempts to answer. | **Active Multi-Hop ReAct**: Decomposes goals into a dynamic `to_dos` plan, querying iteratively across multiple hops. | **Zero Skipped Steps** 🎯 |
| **Context Management** | **Prompt Stuffed**: Dumps 5–10 raw chunks directly into prompt, causing attention dilution. | **Virtual Workspace (VFS)**: Offloads working notes to `/workspace/notes.md`, keeping prompt context focused. | **High Needle-in-Haystack Recall** 🧠 |
| **Document Retrieval** | **Dense Vector Only**: Fails on exact technical acronyms and complex multi-paper relationships. | **Two-Stage Hybrid + Rerank**: Dense Cosine + Sparse BM25 fused via RRF, reranked by local FlashRank cross-encoder. | **+40.0% Fact Recall** 🚀 |
| **Metadata & Counts** | **Hallucinated Vector Estimates**: Tries to estimate paper inventories by counting retrieved text chunks ($\\pm 50\\%$ error). | **Deterministic DuckDB SQL**: Executes ANSI SQL over structured metadata (`catalog.csv`) for exact counts in sub-10ms. | **Deterministic Exact Counts** 🛡️ |
| **Session Memory** | **Stateless**: Forgets user identity, past queries, and research constraints across sessions. | **Long-Term Memory (Mem0)**: Autonomously persists user role, preferences, and findings cross-session. | **Cross-Session Continuity** 💾 |
| **Output Integrity** | **Table Breakage Risk**: Unescaped pipe characters (`|`) corrupt markdown comparison columns. | **Pipe & Citation Sanitizers**: Built-in guardrails preserve column alignment and verify verbatim canonical URLs. | **Clean Markdown Tables** 📊 |

---

## 🧪 Empirical Test Cases Tested for This Approach

To validate Personal DeepAgent against traditional RAG architectures, we tested and benchmarked the system across 5 rigorous scenarios:

### 1. Multi-Hop Cross-Paper Comparison (*ReAct vs. Reflexion*)
- **Test Objective**: Verify whether the agent can synthesize an 11-dimension comparative matrix across two independent research papers.
- **Before (Standard Naive RAG)**: **FAILED**. A single top-5 vector search only retrieved *ReAct* chunks and completely missed *Reflexion*, admitting: *"The context does not mention Reflexion at all... direct comparison is not possible."*
- **After (Personal DeepAgent)**: **PASSED (100% Success)**. DeepAgent decomposed the query into two targeted hops, retrieved both papers, drafted intermediate notes in `/workspace/notes.md`, and synthesized a full comparative matrix (reasoning loops, benchmark performance on HumanEval/ALFWorld, memory buffers, halting criteria) with verified citations.

### 2. Multi-Hop Entity Chain (*Stanford HotpotQA: Kiss and Tell $\to$ Shirley Temple $\to$ Chief of Protocol*)
- **Test Objective**: Answer a question requiring two disconnected entity hops (*"Which government position was held by the actress who starred in the 1945 film Kiss and Tell?"*).
- **Before (Single-Pass Baseline)**: **FAILED**. Retrieved the film *Kiss and Tell* and identified Shirley Temple, but lacked the second hop to her diplomatic career.
- **After (Personal DeepAgent)**: **PASSED (100% Exact Match)**.
  - *Hop 1*: Retrieved *Kiss and Tell* $\to$ extracted actress Shirley Temple.
  - *Hop 2*: Autonomously dispatched targeted sub-query `retrieve_knowledge_chunks("Shirley Temple government position ambassador")` $\to$ retrieved her diplomatic biography and answered: **"Chief of Protocol of the United States"** (**Exact Match: 100%, Fact Recall: 100%**).

### 3. Geographic & Director Entity Synthesis (*Stanford HotpotQA: Big Stone Gap $\to$ Adriana Trigiani $\to$ Greenwich Village*)
- **Test Objective**: Trace from a film to its director and find their current residential location (*"Where does the author and director of the 2014 comedy-drama film Big Stone Gap currently reside?"*).
- **Before (Single-Pass Baseline)**: **FAILED**. Retrieved the movie article but missed the residence of the director.
- **After (Personal DeepAgent)**: **PASSED (100% Exact Match)**. In Hop 1 identified director Adriana Trigiani; in Hop 2 queried her author biography, returning **"Greenwich Village, New York City"** (**Exact Match: 100%, Fact Recall: 100%**).

### 4. Deterministic Inventory Counts (*SQL vs. Vector Hallucination*)
- **Test Objective**: Answer exact corpus count queries (*"How many papers on Waqf were published in 2020 in the catalog?"*).
- **Before (Vector RAG)**: **FAILED**. Vector DB returned 5 random chunks mentioning Waqf and guessed "approximately 5 papers" or hallucinated numbers.
- **After (Personal DeepAgent)**: **PASSED (Sub-10ms)**. Recognized the count intent, bypassed vector DB, executed ANSI SQL (`SELECT COUNT(*) FROM catalog WHERE lower(title) LIKE '%waqf%' AND year = 2020`) via DuckDB, and returned the verified exact count and canonical URLs with deterministic SQL accuracy.

### 5. Unified System-1 Decision Engine & Real-Time Self-Healing
- **Architecture**: Integrated **Laya (Open-Weight ModernBERT Local Decision Model)** as primary local inference (~30ms, $0.00 cost) with **Jev (`TypeSafe AI`)** as cloud fallback.
- **Closed-Loop Self-Healing**: Real-time post-synthesis verification detects ungrounded assertions before delivering to users. If any claim fails the System-1 `choice` or `noul` audit, the agent automatically reflects on the specific critique, rewrites the response strictly using retrieved evidence, and delivers with certified grounding.
- **Results**:
  - **Faithfulness Score**: **94.0%+** (High factual grounding verified against retrieved source chunks).
  - **Supporting Fact Recall Lift**: **+40.0%** over single-pass RAG (from 60.0% to **100.0%**).
  - **Decision Latency**: Sub-40ms local inference via Laya (vs. 6.5s LLM autoregressive decoding).
  - **Cost**: **$0.00 Local Inference** (100% offline, zero API fees).

### 📊 Benchmark Summary (Live 5-Scenario Run · Gemini Decision 2)

> Latest reproducible run saved in [`data/benchmark_results.json`](data/benchmark_results.json) & [`data/benchmark_results.md`](data/benchmark_results.md) (powered by **Gemini Decision 2** with `safe_refusal_or_meta`, pre-synthesis evidence gate, and Early-Stop Abstention Guard).

| Scenario | **Standard Naive RAG** *(1-shot vector)* | **Personal DeepAgent** *(Multi-Hop + SQL + Gemini Decision 2)* | Winner |
| :--- | :--- | :--- | :---: |
| **1. Direct Factual**<br>*(Toolformer Section 3 tools)* | `3.18 s` · `2,229 tok` · `5 ch` · `faith=1.000`<br>❌ **Missed:** *"documents do not include Section 3"* | `11.74 s` · `35,821 tok` · `10 ch` · **`faith=1.000`**<br>✅ **Complete grounded answer** (`2,540 chars`) | **DeepAgent** |
| **2. 2-Paper Compare**<br>*(ReAct vs. Reflexion)* | `3.19 s` · `4,015 tok` · `5 ch` · `faith=0.944`<br>❌ **Partial:** *"can only partially answer"* (missed Reflexion) | `27.56 s` · `87,238 tok` · `24 ch` · **`faith=0.864`**<br>✅ **Both papers compared** (`5,310 chars`) | **DeepAgent** |
| **3. Exact Count & List**<br>*(Catalog inventory)* | `2.45 s` · `5,326 tok` · `5 ch` · `faith=0.750`<br>❌ **Wrong:** answered **`256,227 papers`** *(wrong chunk)* | **`4.65 s`** · `15,964 tok` · `0 ch` *(DuckDB SQL)*<br>✅ **Exact:** **`29 papers`** + full title/year table | **DeepAgent** |
| **4. Unanswerable / Abstention**<br>*(Toolformer GPU & hours)* | **`1.06 s`** · **`2,123 tok`** · `5 ch` · `faith=1.000`<br>✅ Clean abstention | **`7.99 s`** · `35,513 tok` · `15 ch` · **`faith=1.000`**<br>✅ Clean abstention *(Early-Stop Guard: `-65%` time, `-72%` tokens)* | **Tie** *(Naive faster)* |
| **5. 3-Paper Synthesis**<br>*(ReAct + Reflexion + Toolformer)* | `2.80 s` · `2,765 tok` · `5 ch` · `faith=1.000`<br>❌ **Incomplete:** missed ReAct (`2,051 chars`) | `36.31 s` · `94,339 tok` · `18 ch` · **`faith=0.824`**<br>✅ **All 3 papers synthesized** (`9,272 chars`) | **DeepAgent** |

| System Capability | Single-Pass Naive RAG | **Personal DeepAgent** |
| :--- | :---: | :---: |
| **Multi-Paper Task Completion** | Partial / Missed papers (1–4) | **5 / 5 Complete** ✅ |
| **Inventory Counts (SQL vs Vector)** | Wrong (`256,227` hallucinated from chunk) | **100% Exact (`29`, DuckDB SQL)** |
| **Closed-Loop Self-Healing** | ❌ None | **✅ Live Loop-1 + Gemini Decision 2** |
| **Early-Stop Abstention Guard** | — | **`22.68 s → 7.99 s` (`-65%`), `129K → 35.5K tok` (`-72%`)** |
| **HotpotQA Multi-Hop Recall / EM** | 60.0% / 60.0% | **100.0% / 100.0%** (5 / 5) |

### 🧪 Pre-Eval Ingestion Ablation *(Without Pre-Eval vs. With Pre-Eval)*

> Controlled A/B test on **ReAct, Reflexion, and Toolformer** in isolated in-memory ChromaDB (`chromadb.EphemeralClient()`, 12 ground-truth needle queries). Full per-query breakdown & failure examples in [`data/pre_eval_ablation.md`](data/pre_eval_ablation.md) · [`scripts/benchmark_pre_eval_ablation.py`](scripts/benchmark_pre_eval_ablation.py).

| Metric | Without Pre-Eval *(Naive 500-char)* | **With Pre-Eval *(Section-Aware + Gate)*** | Delta |
| :--- | :---: | :---: | :---: |
| **Chunks Indexed** | `291` | **`48`** | **`-83.5%` bloat** |
| **Recall@3 / Recall@4** *(12 queries)* | `25.0%` / `50.0%` | **`91.7%` / `100.0%`** | **`+66.7` / `+50.0 pts`** |
| **Broken Markdown Tables** | `78.8%` | **`0.0%`** | **`-78.8 pts`** |
| **Mid-Sentence Cutoffs** | `95.2%` | **`12.5%`** | **`-82.7 pts`** |
| **Chunk Integrity Pass Rate** (`gemini_decision_2`) | `0.0%` | **`83.3%`** (`boundary=0.848`) | **`+83.3 pts`** |

---

## 🧩 The Modular Skills Suite

Every skill in `src/skills/` is a self-contained capability package conforming to the `SKILL.md` specification standard:

| Skill Package | Core Engine | Dynamic Agent Tool | Developer CLI Script | Responsibility |
| :--- | :--- | :--- | :--- | :--- |
| **`catalog`** | In-Process DuckDB SQL | `query_catalog_sql` | `scripts/benchmark_comparison.py` | Exact inventory counts, author stats, and canonical URL verification. |
| **`retriever`** | Hybrid Chroma + BM25 + FlashRank | `retrieve_knowledge_chunks` | `scripts/run_industry_benchmark.py` | Two-stage hybrid search with ONNX cross-encoder reranking and breadcrumb preservation. |
| **`memory`** | Mem0 Semantic Memory | `search_memory`, `add_memory` | `scripts/run_agent.py` | Cross-session persistence of user identity, academic constraints, and topics. |
| **`ingestion`** | PyMuPDF4LLM + Jev Decision Model | `ingest_pdf_document` | `scripts/ingest_doc.py` | Layer 1 semantic PDF parsing, chunk health audits, and quarantine self-healing gate. |
| **`code_dissector`** | Python AST & Execution Tracing | `code_dissector` | `tests/test_code_dissector_skill.py` | Step-by-step code walkthrough, under-the-hood internal mechanics, and runtime state tracing. |


---

## 🚀 Quickstart

### 1. Setup & Installation
```bash
git clone https://github.com/qtongggg/personal-deepagent.git
cd personal-deepagent

# Create virtual environment and install dependencies
python -m venv .venv
source .venv/bin/activate  # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
```

### 2. Configure Environment Keys
Create a `.env` file from `.env.example`:
```env
OPENAI_API_KEY=sk-...
DEEPSEEK_API_KEY=sk-...
MEM0_API_KEY=m0-...
DEFAULT_MODEL=gpt-4o

# Optional: Jev Decision Model for sub-500ms RAG evaluation
JEV_API_KEY=jev-...
```

### 3. Run the Test Suite & Harness Gates
```bash
# Run the full pytest suite (with local Laya mocked off in CI-style runs)
pytest -q

# Run L1–L4 Harness Verification Gates (CI-safe offline check)
python scripts/run_all_gates.py --ci-safe --skip-diff-cap

# Verify Paradigm 2 Skill Registry and Dynamic Tool Execution specifically
pytest tests/test_skill_registry.py tests/test_paradigm2_agent.py -v
```

### 4. Run the Web Arena, Query Tracker & Offline QA / Self-Improving Agents
```bash
# Start the interactive Head-to-Head Arena & Query Tracker UI on http://127.0.0.1:8000
uvicorn src.api:app --host 127.0.0.1 --port 8000

# Audit pending & Jev-rescued traces offline (Agent 2 — QA)
python scripts/qa_agent.py audit

# Debug next open ticket in an isolated worktree -> L1-L4 gates -> Draft PR (Agent 3)
python scripts/self_improve_agent.py --dry-run

# Run the HotpotQA multi-hop benchmark
python scripts/run_industry_benchmark.py --samples 5 --agentic --evaluator jev
```

---

## 📝 License

Copyright © 2026 Mah Qing Tong (QT). All Rights Reserved. Proprietary software. See [LICENSE](LICENSE) for terms.
