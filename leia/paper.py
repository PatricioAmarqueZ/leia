"""Leia's practice bot: trades her picks with pretend money, under fixed rules, so you can see
whether following her would actually make money before risking any.

Two separate $1,000 accounts:
  fast   - buys the top short-term setups, holds up to 5 trading days, 7% stop-loss, 10% profit target
  steady - buys the top steady holds, holds up to 20 trading days, 10% stop-loss, 20% profit target

Honesty rules:
  - Buys at the price when the scan ran (late scans buy late), plus 0.1% slippage each way.
  - Stops and targets are checked against each day's real high and low. If a stock gapped past
    the stop, it sells at the worse opening price. If stop and target were both hit the same day,
    it assumes the stop hit first.
  - At most one round of buying per trading day.
"""
from __future__ import annotations

import datetime as dt
import json
import random
from pathlib import Path

import pandas as pd

from . import sources

START_CASH = 1000.0
SLIPPAGE = 0.001
SLEEVES = {
    "fast": {"label": "Fast bot", "list": "catalysts", "slots": 5, "stop": 0.07, "target": 0.10, "hold": 5,
             "about": "Buys Leia's top 5 short-term setups. Sells at -7%, +10%, or after 5 trading days."},
    "steady": {"label": "Steady bot", "list": "core", "slots": 5, "stop": 0.10, "target": 0.20, "hold": 20,
               "about": "Buys Leia's top 5 steady holds. Sells at -10%, +20%, or after 20 trading days."},
    "team": {"label": "Team bot", "list": "team_buys", "slots": 5, "stop": 0.08, "target": 0.15, "hold": 10,
             "about": "Buys what the agent team agrees on, within the Risk Manager's limits. "
                      "Sells at -8%, +15%, or after 10 trading days."},
    # Test bots: same money, different rules, so the rules themselves get graded.
    "patient": {"label": "Patient bot", "list": "catalysts", "slots": 5, "stop": 0.10, "target": None, "hold": 20,
                "test": True,
                "about": "Test: the Fast bot's picks, held longer. Sells at -10% or after 20 trading days, no profit target."},
    "random": {"label": "Random bot", "list": None, "slots": 5, "stop": 0.07, "target": 0.10, "hold": 5,
               "test": True,
               "about": "Control: picks 5 random stocks with the Fast bot's rules. If Leia can't beat this, her picks are luck."},
}


def _new_sleeve():
    return {"cash": START_CASH, "positions": [], "closed": [], "last_buy_session": None, "fresh": True}


def load(path):
    try:
        st = json.loads(Path(path).read_text())
    except Exception:  # noqa: BLE001
        st = {}
    st.setdefault("sleeves", {})
    for k in SLEEVES:
        st["sleeves"].setdefault(k, _new_sleeve())
    st.setdefault("history", [])
    return st


def _sessions_after(df, day):
    """Rows of daily bars strictly after the given date string."""
    return df[df.index.normalize() > pd.Timestamp(day)]


def _sell(sl, pos, price, date, reason):
    price = price * (1 - SLIPPAGE)
    proceeds = pos["qty"] * price
    sl["cash"] += proceeds
    sl["positions"].remove(pos)
    sl["closed"].append({
        "symbol": pos["symbol"], "entry": round(pos["entry"], 4), "exit": round(price, 4),
        "entry_date": pos["entry_date"], "exit_date": date, "reason": reason,
        "pnl": round(proceeds - pos["cost"], 2), "pnl_pct": round((price / pos["entry"] - 1) * 100, 2),
    })


def _manage(sl, rules, bars_by_sym, prices, today, session):
    for pos in list(sl["positions"]):
        df = bars_by_sym.get(pos["symbol"])
        after = _sessions_after(df, pos["entry_date"]) if df is not None else None
        done = False
        if after is not None:
            for ts, bar in after.iloc[:rules["hold"]].iterrows():
                d = str(ts.date())
                if bar["Low"] <= pos["stop"]:
                    _sell(sl, pos, min(pos["stop"], bar["Open"]), d, "stop-loss")
                    done = True
                    break
                if pos.get("target") and bar["High"] >= pos["target"]:
                    _sell(sl, pos, max(pos["target"], bar["Open"]), d, "profit target")
                    done = True
                    break
            if not done and len(after) >= rules["hold"]:
                last = after.iloc[rules["hold"] - 1]
                _sell(sl, pos, float(last["Close"]), str(after.index[rules["hold"] - 1].date()), "time limit")
                done = True
        if not done:
            pos["last_price"] = prices.get(pos["symbol"]) or pos.get("last_price") or pos["entry"]


def _buy(sl, rules, picks, prices, today, session):
    if sl["last_buy_session"] == session:
        return
    held = {p["symbol"] for p in sl["positions"]}
    free = rules["slots"] - len(sl["positions"])
    candidates = [p for p in picks if p["symbol"] not in held and prices.get(p["symbol"])][:max(free, 0)]
    for i, p in enumerate(candidates):
        # One slot's share of the cash, even when fewer picks qualify: unused slots stay in cash.
        budget = sl["cash"] / (free - i)
        if budget < 5:
            break
        price = prices[p["symbol"]] * (1 + SLIPPAGE)
        qty = budget / price
        sl["cash"] -= budget
        sl["positions"].append({
            "symbol": p["symbol"], "name": p.get("name"), "qty": round(qty, 6), "entry": round(price, 4),
            "cost": round(budget, 2), "entry_date": session, "bought_at": today,
            "stop": round(price * (1 - rules["stop"]), 4),
            "target": round(price * (1 + rules["target"]), 4) if rules["target"] else None,
            "score": p.get("score"), "sector": p.get("sector"), "last_price": prices[p["symbol"]],
        })
    sl["last_buy_session"] = session


