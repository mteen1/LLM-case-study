"""
BM25 (Best Matching 25) retrieval implementation.

Implements the Okapi BM25 ranking function for code retrieval:
  score(D, Q) = Σ IDF(qi) · [ tf(qi, D) · (k1 + 1) ] / [ tf(qi, D) + k1 · (1 - b + b · |D|/avgdl) ]

where:
  - IDF(qi) = inverse document frequency of query term i
  - tf(qi, D) = term frequency of query term i in document D
  - |D| = document length (in tokens)
  - avgdl = average document length across the corpus
  - k1, b = free parameters (defaults: k1=1.5, b=0.75)
"""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Optional

from .indexer import CodeChunk, CodebaseIndex


# ---------------------------------------------------------------------------
# Tokenizer
# ---------------------------------------------------------------------------

_CAMEL_RE = re.compile(r"(?<=[a-z])(?=[A-Z])")


def tokenize(text: str) -> list[str]:
    """Tokenize source code / natural-language text for BM25 scoring.

    Steps:
      1. Split camelCase / PascalCase identifiers.
      2. Lowercase everything.
      3. Keep only alphanumeric tokens of length >= 2.

    Returns:
        List of lowercase tokens.
    """
    # Split camelCase first so e.g. "gameState" -> "game State"
    text = _CAMEL_RE.sub(" ", text)
    # Split on any non-alphanumeric character
    raw_tokens = re.findall(r"[A-Za-z0-9]+", text)
    # Lowercase and filter short tokens
    return [t.lower() for t in raw_tokens if len(t) >= 2]


# ---------------------------------------------------------------------------
# BM25 Index
# ---------------------------------------------------------------------------

@dataclass
class BM25Index:
    """Pre-computed inverted index for BM25 scoring."""

    # Corpus-level stats
    doc_count: int = 0
    avg_doc_len: float = 0.0

    # Per-document token counts: doc_id -> Counter[token]
    doc_tf: list[Counter] = field(default_factory=list)

    # Per-document length (number of tokens)
    doc_len: list[int] = field(default_factory=list)

    # Inverse document frequency: token -> idf value
    idf: dict[str, float] = field(default_factory=dict)

    # Mapping from doc index to CodeChunk
    chunks: list[CodeChunk] = field(default_factory=list)


def build_bm25_index(index: CodebaseIndex) -> BM25Index:
    """Build a BM25 inverted index from a CodebaseIndex.

    Computes term frequencies per document, document lengths, and
    inverse document frequency (IDF) for every term in the corpus.

    Args:
        index: The CodebaseIndex containing code chunks.

    Returns:
        A fully initialised BM25Index ready for querying.
    """
    bm25 = BM25Index()
    bm25.chunks = list(index.chunks)
    bm25.doc_count = len(bm25.chunks)

    if bm25.doc_count == 0:
        return bm25

    # Document frequency: token -> number of docs containing token
    df: Counter = Counter()

    total_tokens = 0
    for chunk in bm25.chunks:
        # Build a richer text representation including symbols and file path
        text = f"{chunk.file_path} {' '.join(chunk.symbols)} {chunk.content}"
        tokens = tokenize(text)

        tf = Counter(tokens)
        bm25.doc_tf.append(tf)
        bm25.doc_len.append(len(tokens))
        total_tokens += len(tokens)

        # Update document frequency (each unique token counted once per doc)
        for token in tf:
            df[token] += 1

    bm25.avg_doc_len = total_tokens / bm25.doc_count if bm25.doc_count else 0.0

    # Compute IDF using the standard BM25 formula:
    #   idf(t) = ln( (N - df(t) + 0.5) / (df(t) + 0.5) + 1 )
    # The "+ 1" ensures IDF is always non-negative.
    for token, freq in df.items():
        bm25.idf[token] = math.log(
            (bm25.doc_count - freq + 0.5) / (freq + 0.5) + 1.0
        )

    return bm25


# ---------------------------------------------------------------------------
# BM25 Scoring
# ---------------------------------------------------------------------------

def bm25_score(
    query_tokens: list[str],
    doc_idx: int,
    bm25_index: BM25Index,
    k1: float = 1.5,
    b: float = 0.75,
) -> float:
    """Compute the BM25 relevance score of a single document for a query.

    Args:
        query_tokens: Pre-tokenized query terms.
        doc_idx: Index of the document in the BM25Index.
        bm25_index: The pre-built BM25 index.
        k1: Term-frequency saturation parameter (default 1.5).
        b: Length-normalisation parameter (default 0.75).

    Returns:
        BM25 score (float, higher = more relevant).
    """
    if bm25_index.doc_count == 0:
        return 0.0

    tf = bm25_index.doc_tf[doc_idx]
    dl = bm25_index.doc_len[doc_idx]
    avgdl = bm25_index.avg_doc_len

    score = 0.0
    for token in query_tokens:
        if token not in bm25_index.idf:
            continue

        term_freq = tf.get(token, 0)
        idf_value = bm25_index.idf[token]

        # Okapi BM25 formula
        numerator = term_freq * (k1 + 1.0)
        denominator = term_freq + k1 * (1.0 - b + b * (dl / avgdl)) if avgdl > 0 else term_freq + k1
        score += idf_value * (numerator / denominator) if denominator else 0.0

    return score


# ---------------------------------------------------------------------------
# BM25 Retrieval
# ---------------------------------------------------------------------------

@dataclass
class BM25Result:
    """A single BM25 retrieval result."""
    chunk: CodeChunk
    score: float
    method: str = "bm25"


def retrieve_bm25(
    bm25_index: BM25Index,
    query: str,
    top_k: int = 8,
    k1: float = 1.5,
    b: float = 0.75,
    file_filter: Optional[list[str]] = None,
) -> list[BM25Result]:
    """Retrieve the top-k most relevant code chunks using BM25.

    Args:
        bm25_index: The pre-built BM25 index.
        query: Natural language query string.
        top_k: Number of results to return.
        k1: BM25 term-frequency saturation parameter.
        b: BM25 length-normalisation parameter.
        file_filter: Optional list of file path substrings to restrict search.

    Returns:
        Sorted list of BM25Result objects (highest score first).
    """
    query_tokens = tokenize(query)
    if not query_tokens or bm25_index.doc_count == 0:
        return []

    scored: list[tuple[int, float]] = []
    for idx in range(bm25_index.doc_count):
        # Apply optional file filter
        if file_filter:
            chunk_path = bm25_index.chunks[idx].file_path
            if not any(f.endswith(chunk_path) for f in file_filter):
                continue

        s = bm25_score(query_tokens, idx, bm25_index, k1=k1, b=b)
        if s > 0:
            scored.append((idx, s))

    # Sort descending by score
    scored.sort(key=lambda x: x[1], reverse=True)

    results: list[BM25Result] = []
    for idx, s in scored[:top_k]:
        results.append(BM25Result(
            chunk=bm25_index.chunks[idx],
            score=s,
        ))

    return results
