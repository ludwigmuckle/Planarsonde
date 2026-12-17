"""
Automatisierte Tests für das Langmuir-Analyse-Tool (v2)
========================================================
Eigenständig lauffähig – benötigt KEIN pytest:

    cd langmuir_analysis_tool_v2
    python tests/test_analyse.py

Getestet wird auf synthetischen Kennlinien:
  • ideale Kennlinie
  • verrauschte Kennlinie mit Serienwiderstand ~200 Ω
  • CSV mit doppelten V-Werten und Hin-/Rück-Sweep (Hysterese)

Geprüft:
  • ungefilterter Modus ("none") und gefilterte Modi laufen fehlerfrei
  • V_fl, V_p (beide Methoden), T_e, R_diff_min, n_e innerhalb Toleranzen
  • alle Matplotlib-Figuren lassen sich headless erzeugen und speichern
"""

from __future__ import annotations

import os
import sys
import tempfile
import traceback
from pathlib import Path

import numpy as np

# Windows-Konsole (cp1252) auf UTF-8 umstellen, damit Ω/²/✓ nicht crashen
try:
    sys.stdout.reconfigure(encoding="utf-8")   # type: ignore[attr-defined]
    sys.stderr.reconfigure(encoding="utf-8")   # type: ignore[attr-defined]
except Exception:
    pass

# Headless-Backend erzwingen, BEVOR pyplot importiert wird
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

# Projektwurzel (das Tool-Verzeichnis) in den Importpfad aufnehmen
_HIER = Path(__file__).resolve().parent
_WURZEL = _HIER.parent
sys.path.insert(0, str(_WURZEL))

from physics.langmuir_analysis import (          # noqa: E402
    LangmuirAnalyzer, berechne_plasmadichte, FILTER_METHODS,
    berechne_ableitungen, differentieller_widerstand, korrigiere_strom,
    resample_aequidistant, plausibilitaet_pruefen, LangmuirResults,
)
from visualization.plotter import (               # noqa: E402
    LangmuirPlotter, stromdichte_plot, vergleichs_plot,
)
from utils.csv_loader import csv_laden            # noqa: E402


# ---------------------------------------------------------------------------- #
#  Synthetische Kennlinien
# ---------------------------------------------------------------------------- #

def synth_iv(
    v_start=-40.0, v_stop=40.0, n=1600,
    v_fl=2.0, v_p=10.0, T_e=3.0,
    i_ion_sat=-5e-3, i_e_sat=50e-3,
    rausch=0.0, seed=1, r_serie=0.0,
):
    """
    Erzeugt eine realistische Langmuir-Kennlinie (dasselbe Modell wie der
    MockInstrument-Simulator). Optional mit Serienwiderstand r_serie.
    """
    rng = np.random.default_rng(seed)
    V_probe = np.linspace(v_start, v_stop, n)

    I_ion = i_ion_sat * (1.0 - 0.004 * (V_probe - v_fl))
    I_e = np.where(
        V_probe < v_p,
        i_e_sat * np.exp(np.clip((V_probe - v_p) / T_e, -80, 0)),
        i_e_sat * (1.0 + 0.012 * (V_probe - v_p)),
    )
    I = I_ion + I_e
    if rausch > 0:
        I = I + rng.normal(0.0, rausch * abs(i_ion_sat), n)

    # Serienwiderstand: gemessene Klemmenspannung = Sondenspannung + I·R_s
    if r_serie > 0:
        V_app = V_probe + I * r_serie
        ordnung = np.argsort(V_app)
        return V_app[ordnung], I[ordnung]
    return V_probe, I


# ---------------------------------------------------------------------------- #
#  Mini-Test-Framework
# ---------------------------------------------------------------------------- #

_FEHLER: list[str] = []
_OK = 0


def pruefe(bedingung: bool, nachricht: str) -> None:
    global _OK
    if bedingung:
        _OK += 1
    else:
        _FEHLER.append(nachricht)
        print(f"   ✗ FEHLGESCHLAGEN: {nachricht}")


def nahe(a, b, rel=0.2, abs_=0.0):
    return abs(a - b) <= max(abs_, rel * abs(b))


# ---------------------------------------------------------------------------- #
#  Test 1 – Alle Filtermodi laufen fehlerfrei (inkl. "none")
# ---------------------------------------------------------------------------- #

