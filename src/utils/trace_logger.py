"""
src/utils/trace_logger.py
Append-only structured TaskTraceLog JSONL writer and DuckDB query helper.
"""

from datetime import datetime, timezone
import json
import logging
import os
import threading
import uuid
from typing import Any, Dict, List, Optional
import duckdb

from src.utils.schemas import TaskTraceLog

logger = logging.getLogger(__name__)

_LOG_LOCK = threading.Lock()
_DEFAULT_LOG_PATH = "logs/agent_runs.jsonl"


def get_trace_log_path(log_path: Optional[str] = None) -> str:
    """Resolve the active TaskTraceLog JSONL file path."""
    path = log_path or os.environ.get("AGENT_TRACE_LOG_PATH") or _DEFAULT_LOG_PATH
    if not os.path.isabs(path):
        path = os.path.abspath(path)
    return path


def generate_run_id(prefix: str = "run") -> str:
    """Generate a unique run identifier for TaskTraceLog entries."""
    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    short = uuid.uuid4().hex[:6]
    return f"{prefix}_{ts}_{short}"


def append_task_trace(trace: TaskTraceLog, log_path: Optional[str] = None) -> str:
    """Thread-safely append a TaskTraceLog entry to the JSONL log file."""
    target = get_trace_log_path(log_path)
    os.makedirs(os.path.dirname(target), exist_ok=True)
    line = json.dumps(trace.model_dump(), default=str)
    with _LOG_LOCK:
        with open(target, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    return target


def read_task_traces(log_path: Optional[str] = None, limit: Optional[int] = None) -> List[TaskTraceLog]:
    """Read TaskTraceLog entries from JSONL, skipping malformed lines safely."""
    target = get_trace_log_path(log_path)
    if not os.path.exists(target):
        return []
    traces: List[TaskTraceLog] = []
    with open(target, "r", encoding="utf-8") as f:
        for raw_line in f:
            line = raw_line.strip()
            if not line:
                continue
            try:
                traces.append(TaskTraceLog(**json.loads(line)))
            except Exception as e:
                logger.debug(f"Skipping malformed trace line: {e}")
    if limit is not None and limit > 0:
        return traces[-limit:]
    return traces


def query_trace_logs_sql(sql_query: str, log_path: Optional[str] = None) -> List[Dict[str, Any]]:
    """Query logs/agent_runs.jsonl directly via DuckDB read_json_auto."""
    target = get_trace_log_path(log_path)
    if not os.path.exists(target):
        return []
    normalized = target.replace("\\", "/")
    conn = duckdb.connect(database=":memory:")
    try:
        conn.execute(
            f"CREATE OR REPLACE VIEW agent_runs AS SELECT * FROM read_json_auto('{normalized}')"
        )
        rel = conn.execute(sql_query)
        if rel.description is None:
            return []
        cols = [d[0] for d in rel.description]
        return [dict(zip(cols, row)) for row in rel.fetchall()]
    finally:
        conn.close()
