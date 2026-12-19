# Decoupled QA & Step-by-Step Self-Improving Harness Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use `superpowers:subagent-driven-development` (recommended) or `superpowers:executing-plans` to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a 3-agent Harness Engineering architecture on top of `personal-deepagent` combining Option 2's short-term live Jev safety guard (~0.34s when clean) with an independent offline **QA Agent** and a step-by-step **Self-Improving Debugger Agent** that verifies fixes across L1–L4 gates and opens one GitHub Draft PR per ticket.

**Architecture:** **Agent 1** (`src/agent.py`, `src/skills/retriever_skill.py`) serves live `/api/query` with learned `data/query_hints.json`, `data/chunk_enrichments.json`, Tier-1 `memory/decisions.md` invariants, and live Jev self-healing while logging full `observed_chunks` and `final_answer` traces. **Agent 2** (`scripts/qa_agent.py`) audits pending runs offline into `ErrorTicket`s plus Tier-2 <=45-line condensed Spec Cards (`logs/spec_cards/`), updating `tests/regressions/auto_cases.json` and `data/qa_rubric.json`. **Agent 3** (`scripts/self_improve_agent.py`) picks one `OPEN` ticket at a time in an isolated git worktree (`self-heal/<ticket_id>`) + temp `.chroma/` clone, diagnoses across 4 layers (Query Hint, Chunk, Skill/Prompt, Code <=50 lines), passes Tier-3 L1–L4 gates (`scripts/run_all_gates.py`), updates `memory/`, and opens a Draft PR on GitHub.

**Tech Stack:** Python 3.11+, Pydantic v2, ChromaDB, Rank-BM25, FlashRank, Jev/Laya decision engine, LangChain/DeepAgents, FastAPI, Git worktrees / `gh` CLI, pytest, Windows PowerShell compatible.

**Spec:** [2026-12-19-decoupled-qa-self-improving-architecture-design.md](../specs/2026-12-19-decoupled-qa-self-improving-architecture-design.md)

## Global Constraints

- **Live `/api/query` default:** Keep `enable_self_healing=True` (Option 2 short-term Jev guard) and save `observed_chunks`, `final_answer`, and `self_healing_applied` on `TaskTraceLog`.
- **1 Error = 1 Branch = 1 Draft PR:** Branch `self-heal/<ticket_id>`, always `draft=True`, never auto-merge or push directly to `main`.
- **Max diff guard:** Python/Skill/Prompt patches authored by Agent 3 must not exceed `max_changed_lines=50`.
- **No host `.chroma/` mutation pre-merge:** Worktree chunk tests must copy/use an isolated temp path via `CHROMA_PERSIST_DIRECTORY`.
- **Cumulative regressions:** Never delete existing entries in `tests/regressions/auto_cases.json` or `data/qa_rubric.json`.
- **CI safety:** All tests in `tests/` must pass in GitHub Actions without binary `.chroma/` or PDFs under `data/resources/`.

## Review Focus

- Concurrent JSONL appends to `logs/agent_runs.jsonl` paired with corrupt or missing `logs/qa_audit_cursor.json` must skip malformed lines and recover cleanly without losing pending runs or re-auditing completed runs.
- Deduplication when `self_healing_applied=True` repeats for the same normalized `(query, category)` that already has an `OPEN` or `PR_OPEN` ticket in `logs/error_tickets.jsonl` / `memory/ticket_index.md`.
- Worktree Chroma isolation when local `.chroma/` does not exist (CI or fresh clone) must degrade cleanly to a fresh empty temp Chroma directory without crashing or creating `.chroma/` in live root.
- Worktree cleanup and ticket recovery (`NEEDS_HUMAN`) when verification fails after 2 retries must remove the temporary git worktree and release the `IN_PROGRESS` lock.
- Ambiguous, empty, or oversized (`> 50` lines) Agent 3 patches and malformed JSON overlays must fail L1 validation before modifying tracked files.

---

### Task 1: Shared Harness Engineering Memory (`memory/`) & Extended Trace/Ticket Schemas

