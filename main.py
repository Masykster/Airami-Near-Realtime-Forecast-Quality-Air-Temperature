# AIRAMI v1.0 - ESP32 MicroPython
# WRS = 0.55*SG + 0.20*SD + 0.10*ST + 0.05*SH + 0.10*SV
#
# Wokwi hardware: ESP32, DHT22 (simulation stand-in for DHT11), LDR, MQ-2,
# SSD1306 OLED, servo, buzzer, 3 status LEDs, blue fan-dummy LED.
#
# IMPORTANT:
# SG and SD are relative MQ-2 response features, NOT ppm, PM2.5, or CO2.
# SV is a relative light-reduction proxy, NOT measured visibility.
# Weights, breakpoints and thresholds are AIRAMI prototype design parameters,
# requiring calibration and experimental validation before real-world claims.
#
# REAL HARDWARE NOTES:
# - MQ-2 AOUT must go through a 10k (top) / 20k (bottom to GND) divider
#   before GPIO35. This scales ADC counts by about 2/3 versus a direct read,
#   so re-measure MQ2_REFERENCE_SPAN_DEFAULT on the real build.
# - Servo and fan are powered from the 5V adaptor, never from the ESP32 pin.
#   The fan is switched by an NPN transistor on GPIO23 (1k base resistor,
#   flyback diode across the fan).
# - Set MQ2_WARMUP_S = 180 on real hardware.

import time
from machine import Pin, ADC, PWM, SoftI2C
import dht
import framebuf

# ---------------- PIN MAP ----------------
PIN_DHT = 15
PIN_LDR = 34       # ADC1 input
PIN_MQ2 = 35       # ADC1 input
PIN_LED_RED = 2
PIN_LED_YELLOW = 4
PIN_LED_GREEN = 5
PIN_FAN_DUMMY = 23  # Wokwi: blue LED. Real hardware: transistor base via 1k.
PIN_SERVO = 18
PIN_BUZZER = 19
PIN_OLED_SCL = 22
PIN_OLED_SDA = 21

# ---------------- MODEL SETTINGS ----------------
SAMPLE_INTERVAL_MS = 2500
FILTER_WINDOW = 5

# MQ-2 heater warm-up before baseline calibration (seconds).
# 0 for Wokwi simulation, about 180 for the real sensor.
MQ2_WARMUP_S = 0

# Baseline calibration: keep the simulated environment clean/stable at boot.
CALIBRATION_SAMPLES = 12
CALIBRATION_DELAY_MS = 200

# DHT read tolerance: alarm only after this many consecutive failed reads.
MAX_DHT_FAILS = 3

# Feature reference points; calibrate these from repeatable experiments.
TEMP_MIN_C = 28.0
TEMP_MAX_C = 45.0
RH_WET = 60.0
RH_DRY = 20.0

# MQ-2: reference ADC is a measured high-response test point, not ADC full-scale.
# This provisional offset is used only if the calibration test is not performed.
MQ2_REFERENCE_SPAN_DEFAULT = 1800.0
# SD reaches 100 when filtered ADC rises by this many counts per second.
MQ2_RATE_REFERENCE_ADC_PER_SEC = 120.0

# LDR: reference drop is a measured darkened/smoke-test condition.
# If no separate dark reference is captured, default drop = 60% of baseline.
LDR_DROP_REFERENCE_RATIO = 0.60
# True: ADC value falls when light is reduced (Wokwi behaviour).
# Set False if the real LDR module reads higher in the dark.
LDR_DARK_LOWERS_ADC = True

# Servo pulse range as duty (0..1023 at 50 Hz). Narrower than 0.5-2.5 ms to
# avoid straining the S3003 at its mechanical end stops. Widen only if needed.
SERVO_MIN_DUTY = 31    # about 0.6 ms
SERVO_MAX_DUTY = 123   # about 2.4 ms

# AIRAMI WRS v1.0 weights (sum = 1.00)
W_SG = 0.55
W_SD = 0.20
W_ST = 0.10
W_SH = 0.05
W_SV = 0.10

# Classification thresholds: initial design thresholds, validate experimentally.
RISK_THRESHOLD = 30.0
DANGER_THRESHOLD = 60.0
# Hysteresis thresholds for recovery.
RISK_CLEAR_THRESHOLD = 27.0
DANGER_CLEAR_THRESHOLD = 57.0
OVERRIDE_THRESHOLD = 85.0

