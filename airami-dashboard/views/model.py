import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from airami.config import DATASET_PATH, MIN_DATASET_ROWS, ROOT, TIMEZONE
from airami.model import load_metrics, train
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
        if st.button("Train model", type="primary"):
            try:
                with st.spinner("Training..."):
                    train(path)
                st.toast("Model trained. New readings now use it.")
            except ValueError as err:
                st.error(str(err))
    elif path == DATASET_PATH:
        st.info("No real dataset yet. Record and save one on the Dataset page first.")

metrics = load_metrics()
if metrics is None:
    st.stop()

if metrics["synthetic"]:
    st.error(
        "This model was trained on **synthetic** data. Use it for development only; it does not meet the guideline.",
        icon=":material/science:",
    )
elif metrics["rows"] < MIN_DATASET_ROWS:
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
    matrix = go.Figure(
        go.Heatmap(
            z=metrics["confusion_matrix"],
            x=labels,
            y=labels,
            colorscale=[[0, "#cce3fd"], [1, "#0f4a96"]],
            text=metrics["confusion_matrix"],
            texttemplate="%{text}",
            hovertemplate="Actual %{y}, predicted %{x}: %{z}<extra></extra>",
            showscale=False,
        )
    )
    matrix.update_layout(
        title={"text": "Confusion matrix (test set)", "font": {"size": 14}},
        xaxis={"title": "Predicted"},
        yaxis={"title": "Actual", "autorange": "reversed"},
        height=340,
        margin={"l": 10, "r": 10, "t": 40, "b": 10},
    )
    st.plotly_chart(matrix)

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
