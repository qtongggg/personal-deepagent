# Decoupled QA & Step-by-Step Self-Improving Agent Architecture

**Date:** 2026-12-19  
**Status:** Approved Design (Option 2: Live Jev Short-Term Guard + Long-Term QA/Self-Improving Loop)  
**Target Repository:** `personal-deepagent` (inspired by `INCEIF` Harness: `dify-qa-evaluator` + `jira-dify-debugger`)

---

## 1. Intent & Why

Currently in `personal-deepagent`, faithfulness verification and self-healing rewrites (`src/utils/self_healing.py`) run **inside live query process time** (`POST /api/query` -> `run_agent_turn` in `src/agent.py`). Meanwhile, offline learning (`src/utils/bug_miner.py`, `scripts/continuous_eval.py`, `scripts/auto_heal_pr.py`) is only partially wired:

1. **Latency tax on users:** Live users wait through draft evaluation + rewrite loops, and fixes learned during Attempt 2 (better RAG search queries, better evidence grounding) vanish after the request ends.
2. **Blunt retrieval remediation:** `BugMiner` only flags failures offline and sets global `quarantined=True` metadata on Chroma chunks (`src/utils/bug_miner.py`), which hides chunks for *all* future queries instead of fixing bad queries or enriching poorly split chunks (`src/skills/ingestion/chunker.py`).
3. **Hardcoded error-to-file mapping:** `scripts/auto_heal_pr.py` ignores `bad_chunk` failures and maps each category to a single hardcoded file rather than diagnosing across data/query/prompt/code layers like `INCEIF`'s `jira-dify-debugger`.

**Goal:** Split the system into **three independent agents** so live queries stay fast, **QA** independently audits completed runs outside user wait time, and a dedicated **Self-Improving / Debugger Agent** resolves logged errors **step-by-step (one error per verified branch/PR)** and pushes verified fixes to GitHub.

---

## 2. Goals, Non-Goals, and Anti-Goals

### Goals
- **Short-term live safety net + fast clean path (Option 2):** Live `/api/query` runs the core RAG workflow plus keeps `enable_self_healing=True` by default as a fast (~0.34s when Draft 1 passes) **Jev short-term safety guard** so User #1 is protected immediately if Draft 1 hallucinates.
- **Independent QA Agent (long-term detector):** Audits un-inspected runs from `logs/agent_runs.jsonl` — including any run where live `self_healing_applied=True` — plus synthetic regression batches using Jev/Laya checks, layout/citation validators, catalog verification, and `qa_rubric.json`. Outputs structured `ErrorTicket` records without editing code or ChromaDB directly.
- **Step-by-step Self-Improving Agent:** Consumes open `ErrorTicket` items **one error at a time**, diagnoses the exact fault layer (**RAG Query Hint**, **Knowledge Chunk**, **Prompt/Skill**, or **Python Code**), applies a minimal scoped fix, verifies via **QA Agent strict check + `pytest -q`**, and opens one **Draft PR** per error on GitHub.
- **Traceable, non-oscillating fixes:** Every resolved ticket appends permanent regression assertions (`tests/regressions/auto_cases.json` and `rubric.json`) so fixing Error #2 never breaks Error #1.

### Non-Goals
- Auto-merging directly into `main` without human review (one-way door remains human-gated on GitHub).
- Real-time background retraining of foundation LLMs or ModernBERT weights (`Laya`).
- Cloud Run / managed cloud deployment (`CI` runs verification locally/GitHub Actions only).

### Anti-Goals (Failure Even If It Runs)
- **Batching multiple unrelated bugfixes into one PR:** Violates one-error-at-a-time isolation and makes GitHub review/rollback noisy.
- **Silent ChromaDB or `main` mutations:** Unverified writes to chunks or `main` code without a passing QA + pytest gate.
- **Re-auditing already-checked logs endlessly:** QA must track a cursor/audit ledger so tickets aren't duplicated.

---

## 3. Architectural Decisions (Defaults Chosen)

