import json
import random

import pandas as pd
import pytest

from airami.assistant import build_context
from airami.config import LABELS, parse_settings
from airami.link import Link, parse_telemetry
from airami.model import Predictor, clean, is_synthetic, load_metrics, train
from airami.simulator import device_scores
from airami.store import Store

CENTERS = {
    "AMAN": {"temperature": 29, "humidity": 65, "sg": 3, "sd": 1, "sv": 2},
    "BERESIKO": {"temperature": 31, "humidity": 55, "sg": 45, "sd": 10, "sv": 30},
    "BAHAYA": {"temperature": 34, "humidity": 45, "sg": 90, "sd": 40, "sv": 70},
}


def labelled_rows(per_label: int) -> pd.DataFrame:
    """Separable test fixture, not training data for the real model."""
    rng = random.Random(1)
    rows = [
        {name: center + rng.gauss(0, 2) for name, center in centers.items()} | {"label": label}
        for label, centers in CENTERS.items()
        for _ in range(per_label)
    ]
    for row in rows:
        for name in ("sg", "sd", "sv"):
            row[name] = min(100.0, max(0.0, row[name]))
    return pd.DataFrame(rows)


@pytest.fixture
def trained(tmp_path):
    dataset = tmp_path / "dataset.csv"
    labelled_rows(60).to_csv(dataset, index=False)
    metrics = train(dataset, tmp_path / "models")
    return tmp_path / "models", metrics


def test_training_reports_the_required_metrics(trained):
    model_dir, metrics = trained
    assert (model_dir / "model.joblib").exists()
    assert load_metrics(model_dir) == json.loads(json.dumps(metrics))
    assert metrics["meets_guideline"] and metrics["rows"] == 180
    assert metrics["accuracy"] > 0.9
    assert {"precision_macro", "recall_macro", "f1_macro"} <= metrics.keys()
    assert len(metrics["confusion_matrix"]) == 3 and sum(map(sum, metrics["confusion_matrix"])) == metrics["test_rows"]


def test_training_refuses_a_dataset_missing_a_class(tmp_path):
    dataset = tmp_path / "dataset.csv"
    labelled_rows(60).query("label != 'BAHAYA'").to_csv(dataset, index=False)
    with pytest.raises(ValueError, match="BAHAYA"):
        train(dataset, tmp_path / "models")


def test_cleaning_drops_invalid_rows():
    df = labelled_rows(5)
    bad = pd.DataFrame(
        [
            {**CENTERS["AMAN"], "label": "AMAN", "temperature": None},
            {**CENTERS["AMAN"], "label": "UNKNOWN"},
            {**CENTERS["AMAN"], "label": "AMAN", "humidity": 140},
        ]
    )
    cleaned, report = clean(pd.concat([df, df.iloc[:2], bad]))
    assert len(cleaned) == 15
    assert report["dropped_missing"] == 1
    assert report["dropped_unknown_label"] == 1
    assert report["dropped_out_of_range"] == 1
    assert report["dropped_duplicates"] == 2


def test_predictor_classifies_and_needs_every_feature(trained):
    predictor = Predictor(trained[0])
    prediction = predictor.predict(CENTERS["BAHAYA"])
    assert prediction.label == "BAHAYA"
    assert prediction.confidence == max(prediction.probabilities.values())
    assert set(prediction.probabilities) == set(LABELS)
    assert predictor.predict({**CENTERS["BAHAYA"], "sd": None}) is None


def test_predictor_without_a_model_returns_none(tmp_path):
    assert Predictor(tmp_path).predict(CENTERS["AMAN"]) is None


def test_parse_telemetry_keeps_only_well_typed_fields():
    row = parse_telemetry(
        {"temperature": 30.1, "humidity": "wet", "fan": True, "status": "AMAN", "wrs": float("nan"), "evil": 1}
    )
    assert row == {"temperature": 30.1, "fan": 1, "device_status": "AMAN"}
    assert parse_telemetry([1, 2]) is None
    assert parse_telemetry({"unknown": 1}) is None


def test_only_real_device_readings_are_recorded_into_the_dataset(tmp_path, trained):
    link = Link(Store(tmp_path / "db.sqlite"), Predictor(trained[0]), None)
    link.recording_label = "BAHAYA"
    device = link.ingest(CENTERS["BAHAYA"], "device")
    simulated = link.ingest(CENTERS["BAHAYA"], "sim")

    assert device["label"] == "BAHAYA" and device["prediction"] == "BAHAYA"
    assert "label" not in simulated
    assert simulated["led"] == "RED" and simulated["fan"] == 1 and simulated["mode"] == "SIM"
    assert link.store.label_counts() == {"BAHAYA": 1}
    assert len(link.store.dataset()) == 1


def test_commands_are_refused_without_a_connection(tmp_path):
    link = Link(Store(tmp_path / "db.sqlite"), Predictor(tmp_path), None)
    assert link.send_command("VENT_OPEN") is False
    assert link.send_command("rm -rf") is False


