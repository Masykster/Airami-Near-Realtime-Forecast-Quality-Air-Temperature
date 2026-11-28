/*
 * ============================================================================
 * Airami Lite - Near-Realtime Air Temperature & Environment Monitor (ESP32)
 * ============================================================================
 * Adaptasi versi Lite dari firmware Wokwi MicroPython (main.py) untuk
 * perangkat keras fisik:
 *   - ESP32 DevKit
 *   - OLED 0.96" I2C (SSD1306 128x64, alamat 0x3C)
 *   - Sensor Suhu & Kelembapan DHT11
 *   - Active Buzzer 2-pin (dapat diubah ke Passive via BUZZER_IS_PASSIVE)
 *
 * WIRING HARDWARE:
 *   Rel Daya Utama:
 *     - ESP32 VIN (5V) / 3V3 -> Rel + breadboard
 *     - ESP32 GND            -> Rel - (biru) breadboard
 *   OLED 0.96" I2C:
 *     - VCC -> Rel +
 *     - GND -> Rel -
 *     - SDA -> ESP32 GPIO 21 (D21)
 *     - SCL -> ESP32 GPIO 22 (D22)
 *   DHT11:
 *     - VCC (+)    -> Rel +
 *     - GND (-)    -> Rel -
 *     - DATA (OUT) -> ESP32 GPIO 4 (D4)
 *   Active Buzzer (2 kaki):
 *     - + (panjang) -> ESP32 GPIO 14 (D14)
 *     - - (pendek)  -> Rel - (GND)
 *
 * CATATAN KEAMANAN HARDWARE:
 *   Pin GPIO ESP32 bekerja pada level logika 3.3V (tidak 5V-tolerant).
 *   Jika modul DHT11 memiliki resistor pull-up ke VCC, sangat disarankan
 *   menghubungkan VCC DHT11 (dan OLED) ke pin 3V3 ESP32 agar sinyal DATA,
 *   SDA, dan SCL tetap aman pada level 3.3V.
 *
 * LIBRARY YANG DIBUTUHKAN (Library Manager Arduino IDE):
 *   1. Adafruit SSD1306
 *   2. Adafruit GFX Library
 *   3. DHT sensor library (by Adafruit) + Adafruit Unified Sensor
 *   4. PubSubClient (by Nick O'Leary) - jika ENABLE_MQTT = 1
 *
 * PENGATURAN UPLOAD ARDUINO IDE:
 *   - Board       : ESP32 Dev Module
 *   - Baud Rate   : 115200 (Serial Monitor)
 * ============================================================================
 */

#include <Arduino.h>
#include <Wire.h>
#include <math.h>
#include <driver/gpio.h>
#include <Adafruit_GFX.h>
#include <Adafruit_SSD1306.h>
#include <DHT.h>

// Ubah ke 0 untuk mode offline murni (tanpa koneksi WiFi / MQTT)
#ifndef ENABLE_MQTT
#define ENABLE_MQTT 0
#endif

#if ENABLE_MQTT
#include <WiFi.h>
#include <WiFiClientSecure.h>
#include <PubSubClient.h>

// ========================
// KONFIGURASI WIFI & MQTT EMQX CLOUD
// ========================
// Kredensial asli TIDAK disimpan di repo ini.
// Salin "config.h.example" menjadi "config.h" di folder sketch ini,
// lalu isi dengan SSID/password WiFi dan akun broker MQTT Anda.
// File "config.h" sudah masuk .gitignore sehingga tidak ikut ter-commit.
#if __has_include("config.h")
#include "config.h"
#else
#define WIFI_SSID      "NAMA_WIFI_ANDA"
#define WIFI_PASS      "PASSWORD_WIFI_ANDA"
#define BROKER_HOST    "xxxxxxx.ala.asia-southeast1.emqxsl.com"
#define BROKER_PORT    8883
#define BROKER_USER    "USERNAME_MQTT_ANDA"
#define BROKER_PASS    "PASSWORD_MQTT_ANDA"
#endif

