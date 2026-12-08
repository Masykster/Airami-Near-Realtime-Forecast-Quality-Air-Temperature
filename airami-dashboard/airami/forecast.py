"""5-minute-ahead forecast: the class and the temperature/gas values five minutes from now,
predicted from the current reading and how it changed over the last one and two minutes.

No model can foresee a person starting a new condition (lighting incense, opening a window), so
windows where a new staged condition starts within the horizon are left out of training and
evaluation. Otherwise the model learns the recording schedule ("clean air is usually followed by
smoke") and raises false alarms in steady clean air. What remains is physics: smoke building
up, spreading and clearing.

Evaluated on whole recording sessions the model never saw (grouped cross-validation). Baselines:
the same classifier on the current readings only (no trend), and persistence for the values.

Train from the command line with:  uv run python -m airami.forecast [dataset.csv]
"""

import json
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import joblib
import pandas as pd
from sklearn.ensemble import RandomForestClassifier, RandomForestRegressor
from sklearn.metrics import accuracy_score, confusion_matrix, mean_absolute_error, precision_recall_fscore_support
from sklearn.model_selection import GroupKFold, cross_val_predict

from airami.config import DATASET_PATH, FEATURES, LABELS, MODEL_DIR
from airami.model import ModelFile, clean, is_synthetic

HORIZON_S = 300
LAGS_S = (60, 120)
TOLERANCE_S = 10
SESSION_GAP_S = 30
VALUE_TARGETS = ("temperature", "sg")
MIN_SESSIONS = 3

FORECAST_FILE = "forecast.joblib"
FORECAST_METRICS_FILE = "forecast_metrics.json"

WINDOW_FEATURES = [*FEATURES, *(f"{name}_d{lag}" for lag in LAGS_S for name in FEATURES)]


def split_sessions(ts: pd.Series) -> pd.Series:
    """A gap longer than SESSION_GAP_S between readings starts a new recording session."""
    return (ts.diff() > SESSION_GAP_S).cumsum()


def _at_offset(df: pd.DataFrame, columns: list[str], offset_s: float, prefix: str) -> pd.DataFrame:
    """For each row, the values of `columns` from the same session `offset_s` seconds away."""
    other = df[["ts", "session", *columns]].rename(columns={c: f"{prefix}{c}" for c in columns})
    other["ts"] = other["ts"] - offset_s
    return pd.merge_asof(
        df, other, on="ts", by="session", direction="nearest", tolerance=TOLERANCE_S
    )


def add_window_features(df: pd.DataFrame) -> pd.DataFrame:
    """Needs `ts` (seconds) and `session`. Adds the change of each feature over each lag."""
    df = df.sort_values("ts").reset_index(drop=True)
    for lag in LAGS_S:
        df = _at_offset(df, list(FEATURES), -lag, "past_")
        for name in FEATURES:
            df[f"{name}_d{lag}"] = df[name] - df.pop(f"past_{name}")
    return df


def add_targets(df: pd.DataFrame) -> pd.DataFrame:
    return _at_offset(df, ["label", *VALUE_TARGETS], HORIZON_S, "future_")


def drop_unforeseeable(df: pd.DataFrame) -> pd.DataFrame:
    """Remove rows where the staged condition changes within the next HORIZON_S seconds."""
    changes = df.loc[df.groupby("session")["label"].shift() != df["label"], ["ts", "session"]]
    changes = changes[changes["ts"] > df.groupby("session")["ts"].transform("min").loc[changes.index]]
    changes = changes.assign(next_change=changes["ts"])
    df = pd.merge_asof(
        df.sort_values("ts"), changes.sort_values("ts"), on="ts", by="session", direction="forward", allow_exact_matches=False
    )
    keep = df["next_change"].isna() | (df["next_change"] - df["ts"] > HORIZON_S)
    return df[keep].drop(columns="next_change")


