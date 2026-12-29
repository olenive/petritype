"""A subnet is held still by a firing on its port (rules/nets-inside-nets.md 5): while
a firing of the net around it, reserved or in flight, has an arc other than an
inhibitor arc on one of its ports, the subnet fires nothing and nothing from outside
changes it, through any handle, ``net.subnet(...)`` included, and so is every net
inside it, at any depth. A fire, a step, a run, a launch, a cancel, a write (at its
port through the net around too), a setting, a clock act, a control's press, a load
and a catch-up are refused with ``SubnetHeldError``, nothing changed, until that firing
ends; then each goes ahead. Not refused: reading it; landing a firing it had in flight when
the hold began (a wait on its own handle, a catch-up or a deep cancel from the net
around); the holding firing's own arcs and transition function at the port.
"""

import asyncio
import threading
from typing import Any, Callable

import pytest

from petritype import (
    Arcs,
    LaunchWaiting,
    ControlSpec,
    Extend,
    Firing,
    HeldByFiringError,
    Net,
    NetJson,
    PassOn,
    NetOperations,
    Place,
    Port,
    Remove,
    Replace,
    RunContext,
    Runner,
    SetParam,
    SetTokens,
    SubnetHeldError,
    SubnetPlace,
    SwitchOff,
    SwitchOn,
    Transition,
    apply_control,
)
from petritype.core.net_components import NestedNets, NetParams
from petritype.runtime import by_control

DEPTHS = {"the subnet": 0, "a net inside it": 1}
HOLDS = ["reserved", "in flight"]


def go(x: int) -> int:
    return x


