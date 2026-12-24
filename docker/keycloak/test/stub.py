"""Stands in for `web` (port 3000) and the API (port 8000).

GET answers 200. GET /received lists the bodies of all POST requests, which is
how checks.py sees back-channel logouts.
"""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

received = []


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        body = json.dumps(received if self.path == "/received" else "stub").encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        received.append({"path": self.path, "body": self.rfile.read(length).decode()})
        self.send_response(200)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, *args):
        pass


threading.Thread(
    target=ThreadingHTTPServer(("", 8000), Handler).serve_forever, daemon=True
).start()
ThreadingHTTPServer(("", 3000), Handler).serve_forever()
