"""A firing out of time, past its real-time limit or past its deadline on the net's clock,
is failed only by a call that launches, lands, waits or cancels: a fire, a step, a run, a
wait, a catch-up, a launch of a reservation, a cancel. Every other call notices nothing:
it lands nothing that has returned, fails nothing out of time and tells no abandoned
function that has returned. That is every write (a put, a take of the oldest, a removal,
a replacement, a set of a place's tokens, from the program, through a run context's inbox
or by a control), a save, a duplicate, a load, and every setting (a parameter, a switch, a
place's autonomous, a clock act), and the same requests over the protocol runner's wire. So a
firing out of time stays in flight, its tokens taken, until such a call; a refused write
changes nothing; and a load stays refused while it is in flight. No test here sleeps: real
time is a source moved by hand, the clock stands still, and transition functions wait on
gates."""

import asyncio
import copy
import datetime
import threading
from typing import Any, Awaitable, Callable

import pytest

from petritype import (
    AbandonedFunctions, Arcs, Clock, ControlSpec, DueFirstError, ExecutionMode, Failed, Firing, FunctionReturned,
    FunctionStillRunningError, HeldByFiringError, ManualTime, NestedNets, Net, NetJson, NetOperations, Place,
    PlaceFullError, RunContext, Runner, Timings, Transition, TransitionFailedError, apply_control, petri_net,
)
from petritype.core.net_components import NetParams
from petritype.runner.owner import Outgoing, Owner
from petritype.runner.registry import Registry
from petritype.runtime import Extend, Remove, Replace, SetParam, SetTokens, SwitchOff, SwitchOn
from firing_helpers import refusals_told

UTC = datetime.timezone.utc
NINE = datetime.datetime(2026, 12, 12, 9, tzinfo=UTC)
SECOND = datetime.timedelta(seconds=1)
MINUTE = datetime.timedelta(minutes=1)
LIMITS = ["real-time limit", "deadline"]
KIND = {"real-time limit": "timed_out", "deadline": "deadline_passed"}


class Gate:
    """A transition function on a thread that says it has begun, then waits until the test opens the gate."""

    def __init__(self) -> None:
        self.begun = threading.Semaphore(0)
        self.open = threading.Event()

    def cook(self) -> Callable[[int], int]:
        """``Cook``'s function: a function, not a bound method, so that a duplicate of its
        net copies no lock."""
        gate = self

        def cook(order: int) -> int:
            gate.begun.release()
            assert gate.open.wait(5), "the test never opened the gate"
            return order

        return cook

    async def begun_once(self) -> None:
        assert await asyncio.to_thread(self.begun.acquire, True, 5), "the transition function never began"


def keep(table: int) -> int:
    return table


def kitchen(gate: Gate, source: ManualTime, limit: str, *more: Any, orders=(1, 2), capacity=None) -> Net:
    """The kitchen: ``Orders -(Cook)-> Meals``, each firing of ``Cook`` held to a real-time
    limit of 5 s or to a deadline five minutes after its launch, on a clock that stands
    still at nine and counts real time on ``source``; ``more`` places and transitions
    beside it."""
    held_to = {"real_time_limit": 5} if limit == "real-time limit" else {"net_time_deadline": Timings.after(5 * MINUTE)}
    return NetOperations.build([
        Place("Orders", int, list(orders), capacity=capacity), Place("Meals", int),
        Transition("Cook", gate.cook(), inputs=[Arcs.take("order", "Orders")], outputs=[Arcs.output("meal", "Meals")],
                   **held_to),
        *more,
    ], clock=Clock.simulated(NINE, source=source), params={"heat": 1}, record_events=True, exposed=True)


def serving() -> tuple[Any, ...]:
    """``Tables -(Serve)-> Served``, ``Serve`` waiting for its launch, so that a firing of
    it can be reserved, launched and cancelled."""
    return (
        Place("Tables", int, [7]), Place("Served", int),
        Transition("Serve", keep, inputs=[Arcs.take("table", "Tables")], outputs=[Arcs.output("table", "Served")],
                   waits_for_launch=True, inline=True),
    )


