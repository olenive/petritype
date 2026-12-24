"""A net that waits for the clock says what is first due, and when (``ClockWaiting``),
in words that begin ``"waits for the clock: "`` and go on as the Rust library's
``DueFirst`` says the same things, and where it is, innermost first: a
timed transition due to fire, a transition that reads external state due to be asked
again, the next try of a firing between tries, and the net-time deadline such a
firing reaches, which says first that the firing waits for its transition to be
switched on where it is switched off. Exactly one thing is named, the one a run wakes
for first: where several are due at the same instant, the one the run acts on first,
what its round fails and launches before what its choice fires, and of timed
transitions the one in the net a deep step comes to first, there the one the net's
choice takes by priority and tie-break; each such test checks that the run's first
launch then is the one named. A run that ends says
it, at rest on a clock that stands still or at its ``until`` on one that moves. No test
sleeps: clocks stand still or read a source moved by hand."""

import asyncio
import datetime
from typing import Any, Optional

import pytest

from petritype import (
    Arcs, Clock, ClockWaiting, ExecutionMode, ExternalState, Guards, Launched, LaunchWaiting, ManualTime, Net,
    NetOperations, Place, RunContext, Runner, SubnetPlace, Timings, Transition, TransitionFailedError, Waiting,
)

UTC = datetime.timezone.utc
NINE = datetime.datetime(2026, 12, 12, 9, 0, tzinfo=UTC)
SECOND = datetime.timedelta(seconds=1)
MODES = [ExecutionMode.SEQUENTIAL, ExecutionMode.CONCURRENT]
HEAD = "waits for the clock: "
# Where each shape's net is, as the words name it, innermost first.
WHERE = {
    "its own net": "",
    "a subnet": " (in the net of the subnet place 'Desk')",
    "a place of nets": " (in the net of token 1 of place 'Tills')",
}


class Declined(Exception):
    """The card was declined."""


def same(x: int) -> int:
    return x


def declined_once():
    """``Charge``'s function: declines the first order it is handed, then charges."""
    calls: list[int] = []

    def charge(order: int) -> int:
        calls.append(order)
        if len(calls) == 1:
            raise Declined("declined")
        return order

    return charge


def words(waiting: Optional[Waiting]) -> Optional[str]:
    """What a net waits for, in words (``Waiting.words``), or ``None``."""
    return None if waiting is None else waiting.words


def waiting_for_clock(net: Net) -> Optional[str]:
    """What ``net`` waits for on the clock, in words, whatever is reserved."""
    found = NetOperations.waiting(net)
    if isinstance(found, LaunchWaiting):
        found = found.clock
    return found.words if isinstance(found, ClockWaiting) else None


def at(seconds: int) -> str:
    return f"2026-12-12T09:00:{seconds:02d}.000Z"


def till(wait: int, deadline: Optional[int] = None) -> Net:
    """``Charge`` takes the order and puts it in ``Paid``, inline, two tries ``wait``
    seconds apart, its deadline ``deadline`` seconds after its launch where given."""
    extra: dict[str, Any] = {} if deadline is None else {"net_time_deadline": Timings.after(deadline * SECOND)}
    return NetOperations.build([
        Place("Orders", int, [7]), Place("Paid", int),
        Transition("Charge", declined_once(), inputs=[Arcs.take("order", "Orders")],
                   outputs=[Arcs.output("paid", "Paid")], inline=True, tries=2,
                   wait_between_tries=Timings.after(wait * SECOND), **extra),
    ], exposed=True)


def pings(*names: str, every: int = 10) -> list[Any]:
    """For each of ``names`` in order, a transition every ``every`` seconds that takes
    its own place's token and puts it back, inline, and that place."""
    nodes: list[Any] = []
    for name in names:
        nodes += [
            Place(f"{name}s", int, [1]),
            Transition(name, same, inputs=[Arcs.take("x", f"{name}s")], outputs=[Arcs.output("y", f"{name}s")],
                       inline=True, timing=Timings.every(every * SECOND)),
        ]
    return nodes


def pinging(*names: str, every: int = 10) -> Net:
    return NetOperations.build(pings(*names, every=every), exposed=True)


def looks(recheck: int, slow: int) -> list[Any]:
    """``Look`` takes ``Sky``'s token once the sky is clear, which it never is, asked
    again every ``recheck`` seconds; ``Slow``, timed after ``slow`` seconds, makes the
    net wait for the clock."""
    return [
        Place("Sky", int, [1]), Place("Seen", int), Place("Q", int, [1]), Place("R", int),
        Transition("Look", same, guard=Guards.function(lambda x: False, name="clear"), inputs=[Arcs.take("x", "Sky")],
                   outputs=[Arcs.output("y", "Seen")], inline=True,
                   reads_external_state=ExternalState(what="the sky", recheck_every=recheck * SECOND)),
        Transition("Slow", same, inputs=[Arcs.take("x", "Q")], outputs=[Arcs.output("y", "R")], inline=True,
                   timing=Timings.after(slow * SECOND)),
    ]


