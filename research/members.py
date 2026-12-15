"""Current members of Congress + how much AIPAC PAC (FEC committee C00797670) sent their campaigns, 2022-2026."""
import os, json, time, csv
from research.common import get, path
AIPAC = "C00797670"
KEY = os.getenv("FEC_API_KEY") or "DEMO_KEY"
FEC = "https://api.open.fec.gov/v1"

def fec(endpoint, params):
    params = dict(params, api_key=KEY)
    r = get(FEC + endpoint, params=params)
    r.raise_for_status(); time.sleep(1.2)
    return r.json()

def main():
    leg = get("https://unitedstates.github.io/congress-legislators/legislators-current.json").json()
    print("current legislators:", len(leg))
    # 1) AIPAC PAC money by recipient committee, per cycle
    by_comm = {}
    for cycle in (2022, 2024, 2026):
        page = 1
        while True:
            j = fec("/schedules/schedule_b/by_recipient_id/", {"committee_id": AIPAC, "cycle": cycle, "per_page": 100, "page": page})
            res = j.get("results", [])
            if page == 1 and res: print("sample row:", json.dumps(res[0])[:400])
            for x in res:
                rid = x.get("recipient_id")
                if not rid: continue
                amt = float(x.get("total") or 0) + float(x.get("memo_total") or 0)
                d = by_comm.setdefault(rid, {"name": x.get("recipient_name"), "by_cycle": {}})
                d["by_cycle"][cycle] = d["by_cycle"].get(cycle, 0) + amt
            pages = j.get("pagination", {}).get("pages", 1)
            print(f"cycle {cycle} page {page}/{pages}: {len(res)} recipients")
            if page >= pages: break
            page += 1
    print("recipient committees:", len(by_comm))
    # 2) committee -> candidate ids
    ids = list(by_comm); cand_of = {}
    for i in range(0, len(ids), 50):
        chunk = ids[i:i + 50]
        j = fec("/committees/", {"committee_id": chunk, "per_page": 100})
        for c in j.get("results", []):
            cand_of[c["committee_id"]] = c.get("candidate_ids") or []
    # 3) match to sitting members via their FEC candidate ids
    rows = []
    for m in leg:
        fids = set(m["id"].get("fec", []))
        t = m["terms"][-1]
        tot = {2022: 0.0, 2024: 0.0, 2026: 0.0}
        for comm, d in by_comm.items():
            if fids & set(cand_of.get(comm, [])):
                for cy, v in d["by_cycle"].items(): tot[cy] += v
        rows.append({"bioguide": m["id"]["bioguide"], "name": m["name"].get("official_full") or f'{m["name"]["first"]} {m["name"]["last"]}',
                     "first": m["name"]["first"], "last": m["name"]["last"], "nickname": m["name"].get("nickname", ""),
                     "chamber": "senate" if t["type"] == "sen" else "house", "state": t["state"], "district": t.get("district", ""),
                     "party": t.get("party", ""), "aipac_2022": round(tot[2022]), "aipac_2024": round(tot[2024]), "aipac_2026": round(tot[2026]),
                     "aipac_total": round(sum(tot.values()))})
    rows.sort(key=lambda r: -r["aipac_total"])
    with open(path("members.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0])); w.writeheader(); w.writerows(rows)
    n = sum(r["aipac_total"] > 0 for r in rows)
    print(f"members with any AIPAC PAC money 2022-26: {n} of {len(rows)}")
    for r in rows[:10]: print("  ", r["name"], r["chamber"], r["party"], r["aipac_total"])
