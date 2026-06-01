"""
core/wave_stats.py — Wellen-Statistik-Berechnung für WaveBasis Pro

DESIGN-REGEL:
  ✓  Reine Mathematik – kein PyQt, kein UI
  ✓  Nimmt obj.points + obj.kind → gibt WaveStats zurück
  ✓  Wird von StatsPanel aufgerufen wenn Objekt selektiert wird
  ✗  Keine DrawingObject-Mutation

Berechnet für jede EW-Struktur:
  - Absolute Länge jeder Welle (Preisdifferenz)
  - Prozentuale Länge (relativ zur Gesamtbewegung)
  - Fibonacci-Verhältnisse zwischen Wellen
  - Retracement-Tiefe der Korrekturen
  - Zeitdauer jeder Welle (in Candle-Einheiten)
  - Regelkonformität (aus wave_validator)
  - Gesamtbewegung + Richtung
"""

from __future__ import annotations
from dataclasses import dataclass, field
from typing import List, Optional, Tuple, Dict


# ---------------------------------------------------------------------------
# Datenklassen
# ---------------------------------------------------------------------------

@dataclass
class WaveSegment:
    """Statistik einer einzelnen Welle."""
    label:          str    # "1", "2", "A", "B" etc.
    price_start:    float
    price_end:      float
    time_start:     float  # Unix-Timestamp
    time_end:       float
    length:         float  # abs(price_end - price_start)
    direction:      int    # +1 aufwärts, -1 abwärts
    pct_of_total:   float  # Länge relativ zur Gesamtbewegung (%)
    retracement:    Optional[float] = None  # % Retracement der Vorgänger-Welle
    fibo_vs_prev:   Optional[float] = None  # Verhältnis zur vorherigen Impulswelle
    fibo_label:     Optional[str]   = None  # z.B. "161.8%" oder "61.8% Retracement"
    duration_bars:  int = 0                 # Anzahl Candles (Zeitstempel-Delta)


@dataclass
class WaveStats:
    """Gesamtstatistik einer EW-Struktur."""
    kind:            str
    segments:        List[WaveSegment]
    total_length:    float   # Gesamte Preisbewegung (von Punkt 0 bis letztem Punkt)
    net_move:        float   # Netto-Bewegung (kann negativ sein)
    direction:       int     # +1 aufwärts, -1 abwärts
    total_bars:      int     # Gesamt-Zeitdauer in Candles
    is_valid:        bool    # Regelkonform laut wave_validator
    violations:      List[str]  # Verletzungs-Messages
    summary:         str     # Kurzbeschreibung

    # Besondere Verhältnisse
    key_ratios:      Dict[str, str] = field(default_factory=dict)


# ---------------------------------------------------------------------------
# Hilfsfunktionen
# ---------------------------------------------------------------------------

def _fmt_ratio(ratio: float) -> str:
    """Rundet Fibonacci-Verhältnis auf bekannte Level."""
    known = {
        0.236: "23.6%", 0.382: "38.2%", 0.5: "50.0%",
        0.618: "61.8%", 0.786: "78.6%", 1.0: "100%",
        1.272: "127.2%", 1.382: "138.2%", 1.618: "161.8%",
        2.0: "200%", 2.618: "261.8%", 3.618: "361.8%",
    }
    for level, label in known.items():
        if abs(ratio - level) < 0.05:
            return f"≈ {label}"
    return f"{ratio:.3f}"


def _fmt_price(price: float) -> str:
    if abs(price) < 10:
        return f"{price:.5f}"
    elif abs(price) < 1000:
        return f"{price:.3f}"
    return f"{price:.1f}"


def _bars_between(t1: float, t2: float, tf_seconds: int = 3600) -> int:
    """Schätzt Candle-Anzahl zwischen zwei Timestamps."""
    if tf_seconds <= 0:
        return 0
    return max(0, int(abs(t2 - t1) / tf_seconds))


# ---------------------------------------------------------------------------
# Stats-Rechner
# ---------------------------------------------------------------------------

