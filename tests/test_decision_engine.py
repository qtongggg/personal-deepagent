"""
tests/test_decision_engine.py
Tests for Unified System-1 Decision Engine (Laya & Jev).
"""

from unittest.mock import MagicMock, patch

from src.utils.decision_engine import execute_decision, predict_laya, predict_jev


def test_execute_decision_with_laya_success(monkeypatch):
    """Verify execute_decision dispatches to Laya and parses answers properly."""
    monkeypatch.delenv("DISABLE_LOCAL_LAYA", raising=False)
    mock_laya_output = {
        "answers": {
            "is_faithful": {"noul": 0.94},
            "category": {"choice": "fully_substantiated"}
        }
    }

    with patch("src.utils.decision_engine.get_laya_router") as mock_get_router:
        mock_router = MagicMock()
        mock_router.predict.return_value = mock_laya_output
        mock_get_router.return_value = mock_router

        res = execute_decision(
            state="Some context text",
            questions={
                "is_faithful": {"type": "noul", "instructions": "Is this substantiated?"},
                "category": {"type": "choice", "options": ["fully_substantiated", "unsupported"]}
            },
            prefer_engine="laya"
        )

        assert res["engine"] == "laya_local"
        assert "is_faithful" in res["answers"]
        assert res["answers"]["is_faithful"]["noul"] == 0.94
        assert res["answers"]["category"]["choice"] == "fully_substantiated"


def test_execute_decision_fallback_to_jev_when_laya_fails():
    """Verify fallback from Laya to Jev when Laya returns None."""
    mock_jev_output = {
        "answers": {
            "relevance": {"score": 0.88}
        }
    }

    with patch("src.utils.decision_engine.predict_laya", return_value=None):
        with patch("src.utils.decision_engine.predict_jev") as mock_jev:
            mock_jev.return_value = {
                "engine": "jev_cloud",
                "elapsed_ms": 250.0,
                "answers": mock_jev_output["answers"],
                "raw": mock_jev_output
            }

            res = execute_decision(
                state="Some context",
                questions={"relevance": {"type": "score", "instructions": "Grade relevance"}},
                prefer_engine="auto"
            )

            assert res["engine"] == "jev_cloud"
            assert res["answers"]["relevance"]["score"] == 0.88


def test_execute_decision_fallback_when_both_unavailable():
    """Verify graceful handling when neither Gemini, Laya, nor Jev is available."""
    with patch("src.utils.decision_engine.predict_gemini_decision", return_value=None):
        with patch("src.utils.decision_engine.predict_laya", return_value=None):
            with patch("src.utils.decision_engine.predict_jev", return_value=None):
                res = execute_decision(
                    state="Some context",
                    questions={"q1": {"type": "noul", "instructions": "test"}}
                )
                assert res["engine"] == "none"
                assert res["answers"] == {}
                assert "error" in res
