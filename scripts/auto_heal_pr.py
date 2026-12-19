"""
scripts/auto_heal_pr.py
Loop 2 Autonomous Fix-Proposal, Safety-Gate Verification, and Draft PR Engine.

Workflow:
1. Run BugMiner against logs/agent_runs.jsonl to identify the top unresolved failure.
2. Map the failure category to its target file (e.g., catalog_skill.py, retriever_skill.py, AGENT.md).
3. Generate a minimal, targeted patch (strict max-line diff guard so earlier fixes aren't overwritten).
4. Apply the patch in an isolated git worktree / branch and run the full pytest safety gate
   (including tests/test_regressions.py so Error #1 can never regress when fixing Error #2).
5. Abort & discard if any test fails; otherwise commit and open a Draft PR (via `gh` CLI or GitHub REST API).
"""

import argparse
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
from typing import Any, Dict, Optional, Tuple
import urllib.request

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import HumanMessage

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from src.utils.bug_miner import BugMinerReport, FlaggedTrace, run_bug_miner
from src.utils.models import get_default_model

logger = logging.getLogger(__name__)

_PRIORITY_ORDER = ("tool_error", "retrieval_miss", "hallucination", "planner_loop")

_TARGET_FILE_MAP = {
    "tool_error": "src/skills/catalog_skill.py",
    "retrieval_miss": "src/skills/retriever_skill.py",
    "hallucination": "AGENT.md",
    "planner_loop": "AGENT.md",
}


def select_target_bug(
    report: BugMinerReport,
    include_bad_chunk: bool = False,
) -> Optional[FlaggedTrace]:
    """Select the highest-priority flagged failure from a BugMinerReport."""
    candidates = [
        t for t in report.flagged_traces
        if include_bad_chunk or t.failure_category != "bad_chunk"
    ]
    if not candidates:
        return None
    rank = {cat: idx for idx, cat in enumerate(_PRIORITY_ORDER)}
    candidates.sort(key=lambda t: rank.get(t.failure_category, 99))
    return candidates[0]


def resolve_target_file(bug: FlaggedTrace, repo_root: str) -> str:
    """Map a BugMiner failure category to the primary file to inspect and patch."""
    rel = _TARGET_FILE_MAP.get(bug.failure_category, "AGENT.md")
    return os.path.join(repo_root, rel)


def validate_patch_scope(
    original_content: str,
    target_block: str,
    replacement_block: str,
    max_changed_lines: int = 50,
) -> Tuple[bool, str]:
    """Enforce strict safety invariants on AI-generated patches to prevent oscillation/regressions."""
    if not target_block or not target_block.strip():
        return False, "Empty target block."
    if replacement_block is None:
        return False, "Missing replacement block."
    occurrences = original_content.count(target_block)
    if occurrences == 0:
        return False, "Target block not found verbatim in target file."
    if occurrences > 1:
        return False, f"Target block is ambiguous ({occurrences} matches)."

    target_lines = target_block.splitlines()
    repl_lines = replacement_block.splitlines()
    changed_lines = abs(len(repl_lines) - len(target_lines)) + min(len(target_lines), len(repl_lines))
    if changed_lines > max_changed_lines:
        return False, f"Patch exceeds diff-size limit ({changed_lines} > {max_changed_lines} lines)."
    if target_block == replacement_block:
        return False, "Patch makes no changes."
    return True, "ok"


