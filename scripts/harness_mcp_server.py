"""
scripts/harness_mcp_server.py
Stdio JSON-RPC 2.0 MCP server exposing Personal DeepAgent's Harness Engineering,
QA tickets, <=45-line Spec Cards, and Step-by-Step Self-Improving controls.
"""

import contextlib
from datetime import datetime, timezone
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from src.utils.harness_memory import (
    _resolve_memory_dir,
    load_decisions,
    load_error_tickets,
    _parse_ticket_rows,
)
from src.utils.kb_sync import (
    _DEFAULT_ENRICHMENTS_PATH,
    _DEFAULT_HINTS_PATH,
    _load_overlay_items,
    _resolve_overlay_path,
)
from src.utils.schemas import ChunkEnrichment, QaRubricRule, QueryHint
from src.utils.trace_logger import read_task_traces

_SUPPORTED_PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")
APP_URI = "ui://harness/tickets.html"
APP_MIME_TYPE = "text/html;profile=mcp-app"


def _load_mcp_app_html() -> str:
    app_path = _path_from_env("HARNESS_MCP_APP_HTML", "scripts/harness_mcp_app.html")
    if not app_path.exists():
        raise FileNotFoundError(f"MCP App HTML bundle not found: {app_path}")
    return app_path.read_text(encoding="utf-8")


def _path_from_env(env_var: str, default_rel: str) -> Path:
    val = os.environ.get(env_var)
    p = Path(val) if val else (Path(REPO_ROOT) / default_rel)
    return p


def _load_cursor_ids(cursor_path: Path) -> List[str]:
    if not cursor_path.exists():
        return []
    try:
        data = json.loads(cursor_path.read_text(encoding="utf-8"))
        ids = data.get("audited_run_ids", []) if isinstance(data, dict) else []
        return [str(i) for i in ids if i]
    except Exception:
        return []


def _extract_run_diagnostics(trace: Any) -> Optional[Dict[str, Any]]:
    """Extract before/after self-healing diagnostics from a TaskTraceLog."""
    if trace is None:
        return None
    draft1_detail = ""
    final_detail = ""
    rewrites: List[Dict[str, Any]] = []
    crag_events: List[str] = []
    heal_ms = 0.0
    heal_tokens = 0

    for st in getattr(trace, "stage_timings", None) or []:
        stage_name = getattr(st, "stage", "") or ""
        if stage_name == "self_healing_and_eval":
            heal_ms = float(getattr(st, "elapsed_ms", 0.0) or 0.0)
            heal_tokens = int(getattr(st, "total_tokens", 0) or 0)
        for ev in getattr(st, "events", None) or []:
            fn = str(getattr(ev, "fn", "") or "")
            det = str(getattr(ev, "detail", "") or "")
            if "Draft 1" in fn and det:
                draft1_detail = det
            elif "Re-Audit" in fn and det:
                final_detail = det
            elif "_invoke_healing_rewrite" in fn:
                rewrites.append({
                    "detail": det,
                    "elapsed_ms": float(getattr(ev, "elapsed_ms", 0.0) or 0.0),
                    "total_tokens": getattr(ev, "total_tokens", None),
                })
            elif "CRAG" in fn and det:
                crag_events.append(det)

    flagged_claims = ""
    if rewrites:
        m_flag = re.search(r"flagged=(\d+)", str(rewrites[0].get("detail") or ""))
        if m_flag:
            flagged_claims = m_flag.group(1)

    summary_parts: List[str] = []
    if draft1_detail:
        flag_note = f", {flagged_claims} flagged claim(s)" if flagged_claims else ""
        summary_parts.append(f"Draft 1 needed Jev rescue ({draft1_detail}{flag_note})")
    elif getattr(trace, "self_healing_applied", False):
        summary_parts.append(f"Jev self-healing triggered (strategy={trace.healing_strategy or 'rewrite'})")

    if rewrites:
        crag_note = f" + {len(crag_events)} CRAG retrieval" if crag_events else ""
        summary_parts.append(f"{len(rewrites)} rewrite attempt(s){crag_note}")
    if final_detail:
        summary_parts.append(f"final re-audit: {final_detail}")
    elif trace.faithfulness_score is not None:
        summary_parts.append(f"final score: {trace.faithfulness_score:.3f}")
    if heal_ms > 0:
        tok_note = f" / {heal_tokens:,} tok" if heal_tokens > 0 else ""
        summary_parts.append(f"+{heal_ms / 1000.0:.2f}s{tok_note} in self-healing")

    explanation = "; ".join(summary_parts)
    if getattr(trace, "self_healing_applied", False):
        explanation = (
            (explanation + ". " if explanation else "")
            + "QA opened this ticket so Agent 3 fixes the root cause permanently instead of relying on runtime Jev rewrites."
        )

    return {
        "run_id": trace.run_id,
        "status": trace.status,
        "decision_engine": trace.decision_engine,
        "self_healing_applied": bool(trace.self_healing_applied),
        "healing_strategy": trace.healing_strategy,
        "final_faithfulness_score": trace.faithfulness_score,
        "draft1_detail": draft1_detail or None,
        "final_detail": final_detail or None,
        "rewrite_attempts": len(rewrites),
        "crag_attempts": len(crag_events),
        "flagged_claims": int(flagged_claims) if flagged_claims else None,
        "flagged_claim_details": list(getattr(trace, "flagged_claims", None) or [])[:6] or None,
        "self_healing_elapsed_ms": round(heal_ms, 2) if heal_ms else None,
        "self_healing_tokens": heal_tokens or None,
        "total_latency_ms": round(float(trace.total_latency_ms or 0.0), 2),
        "total_tokens": int(trace.total_tokens or 0),
        "explanation": explanation or None,
    }


