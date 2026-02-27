"""
Retrieval quality metrics.

Standard IR metrics for evaluating retrieval performance against gold labels:
  - precision_at_k  : fraction of top-k results that are relevant
  - recall_at_k     : fraction of relevant docs found in top-k
  - mrr             : mean reciprocal rank (position of first hit)
  - ndcg_at_k       : normalised discounted cumulative gain
  - hit_rate        : fraction of queries with at least one relevant result in top-k
"""

from __future__ import annotations

import math
from typing import Union


# ---------------------------------------------------------------------------
# Core per-query metrics
# ---------------------------------------------------------------------------

def precision_at_k(
    retrieved: list[str],
    relevant: set[str],
    k: int,
) -> float:
    """Precision @ k: fraction of top-k retrieved items that are relevant.

    Args:
        retrieved: Ordered list of retrieved document IDs (highest score first).
        relevant: Set of ground-truth relevant document IDs.
        k: Cut-off rank.

    Returns:
        Float in [0, 1].
    """
    if k <= 0 or not retrieved:
        return 0.0
    top_k = retrieved[:k]
    hits = sum(1 for doc_id in top_k if doc_id in relevant)
    return hits / k


def recall_at_k(
    retrieved: list[str],
    relevant: set[str],
    k: int,
) -> float:
    """Recall @ k: fraction of relevant documents found in top-k results.

    Args:
        retrieved: Ordered list of retrieved document IDs.
        relevant: Set of ground-truth relevant document IDs.
        k: Cut-off rank.

    Returns:
        Float in [0, 1].  Returns 0.0 if relevant is empty.
    """
    if not relevant or k <= 0 or not retrieved:
        return 0.0
    top_k = retrieved[:k]
    hits = sum(1 for doc_id in top_k if doc_id in relevant)
    return hits / len(relevant)


def mrr(
    retrieved_list: list[list[str]],
    relevant_list: list[set[str]],
) -> float:
    """Mean Reciprocal Rank across a set of queries.

    For each query, MRR looks at the rank of the *first* relevant result.
    If no relevant result appears, the reciprocal rank is 0.

    Args:
        retrieved_list: List of ranked retrieval lists, one per query.
        relevant_list: Corresponding list of relevant document ID sets.

    Returns:
        Mean reciprocal rank (float in [0, 1]).
    """
    if not retrieved_list:
        return 0.0

    total = 0.0
    for retrieved, relevant in zip(retrieved_list, relevant_list):
        rr = 0.0
        for rank, doc_id in enumerate(retrieved, start=1):
            if doc_id in relevant:
                rr = 1.0 / rank
                break
        total += rr

    return total / len(retrieved_list)


def _dcg(scores: list[float]) -> float:
    """Compute Discounted Cumulative Gain for an ordered relevance score list."""
    return sum(
        score / math.log2(rank + 1)
        for rank, score in enumerate(scores, start=1)
        if score > 0
    )


def ndcg_at_k(
    retrieved: list[str],
    relevant: Union[set[str], dict[str, float]],
    k: int,
) -> float:
    """Normalised Discounted Cumulative Gain @ k.

    Supports both binary relevance (set of relevant IDs) and graded
    relevance (dict mapping doc_id -> relevance score).

    Args:
        retrieved: Ordered list of retrieved document IDs.
        relevant: Either a set of relevant IDs (binary) or a dict of
                  {doc_id: relevance_score} for graded relevance.
        k: Cut-off rank.

    Returns:
        NDCG score (float in [0, 1]).
    """
    if k <= 0 or not retrieved:
        return 0.0

    # Normalise relevance to a dict
    if isinstance(relevant, set):
        rel_dict: dict[str, float] = {doc_id: 1.0 for doc_id in relevant}
    else:
        rel_dict = relevant

    if not rel_dict:
        return 0.0

    top_k = retrieved[:k]

    # Actual DCG
    actual_scores = [rel_dict.get(doc_id, 0.0) for doc_id in top_k]
    actual_dcg = _dcg(actual_scores)

    # Ideal DCG: sort all relevant docs by score descending, take top-k
    ideal_scores = sorted(rel_dict.values(), reverse=True)[:k]
    ideal_dcg = _dcg(ideal_scores)

    if ideal_dcg == 0:
        return 0.0

    return actual_dcg / ideal_dcg


def hit_rate(
    retrieved_list: list[list[str]],
    relevant_list: list[set[str]],
    k: int,
) -> float:
    """Hit Rate @ k: fraction of queries that have at least one relevant result in top-k.

    Args:
        retrieved_list: List of ranked retrieval lists, one per query.
        relevant_list: Corresponding list of relevant document ID sets.
        k: Cut-off rank.

    Returns:
        Float in [0, 1].
    """
    if not retrieved_list:
        return 0.0

    hits = 0
    for retrieved, relevant in zip(retrieved_list, relevant_list):
        top_k = retrieved[:k]
        if any(doc_id in relevant for doc_id in top_k):
            hits += 1

    return hits / len(retrieved_list)


# ---------------------------------------------------------------------------
# Aggregate evaluation helper
# ---------------------------------------------------------------------------

def evaluate_retrieval(
    retrieved_list: list[list[str]],
    relevant_list: list[set[str]],
    k: int = 5,
) -> dict[str, float]:
    """Compute all metrics for a full evaluation run.

    Args:
        retrieved_list: List of ranked result ID lists, one per query.
        relevant_list: List of relevant ID sets, one per query.
        k: Cut-off for Precision, Recall, Hit Rate, NDCG.

    Returns:
        Dict with keys: precision_at_k, recall_at_k, mrr, ndcg_at_k, hit_rate.
    """
    if not retrieved_list:
        return {
            f"precision_at_{k}": 0.0,
            f"recall_at_{k}": 0.0,
            "mrr": 0.0,
            f"ndcg_at_{k}": 0.0,
            f"hit_rate_at_{k}": 0.0,
        }

    p_scores = [precision_at_k(r, rel, k) for r, rel in zip(retrieved_list, relevant_list)]
    r_scores = [recall_at_k(r, rel, k) for r, rel in zip(retrieved_list, relevant_list)]
    n_scores = [ndcg_at_k(r, rel, k) for r, rel in zip(retrieved_list, relevant_list)]

    return {
        f"precision_at_{k}": sum(p_scores) / len(p_scores),
        f"recall_at_{k}": sum(r_scores) / len(r_scores),
        "mrr": mrr(retrieved_list, relevant_list),
        f"ndcg_at_{k}": sum(n_scores) / len(n_scores),
        f"hit_rate_at_{k}": hit_rate(retrieved_list, relevant_list, k),
    }
