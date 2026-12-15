"""A token is checked against its place's type once, where it enters the net, and
a place's list is read-only to a program, so nothing sweeps the marking again: a
firing, a step and a run look at no token of a place none of its transitions
reaches, however many it holds. Counted, not timed."""

import asyncio
from dataclasses import dataclass

import pytest

from petritype.core.net_components import Arcs, Net, NetOperations, Place, Transition
from petritype.core.type_comparisons import CompareTypes
from petritype.runtime import ExecutionMode, RunContext, Runner

MANY = 100_000


@dataclass(frozen=True)
class Crate:
    number: int


class Counted(list):
    """A place's list that counts each time it is listed or a token of it is read."""

    reads = 0

    def __iter__(self):
        Counted.reads += 1
        return super().__iter__()

    def __getitem__(self, index):
        Counted.reads += 1
        return super().__getitem__(index)


def increment(x: int) -> int:
    return x + 1


def warehouse() -> Net:
    """``In`` -(Inc)-> ``Out``, beside a ``Store`` of many crates no transition reaches."""
    return NetOperations.build([
        Place("In", int, [1, 2]),
        Place("Out", int),
        Place("Store", Crate, [Crate(number) for number in range(MANY)]),
        Transition("Inc", increment, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("out", "Out")]),
    ])


def fire(net: Net) -> None:
    asyncio.run(NetOperations.fire(net, wait=True))


def step(net: Net) -> None:
    asyncio.run(NetOperations.step(net, wait=True))


def run(mode: ExecutionMode):
    def go(net: Net) -> None:
        asyncio.run(Runner.run(RunContext(net=net, mode=mode)))
    return go


LAUNCHES = {
    "fire": fire, "step": step,
    "sequential run": run(ExecutionMode.SEQUENTIAL), "concurrent run": run(ExecutionMode.CONCURRENT),
}


@pytest.mark.parametrize("launch", LAUNCHES.values(), ids=LAUNCHES.keys())
def test_a_launch_compares_no_resting_token_with_its_place_type(launch, monkeypatch):
    net = warehouse()
    compared: list = []
    between = CompareTypes.between_value_and_type

    def counting(value, place_type):
        compared.append(value)
        return between(value, place_type)

    monkeypatch.setattr(CompareTypes, "between_value_and_type", staticmethod(counting))
    launch(net)
    assert net.place_named("Out").tokens[0] == 2
    assert not any(isinstance(value, Crate) for value in compared), "no crate is checked"
    assert set(compared) <= {2, 3}, "only the tokens that land are checked"


@pytest.mark.parametrize("launch", LAUNCHES.values(), ids=LAUNCHES.keys())
def test_a_launch_reads_no_token_of_a_place_it_does_not_reach(launch):
    net = warehouse()
    # The place's own list, which the engine reads, swapped for one that counts: a
    # place's tokens are read-only to a program, so this goes past them.
    net.place_named("Store").tokens._list = Counted(net.place_named("Store").tokens._list)
    Counted.reads = 0
    launch(net)
    assert net.place_named("Out").tokens[0] == 2
    assert Counted.reads == 0 and len(net.place_named("Store").tokens) == MANY
