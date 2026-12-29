"""Where a fixed amount does not fit, the transition's status and the refusal to fire it tell the
place, the arc, which limit, the amount asked and the figure it was compared with."""

from typing import Any

import pytest

from petritype import (
    Arcs, BindingFunctions, Candidates, Guards, HeldBack, Net, NetOperations, NotEnabledError, Place, QuantitativePlace,
    Transition, TransitionStatuses,
)

pytestmark = pytest.mark.asyncio


def nothing(**_: Any) -> None:
    return None


def net_of(*places: Any, takes: Any = (), puts: Any = (), **declared: Any) -> Net:
    return NetOperations.build([*places, Transition(
        "Pour", nothing, inline=True, **declared,
        inputs=[Arcs.take(name, place, amount=amount) for name, place, amount in takes],
        outputs=[Arcs.output(name, place, amount=amount) for name, place, amount in puts],
    )])


async def told(net: Net, name: str = "Pour") -> tuple:
    """The status's reason and the words of the refusal to fire it."""
    with pytest.raises(NotEnabledError) as refused:
        await NetOperations.fire(net, name)
    status = TransitionStatuses.of(net, name)
    assert not status.enabling.enabled and status == TransitionStatuses.of_net(net)[name]
    return status.held_back, str(refused.value).split("is not enabled: ", 1)[1]


async def test_a_minimum_is_told_with_what_is_available():
    net = net_of(QuantitativePlace("Vat", "real", 1.5, minimum=1.0), takes=[("syrup", "Vat", 0.75)])
    assert await told(net) == (
        HeldBack(limit="minimum", arc="syrup", place="Vat", asked=0.75, had=0.5),
        "place 'Vat' keeps 1.0 and holds 1.5, so 0.5 may be taken and not the 0.75 of input arc 'syrup'",
    )
    low = net_of(QuantitativePlace("Vat", "whole", 1, minimum=4), takes=[("syrup", "Vat", 2)])
    held_back, words = await told(low)
    assert (held_back.asked, held_back.had) == (2, 0) and words.startswith("place 'Vat' keeps 4 and holds 1, so 0 may be")


async def test_room_is_told_with_what_the_firing_and_others_hold_there():
    net = net_of(QuantitativePlace("Tank", "whole", 3, capacity=5), puts=[("mix", "Tank", 3)])
    assert await told(net) == (
        HeldBack(limit="room", arc="mix", place="Tank", asked=3, had=2),
        "place 'Tank' has a capacity of 5 and holds 3, so it has room for 2 and not for the 3 of output arc 'mix'",
    )
    own = net_of(QuantitativePlace("Tank", "whole", 4, capacity=5), takes=[("old", "Tank", 1)], puts=[("mix", "Tank", 3)])
    assert await told(own) == (
        HeldBack(limit="room", arc="mix", place="Tank", asked=2, had=1),
        "place 'Tank' has a capacity of 5 and holds 4, so it has room for 1 and not for the 2 that output arc 'mix' puts "
        "beyond the 1 the firing takes there",
    )
    busy = net_of(QuantitativePlace("Tank", "whole", 3, capacity=9), takes=[("old", "Tank", 1)], puts=[("mix", "Tank", 5)],
                  waits_for_launch=True, auto_concurrency=5)
    await NetOperations.fire(busy, "Pour")
    assert (await told(busy))[1] == (
        "place 'Tank' has a capacity of 9 and holds 2, with 1 out and 4 coming by firings reserved, in flight or between "
        "tries, so it has room for 2 and not for the 4 that output arc 'mix' puts beyond the 1 the firing takes there"
    )


async def test_the_end_of_the_range_holds_a_put_back_as_a_capacity_does():
    net = net_of(QuantitativePlace("Tank", "whole", 2**63 - 2), puts=[("mix", "Tank", 2)])
    held_back, words = await told(net)
    assert held_back == HeldBack(limit="room", arc="mix", place="Tank", asked=2, had=1)
    assert words.startswith("place 'Tank' may hold at most 9223372036854775807, the end of the range of a whole number, and")


async def test_the_figure_compared_with_is_told_as_it_is():
    net = net_of(QuantitativePlace("Vat", "real", 0.3, minimum=0.1), takes=[("syrup", "Vat", 0.201)])
    held_back, words = await told(net)
    assert (held_back.asked, held_back.had) == (0.201, 0.19999999999999998)
    assert words.endswith("so 0.19999999999999998 may be taken and not the 0.201 of input arc 'syrup'")


