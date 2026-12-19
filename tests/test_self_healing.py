"""
tests/test_self_healing.py
Unit tests for Real-Time Self-Healing Feedback Loop.
"""

from unittest.mock import MagicMock, patch
from langchain_core.messages import AIMessage, ToolMessage

from src.agent import run_agent_turn
from src.utils.rag_evaluator import FaithfulnessResult, ClaimVerification


def test_run_agent_turn_with_self_healing_passing():
    """Verify clean response is verified by decision engine without triggering retry."""
    mock_agent = MagicMock()
    mock_agent.invoke.return_value = {
        "messages": [
            ToolMessage(
                name="knowledge_retriever",
                tool_call_id="call_1",
                content='[{"document_name": "ReAct", "chunk_id": "c1", "chunk_content": "ReAct uses reasoning loops."}]'
            ),
            AIMessage(content="ReAct uses reasoning loops to solve tasks.")
        ]
    }

    mock_faith_res = FaithfulnessResult(
        score=0.95,
        total_claims=1,
        supported_claims=1,
        unsupported_claims=[]
    )

    with patch("src.utils.rag_evaluator.evaluate_faithfulness_jev", return_value=mock_faith_res):
        response = run_agent_turn(
            query="Explain ReAct",
            agent=mock_agent,
            enable_self_healing=True,
        )

        assert response.verified_by_decision_engine is True
        assert response.self_healing_applied is False
        assert response.faithfulness_score == 0.95


def test_run_agent_turn_triggers_self_healing_on_unsupported_claim():
    """Verify agent triggers reflection critique and heals unsupported claims."""
    # Turn 1 returns flawed answer; Turn 2 returns healed answer
    mock_agent = MagicMock()
    turn_1_state = {
        "messages": [
            ToolMessage(
                name="knowledge_retriever",
                tool_call_id="call_1",
                content='[{"document_name": "ReAct", "chunk_id": "c1", "chunk_content": "ReAct was tested on HotpotQA."}]'
            ),
            AIMessage(content="ReAct was tested on HotpotQA and created by Google in 2018.")
        ]
    }
    turn_2_state = {
        "messages": [
            AIMessage(content="ReAct was tested on HotpotQA as demonstrated by Yao et al. (2022).")
        ]
    }
    mock_agent.invoke.side_effect = [turn_1_state, turn_2_state]

    mock_flawed_faith = FaithfulnessResult(
        score=0.50,
        total_claims=2,
        supported_claims=1,
        unsupported_claims=[
            ClaimVerification(statement="Created by Google in 2018", supported=False, reason="Contradiction", category="direct_contradiction")
        ]
    )

    mock_healed_faith = FaithfulnessResult(
        score=1.0,
        total_claims=1,
        supported_claims=1,
        unsupported_claims=[],
    )

    with patch("src.utils.rag_evaluator.evaluate_faithfulness_jev", side_effect=[mock_flawed_faith, mock_healed_faith]):
        response = run_agent_turn(
            query="Who made ReAct?",
            agent=mock_agent,
            enable_self_healing=True,
            max_healing_retries=1,
        )

        assert response.self_healing_applied is True
        assert response.verified_by_decision_engine is True
        assert response.faithfulness_score == 1.0
        assert response.healing_strategy == "evidence_grounded_rewrite"
        assert "Yao et al." in response.result
        # Ensure agent was invoked twice (initial + healing critique) and retrieved evidence was preserved
        assert mock_agent.invoke.call_count == 2
        critique_msg = mock_agent.invoke.call_args_list[1][0][0]["messages"][-1]["content"]
        assert "RETRIEVED EVIDENCE" in critique_msg
        assert "HotpotQA" in critique_msg


def test_run_agent_turn_marks_unverified_when_reaudit_fails():
    """Verify real post-heal re-audit does not blindly mark low-faithfulness rewrites as verified."""
    mock_agent = MagicMock()
    turn_1_state = {
        "messages": [
            ToolMessage(
                name="knowledge_retriever",
                tool_call_id="call_1",
                content='[{"document_name": "ReAct", "chunk_id": "c1", "chunk_content": "ReAct was tested on HotpotQA."}]'
            ),
            AIMessage(content="ReAct was created in 2018 by Google.")
        ]
    }
    turn_2_state = {
        "messages": [
            AIMessage(content="ReAct was still created in 2018.")
        ]
    }
    mock_agent.invoke.side_effect = [turn_1_state, turn_2_state]

    mock_still_flawed = FaithfulnessResult(
        score=0.25,
        total_claims=2,
        supported_claims=0,
        unsupported_claims=[
            ClaimVerification(statement="Created in 2018", supported=False, reason="Contradiction", category="direct_contradiction")
        ]
    )

    with patch("src.utils.rag_evaluator.evaluate_faithfulness_jev", return_value=mock_still_flawed):
        response = run_agent_turn(
            query="Who made ReAct?",
            agent=mock_agent,
            enable_self_healing=True,
            max_healing_retries=1,
        )

        assert response.self_healing_applied is True
        assert response.verified_by_decision_engine is False
        assert response.faithfulness_score == 0.25
        assert "Verification Notice" in response.result


def test_run_agent_turn_uses_direct_model_invoke_for_live_healing():
    """Verify live model healing bypasses full agent.invoke harness and calls model.invoke directly."""
    mock_agent = MagicMock()
    mock_agent.invoke.return_value = {
        "messages": [
            ToolMessage(
                name="knowledge_retriever",
                tool_call_id="call_1",
                content='[{"document_name": "ReAct", "chunk_id": "c1", "chunk_content": "ReAct uses reasoning traces."}]',
            ),
            AIMessage(content="ReAct uses reasoning traces and was trained on 10M videos."),
        ]
    }

    live_model = MagicMock()
    live_model._llm_type = "openai-chat"
    live_model.invoke.return_value = AIMessage(
        content="ReAct uses reasoning traces.",
        usage_metadata={"input_tokens": 120, "output_tokens": 18, "total_tokens": 138},
    )

    flawed_faith = FaithfulnessResult(
        score=0.50,
        total_claims=2,
        supported_claims=1,
        unsupported_claims=[
            ClaimVerification(statement="Trained on 10M videos", supported=False, reason="Unsupported", category="unsupported_hallucination")
        ],
    )
    healed_faith = FaithfulnessResult(
        score=1.0,
        total_claims=1,
        supported_claims=1,
        unsupported_claims=[],
    )

    with patch("src.utils.rag_evaluator.evaluate_faithfulness_jev", side_effect=[flawed_faith, healed_faith]):
        response = run_agent_turn(
            query="How does ReAct work?",
            agent=mock_agent,
            model=live_model,
            enable_self_healing=True,
            max_healing_retries=1,
        )

    assert response.self_healing_applied is True
    assert response.verified_by_decision_engine is True
    assert response.faithfulness_score == 1.0
    assert mock_agent.invoke.call_count == 1
    assert live_model.invoke.call_count == 1
