"""
scripts/qa_agent.py
Independent QA Agent (Agent 1):
- Cursor-tracked audit of logs/agent_runs.jsonl (both failed and self-healed runs)
- 5 QA Pillars (faithfulness, retrieval sufficiency, sanitizer/layout, citation/catalog, living rubric)
- Deduplicated ErrorTicket emission, Tier-2 ticket_index sync, and Tier-3 <=45-line Spec Cards
- Hybrid verification (`verify_ticket`) supporting deterministic checks and strict live/isolated replay
"""

import argparse
from datetime import datetime, timezone
import json
import logging
import os
import sys
import tempfile
from typing import Any, Callable, Dict, Iterable, List, Optional, Set, Tuple
import uuid

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from src.config import get_settings
from src.skills.catalog_skill import catalog_tool
import src.skills.retriever_skill as retriever_skill
from src.skills.retriever_skill import retrieve_knowledge_chunks
from src.utils.bug_miner import (
    FlaggedTrace,
    check_citation_integrity,
    check_rubric_rules,
    check_sanitizer_and_layout,
    classify_trace_failure,
    export_regression_cases,
    load_catalog_titles,
    load_qa_rubric,
)
from src.utils.harness_memory import (
    append_progress,
    get_open_ticket_keys,
    load_error_tickets,
    upsert_ticket_index,
    write_spec_card,
)
from src.utils.kb_sync import (
    _DEFAULT_ENRICHMENTS_PATH,
    _load_overlay_items,
    _resolve_overlay_path,
    resolve_query_hint,
)
from src.utils.rag_evaluator import evaluate_faithfulness_jev
from src.utils.sanitizer import build_final_response
from src.utils.schemas import ChunkEnrichment, ErrorTicket, QaRubricRule, TaskTraceLog, ToolCallTrace
from src.utils.trace_logger import get_trace_log_path, read_task_traces

logger = logging.getLogger(__name__)

_ACTIVE_TICKET_STATUSES = {"OPEN", "IN_PROGRESS", "PR_OPEN", "REOPENED"}
_ORIG_EVALUATE_FAITHFULNESS_JEV = evaluate_faithfulness_jev


def _run_continuous_probes(
    trace_log_path: Optional[str] = None,
    regressions_path: str = "tests/regressions/auto_cases.json",
    auto_export_regressions: bool = False,
) -> Dict[str, Any]:
    from scripts.continuous_eval import run_continuous_eval

    return run_continuous_eval(
        trace_log_path=trace_log_path,
        regressions_path=regressions_path,
        auto_export_regressions=auto_export_regressions,
    )


def _run_live_agent_turn(query: str) -> Dict[str, Any]:
    from src.agent import run_agent_turn

    with tempfile.TemporaryDirectory(prefix="qa_replay_") as tmp_dir:
        tmp_log = os.path.join(tmp_dir, "replay_trace.jsonl")
        resp = run_agent_turn(
            query,
            enable_self_healing=False,
            trace_source="qa_replay",
            trace_log_path=tmp_log,
        )
        traces = read_task_traces(log_path=tmp_log)

    recorded_trace = traces[-1] if traces else None
    if isinstance(resp, dict):
        result_text = str(resp.get("result") or resp.get("final_answer") or "")
        references = list(resp.get("references") or [])
        faithfulness_score = resp.get("faithfulness_score")
        self_healing_applied = bool(resp.get("self_healing_applied", False))
        raw_json_out = resp.get("json_output")
        json_output = dict(raw_json_out) if isinstance(raw_json_out, dict) else {}
        loop_detected = bool(resp.get("loop_detected", False))
    else:
        result_text = str(getattr(resp, "result", "") or getattr(resp, "final_answer", "") or "")
        raw_refs = getattr(resp, "references", None) or []
        references = [r.model_dump() if hasattr(r, "model_dump") else r for r in raw_refs]
        faithfulness_score = getattr(resp, "faithfulness_score", None)
        self_healing_applied = bool(getattr(resp, "self_healing_applied", False))
        raw_json_out = getattr(resp, "json_output", None)
        json_output = dict(raw_json_out) if isinstance(raw_json_out, dict) else {}
        loop_detected = bool(getattr(resp, "loop_detected", False))

    full_chunks = _extract_observed_chunks(resp)
    observed_chunks = (
        full_chunks
        if full_chunks
        else (list(recorded_trace.observed_chunks) if recorded_trace is not None else [])
    )
    catalog_contexts = [
        str(c) for c in (json_output.get("catalog_contexts") or []) if str(c).strip()
    ]
    tool_calls = (
        [tc.model_dump() for tc in recorded_trace.tool_calls]
        if recorded_trace is not None
        else [tc.model_dump() for tc in _extract_tool_calls(resp)]
    )
    if recorded_trace is not None:
        loop_detected = bool(recorded_trace.loop_detected)

    tracking_obj = resp.get("tracking") if isinstance(resp, dict) else getattr(resp, "tracking", None)
    tokens_summary = None
    if tracking_obj is not None:
        p_tok = int(getattr(tracking_obj, "prompt_tokens", 0) or (tracking_obj.get("prompt_tokens", 0) if isinstance(tracking_obj, dict) else 0))
        c_tok = int(getattr(tracking_obj, "completion_tokens", 0) or (tracking_obj.get("completion_tokens", 0) if isinstance(tracking_obj, dict) else 0))
        t_tok = int(getattr(tracking_obj, "total_tokens", 0) or (tracking_obj.get("total_tokens", 0) if isinstance(tracking_obj, dict) else 0)) or (p_tok + c_tok)
        tokens_summary = {"prompt_tokens": p_tok, "completion_tokens": c_tok, "total_tokens": t_tok}

    return {
        "result": result_text,
        "references": references,
        "faithfulness_score": faithfulness_score,
        "self_healing_applied": self_healing_applied,
        "observed_chunks": observed_chunks,
        "catalog_contexts": catalog_contexts,
        "tool_calls": tool_calls,
        "json_output": json_output,
        "loop_detected": loop_detected,
        "replay_mode": "full_agent",
        "tokens": tokens_summary,
    }


