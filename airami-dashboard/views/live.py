import json
import time

import pandas as pd
import streamlit as st

from airami.config import COMMANDS, LABELS, OFFLINE_AFTER_S, TIMEZONE
from airami.model import load_metrics
from airami.ui import condition_label, controls_unlocked, device_state, forecaster, led_panel, link, trend_chart

runtime = link()

# (column, label, unit, decimals, delta colour): a rise in heat or gas is the bad direction.
SENSORS = [
    ("temperature", "Temperature", " °C", 1, "inverse"),
    ("humidity", "Humidity", " %", 0, "off"),
    ("mq2", "Gas · MQ-2 ADC", "", 0, "inverse"),
    ("light", "Light · LDR ADC", "", 0, "off"),
]
COMMAND_GROUPS = {
    "Mode": (":material/tune:", ("MODE_AUTO", "MODE_MANUAL")),
    "LEDs": (":material/lightbulb:", ("ON", "OFF")),
    "Vent": (":material/window:", ("VENT_OPEN", "VENT_CLOSE")),
}

st.header("Live monitor", anchor=False)


def local_time(ts: float) -> pd.Timestamp:
    return pd.Timestamp(ts, unit="s", tz="UTC").tz_convert(TIMEZONE)


def change(value: float, before: float, unit: str, digits: int, reference: str) -> tuple[str, bool]:
    """A delta that names what it compares to; False when it rounds to no change."""
    difference = round(value - before, digits)
    if difference == 0:
        return f"no change vs {reference}", False
    return f"{difference:+.{digits}f}{unit} vs {reference}", True


def sensor_row(latest: dict, recent: pd.DataFrame) -> None:
    minute_ago = recent[recent["ts"] <= latest["ts"] - 60]
    for column, (name, label, unit, digits, delta_color) in zip(st.columns(4), SENSORS):
        value = latest[name]
        before = None if minute_ago.empty else minute_ago[name].iloc[-1]
        delta, moved = None, False
        if value is not None and before is not None and not pd.isna(before):
            delta, moved = change(value, before, unit, digits, "1 min ago")
        column.metric(
            label,
            "–" if value is None else f"{value:.{digits}f}{unit}",
            delta,
            delta_color=delta_color if moved else "off",
            delta_arrow="auto" if moved else "off",
            border=True,
        )


@st.fragment(run_every="2s")
def live_panel():
    latest = runtime.store.latest()
    if latest is None:
        st.info("Waiting for telemetry. Power on the ESP32 or turn on the virtual device in the sidebar.")
        return

    age = time.time() - latest["ts"]
    source = "Simulation" if latest["source"] == "sim" else "ESP32"
    if age > OFFLINE_AFTER_S:
        st.warning(f"{source} offline, last reading {age:.0f} s ago", icon=":material/signal_disconnected:")
    else:
        st.caption(f":material/sensors: {source} · updated {age:.0f} s ago")

    recent = runtime.store.history(time.time() - 600, source=latest["source"])
    forecast = forecaster().predict(recent)
    trained = load_metrics()

    status_col, device_col = st.columns([3, 2])
    with status_col, st.container(border=True, height="stretch"):
        if latest["prediction"]:
            led_panel(
                latest["prediction"],
                latest["confidence"],
                json.loads(latest["probabilities"]),
                "classified on the ESP32" if latest["inference"] == "edge" else "classified by the dashboard",
            )
            if trained and trained["synthetic"]:
                st.caption(":material/science: Model trained on synthetic data, for development only")
        else:
            st.markdown("#### No prediction")
            st.caption("Train a model on the Model page. Predictions appear for new readings once it exists.")

    with device_col, st.container(border=True):
        st.markdown("#### Device state")
        device_state(latest)
        if latest["engine"] == "wrs-fallback":
            st.warning("No edge_model.py on the ESP32, so it uses the WRS rule fallback", icon=":material/memory:")
        elif latest["device_model"] and trained and trained["trained_at"] != latest["device_model"]:
            st.warning(
                "The ESP32 runs an older model than the dashboard. Export it on the Model page and upload it.",
                icon=":material/sync_problem:",
            )

    sensor_row(latest, recent)

    with st.container(border=True):
        st.markdown("#### Forecast · in 5 minutes")
        if forecast is None:
            st.caption("Needs a trained forecast model (Model page) and 2 minutes of continuous readings")
        else:
            label_col, temperature_col, gas_col = st.columns(3)
            with label_col:
                condition_label(forecast.label, forecast.confidence)
            temperature, sg = forecast.values["temperature"], forecast.values["sg"]
            for column, label, value, now, unit, digits in [
                (temperature_col, "Temperature", temperature, latest["temperature"], " °C", 1),
                (gas_col, "Gas score · SG", sg, latest["sg"], "", 0),
            ]:
                delta, moved = change(value, now, unit, digits, "now")
                column.metric(
                    label,
                    f"{value:.{digits}f}{unit}",
                    delta,
                    delta_color="inverse" if moved else "off",
                    delta_arrow="auto" if moved else "off",
                )
            if latest["prediction"] and LABELS.index(forecast.label) > LABELS.index(latest["prediction"]):
                st.warning(f"Forecast to worsen to {forecast.label} within 5 minutes", icon=":material/trending_up:")

    at = local_time(forecast.at_ts) if forecast else None
    st.plotly_chart(
        trend_chart(
            recent,
            "sg",
            "Gas score (SG, 0-100), last 10 minutes",
            height=320,
            lead=True,
            forecast=(at, forecast.values["sg"]) if forecast else None,
            conditions=True,
        ),
        key="sg",
    )
    temperature_col, humidity_col, gas_col = st.columns(3)
    temperature_col.plotly_chart(
        trend_chart(
            recent,
            "temperature",
            "Temperature (°C)",
            unit=" °C",
            digits=1,
            forecast=(at, forecast.values["temperature"]) if forecast else None,
        ),
        key="t",
    )
    humidity_col.plotly_chart(trend_chart(recent, "humidity", "Humidity (%)", unit=" %"), key="h")
    gas_col.plotly_chart(trend_chart(recent, "mq2", "Gas sensor (MQ-2, ADC)"), key="g")


live_panel()

st.subheader("Device control", anchor=False)
if runtime.mqtt_settings is None:
    st.caption("Commands need an MQTT connection. Configure it in `.streamlit/secrets.toml`.")
elif controls_unlocked():
    st.caption("Any manual command switches the device to MANUAL. It returns to AUTO after 5 minutes.")
    for column, (group, (icon, commands)) in zip(st.columns(len(COMMAND_GROUPS)), COMMAND_GROUPS.items()):
        with column, st.container(border=True):
            st.caption(f"{icon} {group}")
            for button_col, command in zip(st.columns(len(commands)), commands):
                if button_col.button(COMMANDS[command], key=command, width="stretch", disabled=not runtime.mqtt_connected):
                    if runtime.send_command(command):
                        st.toast(f"Sent {command}")
                    else:
                        st.toast(f"Could not send {command}: MQTT is not connected")
