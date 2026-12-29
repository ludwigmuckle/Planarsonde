# -*- coding: utf-8 -*-
"""Render-Test: Dichte + 2x2-Overview + einfach/guardring-Vergleich auf echten Daten."""
import sys, os
sys.stdout.reconfigure(encoding="utf-8")
import matplotlib
matplotlib.use("Agg")

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from utils.csv_loader import csv_laden
from physics.langmuir_analysis import LangmuirAnalyzer, berechne_plasmadichte
from visualization.plotter import LangmuirPlotter, vergleichs_plot

DATEN = r"C:\Users\D055879\Desktop\python-skripte"
OUT = os.path.join(HERE, "_realtest_out")
os.makedirs(OUT, exist_ok=True)
A_MM2 = 10.0

def lade_analyse(fname):
    p = os.path.join(DATEN, fname)
    V, I, meta = csv_laden(p, strom_quelle="auto")
    az = LangmuirAnalyzer(V, I)
    res = az.analyze()
    return V, I, meta, az, res

# 1) Dichte auf einer guten Vollsonde-Messung
print("### Dichte-Test (gute einfach-Messung) ###")
V, I, meta, az, res = lade_analyse("langmuir_einfach_20260630_145228.csv")
pd = berechne_plasmadichte(res, A_MM2, gas="Xenon")
print(pd.zusammenfassung() if hasattr(pd, "zusammenfassung") else pd)
print(f"  (I_ion_sat={res.I_ion_sat:.3e} A, T_e={res.T_e:.3f} eV, A={A_MM2} mm^2)")

# 2) 2x2-Overview rendern
print("\n### 2x2-Overview rendern ###")
plotter = LangmuirPlotter(V, I, az, res, label="einfach 145228", plasma_ergebnis=pd)
fig = plotter.build()
f1 = os.path.join(OUT, "overview_einfach_145228.png")
fig.savefig(f1, dpi=110)
print(f"  gespeichert: {f1}  ({os.path.getsize(f1)} Bytes)")

# Auch eine geflaggte (Leermessung) rendern
Ve, Ie, me, aze, rese = lade_analyse("langmuir_guardring_20260630_170411.csv")
pl2 = LangmuirPlotter(Ve, Ie, aze, rese, label="guardring 170411 (leer)")
fig2 = pl2.build()
f2 = os.path.join(OUT, "overview_guardring_leer.png")
fig2.savefig(f2, dpi=110)
print(f"  gespeichert: {f2}  ({os.path.getsize(f2)} Bytes)  Flags={rese.flags}")

# 3) Vergleich einfach vs guardring (gleicher Zeitraum, -20..60 V)
print("\n### Vergleichs-Plot einfach vs guardring ###")
V1, I1, m1, a1, r1 = lade_analyse("langmuir_einfach_20260630_145228.csv")
V2, I2, m2, a2, r2 = lade_analyse("langmuir_guardring_20260630_145855.csv")
ds = [
    {"V": V1, "I": I1, "label": "Einfache Sonde"},
    {"V": V2, "I": I2, "label": "Guardring Sonde"},
]
figc = vergleichs_plot(ds, einheit="mA")
f3 = os.path.join(OUT, "vergleich_einfach_guardring.png")
figc.savefig(f3, dpi=110)
print(f"  gespeichert: {f3}  ({os.path.getsize(f3)} Bytes)")
print(f"  einfach : I_ion={r1.I_ion_sat*1e6:.1f} µA  I_esat={r1.I_e_sat*1e3:.2f} mA  Te={r1.T_e:.3f} eV")
print(f"  guardring: I_ion={r2.I_ion_sat*1e6:.1f} µA  I_esat={r2.I_e_sat*1e3:.2f} mA  Te={r2.T_e:.3f} eV")

print("\nFERTIG — alle Grafiken gerendert.")
