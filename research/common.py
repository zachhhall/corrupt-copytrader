import os, time, json, re, requests
UA = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126 Safari/537.36"}
DATA = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")
os.makedirs(DATA, exist_ok=True)
S = requests.Session(); S.headers.update(UA)

def get(url, tries=6, **kw):
    for i in range(tries):
        try:
            r = S.get(url, timeout=60, **kw)
            if r.status_code == 429 or r.status_code >= 500:
                wait = min(120, 5 * 2 ** i); print(f"  {r.status_code} on {url[:90]} - waiting {wait}s"); time.sleep(wait); continue
            return r
        except requests.RequestException as e:
            wait = 5 * 2 ** i; print(f"  error {e} - waiting {wait}s"); time.sleep(wait)
    raise RuntimeError("giving up on " + url)

def path(name): return os.path.join(DATA, name)
