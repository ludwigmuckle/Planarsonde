"""Langmuir probe sweep GUI (PySide6 + pyqtgraph)."""
import csv
import logging
import os
import sys
import time
import warnings
from dataclasses import dataclass, field
from datetime import datetime
from functools import partial
from pathlib import Path

import pyvisa
import serial

warnings.filterwarnings("ignore", category=UserWarning, module="gpib_ctypes")

from PySide6.QtCore import QObject, Qt, QThread, Signal
from PySide6.QtGui import QColor, QIcon, QPixmap
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDoubleSpinBox, QFileDialog, QFormLayout,
    QGridLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit, QListView,
    QListWidget, QListWidgetItem, QMainWindow, QMessageBox, QPlainTextEdit,
    QProgressBar, QPushButton, QRadioButton, QSpinBox, QSplitter, QVBoxLayout,
    QWidget,
)
import pyqtgraph as pg

# ==============================================================================
# KONFIGURATION
# ==============================================================================

VISA_MUX = 'USB0::2391::1287::MY65320033::0::INSTR'
VISA_SMU = 'USB0::10893::37633::MY61390350::0::INSTR'
PORT_KEITHLEY = '/dev/ttyUSB0'

SONDEN_KANAELE = ["1001", "1002", "1003", "1004", "1005"]
DEFAULT_FOLDER = Path(__file__).resolve().parent / "Messergebnisse"

COMPLIANCE_EINZEL = 10e-3 # A
COMPLIANCE_GUARD = 5e-3 # A

MODE_EINZEL = "einzel"
MODE_GUARD = "guard"
LEGEND_NAME = {MODE_EINZEL: "Einzel", MODE_GUARD: "Guarded"}
CSV_PREFIX = {MODE_EINZEL: "langmuir_einfach", MODE_GUARD: "langmuir_guardring"}

PALETTE = ["#1f78b4", "#33a02c", "#e31a1c", "#ff7f00", "#6a3d9a",
           "#a6cee3", "#b2df8a", "#fb9a99", "#fdbf6f", "#cab2d6",]

# ==============================================================================
# LOGGING
# ==============================================================================

class _LogFormatter(logging.Formatter):
    def format(self, record):
        record.short = record.name.rsplit(".", 1)[-1]
        return super().format(record)


LOG_FORMATTER = _LogFormatter("%(asctime)s %(levelname)-8s [%(short)s] %(message)s", "%H:%M:%S")

LOG_ROOT = logging.getLogger("langmuir")
LOG_ROOT.setLevel(logging.INFO)
LOG_ROOT.propagate = False
_console = logging.StreamHandler()
_console.setFormatter(LOG_FORMATTER)
LOG_ROOT.addHandler(_console)


def get_logger(name):
    return logging.getLogger(f"langmuir.{name}")


LOG = get_logger("MAIN")


class _LogBridge(QObject):
    message = Signal(str)


class QtLogHandler(logging.Handler):
    """Leitet Log-Meldungen thread-sicher an ein Qt-Widget weiter."""
    def __init__(self):
        super().__init__()
        self.bridge = _LogBridge()

    def emit(self, record):
        self.bridge.message.emit(self.format(record))

# ==============================================================================
# 1. GERÄTE-KLASSEN (HARDWARE-ABSTRAKTION)
# ==============================================================================

class KeysightMultiplexer:
    """Steuerung des Keysight 34923A/34980A Multiplexers mit BBM-Sicherheit und automatischer GND-Erdung auf Block 2."""
    def __init__(self, resource_address):
        self.address = resource_address
        self.instrument = None
        self.idn = ""
        self.LOG = get_logger("MUX")

        try:
            rm = pyvisa.ResourceManager('@py')
            self.instrument = rm.open_resource(self.address)
            self.instrument.timeout = 5000
            self.idn = self.instrument.query('*IDN?').strip()
            self.LOG.info(f"Verbunden: '{self.idn}'")

            self.instrument.write('*RST')
            self.instrument.write('*CLS')
            self.instrument.query("*OPC?")

            self.read_errors()
        except Exception as e:
            self.LOG.critical(f"Verbindung zum Multiplexer fehlgeschlagen: {e}")
            if self.instrument is not None:
                self.instrument.close()
                self.instrument = None
            raise

    def read_errors(self):
        """Fragt den internen Fehlerspeicher des Keysight-Mainframes ab."""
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

        self.instrument.write(f"ROUT:CLOS (@{ch_string})")

    def safe_switch_to_channel(self, active_channel, abus="1911"):
        """MODUS 1: Schaltet einen einzelnen Sondenkanal."""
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
        self.instrument.write("ROUT:OPEN:ALL ALL")
        self.instrument.query("*OPC?")
        self.read_errors()
        self.LOG.warning("[RESET] ALLE Kanäle und Busse geöffnet")

    def close(self):
        """Öffnet alle Kanäle und schließt die VISA-Verbindung."""
        try:
            self.open_all()
        finally:
            if self.instrument is not None:
                self.instrument.close()
                self.instrument = None
            self.LOG.info("Verbindung geschlossen.")


