"""How a firing ends, crossed: what ends it, how its function runs, what the function
does at or after that moment, and who lands or notices it. For every combination that
can occur, the decided rules hold:

- the kind told is that of what ended the firing first, and a failure of its function
  afterwards is told after it and never in its place;
- a firing ended from outside places no output, and its tokens go back;
- a change its function asks once the end has come is refused at once and is not told
  as a failure of its own, while a net it built stays its own;
- the thread limit is never exceeded, and every share is given back by the end;
- nothing lands twice.

What ends ``Park``: it lands; its function raises; its try fails with a try remaining,
the next landing; its real-time limit or its net-time deadline is reached, the function
moving the clock past it itself; a cancel of what is in flight; a run's cancel; a run's
cancel once the function has passed its real-time limit or its deadline, which no call
has noticed; a run's stop. ``Park`` runs on a thread, as a task or inline. At the moment its end comes, its
function returns, raises, writes into the garage it took, reads it, changes a net it
built, or keeps running, to do all three once the end has been noticed. Who lands or
notices it: the call that launched it, a catch-up of its net, a catch-up of a net
inside the tree, a sequential or a concurrent run's round, or the runner's wake. A
cancel's own turn is filled by the test (``Flights.stop`` wrapped), and a call that
finds a limit passed waits until the function that passed it has returned
(``Flights._overdue`` wrapped), so that every interleaving is the test's choice.

A combination that cannot occur is left out by ``cannot_occur``, which says why. A
cancel asks the cancel of every firing in the tree before it ends any, so ``Park``, in
a net inside, is cancelled whoever lands it in the turn of a firing around it.
Functions wait at events the test sets, and time moves only by hand; no test waits by
time."""

import asyncio
import datetime
import threading
from dataclasses import dataclass
from typing import Any, Optional

import pytest

from petritype import (
    Arcs, Clock, ExecutionMode, Failed, FiringInfo, FunctionReturned, Landed, Launched, ManualTime, Net, NestedNets,
    NetOperations, NotCarriedError, PassOn, Place, ReadOnlyError, Results, RunContext, Runner, SubnetPlace,
    ThreadLimits, Timings, Transition, TransitionFailedError, TryFailed, petri_net,
)
from petritype.core.firings import Flights
from tests.test_a_write_past_its_firing_s_limit_is_refused_at_once import WHY, garage, refusal_words
from tests.test_runner_owner import Harness

NINE = datetime.datetime(2026, 12, 21, 9, tzinfo=datetime.timezone.utc)
CANCELLED = "CancelledError: the firing was cancelled before it landed"
BROKE = "Broke: the car broke"

ENDS = [
    "lands", "raises", "tries_again", "real_time_limit", "deadline", "cancel", "run_cancelled",
    "real_time_limit_then_run_cancelled", "deadline_then_run_cancelled", "run_stopped",
]
RUNS = ["thread", "async", "inline"]
DOES = ["returns", "raises", "writes", "reads", "changes_own", "keeps_running"]
WHO = ["the call", "a catch-up of its net", "a catch-up of a net inside", "a sequential run", "a concurrent run",
       "the runner's wake"]

BY_ITS_FUNCTION = {"lands", "raises", "tries_again", "run_stopped"}  # a run's stop ends nothing from outside
# A run's cancel once the function has passed its limit, unnoticed: the limit came first.
PAST_THEN_CANCELLED = {"real_time_limit_then_run_cancelled", "deadline_then_run_cancelled"}
FROM_OUTSIDE = {"real_time_limit", "deadline", "cancel", "run_cancelled", *PAST_THEN_CANCELLED}
CANCELS = {"cancel", "run_cancelled", *PAST_THEN_CANCELLED}
RUN_CANCELS = {"run_cancelled", *PAST_THEN_CANCELLED}
PASSES_A_LIMIT = {"real_time_limit", "deadline", *PAST_THEN_CANCELLED}
DEADLINES = {"deadline", "deadline_then_run_cancelled"}
KIND = {"real_time_limit": "timed_out", "deadline": "deadline_passed", "cancel": "cancelled",
        "run_cancelled": "cancelled", "real_time_limit_then_run_cancelled": "timed_out",
        "deadline_then_run_cancelled": "deadline_passed"}
RUNS_A_RUN = {"a sequential run", "a concurrent run"}
CATCH_UPS = {"a catch-up of its net", "a catch-up of a net inside"}


class Broke(Exception):
    """``Park``'s own failure."""


