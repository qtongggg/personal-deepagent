import contextvars
from datetime import datetime, timezone
import json
import logging
import os
import threading
import time
from typing import Any, Dict, List, Optional, Tuple
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.tools import tool
import deepagents

from src.prompt import load_system_prompt
from src.utils.models import get_default_model
from src.skills.registry import get_skill_registry
from src.skills.catalog_skill import catalog_tool
from src.skills.ingestion.pipeline import ingest_document_tool
from src.skills.memory_skill import add_memory_tool, search_memory_tool
from src.skills.retriever_skill import reset_retrieval_budget, retriever_tool
from src.skills.code_dissector_skill import code_dissector
from src.utils.query_tracker import (
    QueryTracker,
    attach_stage_events,
    count_tokens,
    format_tracking_summary,
    run_agent_with_trace,
)
from src.utils.harness_memory import load_decisions
from src.utils.sanitizer import build_final_response
from src.utils.schemas import AgentResponse, StageEvent, TaskTraceLog
from src.utils.self_healing import (
    extract_last_ai_text,
    run_closed_loop_self_healing,
)
from src.utils.trace_logger import append_task_trace, generate_run_id

from pathlib import Path

logger = logging.getLogger(__name__)

_TODOS_VAR: contextvars.ContextVar[Optional[List[str]]] = contextvars.ContextVar("agent_todos", default=None)
_TODO_WRITE_COUNT: contextvars.ContextVar[Optional[List[int]]] = contextvars.ContextVar("agent_todo_write_count", default=None)
_AGENT_CACHE: Dict[Tuple[Any, ...], Any] = {}
_AGENT_CACHE_LOCK = threading.Lock()


def _get_or_create_todos() -> List[str]:
    items = _TODOS_VAR.get()
    if items is None:
        items = []
        _TODOS_VAR.set(items)
    return items


def reset_todos() -> None:
    """Reset the per-run context-local todo list and write counter."""
    _TODOS_VAR.set([])
    _TODO_WRITE_COUNT.set([0])


def clear_agent_cache() -> None:
    """Clear compiled DeepAgent instances from the in-process cache."""
    with _AGENT_CACHE_LOCK:
        _AGENT_CACHE.clear()


@tool("list_available_skills")
def list_available_skills() -> str:
    """List all modular skills available to Personal DeepAgent with triggers and tool names.
    Call this tool when planning tasks or when determining which specialized skill can fulfill the user's intent.
    """
    registry = get_skill_registry()
    manifest = registry.get_skill_manifest()
    lines = ["# Available Modular Skills\n"]
    for s in manifest:
        lines.append(f"### Skill: `{s['name']}`")
        lines.append(f"- **Description**: {s['description']}")
        lines.append(f"- **Tools Provided**: {', '.join(s['tools'])}")
        if s.get("triggers"):
            lines.append(f"- **Sample Triggers**: {', '.join(repr(t) for t in s['triggers'][:3])}")
        if s.get("cli_commands"):
            lines.append(f"- **CLI Command**: `{s['cli_commands'][0]}`")
        lines.append("")
    return "\n".join(lines).strip()


@tool("read_skill_spec")
def read_skill_spec(skill_name: str) -> str:
    """Read the full formal SKILL.md specification and operational rules for any skill on-demand.
    Use this to inspect exact tool schemas, SQL database columns, and invariants before executing actions.
    Available skills include: 'catalog_skill', 'retriever_skill', 'memory_skill', 'ingestion_skill', 'code_dissector_skill'.
    """
    registry = get_skill_registry()
    return registry.get_skill_spec(skill_name)


@tool("execute_skill_tool")
def execute_skill_tool(tool_name: str, parameters: Any = None) -> str:
    """Dynamically execute a tool discovered from a SKILL.md specification.
    Pass the tool_name (e.g. 'catalog_query', 'knowledge_retriever', 'search_memory') and its parameters.
    """
    registry = get_skill_registry()
    params = parameters or {}
    res = registry.execute_tool(tool_name, params)
    if isinstance(res, (dict, list)):
        return json.dumps(res, indent=2, default=str)
    return str(res)


