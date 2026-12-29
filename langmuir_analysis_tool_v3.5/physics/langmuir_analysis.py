"""
Physikalische Auswertungs-Engine für die Langmuirsonde
=======================================================
Standard-Einzel-Langmuirsonden-Analyse für eine planare Sonde (einfache Sonde
oder Guardring) im dünnen-Schicht-(Bohm-)Regime. Reine Hin-Sweeps (ΔV > 0).

Grundprinzip (robust gegen reale Messungen):
  • Ableitungen dI/dV, d²I/dV² werden per Savitzky-Golay DIREKT auf den Rohdaten
    berechnet (deriv=1/2), NICHT auf einem vorgeglätteten I(V). Vorglätten erzeugt
    am Übergang einen Unterschwinger und verschiebt V_fl.
  • V_fl, Ionensättigungs-Fit und T_e-Fit laufen ebenfalls auf den Rohdaten.
  • Spannungsadaptives Fenster: Fensterbreite in Volt (Default 0.40 V), intern auf
    die Schrittweite dV = median(|diff(V)|) umgerechnet.

Pipeline:
  0.  Strom-Korrektur (Offset / Leckwiderstand / Leermessung) — optional
  0b. Leermessungs-Detektor (kein Plasma → Fits überspringen, Kennwerte ausgeben)
  1.  Ableitungen dI/dV, d²I/dV² (SavGol auf Rohdaten)
  2.  Plasmapotential V_p = argmax(dI/dV); zusätzlich V_p(d²I/dV²=0); Rand-Check
  3.  Ionensättigung: Existenzprüfung + linearer Fit / Mittelwert / keiner
  4.  Schwebepotential V_fl (robust: 0 / 1 / Cluster / Rauschen)
  5.  Elektronentemperatur T_e aus ln(I_e)-Steigung, Fit auf 5–65 % des Übergangs
  6.  Elektronensättigung I_e_sat (lokaler Fit nach dem Knie, auf V_p extrapoliert)
  7.  Differentieller Widerstand R_diff und Unsicherheits-Kennwerte

Alle problematischen Fälle führen zu Flags (siehe LangmuirResults.flags) und
NaN-Werten statt zu Abbrüchen.

Physikalischer Hintergrund:
  Im Übergangsbereich (V_fl ≤ V ≤ V_p): I_e(V) = I_e_sat · exp((V − V_p)/T_e),
  ln(I_e) ist linear in V mit Steigung 1/T_e.

Literatur:
  Lieberman & Lichtenberg, "Principles of Plasma Discharges", 2nd ed., §2.3
  Merlino, Am. J. Phys. 75, 1078 (2007)
"""

from __future__ import annotations

import warnings
import numpy as np
from scipy.signal import savgol_filter, butter, filtfilt  # type: ignore
from scipy.ndimage import gaussian_filter1d, median_filter, uniform_filter1d  # type: ignore
from dataclasses import dataclass, field
from typing import Optional, Tuple, List

# Gültige Filterbezeichnungen (nur für die Darstellung von I_smooth) – GUI importiert dies
FILTER_METHODS = ("none", "savgol", "gaussian", "moving", "median", "butterworth", "spike_savgol")

# Verfügbare Methoden zur Berechnung der Ableitungen
DERIV_METHODS = ("savgol", "gradient")

# Standard-Fensterbreite des SavGol-Fensters in Volt (spannungsadaptiv)
WIN_VOLT_DEFAULT = 0.40


# ====================================================================== #
#  Ausnahme-Klasse
# ====================================================================== #

class AnalysisError(RuntimeError):
    """Wird nur noch bei grundsätzlich unmöglichen Eingaben ausgelöst
    (z. B. <10 Punkte, identische Spannungen). Reale Messprobleme erzeugen Flags."""


# ====================================================================== #
#  Einheiten-Formatierung (von GUI und Plotter genutzt)
# ====================================================================== #

def formatiere_strom(I_A: float, komma: bool = True) -> str:
    """Strom konsistent formatieren: |I| < 0.1 mA in µA, sonst in mA."""
    if I_A is None or not np.isfinite(I_A):
        return "—"
    if abs(I_A) < 0.1e-3:
        s = f"{I_A * 1e6:.2f} µA"
    else:
        s = f"{I_A * 1e3:.3f} mA"
    return s.replace(".", ",") if komma else s


def formatiere_widerstand(R_ohm: float, komma: bool = True) -> str:
    """Widerstand konsistent formatieren: < 1 kΩ in Ω, sonst in kΩ."""
    if R_ohm is None or not np.isfinite(R_ohm):
        return "—"
    if abs(R_ohm) < 1000.0:
        s = f"{R_ohm:.1f} Ω"
    else:
        s = f"{R_ohm / 1000.0:.3f} kΩ"
    return s.replace(".", ",") if komma else s


def formatiere_spannung(V: float, komma: bool = True) -> str:
    if V is None or not np.isfinite(V):
        return "—"
    s = f"{V:+.3f} V"
    return s.replace(".", ",") if komma else s


# ====================================================================== #
#  Freie Hilfsfunktionen
# ====================================================================== #

def berechne_ableitungen(
    V: np.ndarray,
    I: np.ndarray,
    method: str = "savgol",
    savgol_window: int = 21,
    savgol_polyorder: int = 3,
) -> Tuple[np.ndarray, np.ndarray]:
    """
    1. und 2. Ableitung dI/dV und d²I/dV² DIREKT aus den (Roh-)Daten.

    method="savgol": analytische Ableitung über Savitzky-Golay (deriv=1/2,
    delta=median(diff V)). Rauschärmer, keine Doppelglättung.
    method="gradient": zentrale Differenzen (np.gradient), rauschverstärkend.
    """
    V = np.asarray(V, dtype=float)
    I = np.asarray(I, dtype=float)
    n = len(I)
    if method not in DERIV_METHODS:
        raise ValueError(f"method muss einer von {DERIV_METHODS} sein, erhalten: '{method}'")

    if method == "savgol":
        dvs = np.abs(np.diff(V))
        delta = float(np.median(dvs)) if len(dvs) else 1.0
        if delta <= 0.0:
            delta = 1.0
        poly = max(savgol_polyorder, 2)
        w = _ungerade_fenster(savgol_window, n, poly)
        dIdV   = savgol_filter(I, w, poly, deriv=1, delta=delta)
        d2IdV2 = savgol_filter(I, w, poly, deriv=2, delta=delta)
        return dIdV, d2IdV2

    dIdV   = np.gradient(I, V)
    d2IdV2 = np.gradient(dIdV, V)
    return dIdV, d2IdV2