def _extract_llm_usage(resp: Any, prompt_text: str, answer_text: str) -> Dict[str, int]:
    from src.utils.query_tracker import count_tokens

    meta = getattr(resp, "usage_metadata", None) or {}
    if isinstance(meta, dict) and (meta.get("input_tokens") or meta.get("output_tokens")):
        p = int(meta.get("input_tokens") or 0)
        c = int(meta.get("output_tokens") or 0)
        return {"prompt_tokens": p, "completion_tokens": c, "total_tokens": int(meta.get("total_tokens") or (p + c))}
    rm = getattr(resp, "response_metadata", None) or {}
    tu = rm.get("token_usage") if isinstance(rm, dict) else None
    if isinstance(tu, dict) and (tu.get("prompt_tokens") or tu.get("completion_tokens")):
        p = int(tu.get("prompt_tokens") or 0)
        c = int(tu.get("completion_tokens") or 0)
        return {"prompt_tokens": p, "completion_tokens": c, "total_tokens": int(tu.get("total_tokens") or (p + c))}
    p = count_tokens(prompt_text)
    c = count_tokens(answer_text)
    return {"prompt_tokens": p, "completion_tokens": c, "total_tokens": p + c}


def _run_fast_synthesis_replay(
    ticket: ErrorTicket,
    remediation_layer: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """Run a single-turn synthesis verification over cached (or re-retrieved) chunks without replaying planner tool turns."""
    from langchain_core.messages import HumanMessage, SystemMessage
    from src.agent import build_system_prompt
    from src.utils.models import SafeFakeChatModel, get_default_model
    from src.utils.self_healing import _extract_message_text

    if remediation_layer in ("query_hint", "chunk_enrichment"):
        chunks = retrieve_knowledge_chunks(ticket.query, top_k=5)
    else:
        chunks = retriever_skill.get_chunks_by_ids(list(ticket.observed_chunk_ids or []), query=ticket.query)
    if not chunks:
        return None

    try:
        model = get_default_model()
    except Exception:
        return None
    if model is None or isinstance(model, SafeFakeChatModel):
        return None

    catalog_contexts: List[str] = []
    for tc in ticket.tool_calls or []:
        tc_tool = tc.get("tool") if isinstance(tc, dict) else getattr(tc, "tool", None)
        tc_args = tc.get("args") if isinstance(tc, dict) else getattr(tc, "args", None)
        if tc_tool == "catalog_query" and isinstance(tc_args, dict) and tc_args.get("query"):
            try:
                sql_out = str(catalog_tool.invoke({"query": str(tc_args["query"])}) or "").strip()
                if sql_out and not sql_out.startswith(("Error executing", "Execution error", "Error:")):
                    catalog_contexts.append(f"[Catalog Metadata]\n{sql_out[:2000]}")
            except Exception:
                pass
    catalog_contexts = list(dict.fromkeys(catalog_contexts))

    evidence_blocks: List[str] = []
    for c in chunks:
        cid = c.get("chunk_id", "chunk")
        doc = c.get("document_name", "Unknown")
        body = str(c.get("chunk_content") or "").strip()[:5500]
        if body:
            evidence_blocks.append(f"[{cid} | {doc}]\n{body}")
    evidence_text = "\n\n---\n\n".join(evidence_blocks + catalog_contexts)

    sys_prompt = build_system_prompt()
    user_prompt = (
        "Answer the user query using STRICTLY the verified evidence passages and catalog metadata below. "
        "Cite exact paper titles, chunk IDs, and verbatim catalog source_url when applicable.\n\n"
        f"EVIDENCE:\n{evidence_text}\n\n"
        f"USER QUERY: {ticket.query}"
    )

    resp_msg = model.invoke([SystemMessage(content=sys_prompt), HumanMessage(content=user_prompt)])
    raw_answer = _extract_message_text(resp_msg)
    tokens = _extract_llm_usage(resp_msg, sys_prompt + "\n" + user_prompt, raw_answer)

    sanitized = build_final_response(raw_answer, observed_chunks=chunks)
    refs = [r.model_dump() if hasattr(r, "model_dump") else r for r in (sanitized.references or [])]

    return {
        "result": sanitized.result,
        "references": refs,
        "faithfulness_score": None,
        "self_healing_applied": False,
        "observed_chunks": chunks,
        "catalog_contexts": catalog_contexts,
        "tool_calls": [
            tc.model_dump() if hasattr(tc, "model_dump") else dict(tc) if isinstance(tc, dict) else tc
            for tc in (ticket.tool_calls or [])
        ],
        "json_output": sanitized.json_output,
        "loop_detected": False,
        "replay_mode": "fast_synthesis",
        "tokens": tokens,
    }


def _load_cursor(cursor_path: str) -> Set[str]:
    """Load audited run_ids from cursor JSON, tolerating missing or corrupt files."""
    if not cursor_path or not os.path.exists(cursor_path):
        return set()
    try:
        with open(cursor_path, "r", encoding="utf-8") as f:
            payload = json.load(f)
        if isinstance(payload, dict) and isinstance(payload.get("audited_run_ids"), list):
            return {str(rid) for rid in payload["audited_run_ids"] if rid}
    except Exception as exc:
        logger.warning(f"Corrupt or unreadable QA cursor {cursor_path}, resetting cursor: {exc}")
    return set()


def _write_json_atomic(path: str, payload: Any) -> None:
    parent = os.path.dirname(os.path.abspath(path))
    os.makedirs(parent, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(prefix=".qa_tmp_", suffix=".json", dir=parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2)
        os.replace(tmp_path, path)
    except Exception:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)
        raise


def _save_cursor(cursor_path: str, audited_run_ids: Set[str]) -> None:
    """Persist audited run_ids to cursor JSON atomically."""
    payload = {
        "audited_run_ids": sorted(audited_run_ids),
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }
    _write_json_atomic(cursor_path, payload)


def _append_ticket(ticket: ErrorTicket, tickets_path: str) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(tickets_path)), exist_ok=True)
    with open(tickets_path, "a", encoding="utf-8") as f:
        f.write(json.dumps(ticket.model_dump(), default=str) + "\n")


