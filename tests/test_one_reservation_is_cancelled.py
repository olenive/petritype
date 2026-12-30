"""One firing reserved is cancelled (rules/firing.md 9).

``NetOperations.cancel`` names what it cancels as ``launch`` names what it launches:
the oldest reserved of a transition, or one by its firing id, on the net it is in. The
firing fails as cancelled, exactly as each reservation fails when all of a net's
firings are cancelled: its tokens go back with their ids where they stood, the room it
held is free, it counts as failed, ``Failed`` is told; the handle is handed back. It
works whether its transition is switched on or off. It is refused as a launch is in
the like case, and nothing changes; what keeps a transition function from starting
does not refuse it. A firing in flight is not cancelled this way. The runtime's
``Cancel`` and a ``cancel`` control do the same.

Every transition function that must be held open waits on a gate the test opens.
"""

import asyncio
import threading

import pytest

from petritype import (
    Arcs, Cancel, ControlSpec, Counts, ExecutionMode, FiringCounts, LaunchWaiting, Net, NetOperations, NotReservedError,
    PassOn, Place, RunContext, Runner, SubnetPlace, Transition, apply_control,
)
from petritype.core.events import Failed, Landed, Nested, Reserved
from petritype.core.net_components import (
    FunctionStillRunningError, HeldByFiringError, NetHeldError, NotEnabledError, PlaceLimits, UnknownTransitionError,
    WaitingForThreadError,
)
from petritype.runtime import CONTROL_ACTIONS


class Gate:
    """A transition function on a thread that waits until the test opens the gate."""

    def __init__(self) -> None:
        self.entered = threading.Event()
        self.open = threading.Event()

    def function(self, job: str) -> str:
        self.entered.set()
        assert self.open.wait(5), "the test never opened the gate"
        return job

    def move(self, crate: Net) -> PassOn:
        self.entered.set()
        assert self.open.wait(5), "the test never opened the gate"
        return PassOn(crate)


def load(pots: list[str]) -> list[PassOn[str]]:
    return [PassOn(pot) for pot in pots]


def kiln(capacity: int = 3, *nodes: Place | Transition, **settings) -> Net:
    """``Load`` takes two pots from ``Greenware`` into the ``Kiln``, which holds
    ``capacity`` at most, and waits for its launch, two firings at most at a time;
    ``Sell`` takes a pot from the ``Shelf`` as it is chosen; ``nodes`` beside."""
    return NetOperations.build([
        Place("Greenware", str, ["g1", "g2", "g3", "g4"]), Place("Kiln", str, capacity=capacity),
        Place("Shelf", str, ["s1"]), Place("Sold", str), *nodes,
        Transition("Load", load, inputs=[Arcs.take("pots", "Greenware", list_of=2)],
                   outputs=[Arcs.output("loaded", "Kiln", passes_on="pots")], waits_for_launch=True,
                   auto_concurrency=2),
        Transition("Sell", lambda pot: pot, inputs=[Arcs.take("pot", "Shelf")], outputs=[Arcs.output("out", "Sold")]),
    ], record_events=True, **settings)


def events(net: Net, *kinds: type) -> list:
    return [event for event in net.drain_events() if not kinds or isinstance(event, kinds)]


async def settle(net: Net) -> None:
    while NetOperations.firings_in_flight(net):
        await NetOperations.until_returned(net)
        await NetOperations.catch_up(net)


# --- the cancel ----------------------------------------------------------------------------------


@pytest.mark.parametrize("switched_on", [True, False])
def test_a_cancel_fails_the_oldest_reservation_as_a_cancellation_of_all_does_and_hands_it_back(switched_on):
    net = kiln()

    async def go():
        first = await NetOperations.fire(net, "Load")
        [reserved] = events(net, Reserved)
        with pytest.raises(NotEnabledError, match="no room"):
            await NetOperations.fire(net, "Load")
        if not switched_on:
            NetOperations.switch_off(net, "Load")
        events(net)
        cancelled = await NetOperations.cancel(net, "Load")
        assert cancelled is first and not first.reserved
        assert first.outcome is not None and (first.outcome.landed, first.outcome.kind) == (False, "cancelled")
        [failed] = events(net)
        assert isinstance(failed, Failed) and (failed.firing, failed.kind, failed.abandoned) == (first.id, "cancelled", False)
        assert [(token.arc, token.place, token.id) for token in failed.put_back] == [
            (token.arc, token.place, token.id) for token in reserved.tokens
        ], "its tokens back with their ids"
        assert net.place("Greenware").tokens == ["g1", "g2", "g3", "g4"], "where they stood"
        assert PlaceLimits.holding(net, "Kiln").coming == 0, "the room it held is free"
        assert FiringCounts.of_net(net) == Counts(reserved=1, launched=0, landed=0, failed=1)
        assert NetOperations.firings_reserved(net) == ()
        NetOperations.switch_on(net, "Load")
        again = await NetOperations.fire(net, "Load")
        assert again.reserved and again.id != first.id, "the room is there to be reserved again"

    asyncio.run(go())


