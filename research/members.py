"""Current members of Congress + how much AIPAC PAC (FEC committee C00797670) sent their campaigns, 2022-2026.
Source: FEC bulk file "contributions from committees to candidates" (pas2), no API key needed."""
import io, zipfile, csv
import pandas as pd
from research.common import get, path
AIPAC = "C00797670"
COLS = ["CMTE_ID", "AMNDT_IND", "RPT_TP", "TRANSACTION_PGI", "IMAGE_NUM", "TRANSACTION_TP", "ENTITY_TP", "NAME", "CITY", "STATE",
        "ZIP_CODE", "EMPLOYER", "OCCUPATION", "TRANSACTION_DT", "TRANSACTION_AMT", "OTHER_ID", "CAND_ID", "TRAN_ID", "FILE_NUM",
        "MEMO_CD", "MEMO_TEXT", "SUB_ID"]

def cycle_rows(cycle):
    yy = str(cycle)[2:]
    z = zipfile.ZipFile(io.BytesIO(get(f"https://www.fec.gov/files/bulk-downloads/{cycle}/pas2{yy}.zip").content))
    name = [n for n in z.namelist() if n.endswith(".txt")][0]
    rows = []
    with z.open(name) as f:
        for line in io.TextIOWrapper(f, encoding="latin-1"):
            if line.startswith(AIPAC + "|"):
                rows.append(line.rstrip("\n").split("|"))
    df = pd.DataFrame(rows, columns=COLS[:len(rows[0])]) if rows else pd.DataFrame(columns=COLS)
    df["TRANSACTION_AMT"] = pd.to_numeric(df["TRANSACTION_AMT"], errors="coerce").fillna(0)
    print(f"cycle {cycle}: {len(df)} AIPAC PAC rows, ${df.TRANSACTION_AMT.sum():,.0f}, types {df.TRANSACTION_TP.value_counts().to_dict()}")
    return df

def main():
    leg = get("https://unitedstates.github.io/congress-legislators/legislators-current.json").json()
    print("current legislators:", len(leg))
    tot = {}
    for cy in (2022, 2024, 2026):
        df = cycle_rows(cy)
        for cand, amt in df.groupby("CAND_ID").TRANSACTION_AMT.sum().items():
            tot.setdefault(cand, {})[cy] = float(amt)
    rows = []
    for m in leg:
        t = m["terms"][-1]; by = {2022: 0.0, 2024: 0.0, 2026: 0.0}
        for fid in m["id"].get("fec", []):
            for cy, v in tot.get(fid, {}).items(): by[cy] += v
        rows.append({"bioguide": m["id"]["bioguide"], "name": m["name"].get("official_full") or f'{m["name"]["first"]} {m["name"]["last"]}',
                     "first": m["name"]["first"], "last": m["name"]["last"], "nickname": m["name"].get("nickname", ""),
                     "chamber": "senate" if t["type"] == "sen" else "house", "state": t["state"], "district": t.get("district", ""),
                     "party": t.get("party", ""), "aipac_2022": round(by[2022]), "aipac_2024": round(by[2024]), "aipac_2026": round(by[2026]),
                     "aipac_total": round(sum(by.values()))})
    rows.sort(key=lambda r: -r["aipac_total"])
    with open(path("members.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0])); w.writeheader(); w.writerows(rows)
    n = sum(r["aipac_total"] > 0 for r in rows)
    print(f"sitting members with any AIPAC PAC money 2022-26: {n} of {len(rows)}")
    for r in rows[:10]: print("  ", r["name"], r["chamber"], r["party"], f'${r["aipac_total"]:,}')
