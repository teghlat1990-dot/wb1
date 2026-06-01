"""
core/fibo_projection.py — Fibonacci-Projektions-Engine für WaveBasis Pro

DESIGN-REGEL:
  ✓  Nur reine Modell-Daten (Zeit/Preis-Punkte) als Ein- und Ausgabe
  ✓  Kein PyQt, kein Zeichnen, keine UI-Logik
  ✓  Vollständig optional – ChartView ruft es nach Validierung auf
  ✗  Keine DrawingObject-Mutation
  ✗  Keine Screen-Koordinaten

Aufgerufen von ChartView._apply_validation_result() nach jeder EW-Objekt-Änderung.
Ergebnis landet in obj.extra['fibo_projections'] – wird NICHT serialisiert.

Was berechnet wird:
  - Impulswelle (ew_impulse): Ziele für Welle 3, Welle 4, Welle 5
  - ABC-Korrektur (ew_abc):   Ziele für Welle C
  - WXY (ew_wxy):             Ziele für Welle Y
  - Diagonal (ew_ld/ew_ed):   Ziele für Welle 5

Jede Projektion ist eine Liste von:
  ProjectionLevel(label, price, ratio, kind)
  kind: "target" | "support" | "resistance"
"""

from dataclasses import dataclass, field
from typing import List, Tuple, Optional, Dict


# ---------------------------------------------------------------------------
# Datenklassen
# ---------------------------------------------------------------------------

@dataclass
class ProjectionLevel:
    """Ein einzelnes Fibonacci-Projektionsziel."""
    label:      str    # z.B. "161.8% von Welle 1"
    price:      float  # absoluter Preis-Wert
    ratio:      float  # Fibonacci-Verhältnis (z.B. 1.618)
    kind:       str    # "target" | "support" | "resistance"
    wave_label: str    # welche Welle dieses Ziel betrifft, z.B. "Welle 5"
    is_key:     bool = False  # True = besonders wichtiges Level


@dataclass
class ProjectionResult:
    """Gesamtergebnis aller Projektionen für ein Objekt."""
    kind:        str
    levels:      List[ProjectionLevel] = field(default_factory=list)
    description: str = ""

    def to_dict(self) -> dict:
        """Für obj.extra['fibo_projections'] – serialisierbar."""
        return {
            "kind": self.kind,
            "description": self.description,
            "levels": [
                {
                    "label":      lv.label,
                    "price":      lv.price,
                    "ratio":      lv.ratio,
                    "kind":       lv.kind,
                    "wave_label": lv.wave_label,
                    "is_key":     lv.is_key,
                }
                for lv in self.levels
            ],
        }


# ---------------------------------------------------------------------------
# Projektions-Engine
# ---------------------------------------------------------------------------

