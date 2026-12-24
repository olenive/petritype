"""``ThreadLimits.set`` states the thread limit of a tree of nets as a launching
call's ``threads=`` does, and launches nothing (``rules/firing.md`` 15): the same
check of the number in the same words, the same refusals, and the limit in force
in the whole tree until another is stated, whatever is in use.

Transition functions wait at gates the test opens; no test waits by time."""

import asyncio
from typing import Any, Callable

import pytest

from petritype import (
    Arcs,
    HeldByFiringError,
    Net,
    NetOperations,
    Place,
    ReadOnlyError,
    ThreadLimits,
    Transition,
    WaitingForThreadError,
)
from tests.test_a_call_that_states_no_thread_limit_judges_by_the_one_in_force import a_tree
from tests.test_a_firing_s_thread_is_held_until_its_result_has_landed import Gates, double

construct = NetOperations.build


def marking(net: Net) -> dict[str, list]:
    return {place.name: list(place.tokens) for place in net.places if isinstance(place, Place)}


@pytest.mark.parametrize("stated_on", ["the net around", "the net inside"])
@pytest.mark.asyncio
async def test_it_states_the_limit_of_the_whole_tree_and_launches_nothing(stated_on):
    """One thread stated on either net of the tree is in force in both, with nothing
    launched or reserved. ``Hold``, fired by a call that states none, then has the
    one thread, and ``Own`` cannot start in either net while it runs."""
    gates = Gates(1)
    outer, inner = a_tree(gates)
    before = [marking(net) for net in (outer, inner)]
    assert ThreadLimits.set({"the net around": outer, "the net inside": inner}[stated_on], 1) is None
    for net in (outer, inner):
        limit = ThreadLimits.of_net(net)
        assert (limit.limit, limit.in_flight) == (1, {}), "in force in the whole tree, nothing on a thread"
        assert NetOperations.firings_in_flight(net) == () and NetOperations.firings_reserved(net) == ()
    assert [marking(net) for net in (outer, inner)] == before, "no token moved"
    hold = await NetOperations.fire(outer, "Hold")
    assert hold is not None and ThreadLimits.of_net(inner).in_flight == {1: 1}
    for net in (outer, inner):
        with pytest.raises(WaitingForThreadError) as refused:
            await NetOperations.fire(net, "Own")
        assert (refused.value.limit, refused.value.in_use) == (1, 1)
        assert net.place("Jobs").tokens == [5]
    gates.open[1].set()
    await NetOperations.wait(outer, [hold])
    own = await NetOperations.fire(inner, "Own", wait=True)
    assert own is not None and own.outcome is not None and own.outcome.landed
    assert [ThreadLimits.of_net(net).limit for net in (outer, inner)] == [1, 1], "until another is stated"
    ThreadLimits.set(inner, 2)
    assert [ThreadLimits.of_net(net).limit for net in (outer, inner)] == [2, 2]


@pytest.mark.parametrize("stated", [0, -1, 1.5, True, "2", None])
@pytest.mark.asyncio
async def test_a_number_that_is_no_limit_is_refused_in_a_launching_calls_words(stated):
    """Anything but a whole number of 1 or more is refused with the ``ValueError`` a
    launching call's ``threads=`` gives, word for word, and the limit in force
    stays. ``None`` states none in a launching call, and is no limit to state here."""
    gates = Gates(1)
    outer, _inner = a_tree(gates)
    ThreadLimits.set(outer, 3)
    with pytest.raises(ValueError) as refused:
        ThreadLimits.set(outer, stated)
    assert str(refused.value) == (
        f"a run's threads is {stated!r}; it is a whole number, at least 1: how many threads the run's transition "
        f"functions may use at once. Left out, it is the one in force in the tree of nets, 16 where none was ever "
        f"stated"
    )
    if stated is not None:
        with pytest.raises(ValueError) as by_a_call:
            await NetOperations.fire(outer, "Own", threads=stated)
        assert str(refused.value) == str(by_a_call.value)
    assert ThreadLimits.of_net(outer).limit == 3 and outer.place("Jobs").tokens == [5]


@pytest.mark.parametrize("how", ["set", "a launching call"])
@pytest.mark.asyncio
async def test_a_limit_below_the_threads_in_use_is_in_force_and_stops_nothing(how):
    """Two calls of ``Work`` are on threads under a limit of 2. One thread stated then,
    by ``set`` or by a launching call's ``threads=``, is in force though two are in
    use: both go on, and ``Own`` starts only once both have landed."""
    gates = Gates(1, 2)
    net = construct([
        Place("In", int, [1, 2]), Place("Out", int), Place("Jobs", int, [5]), Place("Done", int),
        Transition("Work", gates.function, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")],
                   auto_concurrency=2),
        Transition("Own", double, inputs=[Arcs.take("x", "Jobs")], outputs=[Arcs.output("y", "Done")]),
    ], exposed=True)
    first, second = await NetOperations.step(net, threads=2)
    assert ThreadLimits.of_net(net).in_flight == {1: 2}
    if how == "set":
        ThreadLimits.set(net, 1)
    else:
        with pytest.raises(WaitingForThreadError):
            await NetOperations.fire(net, "Own", threads=1)
    limit = ThreadLimits.of_net(net)
    assert (limit.limit, limit.in_flight) == (1, {1: 2})
    assert len(NetOperations.firings_in_flight(net)) == 2, "nothing is stopped"
    gates.open[1].set()
    await NetOperations.wait(net, [first])
    with pytest.raises(WaitingForThreadError) as refused:
        await NetOperations.fire(net, "Own")
    assert (refused.value.limit, refused.value.in_use) == (1, 1), "the one thread is still in use"
    gates.open[2].set()
    await NetOperations.wait(net, [second])
    own = await NetOperations.fire(net, "Own", wait=True)
    assert own is not None and sorted(net.place("Out").tokens) == [10, 20] and net.place("Done").tokens == [10]


