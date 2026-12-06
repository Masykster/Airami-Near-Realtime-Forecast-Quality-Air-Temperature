"""Background data link shared by every dashboard session: receives telemetry from
MQTT or the simulator, runs the model on it, and stores the result."""

import json
import logging
import math
import ssl
import time
from collections.abc import Callable

import paho.mqtt.client as mqtt

from airami.config import ACTUATION, COMMANDS, LABELS, MqttSettings
from airami.model import Prediction, Predictor
from airami.simulator import Simulator
from airami.store import Store

log = logging.getLogger(__name__)

NUMBER_FIELDS = ("temperature", "humidity", "light", "mq2", "sg", "sd", "st", "sh", "sv", "wrs", "servo_angle")
TEXT_FIELDS = {"status": "device_status", "led": "led", "vent": "vent", "mode": "mode", "engine": "engine", "model": "device_model"}


def parse_telemetry(payload) -> dict | None:
    """Keep only well-typed known fields from an untrusted telemetry message."""
    if not isinstance(payload, dict):
        return None
    row = {}
    for name in NUMBER_FIELDS:
        value = payload.get(name)
        if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value):
            row[name] = float(value)
    for name, column in TEXT_FIELDS.items():
        value = payload.get(name)
        if isinstance(value, str) and len(value) <= 40:
            row[column] = value
    if isinstance(payload.get("fan"), bool):
        row["fan"] = int(payload["fan"])
    edge = _edge_prediction(payload)
    if edge:
        row["edge_prediction"] = edge
    return row or None


def _edge_prediction(payload: dict) -> Prediction | None:
    """The classification the ESP32 made itself, if the message carries a well-formed one."""
    label, confidence, probabilities = payload.get("prediction"), payload.get("confidence"), payload.get("probabilities")
    if label not in LABELS or not isinstance(confidence, (int, float)) or isinstance(confidence, bool):
        return None
    if not isinstance(probabilities, dict) or set(probabilities) != set(LABELS):
        return None
    if not all(isinstance(p, (int, float)) and 0 <= p <= 1 for p in probabilities.values()) or not 0 <= confidence <= 1:
        return None
    return Prediction(label, float(confidence), {name: float(probabilities[name]) for name in LABELS})


class Link:
    def __init__(self, store: Store, predictor: Predictor, mqtt_settings: MqttSettings | None):
        self.store = store
        self.predictor = predictor
        self.mqtt_settings = mqtt_settings
        self.recording_label: str | None = None
        self.listeners: list[Callable[[dict], None]] = []
        self.mqtt_connected = False
        self.mqtt_error: str | None = None
        self.simulator = Simulator(lambda payload: self.ingest(payload, "sim"))
        self._client: mqtt.Client | None = None
        if mqtt_settings:
            self._start_mqtt(mqtt_settings)

    def ingest(self, payload, source: str) -> dict | None:
        row = parse_telemetry(payload)
        if row is None:
            return None
        row.update(ts=time.time(), source=source)
        # The device's own (edge) prediction drives its actuators, so it is the one recorded.
        edge = row.pop("edge_prediction", None) if source == "device" else None
        prediction = edge or self.predictor.predict(row)
        if prediction:
            row.update(
                prediction=prediction.label,
                confidence=prediction.confidence,
                probabilities=json.dumps(prediction.probabilities),
                inference="edge" if edge else "dashboard",
            )
            if source == "sim":
                # The virtual device obeys the model, as the edge firmware does in AUTO mode.
                actuation = ACTUATION[prediction.label]
                row.update(actuation, fan=int(actuation["fan"]), mode="SIM")
        # Only real sensor readings may be labelled: the guideline forbids dummy training data.
        if source == "device" and self.recording_label:
            row["label"] = self.recording_label
        self.store.insert(row)
        for listener in self.listeners:
            try:
                listener(row)
            except Exception:
                log.exception("Telemetry listener failed")
        return row

    def send_command(self, command: str) -> bool:
        if command not in COMMANDS or self._client is None or not self.mqtt_connected:
            return False
        info = self._client.publish(self.mqtt_settings.command_topic, command, qos=1)
        return info.rc == mqtt.MQTT_ERR_SUCCESS

    def _start_mqtt(self, settings: MqttSettings) -> None:
        client = mqtt.Client(
            callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
            client_id=f"airami-dashboard-{int(time.time())}",
        )
        if settings.username:
            client.username_pw_set(settings.username, settings.password)
        if settings.tls:
            client.tls_set(ca_certs=settings.ca_file, cert_reqs=ssl.CERT_REQUIRED)
        client.on_connect = self._on_connect
        client.on_disconnect = self._on_disconnect
        client.on_message = self._on_message
        client.reconnect_delay_set(min_delay=1, max_delay=30)
        try:
            client.connect_async(settings.host, settings.port, keepalive=30)
            client.loop_start()
        except Exception as err:
            self.mqtt_error = str(err)
            log.warning("MQTT start failed: %s", err)
            return
        self._client = client

    def _on_connect(self, client, userdata, flags, reason_code, properties):
        if reason_code.is_failure:
            self.mqtt_connected = False
            self.mqtt_error = str(reason_code)
            return
        self.mqtt_connected = True
        self.mqtt_error = None
        client.subscribe(self.mqtt_settings.telemetry_topic, qos=0)

    def _on_disconnect(self, client, userdata, flags, reason_code, properties):
        self.mqtt_connected = False
        if reason_code.is_failure:
            self.mqtt_error = str(reason_code)

    def _on_message(self, client, userdata, message):
        try:
            payload = json.loads(message.payload)
        except ValueError:
            log.warning("Ignoring non-JSON telemetry")
            return
        self.ingest(payload, "device")
