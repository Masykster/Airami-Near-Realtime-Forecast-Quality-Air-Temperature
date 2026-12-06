# Airami v3 hardware test cases. Runs from RAM on the ESP32 (sent by tools/hwtest);
# writes nothing to flash. The runner prepends CASE (and ARG) before this file.
# Pin map mirrors ../main.py.
import time
import framebuf
from machine import ADC, PWM, Pin, SoftI2C

PIN_DHT, PIN_LED_R, PIN_LED_Y, PIN_LED_G = 15, 2, 4, 5
PIN_LDR, PIN_GAS, PIN_FAN, PIN_SERVO, PIN_BUZZER = 34, 35, 27, 18, 19
PIN_SCL, PIN_SDA = 22, 21
# Calibrated with tools/hwtest servo-pulse: SG90 covers 180 degrees over 500-2500 us.
SERVO_MIN_US, SERVO_MAX_US = 600, 2400
OLED_ADDR = 0x3C
# Same init as main.py, but contrast 0x60: full contrast with many lit pixels browns out a weak 3V3 feed.
OLED_INIT = (0xAE, 0x20, 0x00, 0x40, 0xA1, 0xA8, 63, 0xC8, 0xD3, 0x00, 0xDA, 0x12, 0xD5, 0x80,
             0xD9, 0xF1, 0xDB, 0x30, 0x81, 0x60, 0xA4, 0xA6, 0x8D, 0x14, 0xAF)

try:
    ARG
except NameError:
    ARG = None

# ---------------------------------------------------------------- OLED helper
i2c = SoftI2C(scl=Pin(PIN_SCL), sda=Pin(PIN_SDA), freq=400000, timeout=2000)
_fb_buf = bytearray(1024)
_fb = framebuf.FrameBuffer(_fb_buf, 128, 64, framebuf.MONO_VLSB)
_oled = {"ready": False, "failed_frames": 0}


def _cmd(c):
    i2c.writeto(OLED_ADDR, bytearray([0x80, c]))


def show(*lines):
    """Draw up to 4 lines. Retries the OLED init on any error instead of giving up."""
    _fb.fill(0)
    for i, text in enumerate(lines[:4]):
        _fb.text(text, 0, i * 16)
    for _ in (0, 1):
        try:
            if not _oled["ready"]:
                for c in OLED_INIT:
                    _cmd(c)
                _oled["ready"] = True
            for c in (0x21, 0, 127, 0x22, 0, 7):
                _cmd(c)
            i2c.writeto(OLED_ADDR, b"\x40" + _fb_buf)
            return
        except OSError:
            _oled["ready"] = False
    _oled["failed_frames"] += 1


