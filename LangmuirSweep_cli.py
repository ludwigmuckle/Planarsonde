# ==============================================================================
# IMPORTS (Teil 1 & 2)
# ==============================================================================
import time
import serial
import pyvisa
import csv
import warnings
warnings.filterwarnings("ignore", category=UserWarning, module="gpib_ctypes")
from datetime import datetime
import os
import logging
from tqdm import tqdm

# ==============================================================================
# 1. GERÄTE-KLASSEN (HARDWARE-ABSTRAKTION)
# ==============================================================================

logging.basicConfig(level=logging.INFO)

class ColorLogFormatter(logging.Formatter):
    grey = "\x1b[38;20m"
    yellow = "\x1b[33;20m"
    red = "\x1b[31;20m"
    bold_red = "\x1b[31;1m"
    reset = "\x1b[0m"
    format = "%(name)s - %(levelname)s - %(message)s (%(filename)s:%(lineno)d)"

    FORMATS = {
        logging.DEBUG: grey + format + reset,
        logging.INFO: grey + format + reset,
        logging.WARNING: yellow + format + reset,
        logging.ERROR: red + format + reset,
        logging.CRITICAL: bold_red + format + reset
    }

    def format(self, record):
        log_fmt = self.FORMATS.get(record.levelno)
        formatter = logging.Formatter(log_fmt)
        return formatter.format(record)
    
HNDLR=logging.StreamHandler()
HNDLR.setFormatter(ColorLogFormatter())
LOG=logging.getLogger("MAIN")
LOG.propagate=False
LOG.addHandler(HNDLR)

