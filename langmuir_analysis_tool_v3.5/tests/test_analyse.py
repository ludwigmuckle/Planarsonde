"""
Automatisierte Tests für das Langmuir-Analyse-Tool (v3)
========================================================
Eigenständig lauffähig (ohne pytest):   python tests/test_analyse.py

Deckt die Spezifikations-Szenarien ab: Normalfall, Leermessung, kein Ionenast,
Rauschen (kein confident-garbage), V_p am Rand, Einheiten-Formatierung, Flags,
CSV-Loader und headless-Figuren.
"""

from __future__ import annotations
import os, sys, tempfile, traceback
from pathlib import Path
import numpy as np

try:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
except Exception:
    pass

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

_WURZEL = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_WURZEL))

from physics.langmuir_analysis import (          # noqa: E402
    LangmuirAnalyzer, LangmuirResults, berechne_plasmadichte, DERIV_METHODS,
    berechne_ableitungen, differentieller_widerstand, korrigiere_strom,
    resample_aequidistant, plausibilitaet_pruefen,
    formatiere_strom, formatiere_widerstand,
)
from visualization.plotter import (               # noqa: E402
    LangmuirPlotter, stromdichte_plot, vergleichs_plot, zeichne_rohansicht,
    ORIGIN_MODI, ORIGIN_Y_MODI,
)
from utils.csv_loader import csv_laden            # noqa: E402


def synth(v0=-40, v1=40, n=1600, vfl=3, vp=10, te=3, iis=-5e-3, ies=50e-3,
          noise=0.0, seed=1, esat_slope=0.012):
    rng = np.random.default_rng(seed)
    V = np.linspace(v0, v1, n)
    Iion = iis * (1 - 0.004 * (V - vfl))
    Ie = np.where(V < vp, ies * np.exp(np.clip((V - vp) / te, -80, 0)),
                  ies * (1 + esat_slope * (V - vp)))
    I = Iion + Ie
    if noise > 0:
        I = I + rng.normal(0, noise * abs(iis), n)
    return V, I


_FEHLER, _OK = [], 0


def pruefe(bed, msg):
    global _OK
    if bed:
        _OK += 1
    else:
        _FEHLER.append(msg)
        print(f"   ✗ FEHLGESCHLAGEN: {msg}")


def nahe(a, b, rel=0.2, abs_=0.0):
    return abs(a - b) <= max(abs_, rel * abs(b))


# ---------------------------------------------------------------------------- #

def test_deriv_modi():
    print("\n[Test 1] Ableitungs-Methoden (savgol/gradient) + Filter laufen durch")
    V, I = synth(noise=0.03, seed=7)
    for dm in DERIV_METHODS:
        for fm in ("none", "savgol"):
            try:
                r = LangmuirAnalyzer(V, I, deriv_method=dm, filter_method=fm).analyze()
                pruefe(np.isfinite(r.T_e) and r.T_e > 0, f"deriv={dm} filter={fm}: T_e ok")
            except Exception as e:
                pruefe(False, f"deriv={dm} filter={fm} warf Ausnahme: {e}")


def test_ideal():
    print("\n[Test 2] Ideale Kennlinie — Parameter-Rückgewinnung")
    V, I = synth(noise=0.0, esat_slope=0.0)   # textbuch-flache Sättigung
    r = LangmuirAnalyzer(V, I).analyze()
    print(f"   V_fl={r.V_fl:.2f} V_p={r.V_p:.2f} T_e={r.T_e:.2f} "
          f"I_ion={r.I_ion_sat*1e3:.2f}mA flags={r.flags_text()}")
    pruefe(2.0 <= r.V_fl <= 4.5, f"V_fl plausibel ({r.V_fl:.2f})")
    pruefe(nahe(r.V_p, 10.0, abs_=1.5), f"V_p ≈ 10 ({r.V_p:.2f})")
    pruefe(nahe(r.T_e, 3.0, rel=0.35), f"T_e ≈ 3 eV ({r.T_e:.2f})")
    pruefe(np.isfinite(r.I_ion_sat) and r.I_ion_sat < 0, f"I_ion_sat < 0 ({r.I_ion_sat*1e3:.2f} mA)")
    pruefe(np.isfinite(r.R_diff_min) and r.R_diff_min > 0, f"R_diff_min > 0 ({r.R_diff_min:.1f} Ω)")
    pruefe("LEERMESSUNG" not in r.flags and "KEINE_IONSAT" not in r.flags,
           "keine Fehl-Flags (LEERMESSUNG/KEINE_IONSAT)")
    pruefe("ESAT_UNGESAETTIGT" not in r.flags,
           "flache Sättigung → kein ESAT_UNGESAETTIGT")
    pruefe(r.te_sensitivitaet is not None and 55 in r.te_sensitivitaet,
           "T_e-Intervall-Sensitivität vorhanden")