**Files:**
- Create: `memory/agent.md`
- Create: `memory/decisions.md`
- Create: `memory/progress.md`
- Create: `memory/ticket_index.md`
- Create: `src/utils/harness_memory.py`
- Modify: `src/utils/schemas.py:61-91`
- Modify: `src/agent.py:210-335`
- Test: `tests/test_harness_memory.py`

**Interfaces:**
- Consumes: `TaskTraceLog` (`src/utils/schemas.py`), `run_agent_turn` / `_record_run_trace` (`src/agent.py`).
- Produces: Pydantic models `ErrorTicket`, `QueryHint`, `ChunkEnrichment`, `QaRubricRule` in `src/utils/schemas.py`; `TaskTraceLog.final_answer`, `TaskTraceLog.observed_chunks`; helpers `load_decisions(memory_dir)`, `append_decision(ticket_id, rule, memory_dir)`, `append_progress(entry, memory_dir)`, `get_open_ticket_keys(memory_dir)`, `upsert_ticket_index(ticket, memory_dir)`, `write_spec_card(ticket, raw_trace, cards_dir, max_lines=45)` in `src/utils/harness_memory.py`.

- [ ] **Step 1: Write failing tests for Harness Memory, Spec Card compression (`<=45` lines), and extended trace schemas**

