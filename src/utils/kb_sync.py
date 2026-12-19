"""
src/utils/kb_sync.py
Non-destructive KB overlay helpers (query hints, chunk enrichments, neighbor expansion,
topic-scoped downranking) and idempotent Chroma metadata/content sync.
"""

import json
import logging
import os
from pathlib import Path
import re
from typing import Any, Dict, List, Optional, Set, Tuple

from src.utils.chroma import get_chroma_client
from src.utils.schemas import ChunkEnrichment, QueryHint

logger = logging.getLogger(__name__)

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
_DEFAULT_HINTS_PATH = _REPO_ROOT / "data" / "query_hints.json"
_DEFAULT_ENRICHMENTS_PATH = _REPO_ROOT / "data" / "chunk_enrichments.json"

_STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "between", "by", "can",
    "could", "did", "do", "does", "for", "from", "how", "in", "into",
    "is", "it", "of", "on", "or", "should", "that", "the", "these",
    "this", "those", "to", "was", "were", "what", "when", "where",
    "which", "who", "whom", "whose", "why", "with", "would",
}


def _resolve_overlay_path(explicit_path: Optional[str], env_var: str, default_path: Path) -> Path:
    if explicit_path is not None:
        return Path(explicit_path)
    env_override = os.environ.get(env_var, "").strip()
    if env_override:
        return Path(env_override)
    return default_path


def _load_overlay_items(path: Path, model_cls: Any) -> List[Any]:
    if not path.exists():
        return []
    try:
        raw_text = path.read_text(encoding="utf-8").strip()
        if not raw_text:
            return []
        payload = json.loads(raw_text)
    except Exception as exc:
        logger.warning(f"Failed to read overlay file {path}: {exc}")
        return []

    if not isinstance(payload, list):
        logger.warning(f"Overlay file {path} must contain a JSON array")
        return []

    items = []
    for entry in payload:
        try:
            items.append(model_cls.model_validate(entry))
        except Exception as exc:
            logger.warning(f"Skipping invalid overlay entry in {path}: {exc}")
    return items


def _tokenize(text: str) -> List[str]:
    return re.findall(r"[a-z0-9_-]+", (text or "").lower())


def _signal_tokens(text: str) -> Set[str]:
    tokens = _tokenize(text)
    filtered = {t for t in tokens if t not in _STOPWORDS}
    return filtered if filtered else set(tokens)


def _normalized_phrase(text: str) -> str:
    return " ".join(_tokenize(text))


def _pattern_score(pattern: str, query: str) -> float:
    norm_pat = _normalized_phrase(pattern)
    norm_q = _normalized_phrase(query)
    if not norm_pat or not norm_q:
        return 0.0

    p_tokens = _signal_tokens(pattern)
    q_tokens = _signal_tokens(query)
    union = p_tokens | q_tokens
    jaccard = (len(p_tokens & q_tokens) / len(union)) if union else 0.0

    if jaccard >= 0.45:
        return jaccard
    if f" {norm_pat} " in f" {norm_q} ":
        return max(jaccard, 0.45)
    return 0.0


def _adjacent_chunk_ids(chunk_id: str) -> Tuple[Optional[str], Optional[str]]:
    match = re.match(r"^(.*_)(\d+)$", chunk_id or "")
    if not match:
        return None, None
    prefix, digits = match.group(1), match.group(2)
    width = len(digits)
    num = int(digits)
    prev_id = f"{prefix}{num - 1:0{width}d}" if num > 0 else None
    next_id = f"{prefix}{num + 1:0{width}d}"
    return prev_id, next_id


def resolve_query_hint(query: str, hints_path: Optional[str] = None) -> Optional[QueryHint]:
    """Return the best matching QueryHint for query via token-Jaccard (>= 0.45) or substring fallback."""
    target_path = _resolve_overlay_path(hints_path, "QUERY_HINTS_PATH", _DEFAULT_HINTS_PATH)
    hints: List[QueryHint] = _load_overlay_items(target_path, QueryHint)
    if not hints:
        return None

    best_hint: Optional[QueryHint] = None
    best_score = 0.0
    for hint in hints:
        score = _pattern_score(hint.pattern, query)
        if score > best_score:
            best_score = score
            best_hint = hint
    return best_hint


def _fetch_neighbor_docs(
    candidates: List[Dict[str, Any]],
    enrichments_by_id: Dict[str, ChunkEnrichment],
    collection: Any,
) -> Dict[str, str]:
    if collection is None:
        return {}

    wanted_ids: List[str] = []
    seen: Set[str] = set()
    for cand in candidates:
        cid = str(cand.get("chunk_id", ""))
        enr = enrichments_by_id.get(cid)
        if not enr or not enr.expand_neighbors:
            continue
        for adj in _adjacent_chunk_ids(cid):
            if adj and adj not in seen:
                seen.add(adj)
                wanted_ids.append(adj)

    if not wanted_ids:
        return {}

    try:
        res = collection.get(ids=wanted_ids)
    except Exception as exc:
        logger.warning(f"Neighbor lookup failed in Chroma: {exc}")
        return {}

    if not res or not res.get("ids") or not res.get("documents"):
        return {}

    ids = res["ids"]
    docs = res["documents"]
    metas = res.get("metadatas") or [{}] * len(ids)

    neighbor_docs: Dict[str, str] = {}
    for nid, doc, meta in zip(ids, docs, metas):
        m = meta or {}
        if m.get("quarantined") is True or not doc:
            continue
        neighbor_docs[nid] = doc
    return neighbor_docs


