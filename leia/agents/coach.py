"""Coach: checks whose calls actually worked and adjusts how much each agent counts.

Compares picks where an agent was positive against the rest, one week later and versus the S&P 500.
Until there are at least MIN_N graded picks on each side, everyone counts the same (weight 1.0).
"""
from __future__ import annotations

MIN_N = 20
AGENTS = {"chart": "Chartist", "scout": "Scout", "insider": "Insider Watch"}


def review(rows):
    out = {"min_n": MIN_N, "agents": {}, "weights": {}}
    for key, label in AGENTS.items():
        tagged = [r for r in rows if "5d_vs_spy" in r and isinstance(r.get("team"), dict) and key in r["team"]]
        pos = [r["5d_vs_spy"] for r in tagged if r["team"][key] > 0]
        rest = [r["5d_vs_spy"] for r in tagged if r["team"][key] <= 0]
        avg = lambda v: round(sum(v) / len(v), 2) if v else None  # noqa: E731
        info = {"label": label, "n_positive": len(pos), "n_rest": len(rest), "avg_positive": avg(pos), "avg_rest": avg(rest)}
        if len(pos) >= MIN_N and len(rest) >= MIN_N:
            edge = avg(pos) - avg(rest)
            w = round(max(0.5, min(1.5, 1 + edge / 4)), 2)
            info.update(edge=round(edge, 2), status="graded",
                        note=(f"When {label} liked a pick, it beat the others by {edge:+.1f}% a week later"
                              if edge >= 0 else f"When {label} liked a pick, it lagged the others by {abs(edge):.1f}% a week later"))
        else:
            w = 1.0
            need = max(0, MIN_N - len(pos)) + max(0, MIN_N - len(rest))
            info.update(status="learning", note=f"Still learning: needs about {need} more graded picks before judging {label}")
        info["weight"] = w
        out["agents"][key] = info
        out["weights"][key] = w
    return out
