"""
src/utils/harness_memory.py
Shared 3-Tier Harness Engineering Memory helpers:
- Tier 1: decisions.md (active invariants injected into DeepAgent prompt)
- Tier 2: progress.md & ticket_index.md (append-only run log & deduplicated ticket registry)
- Tier 3: Spec Cards (<=45-line compressed trace/ticket cards for Agent 2 Auto-Healer)
"""

from datetime import datetime, timezone
import json
import logging
from pathlib import Path
import re
import threading
from typing import Any, Dict, List, Optional, Set, Tuple

from src.utils.schemas import ErrorTicket

logger = logging.getLogger(__name__)
_MEMORY_LOCK = threading.Lock()
_DEFAULT_MEMORY_DIR = Path(__file__).resolve().parent.parent.parent / "memory"
_OPEN_STATUSES = {"OPEN", "IN_PROGRESS", "REOPENED", "PR_OPEN"}
_INDEX_COLUMNS = ("ticket_id", "status", "category", "query", "run_id", "created_at", "attempts")


def _resolve_memory_dir(memory_dir: Optional[str]) -> Path:
    return Path(memory_dir) if memory_dir is not None else _DEFAULT_MEMORY_DIR


def _one_line(text: Any, max_len: int = 240) -> str:
    collapsed = re.sub(r"\s+", " ", str(text or "")).strip()
    if len(collapsed) <= max_len:
        return collapsed
    return collapsed[: max_len - 3].rstrip() + "..."


def _escape_cell(value: Any) -> str:
    return _one_line(value, max_len=500).replace("|", "&#124;")


def _unescape_cell(value: str) -> str:
    return value.strip().replace("&#124;", "|")


def _normalize_rule(rule: str) -> str:
    return re.sub(r"\s+", " ", rule).strip().lower()


def load_decisions(memory_dir: Optional[str] = None) -> str:
    """Load active harness invariants from decisions.md, ignoring comment/header scaffolding."""
    decisions_path = _resolve_memory_dir(memory_dir) / "decisions.md"
    if not decisions_path.exists():
        return ""
    with _MEMORY_LOCK:
        raw = decisions_path.read_text(encoding="utf-8")

    cleaned_lines: List[str] = []
    in_comment = False
    for line in raw.splitlines():
        stripped = line.strip()
        if "<!--" in stripped:
            if "-->" not in stripped:
                in_comment = True
            continue
        if in_comment:
            if "-->" in stripped:
                in_comment = False
            continue
        if not stripped or stripped.startswith("#"):
            continue
        cleaned_lines.append(line.rstrip())
    return "\n".join(cleaned_lines)


def append_decision(ticket_id: str, rule: str, memory_dir: Optional[str] = None) -> str:
    """Append a deduplicated harness invariant linked to a ticket into decisions.md."""
    clean_rule = re.sub(r"\s+", " ", rule or "").strip()
    norm_rule = _normalize_rule(clean_rule)
    target_dir = _resolve_memory_dir(memory_dir)
    decisions_path = target_dir / "decisions.md"
    if not norm_rule:
        return str(decisions_path)

    with _MEMORY_LOCK:
        target_dir.mkdir(parents=True, exist_ok=True)
        if not decisions_path.exists():
            decisions_path.write_text("# Harness Decisions & Invariants\n\n", encoding="utf-8")

        existing = decisions_path.read_text(encoding="utf-8")
        if norm_rule:
            for line in existing.splitlines():
                candidate = re.sub(r"^-\s*\[[^\]]+\]\s*", "", line.strip())
                if _normalize_rule(candidate) == norm_rule:
                    return str(decisions_path)

        prefix = "" if (not existing or existing.endswith("\n")) else "\n"
        with decisions_path.open("a", encoding="utf-8") as f:
            f.write(f"{prefix}- [{ticket_id}] {clean_rule}\n")

    return str(decisions_path)


def append_progress(entry: str, memory_dir: Optional[str] = None) -> str:
    """Append a timestamped progress entry to progress.md."""
    clean_entry = _one_line(entry, max_len=500)
    target_dir = _resolve_memory_dir(memory_dir)
    progress_path = target_dir / "progress.md"
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    with _MEMORY_LOCK:
        target_dir.mkdir(parents=True, exist_ok=True)
        if not progress_path.exists():
            progress_path.write_text("# Harness Progress Log\n\n", encoding="utf-8")
        existing = progress_path.read_text(encoding="utf-8")
        prefix = "" if (not existing or existing.endswith("\n")) else "\n"
        with progress_path.open("a", encoding="utf-8") as f:
            f.write(f"{prefix}- [{ts}] {clean_entry}\n")

    return str(progress_path)


