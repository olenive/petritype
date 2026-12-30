"""A step, a fire or a launch that fails lands, before its error goes on, what it
launched in the call whose function has returned: an inline firing, and a firing
whose function on a thread has returned, a try due that the call launched among
them. It waits for no function still running and launches nothing more, as a run's
round does that meets a failure (``rules/firing.md`` 2). A firing the call launched
that fails, what an observer raises as one lands, and a key that fails as the landing
changes a net a token carries, are noted on the error that goes on.

``Ship`` takes a parcel from ``Parcels`` (1, then 2) and puts it in ``Shipped``, two
firings at once; the function a test fails raises for parcel 2, after the first
firing has launched. Each function records its calls in order. No test waits by
time: a function on a thread either runs on the caller's thread as it is handed its
thread (``on_the_caller_s_thread``), so it has returned before the call goes on, or
waits at a gate (``HeldStarts``)."""

import asyncio
import datetime
from typing import Any, Optional

import pytest

from firing_helpers import HeldStarts
from petritype import (
    Arcs, BindingFunctions, Candidates, Clock, Counts, ExecutionMode, Failed, Filters, FiringCounts, Guards, Key, Landed, Launched,
    ManualTime, NestedNets, Net, NetOperations, NotReservedError, Place, Priorities, RunContext, Runner, Selectors, SubnetPlace,
    ThreadLimits, Timings, Transition, TransitionFailedError, TryLaunched,
)
from tests.scrapyard import Scrapyard

FAILS = ("guard", "filter", "binding function", "priority", "selector")


class Fails(Exception):
    """A designer's function failed."""


def shipping(failing: Optional[str], asked: list[str], *, inline: bool = True, parcels: tuple[int, ...] = (1, 2),
             at_parcel: int = 2, breaks: tuple[int, ...] = (), waits: bool = False, **more: Any) -> Net:
    """``Parcels -(Ship)-> Shipped``, ``Ship`` as many at once as there are parcels, two
    or more, with the function ``failing`` names, which raises for the parcel
    ``at_parcel``; its transition function breaks the parcels in ``breaks``; with
    ``waits`` its firings wait for their launch; its events kept. The selector raises once ``Ship`` is offered alone: ``Pallet``, which takes two
    parcels at once, is offered beside it until one is shipped, so that the selector is
    asked again after that launch."""

    def fails(kind: str, parcel: int) -> None:
        if failing == kind and parcel == at_parcel:
            raise Fails(f"the {kind} fails for parcel {parcel}")

    def guard(parcel: int) -> bool:
        asked.append(f"guard({parcel})")
        fails("guard", parcel)
        return True

    def accepts(parcel: int) -> bool:
        asked.append(f"filter({parcel})")
        fails("filter", parcel)
        return True

    def urgency(parcel: int) -> float:
        asked.append(f"priority({parcel})")
        fails("priority", parcel)
        return 1.0

    def pick(parcel: Candidates[int]) -> dict[str, list[int]]:
        asked.append(f"pick({list(parcel)})")
        fails("binding function", parcel[0])
        return {"parcel": [parcel[0]]}

    def choose(transitions: list[str]) -> str:
        asked.append(f"choose({transitions})")
        fails("selector", at_parcel if len(transitions) == 1 else 1)
        return transitions[0]

    def ship(parcel: int) -> int:
        asked.append(f"ship({parcel})")
        if parcel in breaks:
            raise ValueError(f"parcel {parcel} broke")
        return parcel

    def stack(pair: list[int]) -> None:
        asked.append(f"stack({pair})")

    declared: dict[str, Any] = {
        "guard": {"guard": Guards.function(guard)},
        "priority": {"priority": Priorities.function(urgency)},
        "binding function": {"binding_function": BindingFunctions.function(pick)},
    }.get(failing or "", {})
    return NetOperations.build([
        Place("Parcels", int, list(parcels)), Place("Shipped", int),
        Transition("Ship", ship, inline=inline, auto_concurrency=max(len(parcels), 2), waits_for_launch=waits,
                   inputs=[Arcs.take("parcel", "Parcels",
                                     filter=Filters.function(accepts) if failing == "filter" else None)],
                   outputs=[Arcs.output("shipped", "Shipped")], **declared),
        *([Transition("Pallet", stack, inline=inline, inputs=[Arcs.take("pair", "Parcels", list_of=2)])]
          if failing == "selector" else []),
        *more.pop("others", ()),
    ], transition_selector=Selectors.function(choose) if failing == "selector" else None, record_events=True,
        exposed=True, **more)


