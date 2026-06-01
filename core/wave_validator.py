"""
core/wave_validator.py — Elliott-Wellen-Regelprüfung für WaveBasis Pro

DESIGN-REGEL:
  ✓  Nur reine Modell-Daten als Eingabe (Zeit/Preis-Punkte)
  ✓  Gibt ValidationResult zurück – keine UI-Logik, kein Zeichnen
  ✓  Vollständig optional – wenn nicht aufgerufen, ändert sich nichts
  ✗  Keine DrawingObject-Mutation
  ✗  Keine Screen-Koordinaten
  ✗  Keine PyQt-Importe

Neu gegenüber der alten Version:
  - Impulswelle: 8 Regeln (war: 3), inkl. Fibonacci-Längenverhältnisse,
    Zeitregeln, Alternation Welle 2/4, extended wave Erkennung
  - ABC: vollständige Flat/Zigzag/Irregular-Unterscheidung
  - WXY: Längenrelationen W/Y
  - Diagonal: kontrahierend/expandierend + Überlappungspflicht
  - Dreieck: Trendlinien-Konvergenz-Prüfung
  - Konfidenz-Score (0–100) für jedes Ergebnis
  - Alle Regeln mit Quellen-ID (R1–Rn) für Nachvollziehbarkeit
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Tuple, Optional


# ---------------------------------------------------------------------------
# Konstanten — Fibonacci-Toleranzen
# ---------------------------------------------------------------------------
_TOL_TIGHT  = 0.08   # ±8 % für Kernverhältnisse
_TOL_NORMAL = 0.12   # ±12% für sekundäre Verhältnisse
_TOL_LOOSE  = 0.18   # ±18% für Zeitverhältnisse


# ---------------------------------------------------------------------------
# Ergebnis-Datenklassen
# ---------------------------------------------------------------------------

@dataclass
class RuleViolation:
    """Eine einzelne Regelverletzung."""
    rule_id:    str            # z.B. "EW_I_R1" — maschinenlesbar
    message:    str            # Nutzer-lesbare Erklärung
    severity:   str            # "error" | "warning" | "info"
    wave_index: Optional[int] = None   # betroffene Welle (0-basiert)
    detail:     str            = ""    # optionale technische Details


@dataclass
class ValidationResult:
    """Gesamtergebnis einer Validierung."""
    is_valid:   bool
    kind:       str
    violations: List[RuleViolation] = field(default_factory=list)
    suggestions: List[str]          = field(default_factory=list)
    confidence: int                 = 100   # 0–100 (wie "sauber" ist die Welle)
    pattern:    str                 = ""    # z.B. "Zigzag", "Flat", "Extended W3"

    @property
    def has_errors(self) -> bool:
        return any(v.severity == "error" for v in self.violations)

    @property
    def has_warnings(self) -> bool:
        return any(v.severity == "warning" for v in self.violations)

    def summary(self) -> str:
        """Kurze Zusammenfassung für die Statuszeile."""
        if self.is_valid and not self.violations:
            pat = f" [{self.pattern}]" if self.pattern else ""
            return f"✅ {self.kind}{pat}: Regelkonform  (Konfidenz {self.confidence}%)"
        errors   = [v for v in self.violations if v.severity == "error"]
        warnings = [v for v in self.violations if v.severity == "warning"]
        parts = []
        if errors:
            parts.append(f"❌ {len(errors)} Fehler")
        if warnings:
            parts.append(f"⚠️ {len(warnings)} Hinweise")
        return f"{self.kind}: " + ", ".join(parts) + f"  (Konfidenz {self.confidence}%)"


# ---------------------------------------------------------------------------
# Hilfsfunktionen
# ---------------------------------------------------------------------------

def _len(p_start: Tuple, p_end: Tuple) -> float:
    """Preisliche Länge einer Welle (absolut)."""
    return abs(p_end[1] - p_start[1])


def _dir(p_start: Tuple, p_end: Tuple) -> int:
    """+1 aufwärts, -1 abwärts, 0 flach."""
    diff = p_end[1] - p_start[1]
    if diff > 1e-10:  return  1
    if diff < -1e-10: return -1
    return 0


def _duration(p_start: Tuple, p_end: Tuple) -> float:
    """Zeitliche Dauer einer Welle (absolut, in Sekunden/Timestamps)."""
    return abs(p_end[0] - p_start[0])


def _ratio_ok(a: float, b: float, target: float, tol: float) -> bool:
    """Prüft ob a/b ≈ target (±tol)."""
    if b < 1e-10:
        return False
    return abs(a / b - target) <= tol


def _near_fib(ratio: float,
              fibs: Tuple[float, ...] = (0.382, 0.5, 0.618, 0.786,
                                         1.0, 1.272, 1.414, 1.618, 2.0, 2.618),
              tol: float = _TOL_NORMAL) -> Optional[float]:
    """Gibt den nächsten Fibonacci-Wert zurück wenn ratio nah genug ist, sonst None."""
    best = min(fibs, key=lambda f: abs(ratio - f))
    return best if abs(ratio - best) <= tol else None


def _confidence_penalty(violations: List[RuleViolation]) -> int:
    """Berechnet Konfidenz-Abzug aus Violations."""
    penalty = 0
    for v in violations:
        if v.severity == "error":
            penalty += 25
        elif v.severity == "warning":
            penalty += 10
        else:
            penalty += 3
    return min(penalty, 100)


# ---------------------------------------------------------------------------
# Validator
# ---------------------------------------------------------------------------

class WaveValidator:
    """
    Prüft Elliott-Wellen-Objekte gegen die klassischen Elliott-Regeln.

    Neu: Konfidenz-Score, Muster-Erkennung (Extended Wave, Flat/Zigzag),
    Fibonacci-Zeitverhältnisse, Alternations-Prüfung, Diagonalen-Typen.
    """

    def validate_subwaves(self, parent_wave, sub_waves: list) -> Tuple[bool, str]:
        """
        Prüft, ob Sub-Wellen (z.B. Minute-Grad 1–5) zeitlich und preislich
        innerhalb der Parent-Welle (z.B. Minor W3) liegen.

        Args:
            parent_wave:  DrawingObject der übergeordneten Welle
            sub_waves:    Liste von DrawingObjects der Subwellen (gleicher parent_id)

        Returns:
            (True, "Hierarchie valide")  — alles ok
            (False, "<Fehlermeldung>")   — Verletzung gefunden
        """
        if not parent_wave or not sub_waves:
            return True, "Keine Hierarchie-Daten"

        if not getattr(parent_wave, "points", None) or len(parent_wave.points) < 2:
            return True, "Parent-Welle hat keine auswertbaren Punkte"

        # 1. Zeitliche Grenzen der Parent-Welle
        p_start_t = parent_wave.points[0][0]
        p_end_t   = parent_wave.points[-1][0]
        t_min = min(p_start_t, p_end_t)
        t_max = max(p_start_t, p_end_t)

        # 2. Preisliche Grenzen der Parent-Welle (alle Punkte berücksichtigen)
        p_min = min(pt[1] for pt in parent_wave.points)
        p_max = max(pt[1] for pt in parent_wave.points)

        for sw in sub_waves:
            if not getattr(sw, "points", None) or len(sw.points) < 2:
                continue

            sw_id = getattr(sw, "id", "?")[:8]

            # Zeitliche Prüfung
            sw_t_min = min(pt[0] for pt in sw.points)
            sw_t_max = max(pt[0] for pt in sw.points)
            if sw_t_min < t_min or sw_t_max > t_max:
                return (
                    False,
                    f"Sub-Welle {sw_id}… liegt zeitlich außerhalb der Parent-Welle "
                    f"(sub [{sw_t_min:.0f}–{sw_t_max:.0f}] vs parent [{t_min:.0f}–{t_max:.0f}])"
                )

            # Preisliche Prüfung
            sw_p_min = min(pt[1] for pt in sw.points)
            sw_p_max = max(pt[1] for pt in sw.points)
            if sw_p_min < p_min or sw_p_max > p_max:
                return (
                    False,
                    f"Sub-Welle {sw_id}… verletzt das Preis-Extremum der Parent-Welle "
                    f"(sub [{sw_p_min:.5f}–{sw_p_max:.5f}] vs parent [{p_min:.5f}–{p_max:.5f}])"
                )

        return True, "Hierarchie valide"

    def validate(self, kind: str,
                 points: List[Tuple[float, float]]) -> ValidationResult:
        if not kind.startswith("ew_"):
            return ValidationResult(is_valid=True, kind=kind)

        required = {
            "ew_impulse": 6, "ew_abc": 4, "ew_wxy": 4,
            "ew_wxyxz": 6, "ew_triangle": 6, "ew_ld": 6, "ew_ed": 6,
        }
        n_req = required.get(kind, 0)
        if len(points) < n_req:
            return ValidationResult(
                is_valid=True, kind=kind, confidence=50,
                suggestions=[f"Noch {n_req - len(points)} Punkt(e) nötig"])

        dispatcher = {
            "ew_impulse":  self._validate_impulse,
            "ew_abc":      self._validate_abc,
            "ew_wxy":      self._validate_wxy,
            "ew_wxyxz":    self._validate_wxyxz,
            "ew_triangle": self._validate_triangle,
            "ew_ld":       self._validate_diagonal,
            "ew_ed":       self._validate_diagonal,
        }
        fn = dispatcher.get(kind)
        if fn is None:
            return ValidationResult(is_valid=True, kind=kind)
        return fn(kind, points)

    # ------------------------------------------------------------------
    # IMPULSWELLE (0-1-2-3-4-5) — 8 Regeln + Fibonacci + Zeitanalyse
    # ------------------------------------------------------------------
    def _validate_impulse(self, kind: str,
                           pts: List[Tuple]) -> ValidationResult:
        violations: List[RuleViolation] = []
        suggestions: List[str] = []
        pattern = ""

        p0, p1, p2, p3, p4, p5 = pts[:6]

        l1 = _len(p0, p1)
        l2 = _len(p1, p2)
        l3 = _len(p2, p3)
        l4 = _len(p3, p4)
        l5 = _len(p4, p5)

        t1 = _duration(p0, p1)
        t2 = _duration(p1, p2)
        t3 = _duration(p2, p3)
        t4 = _duration(p3, p4)
        t5 = _duration(p4, p5)

        d_impulse = _dir(p0, p1)

        # ── Harte Regel R1: Welle 2 darf nicht unter Start fallen ─────
        if d_impulse == 1 and p2[1] <= p0[1]:
            violations.append(RuleViolation(
                "EW_I_R1",
                "Welle 2 unterschreitet den Startpunkt (p0) — verboten.",
                "error", wave_index=2,
                detail=f"p0={p0[1]:.5f}  p2={p2[1]:.5f}"))
        elif d_impulse == -1 and p2[1] >= p0[1]:
            violations.append(RuleViolation(
                "EW_I_R1",
                "Welle 2 überschreitet den Startpunkt (p0) — verboten.",
                "error", wave_index=2,
                detail=f"p0={p0[1]:.5f}  p2={p2[1]:.5f}"))

        # ── Harte Regel R2: Welle 3 darf NICHT die kürzeste sein ──────
        if l3 < l1 and l3 < l5:
            violations.append(RuleViolation(
                "EW_I_R2",
                "Welle 3 ist kürzer als Welle 1 UND Welle 5 — Welle 3 darf niemals die kürzeste sein.",
                "error", wave_index=3,
                detail=f"L1={l1:.5f}  L3={l3:.5f}  L5={l5:.5f}"))

        # ── Harte Regel R3: Welle 4 darf Welle-1-Territorium nicht überschneiden ──
        if d_impulse == 1 and p4[1] <= p1[1]:
            violations.append(RuleViolation(
                "EW_I_R3",
                "Welle 4 überschneidet das Hoch von Welle 1 — Überlappung verboten.",
                "error", wave_index=4,
                detail=f"p1_high={p1[1]:.5f}  p4_low={p4[1]:.5f}"))
        elif d_impulse == -1 and p4[1] >= p1[1]:
            violations.append(RuleViolation(
                "EW_I_R3",
                "Welle 4 überschneidet das Tief von Welle 1 — Überlappung verboten.",
                "error", wave_index=4,
                detail=f"p1_low={p1[1]:.5f}  p4_high={p4[1]:.5f}"))

        # ── Harte Regel R4: Richtungs-Konsistenz 1,3,5 ────────────────
        dirs_135 = [_dir(p0,p1), _dir(p2,p3), _dir(p4,p5)]
        dirs_135 = [d for d in dirs_135 if d != 0]
        if len(set(dirs_135)) > 1:
            violations.append(RuleViolation(
                "EW_I_R4",
                "Wellen 1, 3 und 5 zeigen nicht alle in dieselbe Richtung.",
                "error", wave_index=None))

        # ── Harte Regel R5: Korrektive Wellen 2,4 entgegen Impulswellen ─
        if _dir(p1, p2) != 0 and _dir(p1, p2) == _dir(p0, p1):
            violations.append(RuleViolation(
                "EW_I_R5",
                "Welle 2 läuft in dieselbe Richtung wie Welle 1 — muss eine Korrektur sein.",
                "error", wave_index=2))
        if _dir(p3, p4) != 0 and _dir(p3, p4) == _dir(p2, p3):
            violations.append(RuleViolation(
                "EW_I_R5",
                "Welle 4 läuft in dieselbe Richtung wie Welle 3 — muss eine Korrektur sein.",
                "error", wave_index=4))

        # ── Warnung R6: Alternation Welle 2 und 4 ─────────────────────
        # Wenn Welle 2 sharp (>61.8% Retracement), sollte Welle 4 flach sein
        # und umgekehrt.
        if l1 > 1e-10 and l3 > 1e-10:
            retrace2 = l2 / l1
            retrace4 = l4 / l3
            both_deep = retrace2 > 0.618 and retrace4 > 0.618
            both_flat = retrace2 < 0.382 and retrace4 < 0.382
            if both_deep:
                violations.append(RuleViolation(
                    "EW_I_R6",
                    "Wellen 2 und 4 korrigieren beide tief (>61,8%) — Alternation fehlt.",
                    "warning", wave_index=None,
                    detail=f"Retrace2={retrace2:.1%}  Retrace4={retrace4:.1%}"))
            elif both_flat:
                violations.append(RuleViolation(
                    "EW_I_R6",
                    "Wellen 2 und 4 korrigieren beide flach (<38,2%) — Alternation fehlt.",
                    "warning", wave_index=None,
                    detail=f"Retrace2={retrace2:.1%}  Retrace4={retrace4:.1%}"))
            else:
                suggestions.append("✅ Alternation: Wellen 2 und 4 wechseln Korrekturtiefe — positives Zeichen.")

        # ── Warnung R7: Welle 3 sollte nicht kürzer als Welle 1 sein ──
        if l3 < l1 and not (l3 < l1 and l3 < l5):  # R2 deckt den schlimmeren Fall
            violations.append(RuleViolation(
                "EW_I_R7",
                "Welle 3 ist kürzer als Welle 1 — ungewöhnlich, obwohl nicht die kürzeste.",
                "warning", wave_index=3,
                detail=f"L1={l1:.5f}  L3={l3:.5f}"))

        # ── Warnung R8: Zeitanalyse ────────────────────────────────────
        if t3 > 1e-6 and t1 > 1e-6:
            time_ratio = t3 / t1
            fib = _near_fib(time_ratio, (0.618, 1.0, 1.618, 2.618), _TOL_LOOSE)
            if fib:
                suggestions.append(
                    f"⏱ Welle-3-Dauer ≈ {fib:.3f}× Welle-1-Dauer — Fibonacci-Zeitverhältnis.")
        if t5 > 1e-6 and t1 > 1e-6:
            time_ratio = t5 / t1
            fib = _near_fib(time_ratio, (0.618, 1.0, 1.618), _TOL_LOOSE)
            if fib:
                suggestions.append(
                    f"⏱ Welle-5-Dauer ≈ {fib:.3f}× Welle-1-Dauer — Fibonacci-Zeitverhältnis.")

        # ── Fibonacci-Längenverhältnisse (Hinweise) ───────────────────
        if l1 > 1e-10:
            # Welle 2 Retracement
            r2 = l2 / l1
            fib = _near_fib(r2, (0.382, 0.5, 0.618, 0.786), _TOL_TIGHT)
            if fib:
                suggestions.append(
                    f"💡 Welle 2 retraciert {fib:.1%} von Welle 1 — häufiges Fibonacci-Niveau.")

            # Welle 3 Extension
            r3 = l3 / l1
            if r3 >= 1.618 * (1 - _TOL_NORMAL):
                ext_fib = _near_fib(r3, (1.618, 2.0, 2.618, 3.618), _TOL_NORMAL)
                if ext_fib:
                    pattern = f"Extended W3 ({ext_fib:.3f}×)"
                    suggestions.append(
                        f"🚀 Welle 3 = {ext_fib:.3f}× Welle 1 — klassische Extension!")

            # Welle 5 = Welle 1 (Gleichheit)
            if _ratio_ok(l5, l1, 1.0, _TOL_TIGHT):
                suggestions.append("💡 Welle 5 ≈ Welle 1 (Equality) — häufiges Verhältnis.")
            elif _ratio_ok(l5, l1, 0.618, _TOL_TIGHT):
                suggestions.append("💡 Welle 5 ≈ 61,8% von Welle 1 — typische kurze 5.")
            elif _ratio_ok(l5, l1, 1.618, _TOL_NORMAL):
                pattern = pattern or "Extended W5"
                suggestions.append("💡 Welle 5 ≈ 161,8% von Welle 1 — erweiterte Welle 5.")

        if l3 > 1e-10:
            r4 = l4 / l3
            fib = _near_fib(r4, (0.236, 0.382, 0.5), _TOL_TIGHT)
            if fib:
                suggestions.append(
                    f"💡 Welle 4 retraciert {fib:.1%} von Welle 3 — typisches Niveau.")

        # ── Extended Wave Erkennung ────────────────────────────────────
        if not pattern:
            longest = max(l1, l3, l5)
            if longest == l1 and l1 > l3 * 1.618 * (1 - _TOL_NORMAL):
                pattern = "Extended W1"
            elif longest == l3 and l3 > l1 * 1.618 * (1 - _TOL_NORMAL):
                pattern = "Extended W3"
            elif longest == l5 and l5 > l3 * 1.618 * (1 - _TOL_NORMAL):
                pattern = "Extended W5"

        is_valid = not any(v.severity == "error" for v in violations)
        confidence = max(0, 100 - _confidence_penalty(violations))
        return ValidationResult(is_valid=is_valid, kind=kind,
                                violations=violations, suggestions=suggestions,
                                confidence=confidence, pattern=pattern)

    # ------------------------------------------------------------------
    # ABC-KORREKTUR (0-A-B-C) — Zigzag / Flat / Irregular
    # ------------------------------------------------------------------
    def _validate_abc(self, kind: str,
                       pts: List[Tuple]) -> ValidationResult:
        violations: List[RuleViolation] = []
        suggestions: List[str] = []
        pattern = ""

        p0, pA, pB, pC = pts[:4]

        lA = _len(p0, pA)
        lB = _len(pA, pB)
        lC = _len(pB, pC)

        dA = _dir(p0, pA)
        dB = _dir(pA, pB)
        dC = _dir(pB, pC)

        # ── R1: A und C gleiche Richtung ──────────────────────────────
        if dA != 0 and dC != 0 and dA != dC:
            violations.append(RuleViolation(
                "EW_ABC_R1",
                "Welle A und C müssen in dieselbe Richtung zeigen.",
                "error", wave_index=3))

        # ── R2: B entgegen A ──────────────────────────────────────────
        if dB != 0 and dA != 0 and dB == dA:
            violations.append(RuleViolation(
                "EW_ABC_R2",
                "Welle B muss entgegen Welle A laufen.",
                "warning", wave_index=2))

        # ── R3: B darf A-Hoch/Tief nicht überschreiten (Zigzag-Regel) ─
        if dA == 1 and pB[1] >= pA[1]:
            violations.append(RuleViolation(
                "EW_ABC_R3",
                "Welle B überschreitet das Hoch von Welle A — unzulässig.",
                "error", wave_index=2,
                detail=f"A_high={pA[1]:.5f}  B_high={pB[1]:.5f}"))
        elif dA == -1 and pB[1] <= pA[1]:
            violations.append(RuleViolation(
                "EW_ABC_R3",
                "Welle B unterschreitet das Tief von Welle A — unzulässig.",
                "error", wave_index=2,
                detail=f"A_low={pA[1]:.5f}  B_low={pB[1]:.5f}"))

        # ── Muster-Klassifikation ──────────────────────────────────────
        if lA > 1e-10:
            retrace_b = lB / lA

            # Zigzag: B retraciert 38,2–79%, C ≈ 61,8–161,8% von A
            if 0.382 <= retrace_b <= 0.786:
                pattern = "Zigzag"
                suggestions.append(
                    f"💡 Zigzag: Welle B retraciert {retrace_b:.1%} von A — klassisch.")

            # Flat: B retraciert 80–105%
            elif 0.80 <= retrace_b <= 1.05:
                pattern = "Flat"
                suggestions.append(
                    f"💡 Flat: Welle B retraciert {retrace_b:.1%} von A.")
                if lC > 1e-10 and _ratio_ok(lC, lA, 1.0, _TOL_TIGHT):
                    suggestions.append("💡 Regular Flat: C ≈ A.")
                elif lC > 1e-10 and lC > lA * 1.1:
                    pattern = "Expanded Flat"
                    suggestions.append("💡 Expanded Flat: C > A — häufige Variante.")

            # Irregular/Running: B > 105% von A
            elif retrace_b > 1.05:
                pattern = "Irregular Flat"
                suggestions.append(
                    f"💡 Irregular Flat: Welle B = {retrace_b:.1%} von A — B überschreitet Start.")

            # C / A Verhältnis
            if lA > 1e-10 and lC > 1e-10:
                r_ca = lC / lA
                fib = _near_fib(r_ca, (0.618, 1.0, 1.272, 1.618, 2.0), _TOL_TIGHT)
                if fib:
                    suggestions.append(
                        f"💡 Welle C = {fib:.3f}× Welle A — Fibonacci-Verhältnis.")

            # C-Ziel-Warnung: zu kurz
            if lC < lA * 0.382:
                violations.append(RuleViolation(
                    "EW_ABC_R4",
                    "Welle C ist sehr kurz (<38,2% von A) — ungewöhnlich.",
                    "warning", wave_index=3,
                    detail=f"LC={lC:.5f}  LA={lA:.5f}  Ratio={lC/lA:.1%}"))

        is_valid = not any(v.severity == "error" for v in violations)
        confidence = max(0, 100 - _confidence_penalty(violations))
        return ValidationResult(is_valid=is_valid, kind=kind,
                                violations=violations, suggestions=suggestions,
                                confidence=confidence, pattern=pattern)

    # ------------------------------------------------------------------
    # WXY-KORREKTUR (0-W-X-Y) — Double Three
    # ------------------------------------------------------------------
    def _validate_wxy(self, kind: str,
                       pts: List[Tuple]) -> ValidationResult:
        violations: List[RuleViolation] = []
        suggestions: List[str] = []

        p0, pW, pX, pY = pts[:4]

        lW = _len(p0, pW)
        lX = _len(pW, pX)
        lY = _len(pX, pY)

        dW = _dir(p0, pW)
        dX = _dir(pW, pX)
        dY = _dir(pX, pY)

        # ── R1: W und Y gleiche Richtung ──────────────────────────────
        if dW != 0 and dY != 0 and dW != dY:
            violations.append(RuleViolation(
                "EW_WXY_R1",
                "Wellen W und Y müssen in dieselbe Richtung zeigen.",
                "error", wave_index=3))

        # ── R2: X entgegen W ──────────────────────────────────────────
        if dX != 0 and dW != 0 and dX == dW:
            violations.append(RuleViolation(
                "EW_WXY_R2",
                "Verbindungswelle X muss entgegen W verlaufen.",
                "warning", wave_index=2))

        # ── R3: X retraciert nicht mehr als 100% von W ────────────────
        if dW == 1 and pX[1] <= p0[1]:
            violations.append(RuleViolation(
                "EW_WXY_R3",
                "Verbindungswelle X unterschreitet den Start von W — unzulässig.",
                "error", wave_index=2,
                detail=f"Start={p0[1]:.5f}  X_low={pX[1]:.5f}"))
        elif dW == -1 and pX[1] >= p0[1]:
            violations.append(RuleViolation(
                "EW_WXY_R3",
                "Verbindungswelle X überschreitet den Start von W — unzulässig.",
                "error", wave_index=2,
                detail=f"Start={p0[1]:.5f}  X_high={pX[1]:.5f}"))

        # ── Fibonacci: Y / W Verhältnis ───────────────────────────────
        if lW > 1e-10 and lY > 1e-10:
            r_yw = lY / lW
            fib = _near_fib(r_yw, (0.618, 1.0, 1.272, 1.618), _TOL_NORMAL)
            if fib:
                suggestions.append(
                    f"💡 Welle Y = {fib:.3f}× Welle W — Fibonacci-Verhältnis.")
            else:
                violations.append(RuleViolation(
                    "EW_WXY_R4",
                    f"Welle Y ({r_yw:.2f}× W) liegt auf keinem bekannten Fibonacci-Niveau.",
                    "info", wave_index=3))

        # X retraciert W vollständig? (running correction wenn <38%)
        if lW > 1e-10 and lX > 1e-10:
            retrace_x = lX / lW
            if retrace_x < 0.236:
                violations.append(RuleViolation(
                    "EW_WXY_R5",
                    f"Verbindungswelle X retraciert nur {retrace_x:.1%} von W — sehr flach.",
                    "warning", wave_index=2))
            elif retrace_x > 1.0:
                suggestions.append("💡 Running Correction: X > W.")

        is_valid = not any(v.severity == "error" for v in violations)
        confidence = max(0, 100 - _confidence_penalty(violations))
        return ValidationResult(is_valid=is_valid, kind=kind,
                                violations=violations, suggestions=suggestions,
                                confidence=confidence)

    # ------------------------------------------------------------------
    # WXYXZ (0-W-X-Y-X-Z) — Triple Three
    # ------------------------------------------------------------------
    def _validate_wxyxz(self, kind: str,
                         pts: List[Tuple]) -> ValidationResult:
        violations: List[RuleViolation] = []
        suggestions: List[str] = []

        p0, pW, pX1, pY, pX2, pZ = pts[:6]

        lW  = _len(p0,  pW)
        lX1 = _len(pW,  pX1)
        lY  = _len(pX1, pY)
        lX2 = _len(pY,  pX2)
        lZ  = _len(pX2, pZ)

        dW  = _dir(p0,  pW)
        dX1 = _dir(pW,  pX1)
        dY  = _dir(pX1, pY)
        dX2 = _dir(pY,  pX2)
        dZ  = _dir(pX2, pZ)

        # ── R1: W, Y, Z gleiche Richtung ──────────────────────────────
        dirs = [d for d in (dW, dY, dZ) if d != 0]
        if len(set(dirs)) > 1:
            violations.append(RuleViolation(
                "EW_WXYXZ_R1",
                "W, Y und Z müssen alle in dieselbe Richtung zeigen.",
                "error"))

        # ── R2/R3: X1 und X2 entgegen ihren Vorgänger-Wellen ─────────
        for xi, dxi, dref, label, wave_idx in [
            (lX1, dX1, dW,  "X1", 2),
            (lX2, dX2, dY,  "X2", 4),
        ]:
            if dxi != 0 and dref != 0 and dxi == dref:
                violations.append(RuleViolation(
                    f"EW_WXYXZ_R{wave_idx//2+1}",
                    f"Verbindungswelle {label} muss entgegen der Vorgänger-Welle verlaufen.",
                    "warning", wave_index=wave_idx))

        # ── Fibonacci: Z / W ──────────────────────────────────────────
        if lW > 1e-10 and lZ > 1e-10:
            r = lZ / lW
            fib = _near_fib(r, (0.618, 1.0, 1.618), _TOL_NORMAL)
            if fib:
                suggestions.append(f"💡 Welle Z = {fib:.3f}× Welle W.")

        is_valid = not any(v.severity == "error" for v in violations)
        confidence = max(0, 100 - _confidence_penalty(violations))
        return ValidationResult(is_valid=is_valid, kind=kind,
                                violations=violations, suggestions=suggestions,
                                confidence=confidence)

    # ------------------------------------------------------------------
    # DREIECK (0-A-B-C-D-E) — mit Trendlinien-Konvergenz
    # ------------------------------------------------------------------
    def _validate_triangle(self, kind: str,
                             pts: List[Tuple]) -> ValidationResult:
        violations: List[RuleViolation] = []
        suggestions: List[str] = []
        pattern = ""

        p0, pA, pB, pC, pD, pE = pts[:6]

        lengths = [
            _len(p0, pA), _len(pA, pB), _len(pB, pC),
            _len(pC, pD), _len(pD, pE),
        ]
        lA, lB, lC, lD, lE = lengths
        labels = ["A", "B", "C", "D", "E"]

        # ── R1: Kontrahierend oder expandierend ───────────────────────
        contracting = all(lengths[i] > lengths[i+1] for i in range(4))
        expanding   = all(lengths[i] < lengths[i+1] for i in range(4))

        if contracting:
            pattern = "Contracting Triangle"
            suggestions.append("💡 Kontrahierendes Dreieck — klassisch.")
        elif expanding:
            pattern = "Expanding Triangle"
            suggestions.append("💡 Expandierendes Dreieck — seltener, aber gültig.")
        else:
            # Prüfe ob wenigstens einzelne Regeln verletzt
            for i in range(4):
                if lengths[i] < lengths[i+1] and contracting:
                    violations.append(RuleViolation(
                        "EW_TRI_R1",
                        f"Welle {labels[i+1]} ist länger als {labels[i]} — kontrahierendes Dreieck verletzt.",
                        "warning", wave_index=i+1))
            if not violations:
                violations.append(RuleViolation(
                    "EW_TRI_R1",
                    "Dreieck ist weder kontrahierend noch expandierend — Längen sind ungeordnet.",
                    "warning"))

        # ── R2: Alternierende Richtungen ──────────────────────────────
        wave_pairs = [(p0,pA),(pA,pB),(pB,pC),(pC,pD),(pD,pE)]
        wave_dirs  = [_dir(s, e) for s, e in wave_pairs]
        non_flat   = [d for d in wave_dirs if d != 0]
        if non_flat and not all(non_flat[i] != non_flat[i+1] for i in range(len(non_flat)-1)):
            violations.append(RuleViolation(
                "EW_TRI_R2",
                "Dreieck-Wellen wechseln nicht konsequent die Richtung.",
                "warning"))

        # ── R3: Trendlinien-Konvergenz (nur bei vollständigem Dreieck) ─
        # Obere Trendlinie: A–C–E, Untere: B–D
        if contracting and lA > 1e-10 and lB > 1e-10:
            # Einfacher Check: Hoch(A) > Hoch(C) und Tief(B) < Tief(D) (für Aufwärts-Dreieck)
            d_main = _dir(p0, pA)
            if d_main == 1:   # Aufwärts-Welle A
                highs_converge = pA[1] > pC[1] > pE[1]
                lows_converge  = pB[1] < pD[1]
            else:
                highs_converge = pA[1] < pC[1] < pE[1]
                lows_converge  = pB[1] > pD[1]

            if highs_converge and lows_converge:
                suggestions.append("✅ Trendlinien konvergieren korrekt — symmetrisches Dreieck.")
            elif highs_converge:
                suggestions.append("💡 Obere Trendlinie konvergiert — mögliches absteigendes Dreieck.")
            elif lows_converge:
                suggestions.append("💡 Untere Trendlinie konvergiert — mögliches aufsteigendes Dreieck.")

        # ── R4: E darf A-Extreme nicht überschreiten ──────────────────
        d_first = _dir(p0, pA)
        if d_first == 1 and pE[1] >= pA[1]:
            violations.append(RuleViolation(
                "EW_TRI_R4",
                "Welle E überschreitet das Hoch von Welle A — unzulässig.",
                "error", wave_index=5,
                detail=f"A_high={pA[1]:.5f}  E_high={pE[1]:.5f}"))
        elif d_first == -1 and pE[1] <= pA[1]:
            violations.append(RuleViolation(
                "EW_TRI_R4",
                "Welle E unterschreitet das Tief von Welle A — unzulässig.",
                "error", wave_index=5,
                detail=f"A_low={pA[1]:.5f}  E_low={pE[1]:.5f}"))

        # ── Fibonacci-Verhältnisse im Dreieck ─────────────────────────
        if lA > 1e-10 and lC > 1e-10:
            r = lC / lA
            fib = _near_fib(r, (0.618, 0.786), _TOL_NORMAL)
            if fib:
                suggestions.append(f"💡 C = {fib:.3f}× A — typisch für Dreiecke.")
        if lC > 1e-10 and lE > 1e-10:
            r = lE / lC
            fib = _near_fib(r, (0.618, 0.786), _TOL_NORMAL)
            if fib:
                suggestions.append(f"💡 E = {fib:.3f}× C — Fibonacci-Verhältnis.")

        is_valid = not any(v.severity == "error" for v in violations)
        confidence = max(0, 100 - _confidence_penalty(violations))
        return ValidationResult(is_valid=is_valid, kind=kind,
                                violations=violations, suggestions=suggestions,
                                confidence=confidence, pattern=pattern)

    # ------------------------------------------------------------------
    # DIAGONAL (ew_ld / ew_ed) — Leading vs Ending
    # ------------------------------------------------------------------
    def _validate_diagonal(self, kind: str,
                             pts: List[Tuple]) -> ValidationResult:
        violations: List[RuleViolation] = []
        suggestions: List[str] = []
        pattern = ""

        p0, p1, p2, p3, p4, p5 = pts[:6]

        l1 = _len(p0, p1)
        l2 = _len(p1, p2)
        l3 = _len(p2, p3)
        l4 = _len(p3, p4)
        l5 = _len(p4, p5)

        d_impulse = _dir(p0, p1)
        is_leading = (kind == "ew_ld")

        # ── R1: Welle 2 darf Start nicht überschreiten ────────────────
        if d_impulse == 1 and p2[1] <= p0[1]:
            violations.append(RuleViolation(
                "EW_DIAG_R1",
                "Welle 2 unterschreitet den Startpunkt — auch in Diagonals nicht erlaubt.",
                "error", wave_index=2))
        elif d_impulse == -1 and p2[1] >= p0[1]:
            violations.append(RuleViolation(
                "EW_DIAG_R1",
                "Welle 2 überschreitet den Startpunkt — auch in Diagonals nicht erlaubt.",
                "error", wave_index=2))

        # ── R2: Welle 3 nicht die kürzeste ────────────────────────────
        if l3 < l1 and l3 < l5:
            violations.append(RuleViolation(
                "EW_DIAG_R2",
                "Welle 3 ist kürzer als 1 UND 5 — Welle 3 darf nie die kürzeste sein.",
                "error", wave_index=3))

        # ── R3: Richtungs-Konsistenz 1,3,5 ───────────────────────────
        dirs_135 = [d for d in [_dir(p0,p1), _dir(p2,p3), _dir(p4,p5)] if d != 0]
        if len(set(dirs_135)) > 1:
            violations.append(RuleViolation(
                "EW_DIAG_R3",
                "Wellen 1, 3 und 5 zeigen nicht in dieselbe Richtung.",
                "warning"))

        # ── R4: Überlappung Welle 1 und 4 (Pflicht bei Diagonals) ─────
        if d_impulse == 1 and p4[1] > p1[1]:
            violations.append(RuleViolation(
                "EW_DIAG_R4",
                "Welle 4 überschneidet Welle 1 NICHT — bei Diagonals ist Überlappung Pflicht.",
                "error", wave_index=4,
                detail=f"p1_high={p1[1]:.5f}  p4_low={p4[1]:.5f}"))
        elif d_impulse == -1 and p4[1] < p1[1]:
            violations.append(RuleViolation(
                "EW_DIAG_R4",
                "Welle 4 überschneidet Welle 1 NICHT — bei Diagonals ist Überlappung Pflicht.",
                "error", wave_index=4))

        # ── R5: Kontrahierend vs Expandierend ─────────────────────────
        contracting = l1 > l3 > l5 and l2 > l4
        expanding   = l1 < l3 < l5 and l2 < l4

        if is_leading:
            if not contracting and not expanding:
                violations.append(RuleViolation(
                    "EW_DIAG_R5",
                    "Leading Diagonal sollte kontrahierend oder expandierend sein.",
                    "warning"))
            elif contracting:
                pattern = "Leading Diagonal (contracting)"
                suggestions.append("✅ Kontrahierende Leading Diagonal — klassisch.")
            else:
                pattern = "Leading Diagonal (expanding)"
                suggestions.append("💡 Expandierende Leading Diagonal — seltener.")
        else:  # Ending Diagonal
            if not contracting:
                violations.append(RuleViolation(
                    "EW_DIAG_R5",
                    "Ending Diagonal muss kontrahierend sein (l1>l3>l5, l2>l4).",
                    "warning",
                    detail=f"L1={l1:.5f} L3={l3:.5f} L5={l5:.5f}"))
            else:
                pattern = "Ending Diagonal (contracting)"
                suggestions.append("✅ Kontrahierende Ending Diagonal — korrekt.")

        # ── Fibonacci-Verhältnisse ────────────────────────────────────
        if l1 > 1e-10:
            fib = _near_fib(l3 / l1, (0.618, 1.0), _TOL_NORMAL)
            if fib:
                suggestions.append(f"💡 Welle 3 = {fib:.3f}× Welle 1.")
            fib5 = _near_fib(l5 / l1, (0.382, 0.618, 1.0), _TOL_NORMAL)
            if fib5:
                suggestions.append(f"💡 Welle 5 = {fib5:.3f}× Welle 1.")

        suggestions.append(
            f"ℹ️ {'Leading' if is_leading else 'Ending'} Diagonal: "
            "Überlappung von Welle 1 und 4 ist hier Pflicht.")

        is_valid = not any(v.severity == "error" for v in violations)
        confidence = max(0, 100 - _confidence_penalty(violations))
        return ValidationResult(is_valid=is_valid, kind=kind,
                                violations=violations, suggestions=suggestions,
                                confidence=confidence, pattern=pattern)

    # ------------------------------------------------------------------
    # TIME-PRICE CONFLUENCE — VORWÄRTS-PROJEKTION
    # ------------------------------------------------------------------
    def calculate_confluence(self,
                             wave_1: Tuple[float, float, float, float],
                             current_p: float,
                             current_t: float) -> int:
        """
        Prüft, ob der aktuelle Punkt (current_t, current_p) in einer
        Fibo-Konfluenzzone liegt, die aus Welle 1 (Referenzwelle) projiziert wird.

        Konzept:
          • Preis-Ziele:  p_end + price_dist × {0.618, 1.0, 1.618, 2.618}
            → typische Welle-3/C-Extensionsziele ab Ende von Welle 1
          • Zeit-Ziele:   t_end + time_dist × {0.618, 1.0, 1.618}
            → erwartete Ankunftszeit auf Golden-Ratio-Basis
          Treffer-Fenster wird über CONF_TOLERANCE_PRICE / _TIME aus
          constants.py bezogen; Fallback auf eingebaute Defaults.

        Args:
            wave_1:    (t_start, p_start, t_end, p_end) der Referenzwelle
            current_p: aktueller Preis des zu prüfenden Punktes
            current_t: aktueller Timestamp des zu prüfenden Punktes

        Returns:
            int  0–100:
              40  – nur Preis-Treffer
              40  – nur Zeit-Treffer
              100 – beides trifft (40+40+20 Bonus)
              0   – kein Treffer
        """
        try:
            from core.constants import CONF_TOLERANCE_PRICE, CONF_TOLERANCE_TIME
        except ImportError:
            CONF_TOLERANCE_PRICE = 0.015
            CONF_TOLERANCE_TIME  = 0.05

        t_start, p_start, t_end, p_end = wave_1
        price_dist = abs(p_end - p_start)
        time_dist  = abs(t_end  - t_start)

        if price_dist < 1e-10 or time_dist < 1e-10:
            return 0

        # Vorwärts-Projektionsziele ab Wellenende
        price_targets = [p_end + price_dist * f for f in (0.618, 1.0, 1.618, 2.618)]
        time_targets  = [t_end + time_dist  * f for f in (0.618, 1.0, 1.618)]

        price_tol = price_dist * CONF_TOLERANCE_PRICE
        time_tol  = time_dist  * CONF_TOLERANCE_TIME

        is_price_hit = any(abs(t - current_p) <= price_tol for t in price_targets)
        is_time_hit  = any(abs(t - current_t) <= time_tol  for t in time_targets)

        score = 0
        if is_price_hit: score += 40
        if is_time_hit:  score += 40
        if is_price_hit and is_time_hit: score += 20   # Bonus: echte Zone
        return score

    # ------------------------------------------------------------------
    # TIME-PRICE CONFLUENCE SCORE (Rückblickend — Verhältnisanalyse)
    # ------------------------------------------------------------------
    def check_confluence(self, points: List[Tuple[float, float]]) -> float:
        """
        Berechnet einen Confluence-Score (0–100) basierend auf
        Preis- UND Zeit-Fibonacci-Verhältnissen (W3 zu W1).

        Verwendung:
            score = validator.check_confluence(obj.points)
            obj.extra["confidence"] = score

        Args:
            points: Mindestens 4 Punkte [(t, p), ...] einer EW-Struktur.
                    Index 0/1 = Welle 1, Index 2/3 = Welle 3.

        Returns:
            float: Score 0–100. 50 = neutral, 100 = perfekte Golden-Ratio-Confluence.
        """
        if len(points) < 4:
            return 0.0

        p0, p1, p2, p3 = points[:4]

        # --- Preis-Fibonacci (W3 / W1) ---
        w1_price = abs(p1[1] - p0[1])
        w3_price = abs(p3[1] - p2[1])
        ratio_price = w3_price / w1_price if w1_price > 1e-10 else 0.0

        # --- Zeit-Fibonacci (Dauer W3 / Dauer W1) ---
        w1_time = abs(p1[0] - p0[0])
        w3_time = abs(p3[0] - p2[0])
        ratio_time = w3_time / w1_time if w1_time > 1e-10 else 0.0

        score = 50.0

        # Bonus Preis: Golden Ratio ±7 %
        if 1.58 <= ratio_price <= 1.65:
            score += 25.0
        # Bonus Preis: 2.618-Extension ±8 %
        elif 2.55 <= ratio_price <= 2.69:
            score += 15.0
        # Bonus Preis: 1.272 (sqrt(1.618)) ±8 %
        elif 1.22 <= ratio_price <= 1.32:
            score += 10.0

        # Bonus Zeit: Golden Ratio ±8 %
        if 1.55 <= ratio_time <= 1.68:
            score += 25.0
        # Bonus Zeit: 1.0 (gleich lang) ±10 %
        elif 0.90 <= ratio_time <= 1.10:
            score += 10.0

        return min(100.0, score)


# ---------------------------------------------------------------------------
# Singleton
# ---------------------------------------------------------------------------
_validator_instance: WaveValidator = WaveValidator()

def get_validator() -> WaveValidator:
    return _validator_instance
