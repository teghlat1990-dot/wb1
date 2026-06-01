"""
WaveTools – Reiner Visual-Layer für Wellenanimationen.

DESIGN-REGEL (nicht verletzen):
  ✗  Keine tool_points, current_tool_type, create_tool_object(), set_tool_type()
  ✗  Keine Mouse-Events (mouse_press / mouse_move / mouse_release)
  ✗  Keine Erzeugung oder Speicherung von DrawingObjects
  ✓  Nur draw_*()-Methoden, die auf fertig gespeicherte Chart-Daten reagieren
  ✓  Alle Effekte sind optional – kein Effekt beeinflusst Chart-Logik

Aufgerufen von ChartView.paintEvent():
    ├─ wavetools.draw_wave_background(painter, rect)  ← animierter Hintergrund
    └─ wavetools.draw_wave_overlays(painter, chart)   ← optionaler Glow auf Objekten

Tool-Erstellung liegt ausschließlich in ChartView._complete_tool_object().
"""

import math
import time
from typing import Optional

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import QPainter, QPen, QColor, QPainterPath


class WaveTools:
    """
    Visueller Effekt-Layer für Wave-Animationen.

    Wird von ChartView gehalten::

        chart.wavetools = WaveTools(chart)

    Schreibt NICHT in chart.objects und verarbeitet KEINE Mouse-Events.
    """

    def __init__(self, chart=None):
        # Schwache Referenz zum Eltern-Chart (nur zum Lesen)
        self.chart = chart

        # --- Animationsparameter (kompatibel mit Original-API) ---
        self.wave_animation_enabled: bool  = False
        self.wave_speed:             float = 1.0
        self.wave_intensity:         float = 0.7
        self.wave_color:             QColor = QColor(0, 160, 255, 60)

        # --- Glow-Effekt über vorhandenen Objekten ---
        self.glow_enabled: bool   = False
        self.glow_color:   QColor = QColor(0, 200, 120, 60)
        self.glow_width:   float  = 4.0

    # ------------------------------------------------------------------
    # Öffentliche draw-API  (einzige erlaubte Ausgabe nach außen)
    # ------------------------------------------------------------------

    def draw_wave_background(self, painter: QPainter, rect: QRectF) -> None:
        """
        Zeichnet einen animierten Wellen-Hintergrund.
        Rein kosmetisch – kein Einfluss auf Chart-Daten.
        """
        if not self.wave_animation_enabled:
            return

        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)

        # Zeitbasis (kompatibel mit Original: time.time()*1000, mod 1000)
        wave_offset = (time.time() * 1000 * self.wave_speed / 100) % 1000
        n_lines     = 5
        step        = 14  # px-Schritte — etwas größer als Original (10) für weniger Pfad-Punkte

        for i in range(n_lines):
            y_base    = rect.top() + i * rect.height() / max(n_lines - 1, 1)
            amplitude = 20 * self.wave_intensity

            path = QPainterPath()
            first = True
            x = int(rect.left())
            while x <= int(rect.right()):
                y = y_base + math.sin((x + wave_offset) / 50) * amplitude
                if first:
                    path.moveTo(x, y)
                    first = False
                else:
                    path.lineTo(x, y)
                x += step

            painter.setPen(QPen(self.wave_color, 1))
            painter.drawPath(path)

        painter.restore()

    def draw_wave_overlays(self, painter: QPainter, chart) -> None:
        """
        Zeichnet optionalen Glow-Effekt über bereits gezeichneten Objekten.
        Liest nur chart.objects und Koordinaten-Methoden – schreibt nie.
        """
        if not self.glow_enabled:
            return
        if not hasattr(chart, 'objects') or not chart.objects:
            return

        pen = QPen(self.glow_color, self.glow_width)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.save()
        painter.setPen(pen)

        for obj in chart.objects:
            if not getattr(obj, 'visible', True) or len(obj.points) < 2:
                continue
            pts = [
                QPointF(chart._time_to_x(pt[0]), chart._price_to_y(pt[1]))
                for pt in obj.points
            ]
            for i in range(1, len(pts)):
                painter.drawLine(pts[i - 1], pts[i])

        painter.restore()

    # ------------------------------------------------------------------
    # Setter-API  (delegiert von ChartView.set_wave_*/toggle_wave_animation)
    # ------------------------------------------------------------------

    def set_animation_enabled(self, enabled: bool) -> None:
        self.wave_animation_enabled = enabled

    def set_speed(self, speed: float) -> None:
        self.wave_speed = max(0.1, float(speed))

    def set_intensity(self, intensity: float) -> None:
        self.wave_intensity = max(0.0, float(intensity))

    def set_color(self, color: QColor) -> None:
        self.wave_color = color

    def set_glow(self, enabled: bool,
                 color: Optional[QColor] = None,
                 width: Optional[float]  = None) -> None:
        self.glow_enabled = enabled
        if color is not None:
            self.glow_color = color
        if width is not None:
            self.glow_width = width

    # ------------------------------------------------------------------
    # Migrations-Guards
    # Alte API-Aufrufe werden abgefangen und erklären sofort das Problem.
    # Kein silentes Versagen, kein Absturz durch falsche Logik.
    # ------------------------------------------------------------------

    def mouse_press(self, *_, **__) -> None:
        raise AttributeError(
            "WaveTools.mouse_press() wurde entfernt.\n"
            "Tool-Logik liegt ausschließlich in ChartView._handle_left_press().\n"
            "Entferne den Aufruf aus MainWindow._handle_mouse_event()."
        )

    def mouse_move(self, *_, **__) -> None:
        raise AttributeError(
            "WaveTools.mouse_move() wurde entfernt.\n"
            "Mouse-Handling liegt ausschließlich in ChartView.mouseMoveEvent()."
        )

    def mouse_release(self, *_, **__) -> None:
        raise AttributeError(
            "WaveTools.mouse_release() wurde entfernt.\n"
            "Mouse-Handling liegt ausschließlich in ChartView.mouseReleaseEvent()."
        )

    def set_tool_type(self, *_, **__) -> None:
        raise AttributeError(
            "WaveTools.set_tool_type() wurde entfernt.\n"
            "Verwende stattdessen: chart.set_tool(tool_name)"
        )

    def create_tool_object(self, *_, **__) -> None:
        raise AttributeError(
            "WaveTools.create_tool_object() wurde entfernt.\n"
            "Objekte werden in ChartView._complete_tool_object() erzeugt."
        )

    def draw_tools(self, *_, **__) -> None:
        raise AttributeError(
            "WaveTools.draw_tools() wurde entfernt.\n"
            "Objekte werden in ChartView._draw_objects() gezeichnet.\n"
            "Für visuelle Effekte: draw_wave_background() oder draw_wave_overlays()."
        )

    def clear_all_tools(self, *_, **__) -> None:
        raise AttributeError(
            "WaveTools.clear_all_tools() wurde entfernt.\n"
            "Verwende: chart.delete_selected_objects() oder chart.objects.clear()."
        )
