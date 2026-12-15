"""
Corrupt Copytrader - Mac app. Shows what the GitHub bot is doing and lets you control it.

The bot itself runs on GitHub's servers (your Mac can be off). This app just reads the bot's files from your
private repo through the GitHub API, using a fine-grained token you paste in once (stored in
~/CopyTrader/.github_token, readable only by you). It never sees your Public key.
"""
import base64, json, os, subprocess, sys, threading, time, urllib.request, urllib.error
from datetime import datetime, timezone
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler

REPO = "zachhhall/corrupt-copytrader"
HERE = os.path.dirname(os.path.abspath(__file__))
TOKEN_F = os.path.expanduser("~/CopyTrader/.github_token")
PORT = int(os.getenv("CT_PORT", "8766"))
FILES = {"status": "state/status.json", "portfolio": "state/portfolio.json", "trades": "state/trades.json",
         "config": "state/config.json", "follow": "data/follow.json"}
CACHE = {"t": 0, "data": None, "err": None}
SEEN_TRADES = {"n": None}


def token():
    try:
        return open(TOKEN_F).read().strip()
    except Exception:
        return None


def gh(path, method="GET", body=None, raw=False):
    req = urllib.request.Request("https://api.github.com/repos/" + REPO + path, method=method,
                                 data=json.dumps(body).encode() if body is not None else None)
    req.add_header("Authorization", "Bearer " + (token() or ""))
    req.add_header("Accept", "application/vnd.github.raw" if raw else "application/vnd.github+json")
    req.add_header("X-GitHub-Api-Version", "2022-11-28")
    with urllib.request.urlopen(req, timeout=20) as r:
        b = r.read()
        return b.decode() if raw else json.loads(b or b"{}")


def put_file(path, text, msg):
    cur = gh("/contents/" + path)
    gh("/contents/" + path, "PUT", {"message": msg, "sha": cur["sha"],
                                    "content": base64.b64encode(text.encode()).decode()})


def notify(title, text):
    if sys.platform == "darwin":
        t = text.replace('"', "'"); ti = title.replace('"', "'")
        subprocess.Popen(["osascript", "-e", f'display notification "{t}" with title "{ti}" sound name "Glass"'])


def fetch(force=False):
    if not force and CACHE["data"] and time.time() - CACHE["t"] < 45:
        return CACHE["data"]
    if not token():
        return {"needs_token": True}
    try:
        d = {k: json.loads(gh("/contents/" + p, raw=True)) for k, p in FILES.items()}
        d["fetched"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
        n = len(d["trades"])
        if SEEN_TRADES["n"] is not None and n > SEEN_TRADES["n"]:
            for t in d["trades"][SEEN_TRADES["n"]:]:
                notify("Copytrader " + t["side"], f"{t['mode']} {t['side']} ${t['usd']:.2f} of {t['ticker']} - copying {t['member']}")
        SEEN_TRADES["n"] = n
        CACHE.update(t=time.time(), data=d, err=None)
        return d
    except urllib.error.HTTPError as e:
        CACHE["err"] = f"GitHub said {e.code}" + (" - check the token (needs Contents read & write on corrupt-copytrader)" if e.code in (401, 403, 404) else "")
    except Exception as e:
        CACHE["err"] = f"{type(e).__name__}: {e}"
    return dict(CACHE["data"] or {}, error=CACHE["err"])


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
        self.send(404, '{"error":"not found"}')

    def do_POST(self):
        if not self.ok(): return self.send(403, '{"error":"forbidden"}')
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
        try:
            if self.path == "/api/token":
                tok = str(body.get("token", "")).strip()
                os.makedirs(os.path.dirname(TOKEN_F), exist_ok=True)
                old = os.umask(0o077)
                with open(TOKEN_F, "w") as f: f.write(tok)
                os.umask(old)
                gh("")      # check it works
            elif self.path in ("/api/enabled", "/api/mode"):
                cfg = json.loads(gh("/contents/state/config.json", raw=True))
                if self.path == "/api/enabled":
                    cfg["enabled"] = bool(body.get("on"))
                else:
                    if body.get("live") and body.get("confirm") != "LIVE":
                        return self.send(400, '{"error":"type LIVE to confirm"}')
                    cfg["mode"] = "live" if body.get("live") else "sim"
                put_file("state/config.json", json.dumps(cfg, indent=1) + "\n", "app: " + self.path.split("/")[-1] + " -> " + json.dumps(body.get("on", body.get("live"))))
            elif self.path == "/api/run":
                put_file("jobs/bot.txt", "run requested from app " + datetime.now(timezone.utc).isoformat() + "\n", "app: run bot now")
            else:
                return self.send(404, '{"error":"not found"}')
        except urllib.error.HTTPError as e:
            return self.send(400, json.dumps({"error": f"GitHub said {e.code} - token needs Contents read & write on corrupt-copytrader"}))
        except Exception as e:
            return self.send(400, json.dumps({"error": str(e)}))
        self.send(200, json.dumps(fetch(force=True)))


def poller():
    while True:
        try: fetch(force=True)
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
        import webbrowser; webbrowser.open(url)
        while True: time.sleep(3600)
    webview.create_window("Corrupt Copytrader", url, width=1440, height=940, min_size=(1100, 720), background_color="#0a0b0f")
    webview.start()
    srv.shutdown()


if __name__ == "__main__":
    main()
