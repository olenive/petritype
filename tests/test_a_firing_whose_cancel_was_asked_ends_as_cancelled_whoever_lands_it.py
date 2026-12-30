"""Once a cancel of a firing is asked, the firing ends as cancelled, whichever call lands
it: the cancel itself, another call on its net, a call on another net of its tree, or a
run's round. Its result is refused, its tokens go back, and a failure of its function's
own is told after the cancel. Both cancels do so: ``cancel_in_flight``, and the cancel
of a run.

``Park``, async, gives the cancel its turn: the cancel stops its task and gives it one
turn of the loop. ``Paint``, on a thread, waits at a gate. In that turn the test lets
``Paint`` return or raise, waits for its return, and has the lander named land what it
can (the cancel's own ``Flights.stop`` wrapped, so that the turn is the test's to fill).
A result that had landed before the cancel was asked stays landed.

Functions wait at events the test sets; no test waits by time."""

import asyncio
import datetime
import threading
from typing import Any, Awaitable, Callable, Optional

import pytest

from petritype import (
    Arcs, Clock, ExecutionMode, Failed, Firing, FunctionReturned, Landed, ManualTime, Net, NetOperations, Place,
    RunContext, Runner, SubnetPlace, Timings, Transition, TryFailed, TryLaunched,
)
from petritype.core.firings import Flights
from petritype.core.net_components import AbandonedFunctions

CANCELLED = "CancelledError: the firing was cancelled before it landed"
STOPPED = f"{CANCELLED}: its async function was stopped, and nothing runs on"
NINE = datetime.datetime(2026, 12, 21, 9, tzinfo=datetime.timezone.utc)


class Broke(Exception):
    """``Paint``'s own failure."""


class Workshop:
    """``Cars -(Park)-> Parked`` and ``Pots -(Paint)-> Painted``, with the subnet place
    ``Yard``, a net inside. ``Park`` is async and waits until it is cancelled; ``Paint``
    runs on a thread, says it has begun and waits at ``gate``, then returns its pot, or,
    ``raises``, raises ``Broke``. With ``note``, ``Note``, on a thread, waits at ``noting``."""

    def __init__(self, raises: bool = False, *, first_raises: bool = False, note: bool = False, **paint: Any) -> None:
        self.raises, self.first_raises = raises, first_raises
        self.calls = 0
        self.parking = asyncio.Event()
        self.painting, self.gate = threading.Event(), threading.Event()
        self.noting = threading.Event()
        self.source = ManualTime(NINE)
        yard = NetOperations.build([Place("Gate", str, port=True)], exposed=True, template="Yard")
        self.net = NetOperations.build([
            Place("Cars", str, ["car"]), Place("Parked", str), Place("Pots", int, [7]), Place("Painted", int),
            SubnetPlace("Yard", yard),
            Transition("Park", self.park, inputs=[Arcs.take("car", "Cars")], outputs=[Arcs.output("out", "Parked")]),
            Transition("Paint", self.paint, inputs=[Arcs.take("pot", "Pots")],
                       outputs=[Arcs.output("out", "Painted")], **paint),
            *([] if not note else [Place("Notes", int, [1]), Transition(
                "Note", lambda x: self.noting.wait(5) and None, inputs=[Arcs.take("x", "Notes")],
            )]),
        ], clock=Clock.real(self.source), record_events=True)

    async def park(self, car: str) -> str:
        self.parking.set()
        await asyncio.Event().wait()
        return car

    def paint(self, pot: int) -> int:
        self.calls += 1
        if self.first_raises and self.calls == 1:
            raise Broke("the first pot broke")
        self.painting.set()
        assert self.gate.wait(5), "the test never opened the gate"
        if self.raises:
            raise Broke("the pot broke")
        return pot

    async def launched(self) -> tuple[Firing, Firing]:
        park = await NetOperations.fire(self.net, "Park")
        paint = await NetOperations.fire(self.net, "Paint")
        assert park is not None and paint is not None
        await self.parking.wait()
        assert await asyncio.to_thread(self.painting.wait, 5), "Paint never began"
        for name in ("Park", "Paint"):  # so that a run fires neither again with what a cancel puts back
            NetOperations.switch_off(self.net, name)
        return park, paint


def in_the_turn(monkeypatch: pytest.MonkeyPatch, meanwhile: Callable[[], Awaitable[None]]) -> None:
    """Fill the turn a cancel gives the functions it stops: once its ``Flights.stop`` has
    given an async one its turn, ``meanwhile`` runs, once, before the cancel goes on."""
    stop = Flights.stop
    done: list[bool] = []

    async def stop_then(flights: Any) -> Any:
        stopped = await stop(flights)
        if not done and any(flight.task is not None for flight in flights):
            done.append(True)
            await meanwhile()
        return stopped

    monkeypatch.setattr(Flights, "stop", staticmethod(stop_then))


