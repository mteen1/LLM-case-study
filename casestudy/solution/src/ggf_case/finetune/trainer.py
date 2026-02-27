import httpx
import time
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional, List, Dict, Any

from ..config import Settings


@dataclass
class FineTuneConfig:
    """
    Configuration for a fine-tuning job.
    Includes standard hyperparameters for controlling the training process.
    """
    model: str
    suffix: str = "ggf-case"
    
    # Hyperparameters
    n_epochs: int = 3  # Number of training epochs
    batch_size: int = 1  # Batch size for training
    learning_rate_multiplier: float = 1.0  # Learning rate multiplier relative to base


@dataclass
class JobStatus:
    """Status of a submitted fine-tuning job."""
    job_id: str
    status: str
    model: str
    fine_tuned_model: Optional[str] = None
    error: Optional[str] = None
    created_at: int = 0


class FineTuneTrainer:
    """
    Trainer for orchestrating fine-tuning via an OpenAI-compatible API.
    Used for calling /v1/files and /v1/fine_tuning/jobs endpoints.
    """

    def __init__(self, settings: Settings):
        self.settings = settings
        self.base_url = settings.openai_base_url.rstrip("/")
        self.headers = {
            "Authorization": f"Bearer {settings.openai_api_key}",
            "Content-Type": "application/json"
        }

    def upload_training_file(self, file_path: Path) -> str:
        """
        Upload a JSONL training file to the API (/v1/files).
        """
        if not file_path.exists():
            raise FileNotFoundError(f"Training file not found: {file_path}")
        
        url = f"{self.base_url}/files"
        # files endpoint uses multipart/form-data
        files = {
            "file": (file_path.name, open(file_path, "rb"), "application/jsonl"),
            "purpose": (None, "fine-tune")
        }
        
        # We need to remove Content-Type from headers as httpx will set it for multipart
        headers = self.headers.copy()
        headers.pop("Content-Type", None)

        with httpx.Client(timeout=60) as client:
            response = client.post(url, files=files, headers=headers)
            response.raise_for_status()
            data = response.json()
            return data["id"]

    def create_job(self, training_file_id: str, config: FineTuneConfig) -> JobStatus:
        """
        Create a new fine-tuning job (/v1/fine_tuning/jobs).
        """
        url = f"{self.base_url}/fine_tuning/jobs"
        payload = {
            "training_file": training_file_id,
            "model": config.model,
            "hyperparameters": {
                "n_epochs": config.n_epochs,
                "batch_size": config.batch_size,
                "learning_rate_multiplier": config.learning_rate_multiplier,
            },
            "suffix": config.suffix
        }

        with httpx.Client(timeout=30) as client:
            response = client.post(url, json=payload, headers=self.headers)
            response.raise_for_status()
            data = response.json()
            
            return JobStatus(
                job_id=data["id"],
                status=data["status"],
                model=data["model"],
                created_at=data.get("created_at", 0)
            )

    def get_job_status(self, job_id: str) -> JobStatus:
        """
        Get the current status of a fine-tuning job (/v1/fine_tuning/jobs/{job_id}).
        """
        url = f"{self.base_url}/fine_tuning/jobs/{job_id}"

        with httpx.Client(timeout=30) as client:
            response = client.get(url, headers=self.headers)
            response.raise_for_status()
            data = response.json()
            
            return JobStatus(
                job_id=data["id"],
                status=data["status"],
                model=data["model"],
                fine_tuned_model=data.get("fine_tuned_model"),
                error=data.get("error", {}).get("message") if data.get("error") else None,
                created_at=data.get("created_at", 0)
            )

    def list_jobs(self, limit: int = 10) -> List[JobStatus]:
        """
        List all recent fine-tuning jobs.
        """
        url = f"{self.base_url}/fine_tuning/jobs"
        params = {"limit": limit}

        with httpx.Client(timeout=30) as client:
            response = client.get(url, params=params, headers=self.headers)
            response.raise_for_status()
            data = response.json()
            
            return [
                JobStatus(
                    job_id=j["id"],
                    status=j["status"],
                    model=j["model"],
                    fine_tuned_model=j.get("fine_tuned_model"),
                    created_at=j.get("created_at", 0)
                ) for j in data.get("data", [])
            ]
