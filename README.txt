AIRAMI v1.0 - Wokwi / MicroPython
===================================

Files
- main.py: five-feature WRS model, OLED, LEDs, servo, buzzer, fan dummy.
- diagram.json: ESP32 circuit with explicit wire connections.

Wokwi setup
1. Create an ESP32 MicroPython project.
2. Replace diagram.json and main.py with these files.
3. Start simulation.
4. Let boot calibration finish with MQ-2 and LDR at clean/normal baseline.
5. Change MQ-2 slider upward to simulate increasing gas/smoke response.
6. Reduce light on the LDR to simulate reduced illumination.
7. Change DHT22 temperature and humidity in the component controls.

Pin mapping
DHT22 DATA -> GPIO15 (Wokwi stand-in for physical DHT11)
LDR AO -> GPIO34
MQ-2 AOUT -> GPIO35
OLED SDA -> GPIO21; SCL -> GPIO22; VCC -> 3V3; GND -> GND
Servo PWM -> GPIO18; V+ -> 5V; GND -> GND
Buzzer -> GPIO19 and GND
Red LED -> GPIO2 through 220 ohm resistor to GND
Yellow LED -> GPIO4 through 220 ohm resistor to GND
Green LED -> GPIO5 through 220 ohm resistor to GND
Blue fan-dummy LED -> GPIO23 through 220 ohm resistor to GND

AIRAMI v1.0 equations
ST = clamp((T - 28)/(45 - 28)*100)
SH = clamp((60 - RH)/(60 - 20)*100)
SV = clamp((L0 - L)/LDR_reference_drop*100)
SG = clamp((MQ2_now - MQ2_baseline)/(MQ2_reference - MQ2_baseline)*100)
SD = clamp(max(0, MQ2_now - MQ2_previous)/(120 ADC/s * dt)*100)
WRS = 0.55*SG + 0.20*SD + 0.10*ST + 0.05*SH + 0.10*SV

Classification:
AMAN: WRS < 30
BERESIKO: 30 <= WRS < 60
BAHAYA: WRS >= 60
Priority override: SG >= 85 or SD >= 85 => BAHAYA

Calibration / validation notes
- Baselines are captured at boot. Start at clean/normal conditions.
- MQ2 reference span default 1800 ADC counts is provisional. Replace it with a repeatable
  measured high-response reference from controlled tests.
- LDR reference drop defaults to 60% of clean baseline; replace with measured test condition.
- 120 ADC/s is an initial rate reference, not a published physical smoke threshold.
- Weights and classification cutoffs are AIRAMI engineering hypotheses, not official AQI
  limits and not validated by the cited paper.
- MQ-2 output is a relative sensor response, not ppm, PM2.5 or CO2.
- LDR score is a relative light-reduction proxy, not visibility in meters.
- Wokwi uses DHT22. For physical DHT11, change dht.DHT22(Pin(15)) to dht.DHT11(Pin(15)).
- Physical MQ-2 modules commonly use 5V. Ensure analog output into ESP32 never exceeds
  the ESP32 ADC input limit; use a suitable voltage divider/conditioning circuit.
- Never power a physical 5V fan directly from an ESP32 GPIO. Use a suitable MOSFET/driver,
  common ground, and flyback protection where applicable.
- The requested fan-on behavior is only a prototype behavior. During outdoor wildfire smoke,
  exhausting indoor air can draw contaminated outdoor air inside; real ventilation needs
  filtration and a safety-engineered air path.