def landed_by(monkeypatch: pytest.MonkeyPatch, handle: list[Firing]) -> asyncio.Event:
    """An event set once a call has landed the firing in ``handle`` (``Flights.land``)."""
    landed = asyncio.Event()
    land = Flights.land

    def watched(flight: Any) -> Firing:
        try:
            return land(flight)
        finally:
            if handle and flight.handle is handle[0]:
                landed.set()

    monkeypatch.setattr(Flights, "land", staticmethod(watched))
    return landed


LANDERS = ["the cancel itself", "a catch-up of its net", "a catch-up of a net inside", "a sequential run",
           "a concurrent run"]


async def go(
    workshop: Workshop, cancel: str, lander: str, monkeypatch: pytest.MonkeyPatch,
) -> tuple[Firing, Optional[BaseException]]:
    """Launch both, then cancel them by ``cancel``; in the cancel's turn ``Paint``
    returns or raises and ``lander`` lands it. Hands back ``Paint``'s firing and what
    the run, if any, ended with."""
    paint_handle: list[Firing] = []
    landed = landed_by(monkeypatch, paint_handle)
    net = workshop.net

    async def meanwhile() -> None:
        flight = paint_handle[0]._flight
        assert flight is not None, "Paint is still in flight as the cancel gives its turn"
        workshop.gate.set()
        await Flights.until_any_returns([flight])
        assert flight.done is not None, "Paint has returned"
        if lander == "a catch-up of its net":
            await NetOperations.catch_up(net)
        elif lander == "a catch-up of a net inside":
            yard = net.subnet("Yard")
            assert yard is not None
            await NetOperations.catch_up(yard)
        elif lander.endswith(" run"):
            await landed.wait()

    in_the_turn(monkeypatch, meanwhile)
    _park, paint = await workshop.launched()
    paint_handle.append(paint)
    run: Optional[asyncio.Future] = None
    if lander.endswith(" run") or cancel == "a run cancelled":
        mode = ExecutionMode.SEQUENTIAL if lander == "a sequential run" else ExecutionMode.CONCURRENT
        run = asyncio.ensure_future(Runner.run(RunContext(net=net, mode=mode)))
        await asyncio.sleep(0)
        assert not run.done(), "the run waits for what is in flight"
    if cancel == "cancel_in_flight":
        await NetOperations.cancel_in_flight(net)
        if lander != "the cancel itself":
            assert landed.is_set(), "the lander landed Paint in the cancel's turn"
    else:
        assert run is not None
        run.cancel()
    ended: Optional[BaseException] = None
    if run is not None:
        try:
            await run
        except BaseException as error:  # noqa: BLE001 - what the run ended with is the test's to read
            ended = error
    return paint, ended


CASES = [
    pytest.param(cancel, lander, id=f"{cancel}, {lander}")
    for cancel in ["cancel_in_flight", "a run cancelled"]
    for lander in LANDERS
    # A run cancelled lands nothing in its own turn: only another call can.
    if not (cancel == "a run cancelled" and lander.endswith(" run"))
]


@pytest.mark.parametrize("raises", [False, True], ids=["returns", "raises"])
@pytest.mark.parametrize("cancel, lander", CASES)
def test_a_firing_ends_as_cancelled_whoever_lands_it_once_its_cancel_is_asked(
    cancel: str, lander: str, raises: bool, monkeypatch: pytest.MonkeyPatch,
):
    """``Paint`` returns, or raises, in the cancel's turn, and the lander lands it. It
    fails as cancelled, in the cancel's words, its own failure told after them; its pot
    is back in ``Pots`` and nothing is in ``Painted``; nothing lands, and it ends once."""
    workshop = Workshop(raises)
    paint, ended = asyncio.run(go(workshop, cancel, lander, monkeypatch))
    if cancel == "a run cancelled":
        assert isinstance(ended, asyncio.CancelledError)
    else:
        assert ended is None, "a cancel asked ends no run"
    net = workshop.net
    told = [event for event in net.drain_events() if getattr(event, "transition", None) == "Paint"]
    ends = [event for event in told if isinstance(event, (Landed, Failed))]
    assert len(ends) == 1 and isinstance(ends[0], Failed), ends
    [failed] = ends
    assert failed.kind == "cancelled"
    if raises:
        assert failed.error == f"{CANCELLED}; then its transition function failed: Broke: the pot broke"
    else:
        assert failed.error == CANCELLED
    outcome = paint.outcome
    assert outcome is not None and not outcome.landed and outcome.kind == "cancelled"
    assert net.place("Pots").tokens == [7] and net.place("Painted").tokens == []


