# Code-Erklärung — Langmuir-Analyse-Tool (v2)

Diese Datei erklärt **Aufbau, Methoden und physikalischen Hintergrund** des
Analyse-Tools. Sie ist als Grundlage für einen schriftlichen Bericht gedacht:
jeder Abschnitt lässt sich eigenständig lesen und paraphrasieren.

**Inhalt**
1. Überblick & Designprinzip
2. Physikalischer Hintergrund (Langmuirsonde)
3. Die Analyse-Pipeline Schritt für Schritt
4. Modul `physics/langmuir_analysis.py`
5. Modul `utils/csv_loader.py`
6. Modul `visualization/plotter.py`
7. Modul `main_analyse_gui.py`
8. Numerische Details & Designentscheidungen
9. Annahmen, Gültigkeitsbereich und Grenzen
10. Tests

---

## 1. Überblick & Designprinzip

Das Tool wertet die Strom-Spannungs-Kennlinie `I(V)` einer **planaren
Einzel-Langmuirsonde** aus und bestimmt daraus die Plasmaparameter. Es ist
bewusst in vier Schichten getrennt, die jeweils nur eine Aufgabe haben:

| Schicht | Datei | Verantwortung |
|---|---|---|
| Einlesen | `utils/csv_loader.py` | CSV → `(V, I, Metadaten)` |
| Physik | `physics/langmuir_analysis.py` | reine Berechnung, nur `numpy`/`scipy` |
| Darstellung | `visualization/plotter.py` | reine Matplotlib-Ausgabe |
| Bedienung | `main_analyse_gui.py` | GUI, Orchestrierung, Export |

**Vorteil dieser Trennung:** Die Physik-Engine ist von GUI und Darstellung
unabhängig und dadurch testbar (siehe Abschnitt 10) und wiederverwendbar.
Die GUI rechnet selbst nichts — sie liest Parameter, ruft die Engine und zeichnet.

---

## 2. Physikalischer Hintergrund (Langmuirsonde)

Eine Langmuirsonde ist eine kleine Elektrode, deren Bias-Spannung `V` relativ
zum Plasma variiert wird, während der gesammelte Strom `I` gemessen wird. Die
resultierende Kennlinie hat drei charakteristische Bereiche:

1. **Ionensättigung** (stark negativer Bias): Elektronen werden abgestoßen, nur
   Ionen erreichen die Sonde → kleiner, nahezu konstanter negativer Strom
   `I_ion_sat`. Eine leichte Reststeigung entsteht durch *Scheidenexpansion*
   (die effektive Sammelfläche wächst mit negativerem Bias).

2. **Übergangsbereich** (`V_fl ≤ V ≤ V_p`): Mit steigendem Bias überwinden immer
   mehr Elektronen die Potentialbarriere. Für eine Maxwell-verteilte
   Elektronenpopulation gilt

   ```
   I_e(V) = I_e_sat · exp( (V − V_p) / T_e )
   ```

   Logarithmieren ergibt eine Gerade:

   ```
   ln I_e(V) = V / T_e + const      ⟹   Steigung = 1/T_e
   ```

   Die Elektronentemperatur `T_e` (in eV) ist also der Kehrwert der Steigung.

3. **Elektronensättigung** (`V > V_p`): Alle erreichbaren Elektronen werden
   gesammelt; der Strom steigt nur noch schwach (erneut Scheidenexpansion).

**Kenngrößen:**
- **Schwebepotential `V_fl`** — Bias, bei dem der Nettostrom null ist
  (Ionen- und Elektronenstrom heben sich auf).
- **Plasmapotential `V_p`** — Bias, bei dem die elektrostatische Barriere für
  Elektronen verschwindet. Es liegt am **Maximum von `dI/dV`** bzw. gleichwertig
  am **Wendepunkt der Kennlinie**, d. h. am Nulldurchgang von `d²I/dV²`.
- **Plasmadichte `n_e`** — aus dem Ionensättigungsstrom über das Bohm-Kriterium
  (Abschnitt 4).

Literatur (im Code zitiert):
*Lieberman & Lichtenberg, „Principles of Plasma Discharges", 2. Aufl., §2.3;
Merlino, Am. J. Phys. 75, 1078 (2007).*

