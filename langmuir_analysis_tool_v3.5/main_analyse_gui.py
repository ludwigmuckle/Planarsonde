"""
Langmuir-Analyse-Tool — Standalone GUI
=======================================
Analysiert gemessene CSV-Rohdaten (reine Hin-Sweeps) planarer Langmuirsonden
(Einfache Sonde & Guardring). KEIN Messteil, KEINE Hardware-Steuerung.

Start:  python main_analyse_gui.py

Unterstützte CSV-Formate
  • Neues Format (Test_LPM_Control_Test.py):
      Zeitstempel_PC, DMM_Zeit_Rel_S, Spannung_Soll_V, Spannung_Ist_V,
      Strom_Ist_A, Strom_SMU_A, Modus
  • Altes Format (langmuir_v4.x):
      spannung_V, strom_A  (Kommentarzeilen mit # werden übersprungen)

Funktionen
  • Einzelne Datei oder mehrere Dateien laden (Vergleichs-Plot)
  • Reine Hin-Sweeps; doppelte V-Werte werden gemittelt
  • Strom-Korrektur: Offset, Leckwiderstand, Leermessung
  • Filter: savgol / gaussian / moving / median / butterworth / spike_savgol / none
  • Origin-Kombiansicht: I(V), dI/dV, d²I/dV² (gefiltert/ungefiltert, ROI-Auswahl)
  • Differentieller Widerstand R_diff = dV/dI (linear/logarithmisch)
  • Extraktion V_fl, V_p (zwei Methoden), T_e (±Fehler, R²), I_ion_sat, I_e_sat
  • Plasmadichte n_e nach Bohm (inkl. Fehler & Quercheck)
  • Batch-Analyse, Plot- und CSV-Export (Einzel-, Batch-Master-, Kurvendaten-CSV)
"""

from __future__ import annotations

import csv as _csv
import warnings
import traceback
import threading
from datetime import datetime
from pathlib import Path
from typing import Optional

import numpy as np
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
import matplotlib
matplotlib.use("TkAgg")
import matplotlib.pyplot as plt
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg, NavigationToolbar2Tk
from matplotlib.widgets import SpanSelector

# Eigene Module
from utils.csv_loader import csv_laden, FormatFehler
from physics.langmuir_analysis import (
    LangmuirAnalyzer, LangmuirResults, AnalysisError, FILTER_METHODS, DERIV_METHODS,
    berechne_plasmadichte, IONENMASSEN, PlasmadichteErgebnis,
    differentieller_widerstand, plausibilitaet_pruefen,
)
from visualization.plotter import (
    LangmuirPlotter, stromdichte_plot, vergleichs_plot, zeichne_rohansicht,
    ORIGIN_Y_MODI,
)


# ── Log-Farbtags ──────────────────────────────────────────────────────────────
_TAG_INFO = "info"
_TAG_OK   = "ok"
_TAG_WARN = "warn"
_TAG_ERR  = "err"
_TAG_KOPF = "kopf"

_HINTERGRUND = "#1e1e1e"
_VORDERGRUND = "#d4d4d4"
_SCHRIFT     = ("Courier New", 9)

# Lesbare Bezeichnungen für die Origin-Modi (GUI ↔ interner Schlüssel)
_ORIGIN_MODUS_TEXT = {
    "ungefiltert":   "1 – komplett ungefiltert",
    "roh_abl_glatt": "2 – roh I(V), Ableitungen geglättet",
    "gefiltert":     "3 – gefiltert (+Overlay)",
}
_ORIGIN_MODUS_INV = {v: k for k, v in _ORIGIN_MODUS_TEXT.items()}


# ============================================================================ #
#  Tooltip
# ============================================================================ #

class _Tooltip:
    def __init__(self, widget: tk.Widget, text: str) -> None:
        self._widget  = widget
        self._text    = text
        self._fenster: tk.Toplevel | None = None
        widget.bind("<Enter>", self._anzeigen)
        widget.bind("<Leave>", self._verbergen)

    def _anzeigen(self, _=None) -> None:
        x = self._widget.winfo_rootx() + 20
        y = self._widget.winfo_rooty() + self._widget.winfo_height() + 4
        self._fenster = tk.Toplevel(self._widget)
        self._fenster.wm_overrideredirect(True)
        self._fenster.wm_geometry(f"+{x}+{y}")
        tk.Label(self._fenster, text=self._text,
                 background="#ffffe0", relief="solid", borderwidth=1,
                 font=("", 8), justify=tk.LEFT).pack()

    def _verbergen(self, _=None) -> None:
        if self._fenster:
            self._fenster.destroy()
            self._fenster = None


def _tooltip(widget: tk.Widget, text: str) -> _Tooltip:
    return _Tooltip(widget, text)


def _zahl(text, standard: Optional[float] = None) -> float:
    """Zahl aus String parsen, akzeptiert deutsches Komma UND Punkt."""
    t = str(text).strip().replace(",", ".")
    if t == "":
        if standard is not None:
            return standard
        raise ValueError("Leeres Eingabefeld.")
    return float(t)


# ============================================================================ #
#  Datensatz-Container
# ============================================================================ #

class Datensatz:
    """Hält alle Daten und Ergebnisse für eine geladene CSV-Datei."""

    def __init__(self, pfad: Path, V, I, meta: dict, strom_quelle: str) -> None:
        self.pfad         = pfad
        self.V            = V
        self.I            = I
        self.meta         = meta
        self.strom_quelle = strom_quelle
        self.label        = pfad.stem

        # Werden nach der Analyse / Berechnung befüllt
        self.analyzer: Optional[LangmuirAnalyzer]            = None
        self.results:  Optional[LangmuirResults]             = None
        self.flaeche_mm2: Optional[float]                    = None   # pro Datensatz!
        self.gas: str                                        = "Xenon"
        self.m_i_amu: Optional[float]                        = None   # bei Gas="Manuell"
        self.plasma_ergebnis: Optional[PlasmadichteErgebnis] = None
        self.plausi: list[str]                               = []     # Plausibilitäts-Hinweise

    @property
    def flaeche_m2(self) -> Optional[float]:
        return self.flaeche_mm2 * 1e-6 if self.flaeche_mm2 is not None else None


# ============================================================================ #
#  Haupt-GUI
# ============================================================================ #

