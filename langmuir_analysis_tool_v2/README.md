# Langmuir-Analyse-Tool (v2)

Ein **reines Offline-Analyse-Tool** für Langmuirsonden-Kennlinien. Es liest
bereits gemessene CSV-Rohdaten ein, extrahiert die Plasmaparameter und stellt
sie dar. **Keine Hardware-Steuerung, kein Messteil.**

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
| SMU-only | `… Spannung_Ist_V, Strom_Ist_A, Strom_SMU_A, Modus` | `Strom_SMU_A` |
| SMU + Keithley (Guardring) | dieselben Spalten | `Strom_Ist_A` |
| Alt / Framework | `spannung_V, strom_A` bzw. `voltage_V, current_A` | erste zwei Spalten |

Kommentarzeilen mit `#` werden übersprungen. Doppelte Spannungswerte werden
automatisch gemittelt; Hin-/Rück-Sweeps (Hysterese) werden erkannt.

---

## Bedienung (Schritt für Schritt)

Die Sidebar links ist in Tabs gegliedert — jeder hat oben eine kurze Zweck-Beschreibung.

1. **Dateien** — eine oder mehrere CSV laden. Festlegen:
   - *Strom-Quelle* (Automatisch / SMU / Keithley)
   - *Sweep-Richtung* (Alle gemittelt / nur Hin / nur Rück)
   - Nach dem Laden erscheint sofort die **Rohansicht** (I, dI/dV, d²I/dV²) im Origin-Tab.

2. **Analyse** — Auswertung konfigurieren und starten:
   - Filtermethode & -fenster, Ableitungs-Methode (`gradient`/`savgol`), Rauschgrenze
   - Ionensättigungs-Fit-Bereich, optional manueller T_e-Fit-Bereich
   - **▶ Analyse starten** (aktive Datei) oder **▶▶ Alle Dateien analysieren**

3. **Korrektur** *(optional, vor der Analyse)* — Offset I₀, Leckwiderstand R_leck,
   Leermessung (ohne Plasma), äquidistantes Resampling.

4. **Plasma** *(optional)* — Sondenfläche (mm², pro Datei), Gas/Ionenmasse,
   **▶ Plasmadichte berechnen** (Bohm-Kriterium).

5. **Vergleich** — mehrere Dateien als I(V)-Überlagerung oder J(V)-Stromdichte.

6. **Export** — Plots (PNG/PDF/SVG) und CSV speichern.

---

## Plot-Ansichten (rechts, je eigene Toolbar)

| Tab | Inhalt |
|---|---|
| **Origin-Kombi (I, I', I'')** | Kennlinie + 1./2. Ableitung in einem Bild (OriginPro-Stil). Modus ungefiltert/geglättet/gefiltert, Y-Achse gemeinsam/normiert, ROI-Auswahl mit der Maus, robuste Y-Skalierung |
| **I(V) & Fits** | Kennlinie mit Ionen-/Elektronensättigungs-Fit, V_fl/V_p-Markierungen |
| **ln(I_e) & T_e** | halblogarithmischer T_e-Fit mit R² |
| **Diff. Widerstand (dV/dI)** | R_diff(V), linear/logarithmisch, Minimum = V_p |
| **Gesamtübersicht (4-Panel)** | I(V), ln(I_e), R_diff, Plasmadichte-Tafel (für den Export) |

**ROI (graues Rechteck):** im Origin- oder I(V)-Tab mit der Maus aufziehen und
als T_e-Fit-, Ionen-Fit- oder Zoom-Bereich übernehmen.

---

## Extrahierte Größen

Schwebepotential `V_fl`, Plasmapotential `V_p` (zwei Methoden), Elektronen­temperatur
`T_e` (± Fehler, R²), Ionensättigungsstrom `I_ion_sat`, Elektronensättigungsstrom
`I_e_sat`, differentieller Widerstand `R_diff`, Plasmadichte `n_e` (Bohm).

## Export

- **Gesamtübersicht** als Bild (PNG/PDF/SVG, DPI einstellbar)
- **Ergebnisse-CSV** (aktive Datei) — alle Parameter + Unsicherheiten
- **Kurvendaten-CSV** — `V, I_roh, I_glatt, dIdV, d2IdV2, R_diff, I_e, ln_Ie`
- **Batch-Master-CSV** — eine Zeile pro Datei (für Sammel-Auswertung)

---

## Tests

Eigenständig lauffähig (kein pytest nötig):

```bash
python tests/test_analyse.py
```

Prüft synthetische Kennlinien (ideal, verrauscht + Serienwiderstand, Hysterese)
sowie die fehlerfreie Erzeugung aller Figuren.

---

## Verzeichnisstruktur

```
langmuir_analysis_tool_v2/
├── main_analyse_gui.py          GUI (Tkinter) – Bedienung & Orchestrierung
├── physics/langmuir_analysis.py Physik-Engine (numpy/scipy)
├── utils/csv_loader.py          CSV-Einlesen, Hysterese, Mittelung
├── visualization/plotter.py     Matplotlib-Darstellung
├── tests/test_analyse.py        automatisierte Tests
├── requirements.txt
└── Start Analyse-Tool.bat
```

Eine ausführliche Erklärung des Codes und der Physik steht in
[`CODE_ERKLAERUNG.md`](CODE_ERKLAERUNG.md).
