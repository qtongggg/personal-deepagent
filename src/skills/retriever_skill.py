import contextvars
import os
import re
from collections import defaultdict
import json
import logging
from typing import Any, Dict, List, Optional
from langchain_core.tools import tool
from rank_bm25 import BM25Okapi
from flashrank import Ranker, RerankRequest
from scripts.ingest import get_chroma_client
from src.utils.kb_sync import apply_chunk_overlays, resolve_query_hint

logger = logging.getLogger(__name__)

_CLIENT = None
_COLLECTION = None
_RANKER = None
_BM25_CACHE = {}
_RETRIEVAL_CALL_COUNT: contextvars.ContextVar[Optional[List[int]]] = contextvars.ContextVar(
    "retrieval_call_count", default=None
)


def reset_retrieval_budget() -> None:
    """Reset the per-turn context-local knowledge_retriever call counter."""
    _RETRIEVAL_CALL_COUNT.set([0])


def _consume_retrieval_slot() -> tuple[bool, int, int]:
    """Increment the per-turn call counter and check against MAX_RETRIEVAL_CALLS (default 5)."""
    raw_cap = os.environ.get("MAX_RETRIEVAL_CALLS", "5").strip()
    try:
        cap = int(raw_cap)
    except ValueError:
        cap = 5
    if cap <= 0:
        return True, 0, cap
    counter = _RETRIEVAL_CALL_COUNT.get()
    if counter is None:
        counter = [0]
        _RETRIEVAL_CALL_COUNT.set(counter)
    if counter[0] >= cap:
        return False, counter[0], cap
    counter[0] += 1
    return True, counter[0], cap


def _resolve_document_name(document_filter: str) -> Optional[str]:
    """Resolve a fuzzy title, partial name, or arXiv ID to exact catalog document_name."""
    if not document_filter:
        return None
    try:
        from src.skills.catalog_skill import query_catalog_sql
        escaped = document_filter.replace("'", "''")
        # Exact match
        rows = query_catalog_sql(f"SELECT document_name FROM catalog WHERE lower(document_name) = lower('{escaped}')")
        if rows:
            return rows[0]["document_name"]
        # Substring in title or document_name
        rows = query_catalog_sql(f"SELECT document_name FROM catalog WHERE lower(title) LIKE lower('%{escaped}%') OR lower(document_name) LIKE lower('%{escaped}%')")
        if rows:
            return rows[0]["document_name"]
        # Fallback: strip trailing year suffix (e.g. 'ARXIV_TOOLFORMER_2023' -> 'ARXIV_TOOLFORMER')
        stripped = re.sub(r"[_\-\s]+(?:19|20)\d{2}$", "", document_filter.strip())
        if stripped and stripped != document_filter.strip():
            esc_s = stripped.replace("'", "''")
            rows = query_catalog_sql(f"SELECT document_name FROM catalog WHERE lower(document_name) = lower('{esc_s}') OR lower(document_name) LIKE lower('%{esc_s}%')")
            if rows:
                return rows[0]["document_name"]
    except Exception:
        pass
    return None


def _get_collection(collection_name: str = "document_knowledge"):
    global _CLIENT, _COLLECTION
    if _CLIENT is None:
        _CLIENT = get_chroma_client()
    try:
        if _COLLECTION is not None and _COLLECTION.name == collection_name:
            _COLLECTION.count()  # Validate existing handle
            return _COLLECTION
    except Exception:
        _COLLECTION = None
    _BM25_CACHE.clear()
    _COLLECTION = _CLIENT.get_or_create_collection(collection_name)
    return _COLLECTION


def _get_ranker() -> Optional[Ranker]:
    """Lazily load and cache the lightweight FlashRank ONNX cross-encoder."""
    global _RANKER
    if _RANKER is None:
        try:
            _RANKER = Ranker(model_name="ms-marco-TinyBERT-L-2-v2", cache_dir="data/.cache_flashrank")
        except Exception as e:
            logger.warning(f"Could not initialize FlashRank Ranker: {e}")
            _RANKER = None
    return _RANKER


