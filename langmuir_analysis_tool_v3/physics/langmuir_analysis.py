"""
Physikalische Auswertungs-Engine für die Langmuirsonde
=======================================================
Implementiert die Standard-Einzel-Langmuirsonden-Analyse für eine
planare Sonde im dünnen-Schicht-(Bohm-)Regime.

Analyse-Pipeline (in dieser Reihenfolge):
  0. (optional) Strom-Korrektur (Offset / Leckwiderstand / Leermessung)
  0b.(optional) äquidistantes Resampling vor dem Filtern
  1. Glättung (Savitzky-Golay / Gauß / Gleitender Mittelwert / Median / …)
  2. Schwebepotential  V_fl   → Nulldurchgang des geglätteten Stroms
  3. 1. & 2. Ableitung dI/dV, d²I/dV²  → np.gradient oder Savitzky-Golay
  4. Plasmapotential   V_p    → Maximum von dI/dV (= Minimum von R_diff)
                                 zusätzlich: Nulldurchgang von d²I/dV²
  5. Ionensättigungsfit I_ion(V) → Linearer Fit im stark negativen Bias-Bereich
  6. Elektronentemperatur T_e [eV] → Steigung von ln(I_e) vs V in [V_fl, V_p]
  7. Elektronensättigung I_e_sat  → Linearer Fit für V > V_p (Scheidenexpansion)

Zusätzlich berechnet die Engine:
  • den differentiellen Widerstand  R_diff(V) = dV/dI = (dI/dV)⁻¹
  • R²-Werte und Standardfehler aller linearen Fits (Unsicherheiten)
  • das Verhältnis I_e_sat / |I_ion_sat| als Plausibilitäts-Quercheck

Verfügbare Filtermethoden:
  "savgol"   – Savitzky-Golay (Standard, bewahrt Kurvenform am besten)
  "gaussian" – Gauß-Faltung (sanfte Glättung)
  "moving"   – Einfacher gleitender Mittelwert (Box-Kernel)
  "median"   – Medianfilter (robust gegen Einzelausreißer/Spikes)
  "butterworth" – Butterworth-Tiefpass 4. Ordnung (nullphasig)
  "spike_savgol" – Zweistufig: Medianfilter + SavGol
  "none"     – Keine Filterung (Rohdaten direkt verwenden)

Physikalischer Hintergrund:
  Im Übergangsbereich (V_fl ≤ V ≤ V_p) folgt der Elektronenstrom einer
  retardierten Maxwell-Verteilung:
      I_e(V) = I_e_sat · exp((V − V_p) / T_e)
  Der natürliche Logarithmus ergibt eine Gerade mit Steigung 1/T_e [eV⁻¹].

Literatur:
  Lieberman & Lichtenberg, "Principles of Plasma Discharges", 2nd ed., §2.3
  Merlino, Am. J. Phys. 75, 1078 (2007)
"""

from __future__ import annotations

import warnings
import numpy as np
from scipy.signal import savgol_filter, butter, filtfilt  # type: ignore
from scipy.ndimage import gaussian_filter1d, median_filter, uniform_filter1d  # type: ignore
from dataclasses import dataclass
from typing import Optional, Tuple

# Gültige Filterbezeichnungen – wird auch von der GUI importiert
FILTER_METHODS = ("savgol", "gaussian", "moving", "median", "butterworth", "spike_savgol", "none")

# Verfügbare Methoden zur Berechnung der Ableitungen
DERIV_METHODS = ("gradient", "savgol")


# ====================================================================== #
#  Ausnahme-Klasse
# ====================================================================== #

class AnalysisError(RuntimeError):
    """Wird ausgelöst wenn die physikalische Analyse kein sinnvolles Ergebnis liefern kann."""


# ====================================================================== #
#  Freie Hilfsfunktionen – Ableitungen, differentieller Widerstand,
#  Korrektur, Resampling, lineare Fits mit Unsicherheiten
# ====================================================================== #

def berechne_ableitungen(
    V: np.ndarray,
    I: np.ndarray,
    method: str = "gradient",
    savgol_window: int = 21,
    savgol_polyorder: int = 3,
) -> Tuple[np.ndarray, np.ndarray]:
    """
    1. und 2. Ableitung dI/dV und d²I/dV² einer Kennlinie berechnen.

    Parameter
    ---------
    V, I : np.ndarray
        Spannungs- und Stromarray (gleiche Länge, V monoton steigend).
    method : str
        "gradient" – zentrales Differenzenverfahren (np.gradient).
                     Für unglätte/rohe Daten; d²I/dV² wird durch zweifaches
                     Anwenden von np.gradient gebildet (rauschverstärkend).
        "savgol"   – analytische Ableitung über Savitzky-Golay (deriv=1/2),
                     mit delta = mittlerer Spannungsschritt dV. Deutlich
                     rauschärmer, da Fit statt reiner Differenz.
    savgol_window, savgol_polyorder : int
        Nur bei method="savgol" relevant (Fensterlänge / Polynomgrad).

    Rückgabe
    --------
    (dIdV, d2IdV2) : Tuple[np.ndarray, np.ndarray]
    """
    V = np.asarray(V, dtype=float)
    I = np.asarray(I, dtype=float)
    n = len(I)

    if method not in DERIV_METHODS:
        raise ValueError(f"method muss einer von {DERIV_METHODS} sein, erhalten: '{method}'")

    if method == "savgol":
        # Mittlerer Spannungsschritt als delta (SavGol erwartet äquidistante Abtastung;
        # bei leicht ungleichmäßigem Gitter ist der Median-Schritt die beste Näherung).
        dvs = np.diff(V)
        delta = float(np.median(dvs)) if len(dvs) else 1.0
        if delta == 0.0:
            delta = 1.0
        w = _ungerade_fenster(savgol_window, n, savgol_polyorder)
        # SavGol braucht polyorder >= 2 für die 2. Ableitung
        poly = max(savgol_polyorder, 2)
        w = max(w, poly + 1)
        if w % 2 == 0:
            w += 1
        dIdV   = savgol_filter(I, w, poly, deriv=1, delta=delta)
        d2IdV2 = savgol_filter(I, w, poly, deriv=2, delta=delta)
        return dIdV, d2IdV2

    # method == "gradient"
    dIdV   = np.gradient(I, V)
    d2IdV2 = np.gradient(dIdV, V)
    return dIdV, d2IdV2


