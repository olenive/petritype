"""The limits of the arcs a binding function decides: it is handed them, its answer is judged by them and
never changed, the standard functions keep to them, and "cut to limits" cuts a designer's answer down
to them (``rules/enabling.md`` 18, 19, 22 and 23)."""

import re
from typing import Any, Callable, Optional, Sequence

import pytest

from petritype import (
    Arcs, BindingFunction, BindingFunctions, Candidates, HeldBack, Level, Net, NetOperations, NotEnabledError, Parameter,
    PassOn, Place, Results, Transition, TransitionStatuses,
)
from petritype.core.net_components import NetParams

Answer = Optional[dict[str, Sequence[int]]]


def load(cases: list[int], crates: list[int]) -> Results:
    return Results(vans=[PassOn(each) for each in cases], carts=[PassOn(each) for each in crates])


def loading(
    binding: Optional[BindingFunction], *, cases: Any = range(1, 9), crates: Any = range(11, 15),
    limits: Optional[dict] = None, crate_limits: Optional[dict] = None, van: Optional[int] = None, minimum: int = 0,
    yard: int = 0, params: Optional[dict] = None, **declared: Any,
) -> Net:
    """``Load`` takes cases from ``Shelf`` and crates from ``Yard``, all along each arc within its limits,
    and passes them on into ``Vans`` and ``Carts``."""
    return NetOperations.build([
        Place("Shelf", int, list(cases), minimum=minimum), Place("Yard", int, list(crates), minimum=yard),
        Place("Vans", int, capacity=van),
        Place("Carts", int),
        Transition(
            "Load", load, inline=True, binding_function=binding, inputs=[
                Arcs.take("cases", "Shelf", list_of="all", **(limits or {})),
                Arcs.take("crates", "Yard", list_of="all", **(crate_limits or {})),
            ], outputs=[Arcs.output("vans", "Vans", passes_on="cases"), Arcs.output("carts", "Carts", passes_on="crates")],
            **declared,
        ),
    ], params=params)


async def fired(net: Net, times: int = 1) -> tuple[list[int], list[int]]:
    """What ``times`` firings of ``Load`` moved into ``Vans`` and ``Carts``."""
    for _ in range(times):
        await NetOperations.fire(net, "Load")
    return list(net.place("Vans").tokens), list(net.place("Carts").tokens)


def status(net: Net) -> Any:
    return TransitionStatuses.of(net, "Load")


def every(cases: Candidates[int]) -> Answer:
    return {"cases": list(cases)}


def heaviest_first(cases: Candidates[int]) -> Answer:
    return {"cases": sorted(cases, reverse=True)}


# --- what a binding function is handed ---


@pytest.mark.counts_calls
def test_a_binding_function_is_handed_the_limits_of_each_arc_it_decides():
    seen = []

    def look(cases: Candidates[int], crates: Candidates[int]) -> Answer:
        seen.append([(each.at_least, each.at_most) for each in (cases, crates)])
        return None

    status(loading(BindingFunctions.function(look), limits={"at_least": 2, "at_most": 5}))
    assert seen == [[(2, 5), (0, None)]], "the least 0 and no most where none is declared"


@pytest.mark.counts_calls
def test_a_limit_that_is_a_parameter_is_handed_as_its_current_value():
    seen = []

    def look(cases: Candidates[int]) -> Answer:
        seen.append((cases.at_least, cases.at_most))
        return None

    net = loading(
        BindingFunctions.function(look), limits={"at_least": Parameter("few"), "at_most": Parameter("load")},
        params={"few": 1, "load": 4},
    )
    status(net)
    NetParams.set(net, "load", 3)
    status(net)
    assert seen == [(1, 4), (1, 3)], "a change of it has the function asked again"


@pytest.mark.counts_calls
def test_an_arc_of_a_number_it_decides_declares_no_limits_and_is_handed_with_none():
    seen = []

    def look(pair: Candidates[int]) -> Answer:
        seen.append((pair.at_least, pair.at_most))
        return {"pair": pair[:2]}

    def take(pair: list[int]) -> None:
        return None

    net = NetOperations.build([
        Place("Shelf", int, [1, 2, 3]),
        Transition("Load", take, binding_function=BindingFunctions.function(look), inputs=[Arcs.take("pair", "Shelf", list_of=2)]),
    ])
    assert status(net).enabling.enabled and seen == [(0, None)]


@pytest.mark.asyncio
async def test_one_function_serves_arcs_with_different_limits():
    def up_to_the_most(cases: Candidates[int], crates: Candidates[int]) -> Answer:
        return {"cases": cases[:cases.at_most], "crates": crates[:crates.at_most]}

    net = loading(BindingFunctions.function(up_to_the_most), limits={"at_most": 5}, crate_limits={"at_most": 2})
    assert await fired(net) == ([1, 2, 3, 4, 5], [11, 12])