```python
def test_harness_memory_decisions_and_ticket_index(tmp_path):
    from src.utils.harness_memory import append_decision, load_decisions, upsert_ticket_index, get_open_ticket_keys
    from src.utils.schemas import ErrorTicket
    append_decision("err_001", "Never drop document_filter during CRAG when score >= 0.4", memory_dir=str(tmp_path))
    assert "Never drop document_filter" in load_decisions(memory_dir=str(tmp_path))
    t = ErrorTicket(ticket_id="err_001", run_id="r1", status="OPEN", category="retrieval_miss", query="What tools?")
    upsert_ticket_index(t, memory_dir=str(tmp_path))
    assert ("what tools?", "retrieval_miss") in get_open_ticket_keys(memory_dir=str(tmp_path))

def test_write_spec_card_compresses_large_trace_under_45_lines(tmp_path):
    from src.utils.harness_memory import write_spec_card
    from src.utils.schemas import ErrorTicket, TaskTraceLog
    big_chunks = [{"chunk_id": f"c_{i}", "chunk_content": "X " * 500} for i in range(20)]
    trace = TaskTraceLog(run_id="r1", timestamp="2026-12-19T00:00:00Z", query="Long?", retrieved_chunk_ids=["c_0"], observed_chunks=big_chunks, final_answer="Answer " * 200)
    t = ErrorTicket(ticket_id="err_002", run_id="r1", status="OPEN", category="bad_chunk", query="Long?")
    card_path = write_spec_card(t, trace, cards_dir=str(tmp_path), max_lines=45)
    lines = open(card_path, encoding="utf-8").read().splitlines()
    assert 5 <= len(lines) <= 45
    assert "err_002" in "\n".join(lines)

def test_task_trace_log_captures_final_answer_and_observed_chunks(monkeypatch, tmp_path):
    from unittest.mock import MagicMock
    from langchain_core.messages import AIMessage, ToolMessage
    from src.agent import run_agent_turn
    from src.utils.trace_logger import read_task_traces
    monkeypatch.delenv("DISABLE_TRACE_LOGGING", raising=False)
    mock_agent = MagicMock()
    mock_agent.invoke.return_value = {"messages": [ToolMessage(name="knowledge_retriever", tool_call_id="c1", content='[{"document_name": "PaperA", "chunk_id": "ch1", "chunk_content": "Evidence"}]'), AIMessage(content="Grounded reply.")]}
    log_path = str(tmp_path / "runs.jsonl")
    resp = run_agent_turn("Test query?", agent=mock_agent, enable_self_healing=False, trace_log_path=log_path)
    saved = read_task_traces(log_path=log_path)
    assert saved[-1].final_answer and "Grounded reply." in saved[-1].final_answer
    assert saved[-1].observed_chunks and saved[-1].observed_chunks[0]["chunk_id"] == "ch1"
    assert resp.trace_id == saved[-1].run_id
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `.venv\Scripts\python.exe -m pytest tests/test_harness_memory.py -v`  
Expected: FAIL with `ModuleNotFoundError: No module named 'src.utils.harness_memory'`

- [ ] **Step 3: Add `ErrorTicket`, `QueryHint`, `ChunkEnrichment`, `QaRubricRule` and extend `TaskTraceLog` in `src/utils/schemas.py`**

Add optional `output_preview: Optional[str] = None` to `ToolCallTrace`; optional `final_answer: Optional[str] = None`, `observed_chunks: List[Dict[str, Any]] = Field(default_factory=list)`, and `qa_audited: bool = False` to `TaskTraceLog`. Define the 4 new models with strict defaults so old JSONL traces still parse cleanly.

- [ ] **Step 4: Implement `src/utils/harness_memory.py` and seed `memory/{agent,decisions,progress,ticket_index}.md`**

Implement `load_decisions`, `append_decision` (deduplicated), `append_progress`, `upsert_ticket_index` (markdown table / JSON block updater keeping active keys queryable via `get_open_ticket_keys`), and `write_spec_card(..., max_lines=45)` extracting query, status/category, tool summary, chunk IDs + truncated evidence, and QA reason into <=45 lines.

- [ ] **Step 5: Persist `final_answer`, truncated `observed_chunks`, and active harness rules into `TaskTraceLog` in `src/agent.py`**

In `_record_run_trace` / `run_agent_turn`, serialize sanitized `final_answer` (up to 4000 chars) and `observed_chunks` (`chunk_id`, `document_name`, `header_path`, `chunk_content[:600]`, `rerank_score`) onto `TaskTraceLog`. Inject active invariants from `load_decisions()` (concise <=1500 chars) into `create_deep_research_agent` instructions when cached/built.

- [ ] **Step 6: Run tests to verify pass and commit**

Run: `.venv\Scripts\python.exe -m pytest tests/test_harness_memory.py tests/test_query_tracker.py -v`  
Expected: PASS  
```powershell
git add memory/ src/utils/schemas.py src/utils/harness_memory.py src/agent.py tests/test_harness_memory.py
git commit -m "feat: add shared 3-tier harness memory and extended trace schemas"
```

---

### Task 2: Query Hints, Chunk Enrichments Overlay & Chroma Sync (`src/skills/retriever_skill.py`, `src/utils/kb_sync.py`)

**Files:**
- Create: `data/query_hints.json`
- Create: `data/chunk_enrichments.json`
- Create: `src/utils/kb_sync.py`
- Modify: `src/skills/retriever_skill.py:208-431`
- Modify: `src/skills/ingestion/chunker.py:10-141`
- Test: `tests/test_kb_overlays.py`

**Interfaces:**
- Consumes: `QueryHint`, `ChunkEnrichment` (`src/utils/schemas.py`).
- Produces: `resolve_query_hint(query: str, hints_path: Optional[str] = None) -> Optional[QueryHint]`, `apply_chunk_overlays(candidates: List[Dict[str, Any]], query: str, enrichments_path: Optional[str] = None, collection: Any = None) -> List[Dict[str, Any]]`, `sync_enrichments_to_chroma(enrichments_path: str, chroma_client: Any = None) -> int` (`src/utils/kb_sync.py`); hooks inside `retrieve_knowledge_chunks(...)` (`src/skills/retriever_skill.py`); `overlap_paragraphs: int = 1` option in `chunk_markdown(...)` (`src/skills/ingestion/chunker.py`).

- [ ] **Step 1: Write failing tests for query hints, chunk enrichment overlay, neighbor expansion, topic suppression, and chunk overlap**

```python
def test_resolve_query_hint_matches_normalized_pattern(tmp_path):
    from src.utils.kb_sync import resolve_query_hint
    hints_file = tmp_path / "query_hints.json"
    hints_file.write_text('[{"hint_id": "h1", "pattern": "toolformer external tools", "rewritten_query": "Toolformer APIs calculator QA Wikipedia translator", "ticket_id": "err_1"}]')
    hit = resolve_query_hint("What external tools does Toolformer learn?", hints_path=str(hints_file))
    assert hit is not None and "calculator" in hit.rewritten_query

