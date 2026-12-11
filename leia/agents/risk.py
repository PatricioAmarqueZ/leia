"""Risk Manager: reads the market's weather and sets limits for the Trader."""
from __future__ import annotations


def weather(spy, vix):
    """Return {mood, max_new_buys, notes} from S&P 500 closes and the VIX."""
    notes, bad = [], 0
    if spy is not None and len(spy) >= 50:
        px, sma50 = float(spy.iloc[-1]), float(spy.tail(50).mean())
        dd = (px / float(spy.tail(20).max()) - 1) * 100
        if px < sma50:
            bad += 1
            notes.append("S&P 500 is below its 50-day average (downtrend)")
        else:
            notes.append("S&P 500 is above its 50-day average (uptrend)")
        if dd <= -5:
            bad += 1
            notes.append(f"S&P 500 is {abs(dd):.1f}% off its recent high")
    v = float(vix.iloc[-1]) if vix is not None and len(vix) else None
    if v is not None:
        if v >= 25:
            bad += 2
            notes.append(f"Fear index (VIX) is high at {v:.0f}")
        elif v >= 20:
            bad += 1
            notes.append(f"Fear index (VIX) is elevated at {v:.0f}")
        else:
            notes.append(f"Fear index (VIX) is calm at {v:.0f}")
    mood = "stormy" if bad >= 3 else "choppy" if bad >= 1 else "calm"
    return {"mood": mood, "vix": round(v, 1) if v else None, "max_new_buys": {"calm": 5, "choppy": 3, "stormy": 1}[mood],
            "max_per_sector": 2, "notes": notes}