def past_the_limit(net: Net, source: ManualTime, limit: str) -> None:
    """Real time moved on 6 s, or the clock advanced to the deadline of ``Cook``'s firing,
    which the advance notices no more than any other call that does not land."""
    if limit == "real-time limit":
        source.move_on(6 * SECOND)
    else:
        assert NetOperations.advance(net) == NINE + 5 * MINUTE


async def out_of_time(net: Net, gate: Gate, source: ManualTime, limit: str) -> Firing:
    """``Cook`` launched on order 1, its transition function begun, and taken past its
    limit; nothing has looked, so it is in flight. What the net recorded so far is
    drained."""
    cook = await NetOperations.fire(net, "Cook")
    assert cook is not None
    await gate.begun_once()
    past_the_limit(net, source, limit)
    assert in_flight(net, cook)
    net.drain_events()
    return cook


def in_flight(net: Net, cook: Firing) -> bool:
    """Whether ``Cook``'s firing is in flight, order 1 taken, as a reader sees it."""
    return cook.outcome is None and [
        (each.firing, [token.id for token in each.tokens]) for each in NetOperations.firings_in_flight(net)
    ] == [(cook.id, [1])]


def failed_as(cook: Firing, limit: str) -> bool:
    return cook.outcome is not None and cook.outcome.kind == KIND[limit]


def orders(net: Net) -> list:
    return list(net.place_named("Orders").tokens)


def failures(net: Net) -> list[Failed]:
    return [event for event in net.drain_events() if isinstance(event, Failed)]


def drained(net: Net, *commands: Any) -> None:
    """``commands`` applied as the program drains a strict run context's inbox."""
    ctx = RunContext(net=net, inbox=asyncio.Queue(), strict=True)
    for command in commands:
        ctx.inbox.put_nowait(command)
    Runner.drain_inbox(ctx)


ORDER = ControlSpec.inject("Orders", lambda _pressed: 3, "Order")


def pressed(net: Net) -> None:
    """The control ``Order`` pressed, and the ``Extend`` it gives applied."""
    ctx = RunContext(net=net, inbox=asyncio.Queue(), strict=True)
    apply_control(ctx, ORDER, None)
    Runner.drain_inbox(ctx)


# --- the kitchen: the example the rule was decided by --------------------------------------------


async def stepped(net: Net, cook: Firing) -> None:
    # The step fails Cook first; its function, abandoned and still running, then keeps
    # the step from launching anything.
    with pytest.raises(FunctionStillRunningError):
        await NetOperations.step(net)


async def waited(net: Net, cook: Firing) -> None:
    [outcome] = await NetOperations.wait(net, [cook])
    assert outcome is cook.outcome


async def cancelled(net: Net, cook: Firing) -> None:
    # The cancel lands and fails first: Cook fails as out of time, and nothing is left
    # to cancel.
    assert await NetOperations.cancel_in_flight(net) == [cook], "ended as the cancel looked"


NEXT: dict[str, Callable[[Net, Firing], Awaitable[None]]] = {"a step": stepped, "a wait": waited, "a cancel": cancelled}


@pytest.mark.parametrize("limit", LIMITS)
@pytest.mark.parametrize("call", NEXT)
def test_the_kitchen_cook_stays_in_flight_through_a_put_a_refused_put_and_a_refused_load_until_the_next_call(
    call, limit,
):
    """``Cook`` is launched on order 1 and not waited for, and runs out of its limit; the
    program puts order 2 in. Cook stays in flight and ``Orders`` holds [2]; a put the
    capacity refuses changes nothing; a load straight after is refused, a firing being in
    flight; the next step, wait or cancel fails Cook, and order 1 is back."""
    gate, source = Gate(), ManualTime(NINE)
    net = kitchen(gate, source, limit, orders=(1,), capacity=2)

    async def go() -> None:
        try:
            cook = await out_of_time(net, gate, source, limit)
            NestedNets.put(net, "Orders", [2])
            assert in_flight(net, cook) and orders(net) == [2]
            with pytest.raises(PlaceFullError):
                NestedNets.put(net, "Orders", [3])
            assert in_flight(net, cook) and orders(net) == [2]
            with pytest.raises(HeldByFiringError) as refused:
                NetJson.import_marking(net, {"Orders": [5]})
            assert refused.value.holder == "in_flight"
            assert in_flight(net, cook) and orders(net) == [2]
            assert [type(event).__name__ for event in net.drain_events()] == ["Added"], "only the put changed the net"
            await NEXT[call](net, cook)
            assert failed_as(cook, limit)
            assert orders(net) == [1, 2], "order 1 is back, before the order that came after it"
            [failed] = failures(net)
            assert (failed.firing, failed.kind) == (cook.id, KIND[limit])
        finally:
            gate.open.set()

    asyncio.run(go())


