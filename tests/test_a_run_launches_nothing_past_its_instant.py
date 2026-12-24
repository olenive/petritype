"""A run given an instant launches nothing once that instant has passed, and names what was
due by then and did not launch, in every mode and in a started net alike (rules/time.md
21, PROTOCOL.md §6.3). ``Mix`` is in flight from nine until 15 seconds past; the instant
is 10; ``Bake`` has been due since 5. The round that begins as the clock comes to the
instant is the run's last and launches what it can of what was due by then, however late
it begins; where a firing held the run past it there is no such round. No test sleeps or polls: the clock reads a source moved by hand,
and functions on threads wait at gates."""

import asyncio
from typing import Any, Optional

import pytest

from petritype import (
    Arcs, ClockWaiting, ExecutionMode, ExternalState, Guards, Launched, ManualTime, Net, NetOperations, Place,
    RunContext, Runner, RunSummary, SubnetPlace, Timings, Transition, TryLaunched, petri_net,
)
from petritype.core.events import Nested
from tests.test_a_run_names_what_a_firing_in_flight_at_its_instant_left_due import Sky, built, mix, named, timed
from tests.test_a_run_that_ends_at_its_instant_names_what_it_left_due import Held
from tests.test_a_run_until_an_instant_ends_alike_on_either_clock import (
    MODES, MOVING, NINE, SECOND, Declined, Listened, tokens,
)
from tests.test_runner_owner import Harness, methods
from tests.test_the_wire_tells_the_clock import at
from tests.test_the_wire_tells_what_a_net_waits_for import stopped

SEQUENTIAL, CONCURRENT = MODES
UNTIL = NINE + 10 * SECOND


def charge_nodes(wait: int, *, inline: bool = False, calls: Optional[list[int]] = None) -> list[Any]:
    """``Charge``, whose first try declines and whose next is due ``wait`` seconds on."""
    calls = [] if calls is None else calls

    def charge(order: int) -> int:
        calls.append(order)
        if len(calls) == 1:
            raise Declined("declined")
        return order

    return [
        Place("Orders", int, [7]), Place("Paid", int),
        Transition("Charge", charge, inputs=[Arcs.take("order", "Orders")], outputs=[Arcs.output("paid", "Paid")],
                   inline=inline, tries=2, wait_between_tries=Timings.after(wait * SECOND)),
    ]


async def declined(net: Net) -> None:
    """``Charge`` fired by the program, left between its tries."""
    firing = await NetOperations.fire(net, "Charge", threads=2)
    assert firing is not None
    if not firing.between_tries:
        await NetOperations.until_returned(net)
        await NetOperations.catch_up(net)
    assert firing.between_tries


def launches(net: Net) -> list[Any]:
    """The transition of each launch and each later try from now on, as it is told."""
    told: list[Any] = []

    def heard(event: Any, _path: Any, _net: Any) -> None:
        inner = event.event if isinstance(event, Nested) else event
        if isinstance(inner, (Launched, TryLaunched)):
            told.append(inner.transition)

    NetOperations.observe(net, heard)
    return told


async def past(
    net: Net, held: Held, source: Listened, mode: ExecutionMode, *, sky: Optional[Sky] = None, threads: int = 1,
    limit: Optional[int] = None,
) -> RunSummary:
    """A run until 10 seconds past nine whose own ``Mix`` returns at 15: the clock goes
    there at once, or, given a ``sky`` the net looks at, stops at the instant until the
    run has made a round there."""
    run = asyncio.ensure_future(Runner.run(
        RunContext(net, mode=mode, threads=threads), until=UNTIL, stop_after_n_firings=limit,
    ))
    try:
        assert await asyncio.to_thread(held.begun.wait, 5)
        await asyncio.wait_for(source.until_heard(), 5)
        if sky is not None:
            source.move_on(10 * SECOND)
            await sky.round_at(10)
            source.move_on(5 * SECOND)
        else:
            source.move_on(15 * SECOND)
        assert not run.done(), "a run lands what is in flight"
    finally:
        held.gate.set()
    return await asyncio.wait_for(run, 5)


# --- the library's run ------------------------------------------------------------------------------------