def _infer_category_from_findings(findings: List[str]) -> str:
    joined = " ".join(findings).lower()
    if any(k in joined for k in ("faithfulness_below_threshold", "self_healing_triggered", "contradiction", "hallucination")):
        return "hallucination"
    if "retrieval_insufficient" in joined:
        return "retrieval_miss"
    if "citation" in joined:
        return "citation"
    if any(k in joined for k in ("layout_", "sanitizer")):
        return "formatting"
    if "high_latency" in joined:
        return "latency"
    return "hallucination"


def check_qa_pillars(
    trace: TaskTraceLog,
    rubric_rules: Iterable[QaRubricRule],
    catalog_titles: Iterable[str],
    run_decision_eval: bool = False,
    extra_eval_contexts: Optional[Iterable[str]] = None,
) -> List[str]:
    """Run all 5 QA checks against a TaskTraceLog and return human-readable finding strings."""
    findings: List[str] = []

    # Pillar (a): Faithfulness score + optional System-1 Jev/Laya eval on observed_chunks
    if trace.faithfulness_score is not None and trace.faithfulness_score < 0.80:
        findings.append(f"faithfulness_below_threshold: {trace.faithfulness_score:.2f} < 0.80")

    if run_decision_eval and trace.final_answer and trace.observed_chunks:
        contexts = [
            str(c.get("chunk_content") or "")
            for c in trace.observed_chunks
            if isinstance(c, dict) and str(c.get("chunk_content") or "").strip()
        ]
        if extra_eval_contexts:
            contexts.extend(str(c) for c in extra_eval_contexts if str(c).strip())
        if contexts:
            try:
                jev_res = evaluate_faithfulness_jev(trace.final_answer, contexts)
                if jev_res.score < 0.80:
                    findings.append(
                        f"decision_eval_faithfulness_below_threshold: {jev_res.score:.2f} < 0.80"
                    )
            except Exception as exc:
                logger.warning(f"Decision eval faithfulness check skipped for {trace.run_id}: {exc}")

    # Pillar (b): Retrieval sufficiency
    called_retriever = any(tc.tool == "knowledge_retriever" for tc in trace.tool_calls)
    observed_ids = list(trace.retrieved_chunk_ids) or [
        str(c.get("chunk_id"))
        for c in (trace.observed_chunks or [])
        if isinstance(c, dict) and c.get("chunk_id")
    ]
    if called_retriever and not observed_ids:
        findings.append(
            "retrieval_insufficient: knowledge_retriever called with empty observed_chunk_ids"
        )

    # Pillar (c): Layout & sanitizer integrity
    findings.extend(check_sanitizer_and_layout(trace.final_answer))

    # Pillar (d): Citation / catalog title check
    findings.extend(check_citation_integrity(trace, catalog_titles))

    # Pillar (e): Living qa_rubric.json rules
    findings.extend(check_rubric_rules(trace, rubric_rules))

    return findings


