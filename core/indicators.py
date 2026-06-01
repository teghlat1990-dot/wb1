"""
Indikatoren für WaveBasis Pro
RSI und Volumen Indikatoren
"""

import numpy as np
from typing import List, Optional
from dataclasses import dataclass

@dataclass
class IndicatorData:
    """Datenstruktur für Indikatoren"""
    name: str
    values: List[float]
    timestamps: List[float]
    color: str
    visible: bool = True

class RSIIndicator:
    """Relative Strength Index Indikator"""
    
    def __init__(self, period: int = 14):
        self.period = period
        self.name = f"RSI({period})"
        self.color = "#FF6B6B"
        self.data: Optional[IndicatorData] = None
    
    def calculate(self, closes: List[float], timestamps: List[float]) -> IndicatorData:
        """Berechnet RSI Werte"""
        if len(closes) < self.period + 1:
            return IndicatorData(self.name, [], timestamps, self.color)
        
        deltas = np.diff(closes)
        gains = np.where(deltas > 0, deltas, 0)
        losses = np.where(deltas < 0, -deltas, 0)
        
        avg_gain = np.mean(gains[:self.period])
        avg_loss = np.mean(losses[:self.period])
        
        rsi_values = []
        
        for i in range(self.period, len(deltas)):
            if avg_loss < 1e-10:
                rsi = 100
            elif avg_gain < 1e-10:
                rsi = 0
            else:
                rs = avg_gain / avg_loss
                rsi = 100 - (100 / (1 + rs))
            
            rsi_values.append(rsi)
            
            # Update averages
            avg_gain = (avg_gain * (self.period - 1) + gains[i]) / self.period
            avg_loss = (avg_loss * (self.period - 1) + losses[i]) / self.period
        
        # deltas hat N-1 Einträge. Schleife range(period, len(deltas)) = N-1-period Werte.
        # timestamps[period+1:] hat ebenfalls N-1-period Einträge → Längen stimmen exakt.
        return IndicatorData(
            self.name,
            rsi_values,
            timestamps[self.period + 1:],
            self.color
        )

class VolumeIndicator:
    """Volumen Indikator"""
    
    def __init__(self):
        self.name = "Volume"
        self.color = "#4ECDC4"
        self.data: Optional[IndicatorData] = None
    
    def calculate(self, volumes: List[float], timestamps: List[float]) -> IndicatorData:
        """Berechnet Volumen Werte"""
        if len(volumes) != len(timestamps):
            return IndicatorData(self.name, [], timestamps, self.color)
        
        return IndicatorData(
            self.name,
            volumes,
            timestamps,
            self.color
        )

class MovingAverageIndicator:
    """Moving Average Indikator"""
    
    def __init__(self, period: int = 20, ma_type: str = "SMA"):
        self.period = period
        self.ma_type = ma_type
        self.name = f"{ma_type}({period})"
        self.color = "#95E1D3"
        self.data: Optional[IndicatorData] = None
    
    def calculate(self, closes: List[float], timestamps: List[float]) -> IndicatorData:
        """Berechnet Moving Average Werte"""
        if len(closes) < self.period:
            return IndicatorData(self.name, [], timestamps, self.color)
        
        if self.ma_type == "SMA":
            values = []
            for i in range(self.period - 1, len(closes)):
                avg = np.mean(closes[i - self.period + 1:i + 1])
                values.append(avg)
            
            return IndicatorData(
                self.name,
                values,
                timestamps[self.period - 1:],
                self.color
            )
        
        elif self.ma_type == "EMA":
            values = []
            multiplier = 2 / (self.period + 1)
            ema = closes[0]
            
            for i in range(len(closes)):
                if i == 0:
                    ema = closes[0]
                else:
                    ema = (closes[i] * multiplier) + (ema * (1 - multiplier))
                
                if i >= self.period - 1:
                    values.append(ema)
            
            return IndicatorData(
                self.name,
                values,
                timestamps[self.period - 1:],
                self.color
            )
        
        return IndicatorData(self.name, [], timestamps, self.color)