@pytest.mark.parametrize("mode, looks, inside", [
    (SEQUENTIAL, False, False), (SEQUENTIAL, False, True), (CONCURRENT, False, False), (CONCURRENT, False, True),
    (CONCURRENT, True, False),  # it waits for a firing inside within its round, and looks at no instant meanwhile
], ids=["sequential", "sequential, a subnet", "concurrent", "concurrent, a subnet", "concurrent, looking at the instant"])
def test_a_run_whose_own_firing_passes_its_instant_names_what_was_due_and_launches_nothing(
    mode: ExecutionMode, looks: bool, inside: bool,
):
    """``Bake`` and ``Cake`` wait for the one thread: the run names ``Bake``, due first,
    where it launched it, late, and named nothing for ``Cake``."""
    source, held = Listened(NINE), Held()
    nodes = [*mix(held), *timed("Bake", 5), *timed("Cake", 6)]

    async def go() -> tuple[list[Any], RunSummary]:
        sky = Sky()
        net = built(source, *(
            [SubnetPlace("Shop", NetOperations.build(nodes, exposed=True))] if inside else nodes
        ), *(sky.nodes(lambda: NetOperations.now(net)) if looks else []))
        return launches(net), await past(net, held, source, mode, sky=sky if looks else None)

    told, summary = asyncio.run(go())
    assert told == ["Mix"] and summary.counts.landed == 1
    assert summary.quiesced is False and named(summary.waiting, "Bake", 5)


@pytest.mark.parametrize("mode", MODES)
def test_a_run_past_its_instant_names_what_was_due_though_its_firing_limit_is_spent(mode: ExecutionMode):
    source, held = Listened(NINE), Held()
    net = built(source, *mix(held), *timed("Bake", 5))
    summary = asyncio.run(past(net, held, source, mode, limit=1))
    assert (summary.counts.launched, summary.quiesced) == (1, False) and named(summary.waiting, "Bake", 5)


@pytest.mark.parametrize("due, mode, threads, looks", [
    *((due, mode, threads, False) for due in (5, 12)
      for mode, threads in ((SEQUENTIAL, 1), (SEQUENTIAL, 2), (CONCURRENT, 1))),
    (12, CONCURRENT, 2, True),
])
def test_a_due_try_does_not_launch_past_the_instant_and_is_named_where_it_was_due_by_then(
    mode: ExecutionMode, threads: int, due: int, looks: bool,
):
    """A concurrent run looks at its instant with ``Mix`` in flight, so that the try due at
    12, a thread free for it, does not launch."""
    source, held = Listened(NINE), Held()

    async def go() -> tuple[list[Any], RunSummary]:
        sky = Sky()
        net = built(source, *mix(held), *charge_nodes(due), *(sky.nodes(lambda: NetOperations.now(net)) if looks else []))
        await declined(net)
        told = launches(net)
        summary = await past(net, held, source, mode, threads=threads, sky=sky if looks else None)
        assert NetOperations.in_flight_summary(net).between_tries == 1
        return told, summary

    told, summary = asyncio.run(go())
    assert told == ["Mix"]
    if due == 5:
        assert summary.quiesced is False and named(summary.waiting, "Charge", 5) and summary.waiting.what == "try"
    else:
        assert (summary.quiesced, summary.waiting) == (False, None)


def passing(source: ManualTime, seconds: int = 15) -> Any:
    """An inline function that takes until ``seconds`` past nine."""
    def work(job: int) -> int:
        if NINE + seconds * SECOND > source.time_of_day():
            source.move_on(NINE + seconds * SECOND - source.time_of_day())
        return job

    return work


@pytest.mark.parametrize("due", ["a timed transition", "a try", "one past the instant", "nothing"])
@pytest.mark.parametrize("lands", [15, 8])
@pytest.mark.parametrize("mode", MODES)
def test_a_run_whose_limit_is_spent_before_its_instant_names_what_came_due_as_it_landed_what_was_in_flight(
    mode: ExecutionMode, lands: int, due: str,
):
    """The one launch the run may make is ``Tick``'s, at nine; it lands ``Mix``, which the
    program launched in the net of a passive place, before the instant or after it."""
    source, held = Listened(NINE), Held()
    lot = NetOperations.build(mix(held), exposed=True)
    what = {"a timed transition": timed("Bake", 5), "a try": charge_nodes(5),
            "one past the instant": timed("Late", 12), "nothing": []}[due]
    net = built(source, Place("Lot", Net, [lot], nested=True, stepping="passive"), *timed("Tick", None, inline=True), *what)

    async def go() -> RunSummary:
        if due == "a try":
            await declined(net)
        mixing = await NetOperations.fire(lot, "Mix", threads=1)
        source._heard.clear()
        run = asyncio.ensure_future(Runner.run(
            RunContext(net, mode=mode, threads=1), until=UNTIL, stop_after_n_firings=1,
        ))
        try:
            await asyncio.wait_for(source.until_heard(), 5)
            source.move_on(lands * SECOND)
            assert not run.done(), "a run lands what is in flight"
        finally:
            held.gate.set()
        summary = await asyncio.wait_for(run, 5)
        assert mixing.outcome is not None and mixing.outcome.landed
        return summary

    summary = asyncio.run(go())
    assert summary.counts.launched == 1 and summary.quiesced is False and tokens(net, "Out Tick") == [1]
    if lands == 8 or due not in ("a timed transition", "a try"):
        assert summary.waiting is None
    else:
        assert named(summary.waiting, "Bake" if due == "a timed transition" else "Charge", 5)


