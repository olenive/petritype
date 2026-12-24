"""A transition may declare a net-time deadline (``Transition.net_time_deadline``) with
the timing functions: handed the instant of a firing's launch, it answers the instant
on the net's clock by which that firing must have landed. It is part of the net's
definition, kept by a copy, joins the one-name-per-function check and the parameters
a function asks for, and is drawn. It is worked out once, at the launch, and told
wherever the launch is; one that fails fails the firing at its launch,
``net_function``, and one at the launch fails it there as past it. A firing whose
function has not returned when the clock reads its deadline fails,
``deadline_passed``, as a firing that ran out of its real-time limit does; the first
of the two limits reached ends it. On a clock that moves a run wakes for the earliest
deadline; on a clock that stands still a deadline is due, and is reached only by the
holder's ``advance``. No test here sleeps: clocks stand still or read a source moved
by hand, and transition functions wait on gates."""

import asyncio
import copy
import datetime
import re
import threading

import pytest

from petritype import (
    Arcs, Clock, DeadlinePassedError, DueFirstError, ExecutionMode, ExternalState, Failed, FiringInfo,
    FunctionStillRunningError, Guards, HeldByFiringError, Launched, ManualTime, Net, NetOperations, Parameter,
    Place, Reserved, RunContext, Runner, SubnetPlace, TimedOutError, Timings, Transition, TransitionFailedError,
    TransitionStatuses, TryFailed, petri_net,
)
from petritype.runtime import Extend, Replace, SetTokens
from petritype.core.net_components import AbandonedFunctions, Containment, NestedNets, NetParams
from firing_helpers import refusals_told

UTC = datetime.timezone.utc
NINE = datetime.datetime(2026, 12, 12, 9, 0, tzinfo=UTC)
SECOND = datetime.timedelta(seconds=1)
MINUTE = datetime.timedelta(minutes=1)
HOUR = datetime.timedelta(hours=1)
FIVE_MINUTES = Timings.after(5 * MINUTE)
MODES = [ExecutionMode.SEQUENTIAL, ExecutionMode.CONCURRENT]


def keep(x: int) -> int:
    return x


class Gate:
    """Transition functions on threads that note their firing, then wait until the test opens the gate."""

    def __init__(self) -> None:
        self.entered = threading.Semaphore(0)
        self.open = threading.Event()
        self.firings: list[FiringInfo] = []

    def function(self, x: int, firing: FiringInfo) -> int:
        self.firings.append(firing)
        self.entered.release()
        assert self.open.wait(5), "the test never opened the gate"
        return x

    async def entered_by(self, count: int = 1) -> None:
        for _ in range(count):
            assert await asyncio.to_thread(self.entered.acquire, True, 5), "the transition function never started"


def working(function=keep, clock=None, *, deadline=FIVE_MINUTES, tokens=(1,), params=None, **transition) -> Net:
    """``In -(Work)-> Out``, each firing of ``Work`` due to land within five minutes unless
    told otherwise, on a clock that stands still at nine unless given."""
    return NetOperations.build([
        Place("In", int, list(tokens), port=True), Place("Out", int),
        Transition("Work", function, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")],
                   net_time_deadline=deadline, **transition),
    ], clock=clock or Clock.simulated(NINE), params=params or {}, record_events=True)


def events(net: Net, kind: type) -> list:
    return [event for event in net.drain_events() if isinstance(event, kind)]


async def turns(n: int = 50) -> None:
    """``n`` turns of the event loop: what a run does in them needs no timer."""
    for _ in range(n):
        await asyncio.sleep(0)


def rows(transition: Transition) -> list[str]:
    pytest.importorskip("rustworkx")
    from petritype.plotting.rustworkx_to_graphviz import NodeLabel
    return [row for row, _what in NodeLabel.transition_rows(transition)]


def by_five(launch: datetime.datetime) -> datetime.datetime:
    return launch + 5 * MINUTE


# --- A1, A2: declared, kept by a copy, one name, the parameters it asks for --------------------------


def test_a_transition_declares_a_net_time_deadline_by_keyword_beside_its_timing_and_has_none_unless_given():
    work = Transition("Work", keep, timing=Timings.every(10 * SECOND), net_time_deadline=FIVE_MINUTES)
    assert (work.timing, work.net_time_deadline) == (Timings.every(10 * SECOND), FIVE_MINUTES)
    assert Transition("Work", keep).net_time_deadline is None, "none unless given, and a net has no default"
    with pytest.raises(TypeError, match="at most 6 positional"):
        Transition("Work", keep, None, None, 0, None, FIVE_MINUTES)  # type: ignore[misc]


def test_a_net_time_deadline_is_a_timing_made_by_timings_never_a_bare_function():
    with pytest.raises(TypeError, match=(
        r"the net-time deadline of transition 'Work' is a Timing made by Timings, not a bare function: "
        r"Timings\.function\(f\) for a function handed the instant of its firing's launch"
    )):
        Transition("Work", keep, net_time_deadline=by_five)  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="the net-time deadline of transition 'Work' is a Timing made by Timings .*timedelta"):
        Transition("Work", keep, net_time_deadline=5 * MINUTE)  # type: ignore[arg-type]


def test_a_copy_keeps_the_deadline():
    net = working()
    for copied in (copy.deepcopy(net), net.transitions[0].model_copy(update={"name": "Rework"})):
        work = copied if isinstance(copied, Transition) else copied.transition_named("Work")
        assert work is not None and work.net_time_deadline == FIVE_MINUTES
    copied = copy.deepcopy(net)
    firing = asyncio.run(NetOperations.fire(copied, "Work", wait=True))
    assert firing.deadline_at == NINE + 5 * MINUTE and firing.outcome is not None and firing.outcome.landed


def test_one_name_names_one_function_in_a_net_a_deadline_among_them():
    def made(minutes: int):
        def by_hand(launch: datetime.datetime) -> datetime.datetime:
            return launch + minutes * MINUTE
        return by_hand

    with pytest.raises(ValueError, match=(
        "the net-time deadline of transition 'Work' is named 'by_hand', as a function of the timing of transition "
        "'Tick' is, but is another function"
    )):
        NetOperations.build([
            Place("In", int), Place("Out", int),
            Transition("Tick", keep, timing=Timings.function(made(1)), inputs=[Arcs.take("x", "In")]),
            Transition("Work", keep, net_time_deadline=Timings.function(made(5)), inputs=[Arcs.take("x", "In")]),
        ])
    same = Timings.function(by_five)
    NetOperations.build([
        Place("In", int), Place("Out", int),
        Transition("Tick", keep, timing=same, inputs=[Arcs.take("x", "In")]),
        Transition("Work", keep, net_time_deadline=same, inputs=[Arcs.take("x", "In")]),
    ])


