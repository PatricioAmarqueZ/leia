"""Backtest: replay Leia's own scoring on past prices to get thousands of graded picks in one run.

For every trading day in the test window it rebuilds what Leia's scan would have seen that evening
(today's move, volume vs normal, distance from the 52-week high, 50/200-day trend, 1- and 3-month
momentum, daily swing), runs the real `signals.score_catalyst` / `score_core` on it, and keeps the
top picks. Picks are bought at the NEXT day's open, so nothing uses information from the future.

Then it answers three questions:
  1. Are her picks better than random?  Forward returns vs SPY and vs the average stock that day.
  2. Which bot rules work best?          A grid of hold times, stop-losses and profit targets.
  3. Is it luck?                         The same rules on random stocks (several seeds) as a control.

Honest limits (also written into the output):
  * Price and volume only. News, earnings dates, analyst targets, short interest, SEC filings and
    insider trades can't be replayed, so this tests the chart side of her scores.
  * Survivorship bias: the stock list is today's, so companies that went bust or were delisted are
    missing. That flatters every strategy, which is why the random-stock control matters most.

Run:  python -m leia.backtest            (about 5-15 minutes, mostly downloading prices)
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import pickle
import random
import time
from pathlib import Path

import numpy as np
import pandas as pd
import yfinance as yf

from . import signals, sources

SLIPPAGE = 0.001
START_CASH = 1000.0
LOOKBACK = 252          # days of history each signal needs (52-week high, 200-day average)
TEST_DAYS = 504         # about two years of scan days
HORIZONS = (1, 5, 10, 20)
N_CAT, N_CORE, POOL = 20, 12, 80
SEEDS = 10

CAT_GRID = [{"hold": h, "stop": s, "target": t} for h in (5, 10, 20) for s in (0.07, 0.10, 0.15) for t in (0.10, 0.20, None)]
CORE_GRID = [{"hold": h, "stop": s, "target": t} for h in (20, 40, 60) for s in (0.10, 0.15) for t in (0.20, None)]
LIVE = {"catalysts": {"hold": 5, "stop": 0.07, "target": 0.10}, "core": {"hold": 20, "stop": 0.10, "target": 0.20}}


# ---------------------------------------------------------------- data
def download(symbols, start, cache):
    if cache.exists() and time.time() - cache.stat().st_mtime < 20 * 3600:
        return pickle.loads(cache.read_bytes())
    frames = []
    syms = sorted(set(symbols))
    for i in range(0, len(syms), 200):
        chunk = syms[i:i + 200]
        try:
            df = sources._retry(lambda: yf.download(chunk, start=start, interval="1d", group_by="ticker",
                                                    auto_adjust=True, threads=True, progress=False))
            frames.append(df)
        except Exception as e:  # noqa: BLE001
            print(f"[backtest] chunk {i} failed: {e!r}")
        print(f"[backtest] downloaded {min(i + 200, len(syms))}/{len(syms)}")
    df = pd.concat(frames, axis=1)
    panels = {f: df.xs(f, axis=1, level=1) for f in ("Open", "High", "Low", "Close", "Volume")}
    panels = {k: v.loc[:, ~v.columns.duplicated()].sort_index() for k, v in panels.items()}
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_bytes(pickle.dumps(panels))
    return panels


# ---------------------------------------------------------------- features (what the scan saw each evening)
def features(P, caps_now):
    C, H, V = P["Close"], P["High"], P["Volume"]
    F = {
        "price": C,
        "move": C.pct_change(fill_method=None) * 100,
        "rel_volume": V / V.rolling(63, min_periods=40).mean().shift(1),
        "off_high": (C / H.rolling(252, min_periods=200).max() - 1) * 100,
        "vs_50d": (C / C.rolling(50).mean() - 1) * 100,
        "vs_200d": (C / C.rolling(200).mean() - 1) * 100,
        "ret_5d": (C / C.shift(5) - 1) * 100,
        "ret_20d": (C / C.shift(20) - 1) * 100,
        "ret_60d": (C / C.shift(60) - 1) * 100,
        "daily_swing": C.pct_change(fill_method=None).rolling(20).std() * 100,
        "avg_volume": V.rolling(63, min_periods=40).mean(),
    }
    last = C.ffill().iloc[-1]
    F["market_cap"] = C * (pd.Series(caps_now).reindex(C.columns) / last)  # today's cap scaled by price
    return F


def _prelim_cat(F):
    pts = F["move"].clip(0, 15) / 15 * 25
    pts += np.log2(F["rel_volume"].clip(lower=1e-6)).clip(0, 3).fillna(0) / 3 * 20
    oh = F["off_high"]
    pts += np.select([oh > -2, oh > -5, oh > -10], [15, 10, 5], 0)
    pts += 5 * (F["vs_50d"] > 0) + 5 * (F["vs_200d"] > 0)
    return pts


def _prelim_core(F):
    ok = (F["market_cap"] >= 10e9) & (F["vs_200d"] > 0)
    pts = F["vs_200d"].clip(0, 40) / 2 + F["vs_50d"].clip(0, 20).fillna(0) / 2 + 10 * (F["off_high"] > -5)
    return pts.where(ok)


def _row(F, d, sym):
    g = lambda k: sources.num(F[k].at[d, sym])  # noqa: E731
    s = {"symbol": sym, "name": sym, "price": g("price"), "move": g("move") or 0.0, "move_label": "today",
         "rel_volume": g("rel_volume"), "market_cap": g("market_cap"), "off_high": g("off_high"),
         "vs_50d": g("vs_50d"), "vs_200d": g("vs_200d"), "state": "CLOSED", "avg_volume": g("avg_volume")}
    f = {"ret_5d": g("ret_5d"), "ret_20d": g("ret_20d"), "ret_60d": g("ret_60d"), "daily_swing": g("daily_swing")}
    return s, f


def daily_picks(F, days):
    """{day: {'catalysts': [syms], 'core': [syms], 'eligible': [syms]}} using Leia's real scoring."""
    eligible = (F["market_cap"] > 300e6) & (F["avg_volume"] > 300_000) & (F["price"] > 2)
    pc, pk = _prelim_cat(F).where(eligible), _prelim_core(F).where(eligible)
    out = {}
    for d in days:
        el = eligible.loc[d]
        el = list(el[el].index)
        if len(el) < 50:
            continue
        cat = []
        for sym in pc.loc[d].dropna().nlargest(POOL).index:
            s, f = _row(F, d, sym)
            cat.append((signals.score_catalyst(s, f, {}, None, None)["score"], sym))
        core = []
        prel = pk.loc[d].dropna().nlargest(POOL)
        for sym, pre in prel.items():
            s, f = _row(F, d, sym)
            core.append((signals.score_core(s, f, {})["score"], pre, sym))
        big = [x for x in el if (sources.num(F["market_cap"].at[d, x]) or 0) >= 10e9]
        out[d] = {"catalysts": [x[1] for x in sorted(cat, reverse=True)[:N_CAT]],
                  "core": [x[2] for x in sorted(core, reverse=True)[:N_CORE]], "eligible": el,
                  "random_catalysts": el, "random_core": big or el}
    return out


