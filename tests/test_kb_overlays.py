import json
from unittest.mock import patch

import pytest


def test_resolve_query_hint_matches_normalized_pattern(tmp_path):
    from src.utils.kb_sync import resolve_query_hint

    hints_file = tmp_path / "query_hints.json"
    hints_file.write_text(
        json.dumps(
            [
                {
                    "hint_id": "h1",
                    "pattern": "toolformer external tools",
                    "rewritten_query": "Toolformer APIs calculator QA Wikipedia translator",
                    "ticket_id": "err_1",
                }
            ]
        ),
        encoding="utf-8",
    )
    hit = resolve_query_hint("What external tools does Toolformer learn?", hints_path=str(hints_file))
    assert hit is not None
    assert "calculator" in hit.rewritten_query


def test_resolve_query_hint_substring_fallback_and_env_override(tmp_path, monkeypatch):
    from src.utils.kb_sync import resolve_query_hint

    hints_file = tmp_path / "query_hints.json"
    hints_file.write_text(
        json.dumps(
            [
                {
                    "hint_id": "h_sub",
                    "pattern": "alfworld benchmark",
                    "rewritten_query": "ALFWorld household decision making success rate",
                }
            ]
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("QUERY_HINTS_PATH", str(hints_file))

    hit = resolve_query_hint("Compare ReAct and Reflexion results across the ALFWorld benchmark in detail please")
    assert hit is not None
    assert hit.hint_id == "h_sub"

    miss = resolve_query_hint("Explain Takaful risk-sharing principles")
    assert miss is None


def test_apply_chunk_overlays_enriches_prefix_and_blocks_topic_scoped_chunk(tmp_path):
    from src.utils.kb_sync import apply_chunk_overlays

    enr_file = tmp_path / "chunk_enrichments.json"
    enr_file.write_text(
        json.dumps(
            [
                {"chunk_id": "c_good", "context_prefix": "[Summary: Lists 5 APIs]", "expand_neighbors": False},
                {"chunk_id": "c_bad", "downrank_for_patterns": ["toolformer"]},
            ]
        ),
        encoding="utf-8",
    )
    cands = [
        {"chunk_id": "c_bad", "chunk_content": "noisy", "rerank_score": 0.9},
        {"chunk_id": "c_good", "chunk_content": "body", "rerank_score": 0.6},
    ]
    out = apply_chunk_overlays(cands, "What is Toolformer?", enrichments_path=str(enr_file))
    assert [c["chunk_id"] for c in out] == ["c_good", "c_bad"]
    assert out[0]["chunk_content"].startswith("[Summary: Lists 5 APIs]")


def test_apply_chunk_overlays_expands_adjacent_neighbors_and_respects_env(tmp_path, monkeypatch):
    from src.utils.kb_sync import apply_chunk_overlays

    enr_file = tmp_path / "chunk_enrichments.json"
    enr_file.write_text(
        json.dumps(
            [
                {
                    "chunk_id": "DOC1_chunk_002",
                    "context_prefix": "[Context: Toolformer API Table]",
                    "expand_neighbors": True,
                }
            ]
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("CHUNK_ENRICHMENTS_PATH", str(enr_file))

    class _FakeCollection:
        def get(self, ids=None, **kwargs):
            store = {
                "DOC1_chunk_001": ("Previous intro paragraph.", {"chunk_id": "DOC1_chunk_001"}),
                "DOC1_chunk_003": ("Following benchmark results.", {"chunk_id": "DOC1_chunk_003"}),
            }
            found_ids, docs, metas = [], [], []
            for cid in ids or []:
                if cid in store:
                    found_ids.append(cid)
                    docs.append(store[cid][0])
                    metas.append(store[cid][1])
            return {"ids": found_ids, "documents": docs, "metadatas": metas}

    cands = [
        {"chunk_id": "DOC1_chunk_002", "chunk_content": "Core API section.", "rerank_score": 0.85}
    ]
    out = apply_chunk_overlays(cands, "Toolformer APIs", collection=_FakeCollection())
    assert len(out) == 1
    content = out[0]["chunk_content"]
    assert content.startswith("[Context: Toolformer API Table]")
    assert "Previous intro paragraph." in content
    assert "Core API section." in content
    assert "Following benchmark results." in content


def test_sync_enrichments_to_chroma_is_idempotent(tmp_path):
    from src.utils.kb_sync import sync_enrichments_to_chroma

    enr_file = tmp_path / "chunk_enrichments.json"
    enr_file.write_text(
        json.dumps(
            [
                {
                    "chunk_id": "c1",
                    "context_prefix": "[Summary: Key facts]",
                    "expand_neighbors": True,
                    "downrank_for_patterns": ["distractor"],
                },
                {
                    "chunk_id": "missing_chunk",
                    "context_prefix": "[Summary: Missing]",
                },
            ]
        ),
        encoding="utf-8",
    )

    class _FakeCollection:
        def __init__(self):
            self.data = {
                "c1": {"doc": "Original passage.", "meta": {"chunk_id": "c1", "document_name": "DOC1"}},
            }
            self.upsert_calls = 0

        def get(self, ids=None, **kwargs):
            found_ids, docs, metas = [], [], []
            for cid in ids or []:
                if cid in self.data:
                    found_ids.append(cid)
                    docs.append(self.data[cid]["doc"])
                    metas.append(dict(self.data[cid]["meta"]))
            return {"ids": found_ids, "documents": docs, "metadatas": metas}

        def upsert(self, ids, documents, metadatas):
            self.upsert_calls += 1
            for cid, doc, meta in zip(ids, documents, metadatas):
                self.data[cid] = {"doc": doc, "meta": dict(meta)}

    class _FakeClient:
        def __init__(self):
            self.collection = _FakeCollection()

        def get_or_create_collection(self, name):
            return self.collection

    client = _FakeClient()
    first = sync_enrichments_to_chroma(str(enr_file), chroma_client=client)
    second = sync_enrichments_to_chroma(str(enr_file), chroma_client=client)

    assert first == 1
    assert second == 0
    assert client.collection.upsert_calls == 1
    synced_doc = client.collection.data["c1"]["doc"]
    assert synced_doc.startswith("[Summary: Key facts]")
    assert synced_doc.count("[Summary: Key facts]") == 1
    assert client.collection.data["c1"]["meta"]["expand_neighbors"] is True


def test_sync_enrichments_to_chroma_dedups_and_replaces_stale_prefix(tmp_path):
    from src.utils.kb_sync import apply_chunk_overlays, sync_enrichments_to_chroma

    enr_file = tmp_path / "chunk_enrichments.json"
    enr_file.write_text(
        json.dumps(
            [
                {"chunk_id": "c1", "context_prefix": "[Old: First]", "expand_neighbors": False},
                {"chunk_id": "c1", "context_prefix": "[New: Updated]", "expand_neighbors": True},
            ]
        ),
        encoding="utf-8",
    )

    class _FakeCollection:
        def __init__(self):
            self.data = {
                "c1": {
                    "doc": "[Old: Stale]\n\nOriginal passage.",
                    "meta": {"chunk_id": "c1", "context_prefix": "[Old: Stale]"},
                },
            }

        def get(self, ids=None, **kwargs):
            # Fail loudly if duplicate IDs are passed
            assert len(ids) == len(set(ids)), f"Duplicate IDs passed to collection.get: {ids}"
            found_ids, docs, metas = [], [], []
            for cid in ids or []:
                if cid in self.data:
                    found_ids.append(cid)
                    docs.append(self.data[cid]["doc"])
                    metas.append(dict(self.data[cid]["meta"]))
            return {"ids": found_ids, "documents": docs, "metadatas": metas}

        def upsert(self, ids, documents, metadatas):
            assert len(ids) == len(set(ids)), f"Duplicate IDs passed to collection.upsert: {ids}"
            for cid, doc, meta in zip(ids, documents, metadatas):
                self.data[cid] = {"doc": doc, "meta": dict(meta)}

    class _FakeClient:
        def __init__(self):
            self.collection = _FakeCollection()

        def get_or_create_collection(self, name):
            return self.collection

    client = _FakeClient()
    updated = sync_enrichments_to_chroma(str(enr_file), chroma_client=client)
    assert updated == 1
    doc_after = client.collection.data["c1"]["doc"]
    assert doc_after == "[New: Updated]\n\nOriginal passage."
    assert "[Old: Stale]" not in doc_after
    assert "[Old: First]" not in doc_after
    assert client.collection.data["c1"]["meta"]["context_prefix"] == "[New: Updated]"

    # Explicit None chunk_content must never become "None"
    out = apply_chunk_overlays(
        [{"chunk_id": "c1", "chunk_content": None}],
        "test query",
        enrichments_path=str(enr_file),
    )
    assert out[0]["chunk_content"] == "[New: Updated]"
    assert "None" not in out[0]["chunk_content"]


def test_retrieve_knowledge_chunks_applies_query_hint_and_chunk_overlays(tmp_path, monkeypatch):
    from src.skills.retriever_skill import retrieve_knowledge_chunks

    hints_file = tmp_path / "query_hints.json"
    hints_file.write_text(
        json.dumps(
            [
                {
                    "hint_id": "h1",
                    "pattern": "toolformer external tools",
                    "rewritten_query": "calculator QA Wikipedia translator",
                }
            ]
        ),
        encoding="utf-8",
    )
    enr_file = tmp_path / "chunk_enrichments.json"
    enr_file.write_text(
        json.dumps(
            [
                {"chunk_id": "DOC_chunk_002", "context_prefix": "[Summary: APIs]", "expand_neighbors": True},
                {"chunk_id": "DOC_chunk_009", "downrank_for_patterns": ["external tools"]},
            ]
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("QUERY_HINTS_PATH", str(hints_file))
    monkeypatch.setenv("CHUNK_ENRICHMENTS_PATH", str(enr_file))

    recorded_queries = []
    recorded_filters = []

    class _FakeCollection:
        def count(self):
            return 3

        def query(self, query_texts, n_results, where=None):
            recorded_queries.append(query_texts[0])
            recorded_filters.append(where)
            return {
                "ids": [["DOC_chunk_009", "DOC_chunk_002"]],
                "documents": [["Off-topic mention", "Toolformer uses calculator and Wikipedia."]],
                "metadatas": [[
                    {"chunk_id": "DOC_chunk_009", "document_name": "TOOLFORMER", "header_path": "/RELATED"},
                    {"chunk_id": "DOC_chunk_002", "document_name": "TOOLFORMER", "header_path": "/APIS"},
                ]],
                "distances": [[0.2, 0.3]],
            }

        def get(self, ids=None, where=None):
            all_items = {
                "DOC_chunk_001": ("Intro to Toolformer.", {"chunk_id": "DOC_chunk_001", "document_name": "TOOLFORMER", "header_path": "/INTRO"}),
                "DOC_chunk_002": ("Toolformer uses calculator and Wikipedia.", {"chunk_id": "DOC_chunk_002", "document_name": "TOOLFORMER", "header_path": "/APIS"}),
                "DOC_chunk_009": ("Off-topic mention", {"chunk_id": "DOC_chunk_009", "document_name": "TOOLFORMER", "header_path": "/RELATED"}),
            }
            if ids is not None:
                f_ids, f_docs, f_metas = [], [], []
                for cid in ids:
                    if cid in all_items:
                        f_ids.append(cid)
                        f_docs.append(all_items[cid][0])
                        f_metas.append(all_items[cid][1])
                return {"ids": f_ids, "documents": f_docs, "metadatas": f_metas}
            return {
                "ids": list(all_items.keys()),
                "documents": [v[0] for v in all_items.values()],
                "metadatas": [v[1] for v in all_items.values()],
            }

    fake_col = _FakeCollection()

    def _fake_rerank(query, candidates, top_k, reranker=None):
        scored = []
        for idx, c in enumerate(candidates):
            item = dict(c)
            item["rerank_score"] = 0.9 if c["chunk_id"] == "DOC_chunk_009" else 0.7
            scored.append(item)
        scored.sort(key=lambda x: x["rerank_score"], reverse=True)
        return scored[:top_k]

    with patch("src.skills.retriever_skill._get_collection", return_value=fake_col), \
         patch("src.skills.retriever_skill._resolve_document_name", return_value="TOOLFORMER"), \
         patch("src.skills.retriever_skill._rerank_candidates", side_effect=_fake_rerank):
        out = retrieve_knowledge_chunks(
            "What external tools does Toolformer use?",
            top_k=2,
            document_filter="Toolformer",
            enable_crag=False,
        )

    assert recorded_queries and "calculator" in recorded_queries[0]
    assert recorded_filters[0] == {"document_name": "TOOLFORMER"}
    assert [c["chunk_id"] for c in out] == ["DOC_chunk_002", "DOC_chunk_009"]
    assert out[0]["chunk_content"].startswith("[Summary: APIs]")
    assert "Intro to Toolformer." in out[0]["chunk_content"]


def test_chunk_markdown_preserves_paragraph_overlap_on_long_sections():
    from src.skills.ingestion.chunker import chunk_markdown
    from src.skills.ingestion.schemas import DocumentMetadata

    md = "## Methods\n\n" + "\n\n".join(f"Paragraph {i} " + ("word " * 120) for i in range(4))
    chunks = chunk_markdown(
        md,
        DocumentMetadata(document_name="D1", title="T1"),
        max_words=280,
        overlap_paragraphs=1,
    )
    assert len(chunks) >= 2
    assert "Paragraph 1" in chunks[0].chunk_content
    assert "Paragraph 1" in chunks[1].chunk_content


def test_chunk_markdown_zero_overlap_disables_overlap():
    from src.skills.ingestion.chunker import chunk_markdown
    from src.skills.ingestion.schemas import DocumentMetadata

    md = "## Methods\n\n" + "\n\n".join(f"Paragraph {i} " + ("word " * 120) for i in range(4))
    chunks = chunk_markdown(
        md,
        DocumentMetadata(document_name="D1", title="T1"),
        max_words=280,
        overlap_paragraphs=0,
    )
    assert len(chunks) >= 2
    assert "Paragraph 1" in chunks[0].chunk_content
    assert "Paragraph 1" not in chunks[1].chunk_content