def _compact_mock_chunks(observed_chunks: Iterable[Any]) -> Optional[List[Dict[str, Any]]]:
    compact: List[Dict[str, Any]] = []
    for c in list(observed_chunks or [])[:4]:
        if not isinstance(c, dict):
            continue
        item = {
            k: c[k]
            for k in ("chunk_id", "document_name", "header_path", "chunk_content", "quarantined")
            if k in c and c[k] is not None
        }
        if item:
            compact.append(item)
    return compact or None


def _is_warning_only_finding(reason: str) -> bool:
    low = reason.strip().lower()
    return (
        low == "self_healing_triggered"
        or low.startswith("high_latency=")
        or low.startswith("layout_")
    )


def audit_pending_traces(
    log_path: Optional[str] = None,
    tickets_path: str = "logs/error_tickets.jsonl",
    cursor_path: str = "logs/qa_audit_cursor.json",
    rubric_path: str = "data/qa_rubric.json",
    cards_dir: str = "logs/spec_cards",
    memory_dir: str = "memory",
    catalog_path: str = "data/catalog.csv",
    regressions_path: str = "tests/regressions/auto_cases.json",
    decision_eval: bool = False,
    include_probes: bool = False,
    auto_export_regressions: bool = True,
    real_bugs_only: bool = False,
) -> Dict[str, Any]:
    """Audit unaudited TaskTraceLog entries, create deduplicated ErrorTickets and <=45-line Spec Cards."""
    target_log = get_trace_log_path(log_path)

    probe_summary: Optional[Dict[str, Any]] = None
    if include_probes:
        probe_summary = _run_continuous_probes(
            trace_log_path=target_log,
            regressions_path=regressions_path,
            auto_export_regressions=auto_export_regressions,
        )

    audited_run_ids = _load_cursor(cursor_path)
    rubric_rules = load_qa_rubric(rubric_path)
    catalog_titles = load_catalog_titles(catalog_path)

    open_keys: Set[Tuple[str, str]] = set(get_open_ticket_keys(memory_dir))
    for existing_ticket in load_error_tickets(tickets_path):
        if existing_ticket.status.strip().upper() in _ACTIVE_TICKET_STATUSES:
            open_keys.add(
                (existing_ticket.query.strip().lower(), existing_ticket.category.strip().lower())
            )

    audited_runs = 0
    corrupt_lines_skipped = 0
    deduped_skipped = 0
    warnings_only_skipped = 0
    created_tickets: List[ErrorTicket] = []
    spec_cards: List[str] = []
    flagged_for_export: List[FlaggedTrace] = []

    if os.path.exists(target_log):
        with open(target_log, "r", encoding="utf-8") as f:
            for raw_line in f:
                line = raw_line.strip()
                if not line:
                    continue
                try:
                    payload = json.loads(line)
                    trace = TaskTraceLog.model_validate(payload)
                except Exception as exc:
                    corrupt_lines_skipped += 1
                    logger.debug(f"Skipping corrupt trace line in {target_log}: {exc}")
                    continue

                if trace.qa_audited or trace.run_id in audited_run_ids:
                    continue

                audited_runs += 1
                audited_run_ids.add(trace.run_id)

                flagged = classify_trace_failure(trace, include_self_healed=not real_bugs_only)
                pillar_findings = check_qa_pillars(
                    trace,
                    rubric_rules,
                    catalog_titles,
                    run_decision_eval=decision_eval,
                )

                if flagged is None and not pillar_findings:
                    continue

                category = flagged.failure_category if flagged is not None else _infer_category_from_findings(pillar_findings)
                reasons = list(dict.fromkeys((flagged.reasons if flagged else []) + pillar_findings))

                if real_bugs_only and reasons and all(_is_warning_only_finding(r) for r in reasons):
                    warnings_only_skipped += 1
                    continue

                observed_ids = list(trace.retrieved_chunk_ids) or [
                    str(c.get("chunk_id"))
                    for c in (trace.observed_chunks or [])
                    if isinstance(c, dict) and c.get("chunk_id")
                ]
                flagged_for_export.append(
                    FlaggedTrace(
                        run_id=trace.run_id,
                        query=trace.query,
                        failure_category=category,
                        reasons=reasons,
                        retrieved_chunk_ids=observed_ids,
                        faithfulness_score=trace.faithfulness_score,
                        self_healing_applied=trace.self_healing_applied,
                        mock_chunks=_compact_mock_chunks(trace.observed_chunks),
                    )
                )

                dedupe_key = (trace.query.strip().lower(), category.strip().lower())
                if dedupe_key in open_keys:
                    deduped_skipped += 1
                    continue

                ticket_id = f"err_{datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}"
                qa_payload: Dict[str, Any] = {
                    "reason": "; ".join(reasons),
                    "reasons": reasons,
                    "faithfulness_score": trace.faithfulness_score,
                    "self_healing_applied": trace.self_healing_applied,
                    "status": trace.status,
                }
                trace_flagged = list(getattr(trace, "flagged_claims", None) or [])
                if trace_flagged:
                    qa_payload["flagged_claims"] = trace_flagged[:6]
                ticket = ErrorTicket(
                    ticket_id=ticket_id,
                    run_id=trace.run_id,
                    status="OPEN",
                    category=category,
                    query=trace.query,
                    observed_chunk_ids=observed_ids,
                    tool_calls=[tc.model_dump() for tc in trace.tool_calls],
                    qa_findings=qa_payload,
                    created_at=datetime.now(timezone.utc).isoformat(),
                )

                _append_ticket(ticket, tickets_path)
                card_path = write_spec_card(ticket, trace, cards_dir=cards_dir, max_lines=45)
                upsert_ticket_index(ticket, memory_dir=memory_dir)

                open_keys.add(dedupe_key)
                created_tickets.append(ticket)
                spec_cards.append(card_path)

    new_regressions_added = 0
    if auto_export_regressions and flagged_for_export:
        new_regressions_added = export_regression_cases(
            flagged_for_export,
            output_path=regressions_path,
        )

    _save_cursor(cursor_path, audited_run_ids)

    if audited_runs > 0 or created_tickets:
        append_progress(
            f"QA audited {audited_runs} trace(s); created {len(created_tickets)} ticket(s); skipped {deduped_skipped} duplicate(s).",
            memory_dir=memory_dir,
        )

    summary: Dict[str, Any] = {
        "audited_runs": audited_runs,
        "tickets_created": len(created_tickets),
        "deduped_skipped": deduped_skipped,
        "warnings_only_skipped": warnings_only_skipped,
        "corrupt_lines_skipped": corrupt_lines_skipped,
        "new_regressions_added": new_regressions_added,
        "ticket_ids": [t.ticket_id for t in created_tickets],
        "spec_cards": spec_cards,
    }
    if probe_summary is not None:
        summary["probes"] = probe_summary
    return summary