---

## 3. Die Analyse-Pipeline Schritt für Schritt

`LangmuirAnalyzer.analyze()` führt folgende Schritte in dieser Reihenfolge aus:

```
0.  (optional) Strom-Korrektur: I_korr = I − I₀ − V/R_leck − I_leer(V)
0b. (optional) äquidistantes Resampling vor dem Filtern
1.  Glättung  I_smooth = Filter(I)
2.  Schwebepotential V_fl  ← Nulldurchgang von I_smooth (lineare Interpolation)
3.  Ableitungen dI/dV und d²I/dV²  (np.gradient oder Savitzky-Golay)
    differentieller Widerstand R_diff = dV/dI = (dI/dV)⁻¹
4.  Plasmapotential V_p  ← Maximum von dI/dV   (zusätzlich: Nulldurchgang d²I/dV²)
5.  Ionensättigungsfit  I_ion(V) = m·V + b  (linear, tief im negativen Bias)
6.  Elektronentemperatur T_e  ← Steigung von ln(I_e) in [V_fl, V_p]
    mit  I_e = I_smooth − I_ion(V)
7.  Elektronensättigung I_e_sat ← linearer Fit für V > V_p, extrapoliert auf V_p
```

Jeder lineare Fit liefert zusätzlich **R²** und **Standardfehler**.

---

## 4. Modul `physics/langmuir_analysis.py`

Das Herzstück. Enthält:

### Freie Hilfsfunktionen
- **`berechne_ableitungen(V, I, method)`** — 1. und 2. Ableitung.
  - `method="gradient"`: zentrale Differenzen (`np.gradient`), zweifach für d²I/dV².
    Einfach, aber rauschverstärkend (jede Differenzbildung verstärkt hochfrequentes Rauschen).
  - `method="savgol"`: analytische Ableitung über Savitzky-Golay
    (`savgol_filter(..., deriv=1/2, delta=ΔV)`). Deutlich rauschärmer, da statt
    reiner Differenz ein lokales Polynom gefittet wird. `ΔV` = Median-Spannungsschritt.
- **`differentieller_widerstand(dIdV, eps)`** — `R_diff = 1/(dI/dV)`.
  Punkte mit `|dI/dV| < eps` (Plateaus, Rauschen) werden auf `NaN` maskiert, damit
  die Division nicht zu `±∞` führt. `R_diff` hat ein **Minimum bei `V_p`**
  (dort ist `dI/dV` maximal) und ist ein Indikator für parasitären
  **Serienwiderstand** (ein Serienwiderstand `R_s` begrenzt `dI/dV` auf `1/R_s`,
  d. h. `R_diff` läuft gegen `R_s`).
- **`korrigiere_strom(...)`** — Offset-, Leckwiderstands- und Leermessungs-Korrektur.
- **`resample_aequidistant(...)`** — lineare Interpolation auf gleichmäßiges V-Gitter
  (nötig, damit SavGol/Butterworth eine konstante Abtastrate voraussetzen dürfen).
- **`linfit_mit_unsicherheit(x, y)`** — linearer Fit `y = m·x + b` via
  `np.polyfit(..., cov=True)`; gibt zusätzlich **R²** und die Standardfehler
  von Steigung und Achsenabschnitt aus der Kovarianzmatrix zurück.

### Klasse `LangmuirAnalyzer`
Nimmt `V, I` und Parameter (Filter, Fenster, Ionenfit-Bereich, Ableitungs-Methode,
Rauschgrenze, Korrektur, Resampling) entgegen. Methode `analyze()` liefert ein
`LangmuirResults`-Objekt. Die wichtigsten internen Schritte:

- **`_glaetten()`** — wendet den gewählten Filter an (Abschnitt 8).
- **`_schwebepotential_finden()`** — sucht Vorzeichenwechsel von `I_smooth`;
  bei mehreren wird der zur Sweep-Mitte nächste gewählt (physikalischer Übergang,
  nicht Rauschartefakte am Rand). `V_fl` per linearer Interpolation zwischen den
  einrahmenden Punkten.
