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
        regressions_path=str(tmp_path / "auto_cases.json"),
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
        regressions_path=str(tmp_path / "auto_cases.json"),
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
        regressions_path=str(tmp_path / "auto_cases.json"),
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
            "--regressions-path", str(tmp_path / "auto_cases.json"),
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


def test_audit_exports_regressions_with_mock_chunks_and_probes_flag(tmp_path):
    from scripts.qa_agent import audit_pending_traces

    log = tmp_path / "agent_runs.jsonl"
    tickets_path = tmp_path / "error_tickets.jsonl"
    cursor_path = tmp_path / "cursor.json"
    cards_dir = tmp_path / "cards"
    memory_dir = tmp_path / "mem"
    rubric_path = tmp_path / "qa_rubric.json"
    rubric_path.write_text("[]", encoding="utf-8")
    reg_path = tmp_path / "auto_cases.json"

    append_task_trace(
        TaskTraceLog(
            run_id="r_exp_1",
            timestamp=datetime.now(timezone.utc).isoformat(),
            query="Explain Sukuk ownership",
            faithfulness_score=0.40,
            status="fail",
            failure_category="bad_chunk",
            retrieved_chunk_ids=["c1"],
            observed_chunks=[{"chunk_id": f"c{i}", "chunk_content": f"Chunk {i}"} for i in range(6)],
        ),
        log_path=str(log),
    )

    with patch("scripts.qa_agent._run_continuous_probes", return_value={"total_probes": 1}) as spy_probes:
        res = audit_pending_traces(
            log_path=str(log),
            tickets_path=str(tickets_path),
            cursor_path=str(cursor_path),
            rubric_path=str(rubric_path),
            cards_dir=str(cards_dir),
            memory_dir=str(memory_dir),
            regressions_path=str(reg_path),
            include_probes=True,
            auto_export_regressions=True,
        )

    assert res["new_regressions_added"] == 1
    spy_probes.assert_called_once()
    assert spy_probes.call_args.kwargs.get("auto_export_regressions") is True
    exported = json.loads(reg_path.read_text(encoding="utf-8"))
    assert len(exported) == 1
    assert exported[0]["failure_category"] == "bad_chunk"
    assert len(exported[0]["mock_chunks"]) == 4


def test_verify_ticket_strict_checks_nl_tool_error_retrieval_replay_and_observed_chunks(tmp_path):
    from scripts.qa_agent import verify_ticket

    rubric_path = tmp_path / "qa_rubric.json"
    rubric_path.write_text("[]", encoding="utf-8")

    # 1. Natural-language tool_error (no "select ") with strict=True runs agent_runner
    nl_tool_ticket = ErrorTicket(
        ticket_id="err_nl_tool",
        run_id="r_nl_tool",
        category="tool_error",
        query="How many Waqf papers were published in 2020?",
    )
    res_nl_fail = verify_ticket(
        nl_tool_ticket,
        strict=True,
        rubric_path=str(rubric_path),
        agent_runner=lambda q: {
            "result": "Error executing SQL",
            "tool_calls": [{"tool": "catalog_query", "status": "error", "error": "no such column"}],
        },
    )
    assert res_nl_fail["passed"] is False
    assert "strict_agent_replay" in res_nl_fail["checks_run"]

    res_nl_pass = verify_ticket(
        nl_tool_ticket,
        strict=True,
        rubric_path=str(rubric_path),
        agent_runner=lambda q: {
            "result": "There are 2 Waqf papers in 2020.",
            "faithfulness_score": 0.95,
            "tool_calls": [{"tool": "catalog_query", "status": "ok"}],
        },
    )
    assert res_nl_pass["passed"] is True

    # 2. retrieval_miss with strict=True and agent_runner enforces end-to-end score >= 0.80
    ret_ticket = ErrorTicket(
        ticket_id="err_ret_e2e",
        run_id="r_ret_e2e",
        category="retrieval_miss",
        query="Sukuk Maqasid",
    )
    with patch("scripts.qa_agent.retrieve_knowledge_chunks", return_value=[{"chunk_id": "c1", "chunk_content": "Evidence"}]):
        res_ret_fail = verify_ticket(
            ret_ticket,
            strict=True,
            rubric_path=str(rubric_path),
            agent_runner=lambda q: {"result": "Unsupported claim.", "faithfulness_score": 0.50},
        )
        assert res_ret_fail["passed"] is False

        res_ret_pass = verify_ticket(
            ret_ticket,
            strict=True,
            rubric_path=str(rubric_path),
            agent_runner=lambda q: {"result": "Grounded Sukuk Maqasid answer.", "faithfulness_score": 0.90},
        )
        assert res_ret_pass["passed"] is True

    # 3. hallucination extracts observed_chunks from json_output and runs decision eval when score is None
    hal_ticket = ErrorTicket(
        ticket_id="err_hal_chunks",
        run_id="r_hal_chunks",
        category="hallucination",
        query="Explain Toolformer",
    )
    mock_jev = FaithfulnessResult(score=0.40, total_claims=2, supported_claims=0)
    with patch("scripts.qa_agent.evaluate_faithfulness_jev", return_value=mock_jev) as spy_jev:
        res_hal_eval = verify_ticket(
            hal_ticket,
            strict=True,
            rubric_path=str(rubric_path),
            agent_runner=lambda q: {
                "result": "Toolformer invents quantum APIs.",
                "faithfulness_score": None,
                "json_output": {
                    "observed_chunks": [{"chunk_id": "c1", "chunk_content": "Toolformer uses calculator API."}]
                },
            },
        )
    spy_jev.assert_called_once()
    assert res_hal_eval["passed"] is False


