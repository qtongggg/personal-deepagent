import json
from unittest.mock import patch
import pytest
from src.skills.ingestion.evaluator import (
    _has_integrity_decision_engine,
    evaluate_chunk_integrity_jev,
    evaluate_chunks,
    generate_section_probes,
)
from src.skills.ingestion.schemas import IngestionChunk
from tests.mock_model import MockChatModel


def test_generate_section_probes():
    chunk = IngestionChunk(
        chunk_id="c1",
        document_name="DOC1",
        header_path="Introduction > Stability",
        chunk_content="This paper proposes macroprudential buffers for systemic stability."
    )
    mock_model = MockChatModel(responses=[
        json.dumps([
            "What buffers does the paper propose?",
            "How is systemic stability achieved?",
            "Explain macroprudential frameworks in the study."
        ])
    ])
    probes = generate_section_probes(chunk, model=mock_model)
    assert len(probes) == 3
    assert probes[0].target_header_path == "Introduction > Stability"
    assert "buffers" in probes[0].query_text


def test_evaluate_chunks_passing_score():
    chunks = [
        IngestionChunk(
            chunk_id="c1",
            document_name="DOC_EVAL_01",
            header_path="/INTRODUCTION",
            chunk_content="Islamic finance serves as an architecture for global financial stability through equity risk-sharing."
        ),
        IngestionChunk(
            chunk_id="c2",
            document_name="DOC_EVAL_01",
            header_path="Governance > Macroprudential",
            chunk_content="Macroprudential buffers require regulatory coordination between central monetary authorities and Shariah boards."
        )
    ]

    # Mock responses for probe generation for each chunk
    probes_chunk_1 = json.dumps([
        "How does Islamic finance ensure financial stability?",
        "What is the role of equity risk-sharing in stability?",
        "Explain the architectural stability framework."
    ])
    probes_chunk_2 = json.dumps([
        "What coordination is needed for macroprudential buffers?",
        "How do central monetary authorities work with Shariah boards?",
        "Describe regulatory harmonization governance."
    ])
    mock_model = MockChatModel(responses=[probes_chunk_1, probes_chunk_2])

    result = evaluate_chunks(chunks, model=mock_model, threshold=0.8, use_jev=False)
    assert result.total_probes == 6
    assert result.recall_score >= 0.8
    assert result.passed is True
    assert len(result.failing_sections) == 0


def test_chunk_integrity_runs_with_google_api_key_without_jev_key(monkeypatch):
    """Chunk integrity gate must support Gemini Decision 2 when only GOOGLE_API_KEY is set."""
    monkeypatch.delenv("JEV_API_KEY", raising=False)
    monkeypatch.delenv("INGEST_DECISION_ENGINE", raising=False)
    monkeypatch.setenv("DECISION_ENGINE", "gemini")
    monkeypatch.setenv("GOOGLE_API_KEY", "test-google-key")

    class _DummySettings:
        JEV_API_KEY = ""
        GOOGLE_API_KEY = "test-google-key"

    chunk = IngestionChunk(
        chunk_id="c_gem",
        document_name="DOC_GEM",
        header_path="Intro > Overview",
        chunk_content="This passage is self-contained and ends cleanly with a period.",
    )

    with patch("src.skills.ingestion.evaluator.get_settings", return_value=_DummySettings()), \
         patch("src.utils.decision_engine.execute_decision", return_value={
             "engine": "gemini_decision_2",
             "answers": {
                 "c_gem_complete": {"noul": 0.92},
                 "c_gem_boundary": {"noul": 0.88},
             },
         }) as mock_exec:
        assert _has_integrity_decision_engine() is True
        verdicts = evaluate_chunk_integrity_jev([chunk], threshold=0.50)

    assert verdicts["c_gem"]["passed"] is True
    assert verdicts["c_gem"]["score"] == 0.9
    _, kwargs = mock_exec.call_args
    assert kwargs["prefer_engine"] == "gemini"
    assert kwargs["api_key"] == "test-google-key"

