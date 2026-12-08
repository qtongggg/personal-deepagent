"""
Automated E2E QA smoke test for Personal DeepAgent's Live Arena, SSE streaming,
and Jev/Laya System-1 decision-engine contract.
"""

import os
import subprocess
import sys
import time
import urllib.request

ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..", ".."))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)


def check_jev_contract() -> None:
    """Verify live Jev Cloud accepts dict-based choice.criteria without HTTP 422."""
    from src.config import get_settings
    from src.utils.decision_engine import predict_jev

    key = (os.environ.get("JEV_API_KEY") or get_settings().JEV_API_KEY or "").strip()
    if not key:
        print("[QA] JEV_API_KEY not set — skipping live Jev Cloud contract check.")
        return

    res = predict_jev(
        state="ReAct interleaves reasoning traces and actions.",
        questions={
            "c_0": {"type": "noul", "instructions": "Is the claim supported?"},
            "c_0_cat": {
                "type": "choice",
                "criteria": {
                    "fully_substantiated": "Directly supported by the text.",
                    "unsupported_hallucination": "No supporting basis in the text.",
                },
                "instructions": "Classify factual relationship.",
            },
        },
        api_key=key,
    )
    assert res is not None and res.get("answers"), "predict_jev returned empty/None (possible 422 or timeout)"
    print(f"[QA] Jev Cloud contract OK (elapsed_ms={res.get('elapsed_ms', 0):.1f})")


def wait_for_server(url: str, timeout_s: float = 20.0) -> None:
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=2) as resp:
                if resp.status == 200:
                    return
        except Exception:
            time.sleep(0.3)
    raise RuntimeError(f"Server did not become healthy at {url} within {timeout_s}s")


def check_arena_ui_e2e(port: int = 8019) -> None:
    """Boot uvicorn, run Live Arena preset over SSE, and verify UI elements."""
    from playwright.sync_api import sync_playwright

    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "src.api:app", "--host", "127.0.0.1", "--port", str(port)],
        cwd=ROOT_DIR,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )
    try:
        base_url = f"http://127.0.0.1:{port}"
        wait_for_server(f"{base_url}/health")
        print(f"[QA] Uvicorn healthy on {base_url}")

        console_errors = []
        failed_requests = []

        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page()
            page.on("console", lambda msg: console_errors.append(msg.text) if msg.type == "error" else None)
            page.on("pageerror", lambda err: console_errors.append(str(err)))
            page.on(
                "response",
                lambda resp: failed_requests.append(f"{resp.status} {resp.url}")
                if resp.status >= 400 and "favicon.ico" not in resp.url
                else None,
            )

            page.goto(base_url, wait_until="networkidle")
            page.click("#btn-preset-react")

            # Wait for 5th stepper stage and both Parallel Claim Audit drawers
            page.wait_for_selector("#step-eval:has-text('✓')", timeout=20000)
            page.wait_for_selector("#naive-claim-audit-container details", timeout=20000)
            page.wait_for_selector("#deepagent-claim-audit-container details", timeout=20000)

            naive_faith = page.inner_text("#naive-stat-faithfulness").strip()
            deep_faith = page.inner_text("#deepagent-stat-faithfulness").strip()
            deep_engine = page.inner_text("#deepagent-stat-engine").strip()

            assert naive_faith != "-" and "%" in naive_faith, f"Unexpected naive faithfulness: {naive_faith}"
            assert deep_faith != "-" and "%" in deep_faith, f"Unexpected deepagent faithfulness: {deep_faith}"
            assert deep_engine != "-", f"Unexpected deepagent engine: {deep_engine}"

            browser.close()

        assert not console_errors, f"Browser console errors: {console_errors}"
        assert not failed_requests, f"Failed HTTP requests: {failed_requests}"
        print(
            f"[QA] Arena E2E OK (naive_faith={naive_faith}, deep_faith={deep_faith}, engine={deep_engine})"
        )
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()


if __name__ == "__main__":
    check_jev_contract()
    check_arena_ui_e2e()
    print("[QA] All checks passed.")
