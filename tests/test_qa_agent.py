"""
tests/test_qa_agent.py
Tests for Independent QA Agent (scripts/qa_agent.py), Living Rubric, Spec Cards, and QA Pillars.
"""

from datetime import datetime, timezone
import json
import os
from unittest.mock import MagicMock, patch

import pytest

from src.utils.harness_memory import upsert_ticket_index
from src.utils.rag_evaluator import FaithfulnessResult
from src.utils.schemas import ErrorTicket, QaRubricRule, TaskTraceLog, ToolCallTrace
from src.utils.trace_logger import append_task_trace


def test_audit_pending_traces_advances_cursor_skips_corrupt_and_dedupes(tmp_path):
    from scripts.qa_agent import audit_pending_traces

    log = tmp_path / "agent_runs.jsonl"
    tickets_path = tmp_path / "error_tickets.jsonl"
    cursor_path = tmp_path / "cursor.json"
    cards_dir = tmp_path / "cards"
    memory_dir = tmp_path / "mem"
    rubric_path = tmp_path / "qa_rubric.json"
    rubric_path.write_text("[]", encoding="utf-8")

    # Pre-seed a corrupt cursor file to ensure graceful recovery
    cursor_path.write_text("{not valid json", encoding="utf-8")

    # Line 1: clean run
    append_task_trace(
        TaskTraceLog(
            run_id="run_clean_1",
            timestamp=datetime.now(timezone.utc).isoformat(),
            query="What is Sukuk?",
            faithfulness_score=0.95,
            status="pass",
            final_answer="Sukuk are Islamic financial certificates.",
        ),
        log_path=str(log),
    )
    # Line 2: corrupt JSON line
    with open(log, "a", encoding="utf-8") as f:
        f.write("{corrupt partial line\n")

    # Line 3 & Line 4: same query with self_healing_applied=True (rescued run)
    for rid in ("run_healed_1", "run_healed_2"):
        append_task_trace(
            TaskTraceLog(
                run_id=rid,
                timestamp=datetime.now(timezone.utc).isoformat(),
                query="  What external tools does Toolformer learn? ",
                faithfulness_score=0.90,
                self_healing_applied=True,
                status="pass",
                final_answer="Toolformer learns calculator and QA APIs.",
            ),
            log_path=str(log),
        )

    res1 = audit_pending_traces(
        log_path=str(log),
        tickets_path=str(tickets_path),
        cursor_path=str(cursor_path),
        rubric_path=str(rubric_path),
        cards_dir=str(cards_dir),
        memory_dir=str(memory_dir),
    )
    assert res1["audited_runs"] == 3
    assert res1["tickets_created"] == 1
    assert len(list(cards_dir.glob("*.md"))) == 1

    card_text = next(cards_dir.glob("*.md")).read_text(encoding="utf-8")
    assert len(card_text.splitlines()) <= 45
    assert "What external tools does Toolformer learn?" in card_text

    # Re-running without new traces should audit 0 runs and create 0 tickets
    res2 = audit_pending_traces(
        log_path=str(log),
        tickets_path=str(tickets_path),
        cursor_path=str(cursor_path),
        rubric_path=str(rubric_path),
        cards_dir=str(cards_dir),
        memory_dir=str(memory_dir),
    )
    assert res2["audited_runs"] == 0
    assert res2["tickets_created"] == 0


