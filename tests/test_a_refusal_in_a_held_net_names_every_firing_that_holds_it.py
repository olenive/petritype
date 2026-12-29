"""A refusal in a net that several firings hold names each of them by its id and transition, in the
order holders are listed, the first to begin first (PROTOCOL.md §12.3): of a launch or a cancel over
the wire, and of the library's own calls; a write's names the first three. It says when the change
can be made: once that firing, or each of those told, has ended. What such a net waits
for names the first of them."""

import asyncio
import threading
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest

from petritype import (
    Arcs, Clock, ClockWaiting, HeldByFiringError, HeldWaiting, LaunchWaiting, ManualTime, NestedNets, Net, NetOperations,
    Place, Port, QuantitativePlace, SubnetHeldError, SubnetPlace, Timings, Transition, petri_net,
)
from tests.test_runner_owner import Harness, result

ALSO = "; also, "
ONCE_IT_ENDED, ONCE_THEY_ENDED = (
    f". Make the change once {firings} ended." for firings in ("that firing has", "those firings have")
)


def reads(name: str, place: Any, **declared: Any) -> Transition:
    return Transition(name, lambda gauge: None, inputs=[Arcs.read("gauge", place, amount=1)], waits_for_launch=True, inline=True, **declared)


def cellar(inner: Net | None = None) -> Net:
    return NetOperations.build([
        QuantitativePlace("Keg", "whole", 9, port=True), QuantitativePlace("Sump", "whole", 0),
        *([] if inner is None else [SubnetPlace("Crypt", inner)]),
        Transition("Leak", None, inputs=[Arcs.take("beer", "Keg", amount=1)], waits_for_launch=True),
        *([] if inner is None else [reads("Listen", Port("Crypt", "Keg"))]),
    ], exposed=True, template="Cellar")


def tavern(inside: Net | None = None, names: tuple[str, ...] = ("Pour", "Peek", "Sniff", "Taste")) -> Net:
    """Transitions that each read the keg of the cellar, declared as ``names``."""
    keg = Port("Cellar", "Keg")
    return NetOperations.build([
        SubnetPlace("Cellar", inside or cellar()), *(reads(name, keg) for name in names),
    ], exposed=True, template="Tavern")


def held(firing: int, transition: str, place: str = "Cellar", inside: bool = False) -> str:
    return (
        f"the subnet of {place!r}{', which it is inside,' if inside else ''} is held still while firing {firing} of "
        f"transition {transition!r}, which has an arc on one of its ports, is reserved"
    )


async def begun(net: Net, *names: str) -> None:
    for name in names:
        await NetOperations.fire(net, name)


def words(call: Any) -> str:
    with pytest.raises(HeldByFiringError) as refused:
        call()
    return str(refused.value)


ORDER = ("Peek", "Taste", "Pour", "Sniff")  # as they begin, and not as they are declared
EACH = ALSO.join(held(at, name) for at, name in enumerate(ORDER, start=1))


@pytest.mark.asyncio
@pytest.mark.parametrize("method, params, act", [
    ("launch", {"transition": "Leak"}, "launching 'Leak'"), ("cancel", {"transition": "Leak"}, "cancelling 'Leak'"),
    ("cancel", {"firing": 1}, "cancelling firing 1"),
])
async def test_a_launch_and_a_cancel_over_the_wire_name_every_one(method, params, act):
    harness = Harness(petri_net(name="tavern")(tavern))
    result(await harness.send("load", {"net": "tavern"}))
    for name in ORDER:
        result(await harness.send("fire", {"transition": name}))
    path = [{"place": "Cellar"}]
    nested_id = result(await harness.send("get_state", {"path": path}))["nested_id"]
    [refused] = await harness.send(method, {**params, "path": path})
    assert refused["error"] == {
        "code": "held_by_firing", "message": f"{act} on net 'Cellar' (nested_id {nested_id}) is refused: {EACH}{ONCE_THEY_ENDED}",
    }