class KeysightMultiplexer:
    """Steuerung des Keysight 34923A/34980A Multiplexers mit BBM-Sicherheit und automatischer GND-Erdung auf Block 2."""
    def __init__(self, resource_address, simulate=False):
        self.simulate = simulate
        self.address = resource_address
        self.instrument = None
        self.LOG = logging.getLogger("MUX")
        self.LOG.propagate=False
        self.LOG.addHandler(HNDLR)

        if self.simulate:
            self.LOG.info(f"Virtueller Multiplexer an {self.address} aktiviert.")
        else:
            try:
                rm = pyvisa.ResourceManager('@py') 
                self.instrument = rm.open_resource(self.address)
                self.instrument.timeout = 5000
                idn = self.instrument.query('*IDN?').strip()
                self.LOG.info(f"Verbunden: '{idn}'")
                
                self.instrument.write('*RST')
                self.instrument.write('*CLS')
                self.instrument.query("*OPC?")
                
                self.read_errors()
            except Exception as e:
                self.LOG.critical(f"Verbindung zum Multiplexer fehlgeschlagen: {e}")
                raise

    def read_errors(self):
        """Fragt den internen Fehlerspeicher des Keysight-Mainframes ab."""
        if self.simulate:
            return
        
        errors = []
        try:
            while True:
                err = self.instrument.query("SYST:ERR?").strip()
                if '+0,"No error"' in err or '0,"No error"' in err:
                    break
                errors.append(err)
            
            if errors:
                self.LOG.warning(f"[KEYSIGHT ERRORS] {errors}")
        except Exception as e:
            self.LOG.warning(f"Fehler beim Auslesen des Keysight-Fehlerspeichers: {e}")

    def _close_unused_block2_to_gnd(self, active_channels_b1):
        """Schließt ungenutzte Kanäle auf Block 2 gegen COM2 (GND)."""
        reale_sonden = ["1001", "1002", "1003", "1004", "1005"]
        all_channels_b2 = [str(int(ch) + 20) for ch in reale_sonden]
        floating_channels_b2 = [str(int(ch) + 20) for ch in active_channels_b1]
        gnd_channels = [ch for ch in all_channels_b2 if ch not in floating_channels_b2]
        
        if not gnd_channels:
            return

        ch_string = ",".join(gnd_channels)

        if self.simulate:
            self.LOG.info(f"[SIM] GND-SCHALTUNG: Kanäle {floating_channels_b2} bleiben FLOATING.")
            self.LOG.info(f"[SIM] GND-SCHALTUNG: Schließe reale ungenutzte Kanäle ({ch_string}) gegen COM2 (GND).")
            return

        self.instrument.write(f"ROUT:CLOS (@{ch_string})")

    def safe_switch_to_channel(self, active_channel, abus="1911"):
        """MODUS 1: Schaltet einen einzelnen Sondenkanal."""
        if self.simulate:
            self.LOG.info(f"[SIM] BBM-SWITCH (Modus 1): Aktiviere Sonde {active_channel} über ABus {abus}")
            self._close_unused_block2_to_gnd([active_channel])
            return

        try:
            self.instrument.write("ROUT:OPEN:ALL ALL")
            self.instrument.query("*OPC?") 
            
            self.instrument.write(f"ROUT:CLOS (@{abus})")             
            self.instrument.write(f"ROUT:CLOS (@{active_channel})") 
            
            self._close_unused_block2_to_gnd([active_channel])
            
            self.instrument.query("*OPC?") 
            self.LOG.info(f"[SAFETY] Modus 1 aktiv: Sonde {active_channel} misst über ABus {abus}. Restliche Sonden geerdet.")
            self.read_errors()
        except Exception as e:
            self.LOG.critical(f"Fehler beim BBM-Routing in Modus 1: {e}")
            self.open_all()
            raise

    def safe_switch_to_guardring(self, guard_channel, plate_channel):
        """MODUS 2: Schaltet Guard (ABus1) & Platte (ABus2) parallel via BBM."""
        if self.simulate:
            self.LOG.info(f"[SIM] BBM-SWITCH (Modus 2): Guard {guard_channel} & Platte {plate_channel}")
            self._close_unused_block2_to_gnd([guard_channel, plate_channel])
            return

        try:
            self.instrument.write("ROUT:OPEN:ALL ALL")
            self.instrument.query("*OPC?")
            
            self.instrument.write("ROUT:CLOS (@1911)")             
            self.instrument.write(f"ROUT:CLOS (@{guard_channel})")  
            
            self.instrument.write("ROUT:CLOS (@1912)")             
            self.instrument.write(f"ROUT:CLOS (@{plate_channel})")  
            
            self._close_unused_block2_to_gnd([guard_channel, plate_channel])
            
            self.instrument.query("*OPC?")
            self.LOG.info(f"[SAFETY] Modus 2 aktiv: Guard ({guard_channel}) & Platte ({plate_channel}) messen. Restliche Sonden geerdet.")
            self.read_errors()
        except Exception as e:
            self.LOG.critical(f"Fehler beim Guardring-Routing in Modus 2: {e}")
            self.open_all()
            raise

    def open_all(self):
        """Sicherer Not-Aus: Trennt alle Kanäle."""
        if self.simulate:
            pass
        else:
            self.instrument.write("ROUT:OPEN:ALL ALL")
            self.instrument.query("*OPC?")
            self.read_errors()
        self.LOG.warning("[RESET] ALLE Kanäle und Busse geöffnet")