def test_a_deadline_that_asks_for_a_parameter_the_net_does_not_have_is_refused_when_built():
    def by_grace(launch: datetime.datetime, grace: datetime.timedelta) -> datetime.datetime:
        return launch + grace

    with pytest.raises(ValueError, match=(
        "the net-time deadline of transition 'Work', 'by_grace', asks for 'grace', which is no parameter of the net; "
        "a net-time deadline is handed the instant of its firing's launch and the parameters it names"
    )):
        working(deadline=Timings.function(by_grace))
    with pytest.raises(ValueError, match="the net-time deadline of transition 'Work', 'after', asks for 'grace'"):
        working(deadline=Timings.after(Parameter("grace")))


def test_a_designers_deadline_is_handed_the_launch_and_the_parameters_it_names():
    asked = []

    def by_grace(launch: datetime.datetime, grace: datetime.timedelta) -> datetime.datetime:
        asked.append((launch, grace))
        return launch + grace

    net = working(deadline=Timings.function(by_grace), params={"grace": 2 * MINUTE, "other": 1})
    NetOperations.advance(net, by=SECOND)
    firing = asyncio.run(NetOperations.fire(net, "Work", wait=True))
    assert asked == [(NINE + SECOND, 2 * MINUTE)], "asked once, at its launch"
    assert firing.deadline_at == NINE + SECOND + 2 * MINUTE


@pytest.mark.parametrize("answer, deadline", [
    (lambda launch: launch + datetime.timedelta(microseconds=1500), NINE + datetime.timedelta(milliseconds=2)),
    (lambda launch: launch - MINUTE, NINE),
    (lambda launch: (launch + MINUTE).astimezone(datetime.timezone(HOUR)), NINE + MINUTE),
], ids=["a part of a millisecond is taken up", "before the launch is the launch", "in another offset"])
def test_a_deadline_is_a_whole_millisecond_taken_up_and_never_before_the_launch(answer, deadline):
    gate = Gate()
    net = working(gate.function, deadline=Timings.function(answer, name="answer"))

    async def go() -> None:
        firing = await NetOperations.fire(net, "Work")
        assert firing.deadline_at == deadline
        gate.open.set()
        await NetOperations.wait(net, [firing])

    asyncio.run(go())


# --- A3: drawn ----------------------------------------------------------------------------------------


@pytest.mark.parametrize("deadline, row", [
    (FIVE_MINUTES, "lands by after 5min"),
    (Timings.daily_at("17:00", "+00:00"), "lands by daily at 17:00 +00:00"),
    (Timings.function(by_five), "lands by by_five"),
    (Timings.after(Parameter("grace")), "lands by after <grace>"),
    (Timings.daily_at(Parameter("time"), "+00:00"), "lands by daily at <time> +00:00"),
])
def test_the_box_of_a_transition_has_a_row_for_its_deadline(deadline, row):
    assert rows(Transition("Work", keep, net_time_deadline=deadline)) == ["Work", row, "(keep)"]


def test_the_deadline_row_stands_beside_the_timing_row():
    transition = Transition(
        "Work", keep, priority=5, guard=Guards.function(lambda x: True, name="fits"), timing=Timings.every(10 * SECOND),
        net_time_deadline=FIVE_MINUTES, inputs=[Arcs.take("x", "P")],
    )
    assert rows(transition) == ["Work", "priority 5", "every 10s", "lands by after 5min", "[fits]", "(keep)"]
    from petritype.plotting.rustworkx_to_graphviz import NodeLabel
    assert any(
        line.startswith("lands by after 5min: its net-time deadline")
        for line in NodeLabel.transition_tooltip(transition).split("\\n")
    )


# --- B1, B2: worked out once at the launch, and told wherever the launch is ----------------------


def test_a_deadline_is_worked_out_once_at_the_launch_from_the_parameters_as_they_are_then():
    gate = Gate()
    net = working(gate.function, deadline=Timings.after(Parameter("grace")), params={"grace": 5 * MINUTE}, tokens=(1, 2),
                  auto_concurrency=2)

    async def go() -> None:
        first = await NetOperations.fire(net, "Work")
        NetParams.set(net, "grace", MINUTE)
        NetOperations.advance(net, by=10 * SECOND)
        second = await NetOperations.fire(net, "Work")
        assert (first.deadline_at, second.deadline_at) == (NINE + 5 * MINUTE, NINE + 10 * SECOND + MINUTE)
        assert [flying.deadline_at for flying in NetOperations.firings_in_flight(net)] == [
            NINE + 5 * MINUTE, NINE + 10 * SECOND + MINUTE,
        ], "a parameter set later does not move it"
        await gate.entered_by(2)
        gate.open.set()
        outcomes = await NetOperations.wait(net, [first, second])
        assert all(outcome is not None and outcome.landed for outcome in outcomes)

    asyncio.run(go())


def test_a_reserved_firing_has_no_deadline_until_it_is_launched():
    net = working(waits_for_launch=True)

    async def go() -> None:
        firing = await NetOperations.fire(net, "Work")
        assert firing.reserved and firing.deadline_at is None
        assert events(net, Reserved) and NetOperations.next_due(net) is None
        NetOperations.advance(net, by=MINUTE)
        launched = await NetOperations.launch(net, "Work", wait=True)
        assert launched is firing and firing.deadline_at == NINE + 6 * MINUTE, "worked out from the launch"
        [told] = events(net, Launched)
        assert told.deadline_at == NINE + 6 * MINUTE
        assert firing.outcome is not None and firing.outcome.landed

    asyncio.run(go())