# ---------------------------------------------------------------- 1. forward returns
def forward_returns(P, picks, days):
    O, C = P["Open"], P["Close"]
    idx = {d: i for i, d in enumerate(C.index)}
    groups = {"catalysts": lambda x: x["catalysts"], "catalysts_top5": lambda x: x["catalysts"][:5],
              "core": lambda x: x["core"], "core_top5": lambda x: x["core"][:5], "every_stock": lambda x: x["eligible"],
              "every_big_stock": lambda x: x["random_core"]}
    acc = {g: {h: [] for h in HORIZONS} for g in groups}
    spy = {h: [] for h in HORIZONS}
    for d in days:
        if d not in picks:
            continue
        i = idx[d]
        for h in HORIZONS:
            if i + h >= len(C):
                continue
            entry, exit_ = O.iloc[i + 1] * (1 + SLIPPAGE), C.iloc[i + h]
            r = (exit_ / entry - 1) * 100
            spy_r = sources.num(r.get("SPY"))
            if spy_r is None:
                continue
            spy[h].append(spy_r)
            base = sources.num(r.reindex(picks[d]["eligible"]).mean())
            for g, sel in groups.items():
                vals = r.reindex(sel(picks[d])).dropna()
                acc[g][h] += [(float(v), spy_r, base) for v in vals]
    out = {}
    for g, by_h in acc.items():
        out[g] = {}
        for h, rows in by_h.items():
            if not rows:
                continue
            a = np.array(rows, dtype=float)
            out[g][f"{h}d"] = {"n": len(a), "avg": round(float(a[:, 0].mean()), 2),
                               "median": round(float(np.median(a[:, 0])), 2),
                               "win_rate": round(float((a[:, 0] > 0).mean() * 100), 1),
                               "avg_vs_spy": round(float((a[:, 0] - a[:, 1]).mean()), 2),
                               "avg_vs_every_stock": round(float(np.nanmean(a[:, 0] - a[:, 2])), 2)}
    return out


