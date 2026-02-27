"""
Hybrid retrieval combining BM25, keyword, and embedding strategies.

Uses Reciprocal Rank Fusion (RRF) to merge ranked result lists:
    rrf_score(d) = Σ 1 / (k + rank(d))   for each ranked list

Also supports a weighted linear combination of normalised scores.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from .indexer import CodeChunk, CodebaseIndex
from .retriever import RetrievalResult, retrieve_keyword, try_embedding_retrieval
from .bm25 import BM25Index, build_bm25_index, retrieve_bm25


# ---------------------------------------------------------------------------
# Reciprocal Rank Fusion (RRF)
# ---------------------------------------------------------------------------

def reciprocal_rank_fusion(
    result_lists: list[list[RetrievalResult]],
    k: int = 60,
) -> list[RetrievalResult]:
    """Merge multiple ranked result lists using Reciprocal Rank Fusion.

    RRF assigns each document a score of 1/(k + rank) for each list it
    appears in, then sums these scores across all lists.

    Args:
        result_lists: Multiple ranked lists of RetrievalResult objects.
        k: Ranking constant (default 60 — standard RRF default).

    Returns:
        Merged and re-ranked list of RetrievalResult objects, method="hybrid".
    """
    # chunk.content_hash used as a stable unique key
    scores: dict[str, float] = {}
    chunk_map: dict[str, CodeChunk] = {}

    for ranked_list in result_lists:
        for rank, result in enumerate(ranked_list, start=1):
            key = result.chunk.content_hash
            scores[key] = scores.get(key, 0.0) + 1.0 / (k + rank)
            chunk_map[key] = result.chunk

    # Build merged results sorted by descending RRF score
    merged: list[RetrievalResult] = []
    for key, score in sorted(scores.items(), key=lambda x: x[1], reverse=True):
        merged.append(RetrievalResult(
            chunk=chunk_map[key],
            score=score,
            method="hybrid",
        ))

    return merged


# ---------------------------------------------------------------------------
# Weighted linear combination
# ---------------------------------------------------------------------------

def weighted_combination(
    result_lists: list[list[RetrievalResult]],
    weights: Optional[list[float]] = None,
) -> list[RetrievalResult]:
    """Combine ranked lists using a weighted sum of min-max normalised scores.

    Args:
        result_lists: Multiple ranked lists of RetrievalResult objects.
        weights: Weight per list (default: uniform weights summing to 1).

    Returns:
        Merged and re-ranked list of RetrievalResult objects.
    """
    n = len(result_lists)
    if n == 0:
        return []

    if weights is None:
        weights = [1.0 / n] * n
    else:
        # Normalise weights so they sum to 1
        total = sum(weights)
        weights = [w / total for w in weights] if total > 0 else [1.0 / n] * n

    combined: dict[str, float] = {}
    chunk_map: dict[str, CodeChunk] = {}

    for ranked_list, weight in zip(result_lists, weights):
        if not ranked_list:
            continue

        # Min-max normalise scores within this list
        raw_scores = [r.score for r in ranked_list]
        min_s, max_s = min(raw_scores), max(raw_scores)
        denom = max_s - min_s if max_s != min_s else 1.0

        for result in ranked_list:
            key = result.chunk.content_hash
            normalised = (result.score - min_s) / denom
            combined[key] = combined.get(key, 0.0) + weight * normalised
            chunk_map[key] = result.chunk

    merged: list[RetrievalResult] = []
    for key, score in sorted(combined.items(), key=lambda x: x[1], reverse=True):
        merged.append(RetrievalResult(
            chunk=chunk_map[key],
            score=score,
            method="hybrid",
        ))

    return merged


# ---------------------------------------------------------------------------
# Main hybrid retrieval entry point
# ---------------------------------------------------------------------------

def hybrid_retrieve(
    index: CodebaseIndex,
    query: str,
    top_k: int = 8,
    bm25_index: Optional[BM25Index] = None,
    use_embeddings: bool = False,
    embedding_model: str = "all-MiniLM-L6-v2",
    fusion: str = "rrf",
    rrf_k: int = 60,
    weights: Optional[list[float]] = None,
    file_filter: Optional[list[str]] = None,
) -> list[RetrievalResult]:
    """Retrieve code chunks using a hybrid of multiple strategies.

    Combines keyword, BM25, and optionally embedding retrieval via
    Reciprocal Rank Fusion (RRF) or weighted combination.

    Args:
        index: Codebase index to search.
        query: Natural language search query.
        top_k: Number of final results to return.
        bm25_index: Pre-built BM25 index; built on-the-fly if None.
        use_embeddings: Whether to include embedding-based retrieval.
        embedding_model: Model name for sentence-transformers.
        fusion: Fusion strategy — "rrf" (default) or "weighted".
        rrf_k: k parameter for RRF (default 60).
        weights: Per-source weights for weighted combination.
        file_filter: Optional file path filter applied to baseline retrieval.

    Returns:
        Top-k merged RetrievalResult objects sorted by hybrid score.
    """
    result_lists: list[list[RetrievalResult]] = []

    # 1. Keyword retrieval (always available)
    keyword_results = retrieve_keyword(index, query, top_k=top_k * 2, file_filter=file_filter)
    if keyword_results:
        result_lists.append(keyword_results)

    # 2. BM25 retrieval
    if bm25_index is None:
        bm25_index = build_bm25_index(index)

    bm25_raw = retrieve_bm25(bm25_index, query, top_k=top_k * 2, file_filter=file_filter)
    # Convert BM25Result -> RetrievalResult for uniform handling
    bm25_results = [
        RetrievalResult(chunk=r.chunk, score=r.score, method="bm25")
        for r in bm25_raw
    ]
    if bm25_results:
        result_lists.append(bm25_results)

    # 3. Embedding retrieval (optional, requires sentence-transformers)
    if use_embeddings:
        emb_results = try_embedding_retrieval(index, query, top_k=top_k * 2, model_name=embedding_model)
        if emb_results:
            result_lists.append(emb_results)

    if not result_lists:
        return []

    # Merge lists using the chosen fusion strategy
    if fusion == "weighted":
        merged = weighted_combination(result_lists, weights)
    else:  # default: rrf
        merged = reciprocal_rank_fusion(result_lists, k=rrf_k)

    return merged[:top_k]