ASKED = {
    "guard": ["guard(1)", "ship(1)", "guard(2)"],
    "filter": ["filter(1)", "ship(1)", "filter(2)"],
    "binding function": ["pick([1, 2])", "ship(1)", "pick([2])"],
    "priority": ["priority(1)", "ship(1)", "priority(2)"],
    "selector": ["choose(['Ship', 'Pallet'])", "ship(1)", "choose(['Ship'])"],
}


def kinds(net: Net) -> list[str]:
    return [type(event).__name__ for event in net.drain_events()]


@pytest.fixture
def on_the_caller_s_thread(monkeypatch: pytest.MonkeyPatch) -> None:
    """A transition function on a thread runs to its return on the caller's thread as
    it is handed its thread, the thread let go: it has returned before the call that
    launched it goes on."""
    hand = ThreadLimits.hand

    def at_once(thread: Any, run: Any) -> None:
        hand(thread, lambda: None)
        run()

    monkeypatch.setattr(ThreadLimits, "hand", staticmethod(at_once))


class TestAStep:
    @pytest.mark.counts_calls
    @pytest.mark.parametrize("failing", FAILS)
    def test_lands_its_inline_firing_then_raises_the_error(self, failing: str):
        asked: list[str] = []
        net = shipping(failing, asked)
        with pytest.raises(Fails, match=f"the {failing} fails for parcel 2"):
            asyncio.run(NetOperations.step(net))
        assert asked == ASKED[failing], "nothing more is asked or launched after the failure"
        assert (list(net.place("Parcels").tokens), list(net.place("Shipped").tokens)) == ([2], [1])
        assert kinds(net) == ["Launched", "Landed"]

    @pytest.mark.counts_calls
    def test_lands_a_firing_whose_function_on_a_thread_has_returned(self, on_the_caller_s_thread: None):
        asked: list[str] = []
        net = shipping("guard", asked, inline=False)
        with pytest.raises(Fails):
            asyncio.run(NetOperations.step(net))
        assert asked == ASKED["guard"]
        assert list(net.place("Shipped").tokens) == [1] and kinds(net) == ["Launched", "Landed"]

    def test_waits_for_no_function_still_running(self, monkeypatch: pytest.MonkeyPatch):
        gate = HeldStarts(monkeypatch)
        asked: list[str] = []
        net = shipping("guard", asked, inline=False)

        async def go() -> None:
            with pytest.raises(Fails):
                await NetOperations.step(net)
            assert list(net.place("Shipped").tokens) == [] and kinds(net) == ["Launched"], "still in flight"
            await gate.at_the_gate()
            await gate.let_through(1)
            await NetOperations.catch_up(net)

        asyncio.run(go())
        assert list(net.place("Shipped").tokens) == [1], "the next call lands it"

    @pytest.mark.counts_calls
    def test_where_an_observer_raises_as_it_lands_the_step_s_error_goes_on_the_observer_s_noted(self):
        asked: list[str] = []
        net = shipping("guard", asked)

        def at_the_landing(event: Any, _path: Any, _net: Any) -> None:
            if isinstance(event, Landed):
                raise KeyError("seen Landed")

        NetOperations.observe(net, at_the_landing, stop_on_failure=True)
        with pytest.raises(Fails) as raised:
            asyncio.run(NetOperations.step(net))
        assert raised.value.__notes__ == ["petritype: an observer raised too: KeyError: 'seen Landed'"]
        assert list(net.place("Shipped").tokens) == [1], "the landing is whole"

    @pytest.mark.counts_calls
    def test_a_key_its_landing_fails_is_noted_on_the_step_s_error(self):
        """The step's net is carried by a token in ``Depots``, whose key counts the
        parcels shipped and fails once one is: only the landing changes that."""
        asked: list[str] = []
        depot = shipping("guard", asked)

        def shipped(net: Net) -> int:
            found = len(net.place("Shipped").tokens)
            if found:
                raise RuntimeError("a depot that shipped is not counted")
            return found

        depots = NetOperations.build([
            Place("Depots", Net, [depot], nested=True, stepping="passive", keys={"shipped": Key(shipped, kind=int)}),
        ], exposed=True)
        with pytest.raises(Fails) as raised:
            asyncio.run(NetOperations.step(depot))
        assert list(depot.place("Shipped").tokens) == [1] and depots.place("Depots").tokens == [depot]
        assert raised.value.__notes__ == [
            "petritype: the keys of a token whose net changed could not be worked out again either: KeyFailedError: "
            "key 'shipped' of token 1 in 'Depots' cannot be read: its function raised RuntimeError: a depot that "
            "shipped is not counted",
        ]


