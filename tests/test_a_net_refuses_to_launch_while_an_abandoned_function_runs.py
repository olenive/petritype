"""While a function the engine abandoned still runs, the net refuses to launch:
the function of a firing that ran out of its real-time limit, or of
a cancelled firing, on a thread that cannot be stopped. Every way of launching is
refused with ``FunctionStillRunningError``, naming the firing: a firing, a step, a
run in either mode, ``run_indefinitely`` and the runtime's ``Fire``. Reading, saving
and putting tokens in are not. The refusal covers the whole tree: the net the
program holds and every net inside it, wherever the abandoned firing's transition
sits. ``FunctionReturned`` is recorded by the next call on the net once the function
has returned, and once the last has returned the net launches again."""

import asyncio
import datetime
import logging
import threading
import time
from typing import Optional

import pytest

from petritype import (
    Arcs,
    Clock,
    Enabling,
    EnablingDegrees,
    ExecutionMode,
    Extend,
    Failed,
    Fire,
    FiringCounts,
    FunctionReturned,
    FunctionStillRunningError,
    HeldByFiringError,
    ManualTime,
    Net,
    NestedNets,
    NetJson,
    NetOperations,
    PathStep,
    PetritypeError,
    Place,
    RunContext,
    Runner,
    SetTokens,
    Templates,
    Timings,
    Transition,
    TransitionFailedError,
    TransitionStatuses,
)
from petritype.core.filters import Filters
from petritype.core.net_components import AbandonedFunctions, HeldTokens
from firing_helpers import fire_and_land, fire_one, run_one

LIMIT = 0.03
NINE = datetime.datetime(2026, 12, 12, 9, tzinfo=datetime.timezone.utc)
PAST_THE_LIMIT = datetime.timedelta(seconds=1)


class Gate:
    """A transition function on a thread that says it has begun, then waits for
    ``open`` before it returns, far past its limit. ``source``, real time moved by
    hand, is what a net built for it counts its limit on: a transition function that
    has not begun when its firing ends never runs, so a test moves it past the limit
    only once the transition function has begun."""

    def __init__(self):
        self.entered = threading.Event()
        self.open = threading.Event()
        self.returned = threading.Event()
        self.source = ManualTime(NINE)

    def function(self, x: int) -> int:
        self.entered.set()
        self.open.wait(5)
        self.returned.set()
        return x

    async def has_begun(self) -> None:
        assert await asyncio.to_thread(self.entered.wait, 5), "the transition function never began"


def gated(gate: Gate, **settings) -> Net:
    """``In -(Work)-> Out``, ``Work`` gated and limited, with ``Free``, a quick
    transition of its own, ``Spare -> Out``."""
    return NetOperations.build([
        Place("In", int, [1]), Place("Spare", int, [2]), Place("Out", int),
        Transition("Work", gate.function, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")],
                   real_time_limit=LIMIT),
        Transition("Free", lambda x: x, inputs=[Arcs.take("x", "Spare")], outputs=[Arcs.output("y", "Out")]),
    ], record_events=True, exposed=True, clock=Clock.real(gate.source), **settings)


async def abandon(net: Net, gate: Gate) -> None:
    """Fire ``Work`` and, once its transition function has begun, move real time
    past its limit: it times out and its function is abandoned."""
    firing = await NetOperations.fire(net, "Work")
    assert firing is not None
    await gate.has_begun()
    gate.source.move_on(PAST_THE_LIMIT)
    [outcome] = await NetOperations.wait(net, [firing])
    assert outcome is not None and outcome.kind == "timed_out"
    assert [(found.transition, found.firing) for found in AbandonedFunctions.of(net)] == [("Work", 1)]


async def told(net: Net, count: Optional[int] = None) -> None:
    """Await the return of the net's abandoned functions, the first ``count`` of them or
    all, then make a call on the net: its next call tells a return, nothing else does."""
    records = AbandonedFunctions.of(net)
    for record in records if count is None else records[:count]:
        await asyncio.wait_for(AbandonedFunctions.returned(record), 5)
    await NetOperations.catch_up(net)


async def until(condition, timeout: float = 5.0) -> None:
    async def wait():
        while not condition():
            await asyncio.sleep(0.002)
    await asyncio.wait_for(wait(), timeout)


