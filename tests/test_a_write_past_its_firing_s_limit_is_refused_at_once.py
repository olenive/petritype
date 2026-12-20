"""A transition function that asks to change a net once its firing has run out of its
real-time limit, or passed its net-time deadline, is refused at once, though no call on
the net has noticed yet: with the ``ReadOnlyError`` a function abandoned as its firing
failed meets, saying why, before anything else about the change is judged. The refusal
follows from what ends the firing: it changes nothing, it is kept nowhere, and the next
call fails the firing by that limit alone. A failure of the function's own after it, and
the refusal passed on as its own error, are told after the limit, as a failure of its own
always is. The limit a write finds first is the one the firing fails by, and a later try
starts afresh. A write by a function abandoned once its firing has ended says why too:
its limit, its deadline, or a cancel, which keeps its words though the limit passes after
it.

On a thread, as a task and inline. Time passes only when the function, or the test, moves
a source by hand. The net and the cases are those of the Rust library's
``a_write_by_an_abandoned_transition_function_says_why_it_was_abandoned``."""

import asyncio
import datetime
import threading
from collections.abc import Sequence
from typing import Any, Optional

import pytest

from petritype import (
    Arcs, Clock, DeadlinePassedError, Failed, Firing, FunctionReturned, LaterFailure, Landed, ManualTime, Net,
    NestedNets, NetOperations, PassOn, Place, Port, ReadOnlyError, SubnetPlace, TimedOutError, Timings, Transition,
    TryFailed,
)
from petritype.core.net_components import _Refusals
from firing_helpers import HeldStarts

NINE = datetime.datetime(2026, 12, 12, 9, tzinfo=datetime.timezone.utc)
LIMIT = 5.0
TEN_MINUTES = 600.0
DEADLINE = datetime.timedelta(minutes=1)
# How far a source is moved to pass each limit: the real-time limit, or the deadline and not the real-time limit.
PAST = {"timed_out": datetime.timedelta(seconds=LIMIT + 1), "deadline_passed": datetime.timedelta(minutes=2)}
WHY = {"timed_out": "ran out of time", "deadline_passed": "passed its deadline", "cancelled": "was cancelled"}
CANCELLED = "CancelledError: the firing was cancelled before it landed"


class Broke(Exception):
    """The function's own failure, after its refused write."""


def garage() -> Net:
    """A garage, encapsulated: ``Bay``, a port, holding an old car, and the subnet place
    ``Workshop``, whose subnet's port is ``Door``."""
    workshop = NetOperations.build([Place("Door", str, port=True)], template="Workshop")
    return NetOperations.build(
        [Place("Bay", str, ["Old car"], port=True), SubnetPlace("Workshop", workshop)],
        template="Garage", record_events=True,
    )


def refusal_words(firing: int, why: str, act: str = "a put at place 'Bay'", net: str = "Garage") -> str:
    """What the write ``act`` into ``net`` by the abandoned function of ``firing`` is
    refused with, ``why`` saying why it was abandoned."""
    return (
        f"{act} on net {net!r} is refused: the abandoned transition function of firing {firing} of transition "
        f"'Park' asked for it, and its firing {why}: a transition function changes no net once abandoned, since "
        f"what it writes was to land with its firing, which will not land."
    )


def words(error: BaseException) -> str:
    return f"{type(error).__name__}: {error}"