@pytest.mark.parametrize("cancel", ["cancel_in_flight", "a run cancelled"])
def test_a_result_landed_before_the_cancel_was_asked_stays_landed(cancel: str, monkeypatch: pytest.MonkeyPatch):
    """``Paint`` returns and a catch-up lands it before the cancel is asked: it stays
    landed, its pot in ``Painted``, and the cancel ends ``Park`` alone."""
    workshop = Workshop()
    net = workshop.net

    async def go_now() -> Firing:
        _park, paint = await workshop.launched()
        run: Optional[asyncio.Future] = None
        if cancel == "a run cancelled":
            run = asyncio.ensure_future(Runner.run(RunContext(net=net, mode=ExecutionMode.CONCURRENT)))
            await asyncio.sleep(0)
        workshop.gate.set()
        flight = paint._flight
        assert flight is not None
        await Flights.until_any_returns([flight])
        await NetOperations.catch_up(net)
        assert paint.outcome is not None and paint.outcome.landed
        if run is None:
            await NetOperations.cancel_in_flight(net)
        else:
            run.cancel()
            with pytest.raises(asyncio.CancelledError):
                await run
        return paint

    paint = asyncio.run(go_now())
    assert paint.outcome is not None and paint.outcome.landed
    told = net.drain_events()
    assert [(type(event).__name__, event.transition) for event in told if isinstance(event, (Landed, Failed))] == [
        ("Landed", "Paint"), ("Failed", "Park"),
    ]
    assert net.place("Painted").tokens == [7] and net.place("Pots").tokens == []


def test_a_limit_that_passes_once_the_cancel_was_asked_leaves_the_firing_cancelled(monkeypatch: pytest.MonkeyPatch):
    """``Paint``'s real-time limit, 5 s, passes in the cancel's turn, its function still
    at its gate, and a catch-up of its net looks: ``Paint`` ends as cancelled, its
    function abandoned as cancelled, not as out of time; its return is told later."""
    workshop = Workshop(real_time_limit=5)
    net = workshop.net

    async def meanwhile() -> None:
        workshop.source.move_on(datetime.timedelta(seconds=6))
        await NetOperations.catch_up(net)

    async def go_now() -> list[str]:
        in_the_turn(monkeypatch, meanwhile)
        await workshop.launched()
        await NetOperations.cancel_in_flight(net)
        kinds = [record.kind for record in AbandonedFunctions.in_tree(net, sweep=False)]
        workshop.gate.set()
        [record] = AbandonedFunctions.in_tree(net, sweep=False)
        await asyncio.to_thread(record.returned.wait, 5)
        await NetOperations.catch_up(net)
        return kinds

    assert asyncio.run(go_now()) == ["cancelled"]
    told = [event for event in net.drain_events() if getattr(event, "transition", None) == "Paint"]
    [failed] = [event for event in told if isinstance(event, Failed)]
    assert (failed.kind, failed.error, failed.abandoned) == ("cancelled", CANCELLED, True)
    assert [type(event) for event in told][-1] is FunctionReturned
    assert net.place("Pots").tokens == [7] and net.place("Painted").tokens == []


@pytest.mark.parametrize("limit", ["its real-time limit", "its net-time deadline"])
@pytest.mark.parametrize("second", ["cancel_in_flight", "catch_up"])
def test_one_call_alone_hands_back_a_firing_whose_limit_passed_once_another_asked_its_cancel(
    second: str, limit: str, monkeypatch: pytest.MonkeyPatch,
):
    """``Paint``'s limit, 5 s, passes in the first cancel's turn, and a second cancel, or a
    catch-up, looks: it ends ``Paint``, as cancelled, and hands it back, which neither call
    did, in the order launched: after ``Note``, returned meanwhile, and ``Park``, stopped."""
    five = datetime.timedelta(seconds=5)
    paint_limit = {"real_time_limit": 5} if limit == "its real-time limit" else {"net_time_deadline": Timings.after(five)}
    workshop = Workshop(note=True, **paint_limit)
    net = workshop.net
    handed: dict[str, list[tuple[str, str]]] = {}

    def back(firings: list[Firing]) -> list[tuple[str, str]]:
        return [(each.transition, "landed" if each.outcome.landed else each.outcome.kind) for each in firings]

    async def go_now() -> None:
        note = await NetOperations.fire(net, "Note")
        assert note is not None and note._flight is not None

        async def meanwhile() -> None:
            workshop.noting.set()
            await Flights.until_any_returns([note._flight])
            workshop.source.move_on(datetime.timedelta(seconds=6))
            handed["second"] = back(await getattr(NetOperations, second)(net))

        in_the_turn(monkeypatch, meanwhile)
        await workshop.launched()
        handed["first"] = back(await NetOperations.cancel_in_flight(net))
        workshop.gate.set()

    asyncio.run(go_now())
    assert handed == {"second": [(name, "cancelled") for name in ("Note", "Park", "Paint")], "first": []}