def differentieller_widerstand(
    dIdV: np.ndarray,
    eps: float = 1e-9,
) -> np.ndarray:
    """
    Differentiellen Widerstand R_diff(V) = dV/dI = (dI/dV)⁻¹ berechnen.

    Punkte mit |dI/dV| < eps (flache Plateaus, Rauschen im Ionen- und
    Elektronensättigungsbereich) würden bei der Division zu ±∞ führen und
    werden sauber auf np.nan maskiert, damit der Plot nicht explodiert.

    Parameter
    ---------
    dIdV : np.ndarray   differentielle Leitfähigkeit (A/V)
    eps  : float        Schwelle unterhalb derer die Leitfähigkeit als 0 gilt (A/V)

    Rückgabe
    --------
    R_diff : np.ndarray   differentieller Widerstand (Ω), np.nan wo instabil
    """
    dIdV = np.asarray(dIdV, dtype=float)
    R = np.full_like(dIdV, np.nan, dtype=float)
    gueltig = np.abs(dIdV) >= eps
    R[gueltig] = 1.0 / dIdV[gueltig]
    return R


def korrigiere_strom(
    V: np.ndarray,
    I: np.ndarray,
    i_offset: float = 0.0,
    r_leak: Optional[float] = None,
    leer_V: Optional[np.ndarray] = None,
    leer_I: Optional[np.ndarray] = None,
) -> np.ndarray:
    """
    Strom-Rohdaten um Offset, Leckwiderstand und/oder Leermessung korrigieren.

        I_korr = I − I_0 − V / R_leck − I_leer(V)

    Parameter
    ---------
    V, I     : np.ndarray   Spannung (V) und gemessener Strom (A)
    i_offset : float        konstanter Stromoffset I_0 (A), der abgezogen wird
    r_leak   : float|None   Leckwiderstand R_leck (Ω); zieht den ohmschen
                            Leckstrom V/R_leck ab. None → keine Korrektur.
    leer_V,
    leer_I   : np.ndarray|None
                            Separat geladene Leermessung („ohne Plasma").
                            Wird auf das V-Gitter der Messung interpoliert und
                            punktweise abgezogen. Beide müssen gesetzt sein.

    Rückgabe
    --------
    I_korr : np.ndarray
    """
    V = np.asarray(V, dtype=float)
    I_korr = np.asarray(I, dtype=float).copy()

    if i_offset:
        I_korr = I_korr - float(i_offset)

    if r_leak is not None and r_leak != 0.0:
        I_korr = I_korr - V / float(r_leak)

    if leer_V is not None and leer_I is not None:
        leer_V = np.asarray(leer_V, dtype=float)
        leer_I = np.asarray(leer_I, dtype=float)
        if len(leer_V) >= 2:
            # Auf das Messgitter interpolieren (Ränder werden gehalten)
            ordnung = np.argsort(leer_V)
            I_leer_interp = np.interp(V, leer_V[ordnung], leer_I[ordnung])
            I_korr = I_korr - I_leer_interp

    return I_korr


def resample_aequidistant(
    V: np.ndarray,
    I: np.ndarray,
    n: Optional[int] = None,
) -> Tuple[np.ndarray, np.ndarray]:
    """
    Kennlinie auf ein gleichmäßiges (äquidistantes) Spannungsgitter interpolieren.

    Nützlich vor SavGol-/Butterworth-Filtern, die eine konstante Abtastrate
    annehmen. V muss monoton steigend sein.

    Parameter
    ---------
    V, I : np.ndarray
    n    : int|None   Zielpunktzahl (Standard: wie Eingang).

    Rückgabe
    --------
    (V_neu, I_neu)
    """
    V = np.asarray(V, dtype=float)
    I = np.asarray(I, dtype=float)
    if n is None:
        n = len(V)
    V_neu = np.linspace(V.min(), V.max(), n)
    I_neu = np.interp(V_neu, V, I)
    return V_neu, I_neu


def _ungerade_fenster(w: int, n: int, polyorder: int) -> int:
    """Fensterlänge auf eine gültige ungerade Zahl ≤ n und > polyorder klemmen."""
    w = int(w)
    w = min(w, n if n % 2 == 1 else n - 1)
    w = max(w, polyorder + 1)
    if w % 2 == 0:
        w += 1
    return w


def linfit_mit_unsicherheit(
    x: np.ndarray,
    y: np.ndarray,
) -> Tuple[np.ndarray, float, float, float, np.ndarray]:
    """
    Linearer Fit y = m·x + b mit R² und Standardfehlern.

    Rückgabe
    --------
    poly          : np.ndarray  [m, b]
    r2            : float        Bestimmtheitsmaß
    steigung_err  : float        Standardfehler der Steigung m
    achse_err     : float        Standardfehler des Achsenabschnitts b
    cov           : np.ndarray   2x2 Kovarianzmatrix (nan wenn nicht bestimmbar)
    """
    x = np.asarray(x, dtype=float)
    y = np.asarray(y, dtype=float)
    n = len(x)

    # Kovarianz nur bestimmbar wenn genug Freiheitsgrade (n > deg + 2)
    cov: np.ndarray
    if n > 3:
        try:
            poly, cov = np.polyfit(x, y, 1, cov=True)
        except Exception:
            poly = np.polyfit(x, y, 1)
            cov = np.full((2, 2), np.nan)
    else:
        poly = np.polyfit(x, y, 1)
        cov = np.full((2, 2), np.nan)

    yhat   = np.polyval(poly, x)
    ss_res = float(np.sum((y - yhat) ** 2))
    ss_tot = float(np.sum((y - np.mean(y)) ** 2))
    r2     = 1.0 - ss_res / ss_tot if ss_tot > 0 else float("nan")

    steigung_err = float(np.sqrt(cov[0, 0])) if np.isfinite(cov[0, 0]) else float("nan")
    achse_err    = float(np.sqrt(cov[1, 1])) if np.isfinite(cov[1, 1]) else float("nan")
    return poly, float(r2), steigung_err, achse_err, cov


