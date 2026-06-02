from __future__ import annotations

import os
import subprocess
from datetime import datetime, timezone
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sklearn.metrics import mean_absolute_error, r2_score
from sklearn.model_selection import GridSearchCV, train_test_split
from xgboost import XGBRegressor

JOB_TYPES = ["ETL", "REPORT", "NOTIFICATION", "SYNC", "CLEANUP"]
RANDOM_STATE = 42


def git_short_sha() -> str:
    try:
        return subprocess.check_output(["git", "rev-parse", "--short", "HEAD"], text=True).strip()
    except Exception:
        return "nogit"


def generate_samples(n: int = 50_000) -> tuple[pd.DataFrame, pd.Series]:
    rng = np.random.default_rng(RANDOM_STATE)
    job_types = rng.choice(JOB_TYPES, size=n, p=[0.25, 0.2, 0.2, 0.2, 0.15])
    estimated_duration = rng.lognormal(mean=2.0, sigma=0.8, size=n).clip(0.1, 180)
    priority_hint = rng.integers(1, 6, size=n)
    hour = rng.integers(0, 24, size=n)
    day = rng.integers(0, 7, size=n)
    failure_rate_map = {"ETL": 0.08, "REPORT": 0.05, "NOTIFICATION": 0.02, "SYNC": 0.07, "CLEANUP": 0.04}
    failure_rate = np.array([failure_rate_map[item] for item in job_types])
    queue_depth = rng.poisson(lam=150, size=n)
    normalized_duration = estimated_duration / estimated_duration.max()
    label = (5 - priority_hint) * 0.4 + normalized_duration * 0.3 + failure_rate * 0.3
    data = pd.DataFrame(
        {
            "estimated_duration": estimated_duration,
            "priority_hint": priority_hint,
            "hour_of_day": hour,
            "day_of_week": day,
            "historical_failure_rate_for_job_type": failure_rate,
            "queue_depth_at_submission": queue_depth,
        }
    )
    for job_type in JOB_TYPES:
        data[f"job_type_{job_type}"] = (job_types == job_type).astype(float)
    ordered = [f"job_type_{job_type}" for job_type in JOB_TYPES] + [
        "estimated_duration",
        "priority_hint",
        "hour_of_day",
        "day_of_week",
        "historical_failure_rate_for_job_type",
        "queue_depth_at_submission",
    ]
    return data[ordered], pd.Series(label)


def main() -> None:
    print(f"training_seed={RANDOM_STATE}")
    x, y = generate_samples()
    x_train, x_test, y_train, y_test = train_test_split(x, y, test_size=0.2, random_state=RANDOM_STATE)
    search = GridSearchCV(
        XGBRegressor(objective="reg:squarederror", random_state=RANDOM_STATE, n_jobs=2),
        {"max_depth": [3, 5], "n_estimators": [100, 200]},
        scoring="neg_mean_absolute_error",
        cv=3,
        n_jobs=2,
    )
    search.fit(x_train, y_train)
    predictions = search.best_estimator_.predict(x_test)
    mae = mean_absolute_error(y_test, predictions)
    r2 = r2_score(y_test, predictions)
    version = f"v{datetime.now(timezone.utc):%Y%m%d}-{git_short_sha()}"
    artifact = {
        "model": search.best_estimator_,
        "model_version": version,
        "feature_names": list(x.columns),
        "mae": mae,
        "r2": r2,
        "training_ranges": {column: (float(x[column].min()), float(x[column].max())) for column in x.columns},
    }
    out_dir = Path("ml/models")
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"model_{version}.joblib"
    joblib.dump(artifact, out_path)
    latest = out_dir / "latest.joblib"
    if latest.exists() or latest.is_symlink():
        latest.unlink()
    os.symlink(out_path.name, latest)
    print(f"model_version={version}")
    print(f"mae={mae:.5f} r2={r2:.5f} best_params={search.best_params_}")
    print(dict(zip(x.columns, search.best_estimator_.feature_importances_, strict=True)))


if __name__ == "__main__":
    main()
