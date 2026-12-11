"""Leia's agent team. Each agent looks at the day's picks from one angle and reports back to the Boss.

  scout     - upcoming catalysts in the news: launches, FDA decisions, deals, contracts
  chartist  - reads each pick's price chart: trend, support/resistance, overbought, breakouts
  insider   - flags when a company's own executives buy its stock
  risk      - market weather and diversification limits for the Trader
  trader    - combines every view into a team score and a buy list for the Team bot
  coach     - checks which agents' calls actually worked and adjusts how much each one counts
  boss      - runs everyone, checks they finished with fresh data, writes the daily team report

All rule-based and free. None of them places real trades.
"""