def _load_chunk_enrichments_map() -> Dict[str, ChunkEnrichment]:
    enr_path = _resolve_overlay_path(None, "CHUNK_ENRICHMENTS_PATH", _DEFAULT_ENRICHMENTS_PATH)
    return {
        e.chunk_id: e
        for e in _load_overlay_items(enr_path, ChunkEnrichment)
    }


def _find_bad_chunk_failures(
    chunks: List[Dict[str, Any]],
    observed_chunk_ids: Iterable[str],
) -> List[str]:
    failures: List[str] = []
    if any(c.get("quarantined") for c in chunks):
        failures.append("quarantined_chunk_returned: quarantined chunk leaked into retrieval")

    flagged_ids = {str(cid) for cid in observed_chunk_ids if cid}
    if not flagged_ids:
        return failures

    enrichments_by_id = _load_chunk_enrichments_map()
    for c in chunks:
        if c.get("quarantined"):
            continue
        cid = str(c.get("chunk_id", ""))
        if cid not in flagged_ids:
            continue
        is_downranked = bool(c.get("overlay_downranked"))
        has_inline_enrichment = bool(c.get("overlay_applied") or c.get("context_prefix"))
        enr = enrichments_by_id.get(cid)
        has_file_enrichment = bool(
            enr is not None
            and enr.context_prefix
            and str(c.get("chunk_content") or "").startswith(enr.context_prefix.strip())
        )
        if not is_downranked and not has_inline_enrichment and not has_file_enrichment:
            failures.append(
                f"bad_chunk_unmitigated: previously flagged chunk {cid!r} returned without quarantine, downrank, or enrichment"
            )
    return failures


def _extract_observed_chunks(resp: Any) -> List[Dict[str, Any]]:
    raw_chunks = resp.get("observed_chunks") if isinstance(resp, dict) else getattr(resp, "observed_chunks", None)
    if not raw_chunks:
        json_out = resp.get("json_output") if isinstance(resp, dict) else getattr(resp, "json_output", None)
        if isinstance(json_out, dict):
            raw_chunks = json_out.get("observed_chunks")
    if isinstance(raw_chunks, list) and raw_chunks:
        return [c for c in raw_chunks if isinstance(c, dict)]

    raw_refs = resp.get("references") if isinstance(resp, dict) else getattr(resp, "references", None)
    if not isinstance(raw_refs, list):
        return []
    seeded: List[Dict[str, Any]] = []
    for ref in raw_refs:
        ref_dict = ref.model_dump() if hasattr(ref, "model_dump") else (ref if isinstance(ref, dict) else {})
        if not ref_dict:
            continue
        chunk: Dict[str, Any] = {}
        if ref_dict.get("chunk_id"):
            chunk["chunk_id"] = ref_dict["chunk_id"]
        if ref_dict.get("document_name"):
            chunk["document_name"] = ref_dict["document_name"]
        header_path = ref_dict.get("section") or ref_dict.get("header_path")
        if header_path:
            chunk["header_path"] = header_path
        if ref_dict.get("chunk_content"):
            chunk["chunk_content"] = ref_dict["chunk_content"]
        if chunk:
            seeded.append(chunk)
    return seeded


