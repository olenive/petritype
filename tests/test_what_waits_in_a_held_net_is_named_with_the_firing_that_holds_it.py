"""Where something is due in a net a firing holds, taken or read with its token or held at
one of its ports, it waits until that firing lets go, and what the net waits for names it,
since when it has been due and the firing (``ClockWaiting.holder``): a timed transition, a
due try and a deadline between tries alike, in the net around, whatever is in flight, in
the held net asked itself, as a run ends and on the wire (rules/time.md 20, PROTOCOL.md §5).
In the held net asked itself a timed transition is enabled, and the firing that holds the
net then goes before what is due (``HeldWaiting``).
No test sleeps: clocks stand still, and a function on a thread waits at a gate."""

import asyncio
import datetime
import threading
from typing import Any, Optional

import pytest

from petritype import (
    AbandonedFunctions, Arcs, Clock, ClockWaiting, ExecutionMode, HeldWaiting, LaunchWaiting, Net, NetOperations, Place, RunContext,
    Runner, SubnetPlace, Timings, Transition, WaitingHolder, petri_net,
)
from tests.test_runner_owner import result
from tests.test_the_wire_tells_the_clock import STILL, at, loaded
from tests.test_the_wire_tells_what_a_net_waits_for import stopped
from tests.test_what_is_due_in_a_net_a_firing_holds_waits_for_it_to_let_go import (
    BY_ITS_TOKEN, HOLDS, HOW, MINUTE, NINE, Yard, till,
)

DUE = NINE + MINUTE
SINCE = "2026-12-12T09:01:00.000Z"
# Each thing due: what the answer calls it, its firing, and its words.
WHAT = {
    "a try": ("try", 1, f"the next try of firing 1 of transition 'Charge' has been due since {SINCE}"),
    "a timed transition": ("fire", None, f"transition 'Charge' has been due to fire since {SINCE}"),
    "a deadline": ("deadline", 1, f"firing 1 of transition 'Charge' reached its net_time_deadline at {SINCE}"),
}


def state_of(holds: str, how: str) -> str:
    return "reads" if holds.startswith("reads") else "reserved" if how == "reserved" else "in_flight"


def beside(waiting: Any, how: str) -> Any:
    """What the clock's answer is: beside the launch ``Move`` waits for, where reserved."""
    if how == "in flight":
        return waiting
    assert isinstance(waiting, LaunchWaiting) and waiting.transition == "Move"
    return waiting.clock


@HOW
@pytest.mark.parametrize("asked", ["the net around", "the held net"])
@pytest.mark.parametrize("what", list(WHAT))
@pytest.mark.parametrize("holds", HOLDS)
def test_what_is_due_in_a_held_net_is_named_with_its_instant_and_the_firing_that_holds_it(
    holds: str, what: str, asked: str, how: str,
):
    async def go() -> None:
        yard = Yard(holds, what)
        around = asked == "the net around"
        net = yard.net if around else yard.till
        try:
            await yard.held(how, advanced=False)
            before = NetOperations.waiting(net)
            before = before.clock if isinstance(before, LaunchWaiting) else before
            enabled = what == "a timed transition" and not around
            assert before is None or enabled or before.holder is None, "nothing is due yet"
            NetOperations.advance(yard.net)
            found = NetOperations.waiting(net)
            found = beside(found, how) if around else found
            if what == "a deadline" and holds == "holds its port":  # it fails its firing at the next call
                assert found is None or found.what == "try" and found.at == DUE + MINUTE and found.holder is None
                return
            kind, firing, words = WHAT[what]
            holder = WaitingHolder(firing=1, transition="Move", path=() if around else None, state=state_of(holds, how))
            if enabled:
                assert isinstance(found, HeldWaiting) and (found.token, found.holder) == (None, holder) and before == found
                return
            assert isinstance(found, ClockWaiting)
            assert (found.at, found.what, found.transition, found.firing) == (DUE, kind, "Charge", firing)
            assert found.holder == holder
            until = "until it lands" + (" or is cancelled" if how == "reserved" else "")
            said = f"waits for the clock: {words}, its net held by firing 1 of transition 'Move' of net " \
                   f"'#{yard.net.net_id}', {until}"
            assert found.words.startswith(said) and (around or found.words == said)
            steps = [step.place for step in found.path]
            assert steps == ([] if not around else ["Desk"] if holds == "holds its port" else ["Desk", "Bay"]
                             if holds.endswith("port") else ["Bay"])
        finally:
            yard.gate.set()
        await yard.let_go(how)
        found = NetOperations.waiting(net)
        assert found is None or found.kind != "clock" or found.holder is None

    asyncio.run(go())


