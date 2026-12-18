#!/usr/bin/env python3
import pyvisa
import time

VISA_MUX = 'USB0::2391::1287::MY65320033::0::INSTR'

rm = pyvisa.ResourceManager('@py')
mux = rm.open_resource(VISA_MUX)

print("[1] Öffne vorsichtshalber alle Relais...")
mux.write("ROUT:OPEN:ALL")
time.sleep(0.5)

print("[2] Schließe Kanäle 1001 und 1002...")
mux.write("ROUT:CLOS (@1001,1002)")
time.sleep(0.5)

print("[3] Verbinde Slot 1, Bank 1 mit dem Analog-Bus...")
mux.write("ROUTe:CLOSE (@1911,1914)")
time.sleep(0.5)

print("\n==========================================================")
print("Die Relais sind JETZT physisch geschlossen.")
print("Das Skript hält diesen Zustand jetzt so lange, wie es läuft!")
print("Du kannst jetzt in aller Ruhe messen.")
print("==========================================================")
print("--> Um die Relais wieder zu ÖFFNEN, drücke hier STRG + C <--")

try:
    # Hält das Skript unendlich in einer Schleife, damit es nicht in das 'finally' springt
    while True:
        time.sleep(1)
except KeyboardInterrupt:
    print("\n[INFO] Abbruch durch Nutzer. Öffne Relais und bereinige...")
finally:
    mux.write("ROUTe:OPEN (@1911,1914)")
    mux.write("ROUT:OPEN:ALL")
    mux.close()
    print("[ERFOLG] Hardware wieder im sicheren Zustand. Beendet.")