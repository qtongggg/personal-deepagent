import contextvars
from unittest.mock import patch

import src.agent as agent_mod
import src.utils.decision_engine as de
import src.utils.rag_evaluator as rag_eval
from src.utils.sanitizer import restore_verbatim_catalog_urls


def test_laya_single_choice_hallucination_not_marked_supported():
    mock_res = {
        "engine": "laya_local",
        "elapsed_ms": 20.0,
        "answers": {
            "claim_0_cat": {
                "choice": "unsupported_hallucination",
                "probabilities": {"unsupported_hallucination": 0.85, "fully_substantiated": 0.15},
            }
        },
    }
    with patch("src.utils.decision_engine.execute_decision", return_value=mock_res), \
         patch.dict("os.environ", {"EVAL_DECISION_ENGINE": "laya"}):
        res = rag_eval.evaluate_faithfulness_jev(
            response_text="Model X uses 999 TPUs for training.",
            retrieved_contexts=["Model X is a language model."],
            api_key="",
        )
    assert res.total_claims == 1
    assert res.supported_claims == 0
    assert res.score == 0.0


def test_execute_decision_does_not_leak_google_key_to_jev():
    captured = {}

    def fake_jev(state, questions, api_key=None):
        captured["api_key"] = api_key
        return None

    with patch("src.utils.decision_engine.predict_gemini_decision", return_value=None), \
         patch("src.utils.decision_engine.predict_jev", side_effect=fake_jev), \
         patch.dict("os.environ", {"DISABLE_LOCAL_LAYA": "1"}):
        de.execute_decision(
            state="text",
            questions={"q": {"type": "noul", "instructions": "ok?"}},
            prefer_engine="gemini",
            api_key="google-secret-key",
        )
    assert captured["api_key"] is None


def test_restore_verbatim_catalog_urls_no_loose_substring_corruption():
    lookup = {"react": "https://arxiv.org/abs/2210.03629"}
    md = (
        "See [docs](https://example.com/react-router) and [home](https://arxiv.org) "
        "and [paper](https://example.org/react)."
    )
    out = restore_verbatim_catalog_urls(md, lookup)
    assert "https://example.com/react-router" in out
    assert "[home](https://arxiv.org)" in out
    assert "[paper](https://arxiv.org/abs/2210.03629)" in out


def test_todos_isolated_per_context():
    def run_ctx(items):
        agent_mod.reset_todos()
        agent_mod.todo_write.invoke({"todos": items})
        return agent_mod.todo_read.invoke({})

    ctx1 = contextvars.copy_context()
    ctx2 = contextvars.copy_context()
    r1 = ctx1.run(run_ctx, ["task A"])
    r2 = ctx2.run(run_ctx, ["task B"])
    assert "task A" in r1 and "task B" not in r1
    assert "task B" in r2 and "task A" not in r2


def test_evaluate_answer_relevance_jev_works_without_jev_key_on_gemini():
    mock_res = {
        "engine": "gemini_decision_2",
        "elapsed_ms": 150.0,
        "answers": {"relevance": {"score": 3.0}},
    }
    with patch("src.utils.decision_engine.execute_decision", return_value=mock_res) as mock_exec, \
         patch.dict("os.environ", {"DECISION_ENGINE": "gemini", "JEV_API_KEY": ""}, clear=False):
        res = rag_eval.evaluate_answer_relevance_jev("What is ReAct?", "ReAct interleaves reasoning and acting.")
    assert mock_exec.call_args.kwargs["prefer_engine"] == "gemini"
    assert mock_exec.call_args.kwargs["api_key"] is None
    assert res.score > 0.0