class KeysightSMU:
    """Steuerung der Keysight B2910BL SMU."""
    def __init__(self, resource_address):
        self.address = resource_address
        self.instrument = None
        self.idn = ""
        self.LOG = get_logger("SMU")

        try:
            rm = pyvisa.ResourceManager('@py')
            self.instrument = rm.open_resource(self.address)
            self.instrument.timeout = 5000
            self.idn = self.instrument.query('*IDN?').strip()
            self.LOG.info(f"Verbunden: '{self.idn}'")
        except Exception as e:
            self.LOG.critical(f"Verbindung zur SMU fehlgeschlagen: {e}")
            if self.instrument is not None:
                self.instrument.close()
                self.instrument = None
            raise

    def init_software_sweep(self, compliance_current=10e-3, nplc=1.0):
        """Bereitet die SMU auf Sweeps vor.
        Strommessbereich mit Auto-Range: fein im Ionenast, wächst im Elektronenast mit.
        Die Stromgrenze ist damit allein die Compliance."""
        self.instrument.write("*RST")
        self.instrument.write(":SOUR:FUNC:MODE VOLT")
        self.instrument.write(":SOUR:VOLT:RANG:AUTO ON")
        self.instrument.write(f":SENS:CURR:PROT:BOTH {compliance_current}")
        self.instrument.write(":SENS:CURR:RANG:AUTO ON")
        self.instrument.write(":SENS:CURR:RANG:AUTO:LLIM 1e-6")  # kleinster Bereich, den Auto-Range nutzt
        self.instrument.write(f":SENS:CURR:NPLC {nplc}")
        self.instrument.write("*CLS")

    def set_voltage(self, voltage):
        self.instrument.write(f":SOUR:VOLT {voltage}")

    def measure_current(self):
        """Liest den aktuellen Ist-Strom von der SMU aus (Gesamtstrom)."""
        res = self.instrument.query(":MEAS:CURR?")
        try:
            return float(res.split(',')[0])
        except ValueError:
            return 0.0

    def measure_voltage(self):
        """Liest die aktuell real anliegende Ist-Spannung der SMU aus."""
        res = self.instrument.query(":MEAS:VOLT?")
        try:
            return float(res.split(',')[0])
        except ValueError:
            return 0.0

    def output_on(self):
        self.LOG.info("Output ON")
        self.instrument.write(":OUTP ON")

    def output_off(self):
        self.instrument.write(":OUTP OFF")
        self.LOG.info("Output OFF")

    def close(self):
        """Schaltet den Ausgang ab und schließt die VISA-Verbindung."""
        try:
            self.output_off()
        finally:
            if self.instrument is not None:
                self.instrument.close()
                self.instrument = None
            self.LOG.info("Verbindung geschlossen.")