class Parking:
    """``Garages -(Park)-> Garages``, one garage in ``Garages``. ``Park`` takes the
    garage, reaching its port ``Bay`` to put cars and remove any, and passes it back. Its
    real-time limit is 5 s on a real clock read from ``source``; for the limit
    ``"deadline_passed"`` it is ten minutes, with a net-time deadline a minute after its
    launch on a clock that moves with ``source``. Its function runs on a thread, as a task
    or inline, as ``runs`` says, with ``tries`` and no wait between them.

    On each call, unless the call is not one of ``late``, the function first passes its
    limit: it moves ``source`` past it itself, or, ``held``, on a thread, says it has begun
    (``begun``) and waits for the test to let it go on (``go_on``). Then it puts a car into
    the bay and keeps what that came to (``answers``, ``None`` where it was taken), moves
    ``source`` on by ``after`` if given, and, ``held_after``, says it has written and
    waits for ``go_on_after``. It says it is done (``done``) and does as ``then`` says:
    ``"returns"`` the garage, ``"raises"`` an error of its own, or ``"passes_on"`` the
    refusal."""

    def __init__(
        self, runs: str = "thread", limit: str = "timed_out", then: str = "returns", *, tries: int = 1,
        late: Optional[Sequence[int]] = None, held: bool = False, after: Optional[datetime.timedelta] = None,
        held_after: bool = False,
    ) -> None:
        self.runs, self.limit, self.then = runs, limit, then
        self.late, self.held, self.after, self.held_after = late, held, after, held_after
        self.source = ManualTime(NINE)
        self.calls = 0
        self.answers: list[Optional[BaseException]] = []
        self.threads: list[threading.Thread] = []
        self.begun, self.go_on, self.wrote, self.go_on_after, self.done = (threading.Event() for _ in range(5))
        limits: dict[str, Any] = {"real_time_limit": LIMIT} if limit == "timed_out" else {
            "real_time_limit": TEN_MINUTES, "net_time_deadline": Timings.after(DEADLINE),
        }
        if tries > 1:
            limits.update(tries=tries, wait_between_tries=Timings.after(datetime.timedelta(0)))
        clock = Clock.real(self.source) if limit == "timed_out" else Clock.simulated(NINE, rate=1, source=self.source)
        self.garage = garage()
        self.net = NetOperations.build([
            Place("Garages", Net, [self.garage], nested=True),
            Transition(
                "Park", self.park_async if runs == "async" else self.park,
                inputs=[Arcs.take("garage", "Garages", reaches=[Arcs.reach("Bay", at_most="any", removes_at_most="any")])],
                outputs=[Arcs.output("back", "Garages", passes_on="garage")], inline=runs == "inline", **limits,
            ),
        ], clock=clock, record_events=True)
        self.garage.drain_events()

    def past_the_limit(self) -> None:
        self.calls += 1
        if self.late is not None and self.calls not in self.late:
            return
        if self.held:
            self.begun.set()
            assert self.go_on.wait(5), "the test never let it go on"
        else:
            self.source.move_on(PAST[self.limit])

    def writes(self, garage: Net) -> PassOn[Net]:
        try:
            NestedNets.put(garage, "Bay", ["car"])
        except ReadOnlyError as refusal:
            self.answers.append(refusal)
        else:
            self.answers.append(None)
        if self.after is not None:
            self.source.move_on(self.after)
        if self.held_after:
            self.wrote.set()
            assert self.go_on_after.wait(5), "the test never let it go on"
        self.done.set()
        answered = self.answers[-1]
        if self.then == "raises":
            raise Broke("the barrier stuck")
        if self.then == "passes_on" and answered is not None:
            raise answered
        return PassOn(garage)

    def park(self, garage: Net) -> PassOn[Net]:
        self.threads.append(threading.current_thread())
        self.past_the_limit()
        return self.writes(garage)

    async def park_async(self, garage: Net) -> PassOn[Net]:
        self.past_the_limit()
        return self.writes(garage)

    async def ended(self) -> Firing:
        """``Park`` fired, and its function ended, with no call on the net meanwhile."""
        firing = await NetOperations.fire(self.net, "Park")
        assert firing is not None
        if self.runs != "inline":
            assert await asyncio.to_thread(self.done.wait, 5), "the function never wrote"
        if self.runs == "thread":
            await self.joined()
        return firing

    async def joined(self) -> None:
        """The function's thread has let go of it, what it came to kept."""
        [thread] = self.threads
        await asyncio.to_thread(thread.join, 5)
        assert not thread.is_alive()

    def refused(self, call: int = 1) -> ReadOnlyError:
        """What the write on ``call`` was refused with."""
        answered = self.answers[call - 1]
        assert isinstance(answered, ReadOnlyError), f"refused at once, as it was asked: {answered!r}"
        return answered

    def as_before(self) -> None:
        """Nothing the function wrote landed, and the garage told nothing."""
        [garage] = self.net.place("Garages").tokens
        assert garage.place("Bay").tokens == ["Old car"]
        assert self.garage.drain_events() == []


