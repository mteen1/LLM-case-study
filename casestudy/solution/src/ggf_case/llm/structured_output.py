"""
Structured output handling for LLM patch generation.

Provides:
- Pydantic models for enforcing JSON schema on LLM responses
- Chain-of-thought (CoT) prompt templates for patch and analysis tasks
- JSON extraction utilities that handle code blocks and brace-matching fallback
- Builder functions to assemble CoT prompts and JSON-mode prompts
"""

from __future__ import annotations

import json
import re
from typing import Any, Optional

from pydantic import BaseModel, Field, field_validator


# ---------------------------------------------------------------------------
# Pydantic Models
# ---------------------------------------------------------------------------

class PatchAnalysis(BaseModel):
    """Chain-of-thought reasoning component produced before generating a patch."""

    reasoning: str = Field(
        description="Step-by-step reasoning about what needs to change and why."
    )
    affected_files: list[str] = Field(
        default_factory=list,
        description="List of file paths that must be modified.",
    )
    risk_assessment: str = Field(
        default="low",
        description="Risk level: low | medium | high.",
    )
    approach: str = Field(
        description="Brief description of the patching approach (minimal-change strategy).",
    )

    @field_validator("risk_assessment")
    @classmethod
    def validate_risk(cls, v: str) -> str:
        allowed = {"low", "medium", "high"}
        if v.lower() not in allowed:
            raise ValueError(f"risk_assessment must be one of {allowed}, got '{v}'")
        return v.lower()


class PatchResponse(BaseModel):
    """Complete structured response containing CoT analysis and the unified diff."""

    analysis: PatchAnalysis = Field(
        description="Chain-of-thought analysis performed before generating the diff."
    )
    diff: str = Field(
        description="Valid unified diff in --- a/ +++ b/ format.",
    )
    confidence: float = Field(
        default=0.8,
        ge=0.0,
        le=1.0,
        description="Confidence score between 0.0 and 1.0.",
    )
    notes: Optional[str] = Field(
        default=None,
        description="Optional notes about edge cases or caveats.",
    )

    @field_validator("diff")
    @classmethod
    def validate_diff(cls, v: str) -> str:
        """Ensure the diff field looks like a real unified diff."""
        stripped = v.strip()
        if not stripped:
            raise ValueError("diff must not be empty")
        # Must contain at least one hunk marker or file header
        has_hunk = "@@" in stripped
        has_header = "--- " in stripped or "+++ " in stripped
        if not (has_hunk or has_header):
            raise ValueError(
                "diff does not appear to be a valid unified diff "
                "(missing --- / +++ headers or @@ hunk markers)"
            )
        return stripped


class AnalysisResponse(BaseModel):
    """Structured response for code analysis tasks (without a diff)."""

    summary: str = Field(description="High-level summary of the analysis.")
    findings: list[str] = Field(
        default_factory=list,
        description="Detailed list of findings or observations.",
    )
    recommendations: list[str] = Field(
        default_factory=list,
        description="Actionable recommendations based on the analysis.",
    )
    severity: str = Field(
        default="info",
        description="Severity level: info | warning | error.",
    )


# ---------------------------------------------------------------------------
# Chain-of-Thought Templates
# ---------------------------------------------------------------------------

