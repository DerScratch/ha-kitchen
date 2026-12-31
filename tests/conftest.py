import json
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread

import pytest

from kitchen.catalog import Item, item_by_name, save_item
from kitchen.database import Database
from kitchen.units import Conversion


@pytest.fixture
def database(tmp_path):
    database = Database(tmp_path / "kitchen.db")
    database.migrate()
    return database


@pytest.fixture
def db(database):
    """An open connection to a kitchen with some items."""
    with database.connect() as connection:
        for item in [
            Item("Onion", "Pantry", aliases=["Zwiebel"], conversions=[Conversion("pcs", 150, "g")]),
            Item("Milk", "Fridge", "staple", "carton", min_amount=2, track_opened=False),
            Item("Minced meat", "Fridge", unit="g", track_expiry=True),
            Item("Rice", "Pantry", "estimate"),
            Item("Pasta", "Pantry", "staple", "pack", conversions=[Conversion("pack", 500, "g")]),
            Item("Oil", "Pantry", "staple", "bottle"),
        ]:
            save_item(connection, item)
        yield connection


@pytest.fixture
def item(db):
    return lambda name: item_by_name(db, name)


class HomeAssistant:
    """Answers the few requests that timers need, as Home Assistant does."""

    def __init__(self):
        self.phones = {"fabian": "phone-1"}
        self.timers = {}
        self.error = None
        self.lists = {"todo.einkaufsliste": "Einkaufsliste"}
        self.entries = []
        self.removal_fails = False

    def answer(self, path, data):
        if path.startswith("/core/api/services/todo/"):
            return self.change_list(path.removeprefix("/core/api/services/todo/"), data)
        if path == "/core/api/template" and "states.todo" in data["template"]:
            return json.dumps(list(self.lists.items()))
        if path == "/core/api/template":
            return self.phones.get(data["variables"]["user_id"], "")
        assert path == "/core/api/intent/handle"
        response = {"response_type": "action_done", "speech": {}}
        if self.error:
            speech = {"plain": {"speech": self.error}}
            return json.dumps({"response_type": "error", "speech": speech})
        slots = data["data"]
        match data["name"]:
            case "HassTimerStatus":
                response["speech_slots"] = {"timers": list(self.timers.values())}
            case "HassStartTimer":
                self.timers[slots["name"]] = {
                    "name": slots["name"],
                    "device_id": data["device_id"],
                    "total_seconds_left": slots["seconds"],
                    "is_active": True,
                }
            case "HassCancelTimer":
                del self.timers[slots["name"]]
        return json.dumps(response)

    def change_list(self, service, data):
        match service:
            case "get_items?return_response":
                found = [
                    entry
                    for entry in self.entries
                    if entry.get("status", "needs_action") in data["status"]
                ]
                items = {data["entity_id"]: {"items": found}}
                return json.dumps({"changed_states": [], "service_response": items})
            case "add_item":
                entry = {"uid": f"uid-{len(self.entries)}", "summary": data["item"]}
                self.entries.append({**entry, "description": data.get("description")})
            case "update_item":
                entry = next(entry for entry in self.entries if entry["uid"] == data["item"])
                entry["description"] = data["description"]
            case "remove_item":
                if self.removal_fails:
                    return None
                uids = [entry["uid"] for entry in self.entries]
                assert set(data["item"]) <= set(uids)  # Otherwise it removes nothing.
                self.entries = [entry for entry in self.entries if entry["uid"] not in data["item"]]
        return "[]"

    def tick_off(self, *entries):
        """Add entries that are ticked off, as (name, quantity)."""
        for name, quantity in entries:
            entry = {"uid": f"uid-{name}", "summary": name, "status": "completed"}
            if quantity:
                entry["description"] = quantity
            self.entries.append({**entry, "completed": "2026-12-29T11:17:44+00:00"})


@pytest.fixture
def home_assistant(monkeypatch):
    home_assistant = HomeAssistant()

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            body = "" if self.path == "/discovery" else home_assistant.answer(self.path, data)
            self.send_response(500 if body is None else 200)
            self.end_headers()
            self.wfile.write((body or "").encode())

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv("SUPERVISOR_URL", f"http://127.0.0.1:{server.server_port}")
    monkeypatch.setenv("SUPERVISOR_TOKEN", "supervisor")
    yield home_assistant
    server.shutdown()
    server.server_close()