def looking(recheck: int, slow: int) -> Net:
    return NetOperations.build(looks(recheck, slow), exposed=True)


def placed(inner: Net, where: str, clock: Clock, *more: Any) -> Net:
    """The net a run goes through, on ``clock``: ``inner`` itself, or a net holding it in
    a subnet place or a place of nets its step enters, with ``more`` of its own."""
    if where == "its own net":
        NetOperations.set_clock(inner, clock)
        return inner
    held: Any = SubnetPlace("Desk", inner) if where == "a subnet" else Place("Tills", Net, [inner], nested=True)
    return NetOperations.build([held, *more], clock=clock, exposed=True)


async def ended(outer: Net, mode: ExecutionMode, moving: bool, source: ManualTime) -> Any:
    """The summary of a run that ends before anything is due: at rest on a clock that
    stands still, or at an instant one second on, on one that moves."""
    if not moving:
        return await Runner.run(RunContext(outer, mode=mode))
    run = asyncio.ensure_future(Runner.run(RunContext(outer, mode=mode), until=NINE + SECOND))
    for _ in range(100):
        await asyncio.sleep(0)
    assert not run.done(), "the run sleeps to its instant"
    source.move_on(SECOND)
    return await asyncio.wait_for(run, 5)


# What each kind of due thing is, the net it is in, and the words, with when ``next_due`` gives.
# ``Look`` is asked again at each choice, so its recheck is 5 seconds after the run's last round:
# at nine, or at its ``until`` one second on, on a clock that moves (``RECHECKED``).
KINDS = {
    "a timed transition": (lambda: pinging("Ping"), "transition 'Ping' is due to fire at " + at(10), 10),
    "a recheck": (lambda: looking(5, 20), "transition 'Look' is due to be asked again at " + at(5), 5),
    "a next try": (lambda: till(20), "the next try of firing 1 of transition 'Charge' is due at " + at(20), 20),
    "a deadline": (
        lambda: till(20, deadline=10), "firing 1 of transition 'Charge' reaches its net_time_deadline at " + at(10), 10,
    ),
    "a deadline, switched off": (
        lambda: till(20, deadline=10),
        "firing 1 of transition 'Charge' waits between tries for its transition to be switched on, and reaches its "
        "net_time_deadline at " + at(10),
        10,
    ),
}


RECHECKED = ("transition 'Look' is due to be asked again at " + at(6), 6)


@pytest.mark.parametrize("kind", list(KINDS))
@pytest.mark.parametrize("where", list(WHERE))
@pytest.mark.parametrize("moving", [False, True], ids=["stands still", "moves"])
@pytest.mark.parametrize("mode", MODES)
def test_a_run_that_ends_names_what_is_first_due_and_when_and_where(
    mode: ExecutionMode, moving: bool, where: str, kind: str,
):
    make, said, seconds = KINDS[kind]
    if kind == "a recheck" and moving:
        said, seconds = RECHECKED
    source = ManualTime(NINE)
    inner = make()
    outer = placed(inner, where, Clock.simulated(NINE, rate=1 if moving else 0, source=source))

    async def go() -> None:
        if "Charge" in [transition.name for transition in inner.transitions]:
            firing = await NetOperations.fire(inner, "Charge")
            assert firing is not None and firing.between_tries
            if kind == "a deadline, switched off":
                NetOperations.switch_off(inner, "Charge")
        summary = await ended(outer, mode, moving, source)
        assert not summary.quiesced
        assert isinstance(summary.waiting, ClockWaiting)
        assert summary.waiting.words == f"{HEAD}{said}{WHERE[where]}"
        assert NetOperations.next_due(outer) == NINE + seconds * SECOND, "the instant named"

    asyncio.run(go())


@pytest.mark.parametrize("where", list(WHERE))
def test_waiting_for_the_clock_names_the_first_due_and_where_as_a_run_does(where: str):
    inner = pinging("Ping")
    outer = placed(inner, where, Clock.simulated(NINE))
    assert waiting_for_clock(outer) == f"{HEAD}transition 'Ping' is due to fire at {at(10)}{WHERE[where]}"


# --- one thing named: the first due, and among equals the one the run acts on first ----------------------


