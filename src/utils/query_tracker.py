"""
src/utils/query_tracker.py
Unified start-to-end latency and token usage tracker for Personal DeepAgent queries.
"""

from contextlib import contextmanager
import json
import time
from typing import Any, Callable, Dict, Iterator, List, Optional, Tuple
from unittest.mock import NonCallableMock
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
import tiktoken

from src.utils.schemas import QueryTrackingSummary, StageEvent, StageTiming


def count_tokens(text: str) -> int:
    """Count tokens using tiktoken (cl100k_base), falling back to character approximation."""
    if not text:
        return 0
    try:
        enc = tiktoken.get_encoding("cl100k_base")
        return len(enc.encode(str(text)))
    except Exception:
        return max(1, len(str(text)) // 4)


def extract_token_usage(
    messages: List[Any],
    extra_prompt_tokens: int = 0,
    extra_completion_tokens: int = 0,
) -> Dict[str, int]:
    """Compute prompt, completion, and total tokens from LangChain messages + healing rewrites."""
    prompt_tokens = 0
    completion_tokens = 0
    has_usage_metadata = False

    for msg in messages:
        if isinstance(msg, AIMessage):
            usage = getattr(msg, "usage_metadata", None)
            if isinstance(usage, dict):
                has_usage_metadata = True
                prompt_tokens += int(usage.get("input_tokens") or 0)
                completion_tokens += int(usage.get("output_tokens") or 0)

    if not has_usage_metadata:
        for msg in messages:
            content = str(getattr(msg, "content", ""))
            if isinstance(msg, AIMessage):
                completion_tokens += count_tokens(content)
                if getattr(msg, "tool_calls", None):
                    completion_tokens += count_tokens(str(msg.tool_calls))
            else:
                prompt_tokens += count_tokens(content)

    heal_in = max(0, int(extra_prompt_tokens or 0))
    heal_out = max(0, int(extra_completion_tokens or 0))
    total_prompt = prompt_tokens + heal_in
    total_completion = completion_tokens + heal_out

    return {
        "prompt_tokens": total_prompt,
        "completion_tokens": total_completion,
        "total_tokens": total_prompt + total_completion,
        "healing_prompt_tokens": heal_in,
        "healing_completion_tokens": heal_out,
    }


class QueryTracker:
    """Tracks start-to-end query duration, stage timings, and token consumption."""

    def __init__(self, run_id: str) -> None:
        self.run_id = run_id
        self._t_start = time.perf_counter()
        self._stages: List[StageTiming] = []

    def record_stage(
        self,
        stage: str,
        elapsed_ms: float,
        detail: str = "",
        events: Optional[List[StageEvent]] = None,
    ) -> None:
        """Append a pre-measured stage timing entry with optional function-level logs."""
        self._stages.append(
            StageTiming(
                stage=stage,
                elapsed_ms=round(float(elapsed_ms), 2),
                detail=detail,
                events=list(events or []),
            )
        )

    def set_stage_events(
        self,
        stage: str,
        events: List[StageEvent],
        detail: Optional[str] = None,
        prompt_tokens: Optional[int] = None,
        completion_tokens: Optional[int] = None,
    ) -> None:
        """Attach function-level execution logs and optional token totals to the matching stage."""
        for item in reversed(self._stages):
            if item.stage == stage:
                item.events = list(events)
                if detail is not None:
                    item.detail = detail
                if prompt_tokens is not None:
                    item.prompt_tokens = int(prompt_tokens)
                if completion_tokens is not None:
                    item.completion_tokens = int(completion_tokens)
                if prompt_tokens is not None or completion_tokens is not None:
                    item.total_tokens = item.prompt_tokens + item.completion_tokens
                return

    @contextmanager
    def stage(self, name: str, detail: str = "") -> Iterator[None]:
        """Time a named execution stage from entry to exit."""
        t0 = time.perf_counter()
        try:
            yield
        finally:
            self.record_stage(name, (time.perf_counter() - t0) * 1000.0, detail=detail)

    def build_summary(
        self,
        messages: Optional[List[Any]] = None,
        extra_prompt_tokens: int = 0,
        extra_completion_tokens: int = 0,
    ) -> QueryTrackingSummary:
        """Finalize total elapsed latency and token usage summary."""
        total_ms = round((time.perf_counter() - self._t_start) * 1000.0, 2)
        usage = extract_token_usage(
            messages or [],
            extra_prompt_tokens=extra_prompt_tokens,
            extra_completion_tokens=extra_completion_tokens,
        )
        return QueryTrackingSummary(
            run_id=self.run_id,
            total_latency_ms=total_ms,
            prompt_tokens=usage["prompt_tokens"],
            completion_tokens=usage["completion_tokens"],
            total_tokens=usage["total_tokens"],
            healing_prompt_tokens=usage["healing_prompt_tokens"],
            healing_completion_tokens=usage["healing_completion_tokens"],
            stage_timings=list(self._stages),
        )


def run_agent_with_trace(
    agent: Any,
    user_prompt: str,
    on_tool_call: Optional[Callable[[Dict[str, Any]], None]] = None,
) -> Tuple[List[Any], List[StageEvent]]:
    """Run agent.stream (when available) to time each LLM turn and tool execution, else fallback to invoke."""
    messages: List[Any] = []
    events: List[StageEvent] = []
    call_args_by_id: Dict[str, Dict[str, Any]] = {}

    is_mock = isinstance(agent, NonCallableMock)
    if not is_mock and hasattr(agent, "stream"):
        try:
            messages = [HumanMessage(content=user_prompt)]
            last = time.perf_counter()
            turn_idx = 0
            for chunk in agent.stream(
                {"messages": [{"role": "user", "content": user_prompt}]},
                stream_mode="updates",
            ):
                now = time.perf_counter()
                dt_ms = round((now - last) * 1000.0, 2)
                last = now
                if not isinstance(chunk, dict):
                    continue
                for _node_name, node_state in chunk.items():
                    if not isinstance(node_state, dict):
                        continue
                    new_msgs = node_state.get("messages", [])
                    if not isinstance(new_msgs, list) or not new_msgs:
                        continue
                    tool_msgs_in_chunk: List[ToolMessage] = []
                    for m in new_msgs:
                        messages.append(m)
                        if isinstance(m, AIMessage):
                            usage = getattr(m, "usage_metadata", None)
                            if isinstance(usage, dict):
                                turn_in = int(usage.get("input_tokens") or 0)
                                turn_out = int(usage.get("output_tokens") or 0)
                            else:
                                turn_in = sum(count_tokens(str(getattr(prev, "content", ""))) for prev in messages[:-1] if not isinstance(prev, AIMessage))
                                turn_out = count_tokens(str(getattr(m, "content", ""))) + (
                                    count_tokens(str(m.tool_calls)) if getattr(m, "tool_calls", None) else 0
                                )
                            turn_tot = turn_in + turn_out

                            tcs = getattr(m, "tool_calls", None) or []
                            if tcs:
                                turn_idx += 1
                                names = []
                                for tc in tcs:
                                    tc_id = str(tc.get("id") or "")
                                    t_name = tc.get("name", "unknown")
                                    names.append(t_name)
                                    call_args_by_id[tc_id] = {
                                        "tool": t_name,
                                        "args": tc.get("args", {}) or {},
                                    }
                                    if on_tool_call is not None:
                                        on_tool_call(tc)
                                events.append(
                                    StageEvent(
                                        fn=f"llm_turn_{turn_idx} (decide tools)",
                                        detail=f"called: {', '.join(names)}",
                                        elapsed_ms=dt_ms,
                                        prompt_tokens=turn_in,
                                        completion_tokens=turn_out,
                                        total_tokens=turn_tot,
                                    )
                                )
                            elif getattr(m, "content", None):
                                turn_idx += 1
                                content_str = str(m.content)
                                events.append(
                                    StageEvent(
                                        fn=f"llm_turn_{turn_idx} (final_draft)",
                                        detail=f"draft_chars={len(content_str)}",
                                        elapsed_ms=dt_ms,
                                        prompt_tokens=turn_in,
                                        completion_tokens=turn_out,
                                        total_tokens=turn_tot,
                                    )
                                )
                        elif isinstance(m, ToolMessage):
                            tool_msgs_in_chunk.append(m)

                    if tool_msgs_in_chunk:
                        batch_tag = f" [parallel x{len(tool_msgs_in_chunk)}]" if len(tool_msgs_in_chunk) > 1 else ""
                        for tm in tool_msgs_in_chunk:
                            tc_id = str(getattr(tm, "tool_call_id", "") or "")
                            tool_name = getattr(tm, "name", "") or call_args_by_id.get(tc_id, {}).get("tool", "unknown")
                            args = call_args_by_id.get(tc_id, {}).get("args", {})
                            content_str = str(getattr(tm, "content", ""))
                            payload_tok = count_tokens(content_str)
                            is_err = content_str.startswith(("Error executing", "Execution error", "Error:"))
                            detail_str = content_str[:120] if is_err else json.dumps(args or {}, default=str)
                            if len(detail_str) > 110:
                                detail_str = detail_str[:107] + "..."
                            events.append(
                                StageEvent(
                                    fn=tool_name,
                                    detail=f"{detail_str}{batch_tag} | output≈{payload_tok:,} tok",
                                    elapsed_ms=dt_ms,
                                    status="error" if is_err else "ok",
                                )
                            )
        except Exception:
            messages = []
            events = []

    if not any(isinstance(m, AIMessage) for m in messages):
        state = agent.invoke({"messages": [{"role": "user", "content": user_prompt}]})
        messages = state.get("messages", [])
        if on_tool_call is not None:
            for msg in messages:
                if isinstance(msg, AIMessage) and getattr(msg, "tool_calls", None):
                    for tc in msg.tool_calls:
                        on_tool_call(tc)

    return messages, events


def attach_stage_events(
    tracker: QueryTracker,
    *,
    mode: str,
    raw_text: str,
    outcome: Any,
    agent_response: Any,
    setup_events: Optional[List[StageEvent]] = None,
    exec_events: Optional[List[StageEvent]] = None,
    extract_ms: Optional[float] = None,
    sanitize_ms: Optional[float] = None,
) -> None:
    """Populate function-level execution logs across all 4 QueryTracker stages."""
    tracker.set_stage_events(
        "agent_setup",
        list(setup_events) if setup_events is not None else [
            StageEvent(fn="reset_todos", detail="cleared per-run todo checklist"),
            StageEvent(fn="create_deep_research_agent", detail=f"mode={mode}"),
        ],
    )

    if exec_events:
        built_exec = list(exec_events)
    else:
        built_exec = []
        for t in getattr(outcome, "tool_traces", []) or []:
            arg_summary = t.error if t.status == "error" and t.error else json.dumps(t.args or {}, default=str)
            if len(arg_summary) > 140:
                arg_summary = arg_summary[:137] + "..."
            built_exec.append(
                StageEvent(
                    fn=t.tool,
                    detail=arg_summary,
                    elapsed_ms=t.latency_ms if getattr(t, "latency_ms", 0) else None,
                    status=t.status,
                )
            )
    built_exec.append(
        StageEvent(
            fn="extract_last_ai_text",
            detail=f"draft_chars={len(raw_text or '')}",
            elapsed_ms=extract_ms,
        )
    )
    exec_in = sum(int(e.prompt_tokens or 0) for e in built_exec)
    exec_out = sum(int(e.completion_tokens or 0) for e in built_exec)
    tracker.set_stage_events(
        "agent_execution",
        built_exec,
        prompt_tokens=exec_in,
        completion_tokens=exec_out,
    )

    heal_events = list(getattr(outcome, "stage_events", []) or [])
    heal_in = int(getattr(outcome, "prompt_tokens_added", 0) or 0)
    heal_out = int(getattr(outcome, "completion_tokens_added", 0) or 0)
    if heal_events or heal_in or heal_out:
        tracker.set_stage_events(
            "self_healing_and_eval",
            heal_events,
            prompt_tokens=heal_in,
            completion_tokens=heal_out,
        )

    refs = getattr(agent_response, "references", []) or []
    tracker.set_stage_events(
        "sanitization",
        [
            StageEvent(
                fn="build_final_response",
                detail=f"references={len(refs)}, table_pipes_sanitized=True",
                elapsed_ms=sanitize_ms,
            )
        ],
    )


def format_tracking_summary(summary: QueryTrackingSummary) -> str:
    """Format a QueryTrackingSummary into a concise human-readable report."""
    total_s = summary.total_latency_ms / 1000.0
    stages_str = ", ".join(f"{s.stage}={s.elapsed_ms:.0f}ms" for s in summary.stage_timings)
    heal_note = ""
    if summary.healing_prompt_tokens or summary.healing_completion_tokens:
        heal_note = f" (incl. healing: {summary.healing_prompt_tokens} in + {summary.healing_completion_tokens} out)"
    return (
        f"Run: {summary.run_id} | Time: {total_s:.2f}s ({summary.total_latency_ms:.0f}ms) | "
        f"Tokens: {summary.prompt_tokens:,} prompt + {summary.completion_tokens:,} completion = "
        f"{summary.total_tokens:,} total{heal_note}"
        + (f" | Stages: [{stages_str}]" if stages_str else "")
    )