def broke(name: str, consumed: str, cause: str, where: str = "") -> str:
    """The note of a firing the call launched that failed."""
    return (
        f"petritype: {name!r}{where}, which the call launched, failed too: Firing of transition {name!r} failed; the tokens "
        f"it took are back in their places. Consumed arguments: ['{consumed}']. ({cause})"
    )


class TestAFiringThatFailsAsItLands:
    """A firing the call launched that fails is noted on the call's error, whose caller
    gets no handle: its cause traces back from there (``rules/firing.md`` 2)."""

    @pytest.mark.counts_calls
    @pytest.mark.parametrize("inline", [True, False], ids=["inline", "on a thread"])
    def test_is_noted_on_the_error_of_the_step(self, inline: bool, on_the_caller_s_thread: None):
        asked: list[str] = []
        net = shipping("guard", asked, inline=inline, breaks=(1,))
        with pytest.raises(Fails, match="the guard fails for parcel 2") as raised:
            asyncio.run(NetOperations.step(net))
        assert raised.value.__notes__ == [broke("Ship", "parcel", "ValueError: parcel 1 broke")]
        assert asked == ASKED["guard"], "nothing more asked"
        assert list(net.place("Parcels").tokens) == [1, 2] and kinds(net) == ["Launched", "Failed"]

    @pytest.mark.counts_calls
    def test_and_each_of_several_is_in_launch_order_the_one_that_landed_not_told(self):
        asked: list[str] = []
        net = shipping("guard", asked, parcels=(1, 2, 3, 4), at_parcel=4, breaks=(1, 3))
        with pytest.raises(Fails, match="the guard fails for parcel 4") as raised:
            asyncio.run(NetOperations.step(net))
        assert raised.value.__notes__ == [
            broke("Ship", "parcel", "ValueError: parcel 1 broke"), broke("Ship", "parcel", "ValueError: parcel 3 broke"),
        ]
        assert list(net.place("Parcels").tokens) == [1, 3, 4] and list(net.place("Shipped").tokens) == [2]

    @pytest.mark.counts_calls
    def test_comes_before_what_an_observer_raised_as_it_was_told(self):
        net = shipping("guard", [], breaks=(1,))

        def at_the_failure(event: Any, _path: Any, _net: Any) -> None:
            if isinstance(event, Failed):
                raise KeyError("seen Failed")

        NetOperations.observe(net, at_the_failure, stop_on_failure=True)
        with pytest.raises(Fails) as raised:
            asyncio.run(NetOperations.step(net))
        assert raised.value.__notes__ == [
            broke("Ship", "parcel", "ValueError: parcel 1 broke"),
            "petritype: an observer raised too: KeyError: 'seen Failed'",
        ]

    def test_before_the_call_met_its_error_is_noted_too(self):
        """An observer raises as the launch is told, and the firing, inline, fails: the
        observer's error leaves the call once the firing has ended, and the caller gets
        no handle to read its outcome from."""
        net = shipping(None, [], breaks=(1,))

        def at_the_launch(event: Any, _path: Any, _net: Any) -> None:
            if isinstance(event, Launched):
                raise KeyError("seen Launched")

        NetOperations.observe(net, at_the_launch, stop_on_failure=True)
        with pytest.raises(KeyError, match="seen Launched") as raised:
            asyncio.run(NetOperations.fire(net, "Ship"))
        assert raised.value.__notes__ == [broke("Ship", "parcel", "ValueError: parcel 1 broke")]


    @pytest.mark.parametrize("inline", [True, False], ids=["inline", "on a thread"])
    def test_in_a_net_inside_that_the_deep_step_entered_is_noted_too(self, inline: bool, on_the_caller_s_thread: None):
        """The unnamed fire, asked to wait, launches ``Ship`` in the subnet ``Bay`` and lands
        it, failed, and an observer raises as that is told."""
        bay = shipping(None, [], inline=inline, parcels=(1,), breaks=(1,))
        net = NetOperations.build([SubnetPlace("Bay", bay)], exposed=True)

        def at_the_failure(event: Any, _path: Any, _net: Any) -> None:
            if isinstance(event, Failed):
                raise KeyError("seen Failed")

        NetOperations.observe(net, at_the_failure, inside=True, stop_on_failure=True)
        with pytest.raises(KeyError, match="seen Failed") as raised:
            asyncio.run(NetOperations.fire(net, wait=True))
        assert raised.value.__notes__ == [
            broke("Ship", "parcel", "ValueError: parcel 1 broke", where=" (in the net of the subnet place 'Bay')"),
        ]