def test_a_cancel_fails_as_a_cancellation_of_all_the_net_s_firings_fails_the_same_reservation():
    async def ended(how: str) -> tuple:
        net = kiln()
        await NetOperations.fire(net, "Load")
        events(net)
        if how == "one":
            await NetOperations.cancel(net, "Load")
        else:
            await NetOperations.cancel_in_flight(net)
        [failed] = events(net)
        return (
            failed, net.place("Greenware").tokens,
            PlaceLimits.holding(net, "Greenware"), PlaceLimits.holding(net, "Kiln"), FiringCounts.of_net(net),
        )

    async def go():
        assert await ended("one") == await ended("all")

    asyncio.run(go())


def test_a_cancel_by_firing_id_fails_that_reservation_and_leaves_the_others_standing():
    net = kiln(capacity=4)

    async def go():
        first = await NetOperations.fire(net, "Load")
        second = await NetOperations.fire(net, "Load")
        assert net.place("Greenware").tokens == []
        assert await NetOperations.cancel(net, firing=second.id) is second
        assert first.reserved and second.outcome is not None and second.outcome.kind == "cancelled"
        assert net.place("Greenware").tokens == ["g3", "g4"]
        assert [each.firing for each in NetOperations.firings_reserved(net)] == [first.id]
        assert await NetOperations.cancel(net, "Load") is first
        assert net.place("Greenware").tokens == ["g1", "g2", "g3", "g4"]

    asyncio.run(go())


def test_a_cancel_reaches_a_reservation_in_a_net_inside_on_that_net():
    carried, office = kiln(), kiln(exposed=True)
    outer = NetOperations.build([Place("Inside", Net, [carried], nested=True), SubnetPlace("Office", office)],
                                record_events=True)

    async def go():
        first = await NetOperations.fire(outer)
        await NetOperations.fire(outer, wait=True)  # Sell, inside
        second = await NetOperations.fire(outer)
        third = await NetOperations.fire(outer)
        reserved = [each for each in (first, second, third) if each is not None and each.reserved]
        assert [each.transition for each in reserved] == ["Load", "Load"]
        outer.drain_events()
        [token_net] = outer.place("Inside").tokens
        cancelled = await NetOperations.cancel(token_net, "Load")
        assert cancelled is reserved[0] and cancelled.path, "the handle the deep step handed back"
        cancelled = await NetOperations.cancel(outer.subnet("Office"), firing=reserved[1].id)
        assert cancelled is reserved[1]
        failed = [event for event in outer.drain_events() if isinstance(event, Nested) and isinstance(event.event, Failed)]
        assert [each.event.kind for each in failed] == ["cancelled", "cancelled"]
        assert carried.place("Greenware").tokens == office.place("Greenware").tokens == ["g1", "g2", "g3", "g4"]

    asyncio.run(go())


def test_a_cancel_by_transition_fails_the_oldest_reservation():
    net = kiln(capacity=4)

    async def go():
        first = await NetOperations.fire(net, "Load")
        second = await NetOperations.fire(net, "Load")
        assert await NetOperations.cancel(net, "Load") is first
        assert second.reserved and net.place("Greenware").tokens == ["g1", "g2"]

    asyncio.run(go())


def test_a_cancel_first_lands_what_has_returned_as_every_call_that_lands():
    gate = Gate()
    net = kiln(3, Place("Jobs", str, ["j"]), Place("Done", str), Transition(
        "Work", gate.function, inputs=[Arcs.take("job", "Jobs")], outputs=[Arcs.output("out", "Done")],
    ))

    async def go():
        await NetOperations.fire(net, "Load")
        work = await NetOperations.fire(net, "Work")
        gate.open.set()
        await NetOperations.until_returned(net)
        events(net)
        await NetOperations.cancel(net, "Load")
        assert [(type(event).__name__, event.transition) for event in events(net, Landed, Failed)] == [
            ("Landed", "Work"), ("Failed", "Load"),
        ]
        assert work.outcome is not None and work.outcome.landed

    asyncio.run(go())


# --- refused, as a launch is ------------------------------------------------------------------------