def cannot_occur(end: str, runs: str, does: str, who: str) -> Optional[str]:
    """Why the combination cannot occur, or ``None`` where it can."""
    if runs == "inline" and end in {*CANCELS, "run_stopped"}:
        return "an inline function runs within the call that launches it: no cancel or stop comes while it runs"
    if runs == "inline" and who != "the call":
        return "an inline firing has landed, failed or gone between tries before the call that launched it answers"
    if does == "keeps_running" and (end not in FROM_OUTSIDE or runs == "inline"):
        return "only an end from outside leaves a function running, and an inline one cannot be cut off"
    if end in PAST_THEN_CANCELLED and runs == "thread" and does != "keeps_running":
        return "a function on a thread still running as the run's cancel finds its limit passed is abandoned there"
    if end in PAST_THEN_CANCELLED and who in CATCH_UPS:
        return "the run's cancel finds the limit passed and fails the firing by it first: no other call lands it"
    if end == "lands" and does == "raises":
        return "a function that raises does not land"
    if end in {"raises", "tries_again"} and does == "returns":
        return "a function that returns fails no firing and no try"
    if who == "the runner's wake" and end in CANCELS:
        return "the runner cancels only as it resets or loads, one request at a time: its wake never comes inside that"
    if who == "the call" and end in {*RUN_CANCELS, "run_stopped"}:
        return "the call is the run, crossed by its mode"
    return None


CASES = [
    pytest.param(end, runs, does, who, id=f"{end}-{runs}-{does}-{who}")
    for end in ENDS for runs in RUNS for does in DOES for who in WHO
    if cannot_occur(end, runs, does, who) is None
]


@dataclass
class Case:
    end: str
    runs: str
    does: str
    who: str

    @property
    def lands(self) -> bool:
        return self.end in {"lands", "tries_again"} or (self.end == "run_stopped" and self.does != "raises")

    @property
    def abandoned(self) -> bool:
        return self.does == "keeps_running"

    @property
    def gated(self) -> bool:
        """Whether a call that finds the limit passed waits for the function's return: one
        on a thread, since an async one passes it and ends within one turn of the loop."""
        return self.end in {"real_time_limit", "deadline"} and self.runs == "thread" and not self.abandoned