class KeithleyDMM:
    """Steuerung des Keithley 2700 mit 9600 Baud und Auto-Retry-Kaltstartschutz."""
    def __init__(self, port="/dev/ttyUSB0"):
        self.port = port
        self.ser = None
        self.idn = ""
        self.LOG = get_logger("DMM")

        try:
            self.ser = serial.Serial(
                port=self.port,
                baudrate=9600,
                bytesize=serial.EIGHTBITS,
                parity=serial.PARITY_NONE,
                stopbits=serial.STOPBITS_ONE,
                timeout=0.5
            )
            if self.ser.is_open:
                self.ser.reset_input_buffer()
                self.ser.reset_output_buffer()
                time.sleep(0.1)
                self.ser.write(b"\r\n")
                time.sleep(0.1)
                self.ser.reset_input_buffer()

                self.ser.write(b"*IDN?\r\n")
                time.sleep(0.2)
                self.idn = self.ser.readline().decode("utf-8", errors="ignore").strip()
                if self.idn:
                    self.LOG.info(f"Verbunden: '{self.idn}'")
                else:
                    raise ConnectionError("Could not read IDN")
        except Exception as e:
            self.LOG.critical(f"Verbindung zum Keithley fehlgeschlagen: {e}")
            if self.ser is not None and self.ser.is_open:
                self.ser.close()
            self.ser = None
            raise

    def _write(self, cmd):
        self.ser.write(cmd.encode() + b"\r\n")

    def init_current_measurement(self, current_range="100e-6", nplc=1.0, autozero=False, averaging=1):
        """Konfiguriert das Keithley auf DC-Strom. current_range: 'Auto' oder Wert in A."""
        # Lesetimeout an Integrationszeit anpassen (1 PLC = 20 ms bei 50 Hz)
        self.ser.timeout = 1.0 + nplc * 0.04 * max(1, averaging)

        self._write("*RST")
        time.sleep(0.1)
        self._write("*CLS")
        time.sleep(0.05)

        self._write(":SENS:FUNC 'CURR:DC'")
        if current_range.lower() == "auto":
            self._write(":SENS:CURR:DC:RANG:AUTO ON")
        else:
            self._write(f":SENS:CURR:DC:RANG {current_range}")
        self._write(f":SENS:CURR:DC:NPLC {nplc}")
        if averaging > 1:
            self._write(":SENS:CURR:DC:AVER:TCON REP")
            self._write(f":SENS:CURR:DC:AVER:COUN {averaging}")
            self._write(":SENS:CURR:DC:AVER:STAT ON")
        else:
            self._write(":SENS:CURR:DC:AVER:STAT OFF")
        self._write(f":SYST:AZER:STAT {'ON' if autozero else 'OFF'}")
        self._write(":FORM:ELEM READ")  # nur Messwerte zurückgeben (ohne UNITS, TIME, STATUS)
        self._write(":INIT:CONT OFF")

        self._write("*WAI")
        self._write("*CLS")

    def read_current(self):
        """Liest den Puffer aus. Macht bei leerem Puffer automatisch einen schnellen zweiten Versuch."""
        for _ in range(2):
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

    def restore_display(self):
        if self.ser and self.ser.is_open:
            self.ser.write(b":DISP:ENAB ON\r\n")

    def close(self):
        if self.ser and self.ser.is_open:
            self.ser.write(b":DISP:ENAB ON\r\n")
            self.ser.close()
            self.LOG.info("Schnittstelle sauber geschlossen.")
        self.ser = None

# ==============================================================================
# 2. SWEEP-LOGIK (HINTERGRUND-THREAD)
# ==============================================================================

CSV_HEADER = ["Zeitstempel_PC", "DMM_Zeit_Rel_S", "Spannung_Soll_V", "Spannung_Ist_V",
              "Strom_Ist_A", "Strom_SMU_A", "Modus"]
COL_U_IST, COL_I_IST = 3, 4


def build_voltages(vmin, vmax, step):
    """Gleichmäßige Spannungsliste von vmin bis vmax mit (gerundet) Schrittweite step."""
    n = max(2, int(round((vmax - vmin) / step)) + 1)
    return [vmin + (vmax - vmin) * i / (n - 1) for i in range(n)]


def save_to_csv(rows, folder, filename,cfg):
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, filename)
    with open(path, mode='w', newline='', encoding='utf-8') as f:
        writer = csv.writer(f)
        writer.writerow(f"# === Langmuir Probe Scan ===")
        writer.writerow(f"# Mode: {cfg.mode}")
        if cfg.mode==MODE_EINZEL:
            writer.writerow(f"# Probe: {cfg.probe}")
        else:
            writer.writerow(f"# Guard: {cfg.guard}")
            writer.writerow(f"# Plate: {cfg.plate}")
        writer.writerow(f"# == SMU ==")
        writer.writerow(f"# NPLC: {cfg.smu_nplc}")
        writer.writerow(f"# Settle Time (s): {cfg.settle_s}")
        writer.writerow(f"# == DMM ==")
        writer.writerow(f"# Range: {cfg.dmm_range}")
        writer.writerow(f"# NPLC: {cfg.dmm_nplc}")
        writer.writerow(f"# Autozero: {cfg.dmm_autozero}")
        writer.writerow(f"# Averaging: {cfg.dmm_averaging}")
        writer.writerow(CSV_HEADER)
        writer.writerows(rows)
    return path


@dataclass
class SweepConfig:
    mode: str
    voltages: list
    probe: str
    guard: str
    plate: str
    smu_nplc: float
    settle_s: float
    dmm_range: str
    dmm_nplc: float
    dmm_autozero: bool
    dmm_averaging: int
    folder: str
    started: datetime = field(default_factory=datetime.now)


@dataclass
class SweepResult:
    rows: list = field(default_factory=list)
    aborted: bool = False
    error: str = ""


def _timestamp():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]