def test_live_agent_turn_extracts_observed_chunks_tool_errors_and_runs_jev(tmp_path, monkeypatch):
    from langchain_core.messages import AIMessage, ToolMessage
    from scripts.qa_agent import _run_live_agent_turn, verify_ticket
    from tests.mock_model import MockChatModel

    monkeypatch.setenv("DISABLE_TRACE_LOGGING", "1")
    rubric_path = tmp_path / "qa_rubric.json"
    rubric_path.write_text("[]", encoding="utf-8")

    # 1. Mock LangChain agent returning knowledge_retriever chunk + ungrounded AI reply
    rag_agent = MagicMock()
    rag_agent.invoke.return_value = {
        "messages": [
            ToolMessage(
                name="knowledge_retriever",
                tool_call_id="tc_rag_1",
                content=json.dumps([
                    {
                        "chunk_id": "ch_live_1",
                        "document_name": "IRP 5",
                        "chunk_content": "Sukuk requires underlying asset ownership.",
                    }
                ]),
            ),
            AIMessage(content="Sukuk guarantees fixed interest without any asset."),
        ]
    }
    monkeypatch.setattr("src.agent.get_default_model", lambda: MockChatModel(responses=["unused"]))
    monkeypatch.setattr("src.agent.create_deep_research_agent", lambda **_kw: rag_agent)

    live_payload = _run_live_agent_turn("What is Sukuk?")
    assert isinstance(live_payload, dict)
    assert live_payload["observed_chunks"]
    assert live_payload["observed_chunks"][0]["chunk_id"] == "ch_live_1"
    assert live_payload["tool_calls"][0]["tool"] == "knowledge_retriever"
    assert live_payload["faithfulness_score"] is None

    hal_ticket = ErrorTicket(
        ticket_id="err_live_hal",
        run_id="r_live_hal",
        category="hallucination",
        query="What is Sukuk?",
    )
    mock_jev = FaithfulnessResult(score=0.25, total_claims=2, supported_claims=0)
    with patch("scripts.qa_agent.evaluate_faithfulness_jev", return_value=mock_jev) as spy_jev:
        res_hal = verify_ticket(hal_ticket, strict=True, rubric_path=str(rubric_path))
    spy_jev.assert_called_once()
    assert res_hal["passed"] is False
    assert any("decision_eval_faithfulness_below_threshold" in f for f in res_hal["failures"])

    # 2. Mock LangChain agent returning a tool_error ToolMessage on NL query
    sql_err_agent = MagicMock()
    sql_err_agent.invoke.return_value = {
        "messages": [
            ToolMessage(
                name="catalog_query",
                tool_call_id="tc_sql_1",
                status="error",
                content="Error executing SQL: no such column bad_col",
            ),
            AIMessage(content="Unable to query the catalog."),
        ]
    }
    monkeypatch.setattr("src.agent.create_deep_research_agent", lambda **_kw: sql_err_agent)

    nl_tool_ticket = ErrorTicket(
        ticket_id="err_live_tool",
        run_id="r_live_tool",
        category="tool_error",
        query="How many Waqf papers were published?",
    )
    res_tool = verify_ticket(nl_tool_ticket, strict=True, rubric_path=str(rubric_path))
    assert res_tool["passed"] is False
    assert any("tool_error_persists" in f for f in res_tool["failures"])


