"""Timers for recipe steps.

They are the timers that voice assistants start in Home Assistant, set on the phone of the
person who starts one. Home Assistant keeps them and notifies that phone when one finishes.
Like all of these timers, they are lost when Home Assistant restarts.
"""

import json
import re
from dataclasses import dataclass

from . import supervisor
from .errors import KitchenError

# A person's phone, by the device tracker of the Home Assistant app. The one that reported
# last if there are several.
PHONE_TEMPLATE = """
{%- set person = states.person | selectattr('attributes.user_id', 'defined')
    | selectattr('attributes.user_id', 'eq', user_id) | first | default(none) -%}
{%- if person -%}
{%- set phones = expand(person.attributes.device_trackers | default([]))
    | selectattr('entity_id', 'in', integration_entities('mobile_app'))
    | sort(attribute='last_updated') | list -%}
{{- device_id(phones[-1].entity_id) if phones -}}
{%- endif -%}
"""


@dataclass
class Timer:
    seconds_left: int
    paused: bool


def timer_name(title: str, step: int) -> str:
    """Return the name that identifies the timer, also in the notification and by voice."""
    # Assist drops punctuation from what is said and then needs an exact match.
    words = re.sub(r"[^\w\s]+(?!\w)|(?<!\w)[^\w\s]+", "", title).split()
    return " ".join([*words, f"step {step}"])


def running() -> dict[str, Timer]:
    """Return all timers in Home Assistant by name."""
    if not supervisor.available():
        return {}
    response = _intent("HassTimerStatus", {})
    return {
        timer["name"]: Timer(timer["total_seconds_left"], not timer["is_active"])
        for timer in response.get("speech_slots", {}).get("timers", [])
    }


def start(name: str, minutes: float, user_id: str) -> None:
    if name in running():
        return
    phone = _post("template", {"template": PHONE_TEMPLATE, "variables": {"user_id": user_id}})
    if not phone.strip():
        raise KitchenError(
            "Home Assistant doesn't know which phone to notify. Install its app on your phone, "
            "then select the phone in Settings > People."
        )
    seconds = max(1, round(minutes * 60))
    _intent("HassStartTimer", {"name": name, "seconds": seconds}, phone.strip())


def cancel(name: str) -> None:
    # It may have finished since the page was opened.
    if name in running():
        _intent("HassCancelTimer", {"name": name})


def _intent(name: str, slots: dict, device_id: str | None = None) -> dict:
    data = {"name": name, "data": slots, "device_id": device_id}
    response = json.loads(_post("intent/handle", data))
    if response["response_type"] == "error":
        reason = response["speech"].get("plain", {}).get("speech", "unknown error")
        raise KitchenError(f"Home Assistant refused the timer: {reason}")
    return response


def _post(path: str, data: dict) -> str:
    try:
        return supervisor.post(f"/core/api/{path}", data).decode()
    except OSError as error:
        raise KitchenError(f"Home Assistant can't be reached for the timer: {error}") from error
