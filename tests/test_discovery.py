import json
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread

from kitchen.discovery import announce


def test_home_assistant_gets_address_and_key(monkeypatch):
    received = []

    class Supervisor(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            received.append((self.path, self.headers["Authorization"], body))
            self.send_response(200)
            self.end_headers()

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Supervisor)
    Thread(target=server.handle_request).start()
    monkeypatch.setenv("SUPERVISOR_URL", f"http://127.0.0.1:{server.server_port}")
    monkeypatch.setenv("SUPERVISOR_TOKEN", "supervisor")
    monkeypatch.setattr("socket.gethostname", lambda: "abc-kitchen")

    announce("secret")
    server.server_close()
    config = {"url": "http://abc-kitchen:8099/mcp", "token": "secret"}
    assert received == [
        ("/discovery", "Bearer supervisor", {"service": "mcp", "config": config}),
    ]

    announce("secret")  # An unreachable Home Assistant must not stop the app.
