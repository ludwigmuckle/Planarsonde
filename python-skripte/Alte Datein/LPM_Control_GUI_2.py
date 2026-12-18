import time
import serial
import pyvisa
import csv
import warnings
import threading
from datetime import datetime

# GUI & Plot-Bibliotheken
import tkinter as tk
from tkinter import ttk, messagebox
import matplotlib
matplotlib.use("TkAgg")
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
from matplotlib.figure import Figure

warnings.filterwarnings("ignore", category=UserWarning, module="gpib_ctypes")

# ==============================================================================
# 1. GERÄTE-KLASSEN (HARDWARE-ABSTRAKTION - UNVERÄNDERT)
# ==============================================================================

class KeysightMultiplexer:
    def __init__(self, resource_address, simulate=False):
        self.simulate = simulate
        self.address = resource_address
        self.instrument = None

        if self.simulate:
            print(f"[SIMULATION] Virtueller Multiplexer an {self.address} aktiviert.")
        else:
            try:
                rm = pyvisa.ResourceManager('@py') 
                self.instrument = rm.open_resource(self.address)
                self.instrument.timeout = 5000
                idn = self.instrument.query('*IDN?').strip()
                print(f"[ERFOLG] Multiplexer verbunden: {idn}")
                self.instrument.write('*RST')
                self.instrument.write('*CLS')
            except Exception as e:
                print(f"[FEHLER] Verbindung zum Multiplexer fehlgeschlagen: {e}")
                raise

    def ground_all_channels(self, total_channels_list, abus_gnd_ch="1913"):
        if not total_channels_list:
            return
        channels_str = "@" + ",".join(total_channels_list)
        if self.simulate:
            print(f"  [SIM MUX] Grundzustand: ALLE Kanäle ({channels_str}) an ABus3 (GND) geschlossen.")
            return
        self.instrument.write("ROUT:OPEN:ALL")
        self.instrument.write(f"ROUT:MULT:CLOS ({channels_str},{abus_gnd_ch})")
        self.instrument.query("*OPC?")

    def safe_switch_to_channel(self, active_channel, total_channels_list, abus_gnd_ch="1913"):
        gnd_channels = [ch for ch in total_channels_list if ch != active_channel]
        gnd_channels_str = "@" + ",".join(gnd_channels)
        
        if self.simulate:
            print(f"  [SIM MUX] SAFETY: Schalte {active_channel} auf SMU. Reste ({gnd_channels_str}) bleiben auf GND.")
            return

        try:
            self.instrument.write("ROUT:OPEN:ALL")
            self.instrument.query("*OPC?")
            self.instrument.write(f"ROUT:CLOS (@{active_channel})")
            if gnd_channels:
                self.instrument.write(f"ROUT:MULT:CLOS ({gnd_channels_str},{abus_gnd_ch})")
            self.instrument.query("*OPC?")
            print(f"  [SAFETY] Kanal {active_channel} misst. Restliche Sonden geerdet.")
        except Exception as e:
            print(f"  [CRITICAL] Fehler beim Sicherheits-Routing: {e}")
            self.ground_all_channels(total_channels_list, abus_gnd_ch)
            raise

