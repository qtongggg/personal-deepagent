"""
scripts/run_all_gates.py
Tier-3 L1-L4 Verification Gates for autonomous self-healing and CI:
- L1: JSON validity (data/*.json & tests/regressions/auto_cases.json), Python AST syntax,
      optional viewer.html inline JS check, and <= max_changed_lines diff guard on .py/.md.
- L2: Targeted unit/overlay/QA/regression tests.
- L3: Isolated verify_ticket(strict=True) + full pytest -q in isolated Chroma directory.
- L4: Non-shrinking invariant check on auto_cases.json and qa_rubric.json vs base ref.
"""

import argparse
import ast
from datetime import datetime, timezone
import glob
import inspect
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from typing import Any, Dict, List, Optional

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from scripts.qa_agent import verify_ticket
from src.utils.schemas import ErrorTicket


def _run_git(repo_dir: str, args: List[str]) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", *args],
        cwd=repo_dir,
        capture_output=True,
        text=True,
    )


def _list_changed_files(repo_dir: str, base_ref: str) -> List[str]:
    changed: List[str] = []
    diff_proc = _run_git(repo_dir, ["diff", "--name-only", base_ref])
    if diff_proc.returncode == 0:
        changed.extend(line.strip() for line in diff_proc.stdout.splitlines() if line.strip())
    else:
        status_proc = _run_git(repo_dir, ["status", "--porcelain"])
        if status_proc.returncode == 0:
            for line in status_proc.stdout.splitlines():
                if len(line) > 3:
                    changed.append(line[3:].strip())

    untracked = _run_git(repo_dir, ["ls-files", "--others", "--exclude-standard"])
    if untracked.returncode == 0:
        changed.extend(line.strip() for line in untracked.stdout.splitlines() if line.strip())

    seen = set()
    ordered: List[str] = []
    for path in changed:
        norm = path.replace("\\", "/")
        if norm not in seen:
            seen.add(norm)
            ordered.append(norm)
    return ordered


def _count_py_md_changed_lines(repo_dir: str, base_ref: str) -> int:
    total = 0
    numstat = _run_git(repo_dir, ["diff", "--numstat", base_ref])
    if numstat.returncode == 0:
        for line in numstat.stdout.splitlines():
            parts = line.split("\t")
            if len(parts) != 3:
                continue
            added_s, deleted_s, rel_path = parts
            if not rel_path.lower().endswith((".py", ".md")):
                continue
            if added_s == "-" or deleted_s == "-":
                continue
            total += max(int(added_s), int(deleted_s))

    untracked = _run_git(repo_dir, ["ls-files", "--others", "--exclude-standard"])
    if untracked.returncode == 0:
        for rel_path in untracked.stdout.splitlines():
            rel = rel_path.strip()
            if not rel.lower().endswith((".py", ".md")):
                continue
            abs_p = os.path.join(repo_dir, rel)
            if os.path.isfile(abs_p):
                with open(abs_p, "r", encoding="utf-8", errors="replace") as f:
                    total += sum(1 for _ in f)
    return total


