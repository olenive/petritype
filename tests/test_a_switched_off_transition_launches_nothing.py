"""A switched-off transition launches nothing (rules/firing.md 8).

A launch of a firing reserved whose transition is switched off is refused, by every
path: the program's launch of the oldest or one named by id, a ``Launch`` given as
input, a ``launch`` control's press, a launch addressed to a net inside. The refusal is
the ``NotEnabledError`` a named fire of a switched-off transition meets, and nothing
changes: the firing stays reserved, holding its tokens and its room, counted against
the auto-concurrency. It comes after ``NotReservedError`` and before
``WaitingForThreadError``, on both paths. Switched on again, the firing launches as if
nothing had happened, and a cancel fails it while it is off as while it is on.

Every transition function that must be held open waits on a gate the test opens.
"""

import asyncio
import threading

import pytest

from petritype import (
    Arcs, ControlSpec, Counts, FiringCounts, FiringInfo, Launch, Net, NetOperations, NotReservedError, PassOn, Place,
    RunContext, Runner, SubnetPlace, Transition, apply_control,
)
from petritype.core.events import Failed, Launched
from petritype.core.net_components import (
    EnablingDegrees, FunctionStillRunningError, NotEnabledError, PlaceLimits, WaitingForThreadError,
)
from firing_helpers import refusals_told


class Gate:
    """A transition function on a thread that waits until the test opens the gate."""

    def __init__(self) -> None:
        self.entered = threading.Event()
        self.open = threading.Event()

    def function(self, job: str) -> str:
        self.entered.set()
        assert self.open.wait(5), "the test never opened the gate"
        return job


def load(pots: list[str], firing: FiringInfo) -> list[PassOn[str]]:
    """Each pot passed on, the launch value noted on the firing."""
    firing.note(repr(firing.launch_value))
    return [PassOn(pot) for pot in pots]


def kiln(pots: tuple[str, ...] = ("g1", "g2", "g3", "g4"), *nodes: Place | Transition) -> Net:
    """``Load`` takes two pots from ``Greenware`` into the ``Kiln``, which holds three at
    most, and waits for its launch, two firings at most at a time; ``nodes`` beside."""
    return NetOperations.build([
        Place("Greenware", str, list(pots)), Place("Kiln", str, capacity=3), *nodes,
        Transition("Load", load, inputs=[Arcs.take("pots", "Greenware", list_of=2)],
                   outputs=[Arcs.output("loaded", "Kiln", passes_on="pots")],
                   waits_for_launch=True, auto_concurrency=2),
    ], record_events=True)


def events(net: Net, *kinds: type) -> list:
    return [event for event in net.drain_events() if not kinds or isinstance(event, kinds)]


def stands(net: Net, firing: int) -> None:
    """The reservation stands as it was: reserved, its pots out of ``Greenware``, its
    room in the ``Kiln``, counted against the auto-concurrency, nothing told."""
    [reserved] = NetOperations.firings_reserved(net)
    assert (reserved.firing, reserved.room_reserved) == (firing, (("Kiln", 2),))
    assert net.place("Greenware").tokens == ["g3", "g4"]
    assert PlaceLimits.holding(net, "Kiln").coming == 2
    assert EnablingDegrees.room(net, net.transition_named("Load")) == 1
    assert FiringCounts.of_net(net) == Counts(reserved=1, launched=0, landed=0, failed=0)
    assert events(net) == []


@pytest.mark.parametrize("named", ["transition", "firing"])
def test_a_launch_of_a_reservation_switched_off_is_refused_as_a_fire_of_it_and_the_reservation_stands(named):
    net = kiln()

    async def go():
        reserved = await NetOperations.fire(net, "Load")
        NetOperations.switch_off(net, "Load")
        events(net)
        with pytest.raises(NotEnabledError) as refused:
            if named == "transition":
                await NetOperations.launch(net, "Load", value=1)
            else:
                await NetOperations.launch(net, firing=reserved.id, value=1)
        act = "launching 'Load'" if named == "transition" else f"launching firing {reserved.id}"
        assert str(refused.value) == (
            f"{act} is refused: transition 'Load' is not enabled: switched off; its firing {reserved.id} stays reserved"
        )
        assert (refused.value.transition, refused.value.act) == ("Load", act)
        with pytest.raises(NotEnabledError, match="switched off$"):
            await NetOperations.fire(net, "Load")
        assert reserved.reserved
        stands(net, reserved.id)

    asyncio.run(go())


def test_switched_on_again_the_firing_launches_as_if_nothing_had_happened():
    net = kiln()

    async def go():
        reserved = await NetOperations.fire(net, "Load")
        NetOperations.switch_off(net, "Load")
        with pytest.raises(NotEnabledError):
            await NetOperations.launch(net, "Load")
        NetOperations.switch_on(net, "Load")
        events(net)
        launched = await NetOperations.launch(net, "Load", value=3, wait=True)
        assert launched is reserved and launched.outcome is not None and launched.outcome.landed
        assert launched.outcome.note == "3", "handed the value of the launch"
        assert net.place("Kiln").tokens == ["g1", "g2"] and net.place("Greenware").tokens == ["g3", "g4"]
        [told] = events(net, Launched)
        assert (told.firing, told.tokens, told.launch_value) == (reserved.id, None, 3)
        assert FiringCounts.of_net(net) == Counts(reserved=1, launched=1, landed=1, failed=0)

    asyncio.run(go())


