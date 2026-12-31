"""
corrupt-copytrader bot - runs on GitHub Actions on a schedule (no computer needed).

Each run:
  1. reads state/config.json (enabled? sim or live? $ per trade)
  2. looks for NEW House + Senate trade filings by the members in data/follow.json
  3. member bought a stock (or a call option)  -> buy $5 of that stock
     member sold a stock we copied from them   -> sell the shares we bought because of them
     a copied stock is up take_profit_pct (20%) or more vs what we paid -> sell all our copied shares of it
  4. trades found outside market hours wait in a queue and fill at the next run during market hours
  5. writes state/portfolio.json, state/trades.json, state/status.json (the Mac app reads these)

SIM mode trades a $100 paper account at live prices. LIVE mode sends real orders to Public using the
PUBLIC_API_SECRET repository secret (never stored in the repo).
"""
import json, os, re, sys, time, uuid, datetime as dt, traceback
from zoneinfo import ZoneInfo
import pandas as pd

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from research import house, senate
from research.common import get

ST = os.path.join(ROOT, "state")
ET = ZoneInfo("America/New_York")
NOW = dt.datetime.now(dt.timezone.utc)
LOG = []


def say(msg):
    line = NOW.astimezone(ET).strftime("%Y-%m-%d %H:%M ET") + "  " + msg
    print(line, flush=True); LOG.append(line)


def load(name, default):
    try:
        with open(os.path.join(ST, name)) as f: return json.load(f)
    except Exception: return default


def save(name, obj):
    with open(os.path.join(ST, name), "w") as f: json.dump(obj, f, indent=1, default=str)


def market_open():
    t = NOW.astimezone(ET)
    return t.weekday() < 5 and dt.time(9, 35) <= t.time() <= dt.time(15, 55)


# ----------------------------------------------------------------------------- prices
def last_prices(tickers):
    import yfinance as yf
    tickers = sorted(set(tickers))
    if not tickers: return {}
    out = {}
    d = yf.download([t.replace(".", "-") for t in tickers], period="5d", interval="1m" if market_open() else "1d",
                    progress=False, auto_adjust=False, threads=True)["Close"]
    if isinstance(d, pd.Series): d = d.to_frame(tickers[0].replace(".", "-"))
    for t in tickers:
        col = t.replace(".", "-")
        if col in d.columns:
            s = d[col].dropna()
            if len(s): out[t] = float(s.iloc[-1])
    return out


# ----------------------------------------------------------------------------- filings
def followed():
    f = load("../data/follow.json", {"members": []})
    mem = pd.read_csv(os.path.join(ROOT, "data", "members.csv"), dtype={"district": str})
    ids = {m["bioguide"] for m in f["members"]}
    return mem[mem.bioguide.isin(ids)].copy()


def house_key(row):
    d = str(row.district).replace(".0", "")
    d = int(d) if d not in ("", "nan") else 0
    keys = {f"{row.state}{d:02d}"}
    if d in (0, 1): keys |= {f"{row.state}AL", f"{row.state}00"}
    return keys


