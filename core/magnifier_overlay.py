from PyQt6.QtCore import Qt, QRectF, QPointF
from PyQt6.QtGui import QPainter, QColor, QPen, QFont
from typing import List, Optional
from core.constants import TIMEFRAME_SECONDS

class MagnifierOverlay:
    """
    MotiveWave-Style Lupe. 
    Rendert einen hochauflösenden Zeitbereich in einem festen Overlay-Rechteck.
    """
    def __init__(self, chart):
        self.chart = chart
        self.active = False
        self.rect = QRectF()           # Position auf dem Bildschirm (Pixel)
        self.start_ts = 0.0            # Start-Zeitstempel (Unix)
        self.end_ts = 0.0              # End-Zeitstempel (Unix)
        self.sub_candles = []          # Die feineren Kerzen (z.B. M1)
        
        # Styling
        self.bg_color = QColor(20, 25, 35, 245)
        self.border_color = QColor("#f0b90b") # Gold
        self.candle_bull = QColor("#26a69a")
        self.candle_bear = QColor("#ef5350")

    def set_range(self, start_t: float, end_t: float, screen_rect: QRectF, candles: List):
        """Aktiviert die Lupe mit Daten."""
        self.start_ts = start_t
        self.end_ts = end_t
        self.rect = screen_rect
        self.sub_candles = candles
        self.active = True

    def draw(self, painter: QPainter):
        if not self.active or not self.sub_candles or self.rect.isEmpty():
            return

        painter.save()
        
        # 1. Rahmen & Hintergrund
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setBrush(self.bg_color)
        painter.setPen(QPen(self.border_color, 2))
        painter.drawRoundedRect(self.rect, 6, 6)
        
        # 2. Clipping (Inhalt darf nicht über den Goldrand)
        painter.setClipRect(self.rect.adjusted(2, 2, -2, -2))

        # 3. Lokale Skalierung berechnen
        low = min(c.low for c in self.sub_candles)
        high = max(c.high for c in self.sub_candles)
        price_span = (high - low) or 1.0
        
        # Padding innerhalb der Lupe (10%)
        mag_high = high + price_span * 0.1
        mag_low = low - price_span * 0.1
        mag_span = mag_high - mag_low

        # 4. Kerzen zeichnen
        num_candles = len(self.sub_candles)
        candle_width = self.rect.width() / num_candles
        
        for i, c in enumerate(self.sub_candles):
            # X-Position
            x = self.rect.left() + (i * candle_width)
            mid_x = x + (candle_width / 2)
            
            # Y-Positionen (Mapping auf Magnifier-Rect)
            def p_to_y(p):
                return self.rect.top() + (mag_high - p) / mag_span * self.rect.height()

            y_open = p_to_y(c.open)
            y_close = p_to_y(c.close)
            y_high = p_to_y(c.high)
            y_low = p_to_y(c.low)

            # Farbe wählen
            color = self.candle_bull if c.close >= c.open else self.candle_bear
            painter.setPen(QPen(color, 1))
            painter.setBrush(color)

            # Docht
            painter.drawLine(QPointF(mid_x, y_high), QPointF(mid_x, y_low))
            
            # Körper
            body_w = max(1, candle_width * 0.7)
            painter.drawRect(QRectF(mid_x - body_w/2, min(y_open, y_close), 
                                    body_w, abs(y_open - y_close)))

        # 5. Info-Text (Timeframe/Bereich)
        painter.setPen(Qt.GlobalColor.white)
        painter.setFont(QFont("Arial", 8))
        painter.drawText(self.rect.adjusted(5, 5, 0, 0), 
                         Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft, 
                         f"Zoom: {len(self.sub_candles)} bars")

        painter.restore()
