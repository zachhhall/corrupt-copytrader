"""Senate PTRs 2024-now from efdsearch.senate.gov (electronic filings only; paper scans are skipped)."""
import re, csv, time, datetime
from bs4 import BeautifulSoup
from research.common import S, get, path
BASE = "https://efdsearch.senate.gov"

def session():
    for attempt in range(4):
        r = get(BASE + "/search/home/")
        el = BeautifulSoup(r.text, "lxml").find("input", {"name": "csrfmiddlewaretoken"})
        if el is not None: break
        time.sleep(10 * (attempt + 1))
    else:
        raise RuntimeError("Senate site did not return its agreement page (status %s)" % r.status_code)
    tok = el["value"]
    S.post(BASE + "/search/home/", data={"prohibition_agreement": "1", "csrfmiddlewaretoken": tok},
           headers={"Referer": BASE + "/search/home/"}, timeout=60)
    return S.cookies.get("csrftoken")

def reports(start="01/01/2024 00:00:00"):
    tok = session(); out, off = [], 0
    while True:
        r = S.post(BASE + "/search/report/data/", timeout=60, headers={"Referer": BASE + "/search/", "X-CSRFToken": tok},
                   data={"start": str(off), "length": "100", "report_types": "[11]", "filer_types": "[]",
                         "submitted_start_date": start, "submitted_end_date": "", "candidate_state": "", "senator_state": "",
                         "office_id": "", "first_name": "", "last_name": "", "csrfmiddlewaretoken": tok})
        j = r.json(); data = j.get("data", [])
        out += data; off += 100
        if off >= j.get("recordsFiltered", 0) or not data: break
        time.sleep(0.5)
    return out

def parse(link):
    r = get(BASE + link)
    soup = BeautifulSoup(r.text, "lxml"); t = soup.find("table")
    if t is None: return []
    rows = []
    for tr in t.find("tbody").find_all("tr"):
        td = [c.get_text(" ", strip=True) for c in tr.find_all("td")]
        if len(td) < 8: continue
        _, date, owner, ticker, asset, atype, typ, amount = td[:8]
        if ticker in ("--", ""): continue
        typ_n = "buy" if typ.startswith("Purchase") else "sell" if typ.startswith("Sale") else "exchange"
        a = "OP" if "Option" in atype else "ST" if "Stock" in atype else "OTHER"
        if a == "OTHER": continue
        rows.append({"ticker": ticker.split()[0].replace("/", "."), "asset": a, "type": typ_n,
                     "put": a == "OP" and bool(re.search(r"\bput", asset, re.I)),
                     "traded": datetime.datetime.strptime(date, "%m/%d/%Y").date().isoformat(), "amount": amount.replace(" ", "")})
    return rows

def main():
    reps = reports(); print("senate PTR reports:", len(reps))
    out, paper = [], 0
    for i, rep in enumerate(reps):
        first, last, office, linkhtml, filed = rep[:5]
        m = re.search(r'href="([^"]+)"', linkhtml)
        if not m or "/ptr/" not in m.group(1): paper += 1; continue
        try:
            rows = parse(m.group(1))
        except Exception as e:
            print("  parse error", m.group(1), e); continue
        fd = datetime.datetime.strptime(filed, "%m/%d/%Y").date().isoformat()
        for r in rows:
            out.append({"chamber": "senate", "doc": m.group(1).rstrip("/").split("/")[-1], "first": first.strip(), "last": last.strip(),
                        "statedst": office, "filed": fd, **r})
        if i % 100 == 0: print(f"  {i}/{len(reps)} reports, {len(out)} trades", flush=True)
        time.sleep(0.3)
    with open(path("senate_trades.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(out[0])); w.writeheader(); w.writerows(out)
    print("paper (skipped):", paper, "| senate trades:", len(out))
