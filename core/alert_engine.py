"""
core/alert_engine.py — Alert-Engine für WaveBasis Pro

DESIGN-REGEL:
  ✓  Kein PyQt, kein UI, reine Logik
  ✓  Empfängt Preis-Updates via check_price()
  ✓  Emittiert ausgelöste Alerts via Callback
  ✗  Keine DrawingObject-Kenntnis
  ✗  Keine Netzwerk-Verbindungen

Aufgerufen von MainWindow._on_live_quote() bei jedem Tick.

Alert-Typen:
  "above"   – Preis steigt über Level
  "below"   – Preis fällt unter Level
  "cross"   – Preis kreuzt Level in beide Richtungen

Alert-Status:
  "active"    – wartet auf Auslösung
  "triggered" – bereits ausgelöst (einmalig)
  "snoozed"   – pausiert bis snooze_until
  "disabled"  – dauerhaft deaktiviert
"""

from dataclasses import dataclass, field
from typing import List, Optional, Callable, Dict, Any
from datetime import datetime
import logging
import uuid

_log = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Datenklasse
# ---------------------------------------------------------------------------

@dataclass
class Alert:
    """Ein einzelner Preis-Alert."""
    id:          str
    symbol:      str   # z.B. "EURUSD"
    price:       float # Zielpreis
    direction:   str   # "above" | "below" | "cross"
    label:       str   # Freitext, z.B. "Widerstand EURUSD"
    status:      str   = "active"   # "active" | "triggered" | "snoozed" | "disabled"
    repeat:      bool  = False      # True = nach Auslösung wieder aktiv
    created_at:  str   = field(default_factory=lambda: datetime.now().isoformat())
    triggered_at: Optional[str] = None
    snooze_until: Optional[str] = None
    _last_price:  Optional[float] = field(default=None, repr=False, compare=False)

    def to_dict(self) -> dict:
        return {
            "id":          self.id,
            "symbol":      self.symbol,
            "price":       self.price,
            "direction":   self.direction,
            "label":       self.label,
            "status":      self.status,
            "repeat":      self.repeat,
            "created_at":  self.created_at,
            "triggered_at": self.triggered_at,
        }

    @staticmethod
    def from_dict(d: dict) -> "Alert":
        return Alert(
            id=d.get("id", str(uuid.uuid4())),
            symbol=d.get("symbol", ""),
            price=float(d.get("price", 0.0)),
            direction=d.get("direction", "cross"),
            label=d.get("label", ""),
            status=d.get("status", "active"),
            repeat=d.get("repeat", False),
            created_at=d.get("created_at", datetime.now().isoformat()),
            triggered_at=d.get("triggered_at"),
        )


# ---------------------------------------------------------------------------
# Engine
# ---------------------------------------------------------------------------