def test_audit_deduplicates_against_tickets_jsonl_and_memory_index(tmp_path):
    from scripts.qa_agent import audit_pending_traces

    log = tmp_path / "agent_runs.jsonl"
    tickets_path = tmp_path / "error_tickets.jsonl"
    cursor_path = tmp_path / "cursor.json"
    cards_dir = tmp_path / "cards"
    memory_dir = tmp_path / "mem"
    rubric_path = tmp_path / "qa_rubric.json"
    rubric_path.write_text("[]", encoding="utf-8")

    # Existing PR_OPEN ticket in tickets.jsonl (not in ticket_index.md)
    pr_open_ticket = ErrorTicket(
        ticket_id="err_existing_pr",
        run_id="r_old_1",
        status="PR_OPEN",
        category="retrieval_miss",
        query="Sukuk Maqasid",
        created_at=datetime.now(timezone.utc).isoformat(),
    )
    # Existing RESOLVED ticket in tickets.jsonl
    resolved_ticket = ErrorTicket(
        ticket_id="err_resolved",
        run_id="r_old_2",
        status="RESOLVED",
        category="tool_error",
        query="SELECT COUNT(*) FROM papers",
        created_at=datetime.now(timezone.utc).isoformat(),
    )
    with open(tickets_path, "w", encoding="utf-8") as f:
        f.write(json.dumps(pr_open_ticket.model_dump()) + "\n")
        f.write(json.dumps(resolved_ticket.model_dump()) + "\n")

    # Existing IN_PROGRESS ticket in memory/ticket_index.md
    upsert_ticket_index(
        ErrorTicket(
            ticket_id="err_in_prog",
            run_id="r_old_3",
            status="IN_PROGRESS",
            category="hallucination",
            query="Explain Reflexion",
            created_at=datetime.now(timezone.utc).isoformat(),
        ),
        memory_dir=str(memory_dir),
    )

    # Trace 1: matches PR_OPEN in tickets_path -> should be deduped
    append_task_trace(
        TaskTraceLog(
            run_id="r_new_1",
            timestamp=datetime.now(timezone.utc).isoformat(),
            query="sukuk maqasid",
            tool_calls=[ToolCallTrace(tool="knowledge_retriever", status="ok")],
            retrieved_chunk_ids=[],
            status="pass",
        ),
        log_path=str(log),
    )
    # Trace 2: matches IN_PROGRESS in memory_dir -> should be deduped
    append_task_trace(
        TaskTraceLog(
            run_id="r_new_2",
            timestamp=datetime.now(timezone.utc).isoformat(),
            query="Explain Reflexion",
            faithfulness_score=0.4,
            status="fail",
            failure_category="hallucination",
        ),
        log_path=str(log),
    )
    # Trace 3: matches RESOLVED ticket -> SHOULD open a new ticket
    append_task_trace(
        TaskTraceLog(
            run_id="r_new_3",
            timestamp=datetime.now(timezone.utc).isoformat(),
            query="SELECT COUNT(*) FROM papers",
            tool_calls=[ToolCallTrace(tool="catalog_query", status="error", error="no such table")],
            status="fail",
        ),
        log_path=str(log),
    )

    res = audit_pending_traces(
        log_path=str(log),
        tickets_path=str(tickets_path),
        cursor_path=str(cursor_path),
        rubric_path=str(rubric_path),
        cards_dir=str(cards_dir),
        memory_dir=str(memory_dir),
    )
    assert res["audited_runs"] == 3
    assert res["tickets_created"] == 1
    assert res["deduped_skipped"] == 2


