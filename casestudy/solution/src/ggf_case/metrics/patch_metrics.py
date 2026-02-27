"""
Patch quality metrics for evaluating generated unified diffs.

Provides:
- exact_match(): Strict string match between generated and gold patch.
- hunk_match_rate(): Fraction of gold hunks reproduced in generated diff.
- patch_score(): Composite quality score combining both metrics.
"""

from __future__ import annotations

import re


# ---------------------------------------------------------------------------
# Hunk Parsing Helpers
# ---------------------------------------------------------------------------

def _parse_hunks(diff_text: str) -> list[str]:
    """
    Split a unified diff into individual hunk blocks.

    Each hunk starts with a @@ header and includes all subsequent +/-/space
    lines until the next @@ or file header.

    Args:
        diff_text: Raw unified diff text.

    Returns:
        List of hunk strings (each starts with the @@ line).
    """
    hunk_pattern = re.compile(r"(@@[^\n]*\n)", re.MULTILINE)
    parts = hunk_pattern.split(diff_text)

    hunks: list[str] = []
    i = 0
    while i < len(parts):
        if parts[i].startswith("@@"):
            # Combine header with body
            body = parts[i + 1] if i + 1 < len(parts) else ""
            hunks.append(parts[i] + body)
            i += 2
        else:
            i += 1

    return hunks


def _normalise_hunk(hunk: str) -> str:
    """
    Normalise a hunk for comparison: strip trailing whitespace per line,
    collapse the line-count annotations in the @@ header (they may differ
    between a gold patch and a generated one for valid reasons).
    """
    # Replace @@ -X,Y +A,B @@ with @@ -X +A @@ (ignore counts)
    normalised = re.sub(
        r"@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@",
        r"@@ -\1 +\2 @@",
        hunk,
    )
    lines = [line.rstrip() for line in normalised.splitlines()]
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Public Metrics
# ---------------------------------------------------------------------------

def exact_match(generated: str, gold: str) -> bool:
    """
    Return True if the generated diff is an exact match of the gold diff
    after stripping leading/trailing whitespace from the whole strings.

    Args:
        generated: The diff produced by the LLM.
        gold: The reference/gold unified diff.

    Returns:
        True if identical (ignoring outer whitespace), False otherwise.
    """
    return generated.strip() == gold.strip()


def hunk_match_rate(generated: str, gold: str) -> float:
    """
    Compute the fraction of gold hunks that appear in the generated diff.

    Matching is normalised (line-count annotations in @@ headers are ignored,
    trailing whitespace is stripped) to avoid spurious mismatches.

    Args:
        generated: The diff produced by the LLM.
        gold: The reference/gold unified diff.

    Returns:
        A float in [0.0, 1.0] — 1.0 means all gold hunks are reproduced.
        Returns 1.0 if the gold diff has no hunks (nothing to match).
    """
    gold_hunks = _parse_hunks(gold)
    if not gold_hunks:
        return 1.0  # vacuously correct

    generated_hunks = _parse_hunks(generated)
    generated_normed = {_normalise_hunk(h) for h in generated_hunks}

    matched = sum(
        1 for h in gold_hunks if _normalise_hunk(h) in generated_normed
    )
    return matched / len(gold_hunks)


def patch_score(
    generated: str,
    gold: str,
    exact_weight: float = 0.4,
    hunk_weight: float = 0.6,
) -> float:
    """
    Composite patch quality score as a weighted combination of
    exact_match and hunk_match_rate.

    Args:
        generated: The diff produced by the LLM.
        gold: The reference/gold unified diff.
        exact_weight: Weight for the exact-match component.
        hunk_weight: Weight for the hunk-match-rate component.

    Returns:
        A float in [0.0, 1.0].
    """
    em = 1.0 if exact_match(generated, gold) else 0.0
    hmr = hunk_match_rate(generated, gold)
    return exact_weight * em + hunk_weight * hmr