const char* DEVICE_NAME   = "esp32-lab-01";
const char* TOPIC_DATA    = "iot/esp32-lab-01/telemetry";
const char* TOPIC_CONTROL = "iot/esp32-lab-01/cmd/led";
#endif

// ========================
// KONFIGURASI PIN & DISPLAY
// ========================
// 1 = Passive Buzzer (tone/PWM), 0 = Active Buzzer (digitalWrite HIGH/LOW)
#ifndef BUZZER_IS_PASSIVE
#define BUZZER_IS_PASSIVE 0
#endif

// 1 = Alarm BURUK bunyi terus-menerus (paling keras & tegas untuk Active Buzzer)
// 0 = Alarm BURUK bunyi putus-putus (BUZZ_ALARM_ON_MS / BUZZ_ALARM_OFF_MS)
#ifndef ALARM_CONTINUOUS
#define ALARM_CONTINUOUS 1
#endif

constexpr uint8_t PIN_DHT       = 4;
constexpr uint8_t DHT_TYPE      = DHT11;
constexpr uint8_t PIN_BUZZER    = 14;
constexpr uint8_t PIN_SDA       = 21;
constexpr uint8_t PIN_SCL       = 22;

constexpr int     SCREEN_WIDTH  = 128;
constexpr int     SCREEN_HEIGHT = 64;
constexpr int8_t  OLED_RESET    = -1;
constexpr uint8_t OLED_ADDR     = 0x3C;

// ========================
// PARAMETER SISTEM & AMBANG BATAS
// ========================
constexpr unsigned long READ_MS              = 2000UL;   // Interval baca aman untuk DHT11
constexpr unsigned long PUB_MS               = 5000UL;   // Interval kirim telemetri MQTT
constexpr unsigned long RETRY_MS             = 5000UL;   // Interval reconnect WiFi/MQTT
constexpr unsigned long BUZZ_ALARM_ON_MS     = 800UL;    // Durasi ON jika ALARM_CONTINUOUS = 0
constexpr unsigned long BUZZ_ALARM_OFF_MS    = 200UL;    // Durasi OFF jika ALARM_CONTINUOUS = 0
constexpr unsigned long BUZZ_WARN_ON_MS      = 250UL;    // Durasi ON Early Warning (cukup agar bunyi penuh)
constexpr unsigned long BUZZ_WARN_OFF_MS     = 120UL;    // Durasi jeda Early Warning
constexpr unsigned int  BUZZ_FREQ_BOOT       = 2000;     // Frekuensi chirp uji saat boot (Passive)
constexpr unsigned int  BUZZ_FREQ_ALARM      = 1500;     // Frekuensi alarm BURUK (Passive)
constexpr unsigned int  BUZZ_FREQ_WARN       = 2000;     // Frekuensi peringatan dini SPIKE (Passive)
constexpr unsigned long WIFI_BOOT_TIMEOUT_MS = 8000UL;   // Batas tunggu WiFi awal saat boot

constexpr size_t FILTER_SIZE                 = 3;        // Moving average 3 sampel
constexpr int    AQI_TH_SEDANG               = 51;       // Risk 51-100: SEDANG
constexpr int    AQI_TH_BURUK                = 101;      // Risk >= 101: BURUK (Alarm)
constexpr int    HYST_AQI                    = 4;        // Histeresis transisi status

constexpr int           WARN_DELTA_AQI       = 15;       // Lonjakan risk mendadak (>= 15)
constexpr float         WARN_DELTA_TEMP      = 2.0f;     // Lonjakan suhu mendadak (>= 2.0C)
constexpr unsigned long WARN_HOLD_MS         = 10000UL;  // Durasi tahan peringatan dini (10s)

constexpr float         TEMP_HOT             = 32.0f;    // Ambang suhu panas (selaras main.py & Colab)
constexpr float         HUM_DRY              = 45.0f;    // Ambang udara kering
constexpr unsigned long MANUAL_TIMEOUT_MS    = 300000UL; // Auto-kembali ke AUTO setelah 5 menit

