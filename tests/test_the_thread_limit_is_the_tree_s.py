"""The threads in use count every call in a tree, the outermost net and every net
inside it, and a launch anywhere in the tree is judged against that one count
(``rules/firing.md`` 15): by a call on a net inside, a scope's included, a catch-up
and a wait there, and the runner's wake, which catches up each net with a firing in
flight. The thread limit a call states is in force in the whole tree. So no reading in
the tree tells more in use than the limit in force.

Transition functions wait at gates the test opens; that a function has returned is made
certain by ``NetOperations.until_returned`` and by a runner's wake the test holds; time
moves only by ``advance`` and by real time moved by hand. No test waits by time."""

import datetime

import pytest

from petritype import (
    Arcs,
    Clock,
    ManualTime,
    Net,
    NestedNets,
    NetOperations,
    Place,
    SubnetPlace,
    ThreadLimits,
    Transition,
    TryLaunched,
    WaitingForThreadError,
    petri_net,
)
from tests.test_a_firing_s_thread_is_held_until_its_result_has_landed import (
    Gates,
    thread_limits,
    counted,
    double,
)
from tests.test_runner_owner import Harness, result
from firing_helpers import after_its_turn

construct = NetOperations.build
UTC = datetime.timezone.utc
NINE = datetime.datetime(2026, 12, 20, 9, 0, tzinfo=UTC)
WHERE = pytest.mark.parametrize("where", ["subnet", "token", "two levels down"])


def till(gates: Gates) -> Net:
    """``Orders -(Charge)-> Paid``, ``Charge`` on a thread, of two tries, at ``gates``;
    and ``Booked``, on a thread, which waits for its launch, from ``Bookings``."""
    return construct([
        Place("Orders", int, [1]), Place("Paid", int), Place("Bookings", int, [3, 4]),
        Transition("Charge", gates.function, inputs=[Arcs.take("x", "Orders")], outputs=[Arcs.output("y", "Paid")],
                   tries=2),
        Transition("Booked", double, inputs=[Arcs.take("x", "Bookings")], outputs=[Arcs.output("y", "Paid")],
                   waits_for_launch=True, auto_concurrency=2),
    ], exposed=True, record_events=True)


def around(where: str, inner: Net, gates: Gates) -> tuple[Net, list[Net]]:
    """The tree of ``inner``: its outermost net, with ``Own``, on a thread, at ``gates``,
    on a clock that stands still, ``inner`` in a subnet place, in a token, or in a
    subnet place of a net in a token; and the nets from the outermost down to the one
    around ``inner``."""
    own = [
        Place("Jobs", int, [5]), Place("Done", int),
        Transition("Own", gates.function, inputs=[Arcs.take("x", "Jobs")], outputs=[Arcs.output("y", "Done")]),
    ]
    if where == "subnet":
        outer = construct([SubnetPlace("Room", inner), *own], exposed=True, clock=Clock.simulated(NINE))
        return outer, [outer]
    if where == "token":
        outer = construct([Place("Desks", Net, [inner], nested=True), *own], exposed=True, clock=Clock.simulated(NINE))
        return outer, [outer]
    middle = construct([SubnetPlace("Room", inner)], exposed=True)
    outer = construct([Place("Desks", Net, [middle], nested=True), *own], exposed=True, clock=Clock.simulated(NINE))
    return outer, [outer, middle]


def tries_launched(net: Net) -> list[int]:
    return [event.firing for event in net.drain_events() if isinstance(event, TryLaunched)]


