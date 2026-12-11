"""Insider Watch: flags open-market buys by a company's own executives and directors (from SEC Form 4 data)."""
from __future__ import annotations

import pandas as pd
import yfinance as yf

from . import sec


def check(symbol, days=60):
    direct = sec.insider(symbol, days)  # straight from SEC Form 4 filings when the SEC feed is on
    if direct is not None:
        return direct
    try:
        df = yf.Ticker(symbol).insider_transactions
    except Exception:  # noqa: BLE001
        return None
    if df is None or df.empty or "Text" not in df:
        return {"buys": 0, "sells": 0, "score": 0, "note": None, "source": "Yahoo"}
    df = df.copy()
    df["Start Date"] = pd.to_datetime(df["Start Date"], errors="coerce")
    df = df[df["Start Date"] >= pd.Timestamp.now() - pd.Timedelta(days=days)]
    text = df["Text"].fillna("").str.lower()
    buys = df[text.str.startswith("purchase")]
    sells = df[text.str.startswith("sale")]
    bv = float(buys["Value"].fillna(0).sum())
    sv = float(sells["Value"].fillna(0).sum())
    score, note = 0, None
    if len(buys):
        people = buys["Insider"].nunique()
        score = 2 if people >= 2 or bv >= 1e6 else 1
        top = buys.iloc[0]
        note = (f"{people} insider{'s' if people > 1 else ''} bought ${bv:,.0f} of stock in the last {days} days"
                f" (latest: {str(top['Insider']).title()}, {top['Position']})")
    elif sv >= 5e6 and len(sells) >= 3:
        score = -1
        note = f"Insiders sold ${sv:,.0f} in the last {days} days (often routine, but worth knowing)"
    return {"buys": int(len(buys)), "buy_value": round(bv), "sells": int(len(sells)), "sell_value": round(sv),
            "score": score, "note": note, "source": "Yahoo"}
