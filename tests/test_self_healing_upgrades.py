"""
tests/test_self_healing_upgrades.py
Unit and integration tests for all self-healing upgrades:
- Decision engine telemetry & cooldown recovery
- Full-claim batched faithfulness auditing (>6 claims)
- Corrective RAG (CRAG) query reformulation & quarantined chunk filtering
- DuckDB SQL auto-healing & SkillRegistry error hints
- Multi-attempt CRAG healing escalation & tool loop detection
- TaskTraceLog JSONL + DuckDB query, BugMiner classification/quarantine/regression export, & continuous_eval
"""

from datetime import datetime, timezone
import json
from unittest.mock import MagicMock, patch
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage, ToolMessage

from scripts.continuous_eval import run_continuous_eval
from src.agent import run_agent_turn
from src.skills.catalog_skill import catalog_tool
from src.skills.registry import SkillRegistry
from src.skills.retriever_skill import _reformulate_query_for_crag, retrieve_knowledge_chunks
from src.utils.bug_miner import run_bug_miner
from src.utils.decision_engine import (
    execute_decision,
    get_decision_telemetry,
    reset_decision_telemetry,
    reset_laya_state,
)
from src.utils.rag_evaluator import ClaimVerification, FaithfulnessResult, evaluate_faithfulness_jev
from src.utils.schemas import TaskTraceLog, ToolCallTrace
from src.utils.self_healing import detect_tool_loop
from src.utils.trace_logger import append_task_trace, query_trace_logs_sql, read_task_traces
from tests.mock_model import MockChatModel


def test_decision_engine_telemetry_and_cooldown_recovery(monkeypatch):
    """Verify telemetry tracks Laya-to-Jev fallbacks and reset_laya_state clears failure state."""
    monkeypatch.delenv("DISABLE_LOCAL_LAYA", raising=False)
    reset_decision_telemetry()
    reset_laya_state()

    with patch("src.utils.decision_engine.predict_laya", return_value=None), \
         patch("src.utils.decision_engine.predict_jev", return_value={
             "engine": "jev_cloud",
             "elapsed_ms": 120.0,
             "answers": {"q1": {"noul": 0.9}},
         }):
        res = execute_decision("ctx", {"q1": {"type": "noul", "instructions": "check"}}, prefer_engine="auto")
        assert res["engine"] == "jev_cloud"

    stats = get_decision_telemetry()
    assert stats["laya_local"]["failures"] == 1
    assert stats["jev_cloud"]["successes"] == 1
    assert stats["fallbacks"]["laya_to_jev"] == 1


def test_evaluate_faithfulness_jev_batches_all_claims():
    """Verify responses with >6 claims are audited across multiple batches rather than truncated."""
    claims = [f"Claim {i}" for i in range(8)]

    def fake_execute(state, questions, prefer_engine=None, api_key=None):
        answers = {}
        for k in questions:
            if k.endswith("_cat"):
                answers[k] = {"choice": "fully_substantiated", "probabilities": {"fully_substantiated": 0.95}}
            else:
                answers[k] = {"noul": 0.95}
        return {"engine": "jev_cloud", "elapsed_ms": 20.0, "answers": answers}

    with patch("src.utils.rag_evaluator.extract_atomic_statements", return_value=claims), \
         patch("src.utils.decision_engine.execute_decision", side_effect=fake_execute) as mock_exec:
        res = evaluate_faithfulness_jev(
            response_text="Long comparative response.",
            retrieved_contexts=["Context chunk supporting all claims."],
            api_key="mock_key",
        )

    assert res.total_claims == 8
    assert res.supported_claims == 8
    assert res.score == 1.0
    assert mock_exec.call_count >= 2


def test_catalog_tool_auto_heals_common_sql_mistakes():
    """Verify catalog_tool repairs wrong table/column aliases automatically."""
    out = catalog_tool.invoke({"query": "SELECT COUNT(*) AS total FROM papers"})
    assert not out.startswith("Error executing")
    parsed = json.loads(out)
    assert parsed[0]["total"] >= 1

    # Unrecoverable syntax error returns schema hint
    bad_out = catalog_tool.invoke({"query": "SELECTTT ??? FROMM nowhere"})
    assert "SELF-HEALING HINT" in bad_out
    assert "document_name" in bad_out


