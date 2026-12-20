"""A waiting reset arc holds every net its filter would be handed
(rules/nets-inside-nets.md, rule 21; arcs.md 6 and 11).

``Yard``, passive, holds worker nets: each has jobs at its port ``Todo``, and
``Work`` takes one into ``Done``. ``Sweep`` takes all of ``Yard`` with a filter over
all, ``two_to_do``, which returns the workers with two jobs to do. With a firing of
``Work`` in flight in the first worker, ``Sweep`` waits for it: its filter is handed
no token in use, so it cannot say it would not take it. A step, or a fire with no
transition named, of the net around that finds ``Sweep`` waiting holds still every
worker its filter would be handed, the free ones too, not only those of its binding:
none launches anything new, and a fire, a step, a run and the launch of a
reservation there are refused, but no cancel or write. The firing in flight lands as
usual, and the next such step or fire fires ``Sweep``, which ends the hold.

Every transition function that must be held open waits on a gate the test opens.
"""

import threading
from typing import Optional

import pytest

from petritype import (
    Arcs, CarrierBusyError, Enabling, EnablingDegrees, Filters, Net, NetOperations, Place, RunContext, Runner,
    Transition,
)
from petritype.core.filters import Filter
from petritype.core.firings import Firing
from petritype.core.net_components import Firable, NestedNets, NetHeldError

WAITING = Enabling(enabled=True, waiting_for_free_token=True)
DEPTHS = {"in the carried net": 0, "one level deeper": 1}


def worker(gate: threading.Event, jobs: int = 2) -> Net:
    """``Todo -(Work)-> Done``, both ports, ``Todo`` holding ``jobs`` jobs; ``Work``
    waits for its launch, two firings at once, and its transition function for
    ``gate``."""

    def work(job: int) -> int:
        assert gate.wait(5), "the test never opened the gate"
        return job

    return NetOperations.build([
        Place("Todo", int, list(range(1, jobs + 1)), port=True), Place("Done", int, port=True),
        Transition("Work", work, inputs=[Arcs.take("job", "Todo")], outputs=[Arcs.output("done", "Done")],
                   waits_for_launch=True, auto_concurrency=2),
    ], template="Worker")


def carrying(work: Net, depth: int) -> Net:
    """The net a token at ``Yard`` carries: ``work`` itself, or, ``depth`` levels
    deeper, a net whose token carries the net one level less deep, exposed, so that
    the program may write into the worker."""
    for _ in range(depth):
        work = NetOperations.build(
            [Place("Seats", Net, [work], nested=True, port=True)], template="Middle", exposed=True,
        )
    return work


def carrying_of(net: Net, work: Net) -> Net:
    """The token at ``Yard`` of ``net`` that carries ``work``, at any depth."""
    for token in net.place_named("Yard").tokens:
        inner = token
        while inner is not work and inner.place_named("Seats") is not None:
            [inner] = inner.place_named("Seats").tokens
        if inner is work:
            return token
    raise AssertionError("no token at Yard carries the worker")


def to_do(carried: Net) -> int:
    """How many jobs the worker ``carried`` is, or carries at any depth, has to do."""
    while carried.place_named("Todo") is None:
        [carried] = carried.place_named("Seats").tokens
    return len(carried.place_named("Todo").tokens)


def two_to_do(workers: list[Net]) -> list[Net]:
    return [each for each in workers if to_do(each) == 2]


def at_most_two(workers: list[Net]) -> list[Net]:
    return [each for each in workers if to_do(each) <= 2]


def sweep(yard: list[Net]) -> int:
    return len(yard)


OVER_ALL = Filters.over_all(two_to_do)


def sweep_with_the_bench(benched: Net, yard: list[Net]) -> int:
    return len(yard) + 1