@WHERE
@pytest.mark.asyncio
async def test_a_try_due_inside_launches_only_within_the_tree_s_thread_limit(where):
    """With one thread, held by ``Own`` in the outermost net, the next try of ``Charge``
    comes due in a net inside. Every call that launches the tries due there and does
    not wait, a catch-up, an unnamed fire, a step, a launch and a cancel on that net,
    judges the try against the tree's count and leaves it waiting, between tries, the
    count at the one call. A catch-up of a net around, which launches the tries due
    in every net of its tree, leaves it waiting alike. Once
    ``Own`` has returned, a catch-up on the net inside lands it and launches the try on
    the thread it gave back."""
    gates = Gates(1, 5, fails=(1,))
    gates.open[1].set()
    inner = till(gates)
    outer, nets = around(where, inner, gates)
    charge = await NetOperations.fire(inner, "Charge", threads=1)
    assert charge is not None
    await NetOperations.until_returned(outer)
    await NetOperations.catch_up(inner)
    assert charge.between_tries, "its first call raised"
    reservations = [await NetOperations.fire(inner, "Booked", threads=1) for _ in range(2)]
    assert all(each is not None and each.reserved for each in reservations)
    own = await NetOperations.fire(outer, "Own", threads=1)
    assert own is not None and counted(outer) == {1: 1}
    NetOperations.advance(outer, by=datetime.timedelta(seconds=1))
    inner.drain_events()

    def waits() -> None:
        assert charge.between_tries and counted(outer) == {1: 1}, "the try waits for the tree's one thread"
        assert ThreadLimits.in_use(ThreadLimits.of_net(outer)) <= ThreadLimits.of_net(outer).limit

    assert await NetOperations.catch_up(inner) == []
    waits()
    assert await NetOperations.fire(inner, threads=1) is None
    waits()
    assert await NetOperations.step(inner, threads=1) == []
    waits()
    with pytest.raises(WaitingForThreadError) as refused:
        await NetOperations.launch(inner, "Booked", threads=1)
    assert (refused.value.limit, refused.value.in_use) == (1, 1)
    waits()
    cancelled = await NetOperations.cancel(inner, "Booked")
    assert cancelled.outcome is not None and cancelled.outcome.kind == "cancelled"
    waits()
    for each in nets:
        assert await NetOperations.catch_up(each) == [], "nothing of its own has returned"
        waits()
    assert tries_launched(inner) == []

    gates.open[5].set()
    await NetOperations.until_returned(outer)
    assert own.outcome is None and counted(outer) == {1: 1}, "returned, not landed"
    assert await NetOperations.catch_up(inner) == []
    assert own.outcome is not None and own.outcome.landed, "the catch-up inside landed Own"
    assert tries_launched(inner) == [charge.id] and counted(outer) == {1: 1}, "the try takes the thread Own gave back"
    [outcome] = await NetOperations.wait(inner, [charge])
    assert outcome is not None and outcome.landed and inner.place("Paid").tokens == [10]
    booked = await NetOperations.launch(inner, "Booked", threads=1, wait=True)
    assert booked.outcome is not None and booked.outcome.landed