@pytest.mark.parametrize("deadline, told", [(FIVE_MINUTES, NINE + 5 * MINUTE), (None, None)])
def test_a_firing_tells_its_deadline_wherever_it_tells_its_launch(deadline, told):
    gate = Gate()
    net = working(gate.function, deadline=deadline)

    async def go():
        firing = await NetOperations.fire(net, "Work")
        await gate.entered_by(1)
        [flying] = NetOperations.firings_in_flight(net)
        [launched] = events(net, Launched)
        assert (firing.deadline_at, flying.deadline_at, launched.deadline_at, gate.firings[0].deadline_at) == (
            told, told, told, told,
        )
        gate.open.set()
        await NetOperations.wait(net, [firing])
        return firing

    firing = asyncio.run(go())
    assert firing.outcome is not None and firing.outcome.landed and firing.deadline_at == told


# --- B3: a deadline function that fails fails the firing at its launch --------------------------------


def no_deadline(launch: datetime.datetime) -> datetime.datetime:
    raise RuntimeError("no deadline today")


def nothing(launch: datetime.datetime) -> None:
    return None


def the_last(launch: datetime.datetime) -> datetime.datetime:
    return datetime.datetime.max.replace(tzinfo=UTC)


DEADLINE_FAILURES = [
    pytest.param(Timings.function(no_deadline), {}, RuntimeError, "no deadline today", id="raises"),
    pytest.param(Timings.function(nothing), {}, ValueError, (
        "the net-time deadline of transition 'Work', 'nothing', answered None; a net-time deadline answers the "
        "instant by which its firing must have landed, an aware datetime"
    ), id="answers nothing"),
    pytest.param(Timings.function(the_last), {}, ValueError,
                 "'the_last', answered .*, which is due after 9999-12-31T23:59:59.999Z, the last instant",
                 id="answers an instant the clock cannot keep"),
    pytest.param(Timings.after(Parameter("grace")), {"grace": "soon"}, TypeError,
                 "the length of the net-time deadline of transition 'Work' is a timedelta", id="a parameter that is no length"),
]


@pytest.mark.parametrize("how", ["fire", "step", "sequential", "concurrent"])
@pytest.mark.parametrize("deadline, params, raised, said", DEADLINE_FAILURES)
def test_a_deadline_that_fails_fails_the_firing_at_its_launch_before_its_transition_function_starts(deadline, params, raised, said, how):
    called: list[int] = []

    def function(x: int) -> int:
        called.append(x)
        return x

    net = working(function, deadline=deadline, params=params)

    async def go() -> BaseException:
        if how in ("fire", "step"):
            [firing] = [await NetOperations.fire(net, "Work")] if how == "fire" else await NetOperations.step(net)
            outcome = firing.outcome
            assert outcome is not None and outcome.kind == "net_function", "failed within the launching call, as a function of the net"
            assert outcome.error is not None
            return outcome.error
        with pytest.raises(TransitionFailedError) as failed:
            await Runner.run(RunContext(net, mode=ExecutionMode(how)))
        return failed.value

    error = asyncio.run(go())
    assert isinstance(error, TransitionFailedError) and isinstance(error.__cause__, raised)
    assert re.search(said, str(error.__cause__)), str(error.__cause__)
    assert called == [], "its transition function never started"
    assert net.place_named("In").tokens == [1] and net.place_named("Out").tokens == [], "the token is back"
    told = net.drain_events()
    [launched] = [event for event in told if isinstance(event, Launched)]
    [failed] = [event for event in told if isinstance(event, Failed)]
    assert launched.deadline_at is None and failed.kind == "net_function" and not failed.abandoned
    assert re.search(said, failed.error)


def test_a_deadline_is_asked_as_a_question_so_a_change_it_makes_is_refused_and_fails_its_firing():
    other = NetOperations.build([Place("Box", int, port=True)], params={"n": 0})

    def meddling(launch: datetime.datetime) -> datetime.datetime:
        NetParams.set(other, "n", 1)
        return launch

    net = working(deadline=Timings.function(meddling))
    firing = asyncio.run(NetOperations.fire(net, "Work"))
    outcome = firing.outcome
    assert outcome is not None and outcome.kind == "net_function" and outcome.error is not None
    assert "the net-time deadline of transition 'Work' asked for it" in str(outcome.error.__cause__)
    assert other.params["n"] == 0 and net.place_named("In").tokens == [1]


def test_a_designers_function_takes_the_instant_it_works_from_as_its_first_argument():
    with pytest.raises(TypeError, match=(
        "takes, as its first argument, the instant it works from: when its transition became enabled, or, as a "
        "net-time deadline, when its firing launched"
    )):
        Timings.function(lambda *, launch: launch, name="keyword")


# --- a deadline at the launch: late at once, its transition function never started --------------------


def a_minute_before(launch: datetime.datetime) -> datetime.datetime:
    return launch - MINUTE


# What every way of telling a firing whose deadline was its launch says, the wire's included.
AT_THE_LAUNCH = (
    "firing 1 of transition 'Work' had not landed by its net-time deadline, 2026-12-12T09:00:00.000Z: its deadline "
    "was its launch, so its transition function never started"
)


@pytest.mark.parametrize("how", ["fire", "step", "launch", "inline", "async", "tries", "sequential", "concurrent"])
@pytest.mark.parametrize("deadline", [
    Timings.after(datetime.timedelta(0)), Timings.function(a_minute_before),
], ids=["after nothing", "an answer before the launch"])
def test_a_deadline_at_the_launch_fails_the_firing_at_once_before_its_transition_function_starts(deadline, how):
    """Told in the same words however it launched, on its outcome, on ``Failed`` and by
    the error a run ends with; with tries left, it fails the firing, no try told."""
    called: list[int] = []

    def function(x: int) -> int:
        called.append(x)
        return x

    async def later(x: int) -> int:
        called.append(x)
        return x

    net = working(later if how == "async" else function, deadline=deadline, inline=how == "inline",
                  waits_for_launch=how == "launch", tries=2 if how == "tries" else None)

    async def go() -> BaseException:
        if how in ("sequential", "concurrent"):
            with pytest.raises(TransitionFailedError) as failed:
                await Runner.run(RunContext(net, mode=ExecutionMode(how)))
            return failed.value
        if how == "step":
            [firing] = await NetOperations.step(net)
        elif how == "launch":
            reserved = await NetOperations.fire(net, "Work")
            assert reserved.reserved and reserved.outcome is None
            firing = await NetOperations.launch(net, "Work")
        else:
            firing = await NetOperations.fire(net, "Work")
        outcome = firing.outcome
        assert outcome is not None and outcome.kind == "deadline_passed", "failed within the launching call"
        assert firing.deadline_at == NINE and outcome.error is not None
        return outcome.error

    error = asyncio.run(go())
    cause = error.__cause__
    assert isinstance(error, TransitionFailedError) and isinstance(cause, DeadlinePassedError)
    assert (cause.transition_name, cause.firing, cause.deadline_at, cause.abandoned, cause.begun) == (
        "Work", 1, NINE, False, False,
    )
    assert str(cause) == AT_THE_LAUNCH
    assert called == [], "its transition function never started"
    assert net.place_named("In").tokens == [1] and net.place_named("Out").tokens == [], "the token is back"
    told = net.drain_events()
    [launched] = [event for event in told if isinstance(event, Launched)]
    [failed] = [event for event in told if isinstance(event, Failed)]
    assert launched.deadline_at == NINE, "its launch tells its deadline"
    assert (failed.kind, failed.abandoned, failed.error) == ("deadline_passed", False, f"DeadlinePassedError: {AT_THE_LAUNCH}")
    assert not any(isinstance(event, TryFailed) for event in told), "no try is told"
    assert AbandonedFunctions.of(net) == () and NetOperations.firings_in_flight(net) == ()