@pytest.mark.parametrize("inside", [False, True], ids=["its own net", "a subnet"])
@pytest.mark.parametrize("mode", MODES)
def test_an_inline_firing_that_passes_the_instant_is_the_last_of_its_round(mode: ExecutionMode, inside: bool):
    """``Note``, offered in the step ``Mix`` launches in, does not follow it; ``Bake`` is
    named."""
    source = Listened(NINE)
    nodes = [
        Place("Jobs", int, [1]), Place("Done", int),
        Transition("Mix", passing(source), inputs=[Arcs.take("job", "Jobs")], outputs=[Arcs.output("done", "Done")],
                   inline=True, real_time_limit=600),
        *timed("Note", None, inline=True), *timed("Bake", 5, inline=True),
    ]
    net = built(source, *([SubnetPlace("Shop", NetOperations.build(nodes, exposed=True))] if inside else nodes))
    told = launches(net)
    summary = asyncio.run(Runner.run(RunContext(net, mode=mode), until=UNTIL))
    assert told == ["Mix"] and summary.quiesced is False and named(summary.waiting, "Bake", 5)


@pytest.mark.parametrize("inside", [False, True], ids=["its own net", "a subnet"])
@pytest.mark.parametrize("mode", MODES)
def test_an_inline_firing_that_fails_past_the_instant_is_not_tried_again_by_the_run(mode: ExecutionMode, inside: bool):
    """Its next try is due at once, past the instant: it neither launches nor is named."""
    source = Listened(NINE)

    def mix_once(job: int) -> int:
        passing(source)(job)
        raise Declined("declined")

    nodes = [
        Place("Jobs", int, [1]),
        Transition("Mix", mix_once, inputs=[Arcs.take("job", "Jobs")], inline=True, real_time_limit=600, tries=2,
                   wait_between_tries=Timings.after(0 * SECOND)),
    ]
    net = built(source, *([SubnetPlace("Shop", NetOperations.build(nodes, exposed=True))] if inside else nodes))
    told = launches(net)
    summary = asyncio.run(Runner.run(RunContext(net, mode=mode), until=UNTIL))
    assert told == ["Mix"] and (summary.quiesced, summary.waiting) == (False, None)
    assert NetOperations.in_flight_summary(net).between_tries == 1


@pytest.mark.parametrize("mode", MODES)
def test_an_inline_try_that_passes_the_instant_is_the_last_thing_the_run_launches(mode: ExecutionMode):
    """``Charge``'s second try, due at 5, takes until 15: ``Later``'s, due at 6, and
    ``Bake``, due at 5, wait for the next run."""
    source = Listened(NINE)
    calls: list[str] = []

    def trying(name: str) -> Any:
        def work(x: int) -> None:
            calls.append(name)
            if calls.count(name) == 1:
                raise Declined("declined")
            passing(source)(x)
        return work

    def tried(name: str, wait: int) -> list[Any]:
        return [Place(f"{name} in", int, [1]), Transition(
            name, trying(name), inputs=[Arcs.take("x", f"{name} in")], inline=True, real_time_limit=600, tries=2,
            wait_between_tries=Timings.after(wait * SECOND),
        )]

    net = built(source, *tried("Charge", 5), *tried("Later", 6), *timed("Bake", 7, inline=True))

    async def go() -> RunSummary:
        for name in ("Charge", "Later"):
            firing = await NetOperations.fire(net, name)
            assert firing is not None and firing.between_tries
        run = asyncio.ensure_future(Runner.run(RunContext(net, mode=mode), until=UNTIL))
        await asyncio.wait_for(source.until_heard(), 5)
        source.move_on(8 * SECOND)
        return await asyncio.wait_for(run, 5)

    summary = asyncio.run(go())
    assert calls == ["Charge", "Later", "Charge"] and tokens(net, "Out Bake") == []
    assert summary.quiesced is False and named(summary.waiting, "Later", 6)