class BollingerBandsIndicator:
    """Bollinger Bands Indikator"""
    
    def __init__(self, period: int = 20, std_dev: float = 2.0):
        self.period = period
        self.std_dev = std_dev
        self.name = f"BB({period},{std_dev})"
        self.upper_color = "#FF6B6B"
        self.middle_color = "#4ECDC4"
        self.lower_color = "#FF6B6B"
        self.upper_data: Optional[IndicatorData] = None
        self.middle_data: Optional[IndicatorData] = None
        self.lower_data: Optional[IndicatorData] = None
    
    @property
    def upper(self):
        return self.upper_data

    @property
    def middle(self):
        return self.middle_data

    @property
    def lower(self):
        return self.lower_data

    def calculate(self, closes: List[float], timestamps: List[float]):
        """Berechnet Bollinger Bands"""
        if len(closes) < self.period:
            return None, None, None
        
        upper_values = []
        middle_values = []
        lower_values = []
        
        for i in range(self.period - 1, len(closes)):
            window = closes[i - self.period + 1:i + 1]
            middle = np.mean(window)
            std = np.std(window)
            
            upper_values.append(middle + (self.std_dev * std))
            middle_values.append(middle)
            lower_values.append(middle - (self.std_dev * std))
        
        upper_data = IndicatorData(
            f"{self.name}_Upper",
            upper_values,
            timestamps[self.period - 1:],
            self.upper_color
        )
        
        middle_data = IndicatorData(
            f"{self.name}_Middle",
            middle_values,
            timestamps[self.period - 1:],
            self.middle_color
        )
        
        lower_data = IndicatorData(
            f"{self.name}_Lower",
            lower_values,
            timestamps[self.period - 1:],
            self.lower_color
        )
        
        self.upper_data  = upper_data
        self.middle_data = middle_data
        self.lower_data  = lower_data
        return upper_data, middle_data, lower_data

class IndicatorManager:
    """Manager für alle Indikatoren"""
    
    def __init__(self):
        self.indicators = {}
        self._active_names: list = []   # intern — Liste der aktiven Namen
    
    def add_indicator(self, name: str, indicator):
        """Fügt einen Indikator hinzu"""
        self.indicators[name] = indicator
    
    def active_indicators(self) -> list:
        """Gibt alle aktiven Indikator-Objekte zurück (Methode für chart_renderer)."""
        return [self.indicators[n] for n in self._active_names
                if n in self.indicators]

    def calculate_all(self, candles):
        """Berechnet alle aktiven Indikatoren"""
        if not candles:
            return

        closes     = [c.close for c in candles]
        timestamps = [c.timestamp for c in candles]
        volumes    = [getattr(c, 'volume', 0.0) for c in candles]

        for name in self._active_names:
            if name not in self.indicators:
                continue
            indicator = self.indicators[name]

            if isinstance(indicator, BollingerBandsIndicator):
                upper, middle, lower = indicator.calculate(closes, timestamps)
                indicator.upper_data  = upper
                indicator.middle_data = middle
                indicator.lower_data  = lower
                if upper:  self.indicators[f"{name}_Upper"]  = upper
                if middle: self.indicators[f"{name}_Middle"] = middle
                if lower:  self.indicators[f"{name}_Lower"]  = lower
            elif isinstance(indicator, VolumeIndicator):
                indicator.data = indicator.calculate(volumes, timestamps)
            else:
                indicator.data = indicator.calculate(closes, timestamps)
    
    def get_indicator_data(self, name: str):
        """Holt Indikator-Daten"""
        if name not in self.indicators:
            return None
        entry = self.indicators[name]
        if isinstance(entry, IndicatorData):
            return entry
        return getattr(entry, 'data', None)
    
    def toggle_indicator(self, name: str):
        """Schaltet Indikator ein/aus"""
        if name in self._active_names:
            self._active_names.remove(name)
        else:
            self._active_names.append(name)
    
    def is_active(self, name: str) -> bool:
        """Prüft ob Indikator aktiv ist"""
        return name in self._active_names
