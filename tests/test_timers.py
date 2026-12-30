import pytest
from starlette.testclient import TestClient

from kitchen.access import INGRESS_PROXY
from kitchen.timers import timer_name
from kitchen.web import create_app, format_clock

START = "/recipes/1/steps/1/timer"
NAME = "Soup step 1"


@pytest.fixture
def client(database, home_assistant):
    app = create_app(database, "0.1.0")
    headers = {"X-Remote-User-Id": "fabian"}
    with TestClient(app, client=(INGRESS_PROXY, 1234), headers=headers) as client:
        steps = {"step_text": ["Cook.", "Serve."], "step_timer": ["10,5", ""]}
        steps["step_option"] = ["", ""]
        client.post("/recipes/new", data={"title": "Soup", "servings": "2", **steps})
        yield client


def test_timer_starts_on_the_phone_of_the_user(client, home_assistant):
    assert "Start 10.5 min timer" in client.get("/recipes/1").text
    page = client.post(START, data={"servings": "4"})
    assert page.url.query == b"servings=4"
    assert 'data-seconds-left="630">10:30<' in page.text
    assert home_assistant.timers[NAME]["device_id"] == "phone-1"

    home_assistant.timers[NAME]["total_seconds_left"] = 5
    client.post(START)
    assert home_assistant.timers[NAME]["total_seconds_left"] == 5  # It was not started again.


def test_timer_can_be_cancelled_and_may_be_gone_already(client, home_assistant):
    client.post(START)
    for _ in range(2):
        assert "Start 10.5 min timer" in client.post(START, data={"cancel": "1"}).text
        assert not home_assistant.timers


def test_paused_timer_does_not_count_down(client, home_assistant):
    client.post(START)
    home_assistant.timers[NAME]["is_active"] = False
    page = client.get("/recipes/1").text
    assert "Paused" in page and "data-seconds-left" not in page


def test_problems_are_explained(client, home_assistant, monkeypatch):
    unknown = client.post(START, headers={"X-Remote-User-Id": "guest"})
    assert unknown.status_code == 400 and "Settings &gt; People" in unknown.text
    assert client.post("/recipes/1/steps/2/timer").status_code == 404
    assert client.post("/recipes/1/steps/3/timer").status_code == 404

    home_assistant.error = "Device does not support timers"
    assert home_assistant.error in client.post(START).text

    monkeypatch.setenv("SUPERVISOR_URL", "http://127.0.0.1:1")
    assert client.post(START).status_code == 400
    assert client.get("/recipes/1").status_code == 200  # The recipe itself still opens.


def test_clock():
    assert [format_clock(seconds) for seconds in (5, 630, 3725)] == ["0:05", "10:30", "1:02:05"]


def test_name_can_be_spoken():
    assert timer_name("Mum's stir-fry, quick (vegan)!", 2) == "Mum's stir-fry quick vegan step 2"
