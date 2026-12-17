"""
CSV-Lademodul für Langmuir-Rohdaten
=====================================
Unterstützt zwei Messformate:

Format A – SMU-only (Test_LPM_Control_Test.py, Modus 1):
  Spalten: Zeitstempel_PC, DMM_Zeit_Rel_S, Spannung_Soll_V, Spannung_Ist_V,
           Strom_Ist_A, Strom_SMU_A, Modus
  Auswertung: Spannung = Spannung_Ist_V, Strom = Strom_SMU_A

Format B – SMU + Keithley-DMM (Test_LPM_Control_Test.py, Modus 2):
  Gleiche Spalten, aber:
  Auswertung: Spannung = Spannung_Ist_V, Strom = Strom_Ist_A (= Keithley-Messung)

Format C – Altes Rohdaten-Format (langmuir_v4.x):
  Spalten: spannung_V, strom_A  (+ optionale Kommentarzeilen mit #)

Rückgabe immer: (V_array, I_array, meta_dict)

Nachbearbeitung (für alle Formate):
  • Hin-/Rück-Sweep-Erkennung (Hysterese) mit wählbarer Richtung
  • Mittelung identischer Spannungswerte (verhindert dV=0 bei np.gradient)
"""

from __future__ import annotations

import csv
import re
from pathlib import Path
from typing import Optional

import numpy as np


class FormatFehler(ValueError):
    """Wird ausgelöst wenn das CSV-Format nicht erkannt werden kann."""


# Gültige Sweep-Richtungs-Optionen (von der GUI importiert)
SWEEP_RICHTUNGEN = ("alle", "hin", "rueck")


def _zeilen_lesen(pfad: Path) -> list[list[str]]:
    """CSV lesen, Kommentarzeilen und Leerzeilen überspringen."""
    zeilen = []
    with open(pfad, "r", encoding="utf-8", errors="replace") as f:
        reader = csv.reader(f)
        for zeile in reader:
            if not zeile:
                continue
            if zeile[0].strip().startswith("#"):
                continue
            zeilen.append([z.strip() for z in zeile])
    return zeilen


def _als_float(wert: str) -> float:
    """Robuste Float-Konvertierung; gibt NaN zurück statt Exception."""
    try:
        return float(wert)
    except (ValueError, TypeError):
        return float("nan")


# ====================================================================== #
#  Nachbearbeitung: Sweep-Richtung + Mittelung doppelter V-Werte
# ====================================================================== #