class Yard:
    """``Garages -(Park)-> Parked, Done``, and ``Cars -(Idle)-> Cars``, with the subnet
    place ``Lot``, a net inside. ``Park`` takes a garage, reaching its port ``Bay``; it
    builds ``Shelf`` as it begins. ``Idle``, async, waits until it is cancelled: it is
    launched beside ``Park`` for a cancel, so that the cancel has a turn to give."""

    def __init__(self, case: Case) -> None:
        self.case = case
        self.source = ManualTime(NINE)
        self.begun, self.gate, self.past, self.returned, self.released = (threading.Event() for _ in range(5))
        self.answers: dict[str, Optional[BaseException]] = {}
        self.notes: list[str] = []  # the notes on what a cancelled run ended with
        self.calls = 0
        self.shelves: list[Net] = []
        self.events: list[Any] = []
        self.in_use: list[Any] = []
        self.loop_events: dict[str, asyncio.Event] = {}
        self.garage = garage()
        self.net = self.build()

    def build(self) -> Net:
        end, runs = self.case.end, self.case.runs
        limits: dict[str, Any] = {"real_time_limit": 5}
        if end in DEADLINES:
            limits = {"real_time_limit": 600, "net_time_deadline": Timings.after(datetime.timedelta(minutes=1))}
        if end == "tries_again":
            limits["tries"] = 2
            limits["wait_between_tries"] = Timings.after(datetime.timedelta(0))
        clock = Clock.simulated(NINE, rate=1, source=self.source) if end in DEADLINES else Clock.real(self.source)
        lot = NetOperations.build([Place("Gate", str, port=True)], exposed=True, template="Lot")
        return NetOperations.build([
            Place("Garages", Net, [self.garage], nested=True), Place("Parked", Net, nested=True), Place("Done", str),
            Place("Cars", str, ["idle"] if end in CANCELS else []), SubnetPlace("Lot", lot),
            Transition(
                "Park", self.park_async if runs == "async" else self.park,
                inputs=[Arcs.take("garage", "Garages", reaches=[Arcs.reach("Bay", at_most="any")])],
                outputs=[Arcs.output("back", "Parked", passes_on="garage"), Arcs.output("done", "Done")],
                inline=runs == "inline", **limits,
            ),
            Transition("Idle", self.idle, inputs=[Arcs.take("car", "Cars")], outputs=[Arcs.output("car", "Cars")]),
        ], clock=clock, template="Yard")

    # --- the functions ---

    def result(self, garage: Net) -> Results:
        return Results(back=PassOn(garage), done="parked")

    def ask(self, name: str, garage: Net) -> None:
        """Ask one act, keeping what it came to."""
        acts = {
            "writes": lambda: NestedNets.put(garage, "Bay", ["car"]),
            "reads": lambda: NetOperations.firings_in_flight(garage),
            "changes_own": lambda: NestedNets.put(self.shelves[-1], "Shelf", ["box"]),
        }
        try:
            acts[name]()
        except Exception as error:  # noqa: BLE001 - what each act came to is the test's to read
            self.answers[name] = error
        else:
            self.answers[name] = None

    def act(self, garage: Net) -> Results:
        """What the function does at the moment its end comes, and how it ends."""
        does = self.case.does
        if does in {"writes", "reads", "changes_own"}:
            self.ask(does, garage)
        if does == "raises" or self.case.end in {"raises", "tries_again"}:
            raise Broke("the car broke")
        return self.result(garage)

    def after_the_end(self, garage: Net) -> Results:
        """A function that kept running, once its end was noticed: all three acts."""
        for name in ("writes", "reads", "changes_own"):
            self.ask(name, garage)
        return self.result(garage)

    def pass_the_limit(self) -> None:
        if self.case.end in PASSES_A_LIMIT:
            self.source.move_on(datetime.timedelta(minutes=2))
            self.past.set()

    def begin(self) -> bool:
        """Count the call and build ``Shelf``; whether this is a later try, which lands."""
        self.calls += 1
        self.shelves.append(NetOperations.build([Place("Shelf", str)], exposed=True, template="Shelf"))
        return self.case.end == "tries_again" and self.calls > 1

    def park(self, garage: Net) -> Results:
        if self.begin():
            return self.result(garage)
        if self.case.runs != "inline":
            self.begun.set()
            assert self.gate.wait(5), "the test never opened the gate"
        self.pass_the_limit()
        if self.case.abandoned:
            assert self.released.wait(5), "the test never let it go on"
            return self.after_the_end(garage)
        return self.act(garage)

    async def park_async(self, garage: Net) -> Results:
        if self.begin():
            return self.result(garage)
        self.loop_events["begun"].set()
        if self.case.end in PAST_THEN_CANCELLED:
            await self.loop_events["gate"].wait()
            self.pass_the_limit()
        if self.case.end in CANCELS:
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                if self.case.abandoned:
                    await self.keep_running()
                    return self.after_the_end(garage)
                return self.act(garage)
        await self.loop_events["gate"].wait()
        self.pass_the_limit()
        if self.case.abandoned:
            await self.keep_running()
            return self.after_the_end(garage)
        return self.act(garage)

    async def keep_running(self) -> None:
        """Wait to be let go on, through every cancel of its task."""
        while True:
            try:
                await self.loop_events["released"].wait()
                return
            except asyncio.CancelledError:
                continue

    async def idle(self, car: str) -> str:
        await asyncio.Event().wait()
        return car

    # --- what the test does ---

    def on_the_loop(self) -> None:
        """The events the test and an async function wait at, made on the running loop."""
        for name in ("begun", "gate", "released", "run waits", "landed"):
            self.loop_events[name] = asyncio.Event()

    def watch(self, net: Net) -> None:
        def observer(event: Any, path: Any, _net: Net) -> None:
            if path == () and getattr(event, "transition", None) == "Park":
                self.events.append(event)
            self.in_use.append((
                type(event).__name__, getattr(event, "transition", None),
                ThreadLimits.in_use(ThreadLimits.of_net(net)),
            ))

        NetOperations.observe(net, observer)

    async def open_the_gate(self) -> None:
        if self.case.runs == "async":
            self.loop_events["gate"].set()
        else:
            self.gate.set()

    async def let_go_on(self) -> None:
        """Let ``Park``'s function go on, on a thread or as a task, which an abandoned
        one waits for (``keep_running``): as a test lets it, and as it ends however it
        ends, so that a check that fails first fails, the loop closing."""
        self.gate.set()
        self.released.set()
        released = self.loop_events.get("released")
        if released is not None:
            released.set()

    async def until_begun(self) -> None:
        if self.case.runs == "async":
            await self.loop_events["begun"].wait()
        elif self.case.runs == "thread":
            assert await asyncio.to_thread(self.begun.wait, 5), "Park never began"

    async def until_past(self) -> None:
        """Until ``Park``'s function has moved the clock past its limit."""
        assert await asyncio.to_thread(self.past.wait, 5), "Park never passed its limit"

    async def until_returned(self) -> None:
        """Until ``Park``'s function, on a thread or as a task, has come to something."""
        assert await asyncio.to_thread(self.returned.wait, 5), "Park never returned"


