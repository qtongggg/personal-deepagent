"""
tests/test_self_healing.py
Unit tests for Real-Time Self-Healing Feedback Loop.
"""

from unittest.mock import MagicMock, patch
import pytest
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

    with patch("src.utils.rag_evaluator.evaluate_faithfulness_jev", return_value=mock_flawed_faith):
        response = run_agent_turn(
            query="Who made ReAct?",
            agent=mock_agent,
            enable_self_healing=True,
            max_healing_retries=1,
        )

        assert response.self_healing_applied is True
        assert response.verified_by_decision_engine is True
        assert "Yao et al." in response.result
        # Ensure agent was invoked twice (initial + healing critique)
        assert mock_agent.invoke.call_count == 2