# --- every kind of write ---------------------------------------------------------------------------


# Each write, made while Cook holds order 1 (id 1) out of time, and what ``Orders`` then
# holds; order 2 has id 2.
WRITES: dict[str, tuple[Callable[[Net], Any], list]] = {
    "a put": (lambda net: NestedNets.put(net, "Orders", [3]), [2, 3]),
    "an Extend": (lambda net: drained(net, Extend("Orders", [3])), [2, 3]),
    "a control's Extend": (pressed, [2, 3]),
    "a take of the oldest": (lambda net: NestedNets.take(net, "Orders"), []),
    "a removal": (lambda net: NestedNets.remove(net, "Orders", 2), []),
    "a Remove": (lambda net: drained(net, Remove("Orders", 2)), []),
    "a replacement": (lambda net: NestedNets.replace(net, "Orders", 2, 20), [20]),
    "a Replace": (lambda net: drained(net, Replace("Orders", 2, 20)), [20]),
    "a SetTokens": (lambda net: drained(net, SetTokens("Orders", [7, 8])), [7, 8]),
}


@pytest.mark.parametrize("limit", LIMITS)
@pytest.mark.parametrize("write", WRITES)
def test_a_write_leaves_a_firing_out_of_time_in_flight_with_its_order_taken(write, limit):
    gate, source = Gate(), ManualTime(NINE)
    net = kitchen(gate, source, limit)
    make, after = WRITES[write]

    async def go() -> None:
        try:
            cook = await out_of_time(net, gate, source, limit)
            make(net)
            assert in_flight(net, cook), "the write noticed nothing"
            assert orders(net) == after
            assert failures(net) == []
            [ended] = await NetOperations.catch_up(net)
            assert ended is cook and failed_as(cook, limit)
            assert orders(net) == [1, *after], "order 1 is back, where it was among the others"
        finally:
            gate.open.set()

    asyncio.run(go())


# Each write refused while Cook holds order 1 out of time, ``Orders`` holding order 2 and
# full at a capacity of 2, and what it is refused with.
REFUSED: dict[str, tuple[Callable[[Net], Any], type[Exception]]] = {
    "a put over the capacity": (lambda net: NestedNets.put(net, "Orders", [3]), PlaceFullError),
    "an Extend over the capacity": (lambda net: drained(net, Extend("Orders", [3])), PlaceFullError),
    "a control's Extend over the capacity": (pressed, PlaceFullError),
    "a SetTokens over the capacity": (lambda net: drained(net, SetTokens("Orders", [7, 8])), PlaceFullError),
    "a take of more than the place holds": (lambda net: NestedNets.take(net, "Orders", 2), ValueError),
    "a removal of the order the firing took": (lambda net: NestedNets.remove(net, "Orders", 1), KeyError),
    "a Remove of the order the firing took": (lambda net: drained(net, Remove("Orders", 1)), KeyError),
    "a replacement of the order the firing took": (lambda net: NestedNets.replace(net, "Orders", 1, 10), KeyError),
    "a Replace of the order the firing took": (lambda net: drained(net, Replace("Orders", 1, 10)), KeyError),
}