def patched(yard: Yard, monkeypatch: pytest.MonkeyPatch) -> None:
    """Know when ``Park``'s function has returned; have a call that finds its limit
    passed wait until it has, and so find it ended; and note when a run waits. The wait
    is where the call has read the time, so that the function cannot pass the limit
    after the test has looked and before the call has."""
    returned, overdue = Flights._returned, Flights._overdue

    def watched(flight: Any, *args: Any, **kwargs: Any) -> None:
        returned(flight, *args, **kwargs)
        if flight.transition.name == "Park" and flight.done is not None:
            yard.returned.set()

    def looked(flight: Any) -> Any:
        kind = overdue(flight)
        if kind is None or not yard.case.gated or flight.transition.name != "Park" or yard.returned.is_set():
            return kind
        assert yard.returned.wait(5), "Park never returned"
        return None  # it ended before the call could end its firing: the call lands what it came to

    monkeypatch.setattr(Flights, "_returned", staticmethod(watched))
    monkeypatch.setattr(Flights, "_overdue", staticmethod(looked))
    waits = Flights.until_any_returns_or_starts

    async def run_waits(*args: Any, **kwargs: Any) -> None:
        yard.loop_events["run waits"].set()
        if yard.case.end in PAST_THEN_CANCELLED:
            await asyncio.Event().wait()  # the run looks no more: its cancel is the first call to find the limit
        if yard.case.end == "run_stopped" and yard.case.who in CATCH_UPS:
            await yard.loop_events["landed"].wait()  # so that the catch-up, not the run, lands it
        await waits(*args, **kwargs)

    monkeypatch.setattr(Flights, "until_any_returns_or_starts", staticmethod(run_waits))


def in_the_turn(yard: Yard, monkeypatch: pytest.MonkeyPatch, lander: Any) -> None:
    """In a cancel's turn, once ``Flights.stop`` has given the async functions theirs:
    ``Park`` on a thread does its act there, and once it has returned the lander lands
    what it can."""
    stop = Flights.stop
    done: list[bool] = []

    async def stop_then(flights: Any) -> None:
        await stop(flights)
        if done or not any(flight.transition.name == "Park" for flight in flights):
            return
        done.append(True)
        if yard.case.abandoned:
            return  # it keeps running: nothing comes to land in the turn
        if yard.case.runs == "thread":
            await yard.open_the_gate()
            await yard.until_returned()
        await lander()

    monkeypatch.setattr(Flights, "stop", staticmethod(stop_then))


async def ended(run: Optional[asyncio.Future]) -> Optional[BaseException]:
    """What a run ended with, ``None`` where it ended well."""
    if run is None:
        return None
    try:
        await run
    except BaseException as error:  # noqa: BLE001 - what the run ended with is the test's to read
        return error
    return None


async def drive(yard: Yard, monkeypatch: pytest.MonkeyPatch) -> Optional[BaseException]:
    """End and land ``Park`` as the case says; hand back what a run ended with."""
    case, net = yard.case, yard.net
    yard.on_the_loop()
    yard.watch(net)
    patched(yard, monkeypatch)
    lot = net.subnet("Lot")
    assert lot is not None

    async def lander() -> None:
        if case.who == "a catch-up of its net":
            await NetOperations.catch_up(net)
        elif case.who == "a catch-up of a net inside":
            await NetOperations.catch_up(lot)
        elif case.who in RUNS_A_RUN and case.end == "cancel":
            await yard.loop_events["landed"].wait()

    land = Flights.land

    def landing(flight: Any) -> Any:
        try:
            return land(flight)
        finally:
            if flight.transition.name == "Park":
                yard.loop_events["landed"].set()

    monkeypatch.setattr(Flights, "land", staticmethod(landing))
    mode = ExecutionMode.SEQUENTIAL if case.who == "a sequential run" else ExecutionMode.CONCURRENT
    if case.end in CANCELS:
        in_the_turn(yard, monkeypatch, lander)
        assert await NetOperations.fire(net, "Idle") is not None
    launching: Optional[asyncio.Future] = None
    if case.who == "the call" and case.end in {"lands", "raises", "tries_again", "real_time_limit", "deadline"} \
            and case.runs != "inline":
        launching = asyncio.ensure_future(NetOperations.fire(net, "Park", wait=True, threads=1))
    else:
        handle = await NetOperations.fire(net, "Park", threads=1)
        assert handle is not None
    await yard.until_begun()
    if case.end != "tries_again":
        for name in ("Park", "Idle"):  # so that no run fires either again with what an end puts back
            NetOperations.switch_off(net, name)
    run: Optional[asyncio.Future] = None
    stop = asyncio.Event()
    if case.who in RUNS_A_RUN or case.end in {*RUN_CANCELS, "run_stopped"}:
        context = RunContext(net=net, mode=mode, stop=stop)
        run = asyncio.ensure_future(
            Runner.run_indefinitely(context) if case.end == "run_stopped" else Runner.run(context),
        )
        await yard.loop_events["run waits"].wait()

    if case.end == "cancel":
        await NetOperations.cancel_in_flight(net)
    elif case.end in RUN_CANCELS:
        assert run is not None
        if case.end in PAST_THEN_CANCELLED:
            await yard.open_the_gate()
            await yard.until_past()
        run.cancel()
        cancelled = await ended(run)
        assert isinstance(cancelled, asyncio.CancelledError)
        yard.notes = getattr(cancelled, "__notes__", [])
        run = None
    elif case.end == "run_stopped":
        stop.set()
        await yard.open_the_gate()
        if case.who in CATCH_UPS:
            await yard.until_returned()
            await lander()
    else:
        await yard.open_the_gate()
        if launching is not None:
            await launching
        elif case.who in CATCH_UPS:
            await until_it_ends(yard, lander)
    error = await ended(run)
    if case.abandoned:
        await yard.let_go_on()
        [record] = list(net._abandoned)
        assert await asyncio.to_thread(record.returned.wait, 5)
    await NetOperations.catch_up(net)  # tells a return, and lands nothing more
    if case.end in RUN_CANCELS:
        # Checked once the function has been let go on: one that keeps running keeps the loop from closing.
        assert any("so abandoned: Park" in note for note in yard.notes) == case.abandoned, yard.notes
    return error