@tool("todo_write")
def todo_write(todos: Any) -> str:
    """Record or update research plan tasks and to-do items. Pass each task on a new line or as a list."""
    raw_cap = os.environ.get("MAX_TODO_WRITES", "1").strip()
    try:
        cap = int(raw_cap)
    except ValueError:
        cap = 1
    counter = _TODO_WRITE_COUNT.get()
    if counter is None:
        counter = [0]
        _TODO_WRITE_COUNT.set(counter)
    if cap > 0 and counter[0] >= cap:
        return (
            f"Todo plan already recorded this turn ({counter[0]}/{cap}). "
            "Do NOT call todo_write again — synthesize your final answer directly from gathered evidence."
        )

    parsed_todos = todos
    if isinstance(todos, str):
        stripped = todos.strip()
        if stripped.startswith("[") and stripped.endswith("]"):
            try:
                loaded = json.loads(stripped)
                if isinstance(loaded, list):
                    parsed_todos = loaded
            except Exception:
                pass

    if isinstance(parsed_todos, list):
        items = [str(item).strip() for item in parsed_todos if str(item).strip()]
    else:
        items = [item.strip() for item in str(parsed_todos).split("\n") if item.strip()]
    current = _get_or_create_todos()
    current[:] = items
    counter[0] += 1
    joined = " ".join(items).lower()
    if items and any(marker in joined for marker in ("done", "completed", "complete", "✓", "[x]")):
        return f"Updated todo list with {len(current)} items. All checks noted — synthesize your final answer now without calling todo_write again."
    return f"Updated todo list with {len(current)} items."


@tool("write_to_dos")
def write_to_dos(todos: Any) -> str:
    """Record or update research plan tasks and to-do items. Pass each task on a new line or as a list."""
    return todo_write.invoke({"todos": todos})


@tool("todo_read")
def todo_read() -> str:
    """Read the current research to-do list."""
    items = _TODOS_VAR.get() or []
    if not items:
        return "Todo list is currently empty."
    return "\n".join(f"- {item}" for item in items)





def get_agent_tools(mode: str = "hybrid") -> List[Any]:
    meta_tools = [
        list_available_skills,
        read_skill_spec,
        execute_skill_tool,
        todo_write,
        write_to_dos,
        todo_read,
    ]
    if mode == "dynamic":
        # Pure Paradigm 2: Meta-tools only, zero domain tool schema bloat
        return meta_tools
    else:
        # Hybrid Paradigm 1.5/2: Meta-tools + pre-bound domain tools (100% backward compatible)
        return meta_tools + [
            catalog_tool,
            retriever_tool,
            search_memory_tool,
            add_memory_tool,
            ingest_document_tool,
            code_dissector,
        ]


def _get_file_mtime(path: Path) -> float:
    """Return file modification timestamp for cache invalidation."""
    try:
        return path.stat().st_mtime if path.exists() else 0.0
    except OSError:
        return 0.0


def _get_agent_md_mtime() -> float:
    """Return AGENT.md modification timestamp for cache invalidation."""
    return _get_file_mtime(Path(__file__).resolve().parent.parent / "AGENT.md")


def _get_decisions_md_mtime() -> float:
    """Return memory/decisions.md modification timestamp for cache invalidation."""
    return _get_file_mtime(Path(__file__).resolve().parent.parent / "memory" / "decisions.md")


def create_deep_research_agent(
    model: Optional[BaseChatModel] = None,
    tools: Optional[List[Any]] = None,
    mode: str = "hybrid",
):
    """Compile and assemble the autonomous DeepAgent with its skill suite (cached for live models)."""
    active_model = model or get_default_model()
    llm_type = getattr(active_model, "_llm_type", "")
    cacheable = (
        tools is None
        and isinstance(active_model, BaseChatModel)
        and llm_type not in ("mock-chat-model", "fake-list-chat-model")
    )

    if cacheable:
        model_id = (
            getattr(active_model, "model_name", None)
            or getattr(active_model, "model", None)
            or llm_type
        )
        cache_key = (
            type(active_model).__name__,
            str(model_id),
            mode,
            _get_agent_md_mtime(),
            _get_decisions_md_mtime(),
        )
        with _AGENT_CACHE_LOCK:
            cached = _AGENT_CACHE.get(cache_key)
        if cached is not None:
            return cached

    system_prompt = build_system_prompt()

    active_tools = tools if tools is not None else get_agent_tools(mode=mode)
    agent = deepagents.create_deep_agent(
        model=active_model,
        tools=active_tools,
        system_prompt=system_prompt,
    )

    if cacheable:
        with _AGENT_CACHE_LOCK:
            _AGENT_CACHE[cache_key] = agent
    return agent