def _wert_unsicherheit_bei(poly_x: float, cov: np.ndarray) -> float:
    """
    Standardfehler des linearen Fit-Werts m·x + b an der Stelle x = poly_x,
    aus der Kovarianzmatrix: var = Jᵀ C J mit J = [x, 1].
    """
    if not np.all(np.isfinite(cov)):
        return float("nan")
    J = np.array([poly_x, 1.0])
    var = float(J @ cov @ J)
    return float(np.sqrt(var)) if var >= 0 else float("nan")


# ====================================================================== #
#  Ergebnis-Datenklasse
# ====================================================================== #

@dataclass
class LangmuirResults:
    """
    Behälter für alle extrahierten Plasmaparameter.

    Alle Ströme in Ampere, alle Spannungen in Volt, T_e in eV,
    Widerstände in Ohm.
    """
    V_fl:        float           # Schwebepotential (V)  – wo der Nettostrom = 0 ist
    V_p:         float           # Plasmapotential (V)   – wo dI/dV maximal ist
    T_e:         float           # Elektronentemperatur (eV)
    I_ion_sat:   float           # Ionensättigungsstrom (A, < 0)
    I_e_sat:     float           # Elektronensättigungsstrom (A, > 0)
    poly_ion:    np.ndarray      # Koeffizienten des linearen Ionensättigungs-Fits [Steigung, Achsenabschnitt]
    poly_esat:   Optional[np.ndarray]  # Koeffizienten des Elektronensättigungs-Fits (None wenn < 3 Punkte)
    poly_te:     np.ndarray      # Koeffizienten des ln(I_e)-Fits für T_e-Bestimmung
    ln_Ie:       np.ndarray      # ln(Elektronenstrom) im Übergangsbereich
    V_te_region: np.ndarray      # Spannungspunkte die für den T_e-Fit verwendet wurden

    # ── Erweiterungen (mit Defaults → rückwärtskompatibel) ──────────────────
    V_p_d2:      Optional[float] = None   # Plasmapotential aus Nulldurchgang d²I/dV²
    R_diff_min:  float = float("nan")     # minimaler differentieller Widerstand (Ω)

    # Unsicherheiten / Güte der Fits
    T_e_err:         float = float("nan")  # Standardfehler von T_e (eV)
    te_r2:           float = float("nan")  # R² des ln(I_e)-Fits
    I_ion_sat_err:   float = float("nan")  # Standardfehler von I_ion_sat (A)
    ion_r2:          float = float("nan")  # R² des Ionensättigungs-Fits
    I_e_sat_err:     float = float("nan")  # Standardfehler von I_e_sat (A)
    esat_r2:         float = float("nan")  # R² des Elektronensättigungs-Fits

    # Plausibilitäts-Quercheck
    verhaeltnis_esat_ion: float = float("nan")  # I_e_sat / |I_ion_sat|

    # Tatsächlich verwendeter T_e-Fit-Bereich (V_min, V_max)
    te_fit_bereich: Optional[Tuple[float, float]] = None

    def als_dict(self) -> dict:
        """Gibt die skalaren Ergebnisse als einfaches Dictionary zurück (ohne Arrays)."""
        return {
            "V_fl_V":      self.V_fl,
            "V_p_V":       self.V_p,
            "V_p_d2_V":    self.V_p_d2,
            "T_e_eV":      self.T_e,
            "T_e_err_eV":  self.T_e_err,
            "I_ion_sat_A": self.I_ion_sat,
            "I_e_sat_A":   self.I_e_sat,
            "R_diff_min_Ohm": self.R_diff_min,
        }

    # Alias für Rückwärtskompatibilität
    def as_dict(self) -> dict:
        return self.als_dict()

    def zusammenfassung(self) -> str:
        """Gibt eine lesbare Zusammenfassung der Ergebnisse zurück."""
        vp_d2 = f"{self.V_p_d2:+.3f} V" if self.V_p_d2 is not None else "—"
        rmin  = f"{self.R_diff_min:.1f} Ω" if np.isfinite(self.R_diff_min) else "—"
        te_err = f" ± {self.T_e_err:.3f}" if np.isfinite(self.T_e_err) else ""
        zeilen = [
            "=" * 40,
            "  Langmuir-Sonden Analyseergebnisse",
            "=" * 40,
            f"  Schwebepotential   V_fl   = {self.V_fl:+.3f} V",
            f"  Plasmapotential    V_p    = {self.V_p:+.3f} V",
            f"  V_p (d²I/dV²=0)           = {vp_d2}",
            f"  Elektronentemp.   T_e    =  {self.T_e:.3f}{te_err} eV",
            f"  Ionensättig.-Str. I_ion  =  {self.I_ion_sat * 1e3:.3f} mA",
            f"  Elektronen-Sät.   I_e_sat=  {self.I_e_sat * 1e3:.3f} mA",
            f"  R_diff (Minimum)          =  {rmin}",
            f"  I_e_sat/|I_ion_sat|       =  {self.verhaeltnis_esat_ion:.1f}",
            "=" * 40,
        ]
        return "\n".join(zeilen)

    # Alias für Rückwärtskompatibilität (GUI ruft summary() auf)
    def summary(self) -> str:
        return self.zusammenfassung()


# ====================================================================== #
#  Haupt-Analyseklasse
# ====================================================================== #

