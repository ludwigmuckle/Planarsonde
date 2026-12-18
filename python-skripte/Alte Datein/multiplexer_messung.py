import pyvisa
import time

class Multiplexer:
    def __init__(self, resource_address, simulate=False):
        self.simulate = simulate
        self.address = resource_address
        self.instrument = None

        if self.simulate:
            print(f"[SIMULATION] Virtuelles Gerät an {self.address}")
        else:
            try:
                print(f"[HARDWARE] Verbinde mit {self.address}...")
                rm = pyvisa.ResourceManager('@py') 
                self.instrument = rm.open_resource(self.address)
                self.instrument.timeout = 5000
                
                idn = self.instrument.query('*IDN?').strip()
                print(f"[ERFOLG] Verbunden mit: {idn}")
                self.instrument.write('*RST') # Reset
                self.instrument.write('*CLS') # Clear Status
            except Exception as e:
                print(f"[FEHLER] Verbindung fehlgeschlagen: {e}")
                raise

    def send(self, command):
        """Sendet einen Befehl ohne Antwort."""
        if self.simulate:
            print(f"  [SIMULATION TX] {command}")
        else:
            self.instrument.write(command)

    def query(self, command):
        """Sendet einen Befehl und liest die Antwort."""
        if self.simulate:
            print(f"  [SIMULATION TX/RX] {command}")
            return "1.2345" # Dummy-Wert für die Simulation
        else:
            return self.instrument.query(command).strip()

    def close_channel(self, channel_list):
        print(f"Schließe Kanal {channel_list}...")
        self.send(f"ROUT:CLOS ({channel_list})")

    def open_all(self):
        print("Öffne ALLE Kanäle...")
        self.send("ROUT:OPEN:ALL")

    def measure_dc_voltage(self, channel_list):
        """Misst die Gleichspannung auf den angegebenen Kanälen."""
        print(f"Messe Gleichspannung an {channel_list}...")
        # Der MEASURE-Befehl schließt den Kanal automatisch, misst und öffnet ihn wieder (Standardverhalten des internen DMM)
        result = self.query(f"MEAS:VOLT:DC? ({channel_list})")
        return result

if __name__ == "__main__":
    VISA_ADDRESS = 'USB0::2391::1287::MY65320033::0::INSTR'
    
    # ACHTUNG: False = Kommunikation mit echter Hardware!
    SIMULATION = False 

    mux = Multiplexer(VISA_ADDRESS, simulate=SIMULATION)

    try:
        # 1. Reset auf einen sicheren Zustand
        mux.open_all()
        time.sleep(1)

        # 2. Relais manuell schalten (z.B. um ein Signal durchzuleiten)
        mux.close_channel('@1001')
        time.sleep(2)

        # 3. Spannungsmessung durchführen (nutzt das interne DMM auf Kanal 1002)
        spannung = mux.measure_dc_voltage('@1002')
        print(f">>> GEMESSENER WERT: {spannung} Volt <<<")
        time.sleep(1)

    finally:
        print("Beende Programm, setze Multiplexer zurück...")
        mux.open_all()
