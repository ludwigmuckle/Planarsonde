"""
Darstellung der Langmuirsonden-Ergebnisse (Analyse-Tool)
=========================================================
LangmuirPlotter zeichnet Einzel-Panels auf übergebene Achsen (für die GUI-Tabs)
und bietet eine 2×2-Gesamtübersicht. Alle Panels sind robust gegen NaN-Werte,
fehlende Fits (poly_*=None) und Leermessungen.

Panels / Ansichten:
  • Origin-Kombi   – I(V), dI/dV, d²I/dV² (OriginPro-Stil)
  • I(V) & Fits    – Kennlinie mit Ionen-/Elektronensättigungs-Fit
  • ln(I_e) & T_e  – halblogarithmischer T_e-Fit
  • Diff. Widerstand R_diff(V) = dV/dI (logarithmisch in der Übersicht)
  • Gesamtübersicht – 2×2-Grid (I(V), ln(I_e), R_diff, Plasmadichte-Tafel)

Zusatzfunktionen: stromdichte_plot(), vergleichs_plot(), zeichne_rohansicht().
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Optional

import numpy as np
import matplotlib.pyplot as plt
import matplotlib.gridspec as gridspec

from physics.langmuir_analysis import (
    LangmuirAnalyzer, LangmuirResults, PlasmadichteErgebnis,
    berechne_ableitungen, differentieller_widerstand,
    formatiere_strom, formatiere_widerstand, formatiere_spannung,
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
FARBE_I        = "#111111"
FARBE_DI       = "#e31a1c"
FARBE_D2I      = "#1f6fe0"
FARBE_RDIFF    = "#8856a7"

_VERGLEICH_FARBEN = [
    "#1f77b4", "#ff7f0e", "#2ca02c", "#d62728",
    "#9467bd", "#8c564b", "#e377c2", "#7f7f7f",
]

ORIGIN_MODI   = ("ungefiltert", "roh_abl_glatt", "gefiltert")
ORIGIN_Y_MODI = ("gemeinsam", "normiert")


def _finite(x) -> bool:
    return x is not None and np.isfinite(x)


def _vline(ax, x, **kw) -> None:
    """Vertikale Linie nur zeichnen wenn x endlich ist."""
    if _finite(x):
        ax.axvline(x, **kw)


class LangmuirPlotter:
    """Erzeugt Matplotlib-Abbildungen für Langmuirsonden-Daten."""

    def __init__(self, V, I, analyzer: LangmuirAnalyzer, results: LangmuirResults,
                 label: str = "", plasma_ergebnis: Optional[PlasmadichteErgebnis] = None) -> None:
        self.V = np.asarray(V, dtype=float)
        self.I = np.asarray(I, dtype=float)
        self.az = analyzer
        self.res = results
        self.label = label
        self.plasma = plasma_ergebnis

    # ---- dynamisches Label der geglätteten Kurve (Filter-abhängig) ----------
    def _kurven_label(self) -> str:
        if getattr(self.az, "filter_method", "none") == "none":
            return "Rohdaten (ungefiltert)"
        return f"Geglättet ({self.az.filter_method})"

    # ================================================================== #
    #  Gesamtübersicht (2×2)
    # ================================================================== #

    def build(self, figgroesse: tuple = (14, 10)) -> plt.Figure:
        fig = plt.figure(figsize=figgroesse)
        fig.patch.set_facecolor("#f8f8f8")

        titel = "Langmuirsonde — Gesamtübersicht"
        if self.label:
            titel += f"  |  {self.label}"
        fig.suptitle(titel, fontsize=13, fontweight="bold", y=0.995)

        meta = (f"Ableitung: {self.az.deriv_method}  |  Fenster: {self.az.savgol_window} "
                f"({self.az.win_volt:.2f} V)  |  Flags: {self.res.flags_text()}  |  "
                f"{datetime.now().strftime('%Y-%m-%d %H:%M')}")
        fig.text(0.5, 0.005, meta, ha="center", va="bottom", fontsize=7.5, color="#666666")

        if self.res.leermessung:
            ax = fig.add_subplot(1, 1, 1)
            self._leermessungs_tafel(ax)
            return fig

        gs = gridspec.GridSpec(2, 2, figure=fig, hspace=0.32, wspace=0.24)
        self.draw_iv(fig.add_subplot(gs[0, 0]))
        self.draw_ln_ie(fig.add_subplot(gs[0, 1]))
        self.draw_r_diff(fig.add_subplot(gs[1, 0]), log_y=True)
        self.draw_plasmadichte(fig.add_subplot(gs[1, 1]))
        return fig

    def build_figure(self, **kw):
        return self.build(**kw)

    def speichern(self, pfad, aufloesung: int = 150) -> None:
        fig = None
        try:
            fig = self.build()
            fig.savefig(str(pfad), dpi=aufloesung, bbox_inches="tight",
                        facecolor=fig.get_facecolor())
        finally:
            if fig is not None:
                plt.close(fig)

    def save(self, path, dpi: int = 150) -> None:
        self.speichern(path, dpi)

    # ================================================================== #
    #  Leermessungs-Tafel
    # ================================================================== #

    def _leermessungs_tafel(self, ax) -> None:
        ax.axis("off")
        r = self.res
        txt = (
            "LEERMESSUNG — kein Plasmasignal erkannt\n"
            "──────────────────────────────────────────\n"
            f"Offsetstrom  Ī        =  {formatiere_strom(r.offset_strom, komma=False)}\n"
            f"RMS-Rauschen σ_I      =  {formatiere_strom(r.rms_rauschen, komma=False)}\n"
            f"Peak-to-Peak          =  {formatiere_strom(r.peak_to_peak, komma=False)}\n"
            f"Leckwiderstand R_leck =  {formatiere_widerstand(r.R_leck, komma=False)}"
        )
        ax.text(0.5, 0.5, txt, ha="center", va="center", transform=ax.transAxes,
                fontsize=12, fontfamily="monospace", color="#884400",
                bbox=dict(boxstyle="round,pad=0.8", facecolor="#fff6e6",
                          edgecolor="#cc8800"))
        # Rohkennlinie klein darunter einblenden
        axin = ax.inset_axes([0.15, 0.04, 0.7, 0.30])
        axin.plot(self.V, self.I * 1e6, color=FARBE_ROH, lw=0.8)
        axin.set_xlabel("V (V)", fontsize=7)
        axin.set_ylabel("I (µA)", fontsize=7)
        axin.tick_params(labelsize=6)

    # ================================================================== #
    #  Panel 1 – I(V) & Fits
    # ================================================================== #

    def draw_iv(self, ax, xlim=None, ylim=None) -> None:
        res, V, I = self.res, self.V, self.I
        ax.scatter(V, I * 1e3, s=3, color=FARBE_ROH, alpha=0.45, zorder=1, label="Messpunkte")
        if self.az.I_smooth is not None:
            ax.plot(self.az.V, self.az.I_smooth * 1e3, color=FARBE_GLATT, lw=1.6,
                    zorder=3, label=self._kurven_label())

        # Ionensättigungs-Fit (nur wenn vorhanden)
        if res.poly_ion is not None:
            v_hi = res.V_fl if _finite(res.V_fl) else (res.V_p if _finite(res.V_p) else V.max())
            V_ion = np.linspace(V.min(), v_hi, 300)
            ax.plot(V_ion, np.polyval(res.poly_ion, V_ion) * 1e3,
                    color=FARBE_ION_FIT, lw=1.6, ls="--", zorder=4, label="Ionensättigungs-Fit")
        if res.poly_esat is not None and _finite(res.V_p):
            V_es = np.linspace(res.V_p, V.max(), 300)
            esat_label = ("Elektronenast (ungesättigt)"
                          if "ESAT_UNGESAETTIGT" in res.flags
                          else "Elektronensättigungs-Fit")
            ax.plot(V_es, np.polyval(res.poly_esat, V_es) * 1e3,
                    color=FARBE_ESAT_FIT, lw=1.6, ls="--", zorder=4, label=esat_label)

        _vline(ax, res.V_fl, color=FARBE_VFL, lw=1.2, ls=":",
               label=f"$V_{{fl}}$ = {res.V_fl:.2f} V" if _finite(res.V_fl) else "$V_{fl}$ = —")
        _vline(ax, res.V_p, color=FARBE_VP, lw=1.2, ls=":",
               label=f"$V_p$ = {res.V_p:.2f} V" if _finite(res.V_p) else None)
        _vline(ax, res.V_p_d2, color=FARBE_VP_D2, lw=1.0, ls="-.", alpha=0.7,
               label=f"$V_p$(d²) = {res.V_p_d2:.2f} V" if _finite(res.V_p_d2) else None)
        ax.axhline(0, color="black", lw=0.6, zorder=0)

        txt = (
            f"$V_{{fl}}$ = {formatiere_spannung(res.V_fl, komma=False)}\n"
            f"$V_p$ = {formatiere_spannung(res.V_p, komma=False)}\n"
            f"$T_e$ = {('%.2f eV' % res.T_e) if _finite(res.T_e) else '—'}\n"
            f"$I_{{ion}}$ = {formatiere_strom(res.I_ion_sat, komma=False)}\n"
            f"$I_{{e,sat}}$ = {formatiere_strom(res.I_e_sat, komma=False)}"
        )
        ax.text(0.02, 0.97, txt, transform=ax.transAxes, fontsize=9,
                va="top", bbox=dict(boxstyle="round,pad=0.5", facecolor="lightyellow",
                                    edgecolor="gray", alpha=0.9), zorder=10)

        ax.set_xlabel("Sonden-Bias $V$ (V)", fontsize=11)
        ax.set_ylabel("Sondenstrom $I$ (mA)", fontsize=11)
        ax.set_title("I(V)-Kennlinie", fontsize=11, fontweight="bold")
        ax.legend(loc="lower right", fontsize=7.5, framealpha=0.85)
        ax.grid(True, alpha=0.25)
        if xlim: ax.set_xlim(xlim)
        if ylim: ax.set_ylim(ylim)
        _achsen_formatieren(ax)

    # ================================================================== #
    #  Panel 2 – ln(I_e) & T_e
    # ================================================================== #

    def draw_ln_ie(self, ax) -> None:
        res = self.res
        V_te, ln_Ie = res.V_te_region, res.ln_Ie
        if V_te is None or len(V_te) == 0 or not _finite(res.T_e):
            ax.text(0.5, 0.5, "T_e-Fit nicht verfügbar\n(siehe Flags)", ha="center",
                    va="center", transform=ax.transAxes, color="#999999", style="italic")
            ax.set_title("Elektronentemperatur $T_e$ — —", fontsize=11, fontweight="bold")
            ax.set_xlabel("Sonden-Bias $V$ (V)", fontsize=11)
            ax.set_ylabel(r"$\ln(I_e/\mathrm{A})$", fontsize=11)
            _achsen_formatieren(ax)
            return

        ax.scatter(V_te, ln_Ie, s=8, color=FARBE_LN_IE, alpha=0.7, zorder=2,
                   label=r"$\ln(I_e/\mathrm{A})$")
        r2 = res.te_r2
        V_l = np.linspace(V_te.min(), V_te.max(), 300)
        te_err = f" ± {res.T_e_err:.2f}" if _finite(res.T_e_err) else ""
        ax.plot(V_l, np.polyval(res.poly_te, V_l), color=FARBE_TE_FIT, lw=2.0, zorder=3,
                label=f"Fit: $T_e$ = {res.T_e:.2f}{te_err} eV   $R^2$ = {r2:.3f}   N = {len(V_te)}")
        _vline(ax, res.V_fl, color=FARBE_VFL, lw=1.1, ls=":", alpha=0.8)
        _vline(ax, res.V_p, color=FARBE_VP, lw=1.1, ls=":", alpha=0.8)

        ax.set_xlabel("Sonden-Bias $V$ (V)", fontsize=11)
        ax.set_ylabel(r"$\ln(I_e/\mathrm{A})$", fontsize=11)
        ax.set_title(f"Elektronentemperatur $T_e$ = {res.T_e:.2f} eV   ($R^2$ = {r2:.3f})",
                     fontsize=11, fontweight="bold")
        ax.legend(fontsize=8, framealpha=0.85)
        ax.grid(True, alpha=0.25)
        _achsen_formatieren(ax)

    # ================================================================== #
    #  Panel 3 – Differentieller Widerstand R_diff(V) = dV/dI
    # ================================================================== #

    def draw_r_diff(self, ax, log_y: bool = False, xlim=None, ylim=None) -> None:
        res = self.res
        V = self.az.V
        R = self.az.R_diff if self.az.R_diff is not None else differentieller_widerstand(self.az.dIdV)

        endlich = R[np.isfinite(R)]
        gross = len(endlich) > 0 and np.nanmedian(np.abs(endlich)) > 1000.0
        faktor = 1e-3 if gross else 1.0
        einheit = "kΩ" if gross else "Ω"
        R_plot = R * faktor
        if log_y:
            R_plot = np.where(R_plot > 0, R_plot, np.nan)

        ax.plot(V, R_plot, color=FARBE_RDIFF, lw=1.5, label=r"$R_{\mathrm{diff}} = dV/dI$")
        if not log_y:
            ax.axhline(0, color="black", lw=0.5, zorder=0)

        if _finite(res.V_fl):
            maske = (V >= res.V_fl) & np.isfinite(R) & (R > 0)
        else:
            maske = np.isfinite(R) & (R > 0)
        if maske.sum() > 0:
            idx = np.where(maske)[0][int(np.argmin(R[maske]))]
            ax.scatter([V[idx]], [R_plot[idx]], color=FARBE_VP, s=55, zorder=5,
                       label=f"Min → $V_p$ = {V[idx]:.2f} V")

        _vline(ax, res.V_p, color=FARBE_VP, lw=1.2, ls=":", alpha=0.8)
        _vline(ax, res.V_fl, color=FARBE_VFL, lw=1.1, ls=":", alpha=0.8)

        if _finite(res.R_diff_min):
            ax.text(0.02, 0.95,
                    f"$R_{{diff,min}}$ = {formatiere_widerstand(res.R_diff_min, komma=False)}\n"
                    f"$R_{{diff}}(V_{{fl}})$ = {formatiere_widerstand(res.R_diff_vfl, komma=False)}",
                    transform=ax.transAxes, fontsize=9, va="top",
                    bbox=dict(boxstyle="round,pad=0.4", facecolor="lightyellow",
                              edgecolor="gray", alpha=0.9))

        if log_y:
            ax.set_yscale("log")
        elif maske.sum() > 0 and ylim is None:
            r_rel = R_plot[maske]
            r_rel = r_rel[np.isfinite(r_rel)]
            if len(r_rel) > 0:
                unten = min(0.0, float(np.nanpercentile(r_rel, 1)))
                oben = float(np.nanpercentile(r_rel, 95))
                if oben > unten:
                    ax.set_ylim(unten, oben * 1.2)

        ax.set_xlabel("Sonden-Bias $V$ (V)", fontsize=11)
        ax.set_ylabel(f"$R_{{\\mathrm{{diff}}}}$ ({einheit})", fontsize=11)
        ax.set_title("Differentieller Widerstand  $R_{\\mathrm{diff}} = dV/dI$",
                     fontsize=11, fontweight="bold")
        ax.legend(fontsize=8, framealpha=0.85)
        ax.grid(True, alpha=0.25, which="both")
        if xlim: ax.set_xlim(xlim)
        if ylim: ax.set_ylim(ylim)
        _achsen_formatieren(ax)

    # ================================================================== #
    #  Origin-Kombiplot
    # ================================================================== #

    def draw_origin_kombi(self, ax, modus="gefiltert", y_modus="gemeinsam",
                          deriv_window=None, deriv_polyorder=3,
                          overlay_ungefiltert=False, robust_y=False,
                          xlim=None, ylim=None) -> list:
        if modus not in ORIGIN_MODI:
            raise ValueError(f"modus muss einer von {ORIGIN_MODI} sein.")
        if y_modus not in ORIGIN_Y_MODI:
            raise ValueError(f"y_modus muss einer von {ORIGIN_Y_MODI} sein.")

        V = self.az.V
        I_roh = self.az.I
        I_glatt = self.az.I_smooth
        res = self.res
        roh_label = "I(V) (roh)"

        if modus == "ungefiltert":
            I_kurve = I_roh
            dI, d2I = berechne_ableitungen(V, I_roh, "gradient")
            kurven_label = "I(V) (roh)"
        elif modus == "roh_abl_glatt":
            I_kurve = I_roh
            if deriv_window and deriv_window >= 5:
                dI, d2I = berechne_ableitungen(V, I_roh, "savgol",
                                               savgol_window=deriv_window,
                                               savgol_polyorder=deriv_polyorder)
            else:
                dI, d2I = berechne_ableitungen(V, I_roh, "gradient")
            kurven_label = "I(V) (roh)"
        else:  # gefiltert
            I_kurve = I_glatt
            dI, d2I = self.az.dIdV, self.az.d2IdV2
            # Label dynamisch: bei Filter none ist die „gefilterte" Kurve = Rohdaten
            kurven_label = self._kurven_label()

        def _plot(arr_label_color):
            for arr, lbl, col, lw, z, al in arr_label_color:
                ax.plot(V, arr, color=col, lw=lw, zorder=z, alpha=al, label=lbl)

        if y_modus == "gemeinsam":
            serien = [(I_kurve, kurven_label, FARBE_I, 1.6, 3, 1.0),
                      (dI, "dI/dV", FARBE_DI, 1.2, 2, 1.0),
                      (d2I, "d²I/dV²", FARBE_D2I, 1.0, 1, 0.85)]
            if overlay_ungefiltert and modus == "gefiltert":
                serien.append((I_roh, "I(V) ungefiltert", FARBE_ROH, 0.8, 0, 0.5))
            _plot(serien)
            ax.set_ylabel("I (A) · dI/dV (A/V) · d²I/dV² (A/V²)", fontsize=10)
        else:
            def _n(y):
                m = np.nanmax(np.abs(y)); return y / m if m > 0 else y
            serien = [(_n(I_kurve), kurven_label + " (norm.)", FARBE_I, 1.6, 3, 1.0),
                      (_n(dI), "dI/dV (norm.)", FARBE_DI, 1.2, 2, 1.0),
                      (_n(d2I), "d²I/dV² (norm.)", FARBE_D2I, 1.0, 1, 0.85)]
            if overlay_ungefiltert and modus == "gefiltert":
                serien.append((_n(I_roh), "I(V) ungefiltert (norm.)", FARBE_ROH, 0.8, 0, 0.5))
            _plot(serien)
            ax.set_ylabel("normiert (−1 … 1)", fontsize=10)

        ax.axhline(0, color="black", lw=0.5, zorder=0)
        _vline(ax, res.V_fl, color=FARBE_VFL, lw=1.0, ls=":", alpha=0.8,
               label=f"$V_{{fl}}$ = {res.V_fl:.2f} V" if _finite(res.V_fl) else None)
        _vline(ax, res.V_p, color=FARBE_VP, lw=1.0, ls=":", alpha=0.8,
               label=f"$V_p$ = {res.V_p:.2f} V" if _finite(res.V_p) else None)
        _vline(ax, res.V_p_d2, color=FARBE_VP_D2, lw=0.9, ls="-.", alpha=0.6)

        ax.set_xlabel("Sonden-Bias $V$ (V)", fontsize=11)
        ax.set_title(f"Origin-Kombi — I(V), dI/dV, d²I/dV²  [{modus} / {y_modus}]",
                     fontsize=11, fontweight="bold")
        ax.legend(fontsize=8, framealpha=0.85, loc="best")
        ax.grid(True, alpha=0.25)
        if y_modus == "gemeinsam" and ylim is None and robust_y:
            _robuste_ylim(ax, [I_kurve, dI, d2I])
        if xlim: ax.set_xlim(xlim)
        if ylim: ax.set_ylim(ylim)
        _achsen_formatieren(ax)
        return [ax]

    # ================================================================== #
    #  Panel 4 – Plasmadichte-Tafel
    # ================================================================== #

    def draw_plasmadichte(self, ax) -> None:
        ax.set_facecolor("#f8f8f8")
        for spine in ax.spines.values():
            spine.set_visible(False)
        ax.set_xticks([]); ax.set_yticks([])
        ax.set_title("Plasmadichte $n_e$  (Bohm-Kriterium)", fontsize=11, fontweight="bold")

        if self.plasma is None:
            ax.text(0.5, 0.5,
                    "Plasmadichte nicht berechnet.\n"
                    "Sondenoberfläche und Gas im Menü »Plasma« eingeben,\n"
                    "dann »Plasmadichte berechnen« drücken.",
                    ha="center", va="center", transform=ax.transAxes,
                    fontsize=10, color="#999999", style="italic")
            return

        p = self.plasma
        n_e_err = f"\n       ± {p.n_e_err_m3:.2e} m⁻³" if np.isfinite(p.n_e_err_m3) else ""
        if np.isfinite(p.n_e_aus_esat_m3):
            quercheck = f"\n$n_e$(I_e_sat) = {p.n_e_aus_esat_m3:.3e} m⁻³"
            if getattr(p, "esat_unzuverlaessig", False):
                quercheck += "\n   ⚠ unzuverlässig (keine Sättigung)"
        else:
            quercheck = ""
        links = ("Ergebnisse\n─────────────────────────────\n"
                 f"$n_e$  =  {p.n_e_m3:.4e}  m⁻³{n_e_err}\n"
                 f"$n_e$  =  {p.n_e_cm3:.4e}  cm⁻³\n\n"
                 f"$v_{{Bohm}}$  =  {p.v_bohm:.0f}  m/s{quercheck}")
        rechts = ("Verwendete Parameter\n─────────────────────────────\n"
                  f"Gas:       {p.gas}\n"
                  f"$T_e$:       {p.T_e_eV:.2f} eV\n"
                  f"$I_{{ion}}$:    {formatiere_strom(p.I_ion_sat, komma=False)}\n"
                  f"$A_{{Sonde}}$:  {p.A_m2 * 1e6:.4g} mm²\n"
                  f"$m_i$:      {p.m_i_kg / 1.66054e-27:.3g} amu")
        ax.plot([0.5, 0.5], [0.05, 0.95], color="#cccccc", lw=1.0, transform=ax.transAxes)
        ax.text(0.03, 0.95, links, transform=ax.transAxes, fontsize=9.5, va="top",
                fontfamily="monospace", color="#003366", linespacing=1.6)
        ax.text(0.53, 0.95, rechts, transform=ax.transAxes, fontsize=9.5, va="top",
                fontfamily="monospace", color="#333333", linespacing=1.6)


# ====================================================================== #
#  Modul-Funktionen
# ====================================================================== #

def stromdichte_plot(datensaetze: list[dict], figgroesse: tuple = (10, 6)) -> plt.Figure:
    fig, ax = plt.subplots(figsize=figgroesse)
    fig.patch.set_facecolor("#f8f8f8")
    for idx, ds in enumerate(datensaetze):
        farbe = _VERGLEICH_FARBEN[idx % len(_VERGLEICH_FARBEN)]
        V, I, A = ds["V"], ds["I"], ds["flaeche_m2"]
        lbl = ds.get("label", f"Sonde {idx + 1}")
        I_s = ds.get("I_smooth", None)
        ax.scatter(V, (I / A) * 0.1, s=4, color=farbe, alpha=0.35, zorder=1)
        ax.plot(V, ((I_s if I_s is not None else I) / A) * 0.1, color=farbe, lw=2.0,
                zorder=3, label=lbl)
    ax.axhline(0, color="black", lw=0.7)
    ax.set_xlabel("Sonden-Bias $V$ (V)", fontsize=12)
    ax.set_ylabel("Stromdichte $J$ (mA/cm²)", fontsize=12)
    ax.set_title("Stromdichte-Kennlinien J(V) — Sondenvergleich", fontsize=13, fontweight="bold")
    ax.legend(fontsize=9, framealpha=0.9)
    ax.grid(True, alpha=0.25)
    _achsen_formatieren(ax)
    fig.text(0.5, 0.002, f"Erstellt: {datetime.now().strftime('%Y-%m-%d %H:%M')}",
             ha="center", fontsize=7.5, color="#666666")
    fig.tight_layout()
    return fig


def vergleichs_plot(datensaetze: list[dict], figgroesse: tuple = (10, 6),
                    einheit: str = "mA") -> plt.Figure:
    fig, ax = plt.subplots(figsize=figgroesse)
    fig.patch.set_facecolor("#f8f8f8")
    faktor = 1e3 if einheit == "mA" else 1e6
    for idx, ds in enumerate(datensaetze):
        farbe = _VERGLEICH_FARBEN[idx % len(_VERGLEICH_FARBEN)]
        V, I = ds["V"], ds["I"]
        lbl = ds.get("label", f"Sonde {idx + 1}")
        I_s = ds.get("I_smooth", None)
        ax.scatter(V, I * faktor, s=4, color=farbe, alpha=0.30, zorder=1)
        ax.plot(V, (I_s if I_s is not None else I) * faktor, color=farbe, lw=2.0,
                zorder=3, label=lbl)
    ax.axhline(0, color="black", lw=0.7)
    ax.set_xlabel("Sonden-Bias $V$ (V)", fontsize=12)
    ax.set_ylabel(f"Sondenstrom $I$ ({einheit})", fontsize=12)
    ax.set_title("I(V)-Kennlinien — Vergleich", fontsize=13, fontweight="bold")
    ax.legend(fontsize=9, framealpha=0.9)
    ax.grid(True, alpha=0.25)
    _achsen_formatieren(ax)
    fig.text(0.5, 0.002, f"Erstellt: {datetime.now().strftime('%Y-%m-%d %H:%M')}",
             ha="center", fontsize=7.5, color="#666666")
    fig.tight_layout()
    return fig


def zeichne_rohansicht(ax, V, I, y_modus="gemeinsam", deriv_window=None,
                       deriv_polyorder=3, robust_y=False, xlim=None, ylim=None) -> None:
    """Rohansicht OHNE Analyse: I(V) + 1. und 2. Ableitung."""
    V = np.asarray(V, dtype=float)
    I = np.asarray(I, dtype=float)
    if deriv_window and deriv_window >= 5:
        dI, d2 = berechne_ableitungen(V, I, "savgol", savgol_window=deriv_window,
                                      savgol_polyorder=deriv_polyorder)
        abl = "geglättet"
    else:
        dI, d2 = berechne_ableitungen(V, I, "gradient")
        abl = "roh"
    if y_modus == "normiert":
        def _n(y):
            m = np.nanmax(np.abs(y)); return y / m if m > 0 else y
        ax.plot(V, _n(I), color=FARBE_I, lw=1.6, label="I(V) (roh, norm.)")
        ax.plot(V, _n(dI), color=FARBE_DI, lw=1.2, label=f"dI/dV ({abl}, norm.)")
        ax.plot(V, _n(d2), color=FARBE_D2I, lw=1.0, alpha=0.8, label=f"d²I/dV² ({abl}, norm.)")
        ax.set_ylabel("normiert (−1 … 1)", fontsize=10)
    else:
        ax.plot(V, I, color=FARBE_I, lw=1.6, label="I(V) (roh)")
        ax.plot(V, dI, color=FARBE_DI, lw=1.2, label=f"dI/dV ({abl})")
        ax.plot(V, d2, color=FARBE_D2I, lw=1.0, alpha=0.8, label=f"d²I/dV² ({abl})")
        ax.set_ylabel("I (A) · dI/dV (A/V) · d²I/dV² (A/V²)", fontsize=10)
    ax.axhline(0, color="black", lw=0.5, zorder=0)
    ax.set_xlabel("Sonden-Bias $V$ (V)", fontsize=11)
    ax.set_title("Rohansicht (ohne Analyse) — I(V), dI/dV, d²I/dV²", fontsize=11, fontweight="bold")
    ax.legend(fontsize=8, framealpha=0.85, loc="best")
    ax.grid(True, alpha=0.25)
    if y_modus == "gemeinsam" and ylim is None and robust_y:
        _robuste_ylim(ax, [I, dI, d2])
    if xlim: ax.set_xlim(xlim)
    if ylim: ax.set_ylim(ylim)
    _achsen_formatieren(ax)


def _robuste_ylim(ax, arrays, pl=1.0, ph=99.0, rand=0.10) -> None:
    werte = np.concatenate([np.asarray(a, dtype=float).ravel() for a in arrays])
    werte = werte[np.isfinite(werte)]
    if werte.size == 0:
        return
    lo = float(np.percentile(werte, pl)); hi = float(np.percentile(werte, ph))
    if hi > lo:
        s = hi - lo
        ax.set_ylim(lo - rand * s, hi + rand * s)


def _achsen_formatieren(ax) -> None:
    ax.set_facecolor("#fdfdfd")
    for rand in ax.spines.values():
        rand.set_linewidth(0.6)
        rand.set_color("#aaaaaa")
    ax.tick_params(direction="in", length=4, width=0.6)