def test_candidates_made_by_hand_state_only_the_limits_they_need():
    level = Level(amount=3)
    assert (Candidates([1], level).at_least, Candidates([1], level).at_most) == (0, None)
    made = Candidates([1, 2], level, at_least=1, at_most=2)
    assert (made.at_least, made.at_most) == (1, 2)
    assert made == Candidates([1, 2], level, at_least=1, at_most=2) and hash(made) == hash(Candidates([1, 2], level, at_least=1, at_most=2))
    assert made != Candidates([1, 2], level) and "at_least=1, at_most=2" in repr(made)


# --- its answer is judged, never changed ---


@pytest.mark.asyncio
async def test_an_answer_above_at_most_holds_the_transition_back_and_the_state_says_which_limit_holds_it():
    net = loading(BindingFunctions.function(every), limits={"at_most": 5}, cases=range(1, 7))
    told = status(net)
    assert not told.enabling.enabled and not told.binding_failed
    assert told.held_back == HeldBack(limit="at_most", arc="cases", place="Shelf", asked=6, had=5)
    with pytest.raises(NotEnabledError, match=re.escape("input arc 'cases' takes at most 5: the firing would take 6")):
        await NetOperations.fire(net, "Load")
    assert list(net.place("Shelf").tokens) == [1, 2, 3, 4, 5, 6], "the answer was not cut"


@pytest.mark.asyncio
async def test_a_parameter_set_to_a_larger_most_lets_the_answer_go():
    net = loading(BindingFunctions.function(every), limits={"at_most": Parameter("load")}, params={"load": 5}, cases=range(1, 7))
    assert status(net).held_back is not None
    NetParams.set(net, "load", 6)
    assert status(net).held_back is None and (await fired(net))[0] == [1, 2, 3, 4, 5, 6]


def test_an_answer_below_at_least_means_that_nothing_can_move():
    def none(cases: Candidates[int]) -> Answer:
        return {"cases": cases[:1]}

    told = status(loading(BindingFunctions.function(none), limits={"at_least": 2, "at_most": 5}))
    assert not told.enabling.enabled and told.held_back is None and not told.binding_failed


def test_the_arc_s_own_limit_is_told_before_a_place_s():
    net = loading(BindingFunctions.function(every), limits={"at_most": 5}, van=3, minimum=4)
    assert status(net).held_back.limit == "at_most"
    beside = loading(BindingFunctions.function(every), limits={"at_most": 5}, yard=3, crate_limits={"at_least": 2})
    assert status(beside).held_back.limit == "at_most", "nor before that of an arc left to the default"
    within = loading(BindingFunctions.function(every), limits={"at_most": 8}, van=3, minimum=4)
    assert status(within).held_back == HeldBack(limit="minimum", arc="cases", place="Shelf", asked=8, had=4)


@pytest.mark.asyncio
async def test_where_an_answer_is_above_a_most_the_engine_s_next_choice_is_tried():
    def as_told(cases: Candidates[int], order: int) -> Answer:
        return {"cases": cases[:order]}

    def take(cases: list[int], order: int) -> Results:
        return Results(vans=[PassOn(case) for case in cases])

    net = NetOperations.build([
        Place("Orders", int, [4, 2]), Place("Shelf", int, [1, 2, 3, 4, 5]), Place("Vans", int),
        Transition("Load", take, inline=True, binding_function=BindingFunctions.function(as_told), inputs=[
            Arcs.take("order", "Orders"), Arcs.take("cases", "Shelf", list_of="all", at_most=3),
        ], outputs=[Arcs.output("vans", "Vans", passes_on="cases")]),
    ])
    await NetOperations.fire(net, "Load")
    assert list(net.place("Orders").tokens) == [4] and list(net.place("Vans").tokens) == [1, 2]


@pytest.mark.asyncio
async def test_an_arc_left_to_the_default_keeps_to_its_own_most_beside_a_function():
    net = loading(BindingFunctions.function(every), crate_limits={"at_most": 3})
    assert (await fired(net))[1] == [11, 12, 13]


@pytest.mark.counts_calls
def test_a_function_is_asked_once_whatever_the_limits_say():
    asked = []

    def counted(cases: Candidates[int]) -> Answer:
        asked.append(len(cases))
        return {"cases": list(cases)}

    for binding in (BindingFunctions.function(counted), BindingFunctions.cut_to_limits(counted)):
        asked.clear()
        net = loading(binding, limits={"at_most": 5}, cases=range(1, 7))
        told = status(net)
        assert (told.held_back is None) is (binding.function == "cut_to_limits")
        assert status(net) == told and asked == [6]


