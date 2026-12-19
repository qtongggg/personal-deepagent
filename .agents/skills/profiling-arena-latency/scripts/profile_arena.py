"""
Per-stage latency profiler and regression checker for Personal DeepAgent Live Arena.
"""

import argparse
import os
import sys
import time
from typing import Any, List, Tuple

ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..", ".."))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)


def run_profile(
    query: str,
    warm_agent: bool = True,
    use_mock: bool = False,
    check_invariants: bool = False,
) -> int:
    import scripts.benchmark_comparison as bc
    import src.agent as agent_mod
    import src.skills.retriever_skill as rs
    import src.utils.decision_engine as de
    import src.utils.rag_evaluator as reval
    import src.utils.self_healing as sh

    active_model = None
    if use_mock:
        from tests.mock_model import MockChatModel
        active_model = MockChatModel(responses=["ReAct interleaves reasoning traces and environment actions."])

    cold_init_s = 0.0
    if warm_agent and not use_mock:
        agent_mod.clear_agent_cache()
        t_warm = time.perf_counter()
        bc.create_deep_research_agent()
        cold_init_s = round(time.perf_counter() - t_warm, 3)

    timings: List[Tuple[str, float, str]] = []
    t_run = time.perf_counter()

    orig_create = bc.create_deep_research_agent
    orig_extract = reval.extract_atomic_statements
    orig_exec = de.execute_decision
    orig_rewrite = sh._invoke_healing_rewrite
    orig_ret = rs.retrieve_knowledge_chunks

    def timed_create(*a: Any, **kw: Any):
        t0 = time.perf_counter()
        ag = orig_create(*a, **kw)
        elapsed = round(time.perf_counter() - t0, 4)
        timings.append(("agent_create", elapsed, "create_deep_research_agent"))

        orig_stream = getattr(ag, "stream", None)
        if callable(orig_stream):
            def timed_stream(*sa: Any, **skw: Any):
                last = time.perf_counter()
                for idx, chunk in enumerate(orig_stream(*sa, **skw), 1):
                    now = time.perf_counter()
                    nodes = list(chunk.keys()) if isinstance(chunk, dict) else [type(chunk).__name__]
                    tools = []
                    if isinstance(chunk, dict):
                        for ns in chunk.values():
                            if isinstance(ns, dict):
                                for m in ns.get("messages", []):
                                    for tc in getattr(m, "tool_calls", []) or []:
                                        tools.append(tc.get("name"))
                    tag = ", ".join(tools) if tools else "tool_result_or_final_text"
                    timings.append(("stream_step", round(now - last, 4), f"step_{idx} {nodes} -> [{tag}]"))
                    last = now
                    yield chunk

            ag.stream = timed_stream
        return ag

    def timed_extract(*a: Any, **kw: Any):
        t0 = time.perf_counter()
        res = orig_extract(*a, **kw)
        timings.append(("extract_claims", round(time.perf_counter() - t0, 4), f"claims={len(res)}"))
        return res

    def timed_exec(*a: Any, **kw: Any):
        t0 = time.perf_counter()
        res = orig_exec(*a, **kw)
        timings.append(("decision_batch", round(time.perf_counter() - t0, 4), f"engine={res.get('engine')}"))
        return res

    def timed_rewrite(*a: Any, **kw: Any):
        t0 = time.perf_counter()
        res = orig_rewrite(*a, **kw)
        timings.append(("healing_rewrite", round(time.perf_counter() - t0, 4), "model.invoke"))
        return res

    def timed_ret(*a: Any, **kw: Any):
        t0 = time.perf_counter()
        res = orig_ret(*a, **kw)
        timings.append(("retrieve_chunks", round(time.perf_counter() - t0, 4), f"crag={kw.get('enable_crag')}"))
        return res

    bc.create_deep_research_agent = timed_create
    reval.extract_atomic_statements = timed_extract
    de.execute_decision = timed_exec
    sh._invoke_healing_rewrite = timed_rewrite
    rs.retrieve_knowledge_chunks = timed_ret

    try:
        res = bc.run_deepagent_benchmark(query, model=active_model, on_event=lambda e: None)
    finally:
        bc.create_deep_research_agent = orig_create
        reval.extract_atomic_statements = orig_extract
        de.execute_decision = orig_exec
        sh._invoke_healing_rewrite = orig_rewrite
        rs.retrieve_knowledge_chunks = orig_ret

    total = round(time.perf_counter() - t_run, 3)
    if warm_agent and not use_mock:
        print(f"COLD_AGENT_INIT={cold_init_s:.3f}s")
    print("=== ARENA STEP TIMINGS ===")
    for kind, sec, detail in timings:
        print(f"{sec:7.4f}s | {kind:<16} | {detail}")
    print(
        f"TOTAL={total:.3f}s | reported_latency={res.latency_seconds}s | "
        f"healed={res.self_healing_applied} | score={res.initial_faithfulness_score}->{res.faithfulness_score}"
    )

    if check_invariants:
        failures = []
        agent_times = [sec for kind, sec, _ in timings if kind == "agent_create"]
        if warm_agent and not use_mock and agent_times and max(agent_times) > 0.05:
            failures.append(f"Warm create_deep_research_agent exceeded 0.05s: {max(agent_times):.4f}s")

        extract_times = [sec for kind, sec, _ in timings if kind == "extract_claims"]
        if os.environ.get("EXTRACT_CLAIMS_MODE", "deterministic").lower() != "llm":
            if extract_times and max(extract_times) > 0.05:
                failures.append(f"Deterministic extract_atomic_statements exceeded 0.05s: {max(extract_times):.4f}s")

        if failures:
            for msg in failures:
                print(f"[FAIL] {msg}", file=sys.stderr)
            return 1
        print("[PASS] Latency invariants satisfied.")

    return 0


def main() -> None:
    parser = argparse.ArgumentParser(description="Profile per-step latency of Personal DeepAgent Arena.")
    parser.add_argument(
        "--query",
        default="How does ReAct handle reasoning traces on HotpotQA and ALFWorld?",
        help="Query to benchmark.",
    )
    parser.add_argument(
        "--no-warm",
        action="store_true",
        help="Skip pre-warming the compiled agent cache before timing.",
    )
    parser.add_argument(
        "--mock",
        action="store_true",
        help="Use MockChatModel for fast offline script smoke testing.",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Exit non-zero if warm agent cache or deterministic splitter invariants regress.",
    )
    args = parser.parse_args()
    raise SystemExit(
        run_profile(
            query=args.query,
            warm_agent=not args.no_warm,
            use_mock=args.mock,
            check_invariants=args.check,
        )
    )


if __name__ == "__main__":
    main()
