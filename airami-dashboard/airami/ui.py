"""Streamlit glue shared by the views: process-wide singletons, the chart style, the
condition components drawn in the device's LED colours, and the control lock."""

import hmac
import html
import re

import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from plotly.subplots import make_subplots

from airami.config import DB_PATH, LABELS, MODEL_DIR, Settings, parse_settings
from airami.forecast import Forecaster
from airami.link import Link
from airami.model import Predictor
from airami.store import Store
from airami.telegram_bot import TelegramBot

# The colours of the device's own LEDs: the only place status colour appears. Keep them in
# step with greenColor, yellowColor and redColor in .streamlit/config.toml.
STATUS_COLORS = {"AMAN": "#0aac23", "BERESIKO": "#fbb315", "BAHAYA": "#dc3c3d"}
LED_STATUS = {"GREEN": "AMAN", "YELLOW": "BERESIKO", "RED": "BAHAYA"}

ACCENT = "#2b63d9"  # primaryColor: the one series a chart is about
NEUTRAL = "#85858d"  # every other series; reads on the light and the dark theme
GRID_COLOR = "rgba(128,128,128,0.14)"
TRACK_COLOR = "rgba(128,128,128,0.2)"
SANS = "IBM Plex Sans, sans-serif"
MONO = "IBM Plex Mono, ui-monospace, monospace"
DASHES = ("solid", "dot", "dash", "dashdot")
# Text roles for HTML blocks, derived from the theme's text colour so both themes work.
SECONDARY_TEXT = "color:color-mix(in srgb, currentColor 72%, transparent)"
MUTED_TEXT = "color:color-mix(in srgb, currentColor 58%, transparent)"
TIME_TICKS = [
    {"dtickrange": [None, 86_400_000], "value": "%H:%M"},
    {"dtickrange": [86_400_000, None], "value": "%d %b"},
]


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


def style_figure(figure: go.Figure, title: str, height: int, **layout) -> go.Figure:
    """The one chart style: transparent so it follows the theme, mono figures on the axes."""
    figure.update_layout(
        {
            "title": {"text": title, "font": {"size": 14, "weight": 500}, "x": 0, "xref": "container", "pad": {"l": 8}},
            "font": {"family": SANS, "size": 12},
            "height": height,
            "margin": {"l": 8, "r": 8, "t": 40 if title else 16, "b": 8},
            "paper_bgcolor": "rgba(0,0,0,0)",
            "plot_bgcolor": "rgba(0,0,0,0)",
            "legend": {"orientation": "h", "y": 1.02, "yanchor": "bottom", "x": 1, "xanchor": "right"},
            "hoverlabel": {"font": {"family": MONO, "size": 12}},
        }
        | layout
    )
    figure.update_xaxes(showgrid=False, tickfont={"family": MONO, "size": 11})
    figure.update_yaxes(gridcolor=GRID_COLOR, zeroline=False, tickfont={"family": MONO, "size": 11})
    return figure


def _time_axis(figure: go.Figure) -> None:
    figure.update_xaxes(tickformatstops=TIME_TICKS, hoverformat="%d %b %H:%M:%S")


def _add_condition_strip(figure: go.Figure, df: pd.DataFrame, row: int) -> None:
    """The model's class over time as a strip of LED colours under a chart."""
    known = df[df["prediction"].isin(LABELS)]
    step = df["ts"].diff().median()
    figure.add_bar(
        x=known["time"],
        y=[1] * len(known),
        width=(step if pd.notna(step) and step > 0 else 2.5) * 1000 * 1.25,
        marker={"color": known["prediction"].map(STATUS_COLORS).tolist(), "line": {"width": 0}},
        text=known["prediction"],
        textposition="none",
        customdata=(known["confidence"].fillna(0) * 100).round(),
        hovertemplate="%{text} %{customdata:.0f}%<extra></extra>",
        name="Condition",
        showlegend=False,
        row=row,
        col=1,
    )
    figure.update_yaxes(
        range=[0, 1], showgrid=False, fixedrange=True, tickvals=[0.5], ticktext=["Condition"], row=row, col=1
    )


def trend_chart(
    df: pd.DataFrame,
    column: str,
    title: str,
    *,
    unit: str = "",
    digits: int = 0,
    height: int = 200,
    lead: bool = False,
    forecast: tuple[pd.Timestamp, float] | None = None,
    conditions: bool = False,
) -> go.Figure:
    """One measure over time. The lead chart of a page draws in the accent and carries the
    condition strip; the others stay neutral."""
    color = ACCENT if lead else NEUTRAL
    figure = make_subplots(
        rows=2 if conditions else 1,
        cols=1,
        shared_xaxes=True,
        row_heights=[0.88, 0.12] if conditions else None,
        vertical_spacing=0.08,
    )
    hover = f"%{{y:.{digits}f}}{unit}"
    figure.add_scatter(
        x=df["time"],
        y=df[column],
        name=title,
        mode="lines",
        line={"width": 2 if lead else 1.5, "color": color},
        hovertemplate=hover,
        row=1,
        col=1,
    )
    if forecast and not df.empty:
        at, value = forecast
        figure.add_scatter(
            x=[df["time"].iloc[-1], at],
            y=[df[column].iloc[-1], value],
            name="In 5 minutes",
            mode="lines+markers",
            line={"width": 1.5, "dash": "dot", "color": color},
            marker={"size": [0, 7], "color": color},
            hovertemplate=hover,
            row=1,
            col=1,
        )
    if conditions:
        _add_condition_strip(figure, df, row=2)
    style_figure(figure, title, height, hovermode="x unified", showlegend=False)
    _time_axis(figure)
    return figure