class AnalyseGUI(tk.Tk):

    def __init__(self) -> None:
        super().__init__()
        self.title("Langmuir-Analyse-Tool")
        self.geometry("1420x880")
        self.minsize(1000, 640)
        self.configure(bg="#f0f0f0")

        # Zustand
        self._datensaetze: list[Datensatz] = []
        self._aktiver_idx: int = -1
        self._laeuft = False

        # Strom-Korrektur-Zustand
        self._leer_V: Optional[np.ndarray] = None
        self._leer_I: Optional[np.ndarray] = None

        # ROI aus SpanSelector
        self._roi: Optional[tuple[float, float]] = None
        self._span_origin = None
        self._span_iv = None

        # Plot-Tab-Register: name -> dict(fig, canvas, toolbar, container)
        self._plots: dict[str, dict] = {}

        self._oberflaeche_aufbauen()
        self._log_header()

    # ======================================================================= #
    #  Oberflächenaufbau
    # ======================================================================= #

    def _oberflaeche_aufbauen(self) -> None:
        haupt = ttk.PanedWindow(self, orient=tk.HORIZONTAL)
        haupt.pack(fill=tk.BOTH, expand=True, padx=4, pady=4)

        sidebar_rahmen = ttk.Frame(haupt, width=340)
        sidebar_rahmen.pack_propagate(False)
        haupt.add(sidebar_rahmen, weight=0)
        sidebar = ttk.Frame(sidebar_rahmen)
        sidebar.pack(fill=tk.BOTH, expand=True)

        rechts = ttk.PanedWindow(haupt, orient=tk.VERTICAL)
        haupt.add(rechts, weight=1)

        plot_rahmen = ttk.Frame(rechts)
        rechts.add(plot_rahmen, weight=4)
        log_rahmen = ttk.Frame(rechts, height=150)
        log_rahmen.pack_propagate(False)
        rechts.add(log_rahmen, weight=1)

        self._sidebar_aufbauen(sidebar)
        self._plot_bereich_aufbauen(plot_rahmen)
        self._log_bereich_aufbauen(log_rahmen)

        self._status_var = tk.StringVar(value="Bereit — Datei laden um zu beginnen")
        status = ttk.Label(self, textvariable=self._status_var,
                           relief=tk.SUNKEN, anchor=tk.W, font=("", 9))
        status.pack(fill=tk.X, side=tk.BOTTOM)
        self._status_lbl = status

    # ------------------------------------------------------------------ #
    #  Sidebar
    # ------------------------------------------------------------------ #

    def _sidebar_aufbauen(self, elternteil: ttk.Frame) -> None:
        nb = ttk.Notebook(elternteil)
        nb.pack(fill=tk.BOTH, expand=True, padx=4, pady=4)
        self._tab_dateien(nb)
        self._tab_analyse(nb)
        self._tab_korrektur(nb)
        self._tab_vergleich(nb)
        self._tab_plasma(nb)
        self._tab_export(nb)

    def _eingabezeile(self, tab, text, standard, tooltip="", breite=10):
        f = ttk.Frame(tab)
        f.pack(fill=tk.X, padx=8, pady=3)
        ttk.Label(f, text=text, width=20, anchor="w").pack(side=tk.LEFT)
        var = tk.StringVar(value=standard)
        e   = ttk.Entry(f, textvariable=var, width=breite)
        e.pack(side=tk.LEFT)
        if tooltip:
            _tooltip(e, tooltip)
        return var

    def _tab_intro(self, tab, text: str) -> None:
        """Kurze Zweckbeschreibung oben im Tab (damit klar ist, wofür er dient)."""
        ttk.Label(tab, text=text, font=("", 8, "italic"), foreground="#777",
                  wraplength=315, justify=tk.LEFT).pack(anchor="w", padx=8, pady=(6, 0))
        ttk.Separator(tab, orient=tk.HORIZONTAL).pack(fill=tk.X, padx=8, pady=(4, 0))

    # ── Tab 1: Dateien ──────────────────────────────────────────────────
    def _tab_dateien(self, nb: ttk.Notebook) -> None:
        tab = ttk.Frame(nb)
        nb.add(tab, text="Dateien")
        self._tab_intro(tab, "Schritt 1: CSV-Rohdaten laden und festlegen, "
                             "welcher Stromkanal (SMU oder Keithley/Guardring) ausgewertet wird.")

        ttk.Label(tab, text="Geladene Dateien", font=("", 9, "bold")).pack(
            anchor="w", padx=8, pady=(8, 2))

        rahmen = ttk.Frame(tab)
        rahmen.pack(fill=tk.BOTH, expand=True, padx=8, pady=2)
        sb = ttk.Scrollbar(rahmen, orient=tk.VERTICAL)
        self._datei_liste = tk.Listbox(
            rahmen, yscrollcommand=sb.set, selectmode=tk.SINGLE,
            font=("", 9), activestyle="dotbox", height=7)
        sb.config(command=self._datei_liste.yview)
        self._datei_liste.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        sb.pack(side=tk.RIGHT, fill=tk.Y)
        self._datei_liste.bind("<<ListboxSelect>>", self._datei_auswaehlen)

        btn_zeile = ttk.Frame(tab)
        btn_zeile.pack(fill=tk.X, padx=8, pady=4)
        self._laden_btn = ttk.Button(btn_zeile, text="+ Laden", command=self._dateien_laden)
        self._laden_btn.pack(side=tk.LEFT, padx=(0, 4))
        self._entfernen_btn = ttk.Button(btn_zeile, text="✕ Entfernen", command=self._datei_entfernen)
        self._entfernen_btn.pack(side=tk.LEFT)

        ttk.Separator(tab, orient=tk.HORIZONTAL).pack(fill=tk.X, padx=8, pady=6)

        # Strom-Quelle (Tooltip NUR an diesem Rahmen – Bugfix 6)
        quelle_rahmen = ttk.LabelFrame(tab, text="Strom-Quelle (beim Laden)")
        quelle_rahmen.pack(fill=tk.X, padx=8, pady=2)
        self._strom_quelle_var = tk.StringVar(value="auto")
        for wert, text in [("auto", "Automatisch erkennen"),
                           ("smu", "SMU  (Strom_SMU_A)"),
                           ("keithley", "Keithley  (Strom_Ist_A)")]:
            ttk.Radiobutton(quelle_rahmen, text=text, variable=self._strom_quelle_var,
                            value=wert).pack(anchor="w", padx=12)
        _tooltip(quelle_rahmen,
                 "Automatisch: erkennt den Modus aus dem CSV-Inhalt\n"
                 "SMU: nutzt Strom_SMU_A (Modus 1 — einfache Sonde)\n"
                 "Keithley: nutzt Strom_Ist_A (Modus 2 — Guardring)")

        ttk.Separator(tab, orient=tk.HORIZONTAL).pack(fill=tk.X, padx=8, pady=6)
        ttk.Label(tab, text="Aktive Datei — Info:", font=("", 9, "bold")).pack(
            anchor="w", padx=8, pady=(0, 2))
        self._meta_var = tk.StringVar(value="—")
        ttk.Label(tab, textvariable=self._meta_var, font=("", 8),
                  foreground="#555555", wraplength=310, justify=tk.LEFT).pack(
            anchor="w", padx=8)

    # ── Tab 2: Analyse ──────────────────────────────────────────────────
    def _tab_analyse(self, nb: ttk.Notebook) -> None:
        tab = ttk.Frame(nb)
        nb.add(tab, text="Analyse")
        self._tab_intro(tab, "Schritt 2: Filter, Ableitungs-Methode und Fit-Bereiche "
                             "wählen, dann »Analyse starten«. Das bestimmt V_fl, V_p, T_e "
                             "und die Sättigungsströme.")

        ttk.Label(tab, text="Glättung & Ableitung", font=("", 9, "bold")).pack(
            anchor="w", padx=8, pady=(8, 2))

        f_deriv = ttk.Frame(tab)
        f_deriv.pack(fill=tk.X, padx=8, pady=3)
        ttk.Label(f_deriv, text="Ableitungs-Methode:", width=20, anchor="w").pack(side=tk.LEFT)
        self._deriv_var = tk.StringVar(value="savgol")
        cb_d = ttk.Combobox(f_deriv, textvariable=self._deriv_var,
                            values=list(DERIV_METHODS), state="readonly", width=14)
        cb_d.pack(side=tk.LEFT)
        _tooltip(cb_d, "savgol (Standard): Ableitung direkt auf Rohdaten (deriv=1/2),\n"
                       "keine Doppelglättung, rauscharm.\n"
                       "gradient: einfache Differenz (rauschanfällig).")

        self._winvolt_var = self._eingabezeile(tab, "Fensterbreite (V):", "0,40",
            "Spannungsadaptives SavGol-Fenster in Volt (Standard 0,40 V).\n"
            "Wird intern auf die Schrittweite dV umgerechnet.")
        self._filter_poly_var = self._eingabezeile(tab, "SavGol Polyordnung:", "3",
            "Polynomgrad für Savitzky-Golay (Standard: 3)")

        f_filter = ttk.Frame(tab)
        f_filter.pack(fill=tk.X, padx=8, pady=3)
        ttk.Label(f_filter, text="Darstellungs-Filter:", width=20, anchor="w").pack(side=tk.LEFT)
        self._filter_var = tk.StringVar(value="none")
        cb = ttk.Combobox(f_filter, textvariable=self._filter_var,
                          values=list(FILTER_METHODS), state="readonly", width=14)
        cb.pack(side=tk.LEFT)
        _tooltip(cb, "Nur für die ANZEIGE der geglätteten Kurve (nicht für die Fits!).\n"
                     "none (Standard) = Rohdaten. Fits & Ableitungen laufen immer\n"
                     "auf den Rohdaten (kein Vorglätten → kein V_fl-Versatz).")
        ttk.Label(tab, text="Ionensättigungs-Fit Bereich (V)",
                  font=("", 9, "bold")).pack(anchor="w", padx=8, pady=(0, 2))
        self._ion_auto_var = tk.BooleanVar(value=True)
        cb_ion = ttk.Checkbutton(tab, text="Automatisch (ganzer negativer Ast)",
                                 variable=self._ion_auto_var)
        cb_ion.pack(anchor="w", padx=8)
        _tooltip(cb_ion, "An (Standard): Fit über den gesamten negativen Ast unterhalb\n"
                         "V_fl−2 V, passt sich dem Sweep selbst an.\n"
                         "Aus: feste Grenzen unten angeben.")
        self._ion_start_var = self._eingabezeile(tab, "Startspannung:", "",
            "Nur bei deaktiviertem Auto. Untere Grenze, deutlich unter V_fl.")
        self._ion_stop_var = self._eingabezeile(tab, "Stoppspannung:", "",
            "Nur bei deaktiviertem Auto. Wird auf V_fl−2V begrenzt.")

        ttk.Separator(tab, orient=tk.HORIZONTAL).pack(fill=tk.X, padx=8, pady=6)
        f_te = ttk.Frame(tab)
        f_te.pack(fill=tk.X, padx=8, pady=(0, 2))
        self._te_manuell_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(f_te, text="T_e-Fit-Bereich manuell",
                        variable=self._te_manuell_var).pack(anchor="w")
        _tooltip(f_te, "Aus: automatisch [V_fl, V_p].\n"
                       "An: feste Grenzen (auch per ROI aus dem Plot setzbar),\n"
                       "um Knie-Abrundung / Serienwiderstand auszuschließen.")
        self._te_min_var = self._eingabezeile(tab, "T_e-Fit von (V):", "",
            "Untere Grenze des T_e-Fits (nur wenn manuell aktiv)")
        self._te_max_var = self._eingabezeile(tab, "T_e-Fit bis (V):", "",
            "Obere Grenze des T_e-Fits (nur wenn manuell aktiv)")

        ttk.Separator(tab, orient=tk.HORIZONTAL).pack(fill=tk.X, padx=8, pady=6)
        self._analyse_btn = ttk.Button(tab, text="▶  Analyse starten (aktive Datei)",
                                       command=self._analyse_starten)
        self._analyse_btn.pack(fill=tk.X, padx=8, pady=3)
        self._batch_btn = ttk.Button(tab, text="▶▶  Alle Dateien analysieren",
                                     command=self._alle_analysieren)
        self._batch_btn.pack(fill=tk.X, padx=8, pady=(0, 4))

        ttk.Separator(tab, orient=tk.HORIZONTAL).pack(fill=tk.X, padx=8, pady=4)
        ttk.Label(tab, text="Ergebnisse:", font=("", 9, "bold")).pack(anchor="w", padx=8)
        self._ergebnis_var = tk.StringVar(value="—")
        ttk.Label(tab, textvariable=self._ergebnis_var, font=("Courier New", 8),
                  foreground="#003366", justify=tk.LEFT, wraplength=310).pack(
            anchor="w", padx=8, pady=2)

    # ── Tab 3: Korrektur ────────────────────────────────────────────────
    def _tab_korrektur(self, nb: ttk.Notebook) -> None:
        tab = ttk.Frame(nb)
        nb.add(tab, text="Korrektur")
        self._tab_intro(tab, "Optional: Strom-Rohdaten vor der Analyse bereinigen "
                             "(Offset, Leckwiderstand, Leermessung) und Resampling. "
                             "Gilt für die nächste Analyse.")

        ttk.Label(tab, text="Strom-Korrektur", font=("", 9, "bold")).pack(
            anchor="w", padx=8, pady=(8, 2))
        ttk.Label(tab, text="I_korr = I − I₀ − V/R_leck − I_leer(V)",
                  font=("Courier New", 8), foreground="#555").pack(anchor="w", padx=8)

        self._offset_var = self._eingabezeile(tab, "Offset I₀ (A):", "0",
            "Konstanter Stromoffset, der abgezogen wird (A).")
        self._rleak_var = self._eingabezeile(tab, "Leckwiderstand (Ω):", "",
            "Ohmscher Leckwiderstand. Leer = keine Korrektur.\n"
            "Zieht V/R_leck ab.")

        ttk.Separator(tab, orient=tk.HORIZONTAL).pack(fill=tk.X, padx=8, pady=6)
        ttk.Label(tab, text="Leermessung (ohne Plasma)", font=("", 9, "bold")).pack(
            anchor="w", padx=8)
        f_leer = ttk.Frame(tab)
        f_leer.pack(fill=tk.X, padx=8, pady=3)
        ttk.Button(f_leer, text="Leermessung laden",
                   command=self._leermessung_laden).pack(side=tk.LEFT)
        ttk.Button(f_leer, text="✕", width=3,
                   command=self._leermessung_loeschen).pack(side=tk.LEFT, padx=(4, 0))
        self._leer_info_var = tk.StringVar(value="Keine Leermessung geladen.")
        ttk.Label(tab, textvariable=self._leer_info_var, font=("", 8),
                  foreground="#555", wraplength=310, justify=tk.LEFT).pack(
            anchor="w", padx=8)

        ttk.Separator(tab, orient=tk.HORIZONTAL).pack(fill=tk.X, padx=8, pady=6)
        self._resample_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(tab, text="Äquidistantes Resampling vor dem Filtern",
                        variable=self._resample_var).pack(anchor="w", padx=8, pady=2)
        _tooltip(tab, "Interpoliert auf ein gleichmäßiges V-Gitter.\n"
                      "Empfohlen bei ungleichmäßiger Abtastung (z. B. Serienwiderstand),\n"
                      "wirkt nur wenn ein Filter aktiv ist.")

        ttk.Label(tab, text="Korrektur-Parameter gelten für die nächste Analyse.",
                  font=("", 8), foreground="#888", wraplength=310,
                  justify=tk.LEFT).pack(anchor="w", padx=8, pady=(8, 0))

    # ── Tab 4: Vergleich / Stromdichte ──────────────────────────────────
    def _tab_vergleich(self, nb: ttk.Notebook) -> None:
        tab = ttk.Frame(nb)
        nb.add(tab, text="Vergleich")
        self._tab_intro(tab, "Mehrere geladene Dateien gemeinsam darstellen: "
                             "I(V)-Überlagerung und Stromdichte J(V) (jeweils neues Fenster).")

        ttk.Label(tab, text="Alle geladenen Dateien vergleichen",
                  font=("", 9, "bold")).pack(anchor="w", padx=8, pady=(8, 4))

        f_einheit = ttk.Frame(tab)
        f_einheit.pack(fill=tk.X, padx=8, pady=2)
        ttk.Label(f_einheit, text="Einheit:", width=14, anchor="w").pack(side=tk.LEFT)
        self._einheit_var = tk.StringVar(value="mA")
        ttk.Radiobutton(f_einheit, text="mA", variable=self._einheit_var, value="mA").pack(side=tk.LEFT)
        ttk.Radiobutton(f_einheit, text="µA", variable=self._einheit_var, value="µA").pack(side=tk.LEFT, padx=8)

        ttk.Button(tab, text="I(V)-Vergleichs-Plot (neues Fenster)",
                   command=self._vergleichs_plot_zeigen).pack(fill=tk.X, padx=8, pady=4)

        ttk.Separator(tab, orient=tk.HORIZONTAL).pack(fill=tk.X, padx=8, pady=8)
        ttk.Label(tab, text="Stromdichte J(V) = I / Fläche",
                  font=("", 9, "bold")).pack(anchor="w", padx=8, pady=(0, 4))
        ttk.Label(tab, text="Flächen pro Datei werden einzeln gespeichert\n"
                            "(Plasma-Tab). Bulk-Zuweisung optional:",
                  font=("", 8), foreground="#555").pack(anchor="w", padx=8)

        self._flaechen_var = tk.StringVar(value="")
        e_fl = ttk.Entry(tab, textvariable=self._flaechen_var)
        e_fl.pack(fill=tk.X, padx=8, pady=2)
        _tooltip(e_fl, "Flächen in mm², durch Semikolon getrennt.\n"
                       "Reihenfolge = Datei-Liste. Komma oder Punkt als Dezimaltrenner.\n"
                       "Beispiel:  12,5; 12,5; 25,0")
        ttk.Button(tab, text="Flächen auf Dateien übernehmen",
                   command=self._flaechen_uebernehmen).pack(fill=tk.X, padx=8, pady=2)

        ttk.Button(tab, text="J(V)-Stromdichte-Plot (neues Fenster)",
                   command=self._stromdichte_plot_zeigen).pack(fill=tk.X, padx=8, pady=4)

        ttk.Separator(tab, orient=tk.HORIZONTAL).pack(fill=tk.X, padx=8, pady=6)
        ttk.Label(tab, text="Hinweis: Für aussagekräftige Vergleiche alle\n"
                            "Dateien zuerst analysieren (»Alle analysieren«).",
                  font=("", 8), foreground="#888").pack(anchor="w", padx=8)

    # ── Tab 5: Plasma ────────────────────────────────────────────────────
    def _tab_plasma(self, nb: ttk.Notebook) -> None:
        tab = ttk.Frame(nb)
        nb.add(tab, text="Plasma")
        self._tab_intro(tab, "Schritt 3 (optional): Plasmadichte nₑ nach Bohm aus "
                             "Sondenfläche, Gas und Analyseergebnis. Fläche wird pro Datei gespeichert.")

        ttk.Label(tab, text="Plasmadichte  nₑ  (Bohm-Kriterium)",
                  font=("", 10, "bold")).pack(anchor="w", padx=8, pady=(8, 4))
        ttk.Separator(tab, orient=tk.HORIZONTAL).pack(fill=tk.X, padx=8, pady=4)

        ttk.Label(tab, text="Sondenoberfläche (mm²) — pro Datei:",
                  font=("", 9)).pack(anchor="w", padx=8)
        f_fl = ttk.Frame(tab)
        f_fl.pack(fill=tk.X, padx=8, pady=(2, 6))
        self._plasma_flaeche_var = tk.StringVar(value="")
        fl_entry = ttk.Entry(f_fl, textvariable=self._plasma_flaeche_var, width=10)
        fl_entry.pack(side=tk.LEFT)
        _tooltip(fl_entry, "Fläche der aktiven Sonde in mm² (wird pro Datei gespeichert).")
        ttk.Button(f_fl, text="Fläche speichern",
                   command=self._flaeche_speichern).pack(side=tk.LEFT, padx=(6, 0))

        ttk.Label(tab, text="Gas / Ionensorte:", font=("", 9)).pack(anchor="w", padx=8)
        self._plasma_gas_var = tk.StringVar(value="Xenon")
        gas_cb = ttk.Combobox(tab, textvariable=self._plasma_gas_var,
                              values=list(IONENMASSEN.keys()) + ["Manuell"],
                              state="readonly", width=18)
        gas_cb.pack(anchor="w", padx=8, pady=(2, 4))
        gas_cb.bind("<<ComboboxSelected>>", self._plasma_gas_gewaehlt)

        # Fester Platzhalter-Container direkt unter dem Dropdown (Bugfix 3)
        self._plasma_manuell_container = ttk.Frame(tab)
        self._plasma_manuell_container.pack(fill=tk.X, padx=8, pady=(0, 4))
        self._plasma_manuell_frame = ttk.Frame(self._plasma_manuell_container)
        ttk.Label(self._plasma_manuell_frame, text="Ionenmasse (amu):").pack(side=tk.LEFT)
        self._plasma_masse_var = tk.StringVar(value="")
        ttk.Entry(self._plasma_manuell_frame, textvariable=self._plasma_masse_var,
                  width=8).pack(side=tk.LEFT, padx=(6, 0))
        # initial nicht gepackt

        ttk.Separator(tab, orient=tk.HORIZONTAL).pack(fill=tk.X, padx=8, pady=6)
        ttk.Button(tab, text="▶  Plasmadichte berechnen",
                   command=self._plasmadichte_berechnen).pack(fill=tk.X, padx=8, pady=(0, 6))

        ttk.Label(tab, text="Ergebnis:", font=("", 9, "bold")).pack(anchor="w", padx=8)
        self._plasma_ergebnis_var = tk.StringVar(value="Noch nicht berechnet.")
        ttk.Label(tab, textvariable=self._plasma_ergebnis_var, font=("Courier New", 8),
                  foreground="#003366", justify=tk.LEFT, wraplength=310).pack(
            anchor="w", padx=8, pady=(2, 6))
        self._plasma_hinweis_var = tk.StringVar(value="")
        ttk.Label(tab, textvariable=self._plasma_hinweis_var, foreground="#cc4400",
                  font=("", 8), justify=tk.LEFT, wraplength=310).pack(anchor="w", padx=8)

    # ── Tab 6: Export ────────────────────────────────────────────────────
    def _tab_export(self, nb: ttk.Notebook) -> None:
        tab = ttk.Frame(nb)
        nb.add(tab, text="Export")
        self._tab_intro(tab, "Ergebnisse sichern: Plots als Bild sowie Ergebnis-, "
                             "Kurvendaten- und Batch-Master-CSV in den Ausgabe-Ordner.")

        ttk.Label(tab, text="Ausgabe-Ordner:", font=("", 9)).pack(anchor="w", padx=8, pady=(8, 2))
        f_ordner = ttk.Frame(tab)
        f_ordner.pack(fill=tk.X, padx=8, pady=2)
        self._ausgabe_ordner_var = tk.StringVar(value="analyse_ergebnisse")
        ttk.Entry(f_ordner, textvariable=self._ausgabe_ordner_var).pack(
            side=tk.LEFT, fill=tk.X, expand=True)
        ttk.Button(f_ordner, text="…", width=3,
                   command=self._ordner_auswaehlen).pack(side=tk.LEFT, padx=(4, 0))

        ttk.Separator(tab, orient=tk.HORIZONTAL).pack(fill=tk.X, padx=8, pady=8)
        ttk.Label(tab, text="Plot speichern", font=("", 9, "bold")).pack(anchor="w", padx=8)
        f_format = ttk.Frame(tab)
        f_format.pack(fill=tk.X, padx=8, pady=4)
        ttk.Label(f_format, text="Format:", width=10, anchor="w").pack(side=tk.LEFT)
        self._plot_format_var = tk.StringVar(value="png")
        for fmt in ("png", "pdf", "svg"):
            ttk.Radiobutton(f_format, text=fmt.upper(), variable=self._plot_format_var,
                            value=fmt).pack(side=tk.LEFT, padx=4)
        f_dpi = ttk.Frame(tab)
        f_dpi.pack(fill=tk.X, padx=8, pady=2)
        ttk.Label(f_dpi, text="DPI:", width=10, anchor="w").pack(side=tk.LEFT)
        self._dpi_var = tk.StringVar(value="150")
        ttk.Entry(f_dpi, textvariable=self._dpi_var, width=6).pack(side=tk.LEFT)
        ttk.Button(tab, text="Gesamtübersicht speichern",
                   command=self._plot_speichern).pack(fill=tk.X, padx=8, pady=4)

        ttk.Separator(tab, orient=tk.HORIZONTAL).pack(fill=tk.X, padx=8, pady=6)
        ttk.Label(tab, text="Daten exportieren", font=("", 9, "bold")).pack(anchor="w", padx=8)
        ttk.Button(tab, text="Ergebnisse (aktive Datei) als CSV",
                   command=self._ergebnisse_speichern).pack(fill=tk.X, padx=8, pady=2)
        ttk.Button(tab, text="Kurvendaten (aktive Datei) als CSV",
                   command=self._kurvendaten_speichern).pack(fill=tk.X, padx=8, pady=2)
        ttk.Button(tab, text="Alle Ergebnisse einzeln speichern",
                   command=self._alle_ergebnisse_speichern).pack(fill=tk.X, padx=8, pady=2)
        ttk.Button(tab, text="Batch-Master-CSV (eine Tabelle)",
                   command=self._batch_master_speichern).pack(fill=tk.X, padx=8, pady=2)

    # ------------------------------------------------------------------ #
    #  Plot-Bereich: Notebook mit 5 Tabs
    # ------------------------------------------------------------------ #

    def _plot_bereich_aufbauen(self, elternteil: ttk.Frame) -> None:
        self._plot_nb = ttk.Notebook(elternteil)
        self._plot_nb.pack(fill=tk.BOTH, expand=True)

        # Origin-Kombi-Tab mit Steuerleiste
        self._mache_plot_tab("origin", "Origin-Kombi (I, I', I'')",
                             steuerung_builder=self._origin_steuerung_bauen)
        # I(V) & Fits (mit Achsenlimits + ROI)
        self._mache_plot_tab("iv", "I(V) & Fits",
                             steuerung_builder=lambda f: self._achsenlimit_leiste(f, "iv"))
        # ln(I_e) & T_e
        self._mache_plot_tab("ln", "ln(I_e) & T_e")
        # Differentieller Widerstand
        self._mache_plot_tab("rdiff", "Diff. Widerstand (dV/dI)",
                             steuerung_builder=self._rdiff_steuerung_bauen)
        # Gesamtübersicht
        self._mache_plot_tab("uebersicht", "Gesamtübersicht (4-Panel)")

        self._leere_plots()

    def _mache_plot_tab(self, name: str, titel: str, steuerung_builder=None) -> None:
        frame = ttk.Frame(self._plot_nb)
        self._plot_nb.add(frame, text=titel)

        steuerung = ttk.Frame(frame)
        steuerung.pack(fill=tk.X, side=tk.TOP)
        if steuerung_builder is not None:
            steuerung_builder(steuerung)

        fig = plt.figure(figsize=(7, 5))
        fig.patch.set_facecolor("#f8f8f8")
        canvas = FigureCanvasTkAgg(fig, master=frame)
        canvas.get_tk_widget().pack(fill=tk.BOTH, expand=True)
        toolbar_rahmen = ttk.Frame(frame)
        toolbar_rahmen.pack(fill=tk.X, side=tk.BOTTOM)
        toolbar = NavigationToolbar2Tk(canvas, toolbar_rahmen)
        toolbar.update()

        self._plots[name] = {
            "frame": frame, "fig": fig, "canvas": canvas,
            "toolbar": toolbar, "steuerung": steuerung,
        }

    # ── Steuerleiste: Achsenlimits (wiederverwendbar) ──────────────────────
    def _achsenlimit_leiste(self, elternteil, tabname: str) -> None:
        f = ttk.Frame(elternteil)
        f.pack(fill=tk.X, padx=4, pady=2)
        vars_ = {}
        for lbl in ("X min", "X max", "Y min", "Y max"):
            ttk.Label(f, text=lbl + ":").pack(side=tk.LEFT, padx=(4, 1))
            v = tk.StringVar(value="")
            ttk.Entry(f, textvariable=v, width=6).pack(side=tk.LEFT)
            vars_[lbl] = v
        self._plots.setdefault(tabname, {})
        # Tab existiert ggf. noch nicht vollständig → in separatem Dict ablegen
        if not hasattr(self, "_limit_vars"):
            self._limit_vars = {}
        self._limit_vars[tabname] = vars_
        ttk.Button(f, text="Anwenden",
                   command=lambda: self._tab_neu_zeichnen(tabname)).pack(side=tk.LEFT, padx=(6, 2))
        ttk.Button(f, text="Auto-Scale",
                   command=lambda: self._auto_scale(tabname)).pack(side=tk.LEFT)

    def _limits_lesen(self, tabname: str):
        """(xlim, ylim) aus den Eingabefeldern lesen; None wenn leer/ungültig."""
        if not hasattr(self, "_limit_vars") or tabname not in self._limit_vars:
            return None, None
        v = self._limit_vars[tabname]
        def paar(a, b):
            try:
                lo = _zahl(v[a].get()); hi = _zahl(v[b].get())
                return (lo, hi) if hi > lo else None
            except ValueError:
                return None
        return paar("X min", "X max"), paar("Y min", "Y max")

    def _auto_scale(self, tabname: str) -> None:
        if hasattr(self, "_limit_vars") and tabname in self._limit_vars:
            for v in self._limit_vars[tabname].values():
                v.set("")
        self._tab_neu_zeichnen(tabname)

    # ── Origin-Steuerleiste (klar gruppiert) ───────────────────────────────
    def _origin_steuerung_bauen(self, elternteil) -> None:
        # Gruppe 1 — Darstellung: was & wie gezeigt wird
        g1 = ttk.LabelFrame(elternteil, text="Darstellung")
        g1.pack(fill=tk.X, padx=4, pady=(2, 0))
        r1 = ttk.Frame(g1)
        r1.pack(fill=tk.X, padx=4, pady=3)

        ttk.Label(r1, text="Modus:").pack(side=tk.LEFT)
        self._origin_modus_var = tk.StringVar(value=_ORIGIN_MODUS_TEXT["gefiltert"])
        cb_modus = ttk.Combobox(r1, textvariable=self._origin_modus_var,
                                values=list(_ORIGIN_MODUS_TEXT.values()),
                                state="readonly", width=30)
        cb_modus.pack(side=tk.LEFT, padx=(2, 8))
        cb_modus.bind("<<ComboboxSelected>>", lambda e: self._tab_neu_zeichnen("origin"))
        _tooltip(cb_modus,
                 "1 ungefiltert : Rohkurve + rohe Ableitungen (wie Screenshot 1)\n"
                 "2 roh+geglättet: Rohkurve, Ableitungen geglättet (Fenster unten)\n"
                 "3 gefiltert    : gefilterte Kurve + Ableitungen aus der Analyse")

        ttk.Label(r1, text="Y-Achse:").pack(side=tk.LEFT)
        self._origin_ymodus_var = tk.StringVar(value="gemeinsam")
        cb_y = ttk.Combobox(r1, textvariable=self._origin_ymodus_var,
                            values=list(ORIGIN_Y_MODI), state="readonly", width=11)
        cb_y.pack(side=tk.LEFT, padx=2)
        cb_y.bind("<<ComboboxSelected>>", lambda e: self._tab_neu_zeichnen("origin"))
        _tooltip(cb_y, "gemeinsam : alle drei Kurven auf einer Achse (wie OriginPro)\n"
                       "normiert  : jede Kurve auf ±1 skaliert (gut bei µA-Strömen)")

        self._origin_overlay_var = tk.BooleanVar(value=True)
        cb_ov = ttk.Checkbutton(r1, text="Overlay roh", variable=self._origin_overlay_var,
                                command=lambda: self._tab_neu_zeichnen("origin"))
        cb_ov.pack(side=tk.LEFT, padx=6)
        _tooltip(cb_ov, "Nur Modus 3: zeigt zusätzlich die ungefilterte Rohkurve\n"
                        "blass im Hintergrund (Peak-Verschiebung bei V_p erkennen).")

        self._origin_robust_var = tk.BooleanVar(value=False)
        cb_rob = ttk.Checkbutton(r1, text="Y robust", variable=self._origin_robust_var,
                                 command=lambda: self._tab_neu_zeichnen("origin"))
        cb_rob.pack(side=tk.LEFT, padx=6)
        _tooltip(cb_rob,
                 "Y-Achse nach Perzentilen statt Min/Max skalieren.\n"
                 "Verhindert, dass Rauschspitzen der 2. Ableitung den Plot\n"
                 "zusammenquetschen. Wirkt nur bei Y-Achse »gemeinsam«.")

        ttk.Button(r1, text="Neu zeichnen",
                   command=lambda: self._tab_neu_zeichnen("origin")).pack(side=tk.LEFT, padx=6)

        # Gruppe 2 — Ableitung: wie dI/dV und d²I/dV² berechnet werden
        g2 = ttk.LabelFrame(elternteil, text="Ableitung (dI/dV, d²I/dV²)")
        g2.pack(fill=tk.X, padx=4, pady=(2, 0))
        r2 = ttk.Frame(g2)
        r2.pack(fill=tk.X, padx=4, pady=3)

        ttk.Label(r2, text="Methode:").pack(side=tk.LEFT)
        # geteilte Variable mit dem Analyse-Tab → eine einzige Einstellung
        cb_deriv = ttk.Combobox(r2, textvariable=self._deriv_var,
                                values=list(DERIV_METHODS), state="readonly", width=10)
        cb_deriv.pack(side=tk.LEFT, padx=(2, 10))
        cb_deriv.bind("<<ComboboxSelected>>", self._origin_deriv_geaendert)
        _tooltip(cb_deriv,
                 "gradient : einfache Differenz (schnell, aber 2. Ableitung verrauscht)\n"
                 "savgol   : geglättete Ableitung (ruhig, empfohlen für d²I/dV²)\n\n"
                 "Dieselbe Einstellung wie im Analyse-Tab. Eine Änderung löst\n"
                 "automatisch eine Neu-Analyse aus (betrifft alle Tabs).")

        ttk.Label(r2, text="Glättungsfenster (Modus 2):").pack(side=tk.LEFT)
        self._origin_derivwin_var = tk.StringVar(value="31")
        e_dw = ttk.Entry(r2, textvariable=self._origin_derivwin_var, width=5)
        e_dw.pack(side=tk.LEFT, padx=2)
        _tooltip(e_dw, "Fenster der SavGol-Ableitungsglättung im Modus 2\n"
                       "(roh I(V), Ableitungen geglättet). Größer = ruhiger.\n"
                       "Wirkt live über »Neu zeichnen« ohne Neu-Analyse.")

        # Gruppe 3 — Achsenbereich (manuell / Auto)
        g3 = ttk.LabelFrame(elternteil, text="Achsenbereich (leer = automatisch)")
        g3.pack(fill=tk.X, padx=4, pady=(2, 0))
        self._achsenlimit_leiste(g3, "origin")

        # Gruppe 4 — ROI (Bereichsauswahl im Plot)
        g4 = ttk.LabelFrame(elternteil, text="Bereichsauswahl (ROI – im Plot mit Maus ziehen)")
        g4.pack(fill=tk.X, padx=4, pady=(2, 2))
        z4 = ttk.Frame(g4)
        z4.pack(fill=tk.X, padx=4, pady=3)
        self._roi_info_var = tk.StringVar(value="ROI: — (im Plot aufziehen)")
        ttk.Label(z4, textvariable=self._roi_info_var, foreground="#444").pack(side=tk.LEFT)
        ttk.Label(z4, text="  anwenden als:").pack(side=tk.LEFT)
        self._roi_ziel_var = tk.StringVar(value="T_e-Fit")
        ttk.Combobox(z4, textvariable=self._roi_ziel_var,
                     values=["T_e-Fit", "Ionen-Fit", "nur Inspektion/Zoom"],
                     state="readonly", width=18).pack(side=tk.LEFT, padx=4)
        b_roi = ttk.Button(z4, text="ROI übernehmen", command=self._roi_uebernehmen)
        b_roi.pack(side=tk.LEFT, padx=4)
        _tooltip(b_roi, "T_e-Fit / Ionen-Fit: setzt den Fit-Bereich und analysiert neu.\n"
                        "nur Inspektion/Zoom: zoomt Origin- und I(V)-Tab auf den Bereich.")

    def _origin_deriv_geaendert(self, _event=None) -> None:
        """Ableitungs-Methode geändert: analysierte Datei neu rechnen (konsistent),
        sonst nur die Rohansicht aktualisieren."""
        ds = self._aktiver_ds()
        if ds is not None and ds.results is not None:
            self._analyse_starten()
        else:
            self._tab_neu_zeichnen("origin")

    # ── R_diff-Steuerleiste ─────────────────────────────────────────────────
    def _rdiff_steuerung_bauen(self, elternteil) -> None:
        z = ttk.Frame(elternteil)
        z.pack(fill=tk.X, padx=4, pady=2)
        self._rdiff_log_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(z, text="Logarithmische Y-Achse", variable=self._rdiff_log_var,
                        command=lambda: self._tab_neu_zeichnen("rdiff")).pack(side=tk.LEFT, padx=4)
        self._achsenlimit_leiste(elternteil, "rdiff")

    # ------------------------------------------------------------------ #
    #  Log-Bereich
    # ------------------------------------------------------------------ #

    def _log_bereich_aufbauen(self, elternteil: ttk.Frame) -> None:
        from tkinter.scrolledtext import ScrolledText
        ttk.Label(elternteil, text="Protokoll", font=("", 8, "bold")).pack(anchor="w", padx=4)
        self._log_feld = ScrolledText(elternteil, font=_SCHRIFT, bg=_HINTERGRUND,
                                      fg=_VORDERGRUND, insertbackground=_VORDERGRUND,
                                      state="disabled", height=6, wrap=tk.WORD)
        self._log_feld.pack(fill=tk.BOTH, expand=True, padx=4, pady=(0, 4))
        self._log_feld.tag_config(_TAG_INFO, foreground="#aaaaaa")
        self._log_feld.tag_config(_TAG_OK,   foreground="#6fcf97")
        self._log_feld.tag_config(_TAG_WARN, foreground="#f2c94c")
        self._log_feld.tag_config(_TAG_ERR,  foreground="#eb5757")
        self._log_feld.tag_config(_TAG_KOPF, foreground="#56ccf2")

    # ======================================================================= #
    #  Logging / Status
    # ======================================================================= #

    def _log(self, text: str, tag: str = _TAG_INFO) -> None:
        def _anhaengen() -> None:
            self._log_feld.configure(state="normal")
            self._log_feld.insert(tk.END, text, tag)
            self._log_feld.see(tk.END)
            self._log_feld.configure(state="disabled")
        self.after(0, _anhaengen)

    def _status(self, text: str, farbe: str = "") -> None:
        def _setzen() -> None:
            self._status_var.set(text)
            self._status_lbl.configure(foreground=farbe if farbe else "")
        self.after(0, _setzen)

    def _log_header(self) -> None:
        self._log("=" * 55 + "\n", _TAG_KOPF)
        self._log("  Langmuir-Analyse-Tool\n", _TAG_KOPF)
        self._log("=" * 55 + "\n", _TAG_KOPF)
        self._log("Dateien laden → Analyse starten\n", _TAG_INFO)

    # ======================================================================= #
    #  Dateiverwaltung
    # ======================================================================= #

    def _dateien_laden(self) -> None:
        pfade = filedialog.askopenfilenames(
            title="CSV-Rohdateien öffnen",
            filetypes=[("CSV-Dateien", "*.csv"), ("Alle Dateien", "*.*")])
        if not pfade:
            return
        strom_quelle = self._strom_quelle_var.get()

        for pfad_str in pfade:
            pfad = Path(pfad_str)
            if any(ds.pfad == pfad for ds in self._datensaetze):
                self._log(f"[SKIP] Bereits geladen: {pfad.name}\n", _TAG_WARN)
                continue
            try:
                V, I, meta = csv_laden(pfad, strom_quelle=strom_quelle)
                ds = Datensatz(pfad, V, I, meta, meta["strom_quelle"])
                self._datensaetze.append(ds)
                self._datei_liste.insert(tk.END, pfad.name)
                self._log(
                    f"[OK] {pfad.name}  ({meta['n_punkte']} Punkte, "
                    f"Format: {meta['format']}, Strom: {meta['strom_quelle']})\n", _TAG_OK)
            except (FormatFehler, FileNotFoundError) as e:
                self._log(f"[FEHLER] {pfad.name}: {e}\n", _TAG_ERR)
            except Exception as e:
                self._log(f"[FEHLER] {pfad.name}: {e}\n", _TAG_ERR)

        if self._datensaetze:
            self._datei_liste.selection_clear(0, tk.END)
            self._datei_liste.selection_set(len(self._datensaetze) - 1)
            self._datei_auswaehlen()

    def _datei_auswaehlen(self, _event=None) -> None:
        auswahl = self._datei_liste.curselection()
        if not auswahl:
            return
        idx = auswahl[0]
        if idx >= len(self._datensaetze):
            return
        self._aktiver_idx = idx
        ds = self._datensaetze[idx]

        verworfen = ds.meta.get("punkte_verworfen", 0)
        info = (
            f"Datei:  {ds.pfad.name}\n"
            f"Punkte: {ds.meta['n_punkte']}"
            + (f"  ({verworfen} gemittelt/verworfen)" if verworfen > 0 else "")
            + f"\nFormat: {ds.meta['format']}\n"
            f"Modus:  {ds.meta.get('modus', '?')}\n"
            f"Strom:  {ds.strom_quelle}\n"
            f"V: [{ds.V.min():.2f} … {ds.V.max():.2f}] V")
        self._meta_var.set(info)

        # Fläche / Gas des Datensatzes in die Felder übernehmen
        if ds.flaeche_mm2 is not None:
            self._plasma_flaeche_var.set(f"{ds.flaeche_mm2:.4g}".replace(".", ","))
        else:
            self._plasma_flaeche_var.set("")
        self._plasma_gas_var.set(ds.gas)
        self._plasma_gas_gewaehlt()

        if ds.results is not None:
            self._ergebnis_var.set(self._ergebnis_text(ds))
            self._alle_plots_aktualisieren(ds)
        else:
            self._ergebnis_var.set("Noch nicht analysiert.")
            self._leere_plots()
            # Rohansicht sofort verfügbar machen (ohne Analyse)
            self._origin_rohansicht(ds)

        if ds.plasma_ergebnis is not None:
            self._plasma_ergebnis_var.set(ds.plasma_ergebnis.zusammenfassung())
        else:
            self._plasma_ergebnis_var.set("Noch nicht berechnet.")
        self._plasma_hinweis_var.set("")

    def _datei_entfernen(self) -> None:
        if self._laeuft:
            return
        auswahl = self._datei_liste.curselection()
        if not auswahl:
            return
        idx  = auswahl[0]
        name = self._datensaetze[idx].pfad.name
        if not messagebox.askyesno("Entfernen", f"'{name}' aus der Liste entfernen?"):
            return
        self._datei_liste.delete(idx)
        del self._datensaetze[idx]

        # Bugfix 4: Plot-Canvas sauber zurücksetzen bzw. anderen Datensatz zeigen
        if self._datensaetze:
            neu = min(idx, len(self._datensaetze) - 1)
            self._datei_liste.selection_clear(0, tk.END)
            self._datei_liste.selection_set(neu)
            self._datei_auswaehlen()
        else:
            self._aktiver_idx = -1
            self._ergebnis_var.set("—")
            self._meta_var.set("—")
            self._plasma_ergebnis_var.set("Noch nicht berechnet.")
            self._plasma_hinweis_var.set("")
            self._leere_plots()

    def _aktiver_ds(self) -> Optional[Datensatz]:
        if 0 <= self._aktiver_idx < len(self._datensaetze):
            return self._datensaetze[self._aktiver_idx]
        return None

    def _ergebnis_text(self, ds: Datensatz) -> str:
        """Ergebnis-Zusammenfassung plus Hinweis auf Plausibilitäts-Warnungen."""
        text = ds.results.zusammenfassung()
        if ds.plausi:
            text += f"\n\n⚠ {len(ds.plausi)} Plausibilitäts-Hinweis(e) — siehe Protokoll."
        return text

    # ======================================================================= #
    #  Korrektur-Tab
    # ======================================================================= #

    def _leermessung_laden(self) -> None:
        pfad = filedialog.askopenfilename(
            title="Leermessung (ohne Plasma) öffnen",
            filetypes=[("CSV-Dateien", "*.csv"), ("Alle Dateien", "*.*")])
        if not pfad:
            return
        try:
            V, I, meta = csv_laden(pfad, strom_quelle=self._strom_quelle_var.get())
            self._leer_V, self._leer_I = V, I
            self._leer_info_var.set(f"Leermessung: {Path(pfad).name}  ({len(V)} Punkte)")
            self._log(f"[Korrektur] Leermessung geladen: {Path(pfad).name}\n", _TAG_OK)
        except Exception as e:
            self._leer_info_var.set(f"Fehler: {e}")
            self._log(f"[FEHLER] Leermessung: {e}\n", _TAG_ERR)

    def _leermessung_loeschen(self) -> None:
        self._leer_V = self._leer_I = None
        self._leer_info_var.set("Keine Leermessung geladen.")

    # ======================================================================= #
    #  Plasma-Tab
    # ======================================================================= #

    def _plasma_gas_gewaehlt(self, _event=None) -> None:
        if self._plasma_gas_var.get() == "Manuell":
            self._plasma_manuell_frame.pack(fill=tk.X)
        else:
            self._plasma_manuell_frame.pack_forget()

    def _flaeche_speichern(self) -> None:
        ds = self._aktiver_ds()
        if ds is None:
            self._plasma_hinweis_var.set("Bitte zuerst eine Datei auswählen.")
            return
        try:
            A = _zahl(self._plasma_flaeche_var.get())
        except ValueError:
            self._plasma_hinweis_var.set("Ungültige Fläche (z. B. 12,5).")
            return
        if A <= 0:
            self._plasma_hinweis_var.set("Fläche muss > 0 mm² sein.")
            return
        ds.flaeche_mm2 = A
        self._plasma_hinweis_var.set(f"Fläche {A:g} mm² für {ds.pfad.name} gespeichert.")

    def _flaechen_uebernehmen(self) -> None:
        """Bulk-Flächen (Semikolon-Liste) auf die Datensätze schreiben."""
        text = self._flaechen_var.get().strip()
        if not text:
            messagebox.showinfo("Keine Eingabe", "Bitte Flächen (mm²) eingeben, z. B. 12,5; 25,0")
            return
        try:
            werte = [_zahl(x) for x in text.split(";") if x.strip()]
        except ValueError:
            messagebox.showerror("Ungültig", "Flächen müssen Zahlen sein (Semikolon-getrennt).")
            return
        if any(w <= 0 for w in werte):
            messagebox.showerror("Ungültig", "Alle Flächen müssen > 0 mm² sein.")
            return
        for i, ds in enumerate(self._datensaetze):
            ds.flaeche_mm2 = werte[i] if i < len(werte) else werte[-1]
        self._log(f"[Vergleich] Flächen auf {len(self._datensaetze)} Datei(en) übernommen.\n", _TAG_OK)
        ds = self._aktiver_ds()
        if ds and ds.flaeche_mm2 is not None:
            self._plasma_flaeche_var.set(f"{ds.flaeche_mm2:.4g}".replace(".", ","))

    def _plasmadichte_berechnen(self) -> None:
        ds = self._aktiver_ds()
        if ds is None:
            self._plasma_hinweis_var.set("Bitte zuerst eine Datei auswählen.")
            return
        if ds.results is None:
            self._plasma_hinweis_var.set("Datei noch nicht analysiert — erst Analyse starten.")
            return
        try:
            A_mm2 = _zahl(self._plasma_flaeche_var.get())
        except ValueError:
            self._plasma_hinweis_var.set("Ungültige Fläche. Zahl in mm² (z. B. 12,5).")
            return
        if A_mm2 <= 0:
            self._plasma_hinweis_var.set("Fläche muss > 0 mm² sein.")
            return

        gas = self._plasma_gas_var.get()
        m_i_amu: Optional[float] = None
        if gas == "Manuell":
            try:
                m_i_amu = _zahl(self._plasma_masse_var.get())
            except ValueError:
                self._plasma_hinweis_var.set("Ungültige Ionenmasse (amu).")
                return
            if m_i_amu <= 0:
                self._plasma_hinweis_var.set("Ionenmasse muss > 0 amu sein.")
                return

        try:
            ergebnis = berechne_plasmadichte(ds.results, A_mm2=A_mm2, gas=gas, m_i_amu=m_i_amu)
        except Exception as e:
            self._plasma_hinweis_var.set(f"Berechnungsfehler: {e}")
            return

        ds.plasma_ergebnis = ergebnis
        ds.flaeche_mm2     = A_mm2
        ds.gas             = gas
        ds.m_i_amu         = m_i_amu
        self._plasma_ergebnis_var.set(ergebnis.zusammenfassung())
        self._plasma_hinweis_var.set("")
        self._log(f"\n[Plasma] {ds.pfad.name}\n{ergebnis.zusammenfassung()}\n", _TAG_OK)
        self._status(f"Plasmadichte berechnet — {ds.pfad.name}")
        self._alle_plots_aktualisieren(ds)

    # ======================================================================= #
    #  Analyse
    # ======================================================================= #

    def _analyse_parameter_lesen(self) -> Optional[dict]:
        """Alle analyse-relevanten GUI-Parameter lesen (Komma/Punkt tolerant)."""
        try:
            p = {
                "filter_methode": self._filter_var.get(),
                "win_volt":       _zahl(self._winvolt_var.get(), 0.40),
                "poly":           int(_zahl(self._filter_poly_var.get())),
                "deriv":          self._deriv_var.get(),
                "i_offset":       _zahl(self._offset_var.get(), 0.0),
                "resample":       bool(self._resample_var.get()),
            }
        except ValueError as e:
            messagebox.showerror("Ungültige Parameter", str(e))
            return None

        # Ionensättigungs-Fit-Bereich: automatisch (None) oder feste Grenzen
        if self._ion_auto_var.get():
            p["ion_range"] = None
        else:
            try:
                p["ion_range"] = (_zahl(self._ion_start_var.get()),
                                  _zahl(self._ion_stop_var.get()))
            except ValueError:
                messagebox.showerror("Ungültige Parameter",
                                     "Ionen-Fit-Grenzen müssen Zahlen sein "
                                     "(oder »Automatisch« aktivieren).")
                return None

        # Leckwiderstand (optional)
        rleak_text = self._rleak_var.get().strip()
        try:
            p["r_leak"] = _zahl(rleak_text) if rleak_text else None
        except ValueError:
            messagebox.showerror("Ungültige Parameter", "Leckwiderstand muss eine Zahl sein.")
            return None

        # T_e-Fit-Bereich (optional manuell)
        p["te_range"] = None
        if self._te_manuell_var.get():
            try:
                te_min = _zahl(self._te_min_var.get())
                te_max = _zahl(self._te_max_var.get())
            except ValueError:
                messagebox.showerror("Ungültige Parameter",
                                     "T_e-Fit-Grenzen müssen Zahlen sein (oder Haken entfernen).")
                return None
            p["te_range"] = (te_min, te_max)
        return p

    def _analyse_starten(self) -> None:
        if self._laeuft:
            return
        ds = self._aktiver_ds()
        if ds is None:
            messagebox.showwarning("Keine Datei", "Bitte zuerst eine Datei auswählen.")
            return
        p = self._analyse_parameter_lesen()
        if p is None:
            return
        self._sperren(True)
        self._status("Analyse läuft …")
        threading.Thread(target=self._analyse_thread,
                         args=(self._aktiver_idx, p, False), daemon=True).start()

    def _alle_analysieren(self) -> None:
        if self._laeuft:
            return
        if not self._datensaetze:
            messagebox.showinfo("Keine Daten", "Bitte zuerst Dateien laden.")
            return
        p = self._analyse_parameter_lesen()
        if p is None:
            return
        self._sperren(True)
        self._status("Batch-Analyse läuft …")
        threading.Thread(target=self._batch_thread, args=(p,), daemon=True).start()

    def _sperren(self, an: bool) -> None:
        self._laeuft = an
        zustand = "disabled" if an else "normal"
        def _setzen():
            for w in (self._analyse_btn, self._batch_btn, self._laden_btn, self._entfernen_btn):
                w.configure(state=zustand)
            # Bugfix 2: Listbox während Analyse sperren (kein Dateiwechsel)
            self._datei_liste.configure(state="disabled" if an else "normal")
        self.after(0, _setzen)

    def _eine_analyse(self, ds: Datensatz, p: dict) -> bool:
        """Eine Datei analysieren. Gibt True bei Erfolg zurück. Loggt Warnungen."""
        # Bugfix 1: veraltete Plasmadichte vor Neu-Analyse zurücksetzen
        ds.plasma_ergebnis = None
        try:
            with warnings.catch_warnings(record=True) as gefangen:
                warnings.simplefilter("always")
                az = LangmuirAnalyzer(
                    ds.V, ds.I,
                    win_volt=p["win_volt"], savgol_polyorder=p["poly"],
                    ion_fit_range=p["ion_range"],
                    filter_method=p["filter_methode"],
                    te_fit_range=p["te_range"], deriv_method=p["deriv"],
                    i_offset=p["i_offset"], r_leak=p["r_leak"],
                    leer_V=self._leer_V, leer_I=self._leer_I, resample=p["resample"])
                ergebnisse = az.analyze()
            # Gefangene Warnungen ins Protokoll
            for w in gefangen:
                self._log(f"[WARN] {ds.pfad.name}: {w.message}\n", _TAG_WARN)

            ds.analyzer = az
            ds.results  = ergebnisse

            # Analyse-Flags ins Protokoll
            if ergebnisse.flags:
                self._log(f"[FLAGS] {ds.pfad.name}: {ergebnisse.flags_text()}\n", _TAG_WARN)
            # Zusätzliche Plausibilitätsprüfung (physikalische Sanity-Checks)
            ds.plausi = plausibilitaet_pruefen(ergebnisse)
            for h in ds.plausi:
                self._log(f"[PLAUSIBILITÄT] {ds.pfad.name}: {h}\n", _TAG_WARN)

            # Bei Leermessung keine Plasmadichte berechnen
            if ergebnisse.leermessung:
                ds.plasma_ergebnis = None
            # Falls Fläche+Gas bekannt → Plasmadichte automatisch neu berechnen
            elif ds.flaeche_mm2 is not None:
                try:
                    ds.plasma_ergebnis = berechne_plasmadichte(
                        ergebnisse, A_mm2=ds.flaeche_mm2, gas=ds.gas,
                        m_i_amu=ds.m_i_amu)
                except Exception:
                    ds.plasma_ergebnis = None
            return True
        except AnalysisError as e:
            self._log(f"[ANALYSE-FEHLER] {ds.pfad.name}: {e}\n", _TAG_ERR)
            return False
        except Exception:
            self._log(f"[FEHLER] {ds.pfad.name}\n{traceback.format_exc()}\n", _TAG_ERR)
            return False

    def _analyse_thread(self, idx: int, p: dict, teil_von_batch: bool) -> None:
        ds = self._datensaetze[idx]
        self._log(f"\n[Analyse] {ds.pfad.name}\n", _TAG_KOPF)
        self._log(f"  Ableitung: {p['deriv']}  Fenster: {p['win_volt']:.2f} V  "
                  f"Darstellungs-Filter: {p['filter_methode']}\n", _TAG_INFO)
        try:
            erfolg = self._eine_analyse(ds, p)
            if erfolg:
                self._log(ds.results.zusammenfassung() + "\n", _TAG_OK)
                # Bugfix 2: Anzeige nur aktualisieren, wenn dieser Datensatz noch aktiv ist
                if self._aktiver_idx == idx:
                    self.after(0, lambda: self._ergebnis_var.set(self._ergebnis_text(ds)))
                    if ds.plasma_ergebnis is not None:
                        self.after(0, lambda: self._plasma_ergebnis_var.set(
                            ds.plasma_ergebnis.zusammenfassung()))
                    self.after(0, lambda: self._alle_plots_aktualisieren(ds))
                self._status(f"Analyse abgeschlossen — {ds.pfad.name}")
            else:
                self._status("Analyse-Fehler — Details im Protokoll", "red")
        finally:
            if not teil_von_batch:
                self._sperren(False)

    def _batch_thread(self, p: dict) -> None:
        self._log(f"\n[Batch] Analysiere {len(self._datensaetze)} Datei(en) …\n", _TAG_KOPF)
        n_ok = 0
        for ds in list(self._datensaetze):
            self._log(f"  → {ds.pfad.name}\n", _TAG_INFO)
            if self._eine_analyse(ds, p):
                n_ok += 1
        self._log(f"[Batch] Fertig: {n_ok}/{len(self._datensaetze)} erfolgreich.\n", _TAG_OK)
        ds = self._aktiver_ds()
        if ds is not None and ds.results is not None:
            self.after(0, lambda: self._ergebnis_var.set(self._ergebnis_text(ds)))
            self.after(0, lambda: self._alle_plots_aktualisieren(ds))
        self._status(f"Batch-Analyse fertig: {n_ok}/{len(self._datensaetze)}")
        self._sperren(False)

    # ======================================================================= #
    #  Plot-Aktualisierung
    # ======================================================================= #

    def _leere_plots(self) -> None:
        for name, p in self._plots.items():
            fig = p["fig"]
            fig.clf()
            ax = fig.add_subplot(1, 1, 1)
            ax.text(0.5, 0.5, "Datei laden und Analyse starten",
                    ha="center", va="center", fontsize=12, color="#aaaaaa",
                    transform=ax.transAxes)
            ax.axis("off")
            p["canvas"].draw_idle()

    def _alle_plots_aktualisieren(self, ds: Datensatz) -> None:
        if ds.analyzer is None or ds.results is None:
            return
        for name in ("origin", "iv", "ln", "rdiff", "uebersicht"):
            self._tab_zeichnen(name, ds)

    def _tab_neu_zeichnen(self, name: str) -> None:
        ds = self._aktiver_ds()
        if ds is None:
            return
        if ds.results is None:
            # Vor der Analyse: nur die Origin-Rohansicht ist zeichenbar
            if name == "origin":
                self._origin_rohansicht(ds)
            return
        self._tab_zeichnen(name, ds)

    def _origin_rohansicht(self, ds: Datensatz) -> None:
        """Origin-Tab aus Rohdaten zeichnen — ohne vorherige Analyse."""
        p = self._plots.get("origin")
        if p is None:
            return
        fig = p["fig"]
        fig.clf()
        ax = fig.add_subplot(1, 1, 1)
        try:
            dwin = int(_zahl(self._origin_derivwin_var.get(), 15))
        except ValueError:
            dwin = 15
        modus = _ORIGIN_MODUS_INV.get(self._origin_modus_var.get(), "ungefiltert")
        glatt = modus != "ungefiltert"   # Modus 1 = roh, sonst Ableitungen geglättet
        xlim, ylim = self._limits_lesen("origin")
        try:
            zeichne_rohansicht(
                ax, ds.V, ds.I, y_modus=self._origin_ymodus_var.get(),
                deriv_window=(dwin if glatt else None),
                robust_y=bool(self._origin_robust_var.get()),
                xlim=xlim, ylim=ylim)
            self._span_origin = self._span_anhaengen(ax)
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                fig.tight_layout()
        except Exception:
            fig.clf()
            ax = fig.add_subplot(1, 1, 1)
            ax.text(0.5, 0.5, "Rohansicht-Fehler — siehe Protokoll",
                    ha="center", va="center", color="#cc0000", transform=ax.transAxes)
            ax.axis("off")
            self._log(f"[PLOT-FEHLER] Rohansicht\n{traceback.format_exc()}\n", _TAG_ERR)
        p["canvas"].draw_idle()

    def _tab_zeichnen(self, name: str, ds: Datensatz) -> None:
        p = self._plots.get(name)
        if p is None:
            return
        fig = p["fig"]
        fig.clf()
        plotter = LangmuirPlotter(ds.V, ds.I, ds.analyzer, ds.results,
                                  label=ds.label, plasma_ergebnis=ds.plasma_ergebnis)
        try:
            if name == "origin":
                ax = fig.add_subplot(1, 1, 1)
                xlim, ylim = self._limits_lesen("origin")
                modus = _ORIGIN_MODUS_INV.get(self._origin_modus_var.get(), "gefiltert")
                try:
                    dwin = int(_zahl(self._origin_derivwin_var.get(), 15))
                except ValueError:
                    dwin = 15
                plotter.draw_origin_kombi(
                    ax, modus=modus, y_modus=self._origin_ymodus_var.get(),
                    deriv_window=dwin, overlay_ungefiltert=self._origin_overlay_var.get(),
                    robust_y=bool(self._origin_robust_var.get()),
                    xlim=xlim, ylim=ylim)
                self._span_origin = self._span_anhaengen(ax)
            elif name == "iv":
                ax = fig.add_subplot(1, 1, 1)
                xlim, ylim = self._limits_lesen("iv")
                plotter.draw_iv(ax, xlim=xlim, ylim=ylim)
                self._span_iv = self._span_anhaengen(ax)
            elif name == "ln":
                ax = fig.add_subplot(1, 1, 1)
                plotter.draw_ln_ie(ax)
            elif name == "rdiff":
                ax = fig.add_subplot(1, 1, 1)
                xlim, ylim = self._limits_lesen("rdiff")
                plotter.draw_r_diff(ax, log_y=bool(self._rdiff_log_var.get()),
                                    xlim=xlim, ylim=ylim)
            elif name == "uebersicht":
                import matplotlib.gridspec as gridspec
                gs = gridspec.GridSpec(4, 1, figure=fig, hspace=0.55)
                plotter.draw_iv(fig.add_subplot(gs[0]))
                plotter.draw_ln_ie(fig.add_subplot(gs[1]))
                plotter.draw_r_diff(fig.add_subplot(gs[2]))
                plotter.draw_plasmadichte(fig.add_subplot(gs[3]))
            # tight_layout ist mit der achsenlosen Plasma-Tafel nicht kompatibel
            # (harmlose UserWarning) → unterdrücken.
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                fig.tight_layout()
        except Exception:
            fig.clf()
            ax = fig.add_subplot(1, 1, 1)
            ax.text(0.5, 0.5, "Plot-Fehler — siehe Protokoll",
                    ha="center", va="center", color="#cc0000", transform=ax.transAxes)
            ax.axis("off")
            self._log(f"[PLOT-FEHLER] {name}\n{traceback.format_exc()}\n", _TAG_ERR)
        p["canvas"].draw_idle()

    # ── SpanSelector ────────────────────────────────────────────────────────
    def _span_anhaengen(self, ax):
        def _onselect(vmin, vmax):
            if abs(vmax - vmin) < 1e-9:
                return
            self._roi = (float(vmin), float(vmax))
            self._roi_info_var.set(f"ROI: [{vmin:.2f}, {vmax:.2f}] V")
        try:
            return SpanSelector(ax, _onselect, "horizontal", useblit=True,
                                props=dict(alpha=0.2, facecolor="#888888"),
                                interactive=True, drag_from_anywhere=True)
        except TypeError:
            # Ältere Matplotlib: ohne interactive/drag_from_anywhere
            return SpanSelector(ax, _onselect, "horizontal", useblit=True)

    def _roi_uebernehmen(self) -> None:
        if self._roi is None:
            self._roi_info_var.set("ROI: — (bitte erst im Plot ziehen)")
            return
        vmin, vmax = self._roi
        ziel = self._roi_ziel_var.get()
        if ziel == "T_e-Fit":
            self._te_manuell_var.set(True)
            self._te_min_var.set(f"{vmin:.3f}")
            self._te_max_var.set(f"{vmax:.3f}")
            self._log(f"[ROI] als T_e-Fit-Bereich übernommen: [{vmin:.2f}, {vmax:.2f}] V\n", _TAG_INFO)
            self._analyse_starten()
        elif ziel == "Ionen-Fit":
            self._ion_auto_var.set(False)   # manuelle Grenzen aktivieren
            self._ion_start_var.set(f"{vmin:.3f}")
            self._ion_stop_var.set(f"{vmax:.3f}")
            self._log(f"[ROI] als Ionen-Fit-Bereich übernommen: [{vmin:.2f}, {vmax:.2f}] V\n", _TAG_INFO)
            self._analyse_starten()
        else:  # nur Inspektion/Zoom
            if hasattr(self, "_limit_vars"):
                for tab in ("origin", "iv"):
                    if tab in self._limit_vars:
                        self._limit_vars[tab]["X min"].set(f"{vmin:.3f}")
                        self._limit_vars[tab]["X max"].set(f"{vmax:.3f}")
                self._tab_neu_zeichnen("origin")
                self._tab_neu_zeichnen("iv")
            self._log(f"[ROI] Zoom auf [{vmin:.2f}, {vmax:.2f}] V\n", _TAG_INFO)

    # ======================================================================= #
    #  Vergleichs-/Stromdichte-Plots (eigene Fenster)
    # ======================================================================= #

    def _vergleichs_plot_zeigen(self) -> None:
        if not self._datensaetze:
            messagebox.showinfo("Keine Daten", "Bitte erst Dateien laden.")
            return
        datensaetze_plot = []
        for ds in self._datensaetze:
            eintrag = {"V": ds.V, "I": ds.I, "label": ds.label}
            if ds.analyzer is not None:
                eintrag["I_smooth"] = ds.analyzer.I_smooth
            datensaetze_plot.append(eintrag)
        fig = vergleichs_plot(datensaetze_plot, figgroesse=(9, 6),
                              einheit=self._einheit_var.get())
        self._in_neuem_fenster_zeigen(fig, "I(V)-Vergleich")

    def _stromdichte_plot_zeigen(self) -> None:
        if not self._datensaetze:
            messagebox.showinfo("Keine Daten", "Bitte erst Dateien laden.")
            return
        # Flächen pro Datensatz verwenden; fehlende melden
        fehlen = [ds.pfad.name for ds in self._datensaetze if ds.flaeche_mm2 is None]
        if fehlen:
            messagebox.showerror(
                "Flächen fehlen",
                "Für folgende Dateien ist keine Sondenfläche gesetzt:\n"
                + "\n".join(fehlen)
                + "\n\nIm Plasma-Tab (pro Datei) oder im Vergleich-Tab "
                  "(Bulk »Flächen übernehmen«) setzen.")
            return
        datensaetze_plot = []
        for ds in self._datensaetze:
            eintrag = {"V": ds.V, "I": ds.I, "flaeche_m2": ds.flaeche_m2,
                       "label": f"{ds.label}  ({ds.flaeche_mm2:.2g} mm²)"}
            if ds.analyzer is not None:
                eintrag["I_smooth"] = ds.analyzer.I_smooth
            datensaetze_plot.append(eintrag)
        fig = stromdichte_plot(datensaetze_plot, figgroesse=(9, 6))
        self._in_neuem_fenster_zeigen(fig, "J(V)-Stromdichte")

    def _in_neuem_fenster_zeigen(self, fig, titel: str) -> None:
        fenster = tk.Toplevel(self)
        fenster.title(titel)
        fenster.geometry("950x620")
        canvas = FigureCanvasTkAgg(fig, master=fenster)
        canvas.draw()
        canvas.get_tk_widget().pack(fill=tk.BOTH, expand=True)
        rahmen = ttk.Frame(fenster)
        rahmen.pack(fill=tk.X)
        NavigationToolbar2Tk(canvas, rahmen).update()
        fenster.protocol("WM_DELETE_WINDOW", lambda: (plt.close(fig), fenster.destroy()))

    # ======================================================================= #
    #  Export
    # ======================================================================= #

    def _ordner_auswaehlen(self) -> None:
        ordner = filedialog.askdirectory(title="Ausgabe-Ordner wählen")
        if ordner:
            self._ausgabe_ordner_var.set(ordner)

    def _ausgabe_ordner(self) -> Path:
        ordner = Path(self._ausgabe_ordner_var.get())
        ordner.mkdir(parents=True, exist_ok=True)
        return ordner

    def _plot_speichern(self) -> None:
        ds = self._aktiver_ds()
        if ds is None or ds.analyzer is None:
            messagebox.showwarning("Nicht analysiert", "Erst Analyse starten.")
            return
        fmt = self._plot_format_var.get()
        dateiname = self._ausgabe_ordner() / f"langmuir_analyse_{ds.pfad.stem}.{fmt}"
        try:
            dpi = int(_zahl(self._dpi_var.get(), 150))
        except ValueError:
            dpi = 150
        plotter = LangmuirPlotter(ds.V, ds.I, ds.analyzer, ds.results,
                                  label=ds.label, plasma_ergebnis=ds.plasma_ergebnis)
        plotter.speichern(dateiname, aufloesung=dpi)
        self._log(f"[Export] Gesamtübersicht gespeichert: {dateiname}\n", _TAG_OK)
        self._status(f"Plot gespeichert: {dateiname.name}")

    def _ergebnisse_speichern(self) -> None:
        ds = self._aktiver_ds()
        if ds is None or ds.results is None:
            messagebox.showwarning("Nicht analysiert", "Erst Analyse starten.")
            return
        self._ergebnisse_als_csv(ds)

    def _alle_ergebnisse_speichern(self) -> None:
        analysiert = [ds for ds in self._datensaetze if ds.results is not None]
        if not analysiert:
            messagebox.showinfo("Nichts zu exportieren", "Noch keine Datei analysiert.")
            return
        for ds in analysiert:
            self._ergebnisse_als_csv(ds)
        self._status(f"{len(analysiert)} Ergebnis-CSV(s) gespeichert.")

    def _ergebnis_zeilen(self, ds: Datensatz) -> list[tuple]:
        """Erweiterte Ergebnisliste (parameter, wert, einheit, beschreibung)."""
        r = ds.results
        az = ds.analyzer
        zeilen = [
            ("V_fl_V",          r.V_fl,            "V",    "Schwebepotential"),
            ("V_p_V",           r.V_p,             "V",    "Plasmapotential (max dI/dV)"),
            ("V_p_d2_V",        r.V_p_d2 if r.V_p_d2 is not None else float("nan"),
                                                   "V",    "Plasmapotential (d²I/dV²=0)"),
            ("T_e_eV",          r.T_e,             "eV",   "Elektronentemperatur"),
            ("T_e_err_eV",      r.T_e_err,         "eV",   "Standardfehler T_e"),
            ("te_R2",           r.te_r2,           "",     "R² des ln(I_e)-Fits"),
            ("I_ion_sat_A",     r.I_ion_sat,       "A",    "Ionensättigungsstrom"),
            ("I_ion_sat_err_A", r.I_ion_sat_err,   "A",    "Standardfehler I_ion_sat"),
            ("ion_R2",          r.ion_r2,          "",     "R² des Ionensättigungs-Fits"),
            ("I_e_sat_A",       r.I_e_sat,         "A",    "Elektronensättigungsstrom"),
            ("I_e_sat_err_A",   r.I_e_sat_err,     "A",    "Standardfehler I_e_sat"),
            ("esat_R2",         r.esat_r2,         "",     "R² des Elektronensättigungs-Fits"),
            ("R_diff_min_Ohm",  r.R_diff_min,      "Ohm",  "min. differentieller Widerstand"),
            ("verh_esat_ion",   r.verhaeltnis_esat_ion, "", "I_e_sat / |I_ion_sat|"),
            ("ion_fit_m",       r.poly_ion[0],     "A/V",  "Ionenfit Steigung"),
            ("ion_fit_b",       r.poly_ion[1],     "A",    "Ionenfit Achsenabschnitt"),
            ("esat_fit_m",      r.poly_esat[0] if r.poly_esat is not None else float("nan"),
                                                   "A/V",  "Elektronensättigungs-Fit Steigung"),
            ("esat_fit_b",      r.poly_esat[1] if r.poly_esat is not None else float("nan"),
                                                   "A",    "Elektronensättigungs-Fit Achsenabschnitt"),
            ("Te_fit_m",        r.poly_te[0],      "1/eV", "ln(Ie)-Fit Steigung"),
            ("Te_fit_b",        r.poly_te[1],      "",     "ln(Ie)-Fit Achsenabschnitt"),
            ("te_fit_von_V",    r.te_fit_bereich[0] if r.te_fit_bereich else float("nan"),
                                                   "V",    "T_e-Fit untere Grenze"),
            ("te_fit_bis_V",    r.te_fit_bereich[1] if r.te_fit_bereich else float("nan"),
                                                   "V",    "T_e-Fit obere Grenze"),
            ("filter_methode",  az.filter_method,  "",     "Darstellungs-Filter"),
            ("fenster_V",       az.win_volt,       "V",    "SavGol-Fensterbreite"),
            ("fenster_pts",     az.savgol_window,  "",     "SavGol-Fenster (Punkte)"),
            ("deriv_methode",   az.deriv_method,   "",     "Ableitungs-Methode"),
            ("R_diff_min_Ohm",  r.R_diff_min,      "Ohm",  "min. diff. Widerstand (V_p)"),
            ("R_diff_vfl_Ohm",  r.R_diff_vfl,      "Ohm",  "diff. Widerstand bei V_fl"),
            ("R_diff_ion_Ohm",  r.R_diff_ion,      "Ohm",  "Ionensättigungs-Widerstand"),
            ("R_diff_esat_Ohm", r.R_diff_esat,     "Ohm",  "Elektronensättigungs-Widerstand"),
            ("snr_ion",         r.snr_ion,         "",     "SNR der Ionensättigung"),
            ("te_55_eV",        (r.te_sensitivitaet or {}).get(55, float("nan")), "eV", "T_e bei 55 % Obergrenze"),
            ("te_65_eV",        (r.te_sensitivitaet or {}).get(65, float("nan")), "eV", "T_e bei 65 % Obergrenze"),
            ("te_75_eV",        (r.te_sensitivitaet or {}).get(75, float("nan")), "eV", "T_e bei 75 % Obergrenze"),
            ("flags",           r.flags_text(),    "",     "Qualitäts-Flags"),
        ]
        if r.leermessung:
            zeilen += [
                ("offset_strom_A", r.offset_strom, "A",   "mittlerer Offsetstrom"),
                ("rms_rauschen_A", r.rms_rauschen, "A",   "RMS-Stromrauschen"),
                ("peak_to_peak_A", r.peak_to_peak, "A",   "Peak-to-Peak-Strom"),
                ("R_leck_Ohm",     r.R_leck,       "Ohm", "Leckwiderstand"),
            ]
        if ds.plasma_ergebnis is not None:
            p = ds.plasma_ergebnis
            zeilen += [
                ("n_e_m3",       p.n_e_m3,          "1/m^3", "Plasmadichte"),
                ("n_e_err_m3",   p.n_e_err_m3,      "1/m^3", "Unsicherheit n_e"),
                ("n_e_cm3",      p.n_e_cm3,         "1/cm^3","Plasmadichte"),
                ("n_e_esat_m3",  p.n_e_aus_esat_m3, "1/m^3", "Vergleichsdichte aus I_e_sat"),
                ("v_bohm_mps",   p.v_bohm,          "m/s",   "Bohm-Geschwindigkeit"),
                ("gas",          p.gas,             "",      "Arbeitsgas"),
                ("A_sonde_mm2",  p.A_m2 * 1e6,      "mm^2",  "Sondenoberfläche"),
            ]
        return zeilen

    def _ergebnisse_als_csv(self, ds: Datensatz) -> None:
        pfad = self._ausgabe_ordner() / f"ergebnisse_{ds.pfad.stem}.csv"
        with open(pfad, "w", newline="", encoding="utf-8") as f:
            f.write(f"# Langmuir Analyseergebnisse — {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n")
            f.write(f"# Quelldatei: {ds.pfad.name}\n")
            f.write(f"# Strom-Quelle: {ds.strom_quelle}   Modus: {ds.meta.get('modus','?')}\n")
            if ds.plausi:
                f.write(f"# PLAUSIBILITÄT: {len(ds.plausi)} Hinweis(e) —\n")
                for h in ds.plausi:
                    f.write(f"#   - {h}\n")
            writer = _csv.writer(f)
            writer.writerow(["parameter", "wert", "einheit", "beschreibung"])
            for name, wert, einheit, beschr in self._ergebnis_zeilen(ds):
                wert_str = f"{wert:.8g}" if isinstance(wert, (int, float)) else str(wert)
                writer.writerow([name, wert_str, einheit, beschr])
        self._log(f"[Export] Ergebnisse: {pfad}\n", _TAG_OK)

    def _kurvendaten_speichern(self) -> None:
        ds = self._aktiver_ds()
        if ds is None or ds.analyzer is None or ds.results is None:
            messagebox.showwarning("Nicht analysiert", "Erst Analyse starten.")
            return
        az = ds.analyzer
        V = az.V
        I_roh = az.I
        I_glatt = az.I_smooth
        dIdV = az.dIdV
        d2 = az.d2IdV2
        R = az.R_diff if az.R_diff is not None else differentieller_widerstand(dIdV)
        I_e = az.I_electron if az.I_electron is not None else np.full_like(V, np.nan)
        with np.errstate(invalid="ignore", divide="ignore"):
            ln_Ie = np.where(I_e > 0, np.log(np.where(I_e > 0, I_e, 1.0)), np.nan)

        pfad = self._ausgabe_ordner() / f"kurvendaten_{ds.pfad.stem}.csv"
        with open(pfad, "w", newline="", encoding="utf-8") as f:
            f.write(f"# Langmuir Kurvendaten — {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n")
            f.write(f"# Quelldatei: {ds.pfad.name}\n")
            writer = _csv.writer(f)
            writer.writerow(["V_V", "I_roh_A", "I_glatt_A", "dIdV_A_per_V",
                             "d2IdV2_A_per_V2", "R_diff_Ohm", "I_e_A", "ln_Ie"])
            for k in range(len(V)):
                writer.writerow([
                    f"{V[k]:.6g}", f"{I_roh[k]:.6e}", f"{I_glatt[k]:.6e}",
                    f"{dIdV[k]:.6e}", f"{d2[k]:.6e}",
                    f"{R[k]:.6e}" if np.isfinite(R[k]) else "nan",
                    f"{I_e[k]:.6e}",
                    f"{ln_Ie[k]:.6f}" if np.isfinite(ln_Ie[k]) else "nan",
                ])
        self._log(f"[Export] Kurvendaten: {pfad}\n", _TAG_OK)
        self._status(f"Kurvendaten gespeichert: {pfad.name}")

    def _batch_master_speichern(self) -> None:
        analysiert = [ds for ds in self._datensaetze if ds.results is not None]
        if not analysiert:
            messagebox.showinfo("Nichts zu exportieren", "Noch keine Datei analysiert.")
            return
        pfad = self._ausgabe_ordner() / f"batch_master_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
        spalten = ["datei", "strom_quelle", "modus", "deriv", "fenster_V",
                   "V_fl_V", "V_p_V", "V_p_d2_V", "T_e_eV", "T_e_err_eV", "te_R2",
                   "I_ion_sat_A", "I_ion_sat_err_A", "ion_R2",
                   "I_e_sat_A", "I_e_sat_err_A", "esat_R2",
                   "R_diff_min_Ohm", "R_diff_vfl_Ohm", "verh_esat_ion",
                   "n_e_m3", "n_e_err_m3", "n_e_esat_m3", "v_bohm_mps", "gas", "A_mm2",
                   "flags"]
        with open(pfad, "w", newline="", encoding="utf-8") as f:
            f.write(f"# Batch-Master — {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n")
            writer = _csv.writer(f)
            writer.writerow(spalten)
            for ds in analysiert:
                r = ds.results
                p = ds.plasma_ergebnis
                def g(v):
                    return f"{v:.6g}" if isinstance(v, (int, float)) and np.isfinite(v) else (
                        "nan" if isinstance(v, (int, float)) else str(v))
                writer.writerow([
                    ds.pfad.name, ds.strom_quelle, ds.meta.get("modus", "?"),
                    ds.analyzer.deriv_method, g(ds.analyzer.win_volt),
                    g(r.V_fl), g(r.V_p), g(r.V_p_d2 if r.V_p_d2 is not None else float("nan")),
                    g(r.T_e), g(r.T_e_err), g(r.te_r2),
                    g(r.I_ion_sat), g(r.I_ion_sat_err), g(r.ion_r2),
                    g(r.I_e_sat), g(r.I_e_sat_err), g(r.esat_r2),
                    g(r.R_diff_min), g(r.R_diff_vfl), g(r.verhaeltnis_esat_ion),
                    g(p.n_e_m3) if p else "nan", g(p.n_e_err_m3) if p else "nan",
                    g(p.n_e_aus_esat_m3) if p else "nan", g(p.v_bohm) if p else "nan",
                    (p.gas if p else ""), g(ds.flaeche_mm2) if ds.flaeche_mm2 else "nan",
                    r.flags_text(),
                ])
        self._log(f"[Export] Batch-Master-CSV: {pfad}  ({len(analysiert)} Zeilen)\n", _TAG_OK)
        self._status(f"Batch-Master gespeichert: {pfad.name}")


# ============================================================================ #
#  Einstiegspunkt
# ============================================================================ #

if __name__ == "__main__":
    app = AnalyseGUI()
    app.mainloop()
