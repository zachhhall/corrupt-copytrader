"""
Rank AIPAC-funded members by how well COPYING their disclosed purchases would have done.

Copy rule (same as the live bot):
  * a member discloses a stock purchase (or a call-option purchase -> buy the stock)
  * we buy $5 at the close of the first trading day after the filing date
  * we sell when that member later files a sale of the same ticker (close of the next trading day),
    otherwise the position is still open and valued at the latest price
Score = average return per copied trade minus SPY over the same holding window.

Two checks:
  * full period ranking (used by the bot): filings 2024-01-01 .. today
  * honesty check: rank on filings up to 2025-06-30 only, then see whether that top 50 beat the rest
    on filings from 2025-07-01 on (did "being a top performer" carry forward?)
"""
import json, re, math
import numpy as np, pandas as pd
from research.common import path

PELOSI = "P000197"
MIN_TRADES = 8


def load_trades():
    h = pd.read_csv(path("house_trades.csv"), dtype=str)
    s = pd.read_csv(path("senate_trades.csv"), dtype=str)
    t = pd.concat([h, s], ignore_index=True)
    t["put"] = t["put"].astype(str).str.lower().eq("true")
    t["filed"] = pd.to_datetime(t["filed"])
    t["ticker"] = t["ticker"].str.upper().str.replace(".", "-", regex=False)
    return t


def match_members(t, m):
    """Attach bioguide ids: House by state+district, Senate by last name (+first name if ambiguous)."""
    m = m.copy()
    m["district"] = m["district"].fillna("").astype(str).str.replace(r"\.0$", "", regex=True)
    house = {}
    for _, r in m[m.chamber == "house"].iterrows():
        d = int(r.district) if r.district not in ("", "nan") else 0
        house[f"{r.state}{d:02d}"] = r.bioguide
        if d in (0, 1): house.setdefault(f"{r.state}AL", r.bioguide); house.setdefault(f"{r.state}00", r.bioguide)
    sen = m[m.chamber == "senate"]

    def norm(x): return re.sub(r"[^a-z]", "", str(x).lower())

    def who(r):
        if r.chamber == "house":
            return house.get(str(r.statedst).strip().upper())
        c = sen[sen["last"].map(norm) == norm(r["last"]).split("jr")[0]]
        if len(c) == 1: return c.bioguide.iloc[0]
        if len(c) > 1:
            f = c[(c["first"].map(norm) == norm(r["first"])) | (c["nickname"].fillna("").map(norm) == norm(r["first"]))]
            if len(f): return f.bioguide.iloc[0]
        return None
    t["bioguide"] = t.apply(who, axis=1)
    return t


def copies(t, px, cutoff=None, mark_date=None):
    """Simulate copy trades. Returns one row per copied buy with entry/exit and returns."""
    days = px.index
    spy = px["SPY"]
    if cutoff is not None: t = t[t.filed <= cutoff]
    last_day = days[days <= mark_date][-1] if mark_date is not None else days[-1]
    buys = t[(t.type == "buy") & (~t.put)].drop_duplicates(["bioguide", "ticker", "doc"])
    sells = t[t.type == "sell"]
    out = []
    for _, b in buys.iterrows():
        if b.ticker not in px.columns: continue
        i = days.searchsorted(b.filed + pd.Timedelta(days=1))
        if i >= len(days) or days[i] > last_day: continue
        d0 = days[i]; p0 = px.at[d0, b.ticker]
        if not (p0 > 0): continue
        later = sells[(sells.bioguide == b.bioguide) & (sells.ticker == b.ticker) & (sells.filed >= b.filed)]
        d1 = last_day; closed = False
        if len(later):
            j = days.searchsorted(later.filed.min() + pd.Timedelta(days=1))
            if j < len(days) and days[j] <= last_day: d1 = days[j]; closed = True
        p1 = px[b.ticker].loc[:d1].dropna()
        if p1.empty: continue
        r = p1.iloc[-1] / p0 - 1
        rs = spy.at[p1.index[-1]] / spy.at[d0] - 1
        out.append({"bioguide": b.bioguide, "ticker": b.ticker, "filed": b.filed.date(), "entry": d0.date(), "exit": p1.index[-1].date(),
                    "closed": closed, "ret": r, "spy": rs, "excess": r - rs})
    return pd.DataFrame(out)


def score(c, members):
    g = c.groupby("bioguide").agg(n=("ret", "size"), avg_ret=("ret", "mean"), avg_excess=("excess", "mean"),
                                  win=("excess", lambda x: (x > 0).mean()), sd=("excess", "std"))
    g["t"] = g.avg_excess / (g.sd / np.sqrt(g.n))
    g["score"] = g.avg_excess * g.n / (g.n + 10)       # shrink small samples toward zero
    g = g.join(members.set_index("bioguide")[["name", "chamber", "party", "state", "aipac_total"]])
    return g.sort_values("score", ascending=False)