def _parse_ticket_rows(raw: str) -> List[Dict[str, str]]:
    rows: List[Dict[str, str]] = []
    for line in raw.splitlines():
        stripped = line.strip()
        if not stripped.startswith("|") or not stripped.endswith("|"):
            continue
        parts = [p.strip() for p in stripped[1:-1].split("|")]
        if len(parts) != len(_INDEX_COLUMNS):
            continue
        if parts[0] == "ticket_id" or all(set(p) <= {"-", ":"} for p in parts):
            continue
        rows.append({col: _unescape_cell(val) for col, val in zip(_INDEX_COLUMNS, parts)})
    return rows


def _render_ticket_index(rows: List[Dict[str, str]]) -> str:
    header = "| " + " | ".join(_INDEX_COLUMNS) + " |"
    sep = "| " + " | ".join(":---" for _ in _INDEX_COLUMNS) + " |"
    lines = ["# Ticket Index", "", header, sep]
    for row in rows:
        cells = [_escape_cell(row.get(col, "")) for col in _INDEX_COLUMNS]
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines) + "\n"


def upsert_ticket_index(ticket: ErrorTicket, memory_dir: Optional[str] = None) -> str:
    """Insert or update an ErrorTicket row in ticket_index.md."""
    target_dir = _resolve_memory_dir(memory_dir)
    index_path = target_dir / "ticket_index.md"
    new_row = {
        "ticket_id": ticket.ticket_id,
        "status": ticket.status,
        "category": ticket.category,
        "query": ticket.query,
        "run_id": ticket.run_id,
        "created_at": ticket.created_at,
        "attempts": str(ticket.attempts),
    }

    with _MEMORY_LOCK:
        target_dir.mkdir(parents=True, exist_ok=True)
        rows = _parse_ticket_rows(index_path.read_text(encoding="utf-8")) if index_path.exists() else []
        updated = False
        for idx, row in enumerate(rows):
            if row.get("ticket_id") == ticket.ticket_id:
                rows[idx] = new_row
                updated = True
                break
        if not updated:
            rows.append(new_row)
        index_path.write_text(_render_ticket_index(rows), encoding="utf-8")

    return str(index_path)


def load_error_tickets(tickets_path: Any) -> List[ErrorTicket]:
    """Read ErrorTicket entries from a JSONL file, skipping missing or corrupt lines."""
    if not tickets_path:
        return []
    path = Path(tickets_path)
    if not path.exists():
        return []
    tickets: List[ErrorTicket] = []
    with path.open("r", encoding="utf-8") as f:
        for raw in f:
            line = raw.strip()
            if not line:
                continue
            try:
                tickets.append(ErrorTicket.model_validate(json.loads(line)))
            except Exception as exc:
                logger.debug(f"Skipping corrupt error ticket line in {tickets_path}: {exc}")
    return tickets


def get_open_ticket_keys(memory_dir: Optional[str] = None) -> Set[Tuple[str, str]]:
    """Return lowercase (query, category) keys for all currently open tickets."""
    index_path = _resolve_memory_dir(memory_dir) / "ticket_index.md"
    if not index_path.exists():
        return set()
    with _MEMORY_LOCK:
        rows = _parse_ticket_rows(index_path.read_text(encoding="utf-8"))
    return {
        (row["query"].strip().lower(), row["category"].strip().lower())
        for row in rows
        if row.get("status", "").strip().upper() in _OPEN_STATUSES
    }


def _trace_field(raw_trace: Any, key: str, default: Any = None) -> Any:
    if raw_trace is None:
        return default
    if isinstance(raw_trace, dict):
        return raw_trace.get(key, default)
    return getattr(raw_trace, key, default)


