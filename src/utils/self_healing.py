"""
src/utils/self_healing.py
Unified Closed-Loop Self-Healing Runner for Personal DeepAgent.

Shared by src/agent.py and scripts/benchmark_comparison.py to ensure identical:
- Observed chunk & tool-trace extraction
- Tool-loop detection
- Evidence-preserving self-healing critique & CRAG re-retrieval escalation
- Real post-heal re-audit (no blind score clamping)
- Answer relevance verification for non-RAG tool turns
"""

from dataclasses import dataclass, field
import json
import logging
import os
import re
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from src.utils.schemas import StageEvent, ToolCallTrace

logger = logging.getLogger(__name__)


@dataclass
class SelfHealingOutcome:
    final_text: str
    observed_chunks: List[Dict[str, Any]] = field(default_factory=list)
    catalog_contexts: List[str] = field(default_factory=list)
    tool_traces: List[ToolCallTrace] = field(default_factory=list)
    skills_loaded: List[str] = field(default_factory=list)
    self_healing_applied: bool = False
    healing_strategy: Optional[str] = None
    faithfulness_score: Optional[float] = None
    answer_relevance_score: Optional[float] = None
    verified_by_decision_engine: bool = False
    decision_engine: Optional[str] = None
    decision_elapsed_ms: Optional[float] = None
    initial_faithfulness: Optional[Any] = None
    final_faithfulness: Optional[Any] = None
    loop_detected: bool = False
    prompt_tokens_added: int = 0
    completion_tokens_added: int = 0
    stage_events: List[StageEvent] = field(default_factory=list)


def extract_last_ai_text(messages: List[Any]) -> str:
    """Extract plain text from the last assistant message in a LangGraph state."""
    for msg in reversed(messages):
        if isinstance(msg, AIMessage):
            if isinstance(msg.content, list):
                return "".join(
                    block.get("text", "") if isinstance(block, dict) else str(block)
                    for block in msg.content
                )
            return str(msg.content)
        if getattr(msg, "role", "") == "assistant":
            return str(getattr(msg, "content", ""))
    return str(messages[-1].content) if messages else ""


def extract_observed_chunks(messages: List[Any]) -> List[Dict[str, Any]]:
    """Collect deduplicated retrieved document chunks from knowledge_retriever ToolMessages."""
    observed_chunks: List[Dict[str, Any]] = []
    index_by_key: Dict[Tuple[str, str], int] = {}
    for msg in messages:
        if isinstance(msg, ToolMessage) and getattr(msg, "name", "") == "knowledge_retriever":
            try:
                parsed = json.loads(msg.content)
                if isinstance(parsed, list):
                    for c in parsed:
                        if not isinstance(c, dict):
                            continue
                        cid = str(c.get("chunk_id") or "")
                        doc = str(c.get("document_name") or "")
                        if cid or doc:
                            key = (cid, doc)
                            if key in index_by_key:
                                prev_idx = index_by_key[key]
                                prev_len = len(str(observed_chunks[prev_idx].get("chunk_content") or ""))
                                cur_len = len(str(c.get("chunk_content") or ""))
                                if cur_len > prev_len:
                                    observed_chunks[prev_idx] = c
                                continue
                            index_by_key[key] = len(observed_chunks)
                        observed_chunks.append(c)
            except Exception:
                pass
    return observed_chunks


def extract_catalog_contexts(messages: List[Any]) -> List[str]:
    """Collect non-error catalog_query SQL outputs so citation/metadata claims verify in Jev."""
    results: List[str] = []
    for msg in messages:
        if isinstance(msg, ToolMessage) and getattr(msg, "name", "") == "catalog_query":
            raw = str(getattr(msg, "content", "") or "").strip()
            if raw and not raw.startswith(("Error executing", "Execution error", "Error:")):
                results.append(f"[Catalog Metadata]\n{raw[:2000]}")
    return list(dict.fromkeys(results))


