"""
Your whole Public account, read directly from Public on this Mac (nothing is sent to GitHub).

  * current total = Public's own equity breakdown (cash + stocks + crypto + options ...)
  * daily history  = rebuilt backwards from today's holdings using your Public transaction history
                     (deposits, withdrawals, buys, sells, dividends) and daily closing prices from Public
  * profit/loss    = change in account value minus money you deposited (deposits aren't profit)
"""
import os, json, time, datetime as dt
from decimal import Decimal

HOME = os.path.expanduser("~")
KEY_PATHS = [os.path.join(HOME, "CopyTrader", ".public_secret"), os.path.join(HOME, "JARVIS-BTC", ".public_secret")]
OWN_KEY = KEY_PATHS[0]
SNAP_F = os.path.join(HOME, "CopyTrader", "account_snapshots.json")

EXTERNAL_IN = {"DEPOSIT", "WITHDRAWAL_RETURNED"}
EXTERNAL_OUT = {"WITHDRAWAL", "DEPOSIT_RETURNED"}
INCOME = {"DIVIDEND", "INTEREST", "REWARD"}


def load_key():
    for p in KEY_PATHS:
        try:
            k = open(p).read().strip()
            if k: return k
        except Exception:
            pass
    return None


def save_key(k):
    os.makedirs(os.path.dirname(OWN_KEY), exist_ok=True)
    old = os.umask(0o077)
    try:
        with open(OWN_KEY, "w") as f: f.write(k.strip())
    finally:
        os.umask(old)


def _v(x):
    return getattr(x, "value", x)


def signed_cash(t):
    """Cash effect of one transaction (+ money in, - money out), judged by its kind, not by the sign Public uses."""
    amt = t.get("net_amount")
    if amt is None: return 0.0
    amt = abs(float(amt))
    typ, sub, side, d = t.get("type"), t.get("sub_type"), t.get("side"), t.get("direction")
    if typ == "TRADE": return -amt if side == "BUY" else amt
    if sub in EXTERNAL_IN or sub in INCOME: return amt
    if sub in EXTERNAL_OUT or sub == "FEE": return -amt
    if d == "OUTGOING": return -amt
    if d == "INCOMING": return amt
    raw = float(t["net_amount"])
    return raw                                     # unknown kind: trust Public's sign


def external_flow(t):
    """Money you put in (+) or took out (-). Dividends/interest are profit, not deposits."""
    if t.get("type") != "MONEY_MOVEMENT": return 0.0
    sub = t.get("sub_type")
    if sub in EXTERNAL_IN or sub in EXTERNAL_OUT or (sub == "TRANSFER" and t.get("security_type") in (None, "", "CASH")):
        return signed_cash(t)
    return 0.0


def reconstruct(transactions, cash_now, qty_now, prices, start, end, value_now=None):
    """Rebuild end-of-day account value going BACKWARDS from today's known holdings.

    transactions: dicts with timestamp (datetime), type, sub_type, symbol, side, net_amount, quantity, direction
    cash_now: float; qty_now: {symbol: qty}; prices: {symbol: {date: close}} (any missing days are filled forward)
    Returns [{date, value, deposits, pnl}] oldest -> newest. pnl is relative to the first day shown.
    """
    days = [start + dt.timedelta(days=i) for i in range((end - start).days + 1)]
    by_day = {}
    for t in transactions:
        by_day.setdefault(t["timestamp"].date(), []).append(t)
    # price lookup with forward fill
    filled = {}
    for s, series in prices.items():
        last, out = None, {}
        for d in days:
            if d in series: last = series[d]
            out[d] = last
        # back-fill the very beginning with the first known price
        first = next((series[d] for d in sorted(series) if d >= days[0]), None)
        for d in days:
            if out[d] is None: out[d] = first
            else: break
        filled[s] = out
    cash, qty = float(cash_now), {k: float(v) for k, v in qty_now.items()}
    rows = []
    for d in reversed(days):
        val = cash + sum(q * (filled.get(s, {}).get(d) or 0.0) for s, q in qty.items() if abs(q) > 1e-9)
        rows.append({"date": d, "value": val, "flow": sum(external_flow(t) for t in by_day.get(d, []))})
        for t in by_day.get(d, []):                       # undo this day's transactions
            cash -= signed_cash(t)
            if t.get("type") == "TRADE" and t.get("symbol") and t.get("quantity") is not None:
                q = abs(float(t["quantity"]))
                qty[t["symbol"]] = qty.get(t["symbol"], 0.0) - (q if t.get("side") == "BUY" else -q)
    rows.reverse()
    if value_now is not None and rows:
        rows[-1]["value"] = float(value_now)               # today = Public's own live total
    dep = 0.0; base = rows[0]["value"] if rows else 0.0
    for i, r in enumerate(rows):
        if i > 0: dep += r["flow"]
        r["deposits"] = round(dep, 2)
        r["pnl"] = round(r["value"] - base - dep, 2)
        r["value"] = round(r["value"], 2)
        r["date"] = r["date"].isoformat()
        r.pop("flow")
    return rows


