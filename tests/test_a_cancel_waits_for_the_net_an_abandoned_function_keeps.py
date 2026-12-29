"""A cancel ends a firing whose function runs on, abandoned, and still keeps the token it
was handed: in the nets that token carries nothing changes until the function has returned
(rules/nets-inside-nets.md 20). The cancel asks the cancel of each firing reserved or
between tries there and hands it back, and the first call that lands once the function has
returned ends it as cancelled (rules/firing.md 23). It never tries again.

No test waits by time: the clocks stand still, and a function waits at a gate."""

import asyncio
import datetime
import threading
from typing import Any, Awaitable, Callable, Optional

import pytest

from petritype import (
    AbandonedFunctions, Arcs, Clock, ExecutionMode, Failed, Firing, HeldByFiringError, Launch,
    Nested, Net, NetOperations, NotReservedError, PassOn, Place, RunContext, Runner, SubnetPlace,
    Timings, Transition, TryLaunched, petri_net,
)
from tests.test_the_wire_tells_the_clock import STILL, loaded

NINE = datetime.datetime(2026, 12, 23, 9, tzinfo=datetime.timezone.utc)
MINUTE = datetime.timedelta(minutes=1)
WAITS = ["between tries", "reserved"]
MOVES = ["on a thread, takes", "on a thread, reads", "async, takes"]
WHERE = ["Depot", "a subnet of Depot", "a net whose token Tow has"]
CANCELLED = "the firing was cancelled before it landed"


class City:
    """``City`` holds the van, whose net is ``Depot``. ``Charge`` waits, ``between tries`` or
    ``reserved``, ``where`` says: in ``Depot``, in ``Yard``, its subnet, or in the net of a
    token that ``Tow``, reserved in ``Depot``, has taken. ``Move`` has the van, its function
    at a gate that no cancel opens."""

    def __init__(self, move: str, waits: str, where: str = "Depot") -> None:
        self.gate, self.open, self.moving = threading.Event(), asyncio.Event(), threading.Event()
        self.move, self.waits, self.where, self.tried = move, waits, where, 0
        self.told: list[Any] = []

        def charge(order: int) -> int:
            self.tried += 1
            raise ValueError("declined")

        charging = [
            Place("Orders", int, [7]), Place("Paid", int),
            Transition("Charge", charge, inputs=[Arcs.take("order", "Orders")], outputs=[Arcs.output("paid", "Paid")],
                       inline=True, **({"waits_for_launch": True} if waits == "reserved"
                                       else {"tries": 3, "wait_between_tries": Timings.after(MINUTE)})),
        ]
        self.inner = NetOperations.build(charging, exposed=True) if where != "Depot" else None
        inside = {
            "Depot": charging,
            "a subnet of Depot": [SubnetPlace("Yard", self.inner)] if self.inner else [],
            "a net whose token Tow has": [
                Place("Cars", Net, [self.inner] if self.inner else [], nested=True),
                Transition("Tow", lambda car: PassOn(car), inputs=[Arcs.take("car", "Cars")], inline=True,
                           outputs=[Arcs.output("out", "Cars", passes_on="car")], waits_for_launch=True),
            ],
        }[where]
        self.depot = NetOperations.build([
            *inside, Place("Bells", int, [1]),
            Transition("Ring", lambda x: None, inputs=[Arcs.take("x", "Bells")], inline=True),
        ], exposed=True)
        self.at = self.inner or self.depot

        def on_a_thread(van: Net) -> Any:
            self.moving.set()
            assert self.gate.wait(5), "the test never opened the gate"
            return PassOn(van) if move.endswith("takes") else None

        async def as_a_task(van: Net) -> Any:
            while not self.open.is_set():
                try:
                    await self.open.wait()
                except asyncio.CancelledError:
                    if "stops" in move:
                        raise
                    # Else it goes on, though it was stopped.
            return PassOn(van)

        self.net = NetOperations.build([
            Place("Vans", Net, [self.depot], nested=True, stepping="passive"), Place("Bells", int, [1]),
            Transition(
                "Move", as_a_task if move.startswith("async") else on_a_thread,
                inputs=[Arcs.take("van", "Vans") if move.endswith("takes") else Arcs.read("van", "Vans")],
                outputs=[Arcs.output("out", "Vans", passes_on="van")] if move.endswith("takes") else [],
            ),
            Transition("Ring", lambda x: None, inputs=[Arcs.take("x", "Bells")], inline=True),
        ], exposed=True, clock=Clock.simulated(NINE))
        NetOperations.observe(self.net, self._hears)

    def _hears(self, event: Any, _path: Any, _net: Net) -> None:
        self.told.append(event.event if isinstance(event, Nested) else event)

    async def begun(self) -> tuple[Firing, Firing]:
        """``Move`` in flight, its function begun, since one whose firing ends before its
        thread has called it never waits at the gate, and ``Charge`` waiting."""
        charge = await fired(self.at, "Charge")
        assert charge.reserved if self.waits == "reserved" else charge.between_tries
        if self.where == "a net whose token Tow has":
            await fired(self.depot, "Tow")
        return await self.moves(), charge

    async def moves(self) -> Firing:
        move = await fired(self.net, "Move")
        if self.move.startswith("async"):
            await asyncio.sleep(0)
        else:
            assert await asyncio.to_thread(self.moving.wait, 5), "Move never began"
        return move

    async def returns(self) -> None:
        """The abandoned function of ``Move`` returns; no call on the net has looked."""
        [record] = AbandonedFunctions.of(self.net)
        self.gate.set()
        self.open.set()
        await asyncio.wait_for(AbandonedFunctions.returned(record), 5)

    def orders(self) -> list[int]:
        return list(self.at.place("Orders").tokens)

    def failures(self) -> list[tuple[str, str]]:
        return [(event.transition, event.kind) for event in self.told if isinstance(event, Failed)]


