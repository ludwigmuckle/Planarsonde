"""
CSV-Lademodul für Langmuir-Rohdaten (reine Hin-Sweeps, ΔV > 0)
================================================================
Unterstützte Formate:

Format A/B – Messformat (7 Spalten):
  Zeitstempel_PC, DMM_Zeit_Rel_S, Spannung_Soll_V, Spannung_Ist_V,
  Strom_Ist_A, Strom_SMU_A, Modus  (Einfache Sonde / Guardring Sonde)
  Auswertung: Spannung = Spannung_Ist_V
    • Einfache Sonde : Strom = Strom_SMU_A
    • Guardring      : Strom = Strom_Ist_A (Keithley-Innenstrom)

Format C – Altes/Framework-Format: spannung_V, strom_A bzw. voltage_V, current_A.

Rückgabe immer: (V, I, meta). Es werden nur Hin-Sweeps erwartet; identische
Spannungswerte werden gemittelt (verhindert dV = 0 bei der Ableitung), danach
wird nach V sortiert.
"""

from __future__ import annotations

import csv
import re
from pathlib import Path

import numpy as np


class FormatFehler(ValueError):
    """Wird ausgelöst wenn das CSV-Format nicht erkannt werden kann."""


def _zeilen_lesen(pfad: Path) -> list[list[str]]:
    zeilen = []
    with open(pfad, "r", encoding="utf-8", errors="replace") as f:
        for zeile in csv.reader(f):
            if not zeile or zeile[0].strip().startswith("#"):
                continue
            zeilen.append([z.strip() for z in zeile])
    return zeilen


def _als_float(wert: str) -> float:
    try:
        return float(wert)
    except (ValueError, TypeError):
        return float("nan")


def _mittele_doppelte(V: np.ndarray, I: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Nach V sortieren und Ströme bei identischen Spannungswerten mitteln."""
    if len(V) == 0:
        return V, I
    ordnung = np.argsort(V, kind="mergesort")
    V, I = V[ordnung], I[ordnung]
    V_u, inverse = np.unique(V, return_inverse=True)
    if len(V_u) == len(V):
        return V, I
    summe = np.bincount(inverse, weights=I)
    anzahl = np.bincount(inverse)
    return V_u, summe / anzahl


def _aufbereiten(V_roh, I_roh, meta_basis) -> tuple[np.ndarray, np.ndarray, dict]:
    V = np.asarray(V_roh, dtype=float)
    I = np.asarray(I_roh, dtype=float)
    n_eingelesen = len(V)
    V, I = _mittele_doppelte(V, I)
    meta = dict(meta_basis)
    meta["n_punkte"] = len(V)
    meta["punkte_verworfen"] = n_eingelesen - len(V)
    return V, I, meta


def csv_laden(pfad: str | Path, strom_quelle: str = "auto") -> tuple[np.ndarray, np.ndarray, dict]:
    """
    CSV-Rohdatei einlesen und (V, I, meta) zurückgeben.

    strom_quelle: "smu" → Strom_SMU_A, "keithley" → Strom_Ist_A,
                  "auto" → aus Modus-Feld erschlossen (Guardring → keithley).
    meta: format, n_punkte, modus, strom_quelle, datei, punkte_verworfen
    """
    pfad = Path(pfad)
    if not pfad.exists():
        raise FileNotFoundError(f"Datei nicht gefunden: {pfad}")

    zeilen = _zeilen_lesen(pfad)
    if len(zeilen) < 2:
        raise FormatFehler("Datei enthält zu wenige Datenzeilen.")

    kopfzeile = [s.lower() for s in zeilen[0]]
    daten = zeilen[1:]

    # ── Format A/B: 7-Spalten-Messformat ───────────────────────────────────
    if "spannung_ist_v" in kopfzeile:
        try:
            idx_v     = kopfzeile.index("spannung_ist_v")
            idx_i_dmm = kopfzeile.index("strom_ist_a")
            idx_i_smu = kopfzeile.index("strom_smu_a")
            idx_modus = kopfzeile.index("modus") if "modus" in kopfzeile else None
        except ValueError as e:
            raise FormatFehler(f"Erwartete Spalte fehlt: {e}") from e

        modus_str = ""
        if idx_modus is not None and daten and len(daten[0]) > idx_modus:
            modus_str = daten[0][idx_modus]

        if strom_quelle == "auto":
            strom_quelle_final = "keithley" if "guardring" in modus_str.lower() else "smu"
        else:
            strom_quelle_final = strom_quelle
        idx_i = idx_i_dmm if strom_quelle_final == "keithley" else idx_i_smu

        V_l, I_l = [], []
        for z in daten:
            if len(z) <= max(idx_v, idx_i):
                continue
            v, i = _als_float(z[idx_v]), _als_float(z[idx_i])
            if not (np.isnan(v) or np.isnan(i)):
                V_l.append(v); I_l.append(i)
        return _aufbereiten(V_l, I_l, {"format": "messformat", "modus": modus_str,
                                       "strom_quelle": strom_quelle_final, "datei": pfad.name})

    # ── Format C: spannung_V / voltage_V + strom_A / current_A ──────────────
    hat_spannung = any(re.search(r"spann|volt|bias", c) for c in kopfzeile)
    hat_strom    = any(re.search(r"strom|current", c) for c in kopfzeile)
    if ("spannung_v" in kopfzeile or "voltage" in kopfzeile or "spannung" in kopfzeile
            or (hat_spannung and hat_strom)):
        idx_v = idx_i = None
        for i, name in enumerate(kopfzeile):
            if re.search(r"spann|volt|bias", name):
                idx_v = i
            if re.search(r"strom_a$|current_a$|strom$|current$", name):
                idx_i = i
        if idx_v is None:
            idx_v = 0
        if idx_i is None:
            idx_i = 1
        V_l, I_l = [], []
        for z in daten:
            if len(z) <= max(idx_v, idx_i):
                continue
            v, i = _als_float(z[idx_v]), _als_float(z[idx_i])
            if not (np.isnan(v) or np.isnan(i)):
                V_l.append(v); I_l.append(i)
        return _aufbereiten(V_l, I_l, {"format": "alt", "modus": "SMU-only",
                                       "strom_quelle": "smu", "datei": pfad.name})

    # ── Fallback: erste zwei numerische Spalten ─────────────────────────────
    V_l, I_l = [], []
    for z in daten:
        if len(z) >= 2:
            v, i = _als_float(z[0]), _als_float(z[1])
            if not (np.isnan(v) or np.isnan(i)):
                V_l.append(v); I_l.append(i)
    if len(V_l) < 5:
        raise FormatFehler(f"Format nicht erkannt. Kopfzeile war: {zeilen[0]}")
    return _aufbereiten(V_l, I_l, {"format": "unbekannt", "modus": "?",
                                   "strom_quelle": "?", "datei": pfad.name})
