# Airami v3: Sistem IoT Pencegah Paparan Polusi Udara Dalam Ruang

![ESP32](https://img.shields.io/badge/ESP32-DevKit_C_V4-E7352C?style=flat-square&logo=espressif&logoColor=white)
![MicroPython](https://img.shields.io/badge/MicroPython-v1.23%2B-2B5B84?style=flat-square&logo=python&logoColor=white)
![MQTT](https://img.shields.io/badge/MQTT-TLS_8883-660066?style=flat-square&logo=mqtt&logoColor=white)
![Broker](https://img.shields.io/badge/Broker-EMQX-00B173?style=flat-square)
![Status](https://img.shields.io/badge/status-prototipe_hardware_karhutla-lightgrey?style=flat-square)

Firmware **ESP32 DevKit C V4 (MicroPython)** untuk perangkat fisik yang memantau kualitas udara secara *real-time* dengan studi kasus mitigasi **Kebakaran Hutan dan Lahan (Karhutla)**. Versi v3 memakai model **Weighted Risk Score (WRS)** lima fitur relatif dari DHT11, LDR, dan MQ-2. Data ditampilkan di OLED, dikirim sebagai telemetri JSON via MQTT TLS ke EMQX Cloud, dan aktuator (LED, *buzzer*, **fan via MOSFET**, serta **ventilasi servo proporsional terbalik**) dikendalikan otomatis di sisi *edge*.

> [!NOTE]
> Proyek ini adalah bagian dari sistem *edge-AIoT* Airami yang terintegrasi dengan dasbor analitik Google Colab (*K-Means Clustering* & *Z-Score Anomaly*) serta kendali dua arah via Bot Telegram.
>
> Berkas `diagram.json` disertakan agar firmware yang sama dapat dijalankan di simulasi **Wokwi** (set `DHT_TYPE = "DHT22"`).

## Fitur Utama

- **Model AI di Edge (Random Forest):** ESP32 mengklasifikasikan setiap pembacaan sendiri dengan model scikit-learn hasil training di [`airami-dashboard`](airami-dashboard/), diekspor ke `edge_model.py`. Aktuator mengikuti prediksi model, bukan aturan if-else, dan tetap berjalan tanpa WiFi.
- **Fitur WRS v3 (5 Fitur):** Respons gas (`SG`), laju kenaikan gas (`SD`), suhu (`ST`), kelembapan (`SH`), dan penurunan cahaya (`SV`) menjadi masukan model. Skor WRS 0-100 tetap dihitung sebagai indeks pembanding.
- **Filter Moving Average:** Penghalusan sinyal 5 sampel untuk meredam derau sensor.
- **Kalibrasi Baseline Saat Boot:** Pemanasan heater MQ-2 selama 120 detik, lalu pengambilan baseline MQ-2 dan LDR di udara bersih.
- **Debounce Prediksi:** Kenaikan status langsung diterapkan; penurunan status menunggu 2 prediksi berturut-turut agar servo dan buzzer tidak berkedip. Tanpa `edge_model.py`, firmware kembali ke klasifikasi WRS berhisteresis (`AMAN` < 30, `BERESIKO` 30-60, `BAHAYA` ≥ 60) dan menandainya di OLED (`WRS!`) serta telemetri.
- **Ventilasi Proporsional Terbalik:** Servo terbuka penuh (180°) saat `AMAN`, menyempit (90°) saat `BERESIKO`, dan tertutup rapat (0°) saat `BAHAYA`.
- **Fan Mitigasi:** Fan 5V/12V via MOSFET pada GPIO27 menyala saat `BAHAYA`.
- **Mode AUTO & MANUAL:** Logika berprioritas otomatis di sisi *edge* dengan *auto-timeout* 5 menit pada mode manual demi keamanan penghuni.
- **Dasbor Streamlit ([`airami-dashboard`](airami-dashboard/)):** Data *real-time*, prediksi model, prakiraan 5 menit, perekaman dataset berlabel, training dan evaluasi model, asisten LLM, server MCP, serta mode simulasi.
- **Bot Telegram Dua Arah (di dasbor):** Peringatan BAHAYA, *all clear*, dan peringatan dini dari prakiraan; `/status` untuk semua orang; perintah kendali (`/auto`, `/manual`, `/vent_open`, `/vent_close`, `/led_on`, `/led_off`) hanya untuk chat yang diizinkan.

## Model WRS v3

```
ST = clamp((T - 28) / (45 - 28) * 100)
SH = clamp((60 - RH) / (60 - 20) * 100)
SV = clamp((L0 - L) / LDR_reference_drop * 100)
SG = clamp((MQ2_now - MQ2_baseline) / (MQ2_reference - MQ2_baseline) * 100)
SD = clamp(max(0, MQ2_now - MQ2_previous) / (120 ADC/s * dt) * 100)

WRS = 0.55*SG + 0.20*SD + 0.10*ST + 0.05*SH + 0.10*SV
```

| Status | Rentang WRS | LED | Servo | Fan | Buzzer |
|---|---|---|---|---|---|
| `AMAN` | < 30 | Hijau | 180° (buka) | Mati | Mati |
| `BERESIKO` | 30 - 60 | Kuning | 90° (setengah) | Mati | Mati |
| `BAHAYA` | ≥ 60 | Merah | 0° (tutup) | Nyala | Nyala |

> [!WARNING]
> `SG` dan `SD` adalah respons relatif MQ-2, **bukan ppm, PM2.5, atau CO₂**. `SV` adalah proksi penurunan cahaya, **bukan visibilitas dalam meter**. Bobot, titik referensi, dan ambang klasifikasi adalah hipotesis desain prototipe yang **wajib dikalibrasi dan divalidasi eksperimental** sebelum diklaim sebagai ambang kualitas udara resmi.

## Komponen & Wiring

| Komponen | Pin Modul | Pin ESP32 | GPIO | Catatan |
|---|---|---|---|---|
| DHT11 (suhu & kelembapan) | VCC / GND / DATA | 3V3 / GND / D15 | 15 | Ganti `DHT_TYPE` ke `DHT22` untuk Wokwi |
| OLED SSD1306 128x64 | VCC / GND / SCL / SDA | 3V3 / GND / D22 / D21 | 22, 21 | I2C alamat `0x3C` |
| LDR (photoresistor / cahaya) | VCC / GND / AO | 3V3 / GND / D34 | 34 | ADC1, input-only |
| Sensor gas MQ-2 | VCC / GND / AOUT | 5V (VIN) / GND / D35 | 35 | Heater butuh 5V; AOUT **wajib** lewat pembagi tegangan 10k/20k |
| LED merah + resistor 220 Ω | A → GPIO, C → resistor → GND | D2 | 2 | Status BAHAYA |
| LED kuning + resistor 220 Ω | A → GPIO, C → resistor → GND | D4 | 4 | Status BERESIKO |
| LED hijau + resistor 220 Ω | A → GPIO, C → resistor → GND | D5 | 5 | Status AMAN |
| Servo (ventilasi proporsional) | V+ / GND / PWM | 5V eksternal / GND bersama / D18 | 18 | PWM 50 Hz: 0° tertutup, 180° terbuka |
| Buzzer pasif | 1 (GND) / 2 (sinyal) | GND / D19 | 19 | Digerakkan PWM 1500 Hz |
| **Fan 5V/12V via MOSFET** | Gate / Source / Drain | D27 / GND / Fan− | 27 | Gunakan MOSFET logic-level, catu terpisah, dioda flyback, GND bersama |

> [!WARNING]
> Pin GPIO ESP32 hanya tahan 3,3V. Keluaran AOUT MQ-2 dapat mencapai 5V, jadi hubungkan lewat pembagi tegangan (AOUT → 10k → D35 → 20k → GND). Servo dan fan jangan diberi daya dari pin 5V ESP32: gunakan catu terpisah, satukan GND, pasang kapasitor 470 µF di jalur daya servo, dan dioda flyback pada fan agar board tidak *reset*.

> [!TIP]
> Pin analog memakai kanal `ADC1` (`GPIO 34`, `35`) agar tetap terbaca saat WiFi aktif. `diagram.json` memakai LED biru sebagai pengganti fan karena Wokwi tidak menyediakan model fan; pada perangkat fisik GPIO27 menggerakkan gerbang MOSFET.
>
> Polaritas LDR berbeda antar modul. `LDR_DARK_HIGH = True` dipakai untuk modul fisik yang ADC-nya naik saat gelap; set `False` untuk Wokwi yang ADC-nya turun saat cahaya berkurang. Cek dengan menutup sensor: jika `SV` tetap 0 saat gelap, balik nilainya.

## Arsitektur Sistem

```mermaid
flowchart LR
    S["DHT11 (T/RH), LDR, Sensor Gas MQ-2"] --> F["Moving average filter (5 sampel)"]
    F --> O["OLED SSD1306"]
    F --> W["Fitur WRS v3 (SG, SD, ST, SH, SV)"]
    CAL["Pemanasan & kalibrasi baseline MQ-2/LDR saat boot"] --> W
    W --> K["Model AI Random Forest (edge_model.py) + debounce"]
    K --> A["Logika AUTO (Servo, Fan, LED, Buzzer)"]
    A --> L["LED Merah / Kuning / Hijau"]
    A --> Z["Buzzer Alarm"]
    A --> V["Servo Ventilasi (0° - 180°)"]
    A --> N["Fan via MOSFET (GPIO27)"]
    F --> M["WiFi + MQTT TLS (Port 8883)"]
    M <--> B[("Broker EMQX Cloud")]
    B -- Telemetri JSON + prediksi --> C["Dasbor Streamlit (airami-dashboard)"]
    C -- Notifikasi & Kendali --> TG["Bot Telegram (API)"]
```

## Menjalankan di ESP32

1. Pasang alat bantu dan *flash* firmware MicroPython v1.23 atau lebih baru ([ESP32_GENERIC](https://micropython.org/download/ESP32_GENERIC/)):

   ```bash
   pipx install esptool
   pipx install mpremote
   esptool.py --chip esp32 --port /dev/ttyUSB0 erase_flash
   esptool.py --chip esp32 --port /dev/ttyUSB0 --baud 460800 write_flash -z 0x1000 ESP32_GENERIC-<versi>.bin
   ```

2. Salin `config.example.py` menjadi `config.py`, lalu isi WiFi, kredensial EMQX, dan `DHT_TYPE`. `config.py` sudah tercantum di `.gitignore`.
3. Unduh sertifikat CA dari konsol EMQX Cloud (`emqxsl-ca.crt`) agar ESP32 memverifikasi broker. Jam ESP32 disinkronkan via NTP saat boot karena verifikasi sertifikat membutuhkannya.
4. Unggah berkas ke board dan pantau log:

   ```bash
   mpremote cp emqxsl-ca.crt :emqxsl-ca.crt
   mpremote cp config.py :config.py
   tools/deploy   # main.py + edge_model.py (model AI dari dasbor) dikompilasi ke .mpy, diunggah, lalu reset
   mpremote repl
   ```

   Jangan unggah `main.py` atau `edge_model.py` mentah: kompilasi di ESP32 menghabiskan RAM yang dibutuhkan TLS, sehingga koneksi MQTT gagal (`certificate is not correctly signed by the trusted CA`, `ENOMEM`, atau macet). `tools/deploy` memakai `mpy-cross` (dari PATH, atau lewat `uvx`) dan memasang `main.py` kecil di board yang menjalankan `firmware.mpy`.

Saat boot, OLED menampilkan hitung mundur pemanasan MQ-2 selama 120 detik (`GAS_WARMUP_S`), lalu mengkalibrasi baseline gas dan cahaya. Nyalakan perangkat di udara bersih. MQ-2 baru sebaiknya di-*burn-in* 24 jam sebelum dipakai.

Bila port `/dev/ttyUSB0` tidak muncul, pastikan driver `cp210x` termuat (`lsmod | grep cp210x`); bila muncul tetapi akses ditolak, tambahkan pengguna ke grup `uucp` (Arch/CachyOS) atau `dialout` (Debian/Ubuntu).

## Menjalankan di Wokwi

1. Buat proyek ESP32 MicroPython di [Wokwi](https://wokwi.com/) dan impor `diagram.json` serta `main.py`.
2. Buat `config.py` di proyek Wokwi dengan `WIFI_SSID = "Wokwi-GUEST"`, `WIFI_PASS = ""`, kredensial EMQX, `MQTT_CA_FILE`, `DHT_TYPE = "DHT22"`, dan `LDR_DARK_HIGH = False`.
3. Untuk uji tanpa cloud, isi kredensial apa adanya; koneksi MQTT akan gagal tetapi kontrol lokal (OLED, LED, servo, buzzer, fan) tetap berjalan.
4. Setelah boot, geser slider MQ-2 ke atas untuk menaikkan `SG`/`SD`, turunkan cahaya LDR untuk menaikkan `SV`, dan ubah suhu/kelembapan DHT22 untuk `ST`/`SH`.

## Dasbor Google Colab (lama)

> [!NOTE]
> Digantikan oleh dasbor Streamlit di [`airami-dashboard`](airami-dashboard/), termasuk bot Telegram. Jangan jalankan notebook ini bersamaan dengan dasbor: dua program yang membaca bot Telegram yang sama akan saling bentrok.

Buka [`Smart_Environment_Monitor_&_Remote_LED_Control.ipynb`](Smart_Environment_Monitor_&_Remote_LED_Control.ipynb) di Google Colab, lalu isi **Colab Secrets** (ikon kunci di sidebar) dan aktifkan akses notebook untuk masing-masing:

| Secret | Isi |
|---|---|
| `EMQX_HOST` | Alamat broker EMQX Cloud |
| `EMQX_USER` / `EMQX_PASS` | Kredensial MQTT untuk dasbor |
| `TELEGRAM_TOKEN` | Token bot dari @BotFather |
| `TELEGRAM_CHAT_ID` | ID chat penerima notifikasi |

Jalankan semua sel. Dasbor menunggu telemetri pertama di topik `iot/esp32-lab-01/telemetry`, lalu memperbarui grafik setiap ada data baru dan melayani perintah Bot Telegram.

### Format Telemetri

```json
{
  "temperature": 30.1,
  "humidity": 58,
  "light": 1820,
  "mq2": 940,
  "sg": 12.5,
  "sd": 3.2,
  "st": 12.4,
  "sh": 4.0,
  "sv": 8.7,
  "wrs": 10.1,
  "status": "AMAN",
  "led": "GREEN",
  "vent": "OPEN_CLEAN(180)",
  "servo_angle": 180,
  "fan": false,
  "mode": "AUTO",
  "engine": "edge-ml",
  "prediction": "AMAN",
  "confidence": 0.94,
  "probabilities": {"AMAN": 0.94, "BERESIKO": 0.06, "BAHAYA": 0.0},
  "model": "2026-12-06T03:20:25+00:00"
}
```

## Catatan Kalibrasi & Keselamatan

- Baseline MQ-2/LDR diambil saat boot; mulai dari kondisi bersih/normal.
- `MQ2_REFERENCE_SPAN_DEFAULT = 1800` adalah nilai sementara. Ganti dengan titik respons tinggi yang terukur.
- `LDR_DROP_REFERENCE_RATIO = 0.60` adalah asumsi default. Ganti dengan kondisi gelap/asap terukur.
- `120 ADC/s` adalah referensi laju awal, bukan ambang asap fisik yang dipublikasikan.
- Bobot dan ambang WRS adalah hipotesis rekayasa AIRAMI, bukan batas AQI resmi.
- Selama kabut asap luar ruangan, membuang udara dalam ruangan dapat menarik udara tercemar masuk. Ventilasi nyata memerlukan filtrasi dan jalur udara yang dirancang aman.
