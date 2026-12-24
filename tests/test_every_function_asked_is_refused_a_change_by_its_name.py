"""A function of the designer's that the library asks (``Questions``) and that tries to
change a net is refused with ``ReadOnlyError``, whose words name the function: one case
for each kind of function asked, whether it lets the refusal through or catches it. A
limit, a capacity and a number of tries are numbers, never functions."""

import asyncio
import datetime
from typing import Any, Callable

import pytest

from petritype import (
    Arcs, BindingFunctions, Candidates, ControlSpec, Filters, Guards, Net, NetOperations, Place, Placement,
    Priorities, ReadOnlyError, RunContext, Selectors, Timings, Transition, apply_control,
)
from petritype.core.net_components import NestedNets

type Meddle = Callable[[], None]


def meet(selector: Any = None, taking: Any = None, function: Callable[[int], int] = lambda order: order,
         **settings: Any) -> None:
    """Fire ``Orders -(Charge)-> Paid``, ``Charge`` inline with ``settings``, and raise
    what the fire met, or what its firing failed with."""
    net = NetOperations.build([
        Place("Orders", int, [7]), Place("Paid", int),
        Transition("Charge", function, inline=True, inputs=[taking or Arcs.take("order", "Orders")],
                   outputs=[Arcs.output("paid", "Paid")], **settings),
    ], transition_selector=selector)

    async def go() -> None:
        firing = await NetOperations.fire(net)
        assert firing is not None and firing.outcome is not None and firing.outcome.error is not None
        assert net.place("Orders").tokens == [7] and net.place("Paid").tokens == []
        cause = firing.outcome.error.__cause__
        assert cause is not None
        raise cause

    asyncio.run(go())


def a_guard(meddle: Meddle) -> None:
    def fits(order: int) -> bool:
        meddle()
        return True

    meet(guard=Guards.function(fits))


def a_filter(meddle: Meddle) -> None:
    def odd(order: int) -> bool:
        meddle()
        return True

    meet(taking=Arcs.take("order", "Orders", filter=Filters.function(odd)))


def a_key_function(meddle: Meddle) -> None:
    def parity(order: int) -> int:
        meddle()
        return order % 2

    NestedNets.put(NetOperations.build([Place("Orders", int, keys={"parity": parity}, port=True)]), "Orders", [7])


def a_priority(meddle: Meddle) -> None:
    def urgency(order: int) -> float:
        meddle()
        return 1.0

    meet(priority=Priorities.function(urgency))


def a_selector(meddle: Meddle) -> None:
    def first(names: list[str]) -> str:
        meddle()
        return names[0]

    meet(selector=Selectors.function(first))


def a_binding_function(meddle: Meddle) -> None:
    def all_of_them(order: Candidates[int]) -> dict[str, list[int]]:
        meddle()
        return {"order": list(order)}

    meet(binding_function=BindingFunctions.function(all_of_them))


def a_placement_function(meddle: Meddle) -> None:
    def filed(order: int) -> Placement:
        meddle()
        return Placement([("paid", order)])

    meet(placement_function=filed)


def at_its_start(meddle: Meddle) -> Callable[[datetime.datetime], datetime.datetime]:
    def due(start: datetime.datetime) -> datetime.datetime:
        meddle()
        return start + datetime.timedelta(seconds=1)

    return due


def a_timing(meddle: Meddle) -> None:
    meet(timing=Timings.function(at_its_start(meddle)))


def a_deadline(meddle: Meddle) -> None:
    meet(net_time_deadline=Timings.function(at_its_start(meddle)))


def a_wait_between_tries(meddle: Meddle) -> None:
    def pause(start: datetime.datetime, number: int) -> datetime.datetime:
        meddle()
        return start + datetime.timedelta(seconds=number)

    def declined(order: int) -> int:
        raise ValueError("declined")

    meet(function=declined, tries=2, wait_between_tries=Timings.wait_function(pause))


def a_control(meddle: Meddle) -> None:
    def looks(_value: None, _net: Net) -> None:
        meddle()

    ctx = RunContext(net=NetOperations.build([Place("Orders", int)]), inbox=asyncio.Queue())
    apply_control(ctx, ControlSpec("", "button", "Look", looks), None)


ASKED: dict[str, tuple[Callable[[Meddle], None], str]] = {
    "guard": (a_guard, "the guard of transition 'Charge'"),
    "filter": (a_filter, "the filter 'odd'"),
    "key": (a_key_function, "a key function of place 'Orders'"),
    "priority": (a_priority, "the priority of transition 'Charge'"),
    "selector": (a_selector, "the transition selector"),
    "binding function": (a_binding_function, "the binding function of transition 'Charge'"),
    "placement function": (a_placement_function, "the placement function of transition 'Charge'"),
    "timing": (a_timing, "the timing of transition 'Charge'"),
    "deadline": (a_deadline, "the net-time deadline of transition 'Charge'"),
    "wait between tries": (a_wait_between_tries, "the wait between tries of transition 'Charge'"),
    "control": (a_control, "the function of control 'Look'"),
}


@pytest.mark.parametrize("caught", [False, True], ids=["raised through", "caught"])
@pytest.mark.parametrize("kind", ASKED)
def test_a_function_asked_that_changes_a_net_is_refused_by_its_name(kind: str, caught: bool):
    asks, name = ASKED[kind]
    other = NetOperations.build([Place("Box", int, port=True)])

    def meddle() -> None:
        try:
            NestedNets.put(other, "Box", [1])
        except ReadOnlyError:
            if not caught:
                raise

    with pytest.raises(ReadOnlyError) as refused:
        asks(meddle)
    assert refused.value.asked == name
    assert f" is refused: {name} asked for it, and " in str(refused.value)
    assert other.place("Box").tokens == [], "nothing changed"