def differentieller_widerstand(dIdV: np.ndarray, schwelle: float = 1e-9) -> np.ndarray:
    """
    R_diff(V) = 1/(dI/dV). Punkte mit dI/dV <= schwelle (Polstellen, Rauschen,
    negative Werte) werden auf NaN maskiert, damit der Plot nicht explodiert.
    """
    dIdV = np.asarray(dIdV, dtype=float)
    R = np.full_like(dIdV, np.nan, dtype=float)
    gueltig = dIdV > max(0.0, schwelle)
    R[gueltig] = 1.0 / dIdV[gueltig]
    return R


def korrigiere_strom(
    V: np.ndarray, I: np.ndarray,
    i_offset: float = 0.0, r_leak: Optional[float] = None,
    leer_V: Optional[np.ndarray] = None, leer_I: Optional[np.ndarray] = None,
) -> np.ndarray:
    """I_korr = I − I_0 − V/R_leck − I_leer(V)."""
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
            ordnung = np.argsort(leer_V)
            I_korr = I_korr - np.interp(V, leer_V[ordnung], leer_I[ordnung])
    return I_korr


def resample_aequidistant(V, I, n: Optional[int] = None):
    """Kennlinie auf gleichmäßiges V-Gitter interpolieren."""
    V = np.asarray(V, dtype=float)
    I = np.asarray(I, dtype=float)
    if n is None:
        n = len(V)
    V_neu = np.linspace(V.min(), V.max(), n)
    return V_neu, np.interp(V_neu, V, I)


def _ungerade_fenster(w: int, n: int, polyorder: int) -> int:
    """Fensterlänge auf ungerade Zahl in [polyorder+1, n] klemmen."""
    w = int(w)
    w = min(w, n if n % 2 == 1 else n - 1)
    w = max(w, polyorder + 1)
    if w % 2 == 0:
        w += 1
    return w