def test_skill_registry_provides_typo_suggestion():
    """Verify SkillRegistry suggests closest valid tool name on typos."""
    reg = SkillRegistry()
    msg = reg.execute_tool("catalg_query", {"query": "SELECT 1"})
    assert "Did you mean" in msg
    assert "catalog_query" in msg


def test_crag_query_reformulation_and_quarantine_filter():
    """Verify CRAG query reformulation strips fluff and quarantined chunks are excluded."""
    reformed = _reformulate_query_for_crag("Can you explain what the core challenges of Maqasid al-Shariah in Sukuk are?")
    assert "what" not in reformed.lower().split()
    assert "Maqasid" in reformed

    mock_col = MagicMock()
    mock_col.count.return_value = 2
    mock_col.query.return_value = {
        "ids": [["c_bad", "c_good"]],
        "documents": [["Corrupted OCR noise", "Clean Sukuk governance passage."]],
        "metadatas": [[
            {"chunk_id": "c_bad", "document_name": "IRP 5", "header_path": "/BAD", "quarantined": True},
            {"chunk_id": "c_good", "document_name": "IRP 5", "header_path": "/GOOD"},
        ]],
        "distances": [[0.1, 0.2]],
    }
    mock_col.get.return_value = {
        "ids": ["c_bad", "c_good"],
        "documents": ["Corrupted OCR noise", "Clean Sukuk governance passage."],
        "metadatas": [
            {"chunk_id": "c_bad", "document_name": "IRP 5", "header_path": "/BAD", "quarantined": True},
            {"chunk_id": "c_good", "document_name": "IRP 5", "header_path": "/GOOD"},
        ],
    }

    with patch("src.skills.retriever_skill._get_collection", return_value=mock_col):
        chunks = retrieve_knowledge_chunks("Sukuk governance", top_k=2, enable_crag=False)

    assert all(c["chunk_id"] != "c_bad" for c in chunks)
    assert any(c["chunk_id"] == "c_good" for c in chunks)


def test_detect_tool_loop_and_crag_healing_escalation():
    """Verify tool-loop detection and multi-attempt CRAG re-retrieval escalation."""
    repeated_msgs = [
        AIMessage(content="", tool_calls=[{"id": "1", "name": "knowledge_retriever", "args": {"query": "x"}}]),
        AIMessage(content="", tool_calls=[{"id": "2", "name": "knowledge_retriever", "args": {"query": "x"}}]),
        AIMessage(content="", tool_calls=[{"id": "3", "name": "knowledge_retriever", "args": {"query": "x"}}]),
    ]
    assert detect_tool_loop(repeated_msgs, repeat_threshold=3) is True

    mock_agent = MagicMock()
    mock_agent.invoke.side_effect = [
        {
            "messages": [
                ToolMessage(
                    name="knowledge_retriever",
                    tool_call_id="c1",
                    content='[{"document_name": "IRP 5", "chunk_id": "c1", "chunk_content": "Partial context."}]',
                ),
                AIMessage(content="Draft with ungrounded claim."),
            ]
        },
        {"messages": [AIMessage(content="Second draft still missing detail.")]},
        {"messages": [AIMessage(content="Final grounded answer using CRAG evidence.")]},
    ]

    flawed = FaithfulnessResult(
        score=0.4,
        total_claims=2,
        supported_claims=1,
        unsupported_claims=[ClaimVerification(statement="Missing detail", supported=False, reason="Unsupported")],
    )
    clean = FaithfulnessResult(score=1.0, total_claims=1, supported_claims=1, unsupported_claims=[])

    with patch("src.utils.rag_evaluator.evaluate_faithfulness_jev", side_effect=[flawed, flawed, clean]), \
         patch("src.skills.retriever_skill.retrieve_knowledge_chunks", return_value=[
             {"document_name": "IRP 5", "chunk_id": "c2", "header_path": "/BODY", "chunk_content": "CRAG recovered evidence."}
         ]):
        resp = run_agent_turn(
            query="Explain IRP 5 findings",
            agent=mock_agent,
            enable_self_healing=True,
            max_healing_retries=2,
        )

    assert resp.self_healing_applied is True
    assert resp.verified_by_decision_engine is True
    assert resp.healing_strategy == "crag_re_retrieve_and_rewrite"
    assert mock_agent.invoke.call_count == 3


