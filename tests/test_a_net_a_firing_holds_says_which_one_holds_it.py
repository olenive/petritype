"""A net that a firing around it holds, with its token or at one of its ports, launches
nothing (rules/nets-inside-nets.md 5, 20). Asked itself, where something is enabled in it, it
waits for that firing: an answer of kind ``held`` with no ``token``, which names the firing
(rules/time.md 20). So does a run on it that ends at its instant, and its state on the wire
(PROTOCOL.md §5).

No test waits by time: a function waits at a gate, and the clocks read a source moved by
hand."""

import asyncio
import threading
from typing import Any, Callable

import pytest

from petritype import (
    Arcs, ClockWaiting, ExecutionMode, HeldWaiting, LaunchWaiting, Net, NetOperations, Place, SubnetPlace,
    SwitchWaiting, Timings, Transition, WaitingHolder, petri_net,
)
from tests.test_a_run_launches_nothing_while_a_firing_holds_its_net import (
    BY_ITS_TOKEN, HOLDS, MINUTE, MODES, NINE, City, fired, jobs, looks, running,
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


def takes(name: str, place: str, function: Any = lambda x: None, **declared: Any) -> list[Any]:
    return [Place(place, int, [1]), Transition(name, function, inputs=[Arcs.take("x", place)], inline=True, **declared)]


def declined(x: int) -> None:
    raise ValueError("declined")


def ring(**declared: Any) -> list[Any]:
    return takes("Ring", "Bells", **declared)


def rings_again(minutes: int) -> list[Any]:
    return takes("Ring", "Bells", declined, tries=2, wait_between_tries=Timings.after(minutes * MINUTE))


# What else the net held waits for, and the kind that says so where nothing holds the net.
BESIDE: dict[str, tuple[Callable[[], list[Any]], type]] = {
    "a firing reserved": (lambda: ring(waits_for_launch=True), LaunchWaiting),
    "a transition due later": (lambda: ring(timing=Timings.after(2 * MINUTE)), ClockWaiting),
    "a transition due": (lambda: ring(timing=Timings.after(MINUTE)), ClockWaiting),
    "a try due later": (lambda: rings_again(2), ClockWaiting),
    "a try due": (lambda: rings_again(1), ClockWaiting),
    "a try switched off": (lambda: rings_again(1), SwitchWaiting),
}


async def begun(city: City, beside: str) -> Any:
    """``Ring`` reserved, waiting or between tries in the net held as ``beside`` says, and
    ``Move``, which holds it."""
    if "transition" not in beside:
        await fired(city.ran, "Ring")
    if beside.endswith("switched off"):
        NetOperations.switch_off(city.ran, "Ring")
    return await fired(city.net, "Move")


@pytest.mark.parametrize("holds", HOLDS)
@pytest.mark.parametrize("beside", BESIDE)
def test_the_firing_that_holds_it_goes_before_whatever_else_waits_there(beside: str, holds: str):
    """Nothing in a held net launches, a reservation included, so its holder is the cause."""
    async def go() -> None:
        city = City(holds, *takes("Work", "Jobs"), *BESIDE[beside][0](), rate=0)
        try:
            move = await begun(city, beside)
            if beside.endswith("due"):
                NetOperations.advance(city.net, by=MINUTE)
            waiting = NetOperations.waiting(city.ran)
            assert isinstance(waiting, HeldWaiting) and (waiting.token, waiting.path) == (None, ())
            assert waiting.holder == WaitingHolder(
                firing=move.id, transition="Move", path=None, state="reads" if holds == "reads its token" else "in_flight",
            )
            if beside == "a firing reserved":
                assert [each.transition for each in NetOperations.firings_reserved(city.ran)] == ["Ring"], "still listed"
        finally:
            city.gate.set()

    asyncio.run(go())


@pytest.mark.parametrize("beside", [each for each in BESIDE if "transition" not in each and "reserved" not in each])
def test_with_nothing_enabled_there_what_waits_there_answers(beside: str):
    """The firing that holds the net keeps nothing enabled from launching: what is due says
    who holds the net, and the rest is what it was."""
    async def go() -> None:
        nodes, kind = BESIDE[beside]
        city = City("reads its token", *nodes())
        try:
            await begun(city, beside)
            if beside == "a try due":
                NetOperations.advance(city.net, by=MINUTE)
            waiting: Any = NetOperations.waiting(city.ran)
            assert isinstance(waiting, kind) and waiting.transition == "Ring"
            assert beside != "a try due" or waiting.holder.transition == "Move"
        finally:
            city.gate.set()

    asyncio.run(go())


@pytest.mark.parametrize("below", [False, True], ids=["in the net asked", "in a net inside it"])
@pytest.mark.parametrize("holds", HOLDS)
def test_a_firing_reserved_there_cannot_launch_either_so_the_holder_answers(holds: str, below: bool):
    """Nothing is enabled there, and ``Ring``'s firing still waits for its launch. Once its
    cancel is asked it never launches, and holds nothing back."""
    async def go() -> None:
        city = City(holds, *ring(waits_for_launch=True), deep=below)
        asked = city.depot
        ringing = await fired(city.ran, "Ring")
        waiting = NetOperations.waiting(asked)
        assert isinstance(waiting, LaunchWaiting) and waiting.firing == ringing.id, "while nothing holds it"
        try:
            move = await fired(city.net, "Move")
            waiting = NetOperations.waiting(asked)
            assert isinstance(waiting, HeldWaiting) and (waiting.token, waiting.path) == (None, ())
            assert waiting.words == (
                f"the net has a firing reserved and is held by firing {move.id} of transition 'Move' of "
                f"{named(city.net)}, until it lands"
            )
            assert waiting.holder == WaitingHolder(
                firing=move.id, transition="Move", path=None, state="reads" if holds == "reads its token" else "in_flight",
            )
        finally:
            city.gate.set()
        await NetOperations.wait(city.net, [move])
        assert isinstance(NetOperations.waiting(asked), LaunchWaiting)

    asyncio.run(go())


def test_one_whose_cancel_was_asked_is_no_reason_to_name_the_holder():
    async def go() -> None:
        city = City("takes its token", *ring(waits_for_launch=True))
        await fired(city.ran, "Ring")
        try:
            await fired(city.net, "Move")
            assert isinstance(NetOperations.waiting(city.ran), HeldWaiting)
            await NetOperations.cancel_in_flight(city.net)  # ``Move``'s function, abandoned, keeps the net
            [ringing] = NetOperations.firings_reserved(city.ran)
            assert ringing.cancel_asked and NetOperations.waiting(city.ran) is None
        finally:
            city.gate.set()

    asyncio.run(go())


@MODES
def test_a_run_that_ends_at_its_instant_names_the_holder_of_a_net_with_a_firing_reserved_alone(mode: ExecutionMode):
    async def go() -> None:
        city = City("reads its token", *ring(waits_for_launch=True), rate=1)
        await fired(city.ran, "Ring")
        run = running(city.ran, mode, NINE + MINUTE)
        await looks()
        assert not run.done(), "it sleeps until its instant"
        try:
            move = await fired(city.net, "Move")
            city.source.move_on(MINUTE)
            summary = await asyncio.wait_for(run, 5)
            assert summary.waiting == NetOperations.waiting(city.ran) and isinstance(summary.waiting, HeldWaiting)
            assert not summary.quiesced and summary.waiting.holder.firing == move.id
        finally:
            city.gate.set()
        await NetOperations.wait(city.net, [move])

    asyncio.run(go())


def test_a_net_held_inside_the_net_asked_is_still_named_last():
    async def go() -> None:
        city = City("reads its token", *takes("Work", "Jobs"), *BESIDE["a firing reserved"][0](), rate=0)
        outer = city.net
        try:
            await begun(city, "a firing reserved")
            assert isinstance(NetOperations.waiting(city.ran), HeldWaiting)
            waiting = NetOperations.waiting(outer)
            assert isinstance(waiting, LaunchWaiting) and waiting.transition == "Ring" and len(waiting.path) == 1
        finally:
            city.gate.set()

    asyncio.run(go())


@MODES
@pytest.mark.parametrize("beside", [each for each in BESIDE if each != "a transition due later"])
def test_a_run_that_ends_at_its_instant_names_the_firing_before_what_else_waits(beside: str, mode: ExecutionMode):
    async def go() -> None:
        city = City("reads its token", *jobs(), *BESIDE[beside][0](), rate=1)
        if "transition" not in beside:
            await fired(city.ran, "Ring")
        if beside.endswith("switched off"):
            NetOperations.switch_off(city.ran, "Ring")
        run = running(city.ran, mode, NINE + MINUTE)
        try:
            [move] = await city.held(run)
            city.source.move_on(MINUTE)
            summary = await asyncio.wait_for(run, 5)
            assert not summary.quiesced and isinstance(summary.waiting, HeldWaiting)
            assert (summary.waiting.token, summary.waiting.holder.firing) == (None, move.id)
            assert summary.waiting == NetOperations.waiting(city.ran)
        finally:
            city.gate.set()
        await NetOperations.wait(city.net, [move])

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
@pytest.mark.parametrize("enabled", [True, False], ids=["something enabled", "a firing reserved alone"])
@pytest.mark.parametrize("deep", [False, True], ids=["by the loaded net", "by a net inside"])
async def test_the_state_of_a_net_inside_names_the_firing_and_no_token(deep: bool, further: bool, enabled: bool):
    gate, nets = threading.Event(), {}

    @petri_net(name="city")
    def factory() -> Net:
        nets["ran"] = NetOperations.build(
            [*(takes("Work", "Jobs") if enabled else ()), *ring(waits_for_launch=True)], exposed=True,
        )
        carried = NetOperations.build([SubnetPlace("Yard", nets["ran"])], exposed=True) if further else nets["ran"]
        nets["holds"] = NetOperations.build([
            Place("Depots", Net, [carried], nested=True, stepping="passive"),
            Transition("Move", lambda depot: gate.wait(5) and None, inputs=[Arcs.read("depot", "Depots")]),
        ], exposed=True)
        return NetOperations.build([SubnetPlace("Town", nets["holds"])], exposed=True) if deep else nets["holds"]

    h = await loaded(factory, clock=STILL, net="city")
    ran = str(nets["ran"].net_id)
    await fired(nets["ran"], "Ring")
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
    assert "Ring" in state["transitions"] and state["transitions"]["Ring"]["reserved"], "a firing reserved there is still listed"
    assert state["waiting"]["words"] == (
        f"the net has {'something enabled' if enabled else 'a firing reserved'} and is held by firing 1 of transition "
        f"'Move' of {f'the net with nested_id {holds}' if deep else "net 'city'"}, until it lands"
    )
    close(h)
