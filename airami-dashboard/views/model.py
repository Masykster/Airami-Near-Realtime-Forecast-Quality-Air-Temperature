import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from airami.config import DATASET_PATH, MIN_DATASET_ROWS, MODEL_DIR, ROOT, TIMEZONE
from airami.forecast import load_forecast_metrics, train_forecast
from airami.edge import EDGE_MODEL_PATH, render
from airami.model import MODEL_FILE, ModelFile, load_metrics, train
from airami.synthetic import SYNTHETIC_DATASET_PATH, generate

st.header("Model")
st.markdown(
    "A scikit-learn **Random Forest** classifies each reading as AMAN, BERESIKO or BAHAYA from "
    "temperature, humidity and the firmware's gas (SG), gas-rise (SD) and darkening (SV) scores. "
    "Pipeline: collect → clean → label → split 80/20 (stratified) → train → evaluate."
)

DATASETS = {"Real ESP32 recordings": DATASET_PATH, "Synthetic (development only)": SYNTHETIC_DATASET_PATH}

with st.container(border=True):
    choice = st.radio("Training data", list(DATASETS), horizontal=True)
    path = DATASETS[choice]
    if path == SYNTHETIC_DATASET_PATH:
        st.caption(
            "Generated sessions that imitate the protocol while the hardware is being wired. "
            "The guideline requires real data: retrain on real recordings before submitting."
        )
        if st.button("Generate synthetic sessions"):
            SYNTHETIC_DATASET_PATH.parent.mkdir(parents=True, exist_ok=True)
            generate().to_csv(SYNTHETIC_DATASET_PATH, index=False)
            st.toast("Synthetic dataset written.")
    if path.exists():
        st.caption(f"File: `{path.relative_to(ROOT)}`")
        if st.button("Train models", type="primary", help="Trains the classifier and the 5-minute forecast"):
            try:
                with st.spinner("Training classifier..."):
                    train(path)
                st.toast("Classifier trained. New readings now use it.")
            except ValueError as err:
                st.error(str(err))
            try:
                with st.spinner("Training 5-minute forecast..."):
                    train_forecast(path)
                st.toast("Forecast trained.")
            except ValueError as err:
                st.warning(f"Forecast not trained: {err}")
    elif path == DATASET_PATH:
        st.info("No real dataset yet. Record and save one on the Dataset page first.")

def confusion_chart(matrix: list[list[int]], labels: list[str], title: str) -> go.Figure:
    figure = go.Figure(
        go.Heatmap(
            z=matrix,
            x=labels,
            y=labels,
            colorscale=[[0, "#cce3fd"], [1, "#0f4a96"]],
            text=matrix,
            texttemplate="%{text}",
            hovertemplate="Actual %{y}, predicted %{x}: %{z}<extra></extra>",
            showscale=False,
        )
    )
    figure.update_layout(
        title={"text": title, "font": {"size": 14}},
        xaxis={"title": "Predicted"},
        yaxis={"title": "Actual", "autorange": "reversed"},
        height=340,
        margin={"l": 10, "r": 10, "t": 40, "b": 10},
    )
    return figure


def synthetic_banner(metrics: dict) -> None:
    if metrics["synthetic"]:
        st.error(
            "Trained on **synthetic** data. Use it for development only; it does not meet the guideline.",
            icon=":material/science:",
        )


