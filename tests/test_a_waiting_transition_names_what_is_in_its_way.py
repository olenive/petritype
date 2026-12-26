"""A transition that waits for what is in use names a token only where no free token would do,
in the refusal of a firing by name and in what its net says it waits for."""

from functools import cache
from typing import Any, Optional, Sequence

import pytest

from counting_calls import library_calls
from petritype import (
    AmountBeingReadError, Arcs, BindingFunctions, Candidates, Filters, Guards, Net, NetOperations, Place, QuantitativePlace, TokensBeingReadError,
    Transition,
)
from petritype.core.net_components import EnablingDegrees
from petritype.core.waiting import Waits

pytestmark = pytest.mark.asyncio


def nothing(**_: Any) -> None:
    return None


def load(slip: list[str], rest: list[str], van: list[str]) -> None:
    return None


def lists_of_two(slip: list[str], van: list[str]) -> None:
    return None


def pack_a_van(slip: str, van: str, boxes: list[str]) -> None:
    return None


def pack(slip: str, boxes: list[str]) -> None:
    return None


def move(name: str, *arcs: Any, waits: bool = False, function: Any = nothing, **declared: Any) -> Transition:
    """A transition of input ``arcs``, whose firings wait for their launch where it ``waits``."""
    if waits:
        declared = {"waits_for_launch": True, **declared}
    return Transition(name, function, inline=True, inputs=list(arcs), **declared)


def reads(name: str, place: str, token: str) -> Transition:
    """A transition whose firings read ``token`` of ``place`` until they are launched."""
    return move(name, Arcs.read("one", place, filter=Filters.function(is_(token))), waits=True)


@cache
def is_(token: str) -> Any:
    def accepts(each: str) -> bool:
        return each == token

    accepts.__name__ = f"is_{token}"
    return accepts


async def refusal(net: Net, name: str) -> Any:
    with pytest.raises((AmountBeingReadError, TokensBeingReadError)) as refused:
        await NetOperations.fire(net, name)
    return refused.value


async def vat_and_slips(*slips: str, reading: str = "a", **pour: Any) -> Net:
    net = NetOperations.build([
        QuantitativePlace("Vat", "whole", 6), Place("Slips", str, list(slips)),
        move("Gauge", Arcs.read("gauge", "Vat", amount=5), waits=True), reads("Copy", "Slips", reading),
        move("Pour", Arcs.take("syrup", "Vat", amount=3), Arcs.take("slip", "Slips", **pour)),
    ])
    await NetOperations.fire(net, "Gauge")
    await NetOperations.fire(net, "Copy")
    return net


async def test_an_amount_being_read_is_named_where_a_free_token_would_do():
    net = await vat_and_slips("a", "b")
    refused = await refusal(net, "Pour")
    assert isinstance(refused, AmountBeingReadError)
    assert "firing 1 of transition 'Gauge' reads 5 of the 6 that place 'Vat' holds" in str(refused)
    waiting = Waits.tokens(net, None, ())
    assert waiting.token is None and waiting.amount.place == "Vat" and waiting.holder.transition == "Gauge"


async def test_a_token_in_use_is_still_named_first_where_no_free_one_would_do():
    net = await vat_and_slips("a")
    assert isinstance(await refusal(net, "Pour"), TokensBeingReadError)
    waiting = Waits.tokens(net, None, ())
    assert waiting.amount is None and (waiting.token.place, waiting.token.id) == ("Slips", 1)


async def test_an_arc_with_a_free_token_is_passed_over_for_the_arc_that_has_none():
    net = NetOperations.build([
        Place("Slips", str, ["a", "b"]), Place("Vans", str, ["v"]), reads("Copy", "Slips", "a"), reads("Wash", "Vans", "v"),
        move("Load", Arcs.take("slip", "Slips"), Arcs.take("van", "Vans")),
    ])
    await NetOperations.fire(net, "Copy")
    await NetOperations.fire(net, "Wash")
    refused = await refusal(net, "Load")
    assert refused.holder == "Wash"
    waiting = Waits.tokens(net, None, ())
    assert waiting.token.place == "Vans" and waiting.holder.transition == "Wash"


