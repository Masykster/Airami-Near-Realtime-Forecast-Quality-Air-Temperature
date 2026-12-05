# Salin berkas ini menjadi config.py, isi nilainya, lalu unggah ke ESP32:
#   mpremote cp config.py :config.py
# config.py tercantum di .gitignore: jangan pernah di-commit.

WIFI_SSID = "nama-wifi"
WIFI_PASS = "password-wifi"

# "DHT11" untuk perangkat fisik, "DHT22" untuk simulasi Wokwi.
DHT_TYPE = "DHT11"

# True jika ADC LDR naik saat gelap (modul fisik), False untuk Wokwi.
LDR_DARK_HIGH = True

BROKER_HOST = "xxxxxxxx.ala.asia-southeast1.emqxsl.com"
BROKER_PORT = 8883
BROKER_USER = "username-emqx"
BROKER_PASS = "password-emqx"

# Sertifikat CA broker (unduh dari konsol EMQX Cloud, mis. emqxsl-ca.crt),
# unggah ke ESP32 dengan: mpremote cp emqxsl-ca.crt :emqxsl-ca.crt
# Isi None untuk melewati verifikasi sertifikat (tidak disarankan).
MQTT_CA_FILE = "emqxsl-ca.crt"