LAUNCHES = {
    "execute_net": lambda net: fire_and_land(net),
    "fire_one_transition": lambda net: fire_one(net),
    "a sequential run": lambda net: Runner.run(RunContext(net=net)),
    "a concurrent run": lambda net: Runner.run(RunContext(net=net, mode=ExecutionMode.CONCURRENT)),
    "a step": lambda net: run_one(RunContext(net=net)),
    "run_indefinitely": lambda net: Runner.run_indefinitely(
        RunContext(net=net, mode=ExecutionMode.CONCURRENT, stop=asyncio.Event()),
    ),
}


@pytest.mark.parametrize("way", LAUNCHES)
def test_every_way_of_launching_is_refused_until_the_function_returns(way):
    gate = Gate()
    net = gated(gate)

    async def go():
        await abandon(net, gate)
        with pytest.raises(FunctionStillRunningError) as refused:
            await LAUNCHES[way](net)
        assert refused.value.firings == (("Work", 1),)
        assert "firing 1 of transition 'Work'" in str(refused.value)
        assert isinstance(refused.value, PetritypeError) and isinstance(refused.value, RuntimeError)
        assert net.place("Spare").tokens == [2], "Free, which nothing holds back, did not fire either"
        gate.open.set()
        await told(net)
        assert [event for event in net.drain_events() if isinstance(event, FunctionReturned)] == [
            FunctionReturned(firing=1, transition="Work"),
        ]
        await fire_and_land(net, times=1)
        assert net.place("Out").tokens, "the net launches again once the function has returned"

    asyncio.run(go())


def test_a_fire_command_is_refused(caplog):
    """Refused with ``FunctionStillRunningError``: raised under ``strict``, and
    otherwise logged at warning level, its reason kept, so that a run goes on."""
    gate = Gate()
    net = gated(gate)

    async def go():
        await abandon(net, gate)
        strict = RunContext(net=net, inbox=asyncio.Queue(), strict=True)
        strict.inbox.put_nowait(Fire("Free"))
        with pytest.raises(FunctionStillRunningError):
            Runner.drain_inbox(strict)
        ctx = RunContext(net=net, inbox=asyncio.Queue())
        ctx.inbox.put_nowait(Fire("Free"))
        with caplog.at_level(logging.WARNING, logger="petritype.runtime"):
            assert Runner.drain_inbox(ctx) == 0
        [logged] = [record for record in caplog.records if record.name == "petritype.runtime"]
        assert logged.levelno == logging.WARNING and "firing 'Free' by name is refused" in logged.getMessage()
        assert logged.getMessage().endswith(
            "the function of firing 1 of transition 'Work' has not returned, and neither its net, the nets around it "
            "nor the nets inside them launch anything until it returns: it was abandoned when its firing ran out of time"
        )
        assert FiringCounts.of_transition(net, "Free").launched == 0, "nothing launched"
        gate.open.set()
        await told(net)

    asyncio.run(go())


def test_reading_saving_and_putting_a_token_in_are_not_refused():
    Templates.register("Gated For Saving", lambda: gated(Gate()))
    gate = Gate()
    net = gated(gate, template="Gated For Saving")

    async def go():
        await abandon(net, gate)
        assert net.place("In").tokens == [1]
        saved = NetJson.save(net)
        assert saved["marking"]["In"] == [1]
        NestedNets.put(net, "In", [5])
        ctx = RunContext(net=net, inbox=asyncio.Queue())
        ctx.inbox.put_nowait(Extend("Spare", [6]))
        assert Runner.drain_inbox(ctx) == 1
        assert net.place("In").tokens == [1, 5] and net.place("Spare").tokens == [2, 6]
        gate.open.set()
        await told(net)

    asyncio.run(go())