def same(slip: str, van: str) -> bool:
    return slip == van


async def test_a_free_token_the_guard_refuses_would_not_do():
    net = NetOperations.build([
        Place("Slips", str, ["a", "b"]), Place("Vans", str, ["a"]), reads("Copy", "Slips", "a"), reads("Wash", "Vans", "a"),
        move("Load", Arcs.take("slip", "Slips"), Arcs.take("van", "Vans"), guard=Guards.function(same)),
    ])
    await NetOperations.fire(net, "Copy")
    await NetOperations.fire(net, "Wash")
    assert (await refusal(net, "Load")).holder == "Copy", "slip b goes with no van"


async def test_a_priority_is_still_asked_of_the_oldest_binding_counting_the_tokens_in_use():
    net = await vat_and_slips("a", "b")
    binding, launchable = EnablingDegrees.oldest(net, net.transition_named("Pour"))
    assert not launchable and binding is not None and binding.incoming[0].indices == (0,)


async def test_naming_what_is_in_the_way_asks_a_filter_of_no_token_twice():
    asked: list[str] = []

    def fine(slip: str) -> bool:
        asked.append(slip)
        return True

    net = await vat_and_slips("a", "b", filter=Filters.function(fine))
    await refusal(net, "Pour")
    assert asked == ["a", "b"]


async def test_a_guard_that_raises_of_a_free_token_leaves_the_token_in_use_named():
    def picky(slip: str) -> bool:
        if slip == "b":
            raise RuntimeError("the slip is torn")
        return True

    net = NetOperations.build([
        QuantitativePlace("Vat", "whole", 6), Place("Slips", str, ["a", "b"]),
        move("Gauge", Arcs.read("gauge", "Vat", amount=5), waits=True), reads("Copy", "Slips", "a"),
        move("Pour", Arcs.take("syrup", "Vat", amount=3), Arcs.take("slip", "Slips"), guard=Guards.function(picky)),
    ])
    await NetOperations.fire(net, "Gauge")
    await NetOperations.fire(net, "Copy")
    assert isinstance(await refusal(net, "Pour"), TokensBeingReadError)


async def test_of_a_batch_transition_a_free_token_that_makes_no_batch_would_not_do():
    def build(*slips: str) -> Net:
        return NetOperations.build([
            Place("Slips", str, list(slips)), Place("Vans", str, ["v"]), reads("Copy", "Slips", "a"), reads("Wash", "Vans", "v"),
            move("Load", Arcs.take("slip", "Slips", list_of=1), Arcs.read("rest", "Slips", list_of="all"),
                 Arcs.take("van", "Vans", list_of=1), batch=True, function=load),
        ])

    for slips, holder in ((("a", "b"), "Wash"), (("a",), "Copy")):
        net = build(*slips)
        await NetOperations.fire(net, "Copy")
        await NetOperations.fire(net, "Wash")
        assert (await refusal(net, "Load")).holder == holder


async def test_of_a_batch_transition_of_two_times_one_free_token_would_not_do():
    net = NetOperations.build([
        Place("Slips", str, ["a", "b", "c"]), Place("Vans", str, ["v", "w"]), reads("Copy", "Slips", "a"), reads("Wash", "Vans", "v"),
        move("Load", Arcs.take("slip", "Slips", list_of=1), Arcs.take("van", "Vans", list_of=1), batch_at_least=2,
             function=lists_of_two),
    ])
    await NetOperations.fire(net, "Copy")
    await NetOperations.fire(net, "Wash")
    assert (await refusal(net, "Load")).holder == "Wash"


