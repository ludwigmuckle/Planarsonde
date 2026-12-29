# Langmuir-Analyse-Tool

Analyse-Tool für Kennlinien planarer Langmuirsonden (Einfache Sonde & Guardring).
Es liest gemessene CSV-Rohdaten ein (reine Hin-Sweeps), extrahiert die
Plasmaparameter und stellt sie dar. **Keine Hardware-Steuerung, kein Messteil.**

---

## Installation

Python 3.10+ mit den Paketen aus `requirements.txt`:

```bash
pip install -r requirements.txt
```

(benötigt `numpy`, `scipy`, `matplotlib`)

## Starten

```bash
python main_analyse_gui.py
```

oder per Doppelklick auf **`Start Analyse-Tool.bat`** (Windows).

---

## Unterstützte CSV-Formate

Der Loader erkennt das Format automatisch:

| Format | Spalten | Verwendet |
|---|---|---|
| Einfache Sonde | `… Spannung_Ist_V, Strom_Ist_A, Strom_SMU_A, Modus` | `Strom_SMU_A` |
| Guardring | dieselben Spalten (Modus „Guardring") | `Strom_Ist_A` (Keithley) |
| Alt / Framework | `spannung_V, strom_A` bzw. `voltage_V, current_A` | erste zwei Spalten |

Kommentarzeilen mit `#` werden übersprungen. Es werden **reine Hin-Sweeps**
erwartet; doppelte Spannungswerte werden automatisch gemittelt.

---

## Analyse-Prinzip (wichtig)

- Die **Ableitungen** `dI/dV`, `d²I/dV²` werden per Savitzky-Golay **direkt auf
  den Rohdaten** berechnet (`deriv=1/2`), **nicht** auf einer vorgeglätteten
  Kurve — Vorglätten erzeugt am Übergang einen Unterschwinger und verschiebt V_fl.
- `V_fl`, Ionensättigungs- und `T_e`-Fit laufen ebenfalls auf den **Rohdaten**.
- Das Glättungsfenster ist **spannungsadaptiv** (Standard **0,40 V**), intern auf
  die Schrittweite `dV` umgerechnet.
- Jedes Ergebnis trägt **Qualitäts-Flags** (z. B. `KEINE_IONSAT`, `V_P_AM_RAND`,
  `TE_R2_NIEDRIG`, `LEERMESSUNG`), die im Ergebnisblock, Protokoll und CSV
  erscheinen. Problematische Fälle liefern NaN + Flag statt falscher Zahlen.

**Standard-Einstellungen** (für den Einsatzzweck voreingestellt): Darstellungs-Filter
`none`, Ableitungs-Methode `savgol`, Fensterbreite `0,40 V`, Gas `Xenon`,
Ionenfit-Bereich automatisch, T_e-Fit automatisch auf 5–65 % des Übergangs.

---

## Bedienung (Schritt für Schritt)

1. **Dateien** — CSV laden; *Strom-Quelle* wählen (Automatisch / SMU / Keithley).
   Nach dem Laden erscheint sofort die **Rohansicht** (I, dI/dV, d²I/dV²) im Origin-Tab.
2. **Analyse** — Ableitungs-Methode, Fensterbreite (V), Darstellungs-Filter,
   Ionenfit- und optionaler T_e-Fit-Bereich. **▶ Analyse starten** / **▶▶ Alle analysieren**.
3. **Korrektur** *(optional)* — Offset I₀, Leckwiderstand, Leermessung, Resampling.
4. **Plasma** *(optional)* — Sondenfläche (mm², pro Datei), Gas/Ionenmasse, **n_e berechnen**.
5. **Vergleich** — mehrere Dateien als I(V)-Überlagerung oder J(V)-Stromdichte (z. B. Einfach vs. Guardring).
6. **Export** — Plots (PNG/PDF/SVG) und CSV speichern.

---

## Plot-Ansichten (rechts, je eigene Toolbar)

| Tab | Inhalt |
|---|---|
| **Origin-Kombi (I, I', I'')** | Kennlinie + 1./2. Ableitung in einem Bild. Modus ungefiltert/geglättet/gefiltert, Y-Achse gemeinsam/normiert, ROI-Auswahl, robuste Y-Skalierung |
| **I(V) & Fits** | Kennlinie mit Ionen-/Elektronensättigungs-Fit, V_fl/V_p-Markierungen |
| **ln(I_e) & T_e** | halblogarithmischer T_e-Fit mit R² |
| **Diff. Widerstand (dV/dI)** | R_diff(V), linear/logarithmisch, Minimum = V_p |
| **Gesamtübersicht (2×2)** | I(V), ln(I_e), R_diff (log), Plasmadichte-Tafel (für den Export) |

**ROI (graues Rechteck):** im Origin- oder I(V)-Tab mit der Maus aufziehen und
als T_e-Fit-, Ionen-Fit- oder Zoom-Bereich übernehmen (aktiviert bei T_e automatisch
den manuellen Modus).

---

## Extrahierte Größen

`V_fl`, `V_p` (zwei Methoden: max dI/dV und d²I/dV²=0), `T_e` (± Fehler, R²,
Intervall-Sensitivität 55/65/75 %), `I_ion_sat`, `I_e_sat`, differentieller
Widerstand `R_diff` (min, bei V_fl, Ion- und E-Sat-Plateau), Plasmadichte `n_e`
(Bohm, inkl. Fehler & Quercheck). Ströme < 0,1 mA werden in µA, Widerstände
< 1 kΩ in Ω angezeigt.

## Export

- **Gesamtübersicht** als Bild (PNG/PDF/SVG, DPI einstellbar)
- **Ergebnisse-CSV** — alle Parameter, Unsicherheiten, R_diff-Varianten, Flags
- **Kurvendaten-CSV** — `V, I_roh, I_glatt, dIdV, d2IdV2, R_diff, I_e, ln_Ie`
- **Batch-Master-CSV** — eine Zeile pro Datei inkl. Flags

---

## Tests

```bash
python tests/test_analyse.py
```

Prüft die Spezifikations-Szenarien (ideal, Leermessung, kein Ionenast, Rauschen,
V_p am Rand), Einheiten-Formatierung, CSV-Loader und die fehlerfreie Erzeugung
aller Figuren (ohne pytest lauffähig).

---

## Verzeichnisstruktur

```
langmuir_analysis_tool_v3/
├── main_analyse_gui.py          GUI (Tkinter) – Bedienung & Orchestrierung
├── physics/langmuir_analysis.py Physik-Engine (numpy/scipy)
├── utils/csv_loader.py          CSV-Einlesen, Mittelung doppelter V
├── visualization/plotter.py     Matplotlib-Darstellung
├── tests/test_analyse.py        automatisierte Tests
├── requirements.txt
└── Start Analyse-Tool.bat
```

Eine ausführliche Erklärung des Codes und der Physik steht in
[`CODE_ERKLAERUNG.md`](CODE_ERKLAERUNG.md).