def test_extract_observed_chunks_from_agent_response_refs_and_cursor_after_export(tmp_path):
    from scripts.qa_agent import _extract_observed_chunks, audit_pending_traces
    from src.utils.schemas import AgentResponse, ReferenceItem

    raw_resp = AgentResponse(
        result="Grounded reply.",
        references=[
            ReferenceItem(
                document_name="IRP 5",
                section="Section 2",
                chunk_id="ref_chunk_1",
            )
        ],
        json_output={"reference_count": 1},
    )
    extracted = _extract_observed_chunks(raw_resp)
    assert len(extracted) == 1
    assert extracted[0]["chunk_id"] == "ref_chunk_1"
    assert extracted[0]["document_name"] == "IRP 5"

    # Cursor must NOT advance if export_regression_cases raises
    log = tmp_path / "agent_runs.jsonl"
    cursor_path = tmp_path / "cursor.json"
    rubric_path = tmp_path / "qa_rubric.json"
    rubric_path.write_text("[]", encoding="utf-8")
    append_task_trace(
        TaskTraceLog(
            run_id="r_cursor_order",
            timestamp=datetime.now(timezone.utc).isoformat(),
            query="Explain Sukuk",
            faithfulness_score=0.40,
            status="fail",
            failure_category="hallucination",
        ),
        log_path=str(log),
    )

    with patch("scripts.qa_agent.export_regression_cases", side_effect=RuntimeError("disk full")):
        with pytest.raises(RuntimeError, match="disk full"):
            audit_pending_traces(
                log_path=str(log),
                tickets_path=str(tmp_path / "tickets.jsonl"),
                cursor_path=str(cursor_path),
                rubric_path=str(rubric_path),
                cards_dir=str(tmp_path / "cards"),
                memory_dir=str(tmp_path / "mem"),
                regressions_path=str(tmp_path / "auto_cases.json"),
                auto_export_regressions=True,
            )
    assert not cursor_path.exists()


def test_replay_preserves_full_chunks_catalog_metadata_and_greedy_budget(tmp_path, monkeypatch):
    from langchain_core.messages import AIMessage, ToolMessage
    from scripts.qa_agent import _run_live_agent_turn, verify_ticket
    from src.utils.rag_evaluator import _select_context_for_claims
    from src.utils.self_healing import extract_catalog_contexts, extract_observed_chunks
    from tests.mock_model import MockChatModel

    # 1. Greedy context packing preserves long chunk tails without slicing into equal fragments
    long_chunk = ("A" * 4000) + " Table 4 WebShop ReAct Score 66.6 SR 40.0"
    dup_chunks = [long_chunk, long_chunk] + [f"Short filler chunk {i} " + ("B" * 800) for i in range(6)]
    packed = _select_context_for_claims(["WebShop ReAct Score 66.6 SR 40.0"], dup_chunks, max_ctx_chars=20000)
    assert packed.count("Table 4 WebShop ReAct Score 66.6") == 1
    assert "66.6" in packed

    # 2. extract_observed_chunks deduplicates while keeping longest chunk_content; catalog extracted separately
    msgs = [
        ToolMessage(name="catalog_query", tool_call_id="cat1", content="title=ReAct | year=2023"),
        ToolMessage(name="knowledge_retriever", tool_call_id="kr1", content=json.dumps([
            {"chunk_id": "ch1", "document_name": "REACT", "chunk_content": "Short text"}
        ])),
        ToolMessage(name="knowledge_retriever", tool_call_id="kr2", content=json.dumps([
            {"chunk_id": "ch1", "document_name": "REACT", "chunk_content": long_chunk}
        ])),
    ]
    deduped = extract_observed_chunks(msgs)
    assert len(deduped) == 1
    assert "66.6" in deduped[0]["chunk_content"]
    cats = extract_catalog_contexts(msgs)
    assert len(cats) == 1 and "year=2023" in cats[0]

    # 3. _run_live_agent_turn + verify_ticket pass full >600-char chunk and catalog metadata to Jev
    replay_agent = MagicMock()
    replay_agent.invoke.return_value = {
        "messages": msgs + [AIMessage(content="ReAct achieved WebShop Score 66.6 in 2023.")],
    }
    monkeypatch.setattr("src.agent.get_default_model", lambda: MockChatModel(responses=["unused"]))
    monkeypatch.setattr("src.agent.create_deep_research_agent", lambda **_kw: replay_agent)

    live = _run_live_agent_turn("WebShop results")
    assert len(live["observed_chunks"][0]["chunk_content"]) > 600
    assert "66.6" in live["observed_chunks"][0]["chunk_content"]
    assert live["catalog_contexts"] and "year=2023" in live["catalog_contexts"][0]

    captured = {}

    def fake_jev(ans, contexts):
        captured["contexts"] = list(contexts)
        return FaithfulnessResult(score=1.0, total_claims=1, supported_claims=1)

    rubric_path = tmp_path / "rubric.json"
    rubric_path.write_text("[]", encoding="utf-8")
    ticket = ErrorTicket(ticket_id="err_full_1", run_id="r_full_1", category="hallucination", query="WebShop results")
    with patch("scripts.qa_agent.evaluate_faithfulness_jev", side_effect=fake_jev):
        res = verify_ticket(ticket, strict=True, rubric_path=str(rubric_path))
    assert res["passed"] is True
    assert any("66.6" in c for c in captured["contexts"])
    assert any("year=2023" in c for c in captured["contexts"])