def depot(*carried: Net, filter: Optional[Filter] = OVER_ALL, bench: Optional[Net] = None, more: tuple = ()) -> Net:
    """``Yard -(Sweep)-> Swept``, ``Yard`` passive and holding ``carried``, so that
    only the program drives the workers; ``Sweep`` takes all of ``Yard`` with
    ``filter``. With ``bench``, ``Sweep`` takes the worker at ``Bench``, passive too,
    first. ``more`` places and transitions besides. Exposed, so that the program may
    write into the workers."""
    yard = Arcs.take("yard", "Yard", list_of="all", filter=filter)
    if bench is None:
        transition = Transition("Sweep", sweep, inputs=[yard], outputs=[Arcs.output("n", "Swept")])
    else:
        transition = Transition(
            "Sweep", sweep_with_the_bench, inputs=[Arcs.take("benched", "Bench"), yard],
            outputs=[Arcs.output("n", "Swept")],
        )
        more = (Place("Bench", Net, [bench], nested=True, stepping="passive"), *more)
    return NetOperations.build([
        Place("Yard", Net, list(carried), nested=True, stepping="passive"), Place("Swept", int), transition, *more,
    ], exposed=True)


def held_by(net: Net) -> str:
    return f"transition 'Sweep' of net '#{net.net_id}' is firable and waits"


def standing(net: Net) -> Enabling:
    transition = net.transition_named("Sweep")
    assert transition is not None
    return EnablingDegrees.of(net, transition)


async def busy(work: Net) -> Firing:
    """A firing of ``Work`` launched in ``work``, in flight until its gate opens."""
    await NetOperations.fire(work, "Work")
    return await NetOperations.launch(work, "Work")


async def choose(net: Net, how: str) -> None:
    """A choice of ``net`` that launches nothing: an unnamed ``fire``, or a ``step``."""
    if how == "fire":
        assert await NetOperations.fire(net) is None
    else:
        assert await NetOperations.step(net) == []


async def lands(net: Net, firing: Firing) -> None:
    await NetOperations.wait(net, [firing])
    assert firing.outcome is not None and firing.outcome.landed, firing.outcome


async def assert_held(work: Net, net: Net) -> None:
    """``work`` is held still by ``Sweep`` of ``net``: a fire by name and with none
    named, a step and a run are refused, naming ``Sweep``, and nothing changed."""
    assert Firable.holder(work) == held_by(net)
    todo = list(work.place_named("Todo").tokens)
    for refused in (
        NetOperations.fire(work, "Work"), NetOperations.fire(work), NetOperations.step(work),
        Runner.run(RunContext(net=work)),
    ):
        with pytest.raises(NetHeldError) as held:
            await refused
        assert (held.value.transition, held.value.around) == ("Sweep", f"#{net.net_id}")
        assert str(held.value).endswith(
            f"is refused: the net is held still, since {held_by(net)}; it launches nothing until that "
            f"transition has its turn in its net, is no longer firable or waits only for firings reserved"
        ), str(held.value)
    assert work.place_named("Todo").tokens == todo


def free(work: Net) -> bool:
    """Whether ``work`` is held still by nothing."""
    return Firable.holder(work) is None


# --- the hold, and how it ends ------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("how", ["fire", "step"])
@pytest.mark.parametrize("depth", DEPTHS.values(), ids=DEPTHS.keys())
async def test_a_waiting_sweep_holds_every_worker_its_filter_would_be_handed_until_it_fires(depth, how):
    """The first worker has ``Work`` in flight and one reserved, the second is free:
    both are held, the free one too, which ``Sweep`` would take; a launch of the
    reservation is refused, and a write into either and the cancel of the reservation
    are not. Once ``Work`` has landed, the next choice fires ``Sweep``, whose filter
    takes the second alone, and nothing is held."""
    gates = (threading.Event(), threading.Event())
    first, second = worker(gates[0]), worker(gates[1])
    net = depot(carrying(first, depth), carrying(second, depth))
    flying = await busy(first)
    reserved = await NetOperations.fire(first, "Work")
    assert reserved is not None and reserved.reserved
    assert free(first) and free(second), "nothing is held before a choice of the net around"
    await choose(net, how)
    assert standing(net) == WAITING
    for each in (first, second):
        await assert_held(each, net)
    with pytest.raises(NetHeldError):
        await NetOperations.launch(first, "Work")
    assert reserved.reserved, "the reservation stands"
    for each in (first, second):
        NestedNets.put(each, "Done", [7])
    assert await NetOperations.cancel(first, "Work") is reserved
    gates[0].set()
    await lands(first, flying)
    for each in (first, second):
        await assert_held(each, net)  # until the next choice of the net around
    if how == "fire":
        swept = [await NetOperations.fire(net, wait=True)]
    else:
        swept = await NetOperations.step(net, wait=True)
    assert [(each.transition, each.outcome.landed) for each in swept if each and each.outcome] == [("Sweep", True)]
    assert net.place_named("Swept").tokens == [1] and net.place_named("Yard").tokens == [carrying_of(net, first)]
    assert free(first) and free(second)
    gates[1].set()


