import logging

import streamlit as st

from airami.simulator import SCENARIOS
from airami.ui import link, settings, telegram_bot

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

st.set_page_config(page_title="Airami Dashboard", page_icon=":material/air:", layout="wide")
st.logo(":material/air:", size="large")
# Live figures keep their width while they update.
st.html("<style>[data-testid='stMetricValue'],[data-testid='stMetricDelta']{font-variant-numeric:tabular-nums}</style>")

navigation = st.navigation(
    [
        st.Page("views/live.py", title="Live", icon=":material/monitoring:", default=True),
        st.Page("views/history.py", title="History", icon=":material/timeline:"),
        st.Page("views/dataset.py", title="Dataset", icon=":material/dataset:"),
        st.Page("views/model.py", title="Model", icon=":material/model_training:"),
        st.Page("views/assistant.py", title="Assistant", icon=":material/smart_toy:"),
    ]
)

runtime = link()
bot = telegram_bot()


def connection_lines() -> tuple[str, str]:
    """One quiet line per link; colour only when something is wrong."""
    if settings().mqtt is None:
        mqtt = ":gray[:material/cloud_off: MQTT · not configured]", "MQTT: add an [mqtt] section to secrets.toml (see README)"
    elif runtime.mqtt_connected:
        mqtt = ":material/cloud_done: MQTT · connected", f"MQTT: subscribed to `{settings().mqtt.telemetry_topic}`"
    else:
        mqtt = ":red[:material/cloud_off: MQTT · disconnected]", f"MQTT: {runtime.mqtt_error or 'reconnecting'}"

    if bot is None:
        telegram = ":gray[:material/send: Telegram · not configured]", "Telegram: no bot token in secrets.toml"
    elif bot.error:
        telegram = ":red[:material/error: Telegram · error]", f"Telegram: {bot.error}"
    elif bot.polling:
        telegram = ":material/send: Telegram · online", f"Telegram: {len(bot.settings.control_chat_ids)} control chat(s)"
    else:
        telegram = ":gray[:material/send: Telegram · starting]", "Telegram: starting"
    return f"{mqtt[0]}  \n{telegram[0]}", f"{mqtt[1]}  \n{telegram[1]}"


with st.sidebar:
    st.caption("Airami v3 · indoor smoke-exposure monitor")

    if runtime.recording_label:
        st.error(f"Recording ESP32 readings as **{runtime.recording_label}**", icon=":material/fiber_manual_record:")

    st.caption("Connections")
    lines, details = connection_lines()
    st.markdown(lines, help=details)

    st.caption("Simulation")
    simulate = st.toggle("Virtual device", value=runtime.simulator.running, help="Feeds the dashboard from a virtual device")
    if simulate and not runtime.simulator.running:
        runtime.simulator.start()
    elif not simulate and runtime.simulator.running:
        runtime.simulator.stop()
    if simulate:
        runtime.simulator.scenario = st.selectbox(
            "Scenario", list(SCENARIOS), index=list(SCENARIOS).index(runtime.simulator.scenario)
        )

navigation.run()