# --- C1, C2: passed: as for a firing that ran out of its real-time limit -------------------------------


def test_a_firing_held_open_past_its_deadline_fails_once_the_holder_has_advanced_to_it_and_the_net_is_looked_at():
    gate = Gate()
    net = working(gate.function)

    async def go() -> None:
        firing = await NetOperations.fire(net, "Work")
        await gate.entered_by(1)
        assert not gate.firings[0].abandoned
        assert NetOperations.advance(net) == NINE + 5 * MINUTE, "advance goes to the deadline"
        assert firing.outcome is None, "the net has not looked yet"
        assert gate.firings[0].abandoned, "a transition function reads it on time"
        await NetOperations.catch_up(net)
        outcome = firing.outcome
        assert outcome is not None and outcome.kind == "deadline_passed"
        assert outcome.error is not None
        cause = outcome.error.__cause__
        assert isinstance(cause, DeadlinePassedError)
        assert (cause.transition_name, cause.firing, cause.deadline_at, cause.abandoned, cause.begun) == (
            "Work", 1, NINE + 5 * MINUTE, True, True,
        )
        assert str(cause) == (
            "firing 1 of transition 'Work' had not landed by its net-time deadline, 2026-12-12T09:05:00.000Z: its "
            "function, abandoned, has not returned, and no net launches beside it until it returns"
        )
        assert net.place_named("In").tokens == [1] and net.place_named("Out").tokens == []
        [failed] = events(net, Failed)
        assert (failed.kind, failed.abandoned) == ("deadline_passed", True)
        [record] = AbandonedFunctions.of(net)
        assert (record.kind, record.transition, record.launched_at) == ("deadline_passed", "Work", NINE)
        with pytest.raises(FunctionStillRunningError):
            await NetOperations.fire(net, "Work")
        with pytest.raises(HeldByFiringError, match=(
            "the function of firing 1 of transition 'Work', abandoned when its firing passed its deadline, was handed "
            "a token there, until it returns"
        )):
            NestedNets.take(net, "In")
        assert NetOperations.next_due(net) is None, "its deadline has happened: the firing ended"
        gate.open.set()
        await asyncio.wait_for(AbandonedFunctions.returned(record), 5)
        await NetOperations.catch_up(net)
        assert AbandonedFunctions.of(net) == ()
        again = await NetOperations.fire(net, "Work", wait=True)
        assert again.outcome is not None and again.outcome.landed, "it launches again once the function returned"

    asyncio.run(go())


def test_the_same_firing_let_go_before_the_advance_lands():
    gate = Gate()
    net = working(gate.function)

    async def go() -> None:
        firing = await NetOperations.fire(net, "Work")
        await gate.entered_by(1)
        gate.open.set()
        await asyncio.wait_for(NetOperations.until_returned(net), 5)
        assert NetOperations.advance(net) == NINE + 5 * MINUTE, "landed at none, its deadline is still due"
        await NetOperations.catch_up(net)
        assert firing.outcome is not None and firing.outcome.landed, "it returned while the clock read an earlier instant"
        assert net.place_named("Out").tokens == [1]

    asyncio.run(go())


def test_an_async_transition_function_that_returns_once_the_clock_reads_its_deadline_fails_though_the_net_looked_after():
    gate = asyncio.Event()

    async def function(x: int) -> int:
        await gate.wait()
        return x

    net = working(function)

    async def go() -> None:
        firing = await NetOperations.fire(net, "Work")
        await turns()
        NetOperations.advance(net)
        gate.set()
        await turns()
        await NetOperations.catch_up(net)
        outcome = firing.outcome
        assert outcome is not None and outcome.kind == "deadline_passed"
        assert outcome.error is not None and isinstance(outcome.error.__cause__, DeadlinePassedError)
        assert outcome.error.__cause__.begun
        assert str(outcome.error.__cause__).endswith(": it ended late, and its result is refused")
        assert net.place_named("Out").tokens == [] and AbandonedFunctions.of(net) == ()

    asyncio.run(go())


def test_an_async_transition_function_still_running_at_its_deadline_is_cancelled():
    async def function(x: int) -> int:
        await asyncio.Event().wait()
        return x

    net = working(function)

    async def go() -> None:
        firing = await NetOperations.fire(net, "Work")
        await turns()
        NetOperations.advance(net)
        await NetOperations.catch_up(net)
        outcome = firing.outcome
        assert outcome is not None and outcome.kind == "deadline_passed"
        assert outcome.error is not None and "its async function was stopped, and nothing runs on" in str(outcome.error.__cause__)

    asyncio.run(go())


@pytest.mark.parametrize("raises", [False, True])
def test_an_inline_transition_function_that_ends_as_the_clock_reads_its_deadline_or_later_fails(raises):
    source = ManualTime(NINE)

    def slow(x: int) -> int:
        source.move_on(6 * MINUTE)
        if raises:
            raise RuntimeError("late and wrong")
        return x

    net = working(slow, Clock.simulated(NINE, rate=1, source=source), inline=True, real_time_limit=600)
    firing = asyncio.run(NetOperations.fire(net, "Work"))
    outcome = firing.outcome
    assert outcome is not None and outcome.kind == "deadline_passed"
    assert outcome.error is not None and isinstance(outcome.error.__cause__, DeadlinePassedError)
    if raises:
        assert isinstance(outcome.error.__cause__.__cause__, RuntimeError)
    assert net.place_named("In").tokens == [1]