def show_classifier():
    metrics = load_metrics()
    if metrics is None:
        st.info("No classifier trained yet.")
        return

    synthetic_banner(metrics)
    if not metrics["synthetic"] and metrics["rows"] < MIN_DATASET_ROWS:
        st.warning(
            f"Trained on {metrics['rows']} rows; the guideline requires at least {MIN_DATASET_ROWS}.",
            icon=":material/warning:",
        )

    st.caption(
        f"Trained {pd.Timestamp(metrics['trained_at']).tz_convert(TIMEZONE):%d %b %Y %H:%M} from `{metrics['dataset']}` on "
        f"{metrics['rows']} clean rows ({metrics['train_rows']} train / {metrics['test_rows']} test)"
    )
    scores = st.columns(5)
    scores[0].metric("Accuracy", f"{metrics['accuracy']:.1%}")
    scores[1].metric("Precision", f"{metrics['precision_macro']:.1%}", help="Macro average over the 3 classes")
    scores[2].metric("Recall", f"{metrics['recall_macro']:.1%}", help="Macro average over the 3 classes")
    scores[3].metric("F1-score", f"{metrics['f1_macro']:.1%}", help="Macro average over the 3 classes")
    scores[4].metric(
        f"{metrics['cv_folds']}-fold CV accuracy",
        f"{metrics['cv_accuracy_mean']:.1%}",
        help=f"± {metrics['cv_accuracy_std']:.1%}. A big gap from test accuracy suggests the split was lucky.",
    )

    labels = metrics["labels"]
    matrix_col, importance_col = st.columns(2)
    with matrix_col:
        st.plotly_chart(confusion_chart(metrics["confusion_matrix"], labels, "Confusion matrix (test set)"))

    with importance_col:
        importance = pd.Series(metrics["feature_importance"]).sort_values()
        bars = go.Figure(go.Bar(x=importance.values, y=importance.index, orientation="h", marker_color="#257de0"))
        bars.update_layout(
            title={"text": "Feature importance", "font": {"size": 14}},
            height=340,
            margin={"l": 10, "r": 10, "t": 40, "b": 10},
            xaxis={"gridcolor": "rgba(128,128,128,0.15)"},
        )
        st.plotly_chart(bars)

    st.subheader("Per-class results")
    per_class = pd.DataFrame({label: metrics["per_class"][label] for label in labels}).T
    per_class["support"] = per_class["support"].astype(int)
    st.dataframe(
        per_class.style.format({"precision": "{:.1%}", "recall": "{:.1%}", "f1-score": "{:.1%}"}), width="stretch"
    )

    st.subheader("Deploy to the ESP32")
    st.markdown(
        "Exports this classifier as `edge_model.py` for MicroPython. The ESP32 then classifies every "
        "reading itself and drives its LEDs, vent, fan and buzzer from the prediction, even offline."
    )
    if metrics["synthetic"]:
        st.caption(":material/science: The export will carry the synthetic flag; the device prints a warning at boot.")
    source = render(ModelFile(MODEL_DIR / MODEL_FILE).load(), metrics["trained_at"], metrics["synthetic"])
    export_col, download_col = st.columns(2)
    if export_col.button("Write edge_model.py next to the firmware", width="stretch"):
        EDGE_MODEL_PATH.write_text(source)
        st.toast(f"Wrote {EDGE_MODEL_PATH}")
    download_col.download_button(
        "Download edge_model.py", source.encode(), file_name="edge_model.py", mime="text/x-python", width="stretch"
    )
    st.code(
        "mpy-cross edge_model.py            # optional: precompile, saves RAM on the ESP32\n"
        "mpremote cp edge_model.mpy :edge_model.mpy   # or: mpremote cp edge_model.py :edge_model.py\n"
        "mpremote reset",
        language="bash",
    )

    st.subheader("Data cleaning")
    cleaning = metrics["cleaning"]
    st.dataframe(
        pd.DataFrame(
            {
                "Step": ["Rows in CSV", "Missing values", "Unknown label", "Out of sensor range", "Duplicates", "Rows used"],
                "Rows": [
                    cleaning["rows_in"],
                    -cleaning["dropped_missing"],
                    -cleaning["dropped_unknown_label"],
                    -cleaning["dropped_out_of_range"],
                    -cleaning["dropped_duplicates"],
                    cleaning["rows_out"],
                ],
            }
        ),
        hide_index=True,
    )


def show_forecast():
    metrics = load_forecast_metrics()
    st.markdown(
        "Predicts the class and the temperature and gas score (SG) **5 minutes ahead** from the current "
        "reading and how it changed over the last 1 and 2 minutes. Each fold tests on whole recording "
        "sessions the model never saw. Moments where someone starts a new condition within 5 minutes are "
        "left out: no model can foresee that. Baselines: the classifier on current readings only (no "
        "trend) for the class, and **persistence** (values stay as they are) for temperature and gas."
    )
    if metrics is None:
        st.info("No forecast trained yet. It needs at least 3 continuous sessions longer than 7 minutes.")
        return
    synthetic_banner(metrics)
    st.caption(
        f"Trained {pd.Timestamp(metrics['trained_at']).tz_convert(TIMEZONE):%d %b %Y %H:%M} from `{metrics['dataset']}`: "
        f"{metrics['samples']} examples from {metrics['sessions']} sessions, {metrics['cv_folds']}-fold by session"
    )
    model, baseline = metrics["model"], metrics["baseline"]
    scores = st.columns(4)
    for column, (key, title) in zip(scores, {"accuracy": "Accuracy", "f1_macro": "F1-score"}.items()):
        column.metric(f"Class {title}", f"{model[key]:.1%}", f"{model[key] - baseline[key]:+.1%} vs no trend")
    for column, (name, title) in zip(scores[2:], {"temperature": "Temperature MAE", "sg": "Gas score MAE"}.items()):
        mae = metrics["mae"][name]
        unit = " °C" if name == "temperature" else ""
        column.metric(
            title,
            f"{mae['model']:.2f}{unit}",
            f"{mae['model'] - mae['persistence']:+.2f} vs persistence",
            delta_color="inverse",
        )
    st.plotly_chart(confusion_chart(metrics["confusion_matrix"], metrics["labels"], "Class in 5 minutes (out-of-session)"))


classifier_tab, forecast_tab = st.tabs(["Classifier", "5-minute forecast"])
with classifier_tab:
    show_classifier()
with forecast_tab:
    show_forecast()
