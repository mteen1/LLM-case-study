"""
Data curation for fine-tuning.
Handles loading, validating, splitting, and formatting training examples.
"""

import json
import random
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional


@dataclass
class TrainValSplit:
    """Result of a train/validation split."""
    train: list[dict[str, Any]]
    val: list[dict[str, Any]]
    train_size: int
    val_size: int


@dataclass
class ValidationReport:
    """Report on training data quality."""
    total_examples: int
    valid_examples: int
    invalid_examples: int
    avg_input_tokens: float
    avg_output_tokens: float
    task_distribution: dict[str, int]
    quality_distribution: dict[str, int]


class DataCurator:
    """Curates and formats training data for LLM fine-tuning."""

    def load_examples(self, path: Path) -> list[dict[str, Any]]:
        """
        Load examples from a JSONL file.

        Args:
            path: Path to the .jsonl file.

        Returns:
            List of example dicts.
        """
        if not path.exists():
            return []

        examples = []
        with path.open("r", encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    examples.append(json.loads(line))
        return examples

    def validate_examples(self, examples: list[dict[str, Any]]) -> ValidationReport:
        """
        Analyze the quality and distribution of examples.

        Args:
            examples: List of example dicts.

        Returns:
            ValidationReport with statistics.
        """
        total = len(examples)
        valid = 0
        tasks: dict[str, int] = {}
        qualities: dict[str, int] = {}
        input_tokens = 0
        output_tokens = 0

        for ex in examples:
            # Check mandatory fields
            if all(k in ex for k in ("task_id", "input_prompt", "expected_output")):
                valid += 1

            # Track distribution
            t_id = ex.get("task_id", "unknown")
            tasks[t_id] = tasks.get(t_id, 0) + 1

            # Track quality
            quality = ex.get("metadata", {}).get("quality", "unknown")
            qualities[quality] = qualities.get(quality, 0) + 1

            # Simple token estimation (approx 4 chars/token)
            input_tokens += len(ex.get("input_prompt", "")) // 4
            output_tokens += len(ex.get("expected_output", "")) // 4

        return ValidationReport(
            total_examples=total,
            valid_examples=valid,
            invalid_examples=total - valid,
            avg_input_tokens=input_tokens / total if total > 0 else 0,
            avg_output_tokens=output_tokens / total if total > 0 else 0,
            task_distribution=tasks,
            quality_distribution=qualities,
        )

    def split_train_val(
        self,
        examples: list[dict[str, Any]],
        train_ratio: float = 0.8,
        stratify_by_task: bool = True,
        seed: int = 42,
    ) -> TrainValSplit:
        """
        Split examples into training and validation sets.

        Args:
            examples: List of examples to split.
            train_ratio: Fraction to use for training.
            stratify_by_task: If True, ensure each task is represented in both sets.
            seed: Random seed for reproducibility.

        Returns:
            TrainValSplit object.
        """
        random.seed(seed)

        if not stratify_by_task:
            shuffled = list(examples)
            random.shuffle(shuffled)
            split_idx = int(len(shuffled) * train_ratio)
            train = shuffled[:split_idx]
            val = shuffled[split_idx:]
        else:
            # Group by task
            by_task: dict[str, list[dict[str, Any]]] = {}
            for ex in examples:
                t_id = ex.get("task_id", "unknown")
                if t_id not in by_task:
                    by_task[t_id] = []
                by_task[t_id].append(ex)

            train = []
            val = []
            for task_examples in by_task.values():
                random.shuffle(task_examples)
                split_idx = int(len(task_examples) * train_ratio)
                # Ensure at least one in each if possible
                if split_idx == 0 and len(task_examples) > 0:
                    split_idx = 1
                elif split_idx == len(task_examples) and len(task_examples) > 1:
                    split_idx = len(task_examples) - 1

                train.extend(task_examples[:split_idx])
                val.extend(task_examples[split_idx:])

        return TrainValSplit(
            train=train,
            val=val,
            train_size=len(train),
            val_size=len(val),
        )

    def format_for_openai(
        self,
        examples: list[dict[str, Any]],
        system_prompt: str = "You are an expert TypeScript developer generating minimal patches.",
        include_quality: Optional[str] = "gold",
    ) -> list[dict[str, Any]]:
        """
        Format examples into OpenAI Chat format: {"messages": [...]}.

        Args:
            examples: List of example dicts.
            system_prompt: System prompt to use for all examples.
            include_quality: If set, only include examples with this quality label.

        Returns:
            List of formatted dicts.
        """
        formatted = []
        for ex in examples:
            # Filter by quality if requested
            if include_quality and ex.get("metadata", {}).get("quality") != include_quality:
                continue

            formatted.append({
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": ex["input_prompt"]},
                    {"role": "assistant", "content": ex["expected_output"]},
                ]
            })
        return formatted

    def export_jsonl(self, data: list[dict[str, Any]], output_path: Path) -> None:
        """Write list of dicts to a JSONL file."""
        with output_path.open("w", encoding="utf-8") as f:
            for item in data:
                f.write(json.dumps(item) + "\n")