COT_PATCH_TEMPLATE = """\
Think step-by-step before writing the patch:

Step 1 — Understand the request:
  Carefully read the TASK and USER REQUEST. Identify the exact behaviour change required.

Step 2 — Locate the code:
  From the RELEVANT CODE CONTEXT (which contains numbered lines in `LINE_NUM | CONTENT` format),
  pinpoint the precise line numbers that need to change.
  Use these exact line numbers for your diff hunk headers (`@@ -start,count +start,count @@`).

Step 3 — Plan a minimal patch:
  Identify the smallest possible change (minimal hunks) that satisfies all ACCEPTANCE CRITERIA.
  Avoid refactoring unrelated code. Prefer modifying existing logic over rewriting it.

Step 4 — Guard check mental model:
  Validate your plan: does it touch ≤ 6 files and ≤ 250 changed lines?
  If not, trim scope aggressively.

Step 5 — Write the Unified Diff:
  CRITICAL: You must write a strictly valid unified diff.
  - Start with `--- a/file/path` and `+++ b/file/path` headers.
  - Follow with `@@ -start,count +start,count @@` hunk headers using the LINE_NUMs from context.
  - Unchanged context lines MUST start with a single space.
  - Added lines MUST start with `+`.
  - Removed lines MUST start with `-`.
  - DO NOT skip or abbreviate context lines. Provide exactly the context needed.
  - Empty context lines MUST start with a single space, not be completely empty.
  - REMOVE the `LNN: ` prefix when writing the diff — the diff must contain only raw code.
  - The first line after `@@` MUST be the exact line at the start_line you specified.
  - CRITICAL: Leading whitespace (spaces/tabs) MUST match the context exactly. If the code is indented with 2 spaces, your context lines and modified lines must also use 2 spaces.

Example of a correct hunk (adding a function after line 13):
```diff
@@ -11,3 +11,6 @@
 export function isPaused(state: GameState): boolean {
   return state.paused;
 }
+export function togglePause(state: GameState): GameState {
+  return { ...state, paused: !state.paused };
+}
```

Step 6 — Output:
  Return a JSON object that exactly matches this schema:
  {{
    "analysis": {{
      "reasoning": "<your step-by-step reasoning as a string>",
      "affected_files": ["<file1>", "<file2>"],
      "risk_assessment": "low | medium | high",
      "approach": "<one-line description of your minimal-change approach>"
    }},
    "diff": "<raw unified diff starting with --- a/ ...>",
    "confidence": 0.0-1.0,
    "notes": "<optional caveats or null>"
  }}

Do NOT wrap the JSON in markdown code blocks. Output raw JSON only.
"""

COT_ANALYSIS_TEMPLATE = """\
Think step-by-step before writing your analysis:

Step 1 — Read the code carefully:
  Review all provided code snippets (semantic units — full functions/classes) in the context.

Step 2 — Identify issues or patterns:
  Look for bugs, anti-patterns, performance problems, or areas that don't meet the stated goal.

Step 3 — Prioritize findings:
  Rank your findings by severity (error > warning > info). Focus on actionable issues.

Step 4 — Formulate recommendations:
  For each finding, provide a concrete, minimal recommendation. Prefer targeted fixes.

Step 5 — Output:
  Return a JSON object that exactly matches this schema:
  {{
    "summary": "<brief overall summary>",
    "findings": ["<finding 1>", "<finding 2>"],
    "recommendations": ["<rec 1>", "<rec 2>"],
    "severity": "info | warning | error"
  }}

Do NOT wrap the JSON in markdown code blocks. Output raw JSON only.
"""


# ---------------------------------------------------------------------------
# JSON Extraction Utilities
# ---------------------------------------------------------------------------

def extract_json_from_response(response: str) -> Optional[dict[str, Any]]:
    """
    Extract a JSON object from an LLM response.

    Strategy (in order of priority):
    1. Code block extraction — strip ```json ... ``` or ``` ... ``` wrappers.
    2. Brace-matching extraction — scan for the first top-level { ... } block
       by tracking brace depth = 0 transitions.
    3. Whole-response parse — try parsing the entire stripped response.

    Args:
        response: Raw string returned by the LLM.

    Returns:
        Parsed dict, or None if all strategies fail.
    """
    text = response.strip()

    # --- Strategy 1: code block extraction (```json or plain ```) ---
    code_block_pattern = re.compile(
        r"```(?:json)?\s*\n?(.*?)\n?```",
        re.DOTALL | re.IGNORECASE,
    )
    for match in code_block_pattern.finditer(text):
        candidate = match.group(1).strip()
        parsed = _try_parse_json(candidate)
        if parsed is not None:
            return parsed

    # --- Strategy 2: brace-matching on the raw text ---
    brace_extracted = _extract_by_brace_depth(text)
    if brace_extracted is not None:
        parsed = _try_parse_json(brace_extracted)
        if parsed is not None:
            return parsed

    # --- Strategy 3: whole response ---
    return _try_parse_json(text)


def _extract_by_brace_depth(text: str) -> Optional[str]:
    """
    Scan through text and return the first balanced { ... } block
    by tracking brace depth.  depth = 0 → we found a complete JSON object.
    """
    start = None
    depth = 0
    in_string = False
    escape_next = False

    for i, ch in enumerate(text):
        if escape_next:
            escape_next = False
            continue
        if ch == "\\" and in_string:
            escape_next = True
            continue
        if ch == '"':
            in_string = not in_string
        if in_string:
            continue

        if ch == "{":
            if depth == 0:
                start = i
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0 and start is not None:
                return text[start : i + 1]

    return None