def _run_l1_checks(
    repo_dir: str,
    max_changed_lines: Optional[int],
    base_ref: str,
) -> Dict[str, Any]:
    failures: List[str] = []

    json_candidates = sorted(glob.glob(os.path.join(repo_dir, "data", "*.json")))
    auto_cases_path = os.path.join(repo_dir, "tests", "regressions", "auto_cases.json")
    if os.path.exists(auto_cases_path):
        json_candidates.append(auto_cases_path)

    for jp in json_candidates:
        try:
            with open(jp, "r", encoding="utf-8") as f:
                json.load(f)
        except Exception as exc:
            rel = os.path.relpath(jp, repo_dir).replace("\\", "/")
            failures.append(f"L1 invalid JSON in {rel}: {exc}")

    changed_files = _list_changed_files(repo_dir, base_ref)
    for rel in changed_files:
        abs_p = os.path.join(repo_dir, rel)
        if not os.path.isfile(abs_p):
            continue
        if rel.lower().endswith(".py"):
            try:
                with open(abs_p, "r", encoding="utf-8") as f:
                    ast.parse(f.read(), filename=rel)
            except SyntaxError as exc:
                failures.append(f"L1 Python syntax error in {rel}: {exc}")
        elif rel == "src/templates/viewer.html" and shutil.which("node"):
            with open(abs_p, "r", encoding="utf-8") as f:
                html = f.read()
            scripts = re.findall(r"<script[^>]*>([\s\S]*?)</script>", html)
            js_code = "\n".join(s for s in scripts if s.strip())
            if js_code:
                fd, tmp_js = tempfile.mkstemp(suffix=".js")
                try:
                    os.close(fd)
                    with open(tmp_js, "w", encoding="utf-8") as jf:
                        jf.write(js_code)
                    node_proc = subprocess.run(
                        ["node", "--check", tmp_js],
                        capture_output=True,
                        text=True,
                    )
                    if node_proc.returncode != 0:
                        failures.append(f"L1 JS syntax error in {rel}: {node_proc.stderr.strip()}")
                finally:
                    if os.path.exists(tmp_js):
                        os.remove(tmp_js)

    changed_lines = _count_py_md_changed_lines(repo_dir, base_ref)
    if max_changed_lines is not None and max_changed_lines > 0 and changed_lines > max_changed_lines:
        failures.append(
            f"L1 diff guard failed: {changed_lines} changed Python/Markdown lines > {max_changed_lines}"
        )

    return {
        "passed": len(failures) == 0,
        "failures": failures,
        "changed_lines": changed_lines,
        "changed_files": changed_files,
    }


def _run_pytest_cmd(
    repo_dir: str,
    test_targets: List[str],
    temp_chroma_dir: Optional[str],
) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    env.pop("SELF_IMPROVE_PROGRESS_PATH", None)
    env["DISABLE_LOCAL_LAYA"] = "1"
    env["PYTHONPATH"] = repo_dir
    if temp_chroma_dir:
        env["CHROMA_PERSIST_DIRECTORY"] = temp_chroma_dir
        env["CHROMA_PERSIST_DIR"] = temp_chroma_dir

    cmd = [sys.executable, "-m", "pytest", *test_targets, "-q"]
    return subprocess.run(
        cmd,
        cwd=repo_dir,
        env=env,
        capture_output=True,
        text=True,
        timeout=240,
    )


def _run_l2_checks(
    repo_dir: str,
    run_pytest: bool,
    temp_chroma_dir: Optional[str],
) -> Dict[str, Any]:
    if not run_pytest:
        return {"passed": True, "skipped": True, "failures": []}

    candidates = [
        "tests/test_kb_overlays.py",
        "tests/test_qa_agent.py",
        "tests/test_regressions.py",
    ]
    existing = [p for p in candidates if os.path.isfile(os.path.join(repo_dir, p))]
    if not existing:
        return {"passed": True, "skipped": True, "failures": []}

    proc = _run_pytest_cmd(repo_dir, existing, temp_chroma_dir)
    if proc.returncode != 0:
        tail = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()[-1000:]
        return {"passed": False, "failures": [f"L2 targeted pytest failed: {tail}"]}
    return {"passed": True, "failures": [], "tests": existing}


