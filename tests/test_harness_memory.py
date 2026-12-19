import json
from unittest.mock import MagicMock

from langchain_core.messages import AIMessage, ToolMessage


def test_harness_memory_decisions_and_ticket_index(tmp_path):
    from src.utils.harness_memory import (
        append_decision,
        get_open_ticket_keys,
        load_decisions,
        upsert_ticket_index,
    )
    from src.utils.schemas import ErrorTicket

    append_decision(
        "err_001",
        "Never drop document_filter during CRAG when score >= 0.4",
        memory_dir=str(tmp_path),
    )
    # Duplicate rule should not be appended twice
    append_decision(
        "err_001",
        "Never drop document_filter during CRAG when score >= 0.4",
        memory_dir=str(tmp_path),
    )
    decisions_text = load_decisions(memory_dir=str(tmp_path))
    assert "Never drop document_filter" in decisions_text
    assert decisions_text.count("Never drop document_filter") == 1

    t = ErrorTicket(
        ticket_id="err_001",
        run_id="r1",
        status="OPEN",
        category="retrieval_miss",
        query="What tools?",
    )
    upsert_ticket_index(t, memory_dir=str(tmp_path))
    assert ("what tools?", "retrieval_miss") in get_open_ticket_keys(memory_dir=str(tmp_path))

    # PR_OPEN must remain in open_ticket_keys for deduplication
    t_pr_open = t.model_copy(update={"status": "PR_OPEN"})
    upsert_ticket_index(t_pr_open, memory_dir=str(tmp_path))
    assert ("what tools?", "retrieval_miss") in get_open_ticket_keys(memory_dir=str(tmp_path))

    # Resolving the ticket updates index and removes it from open keys
    t_resolved = t.model_copy(update={"status": "RESOLVED"})
    upsert_ticket_index(t_resolved, memory_dir=str(tmp_path))
    assert ("what tools?", "retrieval_miss") not in get_open_ticket_keys(memory_dir=str(tmp_path))

    # Empty/whitespace rule must not be written
    before_decisions = load_decisions(memory_dir=str(tmp_path))
    append_decision("err_001", "   \n\t  ", memory_dir=str(tmp_path))
    assert load_decisions(memory_dir=str(tmp_path)) == before_decisions


def test_load_error_tickets_reads_valid_and_skips_corrupt(tmp_path):
    from src.utils.harness_memory import load_error_tickets
    from src.utils.schemas import ErrorTicket

    missing = tmp_path / "missing.jsonl"
    assert load_error_tickets(str(missing)) == []

    tickets_file = tmp_path / "tickets.jsonl"
    t1 = ErrorTicket(ticket_id="err_1", run_id="r1", category="tool_error", query="SELECT 1")
    tickets_file.write_text(
        json.dumps(t1.model_dump()) + "\n\n{corrupt json\n",
        encoding="utf-8",
    )
    loaded = load_error_tickets(str(tickets_file))
    assert len(loaded) == 1
    assert loaded[0].ticket_id == "err_1"


def test_append_progress_writes_entry(tmp_path):
    from src.utils.harness_memory import append_progress

    progress_path = append_progress("QA audited 5 traces; opened err_001", memory_dir=str(tmp_path))
    content = open(progress_path, encoding="utf-8").read()
    assert "QA audited 5 traces; opened err_001" in content


def test_write_spec_card_compresses_large_trace_under_45_lines(tmp_path):
    from src.utils.harness_memory import write_spec_card
    from src.utils.schemas import ErrorTicket, TaskTraceLog

    big_chunks = [{"chunk_id": f"c_{i}", "chunk_content": "X " * 500} for i in range(20)]
    trace = TaskTraceLog(
        run_id="r1",
        timestamp="2026-12-19T00:00:00Z",
        query="Long?",
        retrieved_chunk_ids=["c_0"],
        observed_chunks=big_chunks,
        final_answer="Answer " * 200,
    )
    t = ErrorTicket(
        ticket_id="err_002",
        run_id="r1",
        status="OPEN",
        category="bad_chunk",
        query="Long?",
        qa_findings={"reason": "Retrieved noisy appendix chunk instead of core section."},
    )
    card_path = write_spec_card(t, trace, cards_dir=str(tmp_path), max_lines=45)
    lines = open(card_path, encoding="utf-8").read().splitlines()
    assert 5 <= len(lines) <= 45
    assert "err_002" in "\n".join(lines)