class AlertEngine:
    """
    Verwaltet alle Alerts und prüft bei jedem Preis-Tick ob einer ausgelöst wird.

    Nutzung::

        engine = AlertEngine()
        engine.on_triggered = lambda alert, price: print(f"Alert! {alert.label}")

        # Alert hinzufügen
        engine.add_alert(Alert(
            id=str(uuid.uuid4()),
            symbol="EURUSD",
            price=1.0850,
            direction="above",
            label="Widerstand",
        ))

        # Bei jedem Live-Tick aufrufen
        engine.check_price("EURUSD", 1.0851)
    """

    def __init__(self):
        self.alerts: List[Alert] = []
        self.on_triggered: Optional[Callable[[Alert, float], None]] = None

    # ------------------------------------------------------------------
    # Alert-Verwaltung
    # ------------------------------------------------------------------
    def add_alert(self, alert: Alert) -> None:
        self.alerts.append(alert)

    def remove_alert(self, alert_id: str) -> None:
        self.alerts = [a for a in self.alerts if a.id != alert_id]

    def get_alerts(self, symbol: str = None) -> List[Alert]:
        if symbol:
            return [a for a in self.alerts if a.symbol.upper() == symbol.upper()]
        return list(self.alerts)

    def get_active_alerts(self) -> List[Alert]:
        return [a for a in self.alerts if a.status == "active"]

    def disable_alert(self, alert_id: str) -> None:
        for a in self.alerts:
            if a.id == alert_id:
                a.status = "disabled"

    def snooze_alert(self, alert_id: str, until: datetime) -> None:
        for a in self.alerts:
            if a.id == alert_id:
                a.status = "snoozed"
                a.snooze_until = until.isoformat()

    def clear_triggered(self) -> None:
        self.alerts = [a for a in self.alerts if a.status != "triggered"]

    # ------------------------------------------------------------------
    # Preis-Check (wird bei jedem Tick aufgerufen)
    # ------------------------------------------------------------------
    def check_price(self, symbol: str, price: float) -> List[Alert]:
        """
        Prüft alle aktiven Alerts für dieses Symbol.
        Gibt Liste der ausgelösten Alerts zurück.
        Ruft self.on_triggered() für jeden aus.
        """
        now = datetime.now()
        triggered = []

        for alert in self.alerts:
            if alert.symbol.upper() != symbol.upper():
                continue
            if alert.status != "active":
                # Snooze prüfen
                if alert.status == "snoozed" and alert.snooze_until:
                    try:
                        if now >= datetime.fromisoformat(alert.snooze_until):
                            alert.status = "active"
                        else:
                            continue
                    except Exception:
                        alert.status = "active"
                else:
                    continue

            fired = False
            last  = alert._last_price

            if alert.direction == "above":
                # Auslösen wenn Preis erstmals über Level steigt
                if last is not None and last <= alert.price < price:
                    fired = True
                elif last is None and price >= alert.price:
                    fired = True

            elif alert.direction == "below":
                # Auslösen wenn Preis erstmals unter Level fällt
                if last is not None and last >= alert.price > price:
                    fired = True
                elif last is None and price <= alert.price:
                    fired = True

            elif alert.direction == "cross":
                # Auslösen bei Kreuzung in beide Richtungen
                if last is not None:
                    if (last <= alert.price < price) or (last >= alert.price > price):
                        fired = True

            alert._last_price = price

            if fired:
                alert.triggered_at = now.isoformat()
                if not alert.repeat:
                    alert.status = "triggered"
                triggered.append(alert)
                if self.on_triggered:
                    self.on_triggered(alert, price)

        return triggered

    # ------------------------------------------------------------------
    # Serialisierung
    # ------------------------------------------------------------------
    def to_list(self) -> list:
        return [a.to_dict() for a in self.alerts]

    def from_list(self, data: list) -> None:
        self.alerts = [Alert.from_dict(d) for d in data]


# ---------------------------------------------------------------------------
# LineAlertRegistry — Geometrische Linien-Alerts auf DrawingObjects
# ---------------------------------------------------------------------------

