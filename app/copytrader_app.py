"""
Corrupt Copytrader - Mac app. Shows what the GitHub bot is doing. No login needed.

The bot runs on GitHub's servers (your Mac can be off). The repository is public, so this app reads the bot's
files straight from GitHub with no token. Control buttons (pause, simulation/live, run now) open the right
GitHub page in your browser, where you're already signed in.
"""
import json, os, subprocess, sys, threading, time, urllib.request, webbrowser
from datetime import datetime, timezone
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler

REPO = "zachhhall/corrupt-copytrader"
RAW = f"https://raw.githubusercontent.com/{REPO}/main/"
HERE = os.path.dirname(os.path.abspath(__file__))
PORT = int(os.getenv("CT_PORT", "8766"))
FILES = {"status": "state/status.json", "portfolio": "state/portfolio.json", "trades": "state/trades.json",
         "config": "state/config.json", "follow": "data/follow.json"}
LINKS = {
    "config": f"https://github.com/{REPO}/edit/main/state/config.json",
    "run": f"https://github.com/{REPO}/actions/workflows/copybot.yml",
    "secret": f"https://github.com/{REPO}/settings/secrets/actions/new",
    "golive": f"https://github.com/{REPO}/new/main?filename=control/LIVE&value=Live%20trading%20switched%20on%20from%20the%20Copytrader%20app",
    "gosim": f"https://github.com/{REPO}/delete/main/control/LIVE",
    "repo": f"https://github.com/{REPO}",
}
CACHE = {"t": 0, "data": None}
import account as ACC
PUB = ACC.PublicAccount()
ACCT = {"snap": None, "rows": None, "err": None, "t": 0, "busy": False}


def refresh_account(force=False):
    """Live total every ~2 min; the daily history is rebuilt in the background (cached 30 min)."""
    if ACCT["busy"] or (not force and time.time() - ACCT["t"] < 110): return
    ACCT["busy"] = True
    try:
        if not PUB.connect():
            ACCT.update(err=PUB.err, snap=None); return
        snap = PUB.snapshot()
        ACCT.update(snap=snap, err=None, t=time.time())
        try:
            ACCT["rows"] = PUB.history(snap)
        except Exception as e:
            ACCT["hist_err"] = f"History unavailable ({type(e).__name__}: {str(e)[:120]})"
    except Exception as e:
        ACCT["err"] = f"Public error ({type(e).__name__}: {str(e)[:120]})"
    finally:
        ACCT["busy"] = False


def account_state():
    try:
        snaps = json.load(open(ACC.SNAP_F))[-400:]
    except Exception:
        snaps = []
    return {"snap": ACCT["snap"], "rows": ACCT["rows"], "err": ACCT["err"], "hist_err": ACCT.get("hist_err"),
            "loading": ACCT["busy"] and not ACCT["rows"], "snaps": snaps}
SEEN = {"n": None}


def raw(path):
    req = urllib.request.Request(RAW + path + f"?t={int(time.time())}", headers={"Cache-Control": "no-cache", "User-Agent": "copytrader-app"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read())


def notify(title, text):
    if sys.platform == "darwin":
        t = text.replace('"', "'"); ti = title.replace('"', "'")
        subprocess.Popen(["osascript", "-e", f'display notification "{t}" with title "{ti}" sound name "Glass"'])


def fetch(force=False):
    if not force and CACHE["data"] and time.time() - CACHE["t"] < 45:
        return CACHE["data"]
    try:
        d = {k: raw(p) for k, p in FILES.items()}
        try:
            d["portfolio_live"] = raw("state/portfolio_live.json")
        except Exception:
            d["portfolio_live"] = {"cash": 0, "positions": {}, "invested_value": 0, "total_value": 0}
        d["fetched"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
        n = len(d["trades"])
        if SEEN["n"] is not None and n > SEEN["n"]:
            for t in d["trades"][SEEN["n"]:]:
                notify("Copytrader " + t["side"], f"{t['mode']} {t['side']} ${t['usd']:.2f} of {t['ticker']} - copying {t['member']}")
        SEEN["n"] = n
        CACHE.update(t=time.time(), data=d)
        return d
    except urllib.error.HTTPError as e:
        err = ("Can't read the bot's files - the corrupt-copytrader repository needs to be public "
               "(GitHub repo → Settings → General → Danger Zone → Change visibility)") if e.code == 404 else f"GitHub said {e.code}"
    except Exception as e:
        err = f"Can't reach GitHub ({type(e).__name__})"
    return dict(CACHE["data"] or {}, error=err)


class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass

    def ok(self):
        if (self.headers.get("Host") or "").split(":")[0] not in ("127.0.0.1", "localhost"): return False
        if self.command == "POST":
            o = self.headers.get("Origin")
            if self.headers.get("X-CT") != "1" or (o and o not in (f"http://127.0.0.1:{PORT}", f"http://localhost:{PORT}")): return False
        return True

    def send(self, code, body, ctype="application/json"):
        b = body if isinstance(body, bytes) else body.encode()
        self.send_response(code); self.send_header("Content-Type", ctype); self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)

    def do_GET(self):
        if not self.ok(): return self.send(403, '{"error":"forbidden"}')
        if self.path in ("/", "/index.html"):
            return self.send(200, open(os.path.join(HERE, "panel.html"), "rb").read(), "text/html; charset=utf-8")
        if self.path.startswith("/api/state"):
            return self.send(200, json.dumps(fetch(force="force" in self.path)))
        if self.path.startswith("/api/account"):
            threading.Thread(target=refresh_account, daemon=True).start()
            return self.send(200, json.dumps(account_state(), default=str))
        self.send(404, '{"error":"not found"}')

    def do_POST(self):
        if not self.ok(): return self.send(403, '{"error":"forbidden"}')
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
        if self.path == "/api/public_key":
            k = str(body.get("key", "")).strip()
            if len(k) < 10: return self.send(400, '{"error":"That doesn\'t look like a Public API key"}')
            ACC.save_key(k); PUB.c = None
            refresh_account(force=True)
            if ACCT["err"]: return self.send(400, json.dumps({"error": ACCT["err"]}))
            return self.send(200, json.dumps(account_state(), default=str))
        if self.path == "/api/open" and body.get("link") in LINKS:      # only our own GitHub pages
            webbrowser.open(LINKS[body["link"]])
            return self.send(200, '{"ok":true}')
        self.send(404, '{"error":"not found"}')


def poller():
    while True:
        try: fetch(force=True)
        except Exception: pass
        try: refresh_account()
        except Exception: pass
        time.sleep(120)


def main():
    srv = ThreadingHTTPServer(("127.0.0.1", PORT), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    threading.Thread(target=poller, daemon=True).start()
    url = f"http://127.0.0.1:{PORT}/"
    try:
        import webview
    except Exception:
        webbrowser.open(url)
        while True: time.sleep(3600)
    webview.create_window("Corrupt Copytrader", url, width=1440, height=940, min_size=(1100, 720), background_color="#0a0b0f")
    webview.start()
    srv.shutdown()


if __name__ == "__main__":
    main()