@pytest.mark.parametrize("mode", MODES)
def test_a_run_that_sleeps_past_its_instant_still_takes_its_last_round(mode: ExecutionMode):
    """Nothing was in flight as the clock went from nine to 15 seconds past: the round
    the run wakes for is its last, and launches ``Bake``, due at 5."""
    source = Listened(NINE)
    net = built(source, *timed("Bake", 5))

    async def go() -> RunSummary:
        run = asyncio.ensure_future(Runner.run(RunContext(net, mode=mode), until=UNTIL))
        await asyncio.wait_for(source.until_heard(), 5)
        source.move_on(15 * SECOND)
        return await asyncio.wait_for(run, 5)

    summary = asyncio.run(go())
    assert tokens(net, "Out Bake") == [1] and (summary.quiesced, summary.waiting) == (True, None)


async def slept_past(net: Net, source: Listened, mode: ExecutionMode, seconds: int = 15) -> RunSummary:
    """A run until 10 seconds past nine that sleeps, nothing in flight, as the clock goes
    straight to ``seconds``: its last round begins then."""
    run = asyncio.ensure_future(Runner.run(RunContext(net, mode=mode), until=UNTIL))
    await asyncio.wait_for(source.until_heard(), 5)
    source.move_on(seconds * SECOND)
    return await asyncio.wait_for(run, 5)


@pytest.mark.parametrize("where", ["its own net", "a subnet", "a subnet, outer first"])
@pytest.mark.parametrize("inline", [False, True], ids=["on a thread", "inline"])
@pytest.mark.parametrize("due, launched, names", [
    ({"Bake": 12}, [], None),  # nothing was due by the instant
    ({"Bake": 5, "Cake": 12}, ["Bake"], None),
    ({"Cake": 11, "Bake": 10}, ["Bake"], None),
], ids=["after it alone", "one before it", "one at it"])
@pytest.mark.parametrize("mode", MODES)
def test_a_late_last_round_launches_only_what_was_due_by_the_instant(
    mode: ExecutionMode, due: dict[str, int], launched: list[str], names: Any, inline: bool, where: str,
):
    """The clock went from nine to 15: what came due at 11 or 12 waits for the next run,
    and is not named."""
    source = Listened(NINE)
    nodes = [node for name, seconds in due.items() for node in timed(name, seconds, inline=inline)]
    net = built(source, *(nodes if where == "its own net" else [
        SubnetPlace("Shop", NetOperations.build(nodes, exposed=True),
                    stepping="outer_first" if where.endswith("first") else "inner_first"),
    ]))
    told = launches(net)
    summary = asyncio.run(slept_past(net, source, mode))
    assert told == launched and (summary.quiesced, summary.waiting) == (False, names)


@pytest.mark.parametrize("mode", MODES)
def test_what_came_due_after_the_instant_holds_back_nothing_of_a_lower_priority(mode: ExecutionMode):
    """``Cake``, of priority 5, was not due by the instant: ``Bake`` fires, as it would
    have in a round there."""
    source = Listened(NINE)
    net = built(source, *timed("Bake", 5, inline=True), *timed("Cake", 12, inline=True, priority=5))
    told = launches(net)
    asyncio.run(slept_past(net, source, mode))
    assert told == ["Bake"]


def test_a_later_step_of_a_late_last_round_launches_nothing_due_after_the_instant():
    """A concurrent run's round goes by steps: ``Tick``, due at 5, fires in the first and
    takes what held ``Bake`` back, due at once then, as the clock reads 15."""
    source = Listened(NINE)
    net = built(
        source, Place("Shut", int, [1]), Place("Tray", int, [1]), Place("Baked", int),
        Transition("Tick", lambda shut: None, inputs=[Arcs.take("shut", "Shut")], inline=True,
                   timing=Timings.after(5 * SECOND)),
        Transition("Bake", lambda x: x, inputs=[Arcs.take("x", "Tray"), Arcs.inhibit("shut", "Shut")],
                   outputs=[Arcs.output("y", "Baked")], inline=True, timing=Timings.after(0 * SECOND)),
    )
    told = launches(net)
    summary = asyncio.run(slept_past(net, source, CONCURRENT))
    assert told == ["Tick"] and (summary.quiesced, summary.waiting) == (False, None)