@pytest.mark.counts_calls
def test_a_function_two_transitions_share_is_asked_again_only_where_the_limits_differ():
    asked = []

    def counted(cases: Candidates[int]) -> Answer:
        asked.append(cases.at_most)
        return {"cases": cases[:cases.at_most]}

    def take(cases: list[int]) -> None:
        return None

    def built(*mosts: int) -> Net:
        return NetOperations.build([Place("Shelf", int, [1, 2, 3, 4]), *(
            Transition(f"Load {at}", take, binding_function=BindingFunctions.function(counted),
                       inputs=[Arcs.take("cases", "Shelf", list_of="all", at_most=most)])
            for at, most in enumerate(mosts)
        )])

    TransitionStatuses.of_net(built(2, 2, 3))
    assert asked == [2, 3]


# --- the standard functions ---


@pytest.mark.asyncio
@pytest.mark.parametrize("binding", [
    BindingFunctions.as_much_as_fits("cases"), BindingFunctions.declaration_order(), BindingFunctions.even_shares(),
    BindingFunctions.even_shares("cases"), BindingFunctions.declaration_order("cases"),
], ids=lambda each: f"{each.function} {each.arcs}")
@pytest.mark.parametrize("parameters", [False, True])
async def test_a_standard_function_moves_the_most_that_fits_within_the_arc_s_limits(binding, parameters):
    limits, params = {"at_least": 1, "at_most": 5}, {}
    if parameters:
        limits, params = {"at_least": Parameter("few"), "at_most": Parameter("load")}, {"few": 1, "load": 5}
    net = loading(binding, limits=limits, crate_limits={"at_most": 2}, params=params)
    assert await fired(net) == ([1, 2, 3, 4, 5], [11, 12])
    assert await fired(net) == ([1, 2, 3, 4, 5, 6, 7, 8], [11, 12, 13, 14])
    assert not status(net).enabling.enabled, "no case is left, and it takes 1 at least"
    assert (await fired(loading(binding, limits=limits, params=params, van=3)))[0] == [1, 2, 3], "what fits is less"


@pytest.mark.asyncio
@pytest.mark.parametrize("make, both", [
    (BindingFunctions.declaration_order, ([1, 2], [11, 12, 13])), (BindingFunctions.even_shares, ([1, 2], [11, 12, 13])),
])
async def test_what_one_arc_s_most_leaves_of_a_shared_room_goes_to_the_other(make, both):
    def merge(cases: list[int], crates: list[int]) -> Results:
        return Results(vans=[PassOn(each) for each in cases], carts=[PassOn(each) for each in crates])

    net = NetOperations.build([
        Place("Shelf", int, range(1, 9)), Place("Yard", int, range(11, 15)), Place("Vans", int, capacity=5),
        Transition("Load", merge, inline=True, binding_function=make(), inputs=[
            Arcs.take("cases", "Shelf", list_of="all", at_most=2), Arcs.take("crates", "Yard", list_of="all"),
        ], outputs=[Arcs.output("vans", "Vans", passes_on="cases"), Arcs.output("carts", "Vans", passes_on="crates")]),
    ])
    await NetOperations.fire(net, "Load")
    assert list(net.place("Vans").tokens) == [*both[0], *both[1]]


def test_a_least_no_room_is_left_for_is_told_as_a_place_s_limit():
    limits = {"at_least": Parameter("few")}
    net = loading(BindingFunctions.as_much_as_fits("cases"), limits=limits, params={"few": 4}, van=3)
    assert status(net).held_back == HeldBack(limit="room", arc="vans", place="Vans", asked=4, had=3)


@pytest.mark.parametrize("old", [{"least": 1}, {"most": Parameter("load")}, {"least": 1, "most": 4}])
def test_as_much_as_fits_given_bounds_of_its_own_says_where_they_are_declared_now(old: dict[str, Any]):
    with pytest.raises(TypeError) as refused:
        BindingFunctions.as_much_as_fits("cases", **old)
    assert str(refused.value) == (
        f"BindingFunctions.as_much_as_fits has no {' and no '.join(old)} of its own: declare the limits on the arc, "
        f"Arcs.take('cases', ..., list_of=\"all\", at_least=1, at_most=4)"
    )


def test_as_much_as_fits_refuses_any_other_keyword():
    with pytest.raises(TypeError, match=re.escape("BindingFunctions.as_much_as_fits takes no keyword 'limit'")):
        BindingFunctions.as_much_as_fits("cases", limit=3)  # type: ignore[arg-type]


# --- cut to limits ---