class KeysightSMU:
    """Steuerung der Keysight B2910BL SMU (Optimiert auf 2ms Hardware-Integration)."""
    def __init__(self, resource_address, simulate=False):
        self.simulate = simulate
        self.address = resource_address
        self.instrument = None
        self.LOG = logging.getLogger("SMU")
        self.LOG.propagate=False
        self.LOG.addHandler(HNDLR)

        if self.simulate:
            self.LOG.info(f"[SIM] Virtuelle SMU an {self.address} aktiviert.")
        else:
            try:
                rm = pyvisa.ResourceManager('@py')
                self.instrument = rm.open_resource(self.address)
                self.instrument.timeout = 5000
                idn = self.instrument.query('*IDN?').strip()
                self.LOG.info(f"Verbunden: '{idn}'")
            except Exception as e:
                self.LOG.critical(f"Verbindung zur SMU fehlgeschlagen: {e}")
                raise

    def init_software_sweep(self, compliance_current=0.001):
        """Bereitet die SMU auf Sweeps vor (0.1 NPLC = 2ms Messzeit).
        Strommessbereich mit Auto-Range: fein im Ionenast, wächst im Elektronenast mit.
        Die Stromgrenze ist damit allein die Compliance."""
        if self.simulate:
            self.LOG.info(f"[SIM] Initialisiere Spannungsmodus (Compliance: {compliance_current}A, Auto-Range)")
            return

        self.instrument.write("*RST")
        self.instrument.write(":SOUR:FUNC:MODE VOLT")
        self.instrument.write(":SOUR:VOLT:RANG:AUTO ON")
        self.instrument.write(f":SENS:CURR:PROT {compliance_current}")
        self.instrument.write(":SENS:CURR:RANG:AUTO ON")
        self.instrument.write(":SENS:CURR:RANG:AUTO:LLIM 1e-6")  # kleinster Bereich, den Auto-Range nutzt
        self.instrument.write(":SENS:CURR:NPLC 5") # 5 powerline cycles (at 50Hz) = 100ms
        self.instrument.write("*CLS")

    def set_voltage(self, voltage):
        self.instrument.write(f":SOUR:VOLT {voltage}")
        time.sleep(0.01)

    def measure_current(self):
        """Liest den aktuellen Ist-Strom von der SMU aus (Gesamtstrom)."""
        if self.simulate:
            return 5e-6 
        res = self.instrument.query(":MEAS:CURR?")
        try:
            return float(res.split(',')[0])
        except ValueError:
            return 0.0

    def measure_voltage(self):
        """Liest die aktuell real anliegende Ist-Spannung der SMU aus."""
        if self.simulate:
            return 5.0
        res = self.instrument.query(":MEAS:VOLT?")
        try:
            return float(res.split(',')[0])
        except ValueError:
            return 0.0

    def output_on(self):
        self.LOG.info("Output ON")
        if not self.simulate: self.instrument.write(":OUTP ON")

    def output_off(self):
        if not self.simulate: self.instrument.write(":OUTP OFF")
        self.LOG.info("Output OFF")



class KeithleyDMM:
    """Steuerung des Keithley 2700 mit 19200 Baud und Auto-Retry-Kaltstartschutz."""
    def __init__(self, port="/dev/ttyUSB0", simulate=False):
        self.simulate = simulate
        self.port = port
        self.ser = None
        self.LOG = logging.getLogger("DMM")
        self.LOG.propagate=False
        self.LOG.addHandler(HNDLR)

        if self.simulate:
            self.LOG.info(f"[SIM] Virtuelles Keithley DMM an {self.port} aktiviert.")
            return
        try:
            self.ser = serial.Serial(
                port=self.port,
                baudrate=19200, 
                bytesize=serial.EIGHTBITS,
                parity=serial.PARITY_NONE,
                stopbits=serial.STOPBITS_ONE,
                timeout=0.5
            )
            if self.ser.is_open:
                # self.LOG.info(f"Keithley DMM am Port {self.port} geöffnet!")
                self.ser.reset_input_buffer()
                self.ser.reset_output_buffer()
                time.sleep(0.1)
                self.ser.write(b"\r\n")
                time.sleep(0.1)
                self.ser.reset_input_buffer()
                
                self.ser.write(b"*IDN?\r\n")
                time.sleep(0.2) 
                idn = self.ser.readline().decode("utf-8", errors="ignore").strip()
                if idn:
                    self.LOG.info(f"Verbunden: '{idn}'")
                else:
                    self.LOG.warning(f"Could not read IDN")
        except Exception as e:
            self.LOG.critical(f"Verbindung zum Keithley fehlgeschlagen: {e}")
            raise

    def init_current_measurement(self):
        """Konfiguriert das Keithley sauber auf DC-Strom und optimiert die Befehlsreihenfolge."""
        if self.simulate:
            return
        
        self.ser.write(b"*RST\r\n")
        time.sleep(0.1)
        self.ser.write(b"*CLS\r\n")
        time.sleep(0.05)
        
        self.ser.write(b":SENS:FUNC 'CURR:DC'\r\n")
        self.ser.write(b":SENS:CURR:DC:RANG 100e-6\r\n")    # Range 100µA
        self.ser.write(b":SENS:CURR:DC:NPLC 1\r\n")         # Measure for 1 powerline cycle
        self.ser.write(b":SENS:CURR:DC:AVER:STAT OFF\r\n")  # Disable internal smoothing filters
        self.ser.write(b":SYST:AZER:STAT OFF\r\n")          # Disable autozero
        self.ser.write(b":FORM:ELEM READ\r\n")              # Set return format to values only (READ). UNITS, TIME and STATUS are omitted.
        self.ser.write(b":INIT:CONT OFF\r\n")               # Unknown 

        self.ser.write(b"*WAI\r\n")                         # Wait for competion of previous commands
        self.ser.write(b"*CLS\r\n")

    def read_current(self):
        """Liest den Puffer aus. Macht bei leerem Puffer automatisch einen schnellen zweiten Versuch."""
        if self.simulate:
            return 1.2e-6, 0.0
            
        for versuch in range(2):
            try:
                self.ser.reset_input_buffer()
                self.ser.write(b"READ?\r\n")
                time.sleep(0.060)
                
                raw_data = ""
                while self.ser.in_waiting > 0:
                    char = self.ser.read(1).decode("utf-8", errors="ignore")
                    if char in ("\n", "\r"):
                        if raw_data:
                            break
                    else:
                        raw_data += char
                
                if not raw_data:
                    raw_bytes = self.ser.readline()
                    raw_data = raw_bytes.decode("utf-8", errors="ignore").strip()

                if raw_data:
                    str_strom = "".join([z for z in raw_data if z in "0123456789.-+Ee"])
                    if str_strom:
                        return float(str_strom), 0.0
                        
                time.sleep(0.05)
                
            except Exception:
                pass
                
        return float('nan'), 0.0

    def close(self):
        if not self.simulate and self.ser and self.ser.is_open:
            self.ser.write(b":DISP:ENAB ON\r\n") 
            self.ser.close()
            self.LOG.info("Schnittstelle sauber geschlossen.")


