"""On the wire a token is moved while a function runs in the net it carries
(rules/nets-inside-nets.md 20, PROTOCOL.md §12): the launch inside is told at the old place
and its landing at the new, under one nested id, by a request and by a started net alike."""

import threading
from typing import Any, Iterator

import pytest

from petritype import Arcs, Net, NetOperations, PassOn, Place, Transition, petri_net
from petritype.core.serialisation import Templates
from tests.test_runner_owner import Harness, result
from tests.test_the_wire_tells_who_holds_a_net import inside
from firing_helpers import after_its_turn

pytestmark = pytest.mark.asyncio

GATES: dict[str, threading.Event] = {}


def load(x: int) -> int:
    assert GATES["load"].wait(10), "the test never opened the gate"
    return x


def assign(p: Net) -> PassOn[Net]:
    assert GATES["assign"].wait(10), "the test never opened the gate"
    return PassOn(p)


@Templates.template("Wire player")
def player() -> Net:
    return NetOperations.build([
        Place("Ask", int, [1], port=True), Place("Data", int, port=True),
        Transition("Load", load, inputs=[Arcs.take("x", "Ask")], outputs=[Arcs.output("y", "Data")]),
    ])


@petri_net(name="hall")
def hall() -> Net:
    return after_its_turn(NetOperations.build([
        Place("Waiting", Net, [player()], nested=True), Place("Lobby", Net, nested=True),
        Transition("Assign", assign, inputs=[Arcs.take("p", "Waiting")], outputs=[Arcs.output("q", "Lobby", passes_on="p")]),
    ]))


@pytest.fixture(autouse=True)
def gates() -> Iterator[None]:
    GATES.update(load=threading.Event(), assign=threading.Event())
    yield
    for gate in GATES.values():
        gate.set()


async def of_the_player(harness: Harness) -> str:
    state = result(await harness.send("get_state"))
    return state["marking"]["places"]["Waiting"]["tokens"][0]["nets"][0]["nested_id"]


def story(lines: list[Any], nested_id: str) -> list[Any]:
    """The moments of each firing told in ``lines``, those of the player's with the place it is in."""
    told = []
    for line in lines:
        params = line.get("params", {})
        if line.get("method") in ("launched", "landed", "failed"):
            told.append((line["method"], params["transition"]))
        elif line.get("method") == "nested" and params["nested_id"] == nested_id \
                and params["event"]["method"] in ("launched", "landed", "failed"):
            told.append((params["event"]["method"], params["event"]["params"]["transition"], params["path"][0]["place"]))
    return told


async def test_the_work_is_launched_at_the_old_place_and_lands_at_the_new():
    """``Load`` returns while ``Assign`` has the player: the runner waits, asleep, for the
    move, and tells the work's landing after it, though both came in one call."""
    harness = Harness(hall)
    await harness.loaded("hall")
    nested_id = await of_the_player(harness)
    lines = await harness.send("fire", land=False)
    lines += await harness.send("fire", {"transition": "Assign"}, land=False)
    GATES["load"].set()
    lines += await harness.send("get_state", land=False)
    assert story(lines, nested_id) == [("launched", "Load", "Waiting"), ("launched", "Assign")]
    GATES["assign"].set()
    while harness.pending:
        lines += await harness.land()
    assert story(lines, nested_id) == [
        ("launched", "Load", "Waiting"), ("launched", "Assign"), ("landed", "Assign"), ("landed", "Load", "Lobby"),
    ]
    assert [event["method"] for event in inside(lines, nested_id)].count("landed") == 1
    marking = result(await harness.send("get_state", {"nested_id": nested_id}))["marking"]["places"]
    assert [token["label"] for token in marking["Data"]["tokens"]] == ["1"]


async def test_a_started_net_moves_the_token_and_lands_the_work():
    harness = Harness(hall)
    await harness.loaded("hall")
    nested_id = await of_the_player(harness)
    lines = await harness.send("fire", land=False)
    lines += await harness.send("start", land=False)
    assert story(lines, nested_id) == [("launched", "Load", "Waiting"), ("launched", "Assign")]
    GATES["load"].set()
    GATES["assign"].set()
    while harness.pending:
        lines += await harness.land()
    assert story(lines, nested_id) == [
        ("launched", "Load", "Waiting"), ("launched", "Assign"), ("landed", "Assign"), ("landed", "Load", "Lobby"),
    ]


async def test_a_reset_during_a_move_ends_both_firings_and_the_net_fires_again_once_their_functions_return():
    harness = Harness(hall)
    await harness.loaded("hall")
    [old] = [harness.owner._loaded.outer.net]
    await harness.send("fire", land=False)
    await harness.send("fire", {"transition": "Assign"}, land=False)
    [work] = [token for flight in old._live.values() for token in flight.firing_ids.taken["p"]]
    lines = await harness.send("reset", land=False)
    for waiting in harness.pending:
        waiting.coroutine.close()  # the replaced net's
    assert "result" in lines[-1] and not old._live and not work._live, "neither is left in flight"
    refused = (await harness.send("fire", {"transition": "Assign"}, land=False))[-1]
    assert refused["error"]["code"] == "function_still_running"
    for gate in GATES.values():
        gate.set()
    while harness.returning:
        await harness.returned()
    lines = await harness.send("fire", {"transition": "Assign", "wait": True})
    assert result(lines)["firings"][0]["transition"] == "Assign"
