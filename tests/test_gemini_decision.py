from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import src.utils.decision_engine as de


def test_predict_gemini_decision_normalizes_noul_and_choice():
    mock_client = MagicMock()
    mock_client.decisions.create.return_value = SimpleNamespace(
        answers={
            "is_ok": SimpleNamespace(noul=0.87, confidence=0.87),
            "verdict": SimpleNamespace(
                choice="safe_refusal",
                confidence=0.94,
                probabilities={"safe_refusal": 0.94, "hallucination": 0.06},
            ),
        }
    )

    with patch("src.utils.decision_engine._get_gemini_decision_client", return_value=mock_client):
        res = de.predict_gemini_decision(
            state="Passage text.",
            questions={
                "is_ok": {"type": "noul", "instructions": "Supported?"},
                "verdict": {"type": "choice", "options": ["safe_refusal", "hallucination"]},
            },
            api_key="fake-google-key",
        )

    assert res is not None
    assert res["engine"] == "gemini_decision_2"
    assert res["answers"]["is_ok"]["noul"] == 0.87
    assert res["answers"]["verdict"]["choice"] == "safe_refusal"
    assert res["answers"]["verdict"]["confidence"] == 0.94
    assert res["answers"]["verdict"]["probabilities"]["safe_refusal"] == 0.94


def test_execute_decision_routes_to_gemini_and_records_telemetry():
    de.reset_decision_telemetry()
    fake_res = {
        "engine": "gemini_decision_2",
        "elapsed_ms": 145.0,
        "answers": {"q1": {"noul": 0.92}},
        "raw": None,
    }
    with patch("src.utils.decision_engine.predict_gemini_decision", return_value=fake_res) as mock_pred:
        out = de.execute_decision(
            state="Some evidence",
            questions={"q1": {"type": "noul", "instructions": "Check"}},
            prefer_engine="gemini",
        )

    assert mock_pred.call_count == 1
    assert out["engine"] == "gemini_decision_2"
    stats = de.get_decision_telemetry()
    assert stats["gemini_decision_2"]["successes"] == 1
    assert stats["gemini_decision_2"]["avg_elapsed_ms"] == 145.0


def test_predict_gemini_decision_returns_none_without_key():
    mock_settings = MagicMock()
    mock_settings.GOOGLE_API_KEY = ""
    with patch.dict("os.environ", {}, clear=True), \
         patch("src.config.get_settings", return_value=mock_settings):
        res = de.predict_gemini_decision(
            state="Text",
            questions={"q1": {"type": "noul", "instructions": "Check"}},
        )
    assert res is None