def test_trace_logger_bug_miner_and_continuous_eval(tmp_path):
    """Verify TaskTraceLog JSONL/DuckDB, BugMiner classification & regression export, and continuous_eval."""
    log_file = str(tmp_path / "runs.jsonl")
    reg_file = str(tmp_path / "auto_cases.json")
    quar_file = str(tmp_path / "quarantine.json")

    append_task_trace(
        TaskTraceLog(
            run_id="run_ok_1",
            timestamp=datetime.now(timezone.utc).isoformat(),
            query="Clean query",
            faithfulness_score=0.95,
            status="pass",
        ),
        log_path=log_file,
    )
    append_task_trace(
        TaskTraceLog(
            run_id="run_bad_1",
            timestamp=datetime.now(timezone.utc).isoformat(),
            query="Broken chunk query",
            retrieved_chunk_ids=["chunk_broken_1"],
            faithfulness_score=0.30,
            self_healing_applied=True,
            status="fail",
        ),
        log_path=log_file,
    )
    append_task_trace(
        TaskTraceLog(
            run_id="run_sql_err",
            timestamp=datetime.now(timezone.utc).isoformat(),
            query="Bad SQL query",
            tool_calls=[ToolCallTrace(tool="catalog_query", status="error", error="syntax error")],
            status="fail",
        ),
        log_path=log_file,
    )

    traces = read_task_traces(log_path=log_file)
    assert len(traces) == 3

    sql_rows = query_trace_logs_sql("SELECT status, COUNT(*) AS cnt FROM agent_runs GROUP BY 1", log_path=log_file)
    assert sum(r["cnt"] for r in sql_rows) == 3

    mock_col = MagicMock()
    mock_col.get.return_value = {"ids": ["chunk_broken_1"], "metadatas": [{"document_name": "IRP 5"}]}
    mock_client = MagicMock()
    mock_client.get_or_create_collection.return_value = mock_col

    report = run_bug_miner(
        log_path=log_file,
        regressions_path=reg_file,
        quarantine_log_path=quar_file,
        auto_quarantine=True,
        auto_export_regressions=True,
        chroma_client=mock_client,
    )
    assert report.scanned_runs == 3
    assert report.flagged_count == 2
    assert "chunk_broken_1" in report.quarantined_chunks
    assert report.new_regressions_added == 2
    assert len(report.fix_proposals) >= 2

    # Run continuous_eval end-to-end into isolated temp files
    ceval_log = str(tmp_path / "ceval.jsonl")
    ceval_reg = str(tmp_path / "ceval_reg.json")
    summary = run_continuous_eval(
        trace_log_path=ceval_log,
        regressions_path=ceval_reg,
        quarantine_log_path=quar_file,
        chunk_sample_size=1,
        model=MockChatModel(responses=['["What are the main findings?", "How does it work?", "What is the scope?"]']),
    )
    assert summary["total_probes"] == 6
    assert summary["passed_probes"] == 6


def test_api_telemetry_endpoint():
    """Verify GET /api/telemetry returns decision engine telemetry and trace summary."""
    from src.api import app
    client = TestClient(app)
    res = client.get("/api/telemetry")
    assert res.status_code == 200
    data = res.json()
    assert "decision_engine" in data
    assert "laya_local" in data["decision_engine"]
    assert "trace_summary" in data


def test_check_sanitizer_ignores_quoted_phrases_and_catches_real_leaks():
    from src.utils.bug_miner import check_sanitizer_and_layout
    assert "sanitizer_leaked_monologue" not in " ".join(check_sanitizer_and_layout('See (*\'how? Let me search\') and "Let me check".'))
    assert any("sanitizer_leaked_monologue" in f for f in check_sanitizer_and_layout("Let me check first.\n\nAnswer."))


def test_format_evidence_digest_preserves_multi_paper_chunks():
    from src.utils.self_healing import format_evidence_digest
    chunks = [{"chunk_id": f"DOC_chunk_{i:03d}", "document_name": "DOC", "header_path": "SEC", "chunk_content": f"Tok {i} " + ("x" * 700)} for i in range(18)]
    digest = format_evidence_digest(chunks)
    assert "DOC_chunk_000" in digest and "DOC_chunk_017" in digest


