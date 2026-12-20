"""
scripts/self_improve_agent.py
Step-by-Step Self-Improving Debugger Agent (Agent 2):
1. Atomically claims the oldest OPEN ErrorTicket (OPEN -> IN_PROGRESS) via lockfile.
2. Reads Tier-2 Spec Card + memory/decisions.md to diagnose the fault layer
   (query_hint | chunk_enrichment | prompt_rule | code_patch).
3. Creates an isolated git worktree (`self-heal/<ticket_id>`) and isolated temp ChromaDB
   directory (gracefully creating an empty dir when source .chroma/ is absent).
4. Runs <= max_attempts (2) repair attempts validated by Tier-3 L1-L4 gates (run_all_gates).
5. On pass: updates memory/{decisions,progress,ticket_index}.md, commits on the worktree
   branch, and (if create_pr=True) pushes & opens a Draft PR (`PR_OPEN`).
   On exhaustion: marks ticket `NEEDS_HUMAN`. Always cleans up worktree & temp Chroma in finally.
"""

import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import gc
import inspect
import json
import logging
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
from typing import Any, Callable, Dict, Iterator, List, Optional

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import HumanMessage

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from scripts.auto_heal_pr import open_draft_pr, validate_patch_scope
import scripts.run_all_gates as _gates_module
from scripts.run_all_gates import run_all_gates
import src.utils.chroma as _chroma_mod
from src.utils.chroma import get_chroma_client
from src.utils.harness_memory import (
    append_decision,
    append_progress,
    load_decisions,
    load_error_tickets,
    upsert_ticket_index,
)
from src.utils.kb_sync import _load_overlay_items, sync_enrichments_to_chroma
from src.utils.models import SafeFakeChatModel, get_default_model
from src.utils.schemas import ChunkEnrichment, ErrorTicket, QueryHint

logger = logging.getLogger(__name__)

_DEFAULT_REPO_ROOT = Path(__file__).resolve().parent.parent
_ORIG_RUN_ALL_GATES = run_all_gates
_PROGRESS_STAGES = ("claim", "worktree", "remediate", "l1", "l2", "l3_replay", "l3_pytest", "l4", "finish")