- **`_plasmapotential_finden()`** — `V_p = argmax(dI/dV)` für `V ≥ V_fl`.
- **`_plasmapotential_aus_d2()`** — unabhängige zweite Methode: Nulldurchgang von
  `d²I/dV²` (von + nach −, nahe dem `dI/dV`-Maximum), linear interpoliert.
  Der Vergleich beider `V_p`-Werte ist ein Qualitätscheck.
- **`_ionensaettigung_fitten()`** — linearer Fit im tiefen Ionenbereich, begrenzt
  auf `V ≤ V_fl − 2 V`; Extrapolation auf `V_fl` liefert den Ionenstromanteil.
- **`_elektronentemperatur_fitten()`** — subtrahiert den extrapolierten Ionenfit
  (`I_e = I_smooth − I_ion(V)`), fittet `ln(I_e)` über `[V_fl, V_p]` (oder manuell).
  Nur Punkte mit `I_e > Rauschgrenze` (Standard 10 fA) werden benutzt, um
  `log(≈0)`-Artefakte zu vermeiden. `T_e = 1/Steigung`; Fehler per
  Fehlerfortpflanzung `ΔT_e = Δs / s²`. Bei nicht-physikalischer (negativer)
  Steigung wird ein `AnalysisError` geworfen.
- **`_elektronensaettigung_fitten()`** — linearer Fit für `V > V_p`, auf `V_p`
  zurück­extrapoliert (entfernt den Scheidenexpansions-Anteil).

### `LangmuirResults` (Datenklasse)
Enthält alle Skalare (`V_fl, V_p, V_p_d2, T_e, T_e_err, I_ion_sat, I_e_sat,
R_diff_min, R²-Werte, Verhältnis I_e_sat/|I_ion_sat|`) sowie die Fit-Koeffizienten
und Arrays für die Darstellung. `zusammenfassung()` liefert einen lesbaren Textblock.

### Plasmadichte (Bohm-Kriterium)
`berechne_plasmadichte(results, A_mm2, gas)`:

```
v_Bohm = sqrt( e · T_e / m_i )                     (Bohm-Geschwindigkeit)
n_e    = |I_ion_sat| / ( 0.61 · e · A · v_Bohm )   (Plasmadichte)
```

- `0.61` ist der Standard-Vorfaktor für den Bohm-Strom an einer planaren Sonde.
- `A` = Sondenoberfläche (aus mm² in m²), `m_i` = Ionenmasse (8 Gase hinterlegt,
  oder manuelle Masse in amu).
- **Unsicherheit** per Fehlerfortpflanzung, da `n_e ∝ |I_ion_sat|·T_e^(−1/2)`:

  ```
  (Δn_e/n_e)² = (ΔI_ion/I_ion)² + (½ · ΔT_e/T_e)²
  ```

- **Quercheck:** zusätzlich wird eine Vergleichsdichte aus dem Elektronen­sättigungs­strom
  berechnet (`n_e ≈ I_e_sat / (0.25·e·A·v̄_e)` mit mittlerer thermischer
  Elektronengeschwindigkeit `v̄_e = sqrt(8·e·T_e/(π·m_e))`). Große Abweichungen
  zwischen beiden Dichten deuten auf Mess-/Fit-Probleme hin.

Konstanten: `e = 1.602·10⁻¹⁹ C`, `u = 1.661·10⁻²⁷ kg`, `m_e = 9.109·10⁻³¹ kg`.

---

## 5. Modul `utils/csv_loader.py`

`csv_laden(pfad, strom_quelle, sweep_richtung)` → `(V, I, meta)`.

- **Formaterkennung** anhand der Kopfzeile: neues 7-Spalten-Format (SMU/Keithley),
  altes/Framework-Format (`spannung_V`/`voltage_V`), sonst Fallback auf die ersten
  zwei numerischen Spalten.
- **Strom-Quelle:** `Strom_SMU_A` (einfache Sonde) oder `Strom_Ist_A` (Guardring/
  Keithley) — automatisch aus dem Modus-Feld oder manuell.
- **Hysterese-Erkennung (`_hin_rueck_aufteilen`):** Liegt das globale Spannungs-
  Maximum (bzw. Minimum) deutlich im Inneren der Datenreihe, wird ein
  Umkehrpunkt angenommen und in **Hin-** und **Rück-Sweep** getrennt. Wählbar:
  `alle` (zusammen), `hin`, `rueck`.