| Decision | Chosen Design (`My Call`) | Rationale |
| :--- | :--- | :--- |
| **Live Query Check** | **Option 2 (Chosen by User):** Keep `enable_self_healing=True` on `/api/query` as the **short-term live Jev guard** (~0.34s when Draft 1 passes; live rewrite only when Draft 1 fails), while logging `self_healing_applied` so Agent 2 + 3 still fix the root cause permanently. | Protects User #1 immediately against hallucinations while Agent 2 & Agent 3 eliminate repeated rewrites for future users. (Still configurable via `enable_self_healing=False` if max speed is ever needed.) |
| **Live Run Logging** | `run_agent_turn` continues writing `TaskTraceLog` (including full `observed_chunks`, tool inputs/outputs, `stage_timings`, tokens) to `logs/agent_runs.jsonl` with `qa_status="pending"`. | Gives the QA Agent complete observability without delaying the HTTP response. |
| **Git Integration Unit** | 1 `ErrorTicket` = 1 isolated git worktree + branch (`self-heal/<ticket_id>`) + 1 GitHub Draft PR. | Matches user preference ("debug step error by error then push to GitHub") and isolates blast radius. |
| **Knowledge / Hint Persistence** | Version-tracked JSON stores inside repo (`data/query_hints.json`, `data/chunk_enrichments.json`, `tests/regressions/auto_cases.json`, `data/qa_rubric.json`) + targeted ChromaDB sync helper run **after** PR merge; pre-merge worktree verification uses an isolated temp copy of `.chroma/` + read-time overlay. | `My Call`: `.chroma/` binary files are gitignored. Keeping chunk/hint specs as clean JSON lets PRs stay text-only and human-reviewable, while isolating `.chroma/` via `CHROMA_PERSIST_DIRECTORY` during worktree tests avoids mutating live data before approval. |
| **Execution Host vs. CI** | Agent 2 (`qa_agent.py`) & Agent 3 (`self_improve_agent.py`) run **locally** (where `logs/agent_runs.jsonl` & `.chroma/` live) and push verified Draft PRs to GitHub; `.github/workflows/ci-cd.yml` runs CI verification on every PR. | Aligns with local-only deployment + CI-only GitHub Actions workflow. (Optional `.github/workflows/continuous-self-heal.yml` is scoped to synthetic CI-safe probes or retired.) |
| **QA Verification Mode (`--strict`)** | `My Call` Hybrid Replay: fast deterministic assertions (SQL, sanitizer, hint/enrichment matching, rubric rules) + live `run_agent_turn` & Jev/Laya audit for `retrieval_miss`, `bad_chunk`, `hallucination`, and `planner_loop`. | Deterministic checks catch code/formatting regressions in `<1s`, while live replay proves the agent actually uses new hints/chunks end-to-end before opening a Draft PR. |
| **CI Regression Safety** | `My Call`: Each entry in `tests/regressions/auto_cases.json` stores lightweight inline `mock_chunks` / `expected_hint` fixtures alongside `query`, so GitHub Actions `pytest -q` runs all cases without `.chroma/` or PDFs. | Prevents Draft PRs from failing in GitHub Actions where `.chroma/` and `data/resources/*.pdf` do not exist, while local worktree verification tests against full `.chroma/`. |
| **Bug Triage Queue** | Persistent `logs/error_tickets.jsonl` (states: `OPEN` -> `IN_PROGRESS` -> `PR_OPEN` -> `VERIFIED_MERGED` / `NEEDS_HUMAN`). | Prevents re-picking failed or already-PR'd errors across runs. |

---

## 4. High-Level System Architecture