# ---------------------------------------------------------------- 2. bot simulations
def simulate(P, picks, days, list_key, rules, slots=5, rng=None):
    """Same logic as the live practice bots: buy at next open, stops/targets on daily high/low, time exit."""
    O, H, L, C = (P[k] for k in ("Open", "High", "Low", "Close"))
    cash, pos, closed, curve = START_CASH, [], [], []
    dates = list(C.index)
    start = dates.index(days[0])
    for i in range(start + 1, len(dates)):
        d, prev = dates[i], dates[i - 1]
        today = picks.get(prev)
        if today:
            rp = today["random_" + list_key]
            pool = today[list_key] if rng is None else rng.sample(rp, min(len(rp), slots * 3))
            held = {p["sym"] for p in pos}
            free = slots - len(pos)
            cands = [s for s in pool if s not in held and sources.num(O.at[d, s])][:max(free, 0)]
            for k, s in enumerate(cands):
                budget = cash / (free - k)
                if budget < 5:
                    break
                px = O.at[d, s] * (1 + SLIPPAGE)
                cash -= budget
                pos.append({"sym": s, "qty": budget / px, "entry": px, "cost": budget, "i": i,
                            "stop": px * (1 - rules["stop"]), "target": px * (1 + rules["target"]) if rules["target"] else None})
        for p in list(pos):
            s = p["sym"]
            o, hi, lo, cl = (sources.num(X.at[d, s]) for X in (O, H, L, C))
            if cl is None:
                continue
            exit_px = reason = None
            if lo is not None and lo <= p["stop"]:
                exit_px, reason = min(p["stop"], o or p["stop"]), "stop"
            elif p["target"] and hi is not None and hi >= p["target"]:
                exit_px, reason = max(p["target"], o or p["target"]), "target"
            elif i - p["i"] + 1 >= rules["hold"]:
                exit_px, reason = cl, "time"
            p["last"] = cl
            if exit_px:
                px = exit_px * (1 - SLIPPAGE)
                cash += p["qty"] * px
                closed.append({"pnl": p["qty"] * px - p["cost"], "pct": (px / p["entry"] - 1) * 100, "reason": reason})
                pos.remove(p)
        curve.append(cash + sum(p["qty"] * p.get("last", p["entry"]) for p in pos))
    eq = np.array(curve)
    peak = np.maximum.accumulate(eq)
    pnls = sorted((t["pnl"] for t in closed), reverse=True)
    years = len(eq) / 252
    return {
        "return_pct": round((eq[-1] / START_CASH - 1) * 100, 1),
        "yearly_pct": round(((eq[-1] / START_CASH) ** (1 / years) - 1) * 100, 1) if years > 0 and eq[-1] > 0 else None,
        "max_drop_pct": round(float(((eq - peak) / peak).min() * 100), 1),
        "trades": len(closed),
        "win_rate": round(100 * sum(p > 0 for p in pnls) / len(pnls), 1) if pnls else None,
        "avg_trade_pct": round(float(np.mean([t["pct"] for t in closed])), 2) if closed else None,
        "without_best_5_pct": round((eq[-1] - sum(pnls[:5]) - START_CASH) / START_CASH * 100, 1) if pnls else None,
        "curve": [round(float(x), 1) for x in eq[::5]],
    }


def rule_label(r):
    t = f"+{int(r['target'] * 100)}%" if r["target"] else "no target"
    return f"hold {r['hold']}d, stop -{int(r['stop'] * 100)}%, {t}"


def grid(P, picks, days, list_key, rules_list):
    rows = []
    for r in rules_list:
        res = simulate(P, picks, days, list_key, r)
        rand = [simulate(P, picks, days, list_key, r, rng=random.Random(seed)) for seed in range(SEEDS)]
        res["random_return_pct"] = round(float(np.mean([x["return_pct"] for x in rand])), 1)
        res["beat_random_by"] = round(res["return_pct"] - res["random_return_pct"], 1)
        res.update(r)
        res["label"] = rule_label(r)
        res["live_rules"] = r == LIVE[list_key]
        if not res["live_rules"]:
            res.pop("curve")
        rows.append(res)
        print(f"[backtest] {list_key:<9} {res['label']:<34} {res['return_pct']:>7}%  random {res['random_return_pct']:>7}%  drop {res['max_drop_pct']}%")
    return sorted(rows, key=lambda x: x["return_pct"], reverse=True)


