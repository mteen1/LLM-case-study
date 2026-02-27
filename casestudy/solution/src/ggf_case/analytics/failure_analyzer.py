"""
Failure anaylsis and root cause attribution.
"""

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Dict, Any


@dataclass
class FailureCategory:
    """Categories of evaluation failures."""
    RETRIEVAL_MISS = "RETRIEVAL_MISS"
    GENERATION_ERROR = "GENERATION_ERROR"
    APPLY_FAILURE = "APPLY_FAILURE"
    CHECK_FAILURE = "CHECK_FAILURE"


@dataclass
class FailureReport:
    """Comprehensive failure analysis report."""
    total_failures: int
    categorized_counts: Dict[str, int]
    root_cause_patterns: List[str]
    recommendations: List[str]
    correlation_retrieval_success: float


class FailureAnalyzer:
    """Analyzes failed tasks to identify patterns and root causes."""

    def classify_failure(self, task_result: Dict[str, Any]) -> str:
        """Categorize a failed task based on its execution state."""
        # task_result is a dict serialization of TaskResult
        
        # If retrieval count is 0 (or very low based on some threshold), it's a retrieval miss
        if task_result.get("retrieval_count", 0) == 0:
            return FailureCategory.RETRIEVAL_MISS
            
        # If patch wasn't generated or diff guard failed
        if not task_result.get("patch_generated", False) or not task_result.get("guard_passed", False):
            return FailureCategory.GENERATION_ERROR
            
        # If patch failed to apply to the codebase
        if not task_result.get("patch_applied", False):
            return FailureCategory.APPLY_FAILURE
            
        # If it applied but the final acceptance check/build failed
        if not task_result.get("check_passed", False):
            return FailureCategory.CHECK_FAILURE
            
        return "UNKNOWN"

    def _identify_patterns(self, failures: List[Dict[str, Any]]) -> List[str]:
        """Identify common failure patterns."""
        patterns = []
        apply_errors = [f for f in failures if self.classify_failure(f) == FailureCategory.APPLY_FAILURE]
        check_errors = [f for f in failures if self.classify_failure(f) == FailureCategory.CHECK_FAILURE]
        gen_errors = [f for f in failures if self.classify_failure(f) == FailureCategory.GENERATION_ERROR]

        if len(apply_errors) > len(failures) * 0.3:
            patterns.append("High rate of apply failures: LLM is likely generating poorly formatted diffs or hallucinates line numbers.")
        
        if len(check_errors) > len(failures) * 0.3:
            patterns.append("High rate of check failures: LLM understands syntax but fails logical acceptance criteria.")
            
        if len(gen_errors) > len(failures) * 0.3:
            patterns.append("High generation error rate: LLM is consistently violating DIFF_GUARD bounds (>250 lines).")

        return patterns

    def _generate_recommendations(self, patterns: List[str]) -> List[str]:
        """Generate actionable recommendations based on patterns."""
        recs = []
        for p in patterns:
            if "apply failures" in p:
                recs.append("Recommendation: Enhance prompt with stricter Unified Diff examples or switch to unified diff AST.")
            if "check failures" in p:
                recs.append("Recommendation: Provide test cases in the prompt or use Chain-of-Thought for logical step planning.")
            if "generation error" in p:
                recs.append("Recommendation: Enforce strict brevity constraints in the system prompt.")
        
        if not recs:
            recs.append("Recommendation: No systemic blockers identified. Continue building diverse examples.")
            
        return recs

    def analyze_results(self, results: List[Dict[str, Any]]) -> FailureReport:
        """Analyze a list of task results and produce a failure report."""
        failures = [r for r in results if not r.get("success", False)]
        
        counts = {
            FailureCategory.RETRIEVAL_MISS: 0,
            FailureCategory.GENERATION_ERROR: 0,
            FailureCategory.APPLY_FAILURE: 0,
            FailureCategory.CHECK_FAILURE: 0,
            "UNKNOWN": 0
        }
        
        # Calculate correlation between retrieval quality (top_k count) and success
        successes_with_retrieval = sum(1 for r in results if r.get("success", False) and r.get("retrieval_count", 0) > 0)
        total_with_retrieval = sum(1 for r in results if r.get("retrieval_count", 0) > 0)
        corr = (successes_with_retrieval / total_with_retrieval) if total_with_retrieval > 0 else 0.0

        for f in failures:
            cat = self.classify_failure(f)
            counts[cat] += 1

        patterns = self._identify_patterns(failures)
        recs = self._generate_recommendations(patterns)

        return FailureReport(
            total_failures=len(failures),
            categorized_counts=counts,
            root_cause_patterns=patterns,
            recommendations=recs,
            correlation_retrieval_success=corr
        )

    def print_report(self, report: FailureReport) -> None:
        """Print the report to stdout."""
        print(f"Total Failures: {report.total_failures}")
        print("Breakdown:")
        for cat, count in report.categorized_counts.items():
            print(f"  {cat}: {count}")
        print(f"Correlation (Retrieval vs Success): {report.correlation_retrieval_success:.2f}")
        print("Root Cause Patterns:")
        for p in report.root_cause_patterns:
            print(f"  - {p}")
        print("Recommendations:")
        for r in report.recommendations:
            print(f"  - {r}")

    def export_report(self, report: FailureReport, output_path: Path) -> None:
        """Export the report to a JSON file."""
        data = {
            "total_failures": report.total_failures,
            "categorized_counts": report.categorized_counts,
            "root_cause_patterns": report.root_cause_patterns,
            "recommendations": report.recommendations,
            "correlation_retrieval_success": report.correlation_retrieval_success
        }
        with output_path.open("w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
