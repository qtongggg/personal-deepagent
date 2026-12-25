import json
from unittest.mock import patch

from src.skills.retriever_skill import evaluate_evidence_gate, retriever_tool


def test_evidence_gate_empty_chunks():
    res = evaluate_evidence_gate("What is X?", [])
    assert res["engine"] == "none"
    assert res["sufficient"] is False
    assert res["sufficiency_prob"] == 0.0
    assert res["has_conflict"] is False
    assert res["warning"] is not None


def test_evidence_gate_sufficient_no_conflict():
    chunks = [
        {"chunk_id": "c1", "document_name": "PaperA", "chunk_content": "Model X achieves 90% on benchmark."},
        {"chunk_id": "c2", "document_name": "PaperB", "chunk_content": "Model X consistently reaches ~90%."},
    ]
    mock_decision = {
        "engine": "laya_local",
        "answers": {
            "sufficiency": {"noul": 0.91},
            "conflict": {"noul": 0.12},
        },
    }
    with patch("src.utils.decision_engine.execute_decision", return_value=mock_decision) as mock_exec:
        res = evaluate_evidence_gate("What is Model X accuracy?", chunks)

    assert mock_exec.call_count == 1
    assert set(mock_exec.call_args.kwargs["questions"].keys()) == {"sufficiency", "conflict"}
    assert res["engine"] == "laya_local"
    assert res["sufficient"] is True
    assert res["has_conflict"] is False
    assert res["warning"] is None


def test_evidence_gate_flags_low_sufficiency_and_conflict():
    chunks = [
        {"chunk_id": "c1", "document_name": "PaperA", "chunk_content": "CoT improves small model accuracy."},
        {"chunk_id": "c2", "document_name": "PaperB", "chunk_content": "CoT hurts small model accuracy."},
    ]
    mock_decision = {
        "engine": "laya_local",
        "answers": {
            "sufficiency": {"noul": 0.35},
            "conflict": {"noul": 0.84},
        },
    }
    with patch("src.utils.decision_engine.execute_decision", return_value=mock_decision):
        res = evaluate_evidence_gate("Does CoT help <8B models?", chunks)

    assert res["sufficient"] is False
    assert res["has_conflict"] is True
    assert "sufficiency is low" in res["warning"].lower()
    assert "cross-source conflict" in res["warning"].lower()


def test_evidence_gate_skips_conflict_for_single_document():
    chunks = [
        {"chunk_id": "c1", "document_name": "PaperA", "chunk_content": "Fact one."},
        {"chunk_id": "c2", "document_name": "PaperA", "chunk_content": "Fact two."},
    ]
    mock_decision = {
        "engine": "laya_local",
        "answers": {
            "sufficiency": {"noul": 0.82},
        },
    }
    with patch("src.utils.decision_engine.execute_decision", return_value=mock_decision) as mock_exec:
        res = evaluate_evidence_gate("Tell me about PaperA", chunks)

    assert list(mock_exec.call_args.kwargs["questions"].keys()) == ["sufficiency"]
    assert res["conflict_prob"] == 0.0
    assert res["has_conflict"] is False
    assert res["sufficient"] is True


def test_evidence_gate_graceful_fallback_when_unavailable():
    chunks = [
        {"chunk_id": "c1", "document_name": "PaperA", "chunk_content": "Some passage."},
    ]
    mock_decision = {"engine": "none", "answers": {}}
    with patch("src.utils.decision_engine.execute_decision", return_value=mock_decision):
        res = evaluate_evidence_gate("Some query", chunks)

    assert res["engine"] == "none"
    assert res["sufficient"] is True
    assert res["has_conflict"] is False
    assert res["warning"] is None


def test_retriever_tool_attaches_gate_when_enabled():
    fake_chunks = [
        {"chunk_id": "c1", "document_name": "PaperA", "header_path": "/", "chunk_content": "Supports X."},
        {"chunk_id": "c2", "document_name": "PaperB", "header_path": "/", "chunk_content": "Contradicts X."},
    ]
    mock_decision = {
        "engine": "laya_local",
        "answers": {
            "sufficiency": {"noul": 0.78},
            "conflict": {"noul": 0.81},
        },
    }
    with patch("src.skills.retriever_skill.retrieve_knowledge_chunks", return_value=fake_chunks), \
         patch("src.utils.decision_engine.execute_decision", return_value=mock_decision), \
         patch.dict("os.environ", {"ENABLE_EVIDENCE_GATE": "1"}):
        raw = retriever_tool.invoke({"query": "Is X true?"})

    parsed = json.loads(raw)
    assert isinstance(parsed, list)
    assert parsed[0]["evidence_gate"]["has_conflict"] is True
    assert parsed[0]["evidence_gate"]["sufficient"] is True
    assert "evidence_gate" not in parsed[1]


def test_retriever_tool_leaves_chunks_unchanged_when_gate_disabled():
    fake_chunks = [
        {"chunk_id": "c1", "document_name": "PaperA", "header_path": "/", "chunk_content": "Supports X."},
    ]
    with patch("src.skills.retriever_skill.retrieve_knowledge_chunks", return_value=fake_chunks), \
         patch.dict("os.environ", {"ENABLE_EVIDENCE_GATE": "0"}):
        raw = retriever_tool.invoke({"query": "Is X true?"})

    parsed = json.loads(raw)
    assert "evidence_gate" not in parsed[0]