class LangmuirAnalyzer:
    """
    Schritt-für-Schritt Physikanalyse einer planaren Langmuirsonden-I(V)-Kennlinie.

    Parameter
    ---------
    V : array-like
        Spannungsarray (V), monoton steigend.
    I : array-like
        Gemessenes Stromarray (A), gleiche Länge wie V.
    savgol_window : int
        Filterfensterlänge (wird von allen Filtermethoden verwendet).
        **Faustregel:** savgol_window × dV ≤ T_e (in eV).
        Standard 21 ist gut für 1000-Punkte-Sweeps über 100 V (dV = 0,1 V/Punkt).
    savgol_polyorder : int
        Polynomgrad für den Savitzky-Golay-Filter. Standard 3.
    ion_fit_range : (float, float) | None
        Spannungsbereich (V_min, V_max) für den Ionensättigungsfit.
        None (Standard) = **automatisch**: untere ~40 % des Spannungsbereichs
        unterhalb V_fl (tief im Ionenast), passt sich dem jeweiligen Sweep an.
        Ein explizites Tupel wird auf den tatsächlichen Sweep-Bereich begrenzt.
    filter_method : str
        Eine der Methoden aus FILTER_METHODS (Standard: "savgol").
    te_fit_range : (float, float) | None
        Manueller Spannungsbereich für den T_e-Fit. None → automatisch [V_fl, V_p].
        Nützlich um Knie-Abrundung und Serienwiderstands-Plateaus auszuschließen.
    deriv_method : str
        "gradient" oder "savgol" (siehe berechne_ableitungen()).
    noise_floor : float
        Minimaler Elektronenstrom (A) der im ln(I_e)-Fit berücksichtigt wird.
        Standard 10 fA (SMU-Grenze); bei Keithley-DMM-Messungen höher setzen (~1–10 nA).
    i_offset, r_leak, leer_V, leer_I :
        Parameter der Strom-Korrektur (siehe korrigiere_strom()).
    resample : bool
        Wenn True (und gefiltert wird), werden die Daten vor dem Filtern auf
        ein äquidistantes V-Gitter interpoliert.
    """

    # Stromauflösung des B2910BL (10 fA) – Standard-Rauschgrenze für ln(I_e).
    RAUSCHGRENZE: float = 10e-15  # A = 10 fA (theoretische SMU-Grenze)
    CURR_NOISE_FLOOR: float = 10e-15  # Alias für Rückwärtskompatibilität

    def __init__(
        self,
        V: np.ndarray,
        I: np.ndarray,
        savgol_window:    int   = 21,
        savgol_polyorder: int   = 3,
        ion_fit_range:    Optional[Tuple[float, float]] = None,
        filter_method:    str   = "savgol",
        te_fit_range:     Optional[Tuple[float, float]] = None,
        deriv_method:     str   = "gradient",
        noise_floor:      Optional[float] = None,
        i_offset:         float = 0.0,
        r_leak:           Optional[float] = None,
        leer_V:           Optional[np.ndarray] = None,
        leer_I:           Optional[np.ndarray] = None,
        resample:         bool  = False,
    ) -> None:
        V_roh = np.asarray(V, dtype=float)
        I_roh = np.asarray(I, dtype=float)

        # Array-Dimensionen prüfen
        if V_roh.shape != I_roh.shape:
            raise ValueError(
                f"V und I müssen dieselbe Form haben: {V_roh.shape} vs {I_roh.shape}"
            )
        if len(V_roh) < 10:
            raise ValueError("Zu wenige Datenpunkte – mindestens 10 für die Analyse benötigt.")

        # Filter- und Ableitungsmethode validieren
        if filter_method not in FILTER_METHODS:
            raise ValueError(
                f"filter_method muss einer von {FILTER_METHODS} sein, erhalten: '{filter_method}'"
            )
        if deriv_method not in DERIV_METHODS:
            raise ValueError(
                f"deriv_method muss einer von {DERIV_METHODS} sein, erhalten: '{deriv_method}'"
            )

        # Originaldaten für Referenz behalten
        self.V_roh = V_roh
        self.I_roh = I_roh

        # ── Schritt 0: Strom-Korrektur ───────────────────────────────────────
        I_korr = korrigiere_strom(
            V_roh, I_roh,
            i_offset=i_offset, r_leak=r_leak,
            leer_V=leer_V, leer_I=leer_I,
        )

        # ── Schritt 0b: optionales Resampling (nur wenn gefiltert wird) ──────
        V_arb, I_arb = V_roh, I_korr
        if resample and filter_method != "none":
            V_arb, I_arb = resample_aequidistant(V_roh, I_korr)

        self.V = V_arb
        self.I = I_arb

        self.savgol_window    = savgol_window
        self.savgol_polyorder = savgol_polyorder
        self.ion_fit_range    = ion_fit_range
        self.filter_method    = filter_method
        self.te_fit_range     = te_fit_range
        self.deriv_method     = deriv_method
        self.noise_floor      = float(noise_floor) if noise_floor is not None else self.RAUSCHGRENZE
        self.resample         = resample

        # Interne Arbeitsarrays – werden schrittweise in analyze() befüllt
        self.I_smooth:   Optional[np.ndarray] = None
        self.dIdV:       Optional[np.ndarray] = None
        self.d2IdV2:     Optional[np.ndarray] = None
        self.R_diff:     Optional[np.ndarray] = None
        self.I_electron: Optional[np.ndarray] = None

    # ================================================================== #
    #  Öffentliche Schnittstelle
    # ================================================================== #

    def analyze(self) -> LangmuirResults:
        """
        Die vollständige Analyse-Pipeline ausführen und ein LangmuirResults zurückgeben.

        Ausnahmen
        ---------
        AnalysisError
            Falls ein physikalisch sinnvolles Ergebnis nicht extrahiert werden kann.
        """
        # Schritt 1 – Glättung
        self.I_smooth = self._glaetten()

        # Schritt 2 – Schwebepotential
        V_fl = self._schwebepotential_finden(self.I_smooth)

        # Schritt 3 – Ableitungen und differentieller Widerstand
        self.dIdV, self.d2IdV2 = berechne_ableitungen(
            self.V, self.I_smooth,
            method=self.deriv_method,
            savgol_window=self.savgol_window,
            savgol_polyorder=self.savgol_polyorder,
        )
        self.R_diff = differentieller_widerstand(self.dIdV)

        # Schritt 4 – Plasmapotential (zwei Methoden)
        V_p    = self._plasmapotential_finden(self.dIdV, V_fl)
        V_p_d2 = self._plasmapotential_aus_d2(self.d2IdV2, V_fl, V_p)

        # R_diff-Minimum im physikalisch relevanten Bereich (V ≥ V_fl)
        R_diff_min = self._r_diff_minimum(V_fl)

        # Schritt 5 – Ionensättigungsstrom
        poly_ion, I_ion_sat, ion_r2, I_ion_err = self._ionensaettigung_fitten(
            self.I_smooth, V_fl)

        # Schritt 6 – Elektronentemperatur
        self.I_electron = self.I_smooth - np.polyval(poly_ion, self.V)
        (poly_te, T_e, T_e_err, te_r2, ln_Ie, V_te,
         te_bereich) = self._elektronentemperatur_fitten(self.I_electron, V_fl, V_p)

        # Schritt 7 – Elektronensättigungsstrom
        poly_esat, I_e_sat, esat_r2, I_e_err = self._elektronensaettigung_fitten(
            self.I_smooth, V_p)

        # Plausibilitäts-Quercheck
        verhaeltnis = (I_e_sat / abs(I_ion_sat)) if I_ion_sat != 0 else float("nan")

        return LangmuirResults(
            V_fl=V_fl,
            V_p=V_p,
            T_e=T_e,
            I_ion_sat=I_ion_sat,
            I_e_sat=I_e_sat,
            poly_ion=poly_ion,
            poly_esat=poly_esat,
            poly_te=poly_te,
            ln_Ie=ln_Ie,
            V_te_region=V_te,
            V_p_d2=V_p_d2,
            R_diff_min=R_diff_min,
            T_e_err=T_e_err,
            te_r2=te_r2,
            I_ion_sat_err=I_ion_err,
            ion_r2=ion_r2,
            I_e_sat_err=I_e_err,
            esat_r2=esat_r2,
            verhaeltnis_esat_ion=verhaeltnis,
            te_fit_bereich=te_bereich,
        )

    # ================================================================== #
    #  Pipeline-Schritte – private Methoden
    # ================================================================== #

    def _glaetten(self) -> np.ndarray:
        """Schritt 1 – Ausgewählten Filter auf den Strom-Array anwenden."""
        n  = len(self.I)
        w  = self.savgol_window
        dV = (self.V[-1] - self.V[0]) / max(n - 1, 1)

        if dV == 0.0:
            raise AnalysisError(
                f"Alle Spannungswerte sind identisch (V = {self.V[0]:.4g} V). "
                "Keine Analyse möglich — bitte Sweep-Daten prüfen."
            )

        if self.filter_method == "none":
            return self.I.copy()

        w = _ungerade_fenster(w, n, self.savgol_polyorder)

        if w * abs(dV) > 5.0 and self.filter_method not in ("none", "butterworth"):
            warnings.warn(
                f"Filterfenster w={w} × dV={dV:.3f} V = {w * abs(dV):.1f} V erscheint "
                "zu breit für typische T_e-Werte (2–5 eV). "
                "V_p kann systematisch verschoben sein. Fenster auf ≤ 31 reduzieren.",
                stacklevel=3,
            )

        if self.filter_method == "savgol":
            return savgol_filter(self.I, w, self.savgol_polyorder)

        if self.filter_method == "gaussian":
            sigma = max(w / 6.0, 1.0)
            return gaussian_filter1d(self.I, sigma=sigma, mode="reflect")

        if self.filter_method == "moving":
            return uniform_filter1d(self.I, size=w, mode="nearest")

        if self.filter_method == "median":
            return median_filter(self.I, size=w, mode="reflect")

        if self.filter_method == "butterworth":
            fc = float(np.clip(2.0 / w, 1e-4, 0.99))
            b, a = butter(4, fc, btype="low")
            return filtfilt(b, a, self.I)

        if self.filter_method == "spike_savgol":
            I_ohne_spikes = median_filter(self.I, size=min(7, w), mode="reflect")
            return savgol_filter(I_ohne_spikes, w, self.savgol_polyorder)

        return savgol_filter(self.I, w, self.savgol_polyorder)  # Fallback

    def _schwebepotential_finden(self, I_s: np.ndarray) -> float:
        """Schritt 2 – Schwebepotential: Spannung bei der der Nettostrom I = 0 ist."""
        vorzeichen = np.sign(I_s)
        durchgaenge = np.where(np.diff(vorzeichen) != 0)[0]

        if len(durchgaenge) == 0:
            raise AnalysisError(
                "Kein Nulldurchgang in I(V) gefunden. "
                "Sweep-Bereich erweitern, so dass Ionensättigung UND "
                "Elektronensättigung erfasst werden."
            )

        v_mitte = 0.5 * (self.V[0] + self.V[-1])
        idx = durchgaenge[np.argmin(np.abs(self.V[durchgaenge] - v_mitte))]

        dI = I_s[idx + 1] - I_s[idx]
        dV = self.V[idx + 1] - self.V[idx]
        if abs(dI) < 1e-15:
            V_fl = float(self.V[idx])
        else:
            V_fl = float(self.V[idx] - I_s[idx] * (dV / dI))
        return V_fl

    def _plasmapotential_finden(self, dIdV: np.ndarray, V_fl: float) -> float:
        """Schritt 4a – Plasmapotential über das Maximum von dI/dV (= Minimum R_diff)."""
        maske = self.V >= V_fl
        if maske.sum() < 3:
            warnings.warn(
                "V_fl liegt nahe an der Sweep-Grenze; V_p-Suche verwendet den gesamten Bereich.",
                stacklevel=3,
            )
            maske = np.ones(len(self.V), dtype=bool)

        if maske.sum() == 0:
            raise AnalysisError(
                "Keine Spannungspunkte ≥ V_fl für die V_p-Suche verfügbar."
            )
        lokaler_peak_idx = int(np.argmax(dIdV[maske]))
        globaler_idx     = np.where(maske)[0][lokaler_peak_idx]
        return float(self.V[globaler_idx])

    def _plasmapotential_aus_d2(
        self, d2IdV2: np.ndarray, V_fl: float, V_p_hinweis: float
    ) -> Optional[float]:
        """
        Schritt 4b – Plasmapotential über den Nulldurchgang von d²I/dV².

        Das Maximum von dI/dV entspricht dem Wendepunkt der Kennlinie, also
        dem Nulldurchgang der 2. Ableitung (von + nach −). Dieser liefert ein
        unabhängiges V_p, das mit der dI/dV-Maximum-Methode verglichen werden kann.

        Rückgabe
        --------
        V_p aus d²I/dV²=0, oder None wenn kein geeigneter Durchgang gefunden wird.
        """
        maske = self.V >= V_fl
        if maske.sum() < 3:
            return None

        V_m   = self.V[maske]
        d2_m  = d2IdV2[maske]

        # Nulldurchgänge von + nach − suchen (Maximum von dI/dV)
        vorz = np.sign(d2_m)
        wechsel = np.where(np.diff(vorz) < 0)[0]   # + → −
        if len(wechsel) == 0:
            # Als Rückfall: beliebiger Vorzeichenwechsel
            wechsel = np.where(np.diff(vorz) != 0)[0]
        if len(wechsel) == 0:
            return None

        # Den Durchgang wählen, der dem dI/dV-Maximum am nächsten liegt
        V_wechsel = V_m[wechsel]
        idx_lokal = wechsel[int(np.argmin(np.abs(V_wechsel - V_p_hinweis)))]

        # Lineare Interpolation des Nulldurchgangs
        d2_0 = d2_m[idx_lokal]
        d2_1 = d2_m[idx_lokal + 1]
        v0   = V_m[idx_lokal]
        v1   = V_m[idx_lokal + 1]
        if d2_1 == d2_0:
            return float(v0)
        V_p_d2 = v0 - d2_0 * (v1 - v0) / (d2_1 - d2_0)
        return float(V_p_d2)

    def _r_diff_minimum(self, V_fl: float) -> float:
        """Minimalen (positiven) differentiellen Widerstand im Bereich V ≥ V_fl bestimmen."""
        if self.R_diff is None:
            return float("nan")
        maske = (self.V >= V_fl) & np.isfinite(self.R_diff) & (self.R_diff > 0)
        if maske.sum() == 0:
            return float("nan")
        return float(np.nanmin(self.R_diff[maske]))

    def _ionensaettigung_fitten(
        self, I_s: np.ndarray, V_fl: float
    ) -> Tuple[np.ndarray, float, float, float]:
        """Schritt 5 – Ionensättigungsstrom über linearen Fit (mit R² und Fehler)."""
        if self.ion_fit_range is None:
            # Auto: untere ~40 % des Bereichs unter V_fl (tief im Ionenast,
            # ohne den Elektronen-Einsatz nahe V_fl mitzufitten). Passt sich dem Sweep an.
            spanne = V_fl - self.V.min()
            v_min  = self.V.min()
            v_max  = min(self.V.min() + 0.4 * spanne, V_fl - 2.0)
        else:
            v_min, v_max = self.ion_fit_range
            v_min = max(v_min, self.V.min())
            v_max = min(v_max, V_fl - 2.0, self.V.max())
        if v_max <= v_min:
            v_max = self.V.min() + 0.2 * (self.V.max() - self.V.min())

        if (v_max - v_min) < 5.0:
            warnings.warn(
                f"Ionensättigungs-Fit-Bereich sehr klein: {v_max - v_min:.1f} V "
                f"(von {v_min:.1f} bis {v_max:.1f} V). "
                "Sweep-Bereich ggf. zu eng oder ion_fit_range anpassen. "
                "Ionensättigungsstrom könnte ungenau sein.",
                stacklevel=3,
            )

        maske = (self.V >= v_min) & (self.V <= v_max)
        if maske.sum() < 3:
            maske = np.zeros(len(self.V), dtype=bool)
            maske[: min(10, len(self.V))] = True

        poly_ion, r2, _m_err, _b_err, cov = linfit_mit_unsicherheit(
            self.V[maske], I_s[maske])
        I_ion_bei_Vfl = float(np.polyval(poly_ion, V_fl))
        I_ion_err     = _wert_unsicherheit_bei(V_fl, cov)
        return poly_ion, I_ion_bei_Vfl, r2, I_ion_err

    def _elektronentemperatur_fitten(
        self,
        I_electron: np.ndarray,
        V_fl: float,
        V_p: float,
    ) -> Tuple[np.ndarray, float, float, float, np.ndarray, np.ndarray, Tuple[float, float]]:
        """
        Schritt 6 – Elektronentemperatur aus der Steigung von ln(I_e).

        Im Maxwell'schen Übergangsbereich:
            ln(I_e) = V / T_e + const  ⟹  T_e = 1 / Steigung

        Der Fit-Bereich ist entweder manuell (te_fit_range) oder automatisch [V_fl, V_p].
        """
        # Fit-Grenzen bestimmen
        if self.te_fit_range is not None:
            te_min, te_max = self.te_fit_range
            # auf sinnvolle Grenzen klemmen
            te_min = max(te_min, self.V.min())
            te_max = min(te_max, self.V.max())
        else:
            te_min, te_max = V_fl, V_p

        if te_max <= te_min:
            raise AnalysisError(
                f"Ungültiger T_e-Fit-Bereich [{te_min:.2f}, {te_max:.2f}] V "
                "(obere Grenze ≤ untere Grenze)."
            )

        maske = (
            (self.V >= te_min) &
            (self.V <= te_max) &
            (I_electron > self.noise_floor)
        )

        if maske.sum() < 4:
            raise AnalysisError(
                f"Nur {int(maske.sum())} verwendbare Punkte im T_e-Fit-Bereich "
                f"[{te_min:.2f}, {te_max:.2f}] V. "
                "Mögliche Ursachen: V_fl ≈ V_p (schmaler Übergang), falscher "
                "Ionenfit-Bereich, zu hohe Rauschgrenze oder unzureichende Bias-Abdeckung."
            )

        ln_Ie     = np.log(I_electron[maske])
        V_bereich = self.V[maske]
        poly_te, te_r2, steigung_err, _b_err, _cov = linfit_mit_unsicherheit(
            V_bereich, ln_Ie)
        steigung = poly_te[0]

        if steigung <= 0.0:
            raise AnalysisError(
                f"Nicht-physikalische T_e-Steigung {steigung:.4g} V⁻¹ (muss > 0 sein). "
                "Prüfen ob der Ionenfit-Bereich im reinen Ionensättigungsplateau liegt "
                "und nicht den Übergangsbereich einschließt."
            )

        T_e = 1.0 / steigung
        # Fehlerfortpflanzung: T_e = 1/s  ⟹  dT_e = ds / s²
        T_e_err = steigung_err / (steigung ** 2) if np.isfinite(steigung_err) else float("nan")
        return (poly_te, float(T_e), float(T_e_err), float(te_r2),
                ln_Ie, V_bereich, (float(te_min), float(te_max)))

    def _elektronensaettigung_fitten(
        self, I_s: np.ndarray, V_p: float
    ) -> Tuple[Optional[np.ndarray], float, float, float]:
        """Schritt 7 – Elektronensättigungsstrom mit Scheidenexpansions-Korrektur."""
        maske = self.V > V_p
        if maske.sum() < 3:
            warnings.warn(
                "Weniger als 3 Datenpunkte oberhalb von V_p; I_e_sat wird als I(V_p) genommen.",
                stacklevel=3,
            )
            idx_vp = int(np.argmin(np.abs(self.V - V_p)))
            return None, float(I_s[idx_vp]), float("nan"), float("nan")

        poly_esat, r2, _m_err, _b_err, cov = linfit_mit_unsicherheit(
            self.V[maske], I_s[maske])
        I_e_sat   = float(np.polyval(poly_esat, V_p))
        I_e_err   = _wert_unsicherheit_bei(V_p, cov)
        return poly_esat, I_e_sat, r2, I_e_err