def _extract_tool_calls(resp: Any) -> List[ToolCallTrace]:
    raw_calls = resp.get("tool_calls") if isinstance(resp, dict) else getattr(resp, "tool_calls", None)
    if not raw_calls:
        json_out = resp.get("json_output") if isinstance(resp, dict) else getattr(resp, "json_output", None)
        if isinstance(json_out, dict):
            raw_calls = json_out.get("tool_calls")
    if not isinstance(raw_calls, list):
        return []
    parsed: List[ToolCallTrace] = []
    for tc in raw_calls:
        try:
            if isinstance(tc, ToolCallTrace):
                parsed.append(tc)
            elif isinstance(tc, dict):
                parsed.append(ToolCallTrace.model_validate(tc))
            elif hasattr(tc, "model_dump"):
                parsed.append(ToolCallTrace.model_validate(tc.model_dump()))
        except Exception:
            continue
    return parsed


def _evaluate_agent_replay(
    ticket: ErrorTicket,
    runner: Callable[[str], Any],
    rubric_rules: Iterable[QaRubricRule],
    catalog_titles: Iterable[str],
    meta_out: Optional[Dict[str, Any]] = None,
) -> List[str]:
    failures: List[str] = []
    resp = runner(ticket.query)
    if meta_out is not None and isinstance(resp, dict):
        if resp.get("replay_mode"):
            meta_out["replay_mode"] = resp["replay_mode"]
        if isinstance(resp.get("tokens"), dict):
            meta_out["tokens"] = resp["tokens"]
    if isinstance(resp, dict):
        answer_text = str(resp.get("result") or resp.get("final_answer") or "")
        faithfulness = resp.get("faithfulness_score")
        loop_detected = bool(resp.get("loop_detected", False))
    else:
        answer_text = str(getattr(resp, "result", "") or getattr(resp, "final_answer", "") or "")
        faithfulness = getattr(resp, "faithfulness_score", None)
        loop_detected = bool(getattr(resp, "loop_detected", False))

    observed_chunks = _extract_observed_chunks(resp)
    catalog_contexts = [
        str(c)
        for c in (
            (resp.get("catalog_contexts") if isinstance(resp, dict) else getattr(resp, "catalog_contexts", None)) or []
        )
        if str(c).strip()
    ]
    tool_calls = _extract_tool_calls(resp)
    retrieved_ids = [str(c.get("chunk_id")) for c in observed_chunks if c.get("chunk_id")]

    if ticket.category == "planner_loop" and loop_detected:
        failures.append("planner_loop_persists: loop_detected=True on replay")
    if ticket.category == "tool_error":
        if any(tc.status == "error" for tc in tool_calls):
            failures.append("tool_error_persists: tool call returned error status on replay")
        if answer_text.startswith("Error executing"):
            failures.append(f"tool_error_persists: {answer_text[:160]}")

    disable_laya = os.environ.get("DISABLE_LOCAL_LAYA", "").strip() == "1"
    jev_mocked = evaluate_faithfulness_jev is not _ORIG_EVALUATE_FAITHFULNESS_JEV
    has_jev_key = bool(os.environ.get("JEV_API_KEY", "").strip())
    should_run_decision_eval = bool(
        observed_chunks
        and faithfulness is None
        and (not disable_laya or jev_mocked or has_jev_key)
    )

    replay_trace = TaskTraceLog(
        run_id=ticket.run_id,
        timestamp=datetime.now(timezone.utc).isoformat(),
        query=ticket.query,
        failure_category=ticket.category,
        tool_calls=tool_calls,
        retrieved_chunk_ids=retrieved_ids,
        observed_chunks=observed_chunks,
        faithfulness_score=faithfulness,
        loop_detected=loop_detected,
        final_answer=answer_text,
    )
    failures.extend(
        check_qa_pillars(
            replay_trace,
            rubric_rules,
            catalog_titles,
            run_decision_eval=should_run_decision_eval,
            extra_eval_contexts=catalog_contexts,
        )
    )
    return failures


