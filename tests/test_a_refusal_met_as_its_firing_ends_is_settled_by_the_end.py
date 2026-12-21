"""A refusal a running transition function, or its placement function, meets as its
firing ends is settled by the moment its firing ends: the end takes the lock the
refusal is kept under. One kept before the firing ended is read as it ends and told after
the cancel or the limit, the earlier of the function's failures; one met once the firing
has ended is kept nowhere, so the firing is told without it and nothing is left on it for
a later reader, a later try among them, to take for its own. The function is raised the
same refusal either way, for its act's own fault, never one for a firing that has ended.

Each of the places a refusal is kept: a write refused in a carried net
(``EncapsulatedNets.note``), a write and a reading of the function's own tree
(``ensure_may_change``, ``ensure_may_read``), and a placement function's write and
reading (``Questions.ensure_none_asked``, ``ensure_may_read``).

The function, on a thread, is held where its check that its firing has not ended is
behind it and the refusal is not yet kept (as the refusal is made), while the end
happens: wholly, or up to where it reads what the firing keeps. Or it keeps the refusal
while the end is held just before it ends the firing. Time passes only when a source moved
by hand is moved."""

import asyncio
import datetime
import threading
from typing import Any, Callable, Optional

import pytest

from petritype import (
    Arcs, Clock, EncapsulatedNetError, Failed, Firing, FunctionReturned, ManualTime, Net, NestedNets, NetOperations,
    NotCarriedError, PassOn, Place, Placement, ReadOnlyError, Timings, Transition,
)
from petritype.core.net_components import AbandonedFunctions, EncapsulatedNets, _Refusals

NINE = datetime.datetime(2026, 12, 12, 9, tzinfo=datetime.timezone.utc)
PAST_THE_LIMIT = datetime.timedelta(seconds=1)
CANCELLED = "CancelledError: the firing was cancelled before it landed"

# Each act, refused: the refusal it is raised, the function that met it, and how the refusal is made.
ACTS: dict[str, tuple[type, str, str]] = {
    "writes_a_carried_net": (EncapsulatedNetError, "transition", "encapsulated_net"),
    "writes_its_own_tree": (ReadOnlyError, "transition", "read_only"),
    "reads_its_own_tree": (NotCarriedError, "transition", "not_carried"),
    "places_and_writes": (ReadOnlyError, "placement", "read_only"),
    "places_and_reads": (NotCarriedError, "placement", "not_carried"),
}


def unit() -> Net:
    """A unit, encapsulated: ``Orders In``, a port, and ``Notes``, which is no port."""
    return NetOperations.build([Place("Orders In", str, ["Order"], port=True), Place("Notes", str)], template="Unit")