class WaveStatsCalculator:
    """
    Berechnet WaveStats für ein DrawingObject.

    Nutzung::

        calc  = WaveStatsCalculator()
        stats = calc.compute(obj.kind, obj.points, obj.extra, tf_seconds=3600)
    """

    def compute(self, kind: str,
                points: List[Tuple[float, float]],
                extra:  dict,
                tf_seconds: int = 3600) -> Optional[WaveStats]:
        """
        Berechnet Wellen-Statistiken.

        Args:
            kind:       obj.kind
            points:     obj.points [(timestamp, price), ...]
            extra:      obj.extra (für validation-Daten)
            tf_seconds: Candle-Dauer in Sekunden (für Zeitberechnung)

        Returns:
            WaveStats oder None wenn nicht genug Punkte.
        """
        if not kind.startswith("ew_") or len(points) < 2:
            return None

        dispatchers = {
            "ew_impulse":  self._compute_impulse,
            "ew_abc":      self._compute_abc,
            "ew_wxy":      self._compute_wxy,
            "ew_triangle": self._compute_triangle,
            "ew_ld":       self._compute_impulse,
            "ew_ed":       self._compute_impulse,
            "ew_wxyxz":    self._compute_wxyxz,
        }
        fn = dispatchers.get(kind)
        if fn is None:
            return None

        stats = fn(kind, points, tf_seconds)
        if stats is None:
            return None

        # Validierungsdaten aus extra einlesen
        val = extra.get('validation', {})
        stats.is_valid   = val.get('is_valid', True)
        stats.violations = [v['message'] for v in val.get('violations', [])]

        return stats

    # ------------------------------------------------------------------
    # Impulswelle
    # ------------------------------------------------------------------
    def _compute_impulse(self, kind: str,
                          pts: List[Tuple[float, float]],
                          tf_sec: int) -> Optional[WaveStats]:
        if len(pts) < 6:
            return None

        p0, p1, p2, p3, p4, p5 = pts[:6]
        labels = ["1", "2", "3", "4", "5"]
        pairs  = [(p0,p1), (p1,p2), (p2,p3), (p3,p4), (p4,p5)]

        total_length = sum(abs(b[1]-a[1]) for a, b in pairs)
        net_move     = p5[1] - p0[1]
        direction    = 1 if net_move >= 0 else -1

        len1 = abs(p1[1]-p0[1])
        len2 = abs(p2[1]-p1[1])
        len3 = abs(p3[1]-p2[1])
        len4 = abs(p4[1]-p3[1])
        len5 = abs(p5[1]-p4[1])

        segments = []
        for i, (lbl, (a, b)) in enumerate(zip(labels, pairs)):
            seg_len = abs(b[1]-a[1])
            seg = WaveSegment(
                label       = lbl,
                price_start = a[1],
                price_end   = b[1],
                time_start  = a[0],
                time_end    = b[0],
                length      = seg_len,
                direction   = 1 if b[1]>a[1] else -1,
                pct_of_total= (seg_len / total_length * 100) if total_length else 0,
                duration_bars= _bars_between(a[0], b[0], tf_sec),
            )
            # Retracement / Fibonacci-Verhältnis
            if i == 1 and len1 > 0:   # Welle 2 retracement Welle 1
                seg.retracement = len2 / len1
                seg.fibo_label  = f"Retracement W1: {_fmt_ratio(seg.retracement)}"
            elif i == 2 and len1 > 0: # Welle 3 extension Welle 1
                seg.fibo_vs_prev = len3 / len1
                seg.fibo_label   = f"Extension W1: {_fmt_ratio(seg.fibo_vs_prev)}"
            elif i == 3 and len3 > 0: # Welle 4 retracement Welle 3
                seg.retracement = len4 / len3
                seg.fibo_label  = f"Retracement W3: {_fmt_ratio(seg.retracement)}"
            elif i == 4 and len1 > 0: # Welle 5 vs Welle 1
                seg.fibo_vs_prev = len5 / len1
                seg.fibo_label   = f"Verhältnis W1: {_fmt_ratio(seg.fibo_vs_prev)}"
            segments.append(seg)

        key_ratios = {}
        if len1 > 0:
            key_ratios["W3 / W1"] = f"{len3/len1:.3f}  {_fmt_ratio(len3/len1)}"
            key_ratios["W5 / W1"] = f"{len5/len1:.3f}  {_fmt_ratio(len5/len1)}"
        if len1 > 0:
            key_ratios["W2 Retracement"] = f"{len2/len1:.3f}  {_fmt_ratio(len2/len1)}"
        if len3 > 0:
            key_ratios["W4 Retracement"] = f"{len4/len3:.3f}  {_fmt_ratio(len4/len3)}"

        direction_str = "aufwärts" if direction == 1 else "abwärts"
        summary = (f"Impulswelle {direction_str} | "
                   f"Gesamtbewegung: {_fmt_price(abs(net_move))} | "
                   f"W3 längste: {'✅' if len3>=len1 and len3>=len5 else '⚠️'}")

        return WaveStats(
            kind=kind, segments=segments,
            total_length=total_length, net_move=net_move,
            direction=direction,
            total_bars=_bars_between(p0[0], p5[0], tf_sec),
            is_valid=True, violations=[], summary=summary,
            key_ratios=key_ratios,
        )

    # ------------------------------------------------------------------
    # ABC-Korrektur
    # ------------------------------------------------------------------
    def _compute_abc(self, kind: str,
                      pts: List[Tuple[float, float]],
                      tf_sec: int) -> Optional[WaveStats]:
        if len(pts) < 4:
            return None

        p0, pA, pB, pC = pts[:4]
        labels = ["A", "B", "C"]
        pairs  = [(p0,pA), (pA,pB), (pB,pC)]

        lenA = abs(pA[1]-p0[1])
        lenB = abs(pB[1]-pA[1])
        lenC = abs(pC[1]-pB[1])
        total_length = lenA + lenB + lenC
        net_move     = pC[1] - p0[1]
        direction    = 1 if pA[1] > p0[1] else -1

        segments = []
        for i, (lbl, (a, b)) in enumerate(zip(labels, pairs)):
            seg_len = abs(b[1]-a[1])
            seg = WaveSegment(
                label=lbl, price_start=a[1], price_end=b[1],
                time_start=a[0], time_end=b[0], length=seg_len,
                direction=1 if b[1]>a[1] else -1,
                pct_of_total=(seg_len/total_length*100) if total_length else 0,
                duration_bars=_bars_between(a[0], b[0], tf_sec),
            )
            if i == 1 and lenA > 0:   # B retracement A
                seg.retracement = lenB / lenA
                seg.fibo_label  = f"Retracement A: {_fmt_ratio(seg.retracement)}"
            elif i == 2 and lenA > 0: # C extension A
                seg.fibo_vs_prev = lenC / lenA
                seg.fibo_label   = f"Extension A: {_fmt_ratio(seg.fibo_vs_prev)}"
            segments.append(seg)

        key_ratios = {}
        if lenA > 0:
            key_ratios["B Retracement A"] = f"{lenB/lenA:.3f}  {_fmt_ratio(lenB/lenA)}"
            key_ratios["C / A"]           = f"{lenC/lenA:.3f}  {_fmt_ratio(lenC/lenA)}"

        summary = (f"ABC-Korrektur | "
                   f"Netto: {_fmt_price(abs(net_move))} | "
                   f"C/A: {_fmt_ratio(lenC/lenA) if lenA>0 else '—'}")

        return WaveStats(
            kind=kind, segments=segments,
            total_length=total_length, net_move=net_move,
            direction=direction,
            total_bars=_bars_between(p0[0], pC[0], tf_sec),
            is_valid=True, violations=[], summary=summary,
            key_ratios=key_ratios,
        )

    # ------------------------------------------------------------------
    # WXY
    # ------------------------------------------------------------------
    def _compute_wxy(self, kind: str,
                      pts: List[Tuple[float, float]],
                      tf_sec: int) -> Optional[WaveStats]:
        if len(pts) < 4:
            return None
        p0, pW, pX, pY = pts[:4]
        labels = ["W", "X", "Y"]
        pairs  = [(p0,pW), (pW,pX), (pX,pY)]
        lenW = abs(pW[1]-p0[1])
        lenX = abs(pX[1]-pW[1])
        lenY = abs(pY[1]-pX[1])
        total_length = lenW + lenX + lenY
        net_move = pY[1] - p0[1]
        direction = 1 if pW[1] > p0[1] else -1

        segments = []
        for i, (lbl, (a, b)) in enumerate(zip(labels, pairs)):
            seg_len = abs(b[1]-a[1])
            seg = WaveSegment(
                label=lbl, price_start=a[1], price_end=b[1],
                time_start=a[0], time_end=b[0], length=seg_len,
                direction=1 if b[1]>a[1] else -1,
                pct_of_total=(seg_len/total_length*100) if total_length else 0,
                duration_bars=_bars_between(a[0], b[0], tf_sec),
            )
            if i == 1 and lenW > 0:
                seg.retracement = lenX / lenW
                seg.fibo_label  = f"Retracement W: {_fmt_ratio(seg.retracement)}"
            elif i == 2 and lenW > 0:
                seg.fibo_vs_prev = lenY / lenW
                seg.fibo_label   = f"Y / W: {_fmt_ratio(seg.fibo_vs_prev)}"
            segments.append(seg)

        key_ratios = {}
        if lenW > 0:
            key_ratios["X Retracement W"] = f"{lenX/lenW:.3f}  {_fmt_ratio(lenX/lenW)}"
            key_ratios["Y / W"]           = f"{lenY/lenW:.3f}  {_fmt_ratio(lenY/lenW)}"

        summary = f"WXY-Korrektur | Netto: {_fmt_price(abs(net_move))}"
        return WaveStats(
            kind=kind, segments=segments,
            total_length=total_length, net_move=net_move, direction=direction,
            total_bars=_bars_between(p0[0], pY[0], tf_sec),
            is_valid=True, violations=[], summary=summary,
            key_ratios=key_ratios,
        )

    # ------------------------------------------------------------------
    # Triangle
    # ------------------------------------------------------------------
    def _compute_triangle(self, kind: str,
                           pts: List[Tuple[float, float]],
                           tf_sec: int) -> Optional[WaveStats]:
        if len(pts) < 6:
            return None
        p0, pA, pB, pC, pD, pE = pts[:6]
        labels = ["A","B","C","D","E"]
        pairs  = [(p0,pA),(pA,pB),(pB,pC),(pC,pD),(pD,pE)]
        lengths = [abs(b[1]-a[1]) for a,b in pairs]
        total_length = sum(lengths)
        net_move = pE[1] - p0[1]
        direction = 1 if pA[1] > p0[1] else -1

        segments = []
        for i, (lbl, (a,b), seg_len) in enumerate(zip(labels, pairs, lengths)):
            seg = WaveSegment(
                label=lbl, price_start=a[1], price_end=b[1],
                time_start=a[0], time_end=b[0], length=seg_len,
                direction=1 if b[1]>a[1] else -1,
                pct_of_total=(seg_len/total_length*100) if total_length else 0,
                duration_bars=_bars_between(a[0], b[0], tf_sec),
            )
            if i > 0 and lengths[i-1] > 0:
                seg.fibo_vs_prev = seg_len / lengths[i-1]
                seg.fibo_label   = f"/ Vorherige: {_fmt_ratio(seg.fibo_vs_prev)}"
            segments.append(seg)

        # Kontrahierend oder expandierend?
        contracting = lengths[0] > lengths[2] > lengths[4]
        expanding   = lengths[0] < lengths[2] < lengths[4]
        tri_type = "kontrahierend" if contracting else ("expandierend" if expanding else "unregelmäßig")

        key_ratios = {}
        for i in range(1, 5):
            if lengths[i-1] > 0:
                key_ratios[f"{labels[i]} / {labels[i-1]}"] = \
                    f"{lengths[i]/lengths[i-1]:.3f}  {_fmt_ratio(lengths[i]/lengths[i-1])}"

        summary = f"Dreieck ({tri_type}) | Netto: {_fmt_price(abs(net_move))}"
        return WaveStats(
            kind=kind, segments=segments,
            total_length=total_length, net_move=net_move, direction=direction,
            total_bars=_bars_between(p0[0], pE[0], tf_sec),
            is_valid=True, violations=[], summary=summary,
            key_ratios=key_ratios,
        )

    # ------------------------------------------------------------------
    # WXYXZ
    # ------------------------------------------------------------------
    def _compute_wxyxz(self, kind: str,
                        pts: List[Tuple[float, float]],
                        tf_sec: int) -> Optional[WaveStats]:
        if len(pts) < 6:
            return None
        labels = ["W","X","Y","X","Z"]
        pairs  = [(pts[i], pts[i+1]) for i in range(5)]
        lengths = [abs(b[1]-a[1]) for a,b in pairs]
        total_length = sum(lengths)
        net_move = pts[5][1] - pts[0][1]
        direction = 1 if pts[1][1] > pts[0][1] else -1

        segments = []
        for i, (lbl, (a,b), seg_len) in enumerate(zip(labels, pairs, lengths)):
            seg = WaveSegment(
                label=lbl, price_start=a[1], price_end=b[1],
                time_start=a[0], time_end=b[0], length=seg_len,
                direction=1 if b[1]>a[1] else -1,
                pct_of_total=(seg_len/total_length*100) if total_length else 0,
                duration_bars=_bars_between(a[0], b[0], tf_sec),
            )
            segments.append(seg)

        key_ratios = {"Z / W": f"{lengths[4]/lengths[0]:.3f}  {_fmt_ratio(lengths[4]/lengths[0])}"} \
            if lengths[0] > 0 else {}

        summary = f"WXYXZ-Korrektur | Netto: {_fmt_price(abs(net_move))}"
        return WaveStats(
            kind=kind, segments=segments,
            total_length=total_length, net_move=net_move, direction=direction,
            total_bars=_bars_between(pts[0][0], pts[5][0], tf_sec),
            is_valid=True, violations=[], summary=summary,
            key_ratios=key_ratios,
        )


# ---------------------------------------------------------------------------
# Singleton
# ---------------------------------------------------------------------------
_calc_instance = None

def get_stats_calculator() -> WaveStatsCalculator:
    global _calc_instance
    if _calc_instance is None:
        _calc_instance = WaveStatsCalculator()
    return _calc_instance