@pytest.mark.asyncio
async def test_the_library_names_every_one_and_keeps_each_as_a_refusal_of_its_own():
    net = tavern()
    inside = net.subnet("Cellar")
    assert inside is not None
    await begun(net, *ORDER)
    calls = {
        "fire": lambda: NetOperations.fire(inside, "Leak"), "cancel": lambda: NetOperations.cancel(inside, "Leak"),
    }
    for name, call in calls.items():
        with pytest.raises(SubnetHeldError) as refused:
            await call()
        error = refused.value
        assert str(error).endswith(f" on net 'Cellar' is refused: {EACH}{ONCE_THEY_ENDED}"), name
        assert [(each.firing, each.transition) for each in (error, *error.also) if isinstance(each, SubnetHeldError)] == list(
            enumerate(ORDER, start=1)
        )

    def scope() -> None:
        with NestedNets.subnet_scope(net, "Cellar"):
            raise AssertionError("the block is not entered")

    assert words(scope) == EACH + ONCE_THEY_ENDED


@pytest.mark.asyncio
async def test_a_write_names_the_first_three_in_the_same_order():
    net = tavern()
    await begun(net, *ORDER)
    inside = net.subnet("Cellar")
    assert inside is not None
    first, *others = (held(at, name) for at, name in enumerate(ORDER[:3], start=1))
    three = ALSO.join([first + ONCE_IT_ENDED.removesuffix("."), *others])
    for write in (lambda: NestedNets.add_amount(inside, "Keg", 1), lambda: NestedNets.add_amount(net, Port("Cellar", "Keg"), 1)):
        assert words(write).endswith(f" is refused: {three}, and 1 more")


@pytest.mark.asyncio
@pytest.mark.parametrize("seconds", [0, 1])
async def test_firings_at_the_ports_of_two_nets_around_are_told_the_first_to_begin_first(seconds):
    """``Listen`` of the cellar holds the crypt, and firings of the tavern hold the cellar around it.
    Where all began at one moment, those of the net nearer the outermost come first."""
    crypt = cellar()
    middle = cellar(crypt)
    net = tavern(middle)
    NetOperations.set_clock(net, Clock.simulated(datetime(2026, 1, 1, tzinfo=timezone.utc)))
    await begun(middle, "Listen")
    if seconds:
        NetOperations.advance(net, by=timedelta(seconds=seconds))
    await begun(net, "Taste", "Pour")
    listen, others = held(1, "Listen", "Crypt"), [held(1, "Taste", inside=True), held(2, "Pour", inside=True)]
    with pytest.raises(SubnetHeldError) as refused:
        await NetOperations.fire(crypt, "Leak")
    assert str(refused.value).endswith("is refused: " + ALSO.join([listen, *others] if seconds else [*others, listen]) + ONCE_THEY_ENDED)


@pytest.mark.asyncio
async def test_a_net_held_by_its_token_and_at_a_port_names_the_firings_of_both():
    """The cellar stands in a net a token carries: the yard reads the token, and the tavern in it
    reads the keg."""
    inside = tavern()
    subnet = inside.subnet("Cellar")
    assert subnet is not None
    yard = NetOperations.build([
        Place("Spot", Net, [inside], nested=True),
        Transition("Look", lambda net: None, inputs=[Arcs.read("net", "Spot")], waits_for_launch=True, inline=True),
    ], exposed=True)
    await begun(inside, "Peek", "Pour")
    await NetOperations.fire(yard, "Look")
    with pytest.raises(HeldByFiringError) as refused:
        await NetOperations.fire(subnet, "Leak")
    said = str(refused.value)
    assert "firing 1 of transition 'Look'" in said
    assert said.endswith(
        ALSO + held(1, "Peek") + ALSO + held(2, "Pour") + ". Make the change once each firing that holds it has ended."
    )
    assert said.count("Make the change") == 1, "said once, for the firings of both"
    with pytest.raises(HeldByFiringError) as caught_up:
        await NetOperations.catch_up(subnet)
    assert str(caught_up.value) == said.replace("firing 'Leak' by name", "a catch-up", 1)