def _fenster_aus_volt(V: np.ndarray, win_volt: float) -> Tuple[int, float]:
    """
    Spannungsadaptives SavGol-Fenster: win = round(win_volt / dV), ungerade,
    geklemmt auf [5, max(5, (len(V)//5) | 1)].
    """
    V = np.asarray(V, dtype=float)
    dvs = np.abs(np.diff(V))
    dV = float(np.median(dvs)) if len(dvs) else 1.0
    if dV <= 0.0:
        dV = 1.0
    win = int(round(win_volt / dV))
    if win % 2 == 0:
        win += 1
    obere = max(5, (len(V) // 5) | 1)
    win = max(5, min(win, obere))
    if win % 2 == 0:
        win += 1
    return win, dV


def linfit_mit_unsicherheit(x, y):
    """Linearer Fit y=m·x+b mit R², Steigungs- und Achsenabschnitt-Fehler + Kovarianz."""
    x = np.asarray(x, dtype=float)
    y = np.asarray(y, dtype=float)
    n = len(x)
    if n > 3:
        try:
            poly, cov = np.polyfit(x, y, 1, cov=True)
        except Exception:
            poly = np.polyfit(x, y, 1)
            cov = np.full((2, 2), np.nan)
    else:
        poly = np.polyfit(x, y, 1)
        cov = np.full((2, 2), np.nan)
    yhat = np.polyval(poly, x)
    ss_res = float(np.sum((y - yhat) ** 2))
    ss_tot = float(np.sum((y - np.mean(y)) ** 2))
    r2 = 1.0 - ss_res / ss_tot if ss_tot > 0 else float("nan")
    se_m = float(np.sqrt(cov[0, 0])) if np.isfinite(cov[0, 0]) else float("nan")
    se_b = float(np.sqrt(cov[1, 1])) if np.isfinite(cov[1, 1]) else float("nan")
    return poly, float(r2), se_m, se_b, cov


def _wert_unsicherheit_bei(x0: float, cov: np.ndarray) -> float:
    if not np.all(np.isfinite(cov)):
        return float("nan")
    J = np.array([x0, 1.0])
    var = float(J @ cov @ J)
    return float(np.sqrt(var)) if var >= 0 else float("nan")


# ====================================================================== #
#  Ergebnis-Datenklasse
# ====================================================================== #

@dataclass
class LangmuirResults:
    """Behälter für alle extrahierten Größen. Ströme in A, Spannungen in V,
    T_e in eV, Widerstände in Ω. Nicht bestimmbare Größen sind NaN/None."""
    V_fl:        float
    V_p:         float
    T_e:         float
    I_ion_sat:   float
    I_e_sat:     float
    poly_ion:    Optional[np.ndarray]
    poly_esat:   Optional[np.ndarray]
    poly_te:     Optional[np.ndarray]
    ln_Ie:       np.ndarray
    V_te_region: np.ndarray

    V_p_d2:      Optional[float] = None
    R_diff_min:  float = float("nan")
    R_diff_vfl:  float = float("nan")
    R_diff_ion:  float = float("nan")
    R_diff_esat: float = float("nan")

    T_e_err:        float = float("nan")
    te_r2:          float = float("nan")
    I_ion_sat_err:  float = float("nan")
    ion_r2:         float = float("nan")
    I_e_sat_err:    float = float("nan")
    esat_r2:        float = float("nan")
    I_ion_std:      float = float("nan")   # Stromrauschen aus Ionensättigung
    snr_ion:        float = float("nan")

    verhaeltnis_esat_ion: float = float("nan")
    te_fit_bereich: Optional[Tuple[float, float]] = None
    te_sensitivitaet: Optional[dict] = None  # {55: T_e, 65: T_e, 75: T_e}

    # Qualitäts-Flags (z. B. "LEERMESSUNG", "KEINE_IONSAT", "TE_R2_NIEDRIG" …)
    flags: List[str] = field(default_factory=list)

    # Leermessungs-Kennwerte (nur gesetzt wenn flags enthält "LEERMESSUNG")
    leermessung:   bool  = False
    offset_strom:  float = float("nan")
    rms_rauschen:  float = float("nan")
    peak_to_peak:  float = float("nan")
    R_leck:        float = float("nan")

    def als_dict(self) -> dict:
        return {
            "V_fl_V": self.V_fl, "V_p_V": self.V_p, "V_p_d2_V": self.V_p_d2,
            "T_e_eV": self.T_e, "T_e_err_eV": self.T_e_err,
            "I_ion_sat_A": self.I_ion_sat, "I_e_sat_A": self.I_e_sat,
            "R_diff_min_Ohm": self.R_diff_min, "flags": ";".join(self.flags),
        }

    def as_dict(self) -> dict:
        return self.als_dict()

    def flags_text(self) -> str:
        return "  ".join(self.flags) if self.flags else "OK"

    def zusammenfassung(self) -> str:
        if self.leermessung:
            return "\n".join([
                "=" * 40,
                "  LEERMESSUNG — kein Plasmasignal",
                "=" * 40,
                f"  Offsetstrom  Ī      = {formatiere_strom(self.offset_strom)}",
                f"  RMS-Rauschen σ_I    = {formatiere_strom(self.rms_rauschen)}",
                f"  Peak-to-Peak        = {formatiere_strom(self.peak_to_peak)}",
                f"  Leckwiderstand      = {formatiere_widerstand(self.R_leck)}",
                "=" * 40,
                f"  Flags: {self.flags_text()}",
                "=" * 40,
            ])
        te_err = f" ± {self.T_e_err:.3f}".replace(".", ",") if np.isfinite(self.T_e_err) else ""
        vp_d2 = formatiere_spannung(self.V_p_d2) if self.V_p_d2 is not None else "—"
        verh = f"{self.verhaeltnis_esat_ion:.1f}".replace(".", ",") if np.isfinite(self.verhaeltnis_esat_ion) else "—"
        te_str = f"{self.T_e:.3f}".replace(".", ",") if np.isfinite(self.T_e) else "—"
        return "\n".join([
            "=" * 40,
            "  Langmuir-Sonden Analyseergebnisse",
            "=" * 40,
            f"  Schwebepotential V_fl   = {formatiere_spannung(self.V_fl)}",
            f"  Plasmapotential  V_p    = {formatiere_spannung(self.V_p)}",
            f"  V_p (d²I/dV²=0)         = {vp_d2}",
            f"  Elektronentemp.  T_e    = {te_str}{te_err} eV",
            f"  Ionensättig.    I_ion   = {formatiere_strom(self.I_ion_sat)}",
            f"  Elektronensät.  I_e_sat = {formatiere_strom(self.I_e_sat)}",
            f"  R_diff(V_p)/min         = {formatiere_widerstand(self.R_diff_min)}",
            f"  R_diff(V_fl)            = {formatiere_widerstand(self.R_diff_vfl)}",
            f"  I_e_sat/|I_ion|         = {verh}",
            "=" * 40,
            f"  Flags: {self.flags_text()}",
            "=" * 40,
        ])

    def summary(self) -> str:
        return self.zusammenfassung()


# ====================================================================== #
#  Haupt-Analyseklasse
# ====================================================================== #

def _scheitel_interpoliert(x, y, idx) -> float:
    """Subraster-genaue Lage eines Maximums via Parabel durch 3 Nachbarpunkte.

    Legt eine Parabel durch (idx-1, idx, idx+1) und gibt deren Scheitel-x zurück.
    Fällt auf x[idx] zurück, wenn idx am Rand liegt, die Parabel kein Maximum
    beschreibt (a >= 0) oder der Scheitel außerhalb der drei Stützstellen läge.
    """
    idx = int(idx)
    if idx <= 0 or idx >= len(x) - 1:
        return float(x[idx])
    xs = np.asarray(x[idx - 1:idx + 2], dtype=float)
    ys = np.asarray(y[idx - 1:idx + 2], dtype=float)
    try:
        a, b, _c = np.polyfit(xs, ys, 2)
    except Exception:
        return float(x[idx])
    if not np.isfinite(a) or a >= 0:
        return float(x[idx])
    xv = -b / (2.0 * a)
    if not np.isfinite(xv) or xv < xs[0] or xv > xs[-1]:
        return float(x[idx])
    return float(xv)


class LangmuirAnalyzer:
    """
    Analyse einer planaren Langmuirsonden-I(V)-Kennlinie (Hin-Sweep).

    Wichtige Parameter
    ------------------
    filter_method : str   Nur für die DARSTELLUNG von I_smooth (Default "none" =
                          Rohdaten). Die Ableitungen und alle Fits laufen auf den
                          Rohdaten, unabhängig davon.
    deriv_method  : str   "savgol" (Default, Ableitung direkt auf Rohdaten) oder
                          "gradient".
    win_volt      : float Spannungsadaptive Fensterbreite in Volt (Default 0.40 V).
    savgol_polyorder : int  Polynomgrad (Default 3).
    ion_fit_range : (float,float)|None  Fester Ionen-Fit-Bereich oder None=automatisch.
    te_fit_range  : (float,float)|None  Fester T_e-Fit-Bereich oder None=automatisch.
    noise_floor   : float  Untergrenze für ln(I_e) (Default 1e-8 A).
    i_offset, r_leak, leer_V, leer_I, resample : Strom-Korrektur / Resampling.
    """

    RAUSCHGRENZE: float = 1e-8   # Default-Rauschgrenze (µA-Sonden)
    CURR_NOISE_FLOOR: float = 1e-8
    ESAT_ANSTIEG_GRENZE: float = 0.15  # max. rel. Stromanstieg im esat-Ast ohne Flag

    def __init__(
        self, V, I,
        savgol_window: int = 21,          # Rückwärtskompatibilität; win_volt hat Vorrang
        savgol_polyorder: int = 3,
        ion_fit_range: Optional[Tuple[float, float]] = None,
        filter_method: str = "none",
        te_fit_range: Optional[Tuple[float, float]] = None,
        deriv_method: str = "savgol",
        noise_floor: Optional[float] = None,
        i_offset: float = 0.0,
        r_leak: Optional[float] = None,
        leer_V=None, leer_I=None,
        resample: bool = False,
        win_volt: float = WIN_VOLT_DEFAULT,
    ) -> None:
        V_roh = np.asarray(V, dtype=float)
        I_roh = np.asarray(I, dtype=float)
        if V_roh.shape != I_roh.shape:
            raise ValueError(f"V und I müssen dieselbe Form haben: {V_roh.shape} vs {I_roh.shape}")
        if len(V_roh) < 10:
            raise ValueError("Zu wenige Datenpunkte – mindestens 10 für die Analyse benötigt.")
        if filter_method not in FILTER_METHODS:
            raise ValueError(f"filter_method muss einer von {FILTER_METHODS} sein, erhalten: '{filter_method}'")
        if deriv_method not in DERIV_METHODS:
            raise ValueError(f"deriv_method muss einer von {DERIV_METHODS} sein, erhalten: '{deriv_method}'")

        self.V_roh, self.I_roh = V_roh, I_roh

        I_korr = korrigiere_strom(V_roh, I_roh, i_offset=i_offset, r_leak=r_leak,
                                  leer_V=leer_V, leer_I=leer_I)
        V_arb, I_arb = V_roh, I_korr
        if resample:
            V_arb, I_arb = resample_aequidistant(V_roh, I_korr)

        self.V = V_arb
        self.I = I_arb   # Rohdaten (korrigiert) — Basis für ALLE Fits & Ableitungen

        self.savgol_polyorder = savgol_polyorder
        self.ion_fit_range = ion_fit_range
        self.filter_method = filter_method
        self.te_fit_range = te_fit_range
        self.deriv_method = deriv_method
        self.noise_floor = float(noise_floor) if noise_floor is not None else self.RAUSCHGRENZE
        self.resample = resample
        self.win_volt = win_volt

        # Arbeitsarrays
        self.win, self.dV = _fenster_aus_volt(self.V, self.win_volt)
        self.savgol_window = self.win   # für Anzeige/Export
        self.I_smooth: Optional[np.ndarray] = None
        self.dIdV: Optional[np.ndarray] = None
        self.d2IdV2: Optional[np.ndarray] = None
        self.R_diff: Optional[np.ndarray] = None
        self.I_electron: Optional[np.ndarray] = None
        self.sigma_dI: float = float("nan")

    # ================================================================== #
    #  Öffentliche Schnittstelle
    # ================================================================== #

    def analyze(self) -> LangmuirResults:
        V, I = self.V, self.I
        flags: List[str] = []

        if self.dV == 0.0:
            raise AnalysisError("Alle Spannungswerte identisch — keine Analyse möglich.")

        # Darstellungsglättung (nur Plot); Default none → Rohdaten
        self.I_smooth = self._glaetten()

        # Schritt 1 — Ableitungen DIREKT auf Rohdaten
        self.dIdV, self.d2IdV2 = berechne_ableitungen(
            V, I, method=self.deriv_method,
            savgol_window=self.win, savgol_polyorder=self.savgol_polyorder)
        # Rauschmaß der 1. Ableitung (MAD)
        self.sigma_dI = float(1.4826 * np.median(np.abs(self.dIdV - np.median(self.dIdV))))
        self.R_diff = differentieller_widerstand(
            self.dIdV, schwelle=max(0.0, 3.0 * self.sigma_dI))

        # Schritt 0b — Leermessungs-Detektor
        if self._ist_leermessung():
            return self._leermessungs_ergebnis()

        # Schritt 2 — Plasmapotential
        idx_vp = int(np.argmax(self.dIdV))
        # Subraster-genau: Parabel-Scheitel der dI/dV-Spitze statt Rasterpunkt
        V_p = _scheitel_interpoliert(V, self.dIdV, idx_vp)
        max_dI = float(self.dIdV[idx_vp])
        R_diff_min = 1.0 / max_dI if max_dI > 0 else float("nan")
        V_p_d2 = self._plasmapotential_aus_d2(self.d2IdV2, idx_vp)
        v_rand = V.max() - 0.05 * (V.max() - V.min())
        if idx_vp >= len(V) - 3 or V_p >= v_rand:
            flags.append("V_P_AM_RAND")

        # Schritt 3 — Ionensättigung (Existenzprüfung + Fit/Fallback)
        (poly_ion, I_ion_mean, I_ion_std, ion_r2,
         I_e, hat_ionsat) = self._ionensaettigung(V_p, max_dI, idx_vp, flags)

        # Schritt 4 — Schwebepotential (robust)
        V_fl = self._schwebepotential(I, V_p, flags)

        # I_ion_sat: bei vorhandener Ionensättigung auf V_fl extrapolieren,
        # sonst Mittelwert der Ionensättigung.
        if hat_ionsat and poly_ion is not None and np.isfinite(V_fl):
            I_ion_sat = float(np.polyval(poly_ion, V_fl))
        elif hat_ionsat:
            I_ion_sat = float(I_ion_mean)
        else:
            I_ion_sat = float("nan")

        # Schritt 5 — Elektronentemperatur
        (poly_te, T_e, T_e_err, te_r2, ln_Ie, V_te, te_bereich,
         te_sens) = self._elektronentemperatur(I_e, V_fl, V_p, idx_vp, max_dI,
                                                I_ion_std, hat_ionsat, flags)
        self.I_electron = I_e

        # Schritt 6 — Elektronensättigung (lokal)
        (poly_esat, I_e_sat, esat_r2,
         I_e_sat_err) = self._elektronensaettigung(I, V_p, idx_vp, max_dI, flags)

        # Schritt 7 — R_diff-Kennwerte
        R_diff_vfl = self._r_diff_bei_vfl(I, V_fl)
        R_diff_ion = (1.0 / poly_ion[0]) if (poly_ion is not None and poly_ion[0] != 0) else float("nan")
        R_diff_esat = (1.0 / poly_esat[0]) if (poly_esat is not None and poly_esat[0] != 0) else float("nan")

        # Sättigungsverhältnis nur bei gültiger Ionensättigung
        snr_ion = (abs(I_ion_mean) / I_ion_std) if (np.isfinite(I_ion_std) and I_ion_std > 0) else float("nan")
        if (np.isfinite(I_e_sat) and hat_ionsat and I_ion_sat < 0 and
                np.isfinite(snr_ion) and snr_ion >= 1.0):
            verhaeltnis = I_e_sat / abs(I_ion_sat)
        else:
            verhaeltnis = float("nan")

        I_ion_err = _wert_unsicherheit_bei(V_fl, _poly_cov(poly_ion)) if poly_ion is not None else float("nan")

        return LangmuirResults(
            V_fl=V_fl, V_p=V_p, T_e=T_e, I_ion_sat=I_ion_sat, I_e_sat=I_e_sat,
            poly_ion=poly_ion, poly_esat=poly_esat, poly_te=poly_te,
            ln_Ie=ln_Ie, V_te_region=V_te,
            V_p_d2=V_p_d2, R_diff_min=R_diff_min, R_diff_vfl=R_diff_vfl,
            R_diff_ion=R_diff_ion, R_diff_esat=R_diff_esat,
            T_e_err=T_e_err, te_r2=te_r2, I_ion_sat_err=I_ion_err, ion_r2=ion_r2,
            I_e_sat_err=I_e_sat_err, esat_r2=esat_r2,
            I_ion_std=I_ion_std, snr_ion=snr_ion,
            verhaeltnis_esat_ion=verhaeltnis, te_fit_bereich=te_bereich,
            te_sensitivitaet=te_sens, flags=flags,
        )

    # ================================================================== #
    #  Darstellungsglättung (nur Plot)
    # ================================================================== #

    def _glaetten(self) -> np.ndarray:
        n, I = len(self.I), self.I
        if self.filter_method == "none":
            return I.copy()
        w = _ungerade_fenster(self.win, n, self.savgol_polyorder)
        if self.filter_method == "savgol":
            return savgol_filter(I, w, self.savgol_polyorder)
        if self.filter_method == "gaussian":
            return gaussian_filter1d(I, sigma=max(w / 6.0, 1.0), mode="reflect")
        if self.filter_method == "moving":
            return uniform_filter1d(I, size=w, mode="nearest")
        if self.filter_method == "median":
            return median_filter(I, size=w, mode="reflect")
        if self.filter_method == "butterworth":
            fc = float(np.clip(2.0 / w, 1e-4, 0.99))
            b, a = butter(4, fc, btype="low")
            return filtfilt(b, a, I)
        if self.filter_method == "spike_savgol":
            return savgol_filter(median_filter(I, size=min(7, w), mode="reflect"),
                                 w, self.savgol_polyorder)
        return I.copy()

    # ================================================================== #
    #  Schritt 0b — Leermessungs-Detektor
    # ================================================================== #

    def _ist_leermessung(self) -> bool:
        I = self.I
        w = _ungerade_fenster(self.win, len(I), self.savgol_polyorder)
        I_sm = savgol_filter(I, w, self.savgol_polyorder)
        smooth_span = float(np.max(I_sm) - np.min(I_sm))
        I_span = float(np.percentile(I, 98) - np.percentile(I, 2))
        dI = self.dIdV
        dI_mad = float(1.4826 * np.median(np.abs(dI - np.median(dI))))
        bed1 = smooth_span < 10e-6 and (dI_mad == 0 or float(np.max(dI)) < 10 * dI_mad)
        rest_std = float(np.std(I - I_sm))
        bed2 = I_span < 10e-6 and smooth_span < 5 * rest_std
        return bool(bed1 or bed2)

    def _leermessungs_ergebnis(self) -> LangmuirResults:
        V, I = self.V, self.I
        steigung = float(np.polyfit(V, I, 1)[0])
        R_leck = (1.0 / steigung) if steigung != 0 else float("nan")
        return LangmuirResults(
            V_fl=float("nan"), V_p=float("nan"), T_e=float("nan"),
            I_ion_sat=float("nan"), I_e_sat=float("nan"),
            poly_ion=None, poly_esat=None, poly_te=None,
            ln_Ie=np.array([]), V_te_region=np.array([]),
            V_p_d2=None, R_diff_min=float("nan"),
            flags=["LEERMESSUNG"], leermessung=True,
            offset_strom=float(np.mean(I)), rms_rauschen=float(np.std(I)),
            peak_to_peak=float(np.max(I) - np.min(I)), R_leck=R_leck,
        )

    # ================================================================== #
    #  Schritt 2 — V_p(d²I/dV²=0)
    # ================================================================== #

    def _plasmapotential_aus_d2(self, d2, idx_vp: int) -> Optional[float]:
        V = self.V
        # Nulldurchgang (+→−) nahe idx_vp suchen
        vorz = np.sign(d2)
        wechsel = np.where(np.diff(vorz) < 0)[0]
        if len(wechsel) == 0:
            wechsel = np.where(np.diff(vorz) != 0)[0]
        if len(wechsel) == 0:
            return None
        idx = wechsel[int(np.argmin(np.abs(wechsel - idx_vp)))]
        d0, d1 = d2[idx], d2[idx + 1]
        v0, v1 = V[idx], V[idx + 1]
        if d1 == d0:
            return float(v0)
        return float(v0 - d0 * (v1 - v0) / (d1 - d0))

    # ================================================================== #
    #  Schritt 3 — Ionensättigung
    # ================================================================== #

    def _ionensaettigung(self, V_p, max_dI, idx_vp, flags):
        """
        Rückgabe: (poly_ion|None, I_ion_mean, I_ion_std, ion_r2, I_e, hat_ionsat)
        """
        V, I = self.V, self.I
        v_ion_cap = min(V_p - 0.4, -0.3)

        # Existenzprüfung
        flach = (V < v_ion_cap) & (np.abs(self.dIdV) < 0.05 * max_dI)
        existiert = (int(flach.sum()) >= 5) and (V[0] < V_p - 0.4)

        if not existiert:
            flags.append("KEINE_IONSAT")
            return None, float("nan"), float("nan"), float("nan"), I.copy(), False

        # Fit-Bereich [V[0], V_last_flat]
        if self.ion_fit_range is not None:
            lo, hi = self.ion_fit_range
            maske = (V >= max(lo, V[0])) & (V <= min(hi, v_ion_cap))
            if maske.sum() < 5:
                maske = (V <= V[np.where(flach)[0].max()])
        else:
            v_last_flat = float(V[np.where(flach)[0].max()])
            maske = (V >= V[0]) & (V <= v_last_flat)

        V_reg, I_reg = V[maske], I[maske]
        spanne = float(V_reg.max() - V_reg.min()) if V_reg.size else 0.0

        if spanne >= 1.0 and V_reg.size >= 10:
            poly_ion, ion_r2, _m, _b, _cov = linfit_mit_unsicherheit(V_reg, I_reg)
            I_ion_fit = np.polyval(poly_ion, V)
            I_ion_std = float(np.std(I_reg - np.polyval(poly_ion, V_reg)))
        else:
            I_ion_mean_val = float(np.mean(I_reg))
            poly_ion = np.array([0.0, I_ion_mean_val])
            ion_r2 = float("nan")
            I_ion_fit = np.full_like(V, I_ion_mean_val)
            I_ion_std = float(np.std(I_reg))
            flags.append("KURZE_IONSAT")

        I_ion_mean = float(np.mean(I_reg))
        I_e = I - I_ion_fit

        # Qualitätsflags
        if I_ion_mean > 0:
            flags.append("OFFSET>0")
        elif I_ion_std > 0:
            snr = abs(I_ion_mean) / I_ion_std
            if snr < 1.0:
                flags.append("ION_SNR<1")
            elif snr < 10.0:
                flags.append("ION_SNR_NIEDRIG")

        return poly_ion, I_ion_mean, I_ion_std, ion_r2, I_e, True

    # ================================================================== #
    #  Schritt 4 — Schwebepotential (robust)
    # ================================================================== #

    def _schwebepotential(self, I, V_p, flags) -> float:
        V = self.V
        bereich = V <= V_p
        Iv, Vv = I[bereich], V[bereich]
        if len(Iv) < 2:
            flags.append("KEIN_V_FL")
            return float("nan")

        vorz = np.sign(Iv)
        idxs = np.where(np.diff(vorz) != 0)[0]

        if len(idxs) == 0:
            flags.append("KEIN_V_FL")
            return float("nan")

        def interp(i):
            dI = Iv[i + 1] - Iv[i]
            dV = Vv[i + 1] - Vv[i]
            return float(Vv[i]) if abs(dI) < 1e-18 else float(Vv[i] - Iv[i] * dV / dI)

        if len(idxs) == 1:
            return interp(idxs[0])

        v_zcs = np.array([interp(i) for i in idxs])
        span_zc = float(v_zcs.max() - v_zcs.min())

        if span_zc <= 0.15:
            flags.append(f"MULTI_ZC({len(idxs)})")
            v_med = float(np.median(v_zcs))
            br = max(0.02, 1.5 * self.dV)
            m = (Vv >= v_med - br) & (Vv <= v_med + br)
            if m.sum() >= 2 and (Vv[m].max() - Vv[m].min()) > 0:
                poly = np.polyfit(Vv[m], Iv[m], 1)
                if poly[0] != 0:
                    return float(-poly[1] / poly[0])
            return v_med

        # Rauschdurchgänge: letzten Durchgang nehmen (höchstes V), nie den Median
        flags.append(f"RAUSCH_ZC({len(idxs)})")
        return interp(idxs[-1])

    # ================================================================== #
    #  Schritt 5 — Elektronentemperatur
    # ================================================================== #

    def _elektronentemperatur(self, I_e, V_fl, V_p, idx_vp, max_dI,
                              I_ion_std, hat_ionsat, flags):
        V = self.V
        rausch_zc = any(f.startswith("RAUSCH_ZC") for f in flags)
        ion_snr_schlecht = ("ION_SNR<1" in flags)

        # Fit-Basis und untere Grenze bestimmen
        if self.te_fit_range is not None:
            base = self.te_fit_range[0]
            span = self.te_fit_range[1] - self.te_fit_range[0]
            v_lo = self.te_fit_range[0]
            frac_main = 1.0
        elif np.isfinite(V_fl) and not rausch_zc:
            base, span = V_fl, (V_p - V_fl)
            v_lo = base + 0.05 * span
            frac_main = 0.65
        elif hat_ionsat:
            # von idx_vp rückwärts
            k = 5 if (rausch_zc or ion_snr_schlecht) else 4
            thr_walk = max(k * I_ion_std, 1e-6) if np.isfinite(I_ion_std) else 1e-6
            i = idx_vp
            while i > 0 and I_e[i] > thr_walk and self.dIdV[i] > 0.01 * max_dI:
                i -= 1
            v_lo = float(V[i])
            base, span = v_lo, (V_p - v_lo)
            frac_main = 0.65
        else:  # KEINE_IONSAT
            base, span = V[0], (V_p - V[0])
            v_lo = base + 0.15 * span
            frac_main = 0.65

        if span <= 0:
            flags.append("TE_FIT_UNGUELTIG")
            return (None, float("nan"), float("nan"), float("nan"),
                    np.array([]), np.array([]), None, None)

        thr = max(1e-14, 3.0 * I_ion_std) if np.isfinite(I_ion_std) else 1e-14

        def fit_frac(frac):
            v_hi = base + frac * span if self.te_fit_range is None else self.te_fit_range[1]
            return self._te_fit(I_e, v_lo, v_hi, thr)

        haupt = fit_frac(frac_main)
        if haupt is None:
            flags.append("TE_FIT_FEHLT")
            return (None, float("nan"), float("nan"), float("nan"),
                    np.array([]), np.array([]), None, None)
        poly_te, T_e, T_e_err, te_r2, ln_Ie, V_te, v_hi = haupt

        if np.isfinite(te_r2) and te_r2 < 0.97:
            flags.append("TE_R2_NIEDRIG")

        # Intervall-Sensitivität 55/65/75 %
        sens = {}
        for frac in (0.55, 0.65, 0.75):
            r = self._te_fit(I_e, v_lo, base + frac * span, thr)
            sens[int(frac * 100)] = (r[1] if r is not None else float("nan"))

        return (poly_te, T_e, T_e_err, te_r2, ln_Ie, V_te,
                (float(v_lo), float(v_hi)), sens)

    def _te_fit(self, I_e, v_lo, v_hi, thr):
        """Linearer ln(I_e)-Fit über [v_lo, v_hi]. Rückgabe None wenn unmöglich."""
        V = self.V
        if v_hi <= v_lo:
            return None
        maske = (V >= v_lo) & (V <= v_hi) & (I_e > thr)
        if maske.sum() < 5:
            maske = (V >= v_lo) & (V <= v_hi) & (I_e > 1e-14)
        if maske.sum() < 4:
            return None
        ln_Ie = np.log(I_e[maske])
        V_reg = V[maske]
        poly_te, te_r2, se_m, _b, _cov = linfit_mit_unsicherheit(V_reg, ln_Ie)
        s = poly_te[0]
        if s <= 0:
            return None
        T_e = 1.0 / s
        T_e_err = se_m / (s ** 2) if np.isfinite(se_m) else float("nan")
        return poly_te, float(T_e), float(T_e_err), float(te_r2), ln_Ie, V_reg, float(v_hi)

    # ================================================================== #
    #  Schritt 6 — Elektronensättigung (lokal nach dem Knie)
    # ================================================================== #

    def _elektronensaettigung(self, I, V_p, idx_vp, max_dI, flags):
        V, dI = self.V, self.dIdV
        if "V_P_AM_RAND" in flags:
            flags.append("KEINE_ESAT")
            return None, float("nan"), float("nan"), float("nan")

        # Dynamischer Start: erster Punkt nach idx_vp mit dI < 0.05*max_dI
        nach = np.arange(idx_vp + 1, len(V))
        start_idx = None
        for i in nach:
            if dI[i] < 0.05 * max_dI:
                start_idx = i
                break
        if start_idx is None:
            # Fallback: dI < 0.10*max_dI, sofern >=10 Punkte dahinter
            for i in nach:
                if dI[i] < 0.10 * max_dI and (len(V) - i) >= 10:
                    start_idx = i
                    break
        if start_idx is None:
            flags.append("KEINE_ESAT")
            return None, float("nan"), float("nan"), float("nan")

        V_es_start = float(V[start_idx])
        maske = (V >= V_es_start) & (V <= min(V.max(), V_es_start + 20.0))
        if maske.sum() < 3:
            flags.append("KEINE_ESAT")
            return None, float("nan"), float("nan"), float("nan")

        spanne = float(V[maske].max() - V[maske].min())
        if spanne < 5.0:
            flags.append("KURZE_ESAT")

        poly_esat, esat_r2, _m, _b, cov = linfit_mit_unsicherheit(V[maske], I[maske])
        I_e_sat = float(np.polyval(poly_esat, V_p))
        I_e_err = _wert_unsicherheit_bei(V_p, cov)

        # Nichtsättigung: steigt der "Sättigungs"-Ast über die erfasste Spanne
        # noch spürbar an (planare Sonde → Sheath-Expansion, kein Plateau)?
        # Relativer Stromanstieg der Fit-Geraden von V_p bis Spannenende.
        if np.isfinite(I_e_sat) and I_e_sat != 0 and poly_esat is not None:
            rel_anstieg = abs(poly_esat[0]) * (float(V[maske].max()) - V_p) / abs(I_e_sat)
            if rel_anstieg > self.ESAT_ANSTIEG_GRENZE:
                flags.append("ESAT_UNGESAETTIGT")
        return poly_esat, I_e_sat, esat_r2, I_e_err

    # ================================================================== #
    #  Schritt 7 — R_diff bei V_fl
    # ================================================================== #

    def _r_diff_bei_vfl(self, I, V_fl) -> float:
        if not np.isfinite(V_fl):
            return float("nan")
        V = self.V
        br = max(0.05, 3.0 * self.dV)
        m = (V >= V_fl - br) & (V <= V_fl + br)
        if m.sum() < 2 or (V[m].max() - V[m].min()) <= 0:
            return float("nan")
        slope = np.polyfit(V[m], I[m], 1)[0]
        return float(1.0 / slope) if slope > 0 else float("nan")


def _poly_cov(poly_ion) -> np.ndarray:
    """Platzhalter-Kovarianz (nan), falls ein Fit keine mitliefert."""
    return np.full((2, 2), np.nan)


# ====================================================================== #
#  Plasmadichte nach Bohm-Kriterium  (unverändert)
# ====================================================================== #

_U_KG = 1.66054e-27
_E    = 1.60218e-19

IONENMASSEN: dict[str, float] = {
    "Xenon":       131.293 * _U_KG,
    "Krypton":      83.798 * _U_KG,
    "Argon":        39.948 * _U_KG,
    "Helium":        4.003 * _U_KG,
    "Neon":         20.180 * _U_KG,
    "Stickstoff":   28.014 * _U_KG,
    "Wasserstoff":   2.016 * _U_KG,
    "Sauerstoff":   32.000 * _U_KG,
}


@dataclass
class PlasmadichteErgebnis:
    n_e_m3:    float
    n_e_cm3:   float
    v_bohm:    float
    I_ion_sat: float
    T_e_eV:    float
    A_m2:      float
    m_i_kg:    float
    gas:       str
    n_e_err_m3:      float = float("nan")
    n_e_aus_esat_m3: float = float("nan")
    esat_unzuverlaessig: bool = False

    def zusammenfassung(self) -> str:
        zeilen = [f"n_e  = {self.n_e_m3:.4e} m⁻³"]
        if np.isfinite(self.n_e_err_m3):
            zeilen.append(f"       ± {self.n_e_err_m3:.2e} m⁻³")
        zeilen += [f"n_e  = {self.n_e_cm3:.4e} cm⁻³", f"v_Bohm = {self.v_bohm:.0f} m/s"]
        if np.isfinite(self.n_e_aus_esat_m3):
            if self.esat_unzuverlaessig:
                zeilen.append(f"n_e(I_e_sat) = {self.n_e_aus_esat_m3:.4e} m⁻³")
                zeilen.append("   ⚠ unzuverlässig — keine echte Sättigung")
            else:
                zeilen.append(f"n_e(I_e_sat) = {self.n_e_aus_esat_m3:.4e} m⁻³  (Quercheck)")
        zeilen += [f"Gas:   {self.gas}", f"T_e:   {self.T_e_eV:.2f} eV",
                   f"I_ion: {formatiere_strom(self.I_ion_sat, komma=False)}",
                   f"A:     {self.A_m2 * 1e6:.4g} mm²"]
        return "\n".join(zeilen)


def berechne_plasmadichte(results, A_mm2, gas="Xenon", m_i_amu=None):
    if A_mm2 <= 0:
        raise ValueError(f"Sondenoberfläche muss > 0 mm² sein, erhalten: {A_mm2}")
    if not np.isfinite(results.T_e) or results.T_e <= 0:
        raise ValueError(f"Elektronentemperatur muss > 0 eV sein, erhalten: {results.T_e}")
    if not np.isfinite(results.I_ion_sat):
        raise ValueError("Kein gültiger Ionensättigungsstrom (I_ion_sat = NaN) — "
                         "keine Ionensättigung erfasst. n_e nicht bestimmbar.")

    A_m2 = A_mm2 * 1e-6
    if m_i_amu is not None:
        m_i = m_i_amu * _U_KG
        gas_name = f"Manuell ({m_i_amu:.3g} amu)"
    else:
        if gas not in IONENMASSEN:
            raise ValueError(f"Unbekanntes Gas '{gas}'. Verfügbar: {list(IONENMASSEN.keys())}")
        m_i = IONENMASSEN[gas]
        gas_name = gas

    v_bohm = np.sqrt(_E * results.T_e / m_i)
    n_e = abs(results.I_ion_sat) / (0.61 * _E * A_m2 * v_bohm)

    n_e_err = float("nan")
    if np.isfinite(results.I_ion_sat_err) and results.I_ion_sat != 0:
        rel_I = abs(results.I_ion_sat_err / results.I_ion_sat)
        rel_Te = abs(results.T_e_err / results.T_e) if np.isfinite(results.T_e_err) else 0.0
        n_e_err = float(n_e * np.sqrt(rel_I ** 2 + (0.5 * rel_Te) ** 2))

    _M_E = 9.10938e-31
    n_e_esat = float("nan")
    if np.isfinite(results.I_e_sat) and results.I_e_sat > 0:
        v_e = np.sqrt(8.0 * _E * results.T_e / (np.pi * _M_E))
        n_e_esat = float(results.I_e_sat / (0.25 * _E * A_m2 * v_e))
    esat_unzuverlaessig = "ESAT_UNGESAETTIGT" in getattr(results, "flags", [])

    return PlasmadichteErgebnis(
        n_e_m3=float(n_e), n_e_cm3=float(n_e * 1e-6), v_bohm=float(v_bohm),
        I_ion_sat=results.I_ion_sat, T_e_eV=results.T_e, A_m2=A_m2, m_i_kg=m_i,
        gas=gas_name, n_e_err_m3=n_e_err, n_e_aus_esat_m3=n_e_esat,
        esat_unzuverlaessig=esat_unzuverlaessig)


# ====================================================================== #
#  Zusätzliche Plausibilitätsprüfung (ergänzt die Analyse-Flags)
# ====================================================================== #

def plausibilitaet_pruefen(res: "LangmuirResults") -> list[str]:
    """Physikalische Zusatzprüfung. Gibt Hinweise zurück, korrigiert nichts.
    Die primären Flags setzt bereits analyze(); dies ergänzt physikalische Sanity-Checks."""
    hinweise: list[str] = []
    if res.leermessung:
        return hinweise
    if np.isfinite(res.I_ion_sat) and res.I_ion_sat >= 0:
        hinweise.append(f"I_ion_sat nicht negativ ({formatiere_strom(res.I_ion_sat, komma=False)}) "
                        "— keine echte Ionensättigung; n_e unzuverlässig.")
    if np.isfinite(res.te_r2) and res.te_r2 < 0.9:
        hinweise.append(f"ln(I_e)-Fit R² = {res.te_r2:.3f} < 0.9 — T_e unsicher.")
    if np.isfinite(res.V_p) and np.isfinite(res.V_fl):
        fenster = res.V_p - res.V_fl
        if fenster < 1.0:
            hinweise.append(f"Übergangsbereich V_p − V_fl = {fenster:.2f} V sehr schmal — "
                            "T_e evtl. unterschätzt.")
    if np.isfinite(res.T_e):
        if res.T_e < 0.3:
            hinweise.append(f"T_e = {res.T_e:.2f} eV ungewöhnlich niedrig (< 0.3 eV).")
        elif res.T_e > 15.0:
            hinweise.append(f"T_e = {res.T_e:.2f} eV ungewöhnlich hoch (> 15 eV).")
    if res.V_p_d2 is not None and np.isfinite(res.V_p):
        diff = abs(res.V_p - res.V_p_d2)
        fenster = (res.V_p - res.V_fl) if np.isfinite(res.V_fl) else 0.0
        if diff > max(1.0, 0.5 * max(fenster, 0.0)):
            hinweise.append(f"V_p(dI/dV)={res.V_p:.2f} V vs. V_p(d²)={res.V_p_d2:.2f} V "
                            f"weichen um {diff:.2f} V ab.")
    return hinweise
