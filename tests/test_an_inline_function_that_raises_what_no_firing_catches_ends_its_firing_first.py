"""An inline transition function that raises what no firing catches (``SystemExit``,
``KeyboardInterrupt``, a cancellation, a ``BaseException`` of the designer's own) has its
firing ended before the error leaves the call, as a landing ends a firing whose function
on a thread raised the same: ``Failed`` of kind ``"cancelled"``, in the error's own words,
its tokens back, nothing left in flight or abandoned, and no try after it. The error
still leaves the call, a fire, a step or a run, since the program must see it; a run ends
with it. Past its limit it is told after the limit, as any failure of the function's own
is. So in a net a token carries and in a subnet. What an observer raised as its launch, or
its failure, was told goes with the error as a note.

Before, the firing stayed in flight with its tokens taken, only ``Launched`` told, and no
later call landed it.

Each test catches the error it makes a function raise, so that the test run goes on.
Time passes only when a source moved by hand is moved."""

import asyncio
import datetime
from typing import Any, Callable, Optional

import pytest

from petritype import (
    Arcs, Clock, ExecutionMode, Failed, FiringCounts, Launched, ManualTime, Nested, Net, NetOperations,
    Place, Placement, RunContext, Runner, SubnetPlace, Timings, Transition, TryFailed, TryLaunched,
)
from petritype.core.net_components import AbandonedFunctions

NINE = datetime.datetime(2026, 12, 12, 9, tzinfo=datetime.timezone.utc)
MINUTE = datetime.timedelta(minutes=1)


class Halt(BaseException):
    """A designer's own error that no firing catches."""


class Declined(Exception):
    """A try that fails, which another try follows."""


UNCAUGHT: dict[str, Callable[[str], BaseException]] = {
    "exits": lambda pot: SystemExit(f"{pot}: the kiln was switched off"),
    "is_interrupted": lambda pot: KeyboardInterrupt(f"{pot}: the potter pressed ctrl-c"),
    "halts": lambda pot: Halt(f"{pot}: the potter halted the kiln"),
    "cancels_itself": lambda pot: asyncio.CancelledError(f"{pot}: the potter cancelled the firing"),
}


def words(error: BaseException) -> str:
    return f"{type(error).__name__}: {error}"


class Kiln:
    """``Rack -(Dry)-> Shelf``, one teapot on the rack, ``Dry`` inline. Its function
    raises what ``ends`` says (``UNCAUGHT``) on the call ``raises_on``, a ``Declined``
    on each call before it, and shelves the pot on each call after it; with
    ``past``, it first moves real time, ``source``, past the limit. With ``places``, the
    function returns and its placement function raises instead."""

    def __init__(
        self, ends: str = "exits", *, raises_on: int = 1, tries: int = 1, limit: str = "timed_out",
        past: bool = False, places: bool = False, template: Optional[str] = None,
    ) -> None:
        self.ends, self.raises_on, self.past, self.places = ends, raises_on, past, places
        self.calls = 0
        self.source = ManualTime(NINE)
        self.moved = datetime.timedelta(seconds=1) if limit == "timed_out" else 6 * MINUTE
        limits: dict[str, Any] = {"real_time_limit": 0.03} if limit == "timed_out" else {
            "real_time_limit": 600, "net_time_deadline": Timings.after(5 * MINUTE),
        }
        if tries > 1:
            limits.update(tries=tries, wait_between_tries=Timings.after(datetime.timedelta(0)))
        self.net: Net = NetOperations.build([
            Place("Rack", str, ["Teapot"]), Place("Shelf", str),
            Transition(
                "Dry", self.dry, inline=True, placement_function=self.place if places else None,
                inputs=[Arcs.take("pot", "Rack")], outputs=[Arcs.output("pot", "Shelf")], **limits,
            ),
        ], record_events=True, exposed=True, template=template, clock=(
            Clock.real(self.source) if limit == "timed_out" else Clock.simulated(NINE, rate=1, source=self.source)
        ))

    def error(self) -> BaseException:
        return UNCAUGHT[self.ends]("Teapot")

    def dry(self, pot: str) -> str:
        self.calls += 1
        if self.calls < self.raises_on:
            raise Declined(f"{pot} declined")
        if self.calls == self.raises_on:
            if self.past:
                self.source.move_on(self.moved)
            if not self.places:
                raise UNCAUGHT[self.ends](pot)
        return pot

    def place(self, pot: str) -> Placement:
        if self.calls == self.raises_on:
            raise UNCAUGHT[self.ends](pot)
        return Placement([("pot", pot)])


async def raised_by(call: Any) -> BaseException:
    """What ``call``, a coroutine, raised: what the function raised goes on out of it."""
    try:
        await call
    except BaseException as error:  # the function's own error, caught so that the test run goes on
        return error
    raise AssertionError("the call raised nothing")


def told(net: Net) -> list:
    """What the net told of ``Dry``, nested events unwrapped."""
    return [
        event.event if isinstance(event, Nested) else event for event in net.drain_events()
        if isinstance(event.event if isinstance(event, Nested) else event, (Launched, TryFailed, TryLaunched, Failed))
    ]


