import json
from unittest.mock import MagicMock, patch
from src.utils.rag_evaluator import (
    evaluate_answer_relevance_jev,
    evaluate_faithfulness_jev,
)


def test_evaluate_answer_relevance_jev_score_primitive():
    """Verify Jev 'score' primitive evaluates continuous answer relevance."""
    mock_jev_resp = {
        "answers": {
            "relevance": {
                "score": 0.92,
                "confidence": 0.98,
                "distribution": {
                    "completely_answers": 0.85,
                    "partially_answers": 0.12,
                    "tangential": 0.03,
                    "irrelevant": 0.0,
                },
            }
        }
    }

    mock_resp_obj = MagicMock()
    mock_resp_obj.__enter__.return_value = mock_resp_obj
    mock_resp_obj.read.return_value = json.dumps(mock_jev_resp).encode("utf-8")

    with patch.dict("os.environ", {"DECISION_ENGINE": "jev", "EVAL_DECISION_ENGINE": "jev"}), \
         patch("urllib.request.urlopen", return_value=mock_resp_obj):
        result = evaluate_answer_relevance_jev(
            query="Compare ReAct vs Reflexion reasoning loops",
            response_text="ReAct interleaves thoughts and actions, whereas Reflexion adds episodic self-critique.",
            api_key="mock_key",
        )

    assert result.score == 0.92
    assert "Jev System-1 score primitive" in result.reasoning


def test_evaluate_faithfulness_jev_choice_diagnosis():
    """Verify evaluate_faithfulness_jev extracts category via choice rubric."""
    mock_jev_resp = {
        "answers": {
            "claim_0": {"noul": 0.95},
            "claim_0_cat": {"choice": "fully_substantiated"},
            "claim_1": {"noul": 0.15},
            "claim_1_cat": {"choice": "unsupported_hallucination"},
        }
    }

    mock_resp_obj = MagicMock()
    mock_resp_obj.__enter__.return_value = mock_resp_obj
    mock_resp_obj.read.return_value = json.dumps(mock_jev_resp).encode("utf-8")

    with patch.dict("os.environ", {"DECISION_ENGINE": "jev", "EVAL_DECISION_ENGINE": "jev"}), \
         patch("urllib.request.urlopen", return_value=mock_resp_obj), \
         patch("src.utils.rag_evaluator.extract_atomic_statements", return_value=["Claim 1", "Claim 2"]):
        result = evaluate_faithfulness_jev(
            response_text="Claim 1. Claim 2.",
            retrieved_contexts=["Context passage supporting claim 1."],
            api_key="mock_key",
        )

    assert result.total_claims == 2
    assert result.supported_claims == 1
    assert result.score == 0.5
    assert len(result.unsupported_claims) == 1
    assert result.unsupported_claims[0].category == "unsupported_hallucination"
    assert len(result.verifications) == 2
    assert result.verifications[0].confidence == 0.95
    assert result.verifications[1].confidence == 0.15
    assert result.engine == "jev_cloud"
    assert result.elapsed_ms is not None


def test_evaluate_answer_relevance_jev_normalizes_legend_score_and_sends_criteria():
    """Verify score questions send list 'criteria' (not 'levels') and normalize 0..N-1 legend scores."""
    captured_payloads = []
    mock_jev_resp = {
        "answers": {
            "relevance": {
                "type": "score",
                "score": 2.7,
                "confidence": 0.9,
                "legend": {"0": "Irrelevant", "1": "Tangential", "2": "Partially answers", "3": "Completely answers"},
            }
        }
    }

    def fake_urlopen(req, timeout=12):
        captured_payloads.append(json.loads(req.data.decode("utf-8")))
        resp_obj = MagicMock()
        resp_obj.__enter__.return_value = resp_obj
        resp_obj.read.return_value = json.dumps(mock_jev_resp).encode("utf-8")
        return resp_obj

    with patch.dict("os.environ", {"DECISION_ENGINE": "jev", "EVAL_DECISION_ENGINE": "jev"}), \
         patch("urllib.request.urlopen", side_effect=fake_urlopen):
        result = evaluate_answer_relevance_jev(
            query="What is ReAct?",
            response_text="ReAct interleaves reasoning traces and environment actions.",
            api_key="mock_key",
        )

    assert len(captured_payloads) == 1
    rel_q = captured_payloads[0]["questions"]["relevance"]
    assert isinstance(rel_q.get("criteria"), list) and len(rel_q["criteria"]) == 4
    assert "levels" not in rel_q
    assert result.score == 0.9


