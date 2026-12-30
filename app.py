"""IHSG Spot - local web server (Python standard library only).

Run:  python app.py
Then open:  http://127.0.0.1:8765
"""
from __future__ import annotations

import argparse
import json
import mimetypes
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from analysis import DataError, InputError, analyze, available_options, fundamentals

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
STATIC_DIR = os.path.join(BASE_DIR, "static")
STATIC_FILES = {
    "/": "index.html",
    "/index.html": "index.html",
    "/app.js": "app.js",
    "/style.css": "style.css",
    "/manifest.webmanifest": "manifest.webmanifest",
    "/sw.js": "sw.js",
    "/icons/icon-192.png": "icons/icon-192.png",
    "/icons/icon-512.png": "icons/icon-512.png",
}


class Handler(BaseHTTPRequestHandler):
    server_version = "IHSGSpot/0.2"

    def log_message(self, fmt, *args):
        sys.stderr.write("[%s] %s\n" % (self.log_date_time_string(), fmt % args))

    def _send(self, status: int, body: bytes, ctype: str):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _json(self, status: int, obj: dict):
        self._send(status, json.dumps(obj, allow_nan=False).encode("utf-8"), "application/json; charset=utf-8")

    def do_GET(self):
        parsed = urlparse(self.path)

        if parsed.path == "/api/analyze":
            q = parse_qs(parsed.query)
            ticker = (q.get("ticker") or ["IHSG"])[0]
            tf = (q.get("tf") or ["5m"])[0]
            fee = (q.get("fee") or [None])[0]
            slip = (q.get("slip") or [None])[0]
            light = (q.get("light") or [""])[0] in ("1", "true", "yes")
            try:
                self._json(200, analyze(ticker, tf, fee, slip, light))
            except InputError as exc:
                self._json(400, {"error": str(exc)})
            except DataError as exc:
                self._json(502, {"error": str(exc)})
            except Exception as exc:  # unexpected problem: still answer with JSON
                self._json(500, {"error": f"Could not build the analysis: {exc}"})
            return

        if parsed.path == "/api/fundamentals":
            q = parse_qs(parsed.query)
            ticker = (q.get("ticker") or [""])[0]
            try:
                self._json(200, fundamentals(ticker))
            except InputError as exc:
                self._json(400, {"error": str(exc)})
            except DataError as exc:
                self._json(502, {"error": str(exc)})
            except Exception as exc:  # unexpected problem: still answer with JSON
                self._json(500, {"error": f"Could not load fundamental data: {exc}"})
            return

        if parsed.path == "/api/options":
            self._json(200, available_options())
            return

        name = STATIC_FILES.get(parsed.path)
        if not name:
            self._json(404, {"error": "Not found"})
            return
        try:
            with open(os.path.join(STATIC_DIR, name), "rb") as fh:
                body = fh.read()
        except OSError:
            self._json(500, {"error": f"Static file missing: {name}"})
            return
        if name.endswith(".webmanifest"):
            ctype = "application/manifest+json"
        else:
            ctype, _ = mimetypes.guess_type(name)
            ctype = ctype or "text/plain"
        if ctype.startswith("text/") or ctype in ("application/javascript", "application/json"):
            ctype += "; charset=utf-8"
        self._send(200, body, ctype)


def main():
    parser = argparse.ArgumentParser(description="IHSG Spot - local technical analysis web app for spot trading")
    # A web host (Render and others) gives the port in $PORT and expects the app to
    # listen on all addresses. Local use keeps 127.0.0.1:8765.
    env_port = os.environ.get("PORT", "").strip()
    parser.add_argument("--host", default="0.0.0.0" if env_port else "127.0.0.1",
                        help="bind address (default 127.0.0.1, or 0.0.0.0 when $PORT is set)")
    parser.add_argument("--port", type=int, default=int(env_port) if env_port.isdigit() else 8765,
                        help="port (default 8765, or $PORT when it is set)")
    args = parser.parse_args()

    server = None
    port = args.port
    # A web host assigns one port, so do not move to another one there.
    for _ in range(1 if env_port else 10):
        try:
            server = ThreadingHTTPServer((args.host, port), Handler)
            break
        except OSError:
            port += 1
    if server is None:
        print(f"Could not listen on {args.host}:{args.port}.", file=sys.stderr)
        sys.exit(1)

    print("IHSG Spot is running.")
    print(f"Open this address in your browser:  http://{args.host}:{port}")
    print("Data: Yahoo Finance (free, no API key). Press Ctrl+C to stop.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
