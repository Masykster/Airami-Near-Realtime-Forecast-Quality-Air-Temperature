"""Virtual device that produces firmware-shaped telemetry for the staged scenarios of the
data-collection protocol. It feeds simulation mode (live, source="sim") and the synthetic
development dataset (airami.synthetic). Neither ever enters the real training dataset."""

import math
import random
import threading
from collections.abc import Callable
from dataclasses import dataclass

# Firmware constants (main.py, AIRAMI v3) so simulated scores match the device's.
TEMP_MIN_C, TEMP_MAX_C = 28.0, 45.0
RH_WET, RH_DRY = 60.0, 20.0
MQ2_BASELINE, MQ2_SPAN = 900.0, 1800.0
LDR_BASELINE, LDR_DROP_RATIO = 1800.0, 0.60
MQ2_RATE_REFERENCE = 120.0
WEIGHTS = {"sg": 0.55, "sd": 0.20, "st": 0.10, "sh": 0.05, "sv": 0.10}


@dataclass(frozen=True)
class Scenario:
    label: str
    targets: dict[str, float]


# Staged conditions and their protocol labels. The LDR reads higher when darker (physical module).
SCENARIOS = {
    "Clean air": Scenario("AMAN", {"temperature": 29.0, "humidity": 65.0, "mq2": 950.0, "light": 1800.0}),
    "Incense": Scenario("BERESIKO", {"temperature": 29.5, "humidity": 63.0, "mq2": 1600.0, "light": 1950.0}),
    "Mosquito coil (far)": Scenario("BERESIKO", {"temperature": 29.5, "humidity": 62.0, "mq2": 1450.0, "light": 1900.0}),
    "Hair dryer": Scenario("BERESIKO", {"temperature": 40.0, "humidity": 35.0, "mq2": 1000.0, "light": 1800.0}),
    "Mosquito coil (close)": Scenario("BAHAYA", {"temperature": 30.5, "humidity": 60.0, "mq2": 2300.0, "light": 2300.0}),
    "Smoke box": Scenario("BAHAYA", {"temperature": 33.0, "humidity": 50.0, "mq2": 2900.0, "light": 2700.0}),
}
CLEAN = SCENARIOS["Clean air"].targets

NOISE = {"temperature": 0.2, "humidity": 0.8, "mq2": 20.0, "light": 15.0}
# Seconds for each reading to cover ~63% of the way to a new condition. The DHT11 and room air
# respond slowly; MQ-2 rises fast and clears slowly as smoke disperses.
TIME_CONSTANT_S = {"temperature": 90.0, "humidity": 60.0, "light": 15.0, "mq2_rise": 25.0, "mq2_fall": 80.0}


def _clamp(value: float) -> float:
    return max(0.0, min(100.0, value))


def device_scores(temperature: float, humidity: float, light: float, mq2: float, previous_mq2: float | None, dt: float) -> dict:
    """The firmware's calc_ST/SH/SV/SG/SD/WRS for a physical (dark-high) LDR."""
    scores = {
        "st": _clamp((temperature - TEMP_MIN_C) * 100.0 / (TEMP_MAX_C - TEMP_MIN_C)),
        "sh": _clamp((RH_WET - humidity) * 100.0 / (RH_WET - RH_DRY)),
        "sv": _clamp(max(0.0, light - LDR_BASELINE) * 100.0 / (LDR_BASELINE * LDR_DROP_RATIO)),
        "sg": _clamp((mq2 - MQ2_BASELINE) * 100.0 / MQ2_SPAN),
        "sd": 0.0
        if previous_mq2 is None or dt <= 0
        else _clamp(max(0.0, mq2 - previous_mq2) * 100.0 / (MQ2_RATE_REFERENCE * dt)),
    }
    scores["wrs"] = sum(WEIGHTS[name] * scores[name] for name in WEIGHTS)
    return scores


class Simulator:
    def __init__(self, emit: Callable[[dict], None] | None = None, interval: float = 2.5, rng: random.Random | None = None):
        self.emit = emit
        self.interval = interval
        self.rng = rng or random.Random()
        self.scenario = "Clean air"
        self.readings = dict(CLEAN)
        self._previous_mq2: float | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        if self.running:
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="airami-simulator", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _run(self) -> None:
        while not self._stop.wait(self.interval):
            self.emit(self.step())

    def step(self, targets: dict[str, float] | None = None) -> dict:
        """Advance one interval: each reading relaxes toward the targets with its own time
        constant, plus sensor noise. Defaults to the current scenario's targets."""
        targets = targets or SCENARIOS[self.scenario].targets
        for name, goal in targets.items():
            current = self.readings[name]
            if name == "mq2":
                tau = TIME_CONSTANT_S["mq2_rise" if goal > current else "mq2_fall"]
            else:
                tau = TIME_CONSTANT_S[name]
            alpha = 1 - math.exp(-self.interval / tau)
            self.readings[name] = current + alpha * (goal - current) + self.rng.gauss(0, NOISE[name])
        r = self.readings
        payload = {
            "temperature": round(r["temperature"], 1),
            "humidity": round(r["humidity"]),
            "light": round(r["light"]),
            "mq2": round(r["mq2"]),
        }
        scores = device_scores(r["temperature"], r["humidity"], r["light"], r["mq2"], self._previous_mq2, self.interval)
        self._previous_mq2 = r["mq2"]
        payload.update({name: round(value, 1) for name, value in scores.items()})
        return payload
