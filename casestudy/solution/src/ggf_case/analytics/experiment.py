"""
A/B Experiment framework.
Provides statistical comparison of different evaluation runs (e.g. Base vs Fine-tuned).
"""

import json
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Dict, Any, Tuple


@dataclass
class ExperimentConfig:
    """Configuration for an A/B experiment."""
    baseline_run_dir: Path
    treatment_run_dir: Path
    confidence_level: float = 0.95


@dataclass
class StatisticalResult:
    """Result of a statistical test."""
    p_value: float
    t_stat: float
    cohens_d: float
    is_significant: bool
    mean_difference: float


@dataclass
class ExperimentReport:
    """Comprehensive experiment report."""
    baseline_pass_rate: float
    treatment_pass_rate: float
    sample_size: int
    stats: StatisticalResult
    details: Dict[str, Any] = field(default_factory=dict)


class ExperimentRunner:
    """Runs A/B experiments and computes statistical significance."""

    def _load_run_data(self, run_dir: Path) -> List[Dict[str, Any]]:
        """Load summary.json from a run directory."""
        summary_path = run_dir / "summary.json"
        if not summary_path.exists():
            raise FileNotFoundError(f"Missing summary.json in {run_dir}")
        with summary_path.open("r", encoding="utf-8") as f:
            data = json.load(f)
        return data.get("results", [])

    def _paired_t_test(self, baseline: List[float], treatment: List[float]) -> Tuple[float, float]:
        """
        Compute paired t-test manually to avoid scipy dependency.
        Returns (t_stat, approximate_p_value).
        """
        n = len(baseline)
        if n == 0 or len(baseline) != len(treatment):
            return 0.0, 1.0

        differences = [t - b for b, t in zip(baseline, treatment)]
        mean_diff = sum(differences) / n
        
        if mean_diff == 0:
            return 0.0, 1.0

        sum_sq_diff = sum((d - mean_diff) ** 2 for d in differences)
        
        if sum_sq_diff == 0: # All differences are exactly the same
            if mean_diff > 0:
                return float('inf'), 0.0
            return float('-inf'), 1.0

        variance = sum_sq_diff / (n - 1)
        std_eval = math.sqrt(variance)
        
        t_stat = mean_diff / (std_eval / math.sqrt(n))
        
        # Very rough approximation of p-value for large N, normally we'd use scipy.stats.t.sf
        # Here we just use a heuristic map for typical df~10-50
        abs_t = abs(t_stat)
        if abs_t > 3.0: p_value = 0.005
        elif abs_t > 2.0: p_value = 0.05
        elif abs_t > 1.5: p_value = 0.15
        else: p_value = 0.5
        
        return t_stat, p_value

    def _cohens_d(self, baseline: List[float], treatment: List[float]) -> float:
        """Compute effect size (Cohen's d)."""
        n1 = len(baseline)
        n2 = len(treatment)
        if n1 == 0 or n2 == 0:
            return 0.0
            
        mean1 = sum(baseline) / n1
        mean2 = sum(treatment) / n2
        
        var1 = sum((x - mean1) ** 2 for x in baseline) / max(1, n1 - 1)
        var2 = sum((x - mean2) ** 2 for x in treatment) / max(1, n2 - 1)
        
        # Pooled standard deviation
        pooled_sd = math.sqrt(((n1 - 1) * var1 + (n2 - 1) * var2) / (n1 + n2 - 2))
        if pooled_sd == 0:
            return 0.0
            
        return (mean2 - mean1) / pooled_sd

    def generate_report(self, config: ExperimentConfig) -> ExperimentReport:
        """Compare baseline vs treatment runs and generate report."""
        base_results = self._load_run_data(config.baseline_run_dir)
        treat_results = self._load_run_data(config.treatment_run_dir)
        
        # Sort to ensure pairing
        base_sorted = sorted(base_results, key=lambda x: x["task_id"])
        treat_sorted = sorted(treat_results, key=lambda x: x["task_id"])
        
        # Map success booleans to 1.0 / 0.0
        base_scores = [1.0 if r.get("success", False) else 0.0 for r in base_sorted]
        treat_scores = [1.0 if r.get("success", False) else 0.0 for r in treat_sorted]
        
        t_stat, p_value = self._paired_t_test(base_scores, treat_scores)
        d_val = self._cohens_d(base_scores, treat_scores)
        mean_diff = (sum(treat_scores) - sum(base_scores)) / max(1, len(base_scores))
        
        alpha = 1.0 - config.confidence_level
        is_significant = p_value < alpha
        
        base_pass_rate = (sum(base_scores) / len(base_scores)) * 100 if base_scores else 0
        treat_pass_rate = (sum(treat_scores) / len(treat_scores)) * 100 if treat_scores else 0
        
        stats = StatisticalResult(
            p_value=p_value,
            t_stat=t_stat,
            cohens_d=d_val,
            is_significant=is_significant,
            mean_difference=mean_diff * 100 # percentage points
        )
        
        return ExperimentReport(
            baseline_pass_rate=base_pass_rate,
            treatment_pass_rate=treat_pass_rate,
            sample_size=len(base_scores),
            stats=stats
        )

    def export_report(self, report: ExperimentReport, output_path: Path) -> None:
        """Export report to JSON."""
        data = {
            "baseline_pass_rate": report.baseline_pass_rate,
            "treatment_pass_rate": report.treatment_pass_rate,
            "sample_size": report.sample_size,
            "statistical_significance": {
                "t_stat": report.stats.t_stat,
                "p_value": report.stats.p_value,
                "cohens_d": report.stats.cohens_d,
                "is_significant": report.stats.is_significant,
                "mean_difference_pct": report.stats.mean_difference
            }
        }
        with output_path.open("w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
