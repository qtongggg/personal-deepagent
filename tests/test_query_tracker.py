import tempfile
import os
import time
from langchain_core.messages import AIMessage, HumanMessage

from src.agent import run_agent_turn
from src.utils.query_tracker import QueryTracker, extract_token_usage, format_tracking_summary
from src.utils.trace_logger import read_task_traces
from tests.mock_model import MockChatModel


def test_extract_token_usage_prefers_usage_metadata():
    msgs = [
        HumanMessage(content="Question"),
        AIMessage(content="Answer 1", usage_metadata={"input_tokens": 100, "output_tokens": 25, "total_tokens": 125}),
        AIMessage(content="Answer 2", usage_metadata={"input_tokens": 50, "output_tokens": 10, "total_tokens": 60}),
    ]
    usage = extract_token_usage(msgs, extra_prompt_tokens=30, extra_completion_tokens=15)
    assert usage["prompt_tokens"] == 180
    assert usage["completion_tokens"] == 50
    assert usage["total_tokens"] == 230
    assert usage["healing_prompt_tokens"] == 30
    assert usage["healing_completion_tokens"] == 15


def test_extract_token_usage_fallback_counts_text_and_tool_calls():
    msgs = [
        HumanMessage(content="Explain ReAct in simple words."),
        AIMessage(content="ReAct interleaves thoughts and actions.", tool_calls=[{"name": "catalog_query", "args": {"query": "SELECT 1"}, "id": "1"}]),
    ]
    usage = extract_token_usage(msgs)
    assert usage["prompt_tokens"] > 0
    assert usage["completion_tokens"] > 0
    assert usage["total_tokens"] == usage["prompt_tokens"] + usage["completion_tokens"]


def test_query_tracker_records_stages_and_formats():
    tracker = QueryTracker(run_id="run_test_1")
    with tracker.stage("agent_setup"):
        time.sleep(0.01)
    with tracker.stage("agent_execution"):
        time.sleep(0.01)
    summary = tracker.build_summary(
        messages=[HumanMessage(content="Hello"), AIMessage(content="World")],
        extra_prompt_tokens=5,
        extra_completion_tokens=3,
    )
    assert summary.run_id == "run_test_1"
    assert summary.total_latency_ms >= 15.0
    assert [s.stage for s in summary.stage_timings] == ["agent_setup", "agent_execution"]
    assert summary.total_tokens > 0
    formatted = format_tracking_summary(summary)
    assert "run_test_1" in formatted
    assert "Tokens:" in formatted
    assert "Stages:" in formatted


def test_run_agent_turn_populates_tracking_and_trace_log(monkeypatch):
    monkeypatch.delenv("DISABLE_TRACE_LOGGING", raising=False)
    with tempfile.TemporaryDirectory() as tmpdir:
        log_file = os.path.join(tmpdir, "runs.jsonl")
        resp = run_agent_turn(
            query="What is ReAct?",
            model=MockChatModel(responses=["ReAct combines reasoning and acting."]),
            enable_self_healing=False,
            trace_log_path=log_file,
        )

        assert resp.tracking is not None
        assert resp.tracking.run_id == resp.trace_id
        assert resp.tracking.total_latency_ms >= 0.0
        assert resp.tracking.total_tokens > 0
        assert [s.stage for s in resp.tracking.stage_timings] == [
            "agent_setup",
            "agent_execution",
            "self_healing_and_eval",
            "sanitization",
        ]

        traces = read_task_traces(log_path=log_file)
        assert len(traces) == 1
        assert traces[0].total_tokens == resp.tracking.total_tokens
        assert traces[0].prompt_tokens == resp.tracking.prompt_tokens
        assert traces[0].completion_tokens == resp.tracking.completion_tokens
        assert len(traces[0].stage_timings) == 4
        assert any(e.fn == "create_deep_research_agent" for e in traces[0].stage_timings[0].events)
        assert any(e.fn == "extract_last_ai_text" for e in traces[0].stage_timings[1].events)
        assert any(e.fn == "build_final_response" for e in traces[0].stage_timings[3].events)


