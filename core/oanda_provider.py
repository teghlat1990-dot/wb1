"""core/oanda_provider.py

Stable import path expected by ui/main_window.py:
    from core.oanda_provider import OandaV20HistoricalProvider

This file re-exports the implementation from data.oanda_provider if present,
otherwise provides a clear stub.
"""

from __future__ import annotations

try:
    # Your project already has this (from your earlier scan)
    from data.oanda_provider import OandaV20HistoricalProvider  # type: ignore
except Exception as e:
    class OandaV20HistoricalProvider:  # type: ignore
        def __init__(self, *args, **kwargs):
            raise RuntimeError(
                "OandaV20HistoricalProvider not available. "
                "Underlying import failed: " + repr(e)
            )

        def fetch_candles(self, symbol: str, tf: str, t_start=None, t_end=None, limit: int = 2000):
            raise RuntimeError("OandaV20HistoricalProvider.fetch_candles() not available.")
