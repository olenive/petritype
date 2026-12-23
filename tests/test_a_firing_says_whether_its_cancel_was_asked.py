"""A firing whose cancel was asked and that has not ended says so wherever it is listed, as
``cancel_asked``: in the library and on the wire, where the field is present only as true
(PROTOCOL.md §5.2). One between tries launches no next try, so that try is left out of what
is due, of ``next_due`` and of what a net waits for on the clock. It ends as cancelled at the
first call that lands once its net is let go (rules/firing.md 23, rules/nets-inside-nets.md 20).

No test waits by time: the clocks stand still or read a source moved by hand, and a function
waits at a gate."""

import asyncio
import threading
from typing import Any, Awaitable, Callable

import pytest

from petritype import (
    Arcs, Clock, ClockWaiting, FreeTokenWaiting, HeldWaiting, Net, NetOperations, Place, SubnetPlace, SwitchWaiting, ThreadWaiting, Timings, Transition, petri_net,
)
from tests.test_a_cancel_ends_what_was_under_way_when_it_asked import in_a_turn_of
from tests.test_a_cancel_waits_for_the_net_an_abandoned_function_keeps import MINUTE, MOVES, NINE, WAITS, City, fired, how
from tests.test_a_wait_that_failed_at_a_parameter_ends_its_firing_whatever_call_comes_next import close
from tests.test_runner_owner import result
from tests.test_the_wire_tells_the_clock import STILL, loaded


def listed(net: Net) -> dict[str, bool]:
    """Each transition of ``net`` with a firing under way, and whether that firing says its
    cancel was asked."""
    return {
        each.transition: each.cancel_asked for each in (
            *NetOperations.firings_reserved(net), *NetOperations.firings_in_flight(net),
            *NetOperations.firings_between_tries(net),
        )
    }


async def until_cancelled(x: int) -> None:
    await asyncio.Event().wait()


def parked() -> list[Any]:
    """An async firing, which a cancel gives a turn to stop."""
    return [Place("Cars", int, [1]), Transition("Park", until_cancelled, inputs=[Arcs.take("x", "Cars")])]


async def cancelled_with_a_turn(net: Net, meanwhile: Callable[[], Awaitable[Any]], *, interrupt: bool = False) -> Any:
    """What ``meanwhile`` answers in the turn that a cancel of all under way in ``net`` gives
    ``Park`` to stop. With ``interrupt`` the cancel's own task is cancelled in that turn, and
    the firings reserved or between tries it had asked are left under way."""
    answered: list[Any] = []

    async def in_its_turn() -> None:
        answered.append(await meanwhile())
        if interrupt:
            cancel.cancel()
            await asyncio.sleep(0)

    NetOperations.switch_off(net, "Park")
    await asyncio.sleep(0)  # ``Park`` begins
    with pytest.MonkeyPatch.context() as patch:
        given = in_a_turn_of(patch, "asked", net, in_its_turn)
        cancel = asyncio.ensure_future(NetOperations.cancel_in_flight(net))
        await asyncio.wait([cancel])
    assert given and cancel.cancelled() == interrupt
    return answered[0]


async def asked_and_left(net: Net) -> None:
    await cancelled_with_a_turn(net, lambda: asyncio.sleep(0), interrupt=True)


# --- in the library ---


@pytest.mark.parametrize("waits", WAITS)
def test_one_that_waits_in_a_kept_net_says_so_until_it_ends(waits: str):
    async def go() -> None:
        city = City(MOVES[0], waits)
        try:
            move, charge = await city.begun()
            assert (listed(city.net), listed(city.depot)) == ({"Move": False}, {"Charge": False})
            assert not move.cancel_asked and not charge.cancel_asked
            await NetOperations.cancel_in_flight(city.net)
            assert (listed(city.net), listed(city.depot)) == ({}, {"Charge": True})
            assert charge.cancel_asked and not move.cancel_asked, "Move has ended"
            await city.returns()
            await NetOperations.catch_up(city.net)
            assert how(charge) == "cancelled" and not charge.cancel_asked and listed(city.depot) == {}
        finally:
            city.gate.set()

    asyncio.run(go())


def test_one_in_flight_says_so_while_the_cancel_gives_it_a_turn():
    """So do the longest in flight, of the summary, and the holder of the thread a net inside
    waits for."""
    gate = threading.Event()

    async def go() -> None:
        oven = NetOperations.build([
            Place("Bells", int, [1]), Transition("Ring", lambda x: None, inputs=[Arcs.take("x", "Bells")]),
        ], exposed=True)
        net = NetOperations.build([
            SubnetPlace("Oven", oven), Place("Jobs", int, [1]), *parked(),
            Transition("Mix", lambda x: gate.wait(5) and None, inputs=[Arcs.take("x", "Jobs")]),
        ], exposed=True, clock=Clock.simulated(NINE))
        mix = await NetOperations.fire(net, "Mix", threads=1)
        assert mix is not None
        await fired(net, "Park")

        async def look() -> tuple[Any, Any, Any]:
            return listed(net), NetOperations.in_flight_summary(net).longest, NetOperations.waiting(oven)

        for asked in (False, True):
            firings, longest, waiting = await cancelled_with_a_turn(net, look) if asked else await look()
            assert firings == {"Mix": asked, "Park": asked}
            assert (longest.firing, longest.cancel_asked) == (mix.id, asked)
            assert isinstance(waiting, ThreadWaiting)
            assert (waiting.holder.firing, waiting.holder.cancel_asked) == (mix.id, asked)
        assert how(mix) == "cancelled"

    try:
        asyncio.run(go())
    finally:
        gate.set()