@pytest.mark.parametrize("due", [5, 10, 12])
@pytest.mark.parametrize("mode", MODES)
def test_a_late_last_round_launches_a_try_only_where_it_was_due_by_the_instant(mode: ExecutionMode, due: int):
    source, calls = Listened(NINE), []

    async def go() -> tuple[list[Any], RunSummary]:
        net = built(source, *charge_nodes(due, inline=True, calls=calls))
        await declined(net)
        source._heard.clear()
        told = launches(net)
        summary = await slept_past(net, source, mode)
        return told, summary

    told, summary = asyncio.run(go())
    assert told == (["Charge"] if due <= 10 else [])
    assert (summary.quiesced, summary.waiting) == (due <= 10, None)


@pytest.mark.parametrize("mode", MODES)
def test_a_try_of_a_late_last_round_that_fails_is_not_tried_again_in_it(mode: ExecutionMode):
    """Its next try is due at once, as the clock reads 15: after the instant."""
    source, calls = Listened(NINE), []

    def charge(order: int) -> None:
        calls.append(order)
        raise Declined("declined")

    async def go() -> RunSummary:
        net = built(source, Place("Orders", int, [7]), Transition(
            "Charge", charge, inputs=[Arcs.take("order", "Orders")], inline=True, tries=4,
            wait_between_tries=Timings.wait_function(lambda start, n: start + (5 if n == 1 else 0) * SECOND, name="pause"),
        ))
        firing = await NetOperations.fire(net, "Charge")
        assert firing is not None and firing.between_tries
        source._heard.clear()
        return await slept_past(net, source, mode)

    summary = asyncio.run(go())
    assert len(calls) == 2 and (summary.quiesced, summary.waiting) == (False, None)


def test_a_recheck_that_passed_meanwhile_does_not_stand_in_for_what_was_due():
    """``Look`` in the subnet was to be asked again at 4, before ``Bake`` came due: a
    recheck launches nothing, and the run names ``Bake``."""
    def cloudy(x: int) -> bool:
        return False

    source, held = Listened(NINE), Held()
    inner = NetOperations.build(timed("Look", None, inline=True, guard=Guards.function(cloudy),
                                      reads_external_state=ExternalState(what="the sky", recheck_every=4 * SECOND)),
                                exposed=True)
    net = built(source, *mix(held), *timed("Bake", 5), Place("Lot", Net, [inner], nested=True, stepping="outer_first"))

    async def go() -> RunSummary:
        assert await NetOperations.fire(inner) is None  # asks Look, whose answer holds until 4
        return await past(net, held, source, SEQUENTIAL)

    summary = asyncio.run(go())
    assert isinstance(summary.waiting, ClockWaiting) and named(summary.waiting, "Bake", 5)


# --- a started net ----------------------------------------------------------------------------------------


async def loaded(*nodes: Any, threads: int = 1, source: Optional[ManualTime] = None) -> Harness:
    @petri_net(name="shop")
    def shop() -> Net:
        return NetOperations.build(nodes, exposed=True)

    h = Harness(shop, real_time=source or ManualTime(NINE))
    assert "result" in (await h.send("load", {"net": "shop", "params": {}, "threads": threads, "clock": MOVING}))[-1]
    return h


async def landed_at_15(h: Harness, held: Held, looks: bool) -> list[dict]:
    """The net started until 10, ``Mix`` in flight; what is told once it returns at 15,
    the runner's wakes followed at 5 and at 10 where it ``looks``."""
    try:
        for _each in range(2 if looks else 0):
            h.real_time.move_on(5 * SECOND)
            assert "execution_stopped" not in methods(await asyncio.wait_for(h.land(again=False), 5))
        h.real_time.move_on((5 if looks else 15) * SECOND)
    finally:
        held.gate.set()
    await NetOperations.until_returned(h.owner._loaded.outer.net)
    return await h.land()


BAKE = {
    "kind": "clock", "at": at(5), "what": "fire", "transition": "Bake", "switched_off": False,
    "words": f"waits for the clock: transition 'Bake' has been due to fire since {at(5)}",
}