def test_evaluate_faithfulness_jev_parallel_batches_preserve_order():
    """Verify multi-batch faithfulness auditing runs batches concurrently and preserves claim order."""
    claims = [f"Claim {i}" for i in range(8)]

    def fake_execute_decision(state, questions, prefer_engine=None, api_key=None):
        answers = {}
        for k, v in questions.items():
            if k.endswith("_cat"):
                base = k[:-4]
                answers[k] = {"choice": "fully_substantiated", "probabilities": {"fully_substantiated": 0.9}}
            else:
                answers[k] = {"noul": 0.9}
        return {"engine": "jev_cloud", "elapsed_ms": 100.0, "answers": answers}

    with patch("src.utils.rag_evaluator.extract_atomic_statements", return_value=claims), \
         patch("src.utils.decision_engine.execute_decision", side_effect=fake_execute_decision):
        result = evaluate_faithfulness_jev(
            response_text=" ".join(claims),
            retrieved_contexts=["All claims are supported in the paper."],
            api_key="mock_key",
        )

    assert result.total_claims == 8
    assert [v.statement for v in result.verifications] == claims
    assert result.score == 1.0


def test_extract_atomic_statements_deterministic_default_and_tables(monkeypatch):
    """Verify deterministic claim splitting avoids LLM calls and parses Markdown tables cleanly."""
    from src.utils.rag_evaluator import extract_atomic_statements

    monkeypatch.delenv("EXTRACT_CLAIMS_MODE", raising=False)
    fake_model = MagicMock()
    fake_model._llm_type = "openai-chat"

    md = (
        "## Summary\n"
        "- **ReAct** interleaves reasoning traces with environment actions. It scored 71% on ALFWorld.\n\n"
        "| Method | Benchmark | Score |\n"
        "|---|---|---|\n"
        "| ReAct | WebShop | 40.0% |\n\n"
        "## References\n"
        "https://arxiv.org/abs/2210.03629\n"
    )
    claims = extract_atomic_statements(md, model=fake_model)

    assert fake_model.invoke.call_count == 0
    assert any("ReAct interleaves reasoning traces" in c for c in claims)
    assert any("Method: ReAct; Benchmark: WebShop; Score: 40.0%" in c for c in claims)
    assert not any("https://arxiv.org" in c for c in claims)


def test_long_comparative_table_splits_per_column_and_pins_catalog():
    """Long multi-paper rows split per paper cell, and catalog metadata stays pinned first."""
    from src.utils.rag_evaluator import _select_context_for_claims, extract_atomic_statements

    long_md = (
        "| Dimension | ReAct | Toolformer |\n"
        "|---|---|---|\n"
        "| API surface | Interleaved Wikipedia search[entity], lookup[string], finish[answer] over external environment steps. | "
        "Inline self-supervised API calls for QA, Calculator, MT, WikiSearch, and Calendar during text decoding. |\n"
    )
    claims = extract_atomic_statements(long_md)
    assert any("Dimension (API surface): ReAct —" in c for c in claims)
    assert any("Dimension (API surface): Toolformer —" in c for c in claims)

    heavy_chunks = [("chunk " * 1200) + str(i) for i in range(6)]
    catalog_ctx = "[Catalog Metadata]\nICLR_2023_REACT | Yao et al. | 2023 | https://arxiv.org/abs/2210.03629"
    packed = _select_context_for_claims(["Yao et al. 2023"], heavy_chunks + [catalog_ctx], max_ctx_chars=8000)
    assert packed.startswith("[Catalog Metadata]")


def test_filler_leadins_filtered_and_high_noul_overrides_choice_false_alarm():
    """Filler phrases are excluded from claims, and noul>=0.80 (non-contradiction) passes cleanly."""
    from src.utils.rag_evaluator import evaluate_faithfulness_jev, extract_atomic_statements

    md = (
        "Grounded in the retrieved content, these are:\n"
        "Here is the comparison.\n"
        "I have not invented those numbers.\n"
        "ReAct achieves 71% best-of-6 on ALFWorld.\n"
        "— §2 Approach (chunk_004)\n"
    )
    claims = extract_atomic_statements(md)
    assert claims == ["ReAct achieves 71% best-of-6 on ALFWorld."]

    mock_resp = {
        "answers": {
            "claim_0": {"type": "noul", "noul": 0.90},
            "claim_0_cat": {"type": "choice", "choice": "unsupported_hallucination"},
            "claim_1": {"type": "noul", "noul": 0.90},
            "claim_1_cat": {"type": "choice", "choice": "direct_contradiction"},
        }
    }
    resp_obj = MagicMock()
    resp_obj.__enter__.return_value = resp_obj
    resp_obj.read.return_value = json.dumps(mock_resp).encode("utf-8")

    with patch.dict("os.environ", {"DECISION_ENGINE": "jev", "EVAL_DECISION_ENGINE": "jev"}), \
         patch("urllib.request.urlopen", return_value=resp_obj), \
         patch("src.utils.rag_evaluator.extract_atomic_statements", return_value=["Source URL: https://arxiv.org/abs/2210.03629", "Wrong year 1999"]):
        res = evaluate_faithfulness_jev("Source URL + Wrong year", ["Catalog 2023"], api_key="mock_key")
    assert res.supported_claims == 1
    assert len(res.unsupported_claims) == 1
    assert res.unsupported_claims[0].category == "direct_contradiction"
