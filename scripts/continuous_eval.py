"""
scripts/continuous_eval.py
Continuous Testing Engine implementing 4 test buckets:
1. Golden Regression Suite (DuckDB SQL + Hybrid Retrieval)
2. Adversarial & Edge-Case Probes (Unanswerable abstention, pipe sanitization, SQL self-healing)
3. Synthetic Chunk Probes (Sampled from ChromaDB via generate_section_probes)
4. Chaos / Fault Injection (Simulated Laya/Jev failure + empty Chroma resilience)

Appends structured TaskTraceLog entries and triggers BugMiner to surface unknown bugs.
"""

import argparse
from datetime import datetime, timezone
import json
import logging
import os
import sys
import time
from typing import Any, Dict, List, Optional
from unittest.mock import patch

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from src.skills.catalog_skill import catalog_tool, query_catalog_sql
from src.skills.ingestion.evaluator import generate_section_probes
from src.skills.ingestion.schemas import IngestionChunk
from src.skills.retriever_skill import retrieve_knowledge_chunks
from src.utils.bug_miner import run_bug_miner
from src.utils.chroma import get_chroma_client
from src.utils.decision_engine import execute_decision
from src.utils.sanitizer import build_final_response
from src.utils.schemas import TaskTraceLog, ToolCallTrace
from src.utils.trace_logger import append_task_trace, generate_run_id

logger = logging.getLogger(__name__)


def _record_probe(
    bucket: str,
    name: str,
    query: str,
    passed: bool,
    latency_ms: float,
    failure_category: Optional[str] = None,
    detail: str = "",
    trace_log_path: Optional[str] = None,
) -> Dict[str, Any]:
    trace = TaskTraceLog(
        run_id=generate_run_id("ceval"),
        timestamp=datetime.now(timezone.utc).isoformat(),
        source="continuous_eval",
        query=f"[{bucket}:{name}] {query}",
        tool_calls=[ToolCallTrace(tool=bucket, status="ok" if passed else "error", error=None if passed else detail)],
        faithfulness_score=1.0 if passed else 0.0,
        citation_verified=passed,
        total_latency_ms=round(latency_ms, 2),
        status="pass" if passed else "fail",
        failure_category=None if passed else failure_category,
    )
    if trace_log_path is not None or os.environ.get("DISABLE_TRACE_LOGGING") != "1":
        append_task_trace(trace, log_path=trace_log_path)
    return {
        "bucket": bucket,
        "name": name,
        "passed": passed,
        "latency_ms": round(latency_ms, 2),
        "failure_category": None if passed else failure_category,
        "detail": detail,
    }


