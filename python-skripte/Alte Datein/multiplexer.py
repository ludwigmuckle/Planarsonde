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
                self.instrument.write('*RST')
                self.instrument.write('*CLS')
            except Exception as e:
                print(f"[FEHLER] Verbindung fehlgeschlagen: {e}")
                raise

    def send(self, command):
        if self.simulate:
            print(f"  [SIMULATION TX] {command}")
        else:
            self.instrument.write(command)

    def close_channel(self, channel_list):
        print(f"Schließe Kanal {channel_list}...")
        self.send(f"ROUT:CLOS ({channel_list})")

    def open_all(self):
        print("Öffne ALLE Kanäle...")
        self.send("ROUT:OPEN:ALL")

if __name__ == "__main__":
    # Deine exakte VISA-Adresse
    VISA_ADDRESS = 'USB0::2391::1287::MY65320033::0::INSTR'
    
    # Auf False setzen, um mit der echten Hardware zu sprechen!
    SIMULATION = True 

    mux = Multiplexer(VISA_ADDRESS, simulate=SIMULATION)

    try:
        mux.open_all()
        time.sleep(1)

        # Beispiel: Relais in Slot 1, Kanal 001 und 002 schließen
        mux.close_channel('@1001')
        time.sleep(2)
        mux.close_channel('@1002')
        time.sleep(1)

    finally:
        print("Beende Programm, setze Multiplexer zurück...")
        mux.open_all()
