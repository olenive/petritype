"""A token that a failed firing puts back keeps the keys it was taken with, or rests without
keys as it did, its key function asked nothing: the room its firing reserved in the net the
token carries changed nothing a key counts (``rules/nets-and-tokens.md`` 9, 12)."""

import asyncio

import pytest

from petritype import (
    Arcs, KeyFailedError, NestedNets, Net, NetOperations, PassOn, Place, Query, Transition, TransitionFailedError,
    petri_net,
)
from petritype.core.keys import Key
from tests.test_a_token_s_keys_are_worked_out_as_it_lands import Wire, where

pytestmark = pytest.mark.counts_calls


class Crates:
    """A key that counts the crates in a bay: ``asked``, what it counted at each ask, and
    whether it ``fails``."""

    def __init__(self) -> None:
        self.asked: list[int] = []
        self.fails = False

    def count(self, bay: Net) -> int:
        crates = len(bay.place_named("Crates").tokens)
        self.asked.append(crates)
        if self.fails:
            raise RuntimeError("the count broke")
        return crates

    def take(self) -> list[int]:
        asked, self.asked[:] = list(self.asked), []
        return asked


def breaks(bay: Net) -> PassOn:
    raise ValueError("the crane broke")


def writes_and_breaks(bay: Net) -> PassOn:
    NestedNets.put(bay, "Crates", [7])
    raise ValueError("the crane broke")


def passes_back(bay: Net) -> PassOn:
    return PassOn(bay)


def port(crates: Crates, function=breaks, *, capacity=9, inline=True, waits=False) -> Net:
    """A port with a bay of one crate, keyed by its crates. ``Load`` takes the bay, may put a crate
    there, for which its firing reserves room where the bay's ``Crates`` have a ``capacity``, and
    passes the bay back."""
    bay = NetOperations.build([Place("Crates", int, [1], capacity=capacity)], exposed=True)
    return NetOperations.build([
        Place("Bays", Net, [bay], nested=True, stepping="passive", keys={"crates": Key(crates.count, kind=int)}),
        Transition(
            "Load", function, inputs=[Arcs.take("bay", "Bays", reaches=[Arcs.reach("Crates", at_most=1)])],
            outputs=[Arcs.output("back", "Bays", passes_on="bay")], inline=inline, waits_for_launch=waits,
        ),
    ], exposed=True)


def bay_of(net: Net) -> Net:
    return net.place_named("Bays").tokens[0]


def keys_of(net: Net) -> list[dict]:
    return [match.keys for match in Query.matches(net)]


def put_with_a_failing_key(net: Net, crates: Crates) -> None:
    """A second crate put in the bay, the key failing: the bay rests without keys."""
    crates.fails = True
    with pytest.raises(KeyFailedError):
        NestedNets.put(bay_of(net), "Crates", [2])
    assert keys_of(net) == [{}]


@pytest.mark.parametrize("capacity", [None, 9])
@pytest.mark.parametrize("inline", [True, False])
@pytest.mark.parametrize("function", [breaks, writes_and_breaks])
@pytest.mark.parametrize("fails", [True, False])
def test_a_failed_firing_asks_no_key(capacity, inline, function, fails):
    crates = Crates()
    net = port(crates, function, capacity=capacity, inline=inline)
    if fails:
        put_with_a_failing_key(net, crates)
    crates.take()
    fired = asyncio.run(NetOperations.fire(net, "Load", wait=True))
    assert fired is not None and fired.outcome is not None
    assert isinstance(fired.outcome.error, TransitionFailedError)
    assert crates.take() == [] and keys_of(net) == [{} if fails else {"crates": 1}]


@pytest.mark.parametrize("fails", [True, False])
def test_a_cancelled_reservation_asks_no_key_nor_does_a_read_while_it_holds_the_bay(fails):
    crates = Crates()
    net = port(crates, waits=True)
    if fails:
        put_with_a_failing_key(net, crates)
    crates.take()
    kept = {} if fails else {"crates": 1}
    asyncio.run(NetOperations.fire(net, "Load"))
    (reserved,) = NetOperations.firings_reserved(net)
    assert [room for _place, room in reserved.room_reserved] == [1]
    assert reserved.keys == (kept,) and crates.take() == []
    asyncio.run(NetOperations.cancel(net, "Load"))
    assert crates.take() == [] and keys_of(net) == [kept]


def test_a_bay_passed_back_unchanged_keeps_its_keys_though_room_was_reserved_in_it():
    crates = Crates()
    net = port(crates, passes_back)
    crates.take()
    asyncio.run(NetOperations.fire(net, "Load", wait=True))
    assert crates.take() == [] and keys_of(net) == [{"crates": 1}]


def test_a_bay_a_landed_firing_wrote_into_has_its_keys_worked_out_again():
    def loads(bay: Net) -> PassOn:
        NestedNets.put(bay, "Crates", [7])
        return PassOn(bay)

    crates = Crates()
    net = port(crates, loads)
    crates.take()
    asyncio.run(NetOperations.fire(net, "Load", wait=True))
    assert crates.take() == [2] and keys_of(net) == [{"crates": 2}]


def test_the_runner_tells_a_failed_key_once():
    crates = Crates()

    @petri_net(name="port")
    def factory() -> Net:
        return port(crates)

    wire = Wire(factory)

    async def go() -> None:
        await wire.send("load", {"net": "port"})
        crates.fails = True
        at = where(wire.owner, bay_of(wire.owner._loaded.outer.net))["nested_id"]
        put = await wire.answer("inject", {"place": "Crates", "nested_id": at, "token": 2})
        assert put["error"]["code"] == "key_failed"
        crates.take()
        lines = list((await wire.send("fire")).lines)
        assert [line.get("method") for line in lines if "failed" in line.get("method", "")] == ["failed"]
        assert "result" in lines[-1] and crates.take() == []

    asyncio.run(go())
