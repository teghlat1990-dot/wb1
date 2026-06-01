"""
core/constants.py
-----------------
Zentrale Konstanten für WaveBasis Pro.
Werden von chart_view, chart_renderer, chart_interaction etc. importiert.
"""

# ---------------------------------------------------------------------------
# Fibonacci-Level (Standard WaveBasis)
# ---------------------------------------------------------------------------
FIBO_LEVELS_WAVEBASIS_DEFAULT: list[float] = [
    0.0, 0.236, 0.382, 0.5, 0.618, 0.786, 1.0,
    1.272, 1.414, 1.618, 2.0, 2.618, 3.618, 4.236,
]

# ---------------------------------------------------------------------------
# Timeframe-Sequenz (aufsteigend nach Dauer)
# ---------------------------------------------------------------------------
TIMEFRAME_SEQUENCE: list[str] = [
    "M1", "M5", "M15", "M30",
    "H1", "H4",
    "D1", "W1", "W2", "MN1", "MN3",
]

# ---------------------------------------------------------------------------
# Timeframe → Sekunden
# ---------------------------------------------------------------------------
TIMEFRAME_SECONDS: dict[str, int] = {
    "M1":   60,
    "M5":   300,
    "M15":  900,
    "M30":  1_800,
    "H1":   3_600,
    "H4":   14_400,
    "D1":   86_400,
    "W1":   604_800,
    "W2":   1_209_600,   # 2 Wochen
    "MN1":  2_629_746,   # ⌀ 30,44 Tage (365,25 / 12 × 86400)
    "MN3":  7_889_238,   # ⌀ 3 Monate
}

# ---------------------------------------------------------------------------
# Maximale Candle-History im Speicher
# ---------------------------------------------------------------------------
MAX_CANDLE_HISTORY: int = 50_000
# ---------------------------------------------------------------------------
# App-Metadaten
# ---------------------------------------------------------------------------
APP_NAME:    str = "WaveBasis Pro"
ORG_NAME:    str = "WaveBasis"
KEYRING_SVC: str = "WaveBasisPro"

# ---------------------------------------------------------------------------
# Time-Price Confluence Settings
# ---------------------------------------------------------------------------
# Preistoleranz: Erlaubte Abweichung vom Fibo-Zielpreis als Anteil des
# Preis-Abstands der Referenzwelle. 0.015 = 1,5 % — eng genug für echte
# Cluster, weit genug um Spread/Slippage zu absorbieren.
CONF_TOLERANCE_PRICE: float = 0.015

# Zeittoleranz: Erlaubte Abweichung in Kerzen-Einheiten (Timestamps).
# Wird in calculate_confluence() als Anteil der Zeitlänge genutzt: 0.05 = 5 %
# Für absolute Kerzen-Nutzung: CONF_TOLERANCE_BARS = 2
CONF_TOLERANCE_TIME: float  = 0.05
CONF_TOLERANCE_BARS: int    = 2

# Minimaler Score für die visuelle Cluster-Box (0–100).
# Unter diesem Wert wird _draw_confluence_zone() nicht gezeichnet.
CONF_MIN_SCORE: int         = 80

# Farbe der Confluence-Zonen (WaveBasis-Blau)
COLOR_CONFLUENCE: str       = "#2962ff"

# ---------------------------------------------------------------------------
# WaveBasis Pro Identity Colors
# ---------------------------------------------------------------------------
THEME_BG:    str = "#131722"   # Chart-Hintergrund (Charcoal)
THEME_GRID:  str = "#2b2f36"   # Gitter-Linien
THEME_ACCENT: str = "#f0b90b"  # Gold (Highlights, Fibo-Labels, Alerts)
THEME_WAVE_BLUE: str = "#2962ff"  # Elliott-Standard-Wellenfarbe

# Farben nach Wellen-Grad (Minor → Sub-Minuette)
COLOR_DEGREE_GRAND_SUPERCYCLE: str = "#f0b90b"   # Gold
COLOR_DEGREE_SUPERCYCLE:       str = "#ff6d00"   # Orange
COLOR_DEGREE_CYCLE:            str = "#e91e63"   # Pink/Magenta
COLOR_DEGREE_PRIMARY:          str = "#ffffff"   # Weiß
COLOR_DEGREE_INTERMEDIATE:     str = "#2962ff"   # Blau
COLOR_DEGREE_MINOR:            str = "#ffffff"   # Weiß
COLOR_DEGREE_MINUTE:           str = "#2962ff"   # Blau
COLOR_DEGREE_MINUETTE:         str = "#00c853"   # Grün
COLOR_DEGREE_SUB_MINUETTE:     str = "#00bcd4"   # Cyan
