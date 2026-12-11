"""Chartist: reads each pick's daily closes like a chart reader would."""
from __future__ import annotations


def _rsi(c, n=14):
    d = c.diff().dropna()
    if len(d) < n + 1:
        return None
    up = d.clip(lower=0).ewm(alpha=1 / n, adjust=False).mean().iloc[-1]
    dn = (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False).mean().iloc[-1]
    return 100.0 if dn == 0 else float(100 - 100 / (1 + up / dn))


def read(closes):
    """Return {view, score (-2..+2), notes, support, resistance, rsi} or None if too little history."""
    if closes is None or len(closes) < 30:
        return None
    c = closes.astype(float)
    px = float(c.iloc[-1])
    sma20, sma50 = float(c.tail(20).mean()), float(c.tail(50).mean()) if len(c) >= 50 else None
    prior = c.iloc[-61:-1] if len(c) > 61 else c.iloc[:-1]
    hi60, lo60 = float(prior.max()), float(prior.min())
    lo20 = float(c.iloc[-21:-1].min())
    rsi = _rsi(c)
    score, notes = 0, []

    if sma50 and px > sma20 > sma50:
        score += 1
        notes.append("Uptrend: price is above its 20-day and 50-day averages")
    elif sma50 and px < sma20 < sma50:
        score -= 1
        notes.append("Downtrend: price is below its 20-day and 50-day averages")
    if px > hi60:
        score += 1
        notes.append(f"Breaking out above its 3-month high of ${hi60:.2f}")
    if rsi is not None and rsi >= 75:
        score -= 1
        notes.append(f"Overbought (RSI {rsi:.0f}): up a lot, fast; pullbacks are common from here")
    elif rsi is not None and rsi <= 30:
        notes.append(f"Oversold (RSI {rsi:.0f}): beaten down; could bounce or keep sliding")
    ext = (px / sma20 - 1) * 100
    if ext >= 15:
        score -= 1
        notes.append(f"Stretched {ext:.0f}% above its 20-day average")
    if px < lo20:
        score -= 1
        notes.append(f"Broke below its recent floor of ${lo20:.2f}")

    support = lo20 if lo20 < px else lo60
    resistance = hi60 if hi60 > px else None
    score = max(-2, min(2, score))
    view = "bullish" if score > 0 else "bearish" if score < 0 else "neutral"
    if not notes:
        notes.append("No strong chart signal either way")
    return {"view": view, "score": score, "notes": notes[:3], "rsi": round(rsi, 1) if rsi is not None else None,
            "support": round(support, 2), "resistance": round(resistance, 2) if resistance else None,
            "room_to_resistance_pct": round((resistance / px - 1) * 100, 1) if resistance else None}