def _ticket_summary(t: Any, diag: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    findings = t.qa_findings or {}
    trigger_summary = ""
    if diag:
        bits: List[str] = []
        if diag.get("draft1_detail"):
            bits.append(f"Draft 1: {diag['draft1_detail']}")
        elif diag.get("self_healing_applied"):
            bits.append(f"Healed ({diag.get('healing_strategy') or 'rewrite'})")
            if diag.get("final_faithfulness_score") is not None:
                bits.append(f"final={diag['final_faithfulness_score']:.3f}")
        if diag.get("flagged_claims") is not None:
            bits.append(f"flagged={diag['flagged_claims']}")
        trigger_summary = " · ".join(bits)
    return {
        "ticket_id": t.ticket_id,
        "run_id": t.run_id,
        "status": t.status,
        "category": t.category,
        "query": t.query,
        "attempts": t.attempts,
        "self_healing_applied": bool(findings.get("self_healing_applied", False)),
        "reason": findings.get("reason") or findings.get("summary") or "",
        "trigger_summary": trigger_summary or None,
        "pr_url": t.pr_url,
        "commit_sha": t.commit_sha,
        "created_at": t.created_at,
    }


def _load_self_improve_progress(tickets_path: Path) -> Optional[Dict[str, Any]]:
    logs_dir = tickets_path.resolve().parent
    prog_path = logs_dir / "self_improve_progress.json"
    log_path = logs_dir / "self_improve_last.log"
    data: Optional[Dict[str, Any]] = None
    if prog_path.exists():
        try:
            loaded = json.loads(prog_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                data = loaded
        except Exception:
            data = None
    if data is None:
        return None
    log_tail = ""
    if log_path.exists():
        try:
            lines = [ln for ln in log_path.read_text(encoding="utf-8", errors="replace").splitlines() if ln.strip()]
            log_tail = "\n".join(lines[-12:])
        except Exception:
            log_tail = ""
    data["log_tail"] = log_tail
    return data


def _tool_get_harness_status(_args: Dict[str, Any]) -> Dict[str, Any]:
    tickets_path = _path_from_env("ERROR_TICKETS_PATH", "logs/error_tickets.jsonl")
    cursor_path = _path_from_env("QA_CURSOR_PATH", "logs/qa_audit_cursor.json")
    mem_dir = os.environ.get("HARNESS_MEMORY_DIR")

    tickets = load_error_tickets(str(tickets_path))
    status_counts = {"OPEN": 0, "REOPENED": 0, "IN_PROGRESS": 0, "PR_OPEN": 0, "NEEDS_HUMAN": 0, "RESOLVED": 0}
    for t in tickets:
        st = (t.status or "OPEN").strip().upper()
        status_counts[st] = status_counts.get(st, 0) + 1

    traces = read_task_traces()
    self_healed_runs = sum(1 for tr in traces if getattr(tr, "self_healing_applied", False))
    audited_ids = _load_cursor_ids(cursor_path)

    hints_path = _resolve_overlay_path(None, "QUERY_HINTS_PATH", _DEFAULT_HINTS_PATH)
    enr_path = _resolve_overlay_path(None, "CHUNK_ENRICHMENTS_PATH", _DEFAULT_ENRICHMENTS_PATH)
    hints = _load_overlay_items(hints_path, QueryHint)
    enrichments = _load_overlay_items(enr_path, ChunkEnrichment)
    decisions_text = load_decisions(mem_dir)
    decisions_count = len([ln for ln in decisions_text.splitlines() if ln.strip().startswith("- ")])

    return {
        "open_tickets": status_counts["OPEN"] + status_counts["REOPENED"] + status_counts["IN_PROGRESS"],
        "in_progress_tickets": status_counts["IN_PROGRESS"],
        "pr_open_tickets": status_counts["PR_OPEN"],
        "needs_human_tickets": status_counts["NEEDS_HUMAN"],
        "resolved_tickets": status_counts["RESOLVED"],
        "total_tickets": len(tickets),
        "total_runs": len(traces),
        "self_healed_runs": self_healed_runs,
        "qa_audited_runs": len(audited_ids),
        "query_hints_count": len(hints),
        "chunk_enrichments_count": len(enrichments),
        "decisions_count": decisions_count,
        "self_improve_progress": _load_self_improve_progress(tickets_path),
    }


def _tool_list_tickets(args: Dict[str, Any]) -> Dict[str, Any]:
    tickets_path = _path_from_env("ERROR_TICKETS_PATH", "logs/error_tickets.jsonl")
    tickets = load_error_tickets(str(tickets_path))

    status_filter = str(args.get("status") or "").strip().upper()
    if status_filter:
        tickets = [t for t in tickets if (t.status or "").strip().upper() == status_filter]

    limit = max(1, min(int(args.get("limit", 20) or 20), 100))
    selected = list(reversed(tickets))[:limit]
    trace_by_run = {tr.run_id: tr for tr in read_task_traces()}
    return {
        "count": len(selected),
        "total_matching": len(tickets),
        "tickets": [_ticket_summary(t, _extract_run_diagnostics(trace_by_run.get(t.run_id))) for t in selected],
    }


def _tool_get_ticket_detail(args: Dict[str, Any]) -> Dict[str, Any]:
    ticket_id = str(args.get("ticket_id") or "").strip()
    if not ticket_id:
        raise ValueError("Missing required parameter 'ticket_id'.")

    tickets_path = _path_from_env("ERROR_TICKETS_PATH", "logs/error_tickets.jsonl")
    tickets = load_error_tickets(str(tickets_path))
    match = next((t for t in tickets if t.ticket_id == ticket_id), None)
    if match is None:
        raise LookupError(f"Ticket '{ticket_id}' not found.")

    cards_dir = _path_from_env("SPEC_CARDS_DIR", "logs/spec_cards")
    card_path = cards_dir / f"{ticket_id}.md"
    if not card_path.exists():
        # Fall back to memory/cards if custom cards dir wasn't populated
        alt_card = _resolve_memory_dir(os.environ.get("HARNESS_MEMORY_DIR")) / "cards" / f"{ticket_id}.md"
        if alt_card.exists():
            card_path = alt_card

    spec_card = card_path.read_text(encoding="utf-8") if card_path.exists() else ""

    index_path = _resolve_memory_dir(os.environ.get("HARNESS_MEMORY_DIR")) / "ticket_index.md"
    index_row = None
    if index_path.exists():
        for row in _parse_ticket_rows(index_path.read_text(encoding="utf-8")):
            if row.get("ticket_id") == ticket_id:
                index_row = row
                break

    matched_trace = next((tr for tr in read_task_traces() if tr.run_id == match.run_id), None)
    run_diagnostics = _extract_run_diagnostics(matched_trace)

    return {
        "ticket": match.model_dump(),
        "spec_card": spec_card,
        "spec_card_path": str(card_path) if spec_card else None,
        "ticket_index_row": index_row,
        "run_diagnostics": run_diagnostics,
    }


def _tool_run_qa_audit(args: Dict[str, Any]) -> Dict[str, Any]:
    from scripts.qa_agent import audit_pending_traces

    tickets_path = str(_path_from_env("ERROR_TICKETS_PATH", "logs/error_tickets.jsonl"))
    cursor_path = str(_path_from_env("QA_CURSOR_PATH", "logs/qa_audit_cursor.json"))
    cards_dir = str(_path_from_env("SPEC_CARDS_DIR", "logs/spec_cards"))
    mem_dir = os.environ.get("HARNESS_MEMORY_DIR") or str(Path(REPO_ROOT) / "memory")
    rubric_path = str(_path_from_env("QA_RUBRIC_PATH", "data/qa_rubric.json"))

    return audit_pending_traces(
        log_path=os.environ.get("AGENT_TRACE_LOG_PATH"),
        tickets_path=tickets_path,
        cursor_path=cursor_path,
        rubric_path=rubric_path,
        cards_dir=cards_dir,
        memory_dir=mem_dir,
        decision_eval=bool(args.get("decision_eval", False)),
        include_probes=bool(args.get("include_probes", False)),
    )


def _tool_run_self_improve(args: Dict[str, Any]) -> Dict[str, Any]:
    from scripts.self_improve_agent import _init_default_model, group_open_tickets, process_next_ticket

    dry_run = bool(args.get("dry_run", True))
    create_pr = bool(args.get("create_pr", False))
    background = bool(args.get("background", False))
    group_similar = bool(args.get("group_similar", True))
    base_branch = str(args.get("base_branch") or "dev")
    max_attempts = max(1, min(int(args.get("max_attempts", 2) or 2), 3))

    tickets_path = str(_path_from_env("ERROR_TICKETS_PATH", "logs/error_tickets.jsonl"))
    cards_dir = str(_path_from_env("SPEC_CARDS_DIR", "logs/spec_cards"))
    mem_dir = os.environ.get("HARNESS_MEMORY_DIR") or str(Path(REPO_ROOT) / "memory")

    if background and not dry_run:
        existing = load_error_tickets(tickets_path)
        clusters = group_open_tickets(
            tickets_path=tickets_path,
            cards_dir=cards_dir,
            memory_dir=mem_dir,
            repo_root=REPO_ROOT,
            max_group_size=5 if group_similar else 1,
        )
        if not clusters:
            in_prog = [t for t in existing if (t.status or "").strip().upper() == "IN_PROGRESS"]
            if in_prog:
                return {"ticket_id": in_prog[0].ticket_id, "final_status": "ALREADY_RUNNING"}
            return {"final_status": "NO_OPEN_TICKETS"}

        first_cluster = clusters[0]
        preview_list = first_cluster["tickets"]
        preview = preview_list[0]
        preview_ids = [t.ticket_id for t in preview_list]
        layer = first_cluster["key"][0]
        group_label = f"{preview.ticket_id} (+{len(preview_list) - 1} sibling)" if len(preview_list) > 1 else preview.ticket_id

        logs_dir = Path(tickets_path).resolve().parent
        logs_dir.mkdir(parents=True, exist_ok=True)
        log_file = logs_dir / "self_improve_last.log"
        prog_file = logs_dir / "self_improve_progress.json"
        prog_file.write_text(
            json.dumps(
                {
                    "ticket_id": preview.ticket_id,
                    "status": "running",
                    "current_stage": "claim",
                    "detail": f"Launching Agent 3 on {group_label} (layer={layer})...",
                    "layer": layer,
                    "attempt": 0,
                    "max_attempts": max_attempts,
                    "stages": {
                        "claim": "active",
                        "worktree": "pending",
                        "remediate": "pending",
                        "l1": "pending",
                        "l2": "pending",
                        "l3_replay": "pending",
                        "l3_pytest": "pending",
                        "l4": "pending",
                        "finish": "pending",
                    },
                    "updated_at": datetime.now(timezone.utc).isoformat(),
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        cmd = [
            sys.executable,
            "-u",
            str(Path(REPO_ROOT) / "scripts" / "self_improve_agent.py"),
            "--tickets-path", tickets_path,
            "--cards-dir", cards_dir,
            "--memory-dir", mem_dir,
            "--base-branch", base_branch,
            "--max-attempts", str(max_attempts),
        ]
        if create_pr:
            cmd.append("--create-pr")
        if not group_similar:
            cmd.append("--no-group")

        child_env = os.environ.copy()
        child_env["SELF_IMPROVE_PROGRESS_PATH"] = str(prog_file)
        with open(log_file, "w", encoding="utf-8") as lf:
            proc = subprocess.Popen(
                cmd,
                cwd=REPO_ROOT,
                env=child_env,
                stdin=subprocess.DEVNULL,
                stdout=lf,
                stderr=subprocess.STDOUT,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        return {
            "ticket_id": preview.ticket_id,
            "ticket_ids": preview_ids,
            "group_size": len(preview_ids),
            "final_status": "STARTED",
            "layer": layer,
            "pid": proc.pid,
            "log_path": str(log_file),
            "progress_path": str(prog_file),
        }

    model = None if dry_run else _init_default_model()
    return process_next_ticket(
        tickets_path=tickets_path,
        dry_run=dry_run,
        create_pr=create_pr,
        repo_root=REPO_ROOT,
        memory_dir=mem_dir,
        cards_dir=cards_dir,
        base_branch=base_branch,
        max_attempts=max_attempts,
        model=model,
        group_similar=group_similar,
    )


def _tool_get_harness_memory(args: Dict[str, Any]) -> Dict[str, Any]:
    mem_dir = _resolve_memory_dir(os.environ.get("HARNESS_MEMORY_DIR"))
    decisions = load_decisions(str(mem_dir))

    progress_path = mem_dir / "progress.md"
    progress_lines: List[str] = []
    if progress_path.exists():
        raw_prog = progress_path.read_text(encoding="utf-8").splitlines()
        progress_lines = [ln for ln in raw_prog if ln.strip() and not ln.strip().startswith("#") and not ln.strip().startswith("<!--")]
    limit = max(1, min(int(args.get("progress_limit", 20) or 20), 100))

    index_path = mem_dir / "ticket_index.md"
    ticket_rows = _parse_ticket_rows(index_path.read_text(encoding="utf-8")) if index_path.exists() else []

    hints_path = _resolve_overlay_path(None, "QUERY_HINTS_PATH", _DEFAULT_HINTS_PATH)
    enr_path = _resolve_overlay_path(None, "CHUNK_ENRICHMENTS_PATH", _DEFAULT_ENRICHMENTS_PATH)
    rubric_path = _path_from_env("QA_RUBRIC_PATH", "data/qa_rubric.json")

    hints = [h.model_dump() for h in _load_overlay_items(hints_path, QueryHint)]
    enrichments = [e.model_dump() for e in _load_overlay_items(enr_path, ChunkEnrichment)]
    rubric = [r.model_dump() for r in _load_overlay_items(rubric_path, QaRubricRule)]

    return {
        "decisions": decisions,
        "progress": "\n".join(progress_lines[-limit:]),
        "ticket_index": ticket_rows,
        "query_hints": hints,
        "chunk_enrichments": enrichments,
        "qa_rubric": rubric,
    }


def _tool_open_harness_board(args: Dict[str, Any]) -> Dict[str, Any]:
    status_filter = str(args.get("status") or "").strip().upper()
    limit = max(1, min(int(args.get("limit", 20) or 20), 100))
    status_summary = _tool_get_harness_status({})
    listing = _tool_list_tickets({"status": status_filter, "limit": limit})
    tickets = listing.get("tickets") or []

    requested_id = str(args.get("ticket_id") or "").strip()
    target_id = requested_id or (tickets[0]["ticket_id"] if tickets else "")
    selected_detail: Optional[Dict[str, Any]] = None
    if target_id:
        try:
            selected_detail = _tool_get_ticket_detail({"ticket_id": target_id})
        except LookupError:
            selected_detail = None

    memory = _tool_get_harness_memory({"progress_limit": 20})
    return {
        "status": status_summary,
        "count": listing.get("count", len(tickets)),
        "total_matching": listing.get("total_matching", len(tickets)),
        "tickets": tickets,
        "selected_ticket_detail": selected_detail,
        "memory": memory,
    }


_TOOLS: List[Dict[str, Any]] = [
    {
        "name": "open_harness_board",
        "description": "Open the interactive Harness Tickets & Spec Cards board UI with KPIs, QA ticket filters, Spec Card inspector, QA audit runner, self-improve dry-run controls, and harness memory.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "status": {"type": "string", "description": "Optional status filter: OPEN, IN_PROGRESS, PR_OPEN, NEEDS_HUMAN, or RESOLVED."},
                "ticket_id": {"type": "string", "description": "Optional ErrorTicket ID to pre-select in the inspector."},
                "limit": {"type": "integer", "description": "Max tickets to load (default 20).", "default": 20},
            },
            "additionalProperties": False,
        },
        "_meta": {
            "ui": {
                "resourceUri": APP_URI,
                "visibility": ["model", "app"],
            },
            "com.google.antigravity/ui": {
                "entrypoints": [
                    {"type": "aux_pane", "title": "Harness Tickets"},
                    {"type": "global", "title": "Harness Tickets"},
                ]
            },
        },
    },
    {
        "name": "get_harness_status",
        "description": "Return counts of OPEN, PR_OPEN, NEEDS_HUMAN, and RESOLVED QA tickets, total/self-healed trace runs, audited cursor count, query hints, chunk enrichments, and harness decisions.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        "_meta": {"ui": {"visibility": ["model", "app"]}},
    },
    {
        "name": "list_tickets",
        "description": "List QA and self-healing ErrorTickets from logs/error_tickets.jsonl, optionally filtered by status (OPEN, IN_PROGRESS, PR_OPEN, NEEDS_HUMAN, RESOLVED).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "status": {"type": "string", "description": "Optional status filter: OPEN, IN_PROGRESS, PR_OPEN, NEEDS_HUMAN, or RESOLVED."},
                "limit": {"type": "integer", "description": "Max tickets to return (default 20).", "default": 20},
            },
            "additionalProperties": False,
        },
        "_meta": {"ui": {"resourceUri": APP_URI, "visibility": ["model", "app"]}},
    },
    {
        "name": "get_ticket_detail",
        "description": "Inspect full details for one ErrorTicket ID including qa_findings, tool calls, and its compressed <=45-line Spec Card.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "ticket_id": {"type": "string", "description": "Exact ErrorTicket identifier, e.g. err_20261219_001."},
            },
            "required": ["ticket_id"],
            "additionalProperties": False,
        },
        "_meta": {"ui": {"resourceUri": APP_URI, "visibility": ["model", "app"]}},
    },
    {
        "name": "run_qa_audit",
        "description": "Run Independent QA Agent (Agent 2) over un-audited runs in logs/agent_runs.jsonl to create ErrorTickets and Spec Cards.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "decision_eval": {"type": "boolean", "description": "Run Jev/Laya decision faithfulness check on un-scored runs (default false).", "default": False},
                "include_probes": {"type": "boolean", "description": "Also run continuous evaluation probe suite (default false).", "default": False},
            },
            "additionalProperties": False,
        },
        "_meta": {"ui": {"visibility": ["model", "app"]}},
    },
    {
        "name": "run_self_improve",
        "description": "Run Self-Improving Debugger Agent (Agent 3) step-by-step on the oldest OPEN ticket in an isolated worktree through L1-L4 verification gates. Defaults safely to dry_run=true, create_pr=false.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "dry_run": {"type": "boolean", "description": "Test remediation without committing or pushing PR (default true).", "default": True},
                "create_pr": {"type": "boolean", "description": "Push verified branch and open Draft PR on GitHub (default false).", "default": False},
                "base_branch": {"type": "string", "description": "Git base branch to branch worktree from (default dev).", "default": "dev"},
                "max_attempts": {"type": "integer", "description": "Max repair attempts inside worktree (default 2).", "default": 2},
                "group_similar": {"type": "boolean", "description": "Group OPEN tickets sharing the same root cause into one unified fix (default true).", "default": True},
                "background": {"type": "boolean", "description": "Launch worktree fix asynchronously and return STARTED immediately to avoid MCP 60s tool timeouts (default false).", "default": False},
            },
            "additionalProperties": False,
        },
        "_meta": {"ui": {"visibility": ["model", "app"]}},
    },
    {
        "name": "get_harness_memory",
        "description": "Read Tier-1 Harness Engineering memory (decisions.md invariants, recent progress.md timeline, ticket_index.md) plus learned query_hints, chunk_enrichments, and qa_rubric rules.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "progress_limit": {"type": "integer", "description": "Max recent progress lines (default 20).", "default": 20},
            },
            "additionalProperties": False,
        },
        "_meta": {"ui": {"visibility": ["model", "app"]}},
    },
]