def new_filings(seen, fol):
    """Return list of (filing_meta, trades) for unseen filings by followed members."""
    out = []
    hmap = {}
    for _, r in fol[fol.chamber == "house"].iterrows():
        for k in house_key(r): hmap[k] = (r.bioguide, r["name"])
    years = {NOW.year} | ({NOW.year - 1} if NOW.month == 1 else set())
    try:
      for y in sorted(years):
        for m in house.index(y):
            key = "H" + m["doc"]
            if key in seen: continue
            who = hmap.get(m["statedst"].upper())
            if who and seen.get("_init") is not None:
                meta, rows, st = house.parse_pdf(m)
                out.append(({"chamber": "house", "doc": m["doc"], "filed": m["filed"], "bioguide": who[0], "member": who[1], "status": st}, rows or []))
            seen[key] = str(NOW.date())
    except Exception as e:
        say(f"House filing site problem ({type(e).__name__}: {e}) - will retry next run")
    sen = fol[fol.chamber == "senate"]

    def norm(x): return re.sub(r"[^a-z]", "", str(x).lower())
    start = (NOW - dt.timedelta(days=10)).strftime("%m/%d/%Y 00:00:00")
    try:
        reps = senate.reports(start)
    except Exception as e:
        say(f"Senate filing site problem ({type(e).__name__}: {e}) - will retry next run"); reps = []
    for rep in reps:
        first, last, office, linkhtml, filed = rep[:5]
        m = re.search(r'href="([^"]+)"', linkhtml)
        if not m: continue
        key = "S" + m.group(1)
        if key in seen: continue
        c = sen[sen["last"].map(norm) == norm(last)]
        if len(c) > 1:
            c = c[(c["first"].map(norm) == norm(first)) | (c["nickname"].fillna("").map(norm) == norm(first))]
        if not len(c) or seen.get("_init") is None:
            seen[key] = str(NOW.date()); continue
        if "/ptr/" not in m.group(1):
            seen[key] = str(NOW.date())
            say(f"Paper filing by {c['name'].iloc[0]} can't be read automatically - skipped"); continue
        try:
            rows = senate.parse(m.group(1))
        except Exception as e:
            say(f"Couldn't read a Senate filing by {c['name'].iloc[0]} ({e}) - will retry next run"); continue
        seen[key] = str(NOW.date())
        fd = dt.datetime.strptime(filed, "%m/%d/%Y").date().isoformat()
        out.append(({"chamber": "senate", "doc": m.group(1), "filed": fd, "bioguide": c.bioguide.iloc[0], "member": c["name"].iloc[0], "status": "ok"}, rows))
    return out


# ----------------------------------------------------------------------------- broker (live)
class Public:
    def __init__(self):
        from public_api_sdk import PublicApiClient, PublicApiClientConfiguration, ApiKeyAuthConfig
        sec = os.environ["PUBLIC_API_SECRET"]
        c = PublicApiClient(ApiKeyAuthConfig(api_secret_key=sec, validity_minutes=60), PublicApiClientConfiguration())
        accts = c.get_accounts().accounts
        brk = [a for a in accts if str(getattr(a.account_type, "value", a.account_type)) == "BROKERAGE"]
        self.acct = (brk or accts)[0].account_id
        self.c = PublicApiClient(ApiKeyAuthConfig(api_secret_key=sec, validity_minutes=60),
                                 PublicApiClientConfiguration(default_account_number=self.acct))

    def cash(self):
        p = self.c.get_portfolio(); bp = p.buying_power
        return float(bp.cash_only_buying_power if bp.cash_only_buying_power is not None else bp.buying_power or 0)

    def holdings(self):
        """{symbol: (shares really held, Public's own price per share)} for stocks."""
        out = {}
        for x in self.c.get_portfolio().positions:
            if str(getattr(x.instrument.type, "value", x.instrument.type)) != "EQUITY": continue
            q = float(x.quantity)
            if q > 0: out[x.instrument.symbol] = (q, float(x.current_value or 0) / q)
        return out

    def order(self, ticker, buy, usd=None, qty=None):
        from decimal import Decimal, ROUND_DOWN
        from public_api_sdk import (OrderRequest, OrderInstrument, InstrumentType, OrderSide, OrderType,
                                    OrderExpirationRequest, TimeInForce)
        o = self.c.place_order(OrderRequest(
            order_id=str(uuid.uuid4()), instrument=OrderInstrument(symbol=ticker, type=InstrumentType.EQUITY),
            order_side=OrderSide.BUY if buy else OrderSide.SELL, order_type=OrderType.MARKET,
            expiration=OrderExpirationRequest(time_in_force=TimeInForce.DAY),
            amount=Decimal(f"{usd:.2f}") if usd else None,
            quantity=Decimal(str(qty)).quantize(Decimal("0.00001"), rounding=ROUND_DOWN) if qty else None))
        return str(o.order_id)


