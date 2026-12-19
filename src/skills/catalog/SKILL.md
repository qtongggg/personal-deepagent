---
name: catalog_skill
description: Deterministic SQL inventory and metadata verification engine over data/catalog.csv using in-process DuckDB.
triggers:
  - "How many papers..."
  - "Count publications..."
  - "List papers by author..."
  - "Verify publication metadata..."
tools:
  - catalog_query
cli_commands:
  - "python -c \"from src.skills.catalog_skill import query_catalog_sql; print(query_catalog_sql('SELECT COUNT(*) FROM catalog'))\""
---

# 📚 Catalog Skill Specification

## 1. Overview
The **Catalog Skill** provides deterministic, zero-hallucination querying over the master academic metadata dataset (`data/catalog.csv`) containing 871+ verified research publications. It executes in-process SQL queries via DuckDB.

## 2. When to Use
- **Deterministic Counts & Aggregations**: Whenever the user asks for exact statistics, counts, or tallies across publication years, authors, or categories.
- **Publication Metadata Grounding**: During multi-hop research, verify the exact canonical title, author list, publication year, and verbatim `source_url`.
- **Filtering & Listings**: Querying papers matching specific criteria without touching the vector database.

## 3. Database Schema (`catalog`)
The table `catalog` is registered directly from `data/catalog.csv`:

| Column | Type | Description |
| :--- | :--- | :--- |
| `document_name` | VARCHAR | Canonical short title or internal document identifier (e.g. `IRP 5`) |
| `title` | VARCHAR | Full formal paper title |
| `author` | VARCHAR | Author list or primary research group |
| `year` | INTEGER | Year of publication (e.g. 2020, 2023, 2024) |
| `publisher` | VARCHAR | Publisher or institution (e.g. `INCEIF`, `arXiv`) |
| `document_type` | VARCHAR | Publication type (e.g. `Research Paper`, `Book`, `Bulletin`) |
| `source_url` | VARCHAR | Ground-truth verbatim URL (e.g. `https://ifikr.my/resources/...`) |

## 4. Invariant Operational Protocols
1. **Case-Insensitive Substring Matching**: Always search both `title` and `document_name` using `LOWER(...) LIKE '%keyword%'`.
   ```sql
   SELECT document_name, title, author, year, source_url 
   FROM catalog 
   WHERE LOWER(title) LIKE '%toolformer%' OR LOWER(document_name) LIKE '%toolformer%';
   ```
2. **Pure Count Queries**: When answering pure counts (e.g., "How many papers on Waqf in 2020?"), call `catalog_query` ONLY.
   - ⚡ **LATENCY GUARD**: Never call `knowledge_retriever` for count inquiries.
   - **Non-Catalog / Conceptual Queries**: For definitional, conceptual, or method questions (e.g., "What is ReAct?", "Explain tool use") that are not asking for catalog metadata or counts, do NOT rely on `catalog_query`; use `knowledge_retriever` to ground the answer in repository chunks and cite those chunk IDs. A `catalog_query` may only be used to verify/attach canonical metadata, and if it returns no row, do not claim a catalog record exists or invent a `source_url`.
   - Return the direct number. If 0, state 0 explicitly without fabricating titles.
3. **Verbatim URLs**: When a citation is grounded in catalog metadata, include the verbatim `source_url` obtained from this catalog. When the answer draws on repository knowledge chunks (e.g., paper results tables), cite those chunks by ID; do not attribute a chunk's content to catalog metadata. If the catalog query returns no matching row (e.g., `row_count = 0`), do not claim the publication exists in `data/catalog.csv`, do not invent a `source_url`, and base the answer solely on the retrieved knowledge chunks with chunk-ID citations and an explicit note that no catalog record was found. For questions about paper methods or findings (e.g., which external tools an LLM learns to call), enumerate only tools explicitly named in the retrieved chunks and cite them by chunk ID. Never present background/descriptive knowledge about a topic as if it came from catalog metadata, and never invent external facts or titles not supported by retrieved chunks or verified catalog rows.
4. **Self-Healing SQL Recovery**: `catalog_query` automatically repairs common table/column alias mistakes (e.g. `papers` → `catalog`, `authors` → `author`). If a query still fails, read the returned `SELF-HEALING HINT` schema and retry once with valid column names.