async def until_it_ends(yard: Yard, lander: Any) -> None:
    """Land by the lander until ``Park`` has ended: a try that fails launches the next,
    which the next landing lands."""
    while not any(isinstance(event, (Landed, Failed)) for event in yard.events):
        flight = next(iter(flight for flight in yard.net._live.values() if flight.transition.name == "Park"), None)
        if flight is not None and flight.firing_ids.next_try_ms is not None:
            # A catch-up of any net of the tree launches the tries due in every net of it (``rules/firing.md`` 2).
            await lander()
            assert flight.firing_ids.next_try_ms is None, "the lander launched the try due"
            continue
        if flight is not None:
            await Flights.until_any_returns([flight])
            if yard.case.gated:
                await yard.until_returned()
        await lander()


async def drive_the_runner(yard: Yard, monkeypatch: pytest.MonkeyPatch) -> None:
    """Load the yard in the runner, fire ``Park`` by a request, and let the runner's
    wake land it or notice its end."""
    yard.on_the_loop()
    patched(yard, monkeypatch)

    @petri_net(name="yard")
    def factory() -> Net:
        return yard.net

    h = Harness(factory, real_time=yard.source)
    load: dict[str, Any] = {"net": "yard", "params": {}, "threads": 1}
    if yard.case.end in DEADLINES:
        load["clock"] = {"kind": "simulated", "start": "2026-12-21T09:00:00Z", "rate": 1}
    lines = await h.send("load", load)
    assert "result" in lines[-1], lines
    loaded = h.owner._loaded
    assert loaded is not None
    yard.net = loaded.outer.net
    yard.watch(yard.net)
    if yard.case.end == "run_stopped":  # the runner's own run fires Park, and is stopped as Park runs
        lines = await h.send("start", {}, land=False)
        assert any("result" in line for line in lines), lines
        await yard.until_begun()
        lines = await h.send("stop", {}, land=False)
    else:
        lines = await h.send("fire", {"transition": "Park"}, land=False)
        await yard.until_begun()
    assert any("result" in line for line in lines), lines
    await yard.open_the_gate()
    while h.pending:
        await h.land()
    if yard.case.abandoned:
        await yard.let_go_on()
        await h.returned()


@pytest.mark.parametrize("end, runs, does, who", CASES)
def test_a_firing_ends_once_as_what_ended_it_first(end: str, runs: str, does: str, who: str,
                                                  monkeypatch: pytest.MonkeyPatch):
    case = Case(end, runs, does, who)
    yard = Yard(case)

    async def go() -> Optional[BaseException]:
        try:
            if who == "the runner's wake":
                await drive_the_runner(yard, monkeypatch)
                return None
            return await drive(yard, monkeypatch)
        finally:
            await yard.let_go_on()  # else a function that keeps running holds the loop open past a failed check

    error = asyncio.run(go())
    net = yard.net
    told = yard.events
    ends = [event for event in told if isinstance(event, (Landed, Failed))]
    assert len(ends) == 1, f"it ends once: {ends}"
    [last] = ends
    tries = [event for event in told if isinstance(event, TryFailed)]
    assert len(tries) == (1 if end == "tries_again" else 0)
    if tries:
        assert (tries[0].kind, tries[0].error) == ("transition_function", BROKE)
    [garage_now] = net.place("Parked").tokens if case.lands else net.place("Garages").tokens
    if case.lands:
        assert isinstance(last, Landed)
        assert net.place("Done").tokens == ["parked"] and net.place("Garages").tokens == []
        written = does == "writes" and end != "tries_again"
        assert garage_now.place("Bay").tokens == (["Old car", "car"] if written else ["Old car"])
    else:
        assert isinstance(last, Failed)
        assert net.place("Done").tokens == [] and net.place("Parked").tokens == [], "no output placed"
        assert garage_now.place("Bay").tokens == ["Old car"], "its tokens back, and nothing it wrote"
        assert last.kind == KIND.get(end, "transition_function")
        assert last.abandoned == case.abandoned
        then = f"; then its transition function failed: {BROKE}"
        if end in FROM_OUTSIDE:
            lead = {
                "cancelled": CANCELLED,
                "timed_out": f"TimedOutError: firing {last.firing} of transition 'Park' ran out of its "
                             f"real_time_limit of 5 s",
                "deadline_passed": f"DeadlinePassedError: firing {last.firing} of transition 'Park' had not landed by "
                                   f"its net-time deadline",
            }[KIND[end]]
            assert last.error.startswith(lead), last.error
            assert last.error.endswith(then) if does == "raises" else "; then" not in last.error, last.error
        else:
            assert last.error == BROKE
        if run_ended_by(case):
            assert isinstance(error, TransitionFailedError)
    returns = [event for event in told if isinstance(event, FunctionReturned)]
    assert len(returns) == (1 if case.abandoned else 0)
    if returns:
        assert told.index(returns[0]) > told.index(last), "its return is told after its end"
        assert returns[0].error is None, "a change refused once abandoned is not told"
    expect_answers(yard, last)
    expect_threads(yard)
    assert ThreadLimits.in_use(ThreadLimits.of_net(net)) == 0, "every share given back"


