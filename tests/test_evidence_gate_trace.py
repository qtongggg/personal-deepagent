from src.utils.harness_memory import write_spec_card
from src.utils.schemas import ErrorTicket, TaskTraceLog


def test_task_trace_and_spec_card_include_evidence_gate_signals(tmp_path):
    trace = TaskTraceLog(
        run_id="run_gate_1",
        timestamp="2026-12-26T00:00:00Z",
        query="Do ReAct and Reflexion conflict?",
        faithfulness_score=0.72,
        evidence_gate_signals=[
            {
                "document_name": "ICLR_2023_REACT",
                "engine": "gemini_decision_2",
                "sufficiency_prob": 0.41,
                "sufficient": False,
                "conflict_prob": 0.83,
                "has_conflict": True,
            }
        ],
        status="fail",
    )
    ticket = ErrorTicket(
        ticket_id="err_gate_1",
        run_id="run_gate_1",
        category="hallucination",
        query=trace.query,
        qa_findings={"reason": "faithfulness_below_threshold"},
    )
    card_path = write_spec_card(ticket, trace.model_dump(), cards_dir=str(tmp_path))
    text = open(card_path, encoding="utf-8").read()
    assert "**Evidence Gate:** sufficient=False (P=0.41) | conflict=True (P=0.83)" in text
    assert len(text.splitlines()) <= 45