def _hin_rueck_aufteilen(
    V: np.ndarray, I: np.ndarray
) -> tuple[tuple[np.ndarray, np.ndarray], tuple[np.ndarray, np.ndarray], bool]:
    """
    Einen Sweep in Hin- und Rück-Segment aufteilen (in Aufnahme-Reihenfolge).

    Erkennt den Umkehrpunkt als globales Maximum (Hin steigend, Rück fallend)
    oder globales Minimum (Hin fallend, Rück steigend), sofern dieser deutlich
    im Inneren der Datenreihe liegt.

    Rückgabe
    --------
    (V_hin, I_hin), (V_rueck, I_rueck), hysterese_erkannt
    Bei monotonem Sweep: Hin = alle Punkte, Rück = leer.
    """
    n = len(V)
    if n < 6:
        return (V, I), (np.array([]), np.array([])), False

    i_max = int(np.argmax(V))
    i_min = int(np.argmin(V))
    rand  = max(3, n // 20)   # Umkehrpunkt muss mind. 5 % vom Rand entfernt sein

    turn: Optional[int] = None
    if rand < i_max < n - 1 - rand:
        turn = i_max   # erst steigend, dann fallend
    elif rand < i_min < n - 1 - rand:
        turn = i_min   # erst fallend, dann steigend

    if turn is None:
        # Monoton (kein echter Umkehrpunkt) → kein Rück-Sweep
        return (V, I), (np.array([]), np.array([])), False

    hin   = (V[: turn + 1], I[: turn + 1])
    rueck = (V[turn + 1:],  I[turn + 1:])
    return hin, rueck, True


def _mittele_doppelte(V: np.ndarray, I: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """
    Nach V sortieren und Ströme bei identischen Spannungswerten mitteln.

    Verhindert doppelte V-Punkte (dV = 0), die bei np.gradient zu inf/nan führen.
    """
    if len(V) == 0:
        return V, I
    ordnung = np.argsort(V, kind="mergesort")
    V, I    = V[ordnung], I[ordnung]

    # Eindeutige V-Werte; Ströme je Gruppe mitteln
    V_u, inverse = np.unique(V, return_inverse=True)
    if len(V_u) == len(V):
        return V, I   # keine Duplikate
    summe  = np.bincount(inverse, weights=I)
    anzahl = np.bincount(inverse)
    I_u    = summe / anzahl
    return V_u, I_u


def _nachbearbeiten(
    V_roh: list[float],
    I_roh: list[float],
    sweep_richtung: str,
    meta_basis: dict,
) -> tuple[np.ndarray, np.ndarray, dict]:
    """
    Gemeinsame Nachbearbeitung aller Formate.

    1. Hin-/Rück-Sweep erkennen und gewähltes Segment auswählen.
    2. Identische V-Werte mitteln, nach V sortieren.
    3. Meta-Dictionary mit Hysterese-Infos ergänzen.
    """
    if sweep_richtung not in SWEEP_RICHTUNGEN:
        raise ValueError(
            f"sweep_richtung muss einer von {SWEEP_RICHTUNGEN} sein, erhalten: '{sweep_richtung}'"
        )

    V_arr = np.asarray(V_roh, dtype=float)
    I_arr = np.asarray(I_roh, dtype=float)

    (V_hin, I_hin), (V_rueck, I_rueck), hysterese = _hin_rueck_aufteilen(V_arr, I_arr)

    verwendete_richtung = sweep_richtung
    if sweep_richtung == "hin":
        V_sel, I_sel = V_hin, I_hin
    elif sweep_richtung == "rueck":
        if len(V_rueck) >= 5:
            V_sel, I_sel = V_rueck, I_rueck
        else:
            # Kein (ausreichender) Rück-Sweep vorhanden → auf Hin zurückfallen
            V_sel, I_sel = V_hin, I_hin
            verwendete_richtung = "hin (kein Rück-Sweep)"
    else:  # "alle"
        V_sel = np.concatenate([V_hin, V_rueck])
        I_sel = np.concatenate([I_hin, I_rueck])

    V_final, I_final = _mittele_doppelte(V_sel, I_sel)

    meta = dict(meta_basis)
    meta.update({
        "n_punkte":           len(V_final),
        "hysterese":          hysterese,
        "sweep_richtung":     verwendete_richtung,
        "n_hin":              int(len(V_hin)),
        "n_rueck":            int(len(V_rueck)),
    })
    return V_final, I_final, meta


# ====================================================================== #
#  Hauptfunktion
# ====================================================================== #

def csv_laden(
    pfad: str | Path,
    strom_quelle: str = "auto",
    sweep_richtung: str = "alle",
) -> tuple[np.ndarray, np.ndarray, dict]:
    """
    CSV-Rohdatei einlesen und (V, I, meta) zurückgeben.

    Parameter
    ----------
    pfad : str | Path
        Pfad zur CSV-Datei.
    strom_quelle : str
        "smu"      → Strom_SMU_A  (SMU-Gesamtstrom, Modus 1)
        "keithley" → Strom_Ist_A  (Keithley-Plattenanteil, Modus 2)
        "auto"     → wird aus dem Dateiformat erschlossen
    sweep_richtung : str
        "alle"  → Hin- und Rück-Sweep zusammen (identische V gemittelt)
        "hin"   → nur Hin-Sweep
        "rueck" → nur Rück-Sweep (fällt auf Hin zurück wenn keiner vorhanden)

    Rückgabe
    --------
    V : np.ndarray   Spannungsarray (V), nach Größe sortiert
    I : np.ndarray   Stromarray (A), korrespondierend zu V
    meta : dict      Metadaten: format, n_punkte, modus, strom_quelle, datei,
                     hysterese, sweep_richtung, n_hin, n_rueck, punkte_verworfen
    """
    pfad = Path(pfad)
    if not pfad.exists():
        raise FileNotFoundError(f"Datei nicht gefunden: {pfad}")

    zeilen = _zeilen_lesen(pfad)
    if len(zeilen) < 2:
        raise FormatFehler("Datei enthält zu wenige Datenzeilen.")

    kopfzeile = [s.lower() for s in zeilen[0]]
    daten     = zeilen[1:]

    # ── Format A/B: neues Format mit 7 Spalten ──────────────────────────────
    if "spannung_ist_v" in kopfzeile:
        try:
            idx_v      = kopfzeile.index("spannung_ist_v")
            idx_i_dmm  = kopfzeile.index("strom_ist_a")
            idx_i_smu  = kopfzeile.index("strom_smu_a")
            idx_modus  = kopfzeile.index("modus") if "modus" in kopfzeile else None
        except ValueError as e:
            raise FormatFehler(f"Erwartete Spalte fehlt: {e}") from e

        modus_str = ""
        if idx_modus is not None and daten:
            modus_str = daten[0][idx_modus] if len(daten[0]) > idx_modus else ""

        if strom_quelle == "auto":
            guardring_modus = "guardring" in modus_str.lower()
            strom_quelle_final = "keithley" if guardring_modus else "smu"
        else:
            strom_quelle_final = strom_quelle

        idx_i = idx_i_dmm if strom_quelle_final == "keithley" else idx_i_smu

        V_liste, I_liste = [], []
        gesamt_eingelesen = 0
        for zeile in daten:
            if len(zeile) <= max(idx_v, idx_i):
                continue
            gesamt_eingelesen += 1
            v = _als_float(zeile[idx_v])
            i = _als_float(zeile[idx_i])
            if not (np.isnan(v) or np.isnan(i)):
                V_liste.append(v)
                I_liste.append(i)

        meta_basis = {
            "format":           "neu",
            "modus":            modus_str,
            "strom_quelle":     strom_quelle_final,
            "datei":            pfad.name,
        }
        V, I, meta = _nachbearbeiten(V_liste, I_liste, sweep_richtung, meta_basis)
        meta["punkte_verworfen"] = gesamt_eingelesen - (meta["n_hin"] + meta["n_rueck"])
        return V, I, meta

    # ── Format C: altes / Framework-Format (spannung_V, strom_A, voltage_V, …) ──
    _hat_spannung = any(re.search(r"spann|volt|bias", c) for c in kopfzeile)
    _hat_strom    = any(re.search(r"strom|current", c) for c in kopfzeile)
    if ("spannung_v" in kopfzeile or "voltage" in kopfzeile or "spannung" in kopfzeile
            or (_hat_spannung and _hat_strom)):
        idx_v, idx_i = None, None
        for i, name in enumerate(kopfzeile):
            if re.search(r"spann|volt|bias", name):
                idx_v = i
            if re.search(r"strom_a$|current_a$|strom$|current$", name):
                idx_i = i
        if idx_v is None:
            idx_v = 0
        if idx_i is None:
            idx_i = 1

        V_liste, I_liste = [], []
        gesamt_eingelesen = 0
        for zeile in daten:
            if len(zeile) <= max(idx_v, idx_i):
                continue
            gesamt_eingelesen += 1
            v = _als_float(zeile[idx_v])
            i = _als_float(zeile[idx_i])
            if not (np.isnan(v) or np.isnan(i)):
                V_liste.append(v)
                I_liste.append(i)

        meta_basis = {
            "format":           "alt",
            "modus":            "SMU-only",
            "strom_quelle":     "smu",
            "datei":            pfad.name,
        }
        V, I, meta = _nachbearbeiten(V_liste, I_liste, sweep_richtung, meta_basis)
        meta["punkte_verworfen"] = gesamt_eingelesen - (meta["n_hin"] + meta["n_rueck"])
        return V, I, meta

    # ── Fallback: erste zwei numerische Spalten versuchen ───────────────────
    V_liste, I_liste = [], []
    gesamt_eingelesen = 0
    for zeile in daten:
        if len(zeile) >= 2:
            gesamt_eingelesen += 1
            v = _als_float(zeile[0])
            i = _als_float(zeile[1])
            if not (np.isnan(v) or np.isnan(i)):
                V_liste.append(v)
                I_liste.append(i)

    if len(V_liste) < 5:
        raise FormatFehler(
            f"Format nicht erkannt. Kopfzeile war: {zeilen[0]}"
        )

    meta_basis = {
        "format":           "unbekannt",
        "modus":            "?",
        "strom_quelle":     "?",
        "datei":            pfad.name,
    }
    V, I, meta = _nachbearbeiten(V_liste, I_liste, sweep_richtung, meta_basis)
    meta["punkte_verworfen"] = gesamt_eingelesen - (meta["n_hin"] + meta["n_rueck"])
    return V, I, meta
