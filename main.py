import gc
import json
import time
import network
import ubinascii
import machine
import ssl
from machine import Pin, ADC, PWM, SoftI2C
import dht
import framebuf
from umqtt.simple import MQTTClient

import config as _cfg

# MODEL AI (EDGE): Random Forest hasil training di dasbor airami-dashboard,
# diekspor ke edge_model.py. Tanpa berkas itu firmware memakai aturan WRS
# sebagai cadangan agar perangkat tetap aman, dan melaporkannya di telemetri.
gc.collect()
try:
    import edge_model
    INFERENCE_ENGINE = "edge-ml"
    MODEL_VERSION = edge_model.MODEL_VERSION
except ImportError:
    edge_model = None
    INFERENCE_ENGINE = "wrs-fallback"
    MODEL_VERSION = None
gc.collect()

# KONFIGURASI JARINGAN & BROKER MQTT
# Kredensial dibaca dari config.py di flash ESP32 (salin dari config.example.py).
WIFI_SSID   = _cfg.WIFI_SSID
WIFI_PASS   = _cfg.WIFI_PASS
BROKER_HOST = _cfg.BROKER_HOST
BROKER_PORT = _cfg.BROKER_PORT
BROKER_USER = _cfg.BROKER_USER
BROKER_PASS = _cfg.BROKER_PASS
MQTT_CA_FILE = _cfg.MQTT_CA_FILE

# "DHT11" untuk perangkat fisik, "DHT22" untuk simulasi Wokwi.
# config.py lama tanpa DHT_TYPE tetap jalan (default DHT11).
DHT_TYPE = getattr(_cfg, "DHT_TYPE", "DHT11")

# Polaritas LDR: True jika ADC naik saat gelap (modul fisik LM393),
# False untuk Wokwi (ADC turun saat cahaya berkurang).
LDR_DARK_HIGH = getattr(_cfg, "LDR_DARK_HIGH", True)

DEVICE_NAME   = "esp32-lab-01"
TOPIC_DATA    = f"iot/{DEVICE_NAME}/telemetry".encode()
TOPIC_CONTROL = f"iot/{DEVICE_NAME}/cmd/led".encode()

# KONFIGURASI PIN (AIRAMI v3: tanpa potensiometer PM2.5)
PIN_DHT     = 15   # DHT11 fisik / DHT22 Wokwi
PIN_LED_R   = 2    # Merah  (BAHAYA / Asap Pekat)
PIN_LED_Y   = 4    # Kuning (BERESIKO / Waspada)
PIN_LED_G   = 5    # Hijau  (AMAN / Udara Bersih)
PIN_LDR     = 34   # Sensor cahaya (ADC1, input-only)
PIN_GAS     = 35   # Sensor gas MQ-2 (ADC1, input-only)
PIN_FAN     = 27   # Fan via MOSFET (bukan dummy LED)
PIN_SERVO   = 18   # Ventilasi proporsional
PIN_BUZZER  = 19   # Buzzer pasif (PWM)
PIN_SCL     = 22
PIN_SDA     = 21

# Batas pulsa servo hasil kalibrasi (tools/hwtest servo-pulse): SG90 bergerak
# penuh 180 derajat pada 500-2500 us. Jangan keluar dari rentang ini agar servo
# tidak berdengung/menarik arus berlebih di ujung.
SERVO_MIN_US = 600
SERVO_MAX_US = 2400

# PARAMETER SISTEM (AIRAMI v3 - WRS)
READ_MS           = 2500     # Interval sampling
PUB_MS            = 5000     # Interval publish MQTT
RETRY_MS          = 5000     # Interval reconnect MQTT
FILTER_SIZE       = 5        # Moving average 5 sampel
GAS_WARMUP_S      = 120      # Pemanasan heater MQ-2 sebelum kalibrasi titik nol
MANUAL_TIMEOUT_MS = 300000   # Auto-timeout mode MANUAL (5 menit)
# DHT sesekali timeout di hardware asli. Siklus baca berikutnya menjadi
# percobaan ulang; alarm hanya jika gagal sebanyak ini berturut-turut.
DHT_MAX_FAILS     = 3

