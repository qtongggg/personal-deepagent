"""
src/utils/bug_miner.py
Unknown-Bug Miner, Safe Chunk Quarantine, Regression Generator, and Human-Gated Fix Proposals.
"""

from collections import Counter
import csv
from datetime import datetime, timezone
import json
import logging
import os
import re
from typing import Any, Dict, Iterable, List, Optional, Set
from pydantic import BaseModel, Field

from src.utils.chroma import get_chroma_client
from src.utils.schemas import QaRubricRule, TaskTraceLog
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
    mock_chunks: Optional[List[Dict[str, Any]]] = None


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
    include_self_healed: bool = True,
) -> Optional[FlaggedTrace]:
    """Inspect a TaskTraceLog for warning/failure signals and classify its root cause."""
    reasons: List[str] = []
    if trace.status == "fail":
        reasons.append("status=fail")
    if any(tc.status == "error" for tc in trace.tool_calls):
        reasons.append("tool_error")
    if trace.faithfulness_score is not None and trace.faithfulness_score < 0.80:
        reasons.append(f"faithfulness={trace.faithfulness_score:.2f}<0.80")
    if include_self_healed and trace.self_healing_applied:
        draft1_score: Optional[float] = None
        for st in getattr(trace, "stage_timings", None) or []:
            for ev in getattr(st, "events", None) or []:
                if "Draft 1" in str(getattr(ev, "fn", "") or ""):
                    m_d1 = re.search(r"score=([0-9.]+)", str(getattr(ev, "detail", "") or ""))
                    if m_d1:
                        try:
                            draft1_score = float(m_d1.group(1))
                        except ValueError:
                            pass
        f_claims = list(getattr(trace, "flagged_claims", None) or [])
        has_contra = any(isinstance(fc, dict) and fc.get("category") == "direct_contradiction" for fc in f_claims)
        minor_polish_only = (
            draft1_score is not None
            and draft1_score >= 0.85
            and (trace.faithfulness_score is None or trace.faithfulness_score >= 0.85)
            and not has_contra
            and len(f_claims) <= 2
        )
        if not minor_polish_only:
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
        entry: Dict[str, Any] = {
            "trace_id": item.run_id,
            "query": item.query,
            "failure_category": item.failure_category,
            "reasons": item.reasons,
            "expected_behavior": expected_by_cat.get(item.failure_category, "pass all invariants"),
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        if item.mock_chunks is not None:
            entry["mock_chunks"] = item.mock_chunks
        existing.append(entry)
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


def load_qa_rubric(rubric_path: str = "data/qa_rubric.json") -> List[QaRubricRule]:
    """Load living QA rubric rules from JSON, tolerating missing or corrupt files."""
    if not rubric_path or not os.path.exists(rubric_path):
        return []
    try:
        with open(rubric_path, "r", encoding="utf-8") as f:
            raw = f.read().strip()
        if not raw:
            return []
        payload = json.loads(raw)
        if not isinstance(payload, list):
            return []
    except Exception as exc:
        logger.warning(f"Failed to read QA rubric {rubric_path}: {exc}")
        return []

    rules: List[QaRubricRule] = []
    for item in payload:
        try:
            rules.append(QaRubricRule.model_validate(item))
        except Exception as exc:
            logger.warning(f"Skipping invalid QA rubric rule in {rubric_path}: {exc}")
    return rules


def load_catalog_titles(catalog_path: str = "data/catalog.csv") -> Set[str]:
    """Load valid document_name and title strings from catalog.csv."""
    if not catalog_path or not os.path.exists(catalog_path):
        return set()
    titles: Set[str] = set()
    try:
        with open(catalog_path, "r", encoding="utf-8-sig", newline="") as f:
            reader = csv.DictReader(f)
            for row in reader:
                doc_name = str(row.get("document_name") or "").strip()
                title = str(row.get("title") or "").strip()
                if doc_name:
                    titles.add(doc_name)
                if title:
                    titles.add(title)
    except Exception as exc:
        logger.warning(f"Failed to load catalog titles from {catalog_path}: {exc}")
    return titles


def check_sanitizer_and_layout(final_answer: Optional[str]) -> List[str]:
    """Check final_answer for escaped pipes, table column mismatches, and leaked internal monologue."""
    if not final_answer:
        return []
    findings: List[str] = []

    if "\\|" in final_answer:
        findings.append("sanitizer_escaped_pipe: literal '\\|' found in final_answer")

    # Strip quoted paper excerpts / inline code / blockquotes so verbatim quotes don't false-trigger
    unquoted = re.sub(
        r"`[^`]*`|\"[^\"\n]*\"|\u201c[^\u201d\n]*\u201d|(?<!\w)'[^'\n]*'(?!\w)|(?<!\w)\u2018[^\u2019\n]*\u2019(?!\w)",
        " ",
        final_answer,
    )
    unquoted = "\n".join(ln for ln in unquoted.splitlines() if not ln.lstrip().startswith(">"))
    m_mono = re.search(
        r"(?:Let me |I now have |I have sufficient |I will now |I'll now |Now let me )[^\n]{0,80}",
        unquoted,
    )
    if m_mono:
        excerpt = m_mono.group(0).strip()
        findings.append(
            f"sanitizer_leaked_monologue: internal reasoning phrase leaked into final_answer ({excerpt!r})"
        )

    in_code_fence = False
    in_table = False
    expected_cols = 0
    table_mismatch_reported = False

    for line in final_answer.splitlines():
        stripped = line.strip()
        if stripped.startswith("```"):
            in_code_fence = not in_code_fence
            in_table = False
            expected_cols = 0
            continue
        if in_code_fence:
            continue

        if stripped.startswith("|"):
            if not stripped.endswith("|") or len(stripped) <= 1:
                if in_table and not table_mismatch_reported:
                    findings.append("layout_table_pipe_mismatch: unclosed markdown table row")
                    table_mismatch_reported = True
                in_table = False
                expected_cols = 0
                continue

            cols = len(stripped[1:-1].split("|"))
            if not in_table:
                in_table = True
                expected_cols = cols
                table_mismatch_reported = False
            elif cols != expected_cols and not table_mismatch_reported:
                findings.append(
                    f"layout_table_pipe_mismatch: expected {expected_cols} columns, got {cols}"
                )
                table_mismatch_reported = True
        else:
            in_table = False
            expected_cols = 0
            table_mismatch_reported = False

    return findings


def check_citation_integrity(trace: TaskTraceLog, catalog_titles: Iterable[str]) -> List[str]:
    """Verify citation_verified flag and check References entries against catalog titles/observed chunks."""
    findings: List[str] = []
    if not trace.citation_verified:
        findings.append("citation_unverified: trace citation_verified is False")

    answer = trace.final_answer or ""
    if not answer:
        return findings

    ref_match = re.search(r"(?im)^(?:#{1,6}\s*|\*\*)?references(?:\*\*)?:?\s*$", answer)
    if not ref_match:
        return findings

    known_titles = {str(t).strip().lower() for t in catalog_titles if str(t).strip()}
    observed_docs = {
        str(c.get("document_name", "")).strip().lower()
        for c in (trace.observed_chunks or [])
        if isinstance(c, dict)
        and str(c.get("document_name", "")).strip()
        and str(c.get("document_name", "")).strip().lower() != "unknown"
    }
    valid_refs = known_titles | observed_docs
    if not valid_refs:
        return findings

    ref_lines: List[str] = []
    raw_after = answer[ref_match.end():].splitlines()
    for idx, raw_line in enumerate(raw_after):
        stripped = raw_line.strip()
        if not stripped or stripped in ("---", "***"):
            continue
        if stripped.startswith("#"):
            break
        if re.match(r"^(?:\*?\((?:grounding|note|source)|note:|grounding note:|source note:)", stripped, re.IGNORECASE):
            continue
        if stripped.startswith("|") and stripped.endswith("|"):
            if re.fullmatch(r"[\|\s:\-]+", stripped):
                continue
            next_non_empty = next((ln.strip() for ln in raw_after[idx + 1:] if ln.strip()), "")
            if next_non_empty.startswith("|") and re.fullmatch(r"[\|\s:\-]+", next_non_empty):
                continue
        ref_lines.append(stripped)

    for ref_line in ref_lines:
        lower_line = ref_line.lower()
        if not any(ref in lower_line for ref in valid_refs):
            findings.append(
                f"citation_catalog_mismatch: reference entry does not match catalog or observed sources ({ref_line[:100]})"
            )
            break

    return findings


def check_rubric_rules(trace: TaskTraceLog, rubric_rules: Iterable[QaRubricRule]) -> List[str]:
    """Evaluate living qa_rubric.json regex_absent and regex_present rules against trace."""
    findings: List[str] = []
    answer = trace.final_answer
    cat_lower = (trace.failure_category or "").strip().lower()
    query_lower = (trace.query or "").lower()

    for rule in rubric_rules:
        if not rule.pattern:
            continue
        scope = (rule.applies_to or "all").strip().lower()
        if scope not in ("", "all", "*") and scope != cat_lower and scope not in query_lower:
            continue

        try:
            if rule.check_type == "regex_absent":
                if answer and re.search(rule.pattern, answer):
                    findings.append(
                        f"rubric_violation[{rule.rule_id}]: forbidden pattern matched ({rule.note or rule.pattern})"
                    )
            elif rule.check_type == "regex_present":
                if answer is not None and not re.search(rule.pattern, answer):
                    findings.append(
                        f"rubric_violation[{rule.rule_id}]: required pattern missing ({rule.note or rule.pattern})"
                    )
        except re.error as exc:
            logger.warning(f"Invalid regex in QA rubric rule {rule.rule_id}: {exc}")

    return findings
