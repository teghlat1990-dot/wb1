"""
core/theme.py — Dark/Light Theme-System für WaveBasis Pro

DESIGN-REGEL:
  ✓  Ein zentrales Objekt hält alle Farben beider Themes
  ✓  ThemeManager.apply(app, theme) setzt QApplication-Palette + App-StyleSheet
  ✓  ChartView liest Farben via get_theme().chart für Grid, Candles, Hintergrund
  ✓  Alle UI-Module importieren get_theme() statt Farben hart zu kodieren
  ✗  Kein PyQt-Widget-Erstellen hier – nur Farb-Daten und Style-Strings

Zwei Themes:
  "dark"  – Standard (wie bisher: schwarzer Hintergrund)
  "light" – Helles Theme für Tageslicht

Aufgerufen von MainWindow:
  ThemeManager.apply(QApplication.instance(), "light")

Gelesen von ChartView._draw_grid(), _draw_candles() etc.:
  t = get_theme()
  p.setPen(QPen(QColor(t.chart.grid_color), 1))
"""

from __future__ import annotations
from dataclasses import dataclass
from typing import Optional


# ---------------------------------------------------------------------------
# Farb-Gruppen
# ---------------------------------------------------------------------------

@dataclass
class ChartColors:
    """Farben für den Chart-Bereich."""
    background:   str   # Chart-Hintergrund
    grid:         str   # Gitterlinien
    grid_alpha:   int   # 0-255
    axis_text:    str   # Preis/Zeit-Labels
    candle_up:    str   # Bullische Kerze
    candle_down:  str   # Bärische Kerze
    wick:         str   # Dochte (falls separat)
    crosshair:    str   # Fadenkreuz
    selection:    str   # Ausgewähltes Objekt
    rsi_bg:       str   # RSI-Panel Hintergrund


@dataclass
class UIColors:
    """Farben für UI-Elemente (Panels, Dialoge)."""
    window_bg:    str
    panel_bg:     str
    panel_border: str
    title_bg:     str
    title_text:   str
    text_primary: str
    text_secondary: str
    text_muted:   str
    accent:       str   # Blau für Aktiv-Zustände
    accent_hover: str
    input_bg:     str
    input_border: str
    btn_bg:       str
    btn_hover:    str
    separator:    str
    row_alt:      str   # Alternierende Tabellenzeile
    positive:     str   # Grün (Gewinne, OK)
    negative:     str   # Rot (Verluste, Fehler)
    warning:      str   # Orange


@dataclass
class Theme:
    id:    str
    name:  str
    chart: ChartColors
    ui:    UIColors


# ---------------------------------------------------------------------------
# Dark Theme (Standard)
# ---------------------------------------------------------------------------

DARK = Theme(
    id="dark",
    name="Dark",
    chart=ChartColors(
        background  = "#0e0e14",
        grid        = "#323232",
        grid_alpha  = 255,
        axis_text   = "#888888",
        candle_up   = "#00c800",
        candle_down = "#c80000",
        wick        = "#888888",
        crosshair   = "#888888",
        selection   = "#4a90d9",
        rsi_bg      = "#1e1e28",
    ),
    ui=UIColors(
        window_bg     = "#0e0e14",
        panel_bg      = "#1a1a2e",
        panel_border  = "#0f3460",
        title_bg      = "#0f3460",
        title_text    = "#a0c4ff",
        text_primary  = "#e0e0e0",
        text_secondary= "#c0c0c0",
        text_muted    = "#666666",
        accent        = "#4a90d9",
        accent_hover  = "#5aa0e9",
        input_bg      = "#0f3460",
        input_border  = "#1a4a7a",
        btn_bg        = "#0f3460",
        btn_hover     = "#1a4a7a",
        separator     = "#0f3460",
        row_alt       = "#0a1525",
        positive      = "#4caf50",
        negative      = "#f44336",
        warning       = "#ff9800",
    ),
)

# ---------------------------------------------------------------------------
# Light Theme
# ---------------------------------------------------------------------------

LIGHT = Theme(
    id="light",
    name="Light",
    chart=ChartColors(
        background  = "#f8f9fa",
        grid        = "#d0d0d8",
        grid_alpha  = 255,
        axis_text   = "#555566",
        candle_up   = "#1a7a3a",
        candle_down = "#c0292a",
        wick        = "#888899",
        crosshair   = "#666677",
        selection   = "#1a5fa8",
        rsi_bg      = "#eeeef8",
    ),
    ui=UIColors(
        window_bg     = "#f0f0f8",
        panel_bg      = "#ffffff",
        panel_border  = "#c8d0e0",
        title_bg      = "#dce8f8",
        title_text    = "#1a3a6a",
        text_primary  = "#111122",
        text_secondary= "#333344",
        text_muted    = "#9090a0",
        accent        = "#1a6abf",
        accent_hover  = "#2278cc",
        input_bg      = "#ffffff",
        input_border  = "#b0bcd0",
        btn_bg        = "#e8eef8",
        btn_hover     = "#d0dcf0",
        separator     = "#c8d0e0",
        row_alt       = "#f4f4fc",
        positive      = "#2e7d32",
        negative      = "#c62828",
        warning       = "#e65100",
    ),
)

THEMES = {t.id: t for t in [DARK, LIGHT]}


# ---------------------------------------------------------------------------
# ThemeManager
# ---------------------------------------------------------------------------