@pytest.mark.parametrize("limit", LIMITS)
@pytest.mark.parametrize("write", REFUSED)
def test_a_refused_write_changes_nothing_and_the_firing_out_of_time_stays_in_flight(write, limit):
    """The order the firing took cannot be removed or replaced: the place does not hold
    it until a call that lands has failed the firing."""
    gate, source = Gate(), ManualTime(NINE)
    net = kitchen(gate, source, limit, capacity=2)
    make, refusal = REFUSED[write]

    async def go() -> None:
        try:
            cook = await out_of_time(net, gate, source, limit)
            with pytest.raises(refusal) as refused:
                make(net)
            assert in_flight(net, cook) and orders(net) == [2]
            by_command = any(word[0].isupper() for word in write.split())
            assert refusals_told(net) == ([refused.value] if by_command else []), "nothing changed"
            await NetOperations.catch_up(net)
            assert failed_as(cook, limit) and orders(net) == [1, 2]
        finally:
            gate.open.set()

    asyncio.run(go())


# --- a load, and a new clock -------------------------------------------------------------------------


WHOLE: dict[str, Callable[[Net], Any]] = {
    "a load of a marking": lambda net: NetJson.import_marking(net, {"Orders": [5]}),
    "a load of a saved form": lambda net: NetJson.load_into(
        net, {"marking": {"Orders": [5]}, "params": {"heat": 3}, "switched_on": {"Cook": True}, "autonomous": {}},
    ),
    "a new clock": lambda net: NetOperations.set_clock(net, Clock.simulated(NINE + MINUTE)),
}


@pytest.mark.parametrize("limit", LIMITS)
@pytest.mark.parametrize("act", WHOLE)
def test_a_load_is_refused_while_a_firing_out_of_time_is_in_flight_and_goes_ahead_once_the_program_cancels(
    act, limit,
):
    gate, source = Gate(), ManualTime(NINE)
    net = kitchen(gate, source, limit)

    async def go() -> None:
        try:
            cook = await out_of_time(net, gate, source, limit)
            with pytest.raises(HeldByFiringError) as refused:
                WHOLE[act](net)
            assert refused.value.holder == "in_flight"
            assert "a firing of its transition 'Cook' is in flight" in str(refused.value)
            assert in_flight(net, cook) and orders(net) == [2] and net.params["heat"] == 1
            assert net.drain_events() == [], "nothing changed"
            assert await NetOperations.cancel_in_flight(net) == [cook], "ended as the cancel looked"
            assert failed_as(cook, limit), "it failed as out of time as the cancel looked, so nothing was cancelled"
            WHOLE[act](net)
        finally:
            gate.open.set()

    asyncio.run(go())


# --- settings, an advance of the clock, a save and a duplicate -------------------------------------


def switched(net: Net) -> None:
    NetOperations.switch_off(net, "Cook")
    NetOperations.switch_on(net, "Cook")


def driven(net: Net) -> None:
    net.place_named("Trays").autonomous = False


SETTINGS: dict[str, Callable[[Net], Any]] = {
    "a parameter": lambda net: NetParams.set(net, "heat", 2),
    "a SetParam": lambda net: drained(net, SetParam("heat", 2)),
    "a switch off and on": switched,
    "a SwitchOff and a SwitchOn": lambda net: drained(net, SwitchOff("Cook"), SwitchOn("Cook")),
    "a place's autonomous": driven,
    "the clock's rate": lambda net: NetOperations.set_clock_rate(net, 0.5),
}


@pytest.mark.parametrize("limit", LIMITS)
@pytest.mark.parametrize("setting", SETTINGS)
def test_a_setting_notices_nothing(setting, limit):
    gate, source = Gate(), ManualTime(NINE)
    net = kitchen(gate, source, limit, Place("Trays", Net, nested=True))

    async def go() -> None:
        try:
            cook = await out_of_time(net, gate, source, limit)
            SETTINGS[setting](net)
            assert in_flight(net, cook) and orders(net) == [2]
            assert failures(net) == []
            await NetOperations.catch_up(net)
            assert failed_as(cook, limit) and orders(net) == [1, 2]
        finally:
            gate.open.set()

    asyncio.run(go())


