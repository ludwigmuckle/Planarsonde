import pyvisa
import time

class Multiplexer34980A:
    def __init__(self, resource_address, simulate=False):
        self.simulate = simulate
        self.address = resource_address
        self.instrument = None

        if self.simulate:
            print(f"[SIMULATION] Initialisiere virtuelles Gerät an {self.address}")
        else:
            try:
                # '@py' nutzt das reine Python-Backend (oft besser unter Linux)
                # Falls du NI-VISA installiert hast, kannst du die Klammer leer lassen: pyvisa.ResourceManager()
                rm = pyvisa.ResourceManager('@py') 
                self.instrument = rm.open_resource(self.address)
                self.instrument.timeout = 5000 # Timeout in Millisekunden
                
                # Gerät identifizieren und resetten
                idn = self.instrument.query('*IDN?').strip()
                print(f"[HARDWARE] Verbunden mit: {idn}")
                self.instrument.write('*RST') # Reset auf Standardwerte
                self.instrument.write('*CLS') # Fehler-Speicher löschen
            except Exception as e:
                print(f"[FEHLER] Verbindung fehlgeschlagen: {e}")
                raise

    def send(self, command):
        """Sendet einen SCPI-Befehl (ohne Antwort-Erwartung)."""
        if self.simulate:
            print(f"  [SIMULATION TX] {command}")
        else:
            self.instrument.write(command)

    def query(self, command):
        """Sendet einen Befehl und liest die Antwort aus."""
        if self.simulate:
            print(f"  [SIMULATION TX/RX] {command}")
            # Mock-Antworten für die Simulation
            if "*IDN?" in command:
                return "Keysight Technologies,34980A,SIM-01,1.0"
            elif "SYST:ERR?" in command:
                return '+0,"No error"'
            return "1.000" # Standard-Mock-Wert
        else:
            return self.instrument.query(command).strip()

    def close_channel(self, channel_list):
        """Schließt (verbindet) bestimmte Relais/Kanäle. Format: '@1001' oder '@1001,1002'"""
        print(f"Schließe Kanal {channel_list}...")
        self.send(f"ROUT:CLOS ({channel_list})")

    def open_channel(self, channel_list):
        """Öffnet (trennt) bestimmte Relais/Kanäle."""
        print(f"Öffne Kanal {channel_list}...")
        self.send(f"ROUT:OPEN ({channel_list})")

    def open_all(self):
        """Öffnet alle Kanäle (Sicherheitsfunktion)."""
        print("Öffne ALLE Kanäle...")
        self.send("ROUT:OPEN:ALL")

    def check_errors(self):
        """Liest den Fehler-Speicher des Geräts aus."""
        error = self.query("SYST:ERR?")
        print(f"Gerätestatus: {error}")
        return error

# ==========================================
# HAUPTPROGRAMM
# ==========================================
if __name__ == "__main__":
    # DEINE VISA-ADRESSE HIER EINTRAGEN
    # Beispiel für USB: 'USB0::0x0957::0x0807::MY44012345::INSTR'
    VISA_ADDRESS = 'USB0::0x0957::0x0807::MY44012345::INSTR'
    
    # ÄNDERE DIESEN WERT AUF False, UM MIT DEM ECHTEN GERÄT ZU KOMMUNIZIEREN
    SIMULATIONS_MODUS = True 

    # 1. Verbindung herstellen
    mux = Multiplexer34980A(VISA_ADDRESS, simulate=SIMULATIONS_MODUS)

    try:
        # 2. Sicherheitshalber alle Relais öffnen
        mux.open_all()
        time.sleep(1) # Kurze Pause zum Schalten der Relais

        # 3. Bestimmte Kanäle schalten 
        # (Zahlenformat: Slot + Kanal. '1001' = Slot 1, Kanal 001)
        mux.close_channel('@1001')
        time.sleep(2) # 2 Sekunden warten
        
        # Weiteren Kanal hinzufügen
        mux.close_channel('@1002')
        time.sleep(1)

        # 4. Fehler überprüfen
        mux.check_errors()

    finally:
        # 5. Clean-Up: Am Ende immer alle Kanäle trennen
        print("\nBeende Programm, setze Multiplexer zurück...")
        mux.open_all()