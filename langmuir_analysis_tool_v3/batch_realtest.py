# -*- coding: utf-8 -*-
"""Batch-Test der v3-Engine mit echten Messdateien."""
import sys, os, glob
sys.stdout.reconfigure(encoding="utf-8")

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from utils.csv_loader import csv_laden
from physics.langmuir_analysis import (
    LangmuirAnalyzer, berechne_plasmadichte,
    formatiere_strom, formatiere_spannung, formatiere_widerstand,
)

DATEN = r"C:\Users\D055879\Desktop\python-skripte"
A_MM2 = 10.0  # angenommene Sondenfläche für Dichte-Test

def fv(x, einh=""):
    if x is None:
        return "None"
    try:
        import math
        if math.isnan(x):
            return "NaN"
    except Exception:
        pass
    return f"{x:.4g}{einh}"

def main():
    pfade = sorted(glob.glob(os.path.join(DATEN, "*.csv")))
    # Auch Messergebnisse-Unterordner
    pfade += sorted(glob.glob(os.path.join(DATEN, "Messergebnisse", "*.csv")))
    print(f"Gefundene CSVs: {len(pfade)}\n")
    zusammen = []
    for p in pfade:
        name = os.path.basename(p)
        print("=" * 78)
        print(name)
        try:
            V, I, meta = csv_laden(p, strom_quelle="auto")
        except Exception as e:
            print(f"  LADEFEHLER: {type(e).__name__}: {e}")
            zusammen.append((name, "LADEFEHLER", None))
            continue
        print(f"  Format={meta.get('format')} N={meta.get('n_punkte')} "
              f"Modus={meta.get('modus')} Stromquelle={meta.get('strom_quelle')} "
              f"verworfen={meta.get('punkte_verworfen')}")
        print(f"  V-Bereich: [{V.min():.3g} .. {V.max():.3g}] V")
        try:
            res = LangmuirAnalyzer(V, I).analyze()
        except Exception as e:
            import traceback
            print(f"  ANALYSE-FEHLER: {type(e).__name__}: {e}")
            traceback.print_exc()
            zusammen.append((name, "ANALYSEFEHLER", None))
            continue
        print(f"  V_fl   = {fv(res.V_fl,' V')}")
        print(f"  V_p    = {fv(res.V_p,' V')}  (d2: {fv(getattr(res,'V_p_d2',None),' V')})")
        print(f"  T_e    = {fv(res.T_e,' eV')}")
        print(f"  I_ion  = {formatiere_strom(res.I_ion_sat) if res.I_ion_sat is not None else 'None'}")
        print(f"  I_esat = {formatiere_strom(res.I_e_sat) if getattr(res,'I_e_sat',None) is not None else 'None'}")
        print(f"  Flags  = {res.flags}")
        print(f"  Leermessung = {res.leermessung}")
        # Plasmadichte versuchen
        try:
            n_e = berechne_plasmadichte(res, A_MM2, gas="Xenon")
            print(f"  n_e    = {fv(n_e,' m^-3')} (bei A={A_MM2} mm^2)")
        except Exception as e:
            print(f"  n_e    = nicht berechenbar ({type(e).__name__}: {e})")
        zusammen.append((name, "OK", res))

    print("\n" + "#" * 78)
    print("ZUSAMMENFASSUNG")
    print("#" * 78)
    for name, status, res in zusammen:
        if status != "OK":
            print(f"{status:14s} {name}")
            continue
        fl = ",".join(res.flags) if res.flags else "-"
        vfl = fv(res.V_fl); vp = fv(res.V_p); te = fv(res.T_e)
        print(f"OK  {name:45s} Vfl={vfl:>8} Vp={vp:>8} Te={te:>8} | {fl}")

if __name__ == "__main__":
    main()