# ==============================================================================
# 2. HILFSFUNKTIONEN & DATEN-HANDLING
# ==============================================================================

def sweep_abfrage(predefined_sweep=None):
    """Fragt Sweep-Parameter ab oder übernimmt vordefinierte."""
    if predefined_sweep is not None:
        return predefined_sweep

    print("\n--- SWEEP-PARAMETER FESTLEGEN ---")
    try:
        start = float(input("Startspannung (V) [z.B. -10]: "))
        stop = float(input("Stoppspannung (V) [z.B. 10]: "))
        schrittweite = float(input("Schrittgröße (V) [z.B. 1.0 oder 0.5]: "))
        
        if schrittweite <= 0:
            schrittweite = 1.0
            
        spanne = stop - start
        punkte = int(round(abs(spanne) / schrittweite)) + 1
        if punkte < 2: punkte = 2
            
        spannungs_liste = [start + (stop - start) * i / (punkte - 1) for i in range(punkte)]
        LOG.info(f"Generierte Messreihe mit {punkte} Punkten")
        if punkte>200:
            LOG.info(f"Messreihe umfasst >200 Punkte. [Crtl+C] zum Abbrechen")
            time.sleep(3)
        return spannungs_liste
    except ValueError:
        LOG.warning(f"Eingabe fehlerhaft.")
        return sweep_abfrage()


def save_to_csv(data, filename, mode_label):
    # Definiert den Unterordner "messungen" im aktuellen Verzeichnis
    ziel_ordner = "./Messergebnisse"
    
    # Erstellt den Ordner automatisch, falls er noch nicht existiert
    if not os.path.exists(ziel_ordner):
        os.makedirs(ziel_ordner)
        LOG.info(f"Neuer Ordner erstellt: {ziel_ordner}")
        
    # Verbindet den Ordnerpfad mit dem Dateinamen (z.B. ./messungen/langmuir_einfach_...)
    vollstaendiger_pfad = os.path.join(ziel_ordner, filename)
    
    try:
        with open(vollstaendiger_pfad, mode='w', newline='', encoding='utf-8') as f:
            writer = csv.writer(f)
            writer.writerow(["Zeitstempel_PC", "DMM_Zeit_Rel_S", "Spannung_Soll_V", "Spannung_Ist_V", "Strom_Ist_A", "Strom_SMU_A", "Modus"])
            writer.writerows(data)
        LOG.info(f"Daten erfolgreich gespeichert unter: {vollstaendiger_pfad}")
    except Exception as e:
        LOG.error(f"Fehler beim Speichern der CSV-Datei: {e}")

