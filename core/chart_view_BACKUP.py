"""
ChartView – Haupt-Chart-Komponente
Einzige Tool-Engine: ChartView besitzt und verwaltet alle Tool-Interaktionen.
WaveTools ist reiner Visual-Layer ohne eigene Klick-Logik.
"""

import copy
import math
import time
import uuid
import json
import bisect
from typing import Optional, List, Tuple, Dict, Any
from dataclasses import dataclass, field

from PyQt6.QtCore import Qt, QRectF, QPointF, pyqtSignal, QTimer
from PyQt6.QtGui import (QPainter, QPen, QColor, QFont, QMouseEvent,
                         QWheelEvent, QKeyEvent, QPixmap, QBrush, QPainterPath)
from PyQt6.QtWidgets import QWidget, QDialog

# ---------------------------------------------------------------------------
# Konstanten
# ---------------------------------------------------------------------------
FIBO_LEVELS_WAVEBASIS_DEFAULT = {
    0.0:   {"price": 0.0,   "label": "0.0%"},
    0.236: {"price": 0.236, "label": "23.6%"},
    0.382: {"price": 0.382, "label": "38.2%"},
    0.5:   {"price": 0.5,   "label": "50.0%"},
    0.618: {"price": 0.618, "label": "61.8%"},
    0.786: {"price": 0.786, "label": "78.6%"},
    1.0:   {"price": 1.0,   "label": "100.0%"},
}

TIMEFRAME_SEQUENCE: List[str] = [
    "M1", "M5", "M15", "M30",
    "H1", "H4", "H8", "H12",
    "D1", "D2", "D3", "W1", "W2", "MN1", "MN3",
]

TIMEFRAME_SECONDS: Dict[str, int] = {
    "M1": 60,   "M5": 300,   "M15": 900,   "M30": 1800,
    "H1": 3600, "H4": 14400, "H8": 28800,  "H12": 43200,
    "D1": 86400, "D2": 172800, "D3": 259200,
    "W1": 604800, "W2": 1209600,
    "MN1": 2592000, "MN3": 7776000,
}

# ---------------------------------------------------------------------------
# Optionale Importe mit Fallback-Dummy-Klassen
# ---------------------------------------------------------------------------
try:
    from core.objects.base import DrawingObject, EditHandle, Candle, InteractionState
    from core.wave_engine import WaveBasis
    from core.wave_tools import WaveTools
    from core.wave_validator import get_validator, ValidationResult
    from core.fibo_projection import get_projector, ProjectionResult
    from core.candle_cache import get_candle_cache, CachedCandle
    from core.wave_degree import DEFAULT_DEGREE_ID
    from core.theme import get_theme
    from core.indicators import (IndicatorManager, RSIIndicator, VolumeIndicator,
                                  MovingAverageIndicator, BollingerBandsIndicator)
    from utils.color import mk_color
    from utils.geometry import clamp, point_segment_distance_squared
    from utils.cache import PixmapCache
except ImportError:
    class DrawingObject:
        def __init__(self, id="", kind="", points=None, color="#FFFFFF",
                     width=1.0, alpha=255, visible=True, locked=False, extra=None,
                     bbox_model=None, bbox_dirty=True):
            self.id = id; self.kind = kind
            self.points = points or []
            self.color = color; self.width = width; self.alpha = alpha
            self.visible = visible; self.locked = locked
            self.extra = extra or {}
            self.bbox_model = bbox_model   # (t_min, p_min, t_max, p_max) | None
            self.bbox_dirty = bbox_dirty   # True = neu berechnen nötig

    class EditHandle:
        def __init__(self, obj_id, role, point_index):
            self.object_id = obj_id; self.role = role; self.point_index = point_index

    class Candle:
        __slots__ = ("timestamp", "open", "high", "low", "close", "volume")
        def __init__(self, timestamp, open, high, low, close, volume=0.0):
            self.timestamp = timestamp; self.open = open
            self.high = high; self.low = low; self.close = close; self.volume = volume

    class InteractionState:
        IDLE = "idle"; MOVE_OBJECT = "move_object"; DRAG_HANDLE = "drag_handle"

    class WaveBasis:
        def __init__(self): self.wavetools = None
        def draw_object(self, view, painter, obj): pass

    class WaveTools:
        def __init__(self, chart=None):
            self.chart = chart
            self.wave_animation_enabled = True
            self.wave_speed = 1.0; self.wave_intensity = 0.7
            self.wave_color = QColor(0, 160, 255, 60)
            self.glow_enabled = False
            self.glow_color = QColor(0, 200, 120, 60); self.glow_width = 4.0
        def draw_wave_background(self, painter, rect): pass
        def draw_wave_overlays(self, painter, chart): pass

    class IndicatorManager:
        def add_indicator(self, n, i): pass
        def toggle_indicator(self, n): pass
        def calculate_all(self, c): pass
        def get_indicator_data(self, n): return None
        def is_active(self, n): return False

    class RSIIndicator:
        def __init__(self, p=14): pass
    class VolumeIndicator: pass
    class MovingAverageIndicator:
        def __init__(self, p, k): pass
    class BollingerBandsIndicator:
        def __init__(self, p, s): pass

    def mk_color(h, alpha=255):
        c = QColor(h); c.setAlpha(alpha); return c
    def clamp(v, lo, hi): return max(lo, min(v, hi))
    def point_segment_distance_squared(px, py, x1, y1, x2, y2): return float('inf')

    class PixmapCache:
        def __init__(self):
            self._grid:    Optional[QPixmap] = None
            self._candles: Optional[QPixmap] = None
            self._objects: Optional[QPixmap] = None
        def invalidate_all(self):
            self._grid = self._candles = self._objects = None
        def invalidate_objects(self):
            self._objects = None
        def invalidate_candles(self):
            self._grid = self._candles = None

    class ValidationResult:
        """Dummy falls wave_validator nicht importierbar."""
        def __init__(self, **_): self.is_valid = True; self.violations = []; self.suggestions = []
        def summary(self): return ""

    def get_validator():
        class _DummyValidator:
            def validate(self, kind, points): return ValidationResult()
        return _DummyValidator()

    class ProjectionResult:
        """Dummy falls fibo_projection nicht importierbar."""
        def __init__(self, **_): self.levels = []; self.description = ""
        def to_dict(self): return {"kind": "", "levels": [], "description": ""}

    def get_projector():
        class _DummyProjector:
            def project(self, kind, points): return None
        return _DummyProjector()

    def get_candle_cache():
        return None
    CachedCandle = None
    DEFAULT_DEGREE_ID = "minor"

    def get_theme():
        class _T:
            class chart:
                background="#0e0e14"; grid="#323232"; grid_alpha=255
                axis_text="#888"; candle_up="#00c800"; candle_down="#c80000"
                crosshair="#888"; rsi_bg="#1e1e28"
        return _T()

# ---------------------------------------------------------------------------
# Datenklassen
# ---------------------------------------------------------------------------
@dataclass
class HitResult:
    obj:          Optional[DrawingObject]
    hit_type:     str   # "handle" | "body" | "none"
    point_index:  Optional[int]  = None
    handle_role:  Optional[str]  = None
    distance:     float          = float('inf')


@dataclass
class DragContext:
    obj:                  DrawingObject
    mode:                 str   # "object" | "point" | "channel_offset"
    point_index:          Optional[int]
    handle_role:          Optional[str]
    start_mouse:          QPointF
    start_mouse_screen:   QPointF
    start_points:         List[Tuple[float, float]]
    start_channel_offset: Tuple[float, float] = field(default_factory=lambda: (0.0, 10.0))
    moved:                bool = False   # wurde tatsächlich etwas bewegt?


# ---------------------------------------------------------------------------
# Objekt-Index  (Vorfilter für Hit-Test)
# ---------------------------------------------------------------------------
class _ObjectIndex:
    """
    Leichtgewichtiger Spatial-Vorfilter für Hit-Tests.

    Speichert pro Objekt-ID die Bounding Box in Modell-Koordinaten
    direkt am Objekt (obj.bbox_model / obj.bbox_dirty) und zusätzlich
    in einem schnell iterierbaren internen Dict.

    Architektur-Prinzip:
        _ObjectIndex kennt keine Screen-Koordinaten.
        Er liefert nur eine Liste von Kandidaten in Modell-Raum.
        ChartView konvertiert dann via _time_to_x / _price_to_y und
        führt den genauen Segment-/Handle-Test durch.

    Wann muss rebuild() / update_one() aufgerufen werden?
        - Objekt hinzugefügt        → update_one(obj)
        - Objekt gelöscht           → remove(obj_id)
        - Objekt-Punkte geändert    → update_one(obj)  [in _handle_drag_move]
        - Undo / Redo / from_dict   → rebuild(objects)
        - Zoom / Scroll / Resize    → NICHT nötig (Index ist in Modell-Koordinaten)

    TODO v2: Ersetze den linearen Scan durch einen echten Spatial Index
    (shapely.strtree.STRtree oder rtree.index.Index), wenn Objektzahl > 500.
    Die öffentliche API (candidates_near) bleibt dann identisch.
    """

    def __init__(self) -> None:
        # obj_id → (t_min, p_min, t_max, p_max)
        self._bboxes: Dict[str, Tuple[float, float, float, float]] = {}

    # --- Aufbau / Aktualisierung ---

    @staticmethod
    def _bbox_of(obj: 'DrawingObject') -> Tuple[float, float, float, float]:
        """Berechnet BBox aus Objekt-Punkten und schreibt sie ins Objekt zurück."""
        if not obj.points:
            obj.bbox_model = (0.0, 0.0, 0.0, 0.0)
            obj.bbox_dirty = False
            return obj.bbox_model
        ts = [pt[0] for pt in obj.points]
        ps = [pt[1] for pt in obj.points]
        obj.bbox_model = (min(ts), min(ps), max(ts), max(ps))
        obj.bbox_dirty = False
        return obj.bbox_model

    def update_one(self, obj: 'DrawingObject') -> None:
        """Fügt ein Objekt ein oder aktualisiert dessen BBox."""
        bbox = self._bbox_of(obj) if obj.bbox_dirty else obj.bbox_model
        self._bboxes[obj.id] = bbox or (0.0, 0.0, 0.0, 0.0)

    def remove(self, obj_id: str) -> None:
        """Entfernt ein Objekt aus dem Index."""
        self._bboxes.pop(obj_id, None)

    def rebuild(self, objects: List['DrawingObject']) -> None:
        """Baut den Index komplett neu auf (nach Undo/Redo/load)."""
        self._bboxes.clear()
        for obj in objects:
            self.update_one(obj)

    def mark_dirty(self, obj: 'DrawingObject') -> None:
        """Markiert ein Objekt als geändert (Punkte bewegt)."""
        obj.bbox_dirty = True

    # --- Abfrage ---

    def candidates_near(self, t: float, p: float,
                         t_margin: float, p_margin: float
                         ) -> List[str]:
        """
        Gibt IDs aller Objekte zurück deren BBox (t,p) mit Puffer enthält.
        t_margin / p_margin in Modell-Einheiten (Zeit / Preis).

        Rückgabe: Liste von obj_ids (kann leer sein).
        Aufruf-Kontext: ChartView._hit_test() wandelt Screen-px in Modell-
        Koordinaten um und übergibt t_margin / p_margin entsprechend.
        """
        result = []
        for obj_id, (t_min, p_min, t_max, p_max) in self._bboxes.items():
            if (t_min - t_margin <= t <= t_max + t_margin and
                    p_min - p_margin <= p <= p_max + p_margin):
                result.append(obj_id)
        return result