async def fired(net: Net, transition: str) -> Firing:
    firing = await NetOperations.fire(net, transition)
    assert firing is not None
    return firing


def how(firing: Firing) -> Optional[str]:
    """How it failed, ``None`` while it is under way."""
    return None if firing.outcome is None else firing.outcome.kind


@pytest.mark.parametrize("where", WHERE)
@pytest.mark.parametrize("waits", WAITS)
@pytest.mark.parametrize("move", MOVES)
def test_a_firing_in_a_kept_net_ends_once_the_function_has_returned(move: str, waits: str, where: str):
    async def go() -> None:
        city = City(move, waits, where)
        try:
            moving, charge = await city.begun()
            tried = city.tried
            handed = await NetOperations.cancel_in_flight(city.net)
            assert [each.transition for each in handed] == [
                "Move", *(["Tow"] if where == "a net whose token Tow has" else []), "Charge",
            ]
            assert handed[0] is moving and handed[-1] is charge
            for _look in range(3):  # as the cancel leaves it, and as calls and the clock go on
                assert how(moving) == "cancelled" and [how(each) for each in handed[1:]] == [None] * len(handed[1:])
                assert city.orders() == [] and city.failures() == [("Move", "cancelled")]
                assert charge.reserved if waits == "reserved" else charge.between_tries
                assert "Move" in [holder.transition for holder in NetOperations.net_held_by(city.at)]
                if waits == "between tries":
                    NetOperations.advance(city.net, to=NINE + MINUTE)
                assert await NetOperations.catch_up(city.net) == []
            await city.returns()
            assert how(charge) is None, "no call has landed since"
            await NetOperations.catch_up(city.net)
            assert {how(each) for each in handed} == {"cancelled"} and city.orders() == [7]
            assert charge.outcome is not None and charge.outcome.error is not None
            assert str(charge.outcome.error.__cause__) == CANCELLED
            assert city.failures()[1:] == [(each.transition, "cancelled") for each in handed[1:]]
            await NetOperations.catch_up(city.net)
            assert city.tried == tried and not any(isinstance(event, TryLaunched) for event in city.told)
        finally:
            city.gate.set()
            city.open.set()

    asyncio.run(go())


@pytest.mark.parametrize("waits", WAITS)
def test_an_async_function_that_stops_in_its_turn_keeps_no_net(waits: str):
    """The one call ends both."""
    async def go() -> None:
        city = City("async and stops, takes", waits)
        move, charge = await city.begun()
        assert await NetOperations.cancel_in_flight(city.net) == [move, charge]
        assert how(move) == how(charge) == "cancelled" and city.orders() == [7]

    asyncio.run(go())


async def a_run(net: Net, mode: ExecutionMode) -> list[Firing]:
    await Runner.run(RunContext(net=net, mode=mode))
    return []


