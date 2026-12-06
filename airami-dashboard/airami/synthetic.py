"""Synthetic recording sessions for development while the ESP32 is being wired.

NOT the guideline's dataset: the guideline requires real sensor data. Rows are tagged
source="synthetic", they are written to a separate file, and any model trained on them is
flagged as synthetic everywhere it is shown. Replace with real recordings before submitting.

Generate with:  uv run python -m airami.synthetic
"""

import random
import time

import pandas as pd

from airami.config import DATA_DIR, TIMEZONE
from airami.simulator import CLEAN, SCENARIOS, Simulator

SYNTHETIC_DATASET_PATH = DATA_DIR / "synthetic_dataset.csv"
TELEMETRY_INTERVAL_S = 5.0

# Session plans in the shape of the data-collection protocol: start clean, stage one or more
# conditions, let the room clear. Durations in minutes.
SESSION_PLANS = [
    [("Clean air", 6), ("Incense", 10), ("Clean air", 8)],
    [("Clean air", 5), ("Mosquito coil (far)", 8), ("Mosquito coil (close)", 8), ("Clean air", 8)],
    [("Clean air", 6), ("Smoke box", 8), ("Clean air", 12)],
    [("Clean air", 5), ("Hair dryer", 8), ("Clean air", 10)],
    [("Clean air", 5), ("Incense", 7), ("Smoke box", 7), ("Clean air", 10)],
    [("Clean air", 6), ("Mosquito coil (close)", 10), ("Clean air", 10)],
]


def generate(sessions: int = 12, seed: int = 7, end_ts: float | None = None) -> pd.DataFrame:
    rng = random.Random(seed)
    end_ts = time.time() if end_ts is None else end_ts
    rows = []
    ts = end_ts - sessions * 3600.0
    for session in range(1, sessions + 1):
        simulator = Simulator(interval=TELEMETRY_INTERVAL_S, rng=rng)
        session_start = ts
        for scenario_name, minutes in SESSION_PLANS[(session - 1) % len(SESSION_PLANS)]:
            scenario = SCENARIOS[scenario_name]
            # Each staging differs: distance, airflow and burn rate change the intensity.
            intensity = rng.uniform(0.7, 1.3)
            targets = {name: CLEAN[name] + intensity * (goal - CLEAN[name]) for name, goal in scenario.targets.items()}
            steps = int(minutes * rng.uniform(0.8, 1.2) * 60 / TELEMETRY_INTERVAL_S)
            for _ in range(steps):
                reading = simulator.step(targets)
                rows.append(
                    {"ts": ts, "session_id": session, "scenario": scenario_name, **reading, "label": scenario.label}
                )
                ts += TELEMETRY_INTERVAL_S
        ts = session_start + 3600.0

    df = pd.DataFrame(rows)
    df.insert(0, "timestamp", pd.to_datetime(df.pop("ts"), unit="s", utc=True).dt.tz_convert(TIMEZONE))
    df["source"] = "synthetic"
    return df


if __name__ == "__main__":
    data = generate()
    SYNTHETIC_DATASET_PATH.parent.mkdir(parents=True, exist_ok=True)
    data.to_csv(SYNTHETIC_DATASET_PATH, index=False)
    print(f"Wrote {len(data)} synthetic rows in {data['session_id'].nunique()} sessions to {SYNTHETIC_DATASET_PATH}")
    print(data["label"].value_counts().to_string())