def test_verify_ticket_uses_fast_synthesis_replay_over_cached_chroma_chunks(tmp_path, monkeypatch):
    from langchain_core.messages import AIMessage
    from scripts.qa_agent import verify_ticket
    from tests.mock_model import MockChatModel

    rubric_path = tmp_path / "rubric.json"
    rubric_path.write_text("[]", encoding="utf-8")
    cached_chunks = [
        {
            "chunk_id": "ICLR_2023_REACT_chunk_010",
            "document_name": "ICLR_2023_REACT",
            "header_path": "/EXPERIMENTS",
            "chunk_content": "On WebShop, ReAct achieves 66.6 score and 40.0% success rate.",
        }
    ]
    ticket = ErrorTicket(
        ticket_id="err_fast_syn",
        run_id="r_fast_syn",
        category="hallucination",
        query="What is ReAct's WebShop result?",
        observed_chunk_ids=["ICLR_2023_REACT_chunk_010"],
    )

    call_count = {"n": 0}

    class _CountingModel(MockChatModel):
        def invoke(self, messages, **kwargs):
            call_count["n"] += 1
            return AIMessage(
                content="ReAct achieves 66.6 score and 40.0% success rate on WebShop [ICLR_2023_REACT_chunk_010].",
                usage_metadata={"input_tokens": 900, "output_tokens": 35, "total_tokens": 935},
            )

    model = _CountingModel(responses=["unused"])
    monkeypatch.setattr("src.skills.retriever_skill.get_chunks_by_ids", lambda ids, query="": cached_chunks)
    monkeypatch.setattr("src.utils.models.get_default_model", lambda: model)
    # Must NOT invoke full multi-turn DeepAgent planner when cached observed_chunk_ids exist
    monkeypatch.setattr("src.agent.create_deep_research_agent", lambda **_kw: (_ for _ in ()).throw(AssertionError("full agent should be skipped")))

    mock_jev = FaithfulnessResult(score=1.0, total_claims=1, supported_claims=1)
    with patch("scripts.qa_agent.evaluate_faithfulness_jev", return_value=mock_jev):
        res = verify_ticket(ticket, strict=True, rubric_path=str(rubric_path), remediation_layer="prompt_rule")

    assert res["passed"] is True
    assert "fast_synthesis_replay" in res["checks_run"]
    assert res["replay_mode"] == "fast_synthesis"
    assert call_count["n"] == 1
    assert res["tokens"] == {"prompt_tokens": 900, "completion_tokens": 35, "total_tokens": 935}


