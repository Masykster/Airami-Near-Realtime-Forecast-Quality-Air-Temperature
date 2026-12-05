# Airami: Sistem IoT Pencegah Paparan Polusi Udara Dalam Ruang

![ESP32](https://img.shields.io/badge/ESP32-DevKit_C_V4-E7352C?style=flat-square&logo=espressif&logoColor=white)
![MicroPython](https://img.shields.io/badge/MicroPython-v1.23%2B-2B5B84?style=flat-square&logo=python&logoColor=white)
![MQTT](https://img.shields.io/badge/MQTT-TLS_8883-660066?style=flat-square&logo=mqtt&logoColor=white)
![Broker](https://img.shields.io/badge/Broker-EMQX-00B173?style=flat-square)
![Status](https://img.shields.io/badge/status-prototipe_hardware_karhutla-lightgrey?style=flat-square)

Firmware **ESP32 DevKit C V4 (MicroPython)** untuk perangkat fisik yang memantau kualitas udara secara *real-time* dengan studi kasus mitigasi **Kebakaran Hutan dan Lahan (Karhutla)**. Sistem ini memantau lima parameter lingkungan (suhu, kelembapan, cahaya, partikulat asap $\text{PM}_{2.5}$, dan gas $\text{CO}_2$), menampilkan data secara live di OLED, mengirim telemetri JSON via MQTT ke EMQX Cloud, serta mengendalikan aktuator otomatis berupa LED, *buzzer*, dan **ventilasi servo proporsional terbalik** untuk memblokir infiltrasi asap luar ruangan.

> [!NOTE]
> Proyek ini adalah bagian dari sistem *edge-AIoT* Airami yang terintegrasi dengan dasbor analitik Google Colab (*K-Means Clustering* & *Z-Score Anomaly*) serta kendali dua arah via Bot Telegram.
>
> Versi simulasi Wokwi tersedia di branch [`wokwi`](../../tree/wokwi).

## Fitur Utama

- **Pemantauan Multi-Sensor (5 Parameter):** Membaca suhu/kelembapan (DHT11), visibilitas cahaya (LDR), partikulat asap $\text{PM}_{2.5}$ (potensiometer geser sebagai pengganti sensor debu), dan gas pembakaran (MQ-2, dikonversi menjadi estimasi $\text{CO}_2$).
- **Filter Moving Average:** Penghalusan sinyal 3 sampel untuk meredam derau (*noise*) sensor.
- **Kalkulasi EPA AQI & Faktor Lingkungan:** Konversi konsentrasi polutan ke indeks AQI standar US EPA yang dikalikan dengan faktor pengali termal dan kekeringan udara (*environmental multiplier*).
- **Logika Ventilasi Proporsional Terbalik (*Reverse Proportional Control*):** Servo ventilasi terbuka penuh ($180^\circ$) saat udara bersih, menyempit secara proporsional ($150^\circ \rightarrow 30^\circ$) saat udara *SEDANG*, bersiaga ($30^\circ$) saat *Early Warning*, dan tertutup rapat ($0^\circ$) saat udara *BURUK* (asap pekat Karhutla).
- **Deteksi Lonjakan Cepat (*Rate-of-Change Early Warning*):** Memicu peringatan dini akustik dan visual apabila terjadi kenaikan AQI mendadak ($\Delta\text{AQI} \ge 15\text{ poin/detik}$).
- **Mode AUTO & MANUAL:** Logika berprioritas otomatis di sisi *edge* dengan fitur *auto-timeout* 5 menit pada mode manual demi keamanan penghuni.
- **Integrasi Cloud & AI (Google Colab):** Visualisasi 4 panel grafik interaktif (Plotly), *K-Means Clustering* ($k=3$), dan deteksi anomali *Z-Score*.
- **Bot Telegram Dua Arah:** Notifikasi darurat otomatis dengan *cooldown* 60 detik serta perintah kendali jarak jauh (`/status`, `/vent_open`, `/vent_close`, `/auto`).

## Komponen & Wiring

| Komponen | Pin Modul | Pin ESP32 | GPIO | Catatan |
|---|---|---|---|---|
| DHT11 (suhu & kelembapan) | VCC / GND / DATA | 3V3 / GND / D15 | 15 | Data 1-wire |
| OLED SSD1306 128x64 | VCC / GND / SCL / SDA | 3V3 / GND / D22 / D21 | 22, 21 | I2C alamat `0x3C` |
| Slide Potentiometer (simulasi asap $\text{PM}_{2.5}$) | VCC / GND / SIG | 3V3 / GND / D33 | 33 | ADC1, input-only |
| LDR (photoresistor / cahaya) | VCC / GND / AO | 3V3 / GND / D34 | 34 | ADC1, input-only |
| Sensor gas MQ-2 (estimasi $\text{CO}_2$) | VCC / GND / AOUT | 5V (VIN) / GND / D35 | 35 | Heater butuh 5V; AOUT **wajib** lewat pembagi tegangan 10k/20k |
| LED merah + resistor 220 Ω | A → GPIO, C → resistor → GND | D2 | 2 | Status BURUK / Asap Pekat |
| LED kuning + resistor 220 Ω | A → GPIO, C → resistor → GND | D4 | 4 | Status SEDANG / Early Warning (kedip) |
| LED hijau + resistor 220 Ω | A → GPIO, C → resistor → GND | D5 | 5 | Status BAIK / Udara Bersih |
| Servo (ventilasi proporsional) | V+ / GND / PWM | 5V eksternal / GND bersama / D18 | 18 | PWM 50 Hz: 0° tertutup rapat, 180° terbuka penuh |
| Buzzer pasif | 1 (GND) / 2 (sinyal) | GND / D19 | 19 | Digerakkan PWM (1500 Hz & 2000 Hz); buzzer aktif tidak bisa memainkan nada |

> [!WARNING]
> Pin GPIO ESP32 hanya tahan 3,3V. Keluaran AOUT MQ-2 dapat mencapai 5V, jadi hubungkan lewat pembagi tegangan (AOUT → 10k → D35 → 20k → GND). Servo jangan diberi daya dari pin 5V ESP32: gunakan catu 5V terpisah, satukan GND, dan pasang kapasitor 470 µF di jalur daya servo agar board tidak *reset*.

> [!TIP]
> Pin analog memakai kanal `ADC1` (`GPIO 33`, `34`, `35`) agar tetap terbaca saat WiFi aktif. MQ-2 adalah sensor asap/gas mudah terbakar, bukan sensor $\text{CO}_2$ sejati; nilai `co2_ppm` adalah estimasi relatif terhadap titik nol udara bersih.

## Arsitektur Sistem

```mermaid
flowchart LR
    S["DHT11, LDR, Potensiometer PM2.5, Sensor Gas MQ-2"] --> F["Moving average filter (3 sampel)"]
    F --> O["OLED SSD1306"]
    F --> K["Multi-Sensor EPA AQI + Histeresis"]
    CAL["Pemanasan & kalibrasi titik nol MQ-2 saat boot"] --> K
    F --> P["Spike Early Warning (Delta AQI)"]
    K --> A["Logika AUTO berprioritas (Reversed Servo)"]
    P --> A
    F --> T["Override Suhu (>32°C & Udara Bersih)"]
    T --> A
    A --> L["LED Merah / Kuning / Hijau"]
    A --> Z["Buzzer Alarm"]
    A --> V["Servo Ventilasi (0° - 180° Proporsional)"]
    F --> M["WiFi + MQTT TLS (Port 8883)"]
    M <--> B[("Broker EMQX Cloud")]
    B -- Telemetri JSON --> C["Google Colab (Plotly, K-Means, Z-Score)"]
    B -- Notifikasi & Kendali --> TG["Bot Telegram (API)"]
```

## Menjalankan di ESP32

1. Pasang alat bantu dan *flash* firmware MicroPython v1.23 atau lebih baru ([ESP32_GENERIC](https://micropython.org/download/ESP32_GENERIC/)):

   ```bash
   pipx install esptool
   pipx install mpremote
   esptool.py --chip esp32 --port /dev/ttyUSB0 erase_flash
   esptool.py --chip esp32 --port /dev/ttyUSB0 --baud 460800 write_flash -z 0x1000 ESP32_GENERIC-<versi>.bin
   ```

2. Salin `config.example.py` menjadi `config.py`, lalu isi WiFi dan kredensial EMQX. `config.py` sudah tercantum di `.gitignore`.
3. Unduh sertifikat CA dari konsol EMQX Cloud (`emqxsl-ca.crt`) agar ESP32 memverifikasi broker. Jam ESP32 disinkronkan via NTP saat boot karena verifikasi sertifikat membutuhkannya.
4. Unggah berkas ke board dan pantau log:

   ```bash
   mpremote cp emqxsl-ca.crt :emqxsl-ca.crt
   mpremote cp config.py :config.py
   mpremote cp main.py :main.py
   mpremote reset
   mpremote repl
   ```

Saat boot, OLED menampilkan hitung mundur pemanasan MQ-2 selama 120 detik (`GAS_WARMUP_S`), lalu mengkalibrasi titik nol gas. Nyalakan perangkat di udara bersih. MQ-2 baru sebaiknya di-*burn-in* 24 jam sebelum dipakai.

Bila port `/dev/ttyUSB0` tidak muncul, pastikan driver `cp210x` termuat (`lsmod | grep cp210x`); bila muncul tetapi akses ditolak, tambahkan pengguna ke grup `uucp` (Arch/CachyOS) atau `dialout` (Debian/Ubuntu).

## Dasbor Google Colab

Buka [`Smart_Environment_Monitor_&_Remote_LED_Control.ipynb`](Smart_Environment_Monitor_&_Remote_LED_Control.ipynb) di Google Colab, lalu isi **Colab Secrets** (ikon kunci di sidebar) dan aktifkan akses notebook untuk masing-masing:

| Secret | Isi |
|---|---|
| `EMQX_HOST` | Alamat broker EMQX Cloud |
| `EMQX_USER` / `EMQX_PASS` | Kredensial MQTT untuk dasbor |
| `TELEGRAM_TOKEN` | Token bot dari @BotFather |
| `TELEGRAM_CHAT_ID` | ID chat penerima notifikasi |

Jalankan semua sel. Dasbor menunggu telemetri pertama di topik `iot/esp32-lab-01/telemetry`, lalu memperbarui grafik setiap ada data baru dan melayani perintah Bot Telegram.