def test_self_healing_skips_high_score_minor_extrapolation_but_catches_contradiction():
    """Score >= 0.90 without direct_contradiction passes cleanly; direct_contradiction still heals."""
    from unittest.mock import MagicMock
    from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
    from src.utils.rag_evaluator import ClaimVerification, FaithfulnessResult
    from src.utils.self_healing import run_closed_loop_self_healing

    msgs = [
        HumanMessage(content="Compare ReAct and Act"),
        ToolMessage(name="knowledge_retriever", tool_call_id="c1", content='[{"chunk_id":"c1","document_name":"D","chunk_content":"ReAct 41 vs Act 41"}]'),
    ]
    model_clean = MagicMock()
    model_clean._llm_type = "openai-chat"
    minor_extrap = FaithfulnessResult(
        score=0.958,
        total_claims=24,
        supported_claims=23,
        unsupported_claims=[ClaimVerification(statement="Summary note", supported=False, reason="extrap", category="subtle_extrapolation")],
    )
    out_clean = run_closed_loop_self_healing(
        query="Compare ReAct and Act",
        user_prompt="Compare ReAct and Act",
        raw_text="Let me synthesize this.\nReAct scored 41.",
        messages=msgs,
        agent=None,
        model=model_clean,
        max_healing_retries=1,
        audit_fn=lambda txt, ctx, m: minor_extrap,
    )
    assert out_clean.self_healing_applied is False
    assert model_clean.invoke.call_count == 0
    assert not out_clean.final_text.startswith("Let me synthesize")

    model_heal = MagicMock()
    model_heal._llm_type = "openai-chat"
    model_heal.invoke.return_value = AIMessage(content="ReAct and Act both score 41 on Pick 2.")
    contradiction = FaithfulnessResult(
        score=0.913,
        total_claims=23,
        supported_claims=21,
        unsupported_claims=[ClaimVerification(statement="Act beats ReAct (41 vs 41)", supported=False, reason="contra", category="direct_contradiction")],
    )
    out_healed = run_closed_loop_self_healing(
        query="Compare ReAct and Act",
        user_prompt="Compare ReAct and Act",
        raw_text="Act beats ReAct on Pick 2.",
        messages=msgs,
        agent=None,
        model=model_heal,
        max_healing_retries=1,
        audit_fn=lambda txt, ctx, m: contradiction if "beats" in txt else FaithfulnessResult(score=1.0, total_claims=1, supported_claims=1, unsupported_claims=[]),
    )
    assert out_healed.self_healing_applied is True
    assert model_heal.invoke.call_count == 1
    assert out_healed.faithfulness_score == 1.0


def test_bug_miner_ignores_italic_reference_notes_and_minor_polish_self_heal():
    """Italic grounding notes in References and >=0.85 minor polish must not trigger false tickets."""
    from src.utils.bug_miner import check_citation_integrity, classify_trace_failure
    from src.utils.schemas import StageEvent, StageTiming, TaskTraceLog

    tr_minor = TaskTraceLog(
        run_id="run_minor_1",
        timestamp="2026-12-20T00:00:00Z",
        query="What are Toolformer limitations?",
        faithfulness_score=0.882,
        self_healing_applied=True,
        flagged_claims=[{"statement": "Filler note", "category": "unsupported_hallucination"}],
        stage_timings=[
            StageTiming(
                stage="self_healing_and_eval",
                elapsed_ms=2000.0,
                events=[StageEvent(fn="evaluate_faithfulness_jev (Draft 1)", detail="score=0.882 (15/17 claims)")],
            )
        ],
        final_answer=(
            "Toolformer cannot chain tools.\n\n## References\n"
            "- ARXIV_TOOLFORMER\n"
            "*(Grounding note: All figures above are drawn from retrieved chunks.)*\n"
        ),
        observed_chunks=[{"chunk_id": "c1", "document_name": "ARXIV_TOOLFORMER", "chunk_content": "..."}],
    )
    assert classify_trace_failure(tr_minor, include_self_healed=True) is None
    assert check_citation_integrity(tr_minor, ["ARXIV_TOOLFORMER"]) == []

    tr_contra = tr_minor.model_copy(
        update={
            "flagged_claims": [{"statement": "Wrong claim", "category": "direct_contradiction"}],
            "final_answer": "Toolformer.\n\n## References\n- Fake Paper 2025\n",
        }
    )
    assert classify_trace_failure(tr_contra, include_self_healed=True) is not None
    assert check_citation_integrity(tr_contra, ["ARXIV_TOOLFORMER"]) != []
