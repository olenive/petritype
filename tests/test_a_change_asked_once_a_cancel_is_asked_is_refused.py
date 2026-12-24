"""From the moment a cancel of a firing is asked, its transition function is refused
every change to a net at once, with the ``ReadOnlyError`` an abandoned function meets,
saying its firing was cancelled, as it is once its firing has run out of its limit:
while ``cancel_in_flight``, or a run that is cancelled, gives an async function its
turn to stop, and while a function on a thread runs on beside it. The refusal follows
from what ends the firing: it changes nothing, it is kept nowhere, and the firing is
told by the cancel; a failure of the function's own after it, the refusal passed on as
its own error included, is told after the cancel, as ever.

Functions wait at events the test sets; no test waits by time."""

import asyncio
import threading
from typing import Any, Optional

import pytest

from petritype import (
    Arcs, ExecutionMode, Failed, FiringInfo, Launched, NestedNets, Net, NetOperations, PassOn, Place, Port,
    ReadOnlyError, RunContext, Runner, Transition,
)
from petritype.core.outside_writes import OutsideWrites
from tests.test_a_write_past_its_firing_s_limit_is_refused_at_once import CANCELLED, garage, refusal_words

STOPPED = f"{CANCELLED}: its async function was stopped, and nothing runs on"
REACH = [Arcs.reach("Bay", at_most="any", removes_at_most="any")]


def words(error: BaseException) -> str:
    return f"{type(error).__name__}: {error}"


class Cancelled:
    """``Garages -(Park)-> Garages``: ``Park``, async, takes the garage, reaching its port
    ``Bay``, and waits until it is cancelled; then it notes whether its firing reads
    abandoned, puts a car into the bay, keeping what that came to, and does as ``then``
    says: ``"raises"`` its cancellation on, ``"returns"`` the garage, or ``"passes_on"``
    the refusal. ``during``, if given, is called first, on the loop, as it stops. With
    ``beside``, ``Paint``, on a thread, takes a second garage from ``Sheds``, says it has
    begun and puts a car into that bay once let go on, keeping what that came to."""

    def __init__(self, then: str = "raises", *, beside: bool = False) -> None:
        self.then = then
        self.answers: list[Optional[BaseException]] = []
        self.abandoned: list[bool] = []
        self.during: Any = None
        self.began = asyncio.Event()
        self.painting, self.paint_on, self.painted = threading.Event(), threading.Event(), threading.Event()
        self.painted_answer: list[Optional[BaseException]] = []
        self.garage, self.shed = garage(), garage()
        self.net = NetOperations.build([
            Place("Garages", Net, [self.garage], nested=True), Place("Sheds", Net, [self.shed], nested=True),
            Transition("Park", self.park, inputs=[Arcs.take("garage", "Garages", reaches=REACH)],
                       outputs=[Arcs.output("back", "Garages", passes_on="garage")]),
            *([Transition("Paint", self.paint, inputs=[Arcs.take("garage", "Sheds", reaches=REACH)],
                          outputs=[Arcs.output("back", "Sheds", passes_on="garage")])] if beside else []),
        ], record_events=True)
        self.garage.drain_events()
        self.shed.drain_events()

    async def park(self, garage: Net, firing: FiringInfo) -> PassOn[Net]:
        self.began.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            if self.during is not None:
                self.during()
            self.abandoned.append(firing.abandoned)
            try:
                NestedNets.put(garage, "Bay", ["car"])
            except ReadOnlyError as refusal:
                self.answers.append(refusal)
            else:
                self.answers.append(None)
            answered = self.answers[-1]
            if self.then == "returns":
                return PassOn(garage)
            if self.then == "passes_on" and answered is not None:
                raise answered from None
            raise
        return PassOn(garage)

    def paint(self, garage: Net) -> PassOn[Net]:
        self.painting.set()
        assert self.paint_on.wait(5), "the test never let it go on"
        try:
            NestedNets.put(garage, "Bay", ["paint"])
        except ReadOnlyError as refusal:
            self.painted_answer.append(refusal)
        else:
            self.painted_answer.append(None)
        self.painted.set()
        return PassOn(garage)

    def as_before(self) -> None:
        """Nothing either function wrote landed, and neither garage told anything."""
        [back] = self.net.place("Garages").tokens
        assert back.place("Bay").tokens == ["Old car"] and self.garage.drain_events() == []
        for shed in self.net.place("Sheds").tokens:
            assert shed.place("Bay").tokens == ["Old car"] and self.shed.drain_events() == []


