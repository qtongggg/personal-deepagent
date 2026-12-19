"""
tests/test_auto_heal_pr.py
Tests for Loop 2 Regression Runner and Auto-Heal Draft PR pipeline.
"""

from datetime import datetime, timezone
import json
import subprocess
from unittest.mock import MagicMock, patch

from scripts.auto_heal_pr import (
    open_draft_pr,
    parse_github_repo_slug,
    run_auto_heal_pr,
    validate_patch_scope,
)
from src.utils.schemas import TaskTraceLog, ToolCallTrace
from src.utils.trace_logger import append_task_trace
from tests.mock_model import MockChatModel
from tests.test_regressions import verify_regression_case


def test_verify_regression_case_covers_all_buckets():
    """Verify regression runner handles sql, retrieval, and sanitizer cases."""
    verify_regression_case({"failure_category": "tool_error", "query": "SELECT COUNT(*) AS cnt FROM papers"})
    verify_regression_case({"failure_category": "retrieval_miss", "query": "Sukuk Maqasid"})
    verify_regression_case({"failure_category": "hallucination", "query": "| A | B |\n|---|---|\n| 1 | 2 | 3 |"})


def test_validate_patch_scope_guards():
    """Verify diff-size, missing-target, and ambiguity guards reject unsafe patches."""
    content = "line1\nline2\nline3\n"
    ok, _ = validate_patch_scope(content, "line2", "line2_fixed", max_changed_lines=10)
    assert ok is True

    # Missing target
    ok, reason = validate_patch_scope(content, "nonexistent", "x")
    assert ok is False and "not found" in reason

    # Ambiguous target
    dup_content = "repeat\nother\nrepeat\n"
    ok, reason = validate_patch_scope(dup_content, "repeat", "fixed")
    assert ok is False and "ambiguous" in reason

    # Exceeds max changed lines
    big_repl = "\n".join(f"new_{i}" for i in range(60))
    ok, reason = validate_patch_scope(content, "line2", big_repl, max_changed_lines=20)
    assert ok is False and "diff-size" in reason


def test_parse_github_repo_slug_and_open_draft_pr_rest_api():
    """Verify GitHub slug parsing and REST API fallback for Draft PR creation."""
    assert parse_github_repo_slug("https://github.com/qtongggg/personal-deepagent.git") == "qtongggg/personal-deepagent"
    assert parse_github_repo_slug("git@github.com:qtongggg/personal-deepagent.git") == "qtongggg/personal-deepagent"

    mock_resp = MagicMock()
    mock_resp.__enter__.return_value = mock_resp
    mock_resp.read.return_value = json.dumps({"html_url": "https://github.com/qtongggg/personal-deepagent/pull/42", "number": 42}).encode("utf-8")

    with patch("shutil.which", return_value=None), \
         patch.dict("os.environ", {"GITHUB_TOKEN": "ghp_mock_token"}), \
         patch("subprocess.run", return_value=subprocess.CompletedProcess(args=[], returncode=0, stdout="https://github.com/qtongggg/personal-deepagent.git\n", stderr="")), \
         patch("urllib.request.urlopen", return_value=mock_resp) as mock_url:
        res = open_draft_pr("auto-heal/test", "dev", "Fix title", "Fix body", ".")

    assert res["method"] == "github_api"
    assert res["number"] == 42
    req_sent = mock_url.call_args[0][0]
    sent_payload = json.loads(req_sent.data.decode("utf-8"))
    assert sent_payload["draft"] is True


def test_run_auto_heal_pr_gate_rejection_and_dry_run(tmp_path):
    """Verify run_auto_heal_pr rejects patches that fail pytest and cleans up the worktree."""
    # Create a miniature git repo in tmp_path
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "src" / "skills").mkdir(parents=True)
    target_file = repo / "src" / "skills" / "catalog_skill.py"
    target_file.write_text("def sample():\n    return 'broken'\n", encoding="utf-8")

    subprocess.run(["git", "init"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Tester"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "tester@example.com"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "add", "."], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)

    log_file = str(tmp_path / "runs.jsonl")
    reg_file = str(repo / "tests" / "regressions" / "auto_cases.json")
    append_task_trace(
        TaskTraceLog(
            run_id="run_fail_1",
            timestamp=datetime.now(timezone.utc).isoformat(),
            query="SELECT * FROM papers",
            tool_calls=[ToolCallTrace(tool="catalog_query", status="error", error="Table not found")],
            status="fail",
        ),
        log_path=log_file,
    )

    patch_json = json.dumps({
        "target": "    return 'broken'",
        "replacement": "    return 'fixed'",
        "rationale": "Return fixed instead of broken.",
    })

    # 1. Dry-run succeeds without touching repo
    dry_res = run_auto_heal_pr(
        repo_root=str(repo),
        log_path=log_file,
        regressions_path=reg_file,
        model=MockChatModel(responses=[patch_json]),
        dry_run=True,
    )
    assert dry_res["status"] == "DRY_RUN_READY"

    # 2. If verification gate fails, patch is rejected and branch is deleted
    with patch("scripts.auto_heal_pr.run_verification_gate", return_value=(False, "1 failed")):
        rej_res = run_auto_heal_pr(
            repo_root=str(repo),
            log_path=log_file,
            regressions_path=reg_file,
            model=MockChatModel(responses=[patch_json]),
            create_pr=False,
        )
    assert rej_res["status"] == "REJECTED_BY_GATE"
    branches = subprocess.run(["git", "branch"], cwd=repo, capture_output=True, text=True).stdout
    assert "auto-heal/" not in branches

    # 3. If verification gate passes, VERIFIED_PATCH_READY is returned
    with patch("scripts.auto_heal_pr.run_verification_gate", return_value=(True, "90 passed")):
        ok_res = run_auto_heal_pr(
            repo_root=str(repo),
            log_path=log_file,
            regressions_path=reg_file,
            model=MockChatModel(responses=[patch_json]),
            create_pr=False,
        )
    assert ok_res["status"] == "VERIFIED_PATCH_READY"