def _run_verify_ticket_subprocess(
    repo_dir: str,
    ticket: ErrorTicket,
    chroma_dir: str,
    remediation_layer: Optional[str] = None,
) -> Dict[str, Any]:
    """Execute verify_ticket inside repo_dir via subprocess so patched worktree code/prompts run."""
    host_root = str(Path(__file__).resolve().parent.parent)
    has_worktree_qa = os.path.isfile(os.path.join(repo_dir, "scripts", "qa_agent.py"))

    env = os.environ.copy()
    env["PYTHONPATH"] = repo_dir if has_worktree_qa else os.pathsep.join([repo_dir, host_root])
    env["CHROMA_PERSIST_DIRECTORY"] = chroma_dir
    env["CHROMA_PERSIST_DIR"] = chroma_dir
    env["QUERY_HINTS_PATH"] = os.path.join(repo_dir, "data", "query_hints.json")
    env["CHUNK_ENRICHMENTS_PATH"] = os.path.join(repo_dir, "data", "chunk_enrichments.json")

    fd, out_json = tempfile.mkstemp(prefix="l3_verify_", suffix=".json")
    os.close(fd)

    script = (
        "import importlib, json, os, sys\n"
        "repo_dir, ticket_json, chroma_dir, rubric_path, catalog_path, out_json, host_root, has_wt_qa, rem_layer = sys.argv[1:10]\n"
        "if has_wt_qa != '1' and os.path.isdir(os.path.join(repo_dir, 'src')):\n"
        "    import src\n"
        "    for sub in ('', 'skills', 'utils'):\n"
        "        pkg_name = 'src' if not sub else f'src.{sub}'\n"
        "        wt_pkg = os.path.join(repo_dir, 'src', sub) if sub else os.path.join(repo_dir, 'src')\n"
        "        host_pkg = os.path.join(host_root, 'src', sub) if sub else os.path.join(host_root, 'src')\n"
        "        if os.path.isdir(wt_pkg):\n"
        "            pkg = importlib.import_module(pkg_name)\n"
        "            paths = [p for p in (wt_pkg, host_pkg) if os.path.isdir(p)]\n"
        "            for existing in list(getattr(pkg, '__path__', [])):\n"
        "                if existing not in paths:\n"
        "                    paths.append(existing)\n"
        "            pkg.__path__ = paths\n"
        "from scripts.qa_agent import verify_ticket\n"
        "from src.utils.schemas import ErrorTicket\n"
        "ticket = ErrorTicket.model_validate_json(ticket_json)\n"
        "res = verify_ticket(\n"
        "    ticket,\n"
        "    strict=True,\n"
        "    chroma_dir=chroma_dir,\n"
        "    rubric_path=rubric_path,\n"
        "    catalog_path=catalog_path,\n"
        "    remediation_layer=(rem_layer or None),\n"
        ")\n"
        "with open(out_json, 'w', encoding='utf-8') as f:\n"
        "    json.dump(res, f, default=str)\n"
    )

    try:
        proc = subprocess.run(
            [
                sys.executable,
                "-c",
                script,
                repo_dir,
                ticket.model_dump_json(),
                chroma_dir,
                os.path.join(repo_dir, "data", "qa_rubric.json"),
                os.path.join(repo_dir, "data", "catalog.csv"),
                out_json,
                host_root,
                "1" if has_worktree_qa else "0",
                remediation_layer or "",
            ],
            cwd=repo_dir,
            env=env,
            capture_output=True,
            text=True,
            timeout=180,
        )
        if os.path.isfile(out_json) and os.path.getsize(out_json) > 0:
            with open(out_json, "r", encoding="utf-8") as f:
                return json.load(f)
        tail = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()[-1000:]
        return {
            "passed": False,
            "failures": [f"subprocess verify_ticket failed (rc={proc.returncode}): {tail}"],
        }
    except Exception as exc:
        return {
            "passed": False,
            "failures": [f"subprocess verify_ticket exception: {exc}"],
        }
    finally:
        if os.path.exists(out_json):
            os.remove(out_json)


