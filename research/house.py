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

ANCHOR = re.compile(r"(?<![A-Za-z])(P|S \(partial\)|S|E)\s+(\d{1,2}/\d{1,2}/\d{4})\s+(\d{1,2}/\d{1,2}/\d{4})\s+(\$[\d,]+|Over|Spouse/DC)")
TICK = re.compile(r"\(([A-Z][A-Z0-9.\-/]{0,7})\)")
ATYPE = re.compile(r"\[([A-Z]{2})\]")
SAMPLES = []

def parse_pdf(meta):
    r = get(f"{BASE}/ptr-pdfs/{meta['year']}/{meta['doc']}.pdf")
    if r.status_code != 200: return meta, None, "http %d" % r.status_code
    with tempfile.NamedTemporaryFile(suffix=".pdf") as f:
        f.write(r.content); f.flush()
        txt = subprocess.run(["pdftotext", "-layout", f.name, "-"], capture_output=True, text=True).stdout.replace("\x00", "")
    if len(txt.strip()) < 200: return meta, [], "no text (scanned)"
    lines = txt.splitlines()
    anchors = [(i, m) for i, l in enumerate(lines) for m in [ANCHOR.search(l)] if m]
    rows = []
    for k, (i, m) in enumerate(anchors):
        prev_end = anchors[k - 1][0] + 1 if k else 0
        nxt = anchors[k + 1][0] if k + 1 < len(anchors) else len(lines)
        # the asset text can start a line or two above the anchor line and wrap below it
        lo = max(prev_end, i - 2)
        block = " ".join(lines[lo:min(nxt, i + 4)])
        here = " ".join(lines[i:min(nxt, i + 4)])
        tk = TICK.search(here) or TICK.search(block)
        at = ATYPE.search(here) or ATYPE.search(block)
        if not tk or not at or at.group(1) not in ("ST", "OP"): continue
        desc = " ".join(lines[i:nxt])
        typ = {"P": "buy", "S": "sell", "S (partial)": "sell", "E": "exchange"}[m.group(1)]
        amt = re.search(r"(\$[\d,]+)\s*-?\s*(\$[\d,]+)?", lines[i][m.start(4):])
        rows.append({"ticker": tk.group(1).replace("/", "."), "asset": at.group(1), "type": typ,
                     "put": at.group(1) == "OP" and bool(re.search(r"\bput", desc, re.I)),
                     "traded": datetime.datetime.strptime(m.group(2), "%m/%d/%Y").date().isoformat(),
                     "amount": (amt.group(1) + ("-" + amt.group(2) if amt and amt.group(2) else "+")) if amt else m.group(4)})
    if ("[ST]" in txt or "[OP]" in txt) and len(SAMPLES) < 6:
        SAMPLES.append(f"===== {meta['doc']} ({len(rows)} rows parsed) =====\n" + txt[:6000] + "\nPARSED: " + str(rows[:12]))
    return meta, rows, "ok"

def main():
    this_year = datetime.date.today().year
    metas = []
    for y in range(2024, this_year + 1):
        ix = index(y); print(f"{y}: {len(ix)} PTR filings"); metas += ix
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
    os.makedirs(path("samples"), exist_ok=True)
    open(path("samples/house_samples.txt"), "w").write("\n\n".join(SAMPLES))
    df = __import__("pandas").DataFrame(out)
    print(df.groupby(["asset", "type"]).size().to_string())