```mermaid
flowchart TB
    U["User Query (/api/query)"] --> A1["Agent 1: Live Query Agent\n(RAG + Hints/Chunks + ~0.34s Jev Short-Term Guard)"]
    A1 -->|"Protected Answer\n(~0.34s Jev check when clean; rescues Draft 1 if bad)"| U
    A1 -->|"Append trace (observed_chunks, self_healing_applied, tokens)"| LOG[("logs/agent_runs.jsonl")]

    subgraph OFFLINE["Out-of-Workflow Loop (Outside Live Process Time)"]
        direction TB
        A2["Agent 2: Independent QA Agent\n(scripts/qa_agent.py)"]
        LOG -->|"Read un-audited traces"| A2
        RUB[("data/qa_rubric.json\n+ data/catalog.csv")] <-->|"Check & append regression rules"| A2
        A2 -->|"Pass -> mark audited\nFail -> create 1 ticket per bug"| TKT[("logs/error_tickets.jsonl\n+ tests/regressions/auto_cases.json")]

        A3["Agent 3: Self-Improving Debugger Agent\n(scripts/self_improve_agent.py)"]
        TKT -->|"Pop next OPEN ErrorTicket"| A3
        A3 -->|"Diagnose layer & fix in git worktree"| WT["Isolated Worktree Branch\nself-heal/<ticket_id>"]
        WT -->|"Re-run failing case + batch suite"| GATE{"QA Agent --strict\n+ pytest -q PASS?"}
        GATE -->|"No (max 2 debug attempts)"| TKT
        GATE -->|"Yes"| GH["Push Branch & Open Draft PR\n(GitHub CLI / API)"]
    end

    GH -->|"Human Review & Merge"| MAIN["Updated Repo\n(Hints, Chunk Fixes, Prompts, Code)"]
    MAIN -->|"Reloaded on startup / sync"| A1
```

---

## 5. Detailed Component Specifications

### Component 1: Live Query Agent (Fast Execution Path)
- **Responsibilities:**
  - Accepts user query via `POST /api/query` (`src/api.py`).
  - Before calling `knowledge_retriever`, checks `data/query_hints.json` (fuzzy/normalized/embedding match against previously healed query patterns) and supplies learned rewrite hints or neighbor-expansion flags when a matching historical failure exists.
  - Queries ChromaDB (applying any committed chunk enrichments/overrides and skipping `quarantined=True` or query-scoped penalized chunks).
  - Writes a complete `TaskTraceLog` to `logs/agent_runs.jsonl`, including `observed_chunks` (exact retrieved `chunk_id` + text snippets) so the downstream QA Agent can audit faithfulness without re-running retrieval unless diagnosing a `retrieval_miss`.
- **Live Safety Rule (Option 2):** Default `enable_self_healing=True` on `POST /api/query` so **Jev** acts as a short-term live safety net (~0.34s when Draft 1 passes cleanly; rescues bad Draft 1 answers inline). Whenever `self_healing_applied=True` is logged, Agent 2 still opens a long-term ticket so future queries pass cleanly on Draft 1.

### Component 2: Independent QA Agent (`scripts/qa_agent.py`, modeled after `INCEIF` `dify-qa-evaluator`)
- **Mode:** Triggered after response completion (async background worker), via CLI, or on schedule (`/api/qa/run` or cron). Never edits prompts, Python code, or ChromaDB chunks. Picks up both failing traces (`status="fail"` / `< 0.80`) **and** rescued traces (`self_healing_applied=True`) where short-term live Jev had to intervene.
- **5 Verification Checks (adapted from INCEIF + DeepAgent invariants):**
  1. **Faithfulness Audit (Jev / Laya):** Verifies every factual claim in `final_answer` against logged `observed_chunks` (`score < 0.80` -> `hallucination` or `bad_chunk`).
  2. **Retrieval Sufficiency Check:** Flags empty observations or low rerank scores despite `knowledge_retriever` invocation (`retrieval_miss`).
  3. **Layout & Sanitizer Check:** Verifies valid Markdown table column counts, zero raw escaped pipes (`\|`), and zero leaked internal planning monologue.
  4. **Citation & Catalog Grounding:** Cross-checks `[document_name]` / `[chunk_id]` references and cited metadata against `data/catalog.csv`.
  5. **Living Feedback Rubric (`data/qa_rubric.json`):** Runs saved regex/semantic invariants captured from previous tickets (`add-rubric`) and appends new failing queries to `tests/regressions/auto_cases.json`.
- **Outputs:**
  - Appends audited run IDs to `logs/qa_audit_cursor.json`.
  - Appends structured `ErrorTicket` entries to `logs/error_tickets.jsonl`:
    ```json
    {
      "ticket_id": "err_20261219_001",
      "run_id": "run_...",
      "status": "OPEN",
      "category": "retrieval_miss | bad_chunk | hallucination | tool_error | planner_loop",
      "query": "...",
      "observed_chunk_ids": ["..."],
      "tool_calls": [...],
      "qa_findings": {"faithfulness": 0.50, "unsupported_claims": [...]},
      "created_at": "..."
    }
    ```
  - Supports `--strict` single-ticket verification mode (`qa_agent.py verify --ticket <id>` or `--query "..."`) so Agent 3 can use it as an acceptance gate before pushing to GitHub.