def _run_l3_checks(
    repo_dir: str,
    ticket: Optional[ErrorTicket],
    temp_chroma_dir: Optional[str],
    agent_runner: Optional[Any],
    run_pytest: bool,
    ci_safe: bool,
    remediation_layer: Optional[str] = None,
    tickets: Optional[List[ErrorTicket]] = None,
) -> Dict[str, Any]:
    if ci_safe:
        return {"passed": True, "skipped": True, "failures": []}

    failures: List[str] = []
    created_temp_chroma = False
    chroma_to_use = temp_chroma_dir
    if chroma_to_use is None:
        chroma_to_use = tempfile.mkdtemp(prefix="gates_chroma_")
        created_temp_chroma = True

    orig_hints_env = os.environ.get("QUERY_HINTS_PATH")
    orig_enr_env = os.environ.get("CHUNK_ENRICHMENTS_PATH")

    try:
        os.environ["QUERY_HINTS_PATH"] = os.path.join(repo_dir, "data", "query_hints.json")
        os.environ["CHUNK_ENRICHMENTS_PATH"] = os.path.join(repo_dir, "data", "chunk_enrichments.json")

        verify_result: Optional[Dict[str, Any]] = None
        verify_list = list(tickets) if tickets else ([ticket] if ticket is not None else [])
        per_ticket_verify: List[Dict[str, Any]] = []
        if verify_list:
            agg_tokens = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
            replay_modes: List[str] = []
            for idx_t, target_t in enumerate(verify_list, 1):
                prefix_lbl = f"[{idx_t}/{len(verify_list)}] " if len(verify_list) > 1 else ""
                _emit_gate_progress(
                    "l3_replay",
                    "active",
                    f"L3: live agent replay {prefix_lbl}for {target_t.ticket_id} ({target_t.query[:44]})...",
                )
                if agent_runner is None and Path(repo_dir).resolve() != Path.cwd().resolve():
                    cur_res = _run_verify_ticket_subprocess(
                        repo_dir=repo_dir,
                        ticket=target_t,
                        chroma_dir=chroma_to_use,
                        remediation_layer=remediation_layer,
                    )
                else:
                    cur_res = verify_ticket(
                        target_t,
                        strict=True,
                        chroma_dir=chroma_to_use,
                        rubric_path=os.path.join(repo_dir, "data", "qa_rubric.json"),
                        catalog_path=os.path.join(repo_dir, "data", "catalog.csv"),
                        agent_runner=agent_runner,
                        remediation_layer=remediation_layer,
                    )
                per_ticket_verify.append(cur_res)
                t_tok = cur_res.get("tokens") if isinstance(cur_res, dict) else None
                if isinstance(t_tok, dict):
                    agg_tokens["prompt_tokens"] += int(t_tok.get("prompt_tokens") or 0)
                    agg_tokens["completion_tokens"] += int(t_tok.get("completion_tokens") or 0)
                    agg_tokens["total_tokens"] += int(t_tok.get("total_tokens") or 0)
                rm = cur_res.get("replay_mode") if isinstance(cur_res, dict) else None
                if rm and rm not in replay_modes:
                    replay_modes.append(str(rm))
                if not cur_res.get("passed", False):
                    tag = f" ({target_t.ticket_id})" if len(verify_list) > 1 else ""
                    for item in cur_res.get("failures", []):
                        failures.append(f"L3 verify_ticket{tag}: {item}")

            lead_res = dict(per_ticket_verify[0]) if per_ticket_verify else {"passed": True, "failures": []}
            if len(verify_list) > 1:
                lead_res["passed"] = all(bool(r.get("passed", False)) for r in per_ticket_verify)
                lead_res["failures"] = [f for r in per_ticket_verify for f in (r.get("failures") or [])]
                lead_res["tokens"] = agg_tokens
                lead_res["replay_mode"] = ",".join(replay_modes) if replay_modes else lead_res.get("replay_mode")
                lead_res["per_ticket"] = per_ticket_verify
            verify_result = lead_res
            if not lead_res.get("passed", False):
                _emit_gate_progress("l3_replay", "failed", "; ".join(failures[:2])[:180])
            else:
                ids_txt = ", ".join(t.ticket_id for t in verify_list)
                _emit_gate_progress("l3_replay", "done", f"L3 live replay passed for {ids_txt}")
        else:
            _emit_gate_progress("l3_replay", "done", "L3 replay skipped (no ticket)")

        if run_pytest and os.path.isdir(os.path.join(repo_dir, "tests")):
            _emit_gate_progress("l3_pytest", "active", "L3: running full pytest suite (~168 tests)...")
            proc = _run_pytest_cmd(repo_dir, [], chroma_to_use)
            if proc.returncode != 0:
                tail = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()[-1000:]
                failures.append(f"L3 full pytest failed: {tail}")
                _emit_gate_progress("l3_pytest", "failed", "L3 full pytest failed")
            else:
                _emit_gate_progress("l3_pytest", "done", "L3 full pytest passed")
        else:
            _emit_gate_progress("l3_pytest", "done", "L3 full pytest skipped")

        return {
            "passed": len(failures) == 0,
            "failures": failures,
            "verify_ticket": verify_result,
        }
    finally:
        if orig_hints_env is not None:
            os.environ["QUERY_HINTS_PATH"] = orig_hints_env
        else:
            os.environ.pop("QUERY_HINTS_PATH", None)
        if orig_enr_env is not None:
            os.environ["CHUNK_ENRICHMENTS_PATH"] = orig_enr_env
        else:
            os.environ.pop("CHUNK_ENRICHMENTS_PATH", None)
        if created_temp_chroma and chroma_to_use and os.path.exists(chroma_to_use):
            shutil.rmtree(chroma_to_use, ignore_errors=True)