@pytest.mark.asyncio
async def test_it_lands_nothing():
    """``Hold``'s function has returned and its firing has not landed: stating a limit
    leaves it in flight, its thread counted, for the next call that lands."""
    gates = Gates(1)
    outer, _inner = a_tree(gates)
    hold = await NetOperations.fire(outer, "Hold")
    assert hold is not None
    gates.open[1].set()
    await asyncio.wait_for(NetOperations.until_returned(outer), 5)
    ThreadLimits.set(outer, 1)
    assert hold.outcome is None and ThreadLimits.of_net(outer).in_flight == {1: 1} and outer.place("Done").tokens == []
    await NetOperations.wait(outer, [hold])
    assert outer.place("Done").tokens == [10]


def said_of(error: BaseException, act: str) -> str:
    """A refusal's words with its act left out, to compare two refusals of two acts."""
    words = str(error)
    assert act in words, words
    return words.replace(act, "<act>")


@pytest.mark.asyncio
async def test_a_transition_function_is_refused_it_on_its_tree_as_it_is_refused_a_launching_call():
    """``Meddle``'s function asks to state a limit on its own net, by ``set`` and by a
    fire's ``threads=``: each is refused with ``ReadOnlyError`` in the same words but
    for the act, and the limit in force stays."""
    caught: dict[str, BaseException] = {}
    nets: list[Net] = []

    async def meddle(x: int) -> int:
        asks: dict[str, Callable[[], Any]] = {
            "set": lambda: ThreadLimits.set(nets[0], 2),
            "fire": lambda: NetOperations.fire(nets[0], "Own", threads=2).send(None),
        }
        for how, ask in asks.items():
            try:
                ask()
            except ReadOnlyError as error:
                caught[how] = error
        return x

    net = construct([
        Place("In", int, [1]), Place("Out", int), Place("Jobs", int, [5]), Place("Done", int),
        Transition("Meddle", meddle, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")]),
        Transition("Own", double, inputs=[Arcs.take("x", "Jobs")], outputs=[Arcs.output("y", "Done")]),
    ], exposed=True)
    nets.append(net)
    ThreadLimits.set(net, 3)
    meddling = await NetOperations.fire(net, "Meddle", wait=True)
    assert meddling is not None and meddling.outcome is not None and not meddling.outcome.landed
    assert set(caught) == {"set", "fire"}
    assert said_of(caught["set"], "stating the thread limit") == said_of(caught["fire"], "firing 'Own' by name")
    assert ThreadLimits.of_net(net).limit == 3 and net.place("Jobs").tokens == [5]


@pytest.mark.asyncio
async def test_it_is_refused_on_a_net_a_firing_holds_as_a_launching_call_is():
    """``Read`` reads the token that carries the net on ``Shelf``: until it lands, a
    limit stated on that net is refused with ``HeldByFiringError``, by ``set`` as by a
    fire's ``threads=``, in the same words but for the act, and the tree's limit stays."""
    gates = Gates(1)
    carried = construct([
        Place("Jobs", int, [5]), Place("Done", int),
        Transition("Own", double, inputs=[Arcs.take("x", "Jobs")], outputs=[Arcs.output("y", "Done")]),
    ], exposed=True)

    def read(shelf: Net, x: int) -> int:
        return gates.function(x)

    net = construct([
        Place("Shelf", Net, [carried], nested=True), Place("Go", int, [1]), Place("Spent", int),
        Transition("Read", read, inputs=[Arcs.read("shelf", "Shelf"), Arcs.take("x", "Go")],
                   outputs=[Arcs.output("n", "Spent")]),
    ], exposed=True)
    ThreadLimits.set(carried, 3)
    assert ThreadLimits.of_net(net).limit == 3, "stated on the net inside, kept for the tree"
    reading = await NetOperations.fire(net, "Read")
    assert reading is not None
    with pytest.raises(HeldByFiringError) as by_set:
        ThreadLimits.set(carried, 2)
    with pytest.raises(HeldByFiringError) as by_a_call:
        await NetOperations.fire(carried, "Own", threads=2)
    assert said_of(by_set.value, "stating the thread limit") == said_of(by_a_call.value, "firing 'Own' by name")
    assert [ThreadLimits.of_net(each).limit for each in (net, carried)] == [3, 3]
    ThreadLimits.set(net, 2)
    assert ThreadLimits.of_net(carried).limit == 2, "the net around is not held"
    gates.open[1].set()
    await NetOperations.wait(net, [reading])