### Component 3: Self-Improving / Debugger Agent (`scripts/self_improve_agent.py`, modeled after `INCEIF` `jira-dify-debugger`)
- **Step-by-Step Workflow (1 Ticket -> 1 Verified Branch -> 1 Draft PR):**

```mermaid
sequenceDiagram
    participant Q as error_tickets.jsonl
    participant D as Debugger Agent
    participant W as Git Worktree (self-heal/err_id)
    participant QA as QA Agent (--strict)
    participant T as Pytest Gate
    participant GH as GitHub PR

    D->>Q: Claim oldest OPEN ticket (mark IN_PROGRESS)
    D->>D: Root-Cause Diagnosis across 4 Layers
    Note over D: 1. Query Hint? 2. Chunk Content? 3. Skill/Prompt? 4. Python Code?
    D->>W: Create clean git worktree from base branch
    D->>W: Apply targeted fix + add regression case
    D->>QA: Replay failing ticket query + rubric check
    QA-->>D: PASS / FAIL details
    D->>T: Run pytest -q (full + auto_cases regressions)
    T-->>D: Exit 0 / Non-zero
    alt Both QA & Pytest PASS
        D->>GH: git push origin self-heal/err_id + create Draft PR
        D->>Q: Mark PR_OPEN (record pr_url & commit SHA)
    else Verification Fails (after <=2 internal fix tries)
        D->>W: Discard worktree cleanly
        D->>Q: Mark NEEDS_HUMAN (attach diagnostic log)
    end
```

- **Fault-Layer Diagnosis & Remediation Matrix:**
  1. **Query-Layer Fix (`retrieval_miss` where target passages exist in Chroma under different wording):**
     - Generates & tests improved retrieval keywords against ChromaDB inside the worktree verification step; once proven to lift QA score `>= 0.80`, records the rule in `data/query_hints.json` (versioned text JSON committed to git).
  2. **Chunk-Layer Fix (`bad_chunk` or boundary cutoff in `src/skills/ingestion/chunker.py`):**
     - Diagnoses whether chunk split lost context or contains malformed extraction.
     - Records a declarative chunk patch / enrichment rule in `data/chunk_enrichments.json` (e.g., adding LLM-generated contextual prefix / `Doc2Query` summary or neighbor-expansion flag for that `document_name` + section, plus optional `quarantined_for_topics`), AND updates `chunker.py` if it's a systemic splitting bug.
     - *Worktree Verification (`My Call`):* `self_improve_agent.py` clones local `.chroma/` to an isolated worktree temp path (`CHROMA_PERSIST_DIRECTORY`), applies/re-indexes the enrichment inside that temp copy (plus `retriever_skill.py` read-time overlay), and runs `qa_agent.py verify --ticket <id>` (`--strict`) so host `.chroma/` is never mutated before PR merge. Post-merge startup runs an idempotent sync into live `.chroma/`.
  3. **Skill / Prompt Fix (`hallucination`, `planner_loop`, formatting violations):**
     - Scoped edit to `AGENT.md` or `src/skills/*/SKILL.md` (with `max_changed_lines <= 50` diff guard).
  4. **Code Fix (`tool_error`, SQL/sanitizer bugs):**
     - Scoped edit to `src/skills/catalog_skill.py`, `src/skills/retriever_skill.py`, or `src/utils/sanitizer.py` + unit regression test in `tests/`.

- **GitHub Safety Gate:**
  - Every PR opens with `draft=True` (reuse/extend helper pattern from `scripts/auto_heal_pr.py`).
  - Commit message and PR body include: Ticket ID, Failure Category, Fault Layer Diagnosed, Exact Files Changed, QA Replay Before/After Scores, and Pytest Output.
  - Strictly preserves existing `tests/regressions/auto_cases.json` entries (never deletes regressions).

---

## 6. Harness Engineering Across All 3 Agents (INCEIF Pattern)

Every agent shares a unified **3-Tier Harness Engineering** foundation (`memory/` + `logs/spec_cards/` + `scripts/run_all_gates.py`):