class KeysightSMU:
    def __init__(self, resource_address, simulate=False):
        self.simulate = simulate
        self.address = resource_address
        self.instrument = None

        if self.simulate:
            print(f"[SIMULATION] Virtuelle SMU an {self.address} aktiviert.")
        else:
            try:
                rm = pyvisa.ResourceManager('@py')
                self.instrument = rm.open_resource(self.address)
                self.instrument.timeout = 5000
                idn = self.instrument.query('*IDN?').strip()
                print(f"[ERFOLG] SMU verbunden: {idn}")
            except Exception as e:
                print(f"[FEHLER] Verbindung zur SMU fehlgeschlagen: {e}")
                raise

    def init_software_sweep(self, compliance_current=0.001):
        if self.simulate:
            print(f"  [SIM SMU] Initialisiere Spannungsmodus (Compliance: {compliance_current}A)")
            return
        self.instrument.write("*RST")
        self.instrument.write(":SOUR:FUNC:MODE VOLT")
        self.instrument.write(f":SENS:CURR:PROT {compliance_current}")
        self.instrument.write(":SENS:CURR:RANG 100e-6") 
        self.instrument.write(":SENS:CURR:NPLC 1")
        self.instrument.write("*CLS")

    def set_voltage(self, voltage):
        if self.simulate:
            pass
        else:
            self.instrument.write(f":SOUR:VOLT {voltage}")

    def measure_current(self):
        if self.simulate:
            import random
            return 5e-6 + (random.random() * 2e-6) 
        else:
            res = self.instrument.query(":MEAS:CURR?")
            try:
                return float(res.split(',')[0])
            except ValueError:
                return 0.0

    def output_on(self):
        if not self.simulate: self.instrument.write(":OUTP ON")

    def output_off(self):
        if not self.simulate: self.instrument.write(":OUTP OFF")

class KeithleyDMM:
    def __init__(self, port="/dev/ttyUSB0", simulate=False):
        self.simulate = simulate
        self.port = port
        self.ser = None

        if self.simulate:
            print(f"[SIMULATION] Virtuelles Keithley DMM an {self.port} aktiviert.")
        else:
            try:
                self.ser = serial.Serial(port=self.port, baudrate=9600, bytesize=serial.EIGHTBITS,
                                         parity=serial.PARITY_NONE, stopbits=serial.STOPBITS_ONE, timeout=3)
                if self.ser.is_open:
                    self.ser.reset_input_buffer()
                    self.ser.reset_output_buffer()
                    time.sleep(0.1)
                    self.ser.write(b"\r\n")
                    time.sleep(0.1)
                    self.ser.reset_input_buffer()
                    self.ser.write(b"*IDN?\r\n")
                    time.sleep(0.5)
                    idn = self.ser.readline().decode("utf-8").strip()
                    print(f"[ERFOLG] Keithley DMM verbunden: {idn}")
            except Exception as e:
                print(f"[FEHLER] Verbindung zum Keithley fehlgeschlagen: {e}")
                raise

    def init_current_measurement(self):
        if self.simulate: return
        self.ser.write(b"*RST\r\n")
        time.sleep(0.2)
        self.ser.write(b":FUNC 'CURR:DC'\r\n")
        self.ser.write(b":CURR:DC:RANG 100e-6\r\n")
        time.sleep(0.1)
        self.ser.write(b":INIT:CONT ON\r\n")
        time.sleep(0.2)
        self.ser.write(b"*CLS\r\n")

    def read_current(self):
        if self.simulate:
            import random
            return 1.2e-6 + (random.random() * 0.5e-6)
        try:
            self.ser.write(b":READ?\r\n")
            time.sleep(0.15)
            raw_data = self.ser.readline().decode("utf-8").strip()
            if raw_data:
                erster_teil = raw_data.split(",")[0]
                zahl_als_text = "".join([z for z in erster_teil if z.isdigit() or z in [".", "-", "+", "E", "e"]])
                return float(zahl_als_text)
            return 0.0
        except Exception:
            return float('nan')

    def close(self):
        if not self.simulate and self.ser and self.ser.is_open:
            self.ser.close()

# ==============================================================================
# 2. GUI APPLIKATION (MIT 40-KANAL SELEKTOR)
# ==============================================================================