_TOOL_HANDLERS: Dict[str, Callable[[Dict[str, Any]], Dict[str, Any]]] = {
    "open_harness_board": _tool_open_harness_board,
    "get_harness_status": _tool_get_harness_status,
    "list_tickets": _tool_list_tickets,
    "get_ticket_detail": _tool_get_ticket_detail,
    "run_qa_audit": _tool_run_qa_audit,
    "run_self_improve": _tool_run_self_improve,
    "get_harness_memory": _tool_get_harness_memory,
}


def handle_jsonrpc_message(msg: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Handle one parsed JSON-RPC 2.0 MCP message and return a response dict (or None for notifications)."""
    if not isinstance(msg, dict):
        return None
    method = msg.get("method")
    msg_id = msg.get("id")
    params = msg.get("params") or {}

    # JSON-RPC notification (no id) -> no response
    if msg_id is None:
        return None

    if method == "initialize":
        requested = str(params.get("protocolVersion") or "2025-03-26")
        proto = requested if requested in _SUPPORTED_PROTOCOL_VERSIONS else _SUPPORTED_PROTOCOL_VERSIONS[1]
        return {
            "jsonrpc": "2.0",
            "id": msg_id,
            "result": {
                "protocolVersion": proto,
                "capabilities": {
                    "tools": {"listChanged": False},
                    "resources": {"listChanged": False},
                },
                "serverInfo": {"name": "deepagent-harness", "version": "1.0.0"},
            },
        }

    if method == "ping":
        return {"jsonrpc": "2.0", "id": msg_id, "result": {}}

    if method == "resources/list":
        return {
            "jsonrpc": "2.0",
            "id": msg_id,
            "result": {
                "resources": [
                    {
                        "uri": APP_URI,
                        "name": "Harness Tickets",
                        "description": "Interactive Harness Tickets, <=45-line Spec Cards, QA Audit, and Harness Memory MCP App UI.",
                        "mimeType": APP_MIME_TYPE,
                        "_meta": {"ui": {"prefersBorder": False}},
                    }
                ]
            },
        }

    if method == "resources/read":
        uri = str(params.get("uri") or "").strip()
        if uri != APP_URI:
            return {
                "jsonrpc": "2.0",
                "id": msg_id,
                "error": {"code": -32602, "message": f"Resource not found: {uri}"},
            }
        try:
            html_text = _load_mcp_app_html()
        except Exception as exc:
            return {
                "jsonrpc": "2.0",
                "id": msg_id,
                "error": {"code": -32603, "message": f"Failed to read resource {uri}: {exc}"},
            }
        return {
            "jsonrpc": "2.0",
            "id": msg_id,
            "result": {
                "contents": [
                    {
                        "uri": APP_URI,
                        "mimeType": APP_MIME_TYPE,
                        "text": html_text,
                        "_meta": {"ui": {"prefersBorder": False}},
                    }
                ]
            },
        }

    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": msg_id, "result": {"tools": _TOOLS}}

    if method == "tools/call":
        tool_name = params.get("name")
        args = params.get("arguments") or {}
        handler = _TOOL_HANDLERS.get(tool_name)
        if handler is None:
            return {
                "jsonrpc": "2.0",
                "id": msg_id,
                "result": {
                    "content": [{"type": "text", "text": f"Unknown tool: {tool_name}"}],
                    "isError": True,
                },
            }
        try:
            with contextlib.redirect_stdout(sys.stderr):
                output = handler(args if isinstance(args, dict) else {})
            return {
                "jsonrpc": "2.0",
                "id": msg_id,
                "result": {
                    "content": [{"type": "text", "text": json.dumps(output, indent=2, default=str)}],
                    "structuredContent": output,
                    "isError": False,
                },
            }
        except Exception as exc:
            return {
                "jsonrpc": "2.0",
                "id": msg_id,
                "result": {
                    "content": [{"type": "text", "text": f"Error executing {tool_name}: {exc}"}],
                    "isError": True,
                },
            }

    return {
        "jsonrpc": "2.0",
        "id": msg_id,
        "error": {"code": -32601, "message": f"Method not found: {method}"},
    }


def serve_stdio() -> None:
    """Run newline-delimited JSON-RPC 2.0 MCP loop over stdin/stdout."""
    os.chdir(REPO_ROOT)
    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError as exc:
            err = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": f"Parse error: {exc}"}}
            sys.stdout.write(json.dumps(err) + "\n")
            sys.stdout.flush()
            continue

        resp = handle_jsonrpc_message(msg)
        if resp is not None:
            sys.stdout.write(json.dumps(resp) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    serve_stdio()