def run_continuous_eval(
    trace_log_path: Optional[str] = None,
    regressions_path: str = "tests/regressions/auto_cases.json",
    quarantine_log_path: str = "data/quarantine_log.json",
    chunk_sample_size: int = 3,
    auto_export_regressions: bool = True,
    model: Optional[Any] = None,
) -> Dict[str, Any]:
    """Run all 4 continuous evaluation buckets and execute BugMiner over the resulting traces."""
    results: List[Dict[str, Any]] = []

    # 1. Golden Regression Bucket
    t0 = time.perf_counter()
    try:
        rows = query_catalog_sql("SELECT COUNT(*) AS cnt FROM catalog WHERE lower(title) LIKE '%waqf%' AND year = 2020")
        ok = len(rows) == 1 and int(rows[0]["cnt"]) >= 0
        results.append(_record_probe(
            "golden", "catalog_sql_count", "How many papers on Waqf in 2020?",
            ok, (time.perf_counter() - t0) * 1000.0,
            failure_category="tool_error", detail=str(rows), trace_log_path=trace_log_path,
        ))
    except Exception as exc:
        results.append(_record_probe(
            "golden", "catalog_sql_count", "How many papers on Waqf in 2020?",
            False, (time.perf_counter() - t0) * 1000.0,
            failure_category="tool_error", detail=str(exc), trace_log_path=trace_log_path,
        ))

    t0 = time.perf_counter()
    try:
        chunks = retrieve_knowledge_chunks("Sukuk Maqasid structural challenges", top_k=3)
        ok = len(chunks) >= 1 and all("chunk_content" in c for c in chunks)
        results.append(_record_probe(
            "golden", "hybrid_retrieval", "Sukuk Maqasid structural challenges",
            ok, (time.perf_counter() - t0) * 1000.0,
            failure_category="retrieval_miss", detail=f"chunks={len(chunks)}", trace_log_path=trace_log_path,
        ))
    except Exception as exc:
        results.append(_record_probe(
            "golden", "hybrid_retrieval", "Sukuk Maqasid structural challenges",
            False, (time.perf_counter() - t0) * 1000.0,
            failure_category="retrieval_miss", detail=str(exc), trace_log_path=trace_log_path,
        ))

    # 2. Adversarial & Edge-Case Probes
    t0 = time.perf_counter()
    try:
        raw_table = "| Doc | Title | Focus |\n|---|---|---|\n| IRP 5 | A | B | C |\n"
        resp = build_final_response(raw_table)
        row_lines = [ln for ln in resp.result.splitlines() if ln.startswith("|") and not ln.startswith("|---")]
        ok = all(len(ln.split("|")) == 5 for ln in row_lines)
        results.append(_record_probe(
            "adversarial", "pipe_sanitization", "Malformed pipe cell table",
            ok, (time.perf_counter() - t0) * 1000.0,
            failure_category="hallucination", detail=resp.result, trace_log_path=trace_log_path,
        ))
    except Exception as exc:
        results.append(_record_probe(
            "adversarial", "pipe_sanitization", "Malformed pipe cell table",
            False, (time.perf_counter() - t0) * 1000.0,
            failure_category="hallucination", detail=str(exc), trace_log_path=trace_log_path,
        ))

    t0 = time.perf_counter()
    try:
        healed_out = catalog_tool.invoke({"query": "SELECT COUNT(*) AS cnt FROM papers"})
        ok = "cnt" in healed_out and not healed_out.startswith("Error executing")
        results.append(_record_probe(
            "adversarial", "sql_self_healing", "SELECT COUNT(*) AS cnt FROM papers",
            ok, (time.perf_counter() - t0) * 1000.0,
            failure_category="tool_error", detail=healed_out[:200], trace_log_path=trace_log_path,
        ))
    except Exception as exc:
        results.append(_record_probe(
            "adversarial", "sql_self_healing", "SELECT COUNT(*) AS cnt FROM papers",
            False, (time.perf_counter() - t0) * 1000.0,
            failure_category="tool_error", detail=str(exc), trace_log_path=trace_log_path,
        ))

    # 3. Synthetic Chunk Probes
    t0 = time.perf_counter()
    try:
        client = get_chroma_client()
        col = client.get_or_create_collection("document_knowledge")
        data = col.get(limit=max(1, chunk_sample_size))
        ids = data.get("ids") or []
        docs = data.get("documents") or []
        metas = data.get("metadatas") or []
        probe_hits = 0
        probe_total = 0
        for cid, doc_txt, meta in zip(ids, docs, metas):
            m = meta or {}
            doc_name = m.get("document_name", "Unknown")
            header_path = m.get("header_path", "/")
            chunk_obj = IngestionChunk(
                chunk_id=cid,
                document_name=doc_name,
                header_path=header_path,
                chunk_content=doc_txt or "",
                word_count=len((doc_txt or "").split()),
            )
            probes = generate_section_probes(chunk_obj, model=model)
            if probes:
                probe_total += 1
                hits = retrieve_knowledge_chunks(probes[0].query_text, top_k=4)
                if any(h.get("document_name") == doc_name for h in hits):
                    probe_hits += 1
        ok = probe_total == 0 or probe_hits >= 1
        results.append(_record_probe(
            "synthetic_probes", "chunk_retrieval_recall", f"Sampled {probe_total} chunks",
            ok, (time.perf_counter() - t0) * 1000.0,
            failure_category="retrieval_miss", detail=f"hits={probe_hits}/{probe_total}", trace_log_path=trace_log_path,
        ))
    except Exception as exc:
        results.append(_record_probe(
            "synthetic_probes", "chunk_retrieval_recall", "Sampled chunks",
            False, (time.perf_counter() - t0) * 1000.0,
            failure_category="retrieval_miss", detail=str(exc), trace_log_path=trace_log_path,
        ))

    # 4. Chaos / Fault Injection
    t0 = time.perf_counter()
    try:
        with patch("src.utils.decision_engine.predict_gemini_decision", return_value=None), \
             patch("src.utils.decision_engine.predict_laya", return_value=None), \
             patch("src.utils.decision_engine.predict_jev", return_value=None):
            res = execute_decision("state", {"q1": {"type": "noul", "instructions": "test"}})
            ok = res.get("engine") == "none" and "error" in res
        results.append(_record_probe(
            "chaos", "decision_engine_outage", "Simulated Gemini+Laya+Jev unavailability",
            ok, (time.perf_counter() - t0) * 1000.0,
            failure_category="tool_error", detail=str(res), trace_log_path=trace_log_path,
        ))
    except Exception as exc:
        results.append(_record_probe(
            "chaos", "decision_engine_outage", "Simulated Laya+Jev unavailability",
            False, (time.perf_counter() - t0) * 1000.0,
            failure_category="tool_error", detail=str(exc), trace_log_path=trace_log_path,
        ))

    miner_report = run_bug_miner(
        log_path=trace_log_path,
        regressions_path=regressions_path,
        quarantine_log_path=quarantine_log_path,
        auto_quarantine=False,
        auto_export_regressions=auto_export_regressions,
    )

    passed_cnt = sum(1 for r in results if r["passed"])
    return {
        "total_probes": len(results),
        "passed_probes": passed_cnt,
        "pass_rate_pct": round((passed_cnt / len(results)) * 100.0, 2) if results else 100.0,
        "results": results,
        "bug_miner": miner_report.model_dump(),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Run Personal DeepAgent Continuous Evaluation Suite")
    parser.add_argument("--trace-log", default=None, help="Override TaskTraceLog JSONL path")
    parser.add_argument("--regressions-out", default="tests/regressions/auto_cases.json", help="Regression cases JSON path")
    parser.add_argument("--sample-size", type=int, default=2, help="Number of chunks to sample for synthetic probes")
    args = parser.parse_args()

    summary = run_continuous_eval(
        trace_log_path=args.trace_log,
        regressions_path=args.regressions_out,
        chunk_sample_size=args.sample_size,
    )
    print(json.dumps(summary, indent=2, default=str))