def test_filtermodi():
    print("\n[Test 1] Alle Filtermethoden laufen durch (inkl. 'none')")
    V, I = synth_iv(rausch=0.03, seed=7)
    for fm in FILTER_METHODS:
        try:
            az = LangmuirAnalyzer(V, I, filter_method=fm, savgol_window=31,
                                  ion_fit_range=(-40, -25))
            res = az.analyze()
            pruefe(np.isfinite(res.T_e) and res.T_e > 0,
                   f"Filter '{fm}': T_e endlich & > 0")
        except Exception as e:
            pruefe(False, f"Filter '{fm}' warf Ausnahme: {e}")


# ---------------------------------------------------------------------------- #
#  Test 2 – Ideale Kennlinie: Parameter innerhalb Toleranz
# ---------------------------------------------------------------------------- #

def test_ideal():
    print("\n[Test 2] Ideale Kennlinie — Parameter-Rückgewinnung")
    V, I = synth_iv(rausch=0.0)
    az = LangmuirAnalyzer(V, I, filter_method="savgol", savgol_window=21,
                          ion_fit_range=(-40, -25))
    res = az.analyze()

    print(f"   V_fl={res.V_fl:.2f}  V_p={res.V_p:.2f}  V_p(d²)="
          f"{res.V_p_d2}  T_e={res.T_e:.2f}  R_diff_min={res.R_diff_min:.1f}Ω")

    pruefe(2.0 <= res.V_fl <= 4.5, f"V_fl plausibel (erhalten {res.V_fl:.2f})")
    pruefe(nahe(res.V_p, 10.0, abs_=1.5), f"V_p ≈ 10 (erhalten {res.V_p:.2f})")
    pruefe(res.V_p_d2 is not None and nahe(res.V_p_d2, 10.0, abs_=2.0),
           f"V_p(d²) ≈ 10 (erhalten {res.V_p_d2})")
    pruefe(nahe(res.T_e, 3.0, rel=0.25), f"T_e ≈ 3 eV (erhalten {res.T_e:.2f})")

    # Auto-Ionenbereich (ion_fit_range=None) muss einen negativen I_ion_sat liefern
    res_auto = LangmuirAnalyzer(V, I, filter_method="savgol",
                                ion_fit_range=None).analyze()
    pruefe(res_auto.I_ion_sat < 0,
           f"Auto-Ionenbereich liefert negativen I_ion_sat "
           f"(erhalten {res_auto.I_ion_sat*1e3:.3f} mA)")
    pruefe(nahe(res_auto.T_e, 3.0, rel=0.3),
           f"Auto-Modus: T_e ≈ 3 eV (erhalten {res_auto.T_e:.2f})")
    pruefe(nahe(res.I_ion_sat, -5e-3, rel=0.35),
           f"I_ion_sat ≈ -5 mA (erhalten {res.I_ion_sat*1e3:.2f} mA)")
    pruefe(np.isfinite(res.R_diff_min) and res.R_diff_min > 0,
           f"R_diff_min endlich & > 0 (erhalten {res.R_diff_min:.1f}Ω)")
    pruefe(np.isfinite(res.te_r2) and res.te_r2 > 0.9,
           f"T_e-Fit R² > 0.9 (erhalten {res.te_r2:.4f})")


# ---------------------------------------------------------------------------- #
#  Test 3 – Serienwiderstand ~200 Ω hebt R_diff_min an
# ---------------------------------------------------------------------------- #

def test_serienwiderstand():
    print("\n[Test 3] Verrauschte Kennlinie mit Serienwiderstand ~200 Ω")
    V0, I0 = synth_iv(rausch=0.02, seed=3, r_serie=0.0)
    az0 = LangmuirAnalyzer(V0, I0, filter_method="savgol", savgol_window=31,
                           ion_fit_range=(-40, -25))
    res0 = az0.analyze()

    Vs, Is = synth_iv(rausch=0.02, seed=3, r_serie=200.0)
    azs = LangmuirAnalyzer(Vs, Is, filter_method="savgol", savgol_window=31,
                           ion_fit_range=(-40, -25), resample=True)
    ress = azs.analyze()

    print(f"   R_diff_min ohne R_s = {res0.R_diff_min:.1f}Ω   "
          f"mit 200Ω = {ress.R_diff_min:.1f}Ω")
    pruefe(np.isfinite(ress.R_diff_min) and ress.R_diff_min > 0,
           "R_diff_min (mit R_s) endlich & > 0")
    pruefe(ress.R_diff_min > res0.R_diff_min * 1.5,
           f"Serienwiderstand hebt R_diff_min deutlich an "
           f"({res0.R_diff_min:.0f} → {ress.R_diff_min:.0f} Ω)")
    pruefe(100.0 <= ress.R_diff_min <= 400.0,
           f"R_diff_min nahe R_s=200Ω (erhalten {ress.R_diff_min:.0f}Ω)")


