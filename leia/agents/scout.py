"""Scout: scans recent headlines for upcoming catalysts (launches, FDA decisions, deals, contracts)."""
from __future__ import annotations

import email.utils
import re
import urllib.parse
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone

import requests

from . import sec

UA = {"User-Agent": "Mozilla/5.0 (Leia personal stock scanner)"}
# (label, pattern, weight). Positive weights are potential upside catalysts, negative ones are red flags.
KINDS = [
    ("FDA / approval", r"\bFDA\b|PDUFA|approv(al|es|ed)|clearance|breakthrough therapy|fast track", 2),
    ("Trial results", r"phase (1|2|3|i{1,3})\b|topline|trial (data|results)|met (its )?primary endpoint", 1),
    ("Launch", r"\blaunch(es|ed|ing)?\b|unveil|introduc(es|ed)|rolls? out|debut", 1),
    ("Deal / contract", r"contract|award(ed)?|partnership|collaborat|agreement|licens", 1),
    ("Takeover", r"acquir|acquisition|buyout|takeover|merger|to be bought", 2),
    ("Upgrade", r"upgrade|raises? (price )?target|initiat\w+ (at|with) buy|outperform", 1),
    ("Guidance raised", r"raises? (its |full[- ]year )?(guidance|outlook|forecast)|record (revenue|quarter)", 1),
    ("Downgrade", r"downgrade|cuts? (price )?target|underperform", -1),
    ("Trouble", r"lawsuit|probe|investigation|recall|delay|halt|miss(es|ed)? |cuts? (guidance|outlook)|offering|dilut|CRL|complete response letter|bankrupt", -2),
]


def _short_name(name):
    n = re.sub(r",? (Inc\.?|Corp(oration)?\.?|Ltd\.?|plc|PLC|N\.V\.|S\.A\.|AG|Holdings?|Group|Co\.?|Company|Limited|Class [A-Z])\b.*$", "", name or "")
    return n.strip() or name


def _google(symbol, name, days=10):
    q = f'"{_short_name(name)}" OR "{symbol} stock" when:{days}d'
    url = "https://news.google.com/rss/search?" + urllib.parse.urlencode({"q": q, "hl": "en-US", "gl": "US", "ceid": "US:en"})
    r = requests.get(url, headers=UA, timeout=15)
    r.raise_for_status()
    out = []
    for it in ET.fromstring(r.content).findall(".//item")[:25]:
        try:
            when = email.utils.parsedate_to_datetime(it.findtext("pubDate"))
        except Exception:  # noqa: BLE001
            when = None
        out.append({"title": (it.findtext("title") or "").strip(), "url": it.findtext("link"),
                    "publisher": it.findtext("source"), "when": when})
    return out


def scan(symbol, name, yahoo_news=None):
    """Return {catalysts: [...], score, flags} from the last ~10 days of headlines, or None if nothing found."""
    items = []
    try:
        items = _google(symbol, name)
    except Exception:  # noqa: BLE001
        pass
    for n in yahoo_news or []:
        items.append({**n, "when": None})
    key = _short_name(name).split()[0].lower() if name else symbol.lower()
    cutoff = datetime.now(timezone.utc) - timedelta(days=10)
    found, seen = [], set()
    for it in items:
        t = it["title"]
        low = t.lower()
        if key not in low and symbol.lower() not in re.findall(r"[a-z]+", low):
            continue  # headline isn't really about this company
        if it["when"] and it["when"] < cutoff:
            continue
        for label, pat, w in KINDS:
            if re.search(pat, t, re.I):
                sig = (label, low[:60])
                if sig not in seen:
                    seen.add(sig)
                    found.append({"kind": label, "weight": w, "title": re.sub(r" - [^-]+$", "", t), "url": it.get("url"),
                                  "publisher": it.get("publisher"), "date": it["when"].date().isoformat() if it["when"] else None})
                break
    filings = sec.events(symbol) or []
    found = filings + found
    if not found:
        return {"score": 0, "catalysts": [], "headlines": len(items), "filings": 0}
    found.sort(key=lambda f: abs(f["weight"]), reverse=True)
    score = max(-2, min(2, sum(f["weight"] for f in found[:4])))
    return {"score": score, "catalysts": found[:4], "headlines": len(items), "filings": len(filings)}