# Each call that lands, on the net around: one on ``Depot`` is refused until a call has told the return.
LANDS: dict[str, Callable[[Net], Awaitable[Any]]] = {
    "a catch-up": NetOperations.catch_up,
    "a cancel": NetOperations.cancel_in_flight,
    "a fire": lambda net: NetOperations.fire(net, "Ring"),
    "a step": NetOperations.step,
    "a sequential run": lambda net: a_run(net, ExecutionMode.SEQUENTIAL),
    "a concurrent run": lambda net: a_run(net, ExecutionMode.CONCURRENT),
}


@pytest.mark.parametrize("waits", WAITS)
@pytest.mark.parametrize("where", ["Depot", "a net whose token Tow has"])
@pytest.mark.parametrize("call", LANDS)
def test_the_first_call_that_lands_once_the_function_has_returned_ends_it(call: str, where: str, waits: str):
    """The one call ends ``Tow`` and then ``Charge``, in the net whose token ``Tow`` had."""
    async def go() -> None:
        city = City(MOVES[1], waits, where)
        try:
            move, charge = await city.begun()
            await NetOperations.cancel_in_flight(city.net)
            NetOperations.switch_off(city.net, "Move")
            with pytest.raises(HeldByFiringError):
                await NetOperations.cancel_in_flight(city.depot)
            await city.returns()
            found = await LANDS[call](city.net)
            tow = [] if where == "Depot" else ["Tow"]
            assert how(charge) == "cancelled"
            assert city.failures() == [(name, "cancelled") for name in ("Move", *tow, "Charge")]
            assert call != "a cancel" or [each.transition for each in found] == [*tow, "Charge"], "it hands back what it ended"
        finally:
            city.gate.set()

    asyncio.run(go())


@pytest.mark.parametrize("waits", WAITS)
@pytest.mark.parametrize("mode", list(ExecutionMode))
def test_a_run_of_the_net_itself_ends_it_where_no_call_has_landed_since(mode: ExecutionMode, waits: str):
    """The return is told with no landing: a run of ``Depot``, which holds no net and, where
    ``Charge`` is reserved, has nothing between tries, ends it."""
    async def go() -> None:
        city = City(MOVES[1], waits)
        try:
            _move, charge = await city.begun()
            await NetOperations.cancel_in_flight(city.net)
            NetOperations.switch_off(city.net, "Move")
            await city.returns()
            AbandonedFunctions.notice(city.net)
            NetOperations.switch_off(city.depot, "Charge")
            await a_run(city.depot, mode)
            assert how(charge) == "cancelled" and city.orders() == [7]
        finally:
            city.gate.set()

    asyncio.run(go())


@pytest.mark.parametrize("call", LANDS)
def test_one_call_ends_each_in_turn_that_had_the_token_of_the_next_net(call: str):
    """``Hold`` is reserved in each of four nets, and in three has the token that carries
    the next."""
    async def go() -> None:
        def nest(depth: int) -> list[Any]:
            return [
                Place("In", Net if depth else int, [NetOperations.build(nest(depth - 1), exposed=True)] if depth else [1],
                      nested=bool(depth)),
                Transition("Hold", lambda x: None, inputs=[Arcs.take("x", "In", cancels_reserved=bool(depth))], inline=True,
                           waits_for_launch=True),
            ]

        gate, nets = threading.Event(), [NetOperations.build(nest(3), exposed=True)]
        while nets[-1].place("In").nested:
            nets.append(nets[-1].place("In").tokens[0])
        net = NetOperations.build([
            Place("Vans", Net, [nets[0]], nested=True, stepping="passive"),
            Transition("Move", lambda van: gate.wait(5) and None, inputs=[Arcs.read("van", "Vans")]),
            Place("Bells", int, [1]), Transition("Ring", lambda x: None, inputs=[Arcs.take("x", "Bells")], inline=True),
        ], exposed=True)
        try:
            holds = [await fired(each, "Hold") for each in reversed(nets)]
            move = await fired(net, "Move")
            assert await NetOperations.cancel_in_flight(net) == [move, *reversed(holds)]
            assert [how(each) for each in holds] == [None] * 4
            [record] = AbandonedFunctions.of(net)
            NetOperations.switch_off(net, "Move")
            if call.endswith("run"):
                NetOperations.switch_off(net, "Ring")  # so that nothing but these ends gives it a round more
        finally:
            gate.set()
        await asyncio.wait_for(AbandonedFunctions.returned(record), 5)
        await LANDS[call](net)
        assert [how(each) for each in holds] == ["cancelled"] * 4

    asyncio.run(go())