def declined(x: Any) -> None:
    raise ValueError("declined")


def garage(what: str, **declared: Any) -> tuple[Net, Net]:
    """``Garage`` and the net its ``Bay`` token carries, ``Car``. ``Tow``, between tries, reads
    that token, and ``Car`` has a ``Bell`` to ring, a minute on where ``timed``; or ``Charge``
    waits so in ``Car``; ``Scrap`` would take the token."""
    waits: dict[str, Any] = {"inline": True, "tries": 2, "wait_between_tries": Timings.after(9 * MINUTE)}
    ringing = [
        Place("Bells", int, [1]),
        Transition("Ring", lambda x: None, inputs=[Arcs.take("x", "Bells")], inline=True,
                   **({"timing": Timings.after(MINUTE)} if what == "timed" else {})),
    ]
    charging = [Place("Orders", int, [7]), Transition("Charge", declined, inputs=[Arcs.take("x", "Orders")], **waits)]
    car = NetOperations.build(charging if what == "a carrier" else ringing, exposed=True)
    return NetOperations.build([
        *parked(), Place("Bay", Net, [car], nested=True),
        *([] if what == "a carrier" else [Transition("Tow", declined, inputs=[Arcs.read("x", "Bay")], **waits)]),
        *([Transition("Scrap", lambda x: None, inputs=[Arcs.take("x", "Bay")])] if what in ("a carrier", "a reader") else []),
    ], exposed=True, **declared), car


HOLDERS = pytest.mark.parametrize(
    "what, kind", [("timed", ClockWaiting), ("a reader", FreeTokenWaiting), ("a carrier", FreeTokenWaiting), ("", HeldWaiting)],
    ids=["what is due in a net held", "a token read", "a token whose net has it", "a net held still"],
)


@HOLDERS
def test_the_firing_a_net_waits_for_says_so(what: str, kind: type):
    async def go() -> None:
        net, car = garage(what, clock=Clock.simulated(NINE))
        holds, name = (car, "Charge") if what == "a carrier" else (net, "Tow")
        firing = await fired(holds, name)
        await fired(net, "Park")
        if what == "timed":
            NetOperations.advance(net, by=MINUTE)
        for asked in (False, True):
            if asked:
                await asked_and_left(net)
                assert firing.between_tries and how(firing) is None
            waiting: Any = NetOperations.waiting(net)
            if asked or what == "timed":  # else the next try, which the clock brings, is told first, or ``Park`` flies
                assert isinstance(waiting, kind), waiting
                assert (waiting.holder.firing, waiting.holder.transition) == (firing.id, name)
                assert waiting.holder.cancel_asked is asked
            if holds is net:
                for held in (NetOperations.token_held_by(net, "Bay", net.place("Bay").token_ids[0]), NetOperations.net_held_by(car)):
                    assert [(each.firing, each.between_tries, each.cancel_asked) for each in held] == [(firing.id, True, asked)]
        await NetOperations.catch_up(net)
        assert how(firing) == "cancelled"

    asyncio.run(go())


# --- the next try of one whose cancel was asked ---


def test_the_try_of_one_whose_cancel_was_asked_is_due_nowhere():
    async def go() -> None:
        city = City(MOVES[0], "between tries")
        NetOperations.switch_off(city.depot, "Ring")  # so that nothing would launch there
        try:
            _move, charge = await city.begun()
            assert NetOperations.next_due(city.net) == NetOperations.next_due(city.depot) == NINE + MINUTE
            await NetOperations.cancel_in_flight(city.net)
            for _look in range(2):  # before the try would have been due, and after
                assert NetOperations.next_due(city.net) is NetOperations.next_due(city.depot) is None
                assert NetOperations.waiting(city.depot) is None
                assert charge.next_try_at == NINE + MINUTE, "it is still told when it would have been"
                NetOperations.advance(city.net, by=2 * MINUTE)  # nothing due holds the clock back
        finally:
            city.gate.set()

    asyncio.run(go())


def test_one_whose_transition_is_switched_off_waits_for_no_switch():
    async def go() -> None:
        city = City(MOVES[0], "between tries")
        NetOperations.switch_off(city.depot, "Ring")
        try:
            charge = await fired(city.depot, "Charge")
            NetOperations.switch_off(city.depot, "Charge")
            await fired(city.net, "Move")
            waiting = NetOperations.waiting(city.depot)
            assert isinstance(waiting, SwitchWaiting) and waiting.firing == charge.id
            await NetOperations.cancel_in_flight(city.net)
            assert NetOperations.waiting(city.depot) is None
        finally:
            city.gate.set()

    asyncio.run(go())


