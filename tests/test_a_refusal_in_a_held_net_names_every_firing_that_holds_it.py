"""A refusal in a net that several firings hold names each of them by its id and transition, in the
order holders are listed, the first to begin first (PROTOCOL.md §12.3): of a launch or a cancel over
the wire, and of the library's own calls; a write's names the first three."""

import asyncio
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest

from petritype import (
    Arcs, Clock, HeldByFiringError, NestedNets, Net, NetOperations, Place, Port, QuantitativePlace, SubnetHeldError,
    SubnetPlace, Transition, petri_net,
)
from tests.test_runner_owner import Harness, result

ALSO = "; also, "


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
        "code": "held_by_firing", "message": f"{act} on net 'Cellar' (nested_id {nested_id}) is refused: {EACH}",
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
        assert str(error).endswith(f" on net 'Cellar' is refused: {EACH}"), name
        assert [(each.firing, each.transition) for each in (error, *error.also) if isinstance(each, SubnetHeldError)] == list(
            enumerate(ORDER, start=1)
        )

    def scope() -> None:
        with NestedNets.subnet_scope(net, "Cellar"):
            raise AssertionError("the block is not entered")

    assert words(scope) == EACH


@pytest.mark.asyncio
async def test_a_write_names_the_first_three_in_the_same_order():
    net = tavern()
    await begun(net, *ORDER)
    inside = net.subnet("Cellar")
    assert inside is not None
    three = ALSO.join(held(at, name) for at, name in enumerate(ORDER[:3], start=1))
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
    assert str(refused.value).endswith("is refused: " + ALSO.join([listen, *others] if seconds else [*others, listen]))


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
    assert said.endswith(ALSO + held(1, "Peek") + ALSO + held(2, "Pour"))
    assert "landed; also, " in said
    # A firing at a port keeps no call from landing what has returned, so a catch-up is not refused for one.
    with pytest.raises(HeldByFiringError) as refused:
        await NetOperations.catch_up(subnet)
    assert "'Look'" in str(refused.value) and "'Peek'" not in str(refused.value)


def test_nothing_is_held_once_they_end():
    async def go() -> None:
        net = tavern()
        inside = net.subnet("Cellar")
        assert inside is not None
        await begun(net, "Peek", "Pour")
        await NetOperations.cancel(net, "Peek")
        assert words(lambda: NestedNets.add_amount(inside, "Keg", 1)).endswith(f"is refused: {held(2, 'Pour')}")
        await NetOperations.cancel(net, "Pour")
        NestedNets.add_amount(inside, "Keg", 1)

    asyncio.run(go())
