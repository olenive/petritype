"""A net that a firing around it holds, with its token or at one of its ports, launches
nothing (rules/nets-inside-nets.md 5, 20). Asked itself, where something is enabled in it, it
waits for that firing: an answer of kind ``held`` with no ``token``, which names the firing
(rules/time.md 20). So does a run on it that ends at its instant, and its state on the wire
(PROTOCOL.md §5).

No test waits by time: a function waits at a gate, and the clocks read a source moved by
hand."""

import asyncio
import threading
from typing import Any

import pytest

from petritype import (
    Arcs, ClockWaiting, ExecutionMode, HeldWaiting, LaunchWaiting, Net, NetOperations, Place, SubnetPlace,
    Timings, Transition, WaitingHolder, petri_net,
)
from tests.test_a_run_launches_nothing_while_a_firing_holds_its_net import (
    BY_ITS_TOKEN, HOLDS, MINUTE, MODES, NINE, City, fired, running,
)
from tests.test_a_wait_that_failed_at_a_parameter_ends_its_firing_whatever_call_comes_next import close
from tests.test_runner_owner import result
from tests.test_the_wire_tells_the_clock import STILL, loaded


def named(net: Net) -> str:
    return f"net '#{net.net_id}'"


@pytest.mark.parametrize("deep", [False, True], ids=["the net held", "a net inside it"])
@pytest.mark.parametrize("reserved", [False, True], ids=["in flight", "reserved"])
@pytest.mark.parametrize("holds", HOLDS)
def test_it_names_the_firing_until_that_lets_go(holds: str, reserved: bool, deep: bool):
    async def go() -> None:
        city = City(holds, deep=deep, reserved=reserved)
        assert NetOperations.waiting(city.ran) is None, "a run on it would launch Work"
        try:
            move = await fired(city.net, "Move")
            state = "reads" if holds == "reads its token" else "reserved" if reserved else "in_flight"
            assert NetOperations.waiting(city.ran) == HeldWaiting(
                words=(
                    f"the net has something enabled and is held by firing {move.id} of transition 'Move' of "
                    f"{named(city.net)}, until it lands{' or is cancelled' if reserved else ''}"
                ),
                token=None, path=(), holder=WaitingHolder(firing=move.id, transition="Move", path=None, state=state),
            )
        finally:
            city.gate.set()
        if reserved:
            await NetOperations.cancel(city.net, "Move")
        else:
            await NetOperations.wait(city.net, [move])
        assert NetOperations.waiting(city.ran) is None

    asyncio.run(go())


@pytest.mark.parametrize("holds", BY_ITS_TOKEN)
def test_it_names_the_abandoned_function_that_keeps_its_token(holds: str):
    async def go() -> None:
        city = City(holds)
        try:
            move = await fired(city.net, "Move")
            await NetOperations.cancel_in_flight(city.net)
            waiting = NetOperations.waiting(city.ran)
            assert isinstance(waiting, HeldWaiting) and waiting.token is None
            assert waiting.holder == WaitingHolder(firing=move.id, transition="Move", path=None, state="keeps")
            assert waiting.words == (
                f"the net has something enabled and is held by the function of firing {move.id} of transition 'Move' of "
                f"{named(city.net)}, abandoned when its firing was cancelled, until it returns"
            )
        finally:
            city.gate.set()

    asyncio.run(go())


def test_what_the_kinds_before_it_say_goes_first_and_nothing_is_said_where_nothing_is_enabled():
    """The order of rules/time.md 20: a firing reserved, and what is due later on the clock."""
    async def asked(*nodes: Any) -> Any:
        city = City("reads its token", Place("Jobs", int, [1]), Place("Bells", int, [1]), *nodes)
        for transition in city.ran.transitions:
            if transition.waits_for_launch:
                await fired(city.ran, transition.name)
        try:
            await fired(city.net, "Move")
            return NetOperations.waiting(city.ran)
        finally:
            city.gate.set()

    def takes(name: str, place: str, **declared: Any) -> Transition:
        return Transition(name, lambda x: None, inputs=[Arcs.take("x", place)], inline=True, **declared)

    async def go() -> None:
        assert await asked() is None
        assert isinstance(await asked(takes("Work", "Jobs")), HeldWaiting)
        assert isinstance(await asked(takes("Work", "Jobs"), takes("Ring", "Bells", waits_for_launch=True)), LaunchWaiting)
        clock = await asked(takes("Work", "Jobs"), takes("Ring", "Bells", timing=Timings.after(MINUTE)))
        assert isinstance(clock, ClockWaiting) and (clock.at, clock.holder) == (NINE + MINUTE, None)

    asyncio.run(go())


@MODES
@pytest.mark.parametrize("holds", HOLDS)
def test_a_run_on_it_that_ends_at_its_instant_names_the_firing(holds: str, mode: ExecutionMode):
    async def go() -> None:
        city = City(holds, rate=1)
        run = running(city.ran, mode, NINE + MINUTE)
        try:
            [move] = await city.held(run)
            city.source.move_on(MINUTE)
            summary = await asyncio.wait_for(run, 5)
        finally:
            city.gate.set()
        assert not summary.quiesced and isinstance(summary.waiting, HeldWaiting)
        assert summary.waiting.token is None and summary.waiting.path == ()
        assert summary.waiting.holder == WaitingHolder(
            firing=move.id, transition="Move", path=None, state="reads" if holds == "reads its token" else "in_flight",
        )
        await NetOperations.wait(city.net, [move])

    asyncio.run(go())


@pytest.mark.asyncio
@pytest.mark.parametrize("further", [False, True], ids=["it carries", "it carries a net around"])
@pytest.mark.parametrize("deep", [False, True], ids=["by the loaded net", "by a net inside"])
async def test_the_state_of_a_net_inside_names_the_firing_and_no_token(deep: bool, further: bool):
    gate, nets = threading.Event(), {}

    @petri_net(name="city")
    def factory() -> Net:
        nets["ran"] = NetOperations.build(
            [Place("Jobs", int, [1]), Transition("Work", lambda job: None, inputs=[Arcs.take("job", "Jobs")])], exposed=True,
        )
        carried = NetOperations.build([SubnetPlace("Yard", nets["ran"])], exposed=True) if further else nets["ran"]
        nets["holds"] = NetOperations.build([
            Place("Depots", Net, [carried], nested=True, stepping="passive"),
            Transition("Move", lambda depot: gate.wait(5) and None, inputs=[Arcs.read("depot", "Depots")]),
        ], exposed=True)
        return NetOperations.build([SubnetPlace("Town", nets["holds"])], exposed=True) if deep else nets["holds"]

    h = await loaded(factory, clock=STILL, net="city")
    ran = str(nets["ran"].net_id)
    try:
        await h.send("fire", None if deep else {"transition": "Move"}, land=False)
        state = result(await h.send("get_state", {"nested_id": ran}, land=False))
    finally:
        gate.set()
    holds = str(nets["holds"].net_id)
    assert state["waiting"] == {
        "kind": "held", "words": state["waiting"]["words"], "path": state["path"], "nested_id": ran,
        "holder": {
            "firing": 1, "transition": "Move", "state": "reads",
            **({"path": [{"place": "Town"}], "nested_id": holds} if deep else {}),
        },
    }
    assert state["waiting"]["words"] == (
        f"the net has something enabled and is held by firing 1 of transition 'Move' of "
        f"{f'the net with nested_id {holds}' if deep else "net 'city'"}, until it lands"
    )
    close(h)
