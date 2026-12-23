"""
Live paper test of the 0DTE iron-condor bot, using REAL Public quotes. No money is used.

Same rules as the original backtest (premium.py / live_multi.py):
  * SPY entries at 90,120,150,180,210 min after the open; QQQ 150-240; IWM 150-270 (only if that
    symbol has an option expiring today)
  * skip if prior-day VIX is outside 11-35
  * skip unless ATM implied vol / realized vol since the open >= 1.2   (IV from real option prices,
    realized vol = Garman-Klass on today's 1-minute bars, as in the backtest)
  * short call and short put nearest 15 delta, $1 wings
  * skip if the credit is under 4% of the wing width
  * stop when the cost to close reaches 2x the entry credit (checked every minute)
  * at 15:45 ET close it, or let it expire if it's worth under $0.05
Fills are pessimistic: we SELL at the bid and BUY at the ask, every time, plus $0.05/contract per leg.
Mid-price results are recorded too, for comparison.

Everything is saved under condor/state/ so the test can be audited later.
"""
import json, math, os, sys, time, datetime as dt, traceback
from zoneinfo import ZoneInfo

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)
from quant import implied_vol, bs_greeks, MIN_PER_YEAR   # noqa: E402

ET = ZoneInfo("America/New_York")
ST = os.path.join(ROOT, "state")
os.makedirs(ST, exist_ok=True)
PLAN = {"SPY": (90, 120, 150, 180, 210), "QQQ": (150, 180, 210, 240), "IWM": (150, 180, 210, 240, 270)}
CFG = dict(short_delta=0.15, wing=1.0, stop_mult=2.0, exit_minute=375, expire_below=0.05, vix_min=11.0, vix_max=35.0,
           min_credit_pct=0.04, min_iv_rv=1.2, fee=0.05, entry_window=3)


def now_et():
    return dt.datetime.now(ET)


def minute_of_day(t=None):
    t = t or now_et()
    return (t.hour * 60 + t.minute) - (9 * 60 + 30)


def load(name, default):
    try:
        with open(os.path.join(ST, name)) as f: return json.load(f)
    except Exception: return default


def save(name, obj):
    with open(os.path.join(ST, name), "w") as f: json.dump(obj, f, indent=1, default=str)


def log_event(ev):
    ev = dict(ev, t=now_et().isoformat(timespec="seconds"))
    with open(os.path.join(ST, f"log-{now_et().date()}.jsonl"), "a") as f: f.write(json.dumps(ev, default=str) + "\n")
    print(json.dumps(ev, default=str)[:300], flush=True)


def gk_rv(bars):
    """Garman-Klass realized vol (annualized) from 1-minute OHLC dicts, as in quant.rv_garman_klass."""
    v = []
    for b in bars:
        o, h, l, c = b["o"], b["h"], b["l"], b["c"]
        if min(o, h, l, c) <= 0: continue
        v.append(0.5 * math.log(h / l) ** 2 - (2 * math.log(2) - 1) * math.log(c / o) ** 2)
    if not v: return None
    return math.sqrt(max(sum(v) / len(v), 0.0) * MIN_PER_YEAR)


