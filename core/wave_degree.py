"""
core/wave_degree.py — Elliott-Wellen-Degree-System für WaveBasis Pro

DESIGN-REGEL:
  ✓  Nur reine Daten – kein PyQt, kein UI, keine Zeichenlogik
  ✓  Gibt Label-Format, Farbe und Linienstärke pro Degree zurück
  ✗  Keine DrawingObject-Mutation

Elliott Wave Degrees (von groß nach klein):
  Grand Supercycle  – Jahrzehnte/Jahrhunderte
  Supercycle        – mehrere Jahre
  Cycle             – 1–several Jahre
  Primary           – Monate
  Intermediate      – Wochen
  Minor             – Tage
  Minute            – Stunden
  Minuette          – Minuten
  Subminuette       – Sekunden/Ticks

Jeder Degree hat:
  - id:         interner Schlüssel ("grand_supercycle" etc.)
  - name:       Anzeigename ("Grand Supercycle")
  - short:      Kurzname ("GSC")
  - color:      Hex-Farbe für Linie und Labels
  - width:      Linienstärke (float)
  - label_fmt:  "roman"  → I II III IV V  /  A B C
                "roman_lower" → i ii iii iv v  /  a b c
                "arabic" → 1 2 3 4 5  /  A B C
                "circle" → ① ② ③ ④ ⑤  /  Ⓐ Ⓑ Ⓒ

Gespeichert in obj.extra['degree'] als degree_id (string).
"""

from typing import Dict, List, Optional
from dataclasses import dataclass


# ---------------------------------------------------------------------------
# Label-Sets
# ---------------------------------------------------------------------------

_IMPULSE_LABELS: Dict[str, List[str]] = {
    "roman":       ["0", "I",   "II",   "III",   "IV",  "V"],
    "roman_lower": ["0", "i",   "ii",   "iii",   "iv",  "v"],
    "arabic":      ["0", "1",   "2",    "3",     "4",   "5"],
    "circle":      ["0", "①",  "②",   "③",    "④",  "⑤"],
    "bracket":     ["0", "(1)", "(2)",  "(3)",   "(4)", "(5)"],
}

_CORRECTIVE_LABELS: Dict[str, Dict[str, List[str]]] = {
    "ew_abc": {
        "roman":       ["0", "A",  "B",  "C"],
        "roman_lower": ["0", "a",  "b",  "c"],
        "arabic":      ["0", "A",  "B",  "C"],
        "circle":      ["0", "Ⓐ", "Ⓑ", "Ⓒ"],
        "bracket":     ["0", "(A)","(B)","(C)"],
    },
    "ew_wxy": {
        "roman":       ["0", "W",  "X",  "Y"],
        "roman_lower": ["0", "w",  "x",  "y"],
        "arabic":      ["0", "W",  "X",  "Y"],
        "circle":      ["0", "Ⓦ", "Ⓧ", "Ⓨ"],
        "bracket":     ["0", "(W)","(X)","(Y)"],
    },
    "ew_wxyxz": {
        "roman":       ["0", "W",  "X",  "Y",  "X",  "Z"],
        "roman_lower": ["0", "w",  "x",  "y",  "x",  "z"],
        "arabic":      ["0", "W",  "X",  "Y",  "X",  "Z"],
        "circle":      ["0", "Ⓦ", "Ⓧ", "Ⓨ", "Ⓧ", "Ⓩ"],
        "bracket":     ["0", "(W)","(X)","(Y)","(X)","(Z)"],
    },
    "ew_triangle": {
        "roman":       ["0", "A",  "B",  "C",  "D",  "E"],
        "roman_lower": ["0", "a",  "b",  "c",  "d",  "e"],
        "arabic":      ["0", "A",  "B",  "C",  "D",  "E"],
        "circle":      ["0", "Ⓐ", "Ⓑ", "Ⓒ", "Ⓓ", "Ⓔ"],
        "bracket":     ["0", "(A)","(B)","(C)","(D)","(E)"],
    },
}

# Impulse Arten
_IMPULSE_KINDS = {"ew_impulse", "ew_ld", "ew_ed"}


# ---------------------------------------------------------------------------
# Degree-Definitionen
# ---------------------------------------------------------------------------

@dataclass
class WaveDegree:
    id:         str
    name:       str
    short:      str
    color:      str    # Hex
    width:      float  # Linienstärke
    label_fmt:  str    # "roman" | "roman_lower" | "arabic" | "circle" | "bracket"
    font_size:  int    # Label-Schriftgröße
    timeframe:  str    # Typischer Timeframe (nur als Hinweis)


DEGREES: List[WaveDegree] = [
    WaveDegree("grand_supercycle", "Grand Supercycle", "GSC",
               "#FF4444", 3.0, "roman",       17, "Monatlich+"),
    WaveDegree("supercycle",       "Supercycle",       "SC",
               "#FF8800", 2.5, "roman",       15, "Wöchentlich"),
    WaveDegree("cycle",            "Cycle",            "CYC",
               "#FFCC00", 2.0, "roman",       14, "Täglich"),
    WaveDegree("primary",          "Primary",          "PRI",
               "#88FF44", 1.8, "bracket",     13, "H4/D1"),
    WaveDegree("intermediate",     "Intermediate",     "INT",
               "#44CCFF", 1.5, "roman_lower", 12, "H1/H4"),
    WaveDegree("minor",            "Minor",            "MIN",
               "#8888FF", 1.3, "roman_lower", 11, "M30/H1"),
    WaveDegree("minute",           "Minute",           "MNT",
               "#CC88FF", 1.0, "circle",      11, "M5/M15"),
    WaveDegree("minuette",         "Minuette",         "MNE",
               "#FF88CC", 0.8, "circle",      10, "M1/M5"),
    WaveDegree("subminuette",      "Subminuette",      "SME",
               "#AAAAAA", 0.7, "arabic",      10, "Tick/M1"),
]

# Schnell-Lookup per ID
DEGREE_BY_ID: Dict[str, WaveDegree] = {d.id: d for d in DEGREES}

# Standard-Degree wenn keiner gesetzt
DEFAULT_DEGREE_ID = "minor"


# ---------------------------------------------------------------------------
# Öffentliche API
# ---------------------------------------------------------------------------

def get_degree(degree_id: str) -> WaveDegree:
    """Gibt WaveDegree für ID zurück, Fallback auf Minor."""
    return DEGREE_BY_ID.get(degree_id, DEGREE_BY_ID[DEFAULT_DEGREE_ID])


def get_labels(kind: str, degree_id: str) -> List[str]:
    """
    Gibt die Label-Liste für ein Wellen-Objekt zurück,
    angepasst an Degree-Label-Format.
    """
    degree = get_degree(degree_id)
    fmt    = degree.label_fmt

    if kind in _IMPULSE_KINDS:
        labels = _IMPULSE_LABELS.get(fmt, _IMPULSE_LABELS["arabic"])
    else:
        corrective = _CORRECTIVE_LABELS.get(kind)
        if corrective:
            labels = corrective.get(fmt, corrective.get("arabic", ["0","A","B","C"]))
        else:
            labels = ["0", "1", "2", "3", "4", "5"]

    return labels


def degree_ids() -> List[str]:
    return [d.id for d in DEGREES]


def degree_display_names() -> List[str]:
    """Für ComboBox: "Grand Supercycle (GSC)" etc."""
    return [f"{d.name}  [{d.short}]" for d in DEGREES]
