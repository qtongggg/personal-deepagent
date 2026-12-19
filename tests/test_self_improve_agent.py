"""
tests/test_self_improve_agent.py
Tests for Step-by-Step Self-Improving Debugger Agent (scripts/self_improve_agent.py)
and Tier-3 L1-L4 Verification Gates (scripts/run_all_gates.py).
"""

import json
import os
import subprocess
from pathlib import Path

from src.utils.chroma import get_chroma_client
from src.utils.schemas import ErrorTicket


def _init_mini_repo(repo: Path, with_remote: bool = False) -> Path:
    """Create a minimal git repo with harness files and optional local bare remote."""
    repo.mkdir(parents=True, exist_ok=True)
    (repo / "data").mkdir(parents=True, exist_ok=True)
    (repo / "memory").mkdir(parents=True, exist_ok=True)
    (repo / "src" / "skills").mkdir(parents=True, exist_ok=True)
    (repo / "tests" / "regressions").mkdir(parents=True, exist_ok=True)

    (repo / "data" / "query_hints.json").write_text("[]\n", encoding="utf-8")
    (repo / "data" / "chunk_enrichments.json").write_text("[]\n", encoding="utf-8")
    (repo / "data" / "qa_rubric.json").write_text(
        json.dumps([{"rule_id": "r1", "applies_to": "all", "check_type": "regex_absent", "pattern": "BANNED_TOKEN"}]),
        encoding="utf-8",
    )
    (repo / "data" / "catalog.csv").write_text(
        "Document Name,Title,Author,Year,Publisher,Type,URL\n"
        "IRP 5,Islamic Finance Principles,Ali,2024,ISRA,Paper,https://ifikr.my/irp5\n",
        encoding="utf-8",
    )
    (repo / "tests" / "regressions" / "auto_cases.json").write_text(
        json.dumps([{"case_id": "c1", "failure_category": "hallucination", "query": "test"}]),
        encoding="utf-8",
    )
    (repo / "memory" / "decisions.md").write_text("# Harness Decisions & Invariants\n\n", encoding="utf-8")
    (repo / "memory" / "progress.md").write_text("# Harness Progress Log\n\n", encoding="utf-8")
    (repo / "memory" / "ticket_index.md").write_text(
        "# Ticket Index\n\n"
        "| ticket_id | status | category | query | run_id | created_at | attempts |\n"
        "| :--- | :--- | :--- | :--- | :--- | :--- | :--- |\n",
        encoding="utf-8",
    )
    (repo / "AGENT.md").write_text("# Agent Instructions\n\n- Always cite verified sources.\n", encoding="utf-8")
    (repo / "src" / "skills" / "catalog_skill.py").write_text(
        "def run_catalog(q: str) -> str:\n    return f'ok:{q}'\n",
        encoding="utf-8",
    )

    subprocess.run(["git", "init", "-b", "dev"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Tester"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "tester@example.com"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "add", "."], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)

    if with_remote:
        remote = repo.parent / "remote.git"
        subprocess.run(["git", "init", "--bare", str(remote)], check=True, capture_output=True)
        subprocess.run(["git", "remote", "add", "origin", str(remote)], cwd=repo, check=True, capture_output=True)
        subprocess.run(["git", "push", "-u", "origin", "dev"], cwd=repo, check=True, capture_output=True)
    return repo


def _write_tickets(path: Path, tickets: list[ErrorTicket]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        for t in tickets:
            f.write(json.dumps(t.model_dump()) + "\n")


def test_clone_chroma_handles_missing_source_gracefully(tmp_path):
    from scripts.self_improve_agent import clone_chroma_for_worktree

    missing_src = tmp_path / "missing_chroma"
    dst = clone_chroma_for_worktree(str(missing_src), str(tmp_path / "worktree_chroma"))
    assert os.path.isdir(dst)
    assert not missing_src.exists()

    existing_src = tmp_path / "existing_chroma"
    existing_src.mkdir()
    (existing_src / "marker.txt").write_text("chroma-data", encoding="utf-8")
    dst2 = clone_chroma_for_worktree(str(existing_src), str(tmp_path / "worktree_chroma_2"))
    assert (Path(dst2) / "marker.txt").read_text(encoding="utf-8") == "chroma-data"


def test_run_all_gates_l1_json_ast_and_diff_guard(tmp_path):
    from scripts.run_all_gates import run_all_gates

    repo = _init_mini_repo(tmp_path / "repo")

    ok_res = run_all_gates(str(repo), max_changed_lines=50, run_pytest=False, ci_safe=True)
    assert ok_res["passed"] is True

    # Invalid JSON fails L1
    (repo / "data" / "query_hints.json").write_text("{broken json", encoding="utf-8")
    bad_json = run_all_gates(str(repo), max_changed_lines=50, run_pytest=False, ci_safe=True)
    assert bad_json["passed"] is False
    assert bad_json["layers"]["L1"]["passed"] is False
    (repo / "data" / "query_hints.json").write_text("[]\n", encoding="utf-8")

    # Invalid Python AST fails L1
    (repo / "src" / "skills" / "catalog_skill.py").write_text("def broken(:\n", encoding="utf-8")
    bad_ast = run_all_gates(str(repo), max_changed_lines=50, run_pytest=False, ci_safe=True)
    assert bad_ast["passed"] is False
    assert bad_ast["layers"]["L1"]["passed"] is False
    subprocess.run(["git", "checkout", "--", "src/skills/catalog_skill.py"], cwd=repo, check=True)

    # Oversized diff (>50 lines) fails L1
    extra_lines = "\n".join(f"- Rule {i}" for i in range(55))
    (repo / "AGENT.md").write_text(f"# Agent Instructions\n\n{extra_lines}\n", encoding="utf-8")
    big_diff = run_all_gates(str(repo), max_changed_lines=50, run_pytest=False, ci_safe=True)
    assert big_diff["passed"] is False
    assert big_diff["layers"]["L1"]["passed"] is False
    assert "50" in big_diff["reason"] or "diff" in big_diff["reason"].lower()


def test_run_all_gates_l4_non_shrinking_invariant(tmp_path):
    from scripts.run_all_gates import run_all_gates

    repo = _init_mini_repo(tmp_path / "repo")

    # Shrink qa_rubric.json -> L4 fails
    (repo / "data" / "qa_rubric.json").write_text("[]\n", encoding="utf-8")
    res_rubric = run_all_gates(str(repo), run_pytest=False, ci_safe=True)
    assert res_rubric["passed"] is False
    assert res_rubric["layers"]["L4"]["passed"] is False

    # Restore qa_rubric.json, shrink auto_cases.json -> L4 fails
    subprocess.run(["git", "checkout", "--", "data/qa_rubric.json"], cwd=repo, check=True)
    (repo / "tests" / "regressions" / "auto_cases.json").write_text("[]\n", encoding="utf-8")
    res_cases = run_all_gates(str(repo), run_pytest=False, ci_safe=True)
    assert res_cases["passed"] is False
    assert res_cases["layers"]["L4"]["passed"] is False

    # Grow auto_cases.json -> L4 passes
    (repo / "tests" / "regressions" / "auto_cases.json").write_text(
        json.dumps([
            {"case_id": "c1", "failure_category": "hallucination", "query": "test"},
            {"case_id": "c2", "failure_category": "retrieval_miss", "query": "sukuk"},
        ]),
        encoding="utf-8",
    )
    res_grow = run_all_gates(str(repo), run_pytest=False, ci_safe=True)
    assert res_grow["passed"] is True
    assert res_grow["layers"]["L4"]["passed"] is True


def test_run_all_gates_l3_verify_ticket_uses_isolated_repo_and_chroma(tmp_path):
    from scripts.run_all_gates import run_all_gates

    repo = _init_mini_repo(tmp_path / "repo")
    ticket = ErrorTicket(
        ticket_id="err_l3_1",
        run_id="run_l3_1",
        category="hallucination",
        query="What is IRP 5?",
        created_at="2026-12-19T00:00:00Z",
    )

    bad_res = run_all_gates(
        str(repo),
        ticket=ticket,
        temp_chroma_dir=str(tmp_path / "chroma_l3"),
        agent_runner=lambda _q: {"result": "Contains BANNED_TOKEN.", "faithfulness_score": 0.95},
        run_pytest=False,
        ci_safe=False,
    )
    assert bad_res["passed"] is False
    assert bad_res["layers"]["L3"]["passed"] is False

    good_res = run_all_gates(
        str(repo),
        ticket=ticket,
        temp_chroma_dir=str(tmp_path / "chroma_l3"),
        agent_runner=lambda _q: {"result": "IRP 5 discusses Islamic Finance Principles.", "faithfulness_score": 0.95},
        run_pytest=False,
        ci_safe=False,
    )
    assert good_res["passed"] is True
    assert good_res["layers"]["L3"]["passed"] is True


def test_diagnose_fault_layer_covers_all_4_layers():
    from scripts.self_improve_agent import diagnose_fault_layer

    t_ret = ErrorTicket(ticket_id="t1", run_id="r1", category="retrieval_miss", query="what is hibah")
    assert diagnose_fault_layer("", t_ret, "") == "query_hint"

    t_chunk = ErrorTicket(
        ticket_id="t2",
        run_id="r2",
        category="bad_chunk",
        query="takaful",
        observed_chunk_ids=["doc_001"],
    )
    assert diagnose_fault_layer("", t_chunk, "") == "chunk_enrichment"

    t_hal = ErrorTicket(ticket_id="t3", run_id="r3", category="hallucination", query="explain sukuk")
    assert diagnose_fault_layer("", t_hal, "") == "prompt_rule"

    t_tool = ErrorTicket(ticket_id="t4", run_id="r4", category="tool_error", query="SELECT * FROM missing")
    assert diagnose_fault_layer("", t_tool, "") == "code_patch"


def test_gates_reject_oversized_diff_and_cleanup_worktree_marks_needs_human(tmp_path, monkeypatch):
    from scripts.self_improve_agent import process_next_ticket
    from scripts.run_all_gates import run_all_gates

    assert run_all_gates is not None
    repo = _init_mini_repo(tmp_path / "repo")
    tickets_path = tmp_path / "tickets.jsonl"
    ticket = ErrorTicket(
        ticket_id="err_big_diff",
        run_id="run_big_1",
        status="OPEN",
        category="hallucination",
        query="Explain mudharabah",
        created_at="2026-12-19T01:00:00Z",
    )
    _write_tickets(tickets_path, [ticket])

    monkeypatch.setattr(
        "scripts.self_improve_agent.run_all_gates",
        lambda *args, **kwargs: {"passed": False, "reason": "diff > 50 lines"},
    )

    res = process_next_ticket(
        tickets_path=str(tickets_path),
        repo_root=str(repo),
        dry_run=False,
        create_pr=False,
    )
    assert res["final_status"] == "NEEDS_HUMAN"
    assert res["worktree_cleaned"] is True
    assert res["attempts"] == 2

    saved = [ErrorTicket.model_validate(json.loads(line)) for line in tickets_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert saved[0].status == "NEEDS_HUMAN"
    assert saved[0].attempts == 2

    branches = subprocess.run(["git", "branch"], cwd=repo, capture_output=True, text=True).stdout
    assert "self-heal/err_big_diff" not in branches


def test_process_next_ticket_opens_draft_pr_and_updates_harness_memory(tmp_path, monkeypatch):
    from scripts.self_improve_agent import process_next_ticket

    repo = _init_mini_repo(tmp_path / "repo", with_remote=True)
    tickets_path = tmp_path / "tickets.jsonl"
    old_ticket = ErrorTicket(
        ticket_id="err_old",
        run_id="run_old",
        status="OPEN",
        category="retrieval_miss",
        query="What is BNM Hajah?",
        created_at="2026-12-19T01:00:00Z",
    )
    new_ticket = ErrorTicket(
        ticket_id="err_new",
        run_id="run_new",
        status="OPEN",
        category="hallucination",
        query="What is Wakalah?",
        created_at="2026-12-19T02:00:00Z",
    )
    _write_tickets(tickets_path, [new_ticket, old_ticket])

    pr_calls = []

    def fake_pr_creator(branch_name, base_branch, title, body, repo_root):
        pr_calls.append({"branch": branch_name, "base": base_branch, "title": title, "body": body})
        return {"method": "gh_cli", "url": "https://github.com/org/repo/pull/99"}

    monkeypatch.setattr(
        "scripts.self_improve_agent.run_all_gates",
        lambda *args, **kwargs: {"passed": True, "reason": "ok"},
    )

    res = process_next_ticket(
        tickets_path=str(tickets_path),
        repo_root=str(repo),
        memory_dir=str(repo / "memory"),
        cards_dir=str(tmp_path / "cards"),
        dry_run=False,
        create_pr=True,
        base_branch="dev",
        pr_creator=fake_pr_creator,
    )

    assert res["ticket_id"] == "err_old"
    assert res["final_status"] == "PR_OPEN"
    assert res["pr_url"] == "https://github.com/org/repo/pull/99"
    assert res["memory_updated"] is True
    assert res["worktree_cleaned"] is True
    assert res["commit_sha"]

    assert len(pr_calls) == 1
    assert pr_calls[0]["branch"] == "self-heal/err_old"
    assert pr_calls[0]["base"] == "dev"

    # Verify oldest claimed -> PR_OPEN, newer still OPEN
    saved = {
        t.ticket_id: t
        for t in (ErrorTicket.model_validate(json.loads(line)) for line in tickets_path.read_text(encoding="utf-8").splitlines() if line.strip())
    }
    assert saved["err_old"].status == "PR_OPEN"
    assert saved["err_old"].pr_url == "https://github.com/org/repo/pull/99"
    assert saved["err_new"].status == "OPEN"

    # Verify committed files on remote branch include memory/ and query_hints.json
    ls_tree = subprocess.run(
        ["git", "ls-tree", "-r", "--name-only", f"origin/self-heal/err_old"],
        cwd=repo,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.splitlines()
    assert "memory/decisions.md" in ls_tree
    assert "memory/progress.md" in ls_tree
    assert "memory/ticket_index.md" in ls_tree
    assert "data/query_hints.json" in ls_tree

    decisions_content = subprocess.run(
        ["git", "show", "origin/self-heal/err_old:memory/decisions.md"],
        cwd=repo,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    assert "err_old" in decisions_content


def test_process_next_ticket_chunk_enrichment_syncs_temp_chroma_without_mutating_source(tmp_path):
    from scripts.self_improve_agent import process_next_ticket

    repo = _init_mini_repo(tmp_path / "repo")
    src_chroma = tmp_path / "src_chroma"
    client = get_chroma_client(str(src_chroma))
    col = client.get_or_create_collection("document_knowledge")
    col.upsert(ids=["chunk_bad_01"], documents=["Raw ambiguous text."], metadatas=[{"document_name": "IRP 5"}])

    tickets_path = tmp_path / "tickets.jsonl"
    ticket = ErrorTicket(
        ticket_id="err_chunk_1",
        run_id="run_chunk_1",
        status="OPEN",
        category="bad_chunk",
        query="IRP 5 ruling",
        observed_chunk_ids=["chunk_bad_01"],
        created_at="2026-12-19T03:00:00Z",
    )
    _write_tickets(tickets_path, [ticket])

    observed_temp_chroma = {}

    def verify_temp_chroma(repo_dir, ticket=None, temp_chroma_dir=None, **kwargs):
        observed_temp_chroma["path"] = temp_chroma_dir
        t_client = get_chroma_client(temp_chroma_dir)
        t_col = t_client.get_or_create_collection("document_knowledge")
        got = t_col.get(ids=["chunk_bad_01"])
        observed_temp_chroma["docs"] = got["documents"]
        observed_temp_chroma["metas"] = got["metadatas"]
        return {"passed": True, "reason": "ok"}

    res = process_next_ticket(
        tickets_path=str(tickets_path),
        repo_root=str(repo),
        memory_dir=str(tmp_path / "mem"),
        chroma_dir=str(src_chroma),
        create_pr=False,
        gates_runner=verify_temp_chroma,
    )

    assert res["final_status"] == "VERIFIED"
    assert res["worktree_cleaned"] is True
    assert observed_temp_chroma["metas"][0]["expand_neighbors"] is True
    assert observed_temp_chroma["metas"][0]["context_prefix"]
    assert not os.path.exists(observed_temp_chroma["path"])

    # Source chroma remains untouched
    orig_got = col.get(ids=["chunk_bad_01"])
    assert orig_got["documents"][0] == "Raw ambiguous text."
    assert "context_prefix" not in orig_got["metadatas"][0]
