"""
health.py — Liveness and readiness HTTP endpoints.

Served on port 8001. Used by Azure Container Apps (or any orchestrator)
to know whether this container is alive and ready to receive traffic.
"""

import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

_state = {"ready": False, "live": True}


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/healthz":
            code = 200 if _state["live"] else 503
        elif self.path == "/readyz":
            code = 200 if _state["ready"] else 503
        else:
            code = 404
        self.send_response(code)
        self.end_headers()

    def log_message(self, format, *args):
        pass  # keep health check pings out of the main log stream


def start_health_server(port):
    server = HTTPServer(("0.0.0.0", port), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()


def set_ready(value: bool):
    _state["ready"] = value


def set_live(value: bool):
    _state["live"] = value
