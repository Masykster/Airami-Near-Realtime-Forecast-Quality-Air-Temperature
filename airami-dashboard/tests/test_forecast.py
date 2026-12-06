import pandas as pd
import pytest

from airami.config import LABELS
from airami.forecast import HORIZON_S, Forecaster, load_forecast_metrics, train_forecast
from airami.simulator import Simulator
from airami.synthetic import generate


@pytest.fixture(scope="module")
def forecast_dir(tmp_path_factory):
    directory = tmp_path_factory.mktemp("forecast")
    dataset = directory / "synthetic.csv"
    generate(sessions=6, seed=3).to_csv(dataset, index=False)
    train_forecast(dataset, directory / "models")
    return directory / "models"


def test_forecast_is_evaluated_on_unseen_sessions_against_persistence(forecast_dir):
    metrics = load_forecast_metrics(forecast_dir)
    assert (forecast_dir / "forecast.joblib").exists()
    assert metrics["synthetic"] is True
    assert metrics["sessions"] == 6 and metrics["cv_folds"] == 5
    assert set(metrics["baseline"]) == set(metrics["model"]) == {"accuracy", "precision_macro", "recall_macro", "f1_macro"}
    assert set(metrics["mae"]) == {"temperature", "sg"}
    assert sum(map(sum, metrics["confusion_matrix"])) == metrics["samples"]


def test_forecast_needs_several_continuous_sessions(tmp_path):
    dataset = tmp_path / "short.csv"
    generate(sessions=2, seed=3).to_csv(dataset, index=False)
    with pytest.raises(ValueError, match="at least 3 continuous sessions"):
        train_forecast(dataset, tmp_path)


def history(seconds: float, scenario: str = "Smoke box") -> pd.DataFrame:
    simulator = Simulator(interval=5.0)
    simulator.scenario = scenario
    rows = [{"ts": 1_000_000 + i * 5.0, **simulator.step()} for i in range(int(seconds / 5))]
    return pd.DataFrame(rows)


def test_forecaster_predicts_five_minutes_past_the_latest_reading(forecast_dir):
    recent = history(180)
    forecast = Forecaster(forecast_dir).predict(recent)
    assert forecast.at_ts == recent["ts"].iloc[-1] + HORIZON_S
    assert forecast.label in LABELS
    assert set(forecast.values) == {"temperature", "sg"}


def test_forecaster_needs_two_minutes_of_readings(forecast_dir, tmp_path):
    assert Forecaster(forecast_dir).predict(history(60)) is None
    assert Forecaster(tmp_path).predict(history(180)) is None


def test_windows_with_a_new_staged_condition_ahead_are_dropped():
    from airami.forecast import drop_unforeseeable

    df = pd.DataFrame(
        {
            "ts": [0.0, 100.0, 200.0, 400.0, 900.0, 1100.0],
            "session": [0, 0, 0, 0, 0, 0],
            "label": ["AMAN", "AMAN", "AMAN", "BAHAYA", "BAHAYA", "AMAN"],
        }
    )
    kept = drop_unforeseeable(df)
    # 100 and 200 see BAHAYA start at 400; 900 sees AMAN return at 1100.
    assert kept["ts"].tolist() == [0.0, 400.0, 1100.0]


def test_steady_clean_air_is_not_forecast_to_worsen(forecast_dir):
    forecast = Forecaster(forecast_dir).predict(history(600, "Clean air"))
    assert forecast.label == "AMAN"