# ----------------------------------------------------------------------------- market data (Public)
class Market:
    def __init__(self):
        from public_api_sdk import PublicApiClient, PublicApiClientConfiguration, ApiKeyAuthConfig
        sec = os.environ["PUBLIC_API_SECRET"]
        c = PublicApiClient(ApiKeyAuthConfig(api_secret_key=sec, validity_minutes=60), PublicApiClientConfiguration())
        accts = c.get_accounts().accounts
        brk = [a for a in accts if str(getattr(a.account_type, "value", a.account_type)) == "BROKERAGE"] or accts
        self.c = PublicApiClient(ApiKeyAuthConfig(api_secret_key=sec, validity_minutes=60),
                                 PublicApiClientConfiguration(default_account_number=brk[0].account_id))
        self._vix = {}

    def expirations(self, sym):
        from public_api_sdk import OrderInstrument, InstrumentType
        from public_api_sdk.models.option import OptionExpirationsRequest
        r = self.c.get_option_expirations(OptionExpirationsRequest(instrument=OrderInstrument(symbol=sym, type=InstrumentType.EQUITY)))
        return set(r.expirations)

    def chain(self, sym, exp):
        from public_api_sdk import OrderInstrument, InstrumentType
        from public_api_sdk.models.option import OptionChainRequest
        r = self.c.get_option_chain(OptionChainRequest(instrument=OrderInstrument(symbol=sym, type=InstrumentType.EQUITY), expiration_date=exp))
        out = {"C": {}, "P": {}}
        for cp, lst in (("C", r.calls), ("P", r.puts)):
            for q in lst:
                k = float(q.option_details.strike_price) if getattr(q, "option_details", None) else strike_from_osi(q.instrument.symbol)
                out[cp][k] = {"osi": q.instrument.symbol, "bid": f(q.bid), "ask": f(q.ask)}
        return out

    def quotes(self, symbols, itype="OPTION"):
        from public_api_sdk import OrderInstrument, InstrumentType
        it = getattr(InstrumentType, itype)
        out = {}
        for i in range(0, len(symbols), 100):
            for q in self.c.get_quotes([OrderInstrument(symbol=s, type=it) for s in symbols[i:i + 100]]):
                out[q.instrument.symbol] = {"bid": f(q.bid), "ask": f(q.ask), "last": f(q.last)}
        return out

    def spot(self, sym):
        q = self.quotes([sym], "EQUITY")[sym]
        if q["bid"] and q["ask"]: return (q["bid"] + q["ask"]) / 2
        return q["last"]

    def minute_bars(self, sym):
        from public_api_sdk import InstrumentType
        from public_api_sdk.models.historic_data import BarPeriod, BarAggregation
        r = self.c.get_bars(sym, BarPeriod.DAY, instrument_type=InstrumentType.EQUITY, aggregation=BarAggregation.ONE_MINUTE)
        today = now_et().date()
        out = []
        for b in r.regular_market.bars:
            ts = b.timestamp if isinstance(b.timestamp, dt.datetime) else dt.datetime.fromisoformat(str(b.timestamp).replace("Z", "+00:00"))
            ts = ts.astimezone(ET)
            if ts.date() == today:
                out.append({"m": minute_of_day(ts), "o": f(b.open), "h": f(b.high), "l": f(b.low), "c": f(b.close)})
        return out

    def vix_prior_close(self):
        d = now_et().date()
        if d not in self._vix:
            import yfinance as yf
            h = yf.download("^VIX", period="10d", interval="1d", progress=False, auto_adjust=False)["Close"].dropna()
            h = h.iloc[:, 0] if hasattr(h, "columns") else h
            prior = h[[x.date() < d for x in h.index]]
            self._vix[d] = float(prior.iloc[-1]) if len(prior) else None
        return self._vix[d]


def f(x):
    return None if x is None else float(x)


def strike_from_osi(osi):
    return int(osi[-8:]) / 1000.0