@pytest.mark.parametrize("holds", BY_ITS_TOKEN)
def test_a_deadline_is_named_with_the_abandoned_function_that_keeps_the_token(holds: str):
    async def go() -> None:
        yard = Yard(holds, "a deadline", real_time_limit=1)
        try:
            await yard.held("in flight")
            yard.source.move_on(datetime.timedelta(seconds=1))
            await NetOperations.catch_up(yard.net)
            found = NetOperations.waiting(yard.till)
            assert isinstance(found, ClockWaiting) and found.holder is not None
            assert (found.what, found.holder.firing, found.holder.state) == ("deadline", 1, "keeps")
            assert found.words.endswith(
                f"its net held by the function of firing 1 of transition 'Move' of net '#{yard.net.net_id}', abandoned "
                f"when its firing ran out of time, until it returns"
            )
        finally:
            yard.gate.set()
        [record] = AbandonedFunctions.of(yard.net)
        await asyncio.wait_for(AbandonedFunctions.returned(record), 5)

    asyncio.run(go())


def test_a_deadline_of_a_firing_whose_transition_is_switched_off_is_named_so_too():
    async def go() -> None:
        yard = Yard("takes its token", "a deadline")
        await yard.held("reserved", switched_off=True)
        found = NetOperations.waiting(yard.till)
        assert isinstance(found, ClockWaiting) and found.switched_off and found.holder is not None
        assert found.words.startswith(
            f"waits for the clock: firing 1 of transition 'Charge' waits between tries for its transition to be "
            f"switched on, and reached its net_time_deadline at {SINCE}, its net held by firing 1 "
        )

    asyncio.run(go())


@pytest.mark.parametrize("until", [None, NINE + 5 * MINUTE], ids=["no instant", "an instant"])
@pytest.mark.parametrize("mode", list(ExecutionMode))
@pytest.mark.parametrize("what", list(WHAT))
@pytest.mark.parametrize("holds", BY_ITS_TOKEN)
def test_a_run_that_ends_beside_a_reservation_names_what_waits_in_the_net_it_holds(
    holds: str, what: str, mode: ExecutionMode, until: Optional[datetime.datetime],
):
    async def go() -> None:
        yard = Yard(holds, what)
        await yard.held("reserved", advanced=until is None)
        summary = await Runner.run(RunContext(yard.net, mode=mode), until=until)
        assert summary.quiesced is False and summary.waiting == NetOperations.waiting(yard.net)
        found = beside(summary.waiting, "reserved")
        assert (found.at, found.what, found.holder.transition) == (DUE, WHAT[what][0], "Move")

    asyncio.run(go())


def yard_beside(*more: Any, looks: int = 1, what: str = "a timed transition") -> tuple[Net, Net]:
    """A yard on a clock that stands still at nine whose ``Look``, ``looks`` firings of it to
    reserve, reads the till, which has ``what`` due a minute on, with ``more`` beside it."""
    inner = till(what)
    return NetOperations.build([
        Place("Bay", Net, [inner], nested=True, stepping="passive"), Place("Go", int, [1] * looks),
        Transition("Look", lambda **_handed: None, inputs=[Arcs.read("till", "Bay"), Arcs.take("go", "Go")],
                   waits_for_launch=True, auto_concurrency=2),
        *more,
    ], exposed=True, clock=Clock.simulated(NINE)), inner


def ring(seconds: int) -> list[Any]:
    return [
        Place("Bells", int, [1]), Place("Rung", int),
        Transition("Ring", lambda x: x, inputs=[Arcs.take("x", "Bells")], outputs=[Arcs.output("y", "Rung")],
                   inline=True, timing=Timings.after(datetime.timedelta(seconds=seconds))),
    ]


