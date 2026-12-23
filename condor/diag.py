"""Compare realized-vol measurements on today's bars, to see if 1-minute Garman-Klass is inflated by bid/ask bounce."""
import sys, os, json, math, datetime as dt
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import paper as P
from quant import MIN_PER_YEAR
out = {}
mk = P.Market()
import yfinance as yf
for sym in ("SPY", "QQQ", "IWM"):
    b = [x for x in mk.minute_bars(sym) if 5 <= x["m"] < 390]
    gk1 = P.gk_rv(b)
    c = [x["c"] for x in b]
    def cc(step):
        r = [math.log(c[i] / c[i - step]) for i in range(step, len(c), step)]
        return math.sqrt(sum(x * x for x in r) / len(r) * MIN_PER_YEAR / step) if r else None
    # 5-minute Garman-Klass (bars merged in 5s)
    b5 = [{"o": b[i]["o"], "h": max(x["h"] for x in b[i:i+5]), "l": min(x["l"] for x in b[i:i+5]), "c": b[min(i+4, len(b)-1)]["c"]} for i in range(0, len(b), 5)]
    gk5 = P.gk_rv(b5); gk5 = gk5 / math.sqrt(5) if gk5 else None
    y = yf.download(sym, period="1d", interval="1m", progress=False, auto_adjust=False)
    yb = [{"o": float(r.Open.iloc[0] if hasattr(r.Open,'iloc') else r.Open), "h": float(r.High.iloc[0] if hasattr(r.High,'iloc') else r.High),
           "l": float(r.Low.iloc[0] if hasattr(r.Low,'iloc') else r.Low), "c": float(r.Close.iloc[0] if hasattr(r.Close,'iloc') else r.Close)} for _, r in y.iterrows()] if len(y) else []
    out[sym] = {"bars": len(b), "gk_1min": round(gk1, 4) if gk1 else None, "close_to_close_1min": round(cc(1), 4), "close_to_close_5min": round(cc(5), 4),
                "gk_5min": round(gk5, 4) if gk5 else None, "yahoo_gk_1min": round(P.gk_rv(yb[5:]), 4) if yb else None,
                "first_bar": b[0] if b else None, "day_range_pct": round((max(x["h"] for x in b) / min(x["l"] for x in b) - 1) * 100, 2) if b else None}
out["vix_prior_close"] = mk.vix_prior_close()
json.dump(out, open(os.path.join(P.ST, "diag.json"), "w"), indent=1, default=str)
print(json.dumps(out, indent=1, default=str))