# ---------------- ADC / GPIO ----------------
def make_adc(gpio):
    adc = ADC(Pin(gpio))
    adc.atten(ADC.ATTN_11DB)
    adc.width(ADC.WIDTH_12BIT)
    return adc

ldr_adc = make_adc(PIN_LDR)
mq2_adc = make_adc(PIN_MQ2)

led_red = Pin(PIN_LED_RED, Pin.OUT, value=0)
led_yellow = Pin(PIN_LED_YELLOW, Pin.OUT, value=0)
led_green = Pin(PIN_LED_GREEN, Pin.OUT, value=0)
fan_dummy = Pin(PIN_FAN_DUMMY, Pin.OUT, value=0)

# Wokwi uses DHT22. For physical DHT11, replace dht.DHT22 with dht.DHT11.
dht_sensor = dht.DHT22(Pin(PIN_DHT))

# duty=0 at creation so the servo and buzzer start silent and still.
servo_pwm = PWM(Pin(PIN_SERVO), freq=50, duty=0)
buzzer_pwm = PWM(Pin(PIN_BUZZER), freq=1200, duty=0)

i2c = SoftI2C(scl=Pin(PIN_OLED_SCL), sda=Pin(PIN_OLED_SDA), freq=400000)

# ---------------- SSD1306 DRIVER (128x64) ----------------
class SSD1306(framebuf.FrameBuffer):
    def __init__(self, width, height, bus, address=0x3C):
        self.width = width
        self.height = height
        self.bus = bus
        self.address = address
        self.buffer = bytearray(width * height // 8)
        super().__init__(self.buffer, width, height, framebuf.MONO_VLSB)
        self._init()

    def _cmd(self, cmd):
        self.bus.writeto(self.address, bytes([0x80, cmd]))

    def _init(self):
        for cmd in (
            0xAE, 0x20, 0x00, 0x40, 0xA1, 0xA8, self.height - 1,
            0xC8, 0xD3, 0x00, 0xDA, 0x12, 0xD5, 0x80, 0xD9, 0xF1,
            0xDB, 0x30, 0x81, 0x7F, 0xA4, 0xA6, 0x8D, 0x14, 0xAF
        ):
            self._cmd(cmd)
        self.fill(0)
        self.show()

    def show(self):
        for cmd in (0x21, 0, self.width - 1, 0x22, 0, self.height // 8 - 1):
            self._cmd(cmd)
        self.bus.writeto(self.address, b"\x40" + self.buffer)

# The OLED is optional: if it is missing or the I2C bus fails, the monitor
# keeps running and only the display is lost.
try:
    oled = SSD1306(128, 64, i2c)
except OSError as e:
    print("OLED init error:", e)
    oled = None

# ---------------- STATE ----------------
buffers = {"temp": [], "rh": [], "ldr": [], "mq2": []}
baseline_mq2 = 0.0
baseline_ldr = 0.0
mq2_reference_adc = 0.0
ldr_reference_drop = 0.0
previous_mq2 = None
previous_sample_ms = None
current_status = "AMAN"
servo_angle_current = None
dht_fail_count = 0

# Neutral defaults: a failed first DHT read must not look like a dry fire day.
temp_c = TEMP_MIN_C
rh = RH_WET
ldr_value = 0.0
mq2_value = 0.0
ST = SH = SV = SG = SD = WRS = 0.0

# ---------------- HELPERS ----------------
def clamp(x, lo=0.0, hi=100.0):
    return max(lo, min(hi, x))

def avg(buffer, value):
    buffer.append(value)
    if len(buffer) > FILTER_WINDOW:
        buffer.pop(0)
    return sum(buffer) / len(buffer)

def set_servo(angle):
    global servo_angle_current
    angle = int(max(0, min(180, angle)))
    if angle == servo_angle_current:
        return
    servo_angle_current = angle
    span = SERVO_MAX_DUTY - SERVO_MIN_DUTY
    servo_pwm.duty(int(SERVO_MIN_DUTY + (angle / 180.0) * span))

def set_buzzer(enabled):
    if enabled:
        buzzer_pwm.freq(1500)
        buzzer_pwm.duty(512)
    else:
        buzzer_pwm.duty(0)

def set_leds(status):
    led_red.value(1 if status == "BAHAYA" else 0)
    led_yellow.value(1 if status == "BERESIKO" else 0)
    led_green.value(1 if status == "AMAN" else 0)

def apply_outputs(status):
    set_leds(status)
    if status == "AMAN":
        set_servo(180)       # window open
        fan_dummy.value(0)
        set_buzzer(False)
    elif status == "BERESIKO":
        set_servo(90)        # partly closed
        fan_dummy.value(0)
        set_buzzer(False)
    else:
        set_servo(0)         # window closed
        fan_dummy.value(1)   # fan on (dummy LED in Wokwi)
        set_buzzer(True)

def oled_message(lines):
    # 8x8 font on a 128 px wide screen: 16 characters per line, 8 lines.
    if oled is None:
        return
    try:
        oled.fill(0)
        for i, line in enumerate(lines[:8]):
            oled.text(str(line)[:16], 0, i * 8)
        oled.show()
    except OSError as e:
        print("OLED error:", e)

def warmup_mq2():
    if MQ2_WARMUP_S <= 0:
        return
    for remaining in range(MQ2_WARMUP_S, 0, -1):
        if remaining % 5 == 0:
            oled_message(["AIRAMI v1.0", "Pemanasan MQ-2", "Sisa: {} s".format(remaining)])
        time.sleep(1)

def calibrate():
    global baseline_mq2, baseline_ldr, mq2_reference_adc, ldr_reference_drop
    oled_message(["AIRAMI v1.0", "Kalibrasi...", "Udara harus", "bersih"])
    total_mq = 0
    total_ldr = 0
    for _ in range(CALIBRATION_SAMPLES):
        total_mq += mq2_adc.read()
        total_ldr += ldr_adc.read()
        time.sleep_ms(CALIBRATION_DELAY_MS)

    baseline_mq2 = total_mq / CALIBRATION_SAMPLES
    baseline_ldr = total_ldr / CALIBRATION_SAMPLES

    # Initial reference spans are provisional. Replace with measured values
    # from controlled calibration trials for reproducible experiments.
    mq2_reference_adc = min(4095.0, baseline_mq2 + MQ2_REFERENCE_SPAN_DEFAULT)
    ldr_reference_drop = max(1.0, baseline_ldr * LDR_DROP_REFERENCE_RATIO)

    print("BASELINE MQ2 ADC:", baseline_mq2)
    print("BASELINE LDR ADC:", baseline_ldr)
    print("MQ2 reference ADC:", mq2_reference_adc)
    print("LDR reference drop:", ldr_reference_drop)
    print("NOTE: relative indices only; not ppm or visibility in meters.")

def read_dht():
    # Returns (temp, rh), or None for a tolerated failed read.
    # Raises OSError after MAX_DHT_FAILS consecutive failures.
    global dht_fail_count
    try:
        dht_sensor.measure()
        t = dht_sensor.temperature()
        h = dht_sensor.humidity()
        dht_fail_count = 0
        return t, h
    except OSError as e:
        dht_fail_count += 1
        print("DHT read failed ({}/{}): {}".format(dht_fail_count, MAX_DHT_FAILS, e))
        if dht_fail_count >= MAX_DHT_FAILS:
            raise
        return None

# ---------------- FIVE FEATURE EQUATIONS ----------------
def calc_ST(temp):
    # ST = clamp((T - 28) / (45 - 28) * 100)
    return clamp((temp - TEMP_MIN_C) * 100.0 / (TEMP_MAX_C - TEMP_MIN_C))

def calc_SH(humidity):
    # SH = clamp((60 - RH) / (60 - 20) * 100)
    return clamp((RH_WET - humidity) * 100.0 / (RH_WET - RH_DRY))

def calc_SV(ldr_now):
    # SV = clamp(light_drop / LDR_REFERENCE_DROP * 100)
    if LDR_DARK_LOWERS_ADC:
        drop = baseline_ldr - ldr_now
    else:
        drop = ldr_now - baseline_ldr
    return clamp(drop * 100.0 / ldr_reference_drop)

def calc_SG(mq2_now):
    # SG = clamp((ADC_now - ADC0) / (ADC_ref - ADC0) * 100)
    denominator = max(1.0, mq2_reference_adc - baseline_mq2)
    return clamp((mq2_now - baseline_mq2) * 100.0 / denominator)

def calc_SD(mq2_now, mq2_prev, dt_seconds):
    # SD = clamp(max(0, ADC_now - ADC_prev) / (Rref * dt) * 100)
    if mq2_prev is None or dt_seconds <= 0:
        return 0.0
    rise = max(0.0, mq2_now - mq2_prev)
    return clamp(rise * 100.0 /
                 (MQ2_RATE_REFERENCE_ADC_PER_SEC * dt_seconds))

def calc_WRS():
    # WRS = 0.55*SG + 0.20*SD + 0.10*ST + 0.05*SH + 0.10*SV
    return (W_SG * SG + W_SD * SD + W_ST * ST +
            W_SH * SH + W_SV * SV)

# ---------------- CLASSIFICATION ----------------
def classify(score, old_status, sg, sd):
    # High MQ2 response or rapid rise has priority.
    if sg >= OVERRIDE_THRESHOLD or sd >= OVERRIDE_THRESHOLD:
        return "BAHAYA"

    # Escalation thresholds.
    if score >= DANGER_THRESHOLD:
        return "BAHAYA"
    if score >= RISK_THRESHOLD:
        return "BERESIKO"

    # Hysteresis on recovery.
    if old_status == "BAHAYA" and score >= DANGER_CLEAR_THRESHOLD:
        return "BAHAYA"
    if old_status in ("BAHAYA", "BERESIKO") and score >= RISK_CLEAR_THRESHOLD:
        return "BERESIKO"
    return "AMAN"

# ---------------- READ / PROCESS ----------------
def read_process():
    global temp_c, rh, ldr_value, mq2_value
    global ST, SH, SV, SG, SD, WRS, current_status
    global previous_mq2, previous_sample_ms

    reading = read_dht()
    if reading is not None:
        temp_c = avg(buffers["temp"], reading[0])
        rh = avg(buffers["rh"], reading[1])

    ldr_value = avg(buffers["ldr"], ldr_adc.read())
    mq2_value = avg(buffers["mq2"], mq2_adc.read())

    now = time.ticks_ms()
    if previous_sample_ms is None:
        dt = SAMPLE_INTERVAL_MS / 1000.0
    else:
        dt = time.ticks_diff(now, previous_sample_ms) / 1000.0

    ST = calc_ST(temp_c)
    SH = calc_SH(rh)
    SV = calc_SV(ldr_value)
    SG = calc_SG(mq2_value)
    SD = calc_SD(mq2_value, previous_mq2, dt)
    WRS = calc_WRS()

    current_status = classify(WRS, current_status, SG, SD)
    apply_outputs(current_status)

    oled_message([
        "AIRAMI v1.0",
        "T:{:.1f}C H:{:.0f}%".format(temp_c, rh),
        "L:{:.0f} M:{:.0f}".format(ldr_value, mq2_value),
        "SG:{:.0f} SD:{:.0f}".format(SG, SD),
        "ST:{:.0f} SH:{:.0f}".format(ST, SH),
        "SV:{:.0f}".format(SV),
        "WRS:{:.1f}/100".format(WRS),
        "STATUS:" + current_status
    ])

    print("T={:.1f} RH={:.1f} LDR={:.1f} MQ2={:.1f} | "
          "ST={:.1f} SH={:.1f} SV={:.1f} SG={:.1f} SD={:.1f} "
          "WRS={:.2f} STATUS={}".format(
              temp_c, rh, ldr_value, mq2_value,
              ST, SH, SV, SG, SD, WRS, current_status
          ))

    previous_mq2 = mq2_value
    previous_sample_ms = now

# ---------------- MAIN ----------------
def main():
    global current_status
    apply_outputs("AMAN")
    try:
        warmup_mq2()
        calibrate()
    except Exception as e:
        print("Calibration error:", e)
        oled_message(["AIRAMI", "KALIBRASI GAGAL", "Cek kabel sensor"])
        current_status = "BAHAYA"
        apply_outputs(current_status)
        return

    oled_message(["AIRAMI v1.0", "Monitoring aktif"])
    time.sleep(1)

    while True:
        try:
            read_process()
        except Exception as e:
            print("SENSOR/SYSTEM ERROR:", e)
            # Fail-safe prototype behavior: alarm, close window, fan on.
            current_status = "BAHAYA"
            apply_outputs(current_status)
            oled_message(["AIRAMI ERROR", "Cek sensor/kabel", "STATUS:BAHAYA"])
        time.sleep_ms(SAMPLE_INTERVAL_MS)

main()