---
name: code_dissector_skill
description: Interactive code dissection, AST structure parsing, and step-by-step execution analysis.
triggers:
  - "Dissect code..."
  - "Explain code step by step..."
  - "What does this function do under the hood..."
  - "Trace execution flow of..."
tools:
  - code_dissector
cli_commands:
  - "python -c \"from src.skills.code_dissector_skill import code_dissector; print(code_dissector('execute_decision'))\""
---

# 🔬 Code Dissector Skill Specification

## 1. Overview
The **Code Dissector Skill** provides automated structural analysis, AST inspection, and step-by-step execution walkthroughs for codebases. Instead of superficial summary answers, it demystifies complex functions, black-box library calls, and data transformations into four concrete dimensions:
1. **Execution Stages**: Chronological sequencing of operations.
2. **Under-the-Hood Anatomy**: Internal dependencies, private subroutines, and hidden calls.
3. **Data Payloads & State**: Expected input arguments, variable transformations, and return schemas.
4. **Architectural Rationale**: Why the code was designed this way and the trade-offs made.

## 2. When to Use
- **Demystifying Abstractions**: When understanding what complex framework calls (e.g. `create_deep_agent()`, `execute_decision()`) do under the hood.
- **Debugging & Tracing**: Pinpointing which stage in a multi-step function modifies a data structure or causes a regression.
- **Code Reviews & Audits**: Inspecting input/output contracts and dependencies before merging new features.

## 3. Tool API Contract

### `code_dissector(target: str, focus_aspect: Optional[str] = None) -> str`
- **`target`**: A function name (e.g., `'evaluate_faithfulness_jev'`, `'execute_decision'`), class name, or relative file path (e.g., `'src/utils/decision_engine.py'`).
- **`focus_aspect`**: Optional filter (`'data_flow'`, `'under_the_hood'`, `'execution_stages'`).

## 4. Operational Invariant Protocols
1. **Grounding in Real Source**: Always parse the real AST and code lines from the workspace. Never invent fake line numbers or phantom variables.
2. **Data Structure Transparency**: Always describe the shapes, types, and sample key-values of intermediate dictionaries.
3. **Architectural Why**: Conclude with the engineering trade-off (e.g. why non-generative decision models beat generative LLMs on latency and cost).