def ended(kiln: Kiln, net: Optional[Net] = None) -> Failed:
    """The firing has ended, its ``Failed`` told after its ``Launched`` and nothing else
    of it: nothing in flight or abandoned, the teapot back on the rack, the firing
    counted failed."""
    events = told(net if net is not None else kiln.net)
    assert [type(event).__name__ for event in events] == ["Launched", "Failed"], "ended, not left in flight"
    failed = events[-1]
    assert not failed.abandoned
    assert NetOperations.firings_in_flight(kiln.net) == () and AbandonedFunctions.of(kiln.net) == ()
    assert kiln.net.place("Rack").tokens == ["Teapot"] and kiln.net.place("Shelf").tokens == []
    counts = FiringCounts.of_transition(kiln.net, "Dry")
    assert (counts.launched, counts.landed, counts.failed) == (1, 0, 1)
    return failed


async def goes_on(kiln: Kiln) -> None:
    """Nothing is stuck: a later fire lands."""
    firing = await NetOperations.fire(kiln.net, "Dry", wait=True)
    assert firing is not None and firing.outcome is not None and firing.outcome.landed
    assert kiln.net.place("Shelf").tokens == ["Teapot"]


CALLS: dict[str, Callable[[Net], Any]] = {
    "named_fire": lambda net: NetOperations.fire(net, "Dry"),
    "fire": lambda net: NetOperations.fire(net),
    "step": lambda net: NetOperations.step(net),
    "sequential_run": lambda net: Runner.run(RunContext(net=net, mode=ExecutionMode.SEQUENTIAL)),
    "concurrent_run": lambda net: Runner.run(RunContext(net=net, mode=ExecutionMode.CONCURRENT)),
}


@pytest.mark.parametrize("call", list(CALLS))
@pytest.mark.parametrize("ends", list(UNCAUGHT))
def test_its_firing_ends_before_the_error_leaves_the_call(ends: str, call: str):
    """The firing fails as cancelled in the error's own words, as a landing tells the
    same error of a function on a thread, and the error leaves the call unchanged: a
    run ends with it."""
    kiln = Kiln(ends)

    async def go() -> BaseException:
        raised = await raised_by(CALLS[call](kiln.net))
        failed = ended(kiln)
        assert (failed.kind, failed.error) == ("cancelled", words(kiln.error()))
        await goes_on(kiln)
        return raised

    raised = asyncio.run(go())
    assert type(raised) is type(kiln.error()) and str(raised) == str(kiln.error()), "the function's own error"


@pytest.mark.parametrize("ends", ["exits", "cancels_itself"])
@pytest.mark.parametrize("limit", ["timed_out", "deadline_passed"])
def test_past_its_limit_it_is_told_after_the_limit(ends: str, limit: str):
    """It ends past its limit: the limit leads, saying it failed late, and what the
    function raised follows and is the limit error's cause, as for a function on a
    thread. A cancellation an inline function raises is its own, as on a thread."""
    kiln = Kiln(ends, past=True, limit=limit)

    async def go() -> None:
        await raised_by(NetOperations.fire(kiln.net, "Dry"))

    asyncio.run(go())
    failed = ended(kiln)
    assert failed.kind == limit
    first, then = failed.error.split("; then ")
    assert first.endswith(": it failed late") and then == f"its transition function failed: {words(kiln.error())}"


def test_its_placement_function_that_raises_ends_its_firing_too():
    kiln = Kiln("exits", places=True)

    async def go() -> BaseException:
        raised = await raised_by(NetOperations.fire(kiln.net, "Dry"))
        failed = ended(kiln)
        assert (failed.kind, failed.error) == ("cancelled", words(kiln.error()))
        await goes_on(kiln)
        return raised

    assert isinstance(asyncio.run(go()), SystemExit)


def test_an_observer_that_raises_as_the_failure_is_told_is_noted_on_the_error():
    """The error still leaves the call; what the observer raised goes with it as a note,
    as on any error that leaves a change."""
    kiln = Kiln("exits")

    def fail_at_the_failure(event: Any, _path: Any, _net: Any) -> None:
        if isinstance(event, Failed):
            raise KeyError("seen")

    NetOperations.observe(kiln.net, fail_at_the_failure, stop_on_failure=True)

    async def go() -> BaseException:
        return await raised_by(NetOperations.fire(kiln.net, "Dry"))

    raised = asyncio.run(go())
    assert isinstance(raised, SystemExit)
    assert raised.__notes__ == ["petritype: an observer raised too: KeyError: 'seen'"]
    ended(kiln)


def at_the(*kinds: type) -> Callable[[Any, Any, Any], None]:
    """An observer that raises as each event of ``kinds`` is told, naming it."""
    def observer(event: Any, _path: Any, _net: Any) -> None:
        if isinstance(event, kinds):
            raise KeyError(f"seen {type(event).__name__}")

    return observer


LAUNCHES: dict[str, Callable[[Net], Any]] = {
    **CALLS,
    "launch": lambda net: NetOperations.launch(net, "Dry"),
}