def test_esat_ungesaettigt():
    print("\n[Test 2b] Nicht sättigender Elektronenast → ESAT_UNGESAETTIGT")
    # Flache Sättigung: kein Flag
    Vf, If = synth(noise=0.0, esat_slope=0.0)
    rf = LangmuirAnalyzer(Vf, If).analyze()
    pruefe("ESAT_UNGESAETTIGT" not in rf.flags, "flach → kein Flag")
    # Stark ansteigender Ast: Flag muss feuern
    Vs, Is = synth(noise=0.0, esat_slope=0.03)
    rs = LangmuirAnalyzer(Vs, Is).analyze()
    print(f"   flach flags={rf.flags_text()} | steil flags={rs.flags_text()}")
    pruefe("ESAT_UNGESAETTIGT" in rs.flags, "steil → ESAT_UNGESAETTIGT gesetzt")
    # Quercheck-Dichte muss als unzuverlässig markiert sein
    pd = berechne_plasmadichte(rs, A_mm2=10.0, gas="Xenon")
    pruefe(pd.esat_unzuverlaessig, "n_e(I_e_sat) als unzuverlässig markiert")


def test_leermessung():
    print("\n[Test 3] Leermessungs-Detektor")
    V = np.linspace(-20, 60, 1600)
    I = 1e-6 * np.sin(V) + np.random.default_rng(0).normal(0, 2e-6, len(V))
    r = LangmuirAnalyzer(V, I).analyze()
    pruefe(r.leermessung and "LEERMESSUNG" in r.flags, "Leermessung erkannt")
    pruefe(np.isnan(r.V_p) and np.isnan(r.T_e), "Plasma-Fits übersprungen (NaN)")
    pruefe(np.isfinite(r.offset_strom) and np.isfinite(r.rms_rauschen)
           and np.isfinite(r.R_leck), "Kennwerte (Offset/RMS/R_leck) berechnet")


def test_keine_ionsat():
    print("\n[Test 4] Sweep ohne Ionenast [0,10] → KEINE_IONSAT")
    V = np.linspace(0, 10, 800)
    _, I = synth(v0=0, v1=10, n=800, vp=6, te=1.2, ies=20e-3, iis=-1e-5)
    r = LangmuirAnalyzer(V, I).analyze()
    print(f"   flags={r.flags_text()} I_ion={r.I_ion_sat} V_p={r.V_p:.2f} T_e={r.T_e:.2f}")
    pruefe("KEINE_IONSAT" in r.flags, "KEINE_IONSAT-Flag gesetzt")
    pruefe(np.isnan(r.I_ion_sat), "I_ion_sat = NaN (keine Subtraktion)")
    pruefe(np.isfinite(r.V_p) and np.isfinite(r.T_e), "V_p/T_e trotzdem bestimmt")


def test_rauschen_kein_garbage():
    print("\n[Test 5] Reines Rauschen → Flags + NaN statt confident-garbage")
    V = np.linspace(-20, 60, 1600)
    I = np.random.default_rng(3).normal(0, 5e-4, len(V)) + 1e-4 * V / 60
    r = LangmuirAnalyzer(V, I).analyze()
    print(f"   flags={r.flags_text()} T_e={r.T_e}")
    pruefe(any("RAUSCH_ZC" in f or "ION_SNR<1" in f for f in r.flags) or r.leermessung,
           "Rauschen durch Flags markiert")
    pruefe((not np.isfinite(r.T_e)) or r.T_e < 15 or "TE_R2_NIEDRIG" in r.flags,
           "kein unphysikalisch hohes T_e unkommentiert")


