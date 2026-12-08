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


def test_condition_switches_while_recording_without_stopping():
    runtime = ui.link()
    runtime.recording_label = "AMAN"
    app = AppTest.from_file("../views/dataset.py", default_timeout=20).run()
    app.button_group[0].set_value("BERESIKO").run()
    assert not app.exception
    assert runtime.recording_label == "BERESIKO"