# ----------------------------------------------------------------------------- strategy
def try_entry(mk, sym, slot, m, exp):
    """Returns (position dict | None, skip reason)."""
    vix = mk.vix_prior_close()
    if vix is None or not (CFG["vix_min"] <= vix <= CFG["vix_max"]):
        return None, f"VIX {vix} outside 11-35"
    S = mk.spot(sym)
    ch = mk.chain(sym, exp)
    T = max((390 - m) / MIN_PER_YEAR, 1e-6)

    def mid(x): return (x["bid"] + x["ask"]) / 2 if x and x["bid"] is not None and x["ask"] is not None and x["ask"] > 0 else None

    def iv_of(cp, k):
        q = ch[cp].get(k); p = mid(q)
        if not p or p <= 0: return None
        try: return implied_vol(p, S, k, T, "C" if cp == "C" else "P")
        except Exception: return None

    ks = sorted(set(ch["C"]) & set(ch["P"]))
    if not ks: return None, "empty chain"
    katm = min(ks, key=lambda k: abs(k - S))
    ivs = [v for v in (iv_of("C", katm), iv_of("P", katm)) if v]
    if not ivs: return None, "no ATM price"
    atm_iv = sum(ivs) / len(ivs)
    bars = [b for b in mk.minute_bars(sym) if 5 <= b["m"] < m]
    rv = gk_rv(bars)
    if rv is None or len(bars) < 30: return None, f"not enough minute bars ({len(bars)})"
    ratio = atm_iv / max(rv, 1e-6)
    filter_ok = ratio >= CFG["min_iv_rv"]

    def pick(cp):
        best = None
        for k in ks:
            if (cp == "C" and k <= S) or (cp == "P" and k >= S): continue
            iv = iv_of(cp, k)
            if not iv: continue
            d = bs_greeks(S, k, T, iv, cp).delta
            err = abs(abs(d) - CFG["short_delta"])
            if best is None or err < best[0]: best = (err, k)
        return best[1] if best else None
    kc, kp = pick("C"), pick("P")
    if kc is None or kp is None: return None, "no 15-delta strikes"
    lc, lp = kc + CFG["wing"], kp - CFG["wing"]
    legs = {"sc": ch["C"].get(kc), "lc": ch["C"].get(lc), "sp": ch["P"].get(kp), "lp": ch["P"].get(lp)}
    if any(v is None or v["bid"] is None or v["ask"] is None for v in legs.values()):
        return None, "wing strike missing or unquoted"
    credit = legs["sc"]["bid"] + legs["sp"]["bid"] - legs["lc"]["ask"] - legs["lp"]["ask"]
    credit_mid = mid(legs["sc"]) + mid(legs["sp"]) - mid(legs["lc"]) - mid(legs["lp"])
    width = CFG["wing"]
    if credit < CFG["min_credit_pct"] * width:
        return None, f"credit {credit:.3f} at real bid/ask < 4% of width (IV {atm_iv:.3f}, RV {rv:.3f})"
    variant = "rules" if filter_ok else "no-filter"
    pos = {"id": f"{now_et().date()}-{sym}-{slot}" + ("" if filter_ok else "-nf"), "variant": variant,
           "iv_rv": round(ratio, 3), "katm": katm,
           "date": str(now_et().date()), "sym": sym, "slot": slot, "entry_m": m,
           "entry_time": now_et().strftime("%H:%M"), "S": round(S, 2), "vix": round(vix, 2), "atm_iv": round(atm_iv, 4),
           "rv": round(rv, 4), "strikes": {"sc": kc, "lc": lc, "sp": kp, "lp": lp},
           "osi": {k: v["osi"] for k, v in legs.items()}, "entry_quotes": legs,
           "credit": round(credit, 4), "credit_mid": round(credit_mid, 4), "width": width,
           "stop_level": round(CFG["stop_mult"] * credit_mid, 4)}
    return pos, ("ok" if filter_ok else f"IV/RV {ratio:.2f} < 1.2 (IV {atm_iv:.3f}, RV {rv:.3f}) - tracked as no-filter")


def close_cost(q, o):
    """Cost to buy the condor back: pay ask on shorts, receive bid on longs (worst case) and mid."""
    sc, sp, lc, lp = (q.get(o[k]) for k in ("sc", "sp", "lc", "lp"))
    if any(x is None or x["ask"] is None or x["bid"] is None for x in (sc, sp, lc, lp)): return None, None
    worst = sc["ask"] + sp["ask"] - lc["bid"] - lp["bid"]
    mid = sum((x["bid"] + x["ask"]) / 2 * s for x, s in ((sc, 1), (sp, 1), (lc, -1), (lp, -1)))
    return max(worst, 0.0), max(mid, 0.0)


def payoff(p, S):
    k = p["strikes"]
    call = max(0.0, S - k["sc"]) - max(0.0, S - k["lc"])
    put = max(0.0, k["sp"] - S) - max(0.0, k["lp"] - S)
    return call + put