@pytest.mark.asyncio
@pytest.mark.parametrize("looks", [False, True], ids=["in one move", "waking at 5 and at 10"])
async def test_a_started_net_whose_own_firing_passes_until_launches_nothing_and_names_what_was_due(looks: bool):
    held = Held()
    h = await loaded(*mix(held), *timed("Bake", 5))
    assert "launched" in methods(await h.send("start", {"until": at(10)}, land=False))
    lines = await landed_at_15(h, held, looks)
    assert [each for each in methods(lines) if each != "enabled"] == ["landed", "execution_stopped"]
    assert stopped(lines) == {
        "reason": "until_reached", "waiting": BAKE, "next_due": at(5), "marking_stamp": 2, "running": False, "running_stamp": 2,
    }
    assert not h.pending


@pytest.mark.asyncio
async def test_a_started_net_launches_nothing_once_a_request_s_firing_has_returned_past_until():
    """``Mix``, launched by a request, returned at 15 before the runner woke for the
    instant: what lands lets nothing launch."""
    held = Held()
    h = await loaded(*mix(held), *timed("Bake", 5))
    await h.send("fire", {"transition": "Mix"}, land=False)
    await h.send("start", {"until": at(10)}, land=False)
    lines = await landed_at_15(h, held, looks=False)
    assert [each for each in methods(lines) if each != "enabled"] == ["landed", "execution_stopped"]
    assert (stopped(lines)["reason"], stopped(lines)["waiting"]) == ("until_reached", BAKE)


@pytest.mark.asyncio
@pytest.mark.parametrize("fails", [False, True], ids=["Mix lands", "Mix fails"])
@pytest.mark.parametrize("due", [5, 12])
async def test_a_try_due_past_until_launches_once_the_started_net_has_stopped(due: int, fails: bool):
    """The run launches it neither at 12, a thread free, nor at 15: it stops, naming the
    try due by its instant, and the runner then launches it, as it does for a net not
    running."""
    held = Held()

    def ends(job: int) -> int:
        held.function(job)
        if fails:
            raise Declined("no")
        return job

    h = await loaded(
        *charge_nodes(due), Place("Jobs", int), Place("Done", int),
        Transition("Mix", ends, inputs=[Arcs.take("job", "Jobs")], outputs=[Arcs.output("done", "Done")],
                   real_time_limit=600),
        threads=1 if due == 5 else 2,
    )
    await h.send("fire", {"transition": "Charge"}, land=False)
    assert "try_failed" in methods(await h.land(again=False))
    await h.send("inject", {"place": "Jobs", "token": 1}, land=False)
    lines = await h.send("start", {"until": at(10)}, land=False)
    assert "launched" in methods(lines)
    try:
        assert await asyncio.to_thread(held.begun.wait, 5)
        h.real_time.move_on(12 * SECOND)
        while h.owner._loaded.wake_at is not None:
            assert "try_launched" not in methods(await asyncio.wait_for(h.land(again=False), 5))
        h.real_time.move_on(3 * SECOND)
    finally:
        held.gate.set()
    lines = [line for line in await h.land() if line.get("method") != "enabled"]
    assert methods(lines) == ["failed" if fails else "landed", "execution_stopped", "try_launched", "landed"]
    stop = stopped(lines)
    if fails:
        assert stop["reason"] == "transition_failed"
    else:
        assert stop["reason"] == "until_reached" and stop.get("next_due") == (at(5) if due == 5 else None)
        assert stop.get("waiting", {}).get("what") == ("try" if due == 5 else None)


@pytest.mark.asyncio
@pytest.mark.parametrize("fails", [False, True], ids=["lands", "fails and is due again at once"])
async def test_a_started_net_whose_inline_firing_passes_until_launches_nothing_more(fails: bool):
    source, calls = ManualTime(NINE), []

    def work(job: int) -> int:
        calls.append(job)
        passing(source)(job)
        if fails and len(calls) == 1:
            raise Declined("declined")
        return job

    h = await loaded(
        Place("Jobs", int, [1]), Place("Done", int),
        Transition("Mix", work, inputs=[Arcs.take("job", "Jobs")], outputs=[Arcs.output("done", "Done")], inline=True,
                   real_time_limit=600, tries=2, wait_between_tries=Timings.after(0 * SECOND)),
        *timed("Bake", 5, inline=True), source=source,
    )
    lines = [line for line in await h.send("start", {"until": at(10)}) if line.get("method") not in (None, "enabled")]
    ran = ["try_failed", "execution_stopped", "try_launched", "landed"] if fails else ["landed", "execution_stopped"]
    assert methods(lines) == ["launched", *ran]
    assert (stopped(lines)["reason"], stopped(lines)["waiting"]) == ("until_reached", BAKE)