@pytest.mark.parametrize("call", list(LAUNCHES))
def test_an_observer_that_raises_as_its_launch_is_told_is_noted_on_the_error(call: str):
    """An observer raises as the launch is told, which the call would raise once the
    launch is whole; the function then raises what no firing catches, which leaves the
    call first: what the observer raised goes with it as a note, as one raised as the
    failure is told does, the launch's first. A launch of a reserved firing too. It
    was only logged."""
    kiln = Kiln("exits")
    if call == "launch":
        kiln.net = NetOperations.build([
            Place("Rack", str, ["Teapot"]), Place("Shelf", str),
            Transition("Dry", kiln.dry, inline=True, waits_for_launch=True, inputs=[Arcs.take("pot", "Rack")],
                       outputs=[Arcs.output("pot", "Shelf")]),
        ], record_events=True, exposed=True)
    NetOperations.observe(kiln.net, at_the(Launched, Failed), stop_on_failure=True)

    async def go() -> BaseException:
        if call == "launch":
            assert await NetOperations.fire(kiln.net, "Dry") is not None  # reserved
            kiln.net.drain_events()
        return await raised_by(LAUNCHES[call](kiln.net))

    raised = asyncio.run(go())
    assert type(raised) is SystemExit and str(raised) == str(kiln.error())
    assert raised.__notes__ == [
        "petritype: an observer raised too: KeyError: 'seen Launched'",
        "petritype: an observer raised too: KeyError: 'seen Failed'",
    ]
    ended(kiln)


def test_an_observer_that_raises_as_a_later_try_launches_is_noted_on_the_error():
    """The first try is declined; an observer raises as the second is told launched, and
    the second raises what no firing catches: the note goes with the error."""
    kiln = Kiln("exits", raises_on=2, tries=2)
    NetOperations.observe(kiln.net, at_the(TryLaunched), stop_on_failure=True)

    async def go() -> BaseException:
        return await raised_by(NetOperations.fire(kiln.net, "Dry"))

    raised = asyncio.run(go())
    assert type(raised) is SystemExit
    assert raised.__notes__ == ["petritype: an observer raised too: KeyError: 'seen TryLaunched'"]
    assert [type(event).__name__ for event in told(kiln.net)] == ["Launched", "TryFailed", "TryLaunched", "Failed"]


def test_no_try_follows_it():
    kiln = Kiln("exits", tries=2)

    async def go() -> None:
        await raised_by(NetOperations.fire(kiln.net, "Dry"))
        failed = ended(kiln)
        assert (failed.kind, failed.error) == ("cancelled", words(kiln.error()))
        assert kiln.calls == 1, "no second try"

    asyncio.run(go())


def test_a_later_try_that_raises_it_ends_its_firing_before_the_error_leaves_the_call():
    """The first try is declined and the second, due at once, launched by the same fire,
    raises what no firing catches: the firing fails as cancelled, after its tries."""
    kiln = Kiln("exits", raises_on=2, tries=2)

    async def go() -> list:
        raised = await raised_by(NetOperations.fire(kiln.net, "Dry"))
        assert isinstance(raised, SystemExit)
        return told(kiln.net)

    events = asyncio.run(go())
    assert [type(event).__name__ for event in events] == ["Launched", "TryFailed", "TryLaunched", "Failed"]
    failed = events[-1]
    assert (failed.kind, failed.error, failed.abandoned) == ("cancelled", words(kiln.error()), False)
    assert NetOperations.firings_in_flight(kiln.net) == () and kiln.net.place("Rack").tokens == ["Teapot"]


def carried(kiln: Kiln) -> Net:
    """A net whose place holds the kiln's net in a token."""
    return NetOperations.build([Place("Kilns", Net, [kiln.net], nested=True)], template="Pottery", exposed=True,
                               record_events=True)


def as_subnet(kiln: Kiln) -> Net:
    """A net whose subnet place is the kiln's net."""
    return NetOperations.build([SubnetPlace("Kiln", kiln.net)], template="Pottery", exposed=True, record_events=True)


@pytest.mark.parametrize("call", ["fire", "sequential_run", "concurrent_run"])
@pytest.mark.parametrize("inside", [carried, as_subnet], ids=["carried", "subnet"])
def test_in_a_net_inside_its_firing_ends_before_the_error_leaves_the_call(
    inside: Callable[[Kiln], Net], call: str,
):
    """The net around fires, or runs, and its deep step fires ``Dry`` inside: the inner
    firing ends there before the error leaves, told in the net around's record too."""
    kiln = Kiln("exits", template="Kiln")
    pottery = inside(kiln)

    async def go() -> BaseException:
        return await raised_by(CALLS[call](pottery))

    raised = asyncio.run(go())
    assert isinstance(raised, SystemExit)
    failed = ended(kiln, pottery)
    assert (failed.kind, failed.error) == ("cancelled", words(kiln.error()))
    assert all(not NetOperations.firings_in_flight(each) for each in (pottery, kiln.net))