def test_apply_chunk_overlays_enriches_prefix_and_blocks_topic_scoped_chunk(tmp_path):
    from src.utils.kb_sync import apply_chunk_overlays
    enr_file = tmp_path / "chunk_enrichments.json"
    enr_file.write_text('[{"chunk_id": "c_good", "context_prefix": "[Summary: Lists 5 APIs]", "expand_neighbors": false}, {"chunk_id": "c_bad", "downrank_for_patterns": ["toolformer"]}]')
    cands = [{"chunk_id": "c_bad", "chunk_content": "noisy", "rerank_score": 0.9}, {"chunk_id": "c_good", "chunk_content": "body", "rerank_score": 0.6}]
    out = apply_chunk_overlays(cands, "What is Toolformer?", enrichments_path=str(enr_file))
    assert [c["chunk_id"] for c in out] == ["c_good", "c_bad"]
    assert out[0]["chunk_content"].startswith("[Summary: Lists 5 APIs]")

def test_chunk_markdown_preserves_paragraph_overlap_on_long_sections():
    from src.skills.ingestion.chunker import chunk_markdown
    from src.skills.ingestion.schemas import DocumentMetadata
    md = "## Methods\n\n" + "\n\n".join(f"Paragraph {i} " + ("word " * 120) for i in range(4))
    chunks = chunk_markdown(md, DocumentMetadata(document_name="D1", title="T1"), max_words=280, overlap_paragraphs=1)
    assert len(chunks) >= 2
    assert "Paragraph 1" in chunks[0].chunk_content and "Paragraph 1" in chunks[1].chunk_content
```

- [ ] **Step 2: Run tests to verify failure**

Run: `.venv\Scripts\python.exe -m pytest tests/test_kb_overlays.py -v`  
Expected: FAIL (`ModuleNotFoundError: No module named 'src.utils.kb_sync'`)

- [ ] **Step 3: Initialize empty `data/query_hints.json` (`[]`) and `data/chunk_enrichments.json` (`[]`) and implement `src/utils/kb_sync.py`**

Implement `resolve_query_hint` (token-Jaccard >= 0.45 / substring fallback over saved hints), `apply_chunk_overlays` (prepends `context_prefix`, optional neighbor lookup in Chroma by adjacent chunk ID `chunk_N-1`/`chunk_N+1`, and pushes `downrank_for_patterns` matches behind clean chunks), and idempotent `sync_enrichments_to_chroma`.

- [ ] **Step 4: Hook overlays into `retrieve_knowledge_chunks` in `src/skills/retriever_skill.py` and add `overlap_paragraphs: int = 1` in `src/skills/ingestion/chunker.py`**

In `retrieve_knowledge_chunks`, resolve matching `QueryHint` (appending/augmenting search terms in `_stage1_hybrid_candidates` while respecting `document_filter`) and apply `apply_chunk_overlays` before returning final `ranked` chunks. In `chunk_markdown`, keep backward-compatible default overlap (`overlap_paragraphs: int = 1`).

- [ ] **Step 5: Run tests to verify pass and commit**

Run: `.venv\Scripts\python.exe -m pytest tests/test_kb_overlays.py tests/test_retriever.py tests/test_ingestion_parser.py -v`  
Expected: PASS  
```powershell
git add data/query_hints.json data/chunk_enrichments.json src/utils/kb_sync.py src/skills/retriever_skill.py src/skills/ingestion/chunker.py tests/test_kb_overlays.py
git commit -m "feat: add query hints, chunk enrichment overlays, and paragraph overlap"
```

---

### Task 3: Independent QA Agent (`scripts/qa_agent.py`), Living Rubric & CI-Safe Regressions

**Files:**
- Create: `scripts/qa_agent.py`
- Create: `data/qa_rubric.json`
- Modify: `src/utils/bug_miner.py:49-205`
- Modify: `tests/test_regressions.py:20-66`
- Test: `tests/test_qa_agent.py`

**Interfaces:**
- Consumes: `TaskTraceLog`, `ErrorTicket`, `QaRubricRule` (`src/utils/schemas.py`), `classify_trace_failure` (`src/utils/bug_miner.py`), `write_spec_card`, `get_open_ticket_keys`, `upsert_ticket_index` (`src/utils/harness_memory.py`), `evaluate_faithfulness_jev` (`src/utils/rag_evaluator.py`).
- Produces: `audit_pending_traces(log_path=None, tickets_path="logs/error_tickets.jsonl", cursor_path="logs/qa_audit_cursor.json", rubric_path="data/qa_rubric.json", cards_dir="logs/spec_cards", memory_dir="memory") -> Dict[str, Any]`, `check_qa_pillars(trace, rubric_rules, catalog_titles) -> List[str]`, `verify_ticket(ticket: ErrorTicket, strict: bool = True, chroma_dir: Optional[str] = None, ...) -> Dict[str, Any]` (`scripts/qa_agent.py`); updated `verify_regression_case(case)` supporting `mock_chunks` & `expected_hint` (`tests/test_regressions.py`).

- [ ] **Step 1: Write failing tests covering cursor handling, corrupt/concurrent JSONL lines, duplicate ticket prevention when `self_healing_applied=True`, 5 QA pillars, Spec Card creation, and CI-safe regressions**

```python
def test_audit_pending_traces_advances_cursor_skips_corrupt_and_dedupes(tmp_path):
    from scripts.qa_agent import audit_pending_traces
    log = tmp_path / "agent_runs.jsonl"
    # Line 1: clean run; Line 2: corrupt JSON; Line 3 & Line 4: same query with self_healing_applied=True
    ...
    res1 = audit_pending_traces(log_path=str(log), tickets_path=str(tmp_path / "tickets.jsonl"), cursor_path=str(tmp_path / "cursor.json"), cards_dir=str(tmp_path / "cards"), memory_dir=str(tmp_path / "mem"))
    assert res1["audited_runs"] == 3 and res1["tickets_created"] == 1
    assert len(list((tmp_path / "cards").glob("*.md"))) == 1
    res2 = audit_pending_traces(log_path=str(log), ...)
    assert res2["audited_runs"] == 0  # cursor prevents re-auditing