def expect_threads(yard: Yard) -> None:
    """The threads in use, read as each event is told: ``Park`` on a thread holds one
    from the launch of each try until its landing, its failure or its try's failure is
    told, and an abandoned function's until its return is told, as each of ``Park``'s
    events says, and never goes above the thread limit, 1. An async or an inline
    function holds none."""
    held = 0
    for event, transition, in_use in yard.in_use:
        assert in_use <= 1, yard.in_use
        if transition != "Park":
            continue
        if yard.case.runs == "thread":
            if event in {"Launched", "TryLaunched"}:
                held = 1
            elif event in {"Landed", "TryFailed", "FunctionReturned"}:
                held = 0
            elif event == "Failed":
                held = 1 if yard.case.abandoned else 0
        assert in_use == held, (event, in_use, yard.in_use)


def run_ended_by(case: Case) -> bool:
    """Whether a run of the library's going as ``Park`` failed ends with its failure."""
    return case.who in RUNS_A_RUN and case.end in {"raises", "real_time_limit", "deadline"} or (
        case.end == "run_stopped" and case.does == "raises" and case.who != "the runner's wake"
    )


def expect_answers(yard: Yard, last: Any) -> None:
    """What each act the function asked came to: a change to its tree asked once the
    end has come is refused at once; a reading of it once its firing has ended is
    refused; a change to a net it built is done."""
    case = yard.case
    for name, answer in yard.answers.items():
        if name == "changes_own":
            assert answer is None, answer
            assert yard.shelves[0].place("Shelf").tokens == ["box"]
            continue
        refused = case.end in FROM_OUTSIDE
        if name == "reads":
            refused = case.abandoned  # its firing had ended before it read
            assert (answer is not None) == refused, answer
            if refused:
                assert isinstance(answer, NotCarriedError)
            continue
        assert (answer is not None) == refused, answer
        if refused:
            assert isinstance(answer, ReadOnlyError)
            assert str(answer) == refusal_words(last.firing, WHY[KIND[case.end]]), answer


# --- a run's cancel and what came first ----------------------------------------------------------


def a_lot(source: ManualTime, park: Any) -> Net:
    """``Cars -(Park)-> Parked``, ``Park`` async, its real-time limit 5 s, on a clock
    that reads ``source``."""
    return NetOperations.build([
        Place("Cars", str, ["car"]), Place("Parked", str),
        Transition("Park", park, inputs=[Arcs.take("car", "Cars")], outputs=[Arcs.output("parked", "Parked")],
                   real_time_limit=5),
    ], clock=Clock.real(source))


def a_run_that_looks_no_more(monkeypatch: pytest.MonkeyPatch, waits: asyncio.Event) -> None:
    """A run, once it waits, looks no more until it is cancelled."""
    async def forever(*_args: Any, **_kwargs: Any) -> None:
        waits.set()
        await asyncio.Event().wait()

    monkeypatch.setattr(Flights, "until_any_returns_or_starts", staticmethod(forever))