def test_check_qa_pillars_covers_all_five_checks(monkeypatch):
    from scripts.qa_agent import check_qa_pillars

    catalog_titles = {"IRP 5", "Toolformer: Language Models Can Teach Themselves to Use Tools"}
    rules = [
        QaRubricRule(
            rule_id="no_apology",
            applies_to="all",
            check_type="regex_absent",
            pattern=r"As an AI language model",
            note="Do not emit boilerplate AI disclaimers",
        ),
        QaRubricRule(
            rule_id="require_disclaimer_tag",
            applies_to="toolformer",
            check_type="regex_present",
            pattern=r"\[ARXIV_TOOLFORMER\]",
            note="Must cite ARXIV_TOOLFORMER tag",
        ),
    ]

    # Trace triggering faithfulness, retrieval sufficiency, sanitizer (escaped pipe, table mismatch, monologue),
    # citation unknown reference, and both rubric rules
    bad_trace = TaskTraceLog(
        run_id="r_pillars",
        timestamp=datetime.now(timezone.utc).isoformat(),
        query="What does Toolformer do?",
        tool_calls=[ToolCallTrace(tool="knowledge_retriever", status="ok")],
        retrieved_chunk_ids=[],
        faithfulness_score=0.65,
        citation_verified=False,
        final_answer=(
            "Let me check the catalog first.\n"
            "As an AI language model, here is a table:\n"
            "| Paper | Finding |\n"
            "|---|---|\n"
            "| Foo \\| Bar | Baz | Extra |\n\n"
            "## References\n"
            "- [Nonexistent Paper 2099](https://example.com/fake)\n"
        ),
    )
    findings = check_qa_pillars(bad_trace, rules, catalog_titles, run_decision_eval=False)
    joined = "\n".join(findings).lower()
    assert "faithfulness" in joined
    assert "retrieval" in joined
    assert "pipe" in joined or "table" in joined
    assert "monologue" in joined or "let me" in joined
    assert "citation" in joined
    assert "no_apology" in joined
    assert "require_disclaimer_tag" in joined

    # Optional decision_eval path on observed_chunks
    jev_trace = TaskTraceLog(
        run_id="r_jev",
        timestamp=datetime.now(timezone.utc).isoformat(),
        query="Clean query",
        faithfulness_score=0.95,
        observed_chunks=[{"chunk_id": "c1", "document_name": "IRP 5", "chunk_content": "Sukuk evidence."}],
        final_answer="Sukuk uses asset-backed structures.\n\n## References\n- IRP 5\n",
    )
    mock_jev = FaithfulnessResult(score=0.50, total_claims=2, supported_claims=1)
    with patch("scripts.qa_agent.evaluate_faithfulness_jev", return_value=mock_jev) as spy_jev:
        jev_findings = check_qa_pillars(jev_trace, [], catalog_titles, run_decision_eval=True)
    spy_jev.assert_called_once()
    assert any("decision_eval" in f.lower() or "faithfulness" in f.lower() for f in jev_findings)

    # Clean trace produces zero findings
    clean_trace = TaskTraceLog(
        run_id="r_ok",
        timestamp=datetime.now(timezone.utc).isoformat(),
        query="Explain Sukuk",
        tool_calls=[ToolCallTrace(tool="knowledge_retriever", status="ok")],
        retrieved_chunk_ids=["irp5_chunk_001"],
        observed_chunks=[{"chunk_id": "irp5_chunk_001", "document_name": "IRP 5", "chunk_content": "Sukuk text"}],
        faithfulness_score=0.92,
        citation_verified=True,
        final_answer=(
            "Sukuk structures face alignment challenges.\n\n"
            "| Paper | Focus |\n"
            "|---|---|\n"
            "| IRP 5 | Sukuk |\n\n"
            "## References\n"
            "- IRP 5\n"
        ),
    )
    assert check_qa_pillars(clean_trace, rules, catalog_titles, run_decision_eval=False) == []


def test_verify_ticket_hybrid_deterministic_and_strict_replay(tmp_path):
    from scripts.qa_agent import verify_ticket

    rubric_path = tmp_path / "qa_rubric.json"
    rubric_path.write_text("[]", encoding="utf-8")

    # 1. Deterministic SQL check for tool_error
    sql_ticket = ErrorTicket(
        ticket_id="err_sql",
        run_id="r1",
        category="tool_error",
        query="SELECT COUNT(*) AS cnt FROM papers",
    )
    res_sql = verify_ticket(sql_ticket, strict=False, rubric_path=str(rubric_path))
    assert res_sql["passed"] is True

    # 2. Strict retrieval_miss sets CHROMA_PERSIST_DIRECTORY cleanly and checks retrieve_knowledge_chunks
    ret_ticket = ErrorTicket(
        ticket_id="err_ret",
        run_id="r2",
        category="retrieval_miss",
        query="Sukuk Maqasid",
    )
    chroma_tmp = str(tmp_path / "iso_chroma")
    observed_env = {}

    def fake_retrieve(q, top_k=4):
        observed_env["CHROMA_PERSIST_DIRECTORY"] = os.environ.get("CHROMA_PERSIST_DIRECTORY")
        return [{"chunk_id": "c1", "chunk_content": "Sukuk Maqasid evidence"}]

    with patch("scripts.qa_agent.retrieve_knowledge_chunks", side_effect=fake_retrieve):
        res_ret = verify_ticket(ret_ticket, strict=True, chroma_dir=chroma_tmp, rubric_path=str(rubric_path))
    assert res_ret["passed"] is True
    assert observed_env["CHROMA_PERSIST_DIRECTORY"] == chroma_tmp
    assert os.environ.get("CHROMA_PERSIST_DIRECTORY") != chroma_tmp

    # 3. Strict bad_chunk fails if quarantined chunk leaks
    bad_ticket = ErrorTicket(
        ticket_id="err_bad",
        run_id="r3",
        category="bad_chunk",
        query="Sukuk",
        observed_chunk_ids=["bad_1"],
    )
    with patch(
        "scripts.qa_agent.retrieve_knowledge_chunks",
        return_value=[{"chunk_id": "bad_1", "quarantined": True, "chunk_content": "bad"}],
    ):
        res_bad = verify_ticket(bad_ticket, strict=True, rubric_path=str(rubric_path))
    assert res_bad["passed"] is False

    # 4. Strict hallucination invokes agent_runner and validates output against QA pillars
    hal_ticket = ErrorTicket(
        ticket_id="err_hal",
        run_id="r4",
        category="hallucination",
        query="Explain Toolformer",
    )
    res_hal_fail = verify_ticket(
        hal_ticket,
        strict=True,
        rubric_path=str(rubric_path),
        agent_runner=lambda q: {"result": "Let me think about that.", "faithfulness_score": 0.95},
    )
    assert res_hal_fail["passed"] is False

    res_hal_pass = verify_ticket(
        hal_ticket,
        strict=True,
        rubric_path=str(rubric_path),
        agent_runner=lambda q: {"result": "Toolformer uses self-supervised API calls.", "faithfulness_score": 0.95},
    )
    assert res_hal_pass["passed"] is True


