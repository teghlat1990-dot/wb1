"""
core/backtest_engine.py — Backtesting-Engine für WaveBasis Pro

DESIGN-REGEL:
  ✓  Nur reine Candle-Daten als Eingabe — kein PyQt, kein UI
  ✓  Strategien als austauschbare Klassen (Strategy-Pattern)
  ✓  Gibt BacktestResult zurück — vollständig serialisierbar
  ✗  Keine DrawingObject-Kenntnis
  ✗  Keine Netzwerk-Verbindungen

Enthaltene Strategien:
  FiboRetracementStrategy  – Kauft an 38.2/50/61.8% Retracement nach Swing-Hoch
  EWImpulseStrategy        – Kauft nach erkannter Welle-2-Korrektur (EW-Kandidat)
  BreakoutStrategy         – Kauft Ausbruch über N-Perioden-Hoch
  MACrossStrategy          – Klassisches Moving-Average-Crossover (SMA)

Aufgerufen von ui/backtest_widget.py.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import List, Optional, Dict, Any


# ---------------------------------------------------------------------------
# Datenklassen
# ---------------------------------------------------------------------------

@dataclass
class Trade:
    """Ein einzelner abgeschlossener Trade."""
    entry_idx:   int
    exit_idx:    int
    entry_price: float
    exit_price:  float
    direction:   str        # "long" | "short"
    size:        float      # Lot-Größe (1.0 = 1 Einheit)
    pnl:         float      # realisierter Gewinn/Verlust in Preis-Einheiten
    pnl_pct:     float      # in Prozent
    exit_reason: str        # "tp" | "sl" | "eod" | "signal"
    bars_held:   int

    @property
    def is_winner(self) -> bool:
        return self.pnl > 0


@dataclass
class BacktestResult:
    """Gesamtergebnis eines Backtests."""
    strategy_name: str
    symbol:        str
    timeframe:     str
    n_candles:     int
    trades:        List[Trade]       = field(default_factory=list)

    # Aggregierte Kennzahlen (werden von _calculate() gefüllt)
    total_pnl:       float = 0.0
    total_pnl_pct:   float = 0.0
    win_rate:        float = 0.0
    avg_win:         float = 0.0
    avg_loss:        float = 0.0
    profit_factor:   float = 0.0
    max_drawdown:    float = 0.0
    max_drawdown_pct: float = 0.0
    sharpe:          float = 0.0
    n_trades:        int   = 0
    n_wins:          int   = 0
    n_losses:        int   = 0
    avg_bars_held:   float = 0.0

    # Equity-Kurve (für Chart)
    equity_curve:    List[float] = field(default_factory=list)

    def calculate(self) -> None:
        """Berechnet alle Kennzahlen aus self.trades."""
        if not self.trades:
            return

        self.n_trades  = len(self.trades)
        wins   = [t for t in self.trades if t.is_winner]
        losses = [t for t in self.trades if not t.is_winner]

        self.n_wins   = len(wins)
        self.n_losses = len(losses)
        self.win_rate = self.n_wins / self.n_trades if self.n_trades else 0.0

        self.total_pnl     = sum(t.pnl for t in self.trades)
        self.total_pnl_pct = sum(t.pnl_pct for t in self.trades)

        self.avg_win  = (sum(t.pnl for t in wins)   / len(wins))   if wins   else 0.0
        self.avg_loss = (sum(t.pnl for t in losses) / len(losses)) if losses else 0.0

        gross_profit = sum(t.pnl for t in wins)
        gross_loss   = abs(sum(t.pnl for t in losses))
        self.profit_factor = (gross_profit / gross_loss) if gross_loss > 1e-10 else float("inf")

        self.avg_bars_held = sum(t.bars_held for t in self.trades) / self.n_trades

        # Equity-Kurve + Max Drawdown
        equity  = 0.0
        peak    = 0.0
        max_dd  = 0.0
        curve   = [0.0]
        for t in self.trades:
            equity += t.pnl
            curve.append(equity)
            if equity > peak:
                peak = equity
            dd = peak - equity
            if dd > max_dd:
                max_dd = dd

        self.equity_curve    = curve
        self.max_drawdown    = max_dd
        self.max_drawdown_pct = (max_dd / peak * 100) if peak > 1e-10 else 0.0

        # Sharpe (vereinfacht: mean/std der Trade-PnLs × sqrt(252))
        pnls = [t.pnl_pct for t in self.trades]
        if len(pnls) > 1:
            mean = sum(pnls) / len(pnls)
            std  = math.sqrt(sum((p - mean) ** 2 for p in pnls) / len(pnls))
            self.sharpe = (mean / std * math.sqrt(252)) if std > 1e-10 else 0.0

    def summary_lines(self) -> List[str]:
        """Gibt Zusammenfassung als Liste von Strings zurück (für UI)."""
        pf = f"{self.profit_factor:.2f}" if self.profit_factor != float("inf") else "∞"
        return [
            f"Trades:          {self.n_trades}",
            f"Win-Rate:        {self.win_rate:.1%}",
            f"Gewinner:        {self.n_wins}",
            f"Verlierer:       {self.n_losses}",
            f"Gesamt PnL:      {self.total_pnl:+.5f}",
            f"Ø Gewinn:        {self.avg_win:+.5f}",
            f"Ø Verlust:       {self.avg_loss:+.5f}",
            f"Profit-Faktor:   {pf}",
            f"Max Drawdown:    {self.max_drawdown:.5f}  ({self.max_drawdown_pct:.1f}%)",
            f"Sharpe-Ratio:    {self.sharpe:.2f}",
            f"Ø Bars gehalten: {self.avg_bars_held:.1f}",
        ]


# ---------------------------------------------------------------------------
# Basis-Strategie
# ---------------------------------------------------------------------------

class BaseStrategy:
    """Abstrakte Basis — alle Strategien erben hiervon."""

    name:        str = "Base"
    description: str = ""

    def __init__(self, tp_pct: float = 2.0, sl_pct: float = 1.0,
                 max_bars: int = 50):
        self.tp_pct   = tp_pct    # Take-Profit in %
        self.sl_pct   = sl_pct    # Stop-Loss in %
        self.max_bars = max_bars  # maximale Haltedauer

    def generate_signals(self, candles: list) -> List[Dict[str, Any]]:
        """
        Gibt Liste von Signalen zurück:
        [{"idx": int, "direction": "long"|"short", "price": float}, ...]
        """
        raise NotImplementedError

    def run(self, candles: list, symbol: str = "",
            timeframe: str = "") -> BacktestResult:
        """Führt den Backtest durch und gibt BacktestResult zurück."""
        signals = self.generate_signals(candles)
        trades  = self._simulate(candles, signals)
        result  = BacktestResult(
            strategy_name=self.name,
            symbol=symbol,
            timeframe=timeframe,
            n_candles=len(candles),
            trades=trades,
        )
        result.calculate()
        return result

    def _simulate(self, candles: list,
                  signals: List[Dict]) -> List[Trade]:
        """Simuliert alle Trades mit TP/SL/MaxBars."""
        trades = []
        active: Optional[Dict] = None

        for i, c in enumerate(candles):
            # Offenen Trade verwalten
            if active:
                entry   = active["price"]
                dir_    = active["direction"]
                entry_i = active["idx"]

                if dir_ == "long":
                    tp = entry * (1 + self.tp_pct / 100)
                    sl = entry * (1 - self.sl_pct / 100)
                    hit_tp = c.high >= tp
                    hit_sl = c.low  <= sl
                else:
                    tp = entry * (1 - self.tp_pct / 100)
                    sl = entry * (1 + self.sl_pct / 100)
                    hit_tp = c.low  <= tp
                    hit_sl = c.high >= sl

                bars = i - entry_i
                exit_price  = None
                exit_reason = None

                if hit_sl and hit_tp:
                    # Beide in gleicher Kerze — konservativ: SL zuerst
                    exit_price  = sl
                    exit_reason = "sl"
                elif hit_tp:
                    exit_price  = tp
                    exit_reason = "tp"
                elif hit_sl:
                    exit_price  = sl
                    exit_reason = "sl"
                elif bars >= self.max_bars:
                    exit_price  = c.close
                    exit_reason = "eod"

                if exit_price is not None:
                    if dir_ == "long":
                        pnl = exit_price - entry
                    else:
                        pnl = entry - exit_price
                    pnl_pct = pnl / entry * 100

                    trades.append(Trade(
                        entry_idx=entry_i,
                        exit_idx=i,
                        entry_price=entry,
                        exit_price=exit_price,
                        direction=dir_,
                        size=1.0,
                        pnl=pnl,
                        pnl_pct=pnl_pct,
                        exit_reason=exit_reason,
                        bars_held=bars,
                    ))
                    active = None

            # Neues Signal (nur wenn kein offener Trade)
            if not active:
                for sig in signals:
                    if sig["idx"] == i:
                        active = sig
                        break

        return trades


# ---------------------------------------------------------------------------
# Strategie 1: Fibonacci-Retracement
# ---------------------------------------------------------------------------

class FiboRetracementStrategy(BaseStrategy):
    """
    Kauft nach einem Swing-Hoch wenn der Preis auf ein
    Fibonacci-Retracement-Level zurückfällt (38.2%, 50%, 61.8%).
    """
    name        = "Fibo Retracement"
    description = ("Kauft an 38,2%-, 50%- oder 61,8%-Retracement nach "
                   "einem Swing-Hoch. Stop unter dem Swing-Tief.")

    def __init__(self, swing_window: int = 10, fib_levels=None,
                 tp_pct: float = 2.0, sl_pct: float = 1.0,
                 max_bars: int = 50):
        super().__init__(tp_pct, sl_pct, max_bars)
        self.swing_window = swing_window
        self.fib_levels   = fib_levels or [0.382, 0.500, 0.618]

    def generate_signals(self, candles: list) -> List[Dict]:
        signals = []
        n = len(candles)

        for i in range(self.swing_window * 2, n - 1):
            # Letztes Swing-Hoch finden
            window = candles[i - self.swing_window: i]
            swing_high_idx = max(range(len(window)), key=lambda k: window[k].high)
            swing_high = window[swing_high_idx].high

            # Swing-Tief seit dem Hoch
            low_since_high = min(c.low for c in candles[i - self.swing_window: i + 1])

            move = swing_high - low_since_high
            if move < 1e-10:
                continue

            # Prüfe ob aktueller Close auf einem Fib-Level liegt
            current = candles[i].close
            for level in self.fib_levels:
                fib_price = swing_high - move * level
                tol = move * 0.05   # 5% Toleranz
                if abs(current - fib_price) <= tol:
                    # Aufwärtstrend bestätigen: Close > SMA20
                    sma_start = max(0, i - 20)
                    sma = sum(c.close for c in candles[sma_start:i+1]) / (i - sma_start + 1)
                    if current >= sma * 0.998:
                        signals.append({
                            "idx":       i + 1,
                            "direction": "long",
                            "price":     candles[i + 1].open if i + 1 < n else current,
                            "fib_level": level,
                        })
                        break
        return signals


# ---------------------------------------------------------------------------
# Strategie 2: Elliott-Wellen Impuls
# ---------------------------------------------------------------------------

class EWImpulseStrategy(BaseStrategy):
    """
    Kauft nach erkannter Welle-2-Korrektur — nutzt die Pattern-Engine
    um EW-Impulskandidaten zu erkennen und am Ende von Welle 2 einzusteigen.
    """
    name        = "EW Impuls W2-Einstieg"
    description = ("Erkennt 5-Wellen-Impulskandidaten und kauft am Ende "
                   "von Welle 2 (erwarteter Beginn von Welle 3).")

    def __init__(self, swing_window: int = 5,
                 tp_pct: float = 3.0, sl_pct: float = 1.5,
                 max_bars: int = 80):
        super().__init__(tp_pct, sl_pct, max_bars)
        self.swing_window = swing_window

    def generate_signals(self, candles: list) -> List[Dict]:
        signals = []
        n = len(candles)

        # Lokale Hochs und Tiefs
        def is_swing_low(i):
            w = self.swing_window
            if i < w or i >= n - w:
                return False
            l = candles[i].low
            return (all(candles[i-j].low >= l for j in range(1, w+1)) and
                    all(candles[i+j].low >= l for j in range(1, w+1)))

        def is_swing_high(i):
            w = self.swing_window
            if i < w or i >= n - w:
                return False
            h = candles[i].high
            return (all(candles[i-j].high <= h for j in range(1, w+1)) and
                    all(candles[i+j].high <= h for j in range(1, w+1)))

        swing_lows  = [i for i in range(n) if is_swing_low(i)]
        swing_highs = [i for i in range(n) if is_swing_high(i)]

        # Suche Muster: Tief → Hoch → Tief (= W0-W1-W2 Kandidat)
        for li in range(len(swing_lows) - 1):
            p0_idx = swing_lows[li]
            # Nächstes Hoch nach p0
            h1_candidates = [h for h in swing_highs if h > p0_idx]
            if not h1_candidates:
                continue
            p1_idx = h1_candidates[0]
            # Nächstes Tief nach p1
            l2_candidates = [l for l in swing_lows if l > p1_idx]
            if not l2_candidates:
                continue
            p2_idx = l2_candidates[0]

            p0 = candles[p0_idx].low
            p1 = candles[p1_idx].high
            p2 = candles[p2_idx].low

            w1_len = p1 - p0
            w2_len = p1 - p2

            if w1_len < 1e-10:
                continue

            # Welle 2 retraciert 38.2% – 78.6% von Welle 1
            retrace = w2_len / w1_len
            if not (0.382 <= retrace <= 0.786):
                continue

            # Welle 2 darf nicht unter Start fallen
            if p2 <= p0:
                continue

            # Signal: einen Candle nach dem W2-Tief einsteigen
            entry_idx = p2_idx + 1
            if entry_idx >= n:
                continue

            signals.append({
                "idx":       entry_idx,
                "direction": "long",
                "price":     candles[entry_idx].open,
                "retrace":   retrace,
            })

        return signals


# ---------------------------------------------------------------------------
# Strategie 3: Breakout
# ---------------------------------------------------------------------------

class BreakoutStrategy(BaseStrategy):
    """
    Kauft Ausbruch über das N-Perioden-Hoch (Donchian Channel).
    """
    name        = "Breakout (Donchian)"
    description = ("Kauft wenn der Preis über das N-Perioden-Hoch ausbricht. "
                   "Klassische Trendfolge-Strategie.")

    def __init__(self, period: int = 20,
                 tp_pct: float = 3.0, sl_pct: float = 1.5,
                 max_bars: int = 60):
        super().__init__(tp_pct, sl_pct, max_bars)
        self.period = period

    def generate_signals(self, candles: list) -> List[Dict]:
        signals = []
        n = len(candles)

        for i in range(self.period, n - 1):
            prev_high = max(c.high for c in candles[i - self.period: i])
            curr      = candles[i]

            # Ausbruch: Close über dem N-Perioden-Hoch der vorherigen Candles
            if curr.close > prev_high:
                # Kein Signal wenn vorherige Candle auch schon ausgebrochen
                prev_slice = candles[max(0, i - self.period - 1): i - 1]
                if not prev_slice:
                    continue
                prev_prev_high = max(c.high for c in prev_slice)
                if candles[i-1].close > prev_prev_high:
                    continue

                signals.append({
                    "idx":       i + 1,
                    "direction": "long",
                    "price":     candles[i + 1].open if i + 1 < n else curr.close,
                })

        return signals


# ---------------------------------------------------------------------------
# Strategie 4: MA-Crossover
# ---------------------------------------------------------------------------

class MACrossStrategy(BaseStrategy):
    """
    Klassisches SMA-Crossover: Kauft wenn schnelle MA über langsame MA kreuzt.
    """
    name        = "SMA Crossover"
    description = ("Kauft wenn SMA(fast) über SMA(slow) kreuzt — "
                   "klassische Trendfolge.")

    def __init__(self, fast: int = 10, slow: int = 30,
                 tp_pct: float = 2.5, sl_pct: float = 1.0,
                 max_bars: int = 60):
        super().__init__(tp_pct, sl_pct, max_bars)
        self.fast = fast
        self.slow = slow

    def _sma(self, candles: list, end: int, period: int) -> Optional[float]:
        start = end - period
        if start < 0:
            return None
        return sum(c.close for c in candles[start:end]) / period

    def generate_signals(self, candles: list) -> List[Dict]:
        signals = []
        n = len(candles)

        for i in range(self.slow + 1, n - 1):
            fast_now  = self._sma(candles, i,     self.fast)
            fast_prev = self._sma(candles, i - 1, self.fast)
            slow_now  = self._sma(candles, i,     self.slow)
            slow_prev = self._sma(candles, i - 1, self.slow)

            if None in (fast_now, fast_prev, slow_now, slow_prev):
                continue

            # Golden Cross: fast kreuzt slow von unten
            if fast_prev <= slow_prev and fast_now > slow_now:
                signals.append({
                    "idx":       i + 1,
                    "direction": "long",
                    "price":     candles[i + 1].open if i + 1 < n else candles[i].close,
                })

            # Death Cross: short-Signal (optional)
            elif fast_prev >= slow_prev and fast_now < slow_now:
                signals.append({
                    "idx":       i + 1,
                    "direction": "short",
                    "price":     candles[i + 1].open if i + 1 < n else candles[i].close,
                })

        return signals


# ---------------------------------------------------------------------------
# Registry — alle verfügbaren Strategien
# ---------------------------------------------------------------------------

STRATEGIES: Dict[str, type] = {
    "fibo_retracement": FiboRetracementStrategy,
    "ew_impulse":       EWImpulseStrategy,
    "breakout":         BreakoutStrategy,
    "ma_cross":         MACrossStrategy,
}


def get_strategy(name: str, **kwargs) -> BaseStrategy:
    cls = STRATEGIES.get(name)
    if cls is None:
        raise ValueError(f"Unbekannte Strategie: {name}")
    return cls(**kwargs)
