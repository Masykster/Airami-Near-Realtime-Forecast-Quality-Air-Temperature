"""Training pipeline (clean -> split -> train -> evaluate) and live inference.

Run training from the command line with:  uv run python -m airami.model
"""

import json
import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import joblib
import pandas as pd
from sklearn.ensemble import RandomForestClassifier
from sklearn.metrics import accuracy_score, classification_report, confusion_matrix, precision_recall_fscore_support
from sklearn.model_selection import StratifiedKFold, cross_val_score, train_test_split

from airami.config import DATASET_PATH, FEATURES, LABELS, MIN_DATASET_ROWS, MODEL_DIR

MODEL_FILE = "model.joblib"
METRICS_FILE = "metrics.json"
MIN_ROWS_PER_LABEL = 5

# Physically possible ranges: DHT11 measures 0-50 °C and 20-90 %RH; scores are clamped 0-100.
VALID_RANGES = {
    "temperature": (0.0, 60.0),
    "humidity": (0.0, 100.0),
    "sg": (0.0, 100.0),
    "sd": (0.0, 100.0),
    "sv": (0.0, 100.0),
}


def clean(df: pd.DataFrame, dedupe: bool = True) -> tuple[pd.DataFrame, dict]:
    """Validate rows. `dedupe=False` keeps repeated readings, which are valid time-series
    samples: dropping them would tear continuous recording sessions apart."""
    report = {"rows_in": len(df)}
    df = df.dropna(subset=[*FEATURES, "label"])
    report["dropped_missing"] = report["rows_in"] - len(df)

    before = len(df)
    df = df[df["label"].isin(LABELS)]
    report["dropped_unknown_label"] = before - len(df)

    before = len(df)
    in_range = pd.Series(True, index=df.index)
    for feature, (low, high) in VALID_RANGES.items():
        in_range &= df[feature].between(low, high)
    df = df[in_range]
    report["dropped_out_of_range"] = before - len(df)

    before = len(df)
    if dedupe:
        df = df.drop_duplicates(subset=[*FEATURES, "label"])
    report["dropped_duplicates"] = before - len(df)

    report["rows_out"] = len(df)
    return df.reset_index(drop=True), report


def is_synthetic(raw: pd.DataFrame) -> bool:
    """Only rows exported from the real device count as real; anything else marks a model synthetic.
    A scenario column marks simulator rows even if their source was relabelled."""
    synthetic = raw["source"] != "device" if "source" in raw else pd.Series(False, index=raw.index)
    if "scenario" in raw:
        synthetic |= raw["scenario"].notna() & (raw["scenario"].astype(str).str.strip() != "")
    return bool(synthetic.any())