class Writer:
    """``Field -(File)-> Field``, ``Field`` holding a unit, and ``Shelf``. ``File``
    runs on a thread with ``tries``, its real-time limit 0.03 s on a clock read from
    ``source``, moved by hand; it takes the unit and passes it back through its
    placement function. On its first call the function, or its placement function, does
    what ``act`` says (``ACTS``), is refused, keeps what it was raised (``answered``),
    says so and waits for ``open``; later calls file at once."""

    def __init__(self, act: str, tries: int = 1) -> None:
        self.act = act
        self.calls = 0
        self.threads: list[threading.Thread] = []
        self.answered: Optional[BaseException] = None
        self.said, self.open = threading.Event(), threading.Event()
        self.source = ManualTime(NINE)
        tried: dict[str, Any] = {"tries": tries, "wait_between_tries": Timings.after(datetime.timedelta(0))} \
            if tries > 1 else {}
        self.net = NetOperations.build([
            Place("Field", Net, [unit()], nested=True), Place("Shelf", str),
            Transition(
                "File", self.file, inputs=[Arcs.take("field", "Field")],
                outputs=[Arcs.output("field", "Field", passes_on="field")], placement_function=self.place,
                real_time_limit=0.03, **tried,
            ),
        ], record_events=True, exposed=True, clock=Clock.real(self.source))

    def refused(self, act: Callable[[], Any]) -> None:
        try:
            act()
        except (EncapsulatedNetError, ReadOnlyError, NotCarriedError) as refusal:
            self.answered = refusal
        else:
            raise AssertionError("the act was not refused")
        self.said.set()
        assert self.open.wait(5), "the test never let it go on"

    def file(self, field: Net) -> PassOn[Net]:
        self.calls += 1
        if self.calls == 1:
            self.threads.append(threading.current_thread())
            if self.act == "writes_a_carried_net":
                self.refused(lambda: NestedNets.put(field, "Notes", ["Forged"]))
            elif self.act == "writes_its_own_tree":
                self.refused(lambda: NestedNets.put(self.net, "Shelf", ["Forged"]))
            elif self.act == "reads_its_own_tree":
                self.refused(lambda: self.net.place("Shelf"))
        return PassOn(field)

    def place(self, field: PassOn[Net]) -> Placement:
        if self.calls == 1 and self.act == "places_and_writes":
            self.refused(lambda: NestedNets.put(self.net, "Shelf", ["Forged"]))
        elif self.calls == 1 and self.act == "places_and_reads":
            self.refused(lambda: self.net.place("Shelf"))
        return Placement([("field", field)])

    def on_its_thread(self) -> bool:
        return threading.current_thread() in self.threads

    def held_as_its_refusal_is_made(self, monkeypatch: pytest.MonkeyPatch) -> tuple[threading.Event, threading.Event]:
        """Hold the function's thread as its refusal is made: its check that its firing
        has not ended behind it, the refusal not yet kept. ``at`` is set there, and it
        goes on once ``go_on`` is."""
        at, go_on = threading.Event(), threading.Event()
        name = ACTS[self.act][2]
        make = getattr(_Refusals, name)

        def held(*arguments: Any, **keywords: Any) -> Any:
            if self.on_its_thread() and not at.is_set():
                at.set()
                assert go_on.wait(5), "the test never let it go on"
            return make(*arguments, **keywords)

        monkeypatch.setattr(_Refusals, name, staticmethod(held))
        return at, go_on

    async def begun(self) -> Firing:
        firing = await NetOperations.fire(self.net, "File")
        assert firing is not None and firing._flight is not None
        return firing

    async def end(self, firing: Firing, how: str) -> None:
        """End the firing as ``how`` says: cancelled, or found past its limit."""
        if how == "cancel":
            assert await NetOperations.cancel_in_flight(self.net) == [firing]
            return
        self.source.move_on(PAST_THE_LIMIT)
        await NetOperations.wait(self.net, [firing])

    async def let_it_end(self) -> list:
        """The function goes on and ends; what the net told."""
        self.open.set()
        for thread in self.threads:
            await asyncio.to_thread(thread.join, 5)
            assert not thread.is_alive()
        await NetOperations.catch_up(self.net)
        return self.net.drain_events()

    def raised_its_own_refusal(self) -> BaseException:
        """What the function was raised: its act's own refusal, never one for a firing
        that has ended."""
        answered = self.answered
        assert isinstance(answered, ACTS[self.act][0]), answered
        assert "abandoned transition function" not in str(answered)
        return answered

    def returned_with(self, told: list) -> None:
        """Its ``FunctionReturned``: a transition function went on from the refusal and
        returned; a placement function that caught it fails with it all the same as it
        returns (``Questions.ask``), and its return tells it, as any error of an
        abandoned function's."""
        [returned] = [event for event in told if isinstance(event, FunctionReturned)]
        placing = ACTS[self.act][1] == "placement"
        assert returned.error == (words(self.raised_its_own_refusal()) if placing else None)


def words(error: BaseException) -> str:
    return f"{type(error).__name__}: {error}"


def first_words(firing: Firing, how: str) -> str:
    """How the end leads: the cancel, or the limit error the outcome has as its cause."""
    if how == "cancel":
        return CANCELLED
    assert firing.outcome is not None and firing.outcome.error is not None
    cause = firing.outcome.error.__cause__
    assert cause is not None
    return words(cause)


@pytest.mark.parametrize("how", ["cancel", "limit"])
@pytest.mark.parametrize("act", list(ACTS))
def test_a_refusal_kept_just_before_its_firing_ends_is_told_after_the_end(
    act: str, how: str, monkeypatch: pytest.MonkeyPatch,
):
    """The end is under way and held just before it ends the firing, while the function
    keeps its refusal: the end reads it, and tells it after the cancel or the limit."""
    writer = Writer(act)
    at, go_on = writer.held_as_its_refusal_is_made(monkeypatch)
    let_go = AbandonedFunctions._let_go
    held: list[bool] = []

    def once_it_kept_its_refusal(net: Any, transition: str, firing_ids: Any) -> Any:
        if not held:
            held.append(True)
            go_on.set()
            assert writer.said.wait(5), "the function never kept its refusal"
        return let_go(net, transition, firing_ids)

    async def go() -> tuple[Firing, list]:
        firing = await writer.begun()
        assert await asyncio.to_thread(at.wait, 5), "the function never made its refusal"
        monkeypatch.setattr(AbandonedFunctions, "_let_go", staticmethod(once_it_kept_its_refusal))
        await writer.end(firing, how)
        assert held
        return firing, await writer.let_it_end()

    firing, told = asyncio.run(go())
    answered = writer.raised_its_own_refusal()
    [failed] = [event for event in told if isinstance(event, Failed)]
    assert (failed.kind, failed.abandoned) == ("cancelled" if how == "cancel" else "timed_out", True)
    function = ACTS[act][1]
    assert failed.error == f"{first_words(firing, how)}; then its {function} function failed: {words(answered)}"
    assert firing.outcome is not None and firing.outcome.error is not None
    later = firing.outcome.error.later
    assert later is not None and later.error is answered and later.kind == f"{function}_function"
    writer.returned_with(told)


