"""
core/demo_data.py
-----------------
Dummy-Preisparameter für den Demo-Modus (kein Live-Provider vorhanden).
Ausgelagert aus core/chart_view.py um ChartView schlank zu halten.
"""

from typing import List, Tuple

# (Schlüsselwörter im Symbol, (Basispreis, Noise-Amplitude, Wick-Amplitude))
DUMMY_PRICE_PARAMS: List[Tuple[Tuple[str, ...], Tuple[float, float, float]]] = [
    (("SPX",  "US500",  "SP500"),           (5400.0,  8.0,   4.0  )),
    (("US30", "DOW",    "DJI"),             (39000.0, 80.0,  40.0 )),
    (("NAS",  "USTEC",  "NDX",  "US100"),   (18000.0, 50.0,  25.0 )),
    (("UK100","FTSE"),                       (8000.0,  20.0,  10.0 )),
    (("GER",  "DAX"),                        (18000.0, 50.0,  25.0 )),
    (("GOLD", "XAUUSD"),                     (2300.0,  5.0,   2.5  )),
    (("SILVER","XAGUSD"),                    (27.0,    0.15,  0.07 )),
    (("OIL",  "BRENT",  "WTI"),             (80.0,    0.5,   0.25 )),
    (("BTC",),                               (60000.0, 500.0, 250.0)),
    (("ETH",),                               (3000.0,  30.0,  15.0 )),
    (("JPY",),                               (150.0,   0.3,   0.15 )),
]

DUMMY_PRICE_DEFAULT: Tuple[float, float, float] = (1.1000, 0.0015, 0.0008)


def get_dummy_price_params(symbol: str) -> Tuple[float, float, float]:
    """Gibt (Basispreis, Noise, Wick) für ein Symbol zurück."""
    sym = (symbol or "").upper()
    for keywords, params in DUMMY_PRICE_PARAMS:
        if any(k in sym for k in keywords):
            return params
    return DUMMY_PRICE_DEFAULT