def train_forecast(dataset_path: Path = DATASET_PATH, model_dir: Path = MODEL_DIR) -> dict:
    raw = pd.read_csv(dataset_path)
    synthetic = is_synthetic(raw)
    df, _ = clean(raw, dedupe=False)
    df["ts"] = pd.to_datetime(df["timestamp"], utc=True).astype("int64") / 1e9
    df = df.sort_values("ts")
    df["session"] = split_sessions(df["ts"])

    future_values = [f"future_{name}" for name in VALUE_TARGETS]
    samples = add_targets(add_window_features(df)).dropna(subset=[*WINDOW_FEATURES, "future_label", *future_values])
    samples = drop_unforeseeable(samples)
    sessions = samples["session"].nunique()
    if sessions < MIN_SESSIONS:
        raise ValueError(
            f"The forecast needs at least {MIN_SESSIONS} continuous sessions longer than "
            f"{(HORIZON_S + max(LAGS_S)) // 60} minutes; found {sessions}."
        )
    missing = set(LABELS) - set(samples["future_label"])
    if missing:
        raise ValueError(f"No forecast examples for: {', '.join(sorted(missing))}.")

    X, groups = samples[WINDOW_FEATURES], samples["session"]
    y_label, y_values = samples["future_label"], samples[future_values]
    cv = GroupKFold(n_splits=min(5, sessions))
    classifier = RandomForestClassifier(n_estimators=100, max_depth=8, class_weight="balanced", random_state=42)
    regressor = RandomForestRegressor(n_estimators=100, max_depth=8, random_state=42)
    predicted_label = cross_val_predict(classifier, X, y_label, groups=groups, cv=cv)
    predicted_values = cross_val_predict(regressor, X, y_values, groups=groups, cv=cv)
    predicted_without_trend = cross_val_predict(classifier, samples[list(FEATURES)], y_label, groups=groups, cv=cv)

    def class_scores(predicted) -> dict:
        precision, recall, f1, _ = precision_recall_fscore_support(y_label, predicted, average="macro", zero_division=0)
        return {"accuracy": accuracy_score(y_label, predicted), "precision_macro": precision, "recall_macro": recall, "f1_macro": f1}

    metrics = {
        "trained_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "dataset": dataset_path.name,
        "synthetic": synthetic,
        "horizon_s": HORIZON_S,
        "samples": len(samples),
        "sessions": sessions,
        "cv_folds": cv.n_splits,
        "labels": list(LABELS),
        "model": class_scores(predicted_label),
        "baseline": class_scores(predicted_without_trend),
        "confusion_matrix": confusion_matrix(y_label, predicted_label, labels=list(LABELS)).tolist(),
        "mae": {
            name: {
                "model": mean_absolute_error(y_values[f"future_{name}"], predicted_values[:, i]),
                "persistence": mean_absolute_error(y_values[f"future_{name}"], samples[name]),
            }
            for i, name in enumerate(VALUE_TARGETS)
        },
    }

    classifier.fit(X, y_label)
    regressor.fit(X, y_values)
    model_dir.mkdir(parents=True, exist_ok=True)
    joblib.dump({"classifier": classifier, "regressor": regressor}, model_dir / FORECAST_FILE)
    (model_dir / FORECAST_METRICS_FILE).write_text(json.dumps(metrics, indent=2))
    return metrics


def load_forecast_metrics(model_dir: Path = MODEL_DIR) -> dict | None:
    path = model_dir / FORECAST_METRICS_FILE
    return json.loads(path.read_text()) if path.exists() else None


@dataclass(frozen=True)
class Forecast:
    at_ts: float
    label: str
    confidence: float
    probabilities: dict[str, float]
    values: dict[str, float]


class Forecaster:
    def __init__(self, model_dir: Path = MODEL_DIR):
        self.file = ModelFile(model_dir / FORECAST_FILE)

    def predict(self, history: pd.DataFrame) -> Forecast | None:
        """`history`: recent readings of one source with `ts` and the model features. Returns None
        without a trained model or at least two minutes of continuous readings."""
        models = self.file.load()
        if models is None or history.empty:
            return None
        recent = history.loc[history["ts"] >= history["ts"].max() - max(LAGS_S) - 2 * TOLERANCE_S, ["ts", *FEATURES]]
        recent = recent.dropna().assign(session=lambda d: split_sessions(d["ts"]))
        latest = add_window_features(recent).iloc[[-1]]
        if latest[WINDOW_FEATURES].isna().any(axis=None):
            return None
        X = latest[WINDOW_FEATURES]
        classifier = models["classifier"]
        by_class = dict(zip(classifier.classes_, classifier.predict_proba(X)[0]))
        probabilities = {label: float(by_class[label]) for label in LABELS if label in by_class}
        label = max(probabilities, key=probabilities.get)
        values = models["regressor"].predict(X)[0]
        return Forecast(
            at_ts=float(latest["ts"].iloc[0]) + HORIZON_S,
            label=label,
            confidence=probabilities[label],
            probabilities=probabilities,
            values={name: float(value) for name, value in zip(VALUE_TARGETS, values)},
        )


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Train the Airami 5-minute forecast.")
    parser.add_argument("dataset", nargs="?", type=Path, default=DATASET_PATH, help="labelled CSV (default: %(default)s)")
    result = train_forecast(parser.parse_args().dataset)
    if result["synthetic"]:
        print("WARNING: trained on SYNTHETIC data. Development only; not valid for the guideline.")
    print(f"{result['samples']} samples from {result['sessions']} sessions, {result['cv_folds']}-fold by session")
    for name in ("accuracy", "f1_macro"):
        print(f"  class {name:9} model {result['model'][name]:.3f}   current readings only {result['baseline'][name]:.3f}")
    for name, mae in result["mae"].items():
        print(f"  {name:11} MAE   model {mae['model']:.2f}   persistence {mae['persistence']:.2f}")
