"""What a net keeps of the nets one level inside it (``Within``) is what a plain walk
over its places finds, at every moment it can change: a firing reserved, launched, landed,
failed, tried again or cancelled in a net inside; a function abandoned there, its return
told; a token that carries nets put, taken, removed, replaced, moved or put back by a
firing; a net that comes in with an abandoned function of its own; a copy and a pickle; and
a change made on another thread while the net is read.

``agrees`` works each fact out afresh from the places and the firings alone, and compares
it with what the library answers for every net of the tree."""

import asyncio
import copy
import datetime
import pickle
import threading
from typing import Any, Callable, Iterator, Optional

import pytest
from pydantic import BaseModel

from petritype import (
    Arcs, Clock, NestedNets, Net, NetOperations, PathStep, Place, SetTokens, SubnetPlace, Timings, Transition, RunContext, Runner,
)
from petritype.core.net_components import Containment, KeptAnswers, Within, _Tree

NINE = datetime.datetime(2026, 12, 25, 9, 0, tzinfo=datetime.timezone.utc)
MINUTE = datetime.timedelta(minutes=1)


def same(token: Any) -> Any:
    return token


def fails(token: Any) -> Any:
    raise ValueError("no")


def tills(gate: Optional[threading.Event] = None) -> Net:
    """A small net: ``Wait`` is reserved and waits for its launch, ``Slow`` runs until
    ``gate`` opens, ``Again`` fails and is tried again a minute later."""
    def slow(token: int) -> int:
        assert gate is None or gate.wait(60)
        return token

    return NetOperations.build([
        Place("In", int, [1, 2, 3], port=True), Place("Out", int, port=True),
        Transition("Wait", same, inputs=[Arcs.take("token", "In")], outputs=[Arcs.output("same", "Out")],
                   waits_for_launch=True, inline=True),
        Transition("Slow", slow, inputs=[Arcs.take("token", "In")], outputs=[Arcs.output("same", "Out")]),
        Transition("Again", fails, inputs=[Arcs.take("token", "In")], outputs=[Arcs.output("same", "Out")],
                   inline=True, tries=2, wait_between_tries=Timings.after(MINUTE)),
    ], exposed=True)


class Pair(BaseModel):
    """A token that carries two nets."""

    left: Net
    right: Net

    def __petritype_nets__(self) -> dict[str, Net]:
        return {"left": self.left, "right": self.right}


class Hall:
    """A net that holds ``tokens`` in ``Floor``, a net in its subnet place ``Desk``, and in
    ``Rooms`` a net that holds a net of its own; ``Move`` takes the oldest of ``Floor`` to
    ``Yard`` and ``Break`` fails holding it."""

    def __init__(self, tokens: int = 3, gate: Optional[threading.Event] = None) -> None:
        self.gate = gate or threading.Event()
        self.floor = [tills(self.gate) for _ in range(tokens)]
        self.pair = Pair(left=tills(self.gate), right=tills(self.gate))
        self.deep = tills(self.gate)
        self.room = NetOperations.build([
            Place("Shelf", Net, [tills(self.gate), self.deep], nested=True, stepping="passive", port=True),
        ], exposed=True)
        self.desk = tills(self.gate)
        self.net = NetOperations.build([
            Place("Floor", Net, self.floor, nested=True, stepping="passive", port=True),
            SubnetPlace("Desk", self.desk, stepping="passive"),
            Place("Pairs", Pair, [self.pair], nested=True, stepping="passive", port=True),
            Place("Rooms", Net, [self.room], nested=True, stepping="passive", port=True),
            Place("Yard", Net, nested=True, stepping="passive", port=True),
            Transition("Move", same, inputs=[Arcs.take("token", "Floor")], outputs=[Arcs.output("same", "Yard")],
                       inline=True),
            Transition("Carry", lambda token: self.gate.wait(60) and token,
                       inputs=[Arcs.take("token", "Floor")], outputs=[Arcs.output("same", "Yard")]),
            Transition("Break", fails, inputs=[Arcs.take("token", "Floor")], outputs=[Arcs.output("same", "Yard")],
                       inline=True),
        ], exposed=True, clock=Clock.simulated(NINE))

    def agrees(self) -> None:
        agrees(self.net, [*self.floor, self.pair.left, self.pair.right, self.room, self.deep, self.desk])


