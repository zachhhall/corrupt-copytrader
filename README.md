# corrupt-copytrader

Copies new stock purchases disclosed by selected members of Congress. Runs on GitHub Actions — no computer needed.

- **Who it follows:** sitting members who received direct AIPAC PAC contributions (FEC, 2022–26 cycles) and whose
  past disclosed purchases, copied at the filing date, beat the S&P 500 (2024–now). Up to 50; currently 18
  (only 18 have a positive record). Refreshed monthly (`research` workflow). List: `data/follow.json`.
- **What it does:** member files a stock (or call-option) purchase → buy $5 of the stock. Member files a sale of a
  stock we copied from them → sell those shares. Orders found outside market hours wait for the next run in hours.
- **When:** every 15 minutes, 24/7 (`copybot` workflow; each run lasts ~5.5h and starts its replacement).
- **Mode:** simulation by default (a $100 paper account). The app's **Go live** button creates `control/LIVE`, which switches to real orders on Public
  using the `PUBLIC_API_SECRET` repository secret. `"enabled": false` pauses it.
- **Mac app (AIPAC Trader):** `mac/` — shows copied trades and holdings with no login (reads this public repo); control buttons open the right GitHub page.

Reality check (from `research/rank.py`): ranked on filings up to mid-2025 and judged on later filings, copies of the
top group beat the S&P 500 by about +0.02% per trade — roughly the same as holding the index. Filings arrive about
four weeks after the actual trade.
