import time
import pyvisa

# 1. Verbindung zum Resource Manager herstellen
rm = pyvisa.ResourceManager('@py')

print("Suche automatisch nach dem Keithley 2700 Multimeter...")
visa_address = None

# Alle verfügbaren USB-Ressourcen scannen
for resource in rm.list_resources():
    # '1510' ist der dezimale Wert für die Keithley-Hersteller-ID 0x05e6
    if "USB" in resource and "1510" in resource:
        visa_address = resource
        print(f"Keithley-Gerät automatisch gefunden: {resource}")
        break

# Falls die ID-Suche fehlschlägt, versuchen wir es allgemein über eine Namensabfrage
if not visa_address:
    for resource in rm.list_resources():
        if "USB" in resource:
            try:
                test_device = rm.open_resource(resource)
                test_device.timeout = 1000
                idn = test_device.query("*IDN?").upper()
                test_device.close()
                if "KEITHLEY" in idn and "2700" in idn:
                    visa_address = resource
                    print(f"Keithley 2700 über *IDN? gefunden: {resource}")
                    break
            except Exception:
                continue

if not visa_address:
    print("\n[FEHLER] Kein Keithley 2700 Multimeter gefunden!")
    print("Verfügbare Anschlüsse am PC:")
    print(rm.list_resources())
    exit()

# 2. Verbindung zum Keithley 2700 öffnen
try:
    dmm = rm.open_resource(visa_address)
    dmm.timeout = 5000  
    dmm.write("*RST")  # Gerät in definierten Standardzustand zurücksetzen
    time.sleep(0.5)
except Exception as e:
    print(f"Fehler beim Öffnen des Multimeters: {e}")
    exit()

# 3. Widerstandsmessung konfigurieren und ausführen
print("\nKonfiguriere 2-Leiter-Widerstandsmessung (Autorange)...")

# ":FUNC 'RES'" schaltet das Keithley 2700 in den normalen Widerstandsmodus (2-Draht)
dmm.write(":FUNC 'RES'")
# Automatische Bereichswahl für den Widerstand aktivieren
dmm.write(":RES:RANG:AUTO ON")

print("Führe Messung durch...")
# ":DATA?" liest den aktuellen Messwert direkt aus
raw_value = dmm.query(":DATA?")

# Verbindung sauber schließen
dmm.close()

# 4. Messwert verarbeiten und ausgeben
try:
    # Keithley gibt oft Werte im Format "Messergebnis, Zeitstempel, Kanal" zurück.
    # Wir nehmen uns nur das eigentliche Messergebnis (den ersten Wert vor dem Komma)
    clean_value = raw_value.split(',')[0].strip()
    resistance = float(clean_value)
    
    print("\n--- Messergebnis ---")
    # Keithley signalisiert einen Overload (offener Eingang) typischerweise mit Werten um 9.9e37
    if resistance > 1e30: 
        print("Widerstand: Overload (Eingang offen / unendlich hochohmig)")
    elif resistance >= 1e6:
        print(f"Widerstand: {resistance / 1e6:.4f} MOhm")
    elif resistance >= 1e3:
        print(f"Widerstand: {resistance / 1e3:.4f} kOhm")
    else:
        print(f"Widerstand: {resistance:.2f} Ohm")
        
except Exception as e:
    print(f"Fehler bei der Datenverarbeitung: {e}")
    print(f"Rohwert vom Gerät: {raw_value}")