def test_verify_ticket_does_not_sanitize_query_and_runs_rubric_non_strict(tmp_path):
    from scripts.qa_agent import verify_ticket

    rubric_path = tmp_path / "qa_rubric.json"
    rubric_path.write_text(
        json.dumps([
            QaRubricRule(
                rule_id="no_todo_hallucination",
                applies_to="hallucination",
                check_type="regex_absent",
                pattern=r"TODO_BAD",
                note="No TODO_BAD markers in hallucination responses",
            ).model_dump()
        ]),
        encoding="utf-8",
    )

    # Legitimate user query starting with "Let me " must NOT fail sanitizer check
    query_ticket = ErrorTicket(
        ticket_id="err_query_let_me",
        run_id="r_q1",
        category="hallucination",
        query="Let me compare React and Reflexion | detail",
    )
    res_non_strict = verify_ticket(query_ticket, strict=False, rubric_path=str(rubric_path))
    assert res_non_strict["passed"] is True
    assert "deterministic_sanitizer_and_rubric" in res_non_strict["checks_run"]

    res_strict_clean = verify_ticket(
        query_ticket,
        strict=True,
        rubric_path=str(rubric_path),
        agent_runner=lambda q: {"result": "React interleaves reasoning and acting.", "faithfulness_score": 0.95},
    )
    assert res_strict_clean["passed"] is True

    # Non-strict / non-replay categories still validate draft final_answer & category-scoped rubric
    draft_bad_ticket = ErrorTicket(
        ticket_id="err_draft_rubric",
        run_id="r_q2",
        category="hallucination",
        query="Compare React and Reflexion",
        qa_findings={"final_answer": "Draft response TODO_BAD"},
    )
    res_draft_fail = verify_ticket(draft_bad_ticket, strict=False, rubric_path=str(rubric_path))
    assert res_draft_fail["passed"] is False
    assert any("no_todo_hallucination" in f for f in res_draft_fail["failures"])


def test_verify_ticket_bad_chunk_flags_unmitigated_observed_chunk_and_allows_overlays(tmp_path, monkeypatch):
    from scripts.qa_agent import verify_ticket

    rubric_path = tmp_path / "qa_rubric.json"
    rubric_path.write_text("[]", encoding="utf-8")
    enr_path = tmp_path / "chunk_enrichments.json"
    enr_path.write_text(
        json.dumps([
            {
                "chunk_id": "bad_1",
                "context_prefix": "[Scope: Appendix Only]",
                "expand_neighbors": False,
                "downrank_for_patterns": [],
            }
        ]),
        encoding="utf-8",
    )
    monkeypatch.setenv("CHUNK_ENRICHMENTS_PATH", str(enr_path))

    bad_ticket = ErrorTicket(
        ticket_id="err_bad_real",
        run_id="r_bad_real",
        category="bad_chunk",
        query="Sukuk",
        observed_chunk_ids=["bad_1"],
    )

    # Un-quarantined, non-downranked, un-enriched bad_1 returned -> MUST FAIL
    with patch(
        "scripts.qa_agent.retrieve_knowledge_chunks",
        return_value=[{"chunk_id": "bad_1", "chunk_content": "Unenriched raw bad chunk"}],
    ):
        res_unmitigated = verify_ticket(bad_ticket, strict=True, rubric_path=str(rubric_path))
    assert res_unmitigated["passed"] is False

    # Downranked via overlay_downranked=True -> MUST PASS
    with patch(
        "scripts.qa_agent.retrieve_knowledge_chunks",
        return_value=[{"chunk_id": "bad_1", "overlay_downranked": True, "chunk_content": "bad"}],
    ):
        res_downranked = verify_ticket(bad_ticket, strict=True, rubric_path=str(rubric_path))
    assert res_downranked["passed"] is True

    # Enriched via chunk_enrichments context_prefix -> MUST PASS
    with patch(
        "scripts.qa_agent.retrieve_knowledge_chunks",
        return_value=[{"chunk_id": "bad_1", "chunk_content": "[Scope: Appendix Only]\n\nbad"}],
    ):
        res_enriched = verify_ticket(bad_ticket, strict=True, rubric_path=str(rubric_path))
    assert res_enriched["passed"] is True