@pytest.mark.parametrize("moving", [False, True], ids=["stands still", "moves"])
@pytest.mark.parametrize("mode", MODES)
def test_a_try_due_with_a_timed_transition_is_named_since_the_round_launches_it_before_its_choice(
    mode: ExecutionMode, moving: bool,
):
    """``Ping`` and ``Charge``'s next try are both due 10 seconds on, in one net."""
    source = ManualTime(NINE)
    net = NetOperations.build([
        Place("Orders", int, [7]), Place("Paid", int), Place("Pings", int, [1]),
        Transition("Ping", same, inputs=[Arcs.take("x", "Pings")], outputs=[Arcs.output("y", "Pings")], inline=True,
                   timing=Timings.every(10 * SECOND)),
        Transition("Charge", declined_once(), inputs=[Arcs.take("order", "Orders")],
                   outputs=[Arcs.output("paid", "Paid")], inline=True, tries=2,
                   wait_between_tries=Timings.after(10 * SECOND)),
    ], exposed=True, clock=Clock.simulated(NINE, rate=1 if moving else 0, source=source))

    async def go() -> None:
        assert (await NetOperations.fire(net, "Charge")).between_tries  # type: ignore[union-attr]
        summary = await ended(net, mode, moving, source)
        assert words(summary.waiting) == f"{HEAD}the next try of firing 1 of transition 'Charge' is due at {at(10)}"

    asyncio.run(go())


def test_a_deadline_due_with_its_firings_next_try_is_named_since_the_round_fails_it_first():
    net = till(10, deadline=10)
    NetOperations.set_clock(net, Clock.simulated(NINE))

    async def go() -> None:
        assert (await NetOperations.fire(net, "Charge")).between_tries  # type: ignore[union-attr]
        summary = await Runner.run(RunContext(net))
        assert words(summary.waiting) == f"{HEAD}firing 1 of transition 'Charge' reaches its net_time_deadline at {at(10)}"

    asyncio.run(go())


@pytest.mark.parametrize("where", ["a subnet", "a place of nets"])
def test_a_try_due_inside_with_a_timed_transition_of_the_net_around_is_named_and_where(where: str):
    """The round launches the tries due anywhere in the tree before its choice fires the
    timed transition of the net around, due at the same instant."""
    inner = till(10)
    outer = placed(inner, where, Clock.simulated(NINE), *pings("Ping"))

    async def go() -> None:
        assert (await NetOperations.fire(inner, "Charge")).between_tries  # type: ignore[union-attr]
        summary = await Runner.run(RunContext(outer))
        assert words(summary.waiting) == (
            f"{HEAD}the next try of firing 1 of transition 'Charge' is due at {at(10)}{WHERE[where]}"
        )

    asyncio.run(go())


@pytest.mark.parametrize("where", ["a subnet", "a place of nets"])
@pytest.mark.parametrize("mode", MODES)
def test_a_deadline_inside_due_with_a_try_of_the_net_around_is_named_since_the_round_fails_it_first(
    mode: ExecutionMode, where: str,
):
    """``Charge`` inside reaches its deadline, and ``Charge`` of the net around comes
    due to try again, at one instant. A round fails what is out of time in every net of
    the tree before it launches a try anywhere in it (``rules/firing.md`` 2), so the
    deadline is named, though its net is walked later; and a run at that instant ends
    with its failure, the try around not launched."""
    inner = till(20, deadline=10)
    outer = placed(inner, where, Clock.simulated(NINE), Place("Orders", int, [7]), Place("Paid", int), Transition(
        "Charge", declined_once(), inputs=[Arcs.take("order", "Orders")], outputs=[Arcs.output("paid", "Paid")],
        inline=True, tries=2, wait_between_tries=Timings.after(10 * SECOND),
    ))

    async def go() -> None:
        tries = [await NetOperations.fire(each, "Charge") for each in (inner, outer)]
        assert all(each is not None and each.between_tries for each in tries)
        assert waiting_for_clock(outer) == (
            f"{HEAD}firing 1 of transition 'Charge' reaches its net_time_deadline at {at(10)}{WHERE[where]}"
        )
        with pytest.raises(TransitionFailedError):
            await Runner.run(RunContext(outer, mode=mode), until=NINE + 10 * SECOND)
        inside, around = tries
        assert inside is not None and inside.outcome is not None and inside.outcome.kind == "deadline_passed"
        assert around is not None and around.between_tries and around.try_number == 1, "no try launched after it"

    asyncio.run(go())