async def ended(firing) -> None:
    """Until the function of ``firing``, on its thread, has returned or raised, the net
    not looked at and nothing landed."""
    loop = asyncio.get_running_loop()
    done = loop.create_future()
    if firing._flight.firing_ids.running.wake_on(loop, done):
        await asyncio.wait_for(done, 5)


def test_a_transition_function_on_a_thread_that_raises_once_the_clock_reads_its_deadline_fails_past_it_its_error_the_cause():
    entered, release = threading.Semaphore(0), threading.Event()

    def wrong(x: int) -> int:
        entered.release()
        assert release.wait(5), "the test never let it go"
        raise RuntimeError("late and wrong")

    net = working(wrong)

    async def go() -> None:
        firing = await NetOperations.fire(net, "Work")
        assert await asyncio.to_thread(entered.acquire, True, 5), "the transition function never started"
        assert NetOperations.advance(net) == NINE + 5 * MINUTE
        release.set()
        await ended(firing)
        assert firing.outcome is None, "the net has not looked yet"
        await NetOperations.catch_up(net)
        outcome = firing.outcome
        assert outcome is not None and outcome.kind == "deadline_passed" and outcome.error is not None
        cause = outcome.error.__cause__
        assert isinstance(cause, DeadlinePassedError) and not cause.abandoned, "it had ended: nothing abandoned"
        assert cause.begun and str(cause).endswith(": it failed late"), "it raised: no result to refuse"
        assert isinstance(cause.__cause__, RuntimeError) and str(cause.__cause__) == "late and wrong"
        assert net.place_named("In").tokens == [1] and AbandonedFunctions.of(net) == ()
        [failed] = events(net, Failed)
        assert (failed.kind, failed.abandoned) == ("deadline_passed", False)

    asyncio.run(go())


def test_an_inline_transition_function_that_ends_past_both_limits_is_told_timed_out():
    source = ManualTime(NINE)

    def slow(x: int) -> int:
        source.move_on(11 * MINUTE)  # past its deadline, five minutes, and its real-time limit, ten
        return x

    net = working(slow, Clock.simulated(NINE, rate=1, source=source), inline=True, real_time_limit=600)
    outcome = asyncio.run(NetOperations.fire(net, "Work")).outcome
    assert outcome is not None and outcome.kind == "timed_out" and outcome.error is not None
    assert isinstance(outcome.error.__cause__, TimedOutError), "where one look finds both passed, the real-time limit"


@pytest.mark.parametrize("first", ["real-time limit", "deadline", "both at one look"])
def test_a_firing_with_both_limits_is_ended_by_whichever_is_reached_first(first):
    source = ManualTime(NINE)
    gate = Gate()
    net = working(gate.function, Clock.simulated(NINE, source=source), real_time_limit=10)

    async def go():
        firing = await NetOperations.fire(net, "Work")
        await gate.entered_by(1)
        if first != "deadline":
            source.move_on(11 * SECOND)  # the clock stands still: real time passes, the net's does not
        if first != "real-time limit":
            NetOperations.advance(net)
        await NetOperations.catch_up(net)
        gate.open.set()
        return firing

    firing = asyncio.run(go())
    outcome = firing.outcome
    assert outcome is not None and outcome.error is not None
    if first == "deadline":
        assert outcome.kind == "deadline_passed" and isinstance(outcome.error.__cause__, DeadlinePassedError)
    else:
        assert outcome.kind == "timed_out" and isinstance(outcome.error.__cause__, TimedOutError), (
            "where one look finds both passed, the real-time limit is told"
        )


@pytest.mark.parametrize("mode", MODES)
def test_a_firing_inside_a_net_a_run_steps_into_fails_at_its_deadline(mode):
    gate = Gate()
    inner = working(gate.function, Clock.real())
    outer = NetOperations.build([Place("Dock", Net, [inner], nested=True)], clock=Clock.simulated(NINE))

    async def go() -> None:
        run = asyncio.ensure_future(Runner.run(RunContext(outer, mode=mode)))
        await gate.entered_by(1)
        await turns()
        assert not run.done()
        NetOperations.advance(outer)
        with pytest.raises(TransitionFailedError) as failed:
            await asyncio.wait_for(run, 5)
        cause = failed.value.__cause__
        assert isinstance(cause, DeadlinePassedError) and cause.abandoned, "failed at its deadline, its transition function still held"
        assert inner.place_named("In").tokens == [1]
        gate.open.set()

    asyncio.run(go())


# --- C3: on a clock that moves, a run wakes for the earliest deadline -----------------------------------


@pytest.mark.parametrize("mode", MODES)
def test_on_a_clock_that_moves_a_run_wakes_for_the_earliest_deadline(mode):
    source = ManualTime(NINE)
    gate = Gate()
    net = working(gate.function, Clock.simulated(NINE, rate=1, source=source), deadline=Timings.after(5 * SECOND),
                  real_time_limit=600)

    async def go() -> None:
        run = asyncio.ensure_future(Runner.run(RunContext(net, mode=mode)))
        await gate.entered_by(1)
        await turns()
        assert not run.done()
        source.move_on(5 * SECOND)
        with pytest.raises(TransitionFailedError) as failed:
            await asyncio.wait_for(run, 5)
        cause = failed.value.__cause__
        assert isinstance(cause, DeadlinePassedError) and cause.abandoned, "failed at its deadline, its transition function still held"
        assert NetOperations.now(net) == NINE + 5 * SECOND
        gate.open.set()

    asyncio.run(go())


@pytest.mark.parametrize("moves", [True, False])
def test_a_wait_at_a_transition_function_s_return_wakes_when_the_clock_reads_a_deadline(moves):
    source = ManualTime(NINE)
    gate = Gate()
    net = working(gate.function, Clock.simulated(NINE, rate=1 if moves else 0, source=source), real_time_limit=600)

    async def go() -> None:
        firing = await NetOperations.fire(net, "Work")
        await gate.entered_by(1)
        waiting = asyncio.ensure_future(NetOperations.until_returned(net))
        await turns()
        assert not waiting.done()
        if moves:
            source.move_on(5 * MINUTE)
        else:
            NetOperations.advance(net)
        await asyncio.wait_for(waiting, 5)
        await NetOperations.catch_up(net)
        assert firing.outcome is not None and firing.outcome.kind == "deadline_passed"
        gate.open.set()

    asyncio.run(go())


