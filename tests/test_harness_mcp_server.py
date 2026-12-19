import io
import json
import os
import subprocess
import sys

import pytest

from src.utils.schemas import ErrorTicket, StageEvent, StageTiming, TaskTraceLog


def test_mcp_initialize_list_and_notification():
    from scripts.harness_mcp_server import handle_jsonrpc_message

    # Notification returns None
    assert handle_jsonrpc_message({"jsonrpc": "2.0", "method": "notifications/initialized"}) is None

    init_resp = handle_jsonrpc_message({
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {"protocolVersion": "2025-03-26", "capabilities": {}},
    })
    assert init_resp["id"] == 1
    assert init_resp["result"]["serverInfo"]["name"] == "deepagent-harness"
    assert init_resp["result"]["protocolVersion"] == "2025-03-26"
    assert "resources" in init_resp["result"]["capabilities"]

    list_resp = handle_jsonrpc_message({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    tools_by_name = {t["name"]: t for t in list_resp["result"]["tools"]}
    assert set(tools_by_name.keys()) == {
        "open_harness_board",
        "get_harness_status",
        "list_tickets",
        "get_ticket_detail",
        "run_qa_audit",
        "run_self_improve",
        "get_harness_memory",
    }
    assert tools_by_name["open_harness_board"]["_meta"]["ui"]["resourceUri"] == "ui://harness/tickets.html"
    assert tools_by_name["open_harness_board"]["_meta"]["ui"]["visibility"] == ["model", "app"]
    ep_types = [e["type"] for e in tools_by_name["open_harness_board"]["_meta"]["com.google.antigravity/ui"]["entrypoints"]]
    assert ep_types == ["aux_pane", "global"]
    assert tools_by_name["list_tickets"]["_meta"]["ui"]["resourceUri"] == "ui://harness/tickets.html"
    assert tools_by_name["get_ticket_detail"]["_meta"]["ui"]["resourceUri"] == "ui://harness/tickets.html"
    for t in tools_by_name.values():
        assert "app" in t["_meta"]["ui"]["visibility"]

    unknown = handle_jsonrpc_message({"jsonrpc": "2.0", "id": 3, "method": "unknown/method"})
    assert unknown["error"]["code"] == -32601


def test_mcp_status_tickets_detail_and_memory(tmp_path, monkeypatch):
    from scripts.harness_mcp_server import handle_jsonrpc_message
    from src.utils.harness_memory import append_decision, append_progress, upsert_ticket_index, write_spec_card
    from src.utils.trace_logger import append_task_trace

    log_path = tmp_path / "agent_runs.jsonl"
    tickets_path = tmp_path / "error_tickets.jsonl"
    cursor_path = tmp_path / "qa_audit_cursor.json"
    cards_dir = tmp_path / "spec_cards"
    mem_dir = tmp_path / "memory"
    hints_path = tmp_path / "query_hints.json"
    enr_path = tmp_path / "chunk_enrichments.json"
    rubric_path = tmp_path / "qa_rubric.json"

    monkeypatch.setenv("AGENT_TRACE_LOG_PATH", str(log_path))
    monkeypatch.setenv("ERROR_TICKETS_PATH", str(tickets_path))
    monkeypatch.setenv("QA_CURSOR_PATH", str(cursor_path))
    monkeypatch.setenv("SPEC_CARDS_DIR", str(cards_dir))
    monkeypatch.setenv("HARNESS_MEMORY_DIR", str(mem_dir))
    monkeypatch.setenv("QUERY_HINTS_PATH", str(hints_path))
    monkeypatch.setenv("CHUNK_ENRICHMENTS_PATH", str(enr_path))
    monkeypatch.setenv("QA_RUBRIC_PATH", str(rubric_path))

    append_task_trace(
        TaskTraceLog(
            run_id="r1",
            timestamp="2026-12-19T00:00:00Z",
            query="Q1",
            decision_engine="jev_cloud",
            faithfulness_score=0.875,
            self_healing_applied=True,
            healing_strategy="evidence_grounded_rewrite",
            stage_timings=[
                StageTiming(
                    stage="self_healing_and_eval",
                    elapsed_ms=4081.0,
                    total_tokens=4174,
                    events=[
                        StageEvent(fn="evaluate_faithfulness_jev (Draft 1)", detail="score=0.792 (19/24 claims, engine=jev_cloud)", elapsed_ms=447.0),
                        StageEvent(fn="_invoke_healing_rewrite", detail="attempt=1, flagged=5", elapsed_ms=3155.0, total_tokens=4174),
                        StageEvent(fn="evaluate_faithfulness_jev (Attempt 1 Re-Audit)", detail="score=0.875 (21/24 claims, engine=jev_cloud)", elapsed_ms=479.0),
                    ],
                )
            ],
        ),
        log_path=str(log_path),
    )
    cursor_path.write_text(json.dumps({"audited_run_ids": ["r1"]}), encoding="utf-8")

    t1 = ErrorTicket(
        ticket_id="err_001",
        run_id="r1",
        status="OPEN",
        category="bad_chunk",
        query="Q1",
        qa_findings={"reason": "bad chunk detected", "self_healing_applied": True},
        created_at="2026-12-19T00:01:00Z",
    )
    t2 = ErrorTicket(
        ticket_id="err_002",
        run_id="r2",
        status="PR_OPEN",
        category="retrieval_miss",
        query="Q2",
        pr_url="https://github.com/org/repo/pull/9",
        commit_sha="abc1234",
        created_at="2026-12-19T00:02:00Z",
    )
    tickets_path.write_text(
        t1.model_dump_json() + "\n" + t2.model_dump_json() + "\n",
        encoding="utf-8",
    )
    upsert_ticket_index(t1, memory_dir=str(mem_dir))
    upsert_ticket_index(t2, memory_dir=str(mem_dir))
    write_spec_card(t1, {"final_answer": "Sample draft"}, cards_dir=str(cards_dir))
    append_decision("err_002", "Keep filter during CRAG", memory_dir=str(mem_dir))
    append_progress("Opened PR #9 for err_002", memory_dir=str(mem_dir))
    hints_path.write_text(json.dumps([{"hint_id": "h1", "pattern": "q2", "rewritten_query": "q2 expanded"}]), encoding="utf-8")
    enr_path.write_text(json.dumps([{"chunk_id": "c1", "context_prefix": "[Summary]"}]), encoding="utf-8")
    rubric_path.write_text(json.dumps([{"rule_id": "rule1", "pattern": "oops"}]), encoding="utf-8")

    # 1. Status tool
    st_resp = handle_jsonrpc_message({
        "jsonrpc": "2.0", "id": 10, "method": "tools/call",
        "params": {"name": "get_harness_status", "arguments": {}},
    })
    assert st_resp["result"]["isError"] is False
    st_data = json.loads(st_resp["result"]["content"][0]["text"])
    assert st_data["open_tickets"] == 1
    assert st_data["pr_open_tickets"] == 1
    assert st_data["total_runs"] == 1
    assert st_data["self_healed_runs"] == 1
    assert st_data["qa_audited_runs"] == 1
    assert st_data["query_hints_count"] == 1
    assert st_data["chunk_enrichments_count"] == 1
    assert st_data["decisions_count"] == 1

    # 2. List tickets (filtered)
    lt_resp = handle_jsonrpc_message({
        "jsonrpc": "2.0", "id": 11, "method": "tools/call",
        "params": {"name": "list_tickets", "arguments": {"status": "OPEN"}},
    })
    lt_data = json.loads(lt_resp["result"]["content"][0]["text"])
    assert lt_data["count"] == 1
    assert lt_data["tickets"][0]["ticket_id"] == "err_001"
    assert lt_data["tickets"][0]["self_healing_applied"] is True
    assert "0.792" in (lt_data["tickets"][0]["trigger_summary"] or "")

    # 3. Get ticket detail + Spec Card
    dt_resp = handle_jsonrpc_message({
        "jsonrpc": "2.0", "id": 12, "method": "tools/call",
        "params": {"name": "get_ticket_detail", "arguments": {"ticket_id": "err_001"}},
    })
    dt_data = json.loads(dt_resp["result"]["content"][0]["text"])
    assert dt_data["ticket"]["ticket_id"] == "err_001"
    assert "Spec Card: err_001" in dt_data["spec_card"]
    diag = dt_data["run_diagnostics"]
    assert diag["flagged_claims"] == 5
    assert "0.792" in diag["draft1_detail"]
    assert "0.875" in diag["final_detail"]
    assert "Draft 1 needed Jev rescue" in diag["explanation"]

    miss_resp = handle_jsonrpc_message({
        "jsonrpc": "2.0", "id": 13, "method": "tools/call",
        "params": {"name": "get_ticket_detail", "arguments": {"ticket_id": "err_999"}},
    })
    assert miss_resp["result"]["isError"] is True

    # 4. Get harness memory
    mem_resp = handle_jsonrpc_message({
        "jsonrpc": "2.0", "id": 14, "method": "tools/call",
        "params": {"name": "get_harness_memory", "arguments": {}},
    })
    mem_data = json.loads(mem_resp["result"]["content"][0]["text"])
    assert "Keep filter during CRAG" in mem_data["decisions"]
    assert "Opened PR #9" in mem_data["progress"]
    assert len(mem_data["query_hints"]) == 1
    assert len(mem_data["qa_rubric"]) == 1


def test_mcp_run_qa_and_self_improve_redirect_stdout(tmp_path, monkeypatch):
    import inspect
    from scripts.harness_mcp_server import handle_jsonrpc_message
    import scripts.qa_agent as qa_mod
    import scripts.self_improve_agent as si_mod

    monkeypatch.setenv("ERROR_TICKETS_PATH", str(tmp_path / "tickets.jsonl"))
    monkeypatch.setenv("HARNESS_MEMORY_DIR", str(tmp_path / "mem"))
    monkeypatch.setenv("SPEC_CARDS_DIR", str(tmp_path / "cards"))

    real_audit_sig = inspect.signature(qa_mod.audit_pending_traces)
    real_improve_sig = inspect.signature(si_mod.process_next_ticket)

    def noisy_audit(**kwargs):
        real_audit_sig.bind(**kwargs)
        print("NOISY STDOUT SHOULD NOT REACH MCP WIRE")
        return {"audited_runs": 2, "tickets_created": 1, "ticket_ids": ["err_x"]}

    captured_improve = {}

    def noisy_improve(**kwargs):
        real_improve_sig.bind(**kwargs)
        print("NOISY IMPROVE LOG")
        captured_improve.update(kwargs)
        return {"final_status": "DRY_RUN_PASS", "ticket_id": "err_x", "layer": "query_hint"}

    monkeypatch.setattr(qa_mod, "audit_pending_traces", noisy_audit)
    monkeypatch.setattr(si_mod, "process_next_ticket", noisy_improve)

    stdout_buf = io.StringIO()
    monkeypatch.setattr(sys, "stdout", stdout_buf)

    qa_res = handle_jsonrpc_message({
        "jsonrpc": "2.0", "id": 20, "method": "tools/call",
        "params": {"name": "run_qa_audit", "arguments": {"decision_eval": False}},
    })
    assert qa_res["result"]["isError"] is False
    assert json.loads(qa_res["result"]["content"][0]["text"])["tickets_created"] == 1

    si_res = handle_jsonrpc_message({
        "jsonrpc": "2.0", "id": 21, "method": "tools/call",
        "params": {"name": "run_self_improve", "arguments": {}},
    })
    assert si_res["result"]["isError"] is False
    assert captured_improve["dry_run"] is True
    assert captured_improve["create_pr"] is False
    assert stdout_buf.getvalue() == ""

    # Background launch skips blocking process_next_ticket and returns STARTED cleanly
    bg_tickets = tmp_path / "tickets.jsonl"
    bg_tickets.write_text(
        ErrorTicket(ticket_id="err_bg_1", run_id="r_bg", status="OPEN", category="hallucination", query="What is ReAct?").model_dump_json() + "\n",
        encoding="utf-8",
    )
    spawned = {}

    class _DummyProc:
        pid = 4242

    def fake_popen(cmd, **kwargs):
        spawned["cmd"] = cmd
        return _DummyProc()

    monkeypatch.setattr("scripts.harness_mcp_server.subprocess.Popen", fake_popen)
    bg_res = handle_jsonrpc_message({
        "jsonrpc": "2.0", "id": 22, "method": "tools/call",
        "params": {"name": "run_self_improve", "arguments": {"dry_run": False, "background": True}},
    })
    assert bg_res["result"]["isError"] is False
    bg_sc = bg_res["result"]["structuredContent"]
    assert bg_sc["final_status"] == "STARTED"
    assert bg_sc["ticket_id"] == "err_bg_1"
    assert bg_sc["pid"] == 4242
    assert "self_improve_agent.py" in " ".join(spawned["cmd"])

    # Status tool surfaces live progress JSON + log_tail
    st_with_prog = handle_jsonrpc_message({
        "jsonrpc": "2.0", "id": 23, "method": "tools/call",
        "params": {"name": "get_harness_status", "arguments": {}},
    })
    prog = st_with_prog["result"]["structuredContent"]["self_improve_progress"]
    assert prog["ticket_id"] == "err_bg_1"
    assert prog["status"] == "running"
    assert prog["stages"]["claim"] == "active"

    # Markdown table header inside ## References must not trigger citation_catalog_mismatch
    from src.utils.bug_miner import check_citation_integrity
    tbl_trace = TaskTraceLog(
        run_id="r_tbl",
        timestamp="2026-12-19T00:00:00Z",
        query="what is ReAct",
        citation_verified=True,
        observed_chunks=[{"document_name": "ICLR_2023_REACT"}],
        final_answer=(
            "ReAct interleaves reasoning and acting.\n\n"
            "## References\n"
            "| Field | Value |\n"
            "| --- | --- |\n"
            "| **Document** | ICLR_2023_REACT |\n"
        ),
    )
    assert check_citation_integrity(tbl_trace, ["REACT: Synergizing Reasoning and Acting"]) == []

    # Worktree pytest helper must strip SELF_IMPROVE_PROGRESS_PATH so unit tests don't clobber UI progress
    import scripts.run_all_gates as gates_mod
    seen_env = {}

    def fake_run(cmd, cwd=None, env=None, **kwargs):
        seen_env.update(env or {})
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setenv("SELF_IMPROVE_PROGRESS_PATH", str(tmp_path / "live_prog.json"))
    monkeypatch.setattr(gates_mod.subprocess, "run", fake_run)
    gates_mod._run_pytest_cmd(".", ["tests/test_harness_mcp_server.py"], None)
    assert "SELF_IMPROVE_PROGRESS_PATH" not in seen_env


def test_mcp_resources_and_open_harness_board(tmp_path, monkeypatch):
    from scripts.harness_mcp_server import APP_MIME_TYPE, APP_URI, handle_jsonrpc_message

    res_list = handle_jsonrpc_message({"jsonrpc": "2.0", "id": 30, "method": "resources/list"})
    resources = res_list["result"]["resources"]
    assert len(resources) == 1
    assert resources[0]["uri"] == APP_URI
    assert resources[0]["mimeType"] == APP_MIME_TYPE

    res_read = handle_jsonrpc_message({
        "jsonrpc": "2.0",
        "id": 31,
        "method": "resources/read",
        "params": {"uri": APP_URI},
    })
    contents = res_read["result"]["contents"]
    assert len(contents) == 1
    assert contents[0]["uri"] == APP_URI
    assert contents[0]["mimeType"] == APP_MIME_TYPE
    html = contents[0]["text"]
    assert "<!DOCTYPE html>" in html
    assert "<script src=" not in html
    assert "<link " not in html

    bad_read = handle_jsonrpc_message({
        "jsonrpc": "2.0",
        "id": 32,
        "method": "resources/read",
        "params": {"uri": "ui://harness/unknown.html"},
    })
    assert bad_read["error"]["code"] == -32602

    monkeypatch.setenv("ERROR_TICKETS_PATH", str(tmp_path / "missing_tickets.jsonl"))
    monkeypatch.setenv("QA_CURSOR_PATH", str(tmp_path / "missing_cursor.json"))
    monkeypatch.setenv("HARNESS_MEMORY_DIR", str(tmp_path / "missing_mem"))
    monkeypatch.setenv("QUERY_HINTS_PATH", str(tmp_path / "missing_hints.json"))
    monkeypatch.setenv("CHUNK_ENRICHMENTS_PATH", str(tmp_path / "missing_enr.json"))
    monkeypatch.setenv("QA_RUBRIC_PATH", str(tmp_path / "missing_rubric.json"))

    board_res = handle_jsonrpc_message({
        "jsonrpc": "2.0",
        "id": 33,
        "method": "tools/call",
        "params": {"name": "open_harness_board", "arguments": {}},
    })
    assert board_res["result"]["isError"] is False
    sc = board_res["result"]["structuredContent"]
    assert sc == json.loads(board_res["result"]["content"][0]["text"])
    assert "status" in sc and "tickets" in sc and "memory" in sc


def test_mcp_stdio_subprocess_roundtrip():
    repo_root = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
    script = os.path.join(repo_root, "scripts", "harness_mcp_server.py")
    requests = "\n".join([
        json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}}),
        json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
        json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}),
        json.dumps({"jsonrpc": "2.0", "id": 3, "method": "resources/list"}),
        json.dumps({"jsonrpc": "2.0", "id": 4, "method": "resources/read", "params": {"uri": "ui://harness/tickets.html"}}),
        json.dumps({"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "open_harness_board", "arguments": {}}}),
        json.dumps({"jsonrpc": "2.0", "id": 6, "method": "ping"}),
    ]) + "\n"
    proc = subprocess.run(
        [sys.executable, "-u", script],
        input=requests,
        text=True,
        capture_output=True,
        cwd=repo_root,
        timeout=15,
    )
    assert proc.returncode == 0, f"stderr: {proc.stderr}"
    lines = [json.loads(line) for line in proc.stdout.strip().splitlines() if line.strip()]
    assert [m["id"] for m in lines] == [1, 2, 3, 4, 5, 6]
    assert lines[0]["result"]["serverInfo"]["name"] == "deepagent-harness"
    assert "resources" in lines[0]["result"]["capabilities"]
    assert len(lines[1]["result"]["tools"]) == 7
    assert lines[2]["result"]["resources"][0]["uri"] == "ui://harness/tickets.html"
    assert "<!DOCTYPE html>" in lines[3]["result"]["contents"][0]["text"]
    assert lines[4]["result"]["isError"] is False
    assert "structuredContent" in lines[4]["result"]
    assert lines[5]["result"] == {}