@pytest.mark.parametrize("when", ["as_the_end_reads_it", "once_the_firing_has_ended"])
@pytest.mark.parametrize("how", ["cancel", "limit"])
@pytest.mark.parametrize("act", list(ACTS))
def test_a_refusal_met_once_its_firing_has_ended_is_kept_nowhere(
    act: str, how: str, when: str, monkeypatch: pytest.MonkeyPatch,
):
    """The function's check that its firing has not ended is behind it when the firing
    ends; it keeps its refusal after that, as the end reads what the firing keeps, or
    once the end is over. The firing is told by the cancel or the limit alone, nothing
    is left on it, and the function was raised its act's own refusal, which it went on
    from: told nowhere, as a write refused once its firing has ended is not; a placement
    function fails with it as it returns, told on its return alone. It was told after the
    end where the end read it later, and the firing kept it where the end had read
    already."""
    writer = Writer(act)
    at, go_on = writer.held_as_its_refusal_is_made(monkeypatch)

    async def go() -> tuple[Firing, list, Any]:
        firing = await writer.begun()
        flight = firing._flight
        assert flight is not None
        firing_ids = flight.firing_ids
        assert await asyncio.to_thread(at.wait, 5), "the function never made its refusal"
        if when == "as_the_end_reads_it":
            release = EncapsulatedNets.release
            reading: list[bool] = []

            def once_it_kept_its_refusal(ids: Any) -> Optional[Exception]:
                if ids is firing_ids and not reading:
                    reading.append(True)
                    assert ids.ended, "the firing has ended"
                    go_on.set()
                    assert writer.said.wait(5), "the function never went on"
                return release(ids)

            monkeypatch.setattr(EncapsulatedNets, "release", staticmethod(once_it_kept_its_refusal))
            await writer.end(firing, how)
            assert reading
        else:
            await writer.end(firing, how)
            go_on.set()
            assert await asyncio.to_thread(writer.said.wait, 5), "the function never went on"
        return firing, await writer.let_it_end(), firing_ids

    firing, told, firing_ids = asyncio.run(go())
    writer.raised_its_own_refusal()
    [failed] = [event for event in told if isinstance(event, Failed)]
    assert (failed.kind, failed.abandoned) == ("cancelled" if how == "cancel" else "timed_out", True)
    assert failed.error == first_words(firing, how), "the end alone"
    assert firing.outcome is not None and firing.outcome.error is not None and firing.outcome.error.later is None
    writer.returned_with(told)
    assert firing_ids.refusal is None and firing_ids.refusal_kind == "transition_function", "nothing left on it"
    assert all(hold.refusal is None for hold in firing_ids.held)


@pytest.mark.parametrize("act", ["writes_its_own_tree", "places_and_writes"])
def test_a_refusal_met_once_its_try_has_ended_fails_no_later_try(act: str, monkeypatch: pytest.MonkeyPatch):
    """The first try runs out of its limit while its function is held as its refusal is
    made; the firing waits between tries, the function goes on, is refused, returns and
    is told returned; the next try launches and lands. Kept on the firing, the refusal
    failed that try, which never met it."""
    writer = Writer(act, tries=2)
    at, go_on = writer.held_as_its_refusal_is_made(monkeypatch)

    async def go() -> tuple[Firing, list]:
        firing = await writer.begun()
        assert await asyncio.to_thread(at.wait, 5), "the function never made its refusal"
        writer.source.move_on(PAST_THE_LIMIT)
        await NetOperations.catch_up(writer.net)
        assert firing.between_tries, "its first try ran out of time"
        go_on.set()
        assert await asyncio.to_thread(writer.said.wait, 5), "the function never went on"
        told = await writer.let_it_end()
        await NetOperations.wait(writer.net, [firing])
        return firing, told + writer.net.drain_events()

    firing, told = asyncio.run(go())
    writer.raised_its_own_refusal()
    assert firing.outcome is not None and firing.outcome.landed, firing.outcome
    assert firing.try_number == 2 and writer.calls == 2
    assert not any(isinstance(event, Failed) for event in told)
    writer.returned_with(told)
