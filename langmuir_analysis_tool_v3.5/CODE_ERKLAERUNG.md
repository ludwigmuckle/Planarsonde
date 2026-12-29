# Code-Erklärung — Langmuir-Analyse-Tool (v3)

Diese Datei erklärt **Aufbau, Methoden und physikalischen Hintergrund** des
Analyse-Tools. Sie ist als Grundlage für einen schriftlichen Bericht gedacht:
jeder Abschnitt lässt sich eigenständig lesen und paraphrasieren.

> **Hinweis zum Stand (v3):** Abschnitt 0 unten beschreibt die **aktuelle**
> Auswerte-Pipeline und hat Vorrang. Die physikalischen Hintergründe in den
> Abschnitten 2 ff. gelten unverändert; wo ältere Abschnitte abweichende
> Pipeline-Details nennen (z. B. „Glättung vor V_fl", fester Ionenfit-Bereich),
> ist Abschnitt 0 maßgeblich.

---

## 0. Aktuelle Auswerte-Pipeline (v3) & Qualitäts-Flags

Verarbeitet werden **reine Hin-Sweeps** (ΔV > 0). Grundprinzip: **keine
Doppelglättung** — die Ableitungen und alle Fits arbeiten auf den **Rohdaten**.

**Reihenfolge (`LangmuirAnalyzer.analyze`):**
1. **Ableitungen** `dI/dV`, `d²I/dV²` per Savitzky-Golay **direkt auf den Rohdaten**
   (`savgol_filter(I_roh, win, polyorder=3, deriv=1/2, delta=dV)`). Vorglätten von
   `I(V)` erzeugt am Übergang einen Unterschwinger und verschiebt `V_fl` (+60–70 mV)
   — daher bewusst vermieden. Das Fenster ist **spannungsadaptiv**:
   `win = round(0,40 V / dV)`, ungerade, geklemmt auf `[5, (N//5)|1]`.
2. **Leermessungs-Detektor** (Stufe 0): Bei fehlendem Plasmasignal (flache,
   rauschbegrenzte Kennlinie) werden die Plasma-Fits übersprungen
   (`V_fl=V_p=T_e=I_e_sat=NaN`), Flag `LEERMESSUNG` gesetzt und stattdessen
   Offsetstrom, RMS-Rauschen, Peak-to-Peak sowie Leckwiderstand `R_leck` (globaler
   Linearfit) ausgegeben.
3. **Plasmapotential** `V_p = argmax(dI/dV)`, `R_diff_min = 1/max(dI/dV)`; zusätzlich
   `V_p` aus dem Nulldurchgang von `d²I/dV²`. Rand-Check → Flag `V_P_AM_RAND`.
4. **Ionensättigung** mit **Existenzprüfung**: nur gültig, wenn unterhalb
   `v_ion_cap = min(V_p−0,4, −0,3)` genügend flache Punkte liegen und der Sweep
   negativ genug beginnt. Sonst `I_ion = NaN`, Flag `KEINE_IONSAT`, **keine**
   Subtraktion. Sonst linearer Fit (bzw. Mittelwert bei kurzem Ast → `KURZE_IONSAT`);
   `I_e = I_roh − I_ion(V)`. Qualität: `OFFSET>0`, `ION_SNR<1`, `ION_SNR_NIEDRIG`.
5. **Schwebepotential** `V_fl` robust: 0 Durchgänge → `NaN` + `KEIN_V_FL`;
   1 → Interpolation; Cluster (eng) → lokaler Fit + `MULTI_ZC(n)`; viele
   Rauschdurchgänge → letzter Durchgang + `RAUSCH_ZC(n)`.
6. **Elektronentemperatur** `T_e` aus der `ln(I_e)`-Steigung, Fit **nur auf 5–65 %**
   des Übergangs `[V_fl, V_p]` (vermeidet Abkrümmung nahe `V_p`). Fallbacks bei
   fehlendem `V_fl`/Rauschen/ohne Ionenast. `R² < 0,97` → `TE_R2_NIEDRIG`.
   Zusätzlich **Intervall-Sensitivität** (T_e bei 55/65/75 % Obergrenze).
7. **Elektronensättigung** `I_e_sat`: lokaler Fit **nach dem Knie** (ab `dI/dV`
   unter 5 % des Maximums), begrenzt auf 20 V, auf `V_p` extrapoliert. Flags
   `KEINE_ESAT` / `KURZE_ESAT`. Steigt der Ast über die erfasste Spanne noch um
   mehr als 15 % an (planare Sonde → Sheath-Expansion, kein Plateau) →
   `ESAT_UNGESAETTIGT`; der `n_e(I_e_sat)`-Quercheck wird dann als unzuverlässig
   markiert (nur `n_e` aus dem Ionenstrom bleibt belastbar).
8. **Differentieller Widerstand**: `R_diff(V)=1/(dI/dV)`, maskiert wo
   `dI/dV ≤ 3·σ_dI`. Ausgegeben: `R_diff_min` (bei `V_p`), `R_diff(V_fl)`,
   `R_diff_ion = 1/m_ion`, `R_diff_esat = 1/m_esat`.

**Qualitäts-Flags** erscheinen im Ergebnisblock, im Protokoll und im CSV-Export:

| Flag | Bedeutung |
|---|---|
| `LEERMESSUNG` | kein Plasmasignal; nur Offset/Rausch/Leckwiderstand |
| `KEINE_IONSAT` | keine Ionensättigung erfasst → `I_ion`/`n_e` nicht bestimmbar |
| `KURZE_IONSAT` | Ionenast zu kurz → Mittelwert statt Fit |
| `OFFSET>0` / `ION_SNR<1` / `ION_SNR_NIEDRIG` | Ionenstrom positiv bzw. rauschdominiert |
| `KEIN_V_FL` | kein Nulldurchgang (z. B. Sweep ab 0 V oder positiver Offset) |
| `MULTI_ZC(n)` / `RAUSCH_ZC(n)` | mehrere/verrauschte Nulldurchgänge bei `V_fl` |
| `V_P_AM_RAND` | `V_p` am Sweep-Rand (z. B. Zoom-Sweep) |
| `TE_R2_NIEDRIG` | `ln(I_e)`-Fit `R² < 0,97` |
| `KEINE_ESAT` / `KURZE_ESAT` | Elektronensättigung nicht/zu kurz erfasst |
| `ESAT_UNGESAETTIGT` | Elektronenast sättigt nicht (steigt > 15 % weiter) → `n_e(I_e_sat)` unzuverlässig |

Grundsatz: **problematische Fälle liefern NaN + Flag statt scheinbar gültiger
Zahlen.** Einheiten werden konsistent formatiert (Strom < 0,1 mA in µA,
Widerstand < 1 kΩ in Ω).

---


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
- **`plausibilitaet_pruefen(results)`** — physikalische Plausibilitätsprüfung
  (siehe Abschnitt 12). Gibt eine Liste von Warntexten zurück und **verändert die
  Physik nicht** — sie macht nur sichtbar, wenn ein Ergebnis Anzeichen gebrochener
  Annahmen trägt.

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

- **Einzel-Langmuirsonde, planare Geometrie**, dünnes-Schicht-(Bohm-)Regime
  (λ_D ≪ Sondenabmessung). *Nicht* das OML-Regime — OML (Ionenstrom ∝ √V, dünne
  zylindrische/sphärische Sonde) ist ein anderes Modell und hier nicht implementiert.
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

---

## 11. Anwendungshinweise: Kammerwand-/Plume-Rand eines RIT-Triebwerks

Spezifischer Einsatz: Untersuchung des **Potentials an der Vakuumkammerwand,
außerhalb des Ionenstrahls** eines Radiofrequenz-Ionentriebwerks (RIT). Dafür gilt:

**Was gut passt**
- **Planare (flächenbündige) Wandsonde** → die im Tool angenommene planare
  Geometrie und das Bohm-Sheath-Modell (Faktor 0.61) sind hier die richtige Wahl
  (anders als bei einer dünnen Zylindersonde, die OML erfordern würde).
- **Außerhalb des Strahls** befinden sich nur **thermische Ladungsaustausch-(CEX-)Ionen**
  des Treibstoffs, keine monoenergetischen Strahlionen → die Bohm-Annahme
  (thermische Ionen) ist erfüllt. (Innerhalb des Strahls wäre die Auswertung ungültig.)
- Die eigentlichen Zielgrößen **V_p und V_fl (Wandpotential)** werden robust und
  weitgehend unabhängig von den unten genannten Dichte-Vorbehalten bestimmt
  (zwei V_p-Methoden als Quercheck).
- Spike-/Median-Filter helfen gegen Störungen in der Prüfstandsumgebung.

**Was angepasst / beachtet werden muss**
Die Standardeinstellungen des Tools sind bereits auf diesen Anwendungsfall
eingestellt: **Gas = Xenon**, **Rauschgrenze = 10⁻⁸ A**, **Ionenfit-Bereich =
automatisch** (untere ~40 % des Spannungsbereichs unter V_fl), **T_e-Fit =
automatisch [V_fl, V_p]**. Damit liefert das Tool ohne weitere Einstellungen
sinnvolle Werte, *sofern die Daten die Information enthalten*. Weiterhin zu
beachten bzw. bei Bedarf anzupassen:
1. **Gas** auf das tatsächliche Treibgas prüfen (Default Xe; bei Krypton umstellen).
   Falsche Ionenmasse verfälscht `v_Bohm` und damit `n_e`.
2. **Ionensättigung / n_e.** Im tenuen Plume-Rand ist der Ionenstrom (~µA) rund
   1000× kleiner als der Elektronenstrom (~mA) und verschwindet auf der mA-Skala
   im Rauschen. Dann meldet die Plausibilitätsprüfung „keine Ionensättigung
   erfasst" und `n_e` ist unzuverlässig — das ist eine **Mess-/Datengrenze**, kein
   Rechenfehler. `V_p`, `V_fl`, `T_e` bleiben verwendbar.
3. **T_e-Fenster.** Sitzt `V_p` auf einem scharfen dI/dV-Einschalt-Peak, wird das
   automatische Fenster [V_fl, V_p] zu schmal → `T_e` zu klein. Die Prüfung warnt;
   per ROI/manuellem T_e-Bereich korrigieren.
4. **RF-Kompensation (wichtigster Vorbehalt).** Ein RIT ionisiert per RF (~1 MHz).
   Oszilliert das Plasmapotential am Messort mit der RF, **gleichrichtet die
   Sondenschicht** das Signal und die zeitgemittelte Kennlinie wird verzerrt →
   `T_e` wird **systematisch überschätzt**, `V_p` verschoben. Das ist ein
   **Mess-/Hardware-Thema** (RF-kompensierte Sonde mit Drosseln/Referenzelektrode)
   und lässt sich durch die Nachverarbeitung **nicht** korrigieren. Vor der
   Auswertung klären, ob die Daten RF-kompensiert sind.
5. **Debye-Länge vs. Sondengröße.** Bei niedriger Dichte wird λ_D groß
   (`λ_D ≈ 7430·√(T_e[eV]/n_e[m⁻³])` m; bei T_e = 2 eV, n_e = 10¹⁴ m⁻³ → ≈ 1 mm).
   Das Bohm-Planar-Modell setzt λ_D ≪ Sondenabmessung voraus. Ist die Sonde klein
   oder die Dichte sehr niedrig, wird die Scheidenexpansion relevant — der lineare
   Ionensättigungs-Fit des Tools mildert das teilweise, hebt es aber nicht auf.
6. **Guard-Ring-Betrieb** (Keithley-Strom, Modus 2 des Messframeworks) erzwingt
   nahezu 1D-planare Sammlung; dann sollte die Ionensättigung flach sein (geringe
   Scheidenexpansions-Steigung). Das ist der „saubere" Fall für die planare Annahme.

**Kurzfazit:** Formeln und Implementierung sind korrekt und für eine planare
Wandsonde angemessen. Für diesen Einsatz sind vor allem **Gas (Xe), Fit-Bereiche,
Rauschgrenze und — physikalisch am kritischsten — die RF-Kompensation** zu
beachten. `V_p`/`V_fl` sind die belastbaren Ergebnisse; `n_e` nur so gut wie die
erfasste Ionensättigung.

---

## 12. Plausibilitätsprüfung (Fit-Güte ≠ physikalische Richtigkeit)

Ein hoher `R²` bedeutet nur, dass die **Gerade gut durch die gewählten Punkte**
passt — nicht, dass die **Annahmen** stimmen. Beispiel: Sitzt `V_p` auf einem
steilen Einschalt-Peak von `dI/dV` (statt am wahren Plasmapotential), wird das
`T_e`-Fit-Fenster winzig, der Fit hat `R² ≈ 0.97` und liefert trotzdem ein viel
zu kleines `T_e`. Ebenso kann die Engine aus reinem Rauschen (z. B. RF-Einstreuung)
scheinbar saubere Zahlen erzeugen (`T_e` groß, `R²` nahe 0).

`plausibilitaet_pruefen(results)` prüft deshalb nach jeder Analyse mehrere
physikalische Kriterien und **warnt** (im Protokoll, in der Ergebnis-Box und als
Kommentar in der Ergebnis-CSV), ohne das Ergebnis zu verändern:

| Kriterium | Hinweis bedeutet |
|---|---|
| `I_ion_sat ≥ 0` | keine echte Ionensättigung erfasst → `n_e` unzuverlässig |
| `R²(ln I_e) < 0.9` | `T_e`-Fit unsicher (nicht-Maxwellsch / Störung / Bereich) |
| `V_p − V_fl < 1 V` | sehr schmaler Übergang → `T_e` evtl. unterschätzt |
| `T_e < 0.3` oder `> 15 eV` | außerhalb typischer Laborwerte |
| `V_p(dI/dV)` vs. `V_p(d²I/dV²=0)` weichen stark ab | `V_p`-Bestimmung uneindeutig |

**Wichtig für die Interpretation:** Diese Prüfung ersetzt nicht das physikalische
Urteil. Sie verhindert aber, dass fragwürdige Ergebnisse unbemerkt als Fakten
übernommen werden — die Entscheidung bleibt beim Auswertenden. Die Schwellen sind
konservative Richtwerte und in `physics/langmuir_analysis.py` dokumentiert.