class SweepWorker(QThread):
    progress = Signal(int, int)
    completed = Signal(object)

    def __init__(self, mux, smu, dmm, cfg):
        super().__init__()
        self.mux, self.smu, self.dmm, self.cfg = mux, smu, dmm, cfg
        self._abort = False

    def abort(self):
        self._abort = True

    def run(self):
        cfg = self.cfg
        result = SweepResult()
        try:
            if cfg.mode == MODE_EINZEL:
                self.smu.init_software_sweep(COMPLIANCE_EINZEL, cfg.smu_nplc)
                self.mux.safe_switch_to_channel(active_channel=cfg.probe)
                measure = self._measure_einzel
            else:
                self.smu.init_software_sweep(COMPLIANCE_GUARD, cfg.smu_nplc)
                self.dmm.init_current_measurement(cfg.dmm_range, cfg.dmm_nplc,
                                                  cfg.dmm_autozero, cfg.dmm_averaging)
                self.mux.safe_switch_to_guardring(guard_channel=cfg.guard, plate_channel=cfg.plate)
                measure = self._measure_guard

            time.sleep(0.5)
            self.smu.set_voltage(0)
            self.smu.output_on()

            if cfg.mode == MODE_GUARD:
                LOG.info("Synchronisiere DMM-Hardware-Modus...")
                self.smu.set_voltage(cfg.voltages[0])
                time.sleep(0.2)
                self.dmm.read_current()
                time.sleep(0.05)

            LOG.info(f"Starte Sweep ({LEGEND_NAME[cfg.mode]}, {len(cfg.voltages)} Punkte)...")
            result.rows, result.aborted = self._run_points(measure)
        except Exception as e:
            LOG.critical(f"Sweep fehlgeschlagen: {e}")
            result.error = str(e)
        finally:
            self._shutdown()
        self.completed.emit(result)

    def _run_points(self, measure):
        rows = []
        n = len(self.cfg.voltages)

        LOG.info(f"Konditionierung: {self.cfg.voltages[0]}V für {self.cfg.settle_s*10*1000}ms")
        self.smu.set_voltage(self.cfg.voltages[0]) # Apply first voltage early to mitigate transient effects
        time.sleep(self.cfg.settle_s*10)

        for i, u_soll in enumerate(self.cfg.voltages):
            if self._abort:
                return rows, True
            self.smu.set_voltage(u_soll)
            time.sleep(self.cfg.settle_s)
            rows.append(measure(u_soll))
            self.progress.emit(i + 1, n)
        return rows, False

    def _measure_einzel(self, u_soll):
        i_ist = self.smu.measure_current()
        u_ist = self.smu.measure_voltage()
        return [_timestamp(), 0.0, u_soll, u_ist, i_ist, i_ist, "Einfache Sonde"]

    def _measure_guard(self, u_soll):
        i_platte, dmm_zeit_rel = self.dmm.read_current()
        u_ist = self.smu.measure_voltage()
        i_smu = self.smu.measure_current()
        return [_timestamp(), dmm_zeit_rel, u_soll, u_ist, i_platte, i_smu, "Guardring Sonde"]

    def _shutdown(self):
        """Ausgang aus, DMM-Display an, alle MUX-Kanäle öffnen; jeder Schritt unabhängig."""
        steps = [self.smu.output_off, self.mux.open_all]
        if self.cfg.mode == MODE_GUARD:
            steps.insert(1, self.dmm.restore_display)
        for step in steps:
            try:
                step()
            except Exception as e:
                LOG.error(f"Fehler beim Abschalten ({step.__qualname__}): {e}")


class DeviceTask(QThread):
    """Führt Verbinden/Schließen mehrerer Geräte nacheinander außerhalb des GUI-Threads aus."""
    step_started = Signal(str)
    step_done = Signal(str, object, str)  # key, Ergebnis, Fehlertext

    def __init__(self, action, jobs):
        super().__init__()
        self.action = action
        self.jobs = jobs

    def run(self):
        for key, fn in self.jobs:
            self.step_started.emit(key)
            try:
                self.step_done.emit(key, fn(), "")
            except Exception as e:
                self.step_done.emit(key, None, str(e))


def _connect_mux(address):
    mux = KeysightMultiplexer(address)
    mux.open_all()
    return mux

# ==============================================================================
# 3. GUI
# ==============================================================================

DEVICES = [
    ("mux", "Multiplexer (VISA):", VISA_MUX, _connect_mux),
    ("smu", "SMU (VISA):", VISA_SMU, KeysightSMU),
    ("dmm", "DMM (serial):", PORT_KEITHLEY, KeithleyDMM),
]
FACTORIES = {key: factory for key, _, _, factory in DEVICES}
STATUS_COLORS = {"disconnected": "#888888", "busy": "#d4a000", "connected": "#2e9e3e", "error": "#d03030"}