def _get_bm25_for_data(data: Dict[str, Any]) -> Optional[BM25Okapi]:
    """Build or retrieve cached BM25 model for a set of documents."""
    docs = data.get("documents", [])
    if not docs:
        return None
    tokenized_corpus = [doc.lower().split() for doc in docs]
    return BM25Okapi(tokenized_corpus)


def _rerank_with_jev(
    query: str,
    candidates: List[Dict[str, Any]],
    top_k: int = 4,
    threshold: float = 0.40,
    api_key: Optional[str] = None,
) -> Optional[List[Dict[str, Any]]]:
    """Rerank and noise-prune candidates using Jev's System-1 3-way 'choice' rubric.
    
    Evaluates:
      - 'strong': Directly provides empirical evidence, benchmarks, or definitions answering the query.
      - 'partial': Mentions the entity or topic in passing without specific details.
      - 'wrong': Unrelated topic, distractor, or incidental match.
    
    Pruning Gate: Drops candidates with score = P(strong) + 0.5 * P(partial) < threshold.
    """
    default_engine = os.environ.get("DECISION_ENGINE") or "auto"
    rerank_engine = os.environ.get("RERANKER_DECISION_ENGINE", default_engine).lower()
    key = api_key or os.environ.get("JEV_API_KEY", "").strip()
    if not key:
        try:
            from src.config import get_settings
            key = (get_settings().JEV_API_KEY or "").strip()
        except Exception:
            pass
    if rerank_engine == "jev" and not key:
        return None
    if rerank_engine == "auto" and not key and os.environ.get("DISABLE_LOCAL_LAYA") == "1":
        return None

    if not candidates:
        return []

    # Limit pool size to top 15 candidates to keep API state concise and fast
    pool = candidates[:15]

    state_parts = [f"USER QUERY: {query.strip()}\n\nCANDIDATE PASSAGES:"]
    questions = {}
    for idx, c in enumerate(pool):
        cid = c.get("chunk_id", f"doc_{idx}")
        doc_name = c.get("document_name", "Doc")
        text_snippet = c.get("chunk_content", "")[:700].strip()
        state_parts.append(f"[{cid}] (from {doc_name}):\n{text_snippet}")

        questions[f"cand_{idx}"] = {
            "type": "choice",
            "criteria": {
                "strong": "Directly provides empirical evidence, benchmarks, or definitions answering the query.",
                "partial": "Related topic or background without specific details.",
                "wrong": "Irrelevant topic, distractor, or incidental match.",
            },
            "instructions": f"How well does passage [{cid}] provide factual evidence to answer: '{query[:200]}'?"
        }

    from src.utils.decision_engine import execute_decision

    state_text = "\n\n---\n\n".join(state_parts)[:30000]
    
    try:
        default_engine = os.environ.get("DECISION_ENGINE") or "auto"
        decision_res = execute_decision(
            state=state_text,
            questions=questions,
            prefer_engine=rerank_engine,
            api_key=key if rerank_engine == "jev" else None
        )
        answers = decision_res.get("answers", {})
        engine_used = decision_res.get("engine", "decision_model")
        if not answers:
            # Fallback if decision engine returns empty
            return None

        scored_candidates = []
        for idx, c in enumerate(pool):
            ans = answers.get(f"cand_{idx}", {})
            probs = ans.get("distribution") or ans.get("choice_probabilities") or ans.get("probabilities") or {}
            if not probs and "choice" in ans:
                choice_str = ans["choice"]
                probs = {choice_str: 1.0}

            p_strong = float(probs.get("strong", 0.0))
            p_partial = float(probs.get("partial", 0.0))
            p_wrong = float(probs.get("wrong", 0.0))

            if p_strong == 0.0 and p_partial == 0.0 and p_wrong == 0.0:
                choice_str = ans.get("choice", "partial")
                p_strong = 1.0 if choice_str == "strong" else 0.0
                p_partial = 1.0 if choice_str == "partial" else 0.0
                p_wrong = 1.0 if choice_str == "wrong" else 0.0

            calc_score = round(p_strong + 0.5 * p_partial, 3)

            chunk_copy = dict(c)
            chunk_copy["rerank_score"] = calc_score
            chunk_copy["rerank_rubric"] = ans.get("choice", "strong" if calc_score >= 0.7 else "partial")
            eng_prefix = "jev" if "jev" in engine_used else ("laya" if "laya" in engine_used else engine_used)
            chunk_copy["reranker_engine"] = f"{eng_prefix}_system_one"

            # Noise pruning gate: drop if score < threshold
            if calc_score >= threshold:
                scored_candidates.append(chunk_copy)

        # Sort descending by score
        scored_candidates.sort(key=lambda x: x["rerank_score"], reverse=True)

        # If pruning was too aggressive and left 0 candidates, return the top from pool with scores
        if not scored_candidates and pool:
            for idx, c in enumerate(pool[:top_k]):
                c_copy = dict(c)
                c_copy["rerank_score"] = 0.35
                c_copy["rerank_pruned_fallback"] = True
                scored_candidates.append(c_copy)

        return scored_candidates[:top_k]
    except Exception as e:
        logger.warning(f"Decision reranking encountered exception, falling back to FlashRank: {e}")
        return None



