# Shared 3-Tier Harness Engineering Memory

This directory implements the decoupled 3-tier memory substrate shared by the live DeepAgent and offline QA / Auto-Healer / PR-Verifier agents:

- **Tier 1 (`decisions.md`)**: Deduplicated behavioral invariants injected into `create_deep_research_agent` (capped at 1500 chars).
- **Tier 2 (`progress.md`, `ticket_index.md`)**: Chronological audit/heal log and deduplicated ticket status registry (`OPEN` / `IN_PROGRESS` / `RESOLVED`).
- **Tier 3 (`cards/`)**: Compressed `<= 45`-line Spec Cards distilled from raw `TaskTraceLog` payloads so healing agents work from high-signal evidence without context bloat.