def test_device_scores_match_the_firmware_formulas():
    scores = device_scores(temperature=36.5, humidity=40, light=2340, mq2=1800, previous_mq2=1500, dt=2.5)
    assert scores["st"] == pytest.approx(50.0)
    assert scores["sh"] == pytest.approx(50.0)
    assert scores["sv"] == pytest.approx(50.0)
    assert scores["sg"] == pytest.approx(50.0)
    assert scores["sd"] == pytest.approx(100.0)
    assert scores["wrs"] == pytest.approx(0.55 * 50 + 0.20 * 100 + 0.10 * 50 + 0.05 * 50 + 0.10 * 50)


def test_assistant_context_says_when_data_is_missing():
    context = build_context(None, pd.DataFrame(), None)
    assert "No telemetry has been received" in context
    assert "no model has been trained" in context


def test_settings_enable_only_configured_services():
    assert parse_settings({}).mqtt is None and parse_settings({}).llm is None
    settings = parse_settings(
        {"mqtt": {"host": "broker", "username": "u"}, "llm": {"base_url": "http://x/v1/", "model": "m"}}
    )
    assert settings.mqtt.telemetry_topic == "iot/esp32-lab-01/telemetry"
    assert settings.llm.base_url == "http://x/v1"


def test_assistant_sends_grounding_context_to_an_openai_compatible_endpoint(monkeypatch):
    from airami import assistant
    from airami.config import LlmSettings

    sent = {}

    class Response:
        def raise_for_status(self):
            pass

        def json(self):
            return {"choices": [{"message": {"content": "Udara aman."}}]}

    def post(url, json, headers, timeout):
        sent.update(url=url, body=json, headers=headers)
        return Response()

    monkeypatch.setattr(assistant.requests, "post", post)
    answer = assistant.ask(LlmSettings("http://llm/v1", "key", "m"), "CTX-123", [{"role": "user", "content": "?"}])

    assert answer == "Udara aman."
    assert sent["url"] == "http://llm/v1/chat/completions"
    assert sent["headers"] == {"Authorization": "Bearer key"}
    assert any("CTX-123" in message["content"] for message in sent["body"]["messages"])


def test_synthetic_sessions_follow_the_protocol_and_are_tagged():
    from airami.simulator import SCENARIOS
    from airami.synthetic import generate

    data = generate(sessions=6, seed=1)
    assert set(data["source"]) == {"synthetic"}
    assert set(data["label"]) == set(LABELS)
    assert data["session_id"].nunique() == 6
    assert all(SCENARIOS[s].label == label for s, label in zip(data["scenario"], data["label"]))
    gaps = data.groupby("session_id")["timestamp"].diff().dropna().dt.total_seconds()
    assert set(gaps) == {5.0}


def test_relabelled_synthetic_rows_stay_flagged():
    from airami.synthetic import generate

    data = generate(sessions=1, seed=1)
    data["source"] = "device"
    assert is_synthetic(data) is True


def test_a_model_trained_on_synthetic_data_is_flagged(tmp_path):
    from airami.synthetic import generate

    dataset = tmp_path / "synthetic.csv"
    generate(sessions=6, seed=1).to_csv(dataset, index=False)
    metrics = train(dataset, tmp_path / "models")
    assert metrics["synthetic"] is True
    assert metrics["meets_guideline"] is False
    assert metrics["dataset"] == "synthetic.csv"


def test_real_device_export_trains_as_real(tmp_path):
    store = Store(tmp_path / "db.sqlite")
    link = Link(store, Predictor(tmp_path), None)
    for row in labelled_rows(60).to_dict("records"):
        link.recording_label = row.pop("label")
        link.ingest(row, "device")
    dataset = tmp_path / "dataset.csv"
    store.dataset().to_csv(dataset, index=False)
    metrics = train(dataset, tmp_path / "models")
    assert metrics["synthetic"] is False and metrics["meets_guideline"] is True


def test_the_devices_own_prediction_is_recorded(tmp_path, trained):
    link = Link(Store(tmp_path / "db.sqlite"), Predictor(trained[0]), None)
    edge = {
        "prediction": "BERESIKO",
        "confidence": 0.7,
        "probabilities": {"AMAN": 0.2, "BERESIKO": 0.7, "BAHAYA": 0.1},
        "engine": "edge-ml",
        "model": "2026-12-06T00:00:00+00:00",
    }
    row = link.ingest({**CENTERS["BAHAYA"], **edge}, "device")
    assert row["prediction"] == "BERESIKO" and row["inference"] == "edge"
    assert row["device_model"] == "2026-12-06T00:00:00+00:00" and row["engine"] == "edge-ml"

    forged = link.ingest({**CENTERS["BAHAYA"], **edge, "probabilities": {"AMAN": 5}}, "device")
    assert forged["prediction"] == "BAHAYA" and forged["inference"] == "dashboard"

    simulated = link.ingest({**CENTERS["AMAN"], **edge}, "sim")
    assert simulated["inference"] == "dashboard"


def test_store_adds_new_columns_to_an_existing_database(tmp_path):
    import sqlite3

    path = tmp_path / "old.sqlite"
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE telemetry (id INTEGER PRIMARY KEY, ts REAL NOT NULL, source TEXT NOT NULL)")
    store = Store(path)
    store.insert({"ts": 1.0, "source": "device", "inference": "edge", "device_model": "v1"})
    assert store.latest()["device_model"] == "v1"