@pytest.mark.parametrize("limit", LIMITS)
def test_an_advance_of_the_clock_notices_nothing(limit):
    """Past the real-time limit the clock advances as it would. Past the deadline, which
    the advance that reached it noticed nothing of, another advance is refused: the
    deadline is due until a call that lands ends the firing."""
    gate, source = Gate(), ManualTime(NINE)
    net = kitchen(gate, source, limit)

    async def go() -> None:
        try:
            cook = await out_of_time(net, gate, source, limit)
            if limit == "real-time limit":
                assert NetOperations.advance(net, by=MINUTE) == NINE + MINUTE
            else:
                with pytest.raises(DueFirstError, match="a catch-up, a wait, a step or a fire of the net ends it"):
                    NetOperations.advance(net, by=SECOND)
            assert in_flight(net, cook)
            assert failures(net) == []
            await NetOperations.catch_up(net)
            assert failed_as(cook, limit)
        finally:
            gate.open.set()

    asyncio.run(go())


@pytest.mark.parametrize("limit", LIMITS)
def test_a_save_and_a_duplicate_notice_nothing_and_hold_the_order_where_it_was(limit):
    gate, source = Gate(), ManualTime(NINE)
    net = kitchen(gate, source, limit)

    async def go() -> None:
        try:
            cook = await out_of_time(net, gate, source, limit)
            saved = NetJson.save(net)
            assert saved["marking"]["Orders"] == [1, 2] and saved["counts"] == {}, "a save holds only landed work"
            twin = copy.deepcopy(net)
            assert orders(twin) == [1, 2] and NetOperations.firings_in_flight(twin) == ()
            assert in_flight(net, cook) and orders(net) == [2]
            assert net.drain_events() == []
        finally:
            gate.open.set()

    asyncio.run(go())


# --- what has returned is landed, and an abandoned function told, only by such a call ---------------


@pytest.mark.parametrize("limit", LIMITS)
def test_a_transition_function_that_returned_in_time_is_landed_by_no_write_or_setting_even_once_its_limit_has_passed(limit):
    gate, source = Gate(), ManualTime(NINE)
    net = kitchen(gate, source, limit)

    async def go() -> None:
        cook = await NetOperations.fire(net, "Cook")
        assert cook is not None
        await gate.begun_once()
        gate.open.set()
        await asyncio.wait_for(NetOperations.until_returned(net), 5)
        past_the_limit(net, source, limit)
        NestedNets.put(net, "Orders", [3])
        NetParams.set(net, "heat", 2)
        switched(net)
        NetJson.save(net)
        assert in_flight(net, cook), "it has returned, and nothing has landed it"
        assert list(net.place_named("Meals").tokens) == []
        [ended] = await NetOperations.catch_up(net)
        assert ended is cook and cook.outcome is not None and cook.outcome.landed, "it returned within its limit"
        assert list(net.place_named("Meals").tokens) == [1] and orders(net) == [2, 3]

    asyncio.run(go())


@pytest.mark.parametrize("limit", LIMITS)
def test_an_abandoned_function_that_returned_is_told_by_no_write_load_or_setting(limit):
    """Cook fails out of time and its function, still running, is abandoned with order 1.
    Once it returns, no write, setting, save or load tells it: order 1 stays held by it,
    refused to a take, until the next call that lands tells its return."""
    gate, source = Gate(), ManualTime(NINE)
    net = kitchen(gate, source, limit)

    async def go() -> None:
        try:
            cook = await out_of_time(net, gate, source, limit)
            await NetOperations.catch_up(net)
            assert failed_as(cook, limit)
            [function] = AbandonedFunctions.of(net)
        finally:
            gate.open.set()
        await asyncio.wait_for(AbandonedFunctions.returned(function), 5)
        net.drain_events()
        NestedNets.put(net, "Orders", [3])
        NetParams.set(net, "heat", 2)
        switched(net)
        NetJson.save(net)
        with pytest.raises(HeldByFiringError, match="was handed a token there, until it returns"):
            NestedNets.take(net, "Orders")
        assert orders(net) == [1, 2, 3]
        NetJson.import_marking(net, {"Orders": [5]})
        assert AbandonedFunctions.of(net) == (function,), "it is not yet told"
        assert not any(isinstance(event, FunctionReturned) for event in net.drain_events())
        assert await NetOperations.catch_up(net) == []
        assert AbandonedFunctions.of(net) == ()
        assert [event for event in net.drain_events() if isinstance(event, FunctionReturned)] == [
            FunctionReturned(firing=cook.id, transition="Cook"),
        ]

    asyncio.run(go())