@pytest.mark.parametrize("waits", WAITS)
def test_each_cancel_that_asks_hands_back_what_none_has_ended(waits: str):
    async def go() -> None:
        city = City(MOVES[0], waits)
        try:
            move, charge = await city.begun()
            assert await NetOperations.cancel_in_flight(city.net) == [move, charge]
            assert await NetOperations.cancel_in_flight(city.net) == [charge] and how(charge) is None
            await city.returns()
            assert await NetOperations.cancel_in_flight(city.net) == [charge] and how(charge) == "cancelled"
            assert await NetOperations.cancel_in_flight(city.net) == []
        finally:
            city.gate.set()

    asyncio.run(go())


@pytest.mark.asyncio
@pytest.mark.parametrize("method", ["reset", "load"])
@pytest.mark.parametrize("past", [False, True], ids=["whose cancel is asked", "past its deadline"])
async def test_a_reset_and_a_load_end_it_with_the_net_they_replace(past: bool, method: str):
    """No later call lands in that net, so the runner ends there what the cancel left, and
    tells it ``failed`` before ``reloaded`` (PROTOCOL.md §6.3)."""
    gate, depots = threading.Event(), []

    def declined(x: int) -> None:
        raise ValueError("declined")

    @petri_net(name="city")
    def city() -> Net:
        depots.append(NetOperations.build([
            Place("Orders", int, [7]),
            Transition("Charge", declined, inputs=[Arcs.take("x", "Orders")], inline=True, tries=2,
                       wait_between_tries=Timings.after(2 * MINUTE), net_time_deadline=Timings.after(MINUTE)),
        ], exposed=True))
        return NetOperations.build([
            Place("Vans", Net, [depots[-1]], nested=True, stepping="passive"),
            Transition("Move", lambda van: gate.wait(5) and None, inputs=[Arcs.read("van", "Vans")]),
        ], exposed=True)

    h = await loaded(city, clock=STILL, net="city")
    try:
        charge = await fired(depots[0], "Charge")
        await h.send("fire", {"transition": "Move"}, land=False)
        if past:
            await h.send("advance", {}, land=False)
        lines = await h.send(method, {"net": "city", "params": {}} if method == "load" else None, land=False)
    finally:
        gate.set()
    told = [
        event["params"]["kind"] if line["method"] == "nested" else line["method"] for line in lines if "method" in line
        for event in [line["params"].get("event", {})]
        if line["method"] == "reloaded" or event.get("method") == "failed"
    ]
    kind = "deadline_passed" if past else "cancelled"
    assert told == [kind, "reloaded"] and how(charge) == kind and depots[0].place("Orders").tokens == [7]
    await h.land()
    await h.returned()


@pytest.mark.parametrize("by", ["its transition", "its id"])
@pytest.mark.parametrize("lands", [True, False], ids=["a call", "a command, which lands nothing"])
def test_a_reservation_whose_cancel_was_asked_is_never_launched(lands: bool, by: str):
    async def go() -> None:
        city = City(MOVES[1], "reserved")
        try:
            _move, charge = await city.begun()
            await NetOperations.cancel_in_flight(city.net)
            await city.returns()
            AbandonedFunctions.notice(city.net)
            names = {"transition": "Charge"} if by == "its transition" else {"firing": charge.id}
            with pytest.raises(NotReservedError):
                if lands:
                    await NetOperations.launch(city.depot, **names)
                else:
                    inbox: asyncio.Queue = asyncio.Queue()
                    inbox.put_nowait(Launch(**names))
                    Runner.drain_inbox(RunContext(net=city.depot, inbox=inbox, strict=True))
            assert city.tried == 0 and how(charge) == ("cancelled" if lands else None)
            await NetOperations.catch_up(city.net)
            assert how(charge) == "cancelled"
        finally:
            city.gate.set()

    asyncio.run(go())


@pytest.mark.parametrize("waits", WAITS)
def test_a_cancelled_run_asks_no_cancel_of_what_waits(waits: str):
    """It cancels ``Move``, in flight, alone: ``Charge`` carries on once the function has
    returned."""
    async def go() -> None:
        city = City(MOVES[1], waits)
        try:
            move, charge = await city.begun()
            run = asyncio.ensure_future(Runner.run(RunContext(net=city.net)))
            await asyncio.sleep(0)
            run.cancel()
            await asyncio.wait([run])
            assert run.cancelled() and how(move) == "cancelled" and charge._flight.cancel is None
            await city.returns()
            NetOperations.advance(city.net, by=MINUTE)
            await NetOperations.catch_up(city.net)
            assert how(charge) is None and city.tried == (0 if waits == "reserved" else 2)
        finally:
            city.gate.set()

    asyncio.run(go())