def extract_tool_traces(messages: List[Any]) -> List[ToolCallTrace]:
    """Extract structured tool call traces and error flags from LangGraph messages."""
    call_args_by_id: Dict[str, Dict[str, Any]] = {}
    traces: List[ToolCallTrace] = []
    seen_ids = set()

    for msg in messages:
        if isinstance(msg, AIMessage) and getattr(msg, "tool_calls", None):
            for tc in msg.tool_calls:
                tc_id = str(tc.get("id") or "")
                call_args_by_id[tc_id] = {
                    "tool": tc.get("name", "unknown"),
                    "args": tc.get("args", {}) or {},
                }
        elif isinstance(msg, ToolMessage):
            tc_id = str(getattr(msg, "tool_call_id", "") or "")
            tool_name = getattr(msg, "name", "") or call_args_by_id.get(tc_id, {}).get("tool", "unknown")
            args = call_args_by_id.get(tc_id, {}).get("args", {})
            content_str = str(getattr(msg, "content", ""))
            is_error = content_str.startswith(("Error executing", "Execution error", "Error:"))
            traces.append(
                ToolCallTrace(
                    tool=tool_name,
                    args=args if isinstance(args, dict) else {"raw": str(args)},
                    status="error" if is_error else "ok",
                    error=content_str[:300] if is_error else None,
                )
            )
            if tc_id:
                seen_ids.add(tc_id)

    for tc_id, meta in call_args_by_id.items():
        if tc_id not in seen_ids:
            traces.append(ToolCallTrace(tool=meta["tool"], args=meta["args"], status="ok"))

    return traces


def detect_tool_loop(messages: List[Any], repeat_threshold: int = 3) -> bool:
    """Detect whether the agent repeated the exact same tool+args call excessively."""
    counts: Dict[str, int] = {}
    for msg in messages:
        if isinstance(msg, AIMessage) and getattr(msg, "tool_calls", None):
            for tc in msg.tool_calls:
                key = f"{tc.get('name', '')}:{json.dumps(tc.get('args', {}), sort_keys=True, default=str)}"
                counts[key] = counts.get(key, 0) + 1
                if counts[key] >= repeat_threshold:
                    return True
    return False


