"""Technical indicators for normalized, chronological OHLCV bars."""
from __future__ import annotations


def enrich(bars: list[dict]) -> list[dict]:
    closes = [float(bar["close"]) for bar in bars]
    ema_values: dict[int, list[float | None]] = {}
    for period in (12, 26):
        values: list[float | None] = [None] * len(closes)
        if len(closes) >= period:
            seed = sum(closes[:period]) / period
            values[period - 1] = seed
            alpha = 2 / (period + 1)
            for index in range(period, len(closes)):
                seed += alpha * (closes[index] - seed)
                values[index] = seed
        ema_values[period] = values

    dif = [None if ema_values[12][i] is None or ema_values[26][i] is None
           else ema_values[12][i] - ema_values[26][i] for i in range(len(bars))]
    first_dif = next((i for i, value in enumerate(dif) if value is not None), len(bars))
    dea: list[float | None] = [None] * len(bars)
    if len(bars) - first_dif >= 9:
        current = sum(dif[first_dif:first_dif + 9]) / 9
        dea[first_dif + 8] = current
        alpha = 2 / 10
        for index in range(first_dif + 9, len(bars)):
            current += alpha * (dif[index] - current)
            dea[index] = current

    for index, bar in enumerate(bars):
        for period in (5, 10, 20):
            bar[f"ma{period}"] = sum(closes[index - period + 1:index + 1]) / period if index + 1 >= period else None
        bar["dif"] = dif[index]
        bar["dea"] = dea[index]
        bar["macd_hist"] = 2 * (dif[index] - dea[index]) if dif[index] is not None and dea[index] is not None else None
    return bars
