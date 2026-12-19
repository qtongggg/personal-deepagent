from collections import Counter
from contextlib import asynccontextmanager
import json
import logging
import os
from pathlib import Path
import queue
import threading
import time
from typing import Any, Dict, List, Optional
import urllib.error
from fastapi import Body, FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, StreamingResponse
from pydantic import BaseModel, Field
from src.utils.chroma import get_chroma_client
from src.skills.catalog_skill import query_catalog_sql
from src.skills.ingestion.pipeline import download_url_to_temp_file, ingest_pdf_document
from src.skills.ingestion.schemas import IngestionReport
from src.skills.retriever_skill import retrieve_knowledge_chunks
from src.utils.schemas import AgentResponse

logger = logging.getLogger(__name__)

TEMPLATE_PATH = os.path.join(os.path.dirname(__file__), "templates", "viewer.html")
_DEFAULT_ERROR_TICKETS_PATH = Path(__file__).resolve().parent.parent / "logs" / "error_tickets.jsonl"


def _warmup_agent_cache() -> None:
    """Pre-compile and cache the default DeepAgent in background so Query #1 avoids setup cold start."""
    try:
        from src.agent import create_deep_research_agent
        create_deep_research_agent()
        logger.info("Pre-warmed default DeepAgent in _AGENT_CACHE.")
    except Exception as exc:
        logger.debug(f"Startup agent warmup skipped: {exc}")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    if not os.environ.get("PYTEST_CURRENT_TEST") and os.environ.get("DISABLE_STARTUP_WARMUP") != "1":
        threading.Thread(target=_warmup_agent_cache, daemon=True).start()
    yield