def test_run_agent_turn_records_self_healing_stage_events(monkeypatch):
    from unittest.mock import MagicMock, patch
    from langchain_core.messages import ToolMessage
    from src.utils.rag_evaluator import ClaimVerification, FaithfulnessResult

    monkeypatch.delenv("DISABLE_TRACE_LOGGING", raising=False)
    mock_agent = MagicMock()
    mock_agent.invoke.side_effect = [
        {
            "messages": [
                ToolMessage(
                    name="knowledge_retriever",
                    tool_call_id="c1",
                    content='[{"document_name": "ReAct", "chunk_id": "ch1", "chunk_content": "ReAct interleaves thoughts and actions."}]',
                ),
                AIMessage(content="ReAct interleaves thoughts and actions and uses magic."),
            ]
        },
        {"messages": [AIMessage(content="ReAct interleaves thoughts and actions.")]},
    ]
    bad = FaithfulnessResult(
        score=0.5,
        total_claims=2,
        supported_claims=1,
        unsupported_claims=[ClaimVerification(statement="uses magic", supported=False, reason="unsupported")],
        engine="jev_cloud",
        elapsed_ms=250.0,
    )
    good = FaithfulnessResult(score=1.0, total_claims=1, supported_claims=1, unsupported_claims=[], engine="jev_cloud", elapsed_ms=190.0)

    with tempfile.TemporaryDirectory() as tmpdir:
        log_file = os.path.join(tmpdir, "runs_heal.jsonl")
        with patch("src.utils.rag_evaluator.evaluate_faithfulness_jev", side_effect=[bad, good]):
            resp = run_agent_turn(
                query="How does ReAct work?",
                agent=mock_agent,
                enable_self_healing=True,
                trace_log_path=log_file,
            )

        assert resp.tracking is not None
        heal_stage = [s for s in resp.tracking.stage_timings if s.stage == "self_healing_and_eval"][0]
        fns = [e.fn for e in heal_stage.events]
        assert "extract_observed_chunks" in fns
        assert "evaluate_faithfulness_jev (Draft 1)" in fns
        assert "_invoke_healing_rewrite" in fns
        assert "evaluate_faithfulness_jev (Attempt 1 Re-Audit)" in fns
        assert all(e.elapsed_ms is not None for e in heal_stage.events)
        assert heal_stage.total_tokens > 0
        rewrite_ev = [e for e in heal_stage.events if e.fn == "_invoke_healing_rewrite"][0]
        assert rewrite_ev.prompt_tokens is not None and rewrite_ev.prompt_tokens > 0
        assert rewrite_ev.completion_tokens is not None and rewrite_ev.completion_tokens > 0
        assert rewrite_ev.total_tokens == rewrite_ev.prompt_tokens + rewrite_ev.completion_tokens


def test_run_agent_with_trace_times_stream_turns_and_tools():
    from langchain_core.messages import ToolMessage
    from src.utils.query_tracker import run_agent_with_trace

    class FakeStreamAgent:
        def stream(self, inp, stream_mode="updates"):
            time.sleep(0.005)
            yield {
                "model": {
                    "messages": [
                        AIMessage(
                            content="",
                            tool_calls=[
                                {"id": "c1", "name": "catalog_query", "args": {"query": "SELECT 1"}},
                                {"id": "c2", "name": "knowledge_retriever", "args": {"query": "Toolformer"}},
                            ],
                        )
                    ]
                }
            }
            time.sleep(0.005)
            yield {
                "tools": {
                    "messages": [
                        ToolMessage(name="catalog_query", tool_call_id="c1", content="[]"),
                        ToolMessage(name="knowledge_retriever", tool_call_id="c2", content="[]"),
                    ]
                }
            }
            time.sleep(0.005)
            yield {"model": {"messages": [AIMessage(content="Final response text.")]}}

    msgs, events = run_agent_with_trace(FakeStreamAgent(), "What is Toolformer?")
    assert len(msgs) == 5
    assert [e.fn for e in events] == [
        "llm_turn_1 (decide tools)",
        "catalog_query",
        "knowledge_retriever",
        "llm_turn_2 (final_draft)",
    ]
    assert all(e.elapsed_ms is not None and e.elapsed_ms >= 0.0 for e in events)
    assert "[parallel x2]" in events[1].detail
    assert "output≈" in events[1].detail
    for turn_ev in (events[0], events[3]):
        assert turn_ev.prompt_tokens is not None and turn_ev.prompt_tokens > 0
        assert turn_ev.completion_tokens is not None and turn_ev.completion_tokens > 0
        assert turn_ev.total_tokens == turn_ev.prompt_tokens + turn_ev.completion_tokens