class DevicePanel(QGroupBox):
    connect_requested = Signal(list)
    close_requested = Signal(list)

    def __init__(self):
        super().__init__("Device connection")
        self.edits, self.status, self.btn_connect, self.btn_close = {}, {}, {}, {}
        grid = QGridLayout(self)
        grid.setColumnStretch(1, 1)
        for row, (key, title, default, _) in enumerate(DEVICES):
            edit = QLineEdit(default)
            status = QLabel()
            status.setWordWrap(True)
            btn_c, btn_x = QPushButton("Connect"), QPushButton("Close")
            btn_c.clicked.connect(lambda _=False, k=key: self.connect_requested.emit([k]))
            btn_x.clicked.connect(lambda _=False, k=key: self.close_requested.emit([k]))
            grid.addWidget(QLabel(title), 2 * row, 0)
            grid.addWidget(edit, 2 * row, 1)
            grid.addWidget(btn_c, 2 * row, 2)
            grid.addWidget(btn_x, 2 * row, 3)
            grid.addWidget(status, 2 * row + 1, 1, 1, 3)
            self.edits[key], self.status[key] = edit, status
            self.btn_connect[key], self.btn_close[key] = btn_c, btn_x
            self.set_status(key, "disconnected")

        keys = [d[0] for d in DEVICES]
        self.btn_connect_all, self.btn_close_all = QPushButton("Connect all"), QPushButton("Close all")
        self.btn_connect_all.clicked.connect(lambda _=False: self.connect_requested.emit(keys))
        self.btn_close_all.clicked.connect(lambda _=False: self.close_requested.emit(keys))
        grid.addWidget(self.btn_connect_all, 6, 2)
        grid.addWidget(self.btn_close_all, 6, 3)

    def address(self, key):
        return self.edits[key].text().strip()

    def set_status(self, key, state, text=""):
        text = text or {"disconnected": "Disconnected", "busy": "Working..."}.get(state, "")
        self.status[key].setText(f'<span style="color:{STATUS_COLORS[state]}">&#9679;</span> {text}')

    def update_buttons(self, connected, locked):
        for key in self.edits:
            is_conn = connected[key]
            self.edits[key].setEnabled(not is_conn and not locked)
            self.btn_connect[key].setEnabled(not is_conn and not locked)
            self.btn_close[key].setEnabled(is_conn and not locked)
        self.btn_connect_all.setEnabled(not all(connected.values()) and not locked)
        self.btn_close_all.setEnabled(any(connected.values()) and not locked)


@dataclass
class Series:
    label: str
    color: str
    curve: object
    visible: bool = True


