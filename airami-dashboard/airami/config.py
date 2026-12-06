from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
DB_PATH = DATA_DIR / "airami.db"
DATASET_PATH = DATA_DIR / "dataset.csv"
MODEL_DIR = ROOT / "models"

TIMEZONE = "Asia/Jakarta"

LABELS = ("AMAN", "BERESIKO", "BAHAYA")
# Baseline-relative scores (sg, sd, sv) keep the model valid across boots,
# because the firmware re-calibrates its MQ-2 and LDR baselines on every start.
FEATURES = ("temperature", "humidity", "sg", "sd", "sv")
MIN_DATASET_ROWS = 150

OFFLINE_AFTER_S = 15

COMMANDS = {
    "MODE_AUTO": "Auto mode",
    "MODE_MANUAL": "Manual mode",
    "ON": "All LEDs on",
    "OFF": "All LEDs off",
    "VENT_OPEN": "Open vent",
    "VENT_CLOSE": "Close vent",
}

# The actuator response the firmware applies for each class in AUTO mode.
ACTUATION = {
    "AMAN": {"led": "GREEN", "vent": "OPEN_CLEAN(180)", "servo_angle": 180, "fan": False},
    "BERESIKO": {"led": "YELLOW", "vent": "PART_CLOSE(90)", "servo_angle": 90, "fan": False},
    "BAHAYA": {"led": "RED", "vent": "CLOSED_SMOKE(0)", "servo_angle": 0, "fan": True},
}


@dataclass(frozen=True)
class MqttSettings:
    host: str
    port: int = 8883
    username: str = ""
    password: str = ""
    device: str = "esp32-lab-01"
    tls: bool = True
    ca_file: str | None = None

    @property
    def telemetry_topic(self) -> str:
        return f"iot/{self.device}/telemetry"

    @property
    def command_topic(self) -> str:
        return f"iot/{self.device}/cmd/led"


@dataclass(frozen=True)
class LlmSettings:
    base_url: str
    api_key: str
    model: str


@dataclass(frozen=True)
class TelegramSettings:
    token: str
    # Chats that may control the device and that receive alerts. Everyone else gets /status only.
    control_chat_ids: frozenset[int] = frozenset()


@dataclass(frozen=True)
class Settings:
    mqtt: MqttSettings | None = None
    llm: LlmSettings | None = None
    control_password: str | None = None
    telegram: TelegramSettings | None = None


def parse_settings(secrets: dict) -> Settings:
    mqtt = secrets.get("mqtt") or {}
    llm = secrets.get("llm") or {}
    dashboard = secrets.get("dashboard") or {}
    telegram = secrets.get("telegram") or {}
    return Settings(
        mqtt=MqttSettings(
            host=mqtt["host"],
            port=int(mqtt.get("port", 8883)),
            username=mqtt.get("username", ""),
            password=mqtt.get("password", ""),
            device=mqtt.get("device", "esp32-lab-01"),
            tls=bool(mqtt.get("tls", True)),
            ca_file=mqtt.get("ca_file") or None,
        )
        if mqtt.get("host")
        else None,
        llm=LlmSettings(
            base_url=llm["base_url"].rstrip("/"),
            api_key=llm.get("api_key", ""),
            model=llm["model"],
        )
        if llm.get("base_url") and llm.get("model")
        else None,
        control_password=dashboard.get("control_password") or None,
        telegram=TelegramSettings(
            token=telegram["token"],
            control_chat_ids=frozenset(int(chat_id) for chat_id in telegram.get("control_chat_ids", [])),
        )
        if telegram.get("token")
        else None,
    )