# --- every call that launches, lands, waits or cancels fails it -------------------------------------


def run(mode: ExecutionMode) -> Callable[[Net, Firing], Awaitable[Any]]:
    return lambda net, _cook: Runner.run(RunContext(net=net, mode=mode))


# Each call, and what it is refused with or raises once it has failed Cook: a launch is
# refused while Cook's abandoned function runs, and a run ends on a firing it took over.
CALLS: dict[str, tuple[Callable[[Net, Firing], Awaitable[Any]], type[Exception] | None]] = {
    "a fire": (lambda net, _cook: NetOperations.fire(net), FunctionStillRunningError),
    "a fire by name": (lambda net, _cook: NetOperations.fire(net, "Cook"), FunctionStillRunningError),
    "a step": (lambda net, _cook: NetOperations.step(net), FunctionStillRunningError),
    "a sequential run": (run(ExecutionMode.SEQUENTIAL), TransitionFailedError),
    "a concurrent run": (run(ExecutionMode.CONCURRENT), TransitionFailedError),
    "a wait": (lambda net, cook: NetOperations.wait(net, [cook]), None),
    "a catch-up": (lambda net, _cook: NetOperations.catch_up(net), None),
    "a launch of a reservation": (lambda net, _cook: NetOperations.launch(net, "Serve"), FunctionStillRunningError),
    "a cancel of a reservation": (lambda net, _cook: NetOperations.cancel(net, "Serve"), None),
    "a cancel of what is in flight": (lambda net, _cook: NetOperations.cancel_in_flight(net), None),
}


@pytest.mark.parametrize("limit", LIMITS)
@pytest.mark.parametrize("call", CALLS)
def test_a_call_that_launches_lands_waits_or_cancels_first_fails_the_firing_out_of_time(call, limit):
    gate, source = Gate(), ManualTime(NINE)
    net = kitchen(gate, source, limit, *serving())
    make, refusal = CALLS[call]

    async def go() -> None:
        try:
            serving = await NetOperations.fire(net, "Serve")
            assert serving is not None and serving.reserved
            cook = await out_of_time(net, gate, source, limit)
            if refusal is None:
                await make(net, cook)
            else:
                with pytest.raises(refusal):
                    await make(net, cook)
            assert failed_as(cook, limit)
            assert orders(net) == [1, 2]
            assert [(failed.transition, failed.kind) for failed in failures(net)][0] == ("Cook", KIND[limit])
        finally:
            gate.open.set()

    asyncio.run(go())


# --- over the protocol runner's wire -----------------------------------------------------------------


class Wire:
    """The protocol runner's owner, loaded with the kitchen on a clock that stands still
    at nine and counts real time on ``source``, fed one request at a time. It follows no
    wake, so what a request answers is all the request did."""

    def __init__(self, gate: Gate, source: ManualTime, limit: str) -> None:
        @petri_net(name="kitchen", controls={"order": ORDER})
        def kitchen_net() -> Net:
            return kitchen(gate, source, limit)

        self.owner = Owner(Registry.from_factories([kitchen_net]), real_time=source)
        self.sent = 0

    async def send(self, method: str, params: dict | None = None) -> Outgoing:
        self.sent += 1
        return await self.owner.handle({"id": str(self.sent), "method": method, "params": params or {}})

    async def loaded(self) -> None:
        await self.send("load", {"net": "kitchen", "threads": 4, "clock": {
            "kind": "simulated", "start": "2026-12-12T09:00:00Z",
        }})


def methods(out: Outgoing) -> list[str]:
    return [line.get("method") or ("result" if "result" in line else "error") for line in out.lines]


def failed_lines(out: Outgoing) -> list[dict]:
    return [line["params"] for line in out.lines if line.get("method") == "failed"]


async def out_of_time_on_the_wire(wire: Wire, gate: Gate, source: ManualTime, limit: str) -> Outgoing:
    """``Cook`` fired over the wire, its transition function begun, and taken past its
    limit: real time moved on, or the clock advanced to its deadline by an ``advance``,
    which notices nothing. Hands back what the ``fire`` answered, its wake not
    followed."""
    await wire.loaded()
    fired = await wire.send("fire", {"transition": "Cook"})
    assert methods(fired) == ["launched", "enabled", "result"]
    await gate.begun_once()
    if limit == "real-time limit":
        source.move_on(6 * SECOND)
    else:
        advanced = await wire.send("advance")
        assert methods(advanced)[-1] == "result" and failed_lines(advanced) == []
        assert advanced.lines[-1]["result"]["now"] == "2026-12-12T09:05:00.000Z"
    return fired


