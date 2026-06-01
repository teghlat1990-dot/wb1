"""
Wave Engine - Zentrale Zeichen-Engine für alle Chart-Objekte
"""

import math
from PyQt6.QtCore import Qt, QRectF, QPointF
from PyQt6.QtGui import QPainter, QPen, QFont, QColor, QFontMetrics

# Importe mit Fallback für Dummy-Klassen
try:
    from core.objects.base import DrawingObject
    from core.constants import (
        FIBO_LEVELS_WAVEBASIS_DEFAULT,
        CONF_MIN_SCORE,
        COLOR_CONFLUENCE,
    )
    from utils.color import mk_color
except ImportError:
    # Dummy-Klassen falls Module nicht existieren
    class DrawingObject:
        pass

    CONF_MIN_SCORE   = 80
    COLOR_CONFLUENCE = "#2962ff"

    # WICHTIG: Muss identisch mit core/constants.py sein —
    # sonst fehlen erweiterte Fibo-Level (1.618, 2.618 etc.) still.
    FIBO_LEVELS_WAVEBASIS_DEFAULT = [
        0.0, 0.236, 0.382, 0.5, 0.618, 0.786, 1.0,
        1.272, 1.414, 1.618, 2.0, 2.618, 3.618, 4.236,
    ]

    def mk_color(color, alpha=255):
        c = QColor(color)
        c.setAlpha(int(alpha))
        return c

    def it(x):
        return int(x)

try:
    from core.wave_degree import get_degree, get_labels, DEFAULT_DEGREE_ID
except ImportError:
    DEFAULT_DEGREE_ID = "minor"
    def get_degree(d):
        class _D:
            color = "#44CCFF"; width = 1.5; font_size = 8; short = ""; name = "Minor"
        return _D()
    def get_labels(kind, degree_id):
        if kind in ("ew_impulse","ew_ld","ew_ed"): return ["0","1","2","3","4","5"]
        if kind == "ew_abc":      return ["0","A","B","C"]
        if kind == "ew_wxy":      return ["0","W","X","Y"]
        if kind == "ew_wxyxz":    return ["0","W","X","Y","X","Z"]
        if kind == "ew_triangle": return ["0","A","B","C","D","E"]
        return ["0","1","2","3","4","5"]


it = int  # Kurzform für int()-Casting

