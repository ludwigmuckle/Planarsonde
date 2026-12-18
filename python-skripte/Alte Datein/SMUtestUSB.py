import time
import pyvisa

# 1. Verbindung zum Resource Manager herstellen
rm = pyvisa.ResourceManager('@py')

print("Suche automatisch nach der Keysight SMU...")
visa_address = None

# Alle verfügbaren Ressourcen scannen
for resource in rm.list_resources():
    # Wir suchen nach einem USB-Gerät, das deine spezifischen Hardware-IDs enthält
    # 10893 ist der dezimale Wert für 0x2a8d (Keysight)
    # 37633 ist der dezimale Wert für 0x9301 (B2910BL)
    if "USB0::10893::37633" in resource or "USB0::0x2A8D::0x9301" in resource:
        visa_address = resource
        print(f"Gerät automatisch gefunden: {visa_address}")
        break

if not visa_address:
    print("\n[FEHLER] Keine Keysight B2910BL SMU gefunden!")
    print("Verfügbare Anschlüsse am PC:")
    print(rm.list_resources())
    exit()

# 2. Verbindung mit der dynamisch gefundenen Adresse öffnen
try:
    smu = rm.open_resource(visa_address)
    smu.timeout = 10000  
    print(f"Erfolgreich verbunden mit: {smu.query('*IDN?').strip()}")
except Exception as e:
    print(f"Fehler beim Öffnen des Geräts: {e}")
    exit()

# 3. Sweep-Parameter definieren
START_VOLTAGE = -10.0
STOP_VOLTAGE = 10.0
NUM_POINTS = 21  
COMPLIANCE_CURRENT = 0.001  

# 4. SMU zurücksetzen und für hochohmige Messung optimieren
smu.write("*RST")  
smu.write(":SOUR:FUNC:MODE VOLT")  
smu.write(f":SENS:CURR:PROT {COMPLIANCE_CURRENT}")  

smu.write(":SENS:CURR:RANG 100e-6")  
smu.write(":SENS:CURR:NPLC 1")       

# 5. Sweep-Profil einrichten
smu.write(":SOUR:VOLT:MODE SWE")  
smu.write(f":SOUR:VOLT:STAR {START_VOLTAGE}")
smu.write(f":SOUR:VOLT:STOP {STOP_VOLTAGE}")
smu.write(f":SOUR:VOLT:POIN {NUM_POINTS}")
smu.write(":SOUR:SWE:RANG AUTO")  
smu.write(":SOUR:SWE:DIRE UP")  

# 6. Trigger und Datenpuffer (Trace) einrichten
smu.write(":TRIG:SOUR TIM")  
smu.write(f":TRIG:COUN {NUM_POINTS}")  
smu.write(":TRIG:TIM 0.05")  

smu.write(":TRAC:CLE")                  
smu.write(f":TRAC:POIN {NUM_POINTS}")   
smu.write(":TRAC:FEED SENS")            
smu.write(":TRAC:FEED:CONT NEXT")       

smu.write("*CLS")  

# 7. Messung starten
print("Starte präzisen Sweep am 1 MOhm Widerstand...")
smu.write(":OUTP ON")  
smu.write(":INIT")  

smu.write("*WAI")
time.sleep(0.5)

# 8. Daten auslesen
smu.write(":FORM:ELEM:SENS VOLT,CURR")
raw_data = smu.query(":TRAC:DATA?")

smu.write(":OUTP OFF")
smu.close()

# 9. Daten verarbeiten und formatiert ausgeben
data_list = [float(val) for val in raw_data.split(",")]

print("\n--- Messergebnisse (Optimiert für 1 MOhm) ---")
print(f"{'Spannung (V)':<15} | {'Strom (A)':<15} | {'Berechneter R (Ohm)':<20}")
print("-" * 56)

for i in range(0, len(data_list), 2):
    voltage = data_list[i]
    current = data_list[i + 1]

    if abs(current) > 1e30:
        r_str = "Overflow (I zu hoch)"
    elif abs(voltage) < 0.1:
        r_str = "N/A (Nahe 0V)"
    elif abs(current) > 1e-11:
        resistance = voltage / current
        r_str = f"{resistance:.2f}"
    else:
        r_str = "N/A (I ~ 0)"

    print(f"{voltage:<15.4f} | {current:<15.6e} | {r_str:<20}")