def test_vp_am_rand():
    print("\n[Test 6] V_p am Sweep-Rand → V_P_AM_RAND")
    V = np.linspace(-2, 2, 800)
    I = 5e-3 * np.exp((V - 3.0) / 1.0)   # Knie außerhalb des Bereichs
    r = LangmuirAnalyzer(V, I).analyze()
    print(f"   flags={r.flags_text()} V_p={r.V_p:.2f}")
    pruefe("V_P_AM_RAND" in r.flags, "V_P_AM_RAND erkannt")


def test_plasmadichte():
    print("\n[Test 7] Plasmadichte (Xenon) + Fehler bei fehlendem I_ion")
    V, I = synth(noise=0.0)
    r = LangmuirAnalyzer(V, I).analyze()
    pd = berechne_plasmadichte(r, A_mm2=250.0, gas="Xenon")
    pruefe(np.isfinite(pd.n_e_m3) and pd.n_e_m3 > 0, f"n_e endlich & > 0 ({pd.n_e_m3:.2e})")
    pruefe(pd.v_bohm > 0, "v_Bohm > 0")
    # Ohne Ionensättigung muss berechne_plasmadichte fehlschlagen
    V2 = np.linspace(0, 10, 800)
    _, I2 = synth(v0=0, v1=10, n=800, vp=6, te=1.2, ies=20e-3, iis=-1e-5)
    r2 = LangmuirAnalyzer(V2, I2).analyze()
    try:
        berechne_plasmadichte(r2, A_mm2=250.0, gas="Xenon")
        pruefe(False, "berechne_plasmadichte hätte bei I_ion=NaN scheitern müssen")
    except ValueError:
        pruefe(True, "berechne_plasmadichte verweigert n_e ohne Ionensättigung")


def test_formatierung():
    print("\n[Test 8] Einheiten-Formatierung")
    pruefe(formatiere_strom(-9.589e-6) == "-9,59 µA", f"µA-Format ({formatiere_strom(-9.589e-6)})")
    pruefe(formatiere_strom(1.2e-3) == "1,200 mA", f"mA-Format ({formatiere_strom(1.2e-3)})")
    pruefe(formatiere_widerstand(735.1) == "735,1 Ω", f"Ω-Format ({formatiere_widerstand(735.1)})")
    pruefe("kΩ" in formatiere_widerstand(2500.0), "kΩ-Format")


def test_korrektur_resample():
    print("\n[Test 9] Strom-Korrektur & Resampling & CSV-Loader")
    V = np.linspace(-10, 10, 101)
    pruefe(np.allclose(korrigiere_strom(V, np.full_like(V, 1e-3), i_offset=1e-3), 0.0, atol=1e-12),
           "Offset-Korrektur")
    Vr, Ir = resample_aequidistant(np.array([0, 0.1, 0.5, 1.0, 2.0]),
                                   np.array([0, 1, 2, 3, 4.0]), n=5)
    pruefe(np.allclose(np.diff(Vr), np.diff(Vr)[0]), "Resampling äquidistant")

    # CSV mit doppelten V-Werten → Mittelung + Sortierung
    tmp = Path(tempfile.gettempdir()) / "test_dup.csv"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write("spannung_V,strom_A\n")
        for v in np.r_[np.linspace(-5, 5, 300), np.linspace(-5, 5, 300)]:
            f.write(f"{v:.4f},{1e-3*v:.6e}\n")
    V, I, meta = csv_laden(tmp)
    pruefe(np.all(np.diff(V) > 0), "nach Laden: V streng monoton (Duplikate gemittelt)")
    try:
        os.remove(tmp)
    except OSError:
        pass