# ---------------------------------------------------------------------------- #
#  Test 4 – Plasmadichte
# ---------------------------------------------------------------------------- #

def test_plasmadichte():
    print("\n[Test 4] Plasmadichte (Bohm-Kriterium)")
    V, I = synth_iv(rausch=0.0)
    az = LangmuirAnalyzer(V, I, filter_method="savgol", ion_fit_range=(-40, -25))
    res = az.analyze()
    pd = berechne_plasmadichte(res, A_mm2=10.0, gas="Argon")
    print(f"   n_e = {pd.n_e_m3:.3e} m⁻³   v_Bohm = {pd.v_bohm:.0f} m/s   "
          f"n_e(I_e_sat) = {pd.n_e_aus_esat_m3:.3e} m⁻³")
    pruefe(np.isfinite(pd.n_e_m3) and pd.n_e_m3 > 0, "n_e endlich & > 0")
    pruefe(1e15 <= pd.n_e_m3 <= 1e22,
           f"n_e in plausibler Größenordnung (erhalten {pd.n_e_m3:.2e} m⁻³)")
    pruefe(pd.v_bohm > 0, "v_Bohm > 0")
    pruefe(np.isfinite(pd.n_e_aus_esat_m3) and pd.n_e_aus_esat_m3 > 0,
           "Vergleichsdichte n_e(I_e_sat) endlich & > 0")


# ---------------------------------------------------------------------------- #
#  Test 5 – CSV mit doppelten V-Werten und Hin-/Rück-Sweep
# ---------------------------------------------------------------------------- #

def test_csv_hysterese():
    print("\n[Test 5] CSV-Loader: doppelte V-Werte + Hin-/Rück-Sweep")
    # Hin (steigend) + Rück (fallend) → Hysterese, mit exakt doppelten V-Werten
    V_hin = np.linspace(-40, 40, 400)
    V_rueck = np.linspace(40, -40, 400)
    def modell(v):
        _V, _I = synth_iv(v_start=v.min(), v_stop=v.max(), n=len(v))
        return np.interp(v, _V, _I)
    I_hin = modell(V_hin)
    I_rueck = modell(V_rueck) + 1e-4   # leichte Hysterese-Verschiebung

    tmp = Path(tempfile.gettempdir()) / "test_hysterese.csv"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write("# Testdatei Hysterese\n")
        f.write("spannung_V,strom_A\n")
        for v, i in zip(np.r_[V_hin, V_rueck], np.r_[I_hin, I_rueck]):
            f.write(f"{v:.6f},{i:.8e}\n")

    # "alle" – Hin + Rück, doppelte V gemittelt
    V, I, meta = csv_laden(tmp, sweep_richtung="alle")
    print(f"   meta: hysterese={meta['hysterese']}  n_hin={meta['n_hin']}  "
          f"n_rueck={meta['n_rueck']}  n_punkte={meta['n_punkte']}")
    pruefe(meta["hysterese"] is True, "Hysterese erkannt")
    pruefe(meta["n_hin"] > 100 and meta["n_rueck"] > 100,
           "Hin- und Rück-Segment sinnvoll aufgeteilt")
    pruefe(np.all(np.diff(V) > 0),
           "nach Mittelung: V streng monoton steigend (keine Duplikate)")

    # "hin" und "rueck" einzeln ladbar
    Vh, Ih, mh = csv_laden(tmp, sweep_richtung="hin")
    Vr, Ir, mr = csv_laden(tmp, sweep_richtung="rueck")
    pruefe(len(Vh) > 100, "Nur-Hin-Sweep ladbar")
    pruefe(len(Vr) > 100, "Nur-Rück-Sweep ladbar")
    pruefe(np.all(np.diff(Vh) > 0) and np.all(np.diff(Vr) > 0),
           "Hin- und Rück-Sweep jeweils monoton nach Sortierung")

    # Analyse auf geladenen Daten muss durchlaufen
    az = LangmuirAnalyzer(V, I, filter_method="savgol", ion_fit_range=(-40, -25))
    res = az.analyze()
    pruefe(np.isfinite(res.T_e) and res.T_e > 0, "Analyse der geladenen Daten OK")

    try:
        os.remove(tmp)
    except OSError:
        pass