class FiboProjection:
    """
    Berechnet Fibonacci-Projektionsziele für Elliott-Wellen-Objekte.

    Unterstützte Typen:
        ew_impulse  – Ziele für Wellen 3, 4, 5
        ew_abc      – Ziele für Welle C
        ew_wxy      – Ziele für Welle Y
        ew_ld       – Ziele für Welle 5 (Leading Diagonal)
        ew_ed       – Ziele für Welle 5 (Ending Diagonal)

    Alle anderen Typen werden ignoriert (leeres Ergebnis).
    """

    # Standard Fibonacci-Ratios
    EXTENSION_RATIOS  = [0.618, 1.0, 1.272, 1.382, 1.618, 2.0, 2.618]
    RETRACEMENT_RATIOS = [0.236, 0.382, 0.5, 0.618, 0.786]

    def project(self, kind: str,
                points: List[Tuple[float, float]]) -> Optional[ProjectionResult]:
        """
        Haupteintrittspunkt.

        Args:
            kind:   obj.kind
            points: obj.points [(time, price), ...]

        Returns:
            ProjectionResult oder None wenn nicht genug Punkte.
        """
        if not kind.startswith("ew_"):
            return None

        dispatcher = {
            "ew_impulse": self._project_impulse,
            "ew_abc":     self._project_abc,
            "ew_wxy":     self._project_wxy,
            "ew_ld":      self._project_diagonal,
            "ew_ed":      self._project_diagonal,
        }
        fn = dispatcher.get(kind)
        if fn is None:
            return None
        return fn(kind, points)

    # ------------------------------------------------------------------
    # Impulswelle (0-1-2-3-4-5)
    # ------------------------------------------------------------------
    def _project_impulse(self, kind: str,
                          pts: List[Tuple[float, float]]) -> Optional[ProjectionResult]:
        levels: List[ProjectionLevel] = []

        p0 = pts[0]
        len1 = abs(pts[1][1] - pts[0][1]) if len(pts) >= 2 else None
        dir1 = 1 if (len(pts) >= 2 and pts[1][1] > pts[0][1]) else -1

        # --- Welle 3 Ziele (aus Welle 1) ---
        if len(pts) >= 2 and len1 is not None and len1 > 0:
            base_price = pts[1][1]  # Ende Welle 2 = Ende Welle 1 (wenn 2 Punkte)
            if len(pts) >= 3:
                base_price = pts[2][1]  # Ende Welle 2 (korrekter Ausgangspunkt)

            key_ratios = {1.618, 2.618}
            for ratio in [1.0, 1.272, 1.618, 2.0, 2.618]:
                target = base_price + dir1 * len1 * ratio
                pct_str = f"{ratio*100:.1f}".rstrip("0").rstrip(".")
                levels.append(ProjectionLevel(
                    label=f"{pct_str}% von Welle 1",
                    price=round(target, 5),
                    ratio=ratio,
                    kind="target",
                    wave_label="Welle 3",
                    is_key=(ratio in key_ratios),
                ))

        # --- Welle 4 Retracement (aus Welle 3) ---
        if len(pts) >= 4:
            len3 = abs(pts[3][1] - pts[2][1])
            if len3 > 0:
                base_price = pts[3][1]  # Hoch/Tief Welle 3
                key_ratios = {0.382, 0.5}
                for ratio in self.RETRACEMENT_RATIOS:
                    # Welle 4 läuft gegen Welle 3
                    target = base_price - dir1 * len3 * ratio
                    pct_str = f"{ratio*100:.1f}".rstrip('0').rstrip('.')
                    levels.append(ProjectionLevel(
                        label=f"{pct_str}% Retracement Welle 3",
                        price=round(target, 5),
                        ratio=ratio,
                        kind="support" if dir1 == 1 else "resistance",
                        wave_label="Welle 4",
                        is_key=(ratio in key_ratios),
                    ))

        # --- Welle 5 Ziele ---
        if len(pts) >= 5:
            len1_val = abs(pts[1][1] - pts[0][1])
            len3_val = abs(pts[3][1] - pts[2][1]) if len(pts) >= 4 else len1_val
            base_price = pts[4][1]  # Ende Welle 4

            # Welle 5 = 100% von Welle 1 (klassisch)
            # Welle 5 = 61.8% von Welle 1 (kurze 5)
            # Welle 5 = Welle 1 (equality)
            key_ratios = {0.618, 1.0}
            for ratio in [0.618, 1.0, 1.272, 1.618]:
                target = base_price + dir1 * len1_val * ratio
                pct_str = f"{ratio*100:.1f}".rstrip('0').rstrip('.')
                levels.append(ProjectionLevel(
                    label=f"{pct_str}% von Welle 1",
                    price=round(target, 5),
                    ratio=ratio,
                    kind="target",
                    wave_label="Welle 5",
                    is_key=(ratio in key_ratios),
                ))

        if not levels:
            return None

        desc = self._build_description(pts, "Impulswelle")
        return ProjectionResult(kind=kind, levels=levels, description=desc)

    # ------------------------------------------------------------------
    # ABC-Korrektur (0-A-B-C)
    # ------------------------------------------------------------------
    def _project_abc(self, kind: str,
                      pts: List[Tuple[float, float]]) -> Optional[ProjectionResult]:
        if len(pts) < 2:
            return None

        levels: List[ProjectionLevel] = []
        p0 = pts[0]
        pA = pts[1]
        lenA = abs(pA[1] - p0[1])
        if lenA < 1e-10:
            return None

        dir_A = 1 if pA[1] > p0[1] else -1

        # Ausgangspunkt für C = Ende B
        base_price = pts[2][1] if len(pts) >= 3 else pA[1]

        # C-Ziele relativ zu Welle A
        key_ratios = {1.0, 1.618}
        for ratio in [0.618, 1.0, 1.272, 1.618, 2.0]:
            # C läuft in Richtung A (entgegen B) vom B-Endpunkt aus
            target = base_price - dir_A * lenA * ratio
            pct_str = f"{ratio*100:.1f}".rstrip('0').rstrip('.')
            levels.append(ProjectionLevel(
                label=f"{pct_str}% von Welle A",
                price=round(target, 5),
                ratio=ratio,
                kind="target",
                wave_label="Welle C",
                is_key=(ratio in key_ratios),
            ))

        desc = self._build_description(pts, "ABC-Korrektur")
        return ProjectionResult(kind=kind, levels=levels, description=desc)

    # ------------------------------------------------------------------
    # WXY-Korrektur (0-W-X-Y)
    # ------------------------------------------------------------------
    def _project_wxy(self, kind: str,
                      pts: List[Tuple[float, float]]) -> Optional[ProjectionResult]:
        if len(pts) < 2:
            return None

        levels: List[ProjectionLevel] = []
        lenW = abs(pts[1][1] - pts[0][1])
        if lenW < 1e-10:
            return None

        dir_W = 1 if pts[1][1] > pts[0][1] else -1
        base_price = pts[2][1] if len(pts) >= 3 else pts[1][1]

        key_ratios = {1.0, 1.618}
        for ratio in [0.618, 1.0, 1.272, 1.618]:
            target = base_price - dir_W * lenW * ratio
            pct_str = f"{ratio*100:.1f}".rstrip('0').rstrip('.')
            levels.append(ProjectionLevel(
                label=f"{pct_str}% von Welle W",
                price=round(target, 5),
                ratio=ratio,
                kind="target",
                wave_label="Welle Y",
                is_key=(ratio in key_ratios),
            ))

        desc = self._build_description(pts, "WXY-Korrektur")
        return ProjectionResult(kind=kind, levels=levels, description=desc)

    # ------------------------------------------------------------------
    # Diagonal (ew_ld / ew_ed) – Ziele für Welle 5
    # ------------------------------------------------------------------
    def _project_diagonal(self, kind: str,
                            pts: List[Tuple[float, float]]) -> Optional[ProjectionResult]:
        if len(pts) < 2:
            return None

        levels: List[ProjectionLevel] = []
        len1 = abs(pts[1][1] - pts[0][1])
        if len1 < 1e-10:
            return None

        dir1 = 1 if pts[1][1] > pts[0][1] else -1
        base_price = pts[4][1] if len(pts) >= 5 else pts[0][1]

        key_ratios = {0.618, 1.0}
        for ratio in [0.382, 0.618, 1.0]:
            target = base_price + dir1 * len1 * ratio
            pct_str = f"{ratio*100:.1f}".rstrip('0').rstrip('.')
            label_type = "Leading" if kind == "ew_ld" else "Ending"
            levels.append(ProjectionLevel(
                label=f"{pct_str}% von Welle 1 ({label_type} Diagonal)",
                price=round(target, 5),
                ratio=ratio,
                kind="target",
                wave_label="Welle 5",
                is_key=(ratio in key_ratios),
            ))

        desc = self._build_description(pts, "Diagonal")
        return ProjectionResult(kind=kind, levels=levels, description=desc)

    # ------------------------------------------------------------------
    # Hilfsfunktionen
    # ------------------------------------------------------------------
    def _build_description(self, pts: List[Tuple[float, float]], name: str) -> str:
        if len(pts) < 2:
            return name
        start_price = pts[0][1]
        last_price  = pts[-1][1]
        move = last_price - start_price
        direction = "aufwärts" if move > 0 else "abwärts"
        return f"{name} {direction} | Start: {start_price:.5f} | Aktuell: {last_price:.5f}"


# ---------------------------------------------------------------------------
# Modul-Singleton
# ---------------------------------------------------------------------------
_projection_instance: Optional[FiboProjection] = None

def get_projector() -> FiboProjection:
    global _projection_instance
    if _projection_instance is None:
        _projection_instance = FiboProjection()
    return _projection_instance
