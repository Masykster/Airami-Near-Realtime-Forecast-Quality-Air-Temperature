import pytest
import requests

from airami.config import TelegramSettings
from airami.forecast import Forecaster
from airami.link import Link
from airami.model import Predictor
from airami.store import Store
from airami.telegram_bot import CONTROL_COMMANDS, STALE_MESSAGE_S, TelegramBot, TelegramError

TOKEN = "123:secret-token"
ADMIN, STRANGER = 111, 222


class FakeResponse:
    def __init__(self, status=200, body=None):
        self.status_code = status
        self.body = body if body is not None else {"ok": True, "result": []}

    def json(self):
        return self.body


class FakeSession:
    def __init__(self, response=None, error=None):
        self.calls, self.response, self.error = [], response or FakeResponse(), error

    def post(self, url, json, timeout):
        if self.error:
            raise self.error
        self.calls.append((url, json))
        return self.response


class Clock:
    now = 1_000_000.0

    def __call__(self):
        return self.now


@pytest.fixture
def bot(tmp_path):
    link = Link(Store(tmp_path / "db.sqlite"), Predictor(tmp_path), None)
    sent = []
    link.send_command = lambda command: sent.append(command) or True
    bot = TelegramBot(
        TelegramSettings(TOKEN, frozenset({ADMIN})), link, Forecaster(tmp_path), session=FakeSession(), clock=Clock()
    )
    bot.sent_commands = sent
    return bot


def reading(prediction, ts=1_000_000.0, source="device", **extra):
    return {"ts": ts, "source": source, "prediction": prediction, "confidence": 0.9, "sg": 70.0, "temperature": 33.0, **extra}


def test_authorized_chats_control_the_device(bot):
    reply = bot.handle_message(ADMIN, "/vent_close@AiramiBot", Clock.now)
    assert bot.sent_commands == ["VENT_CLOSE"]
    assert reply.startswith("✅") and "MANUAL" in reply


def test_other_chats_are_read_only(bot):
    for command in CONTROL_COMMANDS:
        reply = bot.handle_message(STRANGER, command, Clock.now)
        assert reply.startswith("🔒") and str(STRANGER) in reply
    assert bot.sent_commands == []
    assert bot.handle_message(STRANGER, "/status", Clock.now) == "No telemetry has been received yet."


def test_commands_fail_clearly_without_mqtt(bot):
    bot.link.send_command = lambda command: False
    assert bot.handle_message(ADMIN, "/auto", Clock.now).startswith("❌")


def test_stale_messages_are_ignored(bot):
    assert bot.handle_message(ADMIN, "/vent_open", Clock.now - STALE_MESSAGE_S - 1) is None
    assert bot.sent_commands == []


def test_status_reports_stored_readings(bot):
    bot.link.store.insert(
        {**reading("AMAN", ts=Clock.now - 5), "humidity": 60.0, "mq2": 950.0, "light": 1800.0, "inference": "edge",
         "mode": "AUTO", "led": "GREEN", "vent": "OPEN_CLEAN(180)", "fan": 0}
    )
    status = bot.status_text()
    assert "AMAN" in status and "on the ESP32" in status and "33.0 °C" in status and "Offline" not in status
    Clock.now += 120
    assert "Offline" in bot.status_text()
    Clock.now -= 120


def test_alerts_fire_on_transitions_only(bot):
    assert bot.alerts_for(reading("AMAN")) == []
    danger = bot.alerts_for(reading("BAHAYA", vent="CLOSED_SMOKE(0)", fan=1))
    assert len(danger) == 1 and "BAHAYA" in danger[0] and "CLOSED_SMOKE(0)" in danger[0]
    assert bot.alerts_for(reading("BAHAYA")) == []
    clear = bot.alerts_for(reading("AMAN"))
    assert len(clear) == 1 and "All clear" in clear[0]
    # Flapping straight back is held by the cooldown.
    assert bot.alerts_for(reading("BAHAYA")) == []


def test_simulated_alerts_are_labelled(bot):
    alert = bot.alerts_for(reading("BAHAYA", source="sim"))[0]
    assert alert.startswith("🧪 <b>SIMULATION</b>")


def test_api_errors_never_expose_the_token(bot):
    bot.session = FakeSession(error=requests.ConnectionError(f"https://api.telegram.org/bot{TOKEN}/sendMessage"))
    with pytest.raises(TelegramError) as raised:
        bot.send(ADMIN, "hi")
    assert TOKEN not in str(raised.value)
    bot.session = FakeSession(FakeResponse(401, {"ok": False}))
    with pytest.raises(TelegramError) as raised:
        bot.send(ADMIN, "hi")
    assert raised.value.fatal


def test_alerts_go_to_control_chats_as_html(bot):
    bot.broadcast("<b>test</b>")
    url, body = bot.session.calls[0]
    assert url.endswith("/sendMessage") and body["chat_id"] == ADMIN and body["parse_mode"] == "HTML"


def test_polling_skips_the_backlog_and_answers_new_messages(bot):
    class ScriptedSession:
        def __init__(self, bot):
            self.bot, self.calls = bot, []

        def post(self, url, json, timeout):
            method = url.rsplit("/", 1)[1]
            self.calls.append((method, json))
            if method == "getUpdates" and json["offset"] == -1:
                return FakeResponse(body={"ok": True, "result": [{"update_id": 41}]})
            if method == "getUpdates":
                self.bot.stop()
                message = {"chat": {"id": ADMIN}, "text": "/led_on", "date": Clock.now}
                return FakeResponse(body={"ok": True, "result": [{"update_id": 42, "message": message}]})
            return FakeResponse()

    bot.session = ScriptedSession(bot)
    bot._poll_loop()
    methods = [method for method, _ in bot.session.calls]
    assert methods == ["setMyCommands", "getUpdates", "getUpdates", "sendMessage"]
    assert bot.session.calls[2][1]["offset"] == 42
    assert bot.sent_commands == ["ON"] and bot._offset == 43