// ========================
// TIPE DATA & STATE SISTEM
// ========================
enum AirStatus : uint8_t {
  AIR_BAIK = 0,
  AIR_SEDANG = 1,
  AIR_BURUK = 2
};

enum SystemMode : uint8_t {
  MODE_AUTO = 0,
  MODE_MANUAL = 1
};

enum BuzzerMode : uint8_t {
  BUZZ_OFF = 0,
  BUZZ_WARN = 1,
  BUZZ_ALARM = 2
};

// Prototipe eksplisit setelah definisi enum agar aman di Arduino preprocessor
float mapFloatClamped(float x, float inMin, float inMax, float outMin, float outMax);
float calculateSubIndexTemp(float t);
float calculateSubIndexHum(float h);
int calculateLiteRiskIndex(float t, float h);
AirStatus updateAirStatus(AirStatus current, int risk);
const char* airStatusToStr(AirStatus s);
const char* buzzerModeToStr(BuzzerMode b);
void applyAuto();
void enterManual(unsigned long now);
void checkManualTimeout(unsigned long now);
void buzzerOn(unsigned int freq);
void buzzerOff();
void updateBuzzer(unsigned long now);
void updateOledScreen();
void readSensors(unsigned long now);

// Objek perangkat keras
DHT dht(PIN_DHT, DHT_TYPE);
Adafruit_SSD1306 display(SCREEN_WIDTH, SCREEN_HEIGHT, &Wire, OLED_RESET);
bool oledOk = false;

#if ENABLE_MQTT
WiFiClientSecure wifiClient;
PubSubClient mqttClient(wifiClient);
bool wifiConfigured = false;
bool mqttOk = false;
unsigned long lastRetryMs = 0;

bool isWifiConfigured();
void onMqttMessage(char* topic, byte* payload, unsigned int length);
bool tryConnectMqtt();
void handleNetwork(unsigned long now);
void publishTelemetry();
#endif

// State sistem
SystemMode    systemMode    = MODE_AUTO;
unsigned long manualSince   = 0;
AirStatus     airStat       = AIR_BAIK;
BuzzerMode    buzzerMode    = BUZZ_OFF;
BuzzerMode    prevBuzzerMode = BUZZ_OFF;
bool          buzzerPinHigh = false;
unsigned long lastBuzzToggle = 0;
const char*   ledState      = "GREEN";

// Buffer moving average (tanpa alokasi dinamis)
float  bufTemp[FILTER_SIZE] = {0.0f};
float  bufHum[FILTER_SIZE]  = {0.0f};
size_t bufIdx               = 0;
size_t bufCount             = 0;

// Variabel sensor & hasil klasifikasi
float         temp          = 0.0f;
float         hum           = 0.0f;
float         heatIndex     = 0.0f;
float         envFactor     = 1.0f;
int           aqiVal        = 0;
bool          haveData      = false;
uint8_t       dhtFailCount  = 0;

bool          hasPrevMetrics = false;
int           prevAqiVal     = 0;
float         prevTempVal    = 0.0f;
bool          earlyWarning   = false;
unsigned long warnUntil      = 0;

unsigned long lastReadMs = 0;
unsigned long lastPubMs  = 0;

// ========================
// FUNGSI MATEMATIKA & KLASIFIKASI LITE
// ========================
float mapFloatClamped(float x, float inMin, float inMax, float outMin, float outMax) {
  if (inMax == inMin) {
    return outMin;
  }
  float ratio = (x - inMin) / (inMax - inMin);
  if (ratio < 0.0f) {
    ratio = 0.0f;
  } else if (ratio > 1.0f) {
    ratio = 1.0f;
  }
  return outMin + ratio * (outMax - outMin);
}