def test_new_schemas_and_backward_compat_trace_parsing():
    from src.utils.schemas import (
        ChunkEnrichment,
        ErrorTicket,
        QaRubricRule,
        QueryHint,
        TaskTraceLog,
        ToolCallTrace,
    )

    hint = QueryHint(hint_id="h1", pattern="what tools", rewritten_query="available modular skills tools")
    assert hint.ticket_id is None
    enrich = ChunkEnrichment(chunk_id="c1")
    assert enrich.expand_neighbors is False
    assert enrich.downrank_for_patterns == []
    ticket = ErrorTicket(ticket_id="t1", run_id="r1", category="hallucination", query="q")
    assert ticket.status == "OPEN"
    assert ticket.attempts == 0
    rule = QaRubricRule(rule_id="rule_1")
    assert rule.check_type == "regex_absent"

    # Legacy JSONL trace without new fields must still parse cleanly
    legacy_payload = json.loads(
        '{"run_id": "r_old", "timestamp": "2026-01-01T00:00:00Z", "query": "Old?", "tool_calls": [{"tool": "catalog_query"}]}'
    )
    parsed = TaskTraceLog(**legacy_payload)
    assert parsed.final_answer is None
    assert parsed.observed_chunks == []
    assert parsed.qa_audited is False
    assert isinstance(parsed.tool_calls[0], ToolCallTrace)
    assert parsed.tool_calls[0].output_preview is None


def test_task_trace_log_captures_final_answer_and_observed_chunks(monkeypatch, tmp_path):
    from src.agent import run_agent_turn
    from src.utils.trace_logger import read_task_traces

    monkeypatch.delenv("DISABLE_TRACE_LOGGING", raising=False)
    mock_agent = MagicMock()
    mock_agent.invoke.return_value = {
        "messages": [
            ToolMessage(
                name="knowledge_retriever",
                tool_call_id="c1",
                content='[{"document_name": "PaperA", "chunk_id": "ch1", "chunk_content": "Evidence"}]',
            ),
            AIMessage(content="Grounded reply."),
        ]
    }
    log_path = str(tmp_path / "runs.jsonl")
    resp = run_agent_turn("Test query?", agent=mock_agent, enable_self_healing=False, trace_log_path=log_path)
    saved = read_task_traces(log_path=log_path)
    assert saved[-1].final_answer and "Grounded reply." in saved[-1].final_answer
    assert saved[-1].observed_chunks and saved[-1].observed_chunks[0]["chunk_id"] == "ch1"
    assert resp.trace_id == saved[-1].run_id


def test_create_deep_research_agent_injects_active_decisions(monkeypatch):
    import src.agent as agent_mod
    from tests.mock_model import MockChatModel

    captured = {}
    orig_create = agent_mod.deepagents.create_deep_agent

    def spy_create(*args, **kwargs):
        captured["system_prompt"] = kwargs.get("system_prompt", "")
        return orig_create(*args, **kwargs)

    monkeypatch.setattr(agent_mod.deepagents, "create_deep_agent", spy_create)
    monkeypatch.setattr(agent_mod, "load_decisions", lambda: "- [err_99] Always cite exact catalog URLs.")

    agent_mod.create_deep_research_agent(model=MockChatModel(responses=["ok"]))
    assert "Always cite exact catalog URLs." in captured["system_prompt"]

    # Newest tail ([-1500:]) should be injected when decisions exceed 1500 chars
    old_lines = "\n".join(f"- [err_old_{i}] Old rule number {i} " + ("x" * 60) for i in range(25))
    newest_rule = "- [err_newest] ALWAYS prioritize the newest invariant."
    monkeypatch.setattr(agent_mod, "load_decisions", lambda: f"{old_lines}\n{newest_rule}")
    agent_mod.create_deep_research_agent(model=MockChatModel(responses=["ok"]))
    assert "ALWAYS prioritize the newest invariant." in captured["system_prompt"]
    assert "err_old_0" not in captured["system_prompt"]
