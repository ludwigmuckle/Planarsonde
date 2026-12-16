"""
Darstellung der Langmuirsonden-Ergebnisse (Analyse-Tool)
=========================================================
Die Klasse LangmuirPlotter zeichnet einzelne Panels direkt auf übergebene
matplotlib-Achsen (damit die GUI jedes Panel in einen eigenen Tab mit
Toolbar/SpanSelector setzen kann) und bietet zusätzlich fertige Figuren.

Panels / Ansichten:
  • Origin-Kombi   – I(V), dI/dV, d²I/dV² in einer Abbildung (OriginPro-Stil)
  • I(V) & Fits    – Kennlinie mit Ionen-/Elektronensättigungs-Fit
  • ln(I_e) & T_e  – halblogarithmischer T_e-Fit
  • Diff. Widerstand R_diff(V) = dV/dI
  • Gesamtübersicht – 4-Panel (I(V), ln(I_e), R_diff, Plasmadichte-Tafel)

Zusatzfunktionen:
  stromdichte_plot()  – J(V) = I(V) / Fläche für mehrere Sonden überlagert
  vergleichs_plot()   – mehrere I(V)-Kurven in einem Bild
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Optional

import numpy as np
import matplotlib
import matplotlib.pyplot as plt
import matplotlib.gridspec as gridspec

from physics.langmuir_analysis import (
    LangmuirAnalyzer, LangmuirResults, PlasmadichteErgebnis,
    berechne_ableitungen, differentieller_widerstand,
)


FARBE_ROH      = "#6baed6"
FARBE_GLATT    = "#2171b5"
FARBE_ION_FIT  = "#e6550d"
FARBE_ESAT_FIT = "#31a354"
FARBE_VFL      = "#fd8d3c"
FARBE_VP       = "#756bb1"
FARBE_VP_D2    = "#c51b8a"
FARBE_LN_IE    = "#74c476"
FARBE_TE_FIT   = "#e31a1c"
FARBE_I        = "#111111"   # Origin-Kombi: I(V) schwarz
FARBE_DI       = "#e31a1c"   # Origin-Kombi: 1. Ableitung rot
FARBE_D2I      = "#1f6fe0"   # Origin-Kombi: 2. Ableitung blau
FARBE_RDIFF    = "#8856a7"

# Farbpalette für Mehrfach-Vergleiche
_VERGLEICH_FARBEN = [
    "#1f77b4", "#ff7f0e", "#2ca02c", "#d62728",
    "#9467bd", "#8c564b", "#e377c2", "#7f7f7f",
]

# Gültige Modi des Origin-Kombiplots (von der GUI importiert)
ORIGIN_MODI   = ("ungefiltert", "roh_abl_glatt", "gefiltert")
ORIGIN_Y_MODI = ("gemeinsam", "normiert")


class LangmuirPlotter:
    """
    Erzeugt Matplotlib-Abbildungen für Langmuirsonden-Daten.

    Parameter
    ---------
    V, I     : np.ndarray          Spannung (V) und roher Strom (A)
    analyzer : LangmuirAnalyzer     nach .analyze()
    results  : LangmuirResults      Ergebnis von .analyze()
    label    : str                  Optionaler Beschriftungstext (Dateiname)
    plasma_ergebnis : PlasmadichteErgebnis | None
    """

    def __init__(
        self,
        V: np.ndarray,
        I: np.ndarray,
        analyzer: LangmuirAnalyzer,
        results: LangmuirResults,
        label: str = "",
        plasma_ergebnis: Optional[PlasmadichteErgebnis] = None,
    ) -> None:
        self.V      = np.asarray(V, dtype=float)
        self.I      = np.asarray(I, dtype=float)
        self.az     = analyzer
        self.res    = results
        self.label  = label
        self.plasma = plasma_ergebnis

    # ================================================================== #
    #  Fertige Übersichts-Figur (für Export „Gesamtübersicht")
    # ================================================================== #

    def build(self, figgroesse: tuple = (11, 18)) -> plt.Figure:
        """Vierteilige Übersichts-Abbildung aufbauen und zurückgeben."""
        fig = plt.figure(figsize=figgroesse)
        fig.patch.set_facecolor("#f8f8f8")

        gs    = gridspec.GridSpec(4, 1, figure=fig, hspace=0.55)
        ax_iv = fig.add_subplot(gs[0])
        ax_ln = fig.add_subplot(gs[1])
        ax_rd = fig.add_subplot(gs[2])
        ax_pd = fig.add_subplot(gs[3])

        titel = "Langmuirsonde — Gesamtübersicht"
        if self.label:
            titel += f"  |  {self.label}"
        fig.suptitle(titel, fontsize=13, fontweight="bold", y=0.995)

        meta = (
            f"Filter: {self.az.filter_method}  |  "
            f"Fenster: {self.az.savgol_window}  |  "
            f"Ableitung: {self.az.deriv_method}  |  "
            f"{datetime.now().strftime('%Y-%m-%d %H:%M')}"
        )
        fig.text(0.5, 0.004, meta, ha="center", va="bottom",
                 fontsize=7.5, color="#666666")

        self.draw_iv(ax_iv)
        self.draw_ln_ie(ax_ln)
        self.draw_r_diff(ax_rd)
        self.draw_plasmadichte(ax_pd)
        return fig

    # Alias
    def build_figure(self, **kwargs) -> plt.Figure:
        return self.build(**kwargs)

    def speichern(self, pfad: str | Path, aufloesung: int = 150) -> None:
        fig = None
        try:
            fig = self.build()
            fig.savefig(str(pfad), dpi=aufloesung, bbox_inches="tight",
                        facecolor=fig.get_facecolor())
        finally:
            if fig is not None:
                plt.close(fig)

    def save(self, path: str | Path, dpi: int = 150) -> None:
        self.speichern(path, dpi)

    # ================================================================== #
    #  Panel 1 – I(V) & Fits
    # ================================================================== #

    def draw_iv(
        self, ax: plt.Axes,
        xlim: Optional[tuple] = None,
        ylim: Optional[tuple] = None,
    ) -> None:
        res     = self.res
        V, I    = self.V, self.I
        I_glatt = self.az.I_smooth

        ax.scatter(V, I * 1e3, s=3, color=FARBE_ROH, alpha=0.45, zorder=1,
                   label="Rohdaten")
        ax.plot(self.az.V, I_glatt * 1e3, color=FARBE_GLATT, lw=1.8, zorder=3,
                label="Geglättet")

        V_ion = np.linspace(V.min(), res.V_fl, 300)
        ax.plot(V_ion, np.polyval(res.poly_ion, V_ion) * 1e3,
                color=FARBE_ION_FIT, lw=1.6, ls="--", zorder=4,
                label="Ionensättigungs-Fit")

        if res.poly_esat is not None:
            V_es = np.linspace(res.V_p, V.max(), 300)
            ax.plot(V_es, np.polyval(res.poly_esat, V_es) * 1e3,
                    color=FARBE_ESAT_FIT, lw=1.6, ls="--", zorder=4,
                    label="Elektronensättigungs-Fit")

        ax.axvline(res.V_fl, color=FARBE_VFL, lw=1.2, ls=":",
                   label=f"$V_{{fl}}$ = {res.V_fl:.2f} V")
        ax.axvline(res.V_p, color=FARBE_VP, lw=1.2, ls=":",
                   label=f"$V_p$ = {res.V_p:.2f} V")
        if res.V_p_d2 is not None:
            ax.axvline(res.V_p_d2, color=FARBE_VP_D2, lw=1.0, ls="-.",
                       alpha=0.7,
                       label=f"$V_p$(d²) = {res.V_p_d2:.2f} V")
        ax.axhline(0, color="black", lw=0.6, zorder=0)

        txt = (
            f"$V_{{fl}}$ = {res.V_fl:+.2f} V\n"
            f"$V_p$     = {res.V_p:+.2f} V\n"
            f"$T_e$      = {res.T_e:.2f} eV\n"
            f"$I_{{ion,sat}}$ = {res.I_ion_sat * 1e3:.4g} mA\n"
            f"$I_{{e,sat}}$   = {res.I_e_sat * 1e3:.4g} mA"
        )
        rahmen = dict(boxstyle="round,pad=0.5", facecolor="lightyellow",
                      edgecolor="gray", alpha=0.90)
        ax.text(0.02, 0.97, txt, transform=ax.transAxes, fontsize=9.5,
                verticalalignment="top", bbox=rahmen, zorder=10)

        ax.set_xlabel("Sonden-Bias $V$ (V)", fontsize=11)
        ax.set_ylabel("Sondenstrom $I$ (mA)", fontsize=11)
        ax.set_title("I(V)-Kennlinie", fontsize=11, fontweight="bold")
        ax.legend(loc="lower right", fontsize=8, framealpha=0.85)
        ax.grid(True, alpha=0.25)
        if xlim:
            ax.set_xlim(xlim)
        if ylim:
            ax.set_ylim(ylim)
        _achsen_formatieren(ax)

    # ================================================================== #
    #  Panel 2 – ln(I_e) & T_e
    # ================================================================== #

    def draw_ln_ie(self, ax: plt.Axes) -> None:
        res   = self.res
        V_te  = res.V_te_region
        ln_Ie = res.ln_Ie

        ax.scatter(V_te, ln_Ie, s=8, color=FARBE_LN_IE, alpha=0.7, zorder=2,
                   label=r"$\ln(I_e\,/\,\mathrm{A})$")

        r2 = res.te_r2

        V_l = np.linspace(V_te.min(), V_te.max(), 300)
        te_err = f" ± {res.T_e_err:.2f}" if np.isfinite(res.T_e_err) else ""
        ax.plot(V_l, np.polyval(res.poly_te, V_l),
                color=FARBE_TE_FIT, lw=2.0, zorder=3,
                label=(f"Fit: $T_e$ = {res.T_e:.2f}{te_err} eV   "
                       f"$R^2$ = {r2:.4f}   N = {len(V_te)}"))

        ax.axvline(res.V_fl, color=FARBE_VFL, lw=1.1, ls=":", alpha=0.8,
                   label=f"$V_{{fl}}$ = {res.V_fl:.2f} V")
        ax.axvline(res.V_p, color=FARBE_VP, lw=1.1, ls=":", alpha=0.8,
                   label=f"$V_p$ = {res.V_p:.2f} V")

        ax.set_xlabel("Sonden-Bias $V$ (V)", fontsize=11)
        ax.set_ylabel(r"$\ln(I_e\,/\,\mathrm{A})$", fontsize=11)
        ax.set_title(
            f"Elektronentemperatur $T_e$ = {res.T_e:.2f} eV   ($R^2$ = {r2:.4f})",
            fontsize=11, fontweight="bold")
        ax.legend(fontsize=8, framealpha=0.85)
        ax.grid(True, alpha=0.25)
        _achsen_formatieren(ax)

    # ================================================================== #
    #  Panel 3 – Differentieller Widerstand R_diff(V) = dV/dI
    # ================================================================== #

    def draw_r_diff(
        self, ax: plt.Axes,
        log_y: bool = False,
        xlim: Optional[tuple] = None,
        ylim: Optional[tuple] = None,
    ) -> None:
        res    = self.res
        V      = self.az.V
        R      = self.az.R_diff
        if R is None:
            R = differentieller_widerstand(self.az.dIdV)

        # Einheit automatisch: kΩ wenn typische Werte groß sind
        endlich = R[np.isfinite(R)]
        gross   = len(endlich) > 0 and np.nanmedian(np.abs(endlich)) > 1000.0
        faktor  = 1e-3 if gross else 1.0
        einheit = "kΩ" if gross else "Ω"

        R_plot = R * faktor
        if log_y:
            # Für log-Achse nur positive Werte
            R_plot = np.where(R_plot > 0, R_plot, np.nan)

        ax.plot(V, R_plot, color=FARBE_RDIFF, lw=1.5, label=r"$R_{\mathrm{diff}} = dV/dI$")
        if not log_y:
            ax.axhline(0, color="black", lw=0.5, zorder=0)

        # V_p am Minimum von R_diff (für V >= V_fl)
        maske = (V >= res.V_fl) & np.isfinite(R) & (R > 0)
        if maske.sum() > 0:
            idx_rel = int(np.argmin(R[maske]))
            idx     = np.where(maske)[0][idx_rel]
            ax.scatter([V[idx]], [R_plot[idx]], color=FARBE_VP, s=55, zorder=5,
                       label=f"Min → $V_p$ = {V[idx]:.2f} V")

        ax.axvline(res.V_p,  color=FARBE_VP,  lw=1.2, ls=":", alpha=0.8)
        ax.axvline(res.V_fl, color=FARBE_VFL, lw=1.1, ls=":", alpha=0.8,
                   label=f"$V_{{fl}}$ = {res.V_fl:.2f} V")

        if np.isfinite(res.R_diff_min):
            rmin = res.R_diff_min * faktor
            ax.text(0.02, 0.95,
                    f"$R_{{diff,min}}$ = {rmin:.1f} {einheit}",
                    transform=ax.transAxes, fontsize=9.5, va="top",
                    bbox=dict(boxstyle="round,pad=0.4", facecolor="lightyellow",
                              edgecolor="gray", alpha=0.9))

        if log_y:
            ax.set_yscale("log")
        else:
            # Auto-Y-Limit um den Übergangsbereich (robуст gegen Ausreißer)
            if maske.sum() > 0 and ylim is None:
                r_rel = R_plot[(V >= res.V_fl)]
                r_rel = r_rel[np.isfinite(r_rel)]
                if len(r_rel) > 0:
                    unten = min(0.0, np.nanpercentile(r_rel, 1))
                    oben  = np.nanpercentile(r_rel, 95)
                    if oben > unten:
                        ax.set_ylim(unten, oben * 1.2)

        ax.set_xlabel("Sonden-Bias $V$ (V)", fontsize=11)
        ax.set_ylabel(f"$R_{{\\mathrm{{diff}}}}$ ({einheit})", fontsize=11)
        ax.set_title("Differentieller Widerstand  $R_{\\mathrm{diff}} = dV/dI$",
                     fontsize=11, fontweight="bold")
        ax.legend(fontsize=8, framealpha=0.85)
        ax.grid(True, alpha=0.25, which="both")
        if xlim:
            ax.set_xlim(xlim)
        if ylim:
            ax.set_ylim(ylim)
        _achsen_formatieren(ax)

    # ================================================================== #
    #  Origin-Kombiplot – I(V), dI/dV, d²I/dV²
    # ================================================================== #

    def draw_origin_kombi(
        self, ax: plt.Axes,
        modus: str = "gefiltert",
        y_modus: str = "gemeinsam",
        deriv_window: Optional[int] = None,
        deriv_polyorder: int = 3,
        overlay_ungefiltert: bool = False,
        robust_y: bool = False,
        xlim: Optional[tuple] = None,
        ylim: Optional[tuple] = None,
    ) -> list:
        """
        OriginPro-artige Kombi-Darstellung von I(V), 1. und 2. Ableitung.

        modus:
          "ungefiltert"    – Rohdaten I(V) + Roh-Ableitungen (np.gradient)
          "roh_abl_glatt"  – Roh-I(V) + geglättete Ableitungen (SavGol,
                             eigenes Fenster deriv_window)
          "gefiltert"      – gefilterte Kennlinie + Ableitungen aus der Analyse
                             (optionales Overlay der ungefilterten Kurve)
        y_modus:
          "gemeinsam" – alle drei Kurven in einem Koordinatensystem (SI-Einheiten)
          "normiert"  – jede Kurve auf ihr Maximum normiert ([-1, 1])
        robust_y:
          Nur bei y_modus="gemeinsam" und ohne manuelles ylim: Y-Achse nach
          Perzentilen skalieren, damit Rauschspitzen der 2. Ableitung den Plot
          nicht zusammenquetschen.

        Rückgabe: Liste der verwendeten Achsen (für die GUI).
        """
        if modus not in ORIGIN_MODI:
            raise ValueError(f"modus muss einer von {ORIGIN_MODI} sein.")
        if y_modus not in ORIGIN_Y_MODI:
            raise ValueError(f"y_modus muss einer von {ORIGIN_Y_MODI} sein.")

        V       = self.az.V
        I_roh   = self.az.I
        I_glatt = self.az.I_smooth
        res     = self.res

        # Kurve + Ableitungen je nach Modus bestimmen
        if modus == "ungefiltert":
            I_kurve = I_roh
            dI, d2I = berechne_ableitungen(V, I_roh, "gradient")
            kurven_label = "I(V) (roh)"
        elif modus == "roh_abl_glatt":
            I_kurve = I_roh
            if deriv_window and deriv_window >= 5:
                dI, d2I = berechne_ableitungen(
                    V, I_roh, "savgol",
                    savgol_window=deriv_window, savgol_polyorder=deriv_polyorder)
            else:
                dI, d2I = berechne_ableitungen(V, I_roh, "gradient")
            kurven_label = "I(V) (roh)"
        else:  # gefiltert
            I_kurve = I_glatt
            dI, d2I = self.az.dIdV, self.az.d2IdV2
            kurven_label = "I(V) (gefiltert)"

        achsen = [ax]

        if y_modus == "gemeinsam":
            ax.plot(V, I_kurve, color=FARBE_I, lw=1.6, zorder=3, label=kurven_label)
            ax.plot(V, dI,  color=FARBE_DI,  lw=1.2, zorder=2, label="dI/dV")
            ax.plot(V, d2I, color=FARBE_D2I, lw=1.0, zorder=1, alpha=0.8,
                    label="d²I/dV²")
            if overlay_ungefiltert and modus == "gefiltert":
                ax.plot(V, I_roh, color=FARBE_ROH, lw=0.8, alpha=0.5, zorder=0,
                        label="I(V) ungefiltert")
            ax.set_ylabel("I (A) · dI/dV (A/V) · d²I/dV² (A/V²)", fontsize=10)
        else:  # normiert
            def _norm(y):
                m = np.nanmax(np.abs(y))
                return y / m if m > 0 else y
            ax.plot(V, _norm(I_kurve), color=FARBE_I, lw=1.6, zorder=3,
                    label=kurven_label + " (norm.)")
            ax.plot(V, _norm(dI),  color=FARBE_DI,  lw=1.2, zorder=2,
                    label="dI/dV (norm.)")
            ax.plot(V, _norm(d2I), color=FARBE_D2I, lw=1.0, zorder=1, alpha=0.8,
                    label="d²I/dV² (norm.)")
            if overlay_ungefiltert and modus == "gefiltert":
                ax.plot(V, _norm(I_roh), color=FARBE_ROH, lw=0.8, alpha=0.5,
                        zorder=0, label="I(V) ungefiltert (norm.)")
            ax.set_ylabel("normiert (−1 … 1)", fontsize=10)

        ax.axhline(0, color="black", lw=0.5, zorder=0)
        ax.axvline(res.V_fl, color=FARBE_VFL, lw=1.0, ls=":", alpha=0.8,
                   label=f"$V_{{fl}}$ = {res.V_fl:.2f} V")
        ax.axvline(res.V_p, color=FARBE_VP, lw=1.0, ls=":", alpha=0.8,
                   label=f"$V_p$ = {res.V_p:.2f} V")
        if res.V_p_d2 is not None:
            ax.axvline(res.V_p_d2, color=FARBE_VP_D2, lw=0.9, ls="-.", alpha=0.6)

        ax.set_xlabel("Sonden-Bias $V$ (V)", fontsize=11)
        ax.set_title(f"Origin-Kombi — I(V), dI/dV, d²I/dV²  [{modus} / {y_modus}]",
                     fontsize=11, fontweight="bold")
        ax.legend(fontsize=8, framealpha=0.85, loc="best")
        ax.grid(True, alpha=0.25)
        if y_modus == "gemeinsam" and ylim is None and robust_y:
            _robuste_ylim(ax, [I_kurve, dI, d2I])
        if xlim:
            ax.set_xlim(xlim)
        if ylim:
            ax.set_ylim(ylim)
        _achsen_formatieren(ax)
        return achsen

    # ================================================================== #
    #  Panel 4 – Plasmadichte-Tafel
    # ================================================================== #

    def draw_plasmadichte(self, ax: plt.Axes) -> None:
        ax.set_facecolor("#f8f8f8")
        for spine in ax.spines.values():
            spine.set_visible(False)
        ax.set_xticks([])
        ax.set_yticks([])

        ax.set_title("Plasmadichte $n_e$  (Bohm-Kriterium)",
                     fontsize=11, fontweight="bold")

        if self.plasma is None:
            ax.text(0.5, 0.5,
                    "Plasmadichte nicht berechnet.\n"
                    "Sondenoberfläche und Gas im Tab »Plasma« eingeben,\n"
                    "dann »Plasmadichte berechnen« drücken.",
                    ha="center", va="center", transform=ax.transAxes,
                    fontsize=10, color="#999999", style="italic")
            return

        p = self.plasma

        n_e_err = (f"\n       ± {p.n_e_err_m3:.2e} m⁻³"
                   if np.isfinite(p.n_e_err_m3) else "")
        quercheck = (f"\n$n_e$(I_e_sat) = {p.n_e_aus_esat_m3:.3e} m⁻³"
                     if np.isfinite(p.n_e_aus_esat_m3) else "")
        links = (
            "Ergebnisse\n"
            "─────────────────────────────\n"
            f"$n_e$  =  {p.n_e_m3:.4e}  m⁻³{n_e_err}\n"
            f"$n_e$  =  {p.n_e_cm3:.4e}  cm⁻³\n\n"
            f"$v_{{Bohm}}$  =  {p.v_bohm:.0f}  m/s"
            f"{quercheck}"
        )
        rechts = (
            "Verwendete Parameter\n"
            "─────────────────────────────\n"
            f"Gas:       {p.gas}\n"
            f"$T_e$:       {p.T_e_eV:.2f} eV\n"
            f"$I_{{ion,sat}}$:  {p.I_ion_sat * 1e3:.4g} mA\n"
            f"$A_{{Sonde}}$:  {p.A_m2 * 1e6:.4g} mm²\n"
            f"$m_i$:      {p.m_i_kg / 1.66054e-27:.3g} amu"
        )

        ax.plot([0.5, 0.5], [0.05, 0.95], color="#cccccc", lw=1.0,
                transform=ax.transAxes)
        ax.text(0.03, 0.95, links, transform=ax.transAxes, fontsize=9.5, va="top",
                fontfamily="monospace", color="#003366", linespacing=1.6)
        ax.text(0.53, 0.95, rechts, transform=ax.transAxes, fontsize=9.5, va="top",
                fontfamily="monospace", color="#333333", linespacing=1.6)

    # ── Rückwärtskompatible Alias-Namen (alte GUI/Tests) ────────────────────
    def _panel_iv(self, ax):          self.draw_iv(ax)
    def _panel_ln_ie(self, ax):       self.draw_ln_ie(ax)
    def _panel_didv(self, ax):        self.draw_r_diff(ax)
    def _panel_plasmadichte(self, ax): self.draw_plasmadichte(ax)


# ====================================================================== #
#  Modul-Funktionen (außerhalb der Klasse)
# ====================================================================== #

def stromdichte_plot(
    datensaetze: list[dict],
    figgroesse: tuple = (10, 6),
) -> plt.Figure:
    """
    J(V)-Stromdichte-Kennlinien für mehrere Sonden in einer Abbildung.

    datensaetze : list[dict] mit Schlüsseln
      'V', 'I', 'flaeche_m2', 'label', optional 'I_smooth'
    """
    fig, ax = plt.subplots(figsize=figgroesse)
    fig.patch.set_facecolor("#f8f8f8")

    for idx, ds in enumerate(datensaetze):
        farbe  = _VERGLEICH_FARBEN[idx % len(_VERGLEICH_FARBEN)]
        V      = ds["V"]
        I      = ds["I"]
        A      = ds["flaeche_m2"]
        lbl    = ds.get("label", f"Sonde {idx + 1}")
        I_s    = ds.get("I_smooth", None)

        J_mAcm2 = (I / A) * 0.1       # A/m² → mA/cm²
        ax.scatter(V, J_mAcm2, s=4, color=farbe, alpha=0.35, zorder=1)
        if I_s is not None:
            ax.plot(V, (I_s / A) * 0.1, color=farbe, lw=2.0, zorder=3, label=lbl)
        else:
            ax.plot(V, J_mAcm2, color=farbe, lw=1.8, zorder=3, label=lbl)

    ax.axhline(0, color="black", lw=0.7)
    ax.set_xlabel("Sonden-Bias $V$ (V)", fontsize=12)
    ax.set_ylabel("Stromdichte $J$ (mA/cm²)", fontsize=12)
    ax.set_title("Stromdichte-Kennlinien J(V) — Sondenvergleich",
                 fontsize=13, fontweight="bold")
    ax.legend(fontsize=9, framealpha=0.9)
    ax.grid(True, alpha=0.25)
    _achsen_formatieren(ax)

    fig.text(0.5, 0.002,
             f"Erstellt: {datetime.now().strftime('%Y-%m-%d %H:%M')}",
             ha="center", fontsize=7.5, color="#666666")
    fig.tight_layout()
    return fig


def vergleichs_plot(
    datensaetze: list[dict],
    figgroesse: tuple = (10, 6),
    einheit: str = "mA",
) -> plt.Figure:
    """
    Mehrere I(V)-Rohdaten-Kurven in einem Bild überlagern.

    datensaetze : list[dict] mit 'V', 'I', 'label', optional 'I_smooth'
    einheit     : "mA" oder "µA"
    """
    fig, ax = plt.subplots(figsize=figgroesse)
    fig.patch.set_facecolor("#f8f8f8")

    faktor = 1e3 if einheit == "mA" else 1e6

    for idx, ds in enumerate(datensaetze):
        farbe = _VERGLEICH_FARBEN[idx % len(_VERGLEICH_FARBEN)]
        V     = ds["V"]
        I     = ds["I"]
        lbl   = ds.get("label", f"Sonde {idx + 1}")
        I_s   = ds.get("I_smooth", None)

        ax.scatter(V, I * faktor, s=4, color=farbe, alpha=0.30, zorder=1)
        kurve = I_s if I_s is not None else I
        ax.plot(V, kurve * faktor, color=farbe, lw=2.0, zorder=3, label=lbl)

    ax.axhline(0, color="black", lw=0.7)
    ax.set_xlabel("Sonden-Bias $V$ (V)", fontsize=12)
    ax.set_ylabel(f"Sondenstrom $I$ ({einheit})", fontsize=12)
    ax.set_title("I(V)-Kennlinien — Vergleich", fontsize=13, fontweight="bold")
    ax.legend(fontsize=9, framealpha=0.9)
    ax.grid(True, alpha=0.25)
    _achsen_formatieren(ax)

    fig.text(0.5, 0.002,
             f"Erstellt: {datetime.now().strftime('%Y-%m-%d %H:%M')}",
             ha="center", fontsize=7.5, color="#666666")
    fig.tight_layout()
    return fig


def zeichne_rohansicht(
    ax: plt.Axes,
    V: np.ndarray,
    I: np.ndarray,
    y_modus: str = "gemeinsam",
    deriv_window: Optional[int] = None,
    deriv_polyorder: int = 3,
    robust_y: bool = False,
    xlim: Optional[tuple] = None,
    ylim: Optional[tuple] = None,
) -> None:
    """
    Rohansicht OHNE vorherige Analyse: I(V) + 1. und 2. Ableitung.

    Nützlich direkt nach dem Import (oder wenn die Analyse fehlschlägt), um die
    Kennlinie und ihre Ableitungen zu beurteilen, bevor ein Filter gewählt wird.

    deriv_window : None → rohe Ableitungen (np.gradient).
                   ≥ 5  → geglättete Ableitungen (Savitzky-Golay).
    y_modus : "gemeinsam" (SI-Einheiten) oder "normiert" ([-1, 1]).
    """
    V = np.asarray(V, dtype=float)
    I = np.asarray(I, dtype=float)

    if deriv_window and deriv_window >= 5:
        dI, d2 = berechne_ableitungen(V, I, "savgol",
                                      savgol_window=deriv_window,
                                      savgol_polyorder=deriv_polyorder)
        abl = "geglättet"
    else:
        dI, d2 = berechne_ableitungen(V, I, "gradient")
        abl = "roh"

    if y_modus == "normiert":
        def _n(y):
            m = np.nanmax(np.abs(y))
            return y / m if m > 0 else y
        ax.plot(V, _n(I),  color=FARBE_I,   lw=1.6, label="I(V) (roh, norm.)")
        ax.plot(V, _n(dI), color=FARBE_DI,  lw=1.2, label=f"dI/dV ({abl}, norm.)")
        ax.plot(V, _n(d2), color=FARBE_D2I, lw=1.0, alpha=0.8,
                label=f"d²I/dV² ({abl}, norm.)")
        ax.set_ylabel("normiert (−1 … 1)", fontsize=10)
    else:
        ax.plot(V, I,  color=FARBE_I,   lw=1.6, label="I(V) (roh)")
        ax.plot(V, dI, color=FARBE_DI,  lw=1.2, label=f"dI/dV ({abl})")
        ax.plot(V, d2, color=FARBE_D2I, lw=1.0, alpha=0.8, label=f"d²I/dV² ({abl})")
        ax.set_ylabel("I (A) · dI/dV (A/V) · d²I/dV² (A/V²)", fontsize=10)

    ax.axhline(0, color="black", lw=0.5, zorder=0)
    ax.set_xlabel("Sonden-Bias $V$ (V)", fontsize=11)
    ax.set_title("Rohansicht (ohne Analyse) — I(V), dI/dV, d²I/dV²",
                 fontsize=11, fontweight="bold")
    ax.legend(fontsize=8, framealpha=0.85, loc="best")
    ax.grid(True, alpha=0.25)
    if y_modus == "gemeinsam" and ylim is None and robust_y:
        _robuste_ylim(ax, [I, dI, d2])
    if xlim:
        ax.set_xlim(xlim)
    if ylim:
        ax.set_ylim(ylim)
    _achsen_formatieren(ax)


def _robuste_ylim(ax: plt.Axes, arrays: list, pl: float = 1.0,
                  ph: float = 99.0, rand: float = 0.10) -> None:
    """
    Y-Achsengrenzen nach Perzentilen statt Min/Max setzen.

    Verhindert, dass einzelne Rauschspitzen (typisch bei der 2. Ableitung) die
    Achse aufblähen und die übrigen Kurven zu einer flachen Linie zusammenquetschen.
    """
    werte = np.concatenate([np.asarray(a, dtype=float).ravel() for a in arrays])
    werte = werte[np.isfinite(werte)]
    if werte.size == 0:
        return
    lo = float(np.percentile(werte, pl))
    hi = float(np.percentile(werte, ph))
    if hi > lo:
        s = hi - lo
        ax.set_ylim(lo - rand * s, hi + rand * s)


def _achsen_formatieren(ax: plt.Axes) -> None:
    ax.set_facecolor("#fdfdfd")
    for rand in ax.spines.values():
        rand.set_linewidth(0.6)
        rand.set_color("#aaaaaa")
    ax.tick_params(direction="in", length=4, width=0.6)