@pytest.mark.asyncio
async def test_what_it_waits_for_names_the_firing_that_took_hold_first():
    """``Pour`` is declared before ``Peek``, and ``Peek`` took hold first: the library and
    the wire name it, until it ends, and then the next that took hold."""
    net = tavern()
    subnet = net.subnet("Cellar")
    assert subnet is not None
    await begun(net, *ORDER)
    for firing, transition in enumerate(ORDER, start=1):
        waiting = NetOperations.waiting(subnet)
        assert isinstance(waiting, HeldWaiting) and waiting.token is None
        assert (waiting.holder.firing, waiting.holder.transition, waiting.holder.state) == (firing, transition, "reserved")
        assert f"is held by firing {firing} of transition {transition!r} of net 'Tavern'" in waiting.words
        await NetOperations.cancel(net, firing=firing)
    assert NetOperations.waiting(subnet) is None

    harness = Harness(petri_net(name="tavern")(tavern))
    result(await harness.send("load", {"net": "tavern"}))
    for name in ORDER:
        result(await harness.send("fire", {"transition": name}))
    told = result(await harness.send("get_state", {"path": [{"place": "Cellar"}]}))["waiting"]
    assert told["kind"] == "held" and (told["holder"]["firing"], told["holder"]["transition"]) == (1, "Peek")


@pytest.mark.asyncio
async def test_what_is_due_in_it_names_the_firing_that_took_hold_first():
    """A timed transition of the subnet is due and waits for the hold to end."""
    minute, nine = timedelta(minutes=1), datetime(2026, 12, 29, 9, tzinfo=timezone.utc)
    port = Port("Cellar", "Keg")
    net = NetOperations.build([
        SubnetPlace("Cellar", NetOperations.build([
            QuantitativePlace("Keg", "whole", 9, port=True), QuantitativePlace("Sump", "whole", 0),
            Transition("Drip", None, inputs=[Arcs.take("beer", "Keg", amount=1)],
                       outputs=[Arcs.output("lost", "Sump", amount=1)], timing=Timings.after(minute)),
        ], exposed=True)),
        reads("Pour", port), reads("Peek", port),
    ], clock=Clock.simulated(nine))
    assert await NetOperations.fire(net) is not None, "a look that notes when Drip was enabled"
    await NetOperations.cancel(net, "Pour")
    await begun(net, "Peek", "Pour")
    NetOperations.advance(net, by=minute)
    waiting = NetOperations.waiting(net)
    assert isinstance(waiting, LaunchWaiting) and isinstance(waiting.clock, ClockWaiting)
    assert waiting.clock.transition == "Drip"
    assert waiting.clock.holder is not None and waiting.clock.holder.transition == "Peek"


def test_nothing_is_held_once_they_end():
    async def go() -> None:
        net = tavern()
        inside = net.subnet("Cellar")
        assert inside is not None
        await begun(net, "Peek", "Pour")
        await NetOperations.cancel(net, "Peek")
        assert words(lambda: NestedNets.add_amount(inside, "Keg", 1)).endswith(f"is refused: {held(2, 'Pour')}{ONCE_IT_ENDED}")
        await NetOperations.cancel(net, "Pour")
        NestedNets.add_amount(inside, "Keg", 1)

    asyncio.run(go())


@pytest.mark.asyncio
async def test_a_net_an_abandoned_function_keeps_and_a_firing_holds_at_a_port_says_when_both_let_go():
    """``Look``, past its real-time limit, runs on with the token that carries the tavern it was
    handed, and ``Peek`` in the tavern has an arc on the cellar's port."""
    began, returns = threading.Event(), threading.Event()
    inside = tavern()
    subnet = inside.subnet("Cellar")
    assert subnet is not None
    source = ManualTime(datetime(2026, 1, 1, tzinfo=timezone.utc))

    def look(net: Net) -> None:
        began.set()
        returns.wait(5)

    yard = NetOperations.build([
        Place("Spot", Net, [inside], nested=True),
        Transition("Look", look, inputs=[Arcs.read("net", "Spot")], real_time_limit=1),
    ], exposed=True, clock=Clock.simulated(datetime(2026, 1, 1, tzinfo=timezone.utc), rate=0, source=source))
    await begun(inside, "Peek")
    await NetOperations.fire(yard, "Look")
    assert began.wait(5)
    source.move_on(timedelta(seconds=2))
    await NetOperations.catch_up(yard)
    try:
        with pytest.raises(HeldByFiringError) as refused:
            await NetOperations.fire(subnet, "Leak")
    finally:
        returns.set()
    assert str(refused.value).endswith(
        ALSO + held(1, "Peek")
        + ". Make the change once each firing that holds it has ended and each abandoned function has returned."
    )