def walk(net: Net) -> Iterator[tuple[PathStep, Net]]:
    """The nets one level inside ``net``, by its places alone."""
    for place in net.places:
        if isinstance(place, SubnetPlace):
            yield PathStep(place.name), place.subnet
        elif place.nested:
            for token_id, token in zip(place.token_ids, place.tokens, strict=True):
                for name, inner in token.__petritype_nets__().items():
                    yield PathStep(place.name, token_id, name), inner


def plain_tree(net: Net) -> _Tree:
    flights = list(net._live.values())
    parts = [
        any(not flight.reserved for flight in flights), bool(net._abandoned or net._elsewhere),
        any(transition.reads_external_state is not None for transition in net.transitions),
        any(flight.reserved for flight in flights),
        any(transition.timing is not None for transition in net.transitions),
        any(flight.firing_ids.next_try_ms is not None for flight in flights),
    ]
    for _step, inner in walk(net):
        parts = [part or below for part, below in zip(parts, Within._parts(plain_tree(inner)))]
    return _Tree(*parts)


def plain_flights(net: Net, abandoned: bool) -> list[int]:
    found = [net.net_id]
    for _step, inner in walk(net):
        tree = plain_tree(inner)
        if tree.in_flight or tree.reserved or abandoned and tree.abandoned:
            found += plain_flights(inner, abandoned)
    return found


def everything(net: Net, path: tuple[PathStep, ...] = ()) -> Iterator[tuple[tuple[PathStep, ...], Net, Net]]:
    """Every net at rest inside ``net``: the way down, the net and the net around it."""
    for step, inner in walk(net):
        yield (*path, step), inner, net
        yield from everything(inner, (*path, step))


def agrees(net: Net, known: list[Net]) -> None:
    """What the library answers of ``net``'s tree is what the plain walk finds; ``known``
    names nets that may rest there or not."""
    resting = {id(inner): (path, around) for path, inner, around in everything(net)}
    for each in (net, *[inner for _path, inner, _around in everything(net)]):
        assert each._within is None or each._within.known, "what is inside is kept"
        assert KeptAnswers.tree(each) == plain_tree(each)
        for abandoned in (False, True):
            assert [one.net_id for one in KeptAnswers.with_flights(each, abandoned)] == plain_flights(each, abandoned)
    for inner in (*known, *[inner for _path, inner, _around in everything(net)]):
        path, around = resting.get(id(inner), (None, None))
        noted = next(Containment.noted_around(inner), None)  # it may rest in a net that itself rests nowhere
        assert Containment.resting(inner) == (noted is not None and any(each is inner for _step, each in walk(noted)))
        assert NestedNets.find(net, inner.net_id) == (None if path is None else (path, inner))
        if path is not None:
            assert Containment.around(inner) is around
            assert Containment.around_with_step(inner) == (around, path[-1])
            assert NestedNets.resolve(net, path) is inner


WHERE: dict[str, Callable[[Hall], Net]] = {
    "the first of a place": lambda hall: hall.floor[0], "the last of a place": lambda hall: hall.floor[-1],
    "a subnet": lambda hall: hall.desk, "the second net of a token": lambda hall: hall.pair.right,
    "a net two levels down": lambda hall: hall.deep,
}


@pytest.mark.parametrize("where", WHERE)
def test_as_a_firing_inside_is_reserved_launched_lands_and_is_cancelled(where: str):
    async def go() -> None:
        hall = Hall()
        inner = WHERE[where](hall)
        hall.agrees()
        [reserved] = [await NetOperations.fire(inner, "Wait")]
        assert KeptAnswers.tree(hall.net).reserved
        hall.agrees()
        assert reserved is not None
        await NetOperations.launch(inner, "Wait")
        assert not KeptAnswers.tree(hall.net).reserved
        hall.agrees()
        await NetOperations.fire(inner, "Wait")
        await NetOperations.cancel(inner, "Wait")
        assert not KeptAnswers.tree(hall.net).reserved
        hall.agrees()

    asyncio.run(go())