@pytest.mark.asyncio
async def test_a_started_net_whose_last_turn_fires_one_of_two_due_names_the_other():
    h = await loaded(*timed("Tick", 10, inline=True), *timed("Bake", 5, inline=True))
    await h.send("start", {"until": at(10)}, land=False)
    h.real_time.move_on(10 * SECOND)
    lines = await h.land()
    assert [line["params"]["transition"] for line in lines if line.get("method") == "launched"] == ["Bake"]
    found = stopped(lines)
    assert (found["reason"], found["waiting"]["transition"], found["next_due"]) == ("until_reached", "Tick", at(10))


@pytest.mark.asyncio
@pytest.mark.parametrize("found_by", ["a wake", "the run's first turn"])
async def test_a_started_net_whose_inline_try_passes_until_launches_nothing_more(found_by: str):
    """``Charge``'s second try, due at 5, takes until 15; ``Bake``, due at 7, is left."""
    source, calls = ManualTime(NINE), []

    def charge(order: int) -> None:
        calls.append(order)
        if len(calls) == 1:
            raise Declined("declined")
        passing(source)(order)

    h = await loaded(
        Place("Orders", int, [7]),
        Transition("Charge", charge, inputs=[Arcs.take("order", "Orders")], inline=True, real_time_limit=600, tries=2,
                   wait_between_tries=Timings.after(5 * SECOND)),
        *timed("Bake", 7, inline=True), source=source,
    )
    assert "try_failed" in methods(await h.send("fire", {"transition": "Charge"}, land=False))
    lines = []
    if found_by == "a wake":
        await h.send("start", {"until": at(10)}, land=False)
        source.move_on(8 * SECOND)
    else:
        source.move_on(8 * SECOND)
        lines += await h.send("start", {"until": at(10)}, land=False)
    lines += await h.land()
    assert [each for each in methods(lines) if each not in ("enabled", "result")] == [
        "try_launched", "landed", "execution_stopped",
    ]
    assert stopped(lines)["waiting"]["transition"] == "Bake"


@pytest.mark.asyncio
@pytest.mark.parametrize("bake", [False, True], ids=["alone", "beside what was due"])
@pytest.mark.parametrize("inline", [False, True], ids=["on a thread", "inline"])
async def test_a_started_net_s_late_last_turn_fires_only_what_was_due_by_until(inline: bool, bake: bool):
    """The runner wakes at 5, or at 10, the clock then reading 15: ``Bake`` fires, and
    ``Cake``, due at 12, neither fires nor is named."""
    h = await loaded(*(timed("Bake", 5, inline=inline) if bake else []), *timed("Cake", 12, inline=inline))
    await h.send("start", {"until": at(10)}, land=False)
    h.real_time.move_on(15 * SECOND)
    lines = await h.land()
    assert [line["params"]["transition"] for line in lines if line.get("method") == "launched"] == ["Bake"] * bake
    found = stopped(lines)
    assert found["reason"] == "until_reached" and "waiting" not in found


@pytest.mark.asyncio
@pytest.mark.parametrize("beside", [False, True], ids=["alone", "beside what was due"])
async def test_a_try_due_after_until_launches_once_the_started_net_s_late_last_turn_has_ended(beside: bool):
    """The try, due at 12, is not the run's: the runner launches it once the net has
    stopped, as in any net not running."""
    h = await loaded(*charge_nodes(12, inline=True), *(timed("Bake", 5, inline=True) if beside else []))
    await h.send("fire", {"transition": "Charge"}, land=False)
    await h.send("start", {"until": at(10)}, land=False)
    h.real_time.move_on(15 * SECOND)
    lines = await h.land()
    told = [(each, line["params"].get("transition")) for each, line in zip(methods(lines), lines) if each != "enabled"]
    assert told == [
        *([("launched", "Bake"), ("landed", "Bake")] if beside else []),
        ("execution_stopped", None), ("try_launched", "Charge"), ("landed", "Charge"),
    ]
    found = stopped(lines)
    assert found["reason"] == "until_reached" and "waiting" not in found