def worker() -> Net:
    """The net the acts are tried on: ``Go`` moves ``In`` to ``Out``, and ``Wait``,
    which waits for its launch, moves ``Spare`` to ``Out``."""
    return NetOperations.build([
        Place("In", int, [1], port=True), Place("Out", int, port=True), Place("Spare", int, [5]),
        Transition("Go", go, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")]),
        Transition("Wait", go, inputs=[Arcs.take("x", "Spare")], outputs=[Arcs.output("y", "Out")],
                   waits_for_launch=True),
    ], template="Worker", exposed=True, params={"rate": 1.0})


class Hold:
    """A world whose subnet place ``Level`` holds the worker, ``depth`` levels down
    through subnets, and whose ``Enter`` puts a token at a port of ``Level``: reserved,
    or in flight with its transition function held until the gate opens. Every net
    exposed, so that only the hold refuses a write."""

    def __init__(self, depth: int, hold: str) -> None:
        self.gate = threading.Event()
        self.work = worker()
        level, port = self.work, "In"
        for _ in range(depth):
            level = NetOperations.build(
                [Place("Lobby", int, port=True), SubnetPlace("Room", level)], template="Middle", exposed=True,
            )
            port = "Lobby"
        self.level = level
        self.port = Port("Level", port)
        self.inside = depth > 0
        self.reserved = hold == "reserved"

        def enter(x: int) -> int:
            assert self.gate.wait(5), "the test never opened the gate"
            return x

        self.world = NetOperations.build([
            Place("Door", int, [7]), SubnetPlace("Level", level),
            Transition("Enter", enter, inputs=[Arcs.take("x", "Door")], outputs=[Arcs.output("y", self.port)],
                       waits_for_launch=self.reserved),
        ], exposed=True)
        self.enter: Firing

    async def begin(self) -> None:
        self.enter = await NetOperations.fire(self.world, "Enter")
        assert self.enter.reserved is self.reserved

    async def end(self) -> None:
        self.gate.set()
        if self.reserved:
            await NetOperations.launch(self.world, "Enter", wait=True)
        else:
            await NetOperations.wait(self.world, [self.enter])
        assert self.enter.outcome is not None and self.enter.outcome.landed
        assert NestedNets.held_subnets(self.world) == {}

    def said(self) -> str:
        state = "is reserved" if self.reserved else "is in flight"
        within = ", which it is inside," if self.inside else ""
        return (
            f"is refused: the subnet of 'Level'{within} is held still while firing {self.enter.id} of transition "
            f"'Enter', which has an arc on one of its ports, {state}"
        )


def standing(work: Net) -> tuple:
    return (
        dict(work.params), set(work.switched_off), work.in_flight,
        [list(work.place(name).tokens) for name in ("In", "Out", "Spare")],
        [firing.firing for firing in NetOperations.firings_reserved(work)],
    )


def drain(net: Net, command: Any) -> int:
    inbox: asyncio.Queue = asyncio.Queue()
    inbox.put_nowait(command)
    return Runner.drain_inbox(RunContext(net=net, inbox=inbox, strict=True))


def first_id(work: Net) -> int:
    return work.place("In").token_ids[0]


ASKED: list[Any] = []


def speed_up(value: Any) -> SetParam:
    ASKED.append(value)
    return SetParam("rate", 3.0)


CONTROL = ControlSpec("", "button", "Speed up", speed_up)


def press(work: Net) -> Any:
    return apply_control(RunContext(net=work, inbox=asyncio.Queue(), strict=True), CONTROL, None)


async def run(work: Net) -> Any:
    return await Runner.run(RunContext(net=work, strict=True), stop_after_n_firings=1)


# Each act on the worker: a call, awaited when it hands back a coroutine.
ACTS: dict[str, Callable[[Net], Any]] = {
    "a fire by name": lambda work: NetOperations.fire(work, "Go", wait=True),
    "an unnamed fire": lambda work: NetOperations.fire(work, wait=True),
    "a step": lambda work: NetOperations.step(work, wait=True),
    "a run": run,
    "a launch": lambda work: NetOperations.launch(work, "Wait", wait=True),
    "a cancel": lambda work: NetOperations.cancel(work, "Wait"),
    "a cancel of every firing": NetOperations.cancel_in_flight,
    "a catch-up": NetOperations.catch_up,
    "a put": lambda work: NestedNets.put(work, "In", [9]),
    "a take": lambda work: NestedNets.take(work, "In"),
    "a removal": lambda work: NestedNets.remove(work, "In", first_id(work)),
    "a replacement": lambda work: NestedNets.replace(work, "In", first_id(work), 9),
    "the program's put": lambda work: drain(work, Extend("In", [9])),
    "the program's set": lambda work: drain(work, SetTokens("In", [9])),
    "the program's removal": lambda work: drain(work, Remove("In", first_id(work))),
    "the program's replacement": lambda work: drain(work, Replace("In", first_id(work), 9)),
    "a control's put": lambda work: drain(work, by_control(Extend("Spare", [9]))),
    "a control's set": lambda work: drain(work, by_control(SetTokens("Spare", [9]))),
    "a parameter": lambda work: NetParams.set(work, "rate", 2.0),
    "a switch": lambda work: NetOperations.switch_off(work, "Go"),
    "the program's parameter": lambda work: drain(work, SetParam("rate", 2.0)),
    "the program's switch": lambda work: drain(work, SwitchOff("Go")),
    "a control's switch": lambda work: drain(work, by_control(SwitchOn("Go"))),
    "a clock act": lambda work: NetOperations.set_clock_rate(work, 2.0),
    "a press": press,
    "a load": lambda work: NetJson.import_marking(work, {"In": [8]}),
}

# What each act does once the hold has ended, where that is not refused anyway: a clock
# is moved through the outermost net alone, whatever holds the net, and a load waits
# for the worker's own reservation, which is cancelled first.
AFTER: dict[str, type] = {"a clock act": ValueError}
FIRST: dict[str, Callable[[Net], Any]] = {"a load": lambda work: NetOperations.cancel(work, "Wait")}


async def called(call: Callable[[Net], Any], work: Net) -> Any:
    answer = call(work)
    return await answer if asyncio.iscoroutine(answer) else answer


@pytest.mark.asyncio
@pytest.mark.parametrize("hold", HOLDS)
@pytest.mark.parametrize("depth", DEPTHS.values(), ids=DEPTHS.keys())
@pytest.mark.parametrize("act", ACTS)
async def test_an_act_from_outside_is_refused_until_the_firing_on_the_port_ends(act, depth, hold):
    held = Hold(depth, hold)
    reservation = await NetOperations.fire(held.work, "Wait")
    assert reservation.reserved, "a reservation of the worker's own, made before the hold"
    await held.begin()
    before = standing(held.work)
    ASKED.clear()
    with pytest.raises(SubnetHeldError) as refusal:
        await called(ACTS[act], held.work)
    assert isinstance(refusal.value, HeldByFiringError) and refusal.value.holder == "other"
    assert (refusal.value.place, refusal.value.transition_name, refusal.value.reserved) == (
        "Level", "Enter", held.reserved,
    )
    assert f"on net 'Worker' {held.said()}" in str(refusal.value), str(refusal.value)
    assert standing(held.work) == before, "nothing changed"
    assert ASKED == [], "a press asks the control nothing"
    await held.end()
    if act in FIRST:
        await called(FIRST[act], held.work)
    if act in AFTER:
        with pytest.raises(AFTER[act]):
            await called(ACTS[act], held.work)
    else:
        await called(ACTS[act], held.work)
    if act == "a press":
        assert ASKED == [None], "asked once the firing has ended"


@pytest.mark.asyncio
@pytest.mark.parametrize("hold", HOLDS)
@pytest.mark.parametrize("depth", DEPTHS.values(), ids=DEPTHS.keys())
async def test_a_load_of_a_saved_form_and_a_scope_are_refused_until_the_firing_ends(depth, hold):
    held = Hold(depth, hold)
    saved = NetJson.save(held.work)
    await held.begin()
    before = standing(held.work)
    with pytest.raises(SubnetHeldError, match=held.said()):
        NetJson.load_into(held.work, saved)
    around = held.level if held.inside else held.world
    with pytest.raises(SubnetHeldError) as refusal:
        with NestedNets.subnet_scope(around, "Room" if held.inside else "Level"):
            pass
    assert refusal.value.transition_name == "Enter" and refusal.value.reserved is held.reserved
    assert standing(held.work) == before
    await held.end()
    NetJson.load_into(held.work, saved)
    with NestedNets.subnet_scope(around, "Room" if held.inside else "Level"):
        pass


PORT_WRITES: dict[str, Callable[[Net, Port], Any]] = {
    "a put": lambda world, port: NestedNets.put(world, port, [9]),
    "the program's put": lambda world, port: drain(world, Extend(port, [9])),
    "a control's put": lambda world, port: drain(world, by_control(Extend(port, [9]))),
}


@pytest.mark.asyncio
@pytest.mark.parametrize("hold", HOLDS)
@pytest.mark.parametrize("write", PORT_WRITES)
async def test_a_write_at_the_port_through_the_net_around_is_refused_until_the_firing_ends(write, hold):
    held = Hold(0, hold)
    await held.begin()
    with pytest.raises(SubnetHeldError) as refusal:
        PORT_WRITES[write](held.world, held.port)
    assert "at port 'In' of subnet place 'Level' on net" in str(refusal.value)
    assert held.said() in str(refusal.value)
    assert held.work.place("In").tokens == [1], "nothing changed"
    await held.end()
    PORT_WRITES[write](held.world, held.port)
    assert held.work.place("In").tokens == [1, 7, 9], "the firing's token, then the write's"


@pytest.mark.asyncio
@pytest.mark.parametrize("hold", HOLDS)
@pytest.mark.parametrize("depth", DEPTHS.values(), ids=DEPTHS.keys())
async def test_a_read_goes_ahead_while_it_is_held(depth, hold):
    held = Hold(depth, hold)
    await held.begin()
    assert held.work.place("In").tokens == [1] and NetOperations.firings_in_flight(held.work) == ()
    assert NetJson.save(held.work)["marking"]["In"] == [1]
    with pytest.raises(SubnetHeldError):
        await NetOperations.step(held.work)
    await held.end()


def gated(gate: threading.Event) -> Callable[[int], int]:
    def function(x: int) -> int:
        assert gate.wait(5), "the test never opened the gate"
        return x
    return function


@pytest.mark.asyncio
@pytest.mark.parametrize("hold", HOLDS)
@pytest.mark.parametrize("lands", ["a wait", "a catch-up", "the deep cancel"])
async def test_a_firing_the_subnet_had_in_flight_when_the_hold_began_still_lands(lands, hold):
    """Its own firing is no act from outside: a wait on the subnet's own handle lands it,
    while a step and a catch-up there are refused, and so do the net around's catch-up and its
    ``cancel_in_flight``, which lands what has returned before it cancels the rest."""
    held = Hold(0, hold)
    inner = threading.Event()
    level = NetOperations.build([
        Place("In", int, [1], port=True), Place("Out", int, port=True),
        Transition("Go", gated(inner), inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")]),
    ], exposed=True)
    world = NetOperations.build([
        Place("Door", int, [7]), SubnetPlace("Level", level),
        Transition("Enter", gated(held.gate), inputs=[Arcs.take("x", "Door")],
                   outputs=[Arcs.output("y", Port("Level", "In"))], waits_for_launch=held.reserved),
    ], exposed=True)
    walking = await NetOperations.fire(level, "Go")
    assert level.in_flight == {"Go"}
    await NetOperations.fire(world, "Enter")
    with pytest.raises(SubnetHeldError):
        await NetOperations.step(level)
    inner.set()
    if lands == "a wait":
        await NetOperations.wait(level, [walking])
    elif lands == "a catch-up":
        while walking.outcome is None:
            await NetOperations.until_returned(level)
            with pytest.raises(SubnetHeldError):
                await NetOperations.catch_up(level)
            await NetOperations.catch_up(world)
    else:
        await NetOperations.until_returned(level)
        await NetOperations.cancel_in_flight(world)
    assert walking.outcome is not None and walking.outcome.landed and level.place("Out").tokens == [1]
    standing_hold = {} if lands == "the deep cancel" else {"Level": "Enter"}
    assert NestedNets.held_subnets(world) == standing_hold
    held.gate.set()


@pytest.mark.asyncio
@pytest.mark.parametrize("hold", HOLDS)
async def test_a_deep_cancel_from_the_net_around_goes_through(hold):
    """``cancel_in_flight`` on the net around cancels the holding firing and the
    subnet's own reservation alike, and lets the subnet go."""
    held = Hold(0, hold)
    reservation = await NetOperations.fire(held.work, "Wait")
    await held.begin()
    with pytest.raises(SubnetHeldError):
        await NetOperations.cancel_in_flight(held.work)
    cancelled = await NetOperations.cancel_in_flight(held.world)
    assert {(firing.transition, firing.id) for firing in cancelled} == {("Enter", 1), ("Wait", reservation.id)}
    assert NestedNets.held_subnets(held.world) == {} and NetOperations.firings_reserved(held.work) == ()
    assert held.work.place("Spare").tokens == [5] and held.world.place("Door").tokens == [7], "put back"
    held.gate.set()
    if not held.reserved:
        # Its function, called or not, was abandoned: the net launches once it has returned.
        await asyncio.wait_for(NetOperations.until_returned(held.world), 5)
    await NetOperations.step(held.work)


@pytest.mark.asyncio
async def test_the_holding_firings_arcs_and_transition_function_work_at_the_port():
    """The firing that holds the subnet takes a carrier at its port and, through its
    reach, writes into the net that carrier holds, while the subnet is held still."""
    gate = threading.Event()
    cargo = NetOperations.build([Place("Hold", int, [1])], exposed=True)
    level = NetOperations.build([
        Place("Bay", Net, [cargo], nested=True, port=True), Place("Back", Net, nested=True, port=True),
    ], exposed=True)
    seen: list[Any] = []

    def unload(crate: Net) -> PassOn:
        assert gate.wait(5), "the test never opened the gate"
        seen.append(NestedNets.put(crate, "Hold", [2]))
        return PassOn(crate)

    world = NetOperations.build([
        SubnetPlace("Level", level),
        Transition(
            "Unload", unload,
            inputs=[Arcs.take("crate", Port("Level", "Bay"), reaches=["Hold"])],
            outputs=[Arcs.output("crate", Port("Level", "Back"), passes_on="crate")],
        ),
    ], exposed=True)
    unloading = await NetOperations.fire(world, "Unload")
    with pytest.raises(SubnetHeldError):
        NestedNets.put(level, "Bay", [NetOperations.build([Place("Hold", int)], exposed=True)])
    gate.set()
    await NetOperations.wait(world, [unloading])
    assert unloading.outcome is not None and unloading.outcome.landed, unloading.outcome
    assert seen and cargo.place("Hold").tokens == [1, 2]
    assert level.place("Back").tokens == [cargo] and level.place("Bay").tokens == []


@pytest.mark.asyncio
async def test_a_reserved_port_hold_keeps_outer_waiting_for_launch_when_inner_is_enabled_or_timed():
    import datetime
    from petritype import Clock, RunContext, Runner, Timings

    nine = datetime.datetime(2026, 12, 14, 9, 0, tzinfo=datetime.timezone.utc)
    level = NetOperations.build(
        [
            Place("In", int, [1], port=True),
            Place("Out", int, port=True),
            Transition(
                "Tick",
                lambda x: x,
                inputs=[Arcs.take("x", "In")],
                outputs=[Arcs.output("y", "Out")],
                inline=True,
                timing=Timings.after(datetime.timedelta(seconds=5)),
            ),
        ],
        exposed=True,
    )
    world = NetOperations.build(
        [
            Place("Door", int, [7]),
            SubnetPlace("Level", level),
            Transition(
                "Enter",
                lambda x: x,
                inputs=[Arcs.take("x", "Door")],
                outputs=[Arcs.output("y", Port("Level", "In"))],
                inline=True,
                waits_for_launch=True,
            ),
        ],
        clock=Clock.simulated(nine, rate=0),
        exposed=True,
    )
    hold = await NetOperations.fire(world, "Enter")
    assert hold is not None and hold.reserved
    assert await NetOperations.fire(world) is None
    summary = await Runner.run(RunContext(world, strict=True))
    assert not summary.quiesced
    assert isinstance(summary.waiting, LaunchWaiting) and summary.waiting.transition == "Enter"
    assert level.place("Out").tokens == []