def write_spec_card(
    ticket: ErrorTicket,
    raw_trace: Any,
    cards_dir: Optional[str] = None,
    max_lines: int = 45,
) -> str:
    """Compress an ErrorTicket and its raw TaskTraceLog into a <=max_lines Spec Card."""
    target_dir = Path(cards_dir) if cards_dir is not None else (_DEFAULT_MEMORY_DIR / "cards")
    target_dir.mkdir(parents=True, exist_ok=True)
    card_path = target_dir / f"{ticket.ticket_id}.md"

    tool_calls = _trace_field(raw_trace, "tool_calls", None) or ticket.tool_calls or []
    observed_chunks = _trace_field(raw_trace, "observed_chunks", None) or []
    chunk_ids = list(ticket.observed_chunk_ids or _trace_field(raw_trace, "retrieved_chunk_ids", None) or [])
    if not chunk_ids and observed_chunks:
        chunk_ids = [str(c.get("chunk_id", "")) for c in observed_chunks if isinstance(c, dict) and c.get("chunk_id")]
    final_answer = _trace_field(raw_trace, "final_answer", "") or ""

    lines: List[str] = [
        f"# Spec Card: {ticket.ticket_id}",
        f"- **Status:** {ticket.status} | **Category:** {ticket.category} | **Run:** {ticket.run_id} | **Attempts:** {ticket.attempts}",
        f"- **Query:** {_one_line(ticket.query, 240)}",
    ]

    qa_findings = ticket.qa_findings or {}
    flagged_claims = list(
        qa_findings.get("flagged_claims")
        or _trace_field(raw_trace, "flagged_claims", None)
        or []
    )
    if qa_findings:
        reason = qa_findings.get("reason") or qa_findings.get("summary") or ""
        if reason:
            lines.append(f"- **QA Reason:** {_one_line(reason, 240)}")
        extra_qa = [
            f"{k}={_one_line(v, 100)}"
            for k, v in qa_findings.items()
            if k not in ("reason", "summary", "flagged_claims") and v not in (None, "", [], {})
        ]
        if extra_qa:
            lines.append(f"- **QA Metrics:** {'; '.join(extra_qa[:4])}")
    else:
        lines.append("- **QA Reason:** Flagged for triage")

    gate_signals = list(_trace_field(raw_trace, "evidence_gate_signals", None) or [])
    if gate_signals:
        first_gate = gate_signals[0] if isinstance(gate_signals[0], dict) else {}
        lines.append(
            f"- **Evidence Gate:** sufficient={first_gate.get('sufficient')} "
            f"(P={first_gate.get('sufficiency_prob')}) | conflict={first_gate.get('has_conflict')} "
            f"(P={first_gate.get('conflict_prob')}) | calls={len(gate_signals)}"
        )

    if flagged_claims:
        lines.append(f"## Flagged Claims & Clues ({len(flagged_claims)})")
        for fc in flagged_claims[:4]:
            if isinstance(fc, dict):
                cat = fc.get("category") or "flagged"
                stmt = _one_line(fc.get("statement") or "", 140)
                why = _one_line(fc.get("reason") or "", 60)
                suffix = f" ({why})" if why else ""
                lines.append(f"- [{cat}] {stmt}{suffix}")
            else:
                lines.append(f"- {_one_line(fc, 160)}")

    lines.append(f"## Tool Summary ({len(tool_calls)} call(s))")
    if tool_calls:
        for tc in list(tool_calls)[:6]:
            if isinstance(tc, dict):
                t_name = tc.get("tool", "unknown")
                t_status = tc.get("status", "ok")
                t_args = _one_line(tc.get("args", {}), 100)
                t_err = tc.get("error")
            else:
                t_name = getattr(tc, "tool", "unknown")
                t_status = getattr(tc, "status", "ok")
                t_args = _one_line(getattr(tc, "args", {}), 100)
                t_err = getattr(tc, "error", None)
            err_suffix = f" err={_one_line(t_err, 80)}" if t_err else ""
            lines.append(f"- `{t_name}` [{t_status}] args={t_args}{err_suffix}")
    else:
        lines.append("- (no tool calls recorded)")

    lines.append(f"## Evidence ({len(chunk_ids)} chunk ID(s))")
    if chunk_ids:
        lines.append(f"- **Chunk IDs:** {', '.join(chunk_ids[:10])}")
    chunk_preview_limit = 4 if flagged_claims else 5
    for chunk in list(observed_chunks)[:chunk_preview_limit]:
        if not isinstance(chunk, dict):
            continue
        cid = chunk.get("chunk_id", "unknown")
        doc = chunk.get("document_name") or "Unknown"
        snippet = _one_line(chunk.get("chunk_content") or "", 140)
        lines.append(f"- `{cid}` ({_one_line(doc, 40)}): {snippet}")

    if final_answer:
        lines.append("## Final Answer Preview")
        lines.append(f"- {_one_line(final_answer, 240)}")

    clamped = lines[: max(1, max_lines)]
    card_path.write_text("\n".join(clamped) + "\n", encoding="utf-8")
    return str(card_path)