app = FastAPI(
    title="Personal DeepAgent API",
    description="Knowledge base, document chunk inspection, and autonomous deep research agent API.",
    version="0.1.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


class DocumentInfo(BaseModel):
    document_name: str
    title: Optional[str] = None
    author: Optional[str] = None
    year: Optional[Any] = None
    publisher: Optional[str] = None
    document_type: Optional[str] = None
    source_url: Optional[str] = None
    total_chunks: int = 0


class ChunkInfo(BaseModel):
    chunk_id: str
    document_name: str
    header_path: str
    chunk_content: str
    word_count: int


class IngestRequest(BaseModel):
    source: str
    threshold: float = Field(default=0.8, ge=0.0, le=1.0)


def run_ingestion_sync(source: str, threshold: float = 0.8) -> IngestionReport:
    """Execute synchronous document ingestion from URL or local file path."""
    source_clean = source.strip()
    is_url = source_clean.startswith("http://") or source_clean.startswith("https://")
    if is_url:
        try:
            temp_pdf = download_url_to_temp_file(source_clean)
        except urllib.error.HTTPError as e:
            raise HTTPException(status_code=400, detail=f"Failed to download arXiv paper (HTTP {e.code}): {e.reason}")
        except urllib.error.URLError as e:
            raise HTTPException(status_code=400, detail=f"Network error accessing URL: {e.reason}")
        except Exception as e:
            raise HTTPException(status_code=400, detail=f"Download failed: {str(e)}")

        try:
            return ingest_pdf_document(temp_pdf, source_url=source_clean, threshold=threshold)
        finally:
            if os.path.exists(temp_pdf):
                try:
                    os.remove(temp_pdf)
                except Exception:
                    pass
    else:
        if not os.path.exists(source_clean):
            raise HTTPException(status_code=404, detail=f"Local PDF file not found at: {source_clean}")
        return ingest_pdf_document(source_clean, threshold=threshold)


@app.post("/api/ingest", response_model=IngestionReport)
def ingest_document_endpoint(req: IngestRequest) -> IngestionReport:
    """Ingest an arXiv URL or local PDF paper into ChromaDB and catalog."""
    if not req.source or not req.source.strip():
        raise HTTPException(status_code=400, detail="Document source (URL or path) cannot be empty.")
    try:
        report = run_ingestion_sync(req.source, threshold=req.threshold)
        return report
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Ingestion error: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/health")
def health_check() -> Dict[str, str]:
    return {"status": "ok", "version": "0.1.0"}


@app.get("/api/telemetry")
def telemetry_snapshot(limit: int = Query(15, ge=1, le=100)) -> Dict[str, Any]:
    """Return System-1 telemetry, recent query tracking runs, and aggregate latency/token metrics."""
    from src.utils.decision_engine import get_decision_telemetry
    from src.utils.trace_logger import query_trace_logs_sql, read_task_traces

    summary: List[Dict[str, Any]] = []
    try:
        summary = query_trace_logs_sql(
            "SELECT status, COALESCE(failure_category, 'none') AS failure_category, "
            "COUNT(*) AS runs, ROUND(AVG(faithfulness_score), 3) AS avg_faithfulness, "
            "ROUND(AVG(total_latency_ms), 2) AS avg_latency_ms, "
            "ROUND(AVG(total_tokens), 1) AS avg_tokens "
            "FROM agent_runs GROUP BY 1, 2"
        )
    except Exception as exc:
        logger.debug(f"Trace telemetry query skipped: {exc}")

    traces = read_task_traces()
    total_runs = len(traces)
    total_tokens_all = sum(t.total_tokens for t in traces)
    avg_latency_ms = round(sum(t.total_latency_ms for t in traces) / total_runs, 2) if total_runs else 0.0
    avg_tokens = round(total_tokens_all / total_runs, 1) if total_runs else 0.0

    recent_runs = [
        {
            "run_id": t.run_id,
            "timestamp": t.timestamp,
            "source": t.source,
            "query": t.query,
            "total_latency_ms": t.total_latency_ms,
            "prompt_tokens": t.prompt_tokens,
            "completion_tokens": t.completion_tokens,
            "total_tokens": t.total_tokens,
            "stage_timings": [s.model_dump() for s in t.stage_timings],
            "faithfulness_score": t.faithfulness_score,
            "self_healing_applied": t.self_healing_applied,
            "decision_engine": t.decision_engine,
            "status": t.status,
        }
        for t in reversed(traces[-limit:])
    ]

    return {
        "decision_engine": get_decision_telemetry(),
        "trace_summary": summary,
        "totals": {
            "total_runs": total_runs,
            "avg_latency_ms": avg_latency_ms,
            "avg_tokens": avg_tokens,
            "total_tokens": total_tokens_all,
        },
        "recent_runs": recent_runs,
    }


class QueryRequest(BaseModel):
    query: str
    user_id: str = "default_user"
    enable_self_healing: bool = True


@app.post("/api/query", response_model=AgentResponse)
def run_normal_query_endpoint(req: QueryRequest) -> AgentResponse:
    """Execute a normal single-query agent turn with end-to-end latency and token tracking."""
    clean_q = req.query.strip()
    if not clean_q:
        raise HTTPException(status_code=400, detail="Query cannot be empty.")

    from src.agent import run_agent_turn
    return run_agent_turn(
        query=clean_q,
        user_id=req.user_id,
        enable_self_healing=req.enable_self_healing,
        trace_source="api_query",
    )


def _load_error_tickets(tickets_path: Path) -> List[Any]:
    """Read ErrorTicket entries from a JSONL file, ignoring missing or corrupt lines."""
    from src.utils.schemas import ErrorTicket

    if not tickets_path.exists():
        return []
    tickets: List[ErrorTicket] = []
    with tickets_path.open("r", encoding="utf-8") as f:
        for raw in f:
            line = raw.strip()
            if not line:
                continue
            try:
                tickets.append(ErrorTicket.model_validate(json.loads(line)))
            except Exception as exc:
                logger.debug(f"Skipping corrupt error ticket line in {tickets_path}: {exc}")
    return tickets


@app.get("/api/harness/status")
def harness_status_endpoint() -> Dict[str, Any]:
    """Return current Harness Engineering ticket, KB overlay, and decision memory counts."""
    from src.utils.harness_memory import load_decisions
    from src.utils.kb_sync import (
        _DEFAULT_ENRICHMENTS_PATH,
        _DEFAULT_HINTS_PATH,
        _load_overlay_items,
        _resolve_overlay_path,
    )
    from src.utils.schemas import ChunkEnrichment, QueryHint

    tickets_path = _resolve_overlay_path(None, "ERROR_TICKETS_PATH", _DEFAULT_ERROR_TICKETS_PATH)
    tickets = _load_error_tickets(tickets_path)

    open_tickets = sum(1 for t in tickets if t.status.strip().upper() in {"OPEN", "REOPENED"})
    pr_open_tickets = sum(1 for t in tickets if t.status.strip().upper() == "PR_OPEN")
    needs_human_tickets = sum(1 for t in tickets if t.status.strip().upper() == "NEEDS_HUMAN")

    hints_path = _resolve_overlay_path(None, "QUERY_HINTS_PATH", _DEFAULT_HINTS_PATH)
    enrichments_path = _resolve_overlay_path(None, "CHUNK_ENRICHMENTS_PATH", _DEFAULT_ENRICHMENTS_PATH)
    query_hints = _load_overlay_items(hints_path, QueryHint)
    chunk_enrichments = _load_overlay_items(enrichments_path, ChunkEnrichment)

    memory_dir = os.environ.get("HARNESS_MEMORY_DIR", "").strip() or None
    decisions_text = load_decisions(memory_dir=memory_dir)
    decisions_count = len([ln for ln in decisions_text.splitlines() if ln.strip()])

    return {
        "open_tickets": open_tickets,
        "pr_open_tickets": pr_open_tickets,
        "needs_human_tickets": needs_human_tickets,
        "query_hints_count": len(query_hints),
        "chunk_enrichments_count": len(chunk_enrichments),
        "decisions_count": decisions_count,
        "recent_tickets": [t.model_dump() for t in reversed(tickets[-10:])],
    }


class QaRunRequest(BaseModel):
    decision_eval: bool = False
    include_probes: bool = False


@app.post("/api/qa/run")
def run_qa_audit_endpoint(req: Optional[QaRunRequest] = Body(default=None)) -> Dict[str, Any]:
    """Run QA audit on pending traces and return audit summary counts."""
    from scripts.qa_agent import audit_pending_traces

    payload = req or QaRunRequest()
    kwargs: Dict[str, Any] = {"decision_eval": payload.decision_eval}
    if payload.include_probes:
        kwargs["include_probes"] = True
    tickets_override = os.environ.get("ERROR_TICKETS_PATH", "").strip()
    if tickets_override:
        kwargs["tickets_path"] = tickets_override
    memory_override = os.environ.get("HARNESS_MEMORY_DIR", "").strip()
    if memory_override:
        kwargs["memory_dir"] = memory_override

    return audit_pending_traces(**kwargs)


@app.get("/", response_class=HTMLResponse)
def get_viewer_page() -> HTMLResponse:
    """Serve the interactive single-page Chunk Studio UI."""
    if not os.path.exists(TEMPLATE_PATH):
        raise HTTPException(status_code=404, detail="Viewer template not found.")
    with open(TEMPLATE_PATH, "r", encoding="utf-8") as f:
        html = f.read()
    return HTMLResponse(content=html)


@app.get("/api/documents", response_model=List[DocumentInfo])
def get_documents(only_with_chunks: bool = True) -> List[DocumentInfo]:
    """List stored documents. By default, only returns documents with stored chunks in ChromaDB."""
    client = get_chroma_client()
    collection = client.get_or_create_collection("document_knowledge")

    chroma_data = collection.get()
    counts = Counter()
    for meta in chroma_data.get("metadatas", []):
        meta = meta or {}
        doc = meta.get("document_name")
        if doc:
            counts[doc] += 1

    catalog_rows = {}
    try:
        raw_catalog = query_catalog_sql("SELECT * FROM catalog")
        for row in raw_catalog:
            doc_name = row.get("document_name")
            if doc_name:
                catalog_rows[doc_name] = row
    except Exception as e:
        logger.warning(f"Could not read catalog.csv: {e}")

    # Only list documents that actually have chunks in ChromaDB
    if only_with_chunks:
        all_names = sorted([name for name, count in counts.items() if count > 0])
    else:
        all_names = sorted(list(set(counts.keys()) | set(catalog_rows.keys())))

    documents: List[DocumentInfo] = []
    for name in all_names:
        meta = catalog_rows.get(name, {})
        documents.append(
            DocumentInfo(
                document_name=name,
                title=meta.get("title") or name,
                author=meta.get("author") or "Unknown",
                year=meta.get("year"),
                publisher=meta.get("publisher"),
                document_type=meta.get("document_type"),
                source_url=meta.get("source_url"),
                total_chunks=counts.get(name, 0),
            )
        )

    return documents


@app.get("/api/documents/{document_name}/chunks", response_model=List[ChunkInfo])
def get_document_chunks(document_name: str) -> List[ChunkInfo]:
    """Retrieve all chunks belonging to a specific document."""
    client = get_chroma_client()
    collection = client.get_or_create_collection("document_knowledge")

    results = collection.get(where={"document_name": document_name})
    if not results or not results.get("ids"):
        raise HTTPException(status_code=404, detail=f"Document '{document_name}' not found.")

    chunks: List[ChunkInfo] = []
    for cid, doc, meta in zip(results["ids"], results["documents"], results["metadatas"]):
        meta = meta or {}
        clean_words = len((doc or "").split())
        chunks.append(
            ChunkInfo(
                chunk_id=cid,
                document_name=meta.get("document_name", document_name),
                header_path=meta.get("header_path", "/"),
                chunk_content=doc or "",
                word_count=clean_words,
            )
        )

    # Sort chunks deterministically by chunk_id
    chunks.sort(key=lambda c: c.chunk_id)
    return chunks


@app.get("/api/search")
def semantic_search(
    q: str = Query(..., description="Query text"),
    document_name: Optional[str] = Query(None, description="Optional document name filter"),
    top_k: int = Query(5, ge=1, le=25, description="Number of results to retrieve"),
) -> List[Dict[str, Any]]:
    """Perform semantic vector retrieval on the knowledge base."""
    clean_q = q.strip()
    if not clean_q:
        raise HTTPException(status_code=400, detail="Search query cannot be empty.")

    chunks = retrieve_knowledge_chunks(query=clean_q, top_k=top_k, document_filter=document_name)
    return chunks


class ArenaRequest(BaseModel):
    query: str
    mode: str = "auto"


class ArenaResponse(BaseModel):
    scenario_name: str
    query: str
    naive_rag: Dict[str, Any]
    deepagent: Dict[str, Any]
    token_reduction_pct: float
    speedup_ratio: float


def _find_cached_arena_preset(clean_q: str, mode: str) -> Optional[ArenaResponse]:
    """Return a matching cached benchmark preset if mode allows and query matches."""
    benchmark_json_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), "data", "benchmark_results.json")
    if mode not in ("auto", "preset") or not os.path.exists(benchmark_json_path):
        return None
    try:
        with open(benchmark_json_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        clean_lower = clean_q.lower()
        for item in data:
            item_q = item.get("query", "").lower()
            if clean_lower in item_q or item_q in clean_lower:
                return ArenaResponse(**item)
            if "react" in clean_lower and "reflexion" in clean_lower and "react" in item_q:
                return ArenaResponse(**item)
            if "toolformer" in clean_lower and "toolformer" in item_q:
                return ArenaResponse(**item)
    except Exception as e:
        logger.warning(f"Error reading cached benchmark results: {e}")
    return None


@app.post("/api/arena", response_model=ArenaResponse)
def arena_compare_endpoint(req: ArenaRequest) -> ArenaResponse:
    """Run or fetch a head-to-head comparison between Naive RAG and DeepAgent."""
    clean_q = req.query.strip()
    if not clean_q:
        raise HTTPException(status_code=400, detail="Query cannot be empty.")

    cached = _find_cached_arena_preset(clean_q, req.mode)
    if cached is not None:
        return cached

    from scripts.benchmark_comparison import compare_approaches
    comp = compare_approaches(scenario_name="Live Arena Query", query=clean_q)
    return ArenaResponse(**comp.model_dump())


@app.post("/api/arena/stream")
def arena_stream_endpoint(req: ArenaRequest) -> StreamingResponse:
    """Stream live thinking steps and parallel evaluation updates via Server-Sent Events (SSE)."""
    clean_q = req.query.strip()
    if not clean_q:
        raise HTTPException(status_code=400, detail="Query cannot be empty.")

    def _sse(payload: Dict[str, Any]) -> str:
        return f"data: {json.dumps(payload, default=str)}\n\n"

    cached = _find_cached_arena_preset(clean_q, req.mode)
    if cached is not None:
        print(f"[API:/api/arena/stream] preset match for query={clean_q[:80]!r}", flush=True)
        def preset_generator():
            for step in cached.naive_rag.get("execution_steps", []):
                yield _sse({"event": "step", "side": "naive", "step": step})
                time.sleep(0.12)
            for step in cached.deepagent.get("execution_steps", []):
                yield _sse({"event": "step", "side": "deepagent", "step": step})
                time.sleep(0.16)
            yield _sse({"event": "complete", "data": cached.model_dump()})

        return StreamingResponse(preset_generator(), media_type="text/event-stream")

    print(f"[API:/api/arena/stream] live run for query={clean_q[:80]!r}", flush=True)
    event_queue: "queue.Queue[Optional[Dict[str, Any]]]" = queue.Queue()

    def _worker() -> None:
        try:
            from scripts.benchmark_comparison import compare_approaches
            comp = compare_approaches(
                scenario_name="Live Arena Query",
                query=clean_q,
                on_event=lambda ev: event_queue.put(ev),
            )
            event_queue.put({"event": "complete", "data": comp.model_dump()})
        except Exception as exc:
            logger.error(f"Live Arena stream error: {exc}", exc_info=True)
            event_queue.put({"event": "error", "detail": str(exc)})
        finally:
            event_queue.put(None)

    threading.Thread(target=_worker, daemon=True).start()

    def live_generator():
        while True:
            try:
                item = event_queue.get(timeout=15)
            except queue.Empty:
                yield ": keepalive\n\n"
                continue
            if item is None:
                break
            yield _sse(item)

    return StreamingResponse(live_generator(), media_type="text/event-stream")

