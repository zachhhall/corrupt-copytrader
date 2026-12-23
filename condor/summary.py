"""Summarize the live paper test: per-contract results at real bid/ask, plus a $10,000 account sized like
the backtest (each position risks at most 2% of the account)."""
import json, os, math
ST = os.path.join(os.path.dirname(os.path.abspath(__file__)), "state")

def stats(tr):
    tr = sorted(tr, key=lambda t: (t["date"], t["exit_time"]))
    out = {"trades": len(tr), "days": len({t["date"] for t in tr})}
    if tr:
        pnl = [t["pnl"] for t in tr]; mid = [t["pnl_mid"] for t in tr]
        wins = [p for p in pnl if p > 0]; losses = [p for p in pnl if p <= 0]
        eq = 10000.0; peak = eq; dd = 0.0; curve = []
        for t in tr:
            n = max(1, math.floor(0.02 * eq / max(t["max_loss"], 1)))
            eq += n * t["pnl"]; peak = max(peak, eq); dd = min(dd, eq / peak - 1)
            curve.append({"date": t["date"], "equity": round(eq, 2)})
        out.update(win_rate=round(len(wins) / len(tr), 3), avg_pnl_per_contract=round(sum(pnl) / len(tr), 2),
                   avg_pnl_mid=round(sum(mid) / len(tr), 2), avg_win=round(sum(wins) / len(wins), 2) if wins else None,
                   avg_loss=round(sum(losses) / len(losses), 2) if losses else None, total_per_contract=round(sum(pnl), 2),
                   account_10k=round(eq, 2), account_return=round(eq / 10000 - 1, 4), max_drawdown=round(dd, 4),
                   by_symbol={s: round(sum(t["pnl"] for t in tr if t["sym"] == s), 2) for s in sorted({t["sym"] for t in tr})},
                   by_reason={r: sum(1 for t in tr if t["reason"] == r) for r in sorted({t["reason"] for t in tr})},
                   curve=curve[-500:])
        # what the original (simulated-price) backtest expected per trade, for comparison
    return out


def main():
    try: tr = json.load(open(os.path.join(ST, "trades.json")))
    except Exception: tr = []
    out = {"rules": stats([t for t in tr if t.get("variant", "rules") == "rules"]),
           "no_filter": stats([t for t in tr if t.get("variant") == "no-filter"]),
           "note": "rules = the original bot's exact rules; no_filter = same trades but ignoring the IV/RV filter. "
                   "All fills at real Public bid/ask (sell at bid, buy at ask) + $0.05/contract/leg. "
                   "Original backtest (formula prices) expected an 82% win rate."}
    json.dump(out, open(os.path.join(ST, "summary.json"), "w"), indent=1)
    for k in ("rules", "no_filter"): print(k, {a: b for a, b in out[k].items() if a != "curve"})

if __name__ == "__main__":
    main()
