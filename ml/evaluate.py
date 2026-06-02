from __future__ import annotations

from pathlib import Path

import joblib

from ml.train import generate_samples


def main() -> None:
    artifact = joblib.load(Path("ml/models/latest.joblib"))
    x, y = generate_samples(1000)
    model = artifact["model"]
    predictions = model.predict(x)
    print(f"model_version={artifact['model_version']}")
    print(f"artifact_mae={artifact['mae']:.5f} artifact_r2={artifact['r2']:.5f}")
    print("feature_importances=")
    print(dict(zip(artifact["feature_names"], model.feature_importances_, strict=True)))
    print("sample_predictions=")
    print(predictions[:10].tolist())
    print("sample_labels=")
    print(y.head(10).tolist())


if __name__ == "__main__":
    main()