@pytest.mark.parametrize("then", ["returns", "raises", "passes_on"])
@pytest.mark.parametrize("limit", ["timed_out", "deadline_passed"])
@pytest.mark.parametrize("runs", ["thread", "async", "inline"])
def test_a_write_past_the_limit_is_refused_at_once_and_the_firing_fails_by_the_limit(
    runs: str, limit: str, then: str,
):
    parking = Parking(runs, limit, then)

    async def go() -> Firing:
        firing = await parking.ended()
        refusal = parking.refused()
        assert str(refusal) == refusal_words(firing.id, WHY[limit])
        assert (refusal.asked, refusal.net, refusal.act) == (
            f"the abandoned transition function of firing {firing.id} of transition 'Park'", "Garage",
            "a put at place 'Bay'",
        )
        if runs != "inline":
            assert firing.outcome is None, "no call has noticed the limit"
            flight = firing._flight
            assert flight is not None
            firing_ids = flight.firing_ids
            assert firing_ids.writes == [] and firing_ids.write_events == [], "nothing recorded to land"
            assert firing_ids.refusal is None and all(hold.refusal is None for hold in firing_ids.held), (
                "the refusal kept nowhere"
            )
            await NetOperations.catch_up(parking.net)
        return firing

    firing = asyncio.run(go())
    refusal = parking.refused()
    outcome = firing.outcome
    assert outcome is not None and outcome.kind == limit and outcome.error is not None, "failed by the limit"
    cause = outcome.error.__cause__
    assert isinstance(cause, TimedOutError if limit == "timed_out" else DeadlinePassedError)
    told = parking.net.drain_events()
    assert [type(event).__name__ for event in told] == ["Launched", "Failed"], "nothing else told"
    failed = told[1]
    assert isinstance(failed, Failed) and (failed.kind, failed.abandoned) == (limit, False)
    later = outcome.error.later
    if then == "returns":
        assert str(cause).endswith(": it ended late, and its result is refused")
        assert failed.error == words(cause), "the limit alone: the refusal is not told"
        assert later is None and _Refusals.later_on(failed) is None and cause.__cause__ is None
    elif then == "raises":
        assert str(cause).endswith(": it failed late")
        assert isinstance(later, LaterFailure) and later.kind == "transition_function"
        assert isinstance(later.error, Broke) and cause.__cause__ is later.error, "its own failure, as ever"
        assert failed.error == f"{words(cause)}; then its transition function failed: Broke: the barrier stuck"
    else:
        assert str(cause).endswith(": it failed late")
        assert isinstance(later, LaterFailure) and later.kind == "transition_function"
        assert later.error is refusal and cause.__cause__ is refusal, "passed on, the refusal is its own failure"
        assert failed.error == f"{words(cause)}; then its transition function failed: {words(refusal)}"
    parking.as_before()