@pytest.mark.asyncio
@pytest.mark.parametrize("how", ["fire", "step"])
async def test_the_hold_ends_once_a_choice_finds_sweep_no_longer_firable(how):
    """``Sweep`` is switched off: the hold lasts until the next choice of the net
    around, which ends it, though ``Work`` is still in flight."""
    gates = (threading.Event(), threading.Event())
    first, second = worker(gates[0]), worker(gates[1])
    net = depot(first, second)
    flying = await busy(first)
    await choose(net, how)
    NetOperations.switch_off(net, "Sweep")
    for each in (first, second):
        await assert_held(each, net)
    await choose(net, how)
    assert free(first) and free(second)
    reserved = await NetOperations.fire(second, "Work")
    assert reserved is not None and reserved.reserved, "the free worker fires again"
    gates[0].set()
    await lands(first, flying)
    await NetOperations.cancel(second, "Work")
    gates[1].set()


@pytest.mark.asyncio
async def test_a_fire_of_sweep_by_name_neither_begins_nor_ends_the_hold():
    """Refused while it waits, saying why, it begins no hold; refused again while a
    step's hold lasts, it does not end it; and once ``Work`` has landed it fires, taking the
    second worker, and the first stays held until the next choice, which offers
    ``Sweep`` again and so ends the hold."""
    gates = (threading.Event(), threading.Event())
    first, second = worker(gates[0]), worker(gates[1])
    net = depot(first, second)
    flying = await busy(first)
    with pytest.raises(CarrierBusyError) as refused:
        await NetOperations.fire(net, "Sweep")
    assert str(refused.value) == (
        "firing 'Sweep' by name is refused: transition 'Sweep' waits for a free token: a firing of transition "
        "'Work' is in flight in net 'Worker', which a token its filter would be handed at place 'Yard' carries, "
        "until it lands, and its filter is handed every token the other arcs leave, none in use, so it waits "
        "while one is. Fire it again once that firing has landed."
    )
    assert free(first) and free(second), "it begins no hold"
    await choose(net, "step")
    with pytest.raises(CarrierBusyError):
        await NetOperations.fire(net, "Sweep")
    for each in (first, second):
        await assert_held(each, net)
    gates[0].set()
    await lands(first, flying)
    swept = await NetOperations.fire(net, "Sweep", wait=True)
    assert swept is not None and swept.outcome is not None and swept.outcome.landed
    assert net.place_named("Yard").tokens == [first]
    await assert_held(first, net)
    fired = await NetOperations.step(net, wait=True)
    assert [each.transition for each in fired] == ["Sweep"], "offered, taking nothing"
    assert net.place_named("Swept").tokens == [1, 0] and free(first)
    gates[1].set()


# --- which workers it holds ---------------------------------------------------------------------------


FILTERS = {
    "a filter over all": (Filters.over_all(at_most_two), 3),
    "a filter of one token": (Filters.function(lambda work: to_do(work) <= 2, name="at_most_two"), 2),
    "no filter": (None, 3),
}