@pytest.mark.parametrize("mode", list(ExecutionMode))
def test_a_run_that_fails_tells_each_other_firing_that_failed_while_it_went(
    mode: ExecutionMode, monkeypatch: pytest.MonkeyPatch,
):
    """Four firings have failed as the run begins, two of the net and two of its subnet
    ``Harbour``. The run ends with the first, and each other is noted on its error."""
    async def main() -> None:
        gate = HeldStarts(monkeypatch)
        harbour = shipping(None, [], inline=False, parcels=(3, 4), breaks=(3, 4))
        net = shipping(None, [], inline=False, breaks=(1, 2), others=[SubnetPlace("Harbour", harbour)])
        assert len(await NetOperations.step(net)) == 2 and len(await NetOperations.step(harbour)) == 2
        await gate.let_through(4)
        with pytest.raises(TransitionFailedError) as raised:
            await Runner.run(RunContext(net=net, mode=mode))
        assert str(raised.value.__cause__) == "parcel 1 broke"
        notes = raised.value.__notes__
        harbour_s = "petritype: 'Ship' (in the net of the subnet place 'Harbour'), in flight as the run ended, failed as it landed: "
        beginnings = ["petritype: 'Ship', in flight as the run ended, failed as it landed: ", harbour_s, harbour_s]
        assert [note.startswith(beginning) for note, beginning in zip(notes, beginnings, strict=True)] == [True] * 3, notes
        assert [note[note.index("(ValueError"):] for note in notes] == [
            f"(ValueError: parcel {parcel} broke)" for parcel in (2, 3, 4)
        ]

    asyncio.run(main())


def charging(declines: int = 1, *, inline: bool = False, after: int = 0) -> list[Any]:
    """``Orders -(Charge)-> Paid``, ``Charge`` on a thread, or ``inline``, one order; its
    first try is declined, and its next, the last, is due ``after`` seconds, at once
    unless given, declined too where ``declines`` is 2."""
    calls: list[int] = []

    def charge(order: int) -> int:
        calls.append(order)
        if len(calls) <= declines:
            raise Fails(f"declined at try {len(calls)}")
        return order

    return [
        Place("Orders", int, [7]), Place("Paid", int),
        Transition("Charge", charge, inputs=[Arcs.take("order", "Orders")], outputs=[Arcs.output("paid", "Paid")],
                   tries=2, wait_between_tries=Timings.after(datetime.timedelta(seconds=after)), inline=inline),
    ]


