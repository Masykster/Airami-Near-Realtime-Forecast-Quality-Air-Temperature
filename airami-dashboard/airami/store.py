import sqlite3
from contextlib import closing
from pathlib import Path

import pandas as pd

from airami.config import TIMEZONE

COLUMNS = {
    "ts": "REAL NOT NULL",
    "source": "TEXT NOT NULL",
    "temperature": "REAL",
    "humidity": "REAL",
    "light": "REAL",
    "mq2": "REAL",
    "sg": "REAL",
    "sd": "REAL",
    "st": "REAL",
    "sh": "REAL",
    "sv": "REAL",
    "wrs": "REAL",
    "device_status": "TEXT",
    "led": "TEXT",
    "vent": "TEXT",
    "servo_angle": "INTEGER",
    "fan": "INTEGER",
    "mode": "TEXT",
    "prediction": "TEXT",
    "confidence": "REAL",
    "probabilities": "TEXT",
    "label": "TEXT",
    "inference": "TEXT",
    "engine": "TEXT",
    "device_model": "TEXT",
}

SUMMARY_FIELDS = ("temperature", "humidity", "mq2", "light", "sg", "sd", "sv")

DATASET_COLUMNS = ["timestamp", "temperature", "humidity", "light", "mq2", "sg", "sd", "st", "sh", "sv", "label", "source"]


def summarize_history(history: pd.DataFrame) -> dict:
    fields = {}
    for name in SUMMARY_FIELDS:
        series = history[name].dropna() if name in history else pd.Series(dtype=float)
        if not series.empty:
            fields[name] = {
                "min": round(float(series.min()), 1),
                "mean": round(float(series.mean()), 1),
                "max": round(float(series.max()), 1),
            }
    predictions = history["prediction"].value_counts() if "prediction" in history else pd.Series(dtype=int)
    return {
        "readings": len(history),
        "fields": fields,
        "predictions": {str(label): int(count) for label, count in predictions.items()},
    }


class Store:
    """Telemetry history in SQLite. Opens a connection per call so the MQTT and
    simulator threads can write while Streamlit sessions read."""

    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        columns = ", ".join(f"{name} {kind}" for name, kind in COLUMNS.items())
        with closing(self._connect()) as conn, conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute(f"CREATE TABLE IF NOT EXISTS telemetry (id INTEGER PRIMARY KEY, {columns})")
            existing = {row["name"] for row in conn.execute("PRAGMA table_info(telemetry)")}
            for name, kind in COLUMNS.items():
                if name not in existing:
                    conn.execute(f"ALTER TABLE telemetry ADD COLUMN {name} {kind}")
            conn.execute("CREATE INDEX IF NOT EXISTS telemetry_ts ON telemetry (ts)")

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=10)
        conn.row_factory = sqlite3.Row
        return conn

    def insert(self, row: dict) -> None:
        names = [name for name in COLUMNS if name in row]
        placeholders = ", ".join("?" for _ in names)
        with closing(self._connect()) as conn, conn:
            conn.execute(
                f"INSERT INTO telemetry ({', '.join(names)}) VALUES ({placeholders})",
                [row[name] for name in names],
            )

    def latest(self, source: str | None = None) -> dict | None:
        query, params = "SELECT * FROM telemetry", []
        if source:
            query, params = query + " WHERE source = ?", [source]
        with closing(self._connect()) as conn:
            row = conn.execute(query + " ORDER BY ts DESC LIMIT 1", params).fetchone()
        return dict(row) if row else None

    def history(self, since_ts: float, source: str | None = None) -> pd.DataFrame:
        query = "SELECT * FROM telemetry WHERE ts >= ?"
        params: list = [since_ts]
        if source:
            query += " AND source = ?"
            params.append(source)
        with closing(self._connect()) as conn:
            df = pd.read_sql_query(query + " ORDER BY ts", conn, params=params)
        df["time"] = pd.to_datetime(df["ts"], unit="s", utc=True).dt.tz_convert(TIMEZONE)
        return df

    def label_counts(self) -> dict[str, int]:
        with closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT label, COUNT(*) FROM telemetry WHERE source = 'device' AND label IS NOT NULL GROUP BY label"
            ).fetchall()
        return {label: count for label, count in rows}

    def dataset(self) -> pd.DataFrame:
        """Labelled rows from the real device only: simulated data never enters the training set."""
        with closing(self._connect()) as conn:
            df = pd.read_sql_query(
                "SELECT * FROM telemetry WHERE source = 'device' AND label IS NOT NULL ORDER BY ts", conn
            )
        df["timestamp"] = pd.to_datetime(df["ts"], unit="s", utc=True).dt.tz_convert(TIMEZONE)
        return df[DATASET_COLUMNS]

    def clear_label(self, label: str) -> int:
        with closing(self._connect()) as conn, conn:
            return conn.execute(
                "UPDATE telemetry SET label = NULL WHERE source = 'device' AND label = ?", [label]
            ).rowcount