# ---------------------------------------------------------------------------- #
#  Test 6 – Strom-Korrektur & Resampling (Hilfsfunktionen)
# ---------------------------------------------------------------------------- #

def test_korrektur_resample():
    print("\n[Test 6] Strom-Korrektur & Resampling")
    V = np.linspace(-10, 10, 101)
    I = np.full_like(V, 1e-3)
    I_korr = korrigiere_strom(V, I, i_offset=1e-3)
    pruefe(np.allclose(I_korr, 0.0, atol=1e-12), "Offset-Korrektur zieht I_0 ab")

    I2 = np.zeros_like(V)
    I_leck = korrigiere_strom(V, I2, r_leak=1000.0)
    pruefe(np.isclose(I_leck[-1], -10.0 / 1000.0),
           "Leckwiderstand zieht V/R_leck ab")

    Vne = np.array([0.0, 0.1, 0.5, 1.0, 2.0])
    Ine = np.array([0.0, 1.0, 2.0, 3.0, 4.0])
    Vr, Ir = resample_aequidistant(Vne, Ine, n=5)
    pruefe(np.allclose(np.diff(Vr), np.diff(Vr)[0]),
           "Resampling erzeugt äquidistantes V-Gitter")


# ---------------------------------------------------------------------------- #
#  Test 7 – Alle Figuren headless erzeugen und speichern
# ---------------------------------------------------------------------------- #

def test_figuren():
    print("\n[Test 7] Alle Matplotlib-Figuren headless erzeugen & speichern")
    V, I = synth_iv(rausch=0.02, seed=9)
    az = LangmuirAnalyzer(V, I, filter_method="savgol", savgol_window=31,
                          ion_fit_range=(-40, -25))
    res = az.analyze()
    pd = berechne_plasmadichte(res, A_mm2=12.5, gas="Argon")
    plotter = LangmuirPlotter(V, I, az, res, label="Test", plasma_ergebnis=pd)

    tmpdir = Path(tempfile.mkdtemp(prefix="lpm_fig_"))

    # 1) Gesamtübersicht (4-Panel)
    try:
        plotter.speichern(tmpdir / "uebersicht.png", aufloesung=80)
        pruefe((tmpdir / "uebersicht.png").exists(), "4-Panel-Übersicht gespeichert")
    except Exception as e:
        pruefe(False, f"4-Panel-Übersicht warf Ausnahme: {e}")

    # 2) Einzel-Panels auf eigenen Achsen
    for name, zeichner in [
        ("iv",      plotter.draw_iv),
        ("ln_ie",   plotter.draw_ln_ie),
        ("r_diff",  plotter.draw_r_diff),
        ("plasma",  plotter.draw_plasmadichte),
    ]:
        try:
            fig, ax = plt.subplots(figsize=(7, 5))
            zeichner(ax)
            fig.savefig(tmpdir / f"panel_{name}.png", dpi=80)
            plt.close(fig)
            pruefe((tmpdir / f"panel_{name}.png").exists(), f"Panel '{name}' gespeichert")
        except Exception as e:
            pruefe(False, f"Panel '{name}' warf Ausnahme: {e}")

    # 3) Origin-Kombi in allen Modus-Kombinationen
    from visualization.plotter import ORIGIN_MODI, ORIGIN_Y_MODI
    for modus in ORIGIN_MODI:
        for ymod in ORIGIN_Y_MODI:
            try:
                fig, ax = plt.subplots(figsize=(7, 5))
                plotter.draw_origin_kombi(ax, modus=modus, y_modus=ymod,
                                          deriv_window=15, overlay_ungefiltert=True)
                fig.savefig(tmpdir / f"origin_{modus}_{ymod}.png", dpi=70)
                plt.close(fig)
                pruefe(True, f"Origin-Kombi [{modus}/{ymod}]")
            except Exception as e:
                pruefe(False, f"Origin-Kombi [{modus}/{ymod}] warf Ausnahme: {e}")

    # 4) R_diff mit log-Achse
    try:
        fig, ax = plt.subplots(figsize=(7, 5))
        plotter.draw_r_diff(ax, log_y=True)
        fig.savefig(tmpdir / "r_diff_log.png", dpi=70)
        plt.close(fig)
        pruefe(True, "R_diff mit log-Y-Achse")
    except Exception as e:
        pruefe(False, f"R_diff log warf Ausnahme: {e}")

    # 5) Vergleich + Stromdichte
    try:
        ds = [{"V": V, "I": I, "label": "A", "I_smooth": az.I_smooth,
               "flaeche_m2": 12.5e-6}]
        fig = vergleichs_plot(ds); fig.savefig(tmpdir / "vergleich.png", dpi=70)
        plt.close(fig)
        fig = stromdichte_plot(ds); fig.savefig(tmpdir / "stromdichte.png", dpi=70)
        plt.close(fig)
        pruefe(True, "Vergleichs- und Stromdichte-Plot")
    except Exception as e:
        pruefe(False, f"Vergleich/Stromdichte warf Ausnahme: {e}")

    print(f"   Figuren abgelegt in: {tmpdir}")