@pytest.mark.asyncio
async def test_a_scope_s_call_counts_every_call_in_the_tree_and_its_limit_is_the_tree_s():
    """A program that holds only the subnet, in a scope, launches there within the
    tree's thread limit: with one thread held by ``Own`` around it, a fire of ``Work`` is
    refused for want of a thread, a step and an unnamed fire launch nothing, and the
    subnet's threads in use read the tree's one count. A fire that states two threads
    launches, and two is the limit in force in the whole tree, as every reading says."""
    gates = Gates(1, 5)
    inner = construct([
        Place("In", int, [1]), Place("Out", int),
        Transition("Work", gates.function, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")]),
    ], exposed=True)
    outer = construct([
        SubnetPlace("Room", inner), Place("Jobs", int, [5]), Place("Done", int),
        Transition("Own", gates.function, inputs=[Arcs.take("x", "Jobs")], outputs=[Arcs.output("y", "Done")]),
    ], exposed=True)
    own = await NetOperations.fire(outer, "Own", threads=1)
    assert own is not None
    with NestedNets.subnet_scope(outer, "Room") as level:
        with pytest.raises(WaitingForThreadError) as refused:
            await NetOperations.fire(level, "Work", threads=1)
        assert (refused.value.limit, refused.value.in_use) == (1, 1)
        assert await NetOperations.step(level, threads=1) == []
        assert await NetOperations.fire(level, threads=1) is None
        thread_limit = ThreadLimits.of_net(level)
        assert (thread_limit.limit, thread_limit.in_flight) == (1, {1: 1}), "one count, the tree's"
        assert ThreadLimits.waiting(level, thread_limit) == ["Work"]
        assert level.place("In").tokens == [1], "nothing launched"
        work = await NetOperations.fire(level, "Work", threads=2)
        assert work is not None
    for net in (outer, inner):
        thread_limit = ThreadLimits.of_net(net)
        assert (thread_limit.limit, thread_limit.in_flight) == (2, {1: 2}), "the limit it stated is in force in the tree"
    gates.open[1].set()
    gates.open[5].set()
    await NetOperations.wait(inner, [work])
    await NetOperations.wait(outer, [own])
    assert counted(outer) == {}


# --- the runner -----------------------------------------------------------------------------------


def busy_tills(source: ManualTime, gates: Gates):
    """The loaded net: ``Work``, on a thread, at ``gates``, and in a token at ``Tills`` a
    net whose ``Charge``, on a thread, of two tries, raises on its first call; on a
    clock that reads real time moved by hand."""

    @petri_net(name="busy-tills")
    def busy() -> Net:
        inner = construct([
            Place("Orders", int, [1]), Place("Paid", int),
            Transition("Charge", gates.function, inputs=[Arcs.take("x", "Orders")],
                       outputs=[Arcs.output("y", "Paid")], tries=2),
        ])
        return after_its_turn(construct([
            Place("Tills", Net, [inner], nested=True), Place("WorkIn", int, [5]), Place("Out", int),
            Transition("Work", gates.function, inputs=[Arcs.take("x", "WorkIn")], outputs=[Arcs.output("y", "Out")]),
        ]))

    return busy


def nested_methods(lines: list[dict]) -> list[str]:
    return [line["params"]["event"]["method"] for line in lines if line.get("method") == "nested"]


@pytest.mark.asyncio
async def test_a_try_inside_waits_at_the_runner_s_wake_for_a_thread_of_the_tree():
    """Loaded with one thread, ``Work`` holds it when the next try of ``Charge`` comes
    due in the net at ``Tills``: the wake at that instant leaves the try waiting, and
    the state tells the one call in use. The wake that lands ``Work`` launches the try,
    and nothing told is above the one thread."""
    source = ManualTime(NINE)
    gates = Gates(1, 5, fails=(1,))
    gates.open[1].set()
    h = Harness(busy_tills(source, gates), real_time=source)
    told = await h.loaded("busy-tills", threads=1)
    told += await h.send("fire", {}, land=False)
    assert nested_methods(told)[0] == "launched", "Charge launched inside"
    landing = await h.pending.pop(0).coroutine  # its first call has raised
    lines = await h._follow(await h.owner.completed(landing), False)
    assert "try_failed" in nested_methods(lines)
    told += lines
    timer = h.pending.pop(0)  # woken at the next try
    lines = await h.send("fire", {"transition": "Work"}, land=False)
    assert [line.get("method") for line in lines].count("launched") == 1
    told += lines
    assert not h.pending, "one wake does for every firing"

    source.move_on(datetime.timedelta(seconds=1))
    lines = await h._follow(await h.owner.completed(await timer.coroutine), False)
    assert "try_launched" not in nested_methods(lines), "the try waits for the tree's one thread"
    told += lines
    state = await h.send("get_state", {}, land=False)
    assert result(state)["threads"] == {"limit": 1, "in_use": [[1, 1]]}
    told += state

    gates.open[5].set()
    lines = await h._follow(await h.owner.completed(await h.pending.pop(0).coroutine), False)
    methods = [line.get("method") for line in lines]
    assert "landed" in methods and "try_launched" in nested_methods(lines), "the wake that lands Work launches it"
    assert methods.index("landed") < next(
        at for at, line in enumerate(lines) if line.get("method") == "nested"
        and line["params"]["event"]["method"] == "try_launched"
    )
    told += lines
    lines = await h._follow(await h.owner.completed(await h.pending.pop(0).coroutine), True)
    assert "landed" in nested_methods(lines), "its second call charged"
    told += lines
    told_limits = thread_limits(told)
    assert told_limits and all(
        sum(count / per_thread for per_thread, count in each["in_use"]) <= each["limit"] for each in told_limits
    ), told_limits


def two_desks(gates: Gates):
    """The loaded net: ``Slow``, on a thread, at ``gates``, and ``Again``, on a thread,
    of two tries, whose first call raises; and in a token at ``Desks`` a net whose
    ``Work``, on a thread, waits at ``gates``."""

    @petri_net(name="two-desks")
    def desks() -> Net:
        inner = construct([
            Place("In", int, [8]), Place("Out", int),
            Transition("Work", gates.function, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")]),
        ])
        return construct([
            Place("Desks", Net, [inner], nested=True), Place("Jobs", int, [7]), Place("Retry", int, [2]),
            Place("Done", int),
            Transition("Slow", gates.function, inputs=[Arcs.take("x", "Jobs")], outputs=[Arcs.output("y", "Done")]),
            Transition("Again", gates.function, inputs=[Arcs.take("x", "Retry")], outputs=[Arcs.output("y", "Done")],
                       tries=2),
        ])

    return desks


@pytest.mark.asyncio
async def test_the_runner_s_wake_lands_in_every_net_before_it_launches_a_try_due():
    """Loaded with two threads, held by ``Slow`` and by ``Work`` in the net at ``Desks``,
    the next try of ``Again`` waits, due. The wake at ``Work``'s return lands it and then
    launches the try on the thread it gave back, though ``Slow``, whose net the wake
    looks at first, still runs."""
    source = ManualTime(NINE)
    gates = Gates(2, 7, 8, fails=(2,))
    gates.open[2].set()
    h = Harness(two_desks(gates), real_time=source)
    told = await h.loaded("two-desks", threads=2)
    told += await h.send("fire", {"transition": "Again"}, land=False)
    lines = await h._follow(await h.owner.completed(await h.pending.pop(0).coroutine), False)
    assert "try_failed" in [line.get("method") for line in lines], "its first call raised"
    gates.open[2].clear()
    told += lines
    timer = h.pending.pop(0)
    told += await h.send("fire", {"transition": "Slow"}, land=False)
    told += await h.send("fire", {}, land=False)
    assert nested_methods(told)[0] == "launched", "Work launched inside"
    source.move_on(datetime.timedelta(seconds=1))
    lines = await h._follow(await h.owner.completed(await timer.coroutine), False)
    assert "try_launched" not in [line.get("method") for line in lines], "both threads in use"
    told += lines

    gates.open[8].set()
    lines = await h._follow(await h.owner.completed(await h.pending.pop(0).coroutine), False)
    assert "landed" in nested_methods(lines), "Work landed"
    assert "try_launched" in [line.get("method") for line in lines], "the try takes the thread Work gave back"
    told += lines
    state = await h.send("get_state", {}, land=False)
    assert result(state)["threads"] == {"limit": 2, "in_use": [[1, 2]]}, "Slow and the try"
    told += state
    gates.open[2].set()
    gates.open[7].set()
    while h.pending:
        told += await h._follow(await h.owner.completed(await h.pending.pop(0).coroutine), False)
    assert result(await h.send("get_state", {}, land=False))["threads"]["in_use"] == []
    told_limits = thread_limits(told)
    assert told_limits and all(
        sum(count / per_thread for per_thread, count in each["in_use"]) <= each["limit"] for each in told_limits
    ), told_limits