def generate_candidate_patch(
    bug: FlaggedTrace,
    target_file_path: str,
    model: Optional[BaseChatModel] = None,
    max_changed_lines: int = 50,
) -> Dict[str, Any]:
    """Ask the LLM to produce a minimal, surgical patch for the selected BugMiner failure."""
    with open(target_file_path, "r", encoding="utf-8") as f:
        file_content = f.read()

    active_model = model or get_default_model()
    prompt = (
        "You are a senior engineer fixing a specific bug discovered by BugMiner.\n"
        f"Failure Category: {bug.failure_category}\n"
        f"Run ID: {bug.run_id}\n"
        f"Query: {bug.query}\n"
        f"Reasons: {', '.join(bug.reasons)}\n\n"
        f"Target File ({os.path.basename(target_file_path)}):\n"
        f"```\n{file_content[:12000]}\n```\n\n"
        f"Propose a SMALL, targeted fix changing at most {max_changed_lines} lines. "
        "Do NOT remove existing safeguards or rules.\n"
        "Output STRICTLY valid JSON with keys: "
        '{"target": "<exact verbatim snippet from file>", '
        '"replacement": "<minimal fixed snippet>", '
        '"rationale": "<1-sentence explanation>"}'
    )

    resp = active_model.invoke([HumanMessage(content=prompt)])
    raw = resp.content if hasattr(resp, "content") else str(resp)
    if isinstance(raw, list):
        raw = "".join(str(b.get("text", "")) if isinstance(b, dict) else str(b) for b in raw)

    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", str(raw).strip(), flags=re.MULTILINE).strip()
    parsed = json.loads(cleaned)

    target_block = str(parsed.get("target", ""))
    replacement_block = str(parsed.get("replacement", ""))
    rationale = str(parsed.get("rationale", "Automated fix proposed by Loop 2 Auto-Healer."))

    valid, msg = validate_patch_scope(
        file_content,
        target_block,
        replacement_block,
        max_changed_lines=max_changed_lines,
    )
    if not valid:
        raise ValueError(f"Patch rejected by scope guard: {msg}")

    patched_content = file_content.replace(target_block, replacement_block, 1)
    return {
        "target_file": target_file_path,
        "target": target_block,
        "replacement": replacement_block,
        "rationale": rationale,
        "patched_content": patched_content,
    }


def parse_github_repo_slug(remote_url: str) -> Optional[str]:
    """Extract 'owner/repo' from an HTTPS or SSH GitHub origin remote URL."""
    m = re.search(r"github\.com[:/]([^/\s]+/[^/\s.]+?)(?:\.git)?$", remote_url.strip())
    return m.group(1) if m else None


def open_draft_pr(
    branch_name: str,
    base_branch: str,
    title: str,
    body: str,
    repo_root: str,
) -> Dict[str, Any]:
    """Open a Draft PR using `gh` CLI if available, falling back to GitHub REST API with GITHUB_TOKEN."""
    if shutil.which("gh"):
        proc = subprocess.run(
            ["gh", "pr", "create", "--draft", "--base", base_branch, "--head", branch_name, "--title", title, "--body", body],
            cwd=repo_root,
            capture_output=True,
            text=True,
        )
        if proc.returncode == 0:
            return {"method": "gh_cli", "url": proc.stdout.strip()}
        logger.warning(f"gh pr create failed ({proc.stderr.strip()}), trying GitHub REST API fallback.")

    token = os.environ.get("GITHUB_TOKEN", "").strip()
    if not token:
        return {"method": "none", "error": "Neither `gh` CLI nor GITHUB_TOKEN is available to open PR."}

    remote_proc = subprocess.run(
        ["git", "remote", "get-url", "origin"],
        cwd=repo_root,
        capture_output=True,
        text=True,
    )
    slug = parse_github_repo_slug(remote_proc.stdout or "")
    if not slug:
        return {"method": "none", "error": f"Could not parse GitHub owner/repo from origin: {remote_proc.stdout!r}"}

    payload = json.dumps({
        "title": title,
        "head": branch_name,
        "base": base_branch,
        "body": body,
        "draft": True,
    }).encode("utf-8")

    req = urllib.request.Request(
        f"https://api.github.com/repos/{slug}/pulls",
        data=payload,
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "Content-Type": "application/json",
            "User-Agent": "PersonalDeepAgent-AutoHeal/1.0",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=15) as resp:
        data = json.loads(resp.read().decode("utf-8"))
        return {"method": "github_api", "url": data.get("html_url"), "number": data.get("number")}