class ThemeManager:
    """
    Verwaltet das aktive Theme und wendet es auf die QApplication an.

    Nutzung::

        ThemeManager.apply(QApplication.instance(), "light")
        t = ThemeManager.current()
    """

    _current: Theme = DARK

    @classmethod
    def current(cls) -> Theme:
        return cls._current

    @classmethod
    def apply(cls, app, theme_id: str) -> None:
        """
        Setzt das Theme für die gesamte Anwendung.
        Aktualisiert QApplication-Palette und globales StyleSheet.
        """
        theme = THEMES.get(theme_id, DARK)
        cls._current = theme

        if app is None:
            return

        # QApplication StyleSheet
        app.setStyleSheet(cls._build_app_stylesheet(theme))

    @classmethod
    def _build_app_stylesheet(cls, t: Theme) -> str:
        ui = t.ui
        return f"""
        QMainWindow, QDialog, QWidget {{
            background-color: {ui.window_bg};
            color: {ui.text_primary};
        }}
        QDockWidget {{
            background: {ui.panel_bg};
            color: {ui.text_primary};
        }}
        QDockWidget::title {{
            background: {ui.title_bg};
            padding: 4px 8px;
            font-weight: bold;
            color: {ui.title_text};
        }}
        QMenuBar {{
            background-color: {ui.panel_bg};
            color: {ui.text_primary};
            border-bottom: 1px solid {ui.separator};
        }}
        QMenuBar::item:selected {{
            background-color: {ui.accent};
            color: #ffffff;
        }}
        QMenu {{
            background-color: {ui.panel_bg};
            color: {ui.text_primary};
            border: 1px solid {ui.panel_border};
        }}
        QMenu::item:selected {{
            background-color: {ui.accent};
            color: #ffffff;
        }}
        QToolBar {{
            background-color: {ui.panel_bg};
            border-bottom: 1px solid {ui.separator};
            spacing: 4px;
        }}
        QToolButton {{
            background-color: {ui.btn_bg};
            color: {ui.text_primary};
            border: 1px solid {ui.input_border};
            border-radius: 3px;
            padding: 3px 8px;
        }}
        QToolButton:hover {{
            background-color: {ui.btn_hover};
        }}
        QToolButton:checked {{
            background-color: {ui.accent};
            color: #ffffff;
        }}
        QPushButton {{
            background-color: {ui.btn_bg};
            color: {ui.text_primary};
            border: 1px solid {ui.input_border};
            border-radius: 3px;
            padding: 4px 12px;
        }}
        QPushButton:hover {{
            background-color: {ui.btn_hover};
        }}
        QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox {{
            background-color: {ui.input_bg};
            color: {ui.text_primary};
            border: 1px solid {ui.input_border};
            border-radius: 3px;
            padding: 3px 6px;
        }}
        QLineEdit:focus, QDoubleSpinBox:focus, QComboBox:focus {{
            border-color: {ui.accent};
        }}
        QLabel {{
            color: {ui.text_primary};
        }}
        QTabWidget::pane {{
            border: 1px solid {ui.panel_border};
            background: {ui.window_bg};
        }}
        QTabBar::tab {{
            background: {ui.panel_bg};
            color: {ui.text_secondary};
            padding: 5px 14px;
            border: 1px solid {ui.panel_border};
            border-bottom: none;
        }}
        QTabBar::tab:selected {{
            background: {ui.accent};
            color: #ffffff;
        }}
        QTabBar::tab:hover {{
            background: {ui.btn_hover};
        }}
        QScrollBar:vertical {{
            background: {ui.window_bg};
            width: 8px;
        }}
        QScrollBar::handle:vertical {{
            background: {ui.separator};
            border-radius: 4px;
            min-height: 20px;
        }}
        QStatusBar {{
            background: {ui.panel_bg};
            color: {ui.text_muted};
        }}
        QGroupBox {{
            background-color: {ui.panel_bg};
            border: 1px solid {ui.panel_border};
            border-radius: 5px;
            margin-top: 10px;
            padding: 8px 6px 6px 6px;
            font-weight: bold;
            color: {ui.title_text};
            font-size: 11px;
        }}
        QGroupBox::title {{
            subcontrol-origin: margin;
            left: 8px;
            padding: 0 4px;
        }}
        QCheckBox {{
            color: {ui.text_secondary};
            spacing: 6px;
        }}
        QCheckBox::indicator {{
            width: 14px; height: 14px;
            border-radius: 2px;
            border: 1px solid {ui.accent};
            background-color: {ui.input_bg};
        }}
        QCheckBox::indicator:checked {{
            background-color: {ui.accent};
        }}
        QTableWidget {{
            background-color: {ui.panel_bg};
            alternate-background-color: {ui.row_alt};
            gridline-color: {ui.panel_border};
            color: {ui.text_primary};
        }}
        QHeaderView::section {{
            background-color: {ui.title_bg};
            color: {ui.title_text};
            font-weight: bold;
            padding: 4px 8px;
            border: none;
            border-right: 1px solid {ui.panel_border};
        }}
        QSplitter::handle {{
            background: {ui.separator};
        }}
        """


# ---------------------------------------------------------------------------
# Modul-Level Shortcut
# ---------------------------------------------------------------------------

def get_theme() -> Theme:
    """Gibt das aktuell aktive Theme zurück."""
    return ThemeManager.current()