# ---------------------------------------------------------------------------- #
#  Test 8 – Plausibilitätsprüfung
# ---------------------------------------------------------------------------- #

def test_plausibilitaet():
    print("\n[Test 8] Plausibilitätsprüfung (warnt, korrigiert nicht)")
    # saubere ideale Kennlinie → keine Hinweise
    V, I = synth_iv(rausch=0.0)
    res = LangmuirAnalyzer(V, I, filter_method="savgol",
                           ion_fit_range=(-40, -25)).analyze()
    hinweise = plausibilitaet_pruefen(res)
    print(f"   ideal: {len(hinweise)} Hinweise")
    pruefe(len(hinweise) == 0, f"Ideale Kennlinie ohne Plausibilitäts-Hinweis (erhalten {hinweise})")

    # pathologische Ergebnisse von Hand konstruieren
    def mach_res(**kw):
        basis = dict(
            V_fl=0.0, V_p=5.0, T_e=3.0, I_ion_sat=-5e-3, I_e_sat=50e-3,
            poly_ion=np.array([0.0, 0.0]), poly_esat=None,
            poly_te=np.array([1 / 3, 0.0]), ln_Ie=np.array([0.0]),
            V_te_region=np.array([0.0]), V_p_d2=5.0, te_r2=0.99,
        )
        basis.update(kw)
        return LangmuirResults(**basis)

    pruefe(len(plausibilitaet_pruefen(mach_res(I_ion_sat=+1e-4))) >= 1,
           "positiver I_ion_sat wird als unphysikalisch markiert")
    pruefe(len(plausibilitaet_pruefen(mach_res(te_r2=0.02, T_e=18.6))) >= 1,
           "niedriges R² / zu hohes T_e wird markiert")
    pruefe(len(plausibilitaet_pruefen(mach_res(V_fl=0.1, V_p=0.65, T_e=0.15))) >= 1,
           "schmaler Übergang + sehr kleines T_e wird markiert")
    pruefe(len(plausibilitaet_pruefen(mach_res(V_p=5.0, V_p_d2=10.0))) >= 1,
           "große V_p-Diskrepanz wird markiert")


# ---------------------------------------------------------------------------- #
#  Hauptlauf
# ---------------------------------------------------------------------------- #

def main() -> int:
    print("=" * 64)
    print("  Langmuir-Analyse-Tool — Testlauf")
    print("=" * 64)

    for test in (test_filtermodi, test_ideal, test_serienwiderstand,
                 test_plasmadichte, test_csv_hysterese,
                 test_korrektur_resample, test_figuren, test_plausibilitaet):
        try:
            test()
        except Exception:
            _FEHLER.append(f"{test.__name__} brach ab")
            print(f"   ✗ {test.__name__} brach unerwartet ab:")
            traceback.print_exc()

    print("\n" + "=" * 64)
    if _FEHLER:
        print(f"  ERGEBNIS: {_OK} OK, {len(_FEHLER)} FEHLGESCHLAGEN")
        for f in _FEHLER:
            print(f"    • {f}")
        print("=" * 64)
        return 1
    print(f"  ERGEBNIS: ALLE {_OK} PRÜFUNGEN BESTANDEN ✓")
    print("=" * 64)
    return 0


if __name__ == "__main__":
    sys.exit(main())
