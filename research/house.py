"""House periodic transaction reports (PTRs) 2024-now from the House Clerk: index ZIP + per-filing PDFs."""
import io, zipfile, re, csv, os, subprocess, tempfile, datetime
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from research.common import get, path
BASE = "https://disclosures-clerk.house.gov/public_disc"
ROW = re.compile(r"\(([A-Z][A-Z0-9.\-/]{0,7})\)\s*\[(ST|OP)\]\s*(P|S \(partial\)|S|E)\s+(\d{2}/\d{2}/\d{4})\s+(\d{2}/\d{2}/\d{4})\s+(\$[\d,]+\s*-\s*\$[\d,]+|Over \$[\d,]+|\$[\d,]+)")

def index(year):
    z = zipfile.ZipFile(io.BytesIO(get(f"{BASE}/financial-pdfs/{year}FD.zip").content))
    xml = [n for n in z.namelist() if n.endswith(".xml")][0]
    out = []
    for m in ET.fromstring(z.read(xml)).iter("Member"):
        g = lambda t: (m.findtext(t) or "").strip()
        if g("FilingType") == "P":
            out.append({"doc": g("DocID"), "year": year, "first": g("First"), "last": g("Last"), "statedst": g("StateDst"),
                        "filed": datetime.datetime.strptime(g("FilingDate"), "%m/%d/%Y").date().isoformat()})
    return out

def parse_pdf(meta):
    r = get(f"{BASE}/ptr-pdfs/{meta['year']}/{meta['doc']}.pdf")
    if r.status_code != 200: return meta, None, "http %d" % r.status_code
    with tempfile.NamedTemporaryFile(suffix=".pdf") as f:
        f.write(r.content); f.flush()
        txt = subprocess.run(["pdftotext", f.name, "-"], capture_output=True, text=True).stdout
    txt = re.sub(r"\s+", " ", txt.replace("\x00", ""))
    if meta.get("debug"): print("DEBUG TEXT", meta["doc"], txt[:1500])
    if len(txt) < 200: return meta, [], "no text (scanned)"
    rows = []
    for mt in ROW.finditer(txt):
        after = txt[mt.end(): mt.end() + 400]
        put = bool(re.search(r"\bput", after[:300], re.I)) and mt.group(2) == "OP"
        typ = {"P": "buy", "S": "sell", "S (partial)": "sell", "E": "exchange"}[mt.group(3)]
        rows.append({"ticker": mt.group(1).replace("/", "."), "asset": mt.group(2), "type": typ, "put": put,
                     "traded": datetime.datetime.strptime(mt.group(4), "%m/%d/%Y").date().isoformat(), "amount": mt.group(6).replace(" ", "")})
    return meta, rows, "ok"

def main():
    this_year = datetime.date.today().year
    metas = []
    for y in range(2024, this_year + 1):
        ix = index(y); print(f"{y}: {len(ix)} PTR filings"); metas += ix
    for m in metas[-3:]: m["debug"] = True
    import os
    if os.getenv("HOUSE_LIMIT"): metas = metas[-int(os.getenv("HOUSE_LIMIT")):]
    out, stats = [], {}
    with ThreadPoolExecutor(6) as ex:
        for i, (meta, rows, st) in enumerate(ex.map(parse_pdf, metas)):
            stats[st] = stats.get(st, 0) + 1
            for r in rows or []:
                out.append({"chamber": "house", "doc": meta["doc"], "first": meta["first"], "last": meta["last"],
                            "statedst": meta["statedst"], "filed": meta["filed"], **r})
            if i % 250 == 0: print(f"  {i}/{len(metas)} filings, {len(out)} trades so far", flush=True)
    with open(path("house_trades.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(out[0])); w.writeheader(); w.writerows(out)
    print("filings by status:", stats); print("house trades:", len(out))
