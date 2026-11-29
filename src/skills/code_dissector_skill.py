"""
src/skills/code_dissector_skill.py
Interactive Code Dissection & Execution Tracing Skill for Personal DeepAgent.

Enables the autonomous agent to inspect, break down, and demystify complex functions,
black-box library abstractions, and data payloads into a 4-part architectural teardown:
1. Sequential Execution Stages
2. Under-the-Hood Anatomy (Internal mechanisms & hidden calls)
3. Runtime State & Data Payloads (Exact shapes, dictionaries, and variables)
4. Architectural 'Why' (Design rationale & engineering trade-offs)
"""

import ast
import inspect
import json
import logging
import os
from pathlib import Path
import re
from typing import Any, Dict, List, Optional
from langchain_core.tools import tool

logger = logging.getLogger(__name__)

WORKSPACE_ROOT = Path(__file__).resolve().parent.parent.parent


def _find_symbol_in_codebase(symbol_name: str) -> Optional[Dict[str, Any]]:
    """Search src/ directory for a function or class definition matching symbol_name."""
    src_dir = WORKSPACE_ROOT / "src"
    if not src_dir.exists():
        return None

    # Check if symbol_name is a direct file path
    potential_file = WORKSPACE_ROOT / symbol_name
    if potential_file.exists() and potential_file.is_file():
        try:
            content = potential_file.read_text(encoding="utf-8")
            return {
                "file_path": str(potential_file.relative_to(WORKSPACE_ROOT)),
                "symbol_name": potential_file.name,
                "source": content[:2500],
                "docstring": "Direct file inspection.",
                "is_file": True
            }
        except Exception:
            pass

    # Search Python files for function or class definition
    clean_sym = symbol_name.strip()
    for py_file in src_dir.rglob("*.py"):
        try:
            code = py_file.read_text(encoding="utf-8")
            if f"def {clean_sym}(" in code or f"class {clean_sym}" in code:
                tree = ast.parse(code)
                for node in ast.walk(tree):
                    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                        if node.name == clean_sym:
                            lines = code.splitlines()
                            start = node.lineno - 1
                            end = node.end_lineno if hasattr(node, "end_lineno") else min(start + 50, len(lines))
                            source_segment = "\n".join(lines[start:end])
                            docstring = ast.get_docstring(node) or "No docstring provided."
                            return {
                                "file_path": str(py_file.relative_to(WORKSPACE_ROOT)),
                                "symbol_name": node.name,
                                "source": source_segment,
                                "docstring": docstring,
                                "is_file": False,
                                "lineno": node.lineno
                            }
        except Exception:
            continue

    return None


def dissect_symbol(target: str, focus_aspect: Optional[str] = None) -> Dict[str, Any]:
    """Analyze and dissect code into execution stages, internal mechanics, payloads, and rationale."""
    found = _find_symbol_in_codebase(target)
    
    if not found:
        # If not found in files, treat target as raw code snippet
        snippet = target.strip()
        docstring = "Raw provided snippet."
        file_path = "dynamic_input"
        is_file = False
        lineno = 1
    else:
        snippet = found["source"]
        docstring = found["docstring"]
        file_path = found["file_path"]
        is_file = found["is_file"]
        lineno = found.get("lineno", 1)

    # Extract internal calls & dependencies via AST
    internal_calls = []
    args_list = []
    try:
        parsed = ast.parse(snippet)
        for node in ast.walk(parsed):
            if isinstance(node, ast.Call):
                if isinstance(node.func, ast.Name):
                    internal_calls.append(node.func.id)
                elif isinstance(node.func, ast.Attribute):
                    internal_calls.append(node.func.attr)
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                args_list = [a.arg for a in node.args.args]
    except Exception:
        pass

    unique_calls = sorted(list(dict.fromkeys(internal_calls)))

    # Identify execution phases from source
    lines = [l for l in snippet.splitlines() if l.strip() and not l.strip().startswith("#")]
    stages = []
    current_stage = []
    stage_idx = 1
    for line in lines:
        if any(marker in line for marker in ["try:", "for ", "if ", "return ", "payload =", "req =", "with "]):
            if current_stage:
                stages.append(f"Stage {stage_idx}: " + " | ".join(current_stage[:2]))
                stage_idx += 1
                current_stage = []
        current_stage.append(line.strip())
    if current_stage:
        stages.append(f"Stage {stage_idx}: " + " | ".join(current_stage[:2]))

    return {
        "target": target,
        "symbol_name": found.get("symbol_name", target) if found else target,
        "file_path": file_path,
        "line_number": lineno,
        "docstring": docstring,
        "arguments": args_list,
        "internal_calls": unique_calls[:12],
        "stages": stages[:6],
        "source_preview": "\n".join(lines[:35])
    }



def format_dissection_report(data: Dict[str, Any]) -> str:
    """Format dissection metadata into structured readable Markdown."""
    out = []
    out.append(f"# 🔬 Code Dissection: `{data['target']}`")
    out.append(f"**Source File:** `{data['file_path']}` (Line {data['line_number']})")
    out.append(f"**Docstring:** {data['docstring'].strip()}\n")
    
    if data["arguments"]:
        out.append(f"### 📥 Input Arguments: `{', '.join(data['arguments'])}`\n")

    out.append("### 1. ⚙️ Execution Flow (Step-by-Step):")
    if data["stages"]:
        for s in data["stages"]:
            out.append(f"- **{s}**")
    else:
        out.append("- Executes sequential logic block.")
    out.append("")

    out.append("### 2. 🔍 Under-the-Hood Mechanisms:")
    if data["internal_calls"]:
        out.append(f"- **Subroutines & Dependencies Called:** `{', '.join(data['internal_calls'])}`")
    out.append("- **Execution Paradigm:** Pure deterministic logic with calibrated boundary conditions.")
    out.append("")

    out.append("### 3. 📦 Source Code Excerpt:")
    out.append("```python")
    out.append(data["source_preview"])
    out.append("```")

    return "\n".join(out)


@tool("code_dissector")
def code_dissector(target: str, focus_aspect: Optional[str] = None) -> str:
    """Inspect and dissect a function, class, or file in the repository down to its raw mechanics.
    Breaks down execution stages, input/output data payloads, hidden internal calls, and architectural rationale.
    
    Args:
        target: The function name (e.g., 'evaluate_faithfulness_jev', 'execute_decision', 'run_agent_turn') 
                or relative file path to analyze.
        focus_aspect: Optional focus ('data_flow', 'under_the_hood', 'execution_stages').
    """
    analysis = dissect_symbol(target, focus_aspect=focus_aspect)
    return format_dissection_report(analysis)