# ==============================================================================
# 3. MESS-MODI (LOGIK)
# ==============================================================================

def modus_1_einfache_sonde(mux:KeysightMultiplexer, smu:KeysightSMU, alle_kanaele, predefined_sweep=None, predefined_channel=None):
    print("\n=== MODUS 1: EINFACHE LANGMUIRSONDE ===")
    
    if predefined_channel is not None:
        kanal_raw = predefined_channel
    else:
        kanal_raw = input("Welcher Multiplexer-Kanal wird verwendet? (z.B. 1002): ").strip().replace("@", "")
        
    if kanal_raw not in alle_kanaele: 
        LOG.error("Ungültiger Kanal!")
        return
        
    spannungen = sweep_abfrage(predefined_sweep)
    csv_datei = f"langmuir_einfach_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
    messdaten = []

    try:
        smu.init_software_sweep(compliance_current=0.005) 
        mux.safe_switch_to_channel(active_channel=kanal_raw)
        time.sleep(0.5)
        smu.output_on()

        print("")
        LOG.info(f"Starte Messreihe an Kanal {kanal_raw} (Software-Sweep)...")
        for u_soll in tqdm(spannungen):
            smu.set_voltage(u_soll)
            time.sleep(0.01) 
            
            i_ist = smu.measure_current()
            u_ist = smu.measure_voltage()
            
            zeit = datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
            messdaten.append([zeit, 0.0, u_soll, u_ist, i_ist, i_ist, "Einfache Sonde"])
            
    finally:
        smu.output_off()
        mux.open_all()
        
    if messdaten:
        print("")
        LOG.info("Sweep beendet.")
        save_to_csv(messdaten, csv_datei, "Modus 1")


def modus_2_guardring_sonde(mux:KeysightMultiplexer, smu:KeysightSMU, k_dmm:KeithleyDMM, alle_kanaele, predefined_sweep=None, predefined_guard=None, predefined_plate=None):
    print("\n=== MODUS 2: LANGMUIRSONDE MIT GUARDRING ===")
    
    if predefined_guard is not None and predefined_plate is not None:
        kanal_guard = predefined_guard
        kanal_plate = predefined_plate
    else:
        kanal_guard = input("Kanal für GUARDRING (z.B. 1001): ").strip().replace("@", "")
        kanal_plate = input("Kanal für MESSPLATTE (z.B. 1002): ").strip().replace("@", "")
    
    if (kanal_guard not in alle_kanaele) or (kanal_plate not in alle_kanaele):
        LOG.error("Kanal-Konfigurationsfehler!")
        return
        
    spannungen = sweep_abfrage(predefined_sweep)
    csv_datei = f"langmuir_guardring_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
    messdaten = []

    try:
        smu.init_software_sweep(compliance_current=0.020) 
        k_dmm.init_current_measurement()
        
        mux.safe_switch_to_guardring(guard_channel=kanal_guard, plate_channel=kanal_plate)
        time.sleep(0.5)
        smu.output_on()
        
        LOG.info("Synchronisiere DMM-Hardware-Modus...")
        smu.set_voltage(spannungen[0])
        time.sleep(0.2)  
        _, _ = k_dmm.read_current()  
        time.sleep(0.05)

        print("")
        LOG.info(f"Starte präzisen High-Speed Guardring-Sweep (Guard: {kanal_guard}, Platte: {kanal_plate})...")
        for u_soll in tqdm(spannungen):
            smu.set_voltage(u_soll)
            time.sleep(0.01) 
            
            i_platte, dmm_zeit_rel = k_dmm.read_current()
            u_ist = smu.measure_voltage()
            i_smu = smu.measure_current()
            
            zeit_pc = datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
            
            messdaten.append([zeit_pc, dmm_zeit_rel, u_soll, u_ist, i_platte, i_smu, "Guardring Sonde"])
            
        
    finally:
        smu.output_off()
        if not k_dmm.simulate and k_dmm.ser:
            k_dmm.ser.write(b":DISP:ENAB ON\r\n") 
        mux.open_all()
        
    if messdaten:
        LOG.info("Sweep beendet!")
        save_to_csv(messdaten, csv_datei, "Modus 2")


