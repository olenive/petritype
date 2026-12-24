"""``pytest --hold-back=functions`` and ``--hold-back=calls`` slow one side of each race
between a transition function on a thread and the calls on its net, so that a test that
rests on the other side being quick fails here every time, and not now and then on a busy
machine. What a net tells must not depend on which was quicker, nor may what a test
expects.

``functions`` pauses a transition function's thread as it starts, after each event the
function sets or waits for, once it has moved real time by hand, and before the library
has its result, longer for a firing of an odd id, so that of two functions let go at
once the one launched first returns last. ``calls`` pauses each call that lands before it looks at a net with
firings under way, so that a function no gate holds has returned by then."""

import threading
import time
from typing import Any

import pytest

from petritype import ManualTime
from petritype.core.firings import Flights
from petritype.core.net_components import _Running

PLACES = ("functions", "calls")
PAUSE = 0.004  # seconds: longer than what a test does between one step and the next


def _pause_a_function(times: int = 1) -> None:
    """Pause, on the thread of a transition function; nothing on any other."""
    # ``current_thread`` makes a stand-in, which sets an event of its own, for a thread still starting.
    thread = threading._active.get(threading.get_ident())  # type: ignore[attr-defined]
    if thread is not None and thread.name.startswith("petritype call of "):
        time.sleep(times * PAUSE)


def hold_back(place: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """Hold back ``place``, one of ``PLACES``, for one test."""
    if place == "calls":
        notice = Flights.notice

        async def noticed(net: Any, *args: Any, **kwargs: Any) -> Any:
            if net._live:
                time.sleep(PAUSE)
            return await notice(net, *args, **kwargs)

        monkeypatch.setattr(Flights, "notice", staticmethod(noticed))
        return
    begin, returned = _Running.begin, Flights._returned
    set_event, wait, move_on = threading.Event.set, threading.Event.wait, ManualTime.move_on

    def begins(self: Any, firing_ids: Any) -> bool:
        _pause_a_function()
        return begin(self, firing_ids)

    def returns(flight: Any, *args: Any, **kwargs: Any) -> None:
        _pause_a_function(3 if flight.handle.id % 2 else 1)
        returned(flight, *args, **kwargs)

    def sets(self: threading.Event) -> None:
        set_event(self)
        _pause_a_function()

    def waits(self: threading.Event, timeout: Any = None) -> bool:
        came = wait(self, timeout)
        _pause_a_function()
        return came

    def moves(self: ManualTime, *args: Any, **kwargs: Any) -> None:
        move_on(self, *args, **kwargs)
        _pause_a_function()

    monkeypatch.setattr(_Running, "begin", begins)
    monkeypatch.setattr(Flights, "_returned", staticmethod(returns))
    monkeypatch.setattr(threading.Event, "set", sets)
    monkeypatch.setattr(threading.Event, "wait", waits)
    monkeypatch.setattr(ManualTime, "move_on", moves)