def test_verify_ticket_strict_replay_applies_category_scoped_rubric(tmp_path):
    from scripts.qa_agent import verify_ticket

    rubric_path = tmp_path / "qa_rubric.json"
    rubric_path.write_text(
        json.dumps([
            QaRubricRule(
                rule_id="planner_loop_forbid_phrase",
                applies_to="planner_loop",
                check_type="regex_absent",
                pattern=r"FORBIDDEN_LOOP_TOKEN",
                note="Category-scoped rule must run when ticket.category matches",
            ).model_dump()
        ]),
        encoding="utf-8",
    )

    loop_ticket = ErrorTicket(
        ticket_id="err_loop_cat",
        run_id="r_loop_cat",
        category="planner_loop",
        query="Explain Sukuk",
    )
    res = verify_ticket(
        loop_ticket,
        strict=True,
        rubric_path=str(rubric_path),
        agent_runner=lambda q: {
            "result": "Clean response except FORBIDDEN_LOOP_TOKEN here.",
            "faithfulness_score": 0.95,
            "loop_detected": False,
        },
    )
    assert res["passed"] is False
    assert any("planner_loop_forbid_phrase" in f for f in res["failures"])


def test_qa_agent_cli_subcommands(tmp_path):
    from scripts.qa_agent import main

    rubric_path = tmp_path / "qa_rubric.json"
    log_path = tmp_path / "agent_runs.jsonl"
    tickets_path = tmp_path / "error_tickets.jsonl"
    cursor_path = tmp_path / "cursor.json"
    cards_dir = tmp_path / "cards"
    memory_dir = tmp_path / "mem"

    # add-rubric subcommand
    rc = main([
        "add-rubric",
        "--pattern", r"TODO:",
        "--note", "No TODO placeholders in answers",
        "--rubric-path", str(rubric_path),
    ])
    assert rc == 0
    saved_rules = json.loads(rubric_path.read_text(encoding="utf-8"))
    assert len(saved_rules) == 1
    assert saved_rules[0]["pattern"] == "TODO:"

    # Append a trace violating the newly added rubric
    append_task_trace(
        TaskTraceLog(
            run_id="r_cli_1",
            timestamp=datetime.now(timezone.utc).isoformat(),
            query="SELECT COUNT(*) AS cnt FROM papers",
            faithfulness_score=0.95,
            status="pass",
            final_answer="TODO: finish query output",
        ),
        log_path=str(log_path),
    )

    # audit subcommand with --include-probes mocked
    with patch("scripts.qa_agent._run_continuous_probes", return_value={"total_probes": 1, "passed_probes": 1}) as spy_probes:
        rc_audit = main([
            "audit",
            "--include-probes",
            "--log-path", str(log_path),
            "--tickets-path", str(tickets_path),
            "--cursor-path", str(cursor_path),
            "--rubric-path", str(rubric_path),
            "--cards-dir", str(cards_dir),
            "--memory-dir", str(memory_dir),
        ])
    assert rc_audit == 0
    spy_probes.assert_called_once()

    created = [json.loads(ln) for ln in tickets_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    assert len(created) == 1
    tid = created[0]["ticket_id"]

    # verify subcommand (--no-strict to avoid live LLM call)
    rc_verify = main([
        "verify",
        "--ticket", tid,
        "--no-strict",
        "--tickets-path", str(tickets_path),
        "--rubric-path", str(rubric_path),
    ])
    assert rc_verify == 0
