import numpy as np
import pandas as pd
import pytest

from airami.config import FEATURES, LABELS
from airami.edge import export, render
from airami.model import ModelFile, train
from airami.synthetic import generate


@pytest.fixture(scope="module")
def trained(tmp_path_factory):
    directory = tmp_path_factory.mktemp("edge")
    dataset = directory / "synthetic.csv"
    generate(sessions=6, seed=5).to_csv(dataset, index=False)
    train(dataset, directory)
    return directory, ModelFile(directory / "model.joblib").load()


def load_generated(source: str) -> dict:
    namespace: dict = {}
    exec(compile(source, "edge_model.py", "exec"), namespace)
    return namespace


def test_edge_model_reproduces_the_dashboard_classifier(trained):
    _, model = trained
    edge = load_generated(render(model, "v1", synthetic=True))
    rng = np.random.default_rng(0)
    samples = pd.DataFrame(
        {
            "temperature": rng.uniform(25, 42, 2000),
            "humidity": rng.uniform(25, 75, 2000),
            "sg": rng.uniform(0, 100, 2000),
            "sd": rng.uniform(0, 100, 2000),
            "sv": rng.uniform(0, 100, 2000),
        }
    ).astype(np.float32)
    expected = model.predict_proba(samples[list(FEATURES)])
    column = {label: list(model.classes_).index(label) for label in LABELS}
    for row, probabilities in zip(samples.itertuples(index=False), expected):
        label, confidence, edge_probabilities = edge["predict"](tuple(float(v) for v in row))
        assert edge_probabilities == pytest.approx([probabilities[column[name]] for name in LABELS], abs=1e-6)
        assert confidence == max(edge_probabilities)
        assert label == LABELS[edge_probabilities.index(confidence)]


def test_generated_module_declares_its_contract(trained):
    _, model = trained
    edge = load_generated(render(model, "2026-12-06T00:00:00+00:00", synthetic=True))
    assert edge["MODEL_VERSION"] == "2026-12-06T00:00:00+00:00"
    assert edge["SYNTHETIC"] is True
    assert edge["LABELS"] == LABELS
    assert edge["FEATURES"] == FEATURES
    assert edge["N_TREES"] == len(model.estimators_)


def test_export_uses_the_trained_model_version(trained, tmp_path):
    directory, _ = trained
    path = export(directory, tmp_path / "edge_model.py")
    edge = load_generated(path.read_text())
    assert edge["SYNTHETIC"] is True
    assert edge["MODEL_VERSION"].startswith("20")


def test_export_without_a_model_explains_what_to_do(tmp_path):
    with pytest.raises(ValueError, match="Train one"):
        export(tmp_path, tmp_path / "edge_model.py")
