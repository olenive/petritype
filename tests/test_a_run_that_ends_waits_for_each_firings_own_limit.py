"""A concurrent run that is ending waits for each firing in flight to land or to
reach its own real-time limit, and no longer: an error, a failed firing's
included, and a stop let the firings in flight land; a cancellation from outside
cancels them at once. A transition function that does not stop when it is
cancelled, one that catches its cancellation and carries on or whose cleanup
takes longer than a turn of the loop, is abandoned, named in a note, and the run
ends without it; the net launches nothing until it returns. Real time is moved by
hand, and a cleanup ends when the test lets it."""

import asyncio
import datetime
import logging

import pytest
from pydantic import ValidationError

from petritype import (
    Arcs,
    Clock,
    ExecutionMode,
    FiringCounts,
    FunctionReturned,
    FunctionStillRunningError,
    ManualTime,
    Net,
    NetOperations,
    PetritypeError,
    Place,
    RunContext,
    Runner,
    TimedOutError,
    Transition,
    TransitionFailedError,
)
from petritype.core.net_components import AbandonedFunctions
from firing_helpers import run_one, until


LIMIT = 5.0
NINE = datetime.datetime(2026, 12, 24, 9, tzinfo=datetime.timezone.utc)


class Functions:
    """The transition functions of one net: ``Stubborn`` catches its cancellation
    and carries on until ``release`` is set; ``Tidy``, cancelled, cleans up until
    ``cleaned`` is set, and then stops; ``Fail`` raises once the other two have started."""

    def __init__(self):
        self.release = asyncio.Event()
        self.cleaned = asyncio.Event()
        self.started = {"Stubborn": asyncio.Event(), "Tidy": asyncio.Event()}
        self.tidied = False

    async def stubborn(self, x: int) -> int:
        self.started["Stubborn"].set()
        while not self.release.is_set():
            try:
                await self.release.wait()
            except asyncio.CancelledError:
                pass
        return x

    async def tidy(self, x: int) -> int:
        self.started["Tidy"].set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            await self.cleaned.wait()
            self.tidied = True
            raise
        return x

    async def fail(self, x: int) -> int:
        for started in self.started.values():
            await started.wait()
        raise RuntimeError("boom")


def build_net(functions: Functions, transitions: tuple[str, ...], **settings) -> Net:
    by_name = {"Stubborn": functions.stubborn, "Tidy": functions.tidy, "Fail": functions.fail}
    for name in functions.started:
        if name not in transitions:
            functions.started[name].set()
    parts: list = [Place("Out", int)]
    for name in transitions:
        parts += [
            Place(f"In {name}", int, [1]),
            Transition(
                name, by_name[name],
                inputs=[Arcs.take("x", f"In {name}")],
                outputs=[Arcs.output("out", "Out")],
            ),
        ]
    return NetOperations.build(parts, record_events=True, **settings)


def warnings_of(caplog) -> list[str]:
    return [record.getMessage() for record in caplog.records if record.levelno == logging.WARNING]


def abandoned(net: Net) -> list[str]:
    return [found.transition for found in AbandonedFunctions.of(net)]


def returned(net: Net) -> list[FunctionReturned]:
    return [event for event in net.drain_events() if isinstance(event, FunctionReturned)]


@pytest.mark.asyncio
async def test_a_failure_beside_a_transition_function_that_will_not_stop_surfaces_at_its_limit_and_names_it(caplog):
    """The failure lets ``Stubborn`` land until its own limit, then it fails as timed
    out and, not stopping, is abandoned. One wait, the limit's: the run ends once real
    time has come to it, and it moves no further."""
    functions, source = Functions(), ManualTime(NINE)
    net = build_net(functions, ("Stubborn", "Fail"), real_time_limit=LIMIT, clock=Clock.real(source))
    with caplog.at_level(logging.WARNING, logger="petritype.runtime"):
        run = asyncio.ensure_future(Runner.run_to_completion(RunContext(net=net, mode=ExecutionMode.CONCURRENT)))
        await until(lambda: FiringCounts.of_transition(net, "Fail").failed == 1)
        source.move_on(datetime.timedelta(seconds=LIMIT / 2))
        await _loop_turns()
        assert not run.done(), "it waits for Stubborn's limit"
        source.move_on(datetime.timedelta(seconds=LIMIT / 2))
        with pytest.raises(TransitionFailedError) as raised:
            await asyncio.wait_for(run, timeout=5.0)

    assert raised.value.transition_name == "Fail"
    [not_landed] = raised.value.__notes__
    assert "Stubborn" in not_landed and "failed as it landed" in not_landed and "abandoned" in not_landed
    assert warnings_of(caplog) == []
    assert net.in_flight == set()
    assert abandoned(net) == ["Stubborn"]
    with pytest.raises(FunctionStillRunningError):
        await Runner.run(RunContext(net=net, mode=ExecutionMode.CONCURRENT))
    functions.release.set()
    await _turns(net)
    assert abandoned(net) == [] and returned(net) == [FunctionReturned(firing=1, transition="Stubborn")]
    assert net.place("Out").tokens == [], "what a transition function let go of returns goes nowhere"