def test_a_cancel_is_refused_as_a_launch_is_in_the_like_case_and_nothing_changes():
    gate = Gate()
    net = kiln(3, Place("Jobs", str, ["j"]), Place("Done", str), Transition(
        "Work", gate.function, inputs=[Arcs.take("job", "Jobs")], outputs=[Arcs.output("out", "Done")],
        waits_for_launch=True,
    ))
    label = f"#{net.net_id}"

    async def go():
        with pytest.raises(TypeError, match="a cancel names a transition or a firing"):
            await NetOperations.cancel(net)
        with pytest.raises(TypeError, match="a cancel names a transition or a firing"):
            await NetOperations.cancel(net, "Load", firing=1)
        with pytest.raises(UnknownTransitionError):
            await NetOperations.cancel(net, "Nowhere")
        with pytest.raises(NotReservedError) as nothing:
            await NetOperations.cancel(net, "Load")
        assert str(nothing.value) == (
            f"cancelling 'Load' is refused: transition 'Load' of net '{label}' has no firing reserved; a cancel "
            f"cancels a firing that waits for its launch"
        )
        assert (nothing.value.transition, nothing.value.waits, nothing.value.cancel) == ("Load", True, True)
        with pytest.raises(NotReservedError, match="transition 'Sell' of net .* does not wait for its launch"):
            await NetOperations.cancel(net, "Sell")
        with pytest.raises(NotReservedError) as unknown:
            await NetOperations.cancel(net, firing=7)
        assert str(unknown.value) == (
            f"cancelling firing 7 is refused: firing 7 of net '{label}' is not reserved; a cancel cancels a firing "
            f"that waits for its launch"
        )
        sold = await NetOperations.fire(net, "Sell", wait=True)
        with pytest.raises(NotReservedError, match="is not reserved"):
            await NetOperations.cancel(net, firing=sold.id)
        work = await NetOperations.fire(net, "Work")
        await NetOperations.launch(net, "Work")
        assert gate.entered.wait(5)
        events(net)
        with pytest.raises(NotReservedError, match="is not reserved"):
            await NetOperations.cancel(net, firing=work.id)
        with pytest.raises(NotReservedError, match="has no firing reserved"):
            await NetOperations.cancel(net, "Work")
        assert events(net) == [] and NetOperations.firings_in_flight(net)[0].firing == work.id, "not cancelled"
        gate.open.set()
        await settle(net)
        assert work.outcome is not None and work.outcome.landed

    asyncio.run(go())


def test_a_cancel_in_a_net_a_firing_holds_is_refused_as_a_launch_there_is():
    gate = Gate()
    inner = kiln()
    outer = NetOperations.build([
        Place("Here", Net, [inner], nested=True, stepping="passive"), Place("There", Net, nested=True),
        Transition("Move", gate.move, inputs=[Arcs.take("crate", "Here")],
                   outputs=[Arcs.output("out", "There", passes_on="crate")]),
    ])

    async def go():
        await NetOperations.fire(inner, "Load")
        await NetOperations.fire(outer, "Move")
        with pytest.raises(HeldByFiringError):
            await NetOperations.launch(inner, "Load")
        with pytest.raises(HeldByFiringError, match="cancelling 'Load'"):
            await NetOperations.cancel(inner, "Load")
        assert NetOperations.firings_reserved(inner), "the reservation stands"
        gate.open.set()
        await settle(outer)
        assert (await NetOperations.cancel(inner, "Load")).outcome is not None

    asyncio.run(go())


def test_what_keeps_a_transition_function_from_starting_refuses_a_launch_and_not_a_cancel():
    gate = Gate()
    worker = NetOperations.build([
        Place("Jobs", str, ["j"]), Place("Done", str),
        Transition("Work", gate.function, inputs=[Arcs.take("job", "Jobs")], outputs=[Arcs.output("out", "Done")]),
    ])
    net = kiln(4, Place("Workers", Net, [worker], nested=True, stepping="passive"))

    async def go():
        first = await NetOperations.fire(net, "Load")
        second = await NetOperations.fire(net, "Load")
        await NetOperations.fire(worker, "Work")
        assert gate.entered.wait(5)
        with pytest.raises(WaitingForThreadError):
            await NetOperations.launch(net, "Load", threads=1)
        await NetOperations.cancel_in_flight(worker)  # its function runs on, abandoned
        with pytest.raises(FunctionStillRunningError):
            await NetOperations.launch(net, firing=first.id)
        assert await NetOperations.cancel(net, firing=first.id) is first
        gate.open.set()
        assert second.reserved

    asyncio.run(go())


