from __future__ import annotations

from datetime import datetime, timezone

from backend.app.core.settings import Settings
from backend.app.models.enums import JobType
from backend.app.services.ml import MLScorer


def test_fifo_score_uses_submission_timestamp_when_ml_disabled() -> None:
    settings = Settings(ml_scoring_enabled=False, jwt_secret="x" * 16)
    scorer = MLScorer(settings)
    submitted_at = datetime(2026, 1, 1, tzinfo=timezone.utc)

    result = scorer.score(JobType.ETL, 2.0, 3, submitted_at, 0)

    assert result.model_version == "fifo"
    assert result.score == submitted_at.timestamp()


def test_fallback_score_includes_model_metadata() -> None:
    settings = Settings(model_path="/does/not/exist.joblib", jwt_secret="x" * 16)
    scorer = MLScorer(settings)
    scorer.load()

    result = scorer.score(JobType.REPORT, 10.0, 1, datetime.now(timezone.utc), 12)

    assert result.model_version == "fallback-linear"
    assert result.confidence == 0.55
    assert result.score > 0
