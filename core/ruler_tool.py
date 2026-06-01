"""
core/ruler_tool.py
------------------
Ruler / Messlineal für WaveBasis Pro.

Zeigt beim Ziehen zwischen zwei Punkten:
  • Preis-Differenz  (absolut + %)
  • Pip-Anzahl
  • Kerzen-Anzahl
  • Zeit-Differenz   (Tage / Stunden / Minuten)

Rendering erfolgt direkt im paintEvent von ChartView
(über RulerTool.draw).  Kein eigenes DrawingObject — das
Ruler-Ergebnis wird NICHT gespeichert, es ist ein rein
temporäres Overlay.
"""

from __future__ import annotations

import bisect
from typing import Optional, TYPE_CHECKING

from PyQt6.QtCore    import QPointF, QRectF, Qt
from PyQt6.QtGui     import (QPainter, QPen, QColor, QFont,
                              QBrush, QPainterPath, QFontMetricsF)

if TYPE_CHECKING:
    from core.chart_view import ChartView   # nur für Type-Hints


# ---------------------------------------------------------------------------
# Hilfsfunktionen
# ---------------------------------------------------------------------------

def _fmt_time_delta(seconds: float) -> str:
    """Gibt eine lesbare Zeitdifferenz zurück."""
    seconds = abs(int(seconds))
    if seconds < 60:
        return f"{seconds}s"
    if seconds < 3600:
        m, s = divmod(seconds, 60)
        return f"{m}m {s}s"
    if seconds < 86400:
        h, r = divmod(seconds, 3600)
        m    = r // 60
        return f"{h}h {m}m"
    d, r = divmod(seconds, 86400)
    h    = r // 3600
    return f"{d}d {h}h"


def _pip_size(symbol: str) -> float:
    """Gibt die Pip-Größe für ein Symbol zurück."""
    sym = symbol.upper()
    if "JPY" in sym:
        return 0.01
    if any(x in sym for x in ("BTC", "ETH", "XBT")):
        return 1.0
    if any(x in sym for x in ("XAU", "GOLD", "SILVER", "XAG")):
        return 0.01
    if any(x in sym for x in ("OIL", "BRENT", "WTI", "GAS")):
        return 0.01
    if any(x in sym for x in ("SPX", "US500", "US30", "NAS",
                               "DAX", "UK100", "GER")):
        return 1.0
    return 0.0001   # Standard Forex


# ---------------------------------------------------------------------------
# RulerTool
# ---------------------------------------------------------------------------

