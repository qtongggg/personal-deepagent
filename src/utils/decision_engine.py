"""
src/utils/decision_engine.py
Unified System-1 Decision Engine for Personal DeepAgent.

Supports:
1. Laya (Default: Local, sub-40ms on GPU, zero-cost, in-process ModernBERT decision model)
2. Jev (TypeSafe AI: Cloud System-1 API fallback)
3. Gemini Decision 2 (Google Decisions API via google-genai >= 3.2.0, v1beta)
4. Graceful degradation
"""

import json
import logging
import os
import threading
import time
from typing import Any, Dict, Optional
import urllib.request

logger = logging.getLogger(__name__)

# Global singleton Laya router to avoid reloading weights across turns
_LAYA_ROUTER = None
_LAYA_FAILED_AT: Optional[float] = None
_LAYA_COOLDOWN_SECONDS: float = 60.0
_LAYA_INIT_LOCK = threading.Lock()
_GEMINI_CLIENT = None
_GEMINI_CLIENT_KEY: Optional[str] = None
_GEMINI_INIT_LOCK = threading.Lock()
_TELEMETRY_LOCK = threading.Lock()
_TELEMETRY: Dict[str, Dict[str, Any]] = {
    "laya_local": {"calls": 0, "successes": 0, "failures": 0, "total_elapsed_ms": 0.0},
    "jev_cloud": {"calls": 0, "successes": 0, "failures": 0, "total_elapsed_ms": 0.0},
    "gemini_decision_2": {"calls": 0, "successes": 0, "failures": 0, "total_elapsed_ms": 0.0},
    "fallbacks": {"laya_to_jev": 0, "unavailable": 0},
}


def reset_decision_telemetry() -> None:
    """Reset in-memory System-1 decision engine telemetry counters."""
    with _TELEMETRY_LOCK:
        for eng in ("laya_local", "jev_cloud", "gemini_decision_2"):
            _TELEMETRY[eng] = {"calls": 0, "successes": 0, "failures": 0, "total_elapsed_ms": 0.0}
        _TELEMETRY["fallbacks"] = {"laya_to_jev": 0, "unavailable": 0}


def get_decision_telemetry() -> Dict[str, Any]:
    """Return a snapshot of System-1 decision engine call counts, fallbacks, and average latencies."""
    with _TELEMETRY_LOCK:
        snapshot: Dict[str, Any] = {}
        for eng in ("laya_local", "jev_cloud", "gemini_decision_2"):
            stats = dict(_TELEMETRY[eng])
            succ = stats["successes"]
            stats["avg_elapsed_ms"] = round(stats["total_elapsed_ms"] / succ, 2) if succ > 0 else 0.0
            snapshot[eng] = stats
        snapshot["fallbacks"] = dict(_TELEMETRY["fallbacks"])
        return snapshot


def _record_engine_telemetry(engine: str, success: bool, elapsed_ms: float = 0.0) -> None:
    with _TELEMETRY_LOCK:
        if engine not in _TELEMETRY:
            return
        _TELEMETRY[engine]["calls"] += 1
        if success:
            _TELEMETRY[engine]["successes"] += 1
            _TELEMETRY[engine]["total_elapsed_ms"] += float(elapsed_ms or 0.0)
        else:
            _TELEMETRY[engine]["failures"] += 1


def reset_laya_state() -> None:
    """Clear cached Laya failure cooldown so initialization can be retried immediately."""
    global _LAYA_FAILED_AT
    _LAYA_FAILED_AT = None


