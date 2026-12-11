"""Trader: combines every agent's view into one team score and picks what the Team bot should buy."""
from __future__ import annotations

# Points each agent can add or take away, per step of its -2..+2 score (scaled by the Coach's weights).
POINTS = {"chart": 6, "scout": 5, "insider": 5}


def team_score(p, weights):
    t = p.get("team") or {}
    pts = p["score"]
    for k, per in POINTS.items():
        pts += (t.get(k) or {}).get("score", 0) * per * weights.get(k, 1.0)
    return int(round(max(0, min(100, pts))))


def verdict(p):
    t, s = p.get("team") or {}, p["team_score"]
    if (t.get("chart") or {}).get("score", 0) <= -2 or (t.get("scout") or {}).get("score", 0) <= -2:
        return "Skip"
    return "Strong" if s >= 70 else "Worth a look" if s >= 50 else "Weak"


def decide(catalysts, core, weights, weather, held):
    """Score every pick, then choose the Team bot's buy list within the Risk Manager's limits."""
    seen = {}
    for kind, picks in (("short-term", catalysts), ("steady", core)):
        for p in picks:
            p["team_score"] = team_score(p, weights)
            p["team_verdict"] = verdict(p)
            if p["symbol"] not in seen or seen[p["symbol"]]["team_score"] < p["team_score"]:
                seen[p["symbol"]] = {**p, "from_list": kind}
    ranked = sorted(seen.values(), key=lambda p: p["team_score"], reverse=True)
    per_sector = {}
    for h in held:
        per_sector[h.get("sector")] = per_sector.get(h.get("sector"), 0) + 1
    held_syms = {h["symbol"] for h in held}
    buys, skipped = [], []
    for p in ranked:
        if p["symbol"] in held_syms:
            continue
        sec = p.get("sector")
        if p["team_verdict"] in ("Skip", "Weak"):
            continue
        if sec and per_sector.get(sec, 0) >= weather["max_per_sector"]:
            skipped.append(f"{p['symbol']} (already {weather['max_per_sector']} in {sec})")
            continue
        if len(buys) >= weather["max_new_buys"]:
            break
        buys.append({"symbol": p["symbol"], "name": p["name"], "score": p["team_score"], "sector": sec,
                     "from_list": p["from_list"]})
        per_sector[sec] = per_sector.get(sec, 0) + 1
    return {"buy_list": buys, "skipped_for_diversity": skipped[:5],
            "top": [{"symbol": p["symbol"], "name": p["name"], "team_score": p["team_score"], "verdict": p["team_verdict"],
                     "leia_score": p["score"], "from_list": p["from_list"]} for p in ranked[:10]]}