HISTORY_PANELS = [
    # (series, title, hover unit, decimals, relative height); the gas sensor leads the page.
    ({"temperature": "Temperature"}, "Temperature (°C)", " °C", 1, 1.0),
    ({"humidity": "Humidity"}, "Humidity (%)", " %", 0, 1.0),
    ({"mq2": "MQ-2"}, "Gas sensor (MQ-2, ADC)", "", 0, 1.6),
    ({"light": "LDR"}, "Light (LDR, ADC, rises when dark)", "", 0, 1.0),
    ({"wrs": "WRS", "sg": "Gas (SG)", "sd": "Gas rise (SD)", "sv": "Darkening (SV)"}, "Relative scores (0-100)", "", 1, 1.2),
]
LEAD_COLUMN = "mq2"
SCORES_ROW = 5


def history_chart(df: pd.DataFrame) -> go.Figure:
    """Stacked panels on one time axis, so zoom and hover stay in sync across sensors."""
    has_prediction = bool(df["prediction"].isin(LABELS).any())
    heights = [panel[4] for panel in HISTORY_PANELS] + ([0.22] if has_prediction else [])
    titles = [panel[1] for panel in HISTORY_PANELS] + ([""] if has_prediction else [])
    figure = make_subplots(
        rows=len(heights), cols=1, shared_xaxes=True, vertical_spacing=0.035, row_heights=heights, subplot_titles=titles
    )
    for row, (series, _, unit, digits, _) in enumerate(HISTORY_PANELS, start=1):
        for index, (column, name) in enumerate(series.items()):
            lead = column == LEAD_COLUMN
            figure.add_scatter(
                x=df["time"],
                y=df[column],
                name=name,
                mode="lines",
                line={
                    "width": 2 if lead else (1.6 if index == 0 else 1.1),
                    "color": ACCENT if lead else NEUTRAL,
                    "dash": DASHES[index],
                },
                hovertemplate=f"%{{y:.{digits}f}}{unit}",
                showlegend=len(series) > 1,
                legend="legend2",
                row=row,
                col=1,
            )
    if has_prediction:
        _add_condition_strip(figure, df, row=len(heights))
    style_figure(figure, "", int(150 * sum(heights)) + 80, hovermode="x unified", margin={"l": 8, "r": 8, "t": 40, "b": 8})
    _time_axis(figure)
    figure.update_annotations(font={"size": 12, "weight": 500}, x=0, xanchor="left")
    # The scores legend sits on the scores panel, not above the whole stack.
    top = figure.layout[f"yaxis{SCORES_ROW}"].domain[1]
    figure.update_layout(
        legend2={"orientation": "h", "x": 1, "xanchor": "right", "y": top, "yanchor": "bottom", "font": {"size": 11}}
    )
    return figure


def led_dot(label: str) -> str:
    """The signature detail: a dot in the LED colour of a condition, as inline HTML."""
    return (
        f'<span style="display:inline-block;width:8px;height:8px;border-radius:50%;'
        f'background:{STATUS_COLORS[label]};margin-right:8px;position:relative;top:-1px"></span>'
    )


def _lamp(label: str, lit: bool) -> str:
    color = STATUS_COLORS[label]
    if lit:
        return (
            f'<span title="{label}" style="width:16px;height:16px;border-radius:50%;background:{color};'
            'box-shadow:inset 0 -2px 3px rgba(0,0,0,.18),inset 0 2px 2px rgba(255,255,255,.35)"></span>'
        )
    return (
        f'<span style="width:16px;height:16px;border-radius:50%;background:{color};opacity:.2;'
        'box-shadow:inset 0 1px 2px rgba(0,0,0,.3)"></span>'
    )


def _probability(label: str, probability: float, active: bool) -> str:
    fill = STATUS_COLORS[label] if active else NEUTRAL
    return (
        '<div style="display:flex;flex-direction:column;gap:8px">'
        f'<div style="display:flex;justify-content:space-between;font-size:13px;{"" if active else MUTED_TEXT}">'
        f'<span>{label}</span><span style="font-family:{MONO}">{probability:.0%}</span></div>'
        f'<div style="height:4px;border-radius:2px;background:{TRACK_COLOR}">'
        f'<div style="width:{probability:.1%};height:100%;border-radius:2px;background:{fill}"></div></div></div>'
    )