def oldest(boxes: Candidates[str]) -> Optional[dict[str, Sequence[str]]]:
    return {"boxes": boxes[:1]} if boxes else None


async def test_with_a_binding_function_the_arc_the_engine_picks_that_has_no_free_token_is_named():
    net = NetOperations.build([
        Place("Slips", str, ["a", "b"]), Place("Vans", str, ["v"]), Place("Boxes", str, ["x"]),
        reads("Copy", "Slips", "a"), reads("Wash", "Vans", "v"),
        move("Load", Arcs.take("slip", "Slips"), Arcs.take("van", "Vans"), Arcs.take("boxes", "Boxes", list_of="all"),
             binding_function=BindingFunctions.function(oldest), function=pack_a_van),
    ])
    await NetOperations.fire(net, "Copy")
    await NetOperations.fire(net, "Wash")
    assert (await refusal(net, "Load")).holder == "Wash"


async def test_with_a_binding_function_the_arcs_the_engine_picks_are_searched_alike():
    net = NetOperations.build([
        QuantitativePlace("Vat", "whole", 6), Place("Slips", str, ["a", "b"]), Place("Boxes", str, ["x"]),
        move("Gauge", Arcs.read("gauge", "Vat", amount=5), waits=True), reads("Copy", "Slips", "a"),
        move("Pour", Arcs.take("syrup", "Vat", amount=3), Arcs.take("slip", "Slips"), Arcs.take("boxes", "Boxes", list_of="all"),
             binding_function=BindingFunctions.function(oldest), function=pack),
    ])
    await NetOperations.fire(net, "Gauge")
    await NetOperations.fire(net, "Copy")
    assert isinstance(await refusal(net, "Pour"), AmountBeingReadError)


async def calls_of_waiting(*slips: str, reader: Optional[str]) -> int:
    """The library's calls to tell again what a net's transition waits for, a token, and
    with a ``reader`` an amount too."""
    net = NetOperations.build([
        QuantitativePlace("Vat", "whole", 6), Place("Slips", str, list(slips)),
        move("Gauge", Arcs.read("gauge", "Vat", amount=5), waits=True), reads("Copy", "Slips", "a"),
        move("Pour", *([Arcs.take("syrup", "Vat", amount=3)] if reader == "both" else []), Arcs.take("slip", "Slips")),
    ])
    if reader == "both":
        await NetOperations.fire(net, "Gauge")
    await NetOperations.fire(net, "Copy")
    Waits.tokens(net, None, ())
    with library_calls() as count:
        Waits.tokens(net, None, ())
    return count.calls


async def test_a_transition_that_waits_for_one_token_alone_is_searched_no_further():
    """The launch found no binding with that arc's free tokens, so none would do: no search says it again."""
    from petritype.core import net_components

    searched = []  # each search further than those for a launch and with the tokens in use counted
    original = net_components.Bindings.search
    net_components.Bindings.search = staticmethod(
        lambda *a, **k: (k.get("counting") is not None and searched.append(a[0].name)) or original(*a, **k)
    )
    try:
        await calls_of_waiting("a", reader=None)
        assert searched == []
        await calls_of_waiting("a", "b", reader="both")
        assert searched == ["Pour", "Pour"], "at each asking, whether a free slip would do"
        net = NetOperations.build([
            Place("Slips", str, ["a"]), Place("Vans", str, ["v"]), reads("Copy", "Slips", "a"), reads("Wash", "Vans", "v"),
            move("Load", Arcs.take("slip", "Slips"), Arcs.take("van", "Vans")),
        ])
        await NetOperations.fire(net, "Copy")
        await NetOperations.fire(net, "Wash")
        EnablingDegrees.oldest(net, net.transition_named("Load"))
        searched.clear()
        assert Waits.tokens(net, None, ()).token.place == "Slips"
        assert searched == ["Load"], "no further than the first arc no free token would do for"
    finally:
        net_components.Bindings.search = staticmethod(original)