class LangmuirGUI(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Langmuir-Sonden Messplatz Steuerung")
        self.geometry("1150x750")
        
        self.mux = None
        self.smu = None
        self.k_dmm = None
        self.is_measuring = False

        # Generiere alle 40 Kanäle des Keysight Multiplexers (z.B. 1001 bis 1040)
        self.all_possible_channels = [f"{1000 + i:04d}" for i in range(1, 41)]
        
        # Dictionary um den Zustand (True = Verbunden, False = Nicht verbunden) zu speichern
        # Standardmäßig sind die ersten 5 Kanäle aktiv vorselektiert
        self.channel_states = {ch: (True if i <= 5 else False) for i, ch in enumerate(self.all_possible_channels, start=1)}

        self._create_widgets()
        self._update_connected_channels_entry()
        self._set_defaults()

    def _create_widgets(self):
        left_frame = ttk.Frame(self, padding="10")
        left_frame.pack(side=tk.LEFT, fill=tk.Y, expand=False)

        right_frame = ttk.Frame(self, padding="10")
        right_frame.pack(side=tk.RIGHT, fill=tk.BOTH, expand=True)

        # --- 1. VERBINDUNGS-EINSTELLUNGEN ---
        conn_frame = ttk.LabelFrame(left_frame, text="1. Hardware & Adressen", padding="10")
        conn_frame.pack(fill=tk.X, pady=5)

        self.sim_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(conn_frame, text="Simulationsmodus (keine echte HW)", variable=self.sim_var).pack(anchor=tk.W)

        ttk.Label(conn_frame, text="VISA MUX:").pack(anchor=tk.W)
        self.ent_mux = ttk.Entry(conn_frame)
        self.ent_mux.pack(fill=tk.X, pady=2)

        ttk.Label(conn_frame, text="VISA SMU:").pack(anchor=tk.W)
        self.ent_smu = ttk.Entry(conn_frame)
        self.ent_smu.pack(fill=tk.X, pady=2)

        ttk.Label(conn_frame, text="Keithley Port:").pack(anchor=tk.W)
        self.ent_dmm = ttk.Entry(conn_frame)
        self.ent_dmm.pack(fill=tk.X, pady=2)

        self.btn_connect = ttk.Button(conn_frame, text="Hardware initialisieren", command=self.connect_hardware)
        self.btn_connect.pack(fill=tk.X, pady=5)

        # --- 2. KANAL-DEFINITIONEN (NEU MIT DROPDOWN SELEKTOR) ---
        chan_frame = ttk.LabelFrame(left_frame, text="2. MUX Kanal-Konfiguration", padding="10")
        chan_frame.pack(fill=tk.X, pady=5)

        ttk.Label(chan_frame, text="Angeschlossene Kanäle:").pack(anchor=tk.W)
        
        # Frame für das neue "Dropdown"-Eingabefeld + Button
        select_box_frame = ttk.Frame(chan_frame)
        select_box_frame.pack(fill=tk.X, pady=2)
        
        self.ent_all_channels = ttk.Entry(select_box_frame, state="readonly")
        self.ent_all_channels.pack(side=tk.LEFT, fill=tk.X, expand=True)
        
        self.btn_open_channels = ttk.Button(select_box_frame, text="▼", width=3, command=self.open_channel_selector)
        self.btn_open_channels.pack(side=tk.RIGHT, padx=(2, 0))

        ttk.Label(chan_frame, text="Kanal Aktive Sonde / Guardring:").pack(anchor=tk.W)
        self.ent_ch_active = ttk.Entry(chan_frame)
        self.ent_ch_active.pack(fill=tk.X, pady=2)

        ttk.Label(chan_frame, text="Kanal Messplatte (Nur für Modus 2):").pack(anchor=tk.W)
        self.ent_ch_plate = ttk.Entry(chan_frame)
        self.ent_ch_plate.pack(fill=tk.X, pady=2)

        # --- 3. SWEEP PARAMETER ---
        sweep_frame = ttk.LabelFrame(left_frame, text="3. Sweep Parameter", padding="10")
        sweep_frame.pack(fill=tk.X, pady=5)

        ttk.Label(sweep_frame, text="Startspannung (V):").pack(anchor=tk.W)
        self.ent_start = ttk.Entry(sweep_frame)
        self.ent_start.pack(fill=tk.X, pady=2)

        ttk.Label(sweep_frame, text="Stoppspannung (V):").pack(anchor=tk.W)
        self.ent_stop = ttk.Entry(sweep_frame)
        self.ent_stop.pack(fill=tk.X, pady=2)

        ttk.Label(sweep_frame, text="Schrittgröße (V):").pack(anchor=tk.W)
        self.ent_step = ttk.Entry(sweep_frame)
        self.ent_step.pack(fill=tk.X, pady=2)

        # --- 4. MESSUNG STARTEN ---
        action_frame = ttk.LabelFrame(left_frame, text="4. Messung ausführen", padding="10")
        action_frame.pack(fill=tk.X, pady=5)

        self.btn_modo1 = ttk.Button(action_frame, text="Start Modus 1 (Einfach)", state=tk.DISABLED, command=lambda: self.start_measurement_thread(1))
        self.btn_modo1.pack(fill=tk.X, pady=2)

        self.btn_modo2 = ttk.Button(action_frame, text="Start Modus 2 (Guardring)", state=tk.DISABLED, command=lambda: self.start_measurement_thread(2))
        self.btn_modo2.pack(fill=tk.X, pady=2)

        self.lbl_status = ttk.Label(action_frame, text="Status: Nicht bereit", foreground="red", font=('Arial', 10, 'bold'))
        self.lbl_status.pack(pady=5)

        # --- PLOT BEREICH ---
        self.fig = Figure(figsize=(6, 5), dpi=100)
        self.ax = self.fig.add_subplot(111)
        self.ax.set_title("I-V Kennlinie (Live)")
        self.ax.set_xlabel("Spannung (V)")
        self.ax.set_ylabel("Strom (µA)")
        self.ax.grid(True)

        self.canvas = FigureCanvasTkAgg(self.fig, master=right_frame)
        self.canvas.get_tk_widget().pack(fill=tk.BOTH, expand=True)

    def _set_defaults(self):
        self.ent_mux.insert(0, "USB0::2391::1287::MY65320033::0::INSTR")
        self.ent_smu.insert(0, "USB0::10893::37633::MY61390350::0::INSTR")
        self.ent_dmm.insert(0, "/dev/ttyUSB0")
        self.ent_ch_active.insert(0, "1002")
        self.ent_ch_plate.insert(0, "1003")
        self.ent_start.insert(0, "-10")
        self.ent_stop.insert(0, "10")
        self.ent_step.insert(0, "1.0")

    def _update_connected_channels_entry(self):
        """Sammelt alle aktiven Kanäle und schreibt sie formatiert in das Textfeld."""
        active_channels = [ch for ch, state in self.channel_states.items() if state]
        self.ent_all_channels.config(state="normal")
        self.ent_all_channels.delete(0, tk.END)
        self.ent_all_channels.insert(0, ", ".join(active_channels))
        self.ent_all_channels.config(state="readonly")

    def open_channel_selector(self):
        """Öffnet das interaktive Auswahlafenster für die 40 Kanäle."""
        popup = tk.Toplevel(self)
        popup.title("MUX Kanalauswahl (40 Kanäle)")
        popup.geometry("450x380")
        popup.transient(self)
        popup.grab_set()

        # Grid-Layout für die 40 Kanäle (z.B. 4 Reihen à 10 Spalten)
        btn_frame = ttk.Frame(popup, padding=10)
        btn_frame.pack(fill=tk.BOTH, expand=True)

        def toggle_channel(ch, btn):
            # Zustand invertieren
            current_state = self.channel_states[ch]
            new_state = not current_state
            self.channel_states[ch] = new_state
            
            # Farbe visuell anpassen
            if new_state:
                btn.config(background="#2ecc71", activebackground="#27ae60", text=f"{ch}\n[ON]")
            else:
                btn.config(background="#e74c3c", activebackground="#c0392b", text=f"{ch}\n[OFF]")

        # Buttons generieren
        for idx, ch in enumerate(self.all_possible_channels):
            row = idx // 8
            col = idx % 8
            
            # Wir nutzen tk.Button statt ttk.Button für die freie Farbgestaltung unter Linux/Windows
            btn = tk.Button(btn_frame, font=("Arial", 8, "bold"), fg="white", width=6, height=2, bd=1, relief="groove")
            
            if self.channel_states[ch]:
                btn.config(background="#2ecc71", activebackground="#27ae60", text=f"{ch}\n[ON]")
            else:
                btn.config(background="#e74c3c", activebackground="#c0392b", text=f"{ch}\n[OFF]")
                
            btn.config(command=lambda c=ch, b=btn: toggle_channel(c, b))
            btn.grid(row=row, column=col, padx=3, pady=3)

        # Schließen Button
        ttk.Button(popup, text="Auswahl übernehmen & Schließen", command=lambda: [self._update_connected_channels_entry(), popup.destroy()]).pack(pady=10)

    def connect_hardware(self):
        sim = self.sim_var.get()
        try:
            self.mux = KeysightMultiplexer(self.ent_mux.get(), simulate=sim)
            self.smu = KeysightSMU(self.ent_smu.get(), simulate=sim)
            self.k_dmm = KeithleyDMM(self.ent_dmm.get(), simulate=sim)

            # Erste Erdung aller definierten Kanäle
            all_ch = [ch.strip() for ch in self.ent_all_channels.get().split(",") if ch.strip()]
            self.mux.ground_all_channels(all_ch)

            self.lbl_status.config(text="Hardware Bereit", foreground="green")
            self.btn_modo1.config(state=tk.NORMAL)
            self.btn_modo2.config(state=tk.NORMAL)
            messagebox.showinfo("Erfolg", "Verbindung erfolgreich hergestellt!")
        except Exception as e:
            messagebox.showerror("Hardware Fehler", f"Fehler beim Verbindungsaufbau:\n{e}")

    def generate_voltage_list(self):
        try:
            start = float(self.ent_start.get())
            stop = float(self.ent_stop.get())
            schrittweite = float(self.ent_step.get())

            if schrittweite <= 0:
                raise ValueError("Schrittgröße muss > 0 sein.")

            spanne = stop - start
            punkte = int(round(abs(spanne) / schrittweite)) + 1
            if punkte < 2: punkte = 2

            return [start + (stop - start) * i / (punkte - 1) for i in range(punkte)]
        except ValueError as e:
            messagebox.showerror("Parameter Fehler", f"Ungültige Sweep-Parameter:\n{e}")
            return None

    def start_measurement_thread(self, mode):
        if self.is_measuring: return
        spannungen = self.generate_voltage_list()
        if not spannungen: return

        # Kanallisten parsen
        all_ch = [ch.strip() for ch in self.ent_all_channels.get().split(",") if ch.strip()]
        active_ch = self.ent_ch_active.get().strip()
        plate_ch = self.ent_ch_plate.get().strip()

        if not all_ch:
            messagebox.showerror("Kanal Fehler", "Es muss mindestens ein angeschlossener Kanal gewählt sein!")
            return
        if mode == 1 and active_ch not in all_ch:
            messagebox.showerror("Kanal Fehler", f"Aktiver Kanal ({active_ch}) ist nicht in der Liste der angeschlossenen Kanäle enthalten!")
            return
        if mode == 2 and (active_ch not in all_ch or plate_ch not in all_ch):
            messagebox.showerror("Kanal Fehler", "Aktiv- oder Plattenkanal ist nicht in der Liste der angeschlossenen Kanäle enthalten!")
            return

        self.is_measuring = True
        self.lbl_status.config(text="Messung läuft...", foreground="orange")
        self.btn_modo1.config(state=tk.DISABLED)
        self.btn_modo2.config(state=tk.DISABLED)

        t = threading.Thread(target=self.run_measurement, args=(mode, spannungen, all_ch, active_ch, plate_ch))
        t.daemon = True
        t.start()

    def run_measurement(self, mode, spannungen, all_ch, active_ch, plate_ch):
        x_data = []
        y_data = []
        csv_data = []
        
        filename = f"langmuir_mode{mode}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"

        try:
            if mode == 1:
                self.smu.init_software_sweep(compliance_current=0.005)
                self.mux.safe_switch_to_channel(active_channel=active_ch, total_channels_list=all_ch)
                time.sleep(0.5)
                self.smu.output_on()

                for u_soll in spannungen:
                    self.smu.set_voltage(u_soll)
                    time.sleep(0.1)
                    i_ist = self.smu.measure_current()
                    
                    x_data.append(u_soll)
                    y_data.append(i_ist * 1e6) 
                    csv_data.append([datetime.now().strftime("%Y-%m-%d %H:%M:%S"), u_soll, i_ist, "Einfache Sonde"])
                    
                    self.update_plot(x_data, y_data)

            elif mode == 2:
                self.smu.init_software_sweep(compliance_current=0.010)
                self.k_dmm.init_current_measurement()
                
                if self.mux.simulate:
                    print(f"  [SIM MUX] Modus 2 Kanäle geschaltet: {active_ch} & {plate_ch}")
                else:
                    self.mux.instrument.write("ROUT:OPEN:ALL")
                    self.mux.instrument.query("*OPC?")
                    self.mux.instrument.write(f"ROUT:CLOS (@{active_ch},{plate_ch})")
                    gnd_channels = [ch for ch in all_ch if ch != active_ch and ch != plate_ch]
                    if gnd_channels:
                        gnd_channels_str = "@" + ",".join(gnd_channels)
                        self.mux.instrument.write(f"ROUT:MULT:CLOS ({gnd_channels_str},1913)")
                    self.mux.instrument.query("*OPC?")
                
                time.sleep(0.5)
                self.smu.output_on()

                for u_soll in spannungen:
                    self.smu.set_voltage(u_soll)
                    time.sleep(0.15)
                    i_platte = self.k_dmm.read_current()
                    
                    x_data.append(u_soll)
                    y_data.append(i_platte * 1e6) 
                    csv_data.append([datetime.now().strftime("%Y-%m-%d %H:%M:%S"), u_soll, i_platte, "Guardring Sonde"])
                    
                    self.update_plot(x_data, y_data)

            with open(filename, "w", newline="") as f:
                writer = csv.writer(f)
                writer.writerow(["Zeitstempel", "Spannung (V)", "Strom (A)", "Modus"])
                writer.writerows(csv_data)
            print(f"[INFO] Daten erfolgreich in {filename} gespeichert.")

        except Exception as e:
            print(f"[FEHLER während Messung]: {e}")
        finally:
            self.smu.output_off()
            self.mux.ground_all_channels(all_ch)
            self.after(0, self.measurement_finished)

    def update_plot(self, x, y):
        self.after(0, lambda: self._draw_plot(x, y))

    def _draw_plot(self, x, y):
        self.ax.clear()
        self.ax.set_title("I-V Kennlinie (Live)")
        self.ax.set_xlabel("Spannung (V)")
        self.ax.set_ylabel("Strom (µA)")
        self.ax.grid(True)
        self.ax.plot(x, y, marker='o', color='b', linestyle='-')
        self.canvas.draw()

    def measurement_finished(self):
        self.is_measuring = False
        self.lbl_status.config(text="Hardware Bereit", foreground="green")
        self.btn_modo1.config(state=tk.NORMAL)
        self.btn_modo2.config(state=tk.NORMAL)
        messagebox.showinfo("Messung beendet", "Die Messreihe wurde aufgezeichnet und gespeichert.")

if __name__ == "__main__":
    app = LangmuirGUI()
    app.mainloop()