async def cancel(cancelled: Cancelled, how: str) -> None:
    """Launch ``Park`` and, once its function waits, cancel it: by ``cancel_in_flight``,
    or by cancelling the run that launched it."""
    if how == "cancel_in_flight":
        assert await NetOperations.fire(cancelled.net, "Park") is not None
        await cancelled.began.wait()
        await NetOperations.cancel_in_flight(cancelled.net)
        return
    run = asyncio.ensure_future(Runner.run(RunContext(net=cancelled.net, mode=ExecutionMode.CONCURRENT)))
    began = asyncio.ensure_future(cancelled.began.wait())
    await asyncio.wait({run, began}, return_when=asyncio.FIRST_COMPLETED)
    assert not run.done(), "the run waits for Park"
    run.cancel()
    with pytest.raises(asyncio.CancelledError):
        await run


@pytest.mark.parametrize("then", ["raises", "returns", "passes_on"])
@pytest.mark.parametrize("how", ["cancel_in_flight", "a run cancelled"])
def test_an_async_function_s_change_as_it_stops_for_a_cancel_is_refused_at_once(how: str, then: str):
    """In its turn to stop, the async function reads its firing abandoned, and its put is
    refused at once, saying its firing was cancelled. The firing is told by the cancel,
    and a failure of the function's own after it; nothing lands."""
    cancelled = Cancelled(then)
    asyncio.run(cancel(cancelled, how))
    told = cancelled.net.drain_events()
    [launched] = [event for event in told if isinstance(event, Launched)]
    [refusal] = cancelled.answers
    assert isinstance(refusal, ReadOnlyError), "refused at once"
    assert str(refusal) == refusal_words(launched.firing, "was cancelled")
    assert cancelled.abandoned == [True], "its firing reads abandoned as it stops"
    [failed] = [event for event in told if isinstance(event, Failed)]
    assert (failed.firing, failed.kind, failed.abandoned) == (launched.firing, "cancelled", False)
    if then == "passes_on":
        assert failed.error == f"{STOPPED}; then its transition function failed: {words(refusal)}"
    else:
        assert failed.error == STOPPED, "the cancel alone: the refusal is not told"
    cancelled.as_before()


@pytest.mark.parametrize("held", [False, True], ids=["asked in the turn", "held from before the cancel"])
def test_a_change_by_a_function_on_a_thread_while_a_cancel_waits_for_an_async_one_is_refused(
    held: bool, monkeypatch: pytest.MonkeyPatch,
):
    """``Paint``, on a thread, runs beside ``Park``, async. ``cancel_in_flight`` asks to
    cancel both and gives ``Park`` its turn to stop, in which the test has ``Paint`` put a
    car and waits until it has. The put is refused, saying its firing was cancelled:
    asked in that turn, or asked before the cancel and held between its checks and its
    record until then."""
    cancelled = Cancelled(beside=True)
    checked, go_on = threading.Event(), threading.Event()
    if held:
        looked = OutsideWrites.ensure

        def holding(*args: Any, **kwargs: Any) -> Any:
            keys = looked(*args, **kwargs)
            checked.set()
            assert go_on.wait(5), "the test never let the write go on"
            return keys

        monkeypatch.setattr(OutsideWrites, "ensure", holding)

    def in_the_turn() -> None:
        (go_on if held else cancelled.paint_on).set()
        assert cancelled.painted.wait(5), "Paint never wrote"

    cancelled.during = in_the_turn

    async def go() -> None:
        assert await NetOperations.fire(cancelled.net, "Park") is not None
        await cancelled.began.wait()
        assert await NetOperations.fire(cancelled.net, "Paint") is not None
        assert await asyncio.to_thread(cancelled.painting.wait, 5), "Paint never began"
        if held:
            cancelled.paint_on.set()
            assert await asyncio.to_thread(checked.wait, 5), "the write never reached its record"
        await NetOperations.cancel_in_flight(cancelled.net)

    asyncio.run(go())
    told = cancelled.net.drain_events()
    painted = next(event.firing for event in told if isinstance(event, Launched) and event.transition == "Paint")
    [refusal] = cancelled.painted_answer
    assert isinstance(refusal, ReadOnlyError), "refused at once"
    assert str(refusal) == refusal_words(painted, "was cancelled").replace("'Park'", "'Paint'")
    assert sorted((event.transition, event.kind) for event in told if isinstance(event, Failed)) == [
        ("Paint", "cancelled"), ("Park", "cancelled"),
    ]
    cancelled.as_before()