class PublicAccount:
    def __init__(self):
        self.c = None; self.err = None; self.cache = {}

    def connect(self):
        if self.c: return True
        key = load_key()
        if not key:
            self.err = "no_key"; return False
        try:
            from public_api_sdk import PublicApiClient, PublicApiClientConfiguration, ApiKeyAuthConfig
            c = PublicApiClient(ApiKeyAuthConfig(api_secret_key=key, validity_minutes=60), PublicApiClientConfiguration())
            accts = c.get_accounts().accounts
            brk = [a for a in accts if str(_v(a.account_type)) == "BROKERAGE"] or accts
            self.acct = brk[0].account_id
            self.c = PublicApiClient(ApiKeyAuthConfig(api_secret_key=key, validity_minutes=60),
                                     PublicApiClientConfiguration(default_account_number=self.acct))
            self.err = None; return True
        except Exception as e:
            self.err = f"Couldn't sign in to Public ({type(e).__name__}) - check your key"; return False

    def snapshot(self):
        p = self.c.get_portfolio()
        total = sum(float(e.value) for e in p.equity)
        positions = []
        for x in p.positions:
            positions.append({"symbol": x.instrument.symbol, "type": str(_v(x.instrument.type)), "qty": float(x.quantity),
                              "value": float(x.current_value or 0),
                              "gain": float(x.cost_basis.gain_value) if x.cost_basis and x.cost_basis.gain_value is not None else None})
        invested = sum(x["value"] for x in positions)
        snap = {"time": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), "total": round(total, 2),
                "cash": round(total - invested, 2), "invested": round(invested, 2), "positions": positions,
                "breakdown": {str(_v(e.type)): round(float(e.value), 2) for e in p.equity}}
        self._record(snap)
        return snap

    def _record(self, snap):
        try:
            hist = json.load(open(SNAP_F))
        except Exception:
            hist = []
        hist.append({"time": snap["time"], "total": snap["total"]})
        hist = hist[-5000:]
        os.makedirs(os.path.dirname(SNAP_F), exist_ok=True)
        json.dump(hist, open(SNAP_F, "w"))

    def transactions(self, start):
        from public_api_sdk.models.history import HistoryRequest
        out, token = [], None
        for _ in range(200):
            page = self.c.get_history(HistoryRequest(start=start, page_size=100, next_token=token))
            for t in page.transactions:
                out.append({"timestamp": t.timestamp.astimezone(), "type": _v(t.type), "sub_type": _v(t.sub_type), "symbol": t.symbol,
                            "security_type": _v(t.security_type), "side": _v(t.side), "net_amount": t.net_amount,
                            "quantity": t.quantity, "direction": _v(t.direction), "description": t.description})
            token = page.next_token
            if not token or not page.transactions: break
        return out

    def daily_closes(self, symbol, itype, start):
        from public_api_sdk import InstrumentType
        from public_api_sdk.models.historic_data import BarPeriod, BarAggregation
        span = (dt.date.today() - start).days
        period = BarPeriod.YEAR if span <= 365 else BarPeriod.FIVE_YEARS
        it = InstrumentType.CRYPTO if itype == "CRYPTO" else InstrumentType.EQUITY
        r = self.c.get_bars(symbol, period, instrument_type=it, aggregation=BarAggregation.ONE_DAY)
        out = {}
        for b in r.regular_market.bars:
            d = dt.date.fromisoformat(str(b.timestamp)[:10])
            out[d] = float(b.close)
        return out

    def history(self, snap):
        """Daily account value + P&L since the first transaction (max ~5 years). Only daily prices are cached (30 minutes);
        the total, deposits and trades are always current, so profit/loss matches the live total."""
        if self.cache.get("t", 0) < time.time() - 1800:
            self.cache = {"t": time.time(), "prices": {}}
        end = dt.date.today()
        start_dt = dt.datetime.combine(end - dt.timedelta(days=5 * 365), dt.time(), dt.timezone.utc)
        tx = self.transactions(start_dt)
        if tx:
            start = min(t["timestamp"].date() for t in tx)
        else:
            start = end - dt.timedelta(days=30)
        start = max(start, end - dt.timedelta(days=5 * 365))
        held = {p["symbol"]: p for p in snap["positions"]}
        symbols = set(held) | {t["symbol"] for t in tx if t.get("type") == "TRADE" and t.get("symbol")}
        types = {s: held[s]["type"] if s in held else next((t["security_type"] for t in tx if t.get("symbol") == s), "EQUITY") for s in symbols}
        prices = dict(self.cache["prices"])
        for s in symbols:
            if s in prices: continue
            if types[s] not in ("EQUITY", "CRYPTO"):
                continue                                   # options etc: valued only today (Public's live number)
            try:
                prices[s] = self.cache["prices"][s] = self.daily_closes(s, types[s], start)
            except Exception:
                pass
            time.sleep(0.12)                              # stay under Public's 10 requests/second limit
        # symbols without price history: hold them at today's value per unit
        for s, p in held.items():
            if s not in prices and p["qty"]:
                prices[s] = {end: p["value"] / p["qty"]}
        qty_now = {s: p["qty"] for s, p in held.items()}
        return reconstruct(tx, snap["cash"], qty_now, prices, start, end, value_now=snap["total"])