# --- C4: on a clock that stands still, a deadline is due ------------------------------------------------


def test_on_a_clock_that_stands_still_a_deadline_is_due_and_holds_advance_until_its_firing_has_ended():
    gate = Gate()
    net = working(gate.function)

    async def go() -> None:
        firing = await NetOperations.fire(net, "Work")
        await gate.entered_by(1)
        assert NetOperations.next_due(net) == NINE + 5 * MINUTE
        with pytest.raises(DueFirstError) as past:
            NetOperations.advance(net, by=6 * MINUTE)
        assert (past.value.transition, past.value.due) == ("Work", NINE + 5 * MINUTE)
        assert str(past.value).startswith(
            "advancing the clock is refused: the clock stands still and firing 1 of transition 'Work' of net '#"
        ) and str(past.value).endswith(
            "must land by 2026-12-12T09:05:00.000Z, before that; advance to 2026-12-12T09:05:00.000Z first"
        )
        assert NetOperations.advance(net) == NINE + 5 * MINUTE, "with no instant, to the deadline"
        with pytest.raises(DueFirstError) as reached:
            NetOperations.advance(net, by=SECOND)
        assert str(reached.value).endswith(
            "must land by 2026-12-12T09:05:00.000Z, the clock's reading, and has not ended; a catch-up, a wait, a step "
            "or a fire of the net ends it"
        )
        await NetOperations.catch_up(net)
        assert firing.outcome is not None and firing.outcome.kind == "deadline_passed"
        assert NetOperations.advance(net, by=SECOND) == NINE + 5 * MINUTE + SECOND, "its firing has ended"
        gate.open.set()

    asyncio.run(go())


def test_a_deadline_has_happened_once_its_firing_has_landed():
    gate = Gate()
    net = working(gate.function)

    async def go() -> None:
        firing = await NetOperations.fire(net, "Work")
        await gate.entered_by(1)
        gate.open.set()
        await NetOperations.wait(net, [firing])
        assert NetOperations.next_due(net) is None
        assert NetOperations.advance(net, by=HOUR) == NINE + HOUR

    asyncio.run(go())


@pytest.mark.parametrize("until", [None, NINE + HOUR])
@pytest.mark.parametrize("mode", MODES)
def test_a_run_does_not_end_on_a_firing_in_flight_and_its_deadline_is_reached_only_by_the_holders_advance(mode, until):
    gate = Gate()
    net = working(gate.function)

    async def go() -> None:
        run = asyncio.ensure_future(Runner.run(RunContext(net, mode=mode), until=until))
        await gate.entered_by(1)
        await turns()
        assert not run.done() and NetOperations.now(net) == NINE, "not at rest: the run waits; it moves no clock"
        NetOperations.advance(net)
        with pytest.raises(TransitionFailedError) as failed:
            await asyncio.wait_for(run, 5)
        cause = failed.value.__cause__
        assert isinstance(cause, DeadlinePassedError) and cause.abandoned, "failed at its deadline, its transition function still held"
        assert NetOperations.now(net) == NINE + 5 * MINUTE
        gate.open.set()

    asyncio.run(go())


def test_a_run_given_until_waits_for_a_firing_in_a_net_no_step_enters_and_does_not_advance_to_its_deadline():
    """The program fires the passive net's own ``Work``. The run lands it, so it is not
    at rest while ``Work`` is in flight and moves no clock; only the holder's advance
    reaches the deadline, which fails ``Work`` and ends the run with that failure (since
    2026-12-14; the run ended at once, waiting for the clock)."""
    gate = Gate()
    inner = working(gate.function, Clock.real())
    outer = NetOperations.build([Place("Dock", Net, [inner], nested=True, stepping="passive")],
                                clock=Clock.simulated(NINE))

    async def go() -> None:
        await NetOperations.fire(inner, "Work")  # the program fires the passive net's own
        await gate.entered_by(1)
        run = asyncio.ensure_future(Runner.run(RunContext(outer), until=NINE + HOUR))
        await turns()
        assert not run.done() and NetOperations.now(outer) == NINE, "not at rest: the run waits; it moves no clock"
        NetOperations.advance(outer)
        with pytest.raises(TransitionFailedError) as failed:
            await asyncio.wait_for(run, 5)
        cause = failed.value.__cause__
        assert isinstance(cause, DeadlinePassedError) and cause.abandoned, "failed at its deadline, its transition function still held"
        assert NetOperations.now(outer) == NINE + 5 * MINUTE and inner.place_named("In").tokens == [1]
        gate.open.set()

    asyncio.run(go())


def cloudy(x: int) -> bool:
    return False


def tied(gate: Gate, *kinds: str) -> Net:
    """A net on a clock that stands at nine, with each of ``kinds`` due at 09:05, its
    transitions declared in that order: ``"deadline"``, ``Work``, each of whose firings
    must land within five minutes; ``"recheck"``, ``Look``, which reads the sky again
    after five minutes; ``"due"``, ``Tick``, timed after five minutes."""
    made = {
        "deadline": [Place("In", int, [1, 2]), Place("Out", int), Transition(
            "Work", gate.function, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")],
            net_time_deadline=FIVE_MINUTES, auto_concurrency=2,
        )],
        "recheck": [Place("Sky", int, [1]), Place("Seen", int), Transition(
            "Look", keep, guard=Guards.function(cloudy), inputs=[Arcs.take("x", "Sky")], outputs=[Arcs.output("y", "Seen")],
            reads_external_state=ExternalState(what="the sky", recheck_every=5 * MINUTE),
        )],
        "due": [Place("Bell", int, [1]), Place("Rung", int), Transition(
            "Tick", keep, inputs=[Arcs.take("x", "Bell")], outputs=[Arcs.output("y", "Rung")], timing=FIVE_MINUTES,
        )],
    }
    parts = [made[kind] for kind in dict.fromkeys(kinds)]
    return NetOperations.build(
        [*(part for each in parts for part in each[:2]), *(each[2] for each in parts)], clock=Clock.simulated(NINE),
    )