def _try_parse_json(text: str) -> Optional[dict[str, Any]]:
    """Attempt to JSON-parse `text`; return None on failure."""
    try:
        result = json.loads(text)
        if isinstance(result, dict):
            return result
    except (json.JSONDecodeError, ValueError):
        pass
    return None


def parse_structured_response(
    response: str,
    model_class: type[BaseModel] = PatchResponse,
) -> Optional[BaseModel]:
    """
    Parse a raw LLM response string into a Pydantic model.

    Calls extract_json_from_response() first; then validates the resulting
    dict against the given Pydantic model.  Returns None on any failure so
    callers can implement graceful fallback.

    Args:
        response: Raw LLM response text.
        model_class: Pydantic BaseModel subclass to validate against.

    Returns:
        An instance of model_class, or None if parsing / validation fails.
    """
    data = extract_json_from_response(response)
    if data is None:
        return None
    try:
        return model_class.model_validate(data)
    except Exception:
        return None


# ---------------------------------------------------------------------------
# Builder Functions
# ---------------------------------------------------------------------------

def build_json_mode_prompt(schema: dict[str, Any]) -> str:
    """
    Build an instruction string that embeds a JSON schema into the prompt
    to request strict JSON-mode output from models that support it.

    Args:
        schema: A JSON Schema dict (e.g. from model.model_json_schema()).

    Returns:
        Formatted instruction string to append to a system or user prompt.
    """
    schema_str = json.dumps(schema, indent=2)
    return (
        f"\n\nYou MUST respond with a single valid JSON object that conforms to "
        f"the following JSON Schema. Do not include any explanation, markdown, or "
        f"extra text outside the JSON object.\n\nSchema:\n{schema_str}\n"
    )


def build_cot_patch_prompt(
    task_title: str,
    user_request: str,
    acceptance_criteria: list[str],
    suggested_files: list[str],
    code_context: str,
    include_schema: bool = True,
) -> list[dict[str, str]]:
    """
    Build a full chain-of-thought patch prompt message list.

    Embeds the COT_PATCH_TEMPLATE into the system prompt and fills in
    task-specific details as the user message.

    Args:
        task_title: Short title of the patching task.
        user_request: Full description of what needs to change.
        acceptance_criteria: List of criteria the patch must satisfy.
        suggested_files: File paths likely to need modification.
        code_context: Retrieved code snippets (semantic units).
        include_schema: If True, append JSON schema to system prompt.

    Returns:
        List of message dicts suitable for chat completion.
    """
    system_parts = [COT_PATCH_TEMPLATE]
    if include_schema:
        schema = PatchResponse.model_json_schema()
        system_parts.append(build_json_mode_prompt(schema))

    system_content = "\n".join(system_parts)

    criteria_text = "\n".join(f"  - {c}" for c in acceptance_criteria)
    files_text = "\n".join(f"  - {f}" for f in suggested_files)

    user_content = f"""\
TASK: {task_title}

USER REQUEST:
{user_request}

ACCEPTANCE CRITERIA:
{criteria_text}

SUGGESTED FILES TO MODIFY:
{files_text}

RELEVANT CODE CONTEXT (semantic units — functions and classes retrieved by RAG):
{code_context}
"""

    return [
        {"role": "system", "content": system_content},
        {"role": "user", "content": user_content},
    ]


def build_cot_analysis_prompt(
    code_context: str,
    analysis_goal: str,
    include_schema: bool = True,
) -> list[dict[str, str]]:
    """
    Build a full chain-of-thought analysis prompt message list.

    Embeds the COT_ANALYSIS_TEMPLATE into the system prompt and fills in
    code context and analysis goal as the user message.

    Args:
        code_context: Code snippets to analyse (semantic units from RAG).
        analysis_goal: What the analysis should focus on.
        include_schema: If True, append JSON schema to system prompt.

    Returns:
        List of message dicts suitable for chat completion.
    """
    system_parts = [COT_ANALYSIS_TEMPLATE]
    if include_schema:
        schema = AnalysisResponse.model_json_schema()
        system_parts.append(build_json_mode_prompt(schema))

    system_content = "\n".join(system_parts)

    user_content = f"""\
ANALYSIS GOAL:
{analysis_goal}

CODE CONTEXT (semantic units — full functions/classes from the codebase):
{code_context}
"""

    return [
        {"role": "system", "content": system_content},
        {"role": "user", "content": user_content},
    ]