def go_once() -> list[Any]:
    """``Go``, untimed, which fires once: a net's choice of it moves the net's cursors."""
    return [
        Place("Gos", int, [1]), Place("Gone", int),
        Transition("Go", same, inputs=[Arcs.take("x", "Gos")], outputs=[Arcs.output("y", "Gone")], inline=True),
    ]


def launches_at_ten(net: Net, mode: ExecutionMode, moving: bool, source: ManualTime) -> list[tuple[tuple[str, ...], str]]:
    """What a run given ten seconds on launches, in order, each by the places on the way
    down to its net and its transition: on a clock that stands still the run moves it
    there; on one that moves the run sleeps and the source jumps there, and its one
    round at ``until`` launches what it does first."""
    launched: list[tuple[tuple[str, ...], str]] = []

    def observer(event: Any, path: Any, _net: Any) -> None:
        if isinstance(event, Launched):
            launched.append((tuple(step.place for step in path), event.transition))

    NetOperations.observe(net, observer)
    until = NINE + 10 * SECOND

    async def go() -> None:
        if not moving:
            await Runner.run(RunContext(net, mode=mode), until=until)
            return
        run = asyncio.ensure_future(Runner.run(RunContext(net, mode=mode), until=until))
        for _ in range(100):
            await asyncio.sleep(0)
        assert not run.done(), "the run sleeps for what is due"
        source.move_on(10 * SECOND)
        await asyncio.wait_for(run, 5)

    asyncio.run(go())
    return launched


# Two timed transitions of one net due at one instant, ``Pong`` declared first: the one the net's
# choice takes is named, by priority and then the tie-break. Each case: what the net declares
# besides, what it is built with, whether an unnamed fire first moves its cursor, and who is first.
IN_ONE_NET: dict[str, tuple[dict[str, Any], dict[str, Any], bool, str]] = {
    "the first declared, by default": ({}, {}, False, "Pong"),
    "the last declared, as its tie-break says": ({}, {"tie_break": "last_declared"}, False, "Ping"),
    "one of higher priority": ({"priority": 2}, {}, False, "Ping"),
    "round robin, the first declared after its cursor": ({}, {"tie_break": "round_robin"}, True, "Ping"),
}


@pytest.mark.parametrize("case", list(IN_ONE_NET))
@pytest.mark.parametrize("moving", [False, True], ids=["stands still", "moves"])
@pytest.mark.parametrize("mode", MODES)
def test_of_timed_transitions_due_together_in_one_net_the_one_its_choice_takes_is_named(
    mode: ExecutionMode, moving: bool, case: str,
):
    """For round robin, ``Go``, declared between them, fires first, so its cursor is past
    ``Pong``. A run's first launch at that instant is the one named."""
    ping, built, moved, first = IN_ONE_NET[case]
    source = ManualTime(NINE)
    nodes = pings("Pong")
    if moved:
        nodes += go_once()
    nodes += [
        Place("Pings", int, [1]),
        Transition("Ping", same, inputs=[Arcs.take("x", "Pings")], outputs=[Arcs.output("y", "Pings")], inline=True,
                   timing=Timings.every(10 * SECOND), **ping),
    ]
    net = NetOperations.build(nodes, exposed=True, clock=Clock.simulated(NINE, rate=1 if moving else 0, source=source),
                              **built)
    if moved:
        assert asyncio.run(NetOperations.fire(net)).transition == "Go"  # type: ignore[union-attr]
    assert waiting_for_clock(net) == f"{HEAD}transition {first!r} is due to fire at {at(10)}"
    assert launches_at_ten(net, mode, moving, source)[0] == ((), first)


# A timed transition of a net inside, ``Ping``, and one of the net around, ``Pong``, due at one
# instant: the one in the net a deep step comes to first is named. Each case: where the net inside
# is and its place's stepping rule, whether the net around's own turn comes first (an unnamed fire
# of its ``Go``, which moves its ring's cursor to itself), and who is first.
IN_TWO_NETS: dict[str, tuple[str, Optional[str], bool, tuple[tuple[str, ...], str]]] = {
    "a subnet, stepped inner first by default": ("a subnet", None, False, (("Desk",), "Ping")),
    "a subnet stepped inner first": ("a subnet", "inner_first", False, (("Desk",), "Ping")),
    "a place of nets, stepped inner first by default": ("a place of nets", None, False, (("Tills",), "Ping")),
    "a subnet taking turns, its ring not yet turned": ("a subnet", "take_turns", False, ((), "Pong")),
    "a subnet taking turns, after the net around's own turn": ("a subnet", "take_turns", True, (("Desk",), "Ping")),
    "a subnet stepped outer first": ("a subnet", "outer_first", False, ((), "Pong")),
}