def format_evidence_digest(observed_chunks: List[Dict[str, Any]], max_chars: int = 24000) -> str:
    """Format retrieved chunks into a compact evidence block preserved across healing turns."""
    if not observed_chunks:
        return ""
    per_chunk = max(800, max_chars // len(observed_chunks))
    blocks: List[str] = []
    for c in observed_chunks:
        doc = c.get("document_name", "Unknown")
        sec = c.get("header_path", "/")
        cid = c.get("chunk_id", "")
        text = str(c.get("chunk_content", "")).strip()[:per_chunk]
        if text:
            blocks.append(f"[{doc} | {sec} | {cid}]\n{text}")
    return "\n\n---\n\n".join(blocks)[:max_chars]


def _audit_faithfulness(
    text: str,
    contexts: List[str],
    model: Optional[BaseChatModel] = None,
) -> Optional[Any]:
    """Run System-1 faithfulness audit (Laya/Jev) with safe LLM-judge fallback."""
    import src.utils.rag_evaluator as rag_eval

    try:
        return rag_eval.evaluate_faithfulness_jev(text, contexts, model=model)
    except Exception as exc:
        logger.debug(f"System-1 faithfulness audit unavailable ({exc})")
        if model is not None and getattr(model, "_llm_type", "") == "mock-chat-model":
            return None
        try:
            return rag_eval.evaluate_faithfulness(text, contexts, model=model, use_jev=False)
        except Exception as llm_exc:
            logger.debug(f"LLM faithfulness fallback also failed ({llm_exc})")
            return None


def _build_critique_prompt(
    unsupported_claims: List[str],
    evidence_digest: str,
    extra_instruction: str = "",
) -> str:
    claims_bullets = "\n".join(f"- {s}" for s in unsupported_claims[:8])
    evidence_block = f"\n\nRETRIEVED EVIDENCE:\n\"\"\"\n{evidence_digest}\n\"\"\"" if evidence_digest else ""
    return (
        f"SELF-HEALING REFLECTION: Real-time System-1 evaluation detected {len(unsupported_claims)} "
        f"unsupported claim(s) in your previous draft:\n{claims_bullets}"
        f"{evidence_block}\n\n"
        "Rewrite your final answer strictly grounded in the retrieved evidence above, "
        "omitting or correcting any ungrounded assertions. If the evidence does not support a point, "
        "explicitly state that it is not specified in the retrieved sources. "
        f"{extra_instruction}"
        "Output ONLY the revised, self-contained answer to the user's question—do NOT mention "
        "the reflection, critique, prior draft, or what edits you made."
    )


def _strip_critique_meta_talk(text: str) -> str:
    """Remove accidental self-healing meta-preamble if the LLM ignored the no-meta-talk rule."""
    cleaned = re.sub(
        r"^(?:Here is the revised answer|I have updated|Apologies for the error)[^:\n]*[:\n]+\s*",
        "",
        text.strip(),
        flags=re.IGNORECASE,
    )
    return cleaned.strip() or text


def _extract_message_text(msg: Any) -> str:
    """Extract plain text from a single LangChain message object."""
    content = getattr(msg, "content", msg)
    if isinstance(content, list):
        return "".join(
            block.get("text", "") if isinstance(block, dict) else str(block)
            for block in content
        )
    return str(content or "")


def _invoke_healing_rewrite(
    agent: Any,
    model: Optional[BaseChatModel],
    user_prompt: str,
    draft_text: str,
    critique_prompt: str,
    is_mock_model: bool,
) -> Tuple[str, int, int]:
    """Execute a self-healing rewrite directly via live model.invoke when possible, else via agent.invoke."""
    if model is not None and not is_mock_model and hasattr(model, "invoke"):
        ai_msg = model.invoke([
            HumanMessage(content=user_prompt),
            AIMessage(content=draft_text),
            HumanMessage(content=critique_prompt),
        ])
        healed_text = _strip_critique_meta_talk(_extract_message_text(ai_msg))
        usage = getattr(ai_msg, "usage_metadata", None)
        if isinstance(usage, dict):
            return (
                healed_text,
                int(usage.get("input_tokens") or 0),
                int(usage.get("output_tokens") or 0),
            )
        return healed_text, 0, 0

    if agent is None:
        return "", 0, 0

    healing_turn = agent.invoke({
        "messages": [
            {"role": "user", "content": user_prompt},
            {"role": "assistant", "content": draft_text},
            {"role": "user", "content": critique_prompt},
        ]
    })
    healed_text = _strip_critique_meta_talk(extract_last_ai_text(healing_turn.get("messages", [])))
    return healed_text, 0, 0


def run_closed_loop_self_healing(
    query: str,
    user_prompt: str,
    raw_text: str,
    messages: List[Any],
    agent: Any,
    model: Optional[BaseChatModel] = None,
    enable_self_healing: bool = True,
    max_healing_retries: int = 1,
    faithfulness_threshold: float = 0.80,
    relevance_threshold: float = 0.60,
    token_counter: Optional[Callable[[str], int]] = None,
    on_healing_event: Optional[Callable[[Dict[str, Any]], None]] = None,
    audit_fn: Optional[Callable[[str, List[str], Optional[BaseChatModel]], Any]] = None,
) -> SelfHealingOutcome:
    """Execute closed-loop verification and multi-strategy self-healing on an agent response."""
    t_obs = time.perf_counter()
    observed_chunks = extract_observed_chunks(messages)
    tool_traces = extract_tool_traces(messages)
    loop_detected = detect_tool_loop(messages)
    obs_ms = round((time.perf_counter() - t_obs) * 1000.0, 2)

    skills_loaded = sorted(
        {
            t.args.get("skill_name", t.tool)
            if t.tool == "read_skill_spec"
            else t.tool
            for t in tool_traces
        }
    )

    contexts = [
        c.get("chunk_content", "")
        for c in observed_chunks
        if isinstance(c, dict) and c.get("chunk_content")
    ]
    catalog_contexts = extract_catalog_contexts(messages)

    outcome = SelfHealingOutcome(
        final_text=raw_text,
        observed_chunks=observed_chunks,
        catalog_contexts=catalog_contexts,
        tool_traces=tool_traces,
        skills_loaded=skills_loaded,
        loop_detected=loop_detected,
    )
    if contexts and catalog_contexts:
        contexts = contexts + catalog_contexts
    outcome.stage_events.append(
        StageEvent(
            fn="extract_observed_chunks",
            detail=f"chunks={len(observed_chunks)}, tool_calls={len(tool_traces)}",
            elapsed_ms=obs_ms,
        )
    )

    if not raw_text or not enable_self_healing or os.environ.get("DISABLE_SELF_HEALING") == "1":
        outcome.stage_events.append(StageEvent(fn="run_closed_loop_self_healing", detail="skipped (disabled or empty)"))
        return outcome

    evaluator = audit_fn or _audit_faithfulness
    is_mock_model = model is not None and getattr(model, "_llm_type", "") == "mock-chat-model"
    can_direct_rewrite = model is not None and not is_mock_model and hasattr(model, "invoke")
    can_heal = agent is not None or can_direct_rewrite

    # Non-RAG turn (e.g. SQL catalog_query or code_dissector): audit Answer Relevance when live model is used
    if not contexts:
        if not is_mock_model and os.environ.get("DISABLE_RELEVANCE_AUDIT") != "1":
            try:
                import src.utils.rag_evaluator as rag_eval
                t_rel = time.perf_counter()
                rel = rag_eval.evaluate_answer_relevance_with_fallback(query, raw_text, model=model)
                rel_ms = round((time.perf_counter() - t_rel) * 1000.0, 2)
                outcome.answer_relevance_score = rel.score
                outcome.stage_events.append(
                    StageEvent(
                        fn="evaluate_answer_relevance_with_fallback",
                        detail=f"score={rel.score:.3f} ({rel.reasoning})",
                        elapsed_ms=rel_ms,
                    )
                )
                if rel.score < relevance_threshold and max_healing_retries > 0 and can_heal:
                    critique = (
                        f"SELF-HEALING REFLECTION: Your answer scored {rel.score:.2f} on relevance "
                        f"({rel.reasoning}). Rewrite a direct, complete response addressing: '{query}'. "
                        "Output ONLY the revised answer."
                    )
                    t_rew = time.perf_counter()
                    healed_text, in_tok, out_tok = _invoke_healing_rewrite(
                        agent=agent,
                        model=model,
                        user_prompt=user_prompt,
                        draft_text=raw_text,
                        critique_prompt=critique,
                        is_mock_model=is_mock_model,
                    )
                    rew_ms = round((time.perf_counter() - t_rew) * 1000.0, 2)
                    outcome.stage_events.append(
                        StageEvent(
                            fn="_invoke_healing_rewrite",
                            detail=f"strategy=relevance_rewrite, direct={can_direct_rewrite}",
                            elapsed_ms=rew_ms,
                            prompt_tokens=in_tok or (token_counter(critique) if token_counter else None),
                            completion_tokens=out_tok or (token_counter(healed_text) if token_counter and healed_text else None),
                            total_tokens=(
                                (in_tok + out_tok)
                                if (in_tok or out_tok)
                                else ((token_counter(critique) + token_counter(healed_text)) if token_counter and healed_text else None)
                            ),
                        )
                    )
                    if healed_text:
                        if in_tok or out_tok:
                            outcome.prompt_tokens_added += in_tok
                            outcome.completion_tokens_added += out_tok
                        elif token_counter:
                            outcome.prompt_tokens_added += token_counter(critique)
                            outcome.completion_tokens_added += token_counter(healed_text)
                        t_re_rel = time.perf_counter()
                        re_rel = rag_eval.evaluate_answer_relevance_with_fallback(query, healed_text, model=model)
                        re_rel_ms = round((time.perf_counter() - t_re_rel) * 1000.0, 2)
                        outcome.stage_events.append(
                            StageEvent(
                                fn="evaluate_answer_relevance_with_fallback (re-audit)",
                                detail=f"score={re_rel.score:.3f}",
                                elapsed_ms=re_rel_ms,
                            )
                        )
                        if re_rel.score >= rel.score:
                            outcome.final_text = healed_text
                            outcome.answer_relevance_score = re_rel.score
                            outcome.self_healing_applied = True
                            outcome.healing_strategy = "relevance_rewrite"
                            outcome.verified_by_decision_engine = re_rel.score >= relevance_threshold
                else:
                    outcome.verified_by_decision_engine = rel.score >= relevance_threshold
            except Exception as exc:
                logger.debug(f"Non-RAG relevance check skipped: {exc}")
        return outcome

    from src.utils.sanitizer import strip_leading_monologue

    raw_text = strip_leading_monologue(raw_text)
    outcome.final_text = raw_text

    # RAG turn: Faithfulness verification + closed-loop healing
    t_init_eval = time.perf_counter()
    initial_faith = evaluator(raw_text, contexts, model)
    init_eval_ms = round((time.perf_counter() - t_init_eval) * 1000.0, 2)
    if initial_faith is None:
        outcome.stage_events.append(
            StageEvent(fn="_audit_faithfulness", detail="skipped (evaluator unavailable)", elapsed_ms=init_eval_ms)
        )
        return outcome

    outcome.initial_faithfulness = initial_faith
    outcome.final_faithfulness = initial_faith
    outcome.faithfulness_score = initial_faith.score
    outcome.decision_engine = getattr(initial_faith, "engine", None)
    outcome.decision_elapsed_ms = getattr(initial_faith, "elapsed_ms", None)
    outcome.stage_events.append(
        StageEvent(
            fn="evaluate_faithfulness_jev (Draft 1)",
            detail=(
                f"score={initial_faith.score:.3f} "
                f"({initial_faith.supported_claims}/{initial_faith.total_claims} claims, "
                f"engine={outcome.decision_engine or 'decision_model'})"
            ),
            elapsed_ms=init_eval_ms,
        )
    )

    has_contradiction = any(
        getattr(c, "category", None) == "direct_contradiction"
        for c in (initial_faith.unsupported_claims or [])
    )
    if initial_faith.score >= faithfulness_threshold and (
        not initial_faith.unsupported_claims
        or (initial_faith.score >= 0.90 and not has_contradiction)
    ):
        outcome.verified_by_decision_engine = True
        outcome.stage_events.append(StageEvent(fn="verification_gate", detail="Draft 1 passed cleanly; no rewrite needed"))
        return outcome

    if max_healing_retries <= 0 or not initial_faith.unsupported_claims or not can_heal:
        return outcome

    best_text = raw_text
    best_faith = initial_faith
    current_text = raw_text
    current_faith = initial_faith

    for attempt in range(1, max_healing_retries + 1):
        unsupported = [c.statement for c in current_faith.unsupported_claims]
        strategy = "evidence_grounded_rewrite"

        # Escalation on attempt >= 2: perform CRAG re-retrieval to expand missing evidence
        if attempt >= 2:
            try:
                from src.skills.retriever_skill import retrieve_knowledge_chunks
                t_crag = time.perf_counter()
                extra_chunks = retrieve_knowledge_chunks(query=query, top_k=4, enable_crag=True)
                crag_ms = round((time.perf_counter() - t_crag) * 1000.0, 2)
                existing_ids = {c.get("chunk_id") for c in observed_chunks}
                added = [c for c in extra_chunks if c.get("chunk_id") not in existing_ids and c.get("chunk_content")]
                if added:
                    observed_chunks.extend(added)
                    contexts.extend(c["chunk_content"] for c in added)
                    strategy = "crag_re_retrieve_and_rewrite"
                outcome.stage_events.append(
                    StageEvent(
                        fn="retrieve_knowledge_chunks (CRAG)",
                        detail=f"attempt={attempt}, fetched={len(extra_chunks)}, new_added={len(added)}",
                        elapsed_ms=crag_ms,
                    )
                )
            except Exception as crag_exc:
                logger.debug(f"CRAG healing escalation skipped: {crag_exc}")

        if on_healing_event is not None:
            try:
                on_healing_event({
                    "attempt": attempt,
                    "strategy": strategy,
                    "unsupported_count": len(unsupported),
                    "score_before": current_faith.score,
                })
            except Exception:
                pass

        evidence_digest = format_evidence_digest(observed_chunks)
        critique_prompt = _build_critique_prompt(unsupported, evidence_digest)

        t_rew = time.perf_counter()
        healed_text, in_tok, out_tok = _invoke_healing_rewrite(
            agent=agent,
            model=model,
            user_prompt=user_prompt,
            draft_text=current_text,
            critique_prompt=critique_prompt,
            is_mock_model=is_mock_model,
        )
        rew_ms = round((time.perf_counter() - t_rew) * 1000.0, 2)
        if in_tok or out_tok:
            rew_in, rew_out = in_tok, out_tok
        elif token_counter and healed_text:
            rew_in, rew_out = token_counter(critique_prompt), token_counter(healed_text)
        else:
            rew_in, rew_out = 0, 0

        outcome.stage_events.append(
            StageEvent(
                fn="_invoke_healing_rewrite",
                detail=(
                    f"attempt={attempt}, strategy={strategy}, "
                    f"direct={can_direct_rewrite}, flagged={len(unsupported)}, "
                    f"evidence_chars={len(evidence_digest)}"
                ),
                elapsed_ms=rew_ms,
                prompt_tokens=rew_in or None,
                completion_tokens=rew_out or None,
                total_tokens=(rew_in + rew_out) or None,
            )
        )
        if not healed_text:
            break

        outcome.prompt_tokens_added += rew_in
        outcome.completion_tokens_added += rew_out

        outcome.self_healing_applied = True
        outcome.healing_strategy = strategy

        t_reaudit = time.perf_counter()
        re_audit = evaluator(healed_text, contexts, model)
        reaudit_ms = round((time.perf_counter() - t_reaudit) * 1000.0, 2)
        if re_audit is None:
            # Do not emit unverified healed_text paired with an earlier draft's score
            break

        outcome.stage_events.append(
            StageEvent(
                fn=f"evaluate_faithfulness_jev (Attempt {attempt} Re-Audit)",
                detail=(
                    f"score={re_audit.score:.3f} "
                    f"({re_audit.supported_claims}/{re_audit.total_claims} claims, "
                    f"engine={getattr(re_audit, 'engine', None) or 'decision_model'})"
                ),
                elapsed_ms=reaudit_ms,
            )
        )

        current_text = healed_text
        current_faith = re_audit

        if re_audit.score >= best_faith.score:
            best_text = healed_text
            best_faith = re_audit

        if re_audit.score >= faithfulness_threshold and not re_audit.unsupported_claims:
            break

    outcome.final_text = best_text
    outcome.final_faithfulness = best_faith
    outcome.faithfulness_score = best_faith.score
    outcome.decision_engine = getattr(best_faith, "engine", outcome.decision_engine)
    outcome.decision_elapsed_ms = getattr(best_faith, "elapsed_ms", outcome.decision_elapsed_ms)
    outcome.verified_by_decision_engine = bool(
        best_faith.score >= faithfulness_threshold and not best_faith.unsupported_claims
    )

    if outcome.self_healing_applied and not outcome.verified_by_decision_engine and best_faith.score < 0.50:
        outcome.healing_strategy = f"{outcome.healing_strategy or 'rewrite'}_partial_abstention"
        outcome.final_text = (
            best_text
            + "\n\n> **Verification Notice:** Some claims in this response could not be fully verified "
            "against the retrieved source passages."
        )

    return outcome