@pytest.mark.parametrize("kinds, first, said", [
    (("recheck", "due"), "Tick", "transition 'Tick' of net '#{}' is due to fire at 2026-12-12T09:05:00.000Z"),
    (("deadline", "recheck"), "Look", "transition 'Look' of net '#{}' is due to be asked again at"),
    (("deadline", "due"), "Tick", "transition 'Tick' of net '#{}' is due to fire at"),
    (("deadline", "deadline"), "Work", "firing 1 of transition 'Work' of net '#{}' must land by"),
], ids=["a due instant before a recheck", "a recheck before a deadline", "a due instant before a deadline",
        "deadlines by firing id"])
def test_among_equal_instants_in_one_net_due_instants_come_first_then_rechecks_then_deadlines_by_firing_id(
    kinds, first, said,
):
    gate = Gate()
    net = tied(gate, *kinds)

    async def go() -> None:
        firings = [await NetOperations.fire(net, "Work") for _ in range(kinds.count("deadline"))]
        await gate.entered_by(len(firings))
        if "recheck" in kinds:
            TransitionStatuses.of(net, "Look")  # a reading asks it, at nine
        with pytest.raises(DueFirstError) as tie:
            NetOperations.advance(net, by=6 * MINUTE)
        assert (tie.value.transition, tie.value.due) == (first, NINE + 5 * MINUTE)
        assert said.format(net.net_id) in str(tie.value), str(tie.value)
        gate.open.set()
        await NetOperations.wait(net, firings)

    asyncio.run(go())


# --- said, not changed: a net with a firing in flight that enters a tree on another clock ---------------


ENTERING = "the net would go by the clock of the net it enters, which starts every wait in its tree over"


def holding(gate: Gate, reserved: bool) -> Net:
    """A net on a clock of its own, an hour behind, with a firing of ``Work`` in flight,
    held open by ``gate``, or reserved."""
    return working(gate.function, Clock.simulated(NINE - HOUR), waits_for_launch=reserved)


def queued(command) -> asyncio.Queue:
    inbox: asyncio.Queue = asyncio.Queue()
    inbox.put_nowait(command)
    return inbox


@pytest.mark.parametrize("reserved", [False, True], ids=["in flight", "reserved"])
@pytest.mark.parametrize("how", ["put", "replace", "an Extend", "a SetTokens", "a Replace", "a firing's result"])
def test_a_net_with_a_firing_reserved_or_in_flight_does_not_enter_a_tree_on_another_clock(how, reserved):
    """A net with a firing reserved or in flight is refused a new clock (``set_clock``), and
    entering a tree that goes by another clock is refused alike, with nothing changed: a
    put, a replacement, the program's ``Extend`` and ``SetTokens``, and a firing's result
    that would bring it in. Its firing keeps going by its own clock."""
    gate = Gate()
    inner = holding(gate, reserved)
    outer = NetOperations.build([
        Place("Dock", Net, [NetOperations.build([])] if how in ("replace", "a SetTokens", "a Replace") else [],
              nested=True, port=True),
        Place("Hand", int, [1] if how == "a firing's result" else []),
        Transition("Bring", lambda x: inner, inputs=[Arcs.take("x", "Hand")], outputs=[Arcs.output("y", "Dock")],
                   inline=True),
    ], clock=Clock.simulated(NINE + HOUR), record_events=True)

    async def go() -> None:
        firing = await NetOperations.fire(inner, "Work")
        if not reserved:
            await gate.entered_by(1)
        with pytest.raises(HeldByFiringError, match="a new clock starts every wait in the tree over"):
            NetOperations.set_clock(inner, Clock.simulated(NINE + HOUR))
        outer.drain_events()
        before = (list(outer.place_named("Dock").tokens), list(outer.place_named("Hand").tokens))
        if how == "a firing's result":
            brought = await NetOperations.fire(outer, "Bring")
            assert brought.outcome is not None and brought.outcome.kind == "result"
            cause = brought.outcome.error.__cause__
            assert isinstance(cause, HeldByFiringError) and ENTERING in str(cause)
        else:
            with pytest.raises(HeldByFiringError, match=ENTERING) as refused:
                if how == "put":
                    NestedNets.put(outer, "Dock", [inner])
                elif how == "replace":
                    [token_id] = outer.place_named("Dock")._token_ids
                    NestedNets.replace(outer, "Dock", token_id, inner)
                elif how == "a Replace":
                    [token_id] = outer.place_named("Dock")._token_ids
                    Runner.drain_inbox(RunContext(net=outer, inbox=queued(Replace("Dock", token_id, inner)), strict=True))
                else:
                    command = (Extend if how == "an Extend" else SetTokens)("Dock", [inner])
                    Runner.drain_inbox(RunContext(net=outer, inbox=queued(command), strict=True))
            assert "a firing of its transition 'Work'" in str(refused.value)
            assert refusals_told(outer) == ([] if how in ("put", "replace") else [refused.value]), "nothing else told"
        assert (list(outer.place_named("Dock").tokens), list(outer.place_named("Hand").tokens)) == before
        assert NetOperations.now(inner) == NINE - HOUR, "it goes by its own clock still"
        if reserved:
            await NetOperations.cancel_in_flight(inner)
        else:
            gate.open.set()
            await NetOperations.wait(inner, [firing])

    asyncio.run(go())


@pytest.mark.parametrize("how", ["an Extend", "a SetTokens"])
def test_the_programs_command_that_would_bring_such_a_net_in_is_dropped_and_logged_when_not_strict(how, caplog):
    gate = Gate()
    inner = holding(gate, reserved=True)
    outer = NetOperations.build([Place("Dock", Net, [], nested=True, port=True)], clock=Clock.simulated(NINE + HOUR))

    async def go() -> None:
        await NetOperations.fire(inner, "Work")
        command = (Extend if how == "an Extend" else SetTokens)("Dock", [inner])
        assert Runner.drain_inbox(RunContext(net=outer, inbox=queued(command))) == 0, "not applied"
        assert not outer.place_named("Dock").tokens and NetOperations.now(inner) == NINE - HOUR
        assert any(ENTERING in record.getMessage() for record in caplog.records), "logged"
        await NetOperations.cancel_in_flight(inner)

    asyncio.run(go())


class Box:
    """A token that carries a net."""

    def __init__(self, net: Net) -> None:
        self.net = net

    def __petritype_nets__(self) -> dict[str, Net]:
        return {"net": self.net}