def test_a_net_held_still_refuses_a_launch_there_and_not_a_cancel():
    gate = Gate()
    inner = kiln(3, Place("Jobs", str, ["j"]), Place("Done", str), Transition(
        "Work", gate.function, inputs=[Arcs.take("job", "Jobs")], outputs=[Arcs.output("out", "Done")],
    ))
    outer = NetOperations.build([
        Place("Here", Net, [inner], nested=True, stepping="passive"), Place("There", Net, nested=True),
        Transition("Move", lambda crate: crate, inputs=[Arcs.take("crate", "Here")], outputs=[Arcs.output("out", "There")]),
    ])

    async def go():
        reserved = await NetOperations.fire(inner, "Load")
        await NetOperations.fire(inner, "Work")
        assert await NetOperations.fire(outer) is None, "Move waits for the token, holding the net inside still"
        with pytest.raises(NetHeldError):
            await NetOperations.launch(inner, "Load")
        assert await NetOperations.cancel(inner, "Load") is reserved
        gate.open.set()
        await settle(inner)

    asyncio.run(go())


# --- the runtime ------------------------------------------------------------------------------------


def test_a_cancel_command_cancels_a_reservation_and_is_refused_as_a_launch_command_is(caplog):
    net = kiln(capacity=4)

    async def go():
        first = await NetOperations.fire(net, "Load")
        second = await NetOperations.fire(net, "Load")
        NetOperations.switch_off(net, "Load")
        inbox: asyncio.Queue = asyncio.Queue()
        ctx = RunContext(net, inbox=inbox)
        inbox.put_nowait(Cancel(firing=second.id))
        inbox.put_nowait(Cancel("Load"))
        assert Runner.drain_inbox(ctx) == 2
        assert [first.outcome.kind, second.outcome.kind] == ["cancelled", "cancelled"]  # type: ignore[union-attr]
        assert net.place("Greenware").tokens == ["g1", "g2", "g3", "g4"]
        inbox.put_nowait(Cancel("Load"))
        inbox.put_nowait(Cancel("Sell"))
        inbox.put_nowait(Cancel("Nowhere"))
        assert Runner.drain_inbox(ctx) == 0, "refused, and dropped"
        assert "cancelling 'Load' is refused: transition 'Load' of net" in caplog.text
        assert "does not wait for its launch" in caplog.text
        strict = RunContext(net, inbox=inbox, strict=True)
        for command, refusal in ((Cancel(firing=99), NotReservedError), (Cancel("Nowhere"), UnknownTransitionError)):
            inbox.put_nowait(command)
            with pytest.raises(refusal):
                Runner.drain_inbox(strict)
        for command in (Cancel(), Cancel("Load", 1)):
            inbox.put_nowait(command)
            with pytest.raises(ValueError, match="a Cancel names a transition or a firing"):
                Runner.drain_inbox(strict)

    asyncio.run(go())


@pytest.mark.parametrize("mode", [ExecutionMode.SEQUENTIAL, ExecutionMode.CONCURRENT])
def test_a_cancel_given_to_a_run_counts_as_failed_and_the_run_goes_on(mode):
    async def go():
        net = kiln()
        await NetOperations.fire(net, "Load")
        inbox: asyncio.Queue = asyncio.Queue()
        inbox.put_nowait(Cancel("Load"))
        summary = await Runner.run(RunContext(net, mode=mode, threads=2, inbox=inbox))
        assert summary.counts == Counts(reserved=2, launched=1, landed=1, failed=1), "Sell, then Load again"
        assert isinstance(summary.waiting, LaunchWaiting) and summary.waiting.transition == "Load"
        assert FiringCounts.of_net(net) == Counts(reserved=3, launched=1, landed=1, failed=1)

    asyncio.run(go())


@pytest.mark.parametrize("kind, config, value", [
    ("button", {}, None), ("toggle", {}, False), ("slider", {"start": 0, "stop": 5}, 2),
    ("select", {"options": ["now"]}, "now"), ("text", {}, "why"),
])
def test_a_cancel_control_of_any_kind_cancels_the_oldest_reservation_of_its_node(kind, config, value):
    control = ControlSpec.cancel("Load", "Cancel Load", kind=kind, config=config)
    assert (control.node, control.kind, control.action) == ("Load", kind, "cancel")
    assert "cancel" in CONTROL_ACTIONS
    net = kiln()

    async def go():
        reserved = await NetOperations.fire(net, "Load")
        ctx = RunContext(net, inbox=asyncio.Queue())
        assert apply_control(ctx, control, value) == Cancel("Load")
        assert Runner.drain_inbox(ctx) == 1
        assert reserved.outcome is not None and reserved.outcome.kind == "cancelled"

    asyncio.run(go())