# ====================================================================== #
#  Plasmadichte nach Bohm-Kriterium
# ====================================================================== #

_U_KG = 1.66054e-27   # atomare Masseneinheit in kg
_E    = 1.60218e-19   # Elementarladung in C

# Ionenmassen typischer Arbeitsgase in kg
IONENMASSEN: dict[str, float] = {
    "Argon":        39.948 * _U_KG,
    "Helium":        4.003 * _U_KG,
    "Neon":         20.180 * _U_KG,
    "Stickstoff":   28.014 * _U_KG,   # N₂ (Molekül)
    "Wasserstoff":   2.016 * _U_KG,   # H₂ (Molekül)
    "Sauerstoff":   32.000 * _U_KG,   # O₂ (Molekül)
    "Krypton":      83.798 * _U_KG,
    "Xenon":       131.293 * _U_KG,
}


@dataclass
class PlasmadichteErgebnis:
    """Ergebnis der Plasmadichte-Berechnung nach Bohm-Kriterium."""
    n_e_m3:    float   # Plasmadichte in m⁻³
    n_e_cm3:   float   # Plasmadichte in cm⁻³
    v_bohm:    float   # Bohm-Geschwindigkeit in m/s
    I_ion_sat: float   # verwendeter Ionensättigungsstrom (A, negativ)
    T_e_eV:    float   # verwendete Elektronentemperatur (eV)
    A_m2:      float   # verwendete Sondenoberfläche (m²)
    m_i_kg:    float   # verwendete Ionenmasse (kg)
    gas:       str     # Gasbezeichnung
    n_e_err_m3:    float = float("nan")   # Unsicherheit von n_e (m⁻³)
    n_e_aus_esat_m3: float = float("nan") # Vergleichsdichte aus I_e_sat (m⁻³)

    def zusammenfassung(self) -> str:
        zeilen = [
            f"n_e  = {self.n_e_m3:.4e} m⁻³",
        ]
        if np.isfinite(self.n_e_err_m3):
            zeilen.append(f"       ± {self.n_e_err_m3:.2e} m⁻³")
        zeilen += [
            f"n_e  = {self.n_e_cm3:.4e} cm⁻³",
            f"v_Bohm = {self.v_bohm:.0f} m/s",
        ]
        if np.isfinite(self.n_e_aus_esat_m3):
            zeilen.append(f"n_e(I_e_sat) = {self.n_e_aus_esat_m3:.4e} m⁻³  (Quercheck)")
        zeilen += [
            f"Gas:   {self.gas}",
            f"T_e:   {self.T_e_eV:.2f} eV",
            f"I_ion: {self.I_ion_sat * 1e3:.4g} mA",
            f"A:     {self.A_m2 * 1e6:.4g} mm²",
        ]
        return "\n".join(zeilen)