def _write_agent_progress(
    *,
    ticket_id: str = "",
    status: str = "running",
    current_stage: str = "claim",
    detail: str = "",
    layer: str = "",
    attempt: int = 0,
    max_attempts: int = 2,
    stage_updates: Optional[Dict[str, str]] = None,
    reset_gates: bool = False,
) -> None:
    """Persist structured Agent 3 step progress when SELF_IMPROVE_PROGRESS_PATH is configured."""
    prog_path = os.environ.get("SELF_IMPROVE_PROGRESS_PATH", "").strip()
    if detail:
        print(f"[agent3] {detail}", flush=True)
    if not prog_path:
        return
    try:
        data: Dict[str, Any] = {}
        if os.path.exists(prog_path):
            loaded = json.loads(Path(prog_path).read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                data = loaded
        stages = {k: "pending" for k in _PROGRESS_STAGES}
        if not reset_gates and isinstance(data.get("stages"), dict):
            for k in _PROGRESS_STAGES:
                if k in data["stages"]:
                    stages[k] = str(data["stages"][k])
        if reset_gates:
            stages["claim"] = "done"
            stages["worktree"] = "done"
        if stage_updates:
            stages.update(stage_updates)
        if ticket_id:
            data["ticket_id"] = ticket_id
        data["status"] = status
        data["current_stage"] = current_stage
        if detail:
            data["detail"] = detail
        if layer:
            data["layer"] = layer
        if attempt:
            data["attempt"] = attempt
        data["max_attempts"] = max_attempts
        data["stages"] = stages
        data["updated_at"] = datetime.now(timezone.utc).isoformat()
        Path(prog_path).parent.mkdir(parents=True, exist_ok=True)
        Path(prog_path).write_text(json.dumps(data, indent=2), encoding="utf-8")
    except Exception:
        pass

_ESCALATION_ORDER = {
    "query_hint": "chunk_enrichment",
    "chunk_enrichment": "prompt_rule",
    "prompt_rule": "code_patch",
    "code_patch": "code_patch",
}

_CODE_TARGET_MAP = {
    "tool_error": "src/skills/catalog_skill.py",
    "retrieval_miss": "src/skills/retriever_skill.py",
    "hallucination": "src/utils/sanitizer.py",
    "planner_loop": "src/agent.py",
}

_SKILL_TARGET_PATTERNS = (
    ("catalog", re.compile(r"(?:src/skills/catalog/skill\.md|\bcatalog_skill\b|\bcatalog_query\b|\bcatalog\b)", re.IGNORECASE)),
    ("retriever", re.compile(r"(?:src/skills/retriever/skill\.md|\bretriever_skill\b|\bretriever\b)", re.IGNORECASE)),
    ("memory", re.compile(r"(?:src/skills/memory/skill\.md|\bmemory_skill\b|\bsearch_memory\b|\badd_memory\b|\bmemory\b)", re.IGNORECASE)),
)


def _init_default_model() -> Optional[BaseChatModel]:
    """Initialize the default LLM if API credentials are configured; return None offline."""
    try:
        candidate = get_default_model()
    except Exception as exc:
        logger.warning(f"Default LLM unavailable (running offline): {exc}")
        return None
    if isinstance(candidate, SafeFakeChatModel):
        return None
    return candidate


def _resolve_prompt_rule_target(
    worktree_dir: str,
    ticket: ErrorTicket,
    spec_card_text: str,
) -> tuple[Path, str]:
    context_text = "\n".join([
        spec_card_text or "",
        ticket.query or "",
        json.dumps(ticket.qa_findings or {}, default=str),
    ])
    for skill_name, pattern in _SKILL_TARGET_PATTERNS:
        if pattern.search(context_text):
            rel_path = f"src/skills/{skill_name}/SKILL.md"
            candidate = Path(worktree_dir) / rel_path
            if candidate.exists():
                return candidate, rel_path
    return Path(worktree_dir) / "AGENT.md", "AGENT.md"


def clone_chroma_for_worktree(src_chroma: str, dst_chroma: str) -> str:
    """Copy src_chroma to dst_chroma, or create an empty dst_chroma if src_chroma is missing."""
    src_path = Path(src_chroma)
    dst_path = Path(dst_chroma)

    if src_path.exists() and src_path.is_dir():
        shutil.copytree(src_path, dst_path, dirs_exist_ok=True)
    else:
        dst_path.mkdir(parents=True, exist_ok=True)
    return str(dst_path)


def _cleanup_temp_chroma(temp_chroma_dir: Optional[str]) -> None:
    if not temp_chroma_dir:
        return
    abs_dir = os.path.abspath(temp_chroma_dir)
    with _chroma_mod._CHROMA_LOCK:
        client = _chroma_mod._CHROMA_CLIENTS.pop(abs_dir, None)
    if client is not None:
        system = getattr(client, "_system", None)
        if system is not None and hasattr(system, "stop"):
            try:
                system.stop()
            except Exception:
                pass
    gc.collect()
    if os.path.exists(abs_dir):
        shutil.rmtree(abs_dir, ignore_errors=True)


def diagnose_fault_layer(
    spec_card_text: str,
    ticket: ErrorTicket,
    decisions_text: str,
) -> str:
    """Classify the primary fault layer for remediation from Spec Card, ticket, and decisions."""
    cat = (ticket.category or "").strip().lower()
    combined = f"{spec_card_text}\n{json.dumps(ticket.qa_findings or {})}".lower()

    if cat == "tool_error":
        return "code_patch"
    if cat == "bad_chunk" or (
        ticket.observed_chunk_ids
        and any(k in combined for k in ("bad_chunk", "quarantined", "unmitigated", "neighbor"))
    ):
        return "chunk_enrichment"
    if cat == "retrieval_miss":
        if "query_hint" in decisions_text.lower() and ticket.ticket_id in decisions_text:
            return "chunk_enrichment"
        return "query_hint"
    if cat in ("hallucination", "planner_loop"):
        if any(
            k in combined
            for k in (
                "traceback",
                "syntaxerror",
                "exception",
                "sanitizer_bug",
                "sanitizer_leaked_monologue",
                "sanitizer_escaped_pipe",
                "layout_table_pipe_mismatch",
            )
        ):
            return "code_patch"
        return "prompt_rule"
    return "prompt_rule"


def _resolve_code_patch_target(ticket: ErrorTicket, spec_card_text: str) -> str:
    combined = f"{spec_card_text}\n{json.dumps(ticket.qa_findings or {}, default=str)}".lower()
    if "bug_miner" in combined or "false_positive" in combined:
        return "src/utils/bug_miner.py"
    if "rag_evaluator" in combined:
        return "src/utils/rag_evaluator.py"
    return _CODE_TARGET_MAP.get(ticket.category, "src/utils/sanitizer.py")


def _load_spec_card_text(resolved_cards_dir: str, ticket: ErrorTicket) -> str:
    card_path = os.path.join(resolved_cards_dir, f"{ticket.ticket_id}.md")
    if os.path.exists(card_path):
        return Path(card_path).read_text(encoding="utf-8")
    return f"# Spec Card: {ticket.ticket_id}\n- Category: {ticket.category}\n- Query: {ticket.query}\n"


def _resolve_ticket_root_cause_key(
    repo_root: str,
    ticket: ErrorTicket,
    card_text: str,
    decisions_text: str,
) -> tuple[str, str, str]:
    layer = diagnose_fault_layer(card_text, ticket, decisions_text)
    cat = (ticket.category or "").strip().lower()
    if layer == "query_hint":
        target = "data/query_hints.json"
    elif layer == "chunk_enrichment":
        target = "data/chunk_enrichments.json"
    elif layer == "prompt_rule":
        _, target = _resolve_prompt_rule_target(repo_root, ticket, card_text)
    else:
        target = _resolve_code_patch_target(ticket, card_text)
    return layer, cat, target


def group_open_tickets(
    tickets_path: str,
    cards_dir: str,
    memory_dir: str,
    repo_root: str,
    max_group_size: int = 5,
) -> List[Dict[str, Any]]:
    """Group OPEN tickets sharing the same root-cause fault layer, category, and target file."""
    existing = load_error_tickets(tickets_path)
    open_candidates = sorted(
        [(idx, t) for idx, t in enumerate(existing) if (t.status or "").strip().upper() == "OPEN"],
        key=lambda item: (item[1].created_at or "", item[0]),
    )
    decisions_text = load_decisions(memory_dir)
    clusters: List[Dict[str, Any]] = []
    for _, ticket in open_candidates:
        card_text = _load_spec_card_text(cards_dir, ticket)
        key = _resolve_ticket_root_cause_key(repo_root, ticket, card_text, decisions_text)
        placed = False
        for cluster in clusters:
            if cluster["key"] == key and len(cluster["tickets"]) < max(1, max_group_size):
                cluster["tickets"].append(ticket)
                cluster["cards"][ticket.ticket_id] = card_text
                placed = True
                break
        if not placed:
            clusters.append({"key": key, "tickets": [ticket], "cards": {ticket.ticket_id: card_text}})
    return clusters


@contextmanager
def _ticket_file_lock(tickets_path: str, timeout_sec: float = 10.0) -> Iterator[None]:
    lock_path = f"{tickets_path}.lock"
    os.makedirs(os.path.dirname(os.path.abspath(tickets_path)), exist_ok=True)
    deadline = time.monotonic() + timeout_sec
    fd: Optional[int] = None

    while fd is None:
        try:
            fd = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(fd, str(os.getpid()).encode("ascii", errors="ignore"))
        except FileExistsError:
            try:
                if os.path.exists(lock_path) and (time.time() - os.path.getmtime(lock_path)) > 60.0:
                    os.remove(lock_path)
                    continue
            except OSError:
                pass
            if time.monotonic() >= deadline:
                raise TimeoutError(f"Timed out acquiring ticket lock {lock_path}")
            time.sleep(0.02)

    try:
        yield
    finally:
        try:
            if fd is not None:
                os.close(fd)
        finally:
            if os.path.exists(lock_path):
                try:
                    os.remove(lock_path)
                except OSError:
                    pass


def _write_tickets_atomic_unlocked(tickets_path: str, tickets: List[ErrorTicket]) -> None:
    parent = os.path.dirname(os.path.abspath(tickets_path))
    os.makedirs(parent, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(prefix=".tickets_", suffix=".jsonl", dir=parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            for t in tickets:
                f.write(json.dumps(t.model_dump(), default=str) + "\n")
        os.replace(tmp_path, tickets_path)
    except Exception:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)
        raise


def _claim_oldest_open_ticket(
    tickets_path: str,
    host_memory_dir: Optional[str] = None,
) -> Optional[ErrorTicket]:
    if not os.path.exists(tickets_path):
        return None
    with _ticket_file_lock(tickets_path):
        tickets = load_error_tickets(tickets_path)
        open_candidates = [
            (idx, t)
            for idx, t in enumerate(tickets)
            if t.status.strip().upper() == "OPEN"
        ]
        if not open_candidates:
            return None
        target_idx, claimed = min(
            open_candidates,
            key=lambda item: (item[1].created_at or "", item[0]),
        )
        claimed.status = "IN_PROGRESS"
        tickets[target_idx] = claimed
        _write_tickets_atomic_unlocked(tickets_path, tickets)
        if host_memory_dir is not None:
            upsert_ticket_index(claimed, memory_dir=host_memory_dir)
        return claimed


def _claim_oldest_open_cluster(
    tickets_path: str,
    cards_dir: str,
    decisions_text: str,
    repo_root: str,
    host_memory_dir: Optional[str] = None,
    group_similar: bool = True,
    max_group_size: int = 5,
) -> Optional[Dict[str, Any]]:
    if not os.path.exists(tickets_path):
        return None
    with _ticket_file_lock(tickets_path):
        tickets = load_error_tickets(tickets_path)
        open_candidates = sorted(
            [(idx, t) for idx, t in enumerate(tickets) if (t.status or "").strip().upper() == "OPEN"],
            key=lambda item: (item[1].created_at or "", item[0]),
        )
        if not open_candidates:
            return None

        lead_idx, lead = open_candidates[0]
        lead_card = _load_spec_card_text(cards_dir, lead)
        lead_key = _resolve_ticket_root_cause_key(repo_root, lead, lead_card, decisions_text)

        claimed_items: List[tuple[int, ErrorTicket]] = [(lead_idx, lead)]
        cards_map: Dict[str, str] = {lead.ticket_id: lead_card}
        if group_similar and max_group_size > 1:
            for cand_idx, cand in open_candidates[1:]:
                if len(claimed_items) >= max_group_size:
                    break
                cand_card = _load_spec_card_text(cards_dir, cand)
                if _resolve_ticket_root_cause_key(repo_root, cand, cand_card, decisions_text) == lead_key:
                    claimed_items.append((cand_idx, cand))
                    cards_map[cand.ticket_id] = cand_card

        orig_attempts = {t.ticket_id: t.attempts for _, t in claimed_items}
        claimed_tickets: List[ErrorTicket] = []
        for idx, tk in claimed_items:
            tk.status = "IN_PROGRESS"
            tickets[idx] = tk
            claimed_tickets.append(tk)
        _write_tickets_atomic_unlocked(tickets_path, tickets)
        if host_memory_dir is not None:
            for tk in claimed_tickets:
                upsert_ticket_index(tk, memory_dir=host_memory_dir)

        return {
            "tickets": claimed_tickets,
            "key": lead_key,
            "cards": cards_map,
            "orig_attempts": orig_attempts,
        }


def _release_cluster_siblings_to_open(
    tickets_path: str,
    siblings: List[ErrorTicket],
    orig_attempts: Dict[str, int],
    host_memory_dir: Optional[str] = None,
) -> None:
    if not siblings:
        return
    sibling_ids = {t.ticket_id for t in siblings}
    with _ticket_file_lock(tickets_path):
        all_tickets = load_error_tickets(tickets_path)
        for idx, existing in enumerate(all_tickets):
            if existing.ticket_id in sibling_ids:
                existing.status = "OPEN"
                existing.attempts = orig_attempts.get(existing.ticket_id, 0)
                all_tickets[idx] = existing
                if host_memory_dir is not None:
                    upsert_ticket_index(existing, memory_dir=host_memory_dir)
        _write_tickets_atomic_unlocked(tickets_path, all_tickets)


def _update_ticket_record(
    tickets_path: str,
    ticket: ErrorTicket,
    host_memory_dir: Optional[str] = None,
) -> None:
    with _ticket_file_lock(tickets_path):
        tickets = load_error_tickets(tickets_path)
        replaced = False
        for idx, existing in enumerate(tickets):
            if existing.ticket_id == ticket.ticket_id:
                tickets[idx] = ticket
                replaced = True
                break
        if not replaced:
            tickets.append(ticket)
        _write_tickets_atomic_unlocked(tickets_path, tickets)
        if host_memory_dir is not None:
            upsert_ticket_index(ticket, memory_dir=host_memory_dir)


def _mark_needs_human(
    tickets_path: str,
    ticket: ErrorTicket,
    host_sync_memory_dir: Optional[str],
    reason: str,
    error: Optional[str] = None,
    layer: Optional[str] = None,
) -> Dict[str, Any]:
    """Transition ticket to NEEDS_HUMAN with diagnostic qa_findings and return summary payload."""
    ticket.status = "NEEDS_HUMAN"
    diag = error if error is not None else reason
    ticket.qa_findings = {**(ticket.qa_findings or {}), "self_heal_error": diag}
    _update_ticket_record(tickets_path, ticket, host_sync_memory_dir)
    payload: Dict[str, Any] = {
        "ticket_id": ticket.ticket_id,
        "final_status": "NEEDS_HUMAN",
        "reason": reason,
        "error": diag,
        "attempts": ticket.attempts,
        "commit_sha": ticket.commit_sha,
        "memory_updated": False,
        "worktree_cleaned": True,
    }
    if layer is not None:
        payload["layer"] = layer
    return payload


def _default_git_runner(args: List[str], cwd: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True)


def _resolve_gates_fn(gates_runner: Optional[Callable[..., Dict[str, Any]]]) -> Callable[..., Dict[str, Any]]:
    if gates_runner is not None:
        return gates_runner
    if run_all_gates is not _ORIG_RUN_ALL_GATES:
        return run_all_gates
    return _gates_module.run_all_gates


def _derive_query_hint_terms(ticket: ErrorTicket) -> str:
    raw_q = re.sub(r"\s+", " ", (ticket.query or "")).strip()
    tokens = re.findall(r"[A-Za-z0-9_-]{3,}", raw_q)
    stopwords = {
        "the", "and", "for", "with", "what", "when", "where", "which",
        "how", "does", "are", "was", "were", "from", "into", "that",
        "this", "explain", "describe", "compare",
    }
    keywords: List[str] = []
    seen = set()
    for tok in tokens:
        low = tok.lower()
        if low in stopwords or low in seen:
            continue
        seen.add(low)
        keywords.append(tok)
    extra = " ".join(keywords[:6])
    if extra and extra.lower() != raw_q.lower():
        return f"{raw_q} {extra} evidence summary"
    return f"{raw_q} evidence summary"


def _upsert_worktree_regression_case(
    worktree_dir: str,
    ticket: ErrorTicket,
    layer: str,
    rem_info: Dict[str, Any],
) -> None:
    """Append or update the resolved regression case in worktree_dir/tests/regressions/auto_cases.json."""
    reg_path = Path(worktree_dir) / "tests" / "regressions" / "auto_cases.json"
    reg_path.parent.mkdir(parents=True, exist_ok=True)
    existing: List[Dict[str, Any]] = []
    if reg_path.exists():
        try:
            loaded = json.loads(reg_path.read_text(encoding="utf-8"))
            if isinstance(loaded, list):
                existing = loaded
        except Exception:
            existing = []

    key = ((ticket.query or "").strip().lower(), (ticket.category or "").strip().lower())
    entry: Dict[str, Any] = {
        "trace_id": ticket.run_id,
        "ticket_id": ticket.ticket_id,
        "query": ticket.query,
        "failure_category": ticket.category,
        "resolved_layer": layer,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    if layer == "query_hint" and rem_info.get("rewritten_query"):
        entry["expected_hint"] = str(rem_info["rewritten_query"])
    elif layer == "chunk_enrichment":
        chunk_ids = list(ticket.observed_chunk_ids or []) or [f"ticket_{ticket.ticket_id}_placeholder"]
        entry["mock_chunks"] = [
            {
                "chunk_id": cid,
                "chunk_content": f"Evidence for {(ticket.query or '').strip()[:120]}",
            }
            for cid in chunk_ids[:4]
        ]

    updated = False
    for idx, item in enumerate(existing):
        if not isinstance(item, dict):
            continue
        item_key = (
            str(item.get("query") or "").strip().lower(),
            str(item.get("failure_category") or "").strip().lower(),
        )
        if item_key == key:
            merged = dict(item)
            existing_mock_chunks = item.get("mock_chunks")
            merged.update(entry)
            if isinstance(existing_mock_chunks, list) and existing_mock_chunks:
                merged["mock_chunks"] = existing_mock_chunks
            existing[idx] = merged
            updated = True
            break
    if not updated:
        existing.append(entry)

    reg_path.write_text(json.dumps(existing, indent=2) + "\n", encoding="utf-8")


def _build_query_hint_remediation(
    worktree_dir: str,
    ticket: ErrorTicket,
    model: Optional[BaseChatModel],
    cluster_tickets: Optional[List[ErrorTicket]] = None,
) -> Dict[str, Any]:
    hints_path = Path(worktree_dir) / "data" / "query_hints.json"
    hints_path.parent.mkdir(parents=True, exist_ok=True)
    existing = _load_overlay_items(hints_path, QueryHint)
    targets = cluster_tickets or [ticket]

    hint_tokens: Dict[str, int] = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
    updated = list(existing)
    built_hints: List[QueryHint] = []
    for target_t in targets:
        rewritten = _derive_query_hint_terms(target_t)
        if model is not None:
            hint_prompt = (
                "Rewrite this search query with concise domain synonyms (single line, <= 20 words):\n"
                f"Query: {target_t.query}"
            )
            resp = model.invoke([HumanMessage(content=hint_prompt)])
            raw = getattr(resp, "content", resp)
            if str(raw).strip():
                rewritten = re.sub(r"\s+", " ", str(raw)).strip()[:200]
            tok = _extract_llm_tokens(resp, hint_prompt, str(raw or ""))
            for k in ("prompt_tokens", "completion_tokens", "total_tokens"):
                hint_tokens[k] += tok[k]

        hint = QueryHint(
            hint_id=f"hint_{target_t.ticket_id}",
            pattern=target_t.query.strip(),
            rewritten_query=rewritten,
            ticket_id=target_t.ticket_id,
            created_at=datetime.now(timezone.utc).isoformat(),
        )
        updated = [h for h in updated if h.hint_id != hint.hint_id]
        updated.append(hint)
        built_hints.append(hint)

    hints_path.write_text(
        json.dumps([h.model_dump() for h in updated], indent=2) + "\n",
        encoding="utf-8",
    )
    lead_hint = built_hints[0]
    ids_label = ", ".join(h.hint_id for h in built_hints)
    return {
        "applied": True,
        "layer": "query_hint",
        "target_file": "data/query_hints.json",
        "rewritten_query": lead_hint.rewritten_query,
        "decision_rule": f"Use query hint(s) '{ids_label}' for retrieval queries matching '{lead_hint.pattern[:80]}'.",
        "tokens": hint_tokens,
    }


def _build_chunk_enrichment_remediation(
    worktree_dir: str,
    ticket: ErrorTicket,
    temp_chroma_dir: str,
    cluster_tickets: Optional[List[ErrorTicket]] = None,
) -> Dict[str, Any]:
    enr_path = Path(worktree_dir) / "data" / "chunk_enrichments.json"
    enr_path.parent.mkdir(parents=True, exist_ok=True)
    existing = _load_overlay_items(enr_path, ChunkEnrichment)
    by_id = {e.chunk_id: e for e in existing}
    targets = cluster_tickets or [ticket]

    all_chunk_ids: List[str] = []
    for target_t in targets:
        chunk_ids = list(target_t.observed_chunk_ids or []) or [f"ticket_{target_t.ticket_id}_placeholder"]
        prefix = f"[Context: {target_t.query.strip()[:80]}]"
        for cid in chunk_ids:
            all_chunk_ids.append(cid)
            prev = by_id.get(cid)
            patterns = list(prev.downrank_for_patterns) if prev else []
            if target_t.category == "bad_chunk" and target_t.query.strip() not in patterns:
                patterns.append(target_t.query.strip())
            by_id[cid] = ChunkEnrichment(
                chunk_id=cid,
                context_prefix=prefix,
                expand_neighbors=True,
                downrank_for_patterns=patterns,
            )

    enr_path.write_text(
        json.dumps([e.model_dump() for e in by_id.values()], indent=2) + "\n",
        encoding="utf-8",
    )

    try:
        client = get_chroma_client(temp_chroma_dir)
        synced = sync_enrichments_to_chroma(str(enr_path), chroma_client=client)
    except Exception as exc:
        logger.warning(f"Temp Chroma sync warning for {ticket.ticket_id}: {exc}")
        synced = 0

    uniq_ids = list(dict.fromkeys(all_chunk_ids))
    return {
        "applied": True,
        "layer": "chunk_enrichment",
        "target_file": "data/chunk_enrichments.json",
        "synced_chunks": synced,
        "decision_rule": f"Apply chunk enrichment and neighbor expansion for {', '.join(uniq_ids[:4])}.",
    }


def _extract_llm_tokens(resp: Any, prompt_text: str, reply_text: str) -> Dict[str, int]:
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
    p = max(1, len(prompt_text) // 4) if prompt_text else 0
    c = max(1, len(reply_text) // 4) if reply_text else 0
    return {"prompt_tokens": p, "completion_tokens": c, "total_tokens": p + c}


def _apply_model_or_rule_patch(
    target_path: Path,
    ticket: ErrorTicket,
    spec_card_text: str,
    layer: str,
    model: Optional[BaseChatModel],
    max_changed_lines: int,
    last_failure: str,
    rel_target: Optional[str] = None,
    cluster_tickets: Optional[List[ErrorTicket]] = None,
    cluster_cards: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    reported_target = rel_target or target_path.name
    if model is None and layer != "prompt_rule":
        return {
            "applied": False,
            "layer": layer,
            "target_file": reported_target,
            "reason": "no LLM model or patch_fn available for code_patch",
        }

    if not target_path.exists():
        target_path.parent.mkdir(parents=True, exist_ok=True)
        target_path.write_text("", encoding="utf-8")

    original = target_path.read_text(encoding="utf-8")
    group = cluster_tickets if cluster_tickets and len(cluster_tickets) > 1 else [ticket]

    if model is not None:
        if len(group) > 1:
            cards_lookup = cluster_cards or {}
            bundle_lines: List[str] = []
            for gt in group:
                card_snippet = (cards_lookup.get(gt.ticket_id) or spec_card_text)[:750]
                f_claims = (gt.qa_findings or {}).get("flagged_claims") or []
                clues_txt = (
                    "\n  Flagged: " + "; ".join(str(fc.get("statement", ""))[:100] for fc in f_claims[:3] if isinstance(fc, dict))
                    if f_claims and "Flagged Claims" not in card_snippet
                    else ""
                )
                bundle_lines.append(
                    f"- Ticket `{gt.ticket_id}` | Query: {gt.query}\n  Summary: {card_snippet}{clues_txt}"
                )
            bundle_txt = "\n".join(bundle_lines)[:3000]
            prompt = (
                f"Solve ALL {len(group)} grouped {ticket.category} tickets below with ONE unified, "
                f"minimal non-redundant fix in {reported_target} (layer={layer}).\n"
                f"Previous gate failure: {last_failure or 'none'}\n"
                f"Grouped Tickets & Spec Cards:\n{bundle_txt}\n\n"
                f"File:\n```\n{original[:8000]}\n```\n\n"
                f"Output STRICTLY valid JSON: "
                '{"target": "<exact verbatim snippet>", "replacement": "<unified minimal fix>", "rationale": "<1 concise rule sentence>"}'
            )
        else:
            f_claims = (ticket.qa_findings or {}).get("flagged_claims") or []
            clues_block = ""
            if f_claims and "Flagged Claims" not in spec_card_text:
                clues_lines = [
                    f"- [{fc.get('category') or 'flagged'}] {fc.get('statement', '')[:140]}"
                    for fc in f_claims[:4]
                    if isinstance(fc, dict)
                ]
                if clues_lines:
                    clues_block = "\nFlagged Claims:\n" + "\n".join(clues_lines) + "\n"
            prompt = (
                f"Fix {ticket.category} ticket {ticket.ticket_id} in {reported_target} (layer={layer}).\n"
                f"Query: {ticket.query}\n"
                f"Previous gate failure: {last_failure or 'none'}\n"
                f"Spec Card:\n{spec_card_text[:2000]}\n{clues_block}\n"
                f"File:\n```\n{original[:8000]}\n```\n\n"
                f"Output STRICTLY valid JSON: "
                '{"target": "<exact verbatim snippet>", "replacement": "<minimal fix>", "rationale": "<1 sentence>"}'
            )
        resp = model.invoke([HumanMessage(content=prompt)])
        raw = getattr(resp, "content", resp)
        if isinstance(raw, list):
            raw = "".join(str(b.get("text", "")) if isinstance(b, dict) else str(b) for b in raw)
        cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", str(raw).strip(), flags=re.MULTILINE).strip()
        parsed = json.loads(cleaned)
        target_block = str(parsed.get("target", ""))
        repl_block = str(parsed.get("replacement", ""))
        rationale = str(parsed.get("rationale", f"Scoped {layer} fix for {ticket.ticket_id}"))
        ok, reason = validate_patch_scope(original, target_block, repl_block, max_changed_lines=max_changed_lines)
        if not ok:
            raise ValueError(f"Patch rejected by scope guard: {reason}")
        target_path.write_text(original.replace(target_block, repl_block, 1), encoding="utf-8")
        return {
            "applied": True,
            "layer": layer,
            "target_file": reported_target,
            "decision_rule": rationale,
            "tokens": _extract_llm_tokens(resp, prompt, str(raw)),
        }

    ids_csv = ",".join(gt.ticket_id for gt in group)
    queries_preview = "; ".join(gt.query.strip()[:45] for gt in group[:3])
    rule_line = f"- [{ids_csv}] For '{queries_preview}', verify claims strictly against cited chunks."
    if rule_line not in original:
        suffix = "" if (not original or original.endswith("\n")) else "\n"
        target_path.write_text(f"{original}{suffix}{rule_line}\n", encoding="utf-8")
    return {
        "applied": True,
        "layer": "prompt_rule",
        "target_file": reported_target,
        "decision_rule": f"Enforce strict citation verification for '{queries_preview[:80]}'.",
    }


def _apply_remediation(
    worktree_dir: str,
    layer: str,
    ticket: ErrorTicket,
    spec_card_text: str,
    temp_chroma_dir: str,
    model: Optional[BaseChatModel],
    max_changed_lines: int,
    last_failure: str,
    remediation_fn: Optional[Callable[..., Dict[str, Any]]],
    cluster_tickets: Optional[List[ErrorTicket]] = None,
    cluster_cards: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    if remediation_fn is not None:
        rem_kwargs: Dict[str, Any] = {
            "worktree_dir": worktree_dir,
            "layer": layer,
            "ticket": ticket,
            "spec_card_text": spec_card_text,
            "temp_chroma_dir": temp_chroma_dir,
            "last_failure": last_failure,
        }
        try:
            rem_sig = inspect.signature(remediation_fn)
            has_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in rem_sig.parameters.values())
            if cluster_tickets is not None and ("cluster_tickets" in rem_sig.parameters or has_kw):
                rem_kwargs["cluster_tickets"] = cluster_tickets
        except (TypeError, ValueError):
            pass
        return remediation_fn(**rem_kwargs)

    if layer == "query_hint":
        return _build_query_hint_remediation(worktree_dir, ticket, model, cluster_tickets=cluster_tickets)
    if layer == "chunk_enrichment":
        return _build_chunk_enrichment_remediation(worktree_dir, ticket, temp_chroma_dir, cluster_tickets=cluster_tickets)
    if layer == "prompt_rule":
        target_path, rel_target = _resolve_prompt_rule_target(worktree_dir, ticket, spec_card_text)
        return _apply_model_or_rule_patch(
            target_path,
            ticket,
            spec_card_text,
            layer,
            model,
            max_changed_lines,
            last_failure,
            rel_target=rel_target,
            cluster_tickets=cluster_tickets,
            cluster_cards=cluster_cards,
        )

    rel_target = _resolve_code_patch_target(ticket, spec_card_text)
    return _apply_model_or_rule_patch(
        Path(worktree_dir) / rel_target,
        ticket,
        spec_card_text,
        layer,
        model,
        max_changed_lines,
        last_failure,
        rel_target=rel_target,
        cluster_tickets=cluster_tickets,
        cluster_cards=cluster_cards,
    )


def _resolve_aux_dirs(
    abs_repo: str,
    tickets_path: str,
    memory_dir: Optional[str],
    cards_dir: Optional[str],
) -> tuple[str, str]:
    abs_tickets = Path(tickets_path).resolve()
    repo_resolved = Path(abs_repo).resolve()
    tickets_inside_repo = repo_resolved in abs_tickets.parents or abs_tickets.parent == repo_resolved

    if memory_dir is not None:
        resolved_memory = memory_dir
    elif tickets_inside_repo:
        resolved_memory = os.path.join(abs_repo, "memory")
    else:
        resolved_memory = os.path.join(str(abs_tickets.parent), "memory")

    if cards_dir is not None:
        resolved_cards = cards_dir
    elif tickets_inside_repo:
        resolved_cards = os.path.join(abs_repo, "logs", "spec_cards")
    else:
        resolved_cards = os.path.join(str(abs_tickets.parent), "spec_cards")

    return resolved_memory, resolved_cards


def process_next_ticket(
    tickets_path: str = "logs/error_tickets.jsonl",
    dry_run: bool = False,
    create_pr: bool = False,
    repo_root: Optional[str] = None,
    cards_dir: Optional[str] = None,
    memory_dir: Optional[str] = None,
    chroma_dir: Optional[str] = None,
    base_branch: str = "dev",
    max_attempts: int = 2,
    max_changed_lines: int = 50,
    model: Optional[BaseChatModel] = None,
    git_runner: Optional[Callable[[List[str], str], subprocess.CompletedProcess]] = None,
    pr_creator: Optional[Callable[[str, str, str, str, str], Dict[str, Any]]] = None,
    gates_runner: Optional[Callable[..., Dict[str, Any]]] = None,
    agent_runner: Optional[Callable[[str], Any]] = None,
    remediation_fn: Optional[Callable[..., Dict[str, Any]]] = None,
    patch_fn: Optional[Callable[..., Dict[str, Any]]] = None,
    run_pytest: bool = True,
    group_similar: bool = True,
    max_group_size: int = 5,
) -> Dict[str, Any]:
    """Claim the oldest OPEN ErrorTicket (and same-root-cause siblings when enabled), repair in an isolated worktree, verify L1-L4, and open a Draft PR."""
    abs_repo = os.path.abspath(repo_root or str(_DEFAULT_REPO_ROOT))
    host_memory_dir, resolved_cards_dir = _resolve_aux_dirs(abs_repo, tickets_path, memory_dir, cards_dir)
    repo_resolved = Path(abs_repo).resolve()
    mem_resolved = Path(host_memory_dir).resolve()
    memory_is_outside_repo = repo_resolved not in mem_resolved.parents and mem_resolved != repo_resolved
    host_sync_memory_dir = host_memory_dir if memory_is_outside_repo else None

    git_exec = git_runner or _default_git_runner
    pr_exec = pr_creator or open_draft_pr
    gate_exec = _resolve_gates_fn(gates_runner)
    active_remediation_fn = remediation_fn or patch_fn

    if dry_run:
        clusters = group_open_tickets(
            tickets_path=tickets_path,
            cards_dir=resolved_cards_dir,
            memory_dir=host_memory_dir,
            repo_root=abs_repo,
            max_group_size=max_group_size if group_similar else 1,
        )
        if not clusters:
            return {"final_status": "NO_OPEN_TICKETS", "worktree_cleaned": True, "memory_updated": False}
        first = clusters[0]
        preview_list = first["tickets"]
        preview = preview_list[0]
        layer, _, target_file = first["key"]
        return {
            "ticket_id": preview.ticket_id,
            "ticket_ids": [t.ticket_id for t in preview_list],
            "group_size": len(preview_list),
            "target_file": target_file,
            "final_status": "DRY_RUN_READY",
            "layer": layer,
            "worktree_cleaned": True,
            "memory_updated": False,
        }

    active_model = model
    if active_model is None and active_remediation_fn is None:
        active_model = _init_default_model()

    decisions_text = load_decisions(host_memory_dir)
    claimed_bundle = _claim_oldest_open_cluster(
        tickets_path=tickets_path,
        cards_dir=resolved_cards_dir,
        decisions_text=decisions_text,
        repo_root=abs_repo,
        host_memory_dir=host_sync_memory_dir,
        group_similar=group_similar,
        max_group_size=max_group_size,
    )
    if claimed_bundle is None:
        return {"final_status": "NO_OPEN_TICKETS", "worktree_cleaned": True, "memory_updated": False}

    cluster: List[ErrorTicket] = claimed_bundle["tickets"]
    cluster_cards: Dict[str, str] = claimed_bundle["cards"]
    orig_attempts: Dict[str, int] = claimed_bundle["orig_attempts"]
    ticket = cluster[0]
    siblings = cluster[1:]
    spec_card_text = cluster_cards[ticket.ticket_id]
    current_layer = claimed_bundle["key"][0]
    group_label = f"{ticket.ticket_id} (+{len(siblings)} sibling)" if siblings else ticket.ticket_id
    _write_agent_progress(
        ticket_id=ticket.ticket_id,
        status="running",
        current_stage="worktree",
        detail=f"Claimed {group_label} (layer={current_layer}); creating isolated git worktree...",
        layer=current_layer,
        attempt=0,
        max_attempts=max_attempts,
        stage_updates={"claim": "done", "worktree": "active"},
    )

    branch_name = f"self-heal/{ticket.ticket_id}"
    worktree_dir = tempfile.mkdtemp(prefix="self_heal_wt_")
    os.rmdir(worktree_dir)

    temp_chroma_base: Optional[str] = None
    src_chroma = chroma_dir if chroma_dir is not None else os.path.join(abs_repo, ".chroma")

    wt_created = False
    keep_branch = False

    try:
        start_point = "HEAD"
        for candidate_ref in (base_branch, f"origin/{base_branch}"):
            if candidate_ref:
                ref_proc = git_exec(["rev-parse", "--verify", candidate_ref], abs_repo)
                if ref_proc.returncode == 0:
                    start_point = candidate_ref
                    break

        wt_proc = git_exec(["worktree", "add", worktree_dir, "-b", branch_name, start_point], abs_repo)
        if wt_proc.returncode != 0:
            _release_cluster_siblings_to_open(tickets_path, siblings, orig_attempts, host_sync_memory_dir)
            return _mark_needs_human(
                tickets_path,
                ticket,
                host_sync_memory_dir,
                reason=f"Failed to create git worktree: {wt_proc.stderr.strip()}",
            )
        wt_created = True

        last_failure = ""
        token_totals: Dict[str, Any] = {
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "total_tokens": 0,
            "replay_mode": None,
        }

        def _add_tokens(t_dict: Optional[Dict[str, Any]], replay_mode: Optional[str] = None) -> None:
            if isinstance(t_dict, dict):
                token_totals["prompt_tokens"] += int(t_dict.get("prompt_tokens") or 0)
                token_totals["completion_tokens"] += int(t_dict.get("completion_tokens") or 0)
                token_totals["total_tokens"] += int(t_dict.get("total_tokens") or 0)
            if replay_mode:
                token_totals["replay_mode"] = replay_mode

        for attempt in range(1, max_attempts + 1):
            for ct in cluster:
                ct.attempts += 1
            _cleanup_temp_chroma(temp_chroma_base)
            temp_chroma_base = tempfile.mkdtemp(prefix=f"self_heal_chroma_a{attempt}_")
            clone_chroma_for_worktree(src_chroma, temp_chroma_base)

            if attempt > 1:
                git_exec(["checkout", "--", "."], worktree_dir)
                git_exec(["clean", "-fd"], worktree_dir)
                current_layer = _ESCALATION_ORDER.get(current_layer, current_layer)

            _write_agent_progress(
                ticket_id=ticket.ticket_id,
                status="running",
                current_stage="remediate",
                detail=f"Attempt {attempt}/{max_attempts} (layer={current_layer}): proposing & applying patch...",
                layer=current_layer,
                attempt=attempt,
                max_attempts=max_attempts,
                stage_updates={"remediate": "active"},
                reset_gates=True,
            )

            try:
                rem_info = _apply_remediation(
                    worktree_dir=worktree_dir,
                    layer=current_layer,
                    ticket=ticket,
                    spec_card_text=spec_card_text,
                    temp_chroma_dir=temp_chroma_base,
                    model=active_model,
                    max_changed_lines=max_changed_lines,
                    last_failure=last_failure,
                    remediation_fn=active_remediation_fn,
                    cluster_tickets=cluster,
                    cluster_cards=cluster_cards,
                )
            except Exception as exc:
                last_failure = f"Remediation error ({current_layer}): {exc}"
                logger.warning(last_failure)
                _write_agent_progress(
                    ticket_id=ticket.ticket_id,
                    status="running",
                    current_stage="remediate",
                    detail=last_failure[:180],
                    layer=current_layer,
                    attempt=attempt,
                    max_attempts=max_attempts,
                    stage_updates={"remediate": "failed"},
                )
                continue

            if rem_info.get("applied") is False:
                last_failure = str(rem_info.get("reason") or f"Remediation not applied ({current_layer})")
                logger.warning(last_failure)
                _write_agent_progress(
                    ticket_id=ticket.ticket_id,
                    status="running",
                    current_stage="remediate",
                    detail=last_failure[:180],
                    layer=current_layer,
                    attempt=attempt,
                    max_attempts=max_attempts,
                    stage_updates={"remediate": "failed"},
                )
                continue

            _add_tokens(rem_info.get("tokens"))
            for ct in cluster:
                _upsert_worktree_regression_case(worktree_dir, ct, current_layer, rem_info)
            _write_agent_progress(
                ticket_id=ticket.ticket_id,
                status="running",
                current_stage="l1",
                detail=f"Attempt {attempt}/{max_attempts}: patched {rem_info.get('target_file', current_layer)}; running L1-L4 gates for {len(cluster)} ticket(s)...",
                layer=current_layer,
                attempt=attempt,
                max_attempts=max_attempts,
                stage_updates={"remediate": "done"},
            )

            gate_kwargs: Dict[str, Any] = {
                "ticket": ticket,
                "max_changed_lines": max_changed_lines,
                "temp_chroma_dir": temp_chroma_base,
                "agent_runner": agent_runner,
                "run_pytest": run_pytest,
            }
            try:
                gate_sig = inspect.signature(gate_exec)
                has_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in gate_sig.parameters.values())
                if "remediation_layer" in gate_sig.parameters or has_kw:
                    gate_kwargs["remediation_layer"] = current_layer
                if "tickets" in gate_sig.parameters or has_kw:
                    gate_kwargs["tickets"] = cluster
            except (TypeError, ValueError):
                pass

            gate_res = gate_exec(worktree_dir, **gate_kwargs)
            v_info = ((gate_res.get("layers") or {}).get("L3") or {}).get("verify_ticket") or {}
            if isinstance(v_info, dict):
                _add_tokens(v_info.get("tokens"), replay_mode=v_info.get("replay_mode"))

            if not gate_res.get("passed", False):
                last_failure = str(gate_res.get("reason") or "L1-L4 gates failed")
                continue

            # Gates passed: update Tier-1/Tier-2 memory inside worktree before committing
            cluster_ids = [ct.ticket_id for ct in cluster]
            final_state = "PR_OPEN" if create_pr else "VERIFIED"
            for ct in cluster:
                qf = dict(ct.qa_findings or {})
                if token_totals["total_tokens"] > 0 or token_totals["replay_mode"]:
                    qf["self_heal_tokens"] = dict(token_totals)
                if len(cluster) > 1:
                    qf["grouped_with"] = [tid for tid in cluster_ids if tid != ct.ticket_id]
                ct.qa_findings = qf
                ct.status = final_state

            wt_memory_dir = os.path.join(worktree_dir, "memory")
            decision_rule = rem_info.get(
                "decision_rule",
                f"Resolved {ticket.category} via {current_layer} remediation.",
            )
            ids_joined = ",".join(cluster_ids)
            progress_msg = (
                f"Resolved {', '.join(cluster_ids)} ({ticket.category}) on attempt {ticket.attempts} "
                f"via layer={current_layer}."
            )

            append_decision(ids_joined, decision_rule, memory_dir=wt_memory_dir)
            append_progress(progress_msg, memory_dir=wt_memory_dir)
            for ct in cluster:
                upsert_ticket_index(ct, memory_dir=wt_memory_dir)

            if memory_is_outside_repo:
                append_decision(ids_joined, decision_rule, memory_dir=host_memory_dir)
                append_progress(progress_msg, memory_dir=host_memory_dir)

            git_exec(["add", "-A"], worktree_dir)
            diff_names_proc = git_exec(["diff", "--cached", "--name-only"], worktree_dir)
            changed_files = [
                ln.strip()
                for ln in (diff_names_proc.stdout or "").splitlines()
                if ln.strip()
            ] if diff_names_proc.returncode == 0 else list(gate_res.get("changed_files", []))

            commit_msg = f"fix(self-heal): resolve {', '.join(cluster_ids)} ({ticket.category}) via {current_layer}"
            commit_proc = git_exec(["commit", "-m", commit_msg], worktree_dir)
            if commit_proc.returncode != 0:
                last_failure = f"git commit failed: {commit_proc.stderr.strip()}"
                for ct in cluster:
                    ct.status = "IN_PROGRESS"
                continue

            rev_proc = git_exec(["rev-parse", "HEAD"], worktree_dir)
            commit_sha = (rev_proc.stdout or "").strip() if rev_proc.returncode == 0 else ""
            for ct in cluster:
                ct.commit_sha = commit_sha or None

            if not create_pr:
                keep_branch = True
                for ct in cluster:
                    _update_ticket_record(tickets_path, ct, host_sync_memory_dir)
                tok_msg = f" · {token_totals['total_tokens']:,} tok" if token_totals["total_tokens"] > 0 else ""
                _write_agent_progress(
                    ticket_id=ticket.ticket_id,
                    status="done",
                    current_stage="finish",
                    detail=f"VERIFIED {group_label} on branch {branch_name} ({str(ticket.commit_sha or '')[:7]}){tok_msg}",
                    layer=current_layer,
                    attempt=ticket.attempts,
                    max_attempts=max_attempts,
                    stage_updates={"finish": "done"},
                )
                return {
                    "ticket_id": ticket.ticket_id,
                    "ticket_ids": cluster_ids,
                    "verified_ticket_ids": cluster_ids,
                    "group_size": len(cluster),
                    "final_status": "VERIFIED",
                    "layer": current_layer,
                    "attempts": ticket.attempts,
                    "commit_sha": ticket.commit_sha,
                    "pr_url": None,
                    "memory_updated": True,
                    "worktree_cleaned": True,
                    "tokens": dict(token_totals),
                }

            layers = gate_res.get("layers") or {}
            l2_info = layers.get("L2") or {}
            l3_info = layers.get("L3") or {}
            verify_info = l3_info.get("verify_ticket") or {}
            qa_verdict = (
                f"passed={verify_info.get('passed', l3_info.get('passed', gate_res.get('passed', True)))}"
                f" (checks={', '.join(verify_info.get('checks_run', [])) or 'l3'})"
            )
            pytest_summary = (
                f"L2={'skipped' if l2_info.get('skipped') else ('passed' if l2_info.get('passed', True) else 'failed')}, "
                f"L3={'skipped' if not run_pytest or l3_info.get('skipped') else ('passed' if l3_info.get('passed', True) else 'failed')}"
            )
            files_md = ", ".join(f"`{p}`" for p in changed_files[:12]) or "`none`"

            pr_suffix = f" (+{len(siblings)} sibling)" if siblings else ""
            pr_title = f"[Self-Heal Draft] {ticket.ticket_id}{pr_suffix}: {ticket.category}"
            queries_md = "; ".join(f"`{ct.query}`" for ct in cluster)
            pr_body = (
                f"## Autonomous Self-Improving Debugger Draft PR\n\n"
                f"- **Ticket ID(s):** {', '.join(f'`{tid}`' for tid in cluster_ids)}\n"
                f"- **Category:** `{ticket.category}`\n"
                f"- **Layer:** `{current_layer}`\n"
                f"- **Query(s):** {queries_md}\n"
                f"- **Attempts:** `{ticket.attempts}`\n"
                f"- **Commit:** `{commit_sha}`\n"
                f"- **Changed Files:** {files_md}\n"
                f"- **QA Replay Verdict:** {qa_verdict}\n"
                f"- **Pytest Summary:** {pytest_summary}\n"
                f"- **Verification:** Tier-3 L1-L4 gates passed\n\n"
                "_Draft PR opened automatically; human review required before merge._"
            )

            try:
                push_proc = git_exec(["push", "-u", "origin", branch_name], worktree_dir)
                if push_proc.returncode != 0:
                    err_msg = f"git push failed: {(push_proc.stderr or '').strip()}"
                    _release_cluster_siblings_to_open(tickets_path, siblings, orig_attempts, host_sync_memory_dir)
                    return _mark_needs_human(
                        tickets_path,
                        ticket,
                        host_sync_memory_dir,
                        reason=err_msg,
                        error=err_msg,
                    )

                pr_res = pr_exec(branch_name, base_branch, pr_title, pr_body, worktree_dir)
            except Exception as exc:
                err_msg = f"Push/Draft PR error: {exc}"
                logger.exception(err_msg)
                _release_cluster_siblings_to_open(tickets_path, siblings, orig_attempts, host_sync_memory_dir)
                return _mark_needs_human(
                    tickets_path,
                    ticket,
                    host_sync_memory_dir,
                    reason=err_msg,
                    error=str(exc),
                )

            pr_url = pr_res.get("url") if isinstance(pr_res, dict) else None
            if not pr_url:
                err_msg = (
                    pr_res.get("error", "Draft PR creation failed")
                    if isinstance(pr_res, dict)
                    else "Draft PR creation failed"
                )
                _release_cluster_siblings_to_open(tickets_path, siblings, orig_attempts, host_sync_memory_dir)
                return _mark_needs_human(
                    tickets_path,
                    ticket,
                    host_sync_memory_dir,
                    reason=err_msg,
                    error=err_msg,
                )

            keep_branch = True
            for ct in cluster:
                ct.pr_url = pr_url
                ct.status = "PR_OPEN"
                _update_ticket_record(tickets_path, ct, host_sync_memory_dir)
            _write_agent_progress(
                ticket_id=ticket.ticket_id,
                status="done",
                current_stage="finish",
                detail=f"PR_OPEN for {group_label}: {pr_url}",
                layer=current_layer,
                attempt=ticket.attempts,
                max_attempts=max_attempts,
                stage_updates={"finish": "done"},
            )
            return {
                "ticket_id": ticket.ticket_id,
                "ticket_ids": cluster_ids,
                "verified_ticket_ids": cluster_ids,
                "group_size": len(cluster),
                "final_status": "PR_OPEN",
                "layer": current_layer,
                "attempts": ticket.attempts,
                "commit_sha": ticket.commit_sha,
                "pr_url": pr_url,
                "memory_updated": True,
                "worktree_cleaned": True,
                "tokens": dict(token_totals),
            }

        if token_totals["total_tokens"] > 0 or token_totals["replay_mode"]:
            ticket.qa_findings = {**(ticket.qa_findings or {}), "self_heal_tokens": dict(token_totals)}

        _release_cluster_siblings_to_open(tickets_path, siblings, orig_attempts, host_sync_memory_dir)
        if memory_is_outside_repo:
            append_progress(
                f"Ticket {ticket.ticket_id} ({ticket.category}) escalated to NEEDS_HUMAN after {ticket.attempts} attempt(s): {last_failure[:160]}",
                memory_dir=host_memory_dir,
            )
        _write_agent_progress(
            ticket_id=ticket.ticket_id,
            status="error",
            current_stage="finish",
            detail=f"NEEDS_HUMAN ({ticket.ticket_id}): {last_failure[:180]}",
            layer=current_layer,
            attempt=ticket.attempts,
            max_attempts=max_attempts,
            stage_updates={"finish": "failed"},
        )
        return _mark_needs_human(
            tickets_path,
            ticket,
            host_sync_memory_dir,
            reason=last_failure,
            layer=current_layer,
        )
    except Exception as exc:
        logger.exception(f"Unexpected self-improve failure for {ticket.ticket_id}: {exc}")
        _release_cluster_siblings_to_open(tickets_path, siblings, orig_attempts, host_sync_memory_dir)
        _write_agent_progress(
            ticket_id=ticket.ticket_id,
            status="error",
            current_stage="finish",
            detail=f"Unexpected error: {exc}"[:180],
            layer=current_layer,
            attempt=ticket.attempts,
            max_attempts=max_attempts,
            stage_updates={"finish": "failed"},
        )
        return _mark_needs_human(
            tickets_path,
            ticket,
            host_sync_memory_dir,
            reason=f"Unexpected self-improve error: {exc}",
            error=str(exc),
            layer=current_layer,
        )
    finally:
        if wt_created:
            git_exec(["worktree", "remove", "--force", worktree_dir], abs_repo)
            if os.path.exists(worktree_dir):
                shutil.rmtree(worktree_dir, ignore_errors=True)
            if not keep_branch:
                git_exec(["branch", "-D", branch_name], abs_repo)
        _cleanup_temp_chroma(temp_chroma_base)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Step-by-Step Self-Improving Debugger Agent")
    parser.add_argument("--tickets-path", default="logs/error_tickets.jsonl")
    parser.add_argument("--cards-dir", default=None)
    parser.add_argument("--memory-dir", default=None)
    parser.add_argument("--chroma-dir", default=None)
    parser.add_argument("--base-branch", default="dev")
    parser.add_argument("--max-attempts", type=int, default=2)
    parser.add_argument("--max-lines", type=int, default=50)
    parser.add_argument("--create-pr", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--no-group", action="store_true")
    args = parser.parse_args(argv)

    default_model = None if args.dry_run else _init_default_model()
    result = process_next_ticket(
        tickets_path=args.tickets_path,
        dry_run=args.dry_run,
        create_pr=args.create_pr,
        cards_dir=args.cards_dir,
        memory_dir=args.memory_dir,
        chroma_dir=args.chroma_dir,
        base_branch=args.base_branch,
        max_attempts=args.max_attempts,
        max_changed_lines=args.max_lines,
        model=default_model,
        group_similar=not args.no_group,
    )
    print(json.dumps(result, indent=2, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
