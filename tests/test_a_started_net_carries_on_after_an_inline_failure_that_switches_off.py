"""A started net whose own inline firing fails, its transition declared switched off when it
fails, carries on: such a failure ends no run (rules/firing.md 28), so the net fires what else
it can and stops, or idles, as one that never fired it would (PROTOCOL.md §6.3)."""

import pytest

from petritype import Arcs, Net, NetOperations, Place, Transition, petri_net
from tests.test_runner_owner import Harness, methods

pytestmark = pytest.mark.asyncio

NINE = "2026-12-25T09:00:00.000Z"


def wash(cup: int) -> int:
    raise ValueError("the cup broke")


def line_of_cups(*, wet: int, switched_off: bool) -> Net:
    """``Wash``, chosen first, breaks a cup; ``Dry`` has ``wet`` cups of its own."""
    return NetOperations.build([
        Place("Dirty", int, [1, 2]), Place("Wet", int, list(range(wet))), Place("Clean", int),
        Transition("Wash", wash, inputs=[Arcs.take("cup", "Dirty")], outputs=[Arcs.output("cup", "Wet")],
                   inline=True, priority=1, switched_off_when_failed=switched_off),
        Transition("Dry", lambda cup: cup, inputs=[Arcs.take("cup", "Wet")], outputs=[Arcs.output("cup", "Clean")],
                   inline=True),
    ])


async def started(*, wet: int, mode: str = "manual", switched_off: bool = True, **until: str) -> tuple[Harness, list[dict]]:
    @petri_net(name="cups", mode=mode)
    def cups() -> Net:
        return line_of_cups(wet=wet, switched_off=switched_off)

    h = Harness(cups)
    clock = {"kind": "simulated", "start": NINE}
    assert "result" in (await h.send("load", {"net": "cups", "clock": clock}))[-1]
    return h, await h.send("start", until)


def firings(lines: list[dict]) -> list[tuple[str, str]]:
    ends = ("landed", "failed", "switched")
    return [(line["method"], line["params"]["transition"]) for line in lines if line.get("method") in ends]


BROKEN = [("failed", "Wash"), ("switched", "Wash")]


async def test_the_net_fires_what_else_it_can_and_then_stops():
    h, lines = await started(wet=2)
    assert firings(lines) == [*BROKEN, ("landed", "Dry"), ("landed", "Dry")]
    assert methods(lines)[-1] == "execution_stopped"
    assert lines[-1]["params"]["reason"] == "no_enabled_transitions"
    assert not h.owner.running


async def test_a_net_with_nothing_else_to_fire_stops():
    h, lines = await started(wet=0)
    assert firings(lines) == BROKEN
    assert lines[-1]["params"]["reason"] == "no_enabled_transitions"
    assert not h.owner.running


async def test_a_net_that_runs_on_idles():
    h, lines = await started(wet=1, mode="24/7")
    assert firings(lines) == [*BROKEN, ("landed", "Dry")]
    assert methods(lines)[-1] == "idle"
    assert h.owner.running


async def test_a_net_started_until_an_instant_reaches_it():
    _, lines = await started(wet=1, until="2026-12-25T10:00:00.000Z")
    assert firings(lines) == [*BROKEN, ("landed", "Dry")]
    assert lines[-1]["params"]["reason"] == "until_reached"


async def test_a_failure_that_switches_nothing_off_still_stops_the_net_at_once():
    h, lines = await started(wet=2, switched_off=False)
    assert firings(lines) == [("failed", "Wash")]
    assert lines[-1]["params"]["reason"] == "transition_failed"
    assert not h.owner.running
