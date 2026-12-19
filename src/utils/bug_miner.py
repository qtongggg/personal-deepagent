"""
src/utils/bug_miner.py
Unknown-Bug Miner, Safe Chunk Quarantine, Regression Generator, and Human-Gated Fix Proposals.
"""

from collections import Counter
from datetime import datetime, timezone
import json
import logging
import os
from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field

from src.utils.chroma import get_chroma_client
from src.utils.schemas import TaskTraceLog
from src.utils.trace_logger import read_task_traces

logger = logging.getLogger(__name__)


class FlaggedTrace(BaseModel):
    run_id: str
    query: str
    failure_category: str
    reasons: List[str] = Field(default_factory=list)
    retrieved_chunk_ids: List[str] = Field(default_factory=list)
    faithfulness_score: Optional[float] = None
    self_healing_applied: bool = False


class FixProposal(BaseModel):
    category: str
    target_file: str
    summary: str
    suggested_patch: str
    affected_runs: int


class BugMinerReport(BaseModel):
    scanned_runs: int
    flagged_count: int
    category_counts: Dict[str, int] = Field(default_factory=dict)
    flagged_traces: List[FlaggedTrace] = Field(default_factory=list)
    quarantined_chunks: List[str] = Field(default_factory=list)
    new_regressions_added: int = 0
    fix_proposals: List[FixProposal] = Field(default_factory=list)


def classify_trace_failure(
    trace: TaskTraceLog,
    latency_threshold_ms: float = 30000.0,
) -> Optional[FlaggedTrace]:
    """Inspect a TaskTraceLog for warning/failure signals and classify its root cause."""
    reasons: List[str] = []
    if trace.status == "fail":
        reasons.append("status=fail")
    if any(tc.status == "error" for tc in trace.tool_calls):
        reasons.append("tool_error")
    if trace.faithfulness_score is not None and trace.faithfulness_score < 0.80:
        reasons.append(f"faithfulness={trace.faithfulness_score:.2f}<0.80")
    if trace.self_healing_applied:
        reasons.append("self_healing_triggered")
    if not trace.citation_verified:
        reasons.append("citation_unverified")
    if trace.loop_detected:
        reasons.append("planner_loop_detected")
    if trace.total_latency_ms > latency_threshold_ms:
        reasons.append(f"high_latency={trace.total_latency_ms:.0f}ms")

    if not reasons:
        return None

    # Root-cause classification priority
    if trace.failure_category:
        category = trace.failure_category
    elif trace.loop_detected:
        category = "planner_loop"
    elif any(tc.status == "error" for tc in trace.tool_calls):
        category = "tool_error"
    elif not trace.retrieved_chunk_ids and any(tc.tool == "knowledge_retriever" for tc in trace.tool_calls):
        category = "retrieval_miss"
    elif trace.faithfulness_score is not None and trace.faithfulness_score < 0.50 and trace.retrieved_chunk_ids:
        category = "bad_chunk"
    else:
        category = "hallucination"

    return FlaggedTrace(
        run_id=trace.run_id,
        query=trace.query,
        failure_category=category,
        reasons=reasons,
        retrieved_chunk_ids=list(trace.retrieved_chunk_ids),
        faithfulness_score=trace.faithfulness_score,
        self_healing_applied=trace.self_healing_applied,
    )


def quarantine_chunks(
    chunk_ids: List[str],
    reason: str,
    collection_name: str = "document_knowledge",
    quarantine_log_path: str = "data/quarantine_log.json",
    chroma_client: Optional[Any] = None,
) -> List[str]:
    """Safely mark flagged bad chunks as quarantined=True in Chroma metadata and append audit log."""
    unique_ids = sorted({cid for cid in chunk_ids if cid})
    if not unique_ids:
        return []

    quarantined: List[str] = []
    try:
        client = chroma_client or get_chroma_client()
        collection = client.get_or_create_collection(collection_name)
        existing = collection.get(ids=unique_ids)
        found_ids = existing.get("ids") or []
        found_metas = existing.get("metadatas") or [{}] * len(found_ids)

        if found_ids:
            updated_metas = []
            for meta in found_metas:
                m = dict(meta or {})
                m["quarantined"] = True
                m["quarantine_reason"] = reason
                updated_metas.append(m)
            collection.update(ids=found_ids, metadatas=updated_metas)
            quarantined = list(found_ids)
    except Exception as exc:
        logger.warning(f"Chroma chunk quarantine skipped/failed: {exc}")

    if quarantined:
        log_abs = quarantine_log_path if os.path.isabs(quarantine_log_path) else os.path.abspath(quarantine_log_path)
        os.makedirs(os.path.dirname(log_abs), exist_ok=True)
        entries: List[Dict[str, Any]] = []
        if os.path.exists(log_abs):
            try:
                with open(log_abs, "r", encoding="utf-8") as f:
                    loaded = json.load(f)
                    if isinstance(loaded, list):
                        entries = loaded
            except Exception:
                entries = []
        entries.append(
            {
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "source": "bug_miner",
                "reason": reason,
                "quarantined_chunk_ids": quarantined,
            }
        )
        with open(log_abs, "w", encoding="utf-8") as f:
            json.dump(entries, f, indent=2)

    return quarantined