@pytest.mark.parametrize("limit", LIMITS)
def test_over_the_wire_a_write_or_a_setting_notices_nothing_and_the_wake_fails_the_firing(limit):
    gate, source = Gate(), ManualTime(NINE)
    wire = Wire(gate, source, limit)
    requests = [
        ("inject", {"place": "Orders", "token": 4}),
        ("press", {"control": "order"}),
        ("switch_off", {"transition": "Cook"}),
        ("switch_on", {"transition": "Cook"}),
        ("set_param", {"param": "heat", "value": 2}),
        ("set_clock_rate", {"rate": 0.5}),
        ("stop", {}),
    ]
    if limit == "real-time limit":
        requests.append(("advance", {"by": 1}))

    async def go() -> None:
        returning: list = []
        try:
            fired = await out_of_time_on_the_wire(wire, gate, source, limit)
            [wake] = fired.launches
            for method, params in requests:
                out = await wire.send(method, params)
                assert methods(out)[-1] == "result" and failed_lines(out) == [], method
                assert out.launches == [] and out.returning == [], method
            [state] = (await wire.send("get_state")).lines
            cook = state["result"]["transitions"]["Cook"]
            assert [firing["firing"] for firing in cook["in_flight"]] == [1] and cook["counts"]["failed"] == 0
            assert [token["label"] for token in state["result"]["marking"]["places"]["Orders"]["tokens"]] == [
                "2", "4", "3",
            ], "order 1 is still taken"
            landed = await wire.owner.completed(await wake.coroutine)
            returning = landed.returning
            [failed] = failed_lines(landed)
            assert (failed["firing"], failed["transition"], failed["kind"]) == (1, "Cook", KIND[limit])
        finally:
            gate.open.set()
        for waiting in returning:
            await asyncio.wait_for(waiting, 5)

    asyncio.run(go())


# Each request that launches or cancels, and every line it answers with: a fire or a step
# fails Cook first and is then refused, Cook's abandoned function still running; a start
# is answered, and its first turn fails Cook and stops the run, which took Cook over; a
# reset or a load cancels what is in flight, after failing what is out of time.
FAILING: dict[str, tuple[dict, list[str]]] = {
    "fire": ({}, ["failed", "enabled", "error"]),
    "step": ({}, ["failed", "enabled", "error"]),
    "start": ({}, ["result", "failed", "enabled", "execution_stopped"]),
    "reset": ({}, ["failed", "enabled", "reloaded", "result"]),
    "load": ({"net": "kitchen", "threads": 4}, ["load_progress", "failed", "enabled", "reloaded", "result"]),
}


@pytest.mark.parametrize("limit", LIMITS)
@pytest.mark.parametrize("request_", FAILING)
def test_over_the_wire_a_request_that_launches_or_cancels_first_fails_the_firing_out_of_time(request_, limit):
    gate, source = Gate(), ManualTime(NINE)
    wire = Wire(gate, source, limit)
    params, answered = FAILING[request_]

    async def go() -> None:
        returning: list = []
        try:
            fired = await out_of_time_on_the_wire(wire, gate, source, limit)
            [wake] = fired.launches
            wake.coroutine.close()
            out = await wire.send(request_, params)
            returning = out.returning
            assert methods(out) == answered
            [failed] = failed_lines(out)
            assert (failed["firing"], failed["transition"], failed["kind"]) == (1, "Cook", KIND[limit])
            if request_ in ("fire", "step"):
                assert out.lines[-1]["error"]["code"] == "function_still_running"
            if request_ == "start":
                assert out.lines[-1]["params"]["reason"] == "transition_failed"
        finally:
            gate.open.set()
        for waiting in returning:
            await asyncio.wait_for(waiting, 5)

    asyncio.run(go())