@pytest.mark.asyncio
async def test_cut_to_limits_keeps_the_first_of_the_answer_in_the_order_the_function_gave_them():
    net = loading(BindingFunctions.cut_to_limits(heaviest_first), limits={"at_most": 3})
    assert (await fired(net))[0] == [6, 7, 8], "8, 7 and 6 of 8 down to 1; the function takes them oldest first"
    assert (await fired(net))[0][3:] == [3, 4, 5]


@pytest.mark.asyncio
async def test_cut_to_limits_cuts_each_arc_to_its_own_most_and_leaves_one_with_none():
    def both(cases: Candidates[int], crates: Candidates[int]) -> Answer:
        return {"cases": list(cases), "crates": list(crates)}

    net = loading(
        BindingFunctions.cut_to_limits(both), limits={"at_most": Parameter("load")}, params={"load": 2},
    )
    assert await fired(net) == ([1, 2], [11, 12, 13, 14])


@pytest.mark.parametrize("answer", [{"cases": [1]}, None])
def test_cut_to_limits_still_moves_nothing_below_at_least_and_where_the_function_says_so(answer):
    def little(cases: Candidates[int]) -> Answer:
        return answer

    told = status(loading(BindingFunctions.cut_to_limits(little), limits={"at_least": 2, "at_most": 3}))
    assert not told.enabling.enabled and told.held_back is None and not told.binding_failed


@pytest.mark.asyncio
async def test_cut_to_limits_leaves_the_places_limits_to_be_judged():
    net = loading(BindingFunctions.cut_to_limits(every), limits={"at_most": 5}, van=3)
    assert status(net).held_back == HeldBack(limit="room", arc="vans", place="Vans", asked=5, had=3)


@pytest.mark.asyncio
async def test_an_answer_that_is_wrong_beyond_what_is_cut_is_still_an_error_which_names_the_function():
    def twice(cases: Candidates[int]) -> Answer:
        return {"cases": [*cases, cases[0]]}

    net = loading(BindingFunctions.cut_to_limits(twice), limits={"at_most": 2})
    assert status(net).binding_failed
    with pytest.raises(ValueError, match=re.escape("the binding function 'twice' of transition 'Load' answered for input arc")):
        await NetOperations.fire(net, "Load")


def test_cut_to_limits_goes_by_its_name_and_the_function_s():
    made = BindingFunctions.cut_to_limits(heaviest_first)
    assert (made.function, made.cuts, made.call) == ("cut_to_limits", "heaviest_first", heaviest_first)
    assert made == BindingFunctions.cut_to_limits(heaviest_first) and hash(made) == hash(BindingFunctions.cut_to_limits(heaviest_first))
    assert made != BindingFunctions.function(heaviest_first) and made != BindingFunctions.cut_to_limits(every)
    assert BindingFunctions.cut_to_limits(lambda cases: None, name="pick").cuts == "pick"
    assert "cuts='heaviest_first'" in repr(made)


@pytest.mark.parametrize("make, error, words", [
    (lambda: BindingFunctions.cut_to_limits(lambda cases: None), ValueError, "BindingFunctions.cut_to_limits needs a name for a function "
     "without one of its own"),
    (lambda: BindingFunctions.cut_to_limits(BindingFunctions.even_shares()), TypeError,  # type: ignore[arg-type]
     "BindingFunctions.cut_to_limits takes a function, not BindingFunction"),
    (lambda: BindingFunctions.function(every, name="cut_to_limits"), ValueError, "'cut_to_limits' is a standard binding function's name"),
])
def test_what_cut_to_limits_refuses_as_it_is_made(make: Callable[[], Any], error, words):
    with pytest.raises(error, match=re.escape(words)):
        make()


def test_its_function_s_name_names_one_function_in_a_net():
    def other(cases: Candidates[int]) -> Answer:
        return None

    def take(cases: list[int]) -> None:
        return None

    def built(second: BindingFunction) -> Net:
        return NetOperations.build([Place("Shelf", int), *(
            Transition(name, take, binding_function=binding, inputs=[Arcs.take("cases", "Shelf", list_of="all")])
            for name, binding in (("One", BindingFunctions.cut_to_limits(every)), ("Two", second))
        )])

    built(BindingFunctions.function(every))
    with pytest.raises(ValueError, match=re.escape(
        "the binding function of transition 'Two' is named 'every', as a function of the binding function of transition 'One' is"
    )):
        built(BindingFunctions.cut_to_limits(other, name="every"))


def test_the_box_shows_both_names():
    pytest.importorskip("rustworkx")
    from petritype.plotting.rustworkx_to_graphviz import NodeLabel

    net = loading(BindingFunctions.cut_to_limits(heaviest_first), limits={"at_most": 3})
    rows = [row for row, _what in NodeLabel.transition_rows(net.transitions[0])]
    assert "binding heaviest_first cut to limits" in rows