# ----------------------------------------------------------------------------- take profit
def take_profit(port, trades, pct, broker):
    """Sell every copied stock whose total gain (all copied lots together vs their cost) is at least pct %.

    Live: uses Public's own price and never sells more shares than Public says are held. broker=None means simulation.
    """
    held = broker.holdings() if broker else None
    px = {} if broker else last_prices(list(port["positions"]))
    for t in list(port["positions"]):
        lots = port["positions"][t]
        qty = sum(l["qty"] for l in lots.values()); cost = sum(l["cost"] for l in lots.values())
        if broker: have, p = held.get(t, (0.0, 0.0))
        else: have, p = qty, px.get(t) or 0.0
        if qty <= 0 or cost <= 0 or p <= 0 or have <= 0: continue
        gain = qty * p / cost - 1
        if gain * 100 < pct - 1e-9: continue
        sell = min(qty, have)
        try:
            oid = broker.order(t, False, qty=sell) if broker else "sim"
        except Exception as e:
            say(f"Public rejected the +{pct:g}% sale of {t} ({str(e)[:120]}) - will retry next run"); continue
        for bio, l in lots.items():
            usd = l["qty"] * sell / qty * p
            if not broker: port["cash"] += usd
            trades.append({"side": "SELL", "ticker": t, "bioguide": bio, "member": l["member"], "reason": "take_profit",
                           "their_amount": f"+{pct:g}% rule", "their_date": NOW.astimezone(ET).date().isoformat(), "filed": "auto-sell",
                           "asset": "ST", "time": NOW.isoformat(timespec="seconds"), "usd": round(usd, 2),
                           "qty": round(l["qty"] * sell / qty, 6), "price": p, "mode": "LIVE" if broker else "SIM", "order": oid,
                           "pnl": round(usd - l["cost"], 2)})
        del port["positions"][t]
        say(f"{'LIVE' if broker else 'SIM'} SELL {t} (${sell * p:.2f}, P&L {sell * p - cost:+.2f}) - up {gain:.1%}, +{pct:g}% rule")
        time.sleep(0.3)


