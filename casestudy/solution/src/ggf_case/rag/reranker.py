"""
Reranker module for re-scoring retrieval results.

Provides an abstract Reranker base class, a NoOpReranker (pass-through),
and optionally a cross-encoder reranker when sentence-transformers is
available.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Optional

from rich.console import Console

from .retriever import RetrievalResult

console = Console()


# ---------------------------------------------------------------------------
# Abstract base class
# ---------------------------------------------------------------------------

class Reranker(ABC):
    """Abstract base class for rerankers.

    Subclasses must implement the `rerank` method, which takes a list of
    RetrievalResult objects and a query string, and returns the list
    sorted by refined relevance scores.
    """

    @abstractmethod
    def rerank(
        self,
        results: list[RetrievalResult],
        query: str,
        top_k: Optional[int] = None,
    ) -> list[RetrievalResult]:
        """Re-score and re-rank retrieval results.

        Args:
            results: Initial ranked list from a retriever.
            query: The original search query.
            top_k: If set, return only the top-k results after reranking.

        Returns:
            Re-ranked list of RetrievalResult objects.
        """


# ---------------------------------------------------------------------------
# No-op reranker (pass-through)
# ---------------------------------------------------------------------------

class NoOpReranker(Reranker):
    """A reranker that returns results unchanged.

    Used as a default when no cross-encoder model is available or
    desired. Applies the optional top_k truncation.
    """

    def rerank(
        self,
        results: list[RetrievalResult],
        query: str,
        top_k: Optional[int] = None,
    ) -> list[RetrievalResult]:
        if top_k is not None:
            return results[:top_k]
        return results


# ---------------------------------------------------------------------------
# Cross-encoder reranker (optional — requires sentence-transformers)
# ---------------------------------------------------------------------------

class CrossEncoderReranker(Reranker):
    """Reranker using a cross-encoder model from sentence-transformers.

    Re-scores each (query, document) pair with a full attention cross-
    encoder, which is generally more accurate than bi-encoder cosine
    similarity at the cost of increased latency.
    """

    def __init__(self, model_name: str = "cross-encoder/ms-marco-MiniLM-L-6-v2") -> None:
        self.model_name = model_name
        self._model = None  # Lazy-loaded

    def _load_model(self):
        if self._model is None:
            from sentence_transformers import CrossEncoder
            self._model = CrossEncoder(self.model_name)
        return self._model

    def rerank(
        self,
        results: list[RetrievalResult],
        query: str,
        top_k: Optional[int] = None,
    ) -> list[RetrievalResult]:
        if not results:
            return results

        try:
            model = self._load_model()

            # Build (query, doc_text) pairs
            pairs = [
                (query, f"{r.chunk.file_path}\n{r.chunk.content}")
                for r in results
            ]

            cross_scores = model.predict(pairs)

            # Pair scores with results and re-sort
            scored = sorted(
                zip(cross_scores, results),
                key=lambda x: float(x[0]),
                reverse=True,
            )

            reranked = [
                RetrievalResult(chunk=r.chunk, score=float(s), method="reranked")
                for s, r in scored
            ]

            if top_k is not None:
                return reranked[:top_k]
            return reranked

        except Exception as e:
            console.print(f"[yellow]Cross-encoder reranking failed ({e}), returning original order[/yellow]")
            return results[:top_k] if top_k else results


# ---------------------------------------------------------------------------
# Factory function
# ---------------------------------------------------------------------------

def create_reranker(
    strategy: str = "noop",
    model_name: Optional[str] = None,
) -> Reranker:
    """Factory function to create a Reranker by strategy name.

    Args:
        strategy: One of "noop" (default) or "cross_encoder".
        model_name: Optional model name override for cross-encoder.

    Returns:
        A concrete Reranker instance.
    """
    if strategy == "cross_encoder":
        try:
            from sentence_transformers import CrossEncoder  # noqa: F401
            kw = {"model_name": model_name} if model_name else {}
            return CrossEncoderReranker(**kw)
        except ImportError:
            console.print(
                "[yellow]sentence-transformers not installed, falling back to NoOpReranker[/yellow]"
            )
            return NoOpReranker()

    # Default: no-op
    return NoOpReranker()