def _emit_gate_progress(stage_key: str, stage_state: str, detail: str) -> None:
    """Update SELF_IMPROVE_PROGRESS_PATH with current gate sub-stage when set."""
    prog_path = os.environ.get("SELF_IMPROVE_PROGRESS_PATH", "").strip()
    if not prog_path:
        return
    try:
        data: Dict[str, Any] = {}
        if os.path.exists(prog_path):
            data = json.loads(Path(prog_path).read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            data = {}
        stages = dict(data.get("stages") or {})
        stages[stage_key] = stage_state
        data["stages"] = stages
        data["current_stage"] = stage_key
        data["detail"] = detail
        data["updated_at"] = datetime.now(timezone.utc).isoformat()
        print(f"[gate] {stage_key}={stage_state}: {detail}", flush=True)
        Path(prog_path).write_text(json.dumps(data, indent=2), encoding="utf-8")
    except Exception:
        pass


def _load_json_list_count(raw_text: str) -> Optional[int]:
    try:
        parsed = json.loads(raw_text)
    except Exception:
        return None
    if not isinstance(parsed, list):
        return None
    return len(parsed)


def _run_l4_checks(repo_dir: str, base_ref: str) -> Dict[str, Any]:
    failures: List[str] = []
    counts: Dict[str, Dict[str, int]] = {}

    for rel_path in ("tests/regressions/auto_cases.json", "data/qa_rubric.json"):
        abs_path = os.path.join(repo_dir, rel_path)
        if os.path.isfile(abs_path):
            with open(abs_path, "r", encoding="utf-8") as f:
                current_count = _load_json_list_count(f.read())
            if current_count is None:
                failures.append(f"L4 invariant failed: {rel_path} must be a JSON array")
                continue
        else:
            current_count = 0

        baseline_proc = _run_git(repo_dir, ["show", f"{base_ref}:{rel_path}"])
        if baseline_proc.returncode == 0:
            baseline_count = _load_json_list_count(baseline_proc.stdout)
            if baseline_count is None:
                baseline_count = 0
        else:
            baseline_count = 0

        counts[rel_path] = {"baseline": baseline_count, "current": current_count}
        if current_count < baseline_count:
            failures.append(
                f"L4 non-shrinking invariant violated: {rel_path} shrank from {baseline_count} to {current_count}"
            )

    return {"passed": len(failures) == 0, "failures": failures, "counts": counts}


def run_all_gates(
    repo_dir: str,
    ticket: Optional[ErrorTicket] = None,
    max_changed_lines: Optional[int] = 50,
    temp_chroma_dir: Optional[str] = None,
    tickets_base_ref: str = "HEAD",
    agent_runner: Optional[Any] = None,
    run_pytest: bool = True,
    ci_safe: bool = False,
    remediation_layer: Optional[str] = None,
    tickets: Optional[List[ErrorTicket]] = None,
) -> Dict[str, Any]:
    """Run Tier-3 L1-L4 verification gates inside repo_dir and return structured pass/fail summary."""
    abs_repo = os.path.abspath(repo_dir)
    created_temp_chroma = False
    chroma_to_use = temp_chroma_dir
    if chroma_to_use is None:
        chroma_to_use = tempfile.mkdtemp(prefix="gates_chroma_")
        created_temp_chroma = True

    try:
        _emit_gate_progress("l1", "active", "L1: checking diff cap & JSON/JS/Python syntax...")
        l1 = _run_l1_checks(abs_repo, max_changed_lines=max_changed_lines, base_ref=tickets_base_ref)
        _emit_gate_progress("l1", "done" if l1["passed"] else "failed", "L1 passed" if l1["passed"] else "; ".join(l1["failures"])[:160])

        _emit_gate_progress("l2", "active", "L2: running targeted QA & regression pytest...")
        l2 = _run_l2_checks(abs_repo, run_pytest=run_pytest, temp_chroma_dir=chroma_to_use)
        _emit_gate_progress("l2", "done" if l2["passed"] else "failed", "L2 passed" if l2["passed"] else "L2 targeted pytest failed")

        l3_kwargs: Dict[str, Any] = {
            "ticket": ticket,
            "temp_chroma_dir": chroma_to_use,
            "agent_runner": agent_runner,
            "run_pytest": run_pytest,
            "ci_safe": ci_safe,
        }
        try:
            l3_sig = inspect.signature(_run_l3_checks)
            l3_params = l3_sig.parameters
            has_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in l3_params.values())
            if "remediation_layer" in l3_params or has_kw:
                l3_kwargs["remediation_layer"] = remediation_layer
            if tickets is not None and ("tickets" in l3_params or has_kw):
                l3_kwargs["tickets"] = tickets
        except (TypeError, ValueError):
            if remediation_layer is not None:
                l3_kwargs["remediation_layer"] = remediation_layer

        l3 = _run_l3_checks(abs_repo, **l3_kwargs)

        _emit_gate_progress("l4", "active", "L4: verifying non-shrinking regressions & rubric...")
        l4 = _run_l4_checks(abs_repo, base_ref=tickets_base_ref)
        _emit_gate_progress("l4", "done" if l4["passed"] else "failed", "L4 invariants passed" if l4["passed"] else "; ".join(l4["failures"])[:160])
    finally:
        if created_temp_chroma and chroma_to_use and os.path.exists(chroma_to_use):
            shutil.rmtree(chroma_to_use, ignore_errors=True)

    all_failures = l1["failures"] + l2["failures"] + l3["failures"] + l4["failures"]
    passed = l1["passed"] and l2["passed"] and l3["passed"] and l4["passed"]
    return {
        "passed": passed,
        "reason": "ok" if passed else "; ".join(all_failures),
        "failures": all_failures,
        "layers": {
            "L1": l1,
            "L2": l2,
            "L3": l3,
            "L4": l4,
        },
        "changed_lines": l1["changed_lines"],
        "changed_files": l1["changed_files"],
    }


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Tier-3 L1-L4 Self-Healing Verification Gates")
    parser.add_argument("--repo-dir", default=os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
    parser.add_argument("--max-lines", type=int, default=50)
    parser.add_argument("--base-ref", default="HEAD")
    parser.add_argument("--chroma-dir", default=None)
    parser.add_argument("--ci-safe", action="store_true", help="Run L1+L2+L4 without local .chroma/ or live replay")
    parser.add_argument("--skip-pytest", action="store_true", help="Skip pytest execution (L1+L4 only)")
    parser.add_argument("--skip-diff-cap", action="store_true", help="Skip max_changed_lines diff guard for PR checks")
    args = parser.parse_args(argv)

    result = run_all_gates(
        repo_dir=args.repo_dir,
        max_changed_lines=None if args.skip_diff_cap else args.max_lines,
        temp_chroma_dir=args.chroma_dir,
        tickets_base_ref=args.base_ref,
        run_pytest=not args.skip_pytest,
        ci_safe=args.ci_safe,
    )
    print(json.dumps(result, indent=2, default=str))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
