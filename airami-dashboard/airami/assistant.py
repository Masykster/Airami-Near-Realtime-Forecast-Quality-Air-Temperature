"""Optional LLM assistant. Talks to any OpenAI-compatible chat endpoint, which covers
Google Gemini, OpenAI, and a local Ollama with the same code."""

import json
import time

import pandas as pd
import requests

from airami.config import LlmSettings
from airami.forecast import Forecast
from airami.store import SUMMARY_FIELDS, summarize_history

SYSTEM_PROMPT = """You are the assistant for Airami, an ESP32 indoor air-quality monitor built for
forest-fire smoke (karhutla) situations. A scikit-learn model classifies each reading as
AMAN (safe), BERESIKO (at risk) or BAHAYA (danger).

Rules:
- Use only the values in the CONTEXT block. Never invent sensor values, predictions or confidence scores.
- If a value the user asks about is not in the CONTEXT, say plainly that it is not available.
- sg, sd and sv are relative scores (0-100) from the MQ-2 gas sensor and the light sensor,
  not ppm, PM2.5 or visibility in metres. Do not present them as calibrated measurements.
- Your recommendations are advice based on context, not a replacement for safety systems or
  emergency services. Say so when recommending action in a dangerous situation.
- Reply in the user's language, briefly."""


def build_context(
    latest: dict | None,
    history: pd.DataFrame,
    metrics: dict | None,
    forecast: Forecast | None = None,
    now: float | None = None,
) -> str:
    now = time.time() if now is None else now
    lines = []
    if latest is None:
        lines.append("Latest reading: none. No telemetry has been received yet.")
    else:
        age = now - latest["ts"]
        source = "simulation" if latest["source"] == "sim" else "real device"
        lines.append(f"Latest reading ({source}, {age:.0f} seconds ago):")
        for name in SUMMARY_FIELDS:
            value = latest.get(name)
            lines.append(f"  {name}: {'not available' if value is None else value}")
        if latest.get("prediction"):
            probabilities = json.loads(latest["probabilities"] or "{}")
            where = "on the ESP32 (edge)" if latest.get("inference") == "edge" else "by the dashboard"
            lines.append(f"Model prediction: {latest['prediction']} (confidence {latest['confidence']:.0%}, computed {where})")
            lines.append(f"  class probabilities: {', '.join(f'{k} {v:.0%}' for k, v in probabilities.items())}")
        else:
            lines.append("Model prediction: not available (no trained model or missing features).")
        lines.append(
            "Device actuators: "
            f"led={latest.get('led') or 'unknown'}, vent={latest.get('vent') or 'unknown'}, "
            f"fan={'unknown' if latest.get('fan') is None else ('on' if latest['fan'] else 'off')}, "
            f"mode={latest.get('mode') or 'unknown'}"
        )

    if forecast is None:
        lines.append("5-minute forecast: not available (no forecast model or under 2 minutes of continuous readings).")
    else:
        lines.append(
            f"5-minute forecast: {forecast.label} (confidence {forecast.confidence:.0%}), "
            f"temperature {forecast.values['temperature']:.1f} °C, gas score sg {forecast.values['sg']:.0f}. "
            "It cannot anticipate sudden human actions such as lighting incense or opening a window."
        )

    summary = summarize_history(history)
    if not summary["readings"]:
        lines.append("History (last 30 minutes): no readings.")
    else:
        lines.append(f"History (last 30 minutes, {summary['readings']} readings):")
        for name, stats in summary["fields"].items():
            lines.append(f"  {name}: min {stats['min']}, mean {stats['mean']}, max {stats['max']}")
        if summary["predictions"]:
            lines.append(f"  predictions: {', '.join(f'{k} x{v}' for k, v in summary['predictions'].items())}")

    if metrics:
        lines.append(
            f"Model quality on its test set: accuracy {metrics['accuracy']:.0%}, "
            f"macro F1 {metrics['f1_macro']:.0%}, trained on {metrics['rows']} labelled rows."
        )
        if metrics["synthetic"]:
            lines.append(
                "WARNING: the model was trained on SYNTHETIC development data, not real recordings. "
                "Say so if the user relies on its predictions or quality figures."
            )
    else:
        lines.append("Model quality: no model has been trained yet.")
    return "\n".join(lines)


def ask(settings: LlmSettings, context: str, conversation: list[dict]) -> str:
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "system", "content": f"CONTEXT\n{context}"},
        *conversation[-10:],
    ]
    headers = {"Authorization": f"Bearer {settings.api_key}"} if settings.api_key else {}
    response = requests.post(
        f"{settings.base_url}/chat/completions",
        json={"model": settings.model, "messages": messages, "temperature": 0.2},
        headers=headers,
        timeout=60,
    )
    response.raise_for_status()
    return response.json()["choices"][0]["message"]["content"]
