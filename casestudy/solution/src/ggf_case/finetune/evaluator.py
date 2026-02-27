from pathlib import Path
from dataclasses import dataclass, field
from typing import Optional, Dict

from ..config import Settings
from ..eval.runner import run_evaluation, EvalSummary


@dataclass
class TaskResult:
    """Result of evaluating a model on a single task."""
    task_id: str
    passed: int
    failed: int
    total: int
    score: float
    error: Optional[str] = None


@dataclass
class ModelEvaluation:
    """Complete evaluation results for a model."""
    model_name: str
    total_score: float
    total_passed: int
    total: int
    per_task: Dict[str, TaskResult] = field(default_factory=dict)


@dataclass
class ComparisonReport:
    """Comparison between a base model and a fine-tuned model."""
    base_eval: ModelEvaluation
    finetuned_eval: ModelEvaluation
    score_improvement: float
    task_improvements: Dict[str, float] = field(default_factory=dict)


class ModelEvaluator:
    """Evaluates and compares different LLMs."""

    def __init__(self, settings: Settings, repo_root: Path, output_dir: Path):
        self.settings = settings
        self.repo_root = repo_root
        self.output_dir = output_dir

    def evaluate_model(self, model_name: str, task_filter: list[str] | None = None) -> ModelEvaluation:
        """Run evaluation on a specific model."""
        # Override model in settings for this run
        orig_model = self.settings.openai_model
        try:
            self.settings.openai_model = model_name
            summary: EvalSummary = run_evaluation(
                settings=self.settings,
                repo_root=self.repo_root,
                output_dir=self.output_dir,
                task_filter=task_filter
            )
            
            per_task = {}
            for res in summary.results:
                per_task[res.task_id] = TaskResult(
                    task_id=res.task_id,
                    passed=1 if res.success else 0,
                    failed=0 if res.success else 1,
                    total=1,
                    score=100.0 if res.success else 0.0,
                    error=res.error
                )
            
            return ModelEvaluation(
                model_name=model_name,
                total_score=summary.pass_rate,
                total_passed=summary.tasks_passed,
                total=summary.total_tasks,
                per_task=per_task
            )
        finally:
            self.settings.openai_model = orig_model

    def generate_comparison(
        self, base_model: str, finetuned_model: str, task_filter: list[str] | None = None
    ) -> ComparisonReport:
        """
        Evaluate both models and generate a comparison report.
        Includes a per_task breakdown of improvements.
        """
        base_res = self.evaluate_model(base_model, task_filter)
        ft_res = self.evaluate_model(finetuned_model, task_filter)

        task_imps = {}
        for tid in ft_res.per_task:
            if tid in base_res.per_task:
                task_imps[tid] = ft_res.per_task[tid].score - base_res.per_task[tid].score

        return ComparisonReport(
            base_eval=base_res,
            finetuned_eval=ft_res,
            score_improvement=ft_res.total_score - base_res.total_score,
            task_improvements=task_imps
        )