def _random_picks(snaps, session, n=15):
    """A repeatable random draw (seeded by the trading day) from the same liquid universe Leia scans."""
    pool = sorted(s for s, v in snaps.items() if v.get("price") and (v.get("market_cap") or 0) >= 300e6)
    return [{"symbol": s, "name": snaps[s].get("name")} for s in random.Random(session).sample(pool, min(n, len(pool)))]


def _equity(sl):
    return sl["cash"] + sum(p["qty"] * (p.get("last_price") or p["entry"]) for p in sl["positions"])


def step(path, digest, snaps, spy_closes, session):
    """Run one bot cycle and return the public summary for the app."""
    st = load(path)
    today = dt.date.today().isoformat()
    held = {p["symbol"] for sl in st["sleeves"].values() for p in sl["positions"]}
    bars_by_sym = sources.bars(held) if held else {}
    prices = {s: v.get("price") for s, v in snaps.items() if v.get("price")}
    for s, df in bars_by_sym.items():
        prices.setdefault(s, float(df["Close"].iloc[-1]))

    for key, rules in SLEEVES.items():
        sl = st["sleeves"][key]
        _manage(sl, rules, bars_by_sym, prices, today, session)
        picks = digest.get(rules["list"]) or [] if rules["list"] else _random_picks(snaps, session)
        _buy(sl, rules, picks, prices, today, session)

    spy_now = float(spy_closes.iloc[-1]) if spy_closes is not None and len(spy_closes) else None
    st.setdefault("start_date", session)
    if spy_now and not st.get("spy_start"):
        st["spy_start"] = spy_now
    st["spy_now"] = spy_now or st.get("spy_now")
    for sl in st["sleeves"].values():
        fresh = sl.pop("fresh", False)
        sl.setdefault("start_date", session if fresh else st["start_date"])
        if not sl.get("spy_start"):
            sl["spy_start"] = spy_now if fresh else (st.get("spy_start") or spy_now)
    point = {"date": session, **{k: round(_equity(st["sleeves"][k]), 2) for k in SLEEVES},
             "spy": round(START_CASH * spy_now / st["spy_start"], 2) if spy_now and st.get("spy_start") else None}
    st["history"] = [h for h in st["history"] if h["date"] != session] + [point]
    Path(path).write_text(json.dumps(st, indent=1))
    return summary(st)


def summary(st):
    out = {"start_date": st.get("start_date"), "start_cash": START_CASH, "bots": {}, "history": st["history"][-120:],
           "rules": ("Buys at the price when Leia's scan ran plus 0.1% slippage; "
                     "stops and targets are checked against each day's real high and low.")}
    spy_now = st.get("spy_now")
    for key, rules in SLEEVES.items():
        sl = st["sleeves"][key]
        eq = _equity(sl)
        closed = sl["closed"]
        wins = sum(t["pnl"] > 0 for t in closed)
        curve = [h[key] for h in st["history"] if h.get(key) is not None] + [eq]
        peak, drop = START_CASH, 0.0
        for v in curve:
            peak = max(peak, v)
            drop = min(drop, (v - peak) / peak * 100)
        best2 = sum(sorted((t["pnl"] for t in closed), reverse=True)[:2])
        out["bots"][key] = {
            "label": rules["label"], "about": rules["about"], "test": bool(rules.get("test")), "equity": round(eq, 2), "cash": round(sl["cash"], 2),
            "return_pct": round((eq / START_CASH - 1) * 100, 2),
            "spy_return_pct": round((spy_now / sl["spy_start"] - 1) * 100, 2) if spy_now and sl.get("spy_start") else None,
            "start_date": sl.get("start_date"),
            "max_drop_pct": round(drop, 2),
            "without_best_2_pct": round((eq - max(best2, 0) - START_CASH) / START_CASH * 100, 2),
            "trading_days": len(curve) - 1,
            "trades": len(closed), "win_rate": round(100 * wins / len(closed), 1) if closed else None,
            "positions": [{"symbol": p["symbol"], "entry": p["entry"], "last": round(p.get("last_price") or p["entry"], 4),
                           "pct": round(((p.get("last_price") or p["entry"]) / p["entry"] - 1) * 100, 2),
                           "stop": p["stop"], "target": p.get("target"), "since": p["entry_date"]} for p in sl["positions"]],
            "recent": list(reversed(closed[-8:])),
        }
    return out


def push_line(s):
    if not s or not s.get("bots"):
        return None
    bits = [f"{b['label']} ${b['equity']:,.0f} ({b['return_pct']:+.1f}%)" for b in s["bots"].values() if not b.get("test")]
    spy = next(iter(s["bots"].values())).get("spy_return_pct")
    return "Practice: " + ", ".join(bits) + (f" vs S&P {spy:+.1f}%" if spy is not None else "")