@pytest.mark.parametrize("mode", [ExecutionMode.SEQUENTIAL, ExecutionMode.CONCURRENT])
def test_a_run_s_cancel_lands_nothing_an_async_function_returned_in_time(mode, monkeypatch: pytest.MonkeyPatch):
    """While the run waits, ``Park`` returns well within its limit, and no call has yet
    been told, its task's own call to say so held back; then the real time passes its
    limit, and the run is cancelled. No limit ended the firing, its function having
    ended in time: it fails as cancelled, its result refused, as a run's cancel lands
    nothing first."""
    source = ManualTime(NINE)
    gate = asyncio.Event()

    async def park(car: str) -> str:
        await gate.wait()
        return car

    net = a_lot(source, park)
    ended_calls = Flights._task_ended
    held: list[bool] = []

    def held_back(flight: Any, task: Any, running: Any = None) -> None:
        if running is not None and not held:
            held.append(True)  # its task's own call; whoever looks next tells it
            return
        ended_calls(flight, task, running)

    monkeypatch.setattr(Flights, "_task_ended", staticmethod(held_back))
    waits = asyncio.Event()
    a_run_that_looks_no_more(monkeypatch, waits)

    async def go() -> Any:
        firing = await NetOperations.fire(net, "Park")
        assert firing is not None
        NetOperations.switch_off(net, "Park")
        run = asyncio.ensure_future(Runner.run(RunContext(net, mode=mode)))
        await waits.wait()
        task = firing._flight.task if firing._flight is not None else None
        assert task is not None and not task.done()
        gate.set()
        for _ in range(100):
            await asyncio.sleep(0)
        assert task.done() and held, "it returned, and no call was told"
        source.move_on(datetime.timedelta(seconds=10))
        run.cancel()
        assert isinstance(await ended(run), asyncio.CancelledError)
        return firing

    firing = asyncio.run(go())
    assert firing.outcome is not None and firing.outcome.kind == "cancelled", firing.outcome
    assert net.place("Parked").tokens == [] and net.place("Cars").tokens == ["car"]


def test_a_run_s_cancel_keeps_a_cancel_asked_before_it(monkeypatch: pytest.MonkeyPatch):
    """``cancel_in_flight`` asks the cancel of ``Park``, which runs on through every
    cancellation; in its turn the real time passes ``Park``'s limit and the run is
    cancelled. The cancel came first: the firing fails as cancelled, its function
    abandoned as cancelled, not by the limit that passed after."""
    source = ManualTime(NINE)
    released = asyncio.Event()

    async def park(car: str) -> str:
        while True:
            try:
                await released.wait()
                return car
            except asyncio.CancelledError:
                continue

    net = a_lot(source, park)
    waits = asyncio.Event()
    a_run_that_looks_no_more(monkeypatch, waits)
    stop = Flights.stop
    turns: list[bool] = []

    async def go() -> Any:
        firing = await NetOperations.fire(net, "Park")
        assert firing is not None
        NetOperations.switch_off(net, "Park")
        run = asyncio.ensure_future(Runner.run(RunContext(net)))
        await waits.wait()

        async def stop_then(flights: Any) -> None:
            await stop(flights)
            if turns:
                return
            turns.append(True)  # the turn of cancel_in_flight, its cancel asked
            source.move_on(datetime.timedelta(seconds=10))
            run.cancel()
            assert isinstance(await ended(run), asyncio.CancelledError)

        monkeypatch.setattr(Flights, "stop", staticmethod(stop_then))
        await NetOperations.cancel_in_flight(net)
        assert turns
        [record] = list(net._abandoned)
        kind = record.kind
        released.set()
        await asyncio.sleep(0)
        await NetOperations.catch_up(net)
        return firing, kind

    firing, kind = asyncio.run(go())
    assert firing.outcome is not None and firing.outcome.kind == "cancelled"
    assert kind == "cancelled", "abandoned as the cancel asked first, not by the limit that passed after"


# --- a cancel asks every firing's cancel in the tree before it ends any --------------------------


