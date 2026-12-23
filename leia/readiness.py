"""Readiness checklist: the goals Leia has to hit before real money is worth considering.

Written down in advance so the decision rests on evidence, not on a good or bad week. Passing every
goal does not make Leia safe or guarantee anything; it means the evidence is no longer obviously luck.
The decision to invest, and how much, is always the user's.
"""
from __future__ import annotations

GOALS = {
    "min_graded_20d": 200,   # graded short-term picks at the 20-day mark
    "min_trades": 50,        # closed practice trades for the bot being judged
    "min_days": 60,          # trading days of live practice (about 3 months)
    "max_drop": 15.0,        # worst fall from a high, in percent
    "backtest_share": 2 / 3, # share of tested rule sets where her picks beat random stocks
}


def _item(key, title, status, detail, progress=None):
    return {"key": key, "title": title, "status": status, "detail": detail, "progress": progress}


def check(paper, scorecard, backtest):
    bots = (paper or {}).get("bots") or {}
    rnd = bots.get("random")
    # Judge the strongest real bot, but only against the S&P *and* the Random bot over the same days.
    cands = {k: b for k, b in bots.items() if k != "random"}
    lead_key = max(cands, key=lambda k: (cands[k]["trades"] >= 10, cands[k]["return_pct"])) if cands else None
    lead = cands.get(lead_key)
    items = []

    # 1. Backtest
    v = (backtest or {}).get("verdict") or {}
    if v.get("catalysts") and v.get("core"):
        parts, ok = [], True
        for k, name in (("catalysts", "short-term"), ("core", "steady")):
            share = v[k]["beat_random"] / max(v[k]["rule_sets"], 1)
            ok &= share >= GOALS["backtest_share"]
            parts.append(f"{name} picks beat random stocks in {v[k]['beat_random']} of {v[k]['rule_sets']} rule sets")
        items.append(_item("backtest", "Beats random stocks in the 2-year backtest", "pass" if ok else "fail",
                           "; ".join(parts) + f" (goal: at least {GOALS['backtest_share']:.0%})."))
    else:
        items.append(_item("backtest", "Beats random stocks in the 2-year backtest", "waiting", "The backtest hasn't run yet."))

    # 2. Live picks beat the S&P over 20 days
    lists = (scorecard or {}).get("lists") or {}
    c20, k20 = (lists.get("catalysts") or {}).get("20d"), (lists.get("core") or {}).get("20d")
    n = (c20 or {}).get("n", 0)
    if not c20 or n < GOALS["min_graded_20d"]:
        items.append(_item("picks", "Live picks beat the S&P after 20 days", "waiting",
                           f"{n} of {GOALS['min_graded_20d']} short-term picks graded so far.",
                           min(n / GOALS["min_graded_20d"], 1)))
    else:
        ok = c20["avg_vs_spy"] > 0 and (not k20 or k20["avg_vs_spy"] > 0)
        items.append(_item("picks", "Live picks beat the S&P after 20 days", "pass" if ok else "fail",
                           f"Short-term {c20['avg_vs_spy']:+.1f}% vs the S&P"
                           + (f", steady {k20['avg_vs_spy']:+.1f}%" if k20 else "") + f" ({n} graded)."))

    if not lead:
        items.append(_item("bot", "Practice bot results", "waiting", "No practice bot data yet."))
        return _wrap(items, None)
    name = lead["label"]

    # 3. Enough trades
    t = lead["trades"]
    items.append(_item("trades", f"At least {GOALS['min_trades']} finished practice trades",
                       "pass" if t >= GOALS["min_trades"] else "waiting",
                       f"{name}: {t} of {GOALS['min_trades']}.", min(t / GOALS["min_trades"], 1)))

    # 4. Long enough
    d = lead.get("trading_days") or 0
    items.append(_item("days", f"At least {GOALS['min_days']} trading days of practice (about 3 months)",
                       "pass" if d >= GOALS["min_days"] else "waiting",
                       f"{d} of {GOALS['min_days']} days.", min(d / GOALS["min_days"], 1)))

    early = t < GOALS["min_trades"] or d < GOALS["min_days"]

    # 5. Beats the S&P and the Random bot
    spy = lead.get("spy_return_pct")
    beats_spy = spy is not None and lead["return_pct"] > spy
    # The Random bot may have started later, so compare each one's lead over the S&P in its own window.
    def edge(b):
        return b["return_pct"] - (b.get("spy_return_pct") or 0)
    beats_rnd = rnd is None or not rnd.get("start_date") or edge(lead) > edge(rnd)
    detail = f"{name} {lead['return_pct']:+.1f}%, S&P {spy:+.1f}%" if spy is not None else f"{name} {lead['return_pct']:+.1f}%"
    if rnd and rnd.get("start_date"):
        detail += (f"; Random bot {rnd['return_pct']:+.1f}% vs S&P {(rnd.get('spy_return_pct') or 0):+.1f}%"
                   f" since {rnd['start_date']}")
    ok = beats_spy and beats_rnd
    items.append(_item("beat", "Beats both the S&P and the Random bot", "pass" if ok and not early else ("waiting" if early else "fail"),
                       detail + ("." if not early else ". Too early to count.")))

    # 6. Worst drop
    dd = lead.get("max_drop_pct") or 0
    items.append(_item("drop", f"Worst drop stays under {GOALS['max_drop']:.0f}%",
                       "pass" if dd > -GOALS["max_drop"] and not early else ("fail" if dd <= -GOALS["max_drop"] else "waiting"),
                       f"{name}'s worst fall from a high so far: {dd:.1f}%."))

    # 7. Not luck
    wb = lead.get("without_best_2_pct")
    ok = wb is not None and wb > (spy or 0)
    items.append(_item("luck", "Still ahead without its 2 best trades", "pass" if ok and not early else ("waiting" if early else "fail"),
                       f"Without its 2 best trades {name} would be {wb:+.1f}%." if wb is not None else "Not enough trades yet."))
    return _wrap(items, name)


def _wrap(items, lead):
    passed = sum(i["status"] == "pass" for i in items)
    failed = sum(i["status"] == "fail" for i in items)
    if passed == len(items):
        head = ("Every goal is met. That's evidence, not a guarantee: if you choose to start, "
                "start small with money you can afford to lose.")
    elif failed:
        head = f"Not ready: {passed} of {len(items)} goals met, {failed} missed. Keep practicing."
    else:
        head = f"Not ready yet: {passed} of {len(items)} goals met. The rest need more time and trades."
    return {"items": items, "passed": passed, "total": len(items), "ready": passed == len(items),
            "lead_bot": lead, "headline": head}
