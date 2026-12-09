import pytest
from streamlit.testing.v1 import AppTest

from airami import ui


@pytest.fixture(autouse=True)
def isolated_runtime(tmp_path, monkeypatch):
    monkeypatch.setattr(ui, "DB_PATH", tmp_path / "db.sqlite")
    monkeypatch.setattr(ui, "MODEL_DIR", tmp_path / "models")
    ui.link.clear()
    ui.settings.clear()
    ui.forecaster.clear()
    yield
    ui.link.clear()


@pytest.mark.parametrize("view", ["live", "history", "dataset", "model", "assistant"])
def test_view_renders_without_errors(view):
    app = AppTest.from_file(f"../views/{view}.py", default_timeout=20).run()
    assert not app.exception


@pytest.mark.parametrize("view", ["live", "history", "dataset"])
def test_view_renders_with_readings(view):
    import json
    import time

    runtime = ui.link()
    runtime.recording_label = "BERESIKO"
    now = time.time()
    for i, label in enumerate(["AMAN"] * 30 + ["BERESIKO"] * 30):
        runtime.store.insert(
            {
                "ts": now - 120 + i * 2,
                "source": "device",
                "temperature": 28 + i * 0.05,
                "humidity": 60,
                "light": 900,
                "mq2": 400 + i * 5,
                "sg": i,
                "sd": 1,
                "sv": 2,
                "wrs": 10,
                "led": "GREEN",
                "vent": "OPEN_CLEAN(180)",
                "fan": 0,
                "mode": "AUTO",
                "prediction": label,
                "confidence": 0.8,
                "probabilities": json.dumps({"AMAN": 0.1, "BERESIKO": 0.8, "BAHAYA": 0.1}),
                "inference": "edge",
                "label": label,
            }
        )
    app = AppTest.from_file(f"../views/{view}.py", default_timeout=20).run()
    assert not app.exception


def test_condition_switches_while_recording_without_stopping():
    runtime = ui.link()
    runtime.recording_label = "AMAN"
    app = AppTest.from_file("../views/dataset.py", default_timeout=20).run()
    app.button_group[0].set_value("BERESIKO").run()
    assert not app.exception
    assert runtime.recording_label == "BERESIKO"