class RulerTool:
    """
    Verwaltet den Ruler-Zustand und zeichnet das Overlay.

    Verwendung in ChartView:
        self.ruler = RulerTool(self)

        # In mousePressEvent (wenn tool == "ruler"):
        self.ruler.start(pos)

        # In mouseMoveEvent:
        self.ruler.update(pos)

        # In mouseReleaseEvent / tool switch:
        self.ruler.stop()

        # Am Ende von paintEvent:
        self.ruler.draw(painter)
    """

    # Farben
    _LINE_COLOR    = QColor(255, 200,  50, 220)   # Gold
    _TEXT_BG       = QColor( 30,  30,  30, 210)
    _TEXT_FG       = QColor(255, 255, 255, 255)
    _HANDLE_COLOR  = QColor(255, 200,  50, 255)
    _UP_COLOR      = QColor( 80, 200, 120, 255)   # grün
    _DOWN_COLOR    = QColor(220,  80,  80, 255)   # rot

    def __init__(self, chart: "ChartView") -> None:
        self._chart   = chart
        self._active  = False
        self._p1:     Optional[QPointF] = None   # Screenkoordinaten
        self._p2:     Optional[QPointF] = None

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------
    def start(self, pos: QPointF) -> None:
        self._p1     = QPointF(pos)
        self._p2     = QPointF(pos)
        self._active = True

    def update(self, pos: QPointF) -> None:
        if self._active:
            self._p2 = QPointF(pos)

    def stop(self) -> None:
        self._active = False
        self._p1     = None
        self._p2     = None

    @property
    def is_active(self) -> bool:
        return self._active

    # ------------------------------------------------------------------
    # Rendering
    # ------------------------------------------------------------------
    def draw(self, painter: QPainter) -> None:
        if not self._active or self._p1 is None or self._p2 is None:
            return

        cv   = self._chart
        p1s  = self._p1
        p2s  = self._p2

        # Modell-Koordinaten
        t1   = cv._x_to_time(p1s.x())
        pr1  = cv._y_to_price(p1s.y())
        t2   = cv._x_to_time(p2s.x())
        pr2  = cv._y_to_price(p2s.y())

        d_price  = pr2 - pr1
        d_time   = t2  - t1       # Sekunden
        pct      = (d_price / pr1 * 100) if pr1 != 0 else 0.0
        pip_sz   = _pip_size(getattr(cv, "symbol", "EURUSD"))
        pips     = d_price / pip_sz if pip_sz else 0.0

        # Kerzen-Anzahl
        n_candles = 0
        if cv.candles and cv._candles_ts:
            i1 = bisect.bisect_left(cv._candles_ts, min(t1, t2))
            i2 = bisect.bisect_right(cv._candles_ts, max(t1, t2))
            n_candles = max(0, i2 - i1)

        going_up = d_price >= 0
        accent   = self._UP_COLOR if going_up else self._DOWN_COLOR

        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        # ── Gefülltes Rechteck zwischen den beiden y-Koordinaten ──
        rect_x1  = min(p1s.x(), p2s.x())
        rect_x2  = max(p1s.x(), p2s.x())
        rect_top = min(p1s.y(), p2s.y())
        rect_bot = max(p1s.y(), p2s.y())
        fill     = QColor(accent)
        fill.setAlpha(25)
        painter.fillRect(QRectF(rect_x1, rect_top,
                                rect_x2 - rect_x1, rect_bot - rect_top), fill)

        # ── Horizontale Hilfslinien bei p1y und p2y ──
        dash_pen = QPen(QColor(accent.red(), accent.green(), accent.blue(), 100))
        dash_pen.setStyle(Qt.PenStyle.DashLine)
        dash_pen.setWidthF(1.0)
        painter.setPen(dash_pen)
        painter.drawLine(QPointF(rect_x1, p1s.y()), QPointF(rect_x2, p1s.y()))
        painter.drawLine(QPointF(rect_x1, p2s.y()), QPointF(rect_x2, p2s.y()))

        # ── Hauptlinie ──
        main_pen = QPen(self._LINE_COLOR)
        main_pen.setWidthF(2.0)
        painter.setPen(main_pen)
        painter.drawLine(p1s, p2s)

        # ── Handles ──
        h_pen = QPen(self._HANDLE_COLOR)
        h_pen.setWidthF(1.5)
        painter.setPen(h_pen)
        painter.setBrush(QBrush(self._HANDLE_COLOR))
        for pt in (p1s, p2s):
            painter.drawEllipse(pt, 4.5, 4.5)

        # ── Info-Box ──
        self._draw_info_box(
            painter, p1s, p2s,
            d_price=d_price, pct=pct, pips=pips,
            d_time=d_time, n_candles=n_candles,
            pr1=pr1, pr2=pr2,
            accent=accent,
        )

        painter.restore()

    # ------------------------------------------------------------------
    # Info-Box
    # ------------------------------------------------------------------
    def _draw_info_box(self, painter: QPainter,
                       p1s: QPointF, p2s: QPointF,
                       d_price: float, pct: float, pips: float,
                       d_time: float, n_candles: int,
                       pr1: float, pr2: float,
                       accent: QColor) -> None:

        cv     = self._chart
        symbol = getattr(cv, "symbol", "EURUSD").upper()

        pip_sz = _pip_size(symbol)
        if pip_sz >= 1.0:
            pip_label = f"{abs(pips):.0f} Pts"
        else:
            pip_label = f"{abs(pips):.1f} Pips"

        arrow  = "▲" if d_price >= 0 else "▼"
        sign   = "+" if d_price >= 0 else ""

        # Preis formatieren — pr1/pr2 bereits berechnet, kein erneuter _y_to_price
        if hasattr(cv, "_format_price"):
            pr1_fmt = cv._format_price(pr1)
            pr2_fmt = cv._format_price(pr2)
        else:
            decimals = 5 if pip_sz < 0.001 else (2 if pip_sz >= 0.01 else 4)
            pr1_fmt  = f"{pr1:.{decimals}f}"
            pr2_fmt  = f"{pr2:.{decimals}f}"

        lines = [
            f"{arrow}  {sign}{d_price:.5g}   ({sign}{pct:.2f}%)",
            f"📏  {pip_label}",
            f"🕯  {n_candles} Kerzen",
            f"⏱  {_fmt_time_delta(d_time)}",
            f"   {pr1_fmt}  →  {pr2_fmt}",
        ]

        font = QFont("Consolas", 9)
        font.setWeight(QFont.Weight.Medium)
        painter.setFont(font)
        fm      = QFontMetricsF(font)
        lh      = fm.height() + 4
        padding = 10
        box_w   = max(fm.horizontalAdvance(l) for l in lines) + padding * 2 + 8
        box_h   = lh * len(lines) + padding * 2

        # Box-Position: mittig zwischen p1 und p2, leicht versetzt
        mid_x = (p1s.x() + p2s.x()) / 2
        mid_y = (p1s.y() + p2s.y()) / 2

        # Sicherstellen dass die Box im Widget bleibt
        widget_w = cv.width()
        widget_h = cv.height()
        bx = mid_x + 14
        by = mid_y - box_h / 2
        if bx + box_w > widget_w - 5:
            bx = mid_x - box_w - 14
        if by < 5:
            by = 5
        if by + box_h > widget_h - 5:
            by = widget_h - box_h - 5

        box_rect = QRectF(bx, by, box_w, box_h)

        # Hintergrund mit abgerundeten Ecken
        path = QPainterPath()
        path.addRoundedRect(box_rect, 6, 6)
        painter.fillPath(path, QBrush(self._TEXT_BG))

        # Akzent-Rand
        border_pen = QPen(accent)
        border_pen.setWidthF(1.5)
        painter.setPen(border_pen)
        painter.drawPath(path)

        # Farbiger Balken links
        bar_rect = QRectF(bx, by, 4, box_h)
        bar_path = QPainterPath()
        bar_path.addRoundedRect(bar_rect, 3, 3)
        painter.fillPath(bar_path, QBrush(accent))

        # Text
        painter.setPen(QPen(self._TEXT_FG))
        for i, line in enumerate(lines):
            ty = by + padding + (i + 1) * lh - fm.descent()
            painter.drawText(QPointF(bx + padding + 4, ty), line)