def train(dataset_path: Path = DATASET_PATH, model_dir: Path = MODEL_DIR) -> dict:
    raw = pd.read_csv(dataset_path)
    synthetic = is_synthetic(raw)
    df, cleaning = clean(raw)

    counts = df["label"].value_counts()
    missing = [label for label in LABELS if counts.get(label, 0) < MIN_ROWS_PER_LABEL]
    if missing:
        raise ValueError(
            f"Every class needs at least {MIN_ROWS_PER_LABEL} clean rows; too few for: {', '.join(missing)}."
        )

    X, y = df[list(FEATURES)], df["label"]
    X_train, X_test, y_train, y_test = train_test_split(X, y, test_size=0.2, stratify=y, random_state=42)

    # Small forest so the same model can later be exported to MicroPython for edge inference.
    model = RandomForestClassifier(n_estimators=20, max_depth=5, class_weight="balanced", random_state=42)
    model.fit(X_train, y_train)
    y_pred = model.predict(X_test)

    precision, recall, f1, _ = precision_recall_fscore_support(y_test, y_pred, average="macro", zero_division=0)
    folds = min(5, int(counts.min()))
    cv_scores = cross_val_score(
        RandomForestClassifier(n_estimators=20, max_depth=5, class_weight="balanced", random_state=42),
        X,
        y,
        cv=StratifiedKFold(n_splits=folds, shuffle=True, random_state=42),
    )

    metrics = {
        "trained_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "dataset": dataset_path.name,
        "synthetic": synthetic,
        "features": list(FEATURES),
        "labels": list(LABELS),
        "rows": len(df),
        "rows_per_label": {label: int(counts.get(label, 0)) for label in LABELS},
        "train_rows": len(X_train),
        "test_rows": len(X_test),
        "meets_guideline": len(df) >= MIN_DATASET_ROWS and not synthetic,
        "cleaning": cleaning,
        "accuracy": accuracy_score(y_test, y_pred),
        "precision_macro": precision,
        "recall_macro": recall,
        "f1_macro": f1,
        "cv_accuracy_mean": float(cv_scores.mean()),
        "cv_accuracy_std": float(cv_scores.std()),
        "cv_folds": folds,
        "per_class": classification_report(
            y_test, y_pred, labels=list(LABELS), output_dict=True, zero_division=0
        ),
        "confusion_matrix": confusion_matrix(y_test, y_pred, labels=list(LABELS)).tolist(),
        "feature_importance": dict(zip(FEATURES, model.feature_importances_.tolist())),
    }

    model_dir.mkdir(parents=True, exist_ok=True)
    joblib.dump(model, model_dir / MODEL_FILE)
    (model_dir / METRICS_FILE).write_text(json.dumps(metrics, indent=2))
    return metrics


def load_metrics(model_dir: Path = MODEL_DIR) -> dict | None:
    path = model_dir / METRICS_FILE
    return json.loads(path.read_text()) if path.exists() else None


@dataclass(frozen=True)
class Prediction:
    label: str
    confidence: float
    probabilities: dict[str, float]


class ModelFile:
    """A joblib model on disk, reloaded whenever training writes a new file."""

    def __init__(self, path: Path):
        self.path = path
        self._mtime: float | None = None
        self._model = None
        self._lock = threading.Lock()

    def load(self):
        with self._lock:
            if not self.path.exists():
                self._model, self._mtime = None, None
            elif self.path.stat().st_mtime != self._mtime:
                self._mtime = self.path.stat().st_mtime
                self._model = joblib.load(self.path)
            return self._model


class Predictor:
    def __init__(self, model_dir: Path = MODEL_DIR):
        self.file = ModelFile(model_dir / MODEL_FILE)

    def predict(self, features: dict) -> Prediction | None:
        model = self.file.load()
        if model is None or any(features.get(name) is None for name in FEATURES):
            return None
        probabilities = model.predict_proba(pd.DataFrame([features], columns=list(FEATURES)))[0]
        by_class = dict(zip(model.classes_, probabilities))
        by_label = {label: float(by_class[label]) for label in LABELS if label in by_class}
        label = max(by_label, key=by_label.get)
        return Prediction(label=label, confidence=by_label[label], probabilities=by_label)


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Train the Airami classifier.")
    parser.add_argument("dataset", nargs="?", type=Path, default=DATASET_PATH, help="labelled CSV (default: %(default)s)")
    result = train(parser.parse_args().dataset)
    if result["synthetic"]:
        print("WARNING: trained on SYNTHETIC data. Development only; not valid for the guideline.")
    print(f"Trained on {result['rows']} rows ({result['train_rows']} train / {result['test_rows']} test)")
    for name in ("accuracy", "precision_macro", "recall_macro", "f1_macro", "cv_accuracy_mean"):
        print(f"  {name:18} {result[name]:.3f}")
    print("Confusion matrix (rows = actual, columns = predicted):", list(LABELS))
    for label, row in zip(LABELS, result["confusion_matrix"]):
        print(f"  {label:9} {row}")
    if result["rows"] < MIN_DATASET_ROWS:
        print(f"WARNING: the guideline requires at least {MIN_DATASET_ROWS} rows; record more data.")
