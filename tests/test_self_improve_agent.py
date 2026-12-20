"""
tests/test_self_improve_agent.py
Tests for Step-by-Step Self-Improving Debugger Agent (scripts/self_improve_agent.py)
and Tier-3 L1-L4 Verification Gates (scripts/run_all_gates.py).
"""

import json
import os
import subprocess
import urllib.error
from pathlib import Path

from src.utils.chroma import get_chroma_client
from src.utils.models import SafeFakeChatModel
from src.utils.schemas import ErrorTicket
from tests.mock_model import MockChatModel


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

    t_san = ErrorTicket(
        ticket_id="t5",
        run_id="r5",
        category="hallucination",
        query="explain react",
        qa_findings={"reason": "sanitizer_leaked_monologue: 'I have sufficient...'"},
    )
    assert diagnose_fault_layer("", t_san, "") == "code_patch"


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
        "scripts.self_improve_agent.get_default_model",
        lambda: SafeFakeChatModel(responses=["offline"]),
    )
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
        "scripts.self_improve_agent.get_default_model",
        lambda: SafeFakeChatModel(responses=["offline"]),
    )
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
    assert "tests/regressions/auto_cases.json" in ls_tree
    auto_cases_on_branch = json.loads(
        subprocess.run(
            ["git", "show", "origin/self-heal/err_old:tests/regressions/auto_cases.json"],
            cwd=repo,
            capture_output=True,
            text=True,
            check=True,
        ).stdout
    )
    matching_cases = [c for c in auto_cases_on_branch if c.get("query") == "What is BNM Hajah?"]
    assert len(matching_cases) == 1
    assert matching_cases[0].get("expected_hint")
    assert "Shariah governance context" not in matching_cases[0]["expected_hint"]

    # PR body includes changed files, QA replay verdict, and pytest summary
    assert "Changed Files" in pr_calls[0]["body"] or "data/query_hints.json" in pr_calls[0]["body"]
    assert "QA Replay" in pr_calls[0]["body"]
    assert "Pytest" in pr_calls[0]["body"]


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


def test_run_all_gates_l3_runs_verify_ticket_in_worktree_subprocess(tmp_path):
    from scripts.run_all_gates import run_all_gates

    repo = _init_mini_repo(tmp_path / "repo")
    (repo / "src" / "__init__.py").write_text("", encoding="utf-8")
    (repo / "src" / "skills" / "__init__.py").write_text("", encoding="utf-8")
    (repo / "src" / "skills" / "catalog_skill.py").write_text(
        "class _Tool:\n"
        "    def invoke(self, _args):\n"
        "        return 'Error executing: broken in worktree'\n\n"
        "catalog_tool = _Tool()\n",
        encoding="utf-8",
    )
    subprocess.run(["git", "add", "."], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "add broken catalog_tool"], cwd=repo, check=True, capture_output=True)

    ticket = ErrorTicket(
        ticket_id="err_wt_l3",
        run_id="run_wt_l3",
        category="tool_error",
        query="SELECT 1",
        created_at="2026-12-19T04:00:00Z",
    )

    fail_res = run_all_gates(
        str(repo),
        ticket=ticket,
        temp_chroma_dir=str(tmp_path / "chroma_wt"),
        agent_runner=None,
        run_pytest=False,
        ci_safe=False,
    )
    assert fail_res["passed"] is False
    assert fail_res["layers"]["L3"]["passed"] is False
    assert any("sql_error_persists" in f for f in fail_res["layers"]["L3"]["failures"])

    # Patch worktree file -> L3 subprocess sees patched code and passes
    (repo / "src" / "skills" / "catalog_skill.py").write_text(
        "class _Tool:\n"
        "    def invoke(self, _args):\n"
        "        return '1'\n\n"
        "catalog_tool = _Tool()\n",
        encoding="utf-8",
    )
    pass_res = run_all_gates(
        str(repo),
        ticket=ticket,
        temp_chroma_dir=str(tmp_path / "chroma_wt"),
        agent_runner=None,
        run_pytest=False,
        ci_safe=False,
    )
    assert pass_res["passed"] is True
    assert pass_res["layers"]["L3"]["passed"] is True