def verify_ticket(
    ticket: ErrorTicket,
    strict: bool = True,
    chroma_dir: Optional[str] = None,
    rubric_path: str = "data/qa_rubric.json",
    catalog_path: str = "data/catalog.csv",
    agent_runner: Optional[Callable[[str], Any]] = None,
    run_full_agent: bool = False,
    remediation_layer: Optional[str] = None,
    fast_synthesis: bool = True,
) -> Dict[str, Any]:
    """Verify whether an ErrorTicket's failure has been resolved via deterministic + optional strict checks."""
    rubric_rules = load_qa_rubric(rubric_path)
    catalog_titles = load_catalog_titles(catalog_path)
    failures: List[str] = []
    checks_run: List[str] = []
    replay_meta: Dict[str, Any] = {}

    orig_chroma_directory = os.environ.get("CHROMA_PERSIST_DIRECTORY")
    orig_chroma_dir = os.environ.get("CHROMA_PERSIST_DIR")
    orig_client = retriever_skill._CLIENT
    orig_collection = retriever_skill._COLLECTION

    try:
        if chroma_dir is not None:
            os.environ["CHROMA_PERSIST_DIRECTORY"] = chroma_dir
            os.environ["CHROMA_PERSIST_DIR"] = chroma_dir
            get_settings.cache_clear()
            retriever_skill._CLIENT = None
            retriever_skill._COLLECTION = None
            checks_run.append("chroma_isolation")

        hint = resolve_query_hint(ticket.query)
        checks_run.append("query_hint_lookup")

        has_sql = "select " in ticket.query.lower()
        will_run_agent_replay = strict and (
            ticket.category in ("hallucination", "planner_loop")
            or (ticket.category == "tool_error" and not has_sql)
            or (ticket.category in ("retrieval_miss", "bad_chunk") and (agent_runner is not None or run_full_agent))
        )

        # Deterministic check 1: SQL execution for tool_error
        if ticket.category == "tool_error" and has_sql:
            sql_part = ticket.query.split("]", 1)[-1].strip() if ticket.query.startswith("[") else ticket.query
            checks_run.append("deterministic_sql")
            try:
                sql_out = catalog_tool.invoke({"query": sql_part})
                if str(sql_out).startswith("Error executing"):
                    failures.append(f"sql_error_persists: {sql_out}")
            except Exception as exc:
                failures.append(f"sql_exception: {exc}")

        # Deterministic check 2: Sanitizer & rubric check on response draft (never ticket.query)
        if not will_run_agent_replay:
            checks_run.append("deterministic_sanitizer_and_rubric")
            draft_answer = (ticket.qa_findings or {}).get("final_answer")
            checked_answer: Optional[str] = None
            if draft_answer is not None:
                checked_answer = build_final_response(str(draft_answer)).result
                failures.extend(check_sanitizer_and_layout(checked_answer))
            baseline_trace = TaskTraceLog(
                run_id=ticket.run_id,
                timestamp=datetime.now(timezone.utc).isoformat(),
                query=ticket.query,
                failure_category=ticket.category,
                final_answer=checked_answer,
            )
            failures.extend(check_rubric_rules(baseline_trace, rubric_rules))

        # Strict live/isolated replay checks
        if strict and ticket.category in ("retrieval_miss", "bad_chunk"):
            checks_run.append("strict_retrieval")
            chunks = retrieve_knowledge_chunks(ticket.query, top_k=4)
            if not chunks:
                failures.append(f"retrieval_empty: 0 chunks returned for {ticket.query!r}")
            elif ticket.category == "bad_chunk":
                failures.extend(_find_bad_chunk_failures(chunks, ticket.observed_chunk_ids))

        if will_run_agent_replay:
            runner = agent_runner
            if runner is None:
                use_fast = (
                    fast_synthesis
                    and not run_full_agent
                    and ticket.category == "hallucination"
                    and bool(ticket.observed_chunk_ids)
                )
                if use_fast:
                    cached_res = _run_fast_synthesis_replay(ticket, remediation_layer=remediation_layer)
                    if cached_res is not None:
                        checks_run.append("fast_synthesis_replay")
                        runner = lambda _q, _r=cached_res: _r
                if runner is None:
                    checks_run.append("strict_agent_replay")
                    runner = _run_live_agent_turn
            else:
                checks_run.append("strict_agent_replay")
            failures.extend(
                _evaluate_agent_replay(ticket, runner, rubric_rules, catalog_titles, meta_out=replay_meta)
            )
    finally:
        if chroma_dir is not None:
            if orig_chroma_directory is not None:
                os.environ["CHROMA_PERSIST_DIRECTORY"] = orig_chroma_directory
            else:
                os.environ.pop("CHROMA_PERSIST_DIRECTORY", None)
            if orig_chroma_dir is not None:
                os.environ["CHROMA_PERSIST_DIR"] = orig_chroma_dir
            else:
                os.environ.pop("CHROMA_PERSIST_DIR", None)
            get_settings.cache_clear()
            retriever_skill._CLIENT = orig_client
            retriever_skill._COLLECTION = orig_collection

    return {
        "ticket_id": ticket.ticket_id,
        "category": ticket.category,
        "strict": strict,
        "passed": len(failures) == 0,
        "failures": failures,
        "checks_run": checks_run,
        "hint_id": hint.hint_id if hint else None,
        "replay_mode": replay_meta.get("replay_mode"),
        "tokens": replay_meta.get("tokens"),
    }