def get_laya_router(device: Optional[str] = None):
    """Lazy-load and return the global Laya Router instance (thread-safe with timed cooldown recovery)."""
    global _LAYA_ROUTER, _LAYA_FAILED_AT
    if _LAYA_ROUTER is not None:
        return _LAYA_ROUTER
    with _LAYA_INIT_LOCK:
        if _LAYA_ROUTER is not None:
            return _LAYA_ROUTER
        if _LAYA_FAILED_AT is not None:
            if (time.monotonic() - _LAYA_FAILED_AT) < _LAYA_COOLDOWN_SECONDS:
                return None
            _LAYA_FAILED_AT = None
        try:
            from laya import Router
            logger.info("Initializing local Laya System-1 Decision Router...")
            _LAYA_ROUTER = Router(default="english", device=device)
            logger.info("Laya System-1 Decision Router successfully loaded.")
        except Exception as e:
            logger.warning(f"Could not initialize Laya Router: {e}. Local decision engine entering {_LAYA_COOLDOWN_SECONDS:.0f}s cooldown.")
            _LAYA_FAILED_AT = time.monotonic()
            return None
        return _LAYA_ROUTER


def predict_laya(state: str, questions: Dict[str, Any], device: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """Execute decision questions against input state using local Laya model."""
    router = get_laya_router(device=device)
    if router is None:
        return None

    try:
        t0 = time.perf_counter()
        raw_res = router.predict(state, questions)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        print(
            f"[DECISION:LAYA] questions={len(questions)} state_chars={len(state)} elapsed_ms={elapsed_ms:.1f}",
            flush=True,
        )
        
        # Standardize answers dictionary
        # Laya returns raw dictionary containing questions as keys or inside 'answers'
        answers = {}
        if isinstance(raw_res, dict):
            # Check if answers is already nested
            source = raw_res.get("answers", raw_res)
            for q_id in questions:
                if q_id in source and isinstance(source[q_id], dict):
                    q_res = source[q_id]
                    entry: Dict[str, Any] = {}
                    if "choice" in q_res:
                        entry["choice"] = q_res["choice"]
                    if "noul" in q_res:
                        entry["noul"] = float(q_res["noul"])
                    if "score" in q_res:
                        entry["score"] = float(q_res["score"])
                    if "probabilities" in q_res:
                        entry["probabilities"] = q_res["probabilities"]
                    answers[q_id] = entry
                elif q_id in source:
                    # Direct scalar value
                    answers[q_id] = {"choice": source[q_id], "val": source[q_id]}

        return {
            "engine": "laya_local",
            "elapsed_ms": elapsed_ms,
            "answers": answers,
            "raw": raw_res
        }
    except Exception as e:
        logger.warning(f"Laya inference error: {e}")
        return None


def predict_jev(state: str, questions: Dict[str, Any], api_key: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """Execute decision questions using Jev Cloud API (TypeSafe AI)."""
    key = api_key or os.environ.get("JEV_API_KEY", "").strip()
    if not key:
        try:
            from src.config import get_settings
            key = (get_settings().JEV_API_KEY or "").strip()
        except Exception:
            pass

    if not key:
        return None

    # Normalize choice/score questions for Jev API ('choice' requires dict criteria, 'score' requires list criteria)
    normalized_questions: Dict[str, Any] = {}
    for q_id, q_cfg in questions.items():
        if isinstance(q_cfg, dict) and q_cfg.get("type") == "choice":
            cfg = dict(q_cfg)
            crit = cfg.get("criteria") or cfg.pop("options", None)
            if isinstance(crit, list):
                cfg["criteria"] = {str(item): str(item) for item in crit}
            elif isinstance(crit, dict):
                cfg["criteria"] = crit
            normalized_questions[q_id] = cfg
        elif isinstance(q_cfg, dict) and q_cfg.get("type") == "score":
            cfg = dict(q_cfg)
            crit = cfg.get("criteria") or cfg.pop("levels", None)
            if isinstance(crit, list):
                cfg["criteria"] = [str(item) for item in crit]
            elif isinstance(crit, dict):
                cfg["criteria"] = [str(v) for v in crit.values()]
            normalized_questions[q_id] = cfg
        else:
            normalized_questions[q_id] = q_cfg

    payload = {
        "model": "jev-latest",
        "state": state,
        "questions": normalized_questions
    }

    req = urllib.request.Request(
        "https://api.typesafe.ai/v1/systemone",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
        method="POST"
    )

    try:
        t0 = time.perf_counter()
        with urllib.request.urlopen(req, timeout=12) as resp:
            result = json.loads(resp.read().decode("utf-8"))
        elapsed_ms = (time.perf_counter() - t0) * 1000.0

        answers = result.get("answers", {})
        return {
            "engine": "jev_cloud",
            "elapsed_ms": elapsed_ms,
            "answers": answers,
            "raw": result
        }
    except Exception as e:
        logger.warning(f"Jev API call failed: {e}")
        return None


def _normalize_decision_questions(questions: Dict[str, Any]) -> Dict[str, Any]:
    """Normalize choice/score question dicts for cloud System-1 APIs (Jev & Gemini Decisions)."""
    normalized: Dict[str, Any] = {}
    for q_id, q_cfg in questions.items():
        if isinstance(q_cfg, dict) and q_cfg.get("type") == "choice":
            cfg = dict(q_cfg)
            crit = cfg.get("criteria") or cfg.pop("options", None)
            if isinstance(crit, list):
                cfg["criteria"] = {str(item): str(item) for item in crit}
            elif isinstance(crit, dict):
                cfg["criteria"] = {str(k): str(v) for k, v in crit.items()}
            normalized[q_id] = cfg
        elif isinstance(q_cfg, dict) and q_cfg.get("type") == "score":
            cfg = dict(q_cfg)
            crit = cfg.get("criteria") or cfg.pop("levels", None)
            if isinstance(crit, list):
                cfg["criteria"] = [str(item) for item in crit]
            elif isinstance(crit, dict):
                cfg["criteria"] = [str(v) for v in crit.values()]
            normalized[q_id] = cfg
        else:
            normalized[q_id] = q_cfg
    return normalized


def _get_gemini_decision_client(api_key: str):
    """Thread-safe lazy singleton client for Gemini Decisions API (v1beta)."""
    global _GEMINI_CLIENT, _GEMINI_CLIENT_KEY
    if _GEMINI_CLIENT is not None and _GEMINI_CLIENT_KEY == api_key:
        return _GEMINI_CLIENT
    with _GEMINI_INIT_LOCK:
        if _GEMINI_CLIENT is not None and _GEMINI_CLIENT_KEY == api_key:
            return _GEMINI_CLIENT
        from google import genai
        _GEMINI_CLIENT = genai.Client(api_key=api_key, http_options={"api_version": "v1beta"})
        _GEMINI_CLIENT_KEY = api_key
        return _GEMINI_CLIENT


def predict_gemini_decision(
    state: str,
    questions: Dict[str, Any],
    api_key: Optional[str] = None,
    model: str = "gemini-decision-2",
) -> Optional[Dict[str, Any]]:
    """Execute decision questions using Google Gemini Decision 2 (Decisions API, v1beta)."""
    key = (api_key or os.environ.get("GOOGLE_API_KEY", "")).strip()
    if not key:
        try:
            from src.config import get_settings
            key = (get_settings().GOOGLE_API_KEY or "").strip()
        except Exception:
            pass
    if not key:
        return None

    normalized_questions = _normalize_decision_questions(questions)

    try:
        client = _get_gemini_decision_client(key)
        t0 = time.perf_counter()
        raw_res = client.decisions.create(
            model=model,
            input=state,
            questions=normalized_questions,
        )
        elapsed_ms = (time.perf_counter() - t0) * 1000.0

        raw_answers = getattr(raw_res, "answers", None) or {}
        answers: Dict[str, Any] = {}
        for q_id, ans in raw_answers.items():
            entry: Dict[str, Any] = {}
            if hasattr(ans, "noul") and ans.noul is not None:
                entry["noul"] = float(ans.noul)
            if hasattr(ans, "choice") and ans.choice is not None:
                entry["choice"] = ans.choice
            if hasattr(ans, "score") and ans.score is not None:
                entry["score"] = float(ans.score)
            if hasattr(ans, "confidence") and ans.confidence is not None:
                entry["confidence"] = float(ans.confidence)
            if hasattr(ans, "probabilities") and ans.probabilities is not None:
                entry["probabilities"] = dict(ans.probabilities)
            if not entry and isinstance(ans, dict):
                entry = dict(ans)
            answers[q_id] = entry

        if not answers:
            return None

        return {
            "engine": "gemini_decision_2",
            "elapsed_ms": elapsed_ms,
            "answers": answers,
            "raw": raw_res,
        }
    except Exception as e:
        logger.warning(f"Gemini Decision 2 call failed: {e}")
        return None


def execute_decision(
    state: str,
    questions: Dict[str, Any],
    prefer_engine: Optional[str] = None,
    api_key: Optional[str] = None
) -> Dict[str, Any]:
    """Unified entry point for System-1 Decision Queries.
    
    Order of Resolution:
    1. If prefer_engine in ('gemini', 'gemini-decision-2', 'gemini_decision_2'): Try Gemini Decision 2.
    2. If prefer_engine == 'jev' or api_key is provided: Try Jev cloud.
    3. If prefer_engine in ('laya', 'auto') and no api_key: Try Laya local.
    4. Fallback between engines if one fails.
    5. Return structured verdict with engine identifier.
    """
    engine = (prefer_engine or os.environ.get("DECISION_ENGINE", "auto")).lower()

    # Explicit Gemini Decision 2 request
    if engine in ("gemini", "gemini-decision-2", "gemini_decision_2"):
        gem_res = predict_gemini_decision(state, questions, api_key=api_key)
        if gem_res and gem_res.get("answers"):
            _record_engine_telemetry("gemini_decision_2", True, gem_res.get("elapsed_ms", 0.0))
            return gem_res
        _record_engine_telemetry("gemini_decision_2", False)

    # If explicit Jev request or API key provided, prioritize Jev
    if engine == "jev" or (api_key and engine not in ("laya", "gemini", "gemini-decision-2", "gemini_decision_2")):
        jev_res = predict_jev(state, questions, api_key=api_key)
        if jev_res and jev_res.get("answers"):
            _record_engine_telemetry("jev_cloud", True, jev_res.get("elapsed_ms", 0.0))
            return jev_res
        _record_engine_telemetry("jev_cloud", False)

    # Try Laya local
    laya_attempted = False
    if engine in ("laya", "auto") and os.environ.get("DISABLE_LOCAL_LAYA") != "1":
        laya_attempted = True
        laya_res = predict_laya(state, questions)
        if laya_res and laya_res.get("answers"):
            _record_engine_telemetry("laya_local", True, laya_res.get("elapsed_ms", 0.0))
            return laya_res
        _record_engine_telemetry("laya_local", False)

    # Fallback to Jev if not tried already (never forward a non-Jev explicit key to TypeSafe Jev)
    if engine != "jev":
        jev_api_key = api_key if engine in ("auto", "jev") else None
        jev_res = predict_jev(state, questions, api_key=jev_api_key)
        if jev_res and jev_res.get("answers"):
            _record_engine_telemetry("jev_cloud", True, jev_res.get("elapsed_ms", 0.0))
            if laya_attempted:
                with _TELEMETRY_LOCK:
                    _TELEMETRY["fallbacks"]["laya_to_jev"] += 1
            return jev_res
        _record_engine_telemetry("jev_cloud", False)

    with _TELEMETRY_LOCK:
        _TELEMETRY["fallbacks"]["unavailable"] += 1

    return {
        "engine": "none",
        "elapsed_ms": 0.0,
        "answers": {},
        "error": "No decision engine available (Laya local and Jev cloud both unavailable)"
    }