def test_audit_surfaces_flagged_claims_and_leaked_snippet_in_spec_card(tmp_path):
    """Spec Card and qa_findings must expose exact Jev flagged claims and matched QA snippet."""
    from scripts.qa_agent import audit_pending_traces
    from src.utils.harness_memory import load_error_tickets
    from src.utils.schemas import TaskTraceLog

    log_path = tmp_path / "runs.jsonl"
    tickets_path = tmp_path / "tickets.jsonl"
    cursor_path = tmp_path / "cursor.json"
    cards_dir = tmp_path / "cards"
    mem_dir = tmp_path / "mem"
    reg_path = tmp_path / "auto.json"
    reg_path.write_text("[]", encoding="utf-8")
    catalog = tmp_path / "catalog.csv"
    catalog.write_text("Document Name,Title,Author,Year,Publisher,Type,URL\nD,T,A,2024,P,Paper,https://x.test/1\n", encoding="utf-8")
    rubric = tmp_path / "rubric.json"
    rubric.write_text("[]", encoding="utf-8")

    trace = TaskTraceLog(
        run_id="run_clues_1",
        timestamp="2026-12-20T00:00:00Z",
        query="Compare Pick 2",
        faithfulness_score=0.913,
        self_healing_applied=True,
        flagged_claims=[{"statement": "Act beats ReAct on Pick 2", "category": "direct_contradiction", "reason": "18%"}],
        final_answer="I have sufficient evidence to respond. ReAct 41.",
        observed_chunks=[{"chunk_id": "D_1", "document_name": "D", "chunk_content": "Pick 2 tied at 41."}],
    )
    log_path.write_text(trace.model_dump_json() + "\n", encoding="utf-8")

    res = audit_pending_traces(
        log_path=str(log_path),
        tickets_path=str(tickets_path),
        cursor_path=str(cursor_path),
        rubric_path=str(rubric),
        cards_dir=str(cards_dir),
        memory_dir=str(mem_dir),
        catalog_path=str(catalog),
        regressions_path=str(reg_path),
        auto_export_regressions=False,
    )
    assert res["tickets_created"] == 1
    saved_t = load_error_tickets(str(tickets_path))[0]
    assert saved_t.qa_findings["flagged_claims"][0]["statement"] == "Act beats ReAct on Pick 2"
    assert "I have sufficient" in saved_t.qa_findings["reason"]
    card_txt = (cards_dir / f"{saved_t.ticket_id}.md").read_text(encoding="utf-8")
    assert "## Flagged Claims & Clues" in card_txt
    assert "Act beats ReAct on Pick 2" in card_txt
    assert len(card_txt.splitlines()) <= 45


def test_infer_category_from_findings_accurate_labels():
    from scripts.qa_agent import _infer_category_from_findings

    assert _infer_category_from_findings(["high_latency=38034ms"]) == "latency"
    assert _infer_category_from_findings(["layout_table_pipe_mismatch: unclosed row"]) == "formatting"
    assert _infer_category_from_findings(["citation_url_mismatch: bad link"]) == "citation"
    assert _infer_category_from_findings(["retrieval_insufficient"]) == "retrieval_miss"
    assert _infer_category_from_findings(["high_latency=40000ms", "faithfulness_below_threshold: 0.65 < 0.80"]) == "hallucination"


def test_audit_real_bugs_only_skips_warnings_but_keeps_real_failures(tmp_path):
    from scripts.qa_agent import audit_pending_traces
    from src.utils.harness_memory import load_error_tickets
    from src.utils.schemas import TaskTraceLog

    log_path = tmp_path / "runs.jsonl"
    tickets_path = tmp_path / "tickets.jsonl"
    cursor_path = tmp_path / "cursor.json"
    cards_dir = tmp_path / "cards"
    mem_dir = tmp_path / "mem"
    reg_path = tmp_path / "auto.json"
    reg_path.write_text("[]", encoding="utf-8")
    catalog = tmp_path / "catalog.csv"
    catalog.write_text("Document Name,Title,Author,Year,Publisher,Type,URL\nD,T,A,2024,P,Paper,https://x.test/1\n", encoding="utf-8")
    rubric = tmp_path / "rubric.json"
    rubric.write_text("[]", encoding="utf-8")

    # Warning-only: self-healed with high faithfulness + slow run
    t_warn = TaskTraceLog(
        run_id="run_warn_1",
        timestamp="2026-12-24T00:00:00Z",
        query="Good rescued query",
        faithfulness_score=0.92,
        self_healing_applied=True,
        latency_ms=42000.0,
        status="pass",
        final_answer="Accurate answer.",
    )
    # Real failure: faithfulness below 0.80
    t_real = TaskTraceLog(
        run_id="run_real_1",
        timestamp="2026-12-24T00:01:00Z",
        query="Bad ungrounded query",
        faithfulness_score=0.62,
        self_healing_applied=False,
        status="fail",
        final_answer="Hallucinated claim.",
    )
    log_path.write_text(t_warn.model_dump_json() + "\n" + t_real.model_dump_json() + "\n", encoding="utf-8")

    res = audit_pending_traces(
        log_path=str(log_path),
        tickets_path=str(tickets_path),
        cursor_path=str(cursor_path),
        rubric_path=str(rubric),
        cards_dir=str(cards_dir),
        memory_dir=str(mem_dir),
        catalog_path=str(catalog),
        regressions_path=str(reg_path),
        auto_export_regressions=False,
        real_bugs_only=True,
    )
    assert res["audited_runs"] == 2
    assert res["tickets_created"] == 1
    saved = load_error_tickets(str(tickets_path))
    assert len(saved) == 1
    assert saved[0].run_id == "run_real_1"
