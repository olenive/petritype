"""A firing records the least and the most of an output arc that leaves its amount to the
transition function at its first moment. The room it keeps and the judging of what the function
gave go by those; a limit set while the firing is under way applies from the next firing
(rules/quantitative-places.md)."""

import datetime
import json
import threading
from typing import Any, Callable, Optional

import pytest

from petritype import (
    Arcs, Clock, Net, NestedNets, NetJson, NetOperations, Parameter, ParamBreaksLimitsError, Place, QuantitativePlace, Results,
    SubnetPlace, Templates, Timings, Transition,
)
from petritype.core.net_components import NetParams, Port

LOAD, FEW = Parameter("load"), Parameter("few")
SECOND = datetime.timedelta(seconds=1)
NINE = datetime.datetime(2026, 12, 14, 9, 0, tzinfo=datetime.timezone.utc)
VAT = "a vat a firing dissolves into"


def dissolving(
    gives: Any = 0.5, params: Optional[dict] = None, *, least: Any = FEW, most: Any = LOAD, capacity: Optional[float] = 5,
    waits_for_launch: bool = True, **declared: Any,
) -> Net:
    """``Dissolve`` puts ``gives``, or what it answers where it is a function, into ``Water``."""
    def dissolve() -> Results:
        return Results(dissolved=gives() if callable(gives) else gives)

    return NetOperations.build([
        QuantitativePlace("Water", "real", port=True, capacity=capacity),
        Transition("Dissolve", dissolve, waits_for_launch=waits_for_launch, **{"inline": True, **declared}, outputs=[
            Arcs.output("dissolved", "Water", at_least=least, at_most=most),
        ]),
    ], params={"load": 2.0, "few": 0.0, **(params or {})}, record_events=True, clock=Clock.simulated(NINE), exposed=True)


def water(net: Net) -> tuple[float, float]:
    """What stands at ``Water``, and the room kept there."""
    level = NestedNets.level(net, "Water")
    return level.amount, level.coming


async def launched_after(net: Net, **limits: float) -> Optional[str]:
    """Reserve a firing of ``Dissolve``, set ``limits``, and launch it: ``None`` once it has
    landed, or why it failed."""
    await NetOperations.fire(net, "Dissolve")
    for name, value in limits.items():
        NetParams.set(net, name, value)
    return ended(await NetOperations.launch(net, "Dissolve"))


def ended(firing: Any) -> Optional[str]:
    assert firing is not None and firing.outcome is not None
    return None if firing.outcome.landed else str(firing.outcome.error)


GAVE = "output arc 'dissolved' to place 'Water' declared {} as this firing began, and this firing gave {} along it, {}"
NEXT = ": a limit set meanwhile applies from the next firing, which may put {}"


# --- a limit set while a firing is under way ---


@pytest.mark.asyncio
async def test_a_most_set_lower_meanwhile_leaves_the_firing_the_amount_it_could_give():
    net = dissolving(1.5)
    assert await launched_after(net, load=1.0) is None
    assert water(net) == (1.5, 0.0)
    refused = await launched_after(net)
    assert refused is not None and "declares 0.0..1.0 for each firing, and this firing gave 1.5 along it" in refused


@pytest.mark.asyncio
async def test_a_most_set_higher_meanwhile_lets_the_firing_put_no_more():
    net = dissolving(2.5)
    refused = await launched_after(net, load=3.0)
    assert refused is not None
    assert GAVE.format("0.0..2.0", "2.5", "above the at_most 2.0") + NEXT.format("0.0..3.0") in refused
    assert water(net) == (0.0, 0.0)
    assert await launched_after(net) is None
    assert water(net) == (2.5, 0.0)


@pytest.mark.asyncio
async def test_a_least_set_higher_meanwhile_leaves_the_firing_the_amount_it_could_give():
    net = dissolving(0.5)
    assert await launched_after(net, few=1.0) is None
    assert water(net) == (0.5, 0.0)
    refused = await launched_after(net)
    assert refused is not None and "declares 1.0..2.0 for each firing, and this firing gave 0.5 along it" in refused


@pytest.mark.asyncio
async def test_a_least_set_lower_meanwhile_lets_the_firing_put_no_less():
    net = dissolving(0.5, {"few": 1.0})
    refused = await launched_after(net, few=0.0)
    assert refused is not None
    assert GAVE.format("1.0..2.0", "0.5", "below the at_least 1.0") + NEXT.format("0.0..2.0") in refused
    assert await launched_after(net) is None


@pytest.mark.asyncio
async def test_an_arc_left_out_puts_nothing_and_is_judged_by_the_least_the_firing_began_with():
    net = dissolving(None)
    assert await launched_after(net, few=1.0) is None
    refused = await launched_after(net, few=0.0)
    assert refused is not None
    assert GAVE.format("1.0..2.0", "nothing", "below the at_least 1.0") + NEXT.format("0.0..2.0") in refused


@pytest.mark.asyncio
async def test_a_limit_set_and_set_back_is_as_it_was():
    net = dissolving(2.5)
    await NetOperations.fire(net, "Dissolve")
    NetParams.set(net, "load", 3.0)
    NetParams.set(net, "load", 2.0)
    refused = ended(await NetOperations.launch(net, "Dissolve"))
    assert refused is not None and "gave 2.5 along it: to let it put more" in refused