# --- on the wire ---


def says_so(line: Any) -> list[str]:
    """Each place in ``line`` that carries ``cancel_asked``, as the keys that lead to it."""
    found: list[str] = []

    def look(value: Any, at: str) -> None:
        if isinstance(value, dict):
            assert value.get("cancel_asked", True) is True, "present only as true"
            if "cancel_asked" in value:
                found.append(at)
            for key, each in value.items():
                look(each, f"{at}.{key}" if at else key)
        elif isinstance(value, list):
            for each in value:
                look(each, at)

    look(line, "")
    return found


@pytest.mark.asyncio
async def test_the_wire_says_so_of_each_firing_it_lists():
    """In the turn a program's cancel gives, a state, a token's holders, a net's, the
    heartbeat, and the answer to a ``step`` that waited."""
    gate, sawn, nets = threading.Event(), threading.Event(), []

    @petri_net(name="yard")
    def factory() -> Net:
        nets.append(NetOperations.build([
            *parked(), Place("Bay", Net, [NetOperations.build([Place("Bells", int, [1])])], nested=True),
            Place("Jobs", int, [1]), Place("Moulds", int, [1]),
            Transition("Mix", lambda x: gate.wait(5) and None, inputs=[Arcs.take("x", "Jobs")]),
            Transition("Charge", declined, inputs=[Arcs.read("x", "Moulds")], inline=True, tries=2,
                       wait_between_tries=Timings.after(MINUTE)),
            Place("Logs", int, [1]),
            Transition("Saw", lambda x: sawn.wait(5) and None, inputs=[Arcs.take("x", "Logs")]),
            Transition("Hold", lambda till: None, inputs=[Arcs.read("till", "Bay")], waits_for_launch=True, inline=True),
        ], exposed=True))
        return nets[-1]

    h = await loaded(factory, clock=STILL, net="yard")
    try:
        for first in ("Saw", "Park"):
            await h.send("fire", {"transition": first}, land=False)
        lines = await h.send("step", {"wait": True}, land=False)
        assert says_so(lines) == says_so(await h.send("get_state", land=False)) == []
        beat = h.owner.beat
        assert (beat.longest.transition, beat.longest.cancel_asked) == ("Saw", None)
        gate.set()
        await NetOperations.until_returned(nets[0])

        async def meanwhile() -> tuple[list[dict], Any, Any]:
            lines = await h.send("get_state", land=False)
            inner = result(lines)["marking"]["places"]["Bay"]["tokens"][0]["nets"][0]["nested_id"]
            return lines, h.owner.beat, result(await h.send("get_state", {"nested_id": inner}, land=False))

        lines, beat, inner = await cancelled_with_a_turn(nets[0], meanwhile)
    finally:
        gate.set()
        sawn.set()
    [answer] = [line["result"] for line in lines if "firings" in line.get("result", {})]
    mix, charge = answer["firings"]
    assert "cancel_asked" not in mix and mix["status"] == "landed", "it had returned before the cancel"
    assert charge == {"firing": charge["firing"], "transition": "Charge", "cancel_asked": True}
    assert [(each["transition"], each["cancel_asked"]) for each in answer["reserved"]] == [("Hold", True)]
    assert (beat.longest.transition, beat.longest.cancel_asked) == ("Saw", True)
    assert set(says_so(result(lines))) == {
        "transitions.Hold.reserved", "transitions.Hold.reserved.tokens.held_by", "transitions.Saw.in_flight",
        "transitions.Charge.between_tries", "transitions.Charge.between_tries.tokens.held_by",
        "marking.places.Bay.tokens.held_by", "marking.places.Moulds.tokens.held_by",
    }
    assert says_so(inner) == ["held_by"]
    close(h)


@pytest.mark.asyncio
async def test_the_state_says_so_of_who_a_net_waits_for_and_names_no_try_that_will_not_come():
    nets = []

    @petri_net(name="garage")
    def factory() -> Net:
        nets.append(garage("")[0])
        return nets[-1]

    h = await loaded(factory, clock=STILL, net="garage")
    for name in ("Tow", "Park"):
        await h.send("fire", {"transition": name}, land=False)
    state = result(await h.send("get_state", land=False))
    assert says_so(state) == [] and "next_due" in state["clock"]

    async def meanwhile() -> tuple[dict, list[dict]]:
        read = result(await h.send("get_state", land=False))
        return read, await h.send("advance", {"by": 3600}, land=False)

    state, advanced = await cancelled_with_a_turn(nets[0], meanwhile)
    assert "next_due" not in state["clock"] and state["transitions"]["Tow"]["between_tries"][0]["cancel_asked"]
    assert (state["waiting"]["kind"], state["waiting"]["holder"]["transition"]) == ("held", "Tow")
    assert "waiting.holder" in says_so(state)
    [clock] = [line["params"] for line in advanced if line.get("method") == "clock"]
    assert "result" in advanced[-1] and "next_due" not in clock, "nothing due holds the clock back"
    close(h)