def main():
    members = pd.read_csv(path("members.csv"), dtype={"district": str})
    aipac = members[members.aipac_total > 0]
    print(f"AIPAC-funded sitting members: {len(aipac)} of {len(members)}")
    t = match_members(load_trades(), members)
    print(f"trade rows: {len(t)}, matched to a sitting member: {t.bioguide.notna().mean():.0%}")
    t = t[t.bioguide.notna()]
    px = pd.read_csv(path("prices.csv.gz"), index_col=0, parse_dates=True).sort_index()
    print("price series:", px.shape[1])

    pool = t[t.bioguide.isin(set(aipac.bioguide))]
    c = copies(pool, px)
    print(f"copied buys simulated: {len(c)} from {c.bioguide.nunique()} members")
    s = score(c, members)
    elig = s[s.n >= MIN_TRADES]
    top = elig[elig.score > 0].head(50)   # only members whose copied trades beat SPY
    pd.set_option("display.width", 200)
    print(f"\nmembers with >= {MIN_TRADES} copyable buys: {len(elig)}")
    print(f"\nFOLLOW LIST: {len(top)} members with positive copy record (max 50):")
    print(top[["name", "chamber", "party", "n", "avg_ret", "avg_excess", "win", "t", "aipac_total"]].round(3).to_string())
    all_ex = c.excess.mean(); top_ex = c[c.bioguide.isin(top.index)].excess.mean()
    print(f"\navg excess per copied trade: all AIPAC-funded members {all_ex:+.2%} | top 50 {top_ex:+.2%} (in-sample, looks better by construction)")

    # ---- honesty check: does the ranking carry forward?
    cut = pd.Timestamp("2025-06-30")
    c1 = copies(pool, px, cutoff=cut, mark_date=cut)
    s1 = score(c1, members); e1 = s1[s1.n >= MIN_TRADES]; top1 = set(e1[e1.score > 0].head(50).index)
    c2 = copies(pool[pool.filed > cut], px)
    oos_top = c2[c2.bioguide.isin(top1)]; oos_rest = c2[~c2.bioguide.isin(top1)]
    spy_all = px["SPY"]
    print(f"\nOUT-OF-SAMPLE (ranked on filings to {cut.date()}, judged on filings after):")
    print(f"  top 50 copies: n={len(oos_top)}, avg return {oos_top.ret.mean():+.2%}, avg excess vs SPY {oos_top.excess.mean():+.2%}, beat SPY {(oos_top.excess>0).mean():.0%}")
    print(f"  everyone else: n={len(oos_rest)}, avg return {oos_rest.ret.mean():+.2%}, avg excess vs SPY {oos_rest.excess.mean():+.2%}, beat SPY {(oos_rest.excess>0).mean():.0%}")

    # portfolio-style check: $5 per copy, equal weight, daily value of the out-of-sample top-50 copy book vs same $ in SPY
    def book(cc):
        if cc.empty: return None
        inv = 5 * len(cc); val = 0; spyv = 0
        for _, r in cc.iterrows():
            val += 5 * (1 + r.ret); spyv += 5 * (1 + r.spy)
        return inv, val, spyv
    for lab, cc in (("top 50", oos_top), ("rest", oos_rest)):
        b = book(cc)
        if b: print(f"  {lab}: invested ${b[0]:,.0f} -> ${b[1]:,.0f} copying vs ${b[2]:,.0f} if each $5 went into SPY instead")

    follow = list(top.index)
    if PELOSI not in follow: follow.append(PELOSI)
    out = {"generated": str(pd.Timestamp.today().date()), "min_trades": MIN_TRADES,
           "members": [{"bioguide": b, "name": members.set_index("bioguide").at[b, "name"],
                        "chamber": members.set_index("bioguide").at[b, "chamber"],
                        "score": None if b not in s.index else round(float(s.at[b, "score"]), 4),
                        "n": None if b not in s.index else int(s.at[b, "n"])} for b in follow],
           "oos": {"top50_excess": float(oos_top.excess.mean()) if len(oos_top) else None,
                   "rest_excess": float(oos_rest.excess.mean()) if len(oos_rest) else None,
                   "top50_n": int(len(oos_top)), "rest_n": int(len(oos_rest))}}
    with open(path("follow.json"), "w") as f: json.dump(out, f, indent=1)
    s.to_csv(path("member_scores.csv"))
    print("\nwrote data/follow.json with", len(follow), "members (top 50 + Pelosi until she leaves office)")