def test_verify_regression_case_uses_mock_fixture_when_chroma_absent(tmp_path, monkeypatch):
    from tests.test_regressions import verify_regression_case
    case = {
        "trace_id": "t1", "failure_category": "retrieval_miss",
        "query": "What external tools does Toolformer learn?",
        "expected_hint": "calculator",
        "mock_chunks": [{"chunk_id": "c1", "chunk_content": "Toolformer uses calculator API"}]
    }
    monkeypatch.setenv("CI", "true")
    verify_regression_case(case)
```

- [ ] **Step 2: Run tests to verify failure**

Run: `.venv\Scripts\python.exe -m pytest tests/test_qa_agent.py -v`  
Expected: FAIL (`ModuleNotFoundError: No module named 'scripts.qa_agent'`)

- [ ] **Step 3: Initialize `data/qa_rubric.json` (`[]`) and extend `src/utils/bug_miner.py` classification to optionally flag `self_healing_applied=True` traces cleanly**

Keep existing behavior in `bug_miner.py` intact while exposing deterministic rubric/citation check helpers cleanly.

- [ ] **Step 4: Implement `scripts/qa_agent.py` (CLI + importable API: `audit`, `verify --ticket <id> --strict`, `add-rubric`, `--include-probes`)**

Implement cursor persistence (`logs/qa_audit_cursor.json`, tolerating corrupt JSON cleanly), 5 QA checks (faithfulness Jev/Laya against `observed_chunks`, retrieval sufficiency, sanitizer/table/monologue lint, `data/catalog.csv` citation check, `qa_rubric.json` rules), optional `--include-probes` calling `scripts.continuous_eval.run_continuous_eval`, deduplication via `get_open_ticket_keys(memory_dir)`, Tier-2 `write_spec_card`, and `verify_ticket(..., strict=True)` (deterministic checks + live replay when category requires retrieval/LLM check).

- [ ] **Step 5: Update `tests/test_regressions.py` for CI-safe `mock_chunks` / `expected_hint` execution when `CI` is set or `.chroma/` is missing**

- [ ] **Step 6: Run tests to verify pass and commit**

Run: `.venv\Scripts\python.exe -m pytest tests/test_qa_agent.py tests/test_regressions.py -v`  
Expected: PASS  
```powershell
git add data/qa_rubric.json scripts/qa_agent.py src/utils/bug_miner.py tests/test_regressions.py tests/test_qa_agent.py
git commit -m "feat: add independent QA agent with spec cards, rubric, and CI-safe regressions"
```

---

### Task 4: Step-by-Step Self-Improving Debugger Agent & Tier-3 L1–L4 Gate to GitHub Draft PR

**Files:**
- Create: `scripts/run_all_gates.py`
- Create: `scripts/self_improve_agent.py`
- Modify: `.github/workflows/continuous-self-heal.yml`
- Test: `tests/test_self_improve_agent.py`

**Interfaces:**
- Consumes: `ErrorTicket` (`logs/error_tickets.jsonl`), condensed Spec Card (`logs/spec_cards/<ticket_id>.md`), `load_decisions` / `append_decision` / `append_progress` / `upsert_ticket_index` (`src/utils/harness_memory.py`), `verify_ticket` (`scripts/qa_agent.py`), `validate_patch_scope` (`scripts/auto_heal_pr.py` or extracted helper).
- Produces: `run_all_gates(repo_dir: str, ticket: Optional[ErrorTicket] = None, max_changed_lines: int = 50, temp_chroma_dir: Optional[str] = None) -> Dict[str, Any]` (`scripts/run_all_gates.py`); `process_next_ticket(tickets_path="logs/error_tickets.jsonl", dry_run=False, create_pr=False, ...) -> Dict[str, Any]`, `diagnose_fault_layer(spec_card_text, ticket, decisions_text) -> str`, `clone_chroma_for_worktree(src_chroma: str, dst_chroma: str) -> str` (`scripts/self_improve_agent.py`).

- [ ] **Step 1: Write failing tests for L1–L4 gates, empty/missing `.chroma/` handling, oversized patch rejection (`>50` lines), `NEEDS_HUMAN` + worktree cleanup on 2nd failure, and `PR_OPEN` happy path**

```python
def test_clone_chroma_handles_missing_source_gracefully(tmp_path):
    from scripts.self_improve_agent import clone_chroma_for_worktree
    dst = clone_chroma_for_worktree(str(tmp_path / "missing_chroma"), str(tmp_path / "worktree_chroma"))
    assert os.path.isdir(dst)