@pytest.mark.asyncio
async def test_a_least_of_an_arc_with_no_most_is_that_of_the_first_moment():
    net = dissolving(0.5, most="any", capacity=None)
    assert await launched_after(net, few=1.0) is None
    refused = await launched_after(net, few=0.25)
    assert refused is not None
    assert GAVE.format("1.0..any", "0.5", "below the at_least 1.0") + NEXT.format("0.25..any") in refused


@pytest.mark.asyncio
async def test_an_amount_that_is_none_is_told_with_the_limits_the_firing_began_with():
    net = dissolving("much")
    refused = await launched_after(net, load=1.0)
    assert refused is not None
    assert (
        "declared 0.0..2.0 as this firing began, and this firing gave 'much' along it: the amount is a str, not a real number"
    ) in refused


@pytest.mark.asyncio
async def test_a_set_the_arc_cannot_have_is_refused_while_a_firing_is_under_way_and_changes_nothing():
    net = dissolving(1.5)
    await NetOperations.fire(net, "Dissolve")
    for value in (0.0, 5.5):
        with pytest.raises(ParamBreaksLimitsError):
            NetParams.set(net, "load", value)
    assert dict(net.params) == {"load": 2.0, "few": 0.0} and water(net) == (0.0, 2.0)
    assert ended(await NetOperations.launch(net, "Dissolve")) is None


# --- a firing on a thread, one tried again, one saved, and one in a net inside ---


@pytest.mark.asyncio
async def test_a_firing_launched_at_once_keeps_the_limits_of_its_launch():
    called, go = threading.Event(), threading.Event()

    def gives() -> float:
        called.set()
        assert go.wait(5)
        return 1.5

    net = dissolving(gives, waits_for_launch=False, inline=False)
    firing = await NetOperations.fire(net, "Dissolve")
    assert firing is not None and called.wait(5)
    NetParams.set(net, "load", 1.0)
    assert water(net) == (0.0, 2.0)
    go.set()
    await NetOperations.wait(net, [firing])
    assert ended(firing) is None
    assert water(net) == (1.5, 0.0)


@pytest.mark.asyncio
@pytest.mark.parametrize("then, gives, lands", [(1.0, 1.5, True), (3.0, 2.5, False)])
async def test_a_later_try_goes_by_the_limits_of_its_firing_s_first_moment(then, gives, lands):
    tried = []

    def failing_first() -> float:
        tried.append(True)
        if len(tried) == 1:
            raise RuntimeError("the powder is damp")
        return gives

    net = dissolving(failing_first, waits_for_launch=False, tries=2, wait_between_tries=Timings.after(SECOND))
    firing = await NetOperations.fire(net, "Dissolve")
    assert firing is not None and firing.outcome is None and water(net) == (0.0, 2.0)
    NetParams.set(net, "load", then)
    assert water(net) == (0.0, 2.0), "between tries it holds what it took"
    NetOperations.advance(net, by=SECOND)
    await NetOperations.catch_up(net)
    refused = ended(firing)
    assert len(tried) == 2 and (refused is None) == lands
    if refused is not None:
        assert GAVE.format("0.0..2.0", "2.5", "above the at_most 2.0") in refused


@pytest.fixture
def vat():
    Templates.register(VAT, lambda: dissolving(1.5))
    yield
    Templates.forget(VAT)


@pytest.mark.asyncio
async def test_a_save_made_meanwhile_has_the_parameter_as_it_stands_and_no_firing(vat):
    net = Templates.build(VAT)
    await NetOperations.fire(net, "Dissolve")
    NetParams.set(net, "load", 1.0)
    back = NetJson.restore(json.loads(json.dumps(NetJson.save(net))))
    assert ended(await NetOperations.launch(net, "Dissolve")) is None
    assert dict(back.params) == {"load": 1.0, "few": 0.0} and water(back) == (0.0, 0.0)
    refused = await launched_after(back)
    assert refused is not None and "declares 0.0..1.0 for each firing, and this firing gave 1.5 along it" in refused


def in_a_token() -> tuple[Net, Net]:
    net = NetOperations.build([Place("Yard", Net, [Templates.build(VAT)])], exposed=True)
    return net, net.place_named("Yard").tokens[0]


def in_a_subnet() -> tuple[Net, Net]:
    net = NetOperations.build([SubnetPlace("Vat", Templates.build(VAT))], exposed=True)
    return net, net.subnet("Vat")


@pytest.mark.asyncio
@pytest.mark.parametrize("around", [in_a_token, in_a_subnet])
async def test_a_net_inside_another_keeps_its_firing_s_limits_too(vat, around: Callable[[], tuple[Net, Net]]):
    _net, inner = around()
    assert await launched_after(inner, load=1.0) is None
    assert water(inner) == (1.5, 0.0)


@pytest.mark.asyncio
async def test_an_arc_on_a_port_goes_by_the_parameter_of_its_own_net(vat):
    net = NetOperations.build([
        SubnetPlace("Vat", Templates.build(VAT)),
        Transition("Dissolve", lambda: Results(dissolved=1.5), inline=True, waits_for_launch=True, outputs=[
            Arcs.output("dissolved", Port("Vat", "Water"), at_most=LOAD),
        ]),
    ], params={"load": 2.0}, exposed=True)
    assert await launched_after(net, load=1.0) is None
    assert water(net.subnet("Vat")) == (1.5, 0.0)