class LineAlertRegistry:
    """
    Verwaltet Alerts auf DrawingObject-Linien (line, channel, hline, ew_*).

    Ein "Linien-Alert" wird ausgelöst, wenn der aktuelle Preis die
    geometrische Linie des Objekts am aktuellen Zeitpunkt kreuzt.

    Zuständig für:
      - Registrieren / Deregistrieren von Objekt-IDs als Alert-Kandidaten
      - Geometrische Preisberechnung (lineare Interpolation)
      - Crossover-Detektion (letzter Preis vs. aktueller Preis)
      - Callback on_line_triggered(obj_id, line_price, current_price)

    Nicht zuständig für:
      - UI
      - DrawingObject-Zugriff (bekommt Objekte via check_objects() übergeben)
    """

    def __init__(self) -> None:
        # obj_id → letzter bekannter Preis für Crossover-Detektion
        self._last_prices: Dict[str, Optional[float]] = {}
        # Callback: wird aufgerufen wenn eine Linie gekreuzt wird
        self.on_line_triggered: Optional[Callable[[str, float, float], None]] = None

    # ------------------------------------------------------------------
    # Verwaltung
    # ------------------------------------------------------------------

    def register(self, obj_id: str) -> None:
        """Objekt für Linien-Alert registrieren."""
        if obj_id not in self._last_prices:
            self._last_prices[obj_id] = None
            _log.debug("LineAlert registriert: %s", obj_id)

    def unregister(self, obj_id: str) -> None:
        """Objekt-Alert entfernen."""
        self._last_prices.pop(obj_id, None)
        _log.debug("LineAlert entfernt: %s", obj_id)

    def is_registered(self, obj_id: str) -> bool:
        return obj_id in self._last_prices

    def registered_ids(self) -> List[str]:
        return list(self._last_prices.keys())

    def clear(self) -> None:
        self._last_prices.clear()

    # ------------------------------------------------------------------
    # Geometrie
    # ------------------------------------------------------------------

    @staticmethod
    def line_price_at_t(obj: Any, t_now: float) -> Optional[float]:
        """
        Berechnet den interpolierten Preis der Linie am Zeitpunkt t_now.

        Unterstützte Objekttypen:
          - hline: horizontale Linie → konstanter Preis
          - line / draw_trendline / channel: lineare Interpolation
          - ew_*: lineare Interpolation über alle Punkte (Gesamt-Span)

        Gibt None zurück wenn die Berechnung nicht möglich ist.
        """
        if not obj.points:
            return None

        kind = obj.kind

        # Horizontale Linie: immer der erste Preis
        if kind == "hline":
            return float(obj.points[0][1])

        if len(obj.points) < 2:
            return float(obj.points[0][1])

        # Für EW-Wellen: Span vom ersten bis zum letzten Punkt
        if kind.startswith("ew_"):
            t0, p0 = obj.points[0]
            t1, p1 = obj.points[-1]
        else:
            t0, p0 = obj.points[0]
            t1, p1 = obj.points[1]

        dt = t1 - t0
        if dt == 0:
            return float(p0)

        # Lineare Interpolation / Extrapolation
        slope = (p1 - p0) / dt
        price = p0 + slope * (t_now - t0)
        return float(price)

    # ------------------------------------------------------------------
    # Preis-Check (wird bei jedem Tick aufgerufen)
    # ------------------------------------------------------------------

    def check_objects(self, objects: List[Any], current_price: float,
                      current_t: float) -> List[str]:
        """
        Prüft alle registrierten Objekte auf Linien-Kreuzung.

        Parameters
        ----------
        objects       : alle DrawingObjects des Charts
        current_price : aktueller Close-Preis
        current_t     : aktueller Zeitstempel (Unix-Sekunden)

        Returns
        -------
        Liste der obj_ids die in diesem Tick ausgelöst wurden.
        """
        if not self._last_prices:
            return []

        # Schneller Lookup: id → obj
        obj_map = {o.id: o for o in objects}
        triggered = []

        for obj_id, last_price in list(self._last_prices.items()):
            obj = obj_map.get(obj_id)
            if obj is None or not obj.visible:
                # Objekt gelöscht oder unsichtbar → Eintrag entfernen
                self._last_prices.pop(obj_id, None)
                continue

            line_p = self.line_price_at_t(obj, current_t)
            if line_p is None:
                continue

            # Crossover-Detektion
            if last_price is not None:
                crossed = (
                    (last_price <= line_p < current_price) or  # Aufwärts-Kreuzung
                    (last_price >= line_p > current_price)     # Abwärts-Kreuzung
                )
                if crossed:
                    triggered.append(obj_id)
                    _log.info(
                        "LineAlert ausgelöst: obj=%s  linie=%.5f  preis=%.5f",
                        obj_id, line_p, current_price,
                    )
                    if self.on_line_triggered:
                        self.on_line_triggered(obj_id, line_p, current_price)

            # Letzten Preis immer aktualisieren (nicht nur bei Kreuzung),
            # damit beim nächsten Tick der korrekte Referenzwert vorliegt.
            self._last_prices[obj_id] = current_price

        return triggered

    # ------------------------------------------------------------------
    # Serialisierung (für Autosave)
    # ------------------------------------------------------------------

    def to_list(self) -> List[str]:
        return list(self._last_prices.keys())

    def from_list(self, ids: List[str]) -> None:
        for obj_id in ids:
            self._last_prices[obj_id] = None


# ---------------------------------------------------------------------------
# Singleton
# ---------------------------------------------------------------------------
_engine_instance: Optional[AlertEngine] = None
_line_registry_instance: Optional[LineAlertRegistry] = None


def get_alert_engine() -> AlertEngine:
    global _engine_instance
    if _engine_instance is None:
        _engine_instance = AlertEngine()
    return _engine_instance


def get_line_alert_registry() -> LineAlertRegistry:
    global _line_registry_instance
    if _line_registry_instance is None:
        _line_registry_instance = LineAlertRegistry()
    return _line_registry_instance