def modus_3_beide_messungen(mux, smu, k_dmm, alle_kanaele):
    """MODUS 3: Fragt alle Kanäle und Parameter vorab ab und misst dann vollautomatisch durch."""
    print("\n=== MODUS 3: BEIDE MODI HINTEREINANDER ===")
    
    # 1. KANALABFRAGEN VORAB
    print("\n--- KANALEINSTELLUNGEN FÜR DIE MESSREIHE ---")
    k1_sonde = input("Modus 1 - Welcher Sonden-Kanal? (z.B. 1002): ").strip().replace("@", "")
    k2_guard = input("Modus 2 - Kanal für GUARDRING?  (z.B. 1001): ").strip().replace("@", "")
    k2_platte = input("Modus 2 - Kanal für MESSPLATTE? (z.B. 1002): ").strip().replace("@", "")
    
    # Validierung
    if (k1_sonde not in alle_kanaele) or (k2_guard not in alle_kanaele) or (k2_platte not in alle_kanaele):
        LOG.error("Mindestens einer der eingegebenen Kanäle ist ungültig!")
        return

    # 2. PARAMETERABFRAGE VORAB
    spannungen = sweep_abfrage()
    
    # 3. AUTOMATISCHE AUSFÜHRUNG
    try:
        print("\n--- SCHRITT 1/2: Starte einfachen Sonden-Sweep ---")
        modus_1_einfache_sonde(mux, smu, alle_kanaele, predefined_sweep=spannungen, predefined_channel=k1_sonde)
        
        print("\nSchnittstellen-Pause vor Modus 2...")
        time.sleep(1.5)
        
        print("\n--- SCHRITT 2/2: Starte Guardring Sonden-Sweep ---")
        modus_2_guardring_sonde(mux, smu, k_dmm, alle_kanaele, predefined_sweep=spannungen, predefined_guard=k2_guard, predefined_plate=k2_platte)
        
    except Exception as e:
        LOG.critical(f"Abbruch in Kombi-Modus 3: {e}")
    finally:
        try:
            smu.output_off()
            mux.open_all()
        except:
            pass


# ==============================================================================
# 4. HAUPTPROGRAMM (MENÜSTEUERUNG)
# ==============================================================================

if __name__ == "__main__":
    SIMULATION = False 
    
    VISA_MUX = 'USB0::2391::1287::MY65320033::0::INSTR'
    VISA_SMU = 'USB0::10893::37633::MY61390350::0::INSTR' 
    PORT_KEITHLEY = '/dev/ttyUSB0'
    
    SONDEN_KANAELE = ["1001", "1002", "1003", "1004", "1005"]

    print("====================================================")
    print("      LANGMUIR-SONDEN MESSSTAND INITIALISIERUNG     ")
    print("====================================================")
    
    mux = None
    try:
        mux = KeysightMultiplexer(VISA_MUX, simulate=SIMULATION)
        smu = KeysightSMU(VISA_SMU, simulate=SIMULATION)
        k_dmm = KeithleyDMM(PORT_KEITHLEY, simulate=SIMULATION)
        
        mux.open_all()
        
        while True:
            print("\n--- HAUPTMENÜ ---")
            print("[1] Einfache Langmuirsonde messen (Nur SMU)")
            print("[2] Langmuirsonde mit Guardring messen (SMU + Keithley)")
            print("[3] Beide Modis hintereinander (Vorauswahl)")
            print("[4] Programm beenden")
            
            auswahl = input("Bitte Modus wählen (1-4): ").strip()
            if auswahl == "1":
                modus_1_einfache_sonde(mux, smu, SONDEN_KANAELE)
            elif auswahl == "2":
                modus_2_guardring_sonde(mux, smu, k_dmm, SONDEN_KANAELE)
            elif auswahl == "3":
                modus_3_beide_messungen(mux, smu, k_dmm, SONDEN_KANAELE)
            elif auswahl == "4":
                print("\nProgramm beendet. Auf Wiedersehen!")
                break
                
            k_dmm.close()

    except Exception as global_error:
        LOG.critical(f"Schwerwiegender Fehler: {global_error}")
        if mux is not None:
            try:
                mux.open_all()
            except:
                pass
            