def seen_at_a_later_try(event: Any, _path: Any, _net: Any) -> None:
    """An observer that raises as a later try's launch is told."""
    if isinstance(event, TryLaunched):
        raise KeyError("seen TryLaunched")


class TestADueTryTheCallLaunched:
    """A call launches the tries due before anything new: a try on a thread whose
    function has returned when the call fails lands first. ``Charge``'s first try,
    launched by a fire before, has failed; the call lands that, launches its next try,
    which returns, and then fails: ``Ship``'s guard for the step and the fires, and
    for the launch a firing that is not reserved."""

    @pytest.mark.counts_calls
    @pytest.mark.parametrize("call", ["step", "fire", "named fire", "launch"])
    def test_lands_before_the_error_goes_on(self, call: str, on_the_caller_s_thread: None):
        asked: list[str] = []
        net = shipping("guard", asked, parcels=(2,), others=charging())

        async def go() -> BaseException:
            first = await NetOperations.fire(net, "Charge")
            assert first is not None and first.outcome is None, "its first try has failed, and is not landed"
            act = {
                "step": lambda: NetOperations.step(net),
                "fire": lambda: NetOperations.fire(net),
                "named fire": lambda: NetOperations.fire(net, "Ship"),
                "launch": lambda: NetOperations.launch(net, firing=99),
            }[call]
            with pytest.raises((Fails, NotReservedError)) as raised:
                await act()
            return raised.value

        raised = asyncio.run(go())
        assert isinstance(raised, NotReservedError if call == "launch" else Fails)
        assert list(net.place("Paid").tokens) == [7], "the try the call launched landed"
        assert [kind for kind in kinds(net) if kind in ("TryFailed", "TryLaunched", "Landed")] == [
            "TryFailed", "TryLaunched", "Landed",
        ]

    @pytest.mark.counts_calls
    @pytest.mark.parametrize("call", ["step", "fire", "named fire", "launch"])
    def test_that_fails_is_noted_on_the_error(self, call: str, on_the_caller_s_thread: None):
        net = shipping("guard", [], parcels=(2,), others=charging(declines=2))
        act = {
            "step": lambda: NetOperations.step(net),
            "fire": lambda: NetOperations.fire(net),
            "named fire": lambda: NetOperations.fire(net, "Ship"),
            "launch": lambda: NetOperations.launch(net, firing=99),
        }[call]

        async def go() -> BaseException:
            await NetOperations.fire(net, "Charge")
            with pytest.raises((Fails, NotReservedError)) as raised:
                await act()
            return raised.value

        assert asyncio.run(go()).__notes__ == [broke("Charge", "order", "Fails: declined at try 2")]
        assert list(net.place("Orders").tokens) == [7], "the last try the call launched failed, and landed"

    @pytest.mark.counts_calls
    @pytest.mark.parametrize("declines", [1, 2], ids=["lands", "fails"])
    @pytest.mark.parametrize("call", ["step", "fire", "named fire", "launch"])
    def test_that_is_inline_and_fails_is_noted_on_the_error_too(self, call: str, declines: int):
        """An inline later try has ended as it launches: nothing told the caller of its
        failure. One that lands is not told."""
        nine = datetime.datetime(2026, 12, 22, 9, tzinfo=datetime.timezone.utc)
        source = ManualTime(nine)
        net = shipping("guard", [], parcels=(2,), others=charging(declines, inline=True, after=5),
                       clock=Clock.simulated(nine, rate=1, source=source))
        act = {
            "step": lambda: NetOperations.step(net),
            "fire": lambda: NetOperations.fire(net),
            "named fire": lambda: NetOperations.fire(net, "Ship"),
            "launch": lambda: NetOperations.launch(net, firing=99),
        }[call]

        async def go() -> BaseException:
            first = await NetOperations.fire(net, "Charge")
            assert first is not None and first.between_tries
            source.move_on(datetime.timedelta(seconds=5))
            with pytest.raises((Fails, NotReservedError)) as raised:
                await act()
            assert first.outcome is not None and first.try_number == 2
            return raised.value

        assert getattr(asyncio.run(go()), "__notes__", []) == (
            [broke("Charge", "order", "Fails: declined at try 2")] if declines == 2 else []
        )

    @pytest.mark.parametrize("call", ["step", "fire", "named fire"])
    def test_of_a_firing_the_call_launched_itself_is_noted_once(self, call: str):
        """Its first try and its last both fail within the call, and an observer raises
        as the last is told launched."""
        net = NetOperations.build(charging(2, inline=True), exposed=True)
        NetOperations.observe(net, seen_at_a_later_try, stop_on_failure=True)
        act = {
            "step": lambda: NetOperations.step(net),
            "fire": lambda: NetOperations.fire(net),
            "named fire": lambda: NetOperations.fire(net, "Charge"),
        }[call]
        with pytest.raises(KeyError, match="seen TryLaunched") as raised:
            asyncio.run(act())
        assert raised.value.__notes__ == [broke("Charge", "order", "Fails: declined at try 2")]

    def test_of_a_firing_the_deep_step_launched_in_a_net_inside_is_noted(self):
        """``Charge`` is in ``Till``, whose turn comes first: its firing fails as the
        unnamed fire of the net around ends, an observer raising as it is told."""
        till = NetOperations.build(charging(2, inline=True), exposed=True)
        net = NetOperations.build([SubnetPlace("Till", till)], exposed=True)
        NetOperations.observe(net, seen_at_a_later_try, inside=True, stop_on_failure=True)
        with pytest.raises(KeyError, match="seen TryLaunched") as raised:
            asyncio.run(NetOperations.fire(net))
        assert raised.value.__notes__ == [
            broke("Charge", "order", "Fails: declined at try 2", where=" (in the net of the subnet place 'Till')"),
        ]

    @pytest.mark.counts_calls
    def test_lands_a_try_in_a_net_inside_that_the_deep_step_entered(self, on_the_caller_s_thread: None):
        """``Charge`` is in ``Till``, a subnet whose turn comes first; the unnamed fire
        of the net around launches its try, enters it, finds nothing to fire there, and
        meets the failure of ``Ship``'s guard in its own net."""
        asked: list[str] = []
        till = NetOperations.build(charging(), exposed=True, record_events=True)
        net = shipping("guard", asked, parcels=(2,), others=[SubnetPlace("Till", till)])

        async def go() -> None:
            first = await NetOperations.fire(till, "Charge")
            assert first is not None and first.outcome is None
            with pytest.raises(Fails):
                await NetOperations.fire(net)

        asyncio.run(go())
        assert list(till.place("Paid").tokens) == [7], "the try the call launched landed"
        assert asked == ["guard(2)"]