def berechne_plasmadichte(
    results:   "LangmuirResults",
    A_mm2:     float,
    gas:       str   = "Argon",
    m_i_amu:   float | None = None,
) -> PlasmadichteErgebnis:
    """
    Plasmadichte nach Bohm-Kriterium berechnen.

    n_e = |I_ion_sat| / (0.61 · e · A · v_Bohm),   v_Bohm = sqrt(e · T_e_eV / m_i)

    Zusätzlich wird – falls Unsicherheiten vorliegen – der Fehler von n_e über
    Fehlerfortpflanzung bestimmt und eine Vergleichsdichte aus I_e_sat berechnet:
        n_e(I_e_sat) = I_e_sat / (0.25 · e · A · v_e_mittel),
        v_e_mittel   = sqrt(8 · e · T_e / (π · m_e))

    Parameter
    ----------
    results  : LangmuirResults  Analyseergebnis (braucht T_e und I_ion_sat)
    A_mm2    : float             Sondenoberfläche in mm²
    gas      : str               Gasbezeichnung (Schlüssel in IONENMASSEN)
    m_i_amu  : float | None      Manuelle Ionenmasse in amu (überschreibt gas)
    """
    if A_mm2 <= 0:
        raise ValueError(f"Sondenoberfläche muss > 0 mm² sein, erhalten: {A_mm2}")
    if results.T_e <= 0:
        raise ValueError(f"Elektronentemperatur muss > 0 eV sein, erhalten: {results.T_e}")

    A_m2 = A_mm2 * 1e-6

    if m_i_amu is not None:
        m_i = m_i_amu * _U_KG
        gas_name = f"Manuell ({m_i_amu:.3g} amu)"
    else:
        if gas not in IONENMASSEN:
            raise ValueError(
                f"Unbekanntes Gas '{gas}'. Verfügbar: {list(IONENMASSEN.keys())}"
            )
        m_i = IONENMASSEN[gas]
        gas_name = gas

    v_bohm = np.sqrt(_E * results.T_e / m_i)
    n_e    = abs(results.I_ion_sat) / (0.61 * _E * A_m2 * v_bohm)

    # Fehlerfortpflanzung: n_e ∝ |I_ion_sat| · T_e^(−1/2)
    #   (Δn/n)² = (ΔI/I)² + (½ ΔT_e/T_e)²
    n_e_err = float("nan")
    if np.isfinite(results.I_ion_sat_err) and results.I_ion_sat != 0:
        rel_I  = abs(results.I_ion_sat_err / results.I_ion_sat)
        rel_Te = abs(results.T_e_err / results.T_e) if np.isfinite(results.T_e_err) else 0.0
        rel    = np.sqrt(rel_I ** 2 + (0.5 * rel_Te) ** 2)
        n_e_err = float(n_e * rel)

    # Vergleichsdichte aus dem Elektronensättigungsstrom
    _M_E = 9.10938e-31  # Elektronenmasse (kg)
    n_e_esat = float("nan")
    if np.isfinite(results.I_e_sat) and results.I_e_sat > 0:
        v_e_mittel = np.sqrt(8.0 * _E * results.T_e / (np.pi * _M_E))
        n_e_esat   = float(results.I_e_sat / (0.25 * _E * A_m2 * v_e_mittel))

    return PlasmadichteErgebnis(
        n_e_m3    = float(n_e),
        n_e_cm3   = float(n_e * 1e-6),
        v_bohm    = float(v_bohm),
        I_ion_sat = results.I_ion_sat,
        T_e_eV    = results.T_e,
        A_m2      = A_m2,
        m_i_kg    = m_i,
        gas       = gas_name,
        n_e_err_m3     = n_e_err,
        n_e_aus_esat_m3 = n_e_esat,
    )