@pytest.mark.asyncio
async def test_a_stopped_run_whose_transition_function_will_not_stop_raises_its_failure_at_its_limit():
    """A stop waits for the firing in flight to its limit, where it fails as timed
    out and is abandoned; the run raises that failure."""
    functions, source = Functions(), ManualTime(NINE)
    net = build_net(functions, ("Stubborn",), real_time_limit=LIMIT, clock=Clock.real(source))
    stop = asyncio.Event()
    run = asyncio.ensure_future(Runner.run_indefinitely(
        RunContext(net=net, mode=ExecutionMode.CONCURRENT, stop=stop),
    ))
    await asyncio.wait_for(functions.started["Stubborn"].wait(), timeout=5.0)
    stop.set()
    await _loop_turns()
    assert not run.done(), "a stop waits for the firing in flight"
    source.move_on(datetime.timedelta(seconds=LIMIT))
    with pytest.raises(TransitionFailedError) as raised:
        await asyncio.wait_for(run, timeout=5.0)
    cause = raised.value.__cause__
    assert isinstance(cause, TimedOutError) and cause.abandoned and cause.limit == LIMIT
    assert isinstance(cause, PetritypeError) and isinstance(cause, TimeoutError)
    assert net.in_flight == set() and abandoned(net) == ["Stubborn"]
    functions.release.set()
    await _turns(net)
    assert abandoned(net) == []
    assert net.place("Out").tokens == [], "what a transition function let go of returns goes nowhere"


@pytest.mark.asyncio
async def test_cleanup_longer_than_a_turn_of_the_loop_is_not_waited_for_but_holds_the_net(caplog):
    """A stop lets ``Tidy`` run to its limit, where it is cancelled; its cleanup
    outlasts the one turn of the loop it is given, so it is abandoned, nothing is
    logged, and the net launches nothing until the cleanup ends."""
    functions, source = Functions(), ManualTime(NINE)
    net = build_net(functions, ("Tidy",), real_time_limit=LIMIT, clock=Clock.real(source))
    stop = asyncio.Event()
    with caplog.at_level(logging.WARNING, logger="petritype.runtime"):
        run = asyncio.ensure_future(Runner.run_indefinitely(
            RunContext(net=net, mode=ExecutionMode.CONCURRENT, stop=stop),
        ))
        await asyncio.wait_for(functions.started["Tidy"].wait(), timeout=5.0)
        stop.set()
        source.move_on(datetime.timedelta(seconds=LIMIT))
        with pytest.raises(TransitionFailedError):
            await asyncio.wait_for(run, timeout=5.0)
    assert not functions.tidied, "the run waited for the cleanup"
    assert abandoned(net) == ["Tidy"]
    with pytest.raises(FunctionStillRunningError):
        await run_one(RunContext(net=net))
    functions.cleaned.set()
    await _turns(net)
    assert functions.tidied
    assert abandoned(net) == [] and returned(net) == [FunctionReturned(firing=1, transition="Tidy")]
    assert warnings_of(caplog) == []


async def _turns(net: Net) -> None:
    """A few turns of the loop, for a released transition function to return, then a
    call on the net, which tells its return."""
    await _loop_turns()
    await NetOperations.catch_up(net)


async def _loop_turns() -> None:
    for _ in range(50):
        await asyncio.sleep(0)


@pytest.mark.asyncio
async def test_a_cancelled_run_lets_go_of_a_transition_function_at_once_however_long_its_cleanup():
    """A cancellation cancels the transition function and gives it a turn of the
    loop; a cleanup that takes longer is not waited for, and the transition function
    is abandoned until it ends."""
    functions = Functions()
    net = build_net(functions, ("Tidy",))
    run = asyncio.ensure_future(Runner.run_to_completion(RunContext(net=net, mode=ExecutionMode.CONCURRENT)))
    await asyncio.wait_for(functions.started["Tidy"].wait(), timeout=5.0)
    run.cancel()
    with pytest.raises(asyncio.CancelledError) as raised:
        await asyncio.wait_for(run, timeout=5.0)
    assert functions.tidied is False and abandoned(net) == ["Tidy"]
    assert "Tidy" in raised.value.__notes__[0]
    functions.cleaned.set()  # the transition function let go of finishes its cleanup
    await _turns(net)
    assert functions.tidied
    assert abandoned(net) == []


def test_the_limit_is_five_minutes_unless_the_net_says_otherwise_and_is_above_zero_and_finite():
    functions = Functions()
    assert build_net(functions, ("Fail",)).real_time_limit == 300.0
    assert build_net(functions, ("Fail",), real_time_limit=12).real_time_limit == 12.0
    for refused in (None, -1, 0, float("inf"), float("nan"), True):
        with pytest.raises(ValidationError, match="real_time_limit"):
            build_net(functions, ("Fail",), real_time_limit=refused)