class TestACallThatLaunchesOnlyWhatIsDue:
    """A catch-up, a wait and a cancel launch the tries due: one of them that fails tells
    beside its error each firing whose later try it launched and that failed, as the
    calls that launch something new do. ``Charge``'s last try, inline, is declined; the
    call then fails as an observer raises, or, for the cancel, refused."""

    @staticmethod
    def due(declines: int, seen: bool) -> tuple[Net, ManualTime]:
        nine = datetime.datetime(2026, 12, 22, 9, tzinfo=datetime.timezone.utc)
        source = ManualTime(nine)
        net = NetOperations.build(charging(declines, inline=True, after=5), exposed=True,
                                  clock=Clock.simulated(nine, rate=1, source=source))
        if seen:
            NetOperations.observe(net, seen_at_a_later_try, stop_on_failure=True)
        return net, source

    @pytest.mark.parametrize("declines", [1, 2], ids=["lands", "fails"])
    @pytest.mark.parametrize("call", ["catch-up", "wait", "refused cancel", "cancel"])
    def test_that_fails_notes_the_firing_it_tried_that_failed(self, call: str, declines: int):
        net, source = self.due(declines, seen=call != "refused cancel")

        async def go() -> BaseException:
            charged = await NetOperations.fire(net, "Charge")
            assert charged is not None and charged.between_tries
            source.move_on(datetime.timedelta(seconds=5))
            with pytest.raises((KeyError, NotReservedError)) as raised:
                if call == "catch-up":
                    await NetOperations.catch_up(net)
                elif call == "wait":
                    await NetOperations.wait(net, [charged])
                else:
                    await NetOperations.cancel(net, firing=99)
            assert charged.outcome is not None and charged.try_number == 2
            return raised.value

        assert getattr(asyncio.run(go()), "__notes__", []) == (
            [broke("Charge", "order", "Fails: declined at try 2")] if declines == 2 else []
        )

    def test_a_wait_that_fails_lands_first_a_try_it_launched_that_has_returned(self, on_the_caller_s_thread: None):
        """``Charge``'s last try is on a thread, and has returned as the observer raises."""
        nine = datetime.datetime(2026, 12, 22, 9, tzinfo=datetime.timezone.utc)
        source = ManualTime(nine)
        net = NetOperations.build(charging(2, after=5), exposed=True, clock=Clock.simulated(nine, rate=1, source=source))
        NetOperations.observe(net, seen_at_a_later_try, stop_on_failure=True)

        async def go() -> BaseException:
            charged = await NetOperations.fire(net, "Charge")
            await NetOperations.catch_up(net)
            assert charged is not None and charged.between_tries
            source.move_on(datetime.timedelta(seconds=5))
            with pytest.raises(KeyError) as raised:
                await NetOperations.wait(net, [charged])
            assert charged.outcome is not None
            return raised.value

        assert asyncio.run(go()).__notes__ == [broke("Charge", "order", "Fails: declined at try 2")]


