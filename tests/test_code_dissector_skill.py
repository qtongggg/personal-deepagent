"""
tests/test_code_dissector_skill.py
Tests for Code Dissector Skill & Dynamic Discovery.
"""

import pytest
from src.skills.code_dissector_skill import dissect_symbol, code_dissector
from src.skills.registry import get_skill_registry


def test_dissect_known_symbol():
    """Verify code dissector inspects execute_decision accurately."""
    res = dissect_symbol("execute_decision")
    assert res["symbol_name"] == "execute_decision" or res["target"] == "execute_decision"
    assert "src" in res["file_path"]
    assert "decision_engine.py" in res["file_path"]
    assert "state" in res["arguments"]
    assert "questions" in res["arguments"]
    assert len(res["stages"]) >= 1


def test_code_dissector_tool_output_format():
    """Verify tool generates comprehensive Markdown teardown report."""
    output = code_dissector.invoke({"target": "execute_decision"})
    assert "# 🔬 Code Dissection: `execute_decision`" in output
    assert "Execution Flow" in output
    assert "Under-the-Hood Mechanisms" in output
    assert "Source Code Excerpt" in output


def test_code_dissector_skill_dynamic_discovery():
    """Verify code_dissector is dynamically discovered and registered by SkillRegistry."""
    registry = get_skill_registry()
    manifest = registry.get_skill_manifest()
    skill_names = [s["name"] for s in manifest]
    
    assert "code_dissector_skill" in skill_names
    tool_callable = registry.get_tool("code_dissector")
    assert tool_callable is not None
    assert callable(tool_callable) or hasattr(tool_callable, "invoke")

