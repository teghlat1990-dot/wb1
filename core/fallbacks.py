"""
core/fallbacks.py
-----------------
Stub-Implementierungen für alle optionalen Module.
Werden geladen wenn die echten Module noch nicht existieren.
Erlaubt einen Kaltstart der App ohne vollständige Implementierung.
"""

from __future__ import annotations
from dataclasses import dataclass, field
from typing import Any, Optional, List, Tuple
from enum import Enum, auto

from PyQt6.QtGui import QColor

# Re-Export von stabilen Utils — diese sind immer verfügbar
from utils.color import mk_color                           # noqa: F401
from utils.geometry import clamp, point_segment_distance_squared  # noqa: F401
from utils.cache import PixmapCache                        # noqa: F401


# ---------------------------------------------------------------------------
# Enum: InteractionState
# ---------------------------------------------------------------------------
class InteractionState(Enum):
    IDLE     = auto()
    DRAGGING = auto()
    PANNING  = auto()
    DRAWING  = auto()


# ---------------------------------------------------------------------------
# Datenklassen
# ---------------------------------------------------------------------------
@dataclass
class Candle:
    timestamp: float
    open:      float
    high:      float
    low:       float
    close:     float
    volume:    float = 0.0


@dataclass
class EditHandle:
    obj_id:      str
    role:        str
    point_index: Optional[int] = None


@dataclass
class DrawingObject:
    id:      str
    kind:    str
    points:  List[Tuple[float, float]] = field(default_factory=list)
    color:   str   = "#00aaff"
    width:   float = 1.5
    alpha:   int   = 255
    visible: bool  = True
    locked:  bool  = False
    extra:   dict  = field(default_factory=dict)

    # Spatial-Index-Felder
    bbox_model: Tuple[float, float, float, float] = field(
        default=(0.0, 0.0, 0.0, 0.0), repr=False)
    bbox_dirty: bool = field(default=True, repr=False)


# ---------------------------------------------------------------------------
# Wave Engine / Tools (Stubs)
# ---------------------------------------------------------------------------
class WaveBasis:
    """Stub – Wave-Engine noch nicht implementiert."""
    pass


class WaveTools:
    """Stub – Wave-Tools noch nicht implementiert."""
    def __init__(self, chart=None) -> None:
        self.wave_animation_enabled: bool  = False
        self.wave_intensity:         float = 0.5
        self.wave_speed:             float = 1.0
        self.wave_color:             Any   = None
        self.glow_enabled:           bool  = False

    def draw_wave_background(self, painter: Any, rect: Any) -> None:
        pass

    def draw_wave_overlays(self, painter: Any, chart: Any) -> None:
        pass


# ---------------------------------------------------------------------------
# Validation (Stubs)
# ---------------------------------------------------------------------------
@dataclass
class ValidationViolation:
    rule_id:     str
    message:     str
    severity:    str  = "warning"   # "error" | "warning"
    wave_index:  Optional[int] = None


@dataclass
class ValidationResult:
    is_valid:   bool                        = True
    kind:       str                         = ""      # kompatibel mit wave_validator.py
    violations: List[ValidationViolation]  = field(default_factory=list)
    suggestions: List[str]                 = field(default_factory=list)

    def summary(self) -> str:
        if self.is_valid:
            return f"✅ {self.kind}: Regelkonform" if self.kind else "✅ Regelkonform"
        n_err  = sum(1 for v in self.violations if v.severity == "error")
        n_warn = sum(1 for v in self.violations if v.severity == "warning")
        parts  = []
        if n_err:
            parts.append(f"{n_err} Fehler")
        if n_warn:
            parts.append(f"{n_warn} Warnungen")
        prefix = f"{self.kind}: " if self.kind else ""
        return prefix + ("❌ " + ", ".join(parts) if parts else "")


class _NullValidator:
    def validate(self, kind: str, points: list) -> ValidationResult:
        return ValidationResult(is_valid=True)


def get_validator() -> _NullValidator:
    return _NullValidator()


# ---------------------------------------------------------------------------
# Fibo Projection (Stubs)
# ---------------------------------------------------------------------------
@dataclass
class ProjectionResult:
    levels: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {"levels": self.levels}


class _NullProjector:
    def project(self, kind: str, points: list) -> Optional[ProjectionResult]:
        return None


def get_projector() -> _NullProjector:
    return _NullProjector()