def finish(p, reason, exit_cost, exit_mid, S=None):
    legs = 4
    n_tx = 1 if reason == "expired" else 2
    fees = CFG["fee"] * legs * n_tx
    p.update(exit_time=now_et().strftime("%H:%M"), reason=reason, exit_cost=round(exit_cost, 4), exit_mid=round(exit_mid, 4),
             S_exit=S, pnl=round(100 * (p["credit"] - exit_cost) - fees, 2),
             pnl_mid=round(100 * (p["credit_mid"] - exit_mid) - fees, 2),
             max_loss=round(100 * (p["width"] - p["credit"]) + fees, 2))
    trades = load("trades.json", []); trades.append(p); save("trades.json", trades)
    log_event({"event": "exit", **{k: p[k] for k in ("id", "reason", "credit", "exit_cost", "pnl", "pnl_mid")}})


def step(mk, state):
    t = now_et(); m = minute_of_day(t); d = str(t.date())
    if state.get("date") != d:
        state.clear(); state.update(date=d, done_slots=[], open=[], skips={}, exp_today={})
    if t.weekday() >= 5 or m < 0 or m > 392:
        return
    # 1) manage open positions every minute
    if state["open"]:
        q = mk.quotes([o for p in state["open"] for o in p["osi"].values()])
        keep = []
        for p in state["open"]:
            worst, mid = close_cost(q, p["osi"])
            if worst is None: keep.append(p); continue
            p["last_cost"] = round(worst, 4)
            if worst >= p["stop_level"]:
                finish(p, "stop", worst, mid, mk.spot(p["sym"])); continue
            if m >= CFG["exit_minute"]:
                if mid < CFG["expire_below"]:
                    if m >= 390:                                  # settle at the 4:00 close
                        S = mk.spot(p["sym"]); v = payoff(p, S)
                        finish(p, "expired", v, v, S); continue
                else:
                    finish(p, "close", worst, mid, mk.spot(p["sym"])); continue
            keep.append(p)
        state["open"] = keep
    # 2) entries
    for sym, slots in PLAN.items():
        if sym not in state["exp_today"]:
            try: state["exp_today"][sym] = d in mk.expirations(sym)
            except Exception as e: state["exp_today"][sym] = False; log_event({"event": "error", "sym": sym, "err": str(e)[:200]})
        for e in slots:
            key = f"{sym}-{e}"
            if key in state["done_slots"] or not (e + 1 <= m <= e + CFG["entry_window"]): continue
            state["done_slots"].append(key)
            if not state["exp_today"][sym]:
                state["skips"][key] = "no option expiring today"; continue
            try:
                pos, why = try_entry(mk, sym, e, m, d)
            except Exception as ex:
                pos, why = None, f"error: {type(ex).__name__}: {str(ex)[:150]}"
            if pos:
                state["open"].append(pos)
                log_event({"event": "entry", "variant": pos["variant"], "note": why,
                           **{k: pos[k] for k in ("id", "S", "strikes", "credit", "credit_mid", "atm_iv", "rv", "iv_rv", "vix")}})
                if pos["variant"] != "rules": state["skips"][key] = why
            else:
                state["skips"][key] = why
                log_event({"event": "skip", "slot": key, "why": why})
        # catch slots we missed entirely (e.g. runner restart) so they're reported honestly
        for e in slots:
            key = f"{sym}-{e}"
            if key not in state["done_slots"] and m > e + CFG["entry_window"]:
                state["done_slots"].append(key); state["skips"][key] = "missed (bot was restarting)"


def main(minutes=330):
    mk = Market()
    state = load("today.json", {})
    end = time.time() + minutes * 60
    while time.time() < end:
        t0 = time.time()
        try:
            step(mk, state)
        except Exception:
            traceback.print_exc()
        save("today.json", state)
        m = minute_of_day()
        open_hours = now_et().weekday() < 5 and -5 <= m <= 395
        time.sleep(max(1.0, (60 if open_hours else 300) - (time.time() - t0)))


if __name__ == "__main__":
    main(float(sys.argv[1]) if len(sys.argv) > 1 else 330)