FUNCTION_WRITES = {
    "a put": lambda net, inner: NestedNets.put(net, "Dock", [inner]),
    "an Extend": lambda net, inner: Runner.drain_inbox(
        RunContext(net=net, inbox=queued(Extend("Dock", [inner])), strict=True)),
    "a SetTokens": lambda net, inner: Runner.drain_inbox(
        RunContext(net=net, inbox=queued(SetTokens("Dock", [inner])), strict=True)),
}


@pytest.mark.parametrize("reserved", [False, True], ids=["in flight", "reserved"])
@pytest.mark.parametrize("write", FUNCTION_WRITES)
def test_a_transition_function_that_writes_such_a_net_into_the_net_its_token_carries_is_refused_and_its_firing_fails(write, reserved):
    """A transition function's write of a net with a firing reserved or in flight, on
    another clock, into the net its token carries is refused as a put from outside is; its
    firing fails though the transition function caught the refusal, its token back, and
    the net keeps its own clock."""
    gate = Gate()
    inner = holding(gate, reserved)
    carried = NetOperations.build([Place("Dock", Net, [], nested=True, port=True)])
    caught: list[BaseException] = []

    def load(box: Box) -> Box:
        try:
            FUNCTION_WRITES[write](box.net, inner)
        except HeldByFiringError as refusal:
            caught.append(refusal)
        return box

    outer = NetOperations.build([
        Place("Depot", Box, [Box(carried)], nested=True, stepping="passive"),
        Place("Away", Box, [], nested=True, stepping="passive"),
        Transition("Load", load, inputs=[Arcs.take("box", "Depot", reaches=("Dock",))],
                   outputs=[Arcs.output("box", "Away")]),
    ], clock=Clock.simulated(NINE + HOUR))

    async def go() -> None:
        firing = await NetOperations.fire(inner, "Work")
        if not reserved:
            await gate.entered_by(1)
        loading = await NetOperations.fire(outer, "Load")
        await NetOperations.wait(outer, [loading])
        [refusal] = caught
        assert ENTERING in str(refusal) and "a firing of its transition 'Work'" in str(refusal), str(refusal)
        outcome = loading.outcome
        assert outcome is not None and not outcome.landed and outcome.error is not None
        assert outcome.kind == "transition_function", "a refused write fails the firing as a transition function's failure"
        assert outcome.error.__cause__ is refusal, "the firing fails though the transition function caught the refusal"
        assert [box.net for box in outer.place_named("Depot").tokens] == [carried], "its token back"
        assert not outer.place_named("Away").tokens and not carried.place_named("Dock").tokens
        assert NetOperations.now(inner) == NINE - HOUR, "it goes by its own clock still"
        if reserved:
            await NetOperations.cancel_in_flight(inner)
        else:
            gate.open.set()
            await NetOperations.wait(inner, [firing])

    asyncio.run(go())


@pytest.mark.parametrize("reserved", [False, True], ids=["in flight", "reserved"])
@pytest.mark.parametrize("how", ["a subnet", "a seeded token"])
def test_a_net_with_a_firing_reserved_or_in_flight_is_not_built_into_a_net(how, reserved):
    """A net built goes by a clock of its own, so a subnet, or a net a seeded token carries,
    with a firing reserved or in flight is refused, with the build's error, and nothing is made."""
    gate = Gate()
    inner = holding(gate, reserved)

    async def go() -> None:
        await NetOperations.fire(inner, "Work")
        if not reserved:
            await gate.entered_by(1)
        with pytest.raises(ValueError, match="cannot be built in: a firing of its transition 'Work'"):
            NetOperations.build([
                SubnetPlace("Bay", inner) if how == "a subnet" else Place("Dock", Net, [inner], nested=True),
            ])
        assert Containment.around(inner) is None and NetOperations.now(inner) == NINE - HOUR
        if reserved:
            await NetOperations.cancel_in_flight(inner)
        else:
            gate.open.set()
            await NetOperations.wait(inner, [])

    asyncio.run(go())


def test_a_net_with_a_firing_in_flight_enters_a_tree_that_goes_by_its_clock():
    """A net that left a tree goes by that tree's clock until it next moves, so it may come
    back with a firing in flight: no wait starts over, and its deadline stands."""
    gate = Gate()
    inner = working(gate.function)
    outer = NetOperations.build([Place("Dock", Net, [inner], nested=True, port=True)], clock=Clock.simulated(NINE))

    async def go() -> None:
        [taken] = NestedNets.take(outer, "Dock")
        assert taken is inner
        firing = await NetOperations.fire(inner, "Work")
        await gate.entered_by(1)
        NestedNets.put(outer, "Dock", [inner])
        assert firing.deadline_at == NINE + 5 * MINUTE and NetOperations.next_due(outer) == NINE + 5 * MINUTE
        gate.open.set()
        await NetOperations.wait(inner, [firing])
        assert firing.outcome is not None and firing.outcome.landed

    asyncio.run(go())


# --- the protocol runner tells a deadline passed as itself -----------------------------------------------


def test_the_runner_tells_a_firing_past_its_deadline_as_deadline_passed():
    from tests.test_runner_owner import Harness, result

    gate, begun = threading.Event(), threading.Event()

    def slow(x: int) -> int:
        begun.set()
        assert gate.wait(5), "the test never opened the gate"
        return x

    @petri_net(name="within_five")
    def factory() -> Net:
        return NetOperations.build([
            Place("In", int, [1]), Place("Out", int),
            Transition("Work", slow, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")],
                       net_time_deadline=FIVE_MINUTES, real_time_limit=600),
        ])

    async def go() -> None:
        source = ManualTime(NINE)
        h = Harness(factory, real_time=source)
        await h.loaded("within_five")
        await h.send("fire", land=False)
        assert await asyncio.to_thread(begun.wait, 5), "the transition function began"
        source.move_on(5 * MINUTE)  # the loaded net's clock, real, reads its deadline; its real-time limit is far
        lines = await h.land()
        [failed] = [line for line in lines if line.get("method") == "failed"]
        assert failed["params"]["kind"] == "deadline_passed" and failed["params"]["abandoned"] is True
        [entry] = result(await h.send("get_state"))["abandoned"]
        assert entry["kind"] == "deadline_passed"
        gate.set()
        await h.returned()

    asyncio.run(go())