| Harness Tier | Mechanism | How Each Agent Uses It |
| :--- | :--- | :--- |
| **Tier 1: Persistent Shared Memory** (`memory/agent.md`, `memory/decisions.md`, `memory/progress.md`, `memory/ticket_index.md`) | Plain-text invariant rules & ticket state ledger tracked in git. | **Agent 1** enforces learned `decisions.md` constraints alongside `query_hints.json` & `chunk_enrichments.json`; **Agent 2** checks new runs against `decisions.md` + `qa_rubric.json`; **Agent 3** reads `decisions.md` before patching (preventing oscillation) and commits updated `decisions.md` + `progress.md` + `ticket_index.md` in each Draft PR. |
| **Tier 2: Condensed Spec Cards** (`logs/spec_cards/<ticket_id>.md`) | Compresses raw multi-KB JSONL traces & retrieved chunk dumps into <=45-line diagnostic cards (Input, Tool Flow, Observed Fault, Target Layer). | **Agent 2** generates one Spec Card per `ErrorTicket`; **Agent 3** diagnoses strictly from the ~45-line Spec Card + `decisions.md` instead of burning context tokens on raw logs. |
| **Tier 3: L1–L4 Automated Gates** (`scripts/run_all_gates.py`) | Four-layer verification pipeline before any push: **L1** Syntax/Schema & Diff Guard (`<=50` lines), **L2** Unit/Sanitizer/Hint Tests, **L3** QA `--strict` Replay + `pytest -q` (temp `.chroma/` copy), **L4** Regression & Rubric Integrity (`auto_cases.json` + `qa_rubric.json` never shrink). | **Agent 3** must pass 100% of L1–L4 in the isolated worktree before pushing `self-heal/<ticket_id>` and opening a Draft PR; **CI** re-runs L1, L2, and L4+fixture L3 on GitHub. |

---

## 7. Migration from Existing Files

| Existing File | Role in New Architecture | Change Needed Later (During Implementation) |
| :--- | :--- | :--- |
| `src/agent.py` | **Live Query Agent + Short-Term Jev Guard** | Keep `enable_self_healing=True` default for `/api/query`; ensure `observed_chunks` & `self_healing_applied` are always saved in `TaskTraceLog`; load `data/query_hints.json` pre-retrieval. |
| `src/skills/retriever_skill.py` | **Hybrid Retriever + Hints + Neighbor Expansion** | Support `query_hints.json` lookup, query-scoped chunk downranking, and optional adjacent-chunk expansion (`chunk_n-1`, `chunk_n+1`). |
| `src/utils/bug_miner.py` | **Shared Triage / Ticket Classification Helpers** | Refactor classification (`classify_trace_failure`) and regression exporter into reusable library imported by `qa_agent.py`. |
| `scripts/continuous_eval.py` | **Synthetic & Regression Probe Runner** | Triggered by **QA Agent** batch runs rather than running its own separate ad-hoc flow. |
| `scripts/auto_heal_pr.py` | **Superseded / Upgraded to `scripts/self_improve_agent.py`** | Replace fixed 1-file map with 4-layer diagnosis + QA `--strict` replay gate + `ErrorTicket` state machine (`OPEN` -> `PR_OPEN`). |
| `.github/workflows/ci-cd.yml` | **Remote Verification Gate on Draft PRs** | Unchanged CI role: automatically runs `pytest -q` on every pushed `self-heal/*` branch / Draft PR. |

---

## 8. Left to the Builder (Implementation Scope)

1. Exact JSON schemas and Pydantic models (`ErrorTicket`, `QueryHint`, `ChunkEnrichment`, `QaRubricRule`) in `src/utils/schemas.py`.
2. Scheduling / trigger mechanism for Agent 2 & Agent 3 (CLI commands, optional FastAPI background hook or `/api/qa/...` endpoints, plus optional Query Tracker UI tab badge showing `OPEN` / `PR_OPEN` tickets).
3. Idempotent sync helper that applies `data/chunk_enrichments.json` updates to local ChromaDB embeddings on startup or explicit CLI sync.
4. Integration tests mocking `Jev`, `LLM`, and `git`/`gh` worktree commands to verify the full `Log -> QA -> ErrorTicket -> Fix -> QA --strict + Pytest -> Draft PR` state machine.