_CRAG_STOPWORDS = {
    "what", "which", "where", "when", "who", "whom", "whose", "why", "how",
    "does", "did", "do", "is", "are", "was", "were", "can", "could", "would",
    "should", "explain", "compare", "between", "about", "regarding", "describe",
    "the", "and", "for", "with", "from", "into", "that", "this", "these", "those",
}


def _reformulate_query_for_crag(query: str) -> str:
    """Distill a verbose or multi-clause query into high-signal content keywords for corrective re-retrieval."""
    tokens = re.findall(r"[A-Za-z0-9_-]{2,}", query)
    keywords = [t for t in tokens if t.lower() not in _CRAG_STOPWORDS]
    if not keywords:
        return query.strip()
    return " ".join(keywords[:10])


def _stage1_hybrid_candidates(
    collection: Any,
    query: str,
    candidate_k: int,
    where_filter: Optional[Dict[str, Any]] = None,
) -> List[Dict[str, Any]]:
    """Run Stage 1 Dense Chroma + Sparse BM25 + RRF fusion, filtering out quarantined chunks."""
    query_params: Dict[str, Any] = {
        "query_texts": [query],
        "n_results": candidate_k,
    }
    if where_filter:
        query_params["where"] = where_filter

    results = collection.query(**query_params)

    # Resilient fallback: if where filter returned zero results, retry without filter
    if (not results or not results["documents"] or not results["documents"][0]) and where_filter:
        results = collection.query(query_texts=[query], n_results=candidate_k)

    dense_candidates: List[Dict[str, Any]] = []
    dense_id_ranks: Dict[str, int] = {}
    if results and results.get("documents") and results["documents"][0]:
        docs = results["documents"][0]
        metas = results["metadatas"][0] if results.get("metadatas") else [{}] * len(docs)
        ids = results["ids"][0] if results.get("ids") else [""] * len(docs)
        distances = results["distances"][0] if results.get("distances") else [0.0] * len(docs)

        for rank, (doc, meta, cid, dist) in enumerate(zip(docs, metas, ids, distances)):
            meta = meta or {}
            if meta.get("quarantined") is True:
                continue
            chunk_obj = {
                "chunk_id": meta.get("chunk_id", cid),
                "document_name": meta.get("document_name", "Unknown"),
                "header_path": meta.get("header_path", "/"),
                "chunk_content": doc,
                "distance": dist,
            }
            dense_candidates.append(chunk_obj)
            dense_id_ranks[chunk_obj["chunk_id"]] = rank

    # Stage 1B: Sparse BM25 Retrieval
    bm25_candidates: List[Dict[str, Any]] = []
    bm25_id_ranks: Dict[str, int] = {}

    try:
        col_name = getattr(collection, "name", "default")
        try:
            col_count = int(collection.count())
        except Exception:
            col_count = -1
        filter_key = json.dumps(where_filter, sort_keys=True) if where_filter else "__all__"
        cache_key = (id(collection), col_name, col_count, filter_key)
        cached = _BM25_CACHE.get(cache_key) if col_count >= 0 else None

        if cached is not None:
            bm25_model, filtered_docs, filtered_metas, filtered_ids = cached
        else:
            if where_filter:
                all_chunks_data = collection.get(where=where_filter)
                if not all_chunks_data or not all_chunks_data.get("ids"):
                    all_chunks_data = collection.get()
            else:
                all_chunks_data = collection.get()

            bm25_model = None
            filtered_docs, filtered_metas, filtered_ids = [], [], []
            if all_chunks_data and all_chunks_data.get("documents"):
                all_docs_raw = all_chunks_data["documents"]
                all_metas_raw = all_chunks_data["metadatas"] or [{}] * len(all_docs_raw)
                all_ids_raw = all_chunks_data["ids"]

                for doc, meta, cid in zip(all_docs_raw, all_metas_raw, all_ids_raw):
                    m = meta or {}
                    if m.get("quarantined") is True:
                        continue
                    filtered_docs.append(doc)
                    filtered_metas.append(m)
                    filtered_ids.append(cid)

                bm25_model = _get_bm25_for_data({"documents": filtered_docs})
                if col_count >= 0 and bm25_model is not None:
                    # Drop stale entries for the same collection handle/filter with an older count
                    stale = [k for k in _BM25_CACHE if k[0] == id(collection) and k[1] == col_name and k[3] == filter_key and k[2] != col_count]
                    for k in stale:
                        _BM25_CACHE.pop(k, None)
                    _BM25_CACHE[cache_key] = (bm25_model, filtered_docs, filtered_metas, filtered_ids)

        if bm25_model:
            query_tokens = query.lower().split()
            if query_tokens:
                bm25_scores = bm25_model.get_scores(query_tokens)
                ranked_indices = sorted(
                    range(len(bm25_scores)),
                    key=lambda i: bm25_scores[i],
                    reverse=True,
                )[:candidate_k]

                for rank, idx in enumerate(ranked_indices):
                    cid = filtered_ids[idx]
                    meta = filtered_metas[idx]
                    chunk_id = meta.get("chunk_id", cid)
                    chunk_obj = {
                        "chunk_id": chunk_id,
                        "document_name": meta.get("document_name", "Unknown"),
                        "header_path": meta.get("header_path", "/"),
                        "chunk_content": filtered_docs[idx],
                        "distance": 0.0,
                        "bm25_score": float(bm25_scores[idx]),
                    }
                    bm25_candidates.append(chunk_obj)
                    bm25_id_ranks[chunk_id] = rank
    except Exception as e:
        logger.warning(f"BM25 retrieval encountered exception, falling back to dense only: {e}")

    # Stage 1C: Reciprocal Rank Fusion (RRF)
    all_chunks_map: Dict[str, Dict[str, Any]] = {}
    for c in dense_candidates:
        all_chunks_map[c["chunk_id"]] = c
    for c in bm25_candidates:
        if c["chunk_id"] not in all_chunks_map:
            all_chunks_map[c["chunk_id"]] = c

    rrf_scores: Dict[str, float] = defaultdict(float)
    RRF_K = 60
    for cid in all_chunks_map.keys():
        if cid in dense_id_ranks:
            rrf_scores[cid] += 1.0 / (RRF_K + dense_id_ranks[cid] + 1)
        if cid in bm25_id_ranks:
            rrf_scores[cid] += 1.0 / (RRF_K + bm25_id_ranks[cid] + 1)

    sorted_candidate_ids = sorted(
        all_chunks_map.keys(),
        key=lambda cid: rrf_scores[cid],
        reverse=True,
    )[:candidate_k]

    return [all_chunks_map[cid] for cid in sorted_candidate_ids]