def test_what_waits_in_a_held_net_goes_before_what_is_due_later_and_after_what_would_launch():
    async def go() -> None:
        net, _inner = yard_beside(*ring(90))
        await NetOperations.fire(net, "Look")
        waiting = NetOperations.waiting(net)
        assert isinstance(waiting, LaunchWaiting) and waiting.clock is not None
        assert (waiting.clock.transition, waiting.clock.holder) == ("Ring", None), "Charge is held and not yet due"
        NetOperations.advance(net)
        waiting = NetOperations.waiting(net)
        assert isinstance(waiting, LaunchWaiting) and waiting.clock is not None
        assert (waiting.clock.transition, waiting.clock.at) == ("Charge", DUE) and waiting.clock.holder is not None

    asyncio.run(go())

    async def rung() -> None:
        net, inner = yard_beside(*ring(60))
        await NetOperations.fire(net, "Look")
        NetOperations.advance(net)
        assert NetOperations.waiting(net) is None, "Ring launches"
        assert NetOperations.waiting(inner).holder is not None, "the held net says it all the same"

    asyncio.run(rung())


def test_of_two_firings_that_read_the_token_the_first_listed_is_named():
    async def go() -> None:
        net, inner = yard_beside(looks=2)
        for _each in range(2):
            await NetOperations.fire(net, "Look")
        NetOperations.advance(net)
        assert NetOperations.waiting(inner).holder.firing == NetOperations.net_held_by(inner)[0].firing == 1
        await NetOperations.cancel(net, firing=1)
        assert NetOperations.waiting(inner).holder.firing == 2

    asyncio.run(go())


@pytest.mark.parametrize("what", ["a try", "a timed transition"])
def test_a_net_inside_the_held_net_says_it_too(what: str):
    """The till is a subnet of the net whose token is read."""
    async def go() -> None:
        inner = till(what)
        middle = NetOperations.build([SubnetPlace("Till", inner)], exposed=True)
        net = NetOperations.build([
            Place("Bay", Net, [middle], nested=True, stepping="passive"), Place("Go", int, [1]),
            Transition("Look", lambda **_handed: None, inputs=[Arcs.read("till", "Bay"), Arcs.take("go", "Go")],
                       waits_for_launch=True),
        ], exposed=True, clock=Clock.simulated(NINE))
        if what == "a try":
            await NetOperations.fire(inner, "Charge")
        await NetOperations.fire(net, "Look")
        NetOperations.advance(net)
        for each, places in ((inner, []), (middle, ["Till"])):
            found = NetOperations.waiting(each)
            if what == "a try":
                assert isinstance(found, ClockWaiting) and [step.place for step in found.path] == places
            else:  # ``Charge`` is enabled, in the net asked or in one a step of it enters
                assert isinstance(found, HeldWaiting) and found.token is None and found.path == ()
            assert found.holder == WaitingHolder(firing=1, transition="Look", path=None, state="reads")

    asyncio.run(go())


@pytest.mark.parametrize("holds", ["takes its token through a port", "reads its token through a port"])
def test_the_net_a_token_was_reached_in_through_a_port_says_it_too(holds: str):
    """``Desk``, asked itself: the firing is of the net around it, and the till it holds
    was in a place of ``Desk``."""
    async def go() -> None:
        yard = Yard(holds, "a timed transition")
        try:
            await yard.held("in flight")
            found = NetOperations.waiting(yard.net.subnet("Desk"))
            assert isinstance(found, ClockWaiting) and [step.place for step in found.path] == ["Bay"]
            assert found.holder == WaitingHolder(
                firing=1, transition="Move", path=None, state=state_of(holds, "in flight"),
            )
        finally:
            yard.gate.set()
        await yard.let_go("in flight")

    asyncio.run(go())