def led_panel(label: str, confidence: float, probabilities: dict[str, float], note: str) -> None:
    """The current class as the device shows it: three LEDs, one lit, with the class
    probabilities below. The lit LED is the only colour in the block."""
    lamps = "".join(_lamp(name, name == label) for name in LABELS)
    cells = "".join(_probability(name, probabilities.get(name, 0.0), name == label) for name in LABELS)
    st.html(
        '<div style="display:flex;flex-direction:column;gap:20px">'
        f'<div style="font-size:13px;{MUTED_TEXT}">Current condition</div>'
        '<div style="display:flex;align-items:center;gap:20px">'
        f'<div style="display:flex;gap:8px;padding:8px 12px;border:1px solid {TRACK_COLOR};border-radius:8px">{lamps}</div>'
        '<div>'
        f'<div style="font-size:36px;font-weight:500;line-height:1.05;letter-spacing:-0.01em">{html.escape(label)}</div>'
        f'<div style="font-size:13px;margin-top:8px;{SECONDARY_TEXT}">'
        f'<span style="font-family:{MONO}">{confidence:.0%}</span> confidence · {html.escape(note)}</div>'
        "</div></div>"
        f'<div style="display:grid;grid-template-columns:repeat(3,1fr);gap:16px">{cells}</div>'
        "</div>"
    )


def condition_label(label: str, confidence: float) -> None:
    st.html(
        f'<div style="font-size:22px;font-weight:500;line-height:1.2">{led_dot(label)}{html.escape(label)}</div>'
        f'<div style="font-size:13px;margin-top:4px;{SECONDARY_TEXT}">'
        f'<span style="font-family:{MONO}">{confidence:.0%}</span> confidence</div>'
    )


def condition_bar(title: str, counts: dict[str, int], scale: int, notes: dict[str, str]) -> None:
    """Shares of each condition as one bar in LED colours, with a legend of dots."""
    segments = "".join(
        f'<div style="width:{counts[label] / scale:.2%};background:{STATUS_COLORS[label]}"></div>'
        for label in LABELS
        if counts.get(label)
    )
    legend = "".join(
        f'<span>{led_dot(label)}{label} <span style="font-family:{MONO};{MUTED_TEXT}">{html.escape(notes[label])}</span></span>'
        for label in LABELS
    )
    st.html(
        '<div style="display:flex;flex-direction:column;gap:8px">'
        f'<div style="font-size:13px;{SECONDARY_TEXT}">{html.escape(title)}</div>'
        f'<div style="display:flex;gap:2px;height:8px;border-radius:4px;overflow:hidden;background:{TRACK_COLOR}">{segments}</div>'
        f'<div style="display:flex;flex-wrap:wrap;gap:8px 24px;font-size:13px">{legend}</div>'
        "</div>"
    )


MODES = {"AUTO": "Auto", "MANUAL": "Manual", "SIM": "Simulation"}
VENTS = {"OPEN_CLEAN": "Open", "PART_CLOSE": "Half closed", "CLOSED_SMOKE": "Closed"}


def _words(token: str) -> str:
    return html.escape(token.replace("_", " ").capitalize())


def _led(value: str | None) -> str:
    if value in LED_STATUS:
        return led_dot(LED_STATUS[value]) + value.capitalize()
    if value == "ON":
        return "".join(led_dot(label) for label in LABELS) + "All on"
    if value == "OFF":
        return f'<span style="{MUTED_TEXT}">Off</span>'
    return _words(value) if value else "–"


def _vent(value: str | None) -> str:
    if not value:
        return "–"
    match = re.fullmatch(r"([A-Z_]+)\((\d+)\)", value)
    if not match:
        return _words(value)
    name, angle = match.groups()
    return f'{VENTS.get(name) or _words(name)} <span style="font-family:{MONO};{MUTED_TEXT}">{angle}°</span>'


def device_state(latest: dict) -> None:
    """The actuators as a quiet two-column list; only the LED row carries colour."""
    fan = latest["fan"]
    rows = [
        ("Mode", html.escape(MODES.get(latest["mode"]) or latest["mode"] or "–")),
        ("LED", _led(latest["led"])),
        ("Vent", _vent(latest["vent"])),
        ("Fan", "–" if fan is None else ("On" if fan else "Off")),
    ]
    status = latest["device_status"]
    if status:
        rows.append(("Actuated as", led_dot(status) + status if status in STATUS_COLORS else _words(status)))
    if latest["wrs"] is not None:
        rows.append(("WRS index", f'<span style="font-family:{MONO}">{latest["wrs"]:.1f}</span>'))
    cells = "".join(f'<span style="{MUTED_TEXT}">{name}</span><span>{value}</span>' for name, value in rows)
    st.html(
        '<div style="display:grid;grid-template-columns:max-content 1fr;column-gap:24px;row-gap:8px;font-size:14px">'
        f"{cells}</div>"
    )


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