class TestACallThatFailsKeepsWhatItReserved:
    """What a failed call reserved stays reserved (``rules/firing.md`` 2, 8): it is read
    from the net, and launched later."""

    @staticmethod
    def two_parcels() -> tuple[Net, str, str, list[Any]]:
        """``Ship`` reserves parcel 1, and its guard then fails for parcel 2."""
        return shipping("guard", [], waits=True), "Ship", "Shipped", [1]

    @staticmethod
    async def a_yard_with_a_busy_car() -> tuple[Net, str, str, list[Any]]:
        """``Lunch`` is reserved with the good operator, and the check after it asks the
        guard of ``Crush``, which waits for a busy car, about the bad one."""
        def judge(operator: str) -> bool:
            if operator == "bad operator":
                raise Fails(operator)
            return True

        car = Scrapyard.car("car 2", [])
        yard = Scrapyard.build([car], Place("Away", str), Transition(
            "Lunch", lambda operator: operator, inline=True, waits_for_launch=True,
            inputs=[Arcs.take("operator", "Operators")], outputs=[Arcs.output("away", "Away")],
        ), declared={"guard": Guards.function(judge)})
        NestedNets.put(yard, "Operators", ["bad operator"])
        await Scrapyard.busy(car)
        car.gate.set()  # a run lands what is in flight before it ends
        return yard, "Lunch", "Away", ["operator 1"]

    @pytest.mark.parametrize("part, act", [
        *(("as it launches", act) for act in ("step", *ExecutionMode)),
        *(("in the check after its last launch", act) for act in ("step", "fire", *ExecutionMode)),
    ])
    def test_a_call_that_fails_keeps_what_it_reserved(self, part: str, act: Any):
        async def go() -> None:
            net, name, place, holds = self.two_parcels() if part == "as it launches" else await self.a_yard_with_a_busy_car()
            with pytest.raises(Fails):
                if isinstance(act, ExecutionMode):
                    await Runner.run(RunContext(net=net, mode=act))
                else:
                    await getattr(NetOperations, act)(net)
            [reserved] = NetOperations.firings_reserved(net)
            assert reserved.transition == name
            assert FiringCounts.of_net(net) == Counts(reserved=1, launched=0, landed=0, failed=0)
            launched = await NetOperations.launch(net, name)
            assert launched.id == reserved.firing
            assert launched.outcome is not None and launched.outcome.landed and list(net.place(place).tokens) == holds

        asyncio.run(go())