@pytest.mark.parametrize("where", WHERE)
def test_as_a_firing_inside_flies_is_abandoned_and_its_return_is_told(where: str):
    async def go() -> None:
        hall = Hall()
        inner = WHERE[where](hall)
        try:
            await NetOperations.fire(inner, "Slow", wait=False)
            assert KeptAnswers.tree(hall.net).in_flight
            hall.agrees()
            await NetOperations.cancel_in_flight(inner)
            [record] = inner._abandoned
            assert KeptAnswers.tree(hall.net).abandoned and not KeptAnswers.tree(hall.net).in_flight
            hall.agrees()
        finally:
            hall.gate.set()
        assert await asyncio.to_thread(record.returned.wait, 60)
        hall.agrees()  # it has returned on its thread, and no call has told it yet
        assert KeptAnswers.tree(hall.net).abandoned
        await NetOperations.catch_up(hall.net)
        assert not KeptAnswers.tree(hall.net).abandoned
        hall.agrees()

    asyncio.run(go())


@pytest.mark.parametrize("where", WHERE)
def test_as_a_try_inside_fails_and_is_launched_again(where: str):
    async def go() -> None:
        hall = Hall()
        inner = WHERE[where](hall)
        await NetOperations.fire(inner, "Again")
        assert KeptAnswers.tree(hall.net).between
        hall.agrees()
        NetOperations.advance(hall.net, by=MINUTE)
        await NetOperations.catch_up(hall.net)
        assert not KeptAnswers.tree(hall.net).between
        hall.agrees()

    asyncio.run(go())


def test_as_a_firing_takes_a_carrier_lands_it_elsewhere_and_puts_it_back():
    async def go() -> None:
        hall = Hall()
        await NetOperations.fire(hall.net, "Break")
        assert NestedNets.find(hall.net, hall.floor[0].net_id) is not None
        hall.agrees()
        await NetOperations.fire(hall.net, "Move")
        found = NestedNets.find(hall.net, hall.floor[0].net_id)
        assert found is not None and found[0][0].place == "Yard"
        hall.agrees()
        try:
            carry = await NetOperations.fire(hall.net, "Carry", wait=False)
            assert carry is not None and not Containment.resting(hall.floor[1])
            hall.agrees()
        finally:
            hall.gate.set()
        await NetOperations.wait(hall.net, [carry])
        assert Containment.resting(hall.floor[1])
        hall.agrees()

    asyncio.run(go())


def test_as_the_program_puts_takes_removes_and_replaces_a_carrier():
    hall = Hall(tokens=4)
    floor = hall.net.place("Floor")
    first, second, third, fourth = hall.floor
    assert NestedNets.take(hall.net, "Floor") == [first]
    hall.agrees()
    assert NestedNets.remove(hall.net, "Floor", floor.token_ids[1]) is third
    hall.agrees()
    NestedNets.put(hall.net, "Floor", [third, first])
    hall.agrees()
    fresh = tills()
    NestedNets.replace(hall.net, "Floor", floor.token_ids[1], fresh)
    assert Containment.resting(fresh) and not Containment.resting(fourth)
    hall.agrees()
    NestedNets.replace(hall.net, "Floor", floor.token_ids[0], second)  # its own net again
    hall.agrees()
    NestedNets.take(hall.room, "Shelf", 2)
    assert not Containment.resting(hall.deep)
    hall.agrees()


def test_as_a_command_sets_the_tokens_of_a_place():
    hall = Hall()
    context = RunContext(net=hall.net, inbox=asyncio.Queue())
    fresh = tills()
    context.inbox.put_nowait(SetTokens("Floor", [hall.floor[2], fresh]))
    Runner.drain_inbox(context)
    assert list(hall.net.place("Floor").tokens) == [hall.floor[2], fresh]
    assert Containment.resting(fresh) and not Containment.resting(hall.floor[0])
    hall.agrees()


def test_as_a_net_comes_in_with_an_abandoned_function_of_its_own():
    async def go() -> None:
        hall = Hall()
        late = tills(hall.gate)
        try:
            await NetOperations.fire(late, "Slow", wait=False)
            await NetOperations.cancel_in_flight(late)
            [record] = late._abandoned
            NestedNets.put(hall.net, "Floor", [late])
            assert KeptAnswers.tree(hall.net).abandoned
            hall.agrees()
        finally:
            hall.gate.set()
        assert await asyncio.to_thread(record.returned.wait, 60)
        await NetOperations.catch_up(hall.net)
        assert not KeptAnswers.tree(hall.net).abandoned
        hall.agrees()

    asyncio.run(go())


