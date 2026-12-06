"""Streamlit glue shared by the views: process-wide singletons, the chart style, and
the control lock."""

import hmac

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from airami.config import DB_PATH, MODEL_DIR, Settings, parse_settings
from airami.forecast import Forecaster
from airami.link import Link
from airami.model import Predictor
from airami.store import Store
from airami.telegram_bot import TelegramBot

STATUS_COLORS = {"AMAN": "#0aac23", "BERESIKO": "#fbb315", "BAHAYA": "#dc3c3d"}
STATUS_BADGES = {"AMAN": "green", "BERESIKO": "orange", "BAHAYA": "red"}
STATUS_ICONS = {"AMAN": ":material/check_circle:", "BERESIKO": ":material/warning:", "BAHAYA": ":material/dangerous:"}
SERIES_COLORS = ["#257de0", "#f47230", "#00b894", "#f2a600"]


@st.cache_resource
def settings() -> Settings:
    try:
        secrets = st.secrets.to_dict()
    except Exception:
        secrets = {}
    return parse_settings(secrets)


@st.cache_resource
def link() -> Link:
    return Link(Store(DB_PATH), Predictor(MODEL_DIR), settings().mqtt)


@st.cache_resource
def forecaster() -> Forecaster:
    return Forecaster(MODEL_DIR)


@st.cache_resource
def telegram_bot() -> TelegramBot | None:
    if settings().telegram is None:
        return None
    bot = TelegramBot(settings().telegram, link(), forecaster())
    bot.start()
    return bot


def line_chart(df: pd.DataFrame, columns: dict[str, str], title: str, unit: str = "", height: int = 260) -> go.Figure:
    """One y-axis per chart: callers split measures of different scale into separate charts."""
    figure = go.Figure()
    for color, (column, name) in zip(SERIES_COLORS, columns.items()):
        figure.add_scatter(x=df["time"], y=df[column], name=name, mode="lines", line={"width": 2, "color": color})
    figure.update_layout(
        title={"text": title, "font": {"size": 14}},
        height=height,
        margin={"l": 10, "r": 10, "t": 40, "b": 10},
        hovermode="x unified",
        showlegend=len(columns) > 1,
        legend={"orientation": "h", "y": 1.12, "x": 1, "xanchor": "right"},
        yaxis={"title": unit, "gridcolor": "rgba(128,128,128,0.15)"},
        xaxis={"showgrid": False},
    )
    return figure


def prediction_chart(df: pd.DataFrame, height: int = 200) -> go.Figure:
    figure = go.Figure()
    for label, color in STATUS_COLORS.items():
        part = df[df["prediction"] == label]
        figure.add_scatter(
            x=part["time"],
            y=part["confidence"] * 100,
            name=label,
            mode="markers",
            marker={"size": 8, "color": color},
        )
    figure.update_layout(
        title={"text": "Model prediction and confidence", "font": {"size": 14}},
        height=height,
        margin={"l": 10, "r": 10, "t": 40, "b": 10},
        legend={"orientation": "h", "y": 1.2, "x": 1, "xanchor": "right"},
        yaxis={"title": "confidence %", "range": [0, 105], "gridcolor": "rgba(128,128,128,0.15)"},
        xaxis={"showgrid": False},
    )
    return figure


def controls_unlocked() -> bool:
    """Device commands need the control password when one is configured."""
    password = settings().control_password
    if password is None or st.session_state.get("controls_unlocked"):
        return True
    entered = st.text_input("Control password", type="password", key="control_password_input")
    if entered and hmac.compare_digest(entered.encode(), password.encode()):
        st.session_state["controls_unlocked"] = True
        st.rerun()
    elif entered:
        st.error("Wrong password.")
    return False
