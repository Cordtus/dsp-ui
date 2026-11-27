#!/usr/bin/env python3
"""server.py — the DP100 dashboard. Stdlib only; the HID work is dp100's.

    python3 server.py            # http://127.0.0.1:8100

Endpoints (all JSON):
  GET  /api/status      latest snapshot + log state + recent events
  GET  /api/log.csv     the run's CSV, as a download
  POST /api/apply       {"output": bool, "vset": mV, "iset": mA}
"""
import collections
import datetime
import http.server
import json
import os
import pathlib
import sys
import threading

sys.path.insert(0, str(pathlib.Path(__file__).parent))
from dp100 import DP100  # noqa: E402

ROOT = pathlib.Path(__file__).parent
# CSVs land here unless DP100_LOGDIR says otherwise.
LOGDIR = pathlib.Path(os.environ.get(
    "DP100_LOGDIR", str(pathlib.Path.home() / "dp100-logs")))
PORT = int(os.environ.get("PORT", 8100))

# Application and system events: shown in the terminal and the page console.
EVENTS = collections.deque(maxlen=200)


def event(text):
    line = f"{datetime.datetime.now().strftime('%H:%M:%S')}  {text}"
    EVENTS.append(line)
    print(line, flush=True)


class Log:
    """Always-on CSV writer, one file per server run, fed from the reader."""

    def __init__(self):
        self.lock = threading.Lock()
        self.name = None
        self.rows = 0

    def start(self):
        LOGDIR.mkdir(parents=True, exist_ok=True)
        stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
        self.name = str(LOGDIR / f"dp100-{stamp}.csv")
        with open(self.name, "w", newline="") as f:
            f.write("time,vout_mv,iout_ma,vset_mv,iset_ma,output,temp1_c\n")

    def write(self, snap):
        with self.lock:
            if self.name is None or snap.get("info") is None or snap.get("set") is None:
                return
            i = snap["info"]
            s = snap["set"]
            with open(self.name, "a", newline="") as f:
                f.write(f"{datetime.datetime.now().isoformat(timespec='milliseconds')},"
                        f"{i['vout']},{i['iout']},{s['vset']},{s['iset']},"
                        f"{s['state']},{i['temp1']/10}\n")
            self.rows += 1


class Handler(http.server.BaseHTTPRequestHandler):

    def log_message(self, *a):  # quiet
        pass

    def _json(self, obj, code=200):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/":
            page = (ROOT / "index.html").read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.send_header("Content-Length", str(len(page)))
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            self.wfile.write(page)
        elif self.path == "/api/log.csv":
            if log.name is None:
                return self._json({"error": "no log"}, 404)
            body = pathlib.Path(log.name).read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/csv")
            self.send_header("Content-Disposition",
                             f'attachment; filename="{pathlib.Path(log.name).name}"')
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif self.path == "/api/status":
            self._json({**dp.snapshot, "log_file": log.name,
                        "log_rows": log.rows,
                        "events": list(EVENTS)[-50:]})
        else:
            self._json({"error": "not found"}, 404)

    def do_POST(self):
        if self.path == "/api/apply":
            body = json.loads(self.rfile.read(int(
                self.headers.get("Content-Length", 0))))
            cur = dp.snapshot.get("set") or {}
            # ovp/ocp are device-key settings; the device ignores them here.
            try:
                dp.apply(bool(body.get("output", cur.get("state", 0))),
                         int(body["vset"]), int(body["iset"]),
                         cur.get("ovp", 30500), cur.get("ocp", 5050))
            except Exception as e:
                event(f"apply FAILED: {e}")
                return self._json({"error": str(e)}, 500)
            event(f"set {body['vset']/1000:.3f} V / {body['iset']/1000:.3f} A"
                  f" — output {'ON' if body.get('output') else 'off'}")
            self._json({"ok": True})
        else:
            self._json({"error": "not found"}, 404)


dp = DP100()
log = Log()


def logger():
    """Feeds the CSV and rewrites a heartbeat line every 5 s so the terminal
    shows the tool is alive. Events print through event()."""
    n = 0
    while True:
        log.write(dp.snapshot)
        if n % 10 == 0:
            info, st = dp.snapshot.get("info"), dp.snapshot.get("set")
            stamp = datetime.datetime.now().strftime("%H:%M:%S")
            if info and st:
                live = ("\033[1;31m● OUTPUT ON\033[0m" if st["state"]
                        else "\033[90m· off\033[0m")
                print(f"\r\033[K[{stamp}] {info['vout']/1000:.3f} V  "
                      f"{info['iout']/1000:.3f} A  {info['temp1']/10:.1f} °C  "
                      f"{live}  "
                      f"{dp.snapshot.get('error') or 'ok'}  "
                      f"log {log.rows}", end="", flush=True)
            else:
                print(f"\r\033[K[{stamp}] waiting for the supply…",
                      end="", flush=True)
        n += 1
        threading.Event().wait(0.5)


if __name__ == "__main__":
    dp.on_event = event
    dp.start()
    log.start()
    event(f"listening on port {PORT}; logging to {pathlib.Path(log.name).name}")
    threading.Thread(target=logger, daemon=True).start()
    print(f"http://127.0.0.1:{PORT}  — the DP100 keeps its output state when "
          "this exits; use the OFF button first.")
    try:
        http.server.ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        st = dp.snapshot.get("set") or {}
        if st.get("state"):
            print("\n\033[1;31m●●● THE OUTPUT IS STILL ON. The DP100 does not stop"
                  " when this server exits — switch it off on the device. ●●●\033[0m")
        else:
            print("\nserver stopped — output was off")