@pytest.mark.parametrize("judged_by", ["its_landing", "a_call_that_looks"])
def test_the_limit_a_write_finds_first_is_the_one_its_firing_fails_by(judged_by: str):
    """The write finds the deadline passed and the real-time limit not; the real-time
    limit passes too before the firing ends. The firing fails past its deadline, as its
    write was told, whether its landing judges the function's late return (inline) or a
    call finds it still running (on a thread)."""
    looks = judged_by == "a_call_that_looks"
    more = datetime.timedelta(seconds=TEN_MINUTES)
    parking = Parking(
        "thread" if looks else "inline", "deadline_passed", held_after=looks, after=None if looks else more,
    )

    async def go() -> Firing:
        firing = await NetOperations.fire(parking.net, "Park")
        assert firing is not None
        if looks:
            assert await asyncio.to_thread(parking.wrote.wait, 5), "the function never wrote"
            parking.source.move_on(more)
            await NetOperations.wait(parking.net, [firing])
            parking.go_on_after.set()
            await parking.joined()
            await NetOperations.catch_up(parking.net)
        return firing

    firing = asyncio.run(go())
    assert str(parking.refused()) == refusal_words(firing.id, WHY["deadline_passed"])
    outcome = firing.outcome
    assert outcome is not None and outcome.kind == "deadline_passed", outcome
    assert outcome.error is not None and isinstance(outcome.error.__cause__, DeadlinePassedError)
    [failed] = [event for event in parking.net.drain_events() if isinstance(event, Failed)]
    assert (failed.kind, failed.abandoned) == ("deadline_passed", looks)
    assert failed.error == words(outcome.error.__cause__), "the deadline alone"
    parking.as_before()


def test_the_limit_found_as_its_function_would_start_is_the_one_its_firing_fails_by(
    monkeypatch: pytest.MonkeyPatch,
):
    """The function's thread is held before it calls the function while the deadline
    passes and the real-time limit does not; let go on, it finds the function late and
    never calls it. The real-time limit then passes too before a call looks: the firing
    fails past its deadline, the limit found first, its function never run."""
    parking = Parking("thread", "deadline_passed")
    held = HeldStarts(monkeypatch)

    async def go() -> Firing:
        firing = await NetOperations.fire(parking.net, "Park")
        assert firing is not None
        await held.at_the_gate()
        parking.source.move_on(PAST["deadline_passed"])
        await held.let_through(1)
        parking.source.move_on(datetime.timedelta(seconds=TEN_MINUTES))
        await NetOperations.wait(parking.net, [firing])
        return firing

    firing = asyncio.run(go())
    assert parking.calls == 0, "never called"
    outcome = firing.outcome
    assert outcome is not None and outcome.kind == "deadline_passed", outcome
    assert outcome.error is not None and isinstance(outcome.error.__cause__, DeadlinePassedError)
    parking.as_before()


def test_a_later_try_is_not_refused_for_the_limit_an_earlier_try_ran_out_of():
    """The first try writes past its limit, refused, and fails by it; the second writes
    in time, and its write lands. Nothing of the first is left on the firing."""
    parking = Parking("inline", tries=2, late=(1,))

    async def go() -> Firing:
        firing = await NetOperations.fire(parking.net, "Park", wait=True)
        assert firing is not None
        return firing

    firing = asyncio.run(go())
    first = parking.refused(1)
    assert str(first) == refusal_words(firing.id, WHY["timed_out"])
    assert parking.answers[1] is None, "the second try's write was taken"
    assert firing.outcome is not None and firing.outcome.landed and firing.try_number == 2
    told = [event for event in parking.net.drain_events() if isinstance(event, (TryFailed, Landed, Failed))]
    assert [type(event).__name__ for event in told] == ["TryFailed", "Landed"]
    tried = told[0]
    assert tried.kind == "timed_out"
    assert tried.error.endswith(": it ended late, and its result is refused"), "the limit alone"
    [garage] = parking.net.place("Garages").tokens
    assert garage.place("Bay").tokens == ["Old car", "car"], "the second try's car, once"