void updateMovingAverage(float newTemp, float newHum) {
  bufTemp[bufIdx] = newTemp;
  bufHum[bufIdx]  = newHum;
  bufIdx = (bufIdx + 1) % FILTER_SIZE;
  if (bufCount < FILTER_SIZE) {
    bufCount++;
  }

  float sumT = 0.0f;
  float sumH = 0.0f;
  for (size_t i = 0; i < bufCount; i++) {
    sumT += bufTemp[i];
    sumH += bufHum[i];
  }
  temp = sumT / static_cast<float>(bufCount);
  hum  = sumH / static_cast<float>(bufCount);
}

float calculateSubIndexTemp(float t) {
  if (t <= 28.0f) {
    return mapFloatClamped(t, 20.0f, 28.0f, 0.0f, 35.0f);
  }
  if (t <= TEMP_HOT) {
    return mapFloatClamped(t, 28.0f, TEMP_HOT, 36.0f, 100.0f);
  }
  return mapFloatClamped(t, TEMP_HOT, 45.0f, 101.0f, 250.0f);
}

float calculateSubIndexHum(float h) {
  if (h < 30.0f) {
    return mapFloatClamped(30.0f - h, 0.0f, 30.0f, 101.0f, 150.0f);
  }
  if (h < HUM_DRY) {
    return mapFloatClamped(HUM_DRY - h, 0.0f, 15.0f, 51.0f, 95.0f);
  }
  if (h < 55.0f) {
    return mapFloatClamped(55.0f - h, 0.0f, 10.0f, 30.0f, 50.0f);
  }
  if (h <= 85.0f) {
    return 20.0f;
  }
  return mapFloatClamped(h, 85.0f, 100.0f, 25.0f, 45.0f);
}

int calculateLiteRiskIndex(float t, float h) {
  float idxT = calculateSubIndexTemp(t);
  float idxH = calculateSubIndexHum(h);

  // Faktor pengali lingkungan selaras dengan main.py
  float factor = 1.0f;
  if (t > 33.0f) {
    factor += 0.10f;
  }
  if (h < HUM_DRY) {
    factor += 0.10f;
  } else if (h > 70.0f) {
    factor -= 0.05f;
  }
  envFactor = roundf(factor * 100.0f) / 100.0f;

  float base = (idxT >= 101.0f || idxH >= 101.0f)
                   ? max(idxT, idxH)
                   : (0.7f * idxT + 0.3f * idxH);

  int finalRisk = static_cast<int>(roundf(base * envFactor));
  return constrain(finalRisk, 0, 500);
}

AirStatus updateAirStatus(AirStatus current, int risk) {
  if (current == AIR_BAIK) {
    if (risk >= AQI_TH_BURUK) return AIR_BURUK;
    if (risk >= AQI_TH_SEDANG) return AIR_SEDANG;
    return AIR_BAIK;
  }
  if (current == AIR_SEDANG) {
    if (risk >= AQI_TH_BURUK) return AIR_BURUK;
    if (risk < AQI_TH_SEDANG - HYST_AQI) return AIR_BAIK;
    return AIR_SEDANG;
  }
  if (risk < AQI_TH_BURUK - HYST_AQI) {
    if (risk < AQI_TH_SEDANG - HYST_AQI) return AIR_BAIK;
    return AIR_SEDANG;
  }
  return AIR_BURUK;
}

const char* airStatusToStr(AirStatus s) {
  switch (s) {
    case AIR_BURUK:  return "BURUK";
    case AIR_SEDANG: return "SEDANG";
    default:         return "BAIK";
  }
}

const char* buzzerModeToStr(BuzzerMode b) {
  switch (b) {
    case BUZZ_ALARM: return "ALARM";
    case BUZZ_WARN:  return "WARN";
    default:         return "OFF";
  }
}

// ========================
// LOGIKA AUTO / MANUAL & ACTIVE BUZZER
// ========================
void applyAuto() {
  if (airStat == AIR_BURUK) {
    buzzerMode = BUZZ_ALARM;
    ledState = "RED";
  } else if (earlyWarning) {
    buzzerMode = BUZZ_WARN;
    ledState = "WARNING_BLINK";
  } else if (airStat == AIR_SEDANG) {
    buzzerMode = BUZZ_OFF;
    ledState = "YELLOW";
  } else {
    buzzerMode = BUZZ_OFF;
    ledState = "GREEN";
  }
}