def export_regression_cases(
    flagged: List[FlaggedTrace],
    output_path: str = "tests/regressions/auto_cases.json",
) -> int:
    """Append deduplicated failing runs as permanent regression test cases."""
    abs_path = output_path if os.path.isabs(output_path) else os.path.abspath(output_path)
    os.makedirs(os.path.dirname(abs_path), exist_ok=True)

    existing: List[Dict[str, Any]] = []
    if os.path.exists(abs_path):
        try:
            with open(abs_path, "r", encoding="utf-8") as f:
                loaded = json.load(f)
                if isinstance(loaded, list):
                    existing = loaded
        except Exception:
            existing = []

    seen_keys = {(item.get("query", "").strip().lower(), item.get("failure_category")) for item in existing}
    expected_by_cat = {
        "hallucination": "faithfulness_score >= 0.80 with zero unsupported claims",
        "retrieval_miss": "retrieve relevant chunks via CRAG query reformulation",
        "bad_chunk": "exclude quarantined chunks and retrieve clean fallback passages",
        "tool_error": "recover cleanly with valid schema/SQL without surfacing raw error",
        "planner_loop": "terminate tool calls cleanly without repeating identical calls",
    }

    added = 0
    for item in flagged:
        key = (item.query.strip().lower(), item.failure_category)
        if not item.query.strip() or key in seen_keys:
            continue
        seen_keys.add(key)
        existing.append(
            {
                "trace_id": item.run_id,
                "query": item.query,
                "failure_category": item.failure_category,
                "reasons": item.reasons,
                "expected_behavior": expected_by_cat.get(item.failure_category, "pass all invariants"),
                "created_at": datetime.now(timezone.utc).isoformat(),
            }
        )
        added += 1

    with open(abs_path, "w", encoding="utf-8") as f:
        json.dump(existing, f, indent=2)

    return added


def generate_fix_proposals(flagged: List[FlaggedTrace]) -> List[FixProposal]:
    """Generate human-reviewable fix proposals grouped by failure category."""
    counts = Counter(item.failure_category for item in flagged)
    proposals: List[FixProposal] = []

    if counts.get("retrieval_miss"):
        proposals.append(
            FixProposal(
                category="retrieval_miss",
                target_file="src/skills/retriever_skill.py",
                summary="Relax document_filter earlier or lower CRAG trigger threshold when RRF/rerank scores are sparse.",
                suggested_patch="Lower FlashRank CRAG trigger from 0.15 to 0.25 or expand top_k candidate pool.",
                affected_runs=counts["retrieval_miss"],
            )
        )
    if counts.get("bad_chunk"):
        proposals.append(
            FixProposal(
                category="bad_chunk",
                target_file="src/skills/ingestion/chunker.py",
                summary="Quarantined chunks detected; tighten chunk boundary integrity threshold or increase overlap.",
                suggested_patch="Re-ingest affected documents with threshold=0.85 and paragraph boundary splitting.",
                affected_runs=counts["bad_chunk"],
            )
        )
    if counts.get("tool_error"):
        proposals.append(
            FixProposal(
                category="tool_error",
                target_file="src/skills/catalog_skill.py",
                summary="Tool SQL/parameter errors surfaced; extend _COLUMN_ALIASES or SKILL.md examples.",
                suggested_patch="Add observed failing SQL/tool alias to _auto_heal_sql and update SKILL.md.",
                affected_runs=counts["tool_error"],
            )
        )
    if counts.get("hallucination"):
        proposals.append(
            FixProposal(
                category="hallucination",
                target_file="AGENT.md",
                summary="First-draft unsupported claims detected; tighten citation grounding instructions.",
                suggested_patch="Add explicit abstention instruction in AGENT.md when evidence lacks exact numbers.",
                affected_runs=counts["hallucination"],
            )
        )
    if counts.get("planner_loop"):
        proposals.append(
            FixProposal(
                category="planner_loop",
                target_file="AGENT.md",
                summary="Repeated identical tool calls observed; enforce todo_write progress before re-querying.",
                suggested_patch="Add max-2-retries-per-query guard in AGENT.md operational protocols.",
                affected_runs=counts["planner_loop"],
            )
        )
    return proposals


def run_bug_miner(
    log_path: Optional[str] = None,
    regressions_path: str = "tests/regressions/auto_cases.json",
    quarantine_log_path: str = "data/quarantine_log.json",
    auto_quarantine: bool = True,
    auto_export_regressions: bool = True,
    chroma_client: Optional[Any] = None,
) -> BugMinerReport:
    """Scan agent trace logs, classify failures, safely quarantine bad chunks, and propose fixes."""
    traces = read_task_traces(log_path=log_path)
    flagged: List[FlaggedTrace] = []
    for trace in traces:
        item = classify_trace_failure(trace)
        if item is not None:
            flagged.append(item)

    cat_counts = dict(Counter(item.failure_category for item in flagged))

    quarantined_ids: List[str] = []
    if auto_quarantine:
        bad_chunk_ids = [
            cid
            for item in flagged
            if item.failure_category == "bad_chunk"
            for cid in item.retrieved_chunk_ids
        ]
        if bad_chunk_ids:
            quarantined_ids = quarantine_chunks(
                bad_chunk_ids,
                reason="BugMiner flagged low-faithfulness bad_chunk",
                quarantine_log_path=quarantine_log_path,
                chroma_client=chroma_client,
            )

    added_regressions = 0
    if auto_export_regressions and flagged:
        added_regressions = export_regression_cases(flagged, output_path=regressions_path)

    proposals = generate_fix_proposals(flagged)

    return BugMinerReport(
        scanned_runs=len(traces),
        flagged_count=len(flagged),
        category_counts=cat_counts,
        flagged_traces=flagged,
        quarantined_chunks=quarantined_ids,
        new_regressions_added=added_regressions,
        fix_proposals=proposals,
    )
