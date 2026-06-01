"""
Compatibility shim for WaveBasis Pro.

Some modules import `core.market_data_provider`, but the provider implementation
lives elsewhere after refactors. This file re-exports a provider class with a
stable import path.

AUTO-GENERATED.
"""
from __future__ import annotations

# Try to re-export an existing provider implementation
try:
    from core.capital_provider import CapitalProvider as MarketDataProvider  # type: ignore
except Exception as e:
    # Minimal fallback – keeps app stable and fails with a clear error when used.
    class MarketDataProvider:  # type: ignore
        def __init__(self, *args, **kwargs):
            raise RuntimeError(
                "MarketDataProvider not available. Underlying provider import failed: "
                + repr(e)
            )