- **Mittelung doppelter V-Werte (`_mittele_doppelte`):** identische Spannungswerte
  werden gemittelt (`np.unique` + `np.bincount`). Das verhindert `ΔV = 0`, was bei
  `np.gradient` zu `inf`/`nan` führen würde, und mittelt Hin-/Rück-Sweep sauber.

Zurückgegebene Metadaten: `format, n_punkte, modus, strom_quelle, hysterese,
sweep_richtung, n_hin, n_rueck, punkte_verworfen`.

---

## 6. Modul `visualization/plotter.py`

Reine Darstellung; jede Methode zeichnet auf eine übergebene Matplotlib-Achse,
damit die GUI jedes Panel in einen eigenen Tab mit Toolbar/ROI setzen kann.

- **`draw_iv`** — Kennlinie (roh + geglättet), Ionen-/Elektronensättigungs-Fit,
  Markierungen `V_fl`, `V_p`, `V_p(d²)`, Ergebnis-Textbox.
- **`draw_ln_ie`** — halblogarithmischer `ln(I_e)`-Fit mit `T_e` und R².
- **`draw_r_diff`** — `R_diff(V)`, linear/logarithmisch, Minimum = `V_p`,
  automatische (perzentilbasierte) Y-Begrenzung, `R_diff_min`-Anzeige.
- **`draw_origin_kombi`** — I(V), dI/dV, d²I/dV² in einem Bild (OriginPro-Stil);
  Modi *ungefiltert / roh+geglättet / gefiltert*, Y-Achse *gemeinsam* oder
  *normiert*, optionale robuste Y-Skalierung, Overlay der Rohkurve.
- **`zeichne_rohansicht`** — dieselbe Kombi-Darstellung **ohne vorherige Analyse**
  (direkt nach dem Import, zur Sichtprüfung).
- **`build`** — 4-Panel-Gesamtübersicht für den Export.
- **`vergleichs_plot` / `stromdichte_plot`** — mehrere Dateien überlagert
  (I(V) bzw. Stromdichte `J = I/A`).
- **`_robuste_ylim`** — setzt Y-Grenzen nach dem 1./99. Perzentil statt Min/Max,
  damit Rauschspitzen der 2. Ableitung die Darstellung nicht zusammenquetschen.

---

## 7. Modul `main_analyse_gui.py`

Tkinter-GUI; orchestriert nur, rechnet nicht.

- **`Datensatz`** — Container pro geladener Datei: `V, I, meta, analyzer, results,
  flaeche_mm2, gas, m_i_amu, plasma_ergebnis`.
- **Sidebar-Tabs:** Dateien · Analyse · Korrektur · Vergleich · Plasma · Export
  (jeweils mit Zweck-Beschreibung oben).
- **Plot-Tabs:** fünf Ansichten, jede mit eigener Figur/Canvas/Toolbar; Neuzeichnen
  über `fig.clf()` (kein Memory-Leak).
- **Nebenläufigkeit:** Die Analyse läuft in einem Hintergrund-Thread; GUI-Updates
  werden über `self.after(0, …)` in den Hauptthread zurückgereicht. Während der
  Analyse werden Buttons und Dateiliste gesperrt, und Anzeige-Updates nur
  ausgeführt, wenn der betroffene Datensatz noch aktiv ist (verhindert Race
  Conditions bei Dateiwechsel).
- **Warnungen:** `warnings.catch_warnings(record=True)` fängt alle Warnungen der
  Engine ab und schreibt sie ins Protokollfenster.
- **ROI:** `matplotlib.widgets.SpanSelector` im Origin-/I(V)-Tab; der markierte
  Bereich kann als T_e-Fit-, Ionen-Fit- oder Zoom-Bereich übernommen werden.
- **Export:** Gesamtübersicht als Bild; Ergebnis-CSV (alle Parameter + Unsicherheiten),
  Kurvendaten-CSV (`V, I_roh, I_glatt, dIdV, d2IdV2, R_diff, I_e, ln_Ie`),
  Batch-Master-CSV (eine Zeile pro Datei).

---

## 8. Numerische Details & Designentscheidungen