def test_figuren():
    print("\n[Test 10] Headless-Figuren (inkl. 2×2-Übersicht & Leermessung)")
    tmpdir = Path(tempfile.mkdtemp(prefix="v3_fig_"))
    V, I = synth(noise=0.02, seed=9)
    az = LangmuirAnalyzer(V, I)
    r = az.analyze()
    pd = berechne_plasmadichte(r, A_mm2=250.0, gas="Xenon")
    pl = LangmuirPlotter(V, I, az, r, label="Test", plasma_ergebnis=pd)
    try:
        pl.speichern(tmpdir / "uebersicht.png", aufloesung=80)
        pruefe((tmpdir / "uebersicht.png").exists(), "2×2-Übersicht gespeichert")
    except Exception as e:
        pruefe(False, f"Übersicht warf Ausnahme: {e}")
    for name, fn in [("iv", pl.draw_iv), ("ln", pl.draw_ln_ie),
                     ("rdiff", pl.draw_r_diff), ("plasma", pl.draw_plasmadichte)]:
        try:
            fig, ax = plt.subplots(figsize=(6, 4)); fn(ax)
            fig.savefig(tmpdir / f"p_{name}.png", dpi=70); plt.close(fig)
            pruefe(True, f"Panel {name}")
        except Exception as e:
            pruefe(False, f"Panel {name} warf Ausnahme: {e}")
    for modus in ORIGIN_MODI:
        for ym in ORIGIN_Y_MODI:
            try:
                fig, ax = plt.subplots(figsize=(6, 4))
                pl.draw_origin_kombi(ax, modus=modus, y_modus=ym, deriv_window=15,
                                     overlay_ungefiltert=True, robust_y=True)
                fig.savefig(tmpdir / f"o_{modus}_{ym}.png", dpi=60); plt.close(fig)
                pruefe(True, f"Origin {modus}/{ym}")
            except Exception as e:
                pruefe(False, f"Origin {modus}/{ym}: {e}")
    # Leermessungs-Übersicht
    try:
        Vl = np.linspace(-20, 60, 1600)
        Il = np.random.default_rng(0).normal(0, 2e-6, len(Vl))
        azl = LangmuirAnalyzer(Vl, Il); rl = azl.analyze()
        LangmuirPlotter(Vl, Il, azl, rl, label="Leer").speichern(tmpdir / "leer.png", 70)
        pruefe((tmpdir / "leer.png").exists(), "Leermessungs-Übersicht gespeichert")
    except Exception as e:
        pruefe(False, f"Leermessungs-Übersicht: {e}")
    # Vergleich + Stromdichte
    try:
        ds = [{"V": V, "I": I, "label": "A", "I_smooth": az.I_smooth, "flaeche_m2": 250e-6}]
        f = vergleichs_plot(ds); plt.close(f)
        f = stromdichte_plot(ds); plt.close(f)
        pruefe(True, "Vergleich & Stromdichte")
    except Exception as e:
        pruefe(False, f"Vergleich/Stromdichte: {e}")
    print(f"   Figuren in: {tmpdir}")


def test_plausibilitaet():
    print("\n[Test 11] Plausibilitätsprüfung")
    V, I = synth(noise=0.0)
    r = LangmuirAnalyzer(V, I).analyze()
    pruefe(len(plausibilitaet_pruefen(r)) == 0, "ideale Kennlinie ohne Zusatz-Hinweis")


def main() -> int:
    print("=" * 64); print("  Langmuir-Analyse-Tool v3 — Testlauf"); print("=" * 64)
    for t in (test_deriv_modi, test_ideal, test_esat_ungesaettigt, test_leermessung,
              test_keine_ionsat,
              test_rauschen_kein_garbage, test_vp_am_rand, test_plasmadichte,
              test_formatierung, test_korrektur_resample, test_figuren, test_plausibilitaet):
        try:
            t()
        except Exception:
            _FEHLER.append(f"{t.__name__} brach ab")
            print(f"   ✗ {t.__name__} brach ab:")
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