def countdown(title, seconds, line3="", sample=None):
    """Hold a phase for `seconds`, showing a countdown. `sample()` returns a value to show and collect."""
    values = []
    end = time.ticks_add(time.ticks_ms(), int(seconds * 1000))
    while True:
        left = time.ticks_diff(end, time.ticks_ms())
        if left <= 0:
            return values
        value = sample() if sample else None
        if value is not None:
            values.append(value)
        show(title, "%2d s left" % ((left + 999) // 1000), line3, "" if value is None else "value %d" % value)
        time.sleep_ms(300)


def stats(name, values):
    if not values:
        print("%-12s no samples" % name)
        return
    print("%-12s min=%4d mean=%4d max=%4d n=%d" % (name, min(values), sum(values) // len(values), max(values), len(values)))


def adc(pin):
    a = ADC(Pin(pin))
    a.atten(ADC.ATTN_11DB)
    a.width(ADC.WIDTH_12BIT)
    return a


def adc_avg(a, n=16):
    return sum(a.read() for _ in range(n)) // n


def servo_pwm():
    # Set the frequency first: on MicroPython 1.29 duty_ns is checked against the default 5 kHz period.
    return PWM(Pin(PIN_SERVO), freq=50)


def angle_to_us(angle):
    return int(SERVO_MIN_US + (angle / 180.0) * (SERVO_MAX_US - SERVO_MIN_US))


# ---------------------------------------------------------------- cases
def case_lines():
    """OLED found on I2C? If not, the line levels say why."""
    found = SoftI2C(scl=Pin(PIN_SCL), sda=Pin(PIN_SDA), freq=100000, timeout=2000).scan()
    print("i2c scan:", [hex(a) for a in found], "->", "OLED OK" if OLED_ADDR in found else "OLED NOT FOUND")
    for name, pin in (("SDA D21", PIN_SDA), ("SCL D22", PIN_SCL)):
        down = sum(Pin(pin, Pin.IN, Pin.PULL_DOWN).value() for _ in range(20))
        up = sum(Pin(pin, Pin.IN, Pin.PULL_UP).value() for _ in range(20))
        if down == 20:
            level = "pulled HIGH by the module"
        elif up == 20:
            level = "floats (no module pull-up: unpowered, wire off, or a module without pull-ups)"
        else:
            level = "HELD LOW (short to GND?)"
        print("%-8s pulldown_high=%2d/20 pullup_high=%2d/20 -> %s" % (name, down, up, level))
    # Probing switched both pins to plain inputs; hand them back to the I2C driver.
    i2c.init(scl=Pin(PIN_SCL), sda=Pin(PIN_SDA), freq=400000, timeout=2000)


def case_oled():
    """20 init+draw cycles at the firmware's real text load."""
    ok = 0
    for i in range(20):
        _oled["ready"] = False
        before = _oled["failed_frames"]
        show("AIRAMI OLED", "PASS %d/20" % (i + 1), "T:31.0C RH:48%", "AI:AMAN 97%")
        if _oled["failed_frames"] == before:
            ok += 1
        else:
            print("pass %d FAIL" % (i + 1))
        time.sleep_ms(500)
    print("oled %d/20 ok" % ok)


def case_oled_load():
    """Display off vs all pixels lit. Failing only when lit = OLED power path sags under load."""
    def probe():
        try:
            _cmd(0xE3)  # NOP
            return True
        except OSError:
            return False
    try:
        for c in OLED_INIT[:-1]:
            _cmd(c)
    except OSError as err:
        print("init FAIL", err)
    off = 0
    for _ in range(10):
        off += probe()
        time.sleep_ms(300)
    try:
        _cmd(0x81); _cmd(0xFF); _cmd(0xA5); _cmd(0xAF)  # full contrast, all pixels on
    except OSError as err:
        print("turn-on FAIL", err)
    time.sleep_ms(500)
    on = 0
    for _ in range(20):
        on += probe()
        time.sleep_ms(300)
    try:
        _cmd(0xA4); _cmd(0xAE)
    except OSError:
        pass
    print("display OFF %d/10 ok | all lit, full contrast %d/20 ok" % (off, on))


def case_dht():
    import dht
    sensor = dht.DHT11(Pin(PIN_DHT))
    for i in range(5):
        show("DHT11 D15", "read %d/5" % (i + 1))
        time.sleep(2)
        try:
            sensor.measure()
            t, h = sensor.temperature(), sensor.humidity()
            note = "  <- blank first read" if (t, h) == (0, 0) else ""
            print("read %d: %d C, %d %%%s" % (i + 1, t, h, note))
            show("DHT11 D15", "read %d/5" % (i + 1), "%d C  %d %%" % (t, h))
        except OSError as err:
            print("read %d: ERROR %s" % (i + 1, err))


def case_ldr():
    """Expect: flashlight drops the value, cover raises it (LDR_DARK_HIGH = True)."""
    a = adc(PIN_LDR)
    stats("hands off", countdown("LDR: HANDS OFF", 8, "next: FLASHLIGHT", lambda: adc_avg(a)))
    stats("flashlight", countdown("LDR: FLASHLIGHT", 10, "next: COVER", lambda: adc_avg(a)))
    stats("cover", countdown("LDR: COVER IT", 12, "", lambda: adc_avg(a)))


def case_mq2():
    """Expect: unlit lighter gas raises the value by hundreds. Heater needs minutes to settle after power-up."""
    a = adc(PIN_GAS)
    stats("clean air", countdown("MQ2: HANDS OFF", 8, "next: GAS", lambda: adc_avg(a)))
    stats("gas", countdown("MQ2: GAS NOW", 12, "unlit lighter", lambda: adc_avg(a)))
    stats("recovery", countdown("MQ2: STOP GAS", 15, "let it clear", lambda: adc_avg(a)))


def case_leds():
    leds = [Pin(p, Pin.OUT, value=0) for p in (PIN_LED_R, PIN_LED_Y, PIN_LED_G)]
    for name, led in zip(("RED D2", "YELLOW D4", "GREEN D5"), leds):
        led.value(1)
        countdown("LED " + name, 2, "should be ON")
        led.value(0)
    print("leds: red, yellow, green, 2 s each")


def case_buzzer():
    bz = PWM(Pin(PIN_BUZZER), freq=1500, duty=0)
    for i in range(3):
        show("BUZZER D19", "beep %d/3" % (i + 1))
        bz.duty(512)
        time.sleep_ms(300)
        bz.duty(0)
        time.sleep_ms(400)
    bz.deinit()
    print("buzzer: 3 beeps")


def case_fan():
    """Fan on for ARG seconds (default 5) with the green LED; fan off shows the red LED."""
    seconds = int(ARG or 5)
    fan = Pin(PIN_FAN, Pin.OUT, value=0)
    red = Pin(PIN_LED_R, Pin.OUT, value=0)
    yellow = Pin(PIN_LED_Y, Pin.OUT, value=0)
    green = Pin(PIN_LED_G, Pin.OUT, value=0)
    green.value(1)
    fan.value(1)
    print("fan: GPIO27 HIGH for %d s, GREEN LED on (gate should read ~3.3 V)" % seconds)
    countdown("FAN D27 ON", seconds, "GREEN LED")
    fan.value(0)
    green.value(0)
    red.value(1)
    print("fan: off, RED LED on")
    countdown("FAN D27 OFF", 3, "RED LED")


def case_servo():
    """Firmware vent positions with matching status LED: 180 green (AMAN), 90 yellow (BERESIKO), 0 red (BAHAYA)."""
    s = servo_pwm()
    leds = {"GREEN": Pin(PIN_LED_G, Pin.OUT, value=0),
            "YELLOW": Pin(PIN_LED_Y, Pin.OUT, value=0),
            "RED": Pin(PIN_LED_R, Pin.OUT, value=0)}
    for angle, pos, label, color in ((180, "OPEN", "AMAN", "GREEN"), (90, "HALF", "BERESIKO", "YELLOW"),
                                     (0, "CLOSED", "BAHAYA", "RED"), (180, "OPEN", "AMAN", "GREEN")):
        for led in leds.values():
            led.value(0)
        leds[color].value(1)
        us = angle_to_us(angle)
        s.duty_ns(us * 1000)
        print("%-6s %3d deg %4d us %s LED %s" % (pos, angle, us, color, label))
        countdown("SERVO " + pos, 8, "%d deg %s" % (angle, color))
    print("servo: done (green=180 yellow=90 red=0)")


def case_servo_range():
    """Firmware's calibrated 500-2500 us span. Moves here but not in 'servo' = still over-range."""
    s = servo_pwm()
    for us, label in ((1500, "CENTER"), (SERVO_MAX_US, "CAL HIGH"), (SERVO_MIN_US, "CAL LOW"),
                      (SERVO_MAX_US, "CAL HIGH"), (1500, "CENTER")):
        s.duty_ns(us * 1000)
        print("%-12s %4d us" % (label, us))
        countdown("SERVO " + label, 6, "%d us" % us)
    print("servo-range: done")


def case_servo_cal():
    """Find the real end points: center -> target jumps (full torque), widening outward. Note where the arm stops moving further."""
    s = servo_pwm()
    targets = (1200, 1000, 800, 600, 500, 1800, 2000, 2200, 2400, 2500)
    for i, us in enumerate(targets):
        s.duty_ns(1520000)
        countdown("%d/%d CENTER" % (i + 1, len(targets)), 1, "next: %d us" % us)
        s.duty_ns(us * 1000)
        print("target %2d: %4d us" % (i + 1, us))
        countdown("%d/%d TARGET" % (i + 1, len(targets)), 4, "%d us" % us, None)
    s.duty_ns(1520000)
    countdown("SERVO CAL DONE", 1, "back to center")
    print("servo-cal: done. Low end = smallest us that still moved further; high end = largest.")


def case_servo_pulse():
    """Hold one pulse width: tools/hwtest servo-pulse 1520 [seconds]. Returns to center first (big move = full torque)."""
    parts = str(ARG or "1520").split()
    us = int(parts[0])
    seconds = int(parts[1]) if len(parts) > 1 else 15
    if not 500 <= us <= 2500:
        print("pulse must be 500..2500 us")
        return
    s = servo_pwm()
    s.duty_ns(1520000)
    countdown("SERVO CENTER", 1, "then %d us" % us)
    s.duty_ns(us * 1000)
    print("holding %d us for %d s" % (us, seconds))
    countdown("SERVO HOLD", seconds, "%d us" % us)


def case_all():
    for name in ("lines", "oled", "dht", "ldr", "mq2", "leds", "buzzer", "fan", "servo"):
        print("\n=== %s ===" % name)
        CASES[name]()


CASES = {
    "lines": case_lines,
    "oled": case_oled,
    "oled-load": case_oled_load,
    "dht": case_dht,
    "ldr": case_ldr,
    "mq2": case_mq2,
    "leds": case_leds,
    "buzzer": case_buzzer,
    "fan": case_fan,
    "servo": case_servo,
    "servo-range": case_servo_range,
    "servo-cal": case_servo_cal,
    "servo-pulse": case_servo_pulse,
    "all": case_all,
}

if CASE not in CASES:
    print("unknown case %r; choose one of: %s" % (CASE, ", ".join(CASES)))
else:
    try:
        CASES[CASE]()
    finally:
        # Leave actuators safe: LEDs and fan off, buzzer silent.
        for p in (PIN_LED_R, PIN_LED_Y, PIN_LED_G, PIN_FAN):
            Pin(p, Pin.OUT, value=0)
        show("DONE", CASE)
        if _oled["failed_frames"]:
            print("oled frame failures during test:", _oled["failed_frames"])