# ---------------------------------------------------------------- main
def _clean(o):
    if isinstance(o, dict):
        return {k: _clean(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_clean(v) for v in o]
    if isinstance(o, (float, np.floating)):
        return round(float(o), 4) if math.isfinite(o) else None
    if isinstance(o, np.integer):
        return int(o)
    return o


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="docs/data/backtest.json")
    ap.add_argument("--cache", default=".cache/backtest_prices.pkl")
    ap.add_argument("--limit", type=int, default=0, help="only the N biggest stocks (quick test)")
    args = ap.parse_args()
    t0 = time.time()

    caps_file = Path(args.cache).with_suffix(".caps.json")
    if caps_file.exists() and time.time() - caps_file.stat().st_mtime < 20 * 3600:
        caps = json.loads(caps_file.read_text())
    else:
        uni = sources.universe()
        caps = {s: sources.num(q.get("marketCap")) for s, q in uni.items() if sources.num(q.get("marketCap"))}
        caps_file.parent.mkdir(parents=True, exist_ok=True)
        caps_file.write_text(json.dumps(caps))
    syms = sorted(caps, key=caps.get, reverse=True)[:args.limit or None]
    start = (dt.date.today() - dt.timedelta(days=int((LOOKBACK + TEST_DAYS + 40) * 1.46))).isoformat()
    print(f"[backtest] {len(syms)} stocks from {start}")
    P = download(syms + ["SPY"], start, Path(args.cache))
    P = {k: v.dropna(how="all") for k, v in P.items()}
    F = features(P, caps)
    days = list(P["Close"].index[LOOKBACK:-1])[-TEST_DAYS:]
    picks = daily_picks(F, days)
    days = [d for d in days if d in picks]
    print(f"[backtest] {len(days)} scan days, {time.time() - t0:.0f}s")

    spy = P["Close"]["SPY"].dropna()
    spy_ret = round((float(spy.iloc[-1]) / float(P["Open"]["SPY"].loc[days[1]]) - 1) * 100, 1)
    spy_curve = (spy.loc[days[1]:] / float(P["Open"]["SPY"].loc[days[1]]) * START_CASH)
    out = {
        "generated_at": dt.datetime.now(signals.ET).isoformat(timespec="minutes"),
        "period": {"start": str(days[0].date()), "end": str(days[-1].date()), "scan_days": len(days)},
        "stocks": len(syms),
        "spy_return_pct": spy_ret,
        "spy_curve": [round(float(x), 1) for x in spy_curve.values[::5]],
        "forward": forward_returns(P, picks, days),
        "bots": {"catalysts": grid(P, picks, days, "catalysts", CAT_GRID),
                 "core": grid(P, picks, days, "core", CORE_GRID)},
        "verdict": {},
        "limits": [
            "Price and volume only: news, earnings, analyst targets, SEC filings and insider trades can't be replayed.",
            "Uses today's stock list, so companies that went bust are missing. This flatters every result, "
            "which is why the random-stock comparison is the fairest test.",
            "Buys at the next day's opening price plus 0.1% slippage; if a stop and a target are both hit the same day, it assumes the stop.",
        ],
        "seconds": round(time.time() - t0),
    }
    for k, rows in out["bots"].items():
        live = next(r for r in rows if r["live_rules"])
        out["verdict"][k] = {
            "rule_sets": len(rows),
            "beat_random": sum(r["beat_random_by"] > 0 for r in rows),
            "beat_spy": sum(r["return_pct"] > spy_ret for r in rows),
            "best": {x: rows[0][x] for x in ("label", "hold", "stop", "target", "return_pct", "max_drop_pct", "random_return_pct")},
            "live": {x: live[x] for x in ("label", "return_pct", "max_drop_pct", "random_return_pct", "beat_random_by")},
            "median_return_pct": float(np.median([r["return_pct"] for r in rows])),
            "median_random_pct": float(np.median([r["random_return_pct"] for r in rows])),
        }
    Path(args.out).write_text(json.dumps(_clean(out), indent=1))
    print(f"[backtest] done in {out['seconds']}s -> {args.out}")


if __name__ == "__main__":
    main()