def run_verification_gate(work_dir: str, python_exe: Optional[str] = None) -> Tuple[bool, str]:
    """Run the full pytest suite (including regressions) in work_dir as a strict pass/fail gate."""
    py = python_exe or sys.executable
    proc = subprocess.run(
        [py, "-m", "pytest", "-q"],
        cwd=work_dir,
        capture_output=True,
        text=True,
        timeout=180,
    )
    output = (proc.stdout or "") + ("\n" + proc.stderr if proc.stderr else "")
    return proc.returncode == 0, output.strip()


def run_auto_heal_pr(
    repo_root: Optional[str] = None,
    log_path: Optional[str] = None,
    regressions_path: str = "tests/regressions/auto_cases.json",
    model: Optional[BaseChatModel] = None,
    max_changed_lines: int = 50,
    create_pr: bool = False,
    base_branch: str = "dev",
    dry_run: bool = False,
    python_exe: Optional[str] = None,
) -> Dict[str, Any]:
    """Execute Loop 2 end-to-end: BugMiner -> Surgical Patch -> Pytest Safety Gate -> Draft PR."""
    root = os.path.abspath(repo_root or os.path.join(os.path.dirname(__file__), ".."))
    reg_abs = regressions_path if os.path.isabs(regressions_path) else os.path.join(root, regressions_path)

    report = run_bug_miner(
        log_path=log_path,
        regressions_path=reg_abs,
        auto_quarantine=True,
        auto_export_regressions=True,
    )
    bug = select_target_bug(report)
    if bug is None:
        return {"status": "NO_ACTIONABLE_BUGS", "scanned_runs": report.scanned_runs, "flagged_count": report.flagged_count}

    target_file = resolve_target_file(bug, root)
    if not os.path.exists(target_file):
        return {"status": "ERROR", "detail": f"Target file not found: {target_file}", "bug": bug.model_dump()}

    patch_info = generate_candidate_patch(
        bug=bug,
        target_file_path=target_file,
        model=model,
        max_changed_lines=max_changed_lines,
    )
    rel_target = os.path.relpath(target_file, root)

    if dry_run:
        return {
            "status": "DRY_RUN_READY",
            "bug": bug.model_dump(),
            "target_file": rel_target,
            "rationale": patch_info["rationale"],
        }

    branch_slug = re.sub(r"[^a-zA-Z0-9_-]", "-", bug.run_id)[:32]
    branch_name = f"auto-heal/{bug.failure_category}-{branch_slug}"
    worktree_dir = tempfile.mkdtemp(prefix="auto_heal_wt_")
    os.rmdir(worktree_dir)

    wt_created = False
    keep_branch = False
    try:
        existing_br = subprocess.run(
            ["git", "branch", "--list", f"auto-heal/{bug.failure_category}-*"],
            cwd=root,
            capture_output=True,
            text=True,
        )
        if (existing_br.stdout or "").strip():
            return {
                "status": "SKIPPED_COOLDOWN",
                "detail": f"Existing auto-heal branch already open for {bug.failure_category}: {existing_br.stdout.strip()}",
                "bug": bug.model_dump(),
            }

        wt_proc = subprocess.run(
            ["git", "worktree", "add", worktree_dir, "-b", branch_name],
            cwd=root,
            capture_output=True,
            text=True,
        )
        if wt_proc.returncode != 0:
            return {"status": "ERROR", "detail": f"Failed to create git worktree: {wt_proc.stderr.strip()}"}
        wt_created = True

        wt_target = os.path.join(worktree_dir, rel_target)
        with open(wt_target, "w", encoding="utf-8") as f:
            f.write(patch_info["patched_content"])

        # Copy updated regressions file into the isolated worktree so the gate verifies it too
        if os.path.exists(reg_abs):
            rel_reg = os.path.relpath(reg_abs, root)
            wt_reg = os.path.join(worktree_dir, rel_reg)
            os.makedirs(os.path.dirname(wt_reg), exist_ok=True)
            shutil.copy2(reg_abs, wt_reg)

        gate_passed, gate_output = run_verification_gate(worktree_dir, python_exe=python_exe)
        if not gate_passed:
            return {
                "status": "REJECTED_BY_GATE",
                "bug": bug.model_dump(),
                "target_file": rel_target,
                "rationale": patch_info["rationale"],
                "gate_output": gate_output[-2000:],
            }

        result: Dict[str, Any] = {
            "status": "VERIFIED_PATCH_READY",
            "branch": branch_name,
            "bug": bug.model_dump(),
            "target_file": rel_target,
            "rationale": patch_info["rationale"],
            "gate_summary": gate_output.splitlines()[-1] if gate_output else "passed",
        }

        if create_pr:
            subprocess.run(["git", "add", rel_target], cwd=worktree_dir, check=True)
            if os.path.exists(reg_abs):
                subprocess.run(["git", "add", os.path.relpath(reg_abs, root)], cwd=worktree_dir, check=True)
            commit_msg = f"fix(auto-heal): address {bug.failure_category} from {bug.run_id}"
            subprocess.run(["git", "commit", "-m", commit_msg], cwd=worktree_dir, check=True)
            push_proc = subprocess.run(
                ["git", "push", "-u", "origin", branch_name],
                cwd=worktree_dir,
                capture_output=True,
                text=True,
            )
            if push_proc.returncode != 0:
                result["status"] = "PUSH_FAILED"
                result["pr_error"] = push_proc.stderr.strip()
                return result

            keep_branch = True
            pr_title = f"[Auto-Heal Draft] Fix {bug.failure_category}: {bug.run_id}"
            pr_body = (
                f"## Automated Loop-2 Self-Healing Draft PR\n\n"
                f"- **Bug Category:** `{bug.failure_category}`\n"
                f"- **Trace ID:** `{bug.run_id}`\n"
                f"- **Query:** `{bug.query}`\n"
                f"- **Target File:** `{rel_target}`\n"
                f"- **Rationale:** {patch_info['rationale']}\n"
                f"- **Pytest Safety Gate:** `{result['gate_summary']}`\n\n"
                "_Generated automatically by `scripts/auto_heal_pr.py`. Please review before merging._"
            )
            pr_res = open_draft_pr(branch_name, base_branch, pr_title, pr_body, worktree_dir)
            result["pr"] = pr_res
            result["status"] = "DRAFT_PR_OPENED" if pr_res.get("url") else "PR_SKIPPED"

        return result
    finally:
        if wt_created:
            subprocess.run(["git", "worktree", "remove", "--force", worktree_dir], cwd=root, capture_output=True)
            if not keep_branch:
                subprocess.run(["git", "branch", "-D", branch_name], cwd=root, capture_output=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Loop 2 Auto-Heal Patch & Draft PR Runner")
    parser.add_argument("--trace-log", default=None, help="Override TaskTraceLog JSONL path")
    parser.add_argument("--regressions", default="tests/regressions/auto_cases.json", help="Regression JSON path")
    parser.add_argument("--base-branch", default="dev", help="Base branch for Draft PR")
    parser.add_argument("--max-lines", type=int, default=50, help="Max changed lines allowed per patch")
    parser.add_argument("--create-pr", action="store_true", help="Push verified branch and open a Draft PR")
    parser.add_argument("--dry-run", action="store_true", help="Generate & validate patch scope without worktree/PR")
    args = parser.parse_args()

    out = run_auto_heal_pr(
        log_path=args.trace_log,
        regressions_path=args.regressions,
        max_changed_lines=args.max_lines,
        create_pr=args.create_pr,
        base_branch=args.base_branch,
        dry_run=args.dry_run,
    )
    print(json.dumps(out, indent=2, default=str))
