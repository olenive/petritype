"""A firing in a net inside, on the wire (PROTOCOL.md §6.3, §12.3): a ``fire`` that leaves
the choice to the net, and a ``launch`` addressed to a net inside, are answered at launch
unless they ask for ``wait``; the runner answers other requests while the function runs; and
a started net waits for the firing it launched there (``rules/firing.md`` 2 and 4,
``rules/nets-inside-nets.md`` 22).

The net is a scrapyard with one car. The car's net has ``Remove radio``, whose function runs
on a thread and waits at a gate that the test opens, and ``Drain oil``, inline. ``Crush``
takes a car and an operator, who comes back; ``Lunch``, declared after it, takes an operator
who does not. Each test is named as the Rust library's test of the same case is."""

import asyncio
import datetime
import threading
from typing import Any

import pytest

from petritype import Arcs, Net, NetOperations, Place, Results, Timings, Transition, petri_net
from tests.test_runner_owner import Harness, methods, result
from firing_helpers import after_its_turn

pytestmark = pytest.mark.asyncio


class Yard(Harness):
    """The scrapyard loaded by a runner, with the gate of its car's radio."""

    def __init__(self, operators: int = 1, waits_for_launch: bool = False, fails: int = 0) -> None:
        """``fails`` tries of ``Remove radio`` fail at once, each next one due a minute later."""
        self.gate, self.begun = threading.Event(), threading.Event()
        failing = iter(range(fails))

        def remove_radio(radio: int) -> None:
            if next(failing, None) is not None:
                raise ValueError("the bolt is stuck")
            self.begun.set()
            assert self.gate.wait(5), "the gate was never opened"

        def crush(car: Net, operator: str) -> Results:
            return Results(operator=operator)

        @petri_net(name="scrapyard")
        def scrapyard() -> Net:
            car = NetOperations.build([
                Place("Radio", int, [1]), Place("Oil", int, [1]),
                Transition("Remove radio", remove_radio, inputs=[Arcs.take("radio", "Radio")],
                           waits_for_launch=waits_for_launch, tries=fails + 1,
                           wait_between_tries=Timings.after(datetime.timedelta(minutes=1)) if fails else None),
                Transition("Drain oil", lambda oil: None, inline=True, inputs=[Arcs.take("oil", "Oil")]),
            ], exposed=True)
            return after_its_turn(NetOperations.build([
                Place("Cars", Net, [car], nested=True),
                Place("Operators", str, [f"operator {n}" for n in range(operators)], port=True),
                Transition("Crush", crush, inline=True,
                           inputs=[Arcs.take("car", "Cars"), Arcs.take("operator", "Operators")],
                           outputs=[Arcs.output("operator", "Operators")]),
                Transition("Lunch", lambda operator: None, inline=True, inputs=[Arcs.take("operator", "Operators")]),
            ]))

        super().__init__(scrapyard)

    async def load(self) -> None:
        clock = {"kind": "simulated", "start": "2026-12-30T09:00:00.000Z"}
        await self.send("load", {"net": "scrapyard", "threads": 4, "clock": clock})
        [token] = result(await self.send("get_state"))["marking"]["places"]["Cars"]["tokens"]
        [net] = token["nets"]
        self.car, self.path = net["nested_id"], net["path"]

    async def at_the_gate(self) -> None:
        assert await asyncio.to_thread(self.begun.wait, 5), "the function never began"

    async def let_go(self) -> list[dict]:
        """The function at the gate returns, and the runner is told of it."""
        await self.at_the_gate()
        self.gate.set()
        return await asyncio.wait_for(self.land(), 5)

    def removing(self, **end: Any) -> dict:
        """The firing ``Remove radio`` as an answer lists it."""
        return {"firing": 1, "transition": "Remove radio", "path": self.path, "nested_id": self.car, **end}

    async def stamp(self, **where: Any) -> int:
        return result(await self.send("get_state", where, land=False))["marking_stamp"]

    async def in_flight(self) -> int:
        """How many firings of ``Remove radio`` a read of the car's state lists in flight."""
        state = result(await self.send("get_state", {"nested_id": self.car}, land=False))
        return len(state["transitions"]["Remove radio"].get("in_flight", []))


REST = {"running": False, "running_stamp": 0}


def story(lines: list[dict]) -> list[str]:
    """Each moment of a firing that ``lines`` tell, a net inside's among them, and each
    answer, in order."""
    told = []
    for line, method in zip(lines, methods(lines)):
        if method in ("result", "error"):
            told.append(f"{'answer' if method == 'result' else method} {line['id']}")
        event = line["params"]["event"] if method == "nested" else line
        if event.get("method") in ("reserved", "launched", "try_launched", "try_failed", "landed", "failed"):
            told.append(f"{event['params']['transition']} {event['method']}")
        elif event.get("method") == "execution_stopped":
            told.append("execution_stopped")
    return told