async def test_a_minimum_goes_before_room_and_each_in_the_order_declared():
    vats = [QuantitativePlace(name, "whole", 1, capacity=2) for name in ("A", "B", "C", "D")]
    net = net_of(*vats, takes=[("a", "A", 1), ("b", "B", 2)], puts=[("c", "C", 2), ("d", "D", 2)])
    assert (await told(net))[0].arc == "b"
    full = net_of(*(QuantitativePlace(name, "whole", 1, capacity=2) for name in ("C", "D")), puts=[("c", "C", 2), ("d", "D", 2)])
    assert (await told(full))[0].arc == "c"


async def test_of_two_puts_that_lack_room_the_first_declared_is_told_though_the_other_s_place_is_taken_from():
    net = net_of(
        QuantitativePlace("Jug", "whole", 4, capacity=5), QuantitativePlace("Cup", "whole", 1, capacity=1),
        takes=[("old", "Jug", 1)], puts=[("cup", "Cup", 1), ("jug", "Jug", 3)],
    )
    assert await told(net) == (
        HeldBack(limit="room", arc="cup", place="Cup", asked=1, had=0),
        "place 'Cup' has a capacity of 1 and holds 1, so it has room for 0 and not for the 1 of output arc 'cup'",
    )


@pytest.mark.parametrize("stock, served, keg, told_of", [
    (1, 0, 0, ("minimum", "order")), (2, 0, 0, ("minimum", "beer")), (2, 1, 0, ("minimum", "beer")),
    (2, 1, 1, ("room", "served")), (1, 1, 1, ("minimum", "order")), (0, 0, 0, None),
])
async def test_of_a_limit_on_tokens_and_one_on_an_amount_one_is_told_and_a_shortage_of_tokens_is_neither(
    stock, served, keg, told_of,
):
    def serve(order: str) -> str:
        return order

    net = NetOperations.build([
        Place("Orders", str, ["ale"] * stock, minimum=1), Place("Served", str, ["ale"] * served, capacity=1),
        QuantitativePlace("Keg", "whole", keg),
        Transition("Serve", serve, inline=True, outputs=[Arcs.output("served", "Served")],
                   inputs=[Arcs.take("order", "Orders"), Arcs.take("beer", "Keg", amount=1)]),
    ])
    held_back, _ = await told(net, "Serve")
    assert told_of == (None if held_back is None else (held_back.limit, held_back.arc))


async def test_a_reason_of_a_place_of_tokens_has_its_figures_too():
    def serve(order: list[str]) -> None:
        return None

    net = NetOperations.build([
        Place("Orders", str, ["ale"] * 3, minimum=2),
        Transition("Serve", serve, inline=True, inputs=[Arcs.take("order", "Orders", list_of=2)]),
    ])
    assert await told(net, "Serve") == (
        HeldBack(limit="minimum", arc="order", place="Orders", asked=2, had=1),
        "place 'Orders' keeps 2: 3 are present and the firing would take 2",
    )


async def test_a_guard_and_a_binding_function_are_asked_what_would_hold_it_back_without_the_amount():
    asked: list[Any] = []

    def early(order: str) -> bool:
        return order == "ale"

    def by_level(beer: Any) -> bool:
        asked.append(beer)
        return True

    def one(orders: Candidates[str]) -> dict:
        return {"orders": list(orders[:1])}

    def build(order: str, guard: Any) -> Net:
        return NetOperations.build([
            Place("Orders", str, [order]), QuantitativePlace("Keg", "whole"),
            Transition("Serve", nothing, inline=True, guard=guard,
                       inputs=[Arcs.take("order", "Orders"), Arcs.take("beer", "Keg", amount=1)]),
        ])

    ale, stout = build("ale", Guards.function(early)), build("stout", Guards.function(early))
    assert (await told(ale, "Serve"))[0].arc == "beer"
    assert await told(stout, "Serve") == (None, "no binding"), "the guard refuses it, whatever the keg holds"
    assert (await told(build("ale", Guards.function(by_level)), "Serve"))[0].arc == "beer"
    assert asked == [], "no guard is asked of an amount that does not fit"

    def serve(orders: list[str]) -> None:
        return None

    deciding = NetOperations.build([
        Place("Orders", str, ["ale"]), QuantitativePlace("Keg", "whole"),
        Transition("Serve", serve, inline=True, binding_function=BindingFunctions.function(one),
                   inputs=[Arcs.take("orders", "Orders", list_of="all"), Arcs.take("beer", "Keg", amount=1)]),
    ])
    assert (await told(deciding, "Serve"))[0].arc == "beer"
