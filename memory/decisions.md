# Harness Decisions & Invariants

<!-- Deduplicated behavioral rules appended by Auto-Healer / QA agents -->
- [err_20261219_080306_97800b] The rule over-generalizes catalog URL requirements to all citations, forcing unsupported or fabricated catalog URLs for chunk-grounded answers like the ReAct ALFWorld/WebShop results.
- [err_20261219_080306_93a1c4] Clarifies that chunk-based answers must not be presented as catalog-grounded and forbids fabricating catalog records or verbatim URLs when the catalog lookup returns no match, the likely source of the hallucination.
- [err_20261219_080306_2f91b3] Adds a grounding rule requiring tool lists to be enumerated from and cited to retrieved chunks, preventing hallucinated external tools.
- [err_20261219_080306_aafdba] Adds an explicit anti-fabrication rule requiring claims to be grounded in catalog rows or retrieved chunks, preventing hallucinated descriptions when catalog lookups fail.
- [err_20261219_080307_bd897a] The skill only guards count queries against knowledge retrieval and lacks guidance that conceptual questions like "what is ReAct" should be answered from knowledge chunks rather than catalog metadata, preventing misattribution and hallucinated catalog citations.
