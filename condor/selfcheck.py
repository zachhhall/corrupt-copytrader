import sys, os, json, datetime as dt
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import paper as P
out = {}
try:
    mk = P.Market(); out["login"] = "ok"
    for sym in ("SPY", "QQQ", "IWM"):
        ex = sorted(mk.expirations(sym)); out[f"{sym}_next_expirations"] = ex[:6]
    ex = sorted(mk.expirations("SPY"))[0]
    ch = mk.chain("SPY", ex)
    S = mk.spot("SPY"); out["SPY_spot"] = S
    ks = sorted(ch["C"]); near = [k for k in ks if abs(k - S) <= 8]
    out["SPY_chain"] = {"expiration": ex, "strikes": len(ks), "sample": {str(k): {"call": ch["C"][k], "put": ch["P"].get(k)} for k in near[::4][:4]}}
    q = mk.quotes([ch["C"][near[0]]["osi"]]); out["option_quote_call"] = q
    out["minute_bars_today"] = len(mk.minute_bars("SPY"))
    out["vix_prior_close"] = mk.vix_prior_close()
except Exception as e:
    import traceback; out["error"] = traceback.format_exc()[-1500:]
json.dump(out, open(os.path.join(P.ST, "selfcheck.json"), "w"), indent=1, default=str)
print(json.dumps(out, indent=1, default=str)[:3000])