# ====================================================================== #
#  Plausibilitätsprüfung
# ====================================================================== #

def plausibilitaet_pruefen(res: "LangmuirResults") -> list[str]:
    """
    Physikalische Plausibilitätsprüfung eines Analyseergebnisses.

    Gibt eine Liste von Warntexten zurück (leer = unauffällig). Diese Funktion
    **korrigiert nichts** und verändert die Physik nicht — sie macht nur sichtbar,
    wenn das Ergebnis Anzeichen gebrochener Annahmen trägt, damit der Mensch
    entscheiden kann. Hintergrund: Fits können einen hohen R² liefern und trotzdem
    physikalisch falsch sein (z. B. wenn V_p auf einem steilen Einschalt-Peak von
    dI/dV sitzt statt am wahren Plasmapotential).

    Die Schwellen sind bewusst konservativ und als grobe Richtwerte gedacht:
      • I_ion_sat ≥ 0        → keine echte Ionensättigung erfasst (unphysikalisch)
      • R²(ln I_e) < 0.9     → T_e-Fit unsicher (nicht-Maxwellsch / Störung / Bereich)
      • V_p − V_fl < 1 V     → sehr schmaler Übergang → T_e evtl. unterschätzt
      • T_e < 0.3 oder > 15 eV → außerhalb typischer Laborwerte
      • |V_p(dIdV) − V_p(d²)| groß → V_p-Bestimmung uneindeutig
    """
    hinweise: list[str] = []

    if res.I_ion_sat >= 0:
        hinweise.append(
            f"I_ion_sat ist nicht negativ ({res.I_ion_sat * 1e3:.3g} mA) — es wurde "
            "keine echte Ionensättigung erfasst; eine daraus bestimmte Plasmadichte "
            "n_e ist unzuverlässig."
        )

    if np.isfinite(res.te_r2) and res.te_r2 < 0.9:
        hinweise.append(
            f"ln(I_e)-Fit R² = {res.te_r2:.3f} < 0.9 — T_e unsicher "
            "(möglich: nicht-Maxwellsche Verteilung, RF-Störung oder ungünstiger Fit-Bereich)."
        )

    fenster = res.V_p - res.V_fl
    if fenster < 1.0:
        hinweise.append(
            f"Übergangsbereich V_p − V_fl = {fenster:.2f} V ist sehr schmal — T_e "
            "wird dadurch leicht unterschätzt (V_p liegt womöglich auf einem steilen "
            "Einschalt-Peak von dI/dV, nicht am wahren Plasmapotential)."
        )

    if res.T_e < 0.3:
        hinweise.append(
            f"T_e = {res.T_e:.2f} eV ist ungewöhnlich niedrig (< 0.3 eV) — physikalische "
            "Plausibilität prüfen (häufig Folge eines zu schmalen Übergangsbereichs)."
        )
    elif res.T_e > 15.0:
        hinweise.append(
            f"T_e = {res.T_e:.2f} eV ist ungewöhnlich hoch (> 15 eV) — meist ein Zeichen "
            "für verrauschte oder gestörte Daten."
        )

    if res.V_p_d2 is not None:
        diff = abs(res.V_p - res.V_p_d2)
        if diff > max(1.0, 0.5 * max(fenster, 0.0)):
            hinweise.append(
                f"V_p aus max(dI/dV) = {res.V_p:.2f} V und aus d²I/dV² = 0 = "
                f"{res.V_p_d2:.2f} V weichen um {diff:.2f} V ab — V_p-Bestimmung uneindeutig."
            )

    return hinweise