def test_no_try_launches_once_the_cancel_was_asked(monkeypatch: pytest.MonkeyPatch):
    """``Paint``, of two tries with no wait between them, fails its first before the
    cancel, whose own landing puts it between tries, its next try due. A catch-up in
    the cancel's turn launches no try: ``Paint`` fails as cancelled, the try it failed
    told after the cancel, and its function is called once."""
    workshop = Workshop(first_raises=True, tries=2, wait_between_tries=Timings.after(datetime.timedelta(0)))
    net = workshop.net

    async def meanwhile() -> None:
        await NetOperations.catch_up(net)

    async def go_now() -> None:
        in_the_turn(monkeypatch, meanwhile)
        park = await NetOperations.fire(net, "Park")
        paint = await NetOperations.fire(net, "Paint")
        assert park is not None and paint is not None and paint._flight is not None
        await workshop.parking.wait()
        await Flights.until_any_returns([paint._flight])
        await NetOperations.cancel_in_flight(net)

    asyncio.run(go_now())
    assert workshop.calls == 1, "no try launched after the cancel was asked"
    told = [event for event in net.drain_events() if getattr(event, "transition", None) == "Paint"]
    assert [type(event) for event in told if isinstance(event, (TryFailed, TryLaunched, Failed, Landed))] == [
        TryFailed, Failed,
    ]
    [failed] = [event for event in told if isinstance(event, Failed)]
    assert failed.kind == "cancelled" and failed.error.startswith(f"{CANCELLED}; ")
    assert "Broke: the first pot broke" in failed.error
    assert net.place("Pots").tokens == [7] and net.place("Painted").tokens == []


def test_a_failure_its_function_came_to_before_a_run_s_cancel_was_asked_keeps_its_kind(
    monkeypatch: pytest.MonkeyPatch,
):
    """``Paint`` raises before the run that waits for it is cancelled, and nothing has
    landed it (the run's wait is held, so that its round does not): a run's cancel lands
    nothing first, and tells the failure that came first in its own kind. ``Park``, whose
    function was still running, fails as cancelled."""
    workshop = Workshop(raises=True)
    net = workshop.net
    waits = asyncio.Event()

    async def held(*_args: Any, **_kwargs: Any) -> None:
        waits.set()
        await asyncio.Event().wait()

    monkeypatch.setattr(Flights, "until_any_returns_or_starts", staticmethod(held))

    async def go_now() -> None:
        _park, paint = await workshop.launched()
        assert paint._flight is not None
        run = asyncio.ensure_future(Runner.run(RunContext(net=net, mode=ExecutionMode.CONCURRENT)))
        await waits.wait()
        workshop.gate.set()
        await Flights.until_any_returns([paint._flight])
        assert paint.outcome is None, "nothing has landed it"
        run.cancel()
        with pytest.raises(asyncio.CancelledError):
            await run

    asyncio.run(go_now())
    failed = {event.transition: (event.kind, event.error) for event in net.drain_events() if isinstance(event, Failed)}
    assert failed == {
        "Park": ("cancelled", STOPPED), "Paint": ("transition_function", "Broke: the pot broke"),
    }


def test_a_wait_for_a_function_inside_ends_its_firing_as_cancelled_at_its_limit(monkeypatch: pytest.MonkeyPatch):
    """An unnamed fire of the net around waits for ``Paint``'s function, inside, as it
    lands what it launches there. ``Paint``'s real-time limit passes in the cancel's turn:
    the fire's wait ends ``Paint`` as cancelled, its function abandoned as cancelled, not
    as out of time."""
    workshop = Workshop(real_time_limit=5)
    inner = workshop.net
    outer = NetOperations.build([Place("Sheds", Net, [inner], nested=True)], clock=Clock.real(workshop.source))
    fired: list[asyncio.Future] = []

    async def meanwhile() -> None:
        workshop.source.move_on(datetime.timedelta(seconds=6))
        await fired[0]

    async def go_now() -> list[str]:
        in_the_turn(monkeypatch, meanwhile)
        [inside] = outer.place("Sheds").tokens
        assert await NetOperations.fire(inside, "Park") is not None
        await workshop.parking.wait()
        fired.append(asyncio.ensure_future(NetOperations.fire(outer, wait=True)))
        assert await asyncio.to_thread(workshop.painting.wait, 5), "Paint never began"
        await NetOperations.cancel_in_flight(outer)
        kinds = [record.kind for record in AbandonedFunctions.in_tree(outer, sweep=False)]
        workshop.gate.set()
        return kinds

    assert asyncio.run(go_now()) == ["cancelled"]
    paint = fired[0].result()
    assert paint is not None and paint.transition == "Paint"
    assert paint.outcome is not None and (paint.outcome.kind, paint.outcome.landed) == ("cancelled", False)
