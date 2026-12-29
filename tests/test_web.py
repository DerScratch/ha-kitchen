import pytest
from starlette.testclient import TestClient

from kitchen.database import Database
from kitchen.web import INGRESS_PROXY, MAX_NOTE_LENGTH, create_app


@pytest.fixture
def app(tmp_path):
    database = Database(tmp_path / "kitchen.db")
    database.migrate()
    database.record_version("0.1.0")
    return create_app(database, "0.1.0")


@pytest.fixture
def client(app):
    return TestClient(app, client=(INGRESS_PROXY, 1234))


def test_saved_note_is_shown_escaped(client):
    response = client.post("/note", data={"note": "<b>Milk</b> & Käse"}, follow_redirects=False)
    assert response.status_code == 303
    assert response.headers["location"] == "./"
    assert "&lt;b&gt;Milk&lt;/b&gt; &amp; Käse" in client.get("/").text


def test_too_long_note_is_rejected(client):
    assert client.post("/note", data={"note": "x" * (MAX_NOTE_LENGTH + 1)}).status_code == 400


def test_health(client):
    assert client.get("/health").json() == {"status": "ok", "version": "0.1.0"}


def test_other_clients_are_rejected(app):
    other = TestClient(app, client=("172.30.33.5", 1234))
    headers = {"X-Forwarded-For": INGRESS_PROXY}
    assert other.get("/", headers=headers).status_code == 403
    assert other.post("/note", data={"note": "x"}, headers=headers).status_code == 403