@pytest.mark.asyncio
@pytest.mark.parametrize("filter, held", FILTERS.values(), ids=FILTERS.keys())
async def test_a_filter_over_all_holds_every_worker_it_would_be_handed_besides_those_it_takes(
    filter: Optional[Filter], held: int,
):
    """Three workers, with one job left to do beside ``Work`` in flight, two and
    three, and ``Sweep`` taking those with at most two to do. A filter over all holds
    the third too, which it would be handed and refuse; a filter of one token holds
    only those it would take, the first two; and with no filter the reset arc takes,
    so holds, all three, as before."""
    gates = (threading.Event(), threading.Event(), threading.Event())
    workers = [worker(gate, jobs) for gate, jobs in zip(gates, (2, 2, 3))]
    net = depot(*workers, filter=filter)
    flying = await busy(workers[0])
    await choose(net, "step")
    assert standing(net) == WAITING
    for each in workers[:held]:
        await assert_held(each, net)
    for each in workers[held:]:
        assert free(each)
        reserved = await NetOperations.fire(each, "Work")
        assert reserved is not None and reserved.reserved
        await NetOperations.cancel(each, "Work")
    gates[0].set()
    await lands(workers[0], flying)
    for gate in gates[1:]:
        gate.set()


@pytest.mark.asyncio
async def test_while_sweep_waits_for_a_worker_at_another_place_its_filter_over_all_holds_the_yard_too():
    """``Sweep`` takes the worker at ``Bench`` too, which has ``Work`` in flight; the
    yard's workers are free, the second with three jobs, which its filter refuses.
    Waiting for the bench, it holds every worker its filter would be handed, both."""
    gates = (threading.Event(), threading.Event(), threading.Event())
    benched, second, third = worker(gates[0]), worker(gates[1]), worker(gates[2], jobs=3)
    net = depot(second, third, bench=benched)
    flying = await busy(benched)
    await choose(net, "step")
    assert standing(net) == WAITING
    for each in (benched, second, third):
        await assert_held(each, net)
    gates[0].set()
    await lands(benched, flying)
    swept = await NetOperations.step(net, wait=True)
    assert [each.transition for each in swept] == ["Sweep"]
    assert net.place_named("Swept").tokens == [2] and net.place_named("Yard").tokens == [third]
    assert free(third)
    for gate in gates[1:]:
        gate.set()


def inspected(gate: threading.Event) -> Transition:
    """``Inspect`` reads the oldest worker at ``Yard`` and takes a ticket, its
    transition function waiting for ``gate``."""

    def inspect(work: Net, ticket: int) -> int:
        assert gate.wait(5), "the test never opened the gate"
        return ticket

    return Transition("Inspect", inspect, inputs=[Arcs.read("work", "Yard"), Arcs.take("ticket", "Tickets")],
                      outputs=[Arcs.output("seen", "Seen")])


@pytest.mark.asyncio
async def test_the_hold_lasts_while_sweep_waits_for_a_worker_a_launched_firing_reads_that_its_filter_refuses():
    """``Inspect`` reads the first worker, three jobs to do, which ``Sweep``'s filter
    would be handed and refuse; ``Work`` is in flight in the second. Once ``Work``
    has landed, ``Sweep`` still waits, for the worker ``Inspect`` reads, a launched
    firing, so the hold lasts; once ``Inspect`` has landed, ``Sweep`` fires, taking
    the third."""
    gates = (threading.Event(), threading.Event(), threading.Event())
    look = threading.Event()
    first, second, third = worker(gates[0], jobs=3), worker(gates[1]), worker(gates[2])
    net = depot(first, second, third, more=(Place("Tickets", int, [1]), Place("Seen", int), inspected(look)))
    reading = await NetOperations.fire(net, "Inspect")
    assert reading is not None and not reading.reserved
    flying = await busy(second)
    await choose(net, "step")
    for each in (first, second, third):
        assert Firable.holder(each) == held_by(net)
    gates[1].set()
    await lands(second, flying)
    await choose(net, "step")
    assert standing(net) == WAITING
    for each in (first, second, third):
        assert Firable.holder(each) == held_by(net), "Sweep waits for a token a launched firing reads"
    look.set()
    await lands(net, reading)
    swept = await NetOperations.step(net, wait=True)
    assert [each.transition for each in swept] == ["Sweep"]
    assert net.place_named("Swept").tokens == [1] and net.place_named("Yard").tokens == [first, second]
    assert free(first) and free(second)
    for gate in (gates[0], gates[2]):
        gate.set()