class Site:
    """``Cars -(Idle)-> Cars``, ``Idle`` async and waiting until it is cancelled, and a
    yard inside the site, its subnet or the net of a token: ``Garages -(Park)->
    Garages, Done``, ``Park`` taking a garage and reaching its port ``Bay``. ``Park``,
    on a thread or as a task, waits at a gate the test opens, then notes whether its
    firing reads abandoned, puts a car into the bay, keeping what that came to, and
    returns."""

    def __init__(self, where: str, runs: str) -> None:
        self.runs = runs
        self.begun, self.gate = threading.Event(), threading.Event()
        self.loop_events: dict[str, asyncio.Event] = {}
        self.answers: list[Optional[BaseException]] = []
        self.abandoned: list[bool] = []
        self.events: list[tuple[Any, Any]] = []
        self.garage = garage()
        self.yard = NetOperations.build([
            Place("Garages", Net, [self.garage], nested=True), Place("Done", str),
            Transition(
                "Park", self.park_async if runs == "async" else self.park,
                inputs=[Arcs.take("garage", "Garages", reaches=[Arcs.reach("Bay", at_most="any")])],
                outputs=[Arcs.output("back", "Garages", passes_on="garage"), Arcs.output("done", "Done")],
            ),
        ], exposed=True, template="Yard")
        holds = SubnetPlace("Yard", self.yard) if where == "subnet" else Place("Yards", Net, [self.yard], nested=True)
        self.net = NetOperations.build([
            Place("Cars", str, ["idle"]), holds,
            Transition("Idle", self.idle, inputs=[Arcs.take("car", "Cars")], outputs=[Arcs.output("car", "Cars")]),
        ], exposed=True, template="Site")

    def write(self, garage: Net, firing: FiringInfo) -> Results:
        self.abandoned.append(firing.abandoned)
        try:
            NestedNets.put(garage, "Bay", ["car"])
        except ReadOnlyError as refusal:
            self.answers.append(refusal)
        else:
            self.answers.append(None)
        return Results(back=PassOn(garage), done="parked")

    def park(self, garage: Net, firing: FiringInfo) -> Results:
        self.begun.set()
        assert self.gate.wait(5), "the test never opened the gate"
        return self.write(garage, firing)

    async def park_async(self, garage: Net, firing: FiringInfo) -> Results:
        self.loop_events["begun"].set()
        await self.loop_events["gate"].wait()
        return self.write(garage, firing)

    async def idle(self, car: str) -> str:
        await asyncio.Event().wait()
        return car

    async def until_begun(self) -> None:
        if self.runs == "async":
            await self.loop_events["begun"].wait()
        else:
            assert await asyncio.to_thread(self.begun.wait, 5), "Park never began"

    def open_the_gate(self) -> None:
        if self.runs == "async":
            self.loop_events["gate"].set()
        else:
            self.gate.set()


@pytest.mark.parametrize("lander", ["no one", "a catch-up of the yard", "a catch-up of the site"])
@pytest.mark.parametrize("runs", ["thread", "async"])
@pytest.mark.parametrize("where", ["subnet", "token"])
def test_a_cancel_asks_every_firing_s_cancel_in_the_tree_before_it_ends_any(
    where: str, runs: str, lander: str, monkeypatch: pytest.MonkeyPatch,
):
    """``Idle`` is in flight in the site and ``Park`` in the yard inside it. A cancel of
    the site's firings in flight gives ``Idle`` its turn to stop first, and in that turn
    the test has ``Park`` write and return, and then has the lander land what it can.
    ``Park``'s cancel was asked before ``Idle``'s turn: its firing reads abandoned, its
    put is refused at once, saying its firing was cancelled, and it ends as cancelled,
    whoever lands it, by the cancel alone; nothing it wrote or returned lands."""
    site = Site(where, runs)
    stop = Flights.stop
    turns: list[bool] = []

    async def stop_then(flights: Any) -> None:
        await stop(flights)
        if turns or not any(flight.transition.name == "Idle" for flight in flights):
            return
        turns.append(True)  # Idle's turn to stop
        site.open_the_gate()
        await NetOperations.until_returned(site.yard)  # Park has written and returned
        if lander == "a catch-up of the yard":
            await NetOperations.catch_up(site.yard)
        elif lander == "a catch-up of the site":
            await NetOperations.catch_up(site.net)

    def observer(event: Any, path: Any, _net: Net) -> None:
        site.events.append((path, event))

    async def go() -> None:
        site.loop_events.update(begun=asyncio.Event(), gate=asyncio.Event())
        NetOperations.observe(site.net, observer)
        assert await NetOperations.fire(site.net, "Idle") is not None
        assert await NetOperations.fire(site.yard, "Park") is not None
        await site.until_begun()
        monkeypatch.setattr(Flights, "stop", staticmethod(stop_then))
        await NetOperations.cancel_in_flight(site.net)
        assert turns, "Idle had its turn"

    asyncio.run(go())
    parks = [event for path, event in site.events if path != () and getattr(event, "transition", None) == "Park"]
    [launched] = [event for event in parks if isinstance(event, Launched)]
    [refusal] = site.answers
    assert isinstance(refusal, ReadOnlyError), "refused at once"
    assert str(refusal) == refusal_words(launched.firing, WHY["cancelled"])
    assert site.abandoned == [True], "its firing reads abandoned once its cancel is asked"
    ends = [event for event in parks if isinstance(event, (Landed, Failed))]
    assert [(type(event).__name__, event.kind, event.error) for event in ends] == [("Failed", "cancelled", CANCELLED)]
    assert [event.kind for path, event in site.events if path == () and isinstance(event, Failed)] == ["cancelled"]
    [back] = site.yard.place("Garages").tokens
    assert back.place("Bay").tokens == ["Old car"] and site.yard.place("Done").tokens == []
    assert NetOperations.firings_in_flight(site.yard) == () and NetOperations.firings_in_flight(site.net) == ()
