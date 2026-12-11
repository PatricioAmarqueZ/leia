"""Boss: runs the team, checks each agent finished with fresh data, and writes the daily team report."""
from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor

from . import chartist, coach, insider, risk, scout, sec, trader

ROSTER = {
    "scout": ("Scout", "Scans the news for upcoming launches, FDA decisions, deals and red flags"),
    "chartist": ("Chartist", "Reads each pick's chart: trend, floors and ceilings, overbought, breakouts"),
    "insider": ("Insider Watch", "Flags executives buying their own company's stock"),
    "risk": ("Risk Manager", "Reads the market's weather and limits how much the Trader can buy"),
    "trader": ("Trader", "Combines everyone's views into a team score and runs the Team bot"),
    "coach": ("Coach", "Checks whose calls worked and adjusts how much each agent counts"),
}


def _timed(status, key, fn, covered=None):
    t0 = time.time()
    try:
        res = fn()
        ok = True
        err = None
    except Exception as e:  # noqa: BLE001 - one agent failing must never stop the others
        res, ok, err = None, False, repr(e)[:160]
    status[key] = {"ok": ok, "seconds": round(time.time() - t0, 1), "error": err}
    if covered is not None and ok:
        status[key]["covered"] = covered(res)
    return res


def run(catalysts, core, hist, graded_rows, held, session):
    """Attach each agent's view to every pick (p['team']) and return the team report."""
    status = {}
    picks = catalysts + core
    uniq = {p["symbol"]: p for p in picks}

    charts = _timed(status, "chartist", lambda: {s: chartist.read(hist.get(s)) for s in uniq},
                    lambda r: sum(v is not None for v in r.values()))

    def _scout():
        with ThreadPoolExecutor(max_workers=4) as ex:
            return dict(zip(uniq, ex.map(lambda p: scout.scan(p["symbol"], p["name"], p.get("news")), uniq.values())))
    news = _timed(status, "scout", _scout, lambda r: sum(1 for v in r.values() if v and (v["headlines"] or v.get("filings"))))

    def _insider():
        with ThreadPoolExecutor(max_workers=4) as ex:
            return dict(zip(uniq, ex.map(insider.check, uniq)))
    ins = _timed(status, "insider", _insider, lambda r: sum(v is not None for v in r.values()))

    wx = _timed(status, "risk", lambda: risk.weather(hist.get("SPY"), hist.get("^VIX"))) or \
        {"mood": "unknown", "max_new_buys": 2, "max_per_sector": 2, "notes": ["Risk Manager failed, so the Trader is being careful"]}
    cr = _timed(status, "coach", lambda: coach.review(graded_rows)) or {"weights": {}, "agents": {}}

    for p in picks:
        s = p["symbol"]
        p["team"] = {k: v for k, v in (("chart", (charts or {}).get(s)), ("scout", (news or {}).get(s)),
                                       ("insider", (ins or {}).get(s))) if v is not None}
    plan = _timed(status, "trader", lambda: trader.decide(catalysts, core, cr["weights"], wx, held)) or \
        {"buy_list": [], "top": [], "skipped_for_diversity": []}

    # Boss's own checks: did everyone report, and is the price data current?
    problems = [f"{ROSTER[k][0]} failed ({v['error']})" for k, v in status.items() if not v["ok"]]
    spy = hist.get("SPY")
    last_bar = str(spy.index[-1].date()) if spy is not None and len(spy) else None
    if last_bar and session and last_bar < session:
        problems.append(f"Price data ends {last_bar}, before the latest session {session}")
    if status.get("scout", {}).get("covered", 1) == 0:
        problems.append("Scout found no headlines at all (news sources may be blocking us)")
    agents = []
    for key, (label, job) in ROSTER.items():
        st = status.get(key, {"ok": False, "seconds": 0, "error": "did not run"})
        agents.append({"key": key, "label": label, "job": job, **st})

    bullish = sum(1 for p in uniq.values() if (p["team"].get("chart") or {}).get("score", 0) > 0)
    bearish = sum(1 for p in uniq.values() if (p["team"].get("chart") or {}).get("score", 0) < 0)
    cats = [(p["symbol"], c) for p in uniq.values() for c in (p["team"].get("scout") or {}).get("catalysts", [])[:1] if c["weight"] > 0]
    flags = [(p["symbol"], c) for p in uniq.values()
             for c in [next((c for c in (p["team"].get("scout") or {}).get("catalysts", []) if c["weight"] < 0), None)] if c][:4]
    buyers = [p["symbol"] for p in uniq.values() if (p["team"].get("insider") or {}).get("score", 0) > 0]
    lines = []
    ok_n = sum(a["ok"] for a in agents)
    lines.append(f"{ok_n} of {len(agents)} agents reported in." + (" Problems: " + "; ".join(problems) + "." if problems else " Data is fresh."))
    lines.append("SEC feed: on. Scout reads 8-K company filings and Insider Watch reads Form 4 trades directly from the SEC."
                 if sec.enabled() else "SEC feed: off, so Scout and Insider Watch are using Yahoo's copy of the filings.")
    lines.append(f"Risk Manager: market is {wx['mood']}, so the Trader may make up to {wx['max_new_buys']} new buys today.")
    lines.append(f"Chartist: {bullish} picks look healthy on the chart, {bearish} look shaky.")
    if cats:
        lines.append("Scout: possible catalysts at " + ", ".join(f"{s} ({c['kind'].lower()})" for s, c in cats[:5]) + ".")
    else:
        lines.append("Scout: no clear upcoming catalysts in this week's headlines.")
    if flags:
        lines.append("Scout red flags: " + ", ".join(f"{s} ({c['kind'].lower()})" for s, c in flags) + ".")
    lines.append("Insider Watch: executives bought stock at " + ", ".join(buyers) + "." if buyers
                 else "Insider Watch: no recent executive buying among today's picks.")
    if plan["top"]:
        t = plan["top"][0]
        lines.append(f"Trader: the team's top pick is {t['symbol']} (team score {t['team_score']}).")
    graded = [a for a in (cr.get("agents") or {}).values() if a.get("status") == "graded"]
    lines.append("Coach: " + (graded[0]["note"] + "." if graded else "still gathering results before judging anyone."))
    return {"agents": agents, "problems": problems, "weather": wx, "coach": cr, "plan": plan, "report": lines,
            "push": f"Team: {wx['mood']} market" + (f", top pick {plan['top'][0]['symbol']}" if plan["top"] else "")
                    + (f" · ⚠ {len(problems)} issue(s)" if problems else "")}