# Baseline & referensi kalibrasi (lihat README untuk catatan validasi)
CALIBRATION_SAMPLES      = 12
CALIBRATION_DELAY_MS     = 200
TEMP_MIN_C               = 28.0
TEMP_MAX_C               = 45.0
RH_WET                   = 60.0
RH_DRY                   = 20.0
MQ2_REFERENCE_SPAN_DEFAULT = 1800.0
MQ2_RATE_REFERENCE_ADC_PER_SEC = 120.0
LDR_DROP_REFERENCE_RATIO = 0.60

# Bobot WRS v3 (jumlah = 1.00)
W_SG = 0.55
W_SD = 0.20
W_ST = 0.10
W_SH = 0.05
W_SV = 0.10

# Ambang klasifikasi & override prioritas
RISK_THRESHOLD       = 30.0
DANGER_THRESHOLD     = 60.0
RISK_CLEAR_THRESHOLD = 27.0
DANGER_CLEAR_THRESHOLD = 57.0
OVERRIDE_THRESHOLD   = 85.0

# STATE SISTEM
system_mode   = "AUTO"
manual_since  = 0
led_state     = "GREEN"
vent_state    = "OPEN_CLEAN(180)"
fan_state     = False
servo_angle   = -1

baseline_mq2 = 0.0
baseline_ldr = 0.0
mq2_reference_adc = 0.0
ldr_reference_drop = 0.0
previous_mq2 = None
previous_sample_ms = None

current_status = "AMAN"

# Hasil model AI terakhir (prediksi mentah sebelum debounce)
predicted_label = None
confidence = 0.0
probabilities = None
pending_status = None
pending_count = 0

# Data sensor (5 fitur WRS)
temp       = 0.0
hum        = 0.0
ldr_value  = 0.0
mq2_value  = 0.0
ST = SH = SV = SG = SD = WRS = 0.0

have_data  = False
dht_fail_count = 0
mqtt_client = None
mqtt_ok     = False

# Buffer moving average
buf_temp, buf_hum, buf_ldr, buf_mq2 = [], [], [], []