void enterManual(unsigned long now) {
  systemMode = MODE_MANUAL;
  manualSince = now;
}

void checkManualTimeout(unsigned long now) {
  if (systemMode == MODE_MANUAL && (now - manualSince) >= MANUAL_TIMEOUT_MS) {
    systemMode = MODE_AUTO;
    Serial.println(F("[MODE] Timeout MANUAL -> AUTO"));
    if (haveData) {
      applyAuto();
    }
  }
}

void buzzerOn(unsigned int freq) {
#if BUZZER_IS_PASSIVE
  tone(PIN_BUZZER, freq);
#else
  (void)freq;
  digitalWrite(PIN_BUZZER, HIGH);
#endif
}

void buzzerOff() {
#if BUZZER_IS_PASSIVE
  noTone(PIN_BUZZER);
  pinMode(PIN_BUZZER, OUTPUT);
#endif
  digitalWrite(PIN_BUZZER, LOW);
}

void updateBuzzer(unsigned long now) {
  if (buzzerMode == BUZZ_OFF) {
    if (buzzerPinHigh || prevBuzzerMode != BUZZ_OFF) {
      buzzerOff();
      buzzerPinHigh = false;
    }
    prevBuzzerMode = BUZZ_OFF;
    return;
  }

  unsigned int freq = (buzzerMode == BUZZ_ALARM) ? BUZZ_FREQ_ALARM : BUZZ_FREQ_WARN;

#if ALARM_CONTINUOUS
  if (buzzerMode == BUZZ_ALARM) {
    if (prevBuzzerMode != BUZZ_ALARM || !buzzerPinHigh) {
      prevBuzzerMode = BUZZ_ALARM;
      buzzerPinHigh = true;
      lastBuzzToggle = now;
      buzzerOn(freq);
    }
    return;
  }
#endif

  unsigned long intervalOn  = (buzzerMode == BUZZ_ALARM) ? BUZZ_ALARM_ON_MS  : BUZZ_WARN_ON_MS;
  unsigned long intervalOff = (buzzerMode == BUZZ_ALARM) ? BUZZ_ALARM_OFF_MS : BUZZ_WARN_OFF_MS;

  // Segera bunyikan saat baru masuk mode aktif agar respons instan (termasuk pergantian mode/frekuensi)
  if (buzzerMode != prevBuzzerMode) {
    prevBuzzerMode = buzzerMode;
    buzzerPinHigh = true;
    lastBuzzToggle = now;
    buzzerOn(freq);
    return;
  }

  unsigned long currentInterval = buzzerPinHigh ? intervalOn : intervalOff;
  if ((now - lastBuzzToggle) >= currentInterval) {
    lastBuzzToggle = now;
    buzzerPinHigh = !buzzerPinHigh;
    if (buzzerPinHigh) {
      buzzerOn(freq);
    } else {
      buzzerOff();
    }
  }
}