@pytest.mark.parametrize("how", ["timed_out", "deadline_passed", "cancelled", "cancelled_then_out_of_time"])
def test_a_write_by_a_function_abandoned_once_its_firing_ended_says_why(how: str):
    """The function, on a thread, is held while its firing ends: found past its limit or
    its deadline, or cancelled, the limit passing after the cancel in the last case. It
    then writes, is refused saying why it was abandoned, and returns; the firing is told by
    what ended it alone, and the function's return with no error."""
    limit = "deadline_passed" if how == "deadline_passed" else "timed_out"
    parking = Parking("thread", limit, held=True)

    async def go() -> Firing:
        firing = await NetOperations.fire(parking.net, "Park")
        assert firing is not None
        assert await asyncio.to_thread(parking.begun.wait, 5), "the function never began"
        if how.startswith("cancelled"):
            assert await NetOperations.cancel_in_flight(parking.net) == [firing]
            if how == "cancelled_then_out_of_time":
                parking.source.move_on(PAST["timed_out"])
        else:
            parking.source.move_on(PAST[limit])
            await NetOperations.wait(parking.net, [firing])
        parking.go_on.set()
        await parking.joined()
        await NetOperations.catch_up(parking.net)
        return firing

    firing = asyncio.run(go())
    kind = "cancelled" if how.startswith("cancelled") else limit
    assert str(parking.refused()) == refusal_words(firing.id, WHY[kind]), "why, as the firing failed"
    outcome = firing.outcome
    assert outcome is not None and outcome.kind == kind and outcome.error is not None
    told = parking.net.drain_events()
    [failed] = [event for event in told if isinstance(event, Failed)]
    assert (failed.kind, failed.abandoned) == (kind, True)
    assert failed.error == (CANCELLED if kind == "cancelled" else words(outcome.error.__cause__))
    assert outcome.error.later is None
    [returned] = [event for event in told if isinstance(event, FunctionReturned)]
    assert returned.error is None, "it went on from the refusal and returned"
    parking.as_before()


def test_every_change_a_function_asks_past_its_limit_is_refused_before_anything_else_is_judged():
    """Inline, past its limit, the function asks for each change it could ask while in
    time: a put, a take and a removal in the bay; a put at a place the garage lacks, and
    at the port of the garage's subnet place, each of which is refused for its own fault
    while in time; a scope of that subnet place; and a put into a net it built in time,
    which in time lands at once. Each is refused as abandoned, in its own act's words,
    nothing changes, and the firing is told by its limit alone."""
    source = ManualTime(NINE)
    answers: dict[str, BaseException] = {}
    built: list[Net] = []

    def park(garage: Net) -> PassOn[Net]:
        [old] = garage.place("Bay")._token_ids
        shelf = NetOperations.build([Place("Shelf", str)], exposed=True, template="Shelf")
        built.append(shelf)
        source.move_on(PAST["timed_out"])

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
        return PassOn(garage)

    held = garage()
    net = NetOperations.build([
        Place("Garages", Net, [held], nested=True),
        Transition(
            "Park", park, inputs=[Arcs.take("garage", "Garages", reaches=[Arcs.reach("Bay", at_most="any", removes_at_most="any")])],
            outputs=[Arcs.output("back", "Garages", passes_on="garage")], inline=True, real_time_limit=LIMIT,
        ),
    ], clock=Clock.real(source), record_events=True)
    held.drain_events()
    firing = asyncio.run(NetOperations.fire(net, "Park"))
    assert firing is not None and firing.outcome is not None and firing.outcome.kind == "timed_out"
    assert len(answers) == 7, sorted(answers)
    for act, refusal in answers.items():
        assert isinstance(refusal, ReadOnlyError), (act, refusal)
        where = "Shelf" if act.endswith("'Shelf'") else "Garage"
        assert str(refusal) == refusal_words(firing.id, WHY["timed_out"], act, where), act
    [failed] = [event for event in net.drain_events() if isinstance(event, Failed)]
    assert firing.outcome.error is not None and failed.error == words(firing.outcome.error.__cause__)
    assert firing.outcome.error.later is None, "nothing told after the limit"
    [garage_back] = net.place("Garages").tokens
    assert garage_back.place("Bay").tokens == ["Old car"] and held.drain_events() == []
    workshop = garage_back.subnet("Workshop")
    assert workshop is not None and workshop.place("Door").tokens == []
    assert built[0].place("Shelf").tokens == []
