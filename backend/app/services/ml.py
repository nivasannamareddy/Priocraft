from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import joblib
import numpy as np
import structlog
from prometheus_client import Histogram

from backend.app.core.settings import Settings
from backend.app.models.enums import JobType

logger = structlog.get_logger()
INFERENCE_LATENCY = Histogram("ml_inference_latency_seconds", "ML inference latency")

FEATURE_RANGES = {
    "estimated_duration": (0.01, 180.0),
    "priority_hint": (1.0, 5.0),
    "hour_of_day": (0.0, 23.0),
    "day_of_week": (0.0, 6.0),
    "historical_failure_rate_for_job_type": (0.0, 1.0),
    "queue_depth_at_submission": (0.0, 100000.0),
}
FAILURE_RATES = {
    JobType.ETL: 0.08,
    JobType.REPORT: 0.05,
    JobType.NOTIFICATION: 0.02,
    JobType.SYNC: 0.07,
    JobType.CLEANUP: 0.04,
}


@dataclass(frozen=True)
class ScoreResult:
    score: float
    confidence: float
    model_version: str


class MLScorer:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.model: object | None = None
        self.model_version = "fifo"

    def load(self) -> None:
        if not self.settings.ml_scoring_enabled:
            logger.info("ml_scoring_disabled")
            return
        path = Path(self.settings.model_path)
        if not path.exists():
            logger.warning("model_missing_using_deterministic_fallback", path=str(path))
            self.model_version = "fallback-linear"
            return
        artifact = joblib.load(path)
        self.model = artifact["model"]
        self.model_version = str(artifact["model_version"])

    def warm(self) -> None:
        now = datetime.now(timezone.utc)
        for _ in range(10):
            self.score(JobType.ETL, 1.0, 3, now, 0)

    def score(
        self,
        job_type: JobType,
        estimated_duration: float | None,
        priority_hint: int,
        submitted_at: datetime,
        queue_depth: int,
    ) -> ScoreResult:
        if not self.settings.ml_scoring_enabled:
            return ScoreResult(submitted_at.timestamp(), 1.0, "fifo")

        if estimated_duration is None:
            logger.warning("feature_missing_substituted", feature="estimated_duration", substitute=10.0)
            estimated_duration = 10.0

        features = self._features(job_type, estimated_duration, priority_hint, submitted_at, queue_depth)
        self._log_drift(features)
        start = time.perf_counter()
        with INFERENCE_LATENCY.time():
            if self.model is not None:
                prediction = float(self.model.predict([list(features.values())])[0])  # type: ignore[attr-defined]
                confidence = 0.85
            else:
                prediction = (
                    (5 - priority_hint) * 0.4
                    + min(estimated_duration / 60.0, 1.0) * 0.3
                    + features["historical_failure_rate_for_job_type"] * 0.3
                )
                confidence = 0.55
        logger.info(
            "ml_inference_complete",
            model_version=self.model_version,
            latency_ms=(time.perf_counter() - start) * 1000,
        )
        return ScoreResult(prediction, confidence, self.model_version)

    def _features(
        self,
        job_type: JobType,
        estimated_duration: float,
        priority_hint: int,
        submitted_at: datetime,
        queue_depth: int,
    ) -> dict[str, float]:
        if submitted_at.tzinfo is None:
            raise ValueError("submitted_at must be timezone aware")
        one_hot = {f"job_type_{item.value}": 1.0 if item == job_type else 0.0 for item in JobType}
        features = {
            **one_hot,
            "estimated_duration": float(estimated_duration),
            "priority_hint": float(priority_hint),
            "hour_of_day": float(submitted_at.hour),
            "day_of_week": float(submitted_at.weekday()),
            "historical_failure_rate_for_job_type": FAILURE_RATES[job_type],
            "queue_depth_at_submission": float(queue_depth),
        }
        for key, value in features.items():
            if np.isnan(value):
                logger.error("feature_validation_failed", feature=key, value=value)
                raise ValueError(f"feature {key} is NaN")
        return features

    def _log_drift(self, features: dict[str, float]) -> None:
        for key, (low, high) in FEATURE_RANGES.items():
            value = features[key]
            if value < low or value > high:
                logger.warning("feature_drift_detected", feature=key, value=value, min=low, max=high)