// ========================
// TAMPILAN OLED SSD1306 (128x64)
// ========================
void updateOledScreen() {
  if (!oledOk) {
    return;
  }

  display.clearDisplay();
  display.setTextWrap(false);
  display.setTextColor(SSD1306_WHITE);

  // Baris Header (y=0..8)
  display.setTextSize(1);
  display.setCursor(0, 0);
  display.print(F("AIRAMI LITE"));

  display.setCursor(86, 0);
#if ENABLE_MQTT
  display.print(mqttOk ? F("MQTT:OK") : F("MQTT:X"));
#else
  display.print(F("OFFLINE"));
#endif

  display.drawFastHLine(0, 10, SCREEN_WIDTH, SSD1306_WHITE);

  if (!haveData) {
    display.setCursor(0, 22);
    display.print(F("Membaca DHT11..."));
    if (dhtFailCount >= 3) {
      display.setCursor(0, 36);
      display.print(F("Cek kabel GPIO 4"));
    }
    display.display();
    return;
  }

  // Baris Suhu & Kelembapan (y=13..28, ukuran besar)
  char buf[32];
  display.setTextSize(2);
  display.setCursor(0, 13);
  snprintf(buf, sizeof(buf), "%.1fC", temp);
  display.print(buf);

  display.setCursor(76, 13);
  snprintf(buf, sizeof(buf), "%.0f%%", hum);
  display.print(buf);

  // Baris Heat Index & Faktor Lingkungan (y=32..39)
  display.setTextSize(1);
  display.setCursor(0, 32);
  snprintf(buf, sizeof(buf), "HI:%.1fC Env:%.2fx", heatIndex, envFactor);
  display.print(buf);

  // Baris Status Risiko (y=42..52)
  if (airStat == AIR_BURUK || earlyWarning) {
    display.fillRect(0, 42, SCREEN_WIDTH, 11, SSD1306_WHITE);
    display.setTextColor(SSD1306_BLACK);
    display.setCursor(2, 44);
    const char* tag = (airStat == AIR_BURUK) ? "ALARM" : "SPIKE";
    snprintf(buf, sizeof(buf), "%s Risk:%d %s", tag, aqiVal, airStatusToStr(airStat));
    display.print(buf);
    display.setTextColor(SSD1306_WHITE);
  } else {
    display.setCursor(0, 44);
    snprintf(buf, sizeof(buf), "Risk:%d (%s)", aqiVal, airStatusToStr(airStat));
    display.print(buf);
  }

  // Baris Footer (y=56..63)
  display.setCursor(0, 56);
  snprintf(
      buf,
      sizeof(buf),
      "Buz:%-5s  M:%s",
      buzzerModeToStr(buzzerMode),
      (systemMode == MODE_AUTO) ? "AUTO" : "MAN"
  );
  display.print(buf);

  display.display();
}

// ========================
// PEMBACAAN SENSOR DHT11 & DETEKSI ANOMALI
// ========================
void readSensors(unsigned long now) {
  float rawHum  = dht.readHumidity();
  float rawTemp = dht.readTemperature();

  if (isnan(rawTemp) || isnan(rawHum)) {
    if (dhtFailCount < 255) {
      dhtFailCount++;
    }
    Serial.printf("[DHT11] Gagal membaca sensor (gagal ke-%u)\n", dhtFailCount);
    return;
  }

  dhtFailCount = 0;
  updateMovingAverage(rawTemp, rawHum);

  float hi = dht.computeHeatIndex(temp, hum, false);
  heatIndex = isnan(hi) ? temp : hi;

  aqiVal  = calculateLiteRiskIndex(temp, hum);
  airStat = updateAirStatus(airStat, aqiVal);

  int   deltaAqi  = hasPrevMetrics ? (aqiVal - prevAqiVal) : 0;
  float deltaTemp = hasPrevMetrics ? (temp - prevTempVal) : 0.0f;
  prevAqiVal     = aqiVal;
  prevTempVal    = temp;
  hasPrevMetrics = true;

  if (deltaAqi >= WARN_DELTA_AQI || deltaTemp >= WARN_DELTA_TEMP) {
    earlyWarning = true;
    warnUntil = now + WARN_HOLD_MS;
  } else if (earlyWarning && static_cast<long>(now - warnUntil) >= 0) {
    earlyWarning = false;
  }

  haveData = true;

  Serial.printf(
      "[SENSOR] T:%.1fC H:%.0f%% HI:%.1fC Risk:%d (%s) Warn:%s\n",
      temp, hum, heatIndex, aqiVal, airStatusToStr(airStat),
      earlyWarning ? "YA" : "TIDAK"
  );
}

// ========================
// JARINGAN WIFI & MQTT TLS
// ========================
#if ENABLE_MQTT
bool isWifiConfigured() {
  return strlen(WIFI_SSID) > 0 && strcmp(WIFI_SSID, "NAMA_WIFI_ANDA") != 0;
}

