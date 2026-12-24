"""A firing reserved whose cancel was asked, and that has not ended, never launches: it ends
as cancelled at the first call that lands once its net is let go (rules/firing.md 23). So what
a net waits for passes over it, to the next kind that holds (rules/time.md 20), in the
library, at a run's end and on the wire. It stays listed, saying ``cancel_asked``.

No test waits by time: the clocks stand still, and a function waits at a gate."""

import asyncio
import threading
from typing import Any

import pytest

from petritype import (
    Arcs, Clock, ClockWaiting, ExecutionMode, FreeTokenWaiting, HeldWaiting, LaunchWaiting, Net, NetOperations, Place, SwitchWaiting,
    Timings, Transition, petri_net,
)
from tests.test_a_cancel_waits_for_the_net_an_abandoned_function_keeps import MINUTE, MOVES, NINE, City, fired, how
from tests.test_a_firing_says_whether_its_cancel_was_asked import cancelled_with_a_turn, listed, parked
from tests.test_a_run_launches_nothing_while_a_firing_holds_its_net import BY_ITS_TOKEN, MODES, jobs, looks, running
from tests.test_a_run_launches_nothing_while_a_firing_holds_its_net import City as Held
from tests.test_a_wait_that_failed_at_a_parameter_ends_its_firing_whatever_call_comes_next import close
from tests.test_runner_owner import result
from tests.test_the_wire_tells_the_clock import STILL, loaded


def declined(x: int) -> None:
    raise ValueError("declined")


def takes(name: str, place: str, function: Any = lambda x: None, **declared: Any) -> list[Any]:
    return [Place(place, int, [1]), Transition(name, function, inputs=[Arcs.take("x", place)], inline=True, **declared)]


def beside_it(what: str) -> list[Any]:
    return {
        "nothing": [],
        "the clock": takes("Ring", "Bells", timing=Timings.after(MINUTE)),
        "a switch": takes("Charge", "Orders", declined, tries=2, wait_between_tries=Timings.after(MINUTE)),
        "a launch": takes("Load", "Loads", waits_for_launch=True),
    }[what]


def yard(beside: str) -> list[Any]:
    """``Park``, in flight, ``Hold``, which waits for its launch, and what waits ``beside`` it."""
    return [*parked(), *takes("Hold", "Bays", waits_for_launch=True), *beside_it(beside)]


@pytest.mark.parametrize("beside, kind", [("nothing", None), ("the clock", ClockWaiting)])
def test_the_next_kind_that_holds_answers(beside: str, kind: Any):
    """``Hold``, reserved in ``depot``, which the abandoned function of ``Move`` keeps."""
    async def go() -> None:
        gate, depot = threading.Event(), NetOperations.build(takes("Hold", "Bays", waits_for_launch=True), exposed=True)
        net = NetOperations.build([
            Place("Depots", Net, [depot], nested=True, stepping="passive"),
            Transition("Move", lambda depot: gate.wait(5) and None, inputs=[Arcs.read("depot", "Depots")]), *beside_it(beside),
        ], exposed=True, clock=Clock.simulated(NINE))
        try:
            hold = await fired(depot, "Hold")
            await fired(net, "Move")
            NetOperations.switch_off(net, "Move")
            waiting: Any = NetOperations.waiting(net)
            assert isinstance(waiting, LaunchWaiting) and waiting.firing == hold.id
            await NetOperations.cancel_in_flight(net)
            assert listed(depot) == {"Hold": True} and hold.reserved and how(hold) is None
            found = NetOperations.waiting(net)
            if kind is None:
                assert found is None
            else:
                assert isinstance(found, kind) and (found.transition, found.at) == ("Ring", NINE + MINUTE)
        finally:
            gate.set()

    asyncio.run(go())


def test_a_later_reservation_whose_cancel_was_not_asked_is_the_one_named():
    async def go() -> None:
        net = NetOperations.build(yard("a launch"), exposed=True, clock=Clock.simulated(NINE))
        hold = await fired(net, "Hold")
        await fired(net, "Park")

        async def reserve() -> tuple[Any, Any, dict[str, bool]]:
            load = await fired(net, "Load")
            return load, NetOperations.waiting(net), listed(net)

        load, waiting, firings = await cancelled_with_a_turn(net, reserve)
        assert firings == {"Hold": True, "Load": False}
        assert isinstance(waiting, LaunchWaiting) and (waiting.firing, waiting.transition) == (load.id, "Load")
        assert how(hold) == "cancelled"

    asyncio.run(go())


def test_in_a_net_an_abandoned_function_keeps_the_holder_is_named():
    """And the net around says nothing of a launch."""
    async def go() -> None:
        city = City(MOVES[0], "reserved")
        for transition in ("Ring", "Move"):
            NetOperations.switch_off(city.net, transition)
        NetOperations.switch_on(city.net, "Move")
        try:
            move, charge = await city.begun()
            assert isinstance(NetOperations.waiting(city.net), LaunchWaiting)
            await NetOperations.cancel_in_flight(city.net)
            assert listed(city.depot) == {"Charge": True} and how(charge) is None
            waiting = NetOperations.waiting(city.depot)
            assert isinstance(waiting, HeldWaiting) and waiting.token is None
            assert (waiting.holder.firing, waiting.holder.state) == (move.id, "keeps")
            assert isinstance(NetOperations.waiting(city.net), FreeTokenWaiting), "the van, which Move would take again"
        finally:
            city.gate.set()

    asyncio.run(go())


@MODES
def test_a_run_that_ends_at_its_instant_names_no_launch(mode: ExecutionMode):
    async def go() -> None:
        city = Held(BY_ITS_TOKEN[0], *jobs(), *takes("Hold", "Bays", waits_for_launch=True), rate=1,
                    switched_off_when_failed=True)
        hold = await fired(city.ran, "Hold")
        run = running(city.ran, mode, NINE + MINUTE)
        try:
            [move] = await city.held(run)
            await NetOperations.cancel_in_flight(city.net)
            await looks()
            city.source.move_on(MINUTE)
            summary = await asyncio.wait_for(run, 5)
            assert listed(city.ran) == {"Hold": True} and hold.reserved
            assert isinstance(summary.waiting, HeldWaiting) and summary.waiting.token is None
            assert (summary.waiting.holder.firing, summary.waiting.holder.state) == (move.id, "keeps")
        finally:
            city.gate.set()

    asyncio.run(go())


@pytest.mark.asyncio
async def test_the_wire_lists_it_and_says_what_the_net_waits_for_then():
    nets = []

    @petri_net(name="yard")
    def factory() -> Net:
        nets.append(NetOperations.build(yard("a switch"), exposed=True))
        return nets[-1]

    h = await loaded(factory, clock=STILL, net="yard")
    NetOperations.switch_off(nets[0], "Charge")
    for name in ("Hold", "Park"):
        await h.send("fire", {"transition": name}, land=False)
    assert result(await h.send("get_state", land=False))["waiting"]["kind"] == "launch"

    async def meanwhile() -> dict:
        NetOperations.switch_on(nets[0], "Charge")
        charge = await fired(nets[0], "Charge")
        NetOperations.switch_off(nets[0], "Charge")
        assert charge.between_tries and isinstance(NetOperations.waiting(nets[0]), SwitchWaiting)
        return result(await h.send("get_state", land=False))

    state = await cancelled_with_a_turn(nets[0], meanwhile)
    assert state["waiting"]["kind"] == "switch" and state["waiting"]["transition"] == "Charge"
    assert [each["cancel_asked"] for each in state["transitions"]["Hold"]["reserved"]] == [True]
    close(h)