def test_a_cancelled_firing_whose_function_still_runs_holds_the_net_too():
    gate = Gate()
    net = NetOperations.build([
        Place("In", int, [1]), Place("Out", int),
        Transition("Work", gate.function, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")]),
    ], record_events=True)

    async def go():
        run = asyncio.ensure_future(Runner.run(RunContext(net=net)))
        await gate.has_begun()
        run.cancel()
        with pytest.raises(asyncio.CancelledError):
            await run
        assert [(found.transition, found.firing) for found in AbandonedFunctions.of(net)] == [("Work", 1)]
        with pytest.raises(FunctionStillRunningError):
            await Runner.run(RunContext(net=net))
        gate.open.set()
        await told(net)
        await Runner.run(RunContext(net=net))
        assert net.place("Out").tokens == [1]

    asyncio.run(go())


def test_the_net_launches_again_only_once_the_last_function_has_returned():
    first, second = Gate(), Gate()
    net = NetOperations.build([
        Place("A", int, [1]), Place("B", int, [2]), Place("Out", int),
        Transition("First", first.function, inputs=[Arcs.take("x", "A")], outputs=[Arcs.output("y", "Out")],
                   real_time_limit=LIMIT),
        Transition("Second", second.function, inputs=[Arcs.take("x", "B")], outputs=[Arcs.output("y", "Out")],
                   real_time_limit=LIMIT),
    ], record_events=True, clock=Clock.real(first.source))

    async def go():
        run = asyncio.ensure_future(Runner.run(RunContext(net=net, mode=ExecutionMode.CONCURRENT, threads=2)))
        await first.has_begun()
        await second.has_begun()
        first.source.move_on(PAST_THE_LIMIT)
        with pytest.raises(TransitionFailedError):
            await run
        assert [found.transition for found in AbandonedFunctions.of(net)] == ["First", "Second"]
        first.open.set()
        await told(net, 1)
        assert len(AbandonedFunctions.of(net)) == 1
        with pytest.raises(FunctionStillRunningError) as refused:
            await Runner.run(RunContext(net=net))
        assert refused.value.firings == (("Second", 2),)
        second.open.set()
        await told(net)
        assert [event for event in net.drain_events() if isinstance(event, FunctionReturned)] == [
            FunctionReturned(firing=1, transition="First"), FunctionReturned(firing=2, transition="Second"),
        ]
        await Runner.run(RunContext(net=net))
        assert sorted(net.place("Out").tokens) == [1, 2]

    asyncio.run(go())


class Kiln:
    """``Dry``, ``Fire`` and ``Sort``, each taking a pot of its own, their functions on
    threads saying they have begun and waiting for ``open``: ``Dry``'s firing runs out
    of real time, ``Fire``'s passes its net-time deadline, five minutes, and ``Sort``'s
    is cancelled. The net's clock runs at the rate of ``source``, real time moved by
    hand."""

    WHY = {"Dry": "ran out of time", "Fire": "passed its deadline", "Sort": "was cancelled"}

    def __init__(self) -> None:
        self.source = ManualTime(NINE)
        self.entered = threading.Semaphore(0)
        self.open = threading.Event()
        self.net = NetOperations.build([
            Place("Clay", int, [1]), Place("Pots", int, [2]), Place("Shards", int, [3]), Place("Out", int),
            Transition("Dry", self.function, inputs=[Arcs.take("x", "Clay")], outputs=[Arcs.output("y", "Out")],
                       real_time_limit=LIMIT),
            Transition("Fire", self.function, inputs=[Arcs.take("x", "Pots")], outputs=[Arcs.output("y", "Out")],
                       real_time_limit=600, net_time_deadline=Timings.after(datetime.timedelta(minutes=5))),
            Transition("Sort", self.function, inputs=[Arcs.take("x", "Shards")], outputs=[Arcs.output("y", "Out")],
                       real_time_limit=600),
        ], record_events=True, clock=Clock.simulated(NINE, rate=1, source=self.source))

    def function(self, x: int) -> int:
        self.entered.release()
        assert self.open.wait(5), "the test never opened the kiln"
        return x

    async def abandon(self, transitions: list[str]) -> None:
        """Fire each of ``transitions``, in that order, and once their functions have
        begun end their firings as ``WHY`` says, in the same order: each function is
        abandoned."""
        for name in transitions:
            assert await NetOperations.fire(self.net, name) is not None
        for _ in transitions:
            assert await asyncio.to_thread(self.entered.acquire, True, 5), "a transition function never began"
        for name in transitions:
            if name == "Dry":
                self.source.move_on(PAST_THE_LIMIT)
                await NetOperations.catch_up(self.net)
            elif name == "Fire":
                self.source.move_on(datetime.timedelta(minutes=6))
                await NetOperations.catch_up(self.net)
            else:
                await NetOperations.cancel_in_flight(self.net)
        kinds = {"Dry": "timed_out", "Fire": "deadline_passed", "Sort": "cancelled"}
        assert [(record.transition, record.kind) for record in AbandonedFunctions.of(self.net)] == [
            (name, kinds[name]) for name in transitions
        ]


@pytest.mark.parametrize("transition", Kiln.WHY)
def test_a_refusal_beside_an_abandoned_function_says_why_it_was_abandoned(transition: str):
    kiln = Kiln()

    async def go() -> None:
        await kiln.abandon([transition])
        with pytest.raises(FunctionStillRunningError) as refused:
            await NetOperations.step(kiln.net)
        assert refused.value.firings == ((transition, 1),)
        assert str(refused.value) == (
            f"a step is refused: the function of firing 1 of transition {transition!r} has not returned, and neither "
            f"its net, the nets around it nor the nets inside them launch anything until it returns: it was abandoned "
            f"when its firing {Kiln.WHY[transition]}"
        )
        kiln.open.set()
        await told(kiln.net)

    asyncio.run(go())


def test_a_refusal_beside_several_abandoned_functions_says_why_each_was_abandoned():
    kiln = Kiln()

    async def go() -> None:
        await kiln.abandon(["Dry", "Fire", "Sort"])
        with pytest.raises(FunctionStillRunningError) as refused:
            await NetOperations.step(kiln.net)
        assert refused.value.firings == (("Dry", 1), ("Fire", 2), ("Sort", 3))
        assert str(refused.value) == (
            "a step is refused: these functions have not returned, and neither their nets, the nets around them nor "
            "the nets inside them launch anything until they return: the function of firing 1 of transition 'Dry', "
            "abandoned when its firing ran out of time; the function of firing 2 of transition 'Fire', abandoned "
            "when its firing passed its deadline; the function of firing 3 of transition 'Sort', abandoned when its "
            "firing was cancelled"
        )
        kiln.open.set()
        await told(kiln.net)

    asyncio.run(go())


def test_a_return_told_when_no_loop_was_left_to_tell_it_is_recorded_at_the_next_launch():
    gate = Gate()
    net = gated(gate)
    asyncio.run(abandon(net, gate))  # the loop the function ran under has closed
    gate.open.set()
    [record] = AbandonedFunctions.of(net)
    assert record.returned.wait(5), "the library has its return, a moment after its last line"
    assert len(AbandonedFunctions.of(net)) == 1, "nothing has looked yet"
    asyncio.run(fire_and_land(net, times=1))
    assert AbandonedFunctions.of(net) == ()
    returned = [event for event in net.drain_events() if isinstance(event, FunctionReturned)]
    assert returned == [FunctionReturned(firing=1, transition="Work")]


class TestTheWholeTree:
    """The refusal reaches the net the program holds and every net inside it,
    wherever the abandoned firing's transition sits."""

    @staticmethod
    def tree(gate: Gate) -> tuple[Net, Net, Net]:
        """An outer net whose ``Shelf`` holds two nets: ``gated``, and a sibling with a
        quick transition. The outer net has a quick transition of its own."""
        inner = gated(gate)
        sibling = NetOperations.build([
            Place("In", int, [3]), Place("Out", int),
            Transition("Quick", lambda x: x, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")]),
        ])
        outer = NetOperations.build([
            Place("Shelf", Net, [inner, sibling], nested=True, stepping="passive"),
            Place("Jobs", int, [4]), Place("Done", int),
            Transition("Own", lambda x: x, inputs=[Arcs.take("x", "Jobs")], outputs=[Arcs.output("y", "Done")]),
        ], record_events=True, clock=Clock.real(gate.source))
        return outer, inner, sibling

    def test_an_inner_nets_abandoned_function_holds_the_outer_net_and_its_sibling(self):
        gate = Gate()
        outer, inner, sibling = self.tree(gate)

        async def go():
            await abandon(inner, gate)
            for net in (outer, sibling, inner):
                with pytest.raises(FunctionStillRunningError):
                    await fire_and_land(net)
            assert outer.place("Jobs").tokens == [4] and sibling.place("In").tokens == [3]
            gate.open.set()
            await told(inner)
            await fire_and_land(outer)
            await fire_and_land(sibling)
            assert outer.place("Done").tokens == [4] and sibling.place("Out").tokens == [3]

        asyncio.run(go())

    def test_a_refusal_says_where_the_function_is_from_the_net_asked(self):
        """From the outer net, the way down to the net the function was in; from that
        net, nothing; from its sibling, which the way down from it does not reach, that
        it is outside it. ``paths`` gives the same, index for index with ``firings``."""
        gate = Gate()
        outer, inner, sibling = self.tree(gate)
        why = (
            "has not returned, and neither its net, the nets around it nor the nets inside them launch anything "
            "until it returns: it was abandoned when its firing ran out of time"
        )

        async def go():
            await abandon(inner, gate)
            seen = {}
            for name, net in (("outer", outer), ("inner", inner), ("sibling", sibling)):
                with pytest.raises(FunctionStillRunningError) as refused:
                    await NetOperations.step(net)
                seen[name] = (refused.value.firings, refused.value.paths, str(refused.value))
            gate.open.set()
            await told(inner)
            return seen

        seen = asyncio.run(go())
        assert seen["outer"] == (
            (("Work", 1),), (((PathStep("Shelf", 1, ""),)),),
            f"a step is refused: the function of firing 1 of transition 'Work' (in the net of token 1 of place "
            f"'Shelf') {why}",
        )
        assert seen["inner"] == (
            (("Work", 1),), ((),), f"a step is refused: the function of firing 1 of transition 'Work' {why}",
        )
        assert seen["sibling"] == (
            (("Work", 1),), (None,),
            f"a step is refused: the function of firing 1 of transition 'Work' (outside this net and the nets "
            f"inside it) {why}",
        )

    def test_a_refusal_naming_several_functions_says_where_each_is(self):
        """The outer net's own ``Work`` and the inner net's: the outer's with no way, the
        inner's with its way down."""
        gate, own = Gate(), Gate()
        inner = gated(gate)
        outer = NetOperations.build([
            Place("Shelf", Net, [inner], nested=True, stepping="passive"),
            Place("Jobs", int, [4]), Place("Done", int),
            Transition("Own", own.function, inputs=[Arcs.take("x", "Jobs")], outputs=[Arcs.output("y", "Done")],
                       real_time_limit=LIMIT),
        ], clock=Clock.real(gate.source))

        async def go():
            firings = [await NetOperations.fire(outer, "Own"), await NetOperations.fire(inner, "Work")]
            assert None not in firings
            await own.has_begun()
            await gate.has_begun()
            gate.source.move_on(PAST_THE_LIMIT)
            await NetOperations.catch_up(outer)
            assert [firing.outcome.kind for firing in firings if firing and firing.outcome] == ["timed_out"] * 2
            with pytest.raises(FunctionStillRunningError) as refused:
                await NetOperations.step(outer)
            gate.open.set()
            own.open.set()
            await told(inner)
            await told(outer)
            return refused.value

        refused = asyncio.run(go())
        assert refused.firings == (("Own", 1), ("Work", 1))
        assert refused.paths == ((), (PathStep("Shelf", 1, ""),))
        assert str(refused).endswith(
            "launch anything until they return: the function of firing 1 of transition 'Own', abandoned when its "
            "firing ran out of time; the function of firing 1 of transition 'Work' (in the net of token 1 of place "
            "'Shelf'), abandoned when its firing ran out of time"
        )

    def test_an_outer_nets_abandoned_function_holds_every_net_inside_it(self):
        gate = Gate()
        inner = NetOperations.build([
            Place("In", int, [3]), Place("Out", int),
            Transition("Quick", lambda x: x, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")]),
        ])
        outer = NetOperations.build([
            Place("Shelf", Net, [inner], nested=True, stepping="passive"),
            Place("In", int, [1]), Place("Out", int),
            Transition("Work", gate.function, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")],
                       real_time_limit=LIMIT),
        ], clock=Clock.real(gate.source))

        async def go():
            firing = await NetOperations.fire(outer, "Work")
            assert firing is not None
            await gate.has_begun()
            gate.source.move_on(PAST_THE_LIMIT)
            [outcome] = await NetOperations.wait(outer, [firing])
            assert outcome is not None and outcome.kind == "timed_out"
            with pytest.raises(FunctionStillRunningError) as refused:
                await fire_and_land(inner)
            assert refused.value.firings == (("Work", 1),)
            gate.open.set()
            await told(outer)
            await fire_and_land(inner)
            assert inner.place("Out").tokens == [3]

        asyncio.run(go())


def standing(net: Net, name: str) -> Enabling:
    return TransitionStatuses.of(net, name).enabling


WAITING = Enabling(enabled=True, waiting_for_free_token=True)
ONE = Enabling(enabled=True, enabling_degree=1)

DRIVERS = {
    "a fire": lambda net: fire_and_land(net, times=1),
    "a concurrent run": lambda net: Runner.run(RunContext(net=net, mode=ExecutionMode.CONCURRENT), stop_after_n_firings=1),
}


# The ways a firing is cancelled while its transition function runs on a thread: a run that
# is cancelled cancels the firings in flight on its net. A firing ``fire`` launched is the
# net's, and a cancelled wait for it leaves it in flight.
CANCELLED = {
    "a sequential run": lambda net: Runner.run(RunContext(net=net)),
    "a concurrent run, which lets it go": lambda net: Runner.run(RunContext(net=net, mode=ExecutionMode.CONCURRENT)),
}


class TestEveryTokenItWasHandedStaysInUse:
    """A firing that ran out of time, or was cancelled, keeps every token it was
    handed in use until its abandoned function returns, the token it took and put
    back as well as the token it read: each is in its place, but counts towards no
    enabling degree, a taker passes over it, and its removal is refused, naming the
    function."""

    @staticmethod
    def board(gate: Gate, limit: float = LIMIT, started: threading.Event | None = None) -> Net:
        """``Work``, first declared, reads the note on ``Board`` and takes from
        ``In``, gated and limited; ``Wipe`` takes the note. ``started`` is set as the
        transition function starts."""

        def work(note: str, x: int) -> int:
            if started is not None:
                started.set()
            return gate.function(x)

        return NetOperations.build([
            Place("Board", str, ["note"]), Place("In", int, [1]), Place("Out", int), Place("Bin", str),
            Transition("Work", work, real_time_limit=limit,
                       inputs=[Arcs.read("note", "Board"), Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")]),
            Transition("Wipe", lambda note: note, inputs=[Arcs.take("note", "Board")],
                       outputs=[Arcs.output("gone", "Bin")]),
        ], record_events=True, exposed=True, clock=Clock.real(gate.source))

    @pytest.mark.parametrize("way", CANCELLED)
    def test_a_cancelled_firing_keeps_them_until_the_function_returns(self, way):
        gate, started = Gate(), threading.Event()
        net = self.board(gate, limit=60.0, started=started)

        async def go():
            launched = asyncio.ensure_future(CANCELLED[way](net))
            await until(started.is_set)
            launched.cancel()
            with pytest.raises(asyncio.CancelledError):
                await launched
            assert [(found.transition, found.firing) for found in AbandonedFunctions.of(net)] == [("Work", 1)]
            assert [event.kind for event in net.drain_events() if isinstance(event, Failed)] == ["cancelled"]
            assert net.place("Board").tokens == ["note"] and net.place("In").tokens == [1], "both in their places"
            assert standing(net, "Work") == WAITING, "the token it took and put back is in use"
            assert standing(net, "Wipe") == WAITING, "the token it read is in use"
            for place in ("In", "Board"):
                with pytest.raises(HeldByFiringError) as refused:
                    NestedNets.take(net, place)
                assert (
                    "the function of firing 1 of transition 'Work', abandoned when its firing was cancelled, was handed a "
                    "token there, until it returns"
                ) in str(refused.value)
                assert "a firing that ran out of time, passed its deadline or was cancelled keeps every token" in str(refused.value)
            with pytest.raises(FunctionStillRunningError):
                await fire_and_land(net)
            gate.open.set()
            await told(net)
            assert standing(net, "Work") == ONE and standing(net, "Wipe") == ONE
            assert NestedNets.take(net, "Board") == ["note"]

        asyncio.run(go())

    @pytest.mark.parametrize("driver", DRIVERS)
    def test_until_the_function_returns(self, driver):
        gate = Gate()
        net = self.board(gate)

        async def go():
            assert standing(net, "Work") == ONE and standing(net, "Wipe") == ONE
            driving = asyncio.ensure_future(DRIVERS[driver](net))
            await gate.has_begun()
            gate.source.move_on(PAST_THE_LIMIT)
            with pytest.raises(TransitionFailedError):
                await driving
            assert [(found.transition, found.firing) for found in AbandonedFunctions.of(net)] == [("Work", 1)]
            assert net.place("Board").tokens == ["note"] and net.place("In").tokens == [1], "both in their places"
            assert standing(net, "Work") == WAITING, "the token it took and put back is in use"
            assert standing(net, "Wipe") == WAITING, "the token it read is in use"
            for place in ("In", "Board"):
                with pytest.raises(HeldByFiringError) as refused:
                    NestedNets.take(net, place)
                assert (
                    "the function of firing 1 of transition 'Work', abandoned when its firing ran out of time, was handed a "
                    "token there, until it returns"
                ) in str(refused.value)
            ctx = RunContext(net=net, inbox=asyncio.Queue(), strict=True)
            ctx.inbox.put_nowait(SetTokens("In", []))
            with pytest.raises(HeldByFiringError):
                Runner.drain_inbox(ctx)
            assert net.place("In").tokens == [1]
            gate.open.set()
            await told(net)
            assert standing(net, "Work") == ONE and standing(net, "Wipe") == ONE
            assert NestedNets.take(net, "Board") == ["note"]

        asyncio.run(go())

    def test_a_reset_arc_whose_filter_is_over_all_waits_for_it_saying_why(self):
        """``Sweep`` resets ``Board`` with a filter over all that returns every note but
        the first: it is handed no token in use, so it waits for the note the
        function keeps, and why it is held back is why such an arc waits, until the
        function returns."""

        def not_the_note(notes: list[str]) -> list[str]:
            return [note for note in notes if note != "note"]

        def sweep(notes: list[str]) -> int:
            return len(notes)

        gate = Gate()

        def work(note: str, x: int) -> int:
            return gate.function(x)

        net = NetOperations.build([
            Place("Board", str, ["note", "other"]), Place("In", int, [1]), Place("Out", int),
            Transition("Work", work, real_time_limit=LIMIT,
                       inputs=[Arcs.read("note", "Board"), Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")]),
            Transition("Sweep", sweep, outputs=[Arcs.output("n", "Out")], inputs=[
                Arcs.take("notes", "Board", list_of="all", filter=Filters.over_all(not_the_note)),
            ]),
        ], clock=Clock.real(gate.source))

        async def go():
            await abandon(net, gate)
            sweeping = net.transition_named("Sweep")
            assert sweeping is not None
            binding, launchable = EnablingDegrees.oldest(net, sweeping)
            assert binding is not None and not launchable
            found = HeldTokens.in_use(net, sweeping, binding)
            assert found is not None and (found.holder, found.firing, found.carrier) == ("Work", 1, False)
            assert found.who == (
                "the function of firing 1 of transition 'Work', abandoned when its firing ran out of time, was handed a "
                "token its filter would be handed, until it returns"
            )
            assert found.why == (
                "its filter is handed every token the other arcs leave, none in use, so it waits while one is. Fire "
                "it again once the function has returned."
            )
            gate.open.set()
            await told(net)

        asyncio.run(go())

    def test_a_firing_whose_function_ended_past_its_limit_leaves_its_token_free(self):
        """An inline transition function is checked when it returns: no function runs
        on, so nothing holds the token it took."""

        def late(x: int) -> int:
            time.sleep(LIMIT * 2)
            return x

        net = NetOperations.build([
            Place("In", int, [1]), Place("Out", int),
            Transition("Late", late, inline=True, real_time_limit=LIMIT,
                       inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")]),
        ])
        with pytest.raises(TransitionFailedError):
            asyncio.run(fire_and_land(net, times=1))
        assert AbandonedFunctions.of(net) == () and net.place("In").tokens == [1]
        assert standing(net, "Late") == ONE