- **Filtermethoden** (`_glaetten`): `savgol` (Standard, erhält Kurvenform und
  Ableitungen), `gaussian` (σ = Fenster/6), `moving` (gleitender Mittelwert),
  `median` (robust gegen Spikes), `butterworth` (nullphasiger Tiefpass 4. Ordnung
  via `filtfilt`), `spike_savgol` (Median zur Spike-Entfernung + SavGol), `none`.
  Das Fenster wird stets auf eine **ungerade** Zahl `> Polyordnung` und `≤ n`
  geklemmt.
- **Rand-Behandlung:** Median-/Mittelwertfilter nutzen `mode="reflect"/"nearest"`
  statt Zero-Padding — Zero-Padding würde den Ionensättigungs-Slope am Rand
  systematisch verfälschen.
- **Fenster-Faustregel:** `Fenster × ΔV ≤ T_e` (in eV). Zu breite Fenster
  verbreitern den `dI/dV`-Peak und verschieben `V_p` — die Engine warnt in dem Fall.
- **R_diff-Maskierung:** Division nur, wo `|dI/dV| ≥ eps` (Standard `10⁻⁹ A/V`);
  sonst `NaN`. `R_diff_min` wird nur über `V ≥ V_fl` und positive Werte bestimmt.
- **Rauschgrenze:** Standard `10 fA` (SMU-Auflösung). Bei Keithley-DMM-Messungen
  (µA-Bereich) sollte sie höher gesetzt werden, sonst gehen zu wenige Punkte in
  den T_e-Fit ein.
- **2. Ableitung:** stark rauschempfindlich (jede Differenzbildung verstärkt
  Rauschen). Für saubere `d²I/dV²` daher `savgol`-Ableitung + ausreichend großes
  Fenster verwenden; in der gemeinsamen Darstellung hilft die robuste Y-Skalierung.

---

## 9. Annahmen, Gültigkeitsbereich und Grenzen

- **Einzel-Langmuirsonde, planare Geometrie**, Dünnschicht/OML-Regime.
- **Maxwell-verteilte Elektronen** im Übergangsbereich (Voraussetzung für die
  exponentielle `I_e(V)` und damit den `T_e`-Fit). Nicht-Maxwellsche
  Verteilungen (z. B. bi-Maxwell, Strahlanteile) führen zu einem gekrümmten
  `ln(I_e)`-Verlauf und verfälschen `T_e`.
- **Bohm-Vorfaktor 0.61** gilt für eine planare Sonde; andere Geometrien
  benötigen andere Vorfaktoren.
- Der Sweep muss **Ionensättigung UND einen Nulldurchgang** erfassen, sonst kann
  `V_fl` nicht bestimmt werden (die Engine meldet das).
- **Serienwiderstand** (z. B. lange Kabel, Relais/MUX) flacht den steilen Teil ab,
  verschiebt `V_p` scheinbar und erhöht `R_diff_min` → am R_diff-Plateau erkennbar.
- Die Fehlerwerte sind **Fit-Unsicherheiten** (statistisch), keine
  systematischen Messunsicherheiten der Sonde/Elektronik.

---

## 10. Tests

`tests/test_analyse.py` ist ohne pytest lauffähig (`python tests/test_analyse.py`)
und prüft auf **synthetischen** Kennlinien mit bekannten Sollwerten:

- alle Filtermethoden (inkl. `none`) laufen fehlerfrei durch;
- ideale Kennlinie: `V_fl, V_p` (beide Methoden), `T_e`, `R_diff_min` innerhalb Toleranz;
- verrauschte Kennlinie mit ~200 Ω Serienwiderstand: `R_diff_min` steigt korrekt an;
- Plasmadichte plausibel (Größenordnung, positiv);
- CSV mit doppelten V-Werten und Hin-/Rück-Sweep: Hysterese erkannt, V nach
  Mittelung streng monoton;
- Strom-Korrektur & Resampling;
- alle Matplotlib-Figuren lassen sich headless ohne Fehler erzeugen und speichern.

Das synthetische Modell entspricht dem Simulator des Messframeworks
(`I = I_ion + I_e + Rauschen`), sodass die Rückgewinnung der eingestellten
Parameter geprüft werden kann.