# ----------------------------------------------------------------------------- main
def main():
    cfg = load("config.json", {})
    status = {"last_run": NOW.isoformat(timespec="seconds"), "mode": cfg.get("mode", "sim"), "enabled": cfg.get("enabled", True),
              "market_open": market_open(), "error": None}
    live = cfg.get("mode") == "live" or os.path.exists(os.path.join(ROOT, "control", "LIVE"))
    status["mode"] = "live" if live else "sim"
    status["public_key_set"] = bool(os.getenv("PUBLIC_API_SECRET"))
    book = "portfolio_live.json" if live else "portfolio.json"
    port = load(book, {"cash": 0.0 if live else cfg.get("sim_start_cash", 100.0), "positions": {},
                       "start_cash": None if live else cfg.get("sim_start_cash", 100.0)})
    trades = load("trades.json", [])
    seen = load("seen.json", {})
    queue = load("queue.json", [])
    if live:
        if not status["public_key_set"]:
            status["public_ok"] = False
            say("LIVE mode is on but PUBLIC_API_SECRET isn't saved in GitHub - no live orders until it is")
        else:
            try:
                Public(); status["public_ok"] = True
            except Exception as e:
                status["public_ok"] = False
                say(f"LIVE mode: couldn't sign in to Public ({type(e).__name__}) - check the key")
    per = float(cfg.get("per_trade_usd", 5.0))
    try:
        fol = followed()
        status["following"] = len(fol)
        first_run = seen.get("_init") is None
        found = new_filings(seen, fol)
        if first_run:
            seen["_init"] = str(NOW.date())
            say(f"First run: recorded {len(seen) - 1} existing filings as already seen. Watching {len(fol)} members for NEW filings.")
        for meta, rows in found:
            # judge each stock by the member's LATEST transaction in this filing:
            # bought then sold = already closed -> don't buy; sold then bought = holding -> buy
            last = {}
            for r in sorted(rows, key=lambda r: r["traded"]):
                if r["type"] in ("buy", "sell"): last[r["ticker"]] = r
            buys = [r for r in last.values() if r["type"] == "buy" and not r.get("put") and (r["asset"] == "ST" or cfg.get("copy_options_as_stock", True))]
            sells = [r for r in last.values() if r["type"] == "sell"]
            say(f"New {meta['chamber']} filing by {meta['member']} ({meta['filed']}): {len(buys)} buys, {len(sells)} sells"
                + ("" if meta["status"] == "ok" else f" [{meta['status']}]"))
            def lo(a):
                m = re.search(r"\$([\d,]+)", str(a)); return int(m.group(1).replace(",", "")) if m else 0
            for r in sorted({x["ticker"]: x for x in buys}.values(), key=lambda x: -lo(x["amount"])):
                queue.append({"side": "BUY", "ticker": r["ticker"], "bioguide": meta["bioguide"], "member": meta["member"],
                              "their_amount": r["amount"], "their_date": r["traded"], "filed": meta["filed"], "asset": r["asset"]})
            for r in {x["ticker"]: x for x in sells}.values():
                queue.append({"side": "SELL", "ticker": r["ticker"], "bioguide": meta["bioguide"], "member": meta["member"],
                              "their_amount": r["amount"], "their_date": r["traded"], "filed": meta["filed"], "asset": r["asset"]})

        # never copy the same disclosed trade twice (queue or already done)
        mode_tag = "LIVE" if live else "SIM"
        done = {(t.get("side"), t.get("ticker"), t.get("bioguide"), t.get("filed")) for t in trades if t.get("mode") == mode_tag}
        uniq, keys = [], set()
        for q in queue:
            k = (q["side"], q["ticker"], q["bioguide"], q["filed"])
            if k in keys or k in done: continue
            keys.add(k); uniq.append(q)
        queue = uniq
        if not cfg.get("enabled", True):
            say(f"Bot is paused - {len(queue)} order(s) waiting")
        elif queue and not market_open():
            say(f"Market closed - {len(queue)} order(s) will fill at the next run during market hours")
        elif queue and live and not status.get("public_ok"):
            say(f"LIVE mode can't reach Public - {len(queue)} order(s) waiting")
        elif queue:
            broker = Public() if live else None
            px = last_prices([q["ticker"] for q in queue])
            keep = []
            cap = int(cfg.get("max_buys_per_filing", 3)); capped = 0
            # member rank = position in the follow list (best copy record first)
            ranks = {m["bioguide"]: i + 1 for i, m in enumerate(load("../data/follow.json", {"members": []})["members"])}
            no_cap_top = int(cfg.get("no_limit_top_n", 10))
            big_top = int(cfg.get("bigger_buys_top_n", 15)); big_usd = float(cfg.get("bigger_buy_usd", 10.0))
            rank = lambda q: ranks.get(q["bioguide"], 999)
            # sells first (they free up cash), then buys from the best-ranked members
            queue = sorted(queue, key=lambda q: (q["side"] != "SELL", rank(q)))
            for q in queue:
                t = q["ticker"]; p = px.get(t)
                per = big_usd if rank(q) <= big_top else float(cfg.get("per_trade_usd", 5.0))
                if p is None:
                    say(f"No price for {t} - skipped (delisted or not a US stock)"); continue
                if q["side"] == "BUY":
                    fk = (q["bioguide"], q["filed"])
                    used = sum(1 for x in trades if x.get("side") == "BUY" and x.get("mode") == ("LIVE" if live else "SIM")
                               and (x.get("bioguide"), x.get("filed")) == fk)
                    if used >= cap and rank(q) > no_cap_top:
                        capped += 1; continue
                pos = port["positions"].setdefault(t, {})
                if q["side"] == "BUY":
                    cash = broker.cash() if live else port["cash"]
                    if cash < per:
                        say(f"Not enough cash for {t} (${cash:.2f}) - skipped")
                        if not pos: port["positions"].pop(t, None)
                        continue
                    try:
                        oid = broker.order(t, True, usd=per) if live else "sim"
                    except Exception as e:
                        say(f"Public rejected BUY {t} ({str(e)[:120]}) - skipped")
                        if not pos: port["positions"].pop(t, None)
                        continue
                    qty = per / p
                    if not live: port["cash"] -= per
                    else: port["invested_cost"] = round(port.get("invested_cost", 0) + per, 2)
                    lot = pos.setdefault(q["bioguide"], {"qty": 0.0, "cost": 0.0, "member": q["member"]})
                    lot["qty"] += qty; lot["cost"] += per
                    trades.append(dict(q, time=NOW.isoformat(timespec="seconds"), usd=per, qty=round(qty, 6), price=p,
                                       mode="LIVE" if live else "SIM", order=oid))
                    say(f"{'LIVE' if live else 'SIM'} BUY ${per:.2f} of {t} @ ${p:,.2f} - copying {q['member']} (#{rank(q)})")
                else:
                    lot = pos.get(q["bioguide"])
                    if not lot or lot["qty"] <= 0:
                        if not pos: port["positions"].pop(t, None)
                        continue      # we never copied this member into this stock
                    qty = lot["qty"]
                    try:
                        oid = broker.order(t, False, qty=qty) if live else "sim"
                    except Exception as e:
                        say(f"Public rejected SELL {t} ({str(e)[:120]}) - will retry next run")
                        keep.append(q); continue
                    usd = qty * p
                    if not live: port["cash"] += usd
                    trades.append(dict(q, time=NOW.isoformat(timespec="seconds"), usd=round(usd, 2), qty=round(qty, 6), price=p,
                                       mode="LIVE" if live else "SIM", order=oid, pnl=round(usd - lot["cost"], 2)))
                    say(f"{'LIVE' if live else 'SIM'} SELL {t} (${usd:.2f}, P&L {usd - lot['cost']:+.2f}) - {q['member']} sold")
                    del pos[q["bioguide"]]
                if not pos: port["positions"].pop(t, None)
                time.sleep(0.3)
            if capped: say(f"Skipped {capped} buy(s): limit of {cap} copied buys per filing (members ranked below #{no_cap_top})")
            queue = keep
        # take profit: sell anything up take_profit_pct or more (0 = off)
        tp = float(cfg.get("take_profit_pct", 0) or 0)
        if tp > 0 and cfg.get("enabled", True) and market_open() and port["positions"] and (not live or status.get("public_ok")):
            try:
                take_profit(port, trades, tp, Public() if live else None)
            except Exception as e:
                say(f"Couldn't check the +{tp:g}% rule ({type(e).__name__}: {str(e)[:120]}) - will retry next run")
        # value the book
        port["positions"] = {k: v for k, v in port["positions"].items() if v}
        held = list(port["positions"])
        px = last_prices(held) if held else {}
        val = 0.0
        for t, lots in port["positions"].items():
            q = sum(l["qty"] for l in lots.values()); c = sum(l["cost"] for l in lots.values())
            p = px.get(t)
            for l in lots.values():
                l["price"] = p; l["value"] = round(l["qty"] * p, 2) if p else None
            val += q * p if p else c
        port["invested_value"] = round(val, 2)
        port["total_value"] = round(val + port["cash"], 2) if not live else round(val, 2)
        port["updated"] = NOW.isoformat(timespec="seconds")
        say(f"Done. {len(port['positions'])} positions, paper value ${port['total_value']:.2f}" if not live
            else f"Done (LIVE). {len(port['positions'])} positions copied, worth ${port['total_value']:.2f}")
    except Exception as e:
        status["error"] = f"{type(e).__name__}: {e}"
        say("ERROR " + status["error"]); traceback.print_exc()
        status["trace"] = traceback.format_exc()[-3000:]
    status["log"] = (load("status.json", {}).get("log", []) + LOG)[-200:]
    status["queue"] = queue
    save(book, port); save("trades.json", trades); save("seen.json", seen); save("queue.json", queue); save("status.json", status)
    if status["error"]: sys.exit(1)


if __name__ == "__main__":
    main()