@pytest.mark.parametrize("case", list(IN_TWO_NETS))
@pytest.mark.parametrize("moving", [False, True], ids=["stands still", "moves"])
@pytest.mark.parametrize("mode", MODES)
def test_of_timed_transitions_due_together_in_two_nets_the_one_a_step_comes_to_first_is_named(
    mode: ExecutionMode, moving: bool, case: str,
):
    """A run's first launch at that instant is the one named."""
    where, stepping, turned, first = IN_TWO_NETS[case]
    source = ManualTime(NINE)
    inner = pinging("Ping")
    rule: dict[str, Any] = {} if stepping is None else {"stepping": stepping}
    held: Any = SubnetPlace("Desk", inner, **rule) if where == "a subnet" else Place(
        "Tills", Net, [inner], nested=True, **rule,
    )
    net = NetOperations.build(
        [held, *pings("Pong"), *(go_once() if turned else [])], exposed=True,
        clock=Clock.simulated(NINE, rate=1 if moving else 0, source=source),
    )
    if turned:
        assert asyncio.run(NetOperations.fire(net)).transition == "Go"  # type: ignore[union-attr]
    path, name = first
    said = f" (in the net of {'the subnet place' if where == 'a subnet' else 'token 1 of place'} {path[0]!r})" if path \
        else ""
    assert waiting_for_clock(net) == f"{HEAD}transition {name!r} is due to fire at {at(10)}{said}"
    assert launches_at_ten(net, mode, moving, source)[0] == first


@pytest.mark.parametrize("stepping", ["inner_first", "outer_first"])
def test_of_rechecks_due_together_in_two_nets_the_one_in_the_net_a_step_comes_to_first_is_named(stepping: str):
    """``Look`` in a subnet and ``Look`` in the net around are asked again at one instant,
    sooner than what is due: the one in the net a deep step comes to first is named, as
    the run asks the nets in that order."""
    inner = looking(5, 20)
    net = NetOperations.build([SubnetPlace("Desk", inner, stepping=stepping), *looks(5, 20)], exposed=True,
                              clock=Clock.simulated(NINE))
    summary = asyncio.run(Runner.run(RunContext(net)))
    said = WHERE["a subnet"] if stepping == "inner_first" else ""
    assert words(summary.waiting) == f"{HEAD}transition 'Look' is due to be asked again at {at(5)}{said}"


def test_something_due_sooner_inside_is_named_before_what_the_net_around_has_due_later():
    inner = pinging("Ping", every=5)
    outer = placed(inner, "a subnet", Clock.simulated(NINE), *pings("Pong"))
    assert waiting_for_clock(outer) == f"{HEAD}transition 'Ping' is due to fire at {at(5)}{WHERE['a subnet']}"


def test_a_recheck_due_with_the_timed_transition_is_not_named_before_it():
    """A recheck makes no net waiting; one that comes sooner is named, as the run wakes
    for it first, but one due at the same instant as the timed transition is not."""
    net = looking(10, 10)
    NetOperations.set_clock(net, Clock.simulated(NINE))
    summary = asyncio.run(Runner.run(RunContext(net)))
    assert words(summary.waiting) == f"{HEAD}transition 'Slow' is due to fire at {at(10)}"
    assert NetOperations.next_due(net) == NINE + 10 * SECOND


@pytest.mark.parametrize("mode", MODES)
def test_beside_a_reservation_what_a_net_waits_for_on_the_clock_is_told_apart(mode: ExecutionMode):
    """``Hold`` reserved and ``Ring`` due 10 seconds on: a run says the net waits for a
    launch, and beside it what it waits for on the clock, whatever is reserved, which a
    run on a clock that moves sleeps for."""
    net = NetOperations.build([
        Place("Door", int, [1]), Place("Held", int), *pings("Ring"),
        Transition("Hold", same, inputs=[Arcs.take("x", "Door")], outputs=[Arcs.output("y", "Held")],
                   waits_for_launch=True, inline=True),
    ], exposed=True, clock=Clock.simulated(NINE))
    reserved = asyncio.run(NetOperations.fire(net, "Hold"))
    assert reserved is not None and reserved.reserved
    assert waiting_for_clock(net) == f"{HEAD}transition 'Ring' is due to fire at {at(10)}"
    summary = asyncio.run(Runner.run(RunContext(net, mode=mode)))
    assert not summary.quiesced and words(summary.waiting) == "firing 1 of transition 'Hold' waits for a launch"
    assert waiting_for_clock(net) == f"{HEAD}transition 'Ring' is due to fire at {at(10)}"