def test_code_patch_refuses_noop_comment_when_no_model_and_marks_needs_human(tmp_path, monkeypatch):
    from scripts.self_improve_agent import _apply_remediation, process_next_ticket

    repo = _init_mini_repo(tmp_path / "repo")
    orig_catalog = (repo / "src" / "skills" / "catalog_skill.py").read_text(encoding="utf-8")

    ticket = ErrorTicket(
        ticket_id="err_code_nomodel",
        run_id="run_code_1",
        status="OPEN",
        category="tool_error",
        query="SELECT * FROM missing",
        created_at="2026-12-19T04:10:00Z",
    )

    direct = _apply_remediation(
        worktree_dir=str(repo),
        layer="code_patch",
        ticket=ticket,
        spec_card_text="",
        temp_chroma_dir=str(tmp_path / "chroma_empty"),
        model=None,
        max_changed_lines=50,
        last_failure="",
        remediation_fn=None,
    )
    assert direct["applied"] is False
    assert "no LLM model" in direct["reason"]
    assert (repo / "src" / "skills" / "catalog_skill.py").read_text(encoding="utf-8") == orig_catalog

    tickets_path = tmp_path / "tickets.jsonl"
    _write_tickets(tickets_path, [ticket])

    def raise_missing_key():
        raise RuntimeError("OPENAI_API_KEY not configured")

    monkeypatch.setattr("scripts.self_improve_agent.get_default_model", raise_missing_key)
    monkeypatch.setattr(
        "scripts.self_improve_agent.run_all_gates",
        lambda *args, **kwargs: {"passed": True, "reason": "ok"},
    )

    res = process_next_ticket(
        tickets_path=str(tickets_path),
        repo_root=str(repo),
        dry_run=False,
        create_pr=False,
    )
    assert res["final_status"] == "NEEDS_HUMAN"
    assert res["worktree_cleaned"] is True
    assert "no LLM model" in res["reason"]
    assert (repo / "src" / "skills" / "catalog_skill.py").read_text(encoding="utf-8") == orig_catalog


def test_main_initializes_default_model_and_prompt_rule_resolves_skill_md(tmp_path, monkeypatch):
    from scripts.self_improve_agent import _apply_remediation, main

    repo = _init_mini_repo(tmp_path / "repo")
    for skill_name in ("catalog", "retriever", "memory"):
        skill_md = repo / "src" / "skills" / skill_name / "SKILL.md"
        skill_md.parent.mkdir(parents=True, exist_ok=True)
        skill_md.write_text(f"# {skill_name} skill\n", encoding="utf-8")

    t_cat = ErrorTicket(ticket_id="t_cat", run_id="r_cat", category="hallucination", query="count rows")
    res_cat = _apply_remediation(
        worktree_dir=str(repo),
        layer="prompt_rule",
        ticket=t_cat,
        spec_card_text="## Tool Summary\n- `catalog_query` [ok]\n",
        temp_chroma_dir=str(tmp_path / "c1"),
        model=None,
        max_changed_lines=50,
        last_failure="",
        remediation_fn=None,
    )
    assert res_cat["target_file"] == "src/skills/catalog/SKILL.md"
    assert "t_cat" in (repo / "src" / "skills" / "catalog" / "SKILL.md").read_text(encoding="utf-8")

    t_ret = ErrorTicket(ticket_id="t_ret", run_id="r_ret", category="hallucination", query="explain sukuk")
    res_ret = _apply_remediation(
        worktree_dir=str(repo),
        layer="prompt_rule",
        ticket=t_ret,
        spec_card_text="Targets retriever_skill sufficiency gate",
        temp_chroma_dir=str(tmp_path / "c2"),
        model=None,
        max_changed_lines=50,
        last_failure="",
        remediation_fn=None,
    )
    assert res_ret["target_file"] == "src/skills/retriever/SKILL.md"

    t_mem = ErrorTicket(ticket_id="t_mem", run_id="r_mem", category="hallucination", query="recall profile")
    res_mem = _apply_remediation(
        worktree_dir=str(repo),
        layer="prompt_rule",
        ticket=t_mem,
        spec_card_text="Targets memory_skill search_memory recall",
        temp_chroma_dir=str(tmp_path / "c3"),
        model=None,
        max_changed_lines=50,
        last_failure="",
        remediation_fn=None,
    )
    assert res_mem["target_file"] == "src/skills/memory/SKILL.md"

    # Verify main() initializes get_default_model() when model is not provided
    subprocess.run(["git", "checkout", "--", "."], cwd=repo, check=True)
    tickets_path = tmp_path / "cli_tickets.jsonl"
    _write_tickets(
        tickets_path,
        [ErrorTicket(ticket_id="t_cli_1", run_id="r_cli_1", status="OPEN", category="tool_error", query="SELECT 1")],
    )
    patch_json = json.dumps({
        "target": "    return f'ok:{q}'",
        "replacement": "    return f'fixed:{q}'",
        "rationale": "Fix catalog output.",
    })
    init_calls = {"count": 0}

    def fake_default_model():
        init_calls["count"] += 1
        return MockChatModel(responses=[patch_json])

    monkeypatch.setattr("scripts.self_improve_agent.get_default_model", fake_default_model)
    monkeypatch.setattr("scripts.self_improve_agent._DEFAULT_REPO_ROOT", repo)
    monkeypatch.setattr(
        "scripts.self_improve_agent.run_all_gates",
        lambda *args, **kwargs: {"passed": True, "reason": "ok"},
    )
    rc = main(["--tickets-path", str(tickets_path)])
    assert rc == 0
    assert init_calls["count"] >= 1
    saved = ErrorTicket.model_validate(json.loads(tickets_path.read_text(encoding="utf-8").strip()))
    assert saved.status == "VERIFIED"


