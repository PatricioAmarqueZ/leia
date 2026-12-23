# Leia

A daily market scanner with a British accent. Leia screens every liquid US stock, ranks short-term setups and
steadier holds, explains each pick, and grades her own past calls. Not financial advice.

## Run locally
    python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
    .venv/bin/python -m leia.run --no-push
    python3 -m http.server 8765 --directory docs   # then open http://localhost:8765

## Run in the cloud (free)
1. Push this folder to a GitHub repository.
2. Settings > Pages: deploy from branch `main`, folder `/docs`.
3. Install the ntfy app on your phone and subscribe to a private topic name.
4. Settings > Secrets and variables > Actions: secret `NTFY_TOPIC` (your topic), variable `LEIA_DASHBOARD_URL` (your Pages URL).
The workflow in `.github/workflows/leia.yml` then scans before the open and after the close every weekday.

## API (for a future Jarvis-style assistant)
The dashboard's data is plain JSON at stable URLs under your Pages site:
- `data/latest.json`: today's greeting, summary, picks, reasons, risks, analyst targets
- `data/scorecard.json`: how past picks performed
- `data/history/YYYY-MM-DD.json`: every past scan

## Layout
- `leia/sources.py` data (Yahoo Finance, free and unofficial)
- `leia/signals.py` scoring weights, reasons and risk flags
- `leia/persona.py` Leia's voice
- `leia/scorecard.py` pick log and grading
- `leia/notify.py` phone push
- `docs/` dashboard and JSON output

## Leia's agent team (`leia/agents/`)

| Agent | Job |
|---|---|
| Scout | Scans the last ~10 days of headlines (Google News + Yahoo) for launches, FDA decisions, deals, upgrades and red flags |
| Chartist | Reads each pick's chart: trend, breakouts, overbought (RSI), support/resistance |
| Insider Watch | Flags open-market buys by executives (SEC Form 4 data via Yahoo) |
| Risk Manager | Market weather from the S&P 500 trend and VIX; caps new buys and stocks per sector |
| Trader | Combines everything into a team score and a buy list for the Team practice bot |
| Coach | Grades whose calls worked a week later and adjusts each agent's weight (after 20+ graded picks each side) |
| Boss | Runs them all, checks each finished with fresh data, writes the daily team report |

All rule-based and free. Nothing trades real money.

## Getting real feedback

- **Backtest** (`python -m leia.backtest`, also every Sunday in the cloud): replays Leia's own scoring on two years
  of prices for every stock, buying at the next day's open, and compares her picks and 27+12 bot rule sets with
  random stocks. Price and volume only, and today's stock list (survivorship bias), so the random comparison is the
  fair test. Results: `docs/data/backtest.json` and the dashboard's Backtest section.
- **Test bots**: the Patient bot (Fast bot's picks, held 20 days, -10% stop, no target) and the Random bot
  (random stocks, Fast bot rules) run beside the others, so rules and luck are graded live.
- **Readiness checklist** (`leia/readiness.py`): seven goals written down in advance (backtest beats random,
  live picks beat the S&P after 20 days, 50+ trades, 60+ trading days, beats the S&P and the Random bot,
  worst drop under 15%, still ahead without the 2 best trades). Evidence, not a guarantee; the decision is yours.
