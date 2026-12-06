"""Read-only MCP server exposing Airami's stored telemetry, model and dataset to MCP
clients such as Claude Desktop or Claude Code.

Run over stdio with:  uv run python -m airami.mcp_server

It reads the SQLite history the dashboard writes, so the dashboard (or its simulation
mode) must be running for readings to stay fresh. It cannot control the device.
"""

import json
import time
from datetime import datetime
from pathlib import Path
from typing import Literal
from zoneinfo import ZoneInfo

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

from airami.config import DB_PATH, LABELS, MIN_DATASET_ROWS, MODEL_DIR, OFFLINE_AFTER_S, TIMEZONE
from airami.forecast import HORIZON_S, Forecaster
from airami.model import load_metrics
from airami.store import Store, summarize_history

INSTRUCTIONS = """Airami is an ESP32 indoor air-quality monitor for forest-fire smoke (karhutla).
A scikit-learn model classifies readings as AMAN (safe), BERESIKO (at risk) or BAHAYA (danger).
Report only values these tools return; if a tool says data is unavailable, say so instead of guessing.
sg, sd and sv are relative 0-100 scores from the MQ-2 gas and light sensors, not ppm, PM2.5 or visibility.
Check `online` and `age_seconds` before describing a reading as current. Advice based on these tools
is not a replacement for safety systems or emergency services."""

Source = Literal["device", "sim"]
READ_ONLY = ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=False)


def describe_reading(row: dict, now: float) -> dict:
    age = now - row["ts"]
    prediction = None
    if row["prediction"]:
        prediction = {
            "label": row["prediction"],
            "confidence": round(row["confidence"], 3),
            "probabilities": json.loads(row["probabilities"] or "{}"),
        }
    return {
        "source": row["source"],
        "time": datetime.fromtimestamp(row["ts"], ZoneInfo(TIMEZONE)).isoformat(timespec="seconds"),
        "age_seconds": round(age),
        "online": age <= OFFLINE_AFTER_S,
        "sensors": {name: row[name] for name in ("temperature", "humidity", "light", "mq2")},
        "scores": {name: row[name] for name in ("sg", "sd", "st", "sh", "sv", "wrs")},
        "prediction": prediction,
        "inference": row["inference"],
        "device": {
            "actuated_status": row["device_status"],
            "engine": row["engine"],
            "model_version": row["device_model"],
            "mode": row["mode"],
            "led": row["led"],
            "vent": row["vent"],
            "servo_angle": row["servo_angle"],
            "fan": None if row["fan"] is None else bool(row["fan"]),
        },
    }


def build_server(store: Store, model_dir: Path = MODEL_DIR) -> MCPServer:
    server = MCPServer("airami", instructions=INSTRUCTIONS)
    forecaster = Forecaster(model_dir)

    @server.tool(annotations=READ_ONLY)
    def get_latest_reading(source: Source | None = None) -> dict:
        """Latest stored reading: sensors, relative scores, model prediction with confidence, and
        actuator state. `source` limits it to the real ESP32 ("device") or simulation ("sim")."""
        row = store.latest(source)
        if row is None:
            return {"available": False, "message": "No telemetry has been received yet."}
        return {"available": True, **describe_reading(row, time.time())}

    @server.tool(annotations=READ_ONLY)
    def get_history_summary(minutes: int = 30, source: Source = "device") -> dict:
        """Min/mean/max of each sensor and score, and how often each class was predicted, over the
        last `minutes` (1 to 10080)."""
        minutes = max(1, min(10080, minutes))
        summary = summarize_history(store.history(time.time() - minutes * 60, source=source))
        return {"minutes": minutes, "source": source, **summary}

    @server.tool(annotations=READ_ONLY)
    def get_forecast(source: Source = "device") -> dict:
        """Forecast for 5 minutes ahead: class with confidence, plus temperature and gas score (sg).
        Needs a trained forecast model and 2 minutes of continuous readings. It cannot anticipate
        sudden human actions such as lighting incense or opening a window."""
        forecast = forecaster.predict(store.history(time.time() - 600, source=source))
        if forecast is None:
            return {
                "available": False,
                "message": "No forecast: no trained forecast model or under 2 minutes of continuous readings.",
            }
        return {
            "available": True,
            "horizon_seconds": HORIZON_S,
            "for_time": datetime.fromtimestamp(forecast.at_ts, ZoneInfo(TIMEZONE)).isoformat(timespec="seconds"),
            "label": forecast.label,
            "confidence": round(forecast.confidence, 3),
            "probabilities": {k: round(v, 3) for k, v in forecast.probabilities.items()},
            "temperature": round(forecast.values["temperature"], 1),
            "sg": round(forecast.values["sg"], 1),
        }

    @server.tool(annotations=READ_ONLY)
    def get_model_metrics() -> dict:
        """Test-set quality of the trained classifier: accuracy, macro precision/recall/F1,
        cross-validation, confusion matrix (rows actual, columns predicted) and feature importance.
        `synthetic` is true when it was trained on generated development data, not real recordings."""
        metrics = load_metrics(model_dir)
        if metrics is None:
            return {"available": False, "message": "No model has been trained yet."}
        keys = (
            "trained_at", "dataset", "synthetic", "features", "labels", "rows", "rows_per_label", "train_rows", "test_rows",
            "meets_guideline", "accuracy", "precision_macro", "recall_macro", "f1_macro",
            "cv_accuracy_mean", "cv_accuracy_std", "confusion_matrix", "feature_importance",
        )  # fmt: skip
        return {"available": True, **{key: metrics[key] for key in keys}}

    @server.tool(annotations=READ_ONLY)
    def get_dataset_progress() -> dict:
        """Labelled real-device rows recorded so far per class, against the guideline's minimum of
        150 rows and 3 classes."""
        counts = store.label_counts()
        total = sum(counts.values())
        return {
            "rows_per_label": {label: counts.get(label, 0) for label in LABELS},
            "total_rows": total,
            "required_rows": MIN_DATASET_ROWS,
            "meets_guideline": total >= MIN_DATASET_ROWS and all(counts.get(label) for label in LABELS),
        }

    return server


if __name__ == "__main__":
    build_server(Store(DB_PATH)).run()
