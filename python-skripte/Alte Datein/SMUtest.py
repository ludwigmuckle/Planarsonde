import time
import pyvisa

# 1. Verbindung zum Resource Manager und der SMU herstellen
# Unter Linux erzwingen wir hier das Python-eigene Backend mit '@py'
rm = pyvisa.ResourceManager('@py')

# Deine exakte USB-Adresse aus Schritt 8
visa_address = "USB0::10893::37633::MY61390350::0::INSTR"

try:
    smu = rm.open_resource(visa_address)
    smu.timeout = 10000  # 10 Sekunden Timeout
    print(f"Erfolgreich verbunden mit: {smu.query('*IDN?').strip()}")
except Exception as e:
    print(f"Fehler bei der Verbindung: {e}")
    print("Verfügbare Ressourcen am PC:")
    print(rm.list_resources())
    exit()

# 2. Sweep-Parameter definieren
START_VOLTAGE = -10.0
STOP_VOLTAGE = 10.0
NUM_POINTS = 21  # 1V-Schritte von -10V bis +10V
COMPLIANCE_CURRENT = 0.001  # Sicherheitslimit auf 1 mA gesenkt

# 3. SMU zurücksetzen und für hochohmige Messung optimieren
smu.write("*RST")  # Werkseinstellungen laden
smu.write(":SOUR:FUNC:MODE VOLT")  # Spannungsquelle aktivieren
smu.write(f":SENS:CURR:PROT {COMPLIANCE_CURRENT}")  # Stromlimit setzen

# --- Optimierungen für 1 MOhm (Kleine Ströme) ---
smu.write(":SENS:CURR:RANG 10e-6")  # Messbereich fest auf 10 µA setzen (verhindert Umschaltverzögerung)
smu.write(":SENS:CURR:NPLC 1")       # Filtert 50Hz Netzrauschen perfekt aus (1 Power Line Cycle)

# 4. Sweep-Profil einrichten
smu.write(":SOUR:VOLT:MODE SWE")  # Sweep-Modus aktivieren
smu.write(f":SOUR:VOLT:STAR {START_VOLTAGE}")
smu.write(f":SOUR:VOLT:STOP {STOP_VOLTAGE}")
smu.write(f":SOUR:VOLT:POIN {NUM_POINTS}")
smu.write(":SOUR:SWE:RANG AUTO")  
smu.write(":SOUR:SWE:DIRE UP")  

# 5. Trigger und Datenpuffer (Trace) einrichten
smu.write(":TRIG:SOUR TIM")  # Interner Timer steuert die Schritte
smu.write(f":TRIG:COUN {NUM_POINTS}")  
smu.write(":TRIG:TIM 0.05")  # Auf 50 ms erhöht, da NPLC 1 bei 50Hz exakt 20 ms Messzeit benötigt

# --- Datenpuffer explizit einschalten ---
smu.write(":TRAC:CLE")                  # Alten Pufferinhalt löschen
smu.write(f":TRAC:POIN {NUM_POINTS}")   # Dem Puffer sagen, wie viele Punkte kommen
smu.write(":TRAC:FEED SENS")            # Quelle der Daten festlegen (Messwerte)
smu.write(":TRAC:FEED:CONT NEXT")       # Puffersteuerung aktivieren (schreibt ab dem nächsten Trigger)

smu.write("*CLS")  # Fehlerstatus leeren

# 6. Messung starten
print("Starte präzisen Sweep am 1 MOhm Widerstand...")
smu.write(":OUTP ON")  # Ausgang einschalten
smu.write(":INIT")  # Sweep triggern

# Warten, bis der Hardware-Sweep abgeschlossen ist
smu.write("*WAI")
time.sleep(0.5)

# 7. Daten auslesen
smu.write(":FORM:ELEM:SENS VOLT,CURR")
raw_data = smu.query(":TRAC:DATA?")

# Ausgang direkt wieder ausschalten
smu.write(":OUTP OFF")
smu.close()

# 8. Daten verarbeiten und formatiert ausgeben
data_list = [float(val) for val in raw_data.split(",")]

print("\n--- Messergebnisse (Optimiert für 1 MOhm) ---")
print(f"{'Spannung (V)':<15} | {'Strom (A)':<15} | {'Berechneter R (Ohm)':<20}")
print("-" * 56)

for i in range(0, len(data_list), 2):
    voltage = data_list[i]
    current = data_list[i + 1]

    # Schutz vor Division durch 0 nahe dem Nullpunkt
    if abs(current) > 1e-11:
        resistance = voltage / current
        r_str = f"{resistance:.2f}"
    else:
        r_str = "N/A (I ~ 0)"

    print(f"{voltage:<15.4f} | {current:<15.6e} | {r_str:<20}")