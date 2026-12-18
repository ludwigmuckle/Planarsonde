import time
import serial

print("Verbinde direkt über das Linux-System mit /dev/ttyUSB0...")

try:
    # Port direkt im Betriebssystem öffnen
    k2700 = serial.Serial(
        port="/dev/ttyUSB0",
        baudrate=9600,
        bytesize=serial.EIGHTBITS,
        parity=serial.PARITY_NONE,
        stopbits=serial.STOPBITS_ONE,
        timeout=3,
    )

    if k2700.is_open:
        print("[ERFOLG] Serieller Port geöffnet!")

        # 1. Identifikation abfragen
        k2700.write(b"*IDN?\r\n")
        time.sleep(0.5)
        idn = k2700.readline().decode("utf-8").strip()
        print(f"Geräte-Info: {idn}")

        # 2. Keithley konfigurieren
        print("\nKonfiguriere Keithley für 2-Leiter-Widerstandsmessung...")
        k2700.write(b"*RST\r\n")
        time.sleep(0.5)
        k2700.write(b":FUNC 'RES'\r\n")
        k2700.write(b":RES:RANG:AUTO ON\r\n")
        time.sleep(0.5)

        # 3. Messwert abfragen
        print("Fordere Messwert an...")
        k2700.write(b":DATA?\r\n")
        time.sleep(0.5)
        messwert = k2700.readline().decode("utf-8").strip()
        
        print(f"\n--- MESSERGEBNIS ---")
        print(f"Rohdaten vom Display: {messwert}")

        # === HIER ERFOLGT DIE DATENFILTERUNG ===
        if messwert:
            try:
                # 1. Am Komma trennen und den ersten Teil nehmen (z.B. "+1.01362700E+06OHM")
                erster_teil = messwert.split(",")[0]
                
                # 2. Die Einheit "OHM" (oder "VDC" etc.) am Ende entfernen
                # Wir schneiden einfach alles ab, was kein Buchstabe ist, oder ersetzen es:
                zahl_als_text = erster_teil.replace("OHM", "").strip()
                
                # 3. In eine echte Python-Fließkommazahl (Float) umwandeln
                widerstand_ohm = float(zahl_als_text)
                
                # 4. Schön formatiert ausgeben (z.B. in Kiloohm umrechnen)
                widerstand_kohm = widerstand_ohm / 1000.0
                
                print(f"Gefilterte Zahl:      {widerstand_ohm} Ohm")
                print(f"In Kiloohm:           {widerstand_kohm:.3f} kOhm")
                
            except ValueError:
                print("[INFO] Konnte Messwert nicht in Zahl umwandeln (z.B. bei 'Overflow' / 'OFL')")
        # =======================================

        # Port wieder schließen
        k2700.close()
        print("\nSchnittstelle sauber geschlossen.")

except Exception as e:
    print(f"\n[FEHLER] Kommunikation fehlgeschlagen: {e}")