void onMqttMessage(char* topic, byte* payload, unsigned int length) {
  if (strcmp(topic, TOPIC_CONTROL) != 0) {
    return;
  }

  String cmd;
  cmd.reserve(length);
  for (unsigned int i = 0; i < length; i++) {
    cmd += static_cast<char>(payload[i]);
  }
  cmd.trim();
  cmd.toUpperCase();

  Serial.printf("[CMD MASUK] %s\n", cmd.c_str());

  unsigned long now = millis();
  if (cmd == "MODE_AUTO") {
    systemMode = MODE_AUTO;
    if (haveData) {
      applyAuto();
    }
  } else if (cmd == "MODE_MANUAL" || cmd == "OFF") {
    enterManual(now);
    buzzerMode = BUZZ_OFF;
    ledState = "OFF";
  } else if (cmd == "ON") {
    enterManual(now);
    buzzerMode = BUZZ_ALARM;
    ledState = "ALL_ON";
  } else if (cmd == "VENT_OPEN" || cmd == "VENT_CLOSE") {
    Serial.println(F("[INFO] Airami Lite tidak memakai servo ventilasi."));
  }

  updateOledScreen();
}

bool tryConnectMqtt() {
  if (WiFi.status() != WL_CONNECTED) {
    return false;
  }

  Serial.print(F("[MQTT] Menghubungkan ke EMQX Cloud... "));
  uint64_t chipId = ESP.getEfuseMac();
  char clientId[40];
  snprintf(clientId, sizeof(clientId), "ESP32-Lite-%04X%08X",
           static_cast<uint16_t>(chipId >> 32),
           static_cast<uint32_t>(chipId));

  if (mqttClient.connect(clientId, BROKER_USER, BROKER_PASS)) {
    Serial.println(F("terhubung!"));
    mqttClient.subscribe(TOPIC_CONTROL);
    return true;
  }

  Serial.printf("gagal (rc=%d)\n", mqttClient.state());
  return false;
}

void handleNetwork(unsigned long now) {
  if (!wifiConfigured) {
    mqttOk = false;
    return;
  }

  if (mqttClient.connected()) {
    mqttOk = true;
    mqttClient.loop();
    return;
  }

  mqttOk = false;
  if ((now - lastRetryMs) >= RETRY_MS) {
    lastRetryMs = now;
    if (WiFi.status() != WL_CONNECTED) {
      Serial.println(F("[WIFI] Menghubungkan ulang..."));
      WiFi.begin(WIFI_SSID, WIFI_PASS);
    } else {
      mqttOk = tryConnectMqtt();
    }
  }
}

void publishTelemetry() {
  if (!mqttOk || !mqttClient.connected() || !haveData) {
    return;
  }

  char payload[384];
  int written = snprintf(
      payload,
      sizeof(payload),
      "{\"temperature\":%.1f,\"humidity\":%.0f,\"heat_index\":%.1f,"
      "\"light\":0,\"pm25\":0.0,\"co2_ppm\":400,"
      "\"env_multiplier\":%.2f,\"aqi\":%d,\"smoke_status\":\"AMAN\","
      "\"air_status\":\"%s\",\"led\":\"%s\",\"vent\":\"LITE_NO_SERVO\","
      "\"servo_angle\":0,\"warning\":%s,\"mode\":\"%s\",\"variant\":\"lite\"}",
      temp,
      hum,
      heatIndex,
      envFactor,
      aqiVal,
      airStatusToStr(airStat),
      ledState,
      earlyWarning ? "true" : "false",
      (systemMode == MODE_AUTO) ? "AUTO" : "MANUAL"
  );

  if (written <= 0 || written >= static_cast<int>(sizeof(payload))) {
    Serial.println(F("[PUB] Payload JSON terpotong, dibatalkan."));
    return;
  }

  if (mqttClient.publish(TOPIC_DATA, payload)) {
    Serial.printf("[PUB] %s\n", payload);
  } else {
    Serial.println(F("[PUB] Gagal publish telemetri."));
    mqttOk = false;
  }
}
#endif