# ---------------------------------------------------------------------------
# Candle Cache (Stub)
# ---------------------------------------------------------------------------
@dataclass
class CachedCandle:
    timestamp: float
    open:      float
    high:      float
    low:       float
    close:     float
    volume:    float = 0.0


class _NullCandleCache:
    def get(self, symbol: str, tf: str, t_start: float, t_end: float):
        return None

    def put(self, symbol: str, tf: str, raw: list, t_start: float, t_end: float) -> None:
        pass

    def update_live(self, symbol: str, bid: float, ask: float) -> None:
        pass


def get_candle_cache() -> _NullCandleCache:
    return _NullCandleCache()


# ---------------------------------------------------------------------------
# Wave Degree
# ---------------------------------------------------------------------------
DEFAULT_DEGREE_ID: str = "intermediate"


# ---------------------------------------------------------------------------
# Theme (Stub)
# ---------------------------------------------------------------------------
class _NullThemeChart:
    """Subattribut .chart — wird von ChartRenderer als get_theme().chart.X verwendet."""
    background  = "#1a1a2e"
    grid        = "#2a2a3e"
    candle_up   = "#26a69a"
    candle_down = "#ef5350"
    candle_doji = "#888888"
    axis_text   = "#aaaaaa"
    crosshair   = "#ffffff"
    bid_line    = "#26a69a"
    ask_line    = "#ef5350"
    selection   = "#ffaa00"
    handle      = "#ffaa00"
    foreground  = "#e0e0e0"

    def get(self, key: str, fallback: Any = None) -> Any:
        return getattr(self, key, fallback)


class _NullTheme:
    """Minimal-Theme mit Dark-Mode-Defaults."""
    background      = QColor("#1a1a2e")
    foreground      = QColor("#e0e0e0")
    grid            = QColor("#2a2a3e")
    candle_bull     = QColor("#26a69a")
    candle_bear     = QColor("#ef5350")
    candle_doji     = QColor("#888888")
    axis_text       = QColor("#aaaaaa")
    crosshair       = QColor("#ffffff")
    bid_line        = QColor("#26a69a")
    ask_line        = QColor("#ef5350")
    selection       = QColor("#ffaa00")
    handle          = QColor("#ffaa00")

    # Subattribut für ChartRenderer: get_theme().chart.background
    chart = _NullThemeChart()

    def get(self, key: str, fallback: Any = None) -> Any:
        return getattr(self, key, fallback)


_THEME_INSTANCE = _NullTheme()


def get_theme() -> _NullTheme:
    return _THEME_INSTANCE


# ---------------------------------------------------------------------------
# Indicators (Stubs)
# ---------------------------------------------------------------------------
class _BaseIndicator:
    name:    str  = "base"
    active:  bool = False

    def calculate(self, candles: list) -> dict:
        return {}


class RSIIndicator(_BaseIndicator):
    name = "RSI"

    def __init__(self, period: int = 14) -> None:
        self.period = period


class VolumeIndicator(_BaseIndicator):
    name = "Volume"


class MovingAverageIndicator(_BaseIndicator):
    def __init__(self, period: int = 20, ma_type: str = "SMA") -> None:
        self.period  = period
        self.ma_type = ma_type
        self.name    = f"{ma_type}{period}"


class BollingerBandsIndicator(_BaseIndicator):
    name = "BB"

    def __init__(self, period: int = 20, std_dev: float = 2.0) -> None:
        self.period  = period
        self.std_dev = std_dev


class IndicatorManager:
    def __init__(self) -> None:
        self._indicators: dict[str, _BaseIndicator] = {}
        self._active_names: list[str] = []

    def add_indicator(self, name: str, indicator: _BaseIndicator) -> None:
        indicator.name = name
        self._indicators[name] = indicator

    def toggle_indicator(self, name: str) -> None:
        if name in self._active_names:
            self._active_names.remove(name)
        else:
            self._active_names.append(name)

    def is_active(self, name: str) -> bool:
        return name in self._active_names

    def active_indicators(self) -> list:
        """Gibt alle aktiven Indikator-Objekte zurück."""
        return [self._indicators[n] for n in self._active_names
                if n in self._indicators]

    def calculate_all(self, candles: list) -> None:
        for name in self._active_names:
            ind = self._indicators.get(name)
            if ind:
                try:
                    ind.calculate(candles)
                except Exception:
                    pass

    def get_indicator_data(self, name: str) -> dict:
        ind = self._indicators.get(name)
        if ind and name in self._active_names:
            return getattr(ind, "_data", {})
        return {}