def test_gates_reject_oversized_diff_and_cleanup_worktree_marks_needs_human(tmp_path, monkeypatch):
    from scripts.self_improve_agent import process_next_ticket
    from scripts.run_all_gates import run_all_gates
    assert run_all_gates is not None
    # Seed 1 OPEN ticket; mock run_all_gates to return {"passed": False, "reason": "diff > 50 lines"}
    res = process_next_ticket(tickets_path=str(tmp_path / "tickets.jsonl"), dry_run=False, create_pr=False)
    assert res["final_status"] == "NEEDS_HUMAN"
    assert res["worktree_cleaned"] is True

def test_process_next_ticket_opens_draft_pr_and_updates_harness_memory(tmp_path, monkeypatch):
    from scripts.self_improve_agent import process_next_ticket
    # Seed 1 OPEN ticket; mock passing L1-L4 gates + dry git/gh calls
    res = process_next_ticket(tickets_path=str(tmp_path / "tickets.jsonl"), dry_run=False, create_pr=True)
    assert res["final_status"] == "PR_OPEN"
    assert "pr_url" in res and res["memory_updated"] is True
```

- [ ] **Step 2: Run tests to verify failure**

Run: `.venv\Scripts\python.exe -m pytest tests/test_self_improve_agent.py -v`  
Expected: FAIL (`ModuleNotFoundError: No module named 'scripts.self_improve_agent'`)

- [ ] **Step 3: Implement `scripts/run_all_gates.py` (L1–L4 Tier-3 Verification)**

Implement:
- **L1**: Valid JSON (`query_hints.json`, `chunk_enrichments.json`, `qa_rubric.json`, `auto_cases.json`), Python AST syntax + JS `--check` (if template edited), git diff `<= max_changed_lines` (`50`).
- **L2**: Targeted unit/sanitizer/hint tests (`pytest tests/test_kb_overlays.py tests/test_qa_agent.py tests/test_regressions.py -q`).
- **L3**: Single-ticket `verify_ticket(ticket, strict=True, chroma_dir=temp_chroma_dir)` + full `pytest -q` in isolated `CHROMA_PERSIST_DIRECTORY`.
- **L4**: Non-shrinking invariant check comparing `auto_cases.json` and `qa_rubric.json` counts against `HEAD`.

- [ ] **Step 4: Implement `scripts/self_improve_agent.py` (Claim 1 ticket -> 4-layer diagnose/fix -> worktree + temp `.chroma/` -> L1–L4 -> Draft PR)**

Implement atomic lock transition (`OPEN` -> `IN_PROGRESS`), fault-layer diagnosis from Tier-2 Spec Card + `decisions.md`, layer-specific remediation generators (JSON hint, JSON chunk enrichment + `sync_enrichments_to_chroma` inside temp `.chroma/`, scoped `AGENT.md` / `SKILL.md`, scoped `.py`), <=2 repair attempts inside `try ... finally` worktree cleanup, `memory/{decisions,progress,ticket_index}.md` update inside the PR commit, `PR_OPEN` with Draft PR URL or `NEEDS_HUMAN` on failure.

- [ ] **Step 5: Update `.github/workflows/continuous-self-heal.yml` to run CI-safe `run_all_gates.py` L1+L2+L4 verification on PRs/manual dispatch without expecting local `.chroma/` or `logs/agent_runs.jsonl`**

- [ ] **Step 6: Run tests to verify pass and commit**

Run: `.venv\Scripts\python.exe -m pytest tests/test_self_improve_agent.py tests/test_auto_heal_pr.py -v`  
Expected: PASS  
```powershell
git add scripts/run_all_gates.py scripts/self_improve_agent.py .github/workflows/continuous-self-heal.yml tests/test_self_improve_agent.py
git commit -m "feat: add step-by-step self-improving agent with L1-L4 gates and Draft PR flow"
```

---

### Task 5: FastAPI Harness Control Endpoints & Query Tracker Harness Badges

**Files:**
- Modify: `src/api.py:235-344`
- Modify: `src/templates/viewer.html` (Query Tracker KPI header & panel)
- Test: `tests/test_api.py`

**Interfaces:**
- Consumes: `audit_pending_traces` (`scripts/qa_agent.py`), `load_decisions` (`src/utils/harness_memory.py`), `logs/error_tickets.jsonl`, `data/query_hints.json`, `data/chunk_enrichments.json`.
- Produces: `GET /api/harness/status` returning `{open_tickets, pr_open_tickets, needs_human_tickets, query_hints_count, chunk_enrichments_count, decisions_count}`, `POST /api/qa/run` triggering non-blocking / synchronous `audit_pending_traces` and returning audit counts.

- [ ] **Step 1: Write failing API tests for `/api/harness/status` and `/api/qa/run`**

```python
def test_harness_status_and_qa_run_endpoints(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient
    from src.api import app
    client = TestClient(app)
    r = client.get("/api/harness/status")
    assert r.status_code == 200
    body = r.json()
    assert {"open_tickets", "pr_open_tickets", "query_hints_count", "chunk_enrichments_count"}.issubset(body.keys())
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv\Scripts\python.exe -m pytest tests/test_api.py::test_harness_status_and_qa_run_endpoints -v`  
Expected: FAIL (`404 Not Found`)

- [ ] **Step 3: Add `GET /api/harness/status` and `POST /api/qa/run` to `src/api.py` and render compact Harness KPI pills + "Run QA Audit" button inside Query Tracker in `src/templates/viewer.html`**

- [ ] **Step 4: Verify full checks (`node --check` on `viewer.html`, `qa_arena_smoke.py`, and full `pytest -q`) and commit**

Run:
1. `node --check` on `src/templates/viewer.html` inline JS -> Exit 0
2. `$env:DISABLE_LOCAL_LAYA='1'; .venv\Scripts\python.exe -m pytest -q` -> Exit 0 (zero failures)
3. `.venv\Scripts\python.exe .agents/skills/live-arena-qa/scripts/qa_arena_smoke.py` -> `[QA] All checks passed.`
```powershell
git add src/api.py src/templates/viewer.html tests/test_api.py
git commit -m "feat: expose harness status API and Query Tracker QA audit controls"
```