def _swatch(color):
    pix = QPixmap(14, 14)
    pix.fill(QColor(color))
    return QIcon(pix)


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Langmuir Sweep")
        self.resize(1400, 850)

        self.devices = {key: None for key, *_ in DEVICES}
        self._task = None
        self._worker = None
        self._pending_cfg = None
        self._series = []

        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.addWidget(self._build_left())
        splitter.addWidget(self._build_right())
        splitter.setStretchFactor(0, 2)
        splitter.setStretchFactor(1, 3)
        splitter.setSizes([560, 840])
        self.setCentralWidget(splitter)

        self._log_handler = QtLogHandler()
        self._log_handler.setFormatter(LOG_FORMATTER)
        self._log_handler.bridge.message.connect(self.log.appendPlainText)
        LOG_ROOT.addHandler(self._log_handler)

        self._on_mode_changed()
        self._update_points()
        self._refresh_ui()

    # ---------------------------------------------------------------- Aufbau

    def _build_left(self):
        left = QWidget()
        lay = QVBoxLayout(left)

        self.panel = DevicePanel()
        self.panel.connect_requested.connect(self._connect_devices)
        self.panel.close_requested.connect(self._close_devices)
        lay.addWidget(self.panel)

        self.settings_box = self._build_settings()
        self.sweep_box = self._build_sweep()
        lay.addWidget(self.settings_box)
        lay.addWidget(self.sweep_box)

        run = QHBoxLayout()
        self.btn_start = QPushButton("Start Sweep")
        self.btn_abort = QPushButton("Abort")
        self.btn_start.clicked.connect(self._start_sweep)
        self.btn_abort.clicked.connect(self._abort_sweep)
        self.progress = QProgressBar()
        run.addWidget(self.btn_start, 2)
        run.addWidget(self.btn_abort, 1)
        lay.addLayout(run)
        lay.addWidget(self.progress)

        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(2000)
        self.log.setMinimumHeight(90)
        log_box = QGroupBox("Log")
        QVBoxLayout(log_box).addWidget(self.log)
        lay.addWidget(log_box, 1)
        return left

    def _build_settings(self):
        box = QGroupBox("Device settings")
        form = QFormLayout(box)

        self.smu_nplc = QDoubleSpinBox()
        self.smu_nplc.setRange(0.01, 100)
        self.smu_nplc.setDecimals(2)
        self.smu_nplc.setValue(1.0)
        self.settle_ms = QSpinBox()
        self.settle_ms.setRange(0, 10000)
        self.settle_ms.setSuffix(" ms")
        self.settle_ms.setValue(100)

        self.dmm_range = QComboBox()
        self.dmm_range.setEditable(True)
        self.dmm_range.addItems(["Auto", "20e-3", "100e-3", "1", "3"])
        self.dmm_range.setCurrentText("100e-6")
        self.dmm_range.setToolTip("Current range in A, or Auto")
        self.dmm_nplc = QDoubleSpinBox()
        self.dmm_nplc.setRange(0.01, 10)
        self.dmm_nplc.setDecimals(2)
        self.dmm_nplc.setValue(1.0)
        self.dmm_autozero = QCheckBox("Autozero")
        self.dmm_avg = QSpinBox()
        self.dmm_avg.setRange(1, 100)
        self.dmm_avg.setSpecialValueText("Off")

        form.addRow(QLabel("<b>SMU (Keysight B2910BL)</b>"))
        form.addRow("Integration time (NPLC):", self.smu_nplc)
        form.addRow("Settling time per point:", self.settle_ms)
        form.addRow(QLabel("<b>DMM (Keithley 2700, Guarded mode)</b>"))
        form.addRow("Range (A):", self.dmm_range)
        form.addRow("Integration time (NPLC):", self.dmm_nplc)
        form.addRow("Averaging (readings):", self.dmm_avg)
        form.addRow("", self.dmm_autozero)
        return box

    def _build_sweep(self):
        box = QGroupBox("Sweep")
        form = QFormLayout(box)
        self.sweep_form = form

        self.rb_einzel = QRadioButton("Einzel (SMU only)")
        self.rb_guard = QRadioButton("Guarded (SMU + DMM)")
        self.rb_einzel.setChecked(True)
        self.rb_einzel.toggled.connect(self._on_mode_changed)
        mode_row = QHBoxLayout()
        mode_row.addWidget(self.rb_einzel)
        mode_row.addWidget(self.rb_guard)

        self.cb_probe = QComboBox()
        self.cb_guard = QComboBox()
        self.cb_plate = QComboBox()
        for cb, default in ((self.cb_probe, "1001"), (self.cb_guard, "1002"), (self.cb_plate, "1003")):
            cb.addItems(SONDEN_KANAELE)
            cb.setCurrentText(default)

        self.guarded_channels = QWidget()
        guarded_row = QHBoxLayout(self.guarded_channels)
        guarded_row.setContentsMargins(0, 0, 0, 0)
        guarded_row.addWidget(self.cb_guard)
        guarded_row.addWidget(QLabel("Plate channel:"))
        guarded_row.addWidget(self.cb_plate)

        self.v_min = self._voltage_spin(-10.0)
        self.v_max = self._voltage_spin(10.0)
        self.v_step = self._voltage_spin(1.0)
        self.v_step.setRange(0.001, 420)
        for sp in (self.v_min, self.v_max, self.v_step):
            sp.valueChanged.connect(self._update_points)
        self.points_label = QLabel()

        self.folder_edit = QLineEdit(str(DEFAULT_FOLDER))
        btn_browse = QPushButton("Browse...")
        btn_browse.clicked.connect(self._browse_folder)
        folder_row = QHBoxLayout()
        folder_row.addWidget(self.folder_edit, 1)
        folder_row.addWidget(btn_browse)

        form.addRow("Mode:", mode_row)
        form.addRow("Probe channel:", self.cb_probe)
        form.addRow("Guard channel:", self.guarded_channels)
        form.addRow("Min:", self.v_min)
        form.addRow("Max:", self.v_max)
        form.addRow("Step:", self.v_step)
        form.addRow("", self.points_label)
        form.addRow("CSV folder:", folder_row)
        return box

    @staticmethod
    def _voltage_spin(value):
        sp = QDoubleSpinBox()
        sp.setRange(-210, 210)
        sp.setDecimals(3)
        sp.setSuffix(" V")
        sp.setKeyboardTracking(False)
        sp.setValue(value)
        return sp

    def _build_right(self):
        right = QWidget()
        lay = QVBoxLayout(right)

        # pg.setConfigOptions(antialias=True)
        self.plot = pg.PlotWidget(background='#1E1E1E')
        self.plot.setLabel("bottom", "Voltage", units="V")
        self.plot.setLabel("left", "Current", units="A")
        self.plot.showGrid(x=True, y=True, alpha=0.3)
        lay.addWidget(self.plot, 1)

        # Legende im Grafana-Stil: Klick auf Eintrag blendet die Messung aus/ein
        self.legend = QListWidget()
        self.legend.setFlow(QListView.Flow.LeftToRight)
        self.legend.setWrapping(True)
        self.legend.setResizeMode(QListView.ResizeMode.Adjust)
        self.legend.setMovement(QListView.Movement.Static)
        self.legend.setSelectionMode(QListWidget.SelectionMode.NoSelection)
        self.legend.setSpacing(4)
        self.legend.setMaximumHeight(110)
        self.legend.setToolTip("Click an entry to show/hide the measurement")
        self.legend.itemClicked.connect(self._toggle_series)
        lay.addWidget(self.legend)
        return right

    # ------------------------------------------------------------ UI-Zustand

    def _mode(self):
        return MODE_EINZEL if self.rb_einzel.isChecked() else MODE_GUARD

    def _on_mode_changed(self):
        einzel = self._mode() == MODE_EINZEL
        self.sweep_form.setRowVisible(self.cb_probe, einzel)
        self.sweep_form.setRowVisible(self.guarded_channels, not einzel)
        self._refresh_ui()

    def _update_points(self):
        vmin, vmax, step = self.v_min.value(), self.v_max.value(), self.v_step.value()
        if vmax <= vmin:
            self.points_label.setText("Max must be greater than Min")
            return
        n = len(build_voltages(vmin, vmax, step))
        self.points_label.setText(f"{n} points, actual step {(vmax - vmin) / (n - 1):.4g} V")

    def _refresh_ui(self):
        task_busy = self._task is not None
        running = self._worker is not None
        self.panel.update_buttons({k: d is not None for k, d in self.devices.items()}, task_busy or running)
        self.settings_box.setEnabled(not running)
        self.sweep_box.setEnabled(not running)

        needed = ["mux", "smu"] + (["dmm"] if self._mode() == MODE_GUARD else [])
        missing = [k.upper() for k in needed if self.devices[k] is None]
        self.btn_start.setEnabled(not task_busy and not running and not missing)
        self.btn_start.setToolTip(f"Connect first: {', '.join(missing)}" if missing else "")
        self.btn_abort.setEnabled(running)

    def _browse_folder(self):
        folder = QFileDialog.getExistingDirectory(self, "CSV folder", self.folder_edit.text())
        if folder:
            self.folder_edit.setText(folder)

    # ------------------------------------------------------ Geräteverbindung

    def _connect_devices(self, keys):
        jobs = [(k, partial(FACTORIES[k], self.panel.address(k))) for k in keys if self.devices[k] is None]
        self._run_device_task("connect", jobs)

    def _close_devices(self, keys):
        # SMU zuerst (Output aus), MUX zuletzt
        order = {"smu": 0, "dmm": 1, "mux": 2}
        jobs = [(k, self.devices[k].close) for k in sorted(keys, key=order.get) if self.devices[k] is not None]
        self._run_device_task("close", jobs)

    def _run_device_task(self, action, jobs):
        if not jobs or self._task is not None or self._worker is not None:
            return
        self._task = DeviceTask(action, jobs)
        self._task.step_started.connect(self._on_step_started)
        self._task.step_done.connect(self._on_step_done)
        self._task.finished.connect(self._on_task_finished)
        self._task.start()
        self._refresh_ui()

    def _on_step_started(self, key):
        text = "Connecting..." if self._task.action == "connect" else "Closing..."
        self.panel.set_status(key, "busy", text)

    def _on_step_done(self, key, device, error):
        if self._task.action == "connect":
            if error:
                self.panel.set_status(key, "error", error)
                return
            self.devices[key] = device
            self.panel.set_status(key, "connected", f"Connected: {' '.join(device.idn.split(',')[:2])}" if device.idn else "Connected (no IDN reply)")
        else:
            self.devices[key] = None
            if error:
                LOG.error(f"Fehler beim Schließen von {key.upper()}: {error}")
                self.panel.set_status(key, "error", f"Close failed: {error}")
            else:
                self.panel.set_status(key, "disconnected")

    def _on_task_finished(self):
        self._task.wait()
        self._task = None
        self._refresh_ui()

    # ------------------------------------------------------------------ Sweep

    def _read_config(self):
        def warn(msg):
            QMessageBox.warning(self, "Invalid input", msg)

        vmin, vmax, step = self.v_min.value(), self.v_max.value(), self.v_step.value()
        if vmax <= vmin:
            warn("Max must be greater than Min.")
            return None
        mode = self._mode()
        if mode == MODE_GUARD and self.cb_guard.currentText() == self.cb_plate.currentText():
            warn("Guard and plate must use different channels.")
            return None

        dmm_range = self.dmm_range.currentText().strip()
        if dmm_range.lower() != "auto":
            try:
                float(dmm_range)
            except ValueError:
                warn("DMM range must be 'Auto' or a number in A (e.g. 100e-6).")
                return None

        folder = self.folder_edit.text().strip()
        try:
            os.makedirs(folder, exist_ok=True)
        except (OSError, ValueError) as e:
            warn(f"CSV folder not usable: {e}")
            return None

        return SweepConfig(
            mode=mode,
            voltages=build_voltages(vmin, vmax, step),
            probe=self.cb_probe.currentText(),
            guard=self.cb_guard.currentText(),
            plate=self.cb_plate.currentText(),
            smu_nplc=self.smu_nplc.value(),
            settle_s=self.settle_ms.value() / 1000.0,
            dmm_range=dmm_range,
            dmm_nplc=self.dmm_nplc.value(),
            dmm_autozero=self.dmm_autozero.isChecked(),
            dmm_averaging=self.dmm_avg.value(),
            folder=folder,
        )

    def _start_sweep(self):
        cfg = self._read_config()
        if cfg is None:
            return
        self._worker = SweepWorker(self.devices["mux"], self.devices["smu"], self.devices["dmm"], cfg)
        self._worker.progress.connect(self._on_progress)
        self._worker.completed.connect(self._on_sweep_done)
        self.progress.setRange(0, len(cfg.voltages))
        self.progress.setValue(0)
        self._worker.start()
        self._refresh_ui()

    def _abort_sweep(self):
        if self._worker is not None:
            LOG.warning("Abbruch angefordert...")
            self._worker.abort()
            self.btn_abort.setEnabled(False)

    def _on_progress(self, done, total):
        self.progress.setMaximum(total)
        self.progress.setValue(done)

    def _on_sweep_done(self, result):
        worker, self._worker = self._worker, None
        worker.wait()
        self._refresh_ui()
        cfg = worker.cfg

        if result.error:
            QMessageBox.critical(self, "Sweep failed", result.error)
            return
        if result.aborted:
            LOG.warning(f"Sweep abgebrochen, {len(result.rows)} Punkte verworfen.")
            return

        LOG.info("Sweep beendet.")
        filename = f"{CSV_PREFIX[cfg.mode]}_{cfg.started:%Y%m%d_%H%M%S}.csv"
        try:
            LOG.info(f"Daten gespeichert unter: {save_to_csv(result.rows, cfg.folder, filename,cfg)}")
        except Exception as e:
            LOG.error(f"Fehler beim Speichern der CSV-Datei: {e}")
            QMessageBox.warning(self, "CSV not saved", str(e))

        x = [r[COL_U_IST] for r in result.rows]
        y = [r[COL_I_IST] for r in result.rows]
        self._add_series(cfg, x, y)

    # ------------------------------------------------------------------- Plot

    def _add_series(self, cfg, x, y):
        color = PALETTE[len(self._series) % len(PALETTE)]
        label = f"{LEGEND_NAME[cfg.mode]} {cfg.started:%H:%M}"
        if any(s.label == label for s in self._series):
            label = f"{LEGEND_NAME[cfg.mode]} {cfg.started:%H:%M:%S}"

        curve = self.plot.plot(x, y, pen=pg.mkPen(color, width=2), symbol="o", symbolSize=5,
                               symbolBrush=color, symbolPen=pg.mkPen(color))
        self._series.append(Series(label, color, curve))
        self.legend.addItem(QListWidgetItem(_swatch(color), label))

    def _toggle_series(self, item):
        series = self._series[self.legend.row(item)]
        series.visible = not series.visible
        series.curve.setVisible(series.visible)

        font = item.font()
        font.setStrikeOut(not series.visible)
        item.setFont(font)
        item.setIcon(_swatch(series.color if series.visible else "#555555"))
        item.setForeground(QColor("#808080") if not series.visible else self.legend.palette().text())

    # ----------------------------------------------------------------- Beenden

    def closeEvent(self, event):
        if self._worker is not None:
            self._worker.abort()
            self._worker.wait()
        if self._task is not None:
            self._task.wait()
        for key in ("smu", "dmm", "mux"):
            dev = self.devices[key]
            if dev is not None:
                try:
                    dev.close()
                except Exception as e:
                    LOG.warning(f"Fehler beim Schließen von {key.upper()}: {e}")
        LOG_ROOT.removeHandler(self._log_handler)
        event.accept()


def main():
    app = QApplication(sys.argv)
    win = MainWindow()
    win.showMaximized()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