def apply_chunk_overlays(
    candidates: List[Dict[str, Any]],
    query: str,
    enrichments_path: Optional[str] = None,
    collection: Any = None,
) -> List[Dict[str, Any]]:
    """Apply context prefixes, optional neighbor expansion, and topic-scoped downranking."""
    if not candidates:
        return []

    target_path = _resolve_overlay_path(enrichments_path, "CHUNK_ENRICHMENTS_PATH", _DEFAULT_ENRICHMENTS_PATH)
    enrichments: List[ChunkEnrichment] = _load_overlay_items(target_path, ChunkEnrichment)
    if not enrichments:
        return [dict(c) for c in candidates]

    enrichments_by_id: Dict[str, ChunkEnrichment] = {e.chunk_id: e for e in enrichments}
    neighbor_docs = _fetch_neighbor_docs(candidates, enrichments_by_id, collection)

    clean_chunks: List[Dict[str, Any]] = []
    downranked_chunks: List[Dict[str, Any]] = []

    for cand in candidates:
        c_copy = dict(cand)
        cid = str(c_copy.get("chunk_id", ""))
        enr = enrichments_by_id.get(cid)
        if enr is None:
            clean_chunks.append(c_copy)
            continue

        content = str(c_copy.get("chunk_content") or "")
        prefix = enr.context_prefix.strip() if enr.context_prefix else ""
        body = content
        if prefix and body.startswith(prefix):
            body = body[len(prefix) :].lstrip("\n")

        parts: List[str] = []
        if enr.expand_neighbors and neighbor_docs:
            prev_id, next_id = _adjacent_chunk_ids(cid)
            prev_doc = neighbor_docs.get(prev_id) if prev_id else None
            next_doc = neighbor_docs.get(next_id) if next_id else None
            if prev_doc and prev_doc not in body:
                parts.append(prev_doc)
            if body:
                parts.append(body)
            if next_doc and next_doc not in body:
                parts.append(next_doc)
        elif body:
            parts.append(body)

        assembled = "\n\n".join(parts)
        if prefix:
            assembled = f"{prefix}\n\n{assembled}" if assembled else prefix
        c_copy["chunk_content"] = assembled

        is_downranked = any(_pattern_score(pat, query) > 0.0 for pat in enr.downrank_for_patterns)
        if is_downranked:
            c_copy["overlay_downranked"] = True
            downranked_chunks.append(c_copy)
        else:
            clean_chunks.append(c_copy)

    return clean_chunks + downranked_chunks


def sync_enrichments_to_chroma(enrichments_path: str, chroma_client: Any = None) -> int:
    """Idempotently sync chunk enrichments into ChromaDB document content and metadata."""
    target_path = _resolve_overlay_path(enrichments_path, "CHUNK_ENRICHMENTS_PATH", _DEFAULT_ENRICHMENTS_PATH)
    enrichments: List[ChunkEnrichment] = _load_overlay_items(target_path, ChunkEnrichment)
    if not enrichments:
        return 0

    client = chroma_client if chroma_client is not None else get_chroma_client()
    collection = client.get_or_create_collection("document_knowledge")

    enrichments_by_id: Dict[str, ChunkEnrichment] = {e.chunk_id: e for e in enrichments}
    deduped_enrichments = list(enrichments_by_id.values())
    target_ids = list(enrichments_by_id.keys())
    existing = collection.get(ids=target_ids)
    if not existing or not existing.get("ids"):
        return 0

    existing_ids = existing["ids"]
    existing_docs = existing.get("documents") or [""] * len(existing_ids)
    existing_metas = existing.get("metadatas") or [{}] * len(existing_ids)
    existing_map: Dict[str, Tuple[str, Dict[str, Any]]] = {
        cid: (doc or "", dict(meta or {}))
        for cid, doc, meta in zip(existing_ids, existing_docs, existing_metas)
    }

    upsert_ids: List[str] = []
    upsert_docs: List[str] = []
    upsert_metas: List[Dict[str, Any]] = []

    for enr in deduped_enrichments:
        if enr.chunk_id not in existing_map:
            continue
        old_doc, old_meta = existing_map[enr.chunk_id]
        old_prefix = str(old_meta.get("context_prefix") or "").strip()
        body = old_doc
        if old_prefix and body.startswith(old_prefix):
            body = body[len(old_prefix) :].lstrip("\n")

        new_doc = body
        new_meta = dict(old_meta)

        if enr.context_prefix and enr.context_prefix.strip():
            prefix = enr.context_prefix.strip()
            new_meta["context_prefix"] = prefix
            if not new_doc.startswith(prefix):
                new_doc = f"{prefix}\n\n{new_doc}" if new_doc else prefix
        else:
            new_meta.pop("context_prefix", None)

        new_meta["expand_neighbors"] = bool(enr.expand_neighbors)
        if enr.downrank_for_patterns:
            new_meta["downrank_for_patterns"] = json.dumps(enr.downrank_for_patterns)
        elif "downrank_for_patterns" in new_meta:
            del new_meta["downrank_for_patterns"]

        if new_doc != old_doc or new_meta != old_meta:
            upsert_ids.append(enr.chunk_id)
            upsert_docs.append(new_doc)
            upsert_metas.append(new_meta)

    if not upsert_ids:
        return 0

    if hasattr(collection, "upsert"):
        collection.upsert(ids=upsert_ids, documents=upsert_docs, metadatas=upsert_metas)
    else:
        collection.update(ids=upsert_ids, documents=upsert_docs, metadatas=upsert_metas)
    return len(upsert_ids)
