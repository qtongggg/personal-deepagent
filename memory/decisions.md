# Harness Decisions & Invariants

<!-- Deduplicated behavioral rules appended by Auto-Healer / QA agents -->
- [err_20261219_080306_97800b] The rule over-generalizes catalog URL requirements to all citations, forcing unsupported or fabricated catalog URLs for chunk-grounded answers like the ReAct ALFWorld/WebShop results.
- [err_20261219_080306_93a1c4] Clarifies that chunk-based answers must not be presented as catalog-grounded and forbids fabricating catalog records or verbatim URLs when the catalog lookup returns no match, the likely source of the hallucination.
- [err_20261219_080307_bd897a] The skill only guards count queries against knowledge retrieval and lacks guidance that conceptual questions like "what is ReAct" should be answered from knowledge chunks rather than catalog metadata, preventing misattribution and hallucinated catalog citations.