def test_as_a_net_is_copied_and_pickled_and_a_token_duplicated():
    async def go() -> None:
        nets = {"deposit": NetOperations.build([
            Place("Shelf", Net, [NetOperations.build([
                Place("In", int, [1], port=True),
                Transition("Wait", same, inputs=[Arcs.take("token", "In")], waits_for_launch=True, inline=True),
            ], exposed=True) for _ in range(2)], nested=True, stepping="passive", port=True),
        ], exposed=True)}
        original = nets["deposit"]
        [first, second] = original.place("Shelf").tokens
        await NetOperations.fire(second, "Wait")
        for made in (copy.deepcopy(original), pickle.loads(pickle.dumps(original)), NestedNets.duplicate(original)):
            agrees(made, [])
            assert not KeptAnswers.tree(made).reserved, "no copy carries a firing"
            [_, own] = made.place("Shelf").tokens
            await NetOperations.fire(own, "Wait")
            assert KeptAnswers.tree(made).reserved
            agrees(made, [own])
            assert NestedNets.find(made, second.net_id) is None
        agrees(original, [first, second])

    asyncio.run(go())


def test_the_events_of_a_net_inside_are_gathered_once_each_whichever_net_it_is():
    async def go() -> None:
        hall = Hall()
        hall.net.record_events = True
        for where in WHERE:
            inner = WHERE[where](hall)
            NestedNets.put(inner, "In", [7])
            [event] = hall.net.drain_events()
            found = NestedNets.find(hall.net, inner.net_id)
            assert found is not None and (event.path, event.nested_id) == (found[0], inner.net_id), where
            assert hall.net.drain_events() == [], where
        # In walk order, whatever the order they changed in.
        for inner in (hall.deep, hall.desk, hall.floor[2], hall.floor[0]):
            NestedNets.put(inner, "In", [8])
        assert [event.nested_id for event in hall.net.drain_events()] == [
            inner.net_id for inner in (hall.floor[0], hall.floor[2], hall.desk, hall.deep)
        ]

    asyncio.run(go())


def test_a_change_made_on_another_thread_as_the_net_is_read_is_not_missed(monkeypatch: pytest.MonkeyPatch):
    """Another thread changes a net inside, as the library does, the state first and then
    the mark, just after what that net keeps was read and before the net around has noted
    it: the mark waits for the reading to end, so it stands, and the next reading finds
    the change."""
    hall = Hall()
    KeptAnswers.check(hall.net, False)  # the check walks the net in the middle of the other thread's change
    inner = hall.floor[1]
    KeptAnswers.tree(hall.net)
    marking = threading.Event()
    changed, tree = Within.changed, KeptAnswers.tree
    other: list[threading.Thread] = []

    def change() -> None:
        inner._elsewhere = [object()]
        KeptAnswers.changed(inner)

    def marks(net: Net, changing: Net) -> None:
        if threading.current_thread() in other:
            marking.set()
        changed(net, changing)

    def reads(net: Net) -> _Tree:
        found = tree(net)
        if net is inner and not other:
            other.append(threading.Thread(target=change))
            other[0].start()
            assert marking.wait(60)
        return found

    monkeypatch.setattr(Within, "changed", staticmethod(marks))
    monkeypatch.setattr(KeptAnswers, "tree", staticmethod(reads))
    NestedNets.put(inner, "In", [4])  # marks it, for the next reading to read
    assert not KeptAnswers.tree(hall.net).abandoned
    other[0].join(60)
    assert KeptAnswers.tree(hall.net).abandoned
    hall.agrees()


def test_a_token_changed_in_place_so_that_it_carries_its_net_no_longer_is_not_believed():
    """A program changes a token by replacing it; where one was changed in place all the
    same, the net it carried is taken to rest there no longer, as a search says."""
    hall = Hall()
    right = hall.pair.right
    hall.pair.right = tills()
    assert Containment.around(right) is None and not Containment.resting(right)
    assert NestedNets.find(hall.net, right.net_id) is None