def _rerank_candidates(
    query: str,
    candidates: List[Dict[str, Any]],
    top_k: int,
    reranker: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Rerank stage-1 candidates with Jev/Laya System-1 or FlashRank cross-encoder."""
    if not candidates:
        return []

    should_use_jev = (reranker == "jev") or (reranker is None and os.environ.get("USE_JEV_RERANKER") == "1")
    if should_use_jev:
        jev_reranked = _rerank_with_jev(query=query, candidates=candidates, top_k=top_k)
        if jev_reranked is not None:
            return jev_reranked

    ranker = _get_ranker()
    if ranker and len(candidates) > 0:
        try:
            passages = [
                {
                    "id": c["chunk_id"],
                    "text": c["chunk_content"],
                    "meta": c,
                }
                for c in candidates
            ]
            rerank_request = RerankRequest(query=query, passages=passages)
            reranked_results = ranker.rerank(rerank_request)

            final_chunks: List[Dict[str, Any]] = []
            for item in reranked_results[:top_k]:
                chunk = dict(item["meta"])
                chunk["rerank_score"] = float(item.get("score", 0.0))
                final_chunks.append(chunk)

            return final_chunks
        except Exception as e:
            logger.warning(f"FlashRank reranking failed, falling back to RRF candidates: {e}")

    return candidates[:top_k]


def retrieve_knowledge_chunks(
    query: str,
    top_k: int = 4,
    document_filter: Optional[str] = None,
    collection_name: str = "document_knowledge",
    reranker: Optional[str] = None,
    enable_crag: bool = True,
) -> List[Dict[str, Any]]:
    """Retrieve document chunks using Hybrid (Dense + BM25) + Reranker with Corrective RAG (CRAG) recovery."""
    collection = _get_collection(collection_name)
    total_count = collection.count()
    if total_count == 0:
        return []

    resolved_doc = _resolve_document_name(document_filter) if document_filter else None
    target_filter = resolved_doc or document_filter
    where_filter = {"document_name": target_filter} if target_filter else None

    candidate_k = max(top_k * 3, 25)
    candidate_k = min(candidate_k, total_count)

    hint = resolve_query_hint(query)
    stage1_query = query
    if hint and hint.rewritten_query.strip():
        rewritten = hint.rewritten_query.strip()
        if rewritten.lower() not in query.lower():
            stage1_query = f"{query} {rewritten}".strip()

    fused_candidates = _stage1_hybrid_candidates(collection, stage1_query, candidate_k, where_filter=where_filter)
    if not fused_candidates:
        return []

    ranked = _rerank_candidates(query, fused_candidates, top_k=top_k, reranker=reranker)

    # Corrective RAG (CRAG) pass: if all Jev candidates fell back after pruning or FlashRank confidence is poor
    needs_crag = False
    if enable_crag and ranked:
        all_pruned_fallback = all(c.get("rerank_pruned_fallback") for c in ranked)
        top_score = float(ranked[0].get("rerank_score", 1.0)) if "rerank_score" in ranked[0] else 1.0
        if all_pruned_fallback or (top_score < 0.15 and len(query.split()) >= 3):
            needs_crag = True

    if needs_crag:
        reformulated = _reformulate_query_for_crag(query)
        retry_filter = None if where_filter else where_filter
        if reformulated != query.strip() or where_filter is not None:
            crag_candidates = _stage1_hybrid_candidates(
                collection,
                reformulated,
                candidate_k,
                where_filter=retry_filter if where_filter and all(c.get("rerank_pruned_fallback") for c in ranked) else where_filter,
            )
            seen_ids = {c["chunk_id"] for c in fused_candidates}
            novel_candidates = [c for c in crag_candidates if c["chunk_id"] not in seen_ids]
            if novel_candidates:
                crag_ranked = _rerank_candidates(reformulated, novel_candidates, top_k=top_k, reranker=reranker)
                for c in crag_ranked:
                    c["crag_re_retrieved"] = True
                merged: Dict[str, Dict[str, Any]] = {}
                for c in ranked + crag_ranked:
                    cid = c["chunk_id"]
                    if cid not in merged or float(c.get("rerank_score", 0.0)) > float(merged[cid].get("rerank_score", 0.0)):
                        merged[cid] = c
                ranked = sorted(merged.values(), key=lambda x: float(x.get("rerank_score", 0.0)), reverse=True)[:top_k]

    return apply_chunk_overlays(ranked, query, collection=collection)


def get_chunks_by_ids(chunk_ids: List[str], query: str = "") -> List[Dict[str, Any]]:
    """Fetch cached chunks directly from Chroma by ID and apply quarantine/enrichment overlays."""
    unique_ids = list(dict.fromkeys(str(cid).strip() for cid in (chunk_ids or []) if str(cid).strip()))
    if not unique_ids:
        return []
    collection = _get_collection("document_knowledge")
    res = collection.get(ids=unique_ids, include=["documents", "metadatas"])
    docs = (res or {}).get("documents") or []
    metas = (res or {}).get("metadatas") or [{} for _ in docs]
    ids = (res or {}).get("ids") or []
    by_id: Dict[str, Dict[str, Any]] = {}
    for idx, cid in enumerate(ids):
        meta = metas[idx] if idx < len(metas) and isinstance(metas[idx], dict) else {}
        doc_text = str(docs[idx] or "") if idx < len(docs) else ""
        if not doc_text:
            continue
        by_id[str(cid)] = {
            "chunk_id": str(cid),
            "document_name": meta.get("document_name", "Unknown"),
            "header_path": meta.get("header_path", ""),
            "chunk_content": doc_text,
        }
    ordered = [by_id[cid] for cid in unique_ids if cid in by_id]
    if not ordered:
        return []
    return apply_chunk_overlays(ordered, query, collection=collection)


def evaluate_evidence_gate(
    query: str,
    chunks: List[Dict[str, Any]],
    sufficiency_threshold: float = 0.60,
    conflict_threshold: float = 0.50,
    prefer_engine: Optional[str] = None,
    api_key: Optional[str] = None,
) -> Dict[str, Any]:
    """Run a single System-1 pre-synthesis check across retrieved chunks together.

    Evaluates:
      - sufficiency (noul): Do the kept chunks together contain enough evidence to answer the query?
      - conflict (noul): Across 2+ distinct documents, do any passages directly disagree?

    Degrades gracefully (no crash, no false warning) when no decision engine is available.
    """
    if not chunks:
        return {
            "engine": "none",
            "sufficiency_prob": 0.0,
            "sufficient": False,
            "conflict_prob": 0.0,
            "has_conflict": False,
            "warning": "No evidence retrieved; state that the requested information is not in the retrieved sources.",
        }

    distinct_docs = {str(c.get("document_name", "Unknown")) for c in chunks}
    check_conflict = len(distinct_docs) >= 2

    state_parts = [f"USER QUERY: {query.strip()}\n\nRETRIEVED PASSAGES:"]
    for idx, c in enumerate(chunks[:6]):
        doc_name = c.get("document_name", "Unknown")
        cid = c.get("chunk_id", f"doc_{idx}")
        snippet = str(c.get("chunk_content", ""))[:700].strip()
        state_parts.append(f"[{doc_name} | {cid}]:\n{snippet}")
    state_text = "\n\n---\n\n".join(state_parts)[:16000]

    questions: Dict[str, Any] = {
        "sufficiency": {
            "type": "noul",
            "instructions": (
                f"Together, do the retrieved passages contain enough factual information "
                f"to answer '{query[:200]}' without guessing?"
            ),
        }
    }
    if check_conflict:
        questions["conflict"] = {
            "type": "noul",
            "instructions": (
                f"Do any two retrieved passages from different sources directly contradict "
                f"or disagree with each other on facts relevant to '{query[:200]}'?"
            ),
        }

    from src.utils.decision_engine import execute_decision

    try:
        default_engine = os.environ.get("DECISION_ENGINE") or "auto"
        res = execute_decision(
            state=state_text,
            questions=questions,
            prefer_engine=prefer_engine or os.environ.get("EVIDENCE_GATE_ENGINE", default_engine),
            api_key=api_key,
        )
        engine = str(res.get("engine", "none"))
        answers = res.get("answers") or {}
        if engine == "none" or not answers:
            return {
                "engine": "none",
                "sufficiency_prob": 1.0,
                "sufficient": True,
                "conflict_prob": 0.0,
                "has_conflict": False,
                "warning": None,
            }

        def _extract_prob(ans: Dict[str, Any], default: float) -> float:
            if not isinstance(ans, dict):
                return default
            if "noul" in ans:
                return max(0.0, min(1.0, float(ans["noul"])))
            probs = ans.get("probabilities") or ans.get("distribution") or {}
            if isinstance(probs, dict):
                for key in ("yes", "true", "Yes", "True"):
                    if key in probs:
                        return max(0.0, min(1.0, float(probs[key])))
            return default

        sufficiency_prob = round(_extract_prob(answers.get("sufficiency", {}), 1.0), 3)
        sufficient = sufficiency_prob >= sufficiency_threshold

        conflict_prob = (
            round(_extract_prob(answers.get("conflict", {}), 0.0), 3)
            if check_conflict
            else 0.0
        )
        has_conflict = check_conflict and (conflict_prob >= conflict_threshold)

        warnings: List[str] = []
        if not sufficient:
            warnings.append(
                f"Evidence sufficiency is low (P={sufficiency_prob:.2f}); explicitly state any missing details instead of guessing."
            )
        if has_conflict:
            warnings.append(
                f"Cross-source conflict detected (P={conflict_prob:.2f}); present both viewpoints and cite each source."
            )

        return {
            "engine": engine,
            "sufficiency_prob": sufficiency_prob,
            "sufficient": sufficient,
            "conflict_prob": conflict_prob,
            "has_conflict": has_conflict,
            "warning": " ".join(warnings) if warnings else None,
        }
    except Exception as e:
        logger.warning(f"Evidence gate evaluation failed, continuing without gate: {e}")
        return {
            "engine": "none",
            "sufficiency_prob": 1.0,
            "sufficient": True,
            "conflict_prob": 0.0,
            "has_conflict": False,
            "warning": None,
        }


@tool("knowledge_retriever")
def retriever_tool(
    query: str,
    top_k: int = 4,
    document_filter: Optional[str] = None,
) -> str:
    """Retrieve content chunks from research papers using Hybrid (Chroma + BM25) search and FlashRank reranking.
    
    Returns high-relevance passages with section metadata:
    - document_name (e.g. 'ICLR_2023_REACT', 'ARXIV_REFLEXION_2023')
    - header_path (e.g. '/INTRODUCTION', '/EXPERIMENTS/ALFWORLD')
    - chunk_content (the text passage)
    - rerank_score (FlashRank cross-encoder relevance score)

    Use document_filter to restrict retrieval to a specific document (e.g. document_filter='ICLR_2023_REACT').
    Defaults to returning top 4 high-precision chunks (4 chunks per paper = 8 total for a 2-paper comparison).
    """
    try:
        allowed, used, cap = _consume_retrieval_slot()
        if not allowed:
            return (
                f"Retrieval budget reached ({used}/{cap} calls this turn). "
                "Stop calling knowledge_retriever and synthesize your final answer now using the passages already retrieved."
            )
        chunks = retrieve_knowledge_chunks(query=query, top_k=top_k, document_filter=document_filter)
        if not chunks:
            return f"No relevant passages found for query '{query}'."
        if os.environ.get("ENABLE_EVIDENCE_GATE") == "1":
            gate = evaluate_evidence_gate(query=query, chunks=chunks)
            if gate.get("engine") != "none":
                chunks = [dict(c) for c in chunks]
                chunks[0]["evidence_gate"] = gate
        return json.dumps(chunks, indent=2)
    except Exception as e:
        return f"Error retrieving knowledge chunks: {e}"