def add_rubric_rule(
    pattern: str,
    note: str = "",
    rule_id: Optional[str] = None,
    ticket_id: Optional[str] = None,
    applies_to: str = "all",
    check_type: str = "regex_absent",
    rubric_path: str = "data/qa_rubric.json",
) -> QaRubricRule:
    """Append a deduplicated QaRubricRule to data/qa_rubric.json."""
    existing = load_qa_rubric(rubric_path)
    for rule in existing:
        if (
            rule.pattern == pattern
            and rule.check_type == check_type
            and rule.applies_to == applies_to
        ):
            return rule

    new_rule = QaRubricRule(
        rule_id=rule_id or f"rule_{uuid.uuid4().hex[:8]}",
        ticket_id=ticket_id,
        applies_to=applies_to,
        check_type=check_type,
        pattern=pattern,
        note=note,
    )
    existing.append(new_rule)
    _write_json_atomic(rubric_path, [r.model_dump() for r in existing])
    return new_rule


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Independent QA Agent (Audit, Verify, Living Rubric)")
    sub = parser.add_subparsers(dest="command", required=True)

    p_audit = sub.add_parser("audit", help="Audit pending traces in agent_runs.jsonl")
    p_audit.add_argument("--include-probes", action="store_true", help="Run continuous_eval probes before auditing")
    p_audit.add_argument("--decision-eval", action="store_true", help="Run Jev/Laya faithfulness eval on observed_chunks")
    p_audit.add_argument("--log-path", default=None)
    p_audit.add_argument("--tickets-path", default="logs/error_tickets.jsonl")
    p_audit.add_argument("--cursor-path", default="logs/qa_audit_cursor.json")
    p_audit.add_argument("--rubric-path", default="data/qa_rubric.json")
    p_audit.add_argument("--cards-dir", default="logs/spec_cards")
    p_audit.add_argument("--memory-dir", default="memory")
    p_audit.add_argument("--catalog-path", default="data/catalog.csv")
    p_audit.add_argument("--regressions-path", default="tests/regressions/auto_cases.json")
    p_audit.add_argument("--auto-export-regressions", action=argparse.BooleanOptionalAction, default=True)
    p_audit.add_argument(
        "--real-bugs-only",
        action="store_true",
        help="Skip warning-only findings (self_healing_triggered, high_latency, layout_*) and ticket real failures only",
    )

    p_verify = sub.add_parser("verify", help="Verify an ErrorTicket")
    p_verify.add_argument("--ticket", required=True, help="Ticket ID to verify")
    p_verify.add_argument("--strict", action=argparse.BooleanOptionalAction, default=True)
    p_verify.add_argument("--chroma-dir", default=None)
    p_verify.add_argument("--tickets-path", default="logs/error_tickets.jsonl")
    p_verify.add_argument("--rubric-path", default="data/qa_rubric.json")
    p_verify.add_argument("--catalog-path", default="data/catalog.csv")

    p_rubric = sub.add_parser("add-rubric", help="Add a rule to data/qa_rubric.json")
    p_rubric.add_argument("--pattern", required=True)
    p_rubric.add_argument("--note", default="")
    p_rubric.add_argument("--rule-id", default=None)
    p_rubric.add_argument("--ticket-id", default=None)
    p_rubric.add_argument("--applies-to", default="all")
    p_rubric.add_argument("--check-type", choices=["regex_absent", "regex_present"], default="regex_absent")
    p_rubric.add_argument("--rubric-path", default="data/qa_rubric.json")

    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    if args.command == "audit":
        summary = audit_pending_traces(
            log_path=args.log_path,
            tickets_path=args.tickets_path,
            cursor_path=args.cursor_path,
            rubric_path=args.rubric_path,
            cards_dir=args.cards_dir,
            memory_dir=args.memory_dir,
            catalog_path=args.catalog_path,
            regressions_path=args.regressions_path,
            decision_eval=args.decision_eval,
            include_probes=args.include_probes,
            auto_export_regressions=args.auto_export_regressions,
            real_bugs_only=args.real_bugs_only,
        )
        print(json.dumps(summary, indent=2, default=str))
        return 0

    if args.command == "verify":
        tickets = load_error_tickets(args.tickets_path)
        match = next((t for t in tickets if t.ticket_id == args.ticket), None)
        if match is None:
            print(json.dumps({"error": f"Ticket {args.ticket!r} not found in {args.tickets_path}"}))
            return 1
        result = verify_ticket(
            match,
            strict=args.strict,
            chroma_dir=args.chroma_dir,
            rubric_path=args.rubric_path,
            catalog_path=args.catalog_path,
        )
        print(json.dumps(result, indent=2, default=str))
        return 0 if result["passed"] else 1

    if args.command == "add-rubric":
        rule = add_rubric_rule(
            pattern=args.pattern,
            note=args.note,
            rule_id=args.rule_id,
            ticket_id=args.ticket_id,
            applies_to=args.applies_to,
            check_type=args.check_type,
            rubric_path=args.rubric_path,
        )
        print(json.dumps(rule.model_dump(), indent=2))
        return 0

    return 1


if __name__ == "__main__":
    sys.exit(main())
