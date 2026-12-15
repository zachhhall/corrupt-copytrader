import sys, importlib
step = sys.argv[1] if len(sys.argv) > 1 else "ping"
if step == "ping":
    import requests
    for u in ["https://api.open.fec.gov/v1/committee/C00797670/?api_key=DEMO_KEY",
              "https://disclosures-clerk.house.gov/public_disc/financial-pdfs/2026FD.zip",
              "https://efdsearch.senate.gov/search/home/",
              "https://unitedstates.github.io/congress-legislators/legislators-current.json",
              "https://query1.finance.yahoo.com/v8/finance/chart/SPY?range=5d&interval=1d"]:
        try:
            r = requests.get(u, timeout=30, headers={"User-Agent": "Mozilla/5.0 copytrader research"})
            print(r.status_code, len(r.content), u)
        except Exception as e:
            print("ERR", e, u)
else:
    import traceback
    bad = 0
    for s in step.split(","):
        print(f"===== {s} =====", flush=True)
        try:
            importlib.import_module(f"research.{s}").main()
        except Exception:
            traceback.print_exc(); bad = 1
    sys.exit(bad)