def test_every_change_an_async_function_asks_as_it_stops_for_a_cancel_is_refused_before_anything_else():
    """In its turn to stop for ``cancel_in_flight``, the async function asks for each
    change it could ask while its firing went on: a put, a take and a removal in the bay;
    a put at a place the garage lacks, and at the port of the garage's subnet place,
    each refused for its own fault while the firing goes on; and a scope of that subnet
    place. Each is refused as cancelled, in its own act's words, before anything else
    about it is judged; nothing changes, and the firing is told by the cancel alone. A put
    into a net it built lands: that net is its own."""
    answers: dict[str, BaseException] = {}
    built: list[Net] = []
    began = asyncio.Event()

    async def park(garage: Net) -> PassOn[Net]:
        [old] = garage.place("Bay")._token_ids
        shelf = NetOperations.build([Place("Shelf", str)], exposed=True, template="Shelf")
        built.append(shelf)
        began.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            def scope() -> None:
                with NestedNets.subnet_scope(garage, "Workshop"):
                    pass

            for act, change in {
                "a put at place 'Bay'": lambda: NestedNets.put(garage, "Bay", ["car"]),
                "a take at place 'Bay'": lambda: NestedNets.take(garage, "Bay"),
                "a removal at place 'Bay'": lambda: NestedNets.remove(garage, "Bay", old),
                "a put at place 'Nowhere'": lambda: NestedNets.put(garage, "Nowhere", ["car"]),
                "a put at port 'Door' of subnet place 'Workshop'": lambda: NestedNets.put(
                    garage, Port("Workshop", "Door"), ["car"],
                ),
                "a scope of subnet place 'Workshop'": scope,
                "a put at place 'Shelf'": lambda: NestedNets.put(shelf, "Shelf", ["car"]),
            }.items():
                try:
                    change()
                except Exception as refusal:
                    answers[act] = refusal
            raise
        return PassOn(garage)

    held = garage()
    net = NetOperations.build([
        Place("Garages", Net, [held], nested=True),
        Transition("Park", park, inputs=[Arcs.take("garage", "Garages", reaches=REACH)],
                   outputs=[Arcs.output("back", "Garages", passes_on="garage")]),
    ], record_events=True)
    held.drain_events()

    async def go() -> None:
        assert await NetOperations.fire(net, "Park") is not None
        await began.wait()
        await NetOperations.cancel_in_flight(net)

    asyncio.run(go())
    told = net.drain_events()
    [launched] = [event for event in told if isinstance(event, Launched)]
    assert len(answers) == 6 and "a put at place 'Shelf'" not in answers, sorted(answers)
    for act, refusal in answers.items():
        assert isinstance(refusal, ReadOnlyError), (act, refusal)
        assert str(refusal) == refusal_words(launched.firing, "was cancelled", act), act
    [failed] = [event for event in told if isinstance(event, Failed)]
    assert (failed.kind, failed.error) == ("cancelled", STOPPED), "the cancel alone"
    [back] = net.place("Garages").tokens
    assert back.place("Bay").tokens == ["Old car"] and held.drain_events() == []
    workshop = back.subnet("Workshop")
    assert workshop is not None and workshop.place("Door").tokens == []
    assert built[0].place("Shelf").tokens == ["car"]