# ---------------------------------------------------------------------------
# ChartView
# ---------------------------------------------------------------------------
class ChartView(QWidget):
    """
    Haupt-Chart-Komponente.

    Alleinige Verantwortung für:
    - Tool-Erstellung und Interaktion
    - Selektion und Drag
    - Undo / Redo / Clipboard

    WaveTools ist ein optionaler rein visueller Layer.
    """

    selection_changed = pyqtSignal(object)
    zoom_changed      = pyqtSignal(float)
    status_message    = pyqtSignal(str)

    TOOL_CLICKS: Dict[str, int] = {
        "hline": 1, "line": 2, "channel": 2,
        "fibo_price": 2, "fibo_time": 2,
        "ew_impulse": 6, "ew_abc": 4, "ew_wxy": 4,
        "ew_wxyxz": 6, "ew_triangle": 6, "ew_ld": 6, "ew_ed": 6,
    }

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

        # --- Engine ---
        self.wavebasis = WaveBasis()
        self.cache     = PixmapCache()
        self.debug_enabled = False

        # --- Elliott-Wellen-Validator (optional, ein/ausschaltbar) ---
        self._validator  = get_validator()
        self._projector  = get_projector()
        self._candle_cache = get_candle_cache()
        self.validation_enabled:  bool = True
        self.active_wave_degree:  str  = DEFAULT_DEGREE_ID  # aktuell gewählter Degree   # kann per toggle_validation() umgeschaltet werden

        # --- Visual-only WaveTools (gesetzt von MainWindow nach Erstellung) ---
        self.wavetools: Optional[WaveTools] = None

        # --- Easter Eggs ---
        self._easter_egg_mode  = False
        self._pip_messer_mode  = False
        self._pip_start_pos:   Optional[QPointF] = None
        self._konami_code:     List[str] = []
        self._konami_sequence  = ['u','u','d','d','l','r','l','r','b','a']

        # --- Status ---
        self._status_callback = None

        # --- Zoom-Modus ---
        self._zoom_mode               = False
        self._zoom_selection_start:   Optional[QPointF] = None
        self._zoom_selection_rect:    Optional[QRectF]  = None

        # --- Indikatoren ---
        self.indicator_manager = IndicatorManager()
        self.indicator_manager.add_indicator("RSI",    RSIIndicator(14))
        self.indicator_manager.add_indicator("Volume", VolumeIndicator())
        self.indicator_manager.add_indicator("SMA20",  MovingAverageIndicator(20, "SMA"))
        self.indicator_manager.add_indicator("EMA20",  MovingAverageIndicator(20, "EMA"))
        self.indicator_manager.add_indicator("BB",     BollingerBandsIndicator(20, 2.0))

        # --- Chart-Daten ---
        self.timeframe   = "H1"
        self.symbol      = "EURUSD"
        self._market_data_provider = None
        self.candles:      List[Candle] = []
        self._candles_ts:  List[float]  = []
        self.visible_first_index = 0
        self.visible_count       = 200
        self.padding_top         = 0.05
        self.padding_bottom      = 0.05

        # View-Cache (Koordinaten)
        self._vis_low    = 0.0
        self._vis_high   = 0.0
        self._vis_span   = 1.0
        self._vis_first_t = 0.0
        self._vis_last_t  = 0.0

        # --- Objekte & Selektion ---
        self.objects:              List[DrawingObject] = []
        self.selected_object_id:   Optional[str]       = None
        self.selected_candle_index: Optional[int]      = None

        # --- Tool-Zustand (einzige Quelle) ---
        self.current_tool = "select"
        self._tool_click_state: Dict[str, List[Tuple[float, float]]] = {}

        # --- Interaktion ---
        self._interaction_state = InteractionState.IDLE
        self._hover_pos:         Optional[QPointF]  = None
        self._panning            = False
        self._pan_start_x        = 0.0
        self._visible_first_at_pan_start = 0.0
        self._handle_hit_radius  = 6.0
        self._drag_context:      Optional[DragContext] = None

        # --- Indikator-Cache ---
        self._indicators_dirty: bool = True

        # --- Objekt-Index (Vorfilter für Hit-Test) ---
        # Lebt in _ObjectIndex, BBox-Daten liegen am Objekt selbst (obj.bbox_model).
        self._object_index: _ObjectIndex = _ObjectIndex()

        # --- Undo / Redo / Clipboard ---
        self._undo_stack:    List[Dict[str, Any]] = []
        self._redo_stack:    List[Dict[str, Any]] = []
        self._max_undo_states = 50
        self._clipboard:     Optional[dict] = None

        # --- Overlay ---
        self._next_subwaves_overlay: Optional[Dict[str, Any]] = None
        self._next_subwaves_locked   = False

        # --- Wave-Animation Timer ---
        self._wave_repaint_timer = QTimer(self)
        self._wave_repaint_timer.setInterval(100)
        self._wave_repaint_timer.timeout.connect(self._on_wave_repaint_tick)

        # --- Live-Data Timer ---
        self._live_timer = QTimer(self)
        self._live_timer.setInterval(5000)
        self._live_timer.timeout.connect(self._on_live_data_tick)
        self._live_enabled = False

        # --- Data Stream ---
        self._data_buffer:    list = []
        self._max_buffer_size = 1000
        self._stream_active   = False
        self._connection_status = "disconnected"

        self._update_view_state()

    # ------------------------------------------------------------------
    # Properties
    # ------------------------------------------------------------------
    @property
    def market_data_provider(self):
        return self._market_data_provider

    @market_data_provider.setter
    def market_data_provider(self, provider):
        self._market_data_provider = provider
        if provider and self.candles:
            self.load_candles_for_range(self.timeframe, reason="provider changed")

    # ------------------------------------------------------------------
    # Daten-Management
    # ------------------------------------------------------------------
    def load_candles_for_range(self, tf: str,
                                t_start: Optional[float] = None,
                                t_end:   Optional[float] = None,
                                limit: int = 2000,
                                reason: str = "") -> bool:
        dt  = TIMEFRAME_SECONDS.get(tf, 3600)
        now = time.time()
        t_end_eff   = t_end   if t_end   is not None else now
        t_start_eff = t_start if t_start is not None else (t_end_eff - dt * limit)

        # --- Cache-Lookup (vor API-Call) ---
        if self._candle_cache:
            cached = self._candle_cache.get(self.symbol, tf, t_start_eff, t_end_eff)
            if cached:
                candles = self._convert_candles(cached)
                if candles:
                    self._apply_candles(candles, tf)
                    self._emit_status(
                        f"[cache] {self.symbol} {tf} {len(candles)} candles")
                    return True

        if self._market_data_provider:
            try:
                if hasattr(self._market_data_provider, 'fetch_candles'):
                    raw = self._market_data_provider.fetch_candles(
                        symbol=self.symbol, tf=tf,
                        t_start=t_start_eff, t_end=t_end_eff, limit=limit
                    )
                    if raw:
                        print(f"[DEBUG] raw type={type(raw)} len={len(raw)} first={raw[0] if raw else None}")
                        candles = self._convert_candles(raw)
                        print(f"[DEBUG] candles after convert: {len(candles)}")
                        if candles:
                            self._apply_candles(candles, tf)
                            self._emit_status(
                                f"[data] {self.symbol} {tf} {len(candles)} candles")
                            # --- Cache befüllen ---
                            if self._candle_cache:
                                self._candle_cache.put(
                                    self.symbol, tf, candles,
                                    t_start_eff, t_end_eff)
                            return True
                    else:
                        self._emit_status(
                            f"[data] {self.symbol} {tf}: keine Kerzen vom Provider")
                        return False
            except Exception as e:
                self._emit_status(f"[data] Provider error: {e}")
                return False

        # Kein Provider gesetzt → Demo-Modus mit Dummy-Kerzen
        self._generate_dummy_candles(tf, t_start_eff, t_end_eff)
        return False

    def _convert_candles(self, raw: list) -> List[Candle]:
        """
        Konvertiert Provider-Rohdaten (list[dict] oder list[Candle]) in list[Candle].

        Unterstützte Dict-Keys für Timestamp:
            "time", "timestamp", "date"  (float/int = Unix-Sekunden, datetime = wird konvertiert)
        Unterstützte Dict-Keys für Preise:
            open/o, high/h, low/l, close/c, volume/v
        """
        from datetime import datetime as _dt
        result: List[Candle] = []
        for item in raw:
            # Bereits ein Candle-Objekt → direkt übernehmen
            if isinstance(item, Candle):
                result.append(item)
                continue
            if not isinstance(item, dict):
                continue
            try:
                # Timestamp ermitteln
                t = item.get("time") or item.get("timestamp") or item.get("date")
                if t is None:
                    continue
                # datetime → Unix-float
                if isinstance(t, _dt):
                    import calendar
                    t = float(calendar.timegm(t.utctimetuple())) if t.tzinfo is None \
                        else t.timestamp()
                else:
                    t = float(t)
                # OHLCV
                o = float(item.get("open",   item.get("o", 0)) or 0)
                h = float(item.get("high",   item.get("h", 0)) or 0)
                l = float(item.get("low",    item.get("l", 0)) or 0)
                c = float(item.get("close",  item.get("c", 0)) or 0)
                v = float(item.get("volume", item.get("v", 0)) or 0)
                if t > 0 and c > 0:
                    try:
                        result.append(Candle(t, o, h, l, c, v))
                    except Exception as ex:
                        print(f"[DEBUG] Candle error: {ex} t={t} o={o} h={h} l={l} c={c} v={v}")
            except Exception:
                continue
        # Zeitlich sortieren (Capital liefert manchmal umgekehrt)
        result.sort(key=lambda c: c.timestamp)
        return result

    def _apply_candles(self, candles: list, tf: str) -> None:
        """Wendet eine neue Kerzen-Liste auf den Chart an und invalidiert den Cache."""
        self.candles      = candles
        self._candles_ts  = [c.timestamp for c in candles]
        self.timeframe    = tf
        self.visible_first_index = 0
        self.visible_count       = min(200, len(candles))
        self._update_view_state()
        self.cache.invalidate_candles()  # Objects bleiben erhalten!
        self.cache.invalidate_objects()  # Koordinaten neu → Objects-Cache invalidieren
        # Problem 5: Indikator-Cache invalidieren, damit _draw_indicators nicht
        # bei jedem paintEvent neu rechnet, sondern nur bei neuen Kerzen.
        self._indicators_dirty = True
        self.update()

    def _generate_dummy_candles(self, tf: str, t_start: float, t_end: float) -> None:
        dt = TIMEFRAME_SECONDS.get(tf, 3600)
        candles: List[Candle] = []
        t = t_start; price = 1.1000
        while t < t_end:
            change = math.sin((t - t_start) * 0.001) * 0.0015
            o = price; c = price + change
            candles.append(Candle(t, o, max(o,c)+0.0008, min(o,c)-0.0008, c))
            price = c; t += dt
        self._apply_candles(candles, tf)
        self._emit_status(f"[dummy] {len(candles)} candles generated")

    def _emit_status(self, msg: str) -> None:
        self.status_message.emit(msg)
        if self.debug_enabled:
            print(f"📢 {msg}")

    # ------------------------------------------------------------------
    # View-State & Koordinaten
    # ------------------------------------------------------------------
    def _update_view_state(self) -> None:
        if not self.candles:
            return
        self.visible_first_index = int(clamp(self.visible_first_index,
                                             0, max(0, len(self.candles)-1)))
        self.visible_count = int(clamp(self.visible_count, 10, len(self.candles)))
        last_idx = min(len(self.candles)-1,
                       self.visible_first_index + self.visible_count - 1)
        visible = self.candles[self.visible_first_index: last_idx+1]
        if not visible:
            return
        low  = min(c.low  for c in visible)
        high = max(c.high for c in visible)
        span = high - low or 1.0
        self._vis_low   = low  - span * self.padding_bottom
        self._vis_high  = high + span * self.padding_top
        self._vis_span  = self._vis_high - self._vis_low or 1.0
        self._vis_first_t = self.candles[self.visible_first_index].timestamp
        self._vis_last_t  = self.candles[last_idx].timestamp

    def _get_chart_rect(self) -> QRectF:
        return QRectF(0, 0, self.width() - 70, self.height() - 25)

    def _price_to_y(self, price: float) -> float:
        if self._vis_span == 0: return self.height() / 2
        r = self._get_chart_rect()
        return r.top() + (self._vis_high - price) / self._vis_span * r.height()

    def _y_to_price(self, y: float) -> float:
        r = self._get_chart_rect()
        if r.height() == 0: return 0.0
        return self._vis_high - (y - r.top()) / r.height() * self._vis_span

    def _time_to_x(self, t: float) -> float:
        if self._vis_last_t == self._vis_first_t: return self.width() / 2
        r = self._get_chart_rect()
        ratio = (t - self._vis_first_t) / (self._vis_last_t - self._vis_first_t)
        return r.left() + ratio * r.width()

    def _x_to_time(self, x: float) -> float:
        r = self._get_chart_rect()
        if r.width() == 0: return self._vis_first_t
        return self._vis_first_t + (x - r.left()) / r.width() * (
            self._vis_last_t - self._vis_first_t)

    def _model_pos_from_point(self, pos: QPointF) -> Tuple[float, float]:
        return self._x_to_time(pos.x()), self._y_to_price(pos.y())

    def _invalidate_cache(self) -> None:
        # Nur Objects-Layer invalidieren – Grid und Candles bleiben gültig.
        # Für echte Datenwechsel: cache.invalidate_all() oder invalidate_candles().
        self.cache.invalidate_objects()
        self.update()

    # ------------------------------------------------------------------
    # Objekt-Index – Wrapper (delegieren an self._object_index)
    # ------------------------------------------------------------------
    def _invalidate_bbox(self, obj: 'DrawingObject') -> None:
        """Markiert Objekt als geändert und aktualisiert den Index sofort."""
        obj.bbox_dirty = True
        self._object_index.update_one(obj)

    def _rebuild_object_index(self) -> None:
        """Baut den kompletten Index neu auf – nach Undo/Redo/load."""
        self._object_index.rebuild(self.objects)

    def _get_hit_candidates(self, px: float, py: float) -> List['DrawingObject']:
        """
        Wandelt Screen-Pos in Modell-Koordinaten um, fragt den Index ab
        und gibt die passenden DrawingObject-Instanzen zurück.

        t_margin / p_margin werden aus dem Handle-Radius und dem
        aktuellen View-Maßstab abgeleitet.
        """
        if not self.candles or self._vis_span == 0:
            return list(self.objects)           # kein Index möglich → alle

        t = self._x_to_time(px)
        p = self._y_to_price(py)

        # Puffer: Handle-Radius (Pixel) → Modell-Einheiten
        t_range  = self._vis_last_t - self._vis_first_t
        pix_w    = self.width() or 1
        pix_h    = self.height() or 1
        t_margin = self._handle_hit_radius * (t_range / pix_w) if t_range > 0 else 0.0
        p_margin = self._handle_hit_radius * (self._vis_span / pix_h)

        candidate_ids = set(self._object_index.candidates_near(t, p, t_margin, p_margin))

        # Reihenfolge aus self.objects beibehalten (reversed-Logik bleibt im Hit-Test)
        if not candidate_ids:
            return []
        return [o for o in self.objects if o.id in candidate_ids]

    # ------------------------------------------------------------------
    # Hit-Tests
    # ------------------------------------------------------------------
    def _iter_object_handles(self, obj: DrawingObject):
        for i, pt in enumerate(obj.points):
            yield (EditHandle(obj.id, f"point_{i}", i),
                   QPointF(self._time_to_x(pt[0]), self._price_to_y(pt[1])))

    def _hit_test(self, pos: QPointF) -> HitResult:
        """
        Einziger Hit-Test-Eintrittspunkt.  Priorität: Handle > Body.

        Ablauf:
            1. _get_hit_candidates() fragt den _ObjectIndex ab → nur BBox-Treffer
            2. Unter den Kandidaten: Handles zuerst (early return bei erstem Treffer)
            3. Dann Body-Segmente unter den Kandidaten

        Damit läuft der teure Segment-Test nur noch für Objekte in der Nähe
        der Mausposition, nicht mehr für alle self.objects.

        TODO v2: Für >500 Objekte candidates_near() in _ObjectIndex durch
        shapely.strtree.STRtree ersetzen – öffentliche API bleibt identisch.
        """
        px, py = pos.x(), pos.y()
        r2     = self._handle_hit_radius ** 2

        candidates = self._get_hit_candidates(px, py)

        # 1. Handles zuerst – erstes passendes Handle gewinnt sofort
        for obj in reversed(candidates):
            if not obj.visible or obj.locked:
                continue
            for handle, hpos in self._iter_object_handles(obj):
                d2 = (hpos.x()-px)**2 + (hpos.y()-py)**2
                if d2 <= r2:
                    return HitResult(obj, "handle",
                                     point_index=handle.point_index,
                                     handle_role=handle.role, distance=d2)

        # 2. Body-Segmente – nur Kandidaten, kein zweiter O(n)-Scan
        best = HitResult(None, "none")
        for obj in reversed(candidates):
            if not obj.visible or obj.locked or len(obj.points) < 2:
                continue
            for i in range(len(obj.points)-1):
                x1 = self._time_to_x(obj.points[i][0]);   y1 = self._price_to_y(obj.points[i][1])
                x2 = self._time_to_x(obj.points[i+1][0]); y2 = self._price_to_y(obj.points[i+1][1])
                d2 = point_segment_distance_squared(px, py, x1, y1, x2, y2)
                if d2 < 64 and d2 < best.distance:
                    best = HitResult(obj, "body", distance=d2)
        return best

    def _hit_test_handles(self, pos: QPointF) -> HitResult:
        """Rückwärtskompatible Hülle – gibt Handle-Ergebnis aus _hit_test() zurück."""
        result = self._hit_test(pos)
        return result if result.hit_type == "handle" else HitResult(None, "none")

    # ------------------------------------------------------------------
    # Tool-Engine (einzige Quelle für Objekt-Erstellung)
    # ------------------------------------------------------------------
    def set_tool(self, tool_name: str) -> None:
        self.current_tool = tool_name
        self.reset_tool_state()
        self.update()

    def reset_tool_state(self, reason: str = "") -> None:
        if self.current_tool in self._tool_click_state:
            self._tool_click_state[self.current_tool] = []
        self._panning = False
        self._drag_context = None
        self._interaction_state = InteractionState.IDLE
        if self.debug_enabled and reason:
            self._emit_status(f"[reset] {reason}")
        self.update()

    def _complete_tool_object(self, tool: str,
                               clicks: List[Tuple[float, float]]) -> None:
        """Schließt Tool-Objekt ab – ausschließlich hier, nie in WaveTools."""
        obj_id  = str(uuid.uuid4())
        new_obj = DrawingObject(id=obj_id, kind=tool, points=clicks.copy())

        # Degree beim Erstellen übernehmen (nur EW-Objekte)
        if tool.startswith("ew_"):
            new_obj.extra['degree'] = self.active_wave_degree
        self._push_undo_state()
        self.objects.append(new_obj)
        self._object_index.update_one(new_obj)   # Index sofort aktuell halten
        self.cache.invalidate_objects()
        self._tool_click_state[tool] = []
        self.current_tool = "select"
        self.selected_object_id = obj_id
        self.selection_changed.emit(new_obj)
        self.update()
        self._emit_status(f"{tool} object created")
        print(f"OBJ COUNT: {len(self.objects)} LAST: {self.objects[-1].kind if self.objects else None}", flush=True)

        # Validierung (nur EW-Objekte, nur wenn aktiviert)
        if self.validation_enabled and tool.startswith("ew_"):
            result = self._validator.validate(tool, new_obj.points)
            self._apply_validation_result(new_obj, result)

        # Pattern-Archiv: EW-Objekt automatisch speichern
        if tool.startswith("ew_"):
            try:
                from intelligence.pattern_recorder import get_recorder
                symbol    = getattr(self, 'symbol', 'UNKNOWN')
                timeframe = getattr(self, 'timeframe', 'H1')
                get_recorder().on_pattern_completed(new_obj, symbol, timeframe)
            except Exception:
                pass  # Fehler im Recorder darf nie das Chart-Tool blockieren

    # ------------------------------------------------------------------
    # Elliott-Wellen-Validierung
    # ------------------------------------------------------------------
    def toggle_validation(self, enabled: bool) -> None:
        """Validierung ein-/ausschalten (z.B. per Toolbar-Button)."""
        self.validation_enabled = enabled
        status = "aktiviert" if enabled else "deaktiviert"
        self._emit_status(f"🔍 Wave-Validierung {status}")
        self.cache.invalidate_objects()
        self.update()

    def _apply_validation_result(self, obj: DrawingObject,
                                  result: 'ValidationResult') -> None:
        """
        Schreibt Validierungs-Ergebnis in obj.extra['validation'] und
        gibt eine Zusammenfassung in der Statuszeile aus.

        Nur extra['validation'] wird geschrieben – keine anderen Felder.
        Das Ergebnis ist temporär und wird NICHT serialisiert (siehe _serialize_obj).
        """
        # Kompaktes Dict für extra – nur was wirklich gebraucht wird
        obj.extra['validation'] = {
            'is_valid':   result.is_valid,
            'violations': [
                {'rule_id': v.rule_id, 'message': v.message,
                 'severity': v.severity, 'wave_index': v.wave_index}
                for v in result.violations
            ],
            'suggestions': result.suggestions,
        }

        # Fibonacci-Projektionen berechnen (unabhängig von Validierungs-Ergebnis)
        projection = self._projector.project(obj.kind, obj.points)
        if projection is not None:
            obj.extra['fibo_projections'] = projection.to_dict()
        else:
            obj.extra.pop('fibo_projections', None)

        self.cache.invalidate_objects()
        self.update()

        # Statuszeile
        summary = result.summary()
        if summary:
            self._emit_status(summary)
        # Details (Fehler) einzeln ausgeben
        for v in result.violations:
            icon = "❌" if v.severity == "error" else "⚠️"
            self._emit_status(f"  {icon} {v.message}")
        for s in result.suggestions:
            self._emit_status(f"  {s}")

    def _draw_validation_overlay(self, p: QPainter, obj: DrawingObject) -> None:
        """
        Zeichnet visuelle Validierungs-Hinweise über dem selektierten Objekt:
        - Rote gestrichelte Umrandung bei Regelfehlern
        - Orange bei Warnungen
        - Kleine Fehler-Badges an den betroffenen Punkten

        Wird nur für das aktuell selektierte Objekt gezeichnet (Layer 4a).
        Rein visuell – ändert keine Daten.
        """
        val = obj.extra.get('validation')
        if not val or not val.get('violations'):
            return

        violations = val['violations']
        has_errors   = any(v['severity'] == 'error'   for v in violations)
        has_warnings = any(v['severity'] == 'warning' for v in violations)

        if not has_errors and not has_warnings:
            return

        # Farbe je nach Schweregrad
        outline_color = QColor(220, 50, 50, 180) if has_errors else QColor(220, 150, 0, 180)

        # Gestrichelte Verbindungslinie zwischen allen Punkten (Warnung/Fehler-Overlay)
        if len(obj.points) >= 2:
            p.setPen(QPen(outline_color, 2, Qt.PenStyle.DashLine))
            pts_screen = [QPointF(self._time_to_x(t), self._price_to_y(pr))
                          for t, pr in obj.points]
            for i in range(1, len(pts_screen)):
                p.drawLine(pts_screen[i-1], pts_screen[i])

        # Badge an betroffenen Punkten
        p.setFont(QFont("Arial", 8, QFont.Weight.Bold))
        for v in violations:
            wi = v.get('wave_index')
            if wi is not None and 0 <= wi < len(obj.points):
                pt = QPointF(self._time_to_x(obj.points[wi][0]),
                             self._price_to_y(obj.points[wi][1]))
                badge_color = QColor(220, 50, 50) if v['severity'] == 'error' else QColor(220, 150, 0)
                p.setBrush(QBrush(badge_color))
                p.setPen(Qt.PenStyle.NoPen)
                p.drawEllipse(pt, 8, 8)
                p.setPen(QPen(QColor(255, 255, 255)))
                p.drawText(int(pt.x()) - 4, int(pt.y()) + 4, "!")

    # ------------------------------------------------------------------
    # Undo / Redo
    # ------------------------------------------------------------------
    def _push_undo_state(self) -> None:
        state = {"objects": [self._serialize_obj(o) for o in self.objects]}
        self._undo_stack.append(state)
        if len(self._undo_stack) > self._max_undo_states:
            self._undo_stack.pop(0)
        self._redo_stack.clear()

    def _pop_undo_state(self) -> bool:
        if not self._undo_stack: return False
        self._redo_stack.append({"objects": [self._serialize_obj(o) for o in self.objects]})
        self._restore_state(self._undo_stack.pop())
        self.update(); return True

    def _pop_redo_state(self) -> bool:
        if not self._redo_stack: return False
        self._undo_stack.append({"objects": [self._serialize_obj(o) for o in self.objects]})
        self._restore_state(self._redo_stack.pop())
        self.update(); return True

    def _serialize_obj(self, obj: DrawingObject) -> dict:
        return {
            "id": obj.id, "kind": obj.kind,
            "points": list(obj.points),
            "color": str(obj.color), "width": obj.width,
            "alpha": obj.alpha, "visible": obj.visible, "locked": obj.locked,
            # 'validation' und 'fibo_projections' werden bewusst NICHT serialisiert –
            # beides sind View-Hilfsdaten, keine persistente Modell-Wahrheit.
            # Werden beim nächsten Öffnen/Drag neu berechnet.
            "extra": {k: v for k, v in obj.extra.items()
                      if k not in ('validation', 'fibo_projections') and
                      isinstance(v, (str, int, float, bool, list, dict))},
        }

    def _restore_state(self, state: dict) -> None:
        self.objects = [
            DrawingObject(id=d["id"], kind=d["kind"], points=d["points"],
                          color=d["color"], width=d["width"], alpha=d["alpha"],
                          visible=d["visible"], locked=d["locked"], extra=d.get("extra",{}))
            for d in state.get("objects", [])
        ]
        # Index nach Restore komplett neu aufbauen
        self._rebuild_object_index()
        self.cache.invalidate_objects()

    def undo(self) -> None:
        if self._pop_undo_state(): self._emit_status("↩️ Undo")

    def redo(self) -> None:
        if self._pop_redo_state(): self._emit_status("↪️ Redo")

    # ------------------------------------------------------------------
    # Clipboard
    # ------------------------------------------------------------------
    def copy_selected(self) -> None:
        if not self.selected_object_id: return
        obj = next((o for o in self.objects if o.id == self.selected_object_id), None)
        if obj:
            self._clipboard = self._serialize_obj(obj)
            self._emit_status(f"📋 Kopiert: {obj.kind}")

    def paste_objects(self) -> None:
        if not self._clipboard: return
        data = copy.deepcopy(self._clipboard)
        data["id"] = str(uuid.uuid4())
        dt = (self._vis_last_t - self._vis_first_t) * 0.02
        dp = self._vis_span * 0.01
        data["points"] = [(t + dt, p + dp) for t, p in data["points"]]
        self._push_undo_state()
        new_obj = DrawingObject(
            id=data["id"], kind=data["kind"], points=data["points"],
            color=data["color"], width=data["width"], alpha=data["alpha"],
            visible=data["visible"], locked=data["locked"], extra=data.get("extra",{}),
        )
        self.objects.append(new_obj)
        self._object_index.update_one(new_obj)   # Index sofort aktuell halten
        self.cache.invalidate_objects()
        self.update()
        self._emit_status(f"📋 Eingefügt: {data['kind']}")

    def delete_selected_objects(self) -> None:
        if not self.selected_object_id: return
        self._push_undo_state()
        self._object_index.remove(self.selected_object_id)   # aus Index entfernen
        self.objects = [o for o in self.objects if o.id != self.selected_object_id]
        self.selected_object_id = None
        self.selection_changed.emit(None)
        self.cache.invalidate_objects()
        self.update()

    # ------------------------------------------------------------------
    # Event-Handler
    # ------------------------------------------------------------------
    def mousePressEvent(self, event: QMouseEvent) -> None:
        pos  = event.position()
        if not self._get_chart_rect().contains(pos): return
        if event.button() == Qt.MouseButton.LeftButton:
            self._handle_left_press(event)
        elif event.button() == Qt.MouseButton.RightButton:
            self._handle_right_press(event)

    def _handle_left_press(self, event: QMouseEvent) -> None:
        pos = event.position()

        if self._zoom_mode:
            if not self._zoom_selection_start:
                self._zoom_selection_start = pos
                self._emit_status("🔍 Zoom: Bereich ziehen")
            return

        if self._pip_messer_mode:
            if not self._pip_start_pos:
                self._pip_start_pos = pos
                self._emit_status("📏 Pip Messer: Startpunkt gesetzt")
            else:
                pips = self._measure_pips(self._pip_start_pos, pos)
                self._emit_status(f"📏 Gemessen: {pips:.1f} pips")
                self._pip_start_pos = None
            return

        if self.current_tool == "select":
            hit = self._hit_test_handles(pos)
            if hit.obj is None:
                hit = self._hit_test(pos)
            if hit.obj is not None:
                self.selected_object_id = hit.obj.id
                self.selection_changed.emit(hit.obj)
                if not hit.obj.locked:
                    t, p = self._model_pos_from_point(pos)
                    self._drag_context = DragContext(
                        obj=hit.obj,
                        mode="point" if hit.hit_type == "handle" else "object",
                        point_index=hit.point_index,
                        handle_role=hit.handle_role,
                        start_mouse=QPointF(t, p),
                        start_mouse_screen=QPointF(pos.x(), pos.y()),
                        start_points=[(pt[0], pt[1]) for pt in hit.obj.points],
                    )
                    if hit.handle_role == "channel_offset":
                        self._drag_context.start_channel_offset = float(
                            hit.obj.extra.get("channel_offset_price", 0.0)
                        )
                    self._interaction_state = InteractionState.MOVE_OBJECT
            else:
                self.selected_object_id = None
                self.selection_changed.emit(None)
                self._select_candle(pos)
            self.update()
            return

        if self.current_tool in self.TOOL_CLICKS:
            t, p  = self._model_pos_from_point(pos)
            clicks = self._tool_click_state.setdefault(self.current_tool, [])
            clicks.append((t, p))
            if len(clicks) >= self.TOOL_CLICKS[self.current_tool]:
                self._complete_tool_object(self.current_tool, clicks)
                self.reset_tool_state("tool complete")
        self.update()

    def _handle_right_press(self, event: QMouseEvent) -> None:
        if self.current_tool != "select":
            self.reset_tool_state("RMB cancel")
            self.current_tool = "select"
            self._emit_status("[tool] select")
            return
        self._panning = True
        self._pan_start_x = event.position().x()
        self._visible_first_at_pan_start = self.visible_first_index

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        pos = event.position()
        self._hover_pos = pos

        if self._zoom_mode and self._zoom_selection_start:
            self._zoom_selection_rect = QRectF(
                self._zoom_selection_start, pos).normalized()
            self.update(); return

        if self._drag_context is not None:
            self._handle_drag_move(event); return

        if self._panning and self.candles:
            dx    = pos.x() - self._pan_start_x
            cw    = self.width() / max(self.visible_count, 1)
            delta = int(-dx / cw)
            new_first = int(clamp(
                self._visible_first_at_pan_start + delta,
                0, max(0, len(self.candles) - self.visible_count)
            ))
            if new_first != self.visible_first_index:
                self.visible_first_index = new_first
                self._update_view_state()
                self.cache.invalidate_candles()
                self.cache.invalidate_objects()
                self.update()
            return

        self.update()

    def _handle_drag_move(self, event: QMouseEvent) -> None:
        ctx = self._drag_context
        if not ctx: return
        t, p = self._model_pos_from_point(event.position())
        obj  = ctx.obj

        if ctx.mode == "object":
            dt = t - ctx.start_mouse.x()
            dp = p - ctx.start_mouse.y()
            obj.points = [(t0+dt, p0+dp) for t0, p0 in ctx.start_points]
        elif ctx.mode == "point" and ctx.point_index is not None:
            idx = ctx.point_index
            if 0 <= idx < len(obj.points):
                obj.points[idx] = (t, p)
        elif ctx.mode == "point" and ctx.handle_role == "channel_offset":
            p_now = self._y_to_price(event.position().y())
            p_drag_start = self._y_to_price(ctx.start_mouse_screen.y())
            start_dp = ctx.start_channel_offset if isinstance(ctx.start_channel_offset, float) else 0.0
            obj.extra['channel_offset_price'] = start_dp + (p_now - p_drag_start)

        ctx.moved = True   # merken dass tatsächlich bewegt wurde
        self._invalidate_bbox(obj)      # BBox am Objekt + Index aktualisieren
        self.cache.invalidate_objects()
        self.update()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if (self._zoom_mode and self._zoom_selection_start
                and event.button() == Qt.MouseButton.LeftButton):
            self._zoom_selection_rect = QRectF(
                self._zoom_selection_start, event.position()).normalized()
            self._zoom_to_selection()
            self._zoom_mode = False
            self._zoom_selection_start = None
            self._zoom_selection_rect  = None
            self.setCursor(Qt.CursorShape.ArrowCursor)
            return

        if event.button() == Qt.MouseButton.RightButton:
            self._panning = False

        if event.button() == Qt.MouseButton.LeftButton and self._drag_context:
            # FIX Problem 4: Undo nur wenn wirklich etwas bewegt wurde
            if self._drag_context.moved:
                self._push_undo_state()
                # Validierung nach Drag (Punkt verschoben)
                obj = self._drag_context.obj
                if self.validation_enabled and obj.kind.startswith("ew_"):
                    result = self._validator.validate(obj.kind, obj.points)
                    self._apply_validation_result(obj, result)
            self._drag_context = None
            self._interaction_state = InteractionState.IDLE
            self.update()

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        pos = event.position()
        if not self._get_chart_rect().contains(pos): return
        hit = self._hit_test(pos)
        if hit.obj is not None and not hit.obj.locked:
            self._show_properties_dialog(hit.obj)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        mod      = event.modifiers()
        key      = event.key()
        key_text = event.text().lower()

        # Konami Code
        if key_text in self._konami_sequence:
            self._konami_code.append(key_text)
            if self._konami_code[-len(self._konami_sequence):] == self._konami_sequence:
                self._activate_easter_egg(); self._konami_code.clear()
            elif len(self._konami_code) > len(self._konami_sequence)*2:
                self._konami_code.clear()

        if key_text == 'p': self._toggle_pip_messer()
        if key_text == 'e': self._activate_easter_egg()

        ctrl = Qt.KeyboardModifier.ControlModifier
        if mod == ctrl:
            if key == Qt.Key.Key_Z:  self.undo();          return
            if key == Qt.Key.Key_Y:  self.redo();          return
            if key == Qt.Key.Key_C:  self.copy_selected(); return
            if key == Qt.Key.Key_V:  self.paste_objects();  return

        if key in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
            self.delete_selected_objects()
        elif key == Qt.Key.Key_Escape:
            self.reset_tool_state("Escape"); self.current_tool = "select"
        elif key == Qt.Key.Key_W:
            self.toggle_wave_animation(
                not (self.wavetools.wave_animation_enabled if self.wavetools else False))
        elif key in (Qt.Key.Key_Plus, Qt.Key.Key_Equal): self._zoom_in()
        elif key == Qt.Key.Key_Minus: self._zoom_out()

        super().keyPressEvent(event)

    def wheelEvent(self, event: QWheelEvent) -> None:
        if not self.candles: return
        delta = event.angleDelta().y()
        if delta == 0: return
        factor    = 0.9 if delta > 0 else 1.1
        new_count = int(clamp(self.visible_count * factor, 10, len(self.candles)))
        cursor_t    = self._x_to_time(event.position().x())
        old_first_t = self.candles[self.visible_first_index].timestamp
        new_first_t = cursor_t - (cursor_t - old_first_t) * (new_count / self.visible_count)
        ts = self._candles_ts
        i  = int(clamp(bisect.bisect_left(ts, new_first_t), 0, len(ts)-1))
        if i + new_count > len(ts): i = max(0, len(ts)-new_count)
        self.visible_first_index = i
        self.visible_count       = new_count
        self.zoom_changed.emit(self.visible_count / len(self.candles))
        self.cache.invalidate_candles()
        self.cache.invalidate_objects()
        self._update_view_state()
        self.update()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        # Widget-Größe geändert → View-State neu berechnen (pix_per_sec etc.)
        self._update_view_state()
        self.cache.invalidate_all()
        self.update()

    # ------------------------------------------------------------------
    # Zeichnen  (mit PixmapCache für Grid, Candles, Objects)
    # ------------------------------------------------------------------
    def paintEvent(self, event) -> None:
        w, h = self.width(), self.height()
        rect = QRectF(0, 0, w, h)

        # Finale Pixmap, auf der alle Layer zusammenkommen
        final = QPixmap(self.size())
        final.fill(QColor(20, 20, 20))
        p = QPainter(final)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)

        if not self.candles:
            p.setPen(QPen(QColor(150, 150, 150)))
            p.setFont(QFont("Arial", 12))
            p.drawText(rect, Qt.AlignmentFlag.AlignCenter,
                       "Keine Daten vorhanden\nLade Daten oder wähle Symbol…")
            p.end()
            QPainter(self).drawPixmap(0, 0, final)
            return

        # _update_view_state() wird NICHT hier aufgerufen.
        # Es läuft an den Stellen wo sich der View ändert:
        # load/apply_candles, scroll (mouseMoveEvent), zoom (wheelEvent),
        # resize (resizeEvent), zoom_to_* Methoden.
        # paintEvent ist reines Zeichnen.

        # --- Layer 1: Grid ---
        if self.cache._grid is None:
            px = QPixmap(w, h); px.fill(Qt.GlobalColor.transparent)
            lp = QPainter(px); self._draw_grid(lp, rect); lp.end()
            self.cache._grid = px
        p.drawPixmap(0, 0, self.cache._grid)

        # --- Layer 2: Candles ---
        if self.cache._candles is None:
            px = QPixmap(w, h); px.fill(Qt.GlobalColor.transparent)
            lp = QPainter(px)
            lp.setRenderHint(QPainter.RenderHint.Antialiasing)
            self._draw_candles(lp, rect); lp.end()
            self.cache._candles = px
        p.drawPixmap(0, 0, self.cache._candles)

        # --- Layer 3: Indikatoren ---
        self._draw_indicators(p, rect)

        # --- Layer 4: Drawing Objects ---
        if self.cache._objects is None:
            px = QPixmap(w, h); px.fill(Qt.GlobalColor.transparent)
            lp = QPainter(px)
            lp.setRenderHint(QPainter.RenderHint.Antialiasing)
            self._draw_objects(lp, rect); lp.end()
            self.cache._objects = px
        p.drawPixmap(0, 0, self.cache._objects)

        # --- Layer 5: Handles + Tool-Vorschau ---
        if self.current_tool == "select" and self.selected_object_id:
            sel = next((o for o in self.objects
                        if o.id == self.selected_object_id and not o.locked), None)
            if sel:
                self._draw_handles(p, sel)
                if self.validation_enabled and sel.kind.startswith("ew_"):
                    self._draw_validation_overlay(p, sel)
        self._draw_active_tool_preview(p, rect)

        # --- Layer 6: WaveTools ---
        if self.wavetools and self.wavetools.wave_animation_enabled:
            self.wavetools.draw_wave_background(p, rect)
        if self.wavetools and self.wavetools.glow_enabled:
            self.wavetools.draw_wave_overlays(p, self)
        if self._next_subwaves_overlay:
            self._draw_subwaves_overlay(p, rect)

        # --- Layer 7: UI-Overlays ---
        self._draw_pip_messer(p, rect)
        self._draw_zoom_selection(p, rect)
        self._draw_easter_egg_effects(p, rect)

        # --- Layer 8: Crosshair ---
        self._draw_crosshair(p, rect)

        p.end()
        QPainter(self).drawPixmap(0, 0, final)

    def _draw_crosshair(self, p: QPainter, rect: QRectF) -> None:
        if not self._hover_pos or not self.candles: return
        pos = self._hover_pos
        x, y = pos.x(), pos.y()
        chart_rect = self._get_chart_rect()
        if x < 0 or y < 0 or x > self.width() or y > self.height(): return

        # Crosshair-Linien
        p.setPen(QPen(QColor(180, 180, 180, 120), 1, Qt.PenStyle.DashLine))
        p.drawLine(QPointF(chart_rect.left(), y), QPointF(chart_rect.right(), y))
        p.drawLine(QPointF(x, chart_rect.top()), QPointF(x, chart_rect.bottom()))

        import datetime as _dt
        price = self._y_to_price(y)
        t     = self._x_to_time(x)

        # Naechste Kerze fuer OHLCV
        candle_info = ""
        if self.candles:
            import bisect as _bisect
            idx = _bisect.bisect_left(self._candles_ts, t)
            idx = max(0, min(idx, len(self.candles)-1))
            c = self.candles[idx]
            dt_str = _dt.datetime.utcfromtimestamp(c.timestamp).strftime("%Y-%m-%d %H:%M")
            candle_info = f"O:{c.open:.5f}  H:{c.high:.5f}  L:{c.low:.5f}  C:{c.close:.5f}"

        # Preis-Label rechts (in der Preis-Achse)
        price_str = f"{price:.5f}"
        font = QFont("Menlo", 9)
        p.setFont(font)
        fm = p.fontMetrics()
        pw = 68
        ph = fm.height() + 4
        px_lbl = chart_rect.right() + 1
        py_lbl = y - ph/2
        p.fillRect(QRectF(px_lbl, py_lbl, pw, ph), QColor(40, 100, 200, 230))
        p.setPen(QPen(QColor(255, 255, 255)))
        p.drawText(QRectF(px_lbl, py_lbl, pw, ph),
                   Qt.AlignmentFlag.AlignCenter, price_str)

        # Datum-Label unten (in der Zeit-Achse)
        dt_cursor = _dt.datetime.utcfromtimestamp(t).strftime("%Y-%m-%d %H:%M")
        dw = fm.horizontalAdvance(dt_cursor) + 8
        dh = 23
        dx_lbl = max(0, min(x - dw/2, self.width() - dw))
        dy_lbl = chart_rect.bottom() + 1
        p.fillRect(QRectF(dx_lbl, dy_lbl, dw, dh), QColor(40, 100, 200, 230))
        p.setPen(QPen(QColor(255, 255, 255)))
        p.drawText(QRectF(dx_lbl, dy_lbl, dw, dh),
                   Qt.AlignmentFlag.AlignCenter, dt_cursor)

        # OHLC-Info oben links
        if candle_info:
            iw = fm.horizontalAdvance(candle_info) + 12
            ih = ph
            p.fillRect(QRectF(chart_rect.left(), chart_rect.top(), iw, ih),
                       QColor(20, 20, 30, 200))
            p.setPen(QPen(QColor(200, 200, 200)))
            p.drawText(QRectF(chart_rect.left()+6, chart_rect.top(), iw, ih),
                       Qt.AlignmentFlag.AlignVCenter, candle_info)

    def _draw_active_tool_preview(self, p: QPainter, rect: QRectF) -> None:
        """Gestrichelte Vorschau während Tool-Platzierung."""
        tool   = self.current_tool
        clicks = self._tool_click_state.get(tool, [])
        if not clicks: return
        p.setPen(QPen(QColor(255, 200, 0, 180), 1, Qt.PenStyle.DashLine))
        pts = [QPointF(self._time_to_x(t), self._price_to_y(pr)) for t, pr in clicks]
        for i in range(1, len(pts)):
            p.drawLine(pts[i-1], pts[i])
        if self._hover_pos:
            p.drawLine(pts[-1], self._hover_pos)
        p.setBrush(QBrush(QColor(255, 200, 0)))
        p.setPen(Qt.PenStyle.NoPen)
        for pt in pts:
            p.drawEllipse(pt, 4, 4)

    def _draw_handles(self, p: QPainter, obj: 'DrawingObject') -> None:
        """
        Zeichnet sichtbare Handles für das selektierte Objekt.

        Visuelle Sprache:
        - Gefülltes weißes Quadrat  = normaler Endpunkt (verschiebbar)
        - Gefüllter cyan Kreis      = Endpunkt unter dem Mauszeiger (Hover)
        - Ungefülltes gelbes Quadrat = gesperrter Punkt (nicht ziehbar)
        Nur für das selektierte Objekt gezeichnet (nicht alle auf einmal).
        """
        hover_pos = self._hover_pos
        r = self._handle_hit_radius          # Radius für Hover-Check
        hs = 5                               # halbe Kantenlänge der Handle-Quadrate

        for handle, hpos in self._iter_object_handles(obj):
            hx, hy = hpos.x(), hpos.y()

            # Hover-Check: ist Maus nah genug?
            is_hover = (hover_pos is not None and
                        (hpos.x()-hover_pos.x())**2 + (hpos.y()-hover_pos.y())**2
                        <= r ** 2)

            if is_hover:
                # Hervorgehobener Handle: größerer cyan Kreis
                p.setPen(QPen(QColor(0, 220, 220), 2))
                p.setBrush(QBrush(QColor(0, 220, 220, 200)))
                p.drawEllipse(QPointF(hx, hy), r, r)
            else:
                # Normaler Handle: weißes Quadrat mit dunkelgrauem Rand
                p.setPen(QPen(QColor(60, 60, 60), 1))
                p.setBrush(QBrush(QColor(255, 255, 255, 230)))
                p.drawRect(int(hx - hs), int(hy - hs), hs*2, hs*2)

        # Verbindungslinie zwischen Punkten als gestrichelte Hilfslinie
        if len(obj.points) >= 2:
            p.setPen(QPen(QColor(255, 255, 255, 60), 1, Qt.PenStyle.DashLine))
            p.setBrush(Qt.BrushStyle.NoBrush)
            pts = [QPointF(self._time_to_x(t), self._price_to_y(pr))
                   for t, pr in obj.points]
            for i in range(1, len(pts)):
                p.drawLine(pts[i-1], pts[i])

    def _draw_grid(self, p: QPainter, rect: QRectF) -> None:
        import datetime as _dt
        t = get_theme().chart
        chart_rect = self._get_chart_rect()
        full_rect  = QRectF(0, 0, self.width(), self.height())
        p.fillRect(full_rect.toRect(), QColor(t.background))

        font = QFont("Menlo", 8)
        p.setFont(font)
        fm = p.fontMetrics()

        # --- Horizontale Grid-Linien + Preis-Labels rechts ---
        p.setPen(QPen(QColor(t.grid), 1))
        n_price = 6
        for i in range(n_price + 1):
            y = chart_rect.top() + chart_rect.height() * i / n_price
            p.setPen(QPen(QColor(t.grid), 1))
            p.drawLine(int(chart_rect.left()), int(y), int(chart_rect.right()), int(y))
            if self._vis_span > 0:
                price = self._vis_high - self._vis_span * i / n_price
                label = f"{price:.5f}"
                lw = fm.horizontalAdvance(label) + 4
                lh = fm.height() + 2
                lx = chart_rect.right() + 2
                ly = y - lh / 2
                p.fillRect(QRectF(lx, ly, lw, lh), QColor(30, 30, 40))
                p.setPen(QPen(QColor(180, 180, 180)))
                p.drawText(QRectF(lx, ly, lw, lh), Qt.AlignmentFlag.AlignCenter, label)

        # --- Vertikale Grid-Linien + Datum-Labels unten ---
        n_time = 8
        for i in range(n_time + 1):
            x = chart_rect.left() + chart_rect.width() * i / n_time
            p.setPen(QPen(QColor(t.grid), 1))
            p.drawLine(int(x), int(chart_rect.top()), int(x), int(chart_rect.bottom()))
            if self._vis_first_t and self._vis_last_t and self._vis_last_t > self._vis_first_t:
                t_val = self._vis_first_t + (self._vis_last_t - self._vis_first_t) * i / n_time
                try:
                    dt = _dt.datetime.utcfromtimestamp(t_val)
                    tf = self.timeframe
                    if tf in ("M1","M5","M15","M30","H1","H4"):
                        label = dt.strftime("%m-%d %H:%M")
                    elif tf in ("H8","H12","D1","D2","D3"):
                        label = dt.strftime("%Y-%m-%d")
                    else:
                        label = dt.strftime("%Y-%m")
                except Exception:
                    label = ""
                if label:
                    lw = fm.horizontalAdvance(label) + 4
                    lh = 20
                    lx = x - lw / 2
                    lx = max(0, min(lx, self.width() - lw))
                    ly = chart_rect.bottom() + 2
                    p.fillRect(QRectF(lx, ly, lw, lh), QColor(30, 30, 40))
                    p.setPen(QPen(QColor(180, 180, 180)))
                    p.drawText(QRectF(lx, ly, lw, lh), Qt.AlignmentFlag.AlignCenter, label)

    def _draw_candles(self, p: QPainter, rect: QRectF) -> None:
        """
        Problem 2 fix: x-Position via _time_to_x(c.timestamp) statt linearem Index.
        Damit werden Zeitlücken (fehlende Kerzen, Wochenenden, Gaps) korrekt abgebildet.
        Kerzenbreite wird aus dem nominellen Timeframe-Abstand abgeleitet.
        """
        if not self.candles or self._vis_span == 0: return
        start = max(0, int(self.visible_first_index))
        end   = min(len(self.candles), start + int(self.visible_count))

        # Kerzenbreite: aus nominalem Timeframe-Abstand in Pixeln, 80 % davon
        tf_secs = TIMEFRAME_SECONDS.get(self.timeframe, 3600)
        t_range = self._vis_last_t - self._vis_first_t
        if t_range > 0 and rect.width() > 0:
            pix_per_sec = rect.width() / t_range
        else:
            pix_per_sec = 1.0
        cw = max(1.0, tf_secs * pix_per_sec * 0.8)

        for i in range(start, end):
            c = self.candles[i]
            x      = self._time_to_x(c.timestamp) - cw / 2
            high_y = rect.top() + (self._vis_high-c.high) / self._vis_span * rect.height()
            low_y  = rect.top() + (self._vis_high-c.low)  / self._vis_span * rect.height()
            open_y = rect.top() + (self._vis_high-c.open) / self._vis_span * rect.height()
            cls_y  = rect.top() + (self._vis_high-c.close)/ self._vis_span * rect.height()
            tc     = get_theme().chart
            color  = QColor(tc.candle_up) if c.close >= c.open else QColor(tc.candle_down)
            p.setPen(QPen(color, 1))
            p.drawLine(int(x + cw/2), int(high_y), int(x + cw/2), int(low_y))
            if cw > 2:
                p.fillRect(int(x), int(min(open_y, cls_y)),
                           int(cw), max(1, int(abs(cls_y - open_y))), color)

    def _draw_objects(self, p: QPainter, rect: QRectF) -> None:
        """Alle Objekte werden ausschließlich über wavebasis.draw_object() gerendert.
        ChartView ist nicht für Render-Logik zuständig – das liegt in wave_engine.py."""
        for obj in self.objects:
            if not obj.visible: continue
            try:
                self.wavebasis.draw_object(self, p, obj)
            except Exception as e:
                print(f"[DRAW_ERR] {obj.kind}: {e}", flush=True)
                # Cache invalidieren damit nächster paintEvent es erneut versucht
                self.cache._objects = None

    def _draw_subwaves_overlay(self, p: QPainter, rect: QRectF) -> None:
        pass  # Implementierung je nach Payload-Format

    # ------------------------------------------------------------------
    # Indikatoren
    # ------------------------------------------------------------------
    def toggle_indicator(self, name: str) -> None:
        self.indicator_manager.toggle_indicator(name)
        self.indicator_manager.calculate_all(self.candles)
        self._indicators_dirty = False  # soeben berechnet, paintEvent muss nicht nochmal
        self._invalidate_cache()
        status = "aktiviert" if self.indicator_manager.is_active(name) else "deaktiviert"
        self._emit_status(f"📊 {name} {status}")

    def get_indicator_data(self, name: str):
        return self.indicator_manager.get_indicator_data(name)

    def _draw_indicators(self, p: QPainter, rect: QRectF) -> None:
        if not self.candles: return
        # Problem 5: Nur neu berechnen wenn Kerzen sich geändert haben, nicht bei
        # jeder Mausbewegung / jedem paintEvent.
        if getattr(self, '_indicators_dirty', True):
            self.indicator_manager.calculate_all(self.candles)
            self._indicators_dirty = False

        def _get(n): return self.indicator_manager.get_indicator_data(n)

        rsi = _get("RSI")
        if rsi and getattr(rsi, 'values', None):
            self._draw_rsi(p, rect, rsi)
        for name in ("SMA20", "EMA20"):
            d = _get(name)
            if d and getattr(d, 'values', None):
                self._draw_line_indicator(p, rect, d)
        upper, mid, lower = _get("BB_Upper"), _get("BB_Middle"), _get("BB_Lower")
        if upper and mid and lower:
            self._draw_bollinger_bands(p, rect, upper, mid, lower)

    def _draw_rsi(self, p, rect, data) -> None:
        rsi_h = rect.height() * 0.2
        rsi_r = QRectF(rect.left(), rect.bottom()-rsi_h, rect.width(), rsi_h)
        p.fillRect(rsi_r, QColor(get_theme().chart.rsi_bg))
        p.setPen(QPen(QColor(200,60,60,120), 1, Qt.PenStyle.DashLine))
        for ratio in (0.3, 0.7):
            y = int(rsi_r.top() + rsi_r.height() * ratio)
            p.drawLine(int(rsi_r.left()), y, int(rsi_r.right()), y)
        path = QPainterPath()
        p.setPen(QPen(QColor(getattr(data,'color','#00BFFF')), 1))
        for i, (val, ts) in enumerate(zip(data.values, data.timestamps)):
            x = self._time_to_x(ts); y = rsi_r.top() + rsi_r.height()*(1-val/100)
            if i == 0: path.moveTo(x, y)
            else:       path.lineTo(x, y)
        p.drawPath(path)
        p.drawText(rsi_r.topLeft() + QPointF(4, 12), "RSI")

    def _draw_line_indicator(self, p, rect, data) -> None:
        path = QPainterPath()
        p.setPen(QPen(QColor(getattr(data,'color','#FFAA00')), 1))
        for i, (val, ts) in enumerate(zip(data.values, data.timestamps)):
            x = self._time_to_x(ts); y = self._price_to_y(val)
            if i == 0: path.moveTo(x, y)
            else:       path.lineTo(x, y)
        p.drawPath(path)

    def _draw_bollinger_bands(self, p, rect, upper, mid, lower) -> None:
        for d, style in ((upper, Qt.PenStyle.DashLine),
                         (mid,   Qt.PenStyle.SolidLine),
                         (lower, Qt.PenStyle.DashLine)):
            path = QPainterPath()
            p.setPen(QPen(QColor(getattr(d,'color','#808080')), 1, style))
            for i, (val, ts) in enumerate(zip(d.values, d.timestamps)):
                x = self._time_to_x(ts); y = self._price_to_y(val)
                if i == 0: path.moveTo(x, y)
                else:       path.lineTo(x, y)
            p.drawPath(path)

    # ------------------------------------------------------------------
    # Zoom
    # ------------------------------------------------------------------
    def _zoom_in(self) -> None:
        self.visible_count = max(10, int(self.visible_count * 0.85))
        self._update_view_state(); self.cache.invalidate_candles(); self.cache.invalidate_objects(); self.update()

    def _zoom_out(self) -> None:
        if not self.candles: return
        self.visible_count = min(len(self.candles), int(self.visible_count * 1.15))
        self._update_view_state(); self.cache.invalidate_candles(); self.cache.invalidate_objects(); self.update()

    def _toggle_zoom_mode(self) -> None:
        """Schaltet Rechteck-Zoom-Modus ein/aus (aufgerufen von Toolbar)."""
        self._zoom_mode = not self._zoom_mode
        if self._zoom_mode:
            self._emit_status("🔍 Zoom-Modus: AKTIVIERT – Bereich ziehen")
            self.setCursor(Qt.CursorShape.CrossCursor)
        else:
            self._emit_status("🔍 Zoom-Modus: DEAKTIVIERT")
            self._zoom_selection_start = None
            self._zoom_selection_rect  = None
            self.setCursor(Qt.CursorShape.ArrowCursor)
        self.update()

    def zoom_to_lower_timeframe_for_selected_candle(self) -> None:
        """Wechselt einen Timeframe nach unten (aufgerufen von Toolbar)."""
        try:
            idx = TIMEFRAME_SEQUENCE.index(self.timeframe)
            if idx > 0:
                new_tf = TIMEFRAME_SEQUENCE[idx-1]
                self._emit_status(f"🔍 Timeframe: {new_tf}")
                self.load_candles_for_range(new_tf, reason="tf down")
        except ValueError:
            pass

    def zoom_to_higher_timeframe_for_selected_candle(self) -> None:
        try:
            idx = TIMEFRAME_SEQUENCE.index(self.timeframe)
            if idx < len(TIMEFRAME_SEQUENCE)-1:
                new_tf = TIMEFRAME_SEQUENCE[idx+1]
                self._emit_status(f"🔍 Timeframe: {new_tf}")
                self.load_candles_for_range(new_tf, reason="tf up")
        except ValueError:
            pass

    def _zoom_to_selection(self) -> None:
        if not self._zoom_selection_rect or not self.candles: return
        start_t = self._x_to_time(self._zoom_selection_rect.left())
        end_t   = self._x_to_time(self._zoom_selection_rect.right())
        ts = self._candles_ts
        s  = bisect.bisect_left(ts, start_t)
        e  = bisect.bisect_right(ts, end_t)
        count = max(5, (e - s) + 10)
        self.visible_first_index = max(0, s - 5)
        self.visible_count = min(len(self.candles) - self.visible_first_index, count)
        self._update_view_state(); self.cache.invalidate_candles(); self.cache.invalidate_objects(); self.update()
        self._emit_status(f"🔍 Gezoomt: {self.visible_count} Kerzen sichtbar")

    def _draw_zoom_selection(self, p: QPainter, rect) -> None:
        if not self._zoom_selection_rect: return
        p.setPen(QPen(QColor(255,255,0,180), 2, Qt.PenStyle.DashLine))
        p.setBrush(QBrush(QColor(255,255,0,25)))
        p.drawRect(self._zoom_selection_rect)

    # ------------------------------------------------------------------
    # Pip-Messer
    # ------------------------------------------------------------------
    def _toggle_pip_messer(self) -> None:
        self._pip_messer_mode = not self._pip_messer_mode
        if self._pip_messer_mode:
            self._emit_status("📏 Pip Messer: AKTIVIERT!")
            self.setCursor(Qt.CursorShape.CrossCursor)
        else:
            self._emit_status("📏 Pip Messer: Deaktiviert")
            self._pip_start_pos = None
            self.setCursor(Qt.CursorShape.ArrowCursor)

    def _measure_pips(self, pos1: QPointF, pos2: QPointF) -> float:
        p1 = self._y_to_price(pos1.y()); p2 = self._y_to_price(pos2.y())
        pip = 0.01 if "JPY" in self.symbol else 0.0001
        return abs(p2-p1) / pip

    def _draw_pip_messer(self, p: QPainter, rect) -> None:
        if not self._pip_messer_mode or not self._pip_start_pos or not self._hover_pos: return
        p.setPen(QPen(QColor(255,255,0), 2))
        p.drawLine(self._pip_start_pos, self._hover_pos)
        pips  = self._measure_pips(self._pip_start_pos, self._hover_pos)
        label = f"{pips:.1f} pips"
        mid   = QPointF((self._pip_start_pos.x()+self._hover_pos.x())/2,
                        (self._pip_start_pos.y()+self._hover_pos.y())/2)
        p.setFont(QFont("Arial", 11, QFont.Weight.Bold))
        p.fillRect(int(mid.x())-30, int(mid.y())-14, 80, 20, QColor(0,0,0,180))
        p.setPen(QPen(QColor(255,255,0)))
        p.drawText(mid, label)

    # ------------------------------------------------------------------
    # Easter Eggs
    # ------------------------------------------------------------------
    def _activate_easter_egg(self) -> None:
        self._easter_egg_mode = not self._easter_egg_mode
        if self._easter_egg_mode:
            self._emit_status("🎮 Easter Egg Mode: AKTIVIERT! 🌈")
            if self.wavetools:
                self.wavetools.wave_color     = QColor(255,0,255,100)
                self.wavetools.wave_intensity = 2.0
                self.wavetools.wave_animation_enabled = True
            self._wave_repaint_timer.start()
        else:
            self._emit_status("🎮 Easter Egg Mode: Deaktiviert")
            if self.wavetools:
                self.wavetools.wave_color     = QColor(0,160,255,60)
                self.wavetools.wave_intensity = 0.7
        self.update()

    def _draw_easter_egg_effects(self, p: QPainter, rect) -> None:
        if not self._easter_egg_mode: return
        import random
        p.setPen(QPen(QColor(255,0,255,50), 2))
        for i in range(5):
            y = rect.top() + (i+1)*rect.height()/6
            p.drawLine(int(rect.left()), int(y), int(rect.right()), int(y))
        for _ in range(15):
            x = random.randint(int(rect.left()), int(rect.right()))
            y = random.randint(int(rect.top()),  int(rect.bottom()))
            s = random.randint(2, 7)
            p.fillRect(x, y, s, s, QColor(
                random.randint(100,255), random.randint(100,255),
                random.randint(100,255), random.randint(60,200)))

    # ------------------------------------------------------------------
    # Wave-Animation
    # ------------------------------------------------------------------
    def _on_wave_repaint_tick(self) -> None:
        if self.wavetools and self.wavetools.wave_animation_enabled:
            self.update()

    def toggle_wave_animation(self, enabled: bool) -> None:
        if self.wavetools:
            self.wavetools.wave_animation_enabled = enabled
            if enabled: self._wave_repaint_timer.start()
            else:       self._wave_repaint_timer.stop()
        self.update()

    def set_wave_intensity(self, v: float) -> None:
        if self.wavetools: self.wavetools.wave_intensity = v; self.update()

    def set_wave_speed(self, v: float) -> None:
        if self.wavetools: self.wavetools.wave_speed = v; self.update()

    def set_wave_color(self, c: QColor) -> None:
        if self.wavetools: self.wavetools.wave_color = c; self.update()

    # ------------------------------------------------------------------
    # Hilfsmethoden
    # ------------------------------------------------------------------
    def set_status_callback(self, cb) -> None:
        self._status_callback = cb

    def _select_candle(self, pos: QPointF) -> None:
        if not self.candles: return
        t = self._x_to_time(pos.x())
        self.selected_candle_index = min(
            range(len(self.candles)), key=lambda i: abs(self.candles[i].timestamp-t))
        self.update()

    def _show_properties_dialog(self, obj: DrawingObject) -> None:
        try:
            from ui.properties_dialog import PropertiesDialog
            dialog = PropertiesDialog(obj, self)
            if dialog.exec() == QDialog.DialogCode.Accepted:
                obj.width   = dialog.breite_spin.value()
                obj.visible = dialog.sichtbar_cb.isChecked()
                obj.locked  = dialog.locked_cb.isChecked()
                obj.extra['style'] = {
                    "Dashed": Qt.PenStyle.DashLine,
                    "Dotted": Qt.PenStyle.DotLine,
                }.get(dialog.stil_combo.currentText(), Qt.PenStyle.SolidLine)
                self._invalidate_bbox(obj)   # Punkte könnten sich geändert haben
                self.cache.invalidate_objects()
                self.update()
        except ImportError:
            self._emit_status("PropertiesDialog nicht gefunden")

    # ------------------------------------------------------------------
    # Live-Data
    # ------------------------------------------------------------------
    def start_live_data(self, interval_ms: int = 5000) -> None:
        self._live_timer.setInterval(interval_ms)
        self._live_timer.start()
        self._live_enabled = True
        self._emit_status(f"📡 Live-Data gestartet ({interval_ms}ms)")

    def stop_live_data(self) -> None:
        self._live_timer.stop()
        self._live_enabled = False
        self._emit_status("📡 Live-Data gestoppt")

    def _on_live_data_tick(self) -> None:
        """
        Wird vom Live-Timer aufgerufen.
        Holt die letzte Kerze vom Provider und aktualisiert candles[-1] oder
        hängt eine neue Kerze an, wenn der Zeitslot gewechselt hat.
        """
        if not self._market_data_provider or not self.candles:
            return
        try:
            # Provider muss get_last_candle(symbol, timeframe) -> Candle | None liefern
            if not hasattr(self._market_data_provider, 'get_last_candle'):
                return
            latest = self._market_data_provider.get_last_candle(self.symbol, self.timeframe)
            if not latest:
                return
            last = self.candles[-1]
            if latest.timestamp == last.timestamp:
                # Gleicher Zeitslot: letzte Kerze aktuell halten
                last.high  = max(last.high,  latest.high)
                last.low   = min(last.low,   latest.low)
                last.close = latest.close
            elif latest.timestamp > last.timestamp:
                # Neuer Zeitslot: Kerze anhängen, älteste ggf. abschneiden
                self.candles.append(latest)
                self._candles_ts.append(latest.timestamp)
                max_candles = 5000
                if len(self.candles) > max_candles:
                    excess = len(self.candles) - max_candles
                    self.candles      = self.candles[excess:]
                    self._candles_ts  = self._candles_ts[excess:]
                    if self.visible_first_index >= excess:
                        self.visible_first_index -= excess
            else:
                return  # Ältere Kerze – ignorieren
            self._update_view_state()
            self._indicators_dirty = True
            self.cache.invalidate_candles()
            self.cache.invalidate_objects()
            self.update()

            # Candle-Cache mit aktuellem Close aktualisieren
            if self._candle_cache:
                last = self.candles[-1]
                self._candle_cache.update_live(
                    self.symbol, last.close, last.close)
        except Exception as e:
            self._emit_status(f"[live] tick error: {e}")

    # ------------------------------------------------------------------
    # Serialisierung
    # ------------------------------------------------------------------
    def to_dict(self) -> dict:
        return {
            "symbol": self.symbol, "timeframe": self.timeframe,
            "visible_first_index": self.visible_first_index,
            "visible_count": self.visible_count,
            "candles": [{"timestamp": c.timestamp, "open": c.open,
                          "high": c.high, "low": c.low, "close": c.close}
                         for c in self.candles],
            "objects": [self._serialize_obj(o) for o in self.objects],
            "timestamp": time.time(),
        }

    def from_dict(self, data: dict) -> None:
        if not isinstance(data, dict): return
        self.symbol    = data.get("symbol", "EURUSD")
        self.timeframe = data.get("timeframe", "H1")
        self.visible_first_index = data.get("visible_first_index", 0)
        self.visible_count       = data.get("visible_count", 200)
        self.candles = []; self._candles_ts = []
        for cd in data.get("candles", []):
            if isinstance(cd, dict):
                c = Candle(cd["timestamp"], cd["open"], cd["high"], cd["low"], cd["close"])
                self.candles.append(c); self._candles_ts.append(c.timestamp)
        self.objects = []
        for od in data.get("objects", []):
            if isinstance(od, dict):
                self.objects.append(DrawingObject(
                    id=od.get("id", str(uuid.uuid4())), kind=od.get("kind","line"),
                    points=od.get("points",[]), color=od.get("color","#FFFFFF"),
                    width=od.get("width",1.0), alpha=od.get("alpha",255),
                    visible=od.get("visible",True), locked=od.get("locked",False),
                    extra=od.get("extra",{})))
        self._update_view_state()
        self._rebuild_object_index()  # Index nach Laden neu aufbauen
        self.update()

    # Overlay
    def set_next_subwaves_overlay(self, payload) -> None:
        self._next_subwaves_overlay = payload; self.update()
    def clear_next_subwaves_overlay(self) -> None:
        self._next_subwaves_overlay = None; self.update()
    def lock_next_subwaves_overlay(self) -> None:
        self._next_subwaves_locked = True; self._emit_status("🔒 Subwaves locked")
    def unlock_next_subwaves_overlay(self) -> None:
        self._next_subwaves_locked = False; self._emit_status("🔓 Subwaves unlocked")

    # Export
    def export_chart_as_image(self, path: str, fmt: str = "PNG") -> bool:
        try:
            ok = self.grab().save(path, fmt)
            if ok: self._emit_status(f"✅ Gespeichert: {path}")
            return ok
        except Exception as e:
            self._emit_status(f"❌ Export fehlgeschlagen: {e}"); return False

    def export_project_data(self, path: str) -> bool:
        try:
            with open(path, "w", encoding="utf-8") as f:
                json.dump({"version":1,"charts":[self.to_dict()]}, f, indent=2)
            self._emit_status(f"✅ Projekt gespeichert: {path}"); return True
        except Exception as e:
            self._emit_status(f"❌ Export fehlgeschlagen: {e}"); return False

    def export_candles_as_csv(self, path: str) -> bool:
        try:
            with open(path, "w", encoding="utf-8") as f:
                f.write("timestamp,open,high,low,close\n")
                for c in self.candles:
                    f.write(f"{c.timestamp},{c.open},{c.high},{c.low},{c.close}\n")
            self._emit_status(f"✅ CSV gespeichert: {path}"); return True
        except Exception as e:
            self._emit_status(f"❌ CSV-Export fehlgeschlagen: {e}"); return False

    def import_project_data(self, path: str) -> bool:
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            charts = data.get("charts", [data])
            if charts: self.from_dict(charts[0])
            self._emit_status(f"✅ Projekt geladen: {path}"); return True
        except Exception as e:
            self._emit_status(f"❌ Import fehlgeschlagen: {e}"); return False