// ========================
// SETUP & LOOP UTAMA
// ========================
void setup() {
  // Amankan GPIO 14 paling awal & set arus driver maksimum (GPIO_DRIVE_CAP_3)
  pinMode(PIN_BUZZER, OUTPUT);
  digitalWrite(PIN_BUZZER, LOW);
  gpio_set_drive_capability(static_cast<gpio_num_t>(PIN_BUZZER), GPIO_DRIVE_CAP_3);

  Serial.begin(115200);
  delay(200);
  Serial.println(F("\n=== AIRAMI LITE ESP32 START ==="));

  // Uji singkat buzzer saat boot (150 ms)
  buzzerOn(BUZZ_FREQ_BOOT);
  delay(150);
  buzzerOff();

  // Inisialisasi I2C & OLED SSD1306
  Wire.begin(PIN_SDA, PIN_SCL);
  if (display.begin(SSD1306_SWITCHCAPVCC, OLED_ADDR)) {
    oledOk = true;
    display.clearDisplay();
    display.setTextSize(1);
    display.setTextColor(SSD1306_WHITE);
    display.setCursor(0, 16);
    display.println(F("AIRAMI LITE"));
    display.setCursor(0, 30);
    display.println(F("Inisialisasi..."));
    display.display();
    Serial.println(F("[OLED] SSD1306 terdeteksi pada 0x3C"));
  } else {
    oledOk = false;
    Serial.println(F("[OLED] Gagal inisialisasi SSD1306! Cek SDA=21, SCL=22."));
  }

  // Inisialisasi sensor DHT11
  dht.begin();
  Serial.println(F("[DHT11] Inisialisasi pada GPIO 4"));

#if ENABLE_MQTT
  wifiClient.setInsecure();
  mqttClient.setServer(BROKER_HOST, BROKER_PORT);
  mqttClient.setCallback(onMqttMessage);
  mqttClient.setBufferSize(512);

  wifiConfigured = isWifiConfigured();
  if (wifiConfigured) {
    if (oledOk) {
      display.setCursor(0, 44);
      display.println(F("Koneksi WiFi..."));
      display.display();
    }

    WiFi.mode(WIFI_STA);
    WiFi.begin(WIFI_SSID, WIFI_PASS);
    unsigned long wifiStart = millis();
    Serial.printf("[WIFI] Menghubungkan ke %s", WIFI_SSID);
    while (WiFi.status() != WL_CONNECTED && (millis() - wifiStart) < WIFI_BOOT_TIMEOUT_MS) {
      delay(250);
      Serial.print('.');
    }
    Serial.println();

    if (WiFi.status() == WL_CONNECTED) {
      Serial.printf("[WIFI] Terhubung! IP: %s\n", WiFi.localIP().toString().c_str());
      mqttOk = tryConnectMqtt();
    } else {
      Serial.println(F("[WIFI] Timeout boot, lanjut ke mode pemantauan lokal + auto-retry."));
    }
  } else {
    Serial.println(F("[WIFI] SSID belum diisi -> berjalan dalam mode pemantauan lokal."));
  }
  lastRetryMs = millis();
#endif

  unsigned long now = millis();
  lastReadMs = now - READ_MS;  // Agar pembacaan pertama segera dijalankan
  lastPubMs  = now;
}

void loop() {
  unsigned long now = millis();

#if ENABLE_MQTT
  handleNetwork(now);
#endif

  checkManualTimeout(now);
  updateBuzzer(now);

  if ((now - lastReadMs) >= READ_MS) {
    lastReadMs = now;
    readSensors(now);
    if (systemMode == MODE_AUTO && haveData) {
      applyAuto();
    }
    updateOledScreen();
  }

#if ENABLE_MQTT
  if ((now - lastPubMs) >= PUB_MS) {
    lastPubMs = now;
    publishTelemetry();
  }
#endif
}
