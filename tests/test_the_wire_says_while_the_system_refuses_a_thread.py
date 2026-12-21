"""While the system refuses a thread in a tree, every firable transition whose function
needs one waits for a thread, whatever the threads in use, until the net next records
how a try on a thread ended (``rules/firing.md`` 15). The wire's ``threads`` says so
with ``refused: true``, sent only while the refusal holds, so that a reader works out
from ``threads`` alone which firable transitions wait (PROTOCOL.md §4, §5): in a state,
and in the loaded net's ``enabled`` as the refusal begins and as it ends, as when the
threads in use change. The refusal may begin where nothing else is told: at a step or
an unnamed fire that launches nothing, and at a fire by name refused
``waiting_for_thread``.

The system's refusal is the test's: it replaces the start of a thread
(``threading.Thread.start``) with one that raises, as the library's other tests of a
refused thread do, and puts it back before anything lands. Transition functions wait
at gates the test opens; no test waits by time."""

import threading

import pytest

from petritype import Arcs, NetOperations, Place, Transition, petri_net
from petritype.runner import protocol as wire
from tests.test_runner_owner import Harness, result

construct = NetOperations.build


class Gates:
    """``Cook``'s function, on a thread, waiting at the gate of the order it is handed,
    opened by the test."""

    def __init__(self, *orders: int) -> None:
        self.open = {order: threading.Event() for order in orders}

    def function(self, order: int) -> int:
        if not self.open[order].wait(5):
            raise TimeoutError(f"the gate of {order} never opened")
        return order


def wash(dish: int) -> int:
    return dish


def kitchen(gates: Gates):
    """``Cook`` takes an order, ``Wash`` the dish, each on a thread of its own."""

    @petri_net(name="kitchen")
    def factory():
        return construct([
            Place("Orders", int, [1, 3]), Place("Dishes", int, [2]), Place("Done", int),
            Transition("Cook", gates.function, inputs=[Arcs.take("order", "Orders")],
                       outputs=[Arcs.output("done", "Done")]),
            Transition("Wash", wash, inputs=[Arcs.take("dish", "Dishes")], outputs=[Arcs.output("done", "Done")]),
        ])

    return factory


def refuse(thread: threading.Thread) -> None:
    raise RuntimeError("can't start new thread")


def methods(lines: list) -> list:
    return [line.get("method") or ("result" if "result" in line else "error") for line in lines]


def the_enabled(lines: list) -> dict:
    """The params of the one ``enabled`` among ``lines``."""
    [found] = [line["params"] for line in lines if line.get("method") == "enabled"]
    return found


REFUSED = {"limit": 4, "in_use": [[1, 1]], "refused": True}


@pytest.mark.asyncio
@pytest.mark.parametrize("act", ["step", "fire"])
async def test_a_refusal_that_a_launching_call_meets_is_told_and_ended_by_the_next_landing(act, monkeypatch):
    """``Cook`` counts on a thread. The system refuses ``Wash`` a thread at a step, or
    at an unnamed fire, which launches nothing and tells nothing else: ``enabled``
    tells ``threads`` refused, the threads in use as they were, and ``Wash`` waiting for
    a thread, and the state says the same. ``Cook``'s landing ends the refusal:
    ``threads`` is told without ``refused`` and ``Wash`` waits no more."""
    gates = Gates(1)
    h = Harness(kitchen(gates))
    await h.loaded("kitchen", threads=4)
    lines = await h.send("fire", {"transition": "Cook"}, land=False)
    assert methods(lines)[0] == "launched"
    monkeypatch.setattr(threading.Thread, "start", refuse)
    lines = await h.send(act, {}, land=False)
    monkeypatch.undo()
    assert methods(lines) == ["enabled", "result"], lines
    told = the_enabled(lines)
    assert told["threads"] == REFUSED
    assert told["transitions"]["Wash"]["waiting_for_thread"] is True
    assert result(lines)["firings"] == []
    state = result(await h.send("get_state", {}, land=False))
    assert state["threads"] == REFUSED
    assert state["transitions"]["Wash"]["waiting_for_thread"] is True
    gates.open[1].set()
    lines = await h.land()
    assert methods(lines)[:2] == ["landed", "enabled"], lines
    told = lines[1]["params"]
    assert told["threads"] == {"limit": 4, "in_use": []}, "the refusal ended: refused is left out"
    assert told["transitions"]["Wash"]["waiting_for_thread"] is False
    assert result(await h.send("get_state", {}, land=False))["threads"] == {"limit": 4, "in_use": []}


@pytest.mark.asyncio
async def test_a_refusal_met_by_a_fire_by_name_is_told_before_its_waiting_for_thread(monkeypatch):
    """A fire of ``Wash`` by name that the system refuses a thread while ``Cook``
    counts is refused ``waiting_for_thread``; the refusal it began is told first, by
    ``enabled``. While it holds, another fire of ``Wash`` is refused with nothing told,
    since nothing changed. The landing of ``Cook``'s second order ends it."""
    gates = Gates(1, 3)
    h = Harness(kitchen(gates))
    await h.loaded("kitchen", threads=4)
    await h.send("fire", {"transition": "Cook"}, land=False)
    gates.open[1].set()
    lines = await h.land()
    assert "refused" not in the_enabled(lines)["threads"]
    await h.send("fire", {"transition": "Cook"}, land=False)
    monkeypatch.setattr(threading.Thread, "start", refuse)
    lines = await h.send("fire", {"transition": "Wash"}, land=False)
    again = await h.send("fire", {"transition": "Wash"}, land=False)
    monkeypatch.undo()
    assert methods(lines) == ["enabled", "error"], lines
    assert lines[1]["error"]["code"] == "waiting_for_thread"
    assert "the system refused a thread" in lines[1]["error"]["message"]
    told = the_enabled(lines)
    assert told["threads"] == REFUSED
    assert told["transitions"]["Wash"]["waiting_for_thread"] is True
    assert methods(again) == ["error"] and again[0]["error"]["code"] == "waiting_for_thread"
    gates.open[3].set()
    lines = await h.land()
    assert methods(lines)[:2] == ["landed", "enabled"], lines
    assert lines[1]["params"]["threads"] == {"limit": 4, "in_use": []}
    lines = await h.send("fire", {"transition": "Wash", "wait": True})
    assert [entry["status"] for entry in result(lines)["firings"]] == ["landed"]


def test_the_wire_reads_refused_only_as_true_and_writes_it_only_while_it_holds():
    """``refused`` is read as true or absent; a reader refuses any other value. A
    ``threads`` with no refusal is written without it."""
    held = wire.ThreadLimit.model_validate({"limit": 4, "in_use": [[1, 1]], "refused": True})
    assert held.refused is True
    assert held.model_dump() == {"limit": 4, "in_use": [(1, 1)], "refused": True}
    free = wire.ThreadLimit.model_validate({"limit": 4, "in_use": []})
    assert free.refused is None and free.model_dump() == {"limit": 4, "in_use": []}
    with pytest.raises(ValueError):
        wire.ThreadLimit.model_validate({"limit": 4, "in_use": [], "refused": False})