def test_a_reservation_switched_off_fails_when_the_net_s_firings_are_cancelled():
    net = kiln()

    async def go():
        reserved = await NetOperations.fire(net, "Load")
        NetOperations.switch_off(net, "Load")
        with pytest.raises(NotEnabledError):
            await NetOperations.launch(net, "Load")
        events(net)
        assert await NetOperations.cancel_in_flight(net) == [reserved]
        assert reserved.outcome is not None and reserved.outcome.kind == "cancelled"
        [failed] = events(net)
        assert isinstance(failed, Failed) and failed.kind == "cancelled"
        assert net.place("Greenware").tokens == ["g1", "g2", "g3", "g4"]

    asyncio.run(go())


def test_a_launch_given_as_input_or_by_a_launch_control_is_refused_while_switched_off(caplog):
    net = kiln()

    async def go():
        reserved = await NetOperations.fire(net, "Load")
        NetOperations.switch_off(net, "Load")
        events(net)
        inbox: asyncio.Queue = asyncio.Queue()
        ctx = RunContext(net, inbox=inbox)
        inbox.put_nowait(Launch("Load", 2))
        inbox.put_nowait(Launch(firing=reserved.id))
        assert Runner.drain_inbox(ctx) == 0 and ctx.n_launched == 0, "both refused, and dropped"
        assert caplog.text.count("transition 'Load' is not enabled: switched off; its firing 1 stays reserved") == 2
        command = apply_control(ctx, ControlSpec.launch("Load", "Launch Load"), None)
        assert command == Launch("Load", None)
        assert Runner.drain_inbox(ctx) == 0, "a launch control's press is refused alike"
        strict = RunContext(net, inbox=inbox, strict=True)
        inbox.put_nowait(Launch(firing=reserved.id))
        with pytest.raises(NotEnabledError, match="switched off; its firing 1 stays reserved"):
            Runner.drain_inbox(strict)
        assert [type(each) for each in refusals_told(net)] == [NotEnabledError] * 4
        stands(net, reserved.id)

    asyncio.run(go())


def test_a_launch_addressed_to_a_net_inside_is_refused_while_its_transition_there_is_switched_off():
    carried, office = kiln(), NetOperations.build([
        Place("Greenware", str, ["g1", "g2", "g3", "g4"]), Place("Kiln", str, capacity=3),
        Transition("Load", load, inputs=[Arcs.take("pots", "Greenware", list_of=2)],
                   outputs=[Arcs.output("loaded", "Kiln", passes_on="pots")], waits_for_launch=True),
    ], exposed=True)
    outer = NetOperations.build([Place("Inside", Net, [carried], nested=True), SubnetPlace("Office", office)])

    async def go():
        first = await NetOperations.fire(outer)
        second = await NetOperations.fire(outer)
        assert first is not None and second is not None and first.reserved and second.reserved
        [token_net] = outer.place("Inside").tokens
        subnet = outer.subnet("Office")
        for inner in (token_net, subnet):
            NetOperations.switch_off(inner, "Load")
        with pytest.raises(NotEnabledError, match="switched off"):
            await NetOperations.launch(token_net, "Load")
        with pytest.raises(NotEnabledError, match="switched off"):
            await NetOperations.launch(subnet, firing=second.id)
        assert first.reserved and second.reserved
        NetOperations.switch_on(token_net, "Load")
        assert await NetOperations.launch(token_net, "Load", wait=True) is first
        assert first.outcome is not None and first.outcome.landed

    asyncio.run(go())


@pytest.mark.parametrize("named", ["transition", "firing"])
def test_a_launch_refused_as_switched_off_comes_after_not_reserved_and_before_waiting_for_a_thread(named):
    gate = Gate()
    net = kiln(
        ("g1", "g2"), Place("Jobs", str, ["j"]), Place("Done", str),
        Transition("Work", gate.function, inputs=[Arcs.take("job", "Jobs")], outputs=[Arcs.output("out", "Done")]),
    )

    def launch(firing: int, **settings):
        if named == "transition":
            return NetOperations.launch(net, "Load", **settings)
        return NetOperations.launch(net, firing=firing, **settings)

    async def go():
        NetOperations.switch_off(net, "Load")
        with pytest.raises(NotReservedError):
            await launch(1)
        NetOperations.switch_on(net, "Load")
        reserved = await NetOperations.fire(net, "Load")
        await NetOperations.fire(net, "Work", threads=1)
        assert gate.entered.wait(5)
        with pytest.raises(WaitingForThreadError):
            await launch(reserved.id, threads=1)
        NetOperations.switch_off(net, "Load")
        with pytest.raises(NotEnabledError, match="switched off"):
            await launch(reserved.id, threads=1)
        gate.open.set()
        while NetOperations.firings_in_flight(net):
            await NetOperations.until_returned(net)
            await NetOperations.catch_up(net)
        assert NetOperations.firings_reserved(net)[0].firing == reserved.id

    asyncio.run(go())


@pytest.mark.parametrize("named", ["transition", "firing"])
def test_a_function_still_running_refuses_a_launch_before_its_switch_does(named):
    gate = Gate()
    worker = NetOperations.build([
        Place("Jobs", str, ["j"]), Place("Done", str),
        Transition("Work", gate.function, inputs=[Arcs.take("job", "Jobs")], outputs=[Arcs.output("out", "Done")]),
    ])
    net = kiln(("g1", "g2"), Place("Workers", Net, [worker], nested=True, stepping="passive"))

    async def go():
        reserved = await NetOperations.fire(net, "Load")
        NetOperations.switch_off(net, "Load")
        await NetOperations.fire(worker, "Work")
        assert gate.entered.wait(5)
        await NetOperations.cancel_in_flight(worker)  # its function runs on, abandoned
        with pytest.raises(FunctionStillRunningError):
            if named == "transition":
                await NetOperations.launch(net, "Load")
            else:
                await NetOperations.launch(net, firing=reserved.id)
        gate.open.set()

    asyncio.run(go())
