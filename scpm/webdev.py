"""Development server: the web interface in a normal browser, without pywebview.

    py -m scpm.webdev [--port 8765] [--demo]

Serves scpm/web and answers POST /api/<method> with the same Api the app
window uses. --demo fakes three VKB controllers (right stick, L THQ halves A
and B) with js2 button 22 held, for screenshots on machines without sticks.
Not used by the app itself.
"""
from __future__ import annotations

import argparse
import json
import mimetypes
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import devices, live
from .webapi import Api
from .webgui import web_dir

R = "{0200231D-0000-0000-0000-504944564944}"
L = "{0211231D-0000-0000-0000-504944564944}"


def demo_devices():
    return [devices.Device(1, "VKBsim Gladiator NXT R", "{R}", R, 8, 128, 1),
            devices.Device(2, "VKBsim Gladiator NXT L THQ", "{LA}", L, 8, 128, 1),
            devices.Device(3, "VKBsim Gladiator NXT L THQ", "{LB}", L, 1, 128, 4)]


def make_api(demo: bool) -> Api:
    if demo:
        devices.enumerate_devices = demo_devices
        Api.READER = live.FakeReader
    api = Api(threaded=False)
    if demo:
        api.init()
        st = api._live.reader.states
        a = st.setdefault("{LA}", live.JoyState())
        a.buttons = {22}
        a.axes = [36700, 21300, 58300, 32767, 34100, 13100, 65535, 0]
        a.povs[0] = 0
        api._live.step()        # rest values
        api._live.tracker.rest["{LA}"] = [32767] * 8
        api._live.step()
    return api


def serve(port: int = 8765, demo: bool = False):
    api = make_api(demo)
    root = web_dir()

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, code, body: bytes, ctype: str):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            path = self.path.split("?", 1)[0].lstrip("/") or "index.html"
            f = (root / path).resolve()
            if root.resolve() not in f.parents or not f.is_file():
                return self._send(404, b"not found", "text/plain")
            self._send(200, f.read_bytes(), mimetypes.guess_type(f.name)[0] or "application/octet-stream")

        def do_POST(self):
            name = self.path.rsplit("/", 1)[-1]
            n = int(self.headers.get("Content-Length") or 0)
            args = json.loads(self.rfile.read(n) or b"[]")
            fn = getattr(api, name, None)
            if name.startswith("_") or not callable(fn):
                return self._send(404, b'{"error": "no such call"}', "application/json")
            self._send(200, json.dumps(fn(*args)).encode(), "application/json")

    print(f"http://127.0.0.1:{port}/")
    ThreadingHTTPServer(("127.0.0.1", port), H).serve_forever()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--demo", action="store_true")
    a = ap.parse_args()
    serve(a.port, a.demo)
