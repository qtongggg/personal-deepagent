"""
src/utils/decision_engine.py
Unified System-1 Decision Engine for Personal DeepAgent.

Supports:
1. Laya (Default: Local, sub-40ms, zero-cost, in-process ModernBERT decision model)
2. Jev (TypeSafe AI: Cloud System-1 API fallback)
3. Graceful degradation
"""

import json
import logging
import os
import time
from typing import Any, Dict, List, Optional
import urllib.request

logger = logging.getLogger(__name__)

# Global singleton Laya router to avoid reloading weights across turns
_LAYA_ROUTER = None
_LAYA_LOAD_FAILED = False


def get_laya_router(device: Optional[str] = None):
    """Lazy-load and return the global Laya Router instance."""
    global _LAYA_ROUTER, _LAYA_LOAD_FAILED
    if _LAYA_LOAD_FAILED:
        return None
    if _LAYA_ROUTER is None:
        try:
            from laya import Router
            logger.info("Initializing local Laya System-1 Decision Router...")
            _LAYA_ROUTER = Router(default="english", device=device)
            logger.info("Laya System-1 Decision Router successfully loaded.")
        except Exception as e:
            logger.warning(f"Could not initialize Laya Router: {e}. Local decision engine disabled.")
            _LAYA_LOAD_FAILED = True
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
            for q_id, q_cfg in questions.items():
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

    # Normalize choice questions for Jev API (requires 'criteria' as a dict)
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


def execute_decision(
    state: str,
    questions: Dict[str, Any],
    prefer_engine: Optional[str] = None,
    api_key: Optional[str] = None
) -> Dict[str, Any]:
    """Unified entry point for System-1 Decision Queries.
    
    Order of Resolution:
    1. If prefer_engine == 'jev' or api_key is provided: Try Jev cloud.
    2. If prefer_engine in ('laya', 'auto') and no api_key: Try Laya local.
    3. Fallback between engines if one fails.
    4. Return structured verdict with engine identifier.
    """
    engine = (prefer_engine or os.environ.get("DECISION_ENGINE", "auto")).lower()

    # If explicit Jev request or API key provided, prioritize Jev
    if engine == "jev" or (api_key and engine != "laya"):
        jev_res = predict_jev(state, questions, api_key=api_key)
        if jev_res and jev_res.get("answers"):
            return jev_res

    # Try Laya local
    if engine in ("laya", "auto") and os.environ.get("DISABLE_LOCAL_LAYA") != "1":
        laya_res = predict_laya(state, questions)
        if laya_res and laya_res.get("answers"):
            return laya_res

    # Fallback to Jev if not tried already
    if engine != "jev":
        jev_res = predict_jev(state, questions, api_key=api_key)
        if jev_res and jev_res.get("answers"):
            return jev_res

    return {
        "engine": "none",
        "elapsed_ms": 0.0,
        "answers": {},
        "error": "No decision engine available (Laya local and Jev cloud both unavailable)"
    }