# DRIVER OLED SSD1306
class OledSSD1306(framebuf.FrameBuffer):
    def __init__(self, width, height, i2c, addr=0x3C):
        self.width = width
        self.height = height
        self.i2c = i2c
        self.addr = addr
        self.buffer = bytearray((height // 8) * width)
        super().__init__(self.buffer, width, height, framebuf.MONO_VLSB)
        self._init_display()

    def _cmd(self, cmd_byte):
        self.i2c.writeto(self.addr, bytearray([0x80, cmd_byte]))

    def _init_display(self):
        init_seq = (
            0xAE, 0x20, 0x00, 0x40, 0xA1, 0xA8, self.height - 1,
            0xC8, 0xD3, 0x00, 0xDA, 0x12, 0xD5, 0x80, 0xD9, 0xF1,
            0xDB, 0x30, 0x81, 0xFF, 0xA4, 0xA6, 0x8D, 0x14, 0xAF
        )
        for cmd in init_seq:
            self._cmd(cmd)
        self.fill(0)
        self.show()

    def show(self):
        for cmd in (0x21, 0, self.width - 1, 0x22, 0, (self.height // 8) - 1):
            self._cmd(cmd)
        self.i2c.writeto(self.addr, b"\x40" + self.buffer)

# INISIALISASI SENSOR & AKTUATOR
dht_sensor = dht.DHT22(Pin(PIN_DHT)) if DHT_TYPE.upper() == "DHT22" else dht.DHT11(Pin(PIN_DHT))

led_r = Pin(PIN_LED_R, Pin.OUT, value=0)
led_y = Pin(PIN_LED_Y, Pin.OUT, value=0)
led_g = Pin(PIN_LED_G, Pin.OUT, value=0)
fan   = Pin(PIN_FAN, Pin.OUT, value=0)

ldr_adc = ADC(Pin(PIN_LDR))
ldr_adc.atten(ADC.ATTN_11DB)
ldr_adc.width(ADC.WIDTH_12BIT)

gas_adc = ADC(Pin(PIN_GAS))
gas_adc.atten(ADC.ATTN_11DB)
gas_adc.width(ADC.WIDTH_12BIT)

servo_pwm = PWM(Pin(PIN_SERVO), freq=50)
buzzer_pwm = PWM(Pin(PIN_BUZZER), freq=1200, duty=0)
# timeout 2 ms per clock stretch: with the default 50 ms, an OLED holding SCL low
# stalls boot for minutes (every bit waits the full timeout) before raising OSError.
i2c_bus = SoftI2C(scl=Pin(PIN_SCL), sda=Pin(PIN_SDA), freq=400000, timeout=2000)
# OLED hanya tampilan: tanpa OLED, pemantauan dan fail-safe tetap berjalan.
try:
    oled = OledSSD1306(128, 64, i2c_bus, addr=0x3C)
except OSError as err:
    oled = None
    print(f"[OLED] tidak terdeteksi ({err}), lanjut tanpa layar")

def oled_show(*rows):
    """Tampilkan baris (teks, y). Gangguan OLED/I2C hanya dicatat, tidak
    dilempar, agar tidak menghentikan loop atau memicu alarm."""
    if oled is None:
        return
    try:
        oled.fill(0)
        for text, y in rows:
            oled.text(text, 0, y)
        oled.show()
    except OSError as err:
        print(f"[OLED] gagal ({err})")

# FUNGSI BANTU AKTUATOR & MATEMATIKA
def clamp(x, lo=0.0, hi=100.0):
    return max(lo, min(hi, x))

def moving_average(buf, new_val):
    buf.append(new_val)
    if len(buf) > FILTER_SIZE:
        buf.pop(0)
    return sum(buf) / len(buf)

def set_servo_angle(angle):
    """Set sudut servo 0-180. 0 = Ventilasi Tertutup, 180 = Terbuka Penuh."""
    global servo_angle
    angle = max(0, min(180, int(angle)))
    if angle == servo_angle:
        return
    servo_angle = angle
    us = int(SERVO_MIN_US + (angle / 180.0) * (SERVO_MAX_US - SERVO_MIN_US))
    servo_pwm.duty_ns(us * 1000)

def set_buzzer(active, freq=1500):
    if active:
        buzzer_pwm.freq(freq)
        buzzer_pwm.duty(512)
    else:
        buzzer_pwm.duty(0)

def set_leds(r, y, g):
    led_r.value(r)
    led_y.value(y)
    led_g.value(g)

def set_fan(active):
    global fan_state
    fan_state = bool(active)
    fan.value(1 if fan_state else 0)

# PEMANASAN & KALIBRASI BASELINE MQ-2 / LDR SAAT BOOT
def calibrate_baseline():
    """
    Heater MQ-2 butuh pemanasan sebelum bacaannya stabil. Setelah
    GAS_WARMUP_S detik, rata-rata ADC dijadikan baseline udara bersih.
    Perangkat harus dinyalakan di udara bersih agar baseline benar.
    """
    global baseline_mq2, baseline_ldr, mq2_reference_adc, ldr_reference_drop

    print(f"[BOOT] Pemanasan MQ-2 selama {GAS_WARMUP_S} s...")
    for remaining in range(GAS_WARMUP_S, 0, -1):
        oled_show(("Pemanasan MQ-2", 15), (f"Sisa {remaining} s", 30))
        time.sleep(1)

    oled_show(("Kalibrasi baseline", 15), ("Udara harus bersih", 30))

    total_mq = 0
    total_ldr = 0
    for _ in range(CALIBRATION_SAMPLES):
        total_mq += gas_adc.read()
        # Polaritas LDR ditangani di calc_SV (lihat LDR_DARK_HIGH).
        total_ldr += ldr_adc.read()
        time.sleep_ms(CALIBRATION_DELAY_MS)

    baseline_mq2 = total_mq / CALIBRATION_SAMPLES
    baseline_ldr = total_ldr / CALIBRATION_SAMPLES

    # Referensi awal bersifat sementara; ganti dengan hasil uji terkontrol.
    mq2_reference_adc = min(4095.0, baseline_mq2 + MQ2_REFERENCE_SPAN_DEFAULT)
    ldr_reference_drop = max(1.0, baseline_ldr * LDR_DROP_REFERENCE_RATIO)

    print("BASELINE MQ2 ADC:", baseline_mq2)
    print("BASELINE LDR ADC:", baseline_ldr)
    print("MQ2 reference ADC:", mq2_reference_adc)
    print("LDR reference drop:", ldr_reference_drop)
    print("NOTE: WRS adalah indeks relatif, bukan ppm / PM2.5 / visibilitas meter.")

# PERHITUNGAN LIMA FITUR WRS (AIRAMI v3)
def calc_ST(t):
    # ST = clamp((T - 28) / (45 - 28) * 100)
    return clamp((t - TEMP_MIN_C) * 100.0 / (TEMP_MAX_C - TEMP_MIN_C))

def calc_SH(rh):
    # SH = clamp((60 - RH) / (60 - 20) * 100)
    return clamp((RH_WET - rh) * 100.0 / (RH_WET - RH_DRY))

def calc_SV(ldr_now):
    # SV = clamp((L0 - L) / LDR_reference_drop * 100)
    # Arah "gelap" mengikuti polaritas modul LDR:
    # - LDR_DARK_HIGH=True  (fisik): ADC naik saat cahaya berkurang
    # - LDR_DARK_HIGH=False (Wokwi): ADC turun saat cahaya berkurang
    if LDR_DARK_HIGH:
        drop = max(0.0, ldr_now - baseline_ldr)
    else:
        drop = max(0.0, baseline_ldr - ldr_now)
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
    return clamp(rise * 100.0 / (MQ2_RATE_REFERENCE_ADC_PER_SEC * dt_seconds))

def calc_WRS():
    # WRS = 0.55*SG + 0.20*SD + 0.10*ST + 0.05*SH + 0.10*SV
    return (W_SG * SG + W_SD * SD + W_ST * ST +
            W_SH * SH + W_SV * SV)

# KLASIFIKASI MODEL AI (EDGE)
STATUS_RANK = {"AMAN": 0, "BERESIKO": 1, "BAHAYA": 2}
CONFIRM_READINGS = 2  # Penurunan status butuh 2 prediksi berturut-turut

def predict_status():
    """Status dari model AI. Tanpa edge_model.py, cadangan memakai aturan WRS."""
    global predicted_label, confidence, probabilities
    if edge_model is None:
        predicted_label, confidence, probabilities = None, 0.0, None
        return classify_wrs(WRS, current_status, SG, SD)
    predicted_label, confidence, probabilities = edge_model.predict((temp, hum, SG, SD, SV))
    return predicted_label

def debounce(predicted):
    # Kenaikan status langsung diterapkan demi keselamatan. Penurunan status
    # menunggu konfirmasi agar servo, fan, dan buzzer tidak berkedip saat
    # prediksi berada di perbatasan dua kelas.
    global pending_status, pending_count
    if STATUS_RANK[predicted] >= STATUS_RANK[current_status]:
        pending_status, pending_count = None, 0
        return predicted
    if predicted == pending_status:
        pending_count += 1
    else:
        pending_status, pending_count = predicted, 1
    if pending_count >= CONFIRM_READINGS:
        pending_status, pending_count = None, 0
        return predicted
    return current_status

# KLASIFIKASI WRS (CADANGAN TANPA MODEL AI)
def classify_wrs(score, old_status, sg, sd):
    # Respons MQ-2 tinggi / kenaikan cepat punya prioritas.
    if sg >= OVERRIDE_THRESHOLD or sd >= OVERRIDE_THRESHOLD:
        return "BAHAYA"

    # Histeresis saat pemulihan: tahan status lama sampai turun melewati
    # ambang clear (BAHAYA < 57, BERESIKO < 27).
    if old_status == "BAHAYA" and score >= DANGER_CLEAR_THRESHOLD:
        return "BAHAYA"
    if old_status == "BERESIKO" and score >= RISK_CLEAR_THRESHOLD:
        return "BERESIKO"

    # Eskalasi / status awal.
    if score >= DANGER_THRESHOLD:
        return "BAHAYA"
    if score >= RISK_THRESHOLD:
        return "BERESIKO"
    return "AMAN"

# LOGIKA OTOMATIS MITIGASI KARHUTLA
def apply_auto():
    global led_state, vent_state

    if current_status == "BAHAYA":
        set_leds(1, 0, 0)
        led_state = "RED"
        angle = 0  # TUTUP RAPAT ventilasi agar asap tidak masuk
        vent_state = "CLOSED_SMOKE(0)"
        set_fan(True)
        set_buzzer(True, 1500)

    elif current_status == "BERESIKO":
        set_leds(0, 1, 0)
        led_state = "YELLOW"
        angle = 90  # Ventilasi menyempit sebagian
        vent_state = "PART_CLOSE(90)"
        set_fan(False)
        set_buzzer(False)

    else:  # AMAN
        set_leds(0, 0, 1)
        led_state = "GREEN"
        angle = 180  # BUKA PENUH
        vent_state = "OPEN_CLEAN(180)"
        set_fan(False)
        set_buzzer(False)

    set_servo_angle(angle)

# MODE MANUAL
def enter_manual():
    global system_mode, manual_since
    system_mode = "MANUAL"
    manual_since = time.ticks_ms()

def check_manual_timeout(now):
    global system_mode
    if system_mode == "MANUAL" and time.ticks_diff(now, manual_since) >= MANUAL_TIMEOUT_MS:
        system_mode = "AUTO"
        print("[MODE] Timeout MANUAL -> AUTO")
        if have_data:
            apply_auto()

def on_mqtt_message(topic, msg_bytes):
    global system_mode, led_state, vent_state
    try:
        cmd = msg_bytes.decode("utf-8").strip().upper()
    except Exception:
        return
    print(f"[CMD MASUK] {cmd}")

    if topic != TOPIC_CONTROL:
        return

    if cmd == "MODE_AUTO":
        system_mode = "AUTO"
        if have_data:
            apply_auto()
    elif cmd == "MODE_MANUAL":
        enter_manual()
        set_buzzer(False)
    elif cmd == "ON":
        enter_manual()
        set_leds(1, 1, 1)
        led_state = "ALL_ON"
    elif cmd == "OFF":
        enter_manual()
        set_leds(0, 0, 0)
        led_state = "OFF"
        set_buzzer(False)
    elif cmd == "VENT_OPEN":
        enter_manual()
        set_servo_angle(180)
        vent_state = "MANUAL_OPEN(180)"
    elif cmd == "VENT_CLOSE":
        enter_manual()
        set_servo_angle(0)
        vent_state = "MANUAL_CLOSED(0)"

# JARINGAN
def setup_wifi():
    oled_show(("Koneksi WiFi...", 10))
    wlan = network.WLAN(network.STA_IF)
    wlan.active(True)
    wlan.connect(WIFI_SSID, WIFI_PASS)
    t0 = time.ticks_ms()
    while not wlan.isconnected() and time.ticks_diff(time.ticks_ms(), t0) < 15000:
        time.sleep(0.5)
    return wlan

def sync_time():
    # Verifikasi sertifikat memeriksa masa berlaku, jadi jam RTC harus benar.
    try:
        import ntptime
        ntptime.settime()
        print("[NTP] Waktu tersinkron (UTC)")
    except Exception as err:
        print(f"[NTP] gagal ({err})")

def make_tls_context():
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    if MQTT_CA_FILE:
        if time.localtime()[0] < 2024:  # RTC belum diset sejak boot
            sync_time()
        with open(MQTT_CA_FILE, "rb") as f:
            ctx.load_verify_locations(cadata=f.read())
        ctx.verify_mode = ssl.CERT_REQUIRED
    else:
        ctx.verify_mode = ssl.CERT_NONE
        print("[TLS] PERINGATAN: sertifikat broker tidak diverifikasi (MQTT_CA_FILE = None)")
    return ctx

def try_connect():
    try:
        print("[MQTT] Menghubungkan...", end="")
        uid = ubinascii.hexlify(machine.unique_id()).decode()
        client = MQTTClient(
            client_id=f"ESP32-{uid}",
            server=BROKER_HOST,
            port=BROKER_PORT,
            user=BROKER_USER,
            password=BROKER_PASS,
            keepalive=60,
            ssl=make_tls_context(),
        )
        client.set_callback(on_mqtt_message)
        client.connect()
        client.subscribe(TOPIC_CONTROL)
        print(" terhubung!")
        return client
    except Exception as err:
        print(f" gagal ({err})")
        return None

def close_mqtt():
    global mqtt_client, mqtt_ok
    try:
        if mqtt_client:
            mqtt_client.disconnect()
    except Exception:
        pass
    mqtt_client = None
    mqtt_ok = False

# PEMBACAAN 5 SENSOR & PERHITUNGAN WRS
def read_sensors(now):
    global temp, hum, ldr_value, mq2_value
    global ST, SH, SV, SG, SD, WRS, current_status
    global previous_mq2, previous_sample_ms, have_data, dht_fail_count

    # 1 & 2. Suhu dan kelembapan (DHT11 fisik / DHT22 Wokwi).
    # Gagal baca sesekali: pakai nilai terakhir, coba lagi di siklus berikutnya.
    try:
        dht_sensor.measure()
        temp = moving_average(buf_temp, dht_sensor.temperature())
        hum = moving_average(buf_hum, dht_sensor.humidity())
        dht_fail_count = 0
    except OSError as err:
        dht_fail_count += 1
        print(f"[DHT] gagal baca {dht_fail_count}/{DHT_MAX_FAILS} ({err})")

    # 3 & 4. Cahaya (LDR) dan gas/smoke (MQ-2), keduanya ADC relatif
    ldr_value = moving_average(buf_ldr, ldr_adc.read())
    mq2_value = moving_average(buf_mq2, gas_adc.read())

    if previous_sample_ms is None:
        dt = READ_MS / 1000.0
    else:
        dt = time.ticks_diff(now, previous_sample_ms) / 1000.0

    # 5 fitur WRS
    ST = calc_ST(temp)
    SH = calc_SH(hum)
    SV = calc_SV(ldr_value)
    SG = calc_SG(mq2_value)
    SD = calc_SD(mq2_value, previous_mq2, dt)
    WRS = calc_WRS()

    current_status = debounce(predict_status())
    have_data = True

    previous_mq2 = mq2_value
    previous_sample_ms = now

    # Dilempar paling akhir agar nilai LDR/MQ-2 tetap segar di telemetri
    # selama fail-safe aktif.
    if dht_fail_count >= DHT_MAX_FAILS:
        raise OSError(f"DHT gagal {dht_fail_count}x berturut-turut")

# TAMPILAN OLED
def update_oled_screen():
    if edge_model is None:
        status_line = f"WRS! {current_status}"
    else:
        status_line = f"AI:{predicted_label} {confidence * 100:.0f}%"
    oled_show(
        ("AIRAMI v3", 0),
        (f"T:{temp:.1f}C RH:{hum:.0f}%", 8),
        (f"LDR:{ldr_value:.0f} MQ2:{mq2_value:.0f}", 16),
        (f"SG:{SG:.0f} SD:{SD:.0f}", 24),
        (f"ST:{ST:.0f} SH:{SH:.0f}", 32),
        (f"SV:{SV:.0f} WRS:{WRS:.0f}", 40),
        (status_line, 48),
        (f"M:{system_mode} MQTT:{'OK' if mqtt_ok else 'X'}", 56),
    )

# PUBLISH TELEMETRI
def publish_telemetry():
    global mqtt_client, mqtt_ok
    if mqtt_client is None or not have_data:
        return
    telemetry = {
        "temperature": round(temp, 1),
        "humidity": round(hum),
        "light": round(ldr_value),
        "mq2": round(mq2_value),
        "sg": round(SG, 1),
        "sd": round(SD, 1),
        "st": round(ST, 1),
        "sh": round(SH, 1),
        "sv": round(SV, 1),
        "wrs": round(WRS, 1),
        "status": current_status,
        "engine": INFERENCE_ENGINE,
        "led": led_state,
        "vent": vent_state,
        "servo_angle": servo_angle,
        "fan": fan_state,
        "mode": system_mode,
    }
    if probabilities is not None:
        telemetry["prediction"] = predicted_label
        telemetry["confidence"] = round(confidence, 3)
        telemetry["probabilities"] = {
            label: round(p, 3) for label, p in zip(edge_model.LABELS, probabilities)
        }
        telemetry["model"] = MODEL_VERSION
    json_payload = json.dumps(telemetry)
    try:
        mqtt_client.publish(TOPIC_DATA, json_payload.encode())
        print(f"[PUB] {json_payload}")
    except Exception as err:
        print(f"[PUB] gagal ({err})")
        close_mqtt()

# LOOP UTAMA
def run():
    global mqtt_client, mqtt_ok, current_status

    # Saat baru menyala: ventilasi terbuka, LED hijau, fan mati.
    set_servo_angle(180)
    set_leds(0, 0, 1)
    set_fan(False)

    if edge_model is None:
        print("[AI] edge_model.py tidak ada: memakai aturan WRS cadangan")
    else:
        print(f"[AI] Model edge {MODEL_VERSION}, {edge_model.N_TREES} pohon")
        if edge_model.SYNTHETIC:
            print("[AI] PERINGATAN: model dilatih dengan data SINTETIS (hanya pengembangan)")

    wlan = setup_wifi()
    calibrate_baseline()

    mqtt_client = try_connect()
    mqtt_ok = mqtt_client is not None

    t0 = time.ticks_ms()
    last_read = time.ticks_add(t0, -READ_MS)
    last_pub = time.ticks_add(t0, -PUB_MS)
    last_retry = t0

    while True:
        now = time.ticks_ms()
        if mqtt_client is None:
            mqtt_ok = False
            if time.ticks_diff(now, last_retry) >= RETRY_MS:
                last_retry = now
                if not wlan.isconnected():
                    try:
                        wlan.connect(WIFI_SSID, WIFI_PASS)
                    except Exception:
                        pass
                else:
                    mqtt_client = try_connect()
                    mqtt_ok = mqtt_client is not None
        else:
            try:
                mqtt_client.check_msg()
            except Exception as err:
                print(f"[MQTT] putus ({err})")
                close_mqtt()

        check_manual_timeout(now)

        if time.ticks_diff(now, last_read) >= READ_MS:
            last_read = now
            try:
                read_sensors(now)
                if system_mode == "AUTO":
                    apply_auto()
            except Exception as err:
                print("SENSOR/SYSTEM ERROR:", err)
                # Fail-safe prototipe: alarm, tutup ventilasi, fan nyala.
                current_status = "BAHAYA"
                apply_auto()
            # Di luar try: gangguan OLED tidak boleh memicu alarm.
            update_oled_screen()

        if time.ticks_diff(now, last_pub) >= PUB_MS:
            last_pub = now
            publish_telemetry()

        time.sleep(0.05)

if __name__ == "__main__":
    run()
