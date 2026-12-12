"""Direct SEC EDGAR feed for Scout (8-K company events, share offerings) and Insider Watch (Form 4 trades).

The SEC asks automated readers to identify themselves with a contact email. It is read from the
SEC_CONTACT environment variable (a private GitHub secret in the cloud) and never written into the code.
Without it, every function here returns None and the agents fall back to Yahoo data.
"""
from __future__ import annotations

import os
import threading
import time
import xml.etree.ElementTree as ET
from datetime import date, timedelta

import requests

_lock = threading.Lock()
_last = [0.0]
_cik = {}

# 8-K item codes -> (plain-English label, weight). Weight > 0 is a possible catalyst, < 0 a red flag.
ITEMS = {
    "1.01": ("Signed a major agreement", 1), "1.02": ("Ended a major agreement", -1),
    "1.03": ("Bankruptcy filing", -2), "2.01": ("Completed an acquisition or sale", 1),
    "2.05": ("Restructuring / layoffs", -1), "2.06": ("Wrote down assets", -1),
    "3.01": ("Delisting warning", -2), "4.02": ("Restated its financials", -2),
    "5.02": ("Leadership change", 0), "7.01": ("Company announcement", 0), "8.01": ("Company announcement", 0),
}
OFFERINGS = {"S-1", "S-3", "424B5", "424B4", "424B3", "S-1/A", "S-3/A"}


def enabled():
    return bool(os.environ.get("SEC_CONTACT"))


def _get(url):
    with _lock:  # SEC allows 10 requests a second; stay well under it
        wait = 0.15 - (time.time() - _last[0])
        if wait > 0:
            time.sleep(wait)
        _last[0] = time.time()
    r = requests.get(url, headers={"User-Agent": f"Leia personal stock scanner {os.environ['SEC_CONTACT']}"}, timeout=20)
    r.raise_for_status()
    return r


def cik(symbol):
    if not _cik:
        for row in _get("https://www.sec.gov/files/company_tickers.json").json().values():
            _cik[row["ticker"].upper()] = int(row["cik_str"])
    return _cik.get(symbol.upper().replace(".", "-"))


def _recent(symbol):
    c = cik(symbol)
    if not c:
        return None, None
    rec = _get(f"https://data.sec.gov/submissions/CIK{c:010d}.json").json()["filings"]["recent"]
    rows = [dict(zip(rec, vals)) for vals in zip(*rec.values())]
    return c, rows


def _link(c, row):
    acc = row["accessionNumber"].replace("-", "")
    return f"https://www.sec.gov/Archives/edgar/data/{c}/{acc}/{row['accessionNumber']}-index.htm"


def events(symbol, days=10):
    """Recent 8-K events and share-offering filings as Scout catalysts, or None if unavailable."""
    if not enabled():
        return None
    try:
        c, rows = _recent(symbol)
    except Exception:  # noqa: BLE001
        return None
    if not rows:
        return []
    cutoff = (date.today() - timedelta(days=days)).isoformat()
    out = []
    for r in rows:
        if r["filingDate"] < cutoff:
            break
        if r["form"] in ("8-K", "8-K/A"):
            codes = [i.strip() for i in (r.get("items") or "").split(",") if i.strip() in ITEMS]
            if not codes:
                continue
            code = min(codes, key=lambda i: -abs(ITEMS[i][1]))  # most important item first
            label, w = ITEMS[code]
            out.append({"kind": "SEC filing", "weight": w, "title": f"{label} (8-K item {code})",
                        "url": _link(c, r), "publisher": "SEC EDGAR", "date": r["filingDate"]})
        elif r["form"] in OFFERINGS:
            out.append({"kind": "Share offering", "weight": -1, "title": f"Filed to sell new shares ({r['form']}): can dilute holders",
                        "url": _link(c, r), "publisher": "SEC EDGAR", "date": r["filingDate"]})
    return out[:3]


def _txt(el, path):
    x = el.find(path)
    return (x.text or "").strip() if x is not None and x.text else ""


def insider(symbol, days=60, max_filings=8):
    """Open-market insider buys and sells from Form 4 filings, in Insider Watch's format, or None."""
    if not enabled():
        return None
    try:
        c, rows = _recent(symbol)
    except Exception:  # noqa: BLE001
        return None
    if not rows:
        return {"buys": 0, "buy_value": 0, "sells": 0, "sell_value": 0, "score": 0, "note": None, "source": "SEC"}
    cutoff = (date.today() - timedelta(days=days)).isoformat()
    forms = [r for r in rows if r["form"] == "4" and r["filingDate"] >= cutoff][:max_filings]
    buys, sells, buyers = [], [], {}
    for r in forms:
        try:
            doc = r["primaryDocument"].split("/")[-1]
            acc = r["accessionNumber"].replace("-", "")
            root = ET.fromstring(_get(f"https://www.sec.gov/Archives/edgar/data/{c}/{acc}/{doc}").content)
        except Exception:  # noqa: BLE001
            continue
        name = _txt(root, ".//reportingOwner/reportingOwnerId/rptOwnerName").title()
        rel = root.find(".//reportingOwner/reportingOwnerRelationship")
        yes = lambda tag: rel is not None and _txt(rel, tag) in ("1", "true")  # noqa: E731
        role = ((_txt(rel, "officerTitle") if rel is not None else "") or ("Director" if yes("isDirector") else
                "Major shareholder (10%+)" if yes("isTenPercentOwner") else "Insider"))
        for t in root.findall(".//nonDerivativeTable/nonDerivativeTransaction"):
            code = _txt(t, "transactionCoding/transactionCode")
            try:
                val = float(_txt(t, "transactionAmounts/transactionShares/value") or 0) * \
                    float(_txt(t, "transactionAmounts/transactionPricePerShare/value") or 0)
            except ValueError:
                val = 0.0
            if code == "P":
                buys.append(val)
                buyers.setdefault(name, role)
            elif code == "S":
                sells.append(val)
    bv, sv = sum(buys), sum(sells)
    score, note = 0, None
    if buys:
        score = 2 if len(buyers) >= 2 or bv >= 1e6 else 1
        who = ", ".join(f"{n} ({r})" for n, r in list(buyers.items())[:2])
        note = f"{len(buyers)} insider{'s' if len(buyers) > 1 else ''} bought ${bv:,.0f} on the open market in the last {days} days: {who}"
    elif sv >= 5e6 and len(sells) >= 3:
        score = -1
        note = f"Insiders sold ${sv:,.0f} in the last {days} days (often routine, but worth knowing)"
    return {"buys": len(buys), "buy_value": round(bv), "sells": len(sells), "sell_value": round(sv),
            "score": score, "note": note, "source": "SEC"}