def build_system_prompt() -> str:
    """Build full system prompt including active Tier-1 harness invariants from memory/decisions.md."""
    system_prompt = load_system_prompt()
    active_decisions = load_decisions().strip()
    if active_decisions:
        if len(active_decisions) > 1500:
            tail = active_decisions[-1500:]
            nl_idx = tail.find("\n")
            if nl_idx != -1 and nl_idx < len(tail) - 1:
                tail = tail[nl_idx + 1 :]
            decisions_block = tail.lstrip("\n")
        else:
            decisions_block = active_decisions
        system_prompt = (
            f"{system_prompt}\n\n=== ACTIVE HARNESS INVARIANTS ===\n"
            f"{decisions_block}"
        )
    return system_prompt


def _record_run_trace(
    *,
    run_id: str,
    trace_source: str,
    query: str,
    outcome: Any,
    agent_response: AgentResponse,
    tracking: Any,
    trace_log_path: Optional[str] = None,
) -> None:
    """Persist a structured TaskTraceLog entry with end-to-end latency, stage timings, and token usage."""
    if not trace_log_path and os.environ.get("DISABLE_TRACE_LOGGING") == "1":
        return
    try:
        has_tool_err = any(t.status == "error" for t in outcome.tool_traces)
        citation_ok = not (outcome.observed_chunks and not agent_response.references)
        failure_category = None
        status = "pass"
        if outcome.loop_detected:
            failure_category = "planner_loop"
            status = "fail"
        elif has_tool_err:
            failure_category = "tool_error"
            status = "fail"
        elif outcome.faithfulness_score is not None and outcome.faithfulness_score < 0.80:
            failure_category = "hallucination"
            status = "fail"

        compact_chunks = [
            {
                "chunk_id": c.get("chunk_id"),
                "document_name": c.get("document_name"),
                "header_path": c.get("header_path"),
                "chunk_content": str(c.get("chunk_content") or "")[:600],
                "rerank_score": c.get("rerank_score"),
            }
            for c in (outcome.observed_chunks or [])
            if isinstance(c, dict)
        ]

        init_faith = getattr(outcome, "initial_faithfulness", None)
        flagged_claims = [
            {
                "statement": str(getattr(fc, "statement", "") or "")[:180],
                "category": getattr(fc, "category", None),
                "reason": str(getattr(fc, "reason", "") or "")[:120],
            }
            for fc in list(getattr(init_faith, "unsupported_claims", None) or [])[:6]
        ]

        evidence_gate_signals = [
            {
                "document_name": c.get("document_name"),
                "engine": c["evidence_gate"].get("engine"),
                "sufficiency_prob": c["evidence_gate"].get("sufficiency_prob"),
                "sufficient": c["evidence_gate"].get("sufficient"),
                "conflict_prob": c["evidence_gate"].get("conflict_prob"),
                "has_conflict": c["evidence_gate"].get("has_conflict"),
            }
            for c in (outcome.observed_chunks or [])
            if isinstance(c, dict) and isinstance(c.get("evidence_gate"), dict)
        ][:6]

        trace = TaskTraceLog(
            run_id=run_id,
            timestamp=datetime.now(timezone.utc).isoformat(),
            source=trace_source,
            query=query,
            skills_loaded=outcome.skills_loaded,
            tool_calls=outcome.tool_traces,
            retrieved_chunk_ids=[str(c.get("chunk_id", "")) for c in outcome.observed_chunks if c.get("chunk_id")],
            decision_engine=outcome.decision_engine,
            decision_elapsed_ms=outcome.decision_elapsed_ms,
            faithfulness_score=outcome.faithfulness_score,
            flagged_claims=flagged_claims,
            evidence_gate_signals=evidence_gate_signals,
            answer_relevance_score=outcome.answer_relevance_score,
            self_healing_applied=outcome.self_healing_applied,
            healing_strategy=outcome.healing_strategy,
            citation_verified=citation_ok,
            loop_detected=outcome.loop_detected,
            total_latency_ms=tracking.total_latency_ms,
            prompt_tokens=tracking.prompt_tokens,
            completion_tokens=tracking.completion_tokens,
            total_tokens=tracking.total_tokens,
            stage_timings=tracking.stage_timings,
            status=status,
            failure_category=failure_category,
            final_answer=(agent_response.result or "")[:4000] or None,
            observed_chunks=compact_chunks,
        )
        append_task_trace(trace, log_path=trace_log_path)
    except Exception as exc:
        logger.debug(f"Trace logging skipped: {exc}")