def test_what_waits_in_a_held_net_goes_before_a_thread_its_holder_has():
    """``Mix``, which has the one thread, reads the net where the next try of ``Bake`` is due
    and needs one."""
    async def go() -> None:
        gate = threading.Event()

        def mix(net: Net) -> None:
            assert gate.wait(5), "the test never opened the gate"

        def burnt(x: int) -> int:
            raise ValueError("burnt")

        inner = NetOperations.build([
            Place("Dough", int, [1]), Place("Bread", int),
            Transition("Bake", burnt, inputs=[Arcs.take("x", "Dough")], outputs=[Arcs.output("y", "Bread")],
                       tries=2, wait_between_tries=Timings.after(MINUTE)),
        ], exposed=True)
        net = NetOperations.build([
            Place("Bay", Net, [inner], nested=True), Transition("Mix", mix, inputs=[Arcs.read("net", "Bay")]),
        ], exposed=True, clock=Clock.simulated(NINE))
        try:
            bake = await NetOperations.fire(inner, "Bake")
            assert bake is not None
            await NetOperations.wait(inner, [bake])
            await NetOperations.fire(net, "Mix", threads=1)
            NetOperations.advance(net)
            found = NetOperations.waiting(inner)
            assert isinstance(found, ClockWaiting) and found.transition == "Bake" and found.holder.transition == "Mix"
        finally:
            gate.set()
        await NetOperations.cancel_in_flight(net)

    asyncio.run(go())


# --- the wire -------------------------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["", "24/7"], ids=["stops", "idles"])
async def test_the_wire_names_the_thing_and_the_firing_in_the_loaded_net_s_state_the_held_net_s_and_as_a_run_stops(
    mode: str,
):
    @petri_net(name="yard", **({"mode": mode} if mode else {}))
    def yard() -> Net:
        return yard_beside()[0]

    h = await loaded(yard, clock=STILL, net="yard")
    await h.send("fire", {"transition": "Look"})
    await h.send("advance", {})
    nested_id = result(await h.send("get_state"))["marking"]["places"]["Bay"]["tokens"][0]["nets"][0]["nested_id"]
    path = [{"place": "Bay", "token": "1", "net": ""}]
    said = f"waits for the clock: transition 'Charge' has been due to fire since {at(60)}, its net held by firing 1 of " \
           f"transition 'Look' of net 'yard', until it lands or is cancelled"
    clock = {
        "kind": "clock", "at": at(60), "what": "fire", "transition": "Charge", "switched_off": False, "path": path,
        "nested_id": nested_id, "holder": {"firing": 1, "transition": "Look", "state": "reads"},
    }
    waiting = {
        "kind": "launch", "words": "firing 1 of transition 'Look' waits for a launch", "firing": 1, "transition": "Look",
        "clock": {**clock, "words": f"{said} (in the net of token 1 of place 'Bay')"},
    }
    assert result(await h.send("get_state"))["waiting"] == waiting
    held = result(await h.send("get_state", {"nested_id": nested_id}))
    assert held["held_by"] == [{"firing": 1, "transition": "Look", "reserved": True}]
    assert held["waiting"] == {
        "kind": "held", "path": path, "nested_id": nested_id, "holder": clock["holder"],
        "words": "the net has something enabled and is held by firing 1 of transition 'Look' of net 'yard', until it "
                 "lands or is cancelled",
    }, "Charge is enabled there, so the firing that holds the net is told first"
    lines = await h.send("start")
    told = next(line["params"] for line in lines if line.get("method") == "idle") if mode else stopped(lines)
    assert told["waiting"] == waiting


@pytest.mark.asyncio
async def test_the_wire_names_a_holder_in_a_net_inside_by_the_way_to_it():
    """The firing that reads the till is of a subnet of the loaded net."""
    @petri_net(name="town")
    def town() -> Net:
        return NetOperations.build([SubnetPlace("Yard", yard_beside()[0])], exposed=True)

    h = await loaded(town, clock=STILL, net="town")
    yard = h.owner._loaded.outer.net.subnet("Yard")
    await NetOperations.fire(yard, "Look")
    await h.send("advance", {})
    [inner] = yard.place("Bay").tokens
    holder = {"firing": 1, "transition": "Look", "state": "reads", "path": [{"place": "Yard"}],
              "nested_id": str(yard.net_id)}
    assert result(await h.send("get_state", {"nested_id": str(inner.net_id)}))["waiting"]["holder"] == holder
    assert result(await h.send("get_state"))["waiting"]["clock"]["holder"] == holder