def test_a_firing_past_its_deadline_as_the_cancel_asks_fails_by_it():
    """The cancel asks no cancel of ``Late``, which had failed, and does not hand it back;
    ``Soon``, asked, is cancelled though its deadline passes while the function runs."""
    async def go() -> None:
        def declined(x: int) -> None:
            raise ValueError("declined")

        gate = threading.Event()
        depot = NetOperations.build([
            node for name, minutes in (("Late", 1), ("Soon", 2)) for node in (
                Place(f"{name} in", int, [1]),
                Transition(name, declined, inputs=[Arcs.take("x", f"{name} in")], inline=True, tries=2,
                           wait_between_tries=Timings.after(9 * MINUTE), net_time_deadline=Timings.after(minutes * MINUTE)),
            )
        ], exposed=True)
        net = NetOperations.build([
            Place("Vans", Net, [depot], nested=True, stepping="passive"),
            Transition("Move", lambda van: gate.wait(5) and None, inputs=[Arcs.read("van", "Vans")]),
        ], exposed=True, clock=Clock.simulated(NINE))
        try:
            late, soon, move = await fired(depot, "Late"), await fired(depot, "Soon"), await fired(net, "Move")
            NetOperations.advance(net, by=MINUTE)
            assert await NetOperations.cancel_in_flight(net) == [move, soon]
            [record] = AbandonedFunctions.of(net)
        finally:
            gate.set()
        assert how(late) is None and how(soon) is None
        await asyncio.wait_for(AbandonedFunctions.returned(record), 5)
        await NetOperations.catch_up(net)
        assert (how(late), how(soon)) == ("deadline_passed", "cancelled")

    asyncio.run(go())


@pytest.mark.parametrize("waits", WAITS)
def test_the_kept_net_says_what_waits_there_and_the_firing_whose_function_keeps_it(waits: str):
    """``Charge`` is listed there, its cancel asked; its launch or its next try, which
    will not come, is waited for by none."""
    async def go() -> None:
        city = City(MOVES[0], waits)
        NetOperations.switch_off(city.depot, "Ring")  # so that nothing would launch there
        try:
            move, charge = await city.begun()
            await NetOperations.cancel_in_flight(city.net)
            [holder] = NetOperations.net_held_by(city.depot)
            assert (holder.firing, holder.transition) == (move.id, "Move")
            [listed] = (
                NetOperations.firings_reserved if waits == "reserved" else NetOperations.firings_between_tries
            )(city.depot)
            assert (listed.firing, listed.cancel_asked) == (charge.id, True)
            assert NetOperations.waiting(city.depot) is None
            NetOperations.advance(city.net, by=MINUTE)
            assert NetOperations.waiting(city.depot) is None
        finally:
            city.gate.set()

    asyncio.run(go())


@pytest.mark.parametrize("call, act", [("catch_up", "a catch-up"), ("cancel_in_flight", "a cancellation")])
@pytest.mark.parametrize("elsewhere", [False, True], ids=["nothing under way", "a reservation under way"])
@pytest.mark.parametrize("move", MOVES)
def test_a_catch_up_and_a_cancel_of_the_kept_net_are_refused_as_a_fire_is(move: str, elsewhere: bool, call: str, act: str):
    """Whether or not anything else is under way in the tree (rules/nets-inside-nets.md 20)."""
    async def go() -> None:
        city = City(move, "reserved")
        lands = getattr(NetOperations, call)
        try:
            firing = (await city.begun())[0] if elsewhere else await city.moves()
            await NetOperations.cancel_in_flight(city.net)
            assert how(firing) == "cancelled"
            assert [each.transition for each in NetOperations.firings_reserved(city.depot)] == ["Charge"] * elsewhere
            with pytest.raises(HeldByFiringError) as fire:
                await NetOperations.fire(city.depot, "Ring")
            with pytest.raises(HeldByFiringError) as refused:
                await lands(city.depot)
            assert str(refused.value) == str(fire.value).replace("firing 'Ring' by name", act, 1)
            assert (refused.value.firing, refused.value.transition) == (firing.id, "Move")
            await city.returns()
            await NetOperations.catch_up(city.net)
            assert await lands(city.depot) == []
        finally:
            city.gate.set()
            city.open.set()

    asyncio.run(go())