async def test_a_fire_on_the_wire_that_launches_in_a_net_inside_is_answered_at_launch():
    h = Yard()
    await h.load()
    lines = await h.send("fire", land=False)
    assert story(lines) == ["Remove radio launched", "answer 3"]
    assert result(lines) == {"firings": [h.removing()], "marking_stamp": 0, **REST}
    assert story(await h.let_go()) == ["Remove radio landed"]


async def test_a_fire_on_the_wire_that_asks_for_wait_is_answered_when_the_firing_inside_has_ended():
    h = Yard()
    await h.load()
    assert story(await h.send("fire", {"wait": True}, land=False)) == ["Remove radio launched"]
    await h.at_the_gate()
    assert story(await h.send("get_state", land=False)) == ["answer 4"]
    lines = await h.let_go()
    assert story(lines) == ["Remove radio landed", "answer 3"]
    [answer] = [line for line in lines if line.get("id") == "3"]
    assert answer["result"] == {"firings": [h.removing(status="landed", produced=[])], "marking_stamp": 0, **REST}


@pytest.mark.parametrize("wait", [False, True])
async def test_a_launch_on_the_wire_of_a_reservation_in_a_net_inside_is_answered_at_launch(wait: bool):
    h = Yard(waits_for_launch=True)
    await h.load()
    # No answer waits for a reservation.
    reserved = await h.send("fire", {"wait": True}, land=False)
    assert result(reserved)["reserved"] == [h.removing()]
    lines = await h.send("launch", {"firing": 1, "nested_id": h.car, "wait": wait}, land=False)
    if wait:
        assert story(lines) == ["Remove radio launched"]
        lines = await h.let_go()
        assert story(lines) == ["Remove radio landed", "answer 4"]
        firing = h.removing(status="landed", produced=[])
    else:
        assert story(lines) == ["Remove radio launched", "answer 4"]
        firing = h.removing()
    [answer] = [line for line in lines if line.get("id") == "4"]
    assert answer["result"] == {
        "firings": [firing], "marking_stamp": await h.stamp(nested_id=h.car), "path": h.path, "nested_id": h.car, **REST,
    }
    if not wait:
        assert story(await h.let_go()) == ["Remove radio landed"]


async def test_a_runner_answers_requests_while_a_function_of_a_net_inside_runs():
    """No request waits for a firing that an earlier request launched, so the firing is read
    where it is in flight instead of waited for."""
    h = Yard()
    await h.load()
    result(await h.send("fire", land=False))
    await h.at_the_gate()
    lunch = await h.send("fire", {"transition": "Lunch", "wait": True}, land=False)
    assert story(lunch) == ["Lunch launched", "Lunch landed", "answer 4"]
    assert await h.in_flight() == 1
    assert story(await h.send("fire", {"transition": "Crush"}, land=False)) == ["error 6"], "no operator is left"
    assert story(await h.let_go()) == ["Remove radio landed"]
    assert await h.in_flight() == 0


async def test_a_started_net_waits_for_the_firing_it_launched_inside():
    h = Yard(operators=2)
    await h.load()
    lines = await h.send("start", land=False)
    assert story(lines) == ["answer 3", "Remove radio launched"]
    await h.at_the_gate()
    assert story(await h.send("get_state", land=False)) == ["answer 4"]
    order = ["Crush", "Lunch", "Lunch"]
    assert story(await h.let_go()) == [
        "Remove radio landed", *(f"{name} {moment}" for name in order for moment in ("launched", "landed")),
        "execution_stopped",
    ]


async def test_a_started_net_waits_for_a_later_try_of_a_firing_it_launched_inside():
    """An operator who comes while the later try runs goes to no lunch until it has landed."""
    h = Yard(operators=0, fails=1)
    await h.load()
    lines = await h.send("start", {"until": "2026-12-30T09:01:00.000Z"}, land=False)
    assert story(lines) == ["answer 3", "Remove radio launched"]
    lines = []
    while not h.begun.is_set():
        lines += await asyncio.wait_for(h.land(again=False), 5)
        if "Remove radio try_launched" in story(lines):
            await h.at_the_gate()
    assert story(lines) == [
        "Remove radio try_failed", "Drain oil launched", "Drain oil landed", "Remove radio try_launched",
    ]
    lines = await h.send("inject", {"place": "Operators", "token": "operator 9"}, land=False)
    assert story(lines) == ["answer 4"]
    assert story(await h.let_go())[:3] == ["Remove radio landed", "Crush launched", "Crush landed"]