def run_agent_turn(
    query: str,
    user_id: str = "default_user",
    agent: Optional[Any] = None,
    model: Optional[BaseChatModel] = None,
    mode: str = "hybrid",
    enable_self_healing: bool = True,
    max_healing_retries: int = 1,
    trace_source: str = "agent_turn",
    trace_log_path: Optional[str] = None,
) -> AgentResponse:
    """Run an autonomous DeepAgent turn, tracking end-to-end latency, stage timings, tokens, and trace logs."""
    run_id = generate_run_id()
    tracker = QueryTracker(run_id=run_id)
    setup_events: List[StageEvent] = []
    active_model = model or (get_default_model() if agent is None else None)

    with tracker.stage("agent_setup", detail=f"mode={mode}"):
        t0 = time.perf_counter()
        reset_todos()
        reset_retrieval_budget()
        setup_events.append(
            StageEvent(
                fn="reset_todos",
                detail="cleared per-run todo checklist",
                elapsed_ms=round((time.perf_counter() - t0) * 1000.0, 2),
            )
        )
        t1 = time.perf_counter()
        if agent is None:
            agent = create_deep_research_agent(model=active_model, mode=mode)
        setup_events.append(
            StageEvent(
                fn="create_deep_research_agent",
                detail=f"mode={mode}",
                elapsed_ms=round((time.perf_counter() - t1) * 1000.0, 2),
            )
        )

    user_prompt = f"[User Context: user_id={user_id}]\n{query}"
    with tracker.stage("agent_execution"):
        messages, exec_events = run_agent_with_trace(agent, user_prompt)
    t_ext = time.perf_counter()
    raw_text = extract_last_ai_text(messages)
    extract_ms = round((time.perf_counter() - t_ext) * 1000.0, 2)

    with tracker.stage("self_healing_and_eval"):
        outcome = run_closed_loop_self_healing(
            query=query,
            user_prompt=user_prompt,
            raw_text=raw_text,
            messages=messages,
            agent=agent,
            model=active_model,
            enable_self_healing=enable_self_healing,
            max_healing_retries=max_healing_retries,
            token_counter=count_tokens,
        )

    t_san = time.perf_counter()
    with tracker.stage("sanitization"):
        agent_response = build_final_response(
            outcome.final_text,
            observed_chunks=outcome.observed_chunks,
            self_healing_applied=outcome.self_healing_applied,
            faithfulness_score=outcome.faithfulness_score,
            verified_by_decision_engine=outcome.verified_by_decision_engine,
            answer_relevance_score=outcome.answer_relevance_score,
            healing_strategy=outcome.healing_strategy,
            trace_id=run_id,
        )
    sanitize_ms = round((time.perf_counter() - t_san) * 1000.0, 2)
    if trace_source == "qa_replay":
        agent_response.json_output["observed_chunks"] = outcome.observed_chunks
        agent_response.json_output["catalog_contexts"] = outcome.catalog_contexts

    attach_stage_events(
        tracker,
        mode=mode,
        raw_text=raw_text,
        outcome=outcome,
        agent_response=agent_response,
        setup_events=setup_events,
        exec_events=exec_events,
        extract_ms=extract_ms,
        sanitize_ms=sanitize_ms,
    )
    tracking = tracker.build_summary(
        messages=messages,
        extra_prompt_tokens=outcome.prompt_tokens_added,
        extra_completion_tokens=outcome.completion_tokens_added,
    )
    agent_response.tracking = tracking
    logger.info("[TRACKING] %s", format_tracking_summary(tracking))

    _record_run_trace(
        run_id=run_id,
        trace_source=trace_source,
        query=query,
        outcome=outcome,
        agent_response=agent_response,
        tracking=tracking,
        trace_log_path=trace_log_path,
    )

    return agent_response