class WaveBasis:
    """
    Zentrale Zeichen-Engine für alle Chart-Objekte.
    Verarbeitet Linien, Kanäle, Fibonacci und Elliott Wave.
    """
    
    def __init__(self) -> None:
        self.debug_enabled: bool = False
        # WaveTools wird später initialisiert, um zirkuläre Importe zu vermeiden
        self.wavetools = None
    
    def set_debug(self, enabled: bool) -> None:
        """Debug-Modus ein-/ausschalten."""
        self.debug_enabled = enabled
    
    # ----------------------------
    # Main Drawing Dispatcher
    # ----------------------------
    def draw_object(self, chart, painter, obj: DrawingObject) -> None:
        """
        Zentrale Dispatch-Funktion für alle Zeichenobjekte.
        
        Args:
            chart: Chart-View (für Koordinaten-Konvertierung)
            painter: QPainter zum Zeichnen
            obj: Das zu zeichnende Objekt
        """
        kind = getattr(obj, "kind", "line")
        
        # Elliott Wave prefix
        if kind.startswith("ew_"):
            try:
                self._draw_ew_object(chart, painter, obj)
            except Exception as _e:
                import traceback
                print(f"[WAVE_ENGINE] draw_ew_object FEHLER ({kind}): {_e}", flush=True)
                traceback.print_exc()
            return
        
        # Normale Objekte
        method_name = f"_draw_{kind}_object"
        method = getattr(self, method_name, None)
        if method is not None:
            method(chart, painter, obj)
        else:
            # Fallback zu Linie
            self._draw_line_object(chart, painter, obj)
    
    # ----------------------------
    # Core Drawing Methods
    # ----------------------------
    def _draw_line_object(self, chart, painter, obj: DrawingObject) -> None:
        """Zeichnet eine einfache Linie."""
        pts = getattr(obj, "points", None)
        if not pts or len(pts) < 2:
            return

        (t1, pr1) = pts[0]
        (t2, pr2) = pts[1]

        x1 = chart._time_to_x(t1)
        y1 = chart._price_to_y(pr1)
        x2 = chart._time_to_x(t2)
        y2 = chart._price_to_y(pr2)

        pen = QPen(mk_color(
            getattr(obj, "color", "#FFFFFF"),
            int(getattr(obj, "alpha", 255))
        ))
        pen.setWidthF(float(getattr(obj, "width", 1.5)))

        # Stil aus extra holen
        style = (getattr(obj, 'extra', None) or {}).get('style', Qt.PenStyle.SolidLine)
        pen.setStyle(style)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)

        painter.setPen(pen)
        painter.drawLine(it(x1), it(y1), it(x2), it(y2))
    
    def _draw_hline_object(self, chart, painter, obj): 
        """Zeichnet horizontale Linie."""
        if len(obj.points) < 1:
            return
    
        t, price = obj.points[0]
        x1 = chart._time_to_x(chart._vis_first_t)  # Linker Rand
        x2 = chart._time_to_x(chart._vis_last_t)   # Rechter Rand
        y = chart._price_to_y(price)
    
        pen = QPen(mk_color(obj.color, obj.alpha))
        pen.setWidthF(obj.width)
        painter.setPen(pen)
        painter.drawLine(int(x1), int(y), int(x2), int(y))

    def _draw_channel_object(self, chart, painter, obj: DrawingObject) -> None:
        """Zeichnet einen Preiskana."""
        pts = getattr(obj, "points", [])
        if len(pts) < 2:
            return

        p0_start = pts[0]
        p0_end = pts[1]

        x0 = chart._time_to_x(p0_start[0])
        y0 = chart._price_to_y(p0_start[1])
        x1 = chart._time_to_x(p0_end[0])
        y1 = chart._price_to_y(p0_end[1])

        pen = QPen(mk_color(obj.color, obj.alpha))
        pen.setWidthF(float(getattr(obj, 'width', 1.0)))
        painter.setPen(pen)
        painter.drawLine(QPointF(x0, y0), QPointF(x1, y1))

        if len(pts) >= 3:
            p1_start = pts[2]
            x2 = chart._time_to_x(p1_start[0])
            y2 = chart._price_to_y(p1_start[1])
            dx = x1 - x0
            dy = y1 - y0
            length_sq = dx * dx + dy * dy
            if length_sq < 1e-10:
                return
            tproj = ((x2 - x0) * dx + (y2 - y0) * dy) / length_sq
            proj_x = x0 + tproj * dx
            proj_y = y0 + tproj * dy
            offset_x = x2 - proj_x
            offset_y = y2 - proj_y

            x3 = x1 + offset_x
            y3 = y1 + offset_y
            painter.drawLine(QPointF(x2, y2), QPointF(x3, y3))
        else:
            extra = getattr(obj, 'extra', None) or {}   # FIX: None-Guard
            if "channel_offset" in extra and "channel_offset_price" not in extra:
                off_x, off_y = extra.get("channel_offset", (0.0, 10.0))
                painter.drawLine(QPointF(x0 + off_x, y0 + off_y), QPointF(x1 + off_x, y1 + off_y))
            else:
                price_offset = float(extra.get("channel_offset_price", 0.0))
                y_off = chart._price_to_y(0.0) - chart._price_to_y(price_offset)
                painter.drawLine(QPointF(x0, y0 - y_off), QPointF(x1, y1 - y_off))
    
    def _draw_fibo_extension_object(self, chart, painter, obj: DrawingObject) -> None:
        """
        Fibonacci Extension: 4 Punkte A-B-C-End.
        Punkt 1 (A): Anfang der Messstrecke
        Punkt 2 (B): Ende der Messstrecke
        Punkt 3 (C): Ausgangspunkt der Projektion
        Punkt 4 (End): Endzeit der Fibo-Linien (kontrollierbar per Drag)

        Solange Punkt 4 noch nicht gesetzt ist (< 4 Punkte), enden
        die Linien vorläufig am rechten Chart-Rand als Vorschau.
        """
        pts = obj.points
        n   = len(pts)

        if n < 2:
            return

        extra = getattr(obj, 'extra', None) or {}

        # ── Hilfsstrecken A→B und B→C immer zeichnen ─────────────────
        (tA, pA) = pts[0]
        (tB, pB) = pts[1]
        xA = chart._time_to_x(tA);  yA = chart._price_to_y(pA)
        xB = chart._time_to_x(tB);  yB = chart._price_to_y(pB)

        pen_guide = QPen(mk_color(obj.color, 70), 1, Qt.PenStyle.DashLine)
        painter.setPen(pen_guide)
        painter.drawLine(int(xA), int(yA), int(xB), int(yB))

        if n < 3:
            return

        (tC, pC) = pts[2]
        xC = chart._time_to_x(tC);  yC = chart._price_to_y(pC)
        painter.drawLine(int(xB), int(yB), int(xC), int(yC))

        ab_len = pB - pA   # vorzeichenbehaftet
        if abs(ab_len) < 1e-10:
            return

        # ── Endzeit bestimmen ─────────────────────────────────────────
        # Punkt 4 gesetzt → fester Endpunkt in Modell-Zeit
        # Noch nicht gesetzt → vorläufig rechter Chart-Rand (Vorschau)
        if n >= 4:
            tEnd  = pts[3][0]
            x_end = chart._time_to_x(tEnd)
        else:
            x_end = float(chart.width() - 70)   # Vorschau: Chart-Rand

        levels    = extra.get("levels", [0.618, 1.0, 1.272, 1.382, 1.618, 2.0, 2.618])
        key_levels = {1.0, 1.618, 2.618}

        font = QFont()
        font.setPointSize(11)
        painter.setFont(font)

        for ratio in levels:
            price_lv = pC + ab_len * ratio
            y_lv     = chart._price_to_y(price_lv)
            alpha    = 200 if ratio in key_levels else 110
            lw       = 1.5 if ratio in key_levels else 0.8
            style    = Qt.PenStyle.SolidLine if ratio in key_levels else Qt.PenStyle.DashLine

            pen = QPen(mk_color(obj.color, alpha), lw, style)
            painter.setPen(pen)
            painter.drawLine(int(xC), int(y_lv), int(x_end), int(y_lv))

            # Label am Endpunkt
            pct      = ratio * 100
            txt      = (f"{int(round(pct))}%" if abs(pct - round(pct)) < 1e-9
                        else f"{pct:.1f}%")
            price_str = (f"{price_lv:.5f}" if abs(price_lv) < 10
                         else f"{price_lv:.2f}")
            full_label = f"{txt}  {price_str}"

            fm = painter.fontMetrics()
            tw = fm.horizontalAdvance(full_label)
            lx = int(x_end) - tw - 4
            ly = int(y_lv) - 2

            painter.fillRect(lx - 2, ly - fm.ascent(), tw + 4, fm.height() + 2,
                             QColor(20, 20, 30, 150))
            painter.setPen(QPen(mk_color(obj.color, min(255, alpha + 40))))
            painter.drawText(lx, ly, full_label)

        # ── Vertikale End-Markierungslinie ────────────────────────────
        if n >= 4:
            pen_end = QPen(mk_color(obj.color, 60), 1, Qt.PenStyle.DotLine)
            painter.setPen(pen_end)
            cr = chart._get_chart_rect()
            painter.drawLine(int(x_end), int(cr.top()), int(x_end), int(cr.bottom()))


    def _draw_fibo_expansion_object(self, chart, painter, obj: DrawingObject) -> None:
        """
        Fibonacci Expansion: 3 Punkte A-B-C.
        Misst A→B, projiziert Vielfache vom C-Punkt aus IN RICHTUNG A→B.
        Unterschied zur Extension: Levels starten bei 0% (C selbst),
        Extension misst eine separate Swing-Länge.
        """
        pts = obj.points
        if len(pts) < 2:
            return

        (tA, pA) = pts[0]
        (tB, pB) = pts[1]
        xA = chart._time_to_x(tA);  yA = chart._price_to_y(pA)
        xB = chart._time_to_x(tB);  yB = chart._price_to_y(pB)

        pen_guide = QPen(mk_color(obj.color, 70), 1, Qt.PenStyle.DashLine)
        painter.setPen(pen_guide)
        painter.drawLine(int(xA), int(yA), int(xB), int(yB))

        if len(pts) < 3:
            return

        (tC, pC) = pts[2]
        xC = chart._time_to_x(tC)
        painter.drawLine(int(xB), int(yB), int(xC), int(chart._price_to_y(pC)))

        ab_len = pB - pA
        if abs(ab_len) < 1e-10:
            return

        x_right   = float(chart.width() - 70)
        levels    = (getattr(obj, 'extra', None) or {}).get(
            "levels", [0.0, 0.236, 0.382, 0.5, 0.618, 0.786, 1.0, 1.272, 1.618, 2.0, 2.618])
        key_levels = {0.618, 1.0, 1.618, 2.618}

        font = QFont()
        font.setPointSize(11)
        painter.setFont(font)

        for ratio in levels:
            price_lv = pC + ab_len * ratio
            y_lv     = chart._price_to_y(price_lv)
            alpha    = 200 if ratio in key_levels else 110
            lw       = 1.5 if ratio in key_levels else 0.8
            style    = Qt.PenStyle.SolidLine if ratio in key_levels else Qt.PenStyle.DashLine

            painter.setPen(QPen(mk_color(obj.color, alpha), lw, style))
            painter.drawLine(int(xC), int(y_lv), int(x_right), int(y_lv))

            pct = ratio * 100
            txt = (f"{int(round(pct))}%" if abs(pct - round(pct)) < 1e-9
                   else f"{pct:.1f}%")
            price_str = (f"{price_lv:.5f}" if abs(price_lv) < 10 else f"{price_lv:.2f}")
            full_label = f"{txt}  {price_str}"

            fm = painter.fontMetrics()
            tw = fm.horizontalAdvance(full_label)
            lx = int(x_right) - tw - 4
            ly = int(y_lv) - 2
            painter.fillRect(lx - 2, ly - fm.ascent(), tw + 4, fm.height() + 2,
                             QColor(20, 20, 30, 150))
            painter.setPen(QPen(mk_color(obj.color, min(255, alpha + 40))))
            painter.drawText(lx, ly, full_label)

    def _draw_fibo_fan_object(self, chart, painter, obj: DrawingObject) -> None:
        """
        Fibonacci Fächer: 2 Punkte A-B.
        Zeichnet Fächerlinien vom Punkt A aus durch Fibo-Levels auf der AB-Strecke.
        """
        if len(obj.points) < 2:
            return

        (tA, pA) = obj.points[0]
        (tB, pB) = obj.points[1]
        xA = chart._time_to_x(tA);  yA = chart._price_to_y(pA)
        xB = chart._time_to_x(tB);  yB = chart._price_to_y(pB)

        ab_price = pB - pA
        if abs(ab_price) < 1e-10:
            return

        levels    = (getattr(obj, 'extra', None) or {}).get(
            "levels", [0.236, 0.382, 0.5, 0.618, 0.786])
        key_levels = {0.382, 0.5, 0.618}
        x_right   = float(chart.width() - 70)

        font = QFont()
        font.setPointSize(11)
        painter.setFont(font)

        # Basis-Linie A→B (gedimmt)
        painter.setPen(QPen(mk_color(obj.color, 70), 1, Qt.PenStyle.DashLine))
        painter.drawLine(int(xA), int(yA), int(xB), int(yB))

        for ratio in levels:
            # Fibo-Punkt auf der AB-Strecke
            p_fan = pA + ab_price * ratio
            y_fan = chart._price_to_y(p_fan)

            # Fächerlinie: von A durch den Fibo-Punkt bis zum rechten Rand
            if abs(xB - xA) > 1e-3:
                # Verlängerung der Linie A→fan_point bis x_right
                dx = xB - xA
                dy = y_fan - yA
                if abs(dx) > 0:
                    t_ext  = (x_right - xA) / dx
                    y_end  = yA + dy * t_ext
                else:
                    y_end = y_fan
            else:
                y_end = y_fan

            alpha = 200 if ratio in key_levels else 110
            lw    = 1.5 if ratio in key_levels else 0.8
            style = Qt.PenStyle.SolidLine if ratio in key_levels else Qt.PenStyle.DashLine

            painter.setPen(QPen(mk_color(obj.color, alpha), lw, style))
            painter.drawLine(int(xA), int(yA), int(x_right), int(y_end))

            # Label am rechten Ende
            pct = ratio * 100
            txt = (f"{int(round(pct))}%" if abs(pct - round(pct)) < 1e-9
                   else f"{pct:.1f}%")
            fm  = painter.fontMetrics()
            tw  = fm.horizontalAdvance(txt)
            lx  = int(x_right) - tw - 4
            ly  = int(y_end) - 2
            painter.fillRect(lx - 2, ly - fm.ascent(), tw + 4, fm.height() + 2,
                             QColor(20, 20, 30, 150))
            painter.setPen(QPen(mk_color(obj.color, min(255, alpha + 40))))
            painter.drawText(lx, ly, txt)

    def _draw_fibo_arc_object(self, chart, painter, obj: DrawingObject) -> None:
        """
        Fibonacci Bögen: 2 Punkte A-B.
        Zeichnet konzentrische Kreisbögen vom Mittelpunkt A mit Radius = AB * ratio.
        """
        if len(obj.points) < 2:
            return

        (tA, pA) = obj.points[0]
        (tB, pB) = obj.points[1]
        xA = chart._time_to_x(tA);  yA = chart._price_to_y(pA)
        xB = chart._time_to_x(tB);  yB = chart._price_to_y(pB)

        # Radius in Pixel = Distanz A→B
        base_r = math.hypot(xB - xA, yB - yA)
        if base_r < 1:
            return

        levels    = (getattr(obj, 'extra', None) or {}).get(
            "levels", [0.236, 0.382, 0.5, 0.618, 0.786, 1.0])
        key_levels = {0.382, 0.618, 1.0}

        # Bögen nur in der rechten Hälfte (Richtung B) zeichnen: -90° bis +90°
        start_angle = -90 * 16   # Qt: 1/16 Grad
        span_angle  = 180 * 16

        font = QFont()
        font.setPointSize(11)
        painter.setFont(font)

        # Basis-Linie A→B (gedimmt)
        painter.setPen(QPen(mk_color(obj.color, 70), 1, Qt.PenStyle.DashLine))
        painter.drawLine(int(xA), int(yA), int(xB), int(yB))

        for ratio in levels:
            r     = base_r * ratio
            alpha = 200 if ratio in key_levels else 100
            lw    = 1.5 if ratio in key_levels else 0.8
            style = Qt.PenStyle.SolidLine if ratio in key_levels else Qt.PenStyle.DashLine

            painter.setPen(QPen(mk_color(obj.color, alpha), lw, style))
            painter.setBrush(Qt.BrushStyle.NoBrush)

            rect = QRectF(xA - r, yA - r, r * 2, r * 2)
            painter.drawArc(rect, start_angle, span_angle)

            # Label am rechten Bogenpunkt (0°)
            lx  = int(xA + r) + 3
            ly  = int(yA) + 4
            pct = ratio * 100
            txt = (f"{int(round(pct))}%" if abs(pct - round(pct)) < 1e-9
                   else f"{pct:.1f}%")
            painter.setPen(QPen(mk_color(obj.color, min(255, alpha + 40))))
            painter.setFont(font)
            painter.drawText(lx, ly, txt)

    def _draw_draw_trendline_object(self, chart, painter, obj: DrawingObject) -> None:
        """Trendlinie — Alias auf Linie."""
        self._draw_line_object(chart, painter, obj)

    def _draw_draw_arrow_object(self, chart, painter, obj: DrawingObject) -> None:
        """Pfeil — Linie mit Pfeilspitze."""
        self._draw_line_object(chart, painter, obj)

    def _draw_fibo_price_object(self, chart, painter, obj: DrawingObject) -> None:
        """Zeichnet Fibonacci-Preis-Levels."""
        if len(obj.points) < 2:
            return
        (t0, p0), (t1, p1) = obj.points[0], obj.points[1]
        x0 = chart._time_to_x(t0)

        # t_end: optionaler dritter Zeitpunkt aus extra (per Drag-Handle verschiebbar).
        # Wenn nicht gesetzt → Fallback auf t1 (zweiter Klick-Zeitpunkt).
        extra  = getattr(obj, 'extra', None) or {}
        t_end  = extra.get('t_end', t1)
        x1     = chart._time_to_x(t_end)

        base = p1 - p0
        if abs(base) < 1e-10:
            return

        raw_levels = extra.get("levels", FIBO_LEVELS_WAVEBASIS_DEFAULT)
        if isinstance(raw_levels, dict):
            level_floats = list(raw_levels.keys())
        elif raw_levels and isinstance(raw_levels[0], dict):
            level_floats = [l.get('price', l.get('ratio', 0.0)) for l in raw_levels]
        else:
            level_floats = [float(l) for l in raw_levels]

        font = QFont()
        font.setPointSize(11)
        painter.setFont(font)

        for lv in level_floats:
            price_lv = p0 + base * lv
            y_lv = chart._price_to_y(price_lv)
            painter.setPen(QPen(mk_color(obj.color, 120), 1))
            painter.drawLine(int(x0), int(y_lv), int(x1), int(y_lv))

            pct = lv * 100.0
            txt = f"{int(round(pct))}%" if abs(pct - round(pct)) < 1e-9 else f"{pct:.1f}%"
            painter.setPen(QPen(mk_color(obj.color, 200)))
            painter.drawText(int(x1) + 4, int(y_lv + 3), txt)

        # Vertikale End-Markierungslinie (gestrichelt) — zeigt wo t_end liegt
        cr = chart._get_chart_rect()
        painter.setPen(QPen(mk_color(obj.color, 50), 1, Qt.PenStyle.DotLine))
        painter.drawLine(int(x1), int(cr.top()), int(x1), int(cr.bottom()))
    
    def _draw_fibo_time_object(self, chart, painter, obj: DrawingObject) -> None:
        """Zeichnet Fibonacci-Zeit-Levels."""
        if len(obj.points) < 2:
            return
        (t0, _), (t1, _) = obj.points[0], obj.points[1]
        chart_rect = chart._get_chart_rect()
        base = t1 - t0
        if abs(base) < 1e-10:
            return

        extra  = getattr(obj, 'extra', None) or {}
        levels = extra.get("levels", FIBO_LEVELS_WAVEBASIS_DEFAULT)

        font = QFont()
        font.setPointSize(11)
        painter.setFont(font)

        for lv in levels:
            t_lv = t0 + base * lv
            x_lv = chart._time_to_x(t_lv)
            painter.setPen(QPen(mk_color(obj.color, 120), 1))
            painter.drawLine(int(x_lv), int(chart_rect.top()), int(x_lv), int(chart_rect.bottom()))

            pct = lv * 100.0
            txt = f"{int(round(pct))}%" if abs(pct - round(pct)) < 1e-9 else f"{pct:.1f}%"
            painter.setPen(QPen(mk_color(obj.color, 200)))
            painter.drawText(int(x_lv + 2), int(chart_rect.top()) + 10, txt)
    
    def _draw_ew_object(self, chart, painter, obj: DrawingObject) -> None:
        """Zeichnet Elliott Wave Objekte (Linien + Labels + Fibo-Projektionen)."""
        pts = getattr(obj, 'points', []) or []
        if len(pts) < 2:
            return

        # --- Degree ---
        extra     = getattr(obj, 'extra', {}) or {}
        degree_id = extra.get('degree', DEFAULT_DEGREE_ID)
        degree    = get_degree(degree_id)

        # --- Farbe & Breite ---
        obj_color = getattr(obj, 'color', '') or ''
        obj_width = getattr(obj, 'width', 0.0) or 0.0
        line_color = obj_color if obj_color not in ('#FFFFFF', '#ffffff', '') else degree.color
        line_width = obj_width if (obj_width > 0.1 and obj_width != 1.0) else degree.width

        # --- Confidence: Pen-Breite dynamisch anpassen ---
        confidence = float(extra.get('confidence', 50))
        if confidence > 80:
            line_width = line_width + 1.0

        # --- Hierarchie: Subwelle? ---
        parent_id  = getattr(obj, 'parent_id', None)
        has_anchor = bool(extra.get('anchors'))
        is_subwave = bool(parent_id or has_anchor)
        if is_subwave:
            line_width = max(0.7, line_width * 0.6)
            _c = QColor(line_color)
            _c.setAlpha(180)
            line_color = _c.name()

        # --- Screen-Koordinaten ---
        pts_screen = [QPointF(chart._time_to_x(t), chart._price_to_y(p))
                      for (t, p) in pts]

        # --- Linien zeichnen ---
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        pen = QPen(QColor(line_color), line_width)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        for idx in range(len(pts_screen) - 1):
            painter.drawLine(pts_screen[idx], pts_screen[idx + 1])

        # --- Labels ---
        labels = get_labels(obj.kind, degree_id)
        font   = QFont()
        font.setPointSize(degree.font_size)
        font.setBold(degree.font_size >= 12)
        painter.setFont(font)
        fm = QFontMetrics(font)

        label_color = QColor(line_color)
        label_color.setAlpha(230)

        # Hoch/Tief-Tabelle pro Wellentyp (aus pattern_engine)
        # True = Hoch → Label OBEN, False = Tief → Label UNTEN
        kind     = getattr(obj, 'kind', '')
        dot_size = 5 if is_subwave else 6

        for idx, pt in enumerate(pts_screen):
            lbl = labels[idx] if idx < len(labels) else str(idx)
            cx  = int(pt.x())
            cy  = int(pt.y())
            tw  = fm.horizontalAdvance(lbl)
            th  = fm.height()

            # Hoch/Tief aus echten Preisen der Nachbarpunkte
            # Preis: gross = Hoch (Label oben), klein = Tief (Label unten)
            cur_price = pts[idx][1]
            if idx == 0 and len(pts) > 1:
                is_high = cur_price > pts[1][1]
            elif idx == len(pts) - 1:
                is_high = cur_price > pts[idx - 1][1]
            else:
                is_high = (cur_price > pts[idx-1][1] and
                           cur_price > pts[idx+1][1])

            # Label-Kasten Position
            PAD  = 3   # horizontales Padding
            GAP  = 8   # Abstand Punkt → Kasten
            bw   = tw + PAD * 2
            bh   = th + 2
            bx   = cx - bw // 2
            by   = (cy - GAP - bh) if is_high else (cy + GAP)
            tx   = bx + PAD
            ty   = by + th - 2   # Text-Baseline

            # Hintergrund
            painter.fillRect(bx, by, bw, bh, QColor(15, 15, 25, 210))

            # Rahmen
            border = QColor(line_color)
            border.setAlpha(180)
            painter.setPen(QPen(border, 0.8))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(bx, by, bw, bh)

            # Verbindungslinie Punkt → Kasten
            conn = QColor(line_color)
            conn.setAlpha(120)
            painter.setPen(QPen(conn, 0.8))
            if is_high:
                painter.drawLine(cx, cy - dot_size, cx, by + bh)
            else:
                painter.drawLine(cx, cy + dot_size, cx, by)

            # Ankerpunkt-Kreis
            dot = QColor(line_color)
            dot.setAlpha(220)
            painter.setBrush(dot)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawEllipse(cx - dot_size // 2, cy - dot_size // 2,
                                dot_size, dot_size)

            # Brush zurücksetzen — verhindert dass nachfolgende Shapes weiß gefüllt werden
            painter.setBrush(Qt.BrushStyle.NoBrush)

            # Label-Text
            painter.setPen(QPen(label_color))
            painter.drawText(tx, ty, lbl)

        painter.restore()

        # --- Confidence-Badge (kleine Kapsel am letzten Wellenpunkt) ---
        if confidence != 50 and pts_screen:
            self._draw_confidence_badge(painter, pts_screen[-1], confidence)

        # --- Degree-Badge (nur wenn nicht Minor) ---
        if degree_id != DEFAULT_DEGREE_ID and pts_screen:
            painter.save()
            bfont = QFont()
            bfont.setPointSize(8)
            bfont.setBold(True)
            painter.setFont(bfont)
            bfm   = QFontMetrics(bfont)
            badge = degree.short
            bw    = bfm.horizontalAdvance(badge) + 8
            bh    = bfm.height() + 2
            bx    = int(pts_screen[0].x()) + 8
            by    = int(pts_screen[0].y()) - bh - 2
            bc    = QColor(degree.color)
            bc.setAlpha(200)
            painter.fillRect(bx - 2, by, bw, bh, QColor(10, 10, 25, 200))
            painter.setPen(QPen(bc))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(bx - 2, by, bw, bh)
            painter.drawText(bx + 2, by + bh - 3, badge)
            painter.restore()

        # --- Fibonacci-Projektionen ---
        proj = extra.get('fibo_projections')
        if proj and extra.get('show_fibo_projections'):
            self._draw_fibo_projections(chart, painter, obj, proj)

    def _draw_fibo_projections(self, chart, painter, obj: DrawingObject,
                                proj: dict) -> None:
        """
        Zeichnet Fibonacci-Projektionsziele als horizontale Linien mit Labels.

        Visuelle Sprache:
          - Durchgezogene Linie  = Key-Level (161.8%, 100% usw.)
          - Gestrichelte Linie   = normales Level
          - Grün                 = Aufwärts-Ziel (target)
          - Rot/Orange           = Abwärts-Ziel
          - Blau                 = Retracement (support/resistance)

        Zeichnet NUR Levels die im sichtbaren Preisbereich liegen.
        """
        levels = proj.get('levels', [])
        if not levels:
            return

        # Sichtbarer Preisbereich
        vis_low  = getattr(chart, '_vis_low',  None)
        vis_high = getattr(chart, '_vis_high', None)

        # Bestimme Zeichenrichtung aus letztem Punkt
        if len(obj.points) >= 2:
            dir_up = obj.points[-1][1] > obj.points[0][1]
        else:
            dir_up = True

        # x-Bereich: von letztem Punkt bis rechter Rand
        x_start = chart._time_to_x(obj.points[-1][0]) if obj.points else 0
        x_end   = chart.width()

        painter.save()
        font = QFont()
        font.setPointSize(9)
        painter.setFont(font)

        for lv in levels:
            price  = lv.get('price', 0.0)
            is_key = lv.get('is_key', False)
            kind   = lv.get('kind', 'target')
            label  = lv.get('label', '')
            wave   = lv.get('wave_label', '')

            # Nur sichtbare Levels zeichnen
            if vis_low is not None and vis_high is not None:
                if price < vis_low or price > vis_high:
                    continue

            y = chart._price_to_y(price)

            # Farbe
            if kind == 'target':
                color = QColor(80, 200, 120, 180) if dir_up else QColor(220, 80, 80, 180)
            else:  # support / resistance
                color = QColor(80, 160, 220, 160)

            alpha = 200 if is_key else 100
            color.setAlpha(alpha)

            # Linienstil
            pen = QPen(color, 1.0 if is_key else 0.8)
            pen.setStyle(Qt.PenStyle.SolidLine if is_key else Qt.PenStyle.DashLine)
            painter.setPen(pen)
            painter.drawLine(int(x_start), int(y), int(x_end), int(y))

            # Label
            label_color = QColor(color)
            label_color.setAlpha(220)
            painter.setPen(QPen(label_color))

            price_str = f"{price:.5f}" if price < 10 else f"{price:.2f}"
            full_label = f"{wave}  {label}  {price_str}"

            # Hintergrund für Lesbarkeit
            fm    = painter.fontMetrics()
            tw    = fm.horizontalAdvance(full_label)
            th    = fm.height()
            lx    = int(x_end) - tw - 6
            ly    = int(y) - th // 2

            painter.fillRect(lx - 2, ly - 1, tw + 4, th + 2,
                             QColor(20, 20, 30, 160))
            painter.drawText(lx, ly + th - 2, full_label)

        painter.restore()
    

    def _draw_confidence_badge(self, painter: QPainter, pos: QPointF,
                                score: float) -> None:
        """
        Zeichnet eine kleine Score-Kapsel am Ende der Welle.

        Grün   (score >= 80): Hohe Fibonacci-Confluence
        Orange (score >= 60): Mittlere Confluence
        Grau   (score < 60):  Geringe Confluence
        """
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        font = QFont()
        font.setPointSize(7)
        font.setBold(True)
        painter.setFont(font)
        fm   = QFontMetrics(font)

        text = f"{int(score)}%"
        tw   = fm.horizontalAdvance(text)
        th   = fm.height()

        # Badge-Rechteck (10px rechts vom letzten Punkt, vertikal zentriert)
        rect = QRectF(pos.x() + 10, pos.y() - th / 2 - 2, tw + 10, th + 4)

        # Hintergrundfarbe nach Score
        if score >= 80:
            bg_color = QColor(30, 160, 80, 200)    # Grün
            tx_color = QColor(200, 255, 210)
        elif score >= 60:
            bg_color = QColor(200, 130, 30, 200)   # Orange
            tx_color = QColor(255, 230, 180)
        else:
            bg_color = QColor(60, 60, 70, 180)     # Grau
            tx_color = QColor(180, 180, 190)

        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(bg_color)
        painter.drawRoundedRect(rect, 4, 4)

        painter.setPen(tx_color)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)

        painter.restore()


    def _draw_confluence_zone(self, painter: QPainter,
                               target_point: QPointF,
                               score: int) -> None:
        """
        Zeichnet eine halbtransparente Cluster-Box um einen High-Confidence-Punkt.

        Wird nur gezeichnet wenn score >= CONF_MIN_SCORE (Standard: 80).
        Farbe und Mindest-Score kommen aus constants.py (COLOR_CONFLUENCE,
        CONF_MIN_SCORE) — damit änderst du beides zentral ohne Engine-Edit.

        Visuelle Sprache:
          - Gefülltes Rechteck (sehr transparentes Blau = "Magnetzone")
          - Gestrichelter Rahmen (gleiche Farbe, volle Deckkraft)
          - Kleines Label "Cluster" unten rechts in der Box

        Args:
            painter:      Aktiver QPainter (muss save/restore-fähig sein)
            target_point: Bildschirmkoordinaten des Confluence-Punktes (QPointF)
            score:        Wert 0–100 aus calculate_confluence() / check_confluence()
        """
        if score < CONF_MIN_SCORE:
            return

        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        base_color = QColor(COLOR_CONFLUENCE)

        # Füllung: sehr transparent → zeigt Kurs-Bars dahinter
        fill = QColor(base_color)
        fill.setAlpha(35)

        # Rahmen: gestrichelt, gut sichtbar
        border = QColor(base_color)
        border.setAlpha(180)

        # Box-Größe in Pixeln (festes Fenster; nicht zoom-abhängig —
        # Confluence-Zonen wirken immer gleich "groß")
        bw, bh = 34, 22
        rect = QRectF(
            target_point.x() - bw / 2,
            target_point.y() - bh / 2,
            bw, bh,
        )

        # Füllung zeichnen
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(fill)
        painter.drawRoundedRect(rect, 3, 3)

        # Rahmen zeichnen
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(border, 1.0, Qt.PenStyle.DashLine))
        painter.drawRoundedRect(rect, 3, 3)

        # "Cluster"-Label (7pt, kompakt)
        label_color = QColor(base_color)
        label_color.setAlpha(220)
        painter.setPen(QPen(label_color))
        font = QFont()
        font.setPointSize(7)
        painter.setFont(font)
        painter.drawText(
            rect,
            Qt.AlignmentFlag.AlignBottom | Qt.AlignmentFlag.AlignRight,
            "Cluster",
        )

        painter.restore()