def test_host_tracked_memory_remains_unmodified_on_pr_open_and_failure(tmp_path, monkeypatch):
    from scripts.self_improve_agent import process_next_ticket

    repo = _init_mini_repo(tmp_path / "repo", with_remote=True)
    orig_decisions = (repo / "memory" / "decisions.md").read_text(encoding="utf-8")
    orig_progress = (repo / "memory" / "progress.md").read_text(encoding="utf-8")
    orig_index = (repo / "memory" / "ticket_index.md").read_text(encoding="utf-8")

    tickets_path = repo / "logs" / "error_tickets.jsonl"
    t1 = ErrorTicket(
        ticket_id="err_host_clean_1",
        run_id="run_hc_1",
        status="OPEN",
        category="retrieval_miss",
        query="What is Tawarruq?",
        created_at="2026-12-19T05:00:00Z",
    )
    t2 = ErrorTicket(
        ticket_id="err_host_clean_2",
        run_id="run_hc_2",
        status="OPEN",
        category="hallucination",
        query="What is Mudharabah?",
        created_at="2026-12-19T05:05:00Z",
    )
    _write_tickets(tickets_path, [t1, t2])

    monkeypatch.setattr(
        "scripts.self_improve_agent.get_default_model",
        lambda: SafeFakeChatModel(responses=["offline"]),
    )
    monkeypatch.setattr(
        "scripts.self_improve_agent.run_all_gates",
        lambda *args, **kwargs: {"passed": True, "reason": "ok"},
    )

    res1 = process_next_ticket(
        tickets_path=str(tickets_path),
        repo_root=str(repo),
        create_pr=True,
        base_branch="dev",
        pr_creator=lambda *args: {"method": "gh_cli", "url": "https://github.com/org/repo/pull/101"},
    )
    assert res1["final_status"] == "PR_OPEN"

    # Host memory files must remain untouched
    assert (repo / "memory" / "decisions.md").read_text(encoding="utf-8") == orig_decisions
    assert (repo / "memory" / "progress.md").read_text(encoding="utf-8") == orig_progress
    assert (repo / "memory" / "ticket_index.md").read_text(encoding="utf-8") == orig_index
    mem_status = subprocess.run(
        ["git", "status", "--porcelain", "--", "memory/"],
        cwd=repo,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    assert mem_status == ""

    # Second ticket fails during PR creation -> host memory STILL untouched
    res2 = process_next_ticket(
        tickets_path=str(tickets_path),
        repo_root=str(repo),
        create_pr=True,
        base_branch="dev",
        pr_creator=lambda *args: (_ for _ in ()).throw(RuntimeError("PR API down")),
    )
    assert res2["final_status"] == "NEEDS_HUMAN"
    assert (repo / "memory" / "decisions.md").read_text(encoding="utf-8") == orig_decisions
    assert (repo / "memory" / "progress.md").read_text(encoding="utf-8") == orig_progress
    assert (repo / "memory" / "ticket_index.md").read_text(encoding="utf-8") == orig_index


def test_pr_creator_exception_transitions_ticket_to_needs_human_and_cleans_worktree(tmp_path, monkeypatch):
    from scripts.self_improve_agent import process_next_ticket

    repo = _init_mini_repo(tmp_path / "repo", with_remote=True)
    tickets_path = repo / "logs" / "error_tickets.jsonl"
    ticket = ErrorTicket(
        ticket_id="err_pr_exc",
        run_id="run_pr_exc",
        status="OPEN",
        category="retrieval_miss",
        query="What is Istisna?",
        created_at="2026-12-19T05:30:00Z",
    )
    _write_tickets(tickets_path, [ticket])

    monkeypatch.setattr(
        "scripts.self_improve_agent.get_default_model",
        lambda: SafeFakeChatModel(responses=["offline"]),
    )
    monkeypatch.setattr(
        "scripts.self_improve_agent.run_all_gates",
        lambda *args, **kwargs: {"passed": True, "reason": "ok"},
    )

    def boom_pr(*_args):
        raise urllib.error.URLError("GitHub 502 Bad Gateway")

    res = process_next_ticket(
        tickets_path=str(tickets_path),
        repo_root=str(repo),
        create_pr=True,
        base_branch="dev",
        pr_creator=boom_pr,
    )
    assert res["final_status"] == "NEEDS_HUMAN"
    assert res["worktree_cleaned"] is True
    assert "GitHub 502 Bad Gateway" in res["error"]

    saved = ErrorTicket.model_validate(json.loads(tickets_path.read_text(encoding="utf-8").strip()))
    assert saved.status == "NEEDS_HUMAN"
    assert "GitHub 502 Bad Gateway" in json.dumps(saved.qa_findings)

    wt_list = subprocess.run(["git", "worktree", "list"], cwd=repo, capture_output=True, text=True, check=True).stdout
    assert len([ln for ln in wt_list.splitlines() if ln.strip()]) == 1


def test_process_next_ticket_reclones_temp_chroma_per_attempt_and_branches_from_base(tmp_path):
    from scripts.self_improve_agent import process_next_ticket

    repo = _init_mini_repo(tmp_path / "repo")
    src_chroma = tmp_path / "src_chroma"
    client = get_chroma_client(str(src_chroma))
    col = client.get_or_create_collection("document_knowledge")
    col.upsert(ids=["c1"], documents=["Clean base chunk."], metadatas=[{"document_name": "IRP 5"}])

    # Move HEAD to a non-dev branch so branching from base_branch='dev' is observable
    subprocess.run(["git", "checkout", "-b", "other-branch"], cwd=repo, check=True, capture_output=True)
    (repo / "ONLY_ON_OTHER.txt").write_text("other\n", encoding="utf-8")
    subprocess.run(["git", "add", "ONLY_ON_OTHER.txt"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "other commit"], cwd=repo, check=True, capture_output=True)

    tickets_path = tmp_path / "tickets.jsonl"
    ticket = ErrorTicket(
        ticket_id="err_retry_chroma",
        run_id="run_rc_1",
        status="OPEN",
        category="bad_chunk",
        query="IRP 5",
        observed_chunk_ids=["c1"],
        created_at="2026-12-19T06:00:00Z",
    )
    _write_tickets(tickets_path, [ticket])

    seen_chroma_dirs = []
    seen_other_file = []

    def fake_remediation(worktree_dir, layer, ticket, spec_card_text, temp_chroma_dir, last_failure):
        seen_other_file.append(os.path.exists(os.path.join(worktree_dir, "ONLY_ON_OTHER.txt")))
        t_client = get_chroma_client(temp_chroma_dir)
        t_col = t_client.get_or_create_collection("document_knowledge")
        got = t_col.get(ids=["c1"])
        seen_chroma_dirs.append({"dir": temp_chroma_dir, "doc": got["documents"][0]})
        if len(seen_chroma_dirs) == 1:
            # Attempt 1 mutates temp_chroma_dir before failing gates
            t_col.upsert(ids=["c1"], documents=["MUTATED BY ATTEMPT 1"], metadatas=[{"document_name": "IRP 5"}])
        return {"applied": True, "layer": layer, "decision_rule": "Test rule."}

    attempt_num = {"n": 0}

    def fake_gates(repo_dir, **kwargs):
        attempt_num["n"] += 1
        return {"passed": attempt_num["n"] == 2, "reason": "fail attempt 1" if attempt_num["n"] == 1 else "ok"}

    res = process_next_ticket(
        tickets_path=str(tickets_path),
        repo_root=str(repo),
        memory_dir=str(tmp_path / "mem"),
        chroma_dir=str(src_chroma),
        base_branch="dev",
        create_pr=False,
        remediation_fn=fake_remediation,
        gates_runner=fake_gates,
    )
    assert res["final_status"] == "VERIFIED"
    assert len(seen_chroma_dirs) == 2
    assert seen_chroma_dirs[0]["doc"] == "Clean base chunk."
    assert seen_chroma_dirs[1]["doc"] == "Clean base chunk."
    assert seen_chroma_dirs[0]["dir"] != seen_chroma_dirs[1]["dir"]
    assert not os.path.exists(seen_chroma_dirs[0]["dir"])
    assert not os.path.exists(seen_chroma_dirs[1]["dir"])
    # Worktree branched from dev, so ONLY_ON_OTHER.txt must NOT exist in worktree
    assert seen_other_file == [False, False]


def test_run_all_gates_skip_diff_cap_and_isolated_l2_l3_temp_chroma(tmp_path, monkeypatch):
    from scripts.run_all_gates import main as gates_main, run_all_gates

    repo = _init_mini_repo(tmp_path / "repo")
    extra_lines = "\n".join(f"- Rule {i}" for i in range(60))
    (repo / "AGENT.md").write_text(f"# Agent Instructions\n\n{extra_lines}\n", encoding="utf-8")

    # max_changed_lines=0 skips diff cap
    res_zero = run_all_gates(str(repo), max_changed_lines=0, run_pytest=False, ci_safe=True)
    assert res_zero["passed"] is True

    # CLI --skip-diff-cap skips diff cap while keeping L1+L4 active
    rc = gates_main(["--repo-dir", str(repo), "--ci-safe", "--skip-pytest", "--skip-diff-cap"])
    assert rc == 0

    # When temp_chroma_dir=None, run_all_gates creates one managed temp dir shared by L2 & L3 and cleans it up
    captured_dirs = {}

    def spy_l2(repo_dir, run_pytest, temp_chroma_dir):
        captured_dirs["l2"] = temp_chroma_dir
        assert temp_chroma_dir is not None and os.path.isdir(temp_chroma_dir)
        return {"passed": True, "failures": []}

    def spy_l3(repo_dir, ticket, temp_chroma_dir, agent_runner, run_pytest, ci_safe):
        captured_dirs["l3"] = temp_chroma_dir
        assert temp_chroma_dir is not None and os.path.isdir(temp_chroma_dir)
        return {"passed": True, "failures": []}

    monkeypatch.setattr("scripts.run_all_gates._run_l2_checks", spy_l2)
    monkeypatch.setattr("scripts.run_all_gates._run_l3_checks", spy_l3)

    iso_res = run_all_gates(str(repo), max_changed_lines=0, temp_chroma_dir=None, run_pytest=True, ci_safe=False)
    assert iso_res["passed"] is True
    assert captured_dirs["l2"] == captured_dirs["l3"]
    assert not os.path.exists(captured_dirs["l2"])


def test_upsert_worktree_regression_case_runs_before_gates_and_preserves_mock_chunks(tmp_path):
    from scripts.self_improve_agent import process_next_ticket

    repo = _init_mini_repo(tmp_path / "repo")
    real_chunks = [{"chunk_id": "bad_1", "chunk_content": "Real mined evidence from trace."}]
    (repo / "tests" / "regressions" / "auto_cases.json").write_text(
        json.dumps([
            {
                "trace_id": "run_pre_gate",
                "query": "Explain Sukuk ownership",
                "failure_category": "bad_chunk",
                "mock_chunks": real_chunks,
            }
        ]),
        encoding="utf-8",
    )
    subprocess.run(["git", "add", "tests/regressions/auto_cases.json"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "seed real regression case"], cwd=repo, check=True, capture_output=True)

    tickets_path = tmp_path / "tickets.jsonl"
    ticket = ErrorTicket(
        ticket_id="err_pre_gate",
        run_id="run_pre_gate",
        status="OPEN",
        category="bad_chunk",
        query="Explain Sukuk ownership",
        observed_chunk_ids=["bad_1"],
        created_at="2026-12-19T06:20:00Z",
    )
    _write_tickets(tickets_path, [ticket])

    gate_observations = {}

    def spy_gates(repo_dir, **kwargs):
        reg_file = Path(repo_dir) / "tests" / "regressions" / "auto_cases.json"
        cases = json.loads(reg_file.read_text(encoding="utf-8"))
        matched = [c for c in cases if c.get("query") == "Explain Sukuk ownership"]
        gate_observations["count"] = len(matched)
        gate_observations["entry"] = matched[0] if matched else None
        return {"passed": True, "reason": "ok"}

    res = process_next_ticket(
        tickets_path=str(tickets_path),
        repo_root=str(repo),
        memory_dir=str(tmp_path / "mem"),
        create_pr=False,
        gates_runner=spy_gates,
    )
    assert res["final_status"] == "VERIFIED"
    assert gate_observations["count"] == 1
    assert gate_observations["entry"]["ticket_id"] == "err_pre_gate"
    assert gate_observations["entry"]["resolved_layer"] == "chunk_enrichment"
    assert gate_observations["entry"]["mock_chunks"] == real_chunks


def test_process_next_ticket_groups_same_root_cause_and_verifies_together(tmp_path):
    """Same-root-cause OPEN tickets must be solved with ONE unified patch and verified together."""
    from scripts.self_improve_agent import load_error_tickets, process_next_ticket

    repo = _init_mini_repo(tmp_path / "repo")
    tickets_path = tmp_path / "tickets.jsonl"
    t1 = ErrorTicket(
        ticket_id="err_grp_1",
        run_id="run_g1",
        status="OPEN",
        category="hallucination",
        query="What is ReAct?",
        created_at="2026-12-19T01:00:00Z",
    )
    t2 = ErrorTicket(
        ticket_id="err_grp_2",
        run_id="run_g2",
        status="OPEN",
        category="hallucination",
        query="What is Toolformer?",
        created_at="2026-12-19T01:05:00Z",
    )
    t3 = ErrorTicket(
        ticket_id="err_other",
        run_id="run_o1",
        status="OPEN",
        category="retrieval_miss",
        query="Unrelated search miss",
        created_at="2026-12-19T01:10:00Z",
    )
    _write_tickets(tickets_path, [t1, t2, t3])

    dry = process_next_ticket(
        tickets_path=str(tickets_path),
        repo_root=str(repo),
        memory_dir=str(repo / "memory"),
        dry_run=True,
    )
    assert dry["final_status"] == "DRY_RUN_READY"
    assert dry["ticket_ids"] == ["err_grp_1", "err_grp_2"]
    assert dry["group_size"] == 2

    prompt_calls = []

    class _UnifiedPatchModel(MockChatModel):
        def invoke(self, messages, **kwargs):
            prompt_calls.append(messages[0].content)
            return super().invoke(messages, **kwargs)

    model = _UnifiedPatchModel(
        responses=[
            json.dumps({
                "target": "- Always cite verified sources.",
                "replacement": "- Always cite verified sources and never fabricate ungrounded claims.",
                "rationale": "Unified anti-fabrication invariant across grouped hallucination tickets.",
            })
        ]
    )
    gate_seen = {}

    def spy_gates(repo_dir, **kwargs):
        gate_seen["tickets"] = [t.ticket_id for t in (kwargs.get("tickets") or [])]
        return {
            "passed": True,
            "reason": "ok",
            "layers": {"L3": {"verify_ticket": {"replay_mode": "fast_synthesis", "tokens": {"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120}}}},
        }

    res = process_next_ticket(
        tickets_path=str(tickets_path),
        repo_root=str(repo),
        memory_dir=str(tmp_path / "mem"),
        create_pr=False,
        model=model,
        gates_runner=spy_gates,
    )

    assert res["final_status"] == "VERIFIED"
    assert res["group_size"] == 2
    assert res["verified_ticket_ids"] == ["err_grp_1", "err_grp_2"]
    assert len(prompt_calls) == 1
    assert "err_grp_1" in prompt_calls[0] and "err_grp_2" in prompt_calls[0]
    assert gate_seen["tickets"] == ["err_grp_1", "err_grp_2"]

    saved = {t.ticket_id: t for t in load_error_tickets(str(tickets_path))}
    assert saved["err_grp_1"].status == "VERIFIED"
    assert saved["err_grp_2"].status == "VERIFIED"
    assert saved["err_grp_1"].commit_sha == saved["err_grp_2"].commit_sha
    assert saved["err_grp_2"].qa_findings["grouped_with"] == ["err_grp_1"]
    assert saved["err_other"].status == "OPEN"


def test_grouped_failure_releases_siblings_back_to_open(tmp_path):
    """When a grouped fix fails gates, only the lead becomes NEEDS_HUMAN and siblings stay OPEN."""
    from scripts.self_improve_agent import load_error_tickets, process_next_ticket

    repo = _init_mini_repo(tmp_path / "repo")
    tickets_path = tmp_path / "tickets.jsonl"
    s1 = ErrorTicket(
        ticket_id="err_fail_1",
        run_id="r_f1",
        status="OPEN",
        category="hallucination",
        query="Query 1",
        created_at="2026-12-19T02:00:00Z",
    )
    s2 = ErrorTicket(
        ticket_id="err_fail_2",
        run_id="r_f2",
        status="OPEN",
        category="hallucination",
        query="Query 2",
        created_at="2026-12-19T02:05:00Z",
    )
    _write_tickets(tickets_path, [s1, s2])

    res = process_next_ticket(
        tickets_path=str(tickets_path),
        repo_root=str(repo),
        memory_dir=str(tmp_path / "mem"),
        gates_runner=lambda *a, **kw: {"passed": False, "reason": "simulated L3 fail"},
    )
    assert res["final_status"] == "NEEDS_HUMAN"
    saved = {t.ticket_id: t for t in load_error_tickets(str(tickets_path))}
    assert saved["err_fail_1"].status == "NEEDS_HUMAN"
    assert saved["err_fail_2"].status == "OPEN"
    assert saved["err_fail_2"].attempts == 0


def test_run_all_gates_l3_verifies_all_grouped_tickets_and_aggregates_tokens(tmp_path, monkeypatch):
    """run_all_gates L3 must verify every ticket in tickets[] and aggregate tokens cleanly."""
    from scripts.run_all_gates import run_all_gates

    repo = _init_mini_repo(tmp_path / "repo")
    t1 = ErrorTicket(ticket_id="g1", run_id="rg1", status="OPEN", category="hallucination", query="Q1")
    t2 = ErrorTicket(ticket_id="g2", run_id="rg2", status="OPEN", category="hallucination", query="Q2")

    verified = []

    def fake_verify(ticket, **kwargs):
        verified.append(ticket.ticket_id)
        return {
            "ticket_id": ticket.ticket_id,
            "passed": True,
            "failures": [],
            "checks_run": ["fast_synthesis_replay"],
            "replay_mode": "fast_synthesis",
            "tokens": {"prompt_tokens": 500, "completion_tokens": 50, "total_tokens": 550},
        }

    monkeypatch.setattr("scripts.run_all_gates.verify_ticket", fake_verify)
    monkeypatch.setattr(
        "scripts.run_all_gates._run_verify_ticket_subprocess",
        lambda **kw: fake_verify(kw["ticket"]),
    )
    res = run_all_gates(
        str(repo),
        ticket=t1,
        tickets=[t1, t2],
        run_pytest=False,
        ci_safe=False,
    )
    assert res["passed"] is True
    assert verified == ["g1", "g2"]
    v_info = res["layers"]["L3"]["verify_ticket"]
    assert v_info["tokens"] == {"prompt_tokens": 1000, "completion_tokens": 100, "total_tokens": 1100}
    assert v_info["replay_mode"] == "fast_synthesis"
