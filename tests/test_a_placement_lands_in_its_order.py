"""A placement function answers a ``Placement``, an ordered list of output arc names
and tokens, and the tokens land in that order (``arcs.md`` 15 and 21,
``in-python.md`` 6): two output arcs into one place may be interleaved, new ids
are minted in that order and the ``Landed`` event tells the tokens in it. A token
passed back to the place it was taken from keeps its old position whatever the
list says. Without a placement function, results land arc by arc as declared.

Only a placement function gives a placement: a transition function that returns one
fails its firing as it lands, and one whose return annotation shows it is refused
when the net is built. A placement function answers a placement and nothing else.
Each pair is judged as the firing lands, the first at fault named, and every arc's
numbers after: a fault fails the firing, its tokens back in their places.

The function has a name, its own or given by ``Placements.function``, which names
one function in the net, is drawn in its transition's box and is listed on the
wire."""

import asyncio
import functools
import re
from typing import Any, Callable, Optional

import pytest
from pydantic import BaseModel

from petritype import (
    Arcs, Failed, Guards, Landed, Net, NetOperations, PassOn, Place, Placement, PlacementFunction, Placements,
    Results, Transition,
)
from petritype.plotting.rustworkx_to_graphviz import NodeLabel
from petritype.runner import protocol as wire
from petritype.runner.translate import Topologies


def fire(net: Net, name: str) -> Any:
    """Fire ``name`` and wait for it: its outcome."""
    firing = asyncio.run(NetOperations.fire(net, name, wait=True))
    assert firing is not None and firing.outcome is not None
    return firing.outcome


def handed_on(soups: list[str], salad: str) -> tuple[list[PassOn[str]], PassOn[str]]:
    """The soups and the salad, each passed on."""
    return [PassOn(soup) for soup in soups], PassOn(salad)


def soup_salad_soup(result: tuple[list[PassOn[str]], PassOn[str]]) -> Placement:
    """The first soup, the salad, then the second soup."""
    soups, salad = result
    return Placement([("soup_out", soups[0]), ("salad_out", salad), ("soup_out", soups[1])])


def counter(placement: Optional[Callable[..., Any]] = soup_salad_soup, function: Callable[..., Any] = handed_on) -> Net:
    """``Alternate`` takes two soups and a salad and passes each on into ``Counter``,
    along two arcs, as ``placement`` places them. Its events are kept."""
    return NetOperations.build([
        Place("Soups", str, ["leek", "pea"]), Place("Salads", str, ["green"]), Place("Counter", str),
        Transition(
            "Alternate", function, placement_function=placement,
            inputs=[Arcs.take("soups", "Soups", list_of=2), Arcs.take("salad", "Salads")],
            outputs=[
                Arcs.output("soup_out", "Counter", passes_on="soups"),
                Arcs.output("salad_out", "Counter", passes_on="salad"),
            ],
        ),
    ], record_events=True, exposed=True)


def by_name(soups: list[str], salad: str) -> Results:
    """The salad and the soups by arc name, the salad named first."""
    return Results(salad_out=PassOn(salad), soup_out=[PassOn(soup) for soup in soups])


def landed(net: Net) -> list[tuple[str, int]]:
    """The arc and id of each token the one ``Landed`` told."""
    [event] = [event for event in net.drain_events() if isinstance(event, Landed)]
    return [(token.arc, token.id) for token in event.produced]


# --- the order ---------------------------------------------------------------------------------------------------


def test_a_placement_interleaves_two_arcs_into_one_place_in_its_order():
    net = counter()
    soup_ids, (salad_id,) = net.place_named("Soups").token_ids, net.place_named("Salads").token_ids
    outcome = fire(net, "Alternate")
    assert outcome.landed
    counter_place = net.place_named("Counter")
    assert counter_place.tokens == ["leek", "green", "pea"]
    assert counter_place.token_ids == (soup_ids[0], salad_id, soup_ids[1]), "passed on, each keeps its id"
    assert landed(net) == [("soup_out", soup_ids[0]), ("salad_out", salad_id), ("soup_out", soup_ids[1])]
    assert [(token.arc, token.id) for token in outcome.produced] == [
        ("soup_out", soup_ids[0]), ("salad_out", salad_id), ("soup_out", soup_ids[1]),
    ]


def test_the_same_arcs_without_a_placement_land_arc_by_arc_as_declared():
    net = counter(placement=None, function=by_name)
    soup_ids, (salad_id,) = net.place_named("Soups").token_ids, net.place_named("Salads").token_ids
    assert fire(net, "Alternate").landed
    assert net.place_named("Counter").tokens == ["leek", "pea", "green"]
    assert landed(net) == [("soup_out", soup_ids[0]), ("soup_out", soup_ids[1]), ("salad_out", salad_id)]


def stock(placement: Optional[Callable[..., Any]], function: Callable[..., Any]) -> Net:
    """``Restock`` takes two crates and passes them on into ``Shelf``, beside two new
    loaves of its own; ``Shelf`` holds a jar already."""
    return NetOperations.build([
        Place("Crates", str, ["crate 1", "crate 2"]), Place("Shelf", str, ["jar"]),
        Transition(
            "Restock", function, placement_function=placement,
            inputs=[Arcs.take("crates", "Crates", list_of=2)],
            outputs=[Arcs.output("loaves", "Shelf", count=2), Arcs.output("crates_on", "Shelf", passes_on="crates")],
        ),
    ], record_events=True, exposed=True)


def bake(crates: list[str]) -> tuple[list[str], list[PassOn[str]]]:
    return ["loaf 1", "loaf 2"], [PassOn(crate) for crate in crates]


def crate_first(result: tuple[list[str], list[PassOn[str]]]) -> Placement:
    loaves, crates = result
    return Placement([("crates_on", crates[0]), ("loaves", loaves[1]), ("crates_on", crates[1]), ("loaves", loaves[0])])


def test_new_ids_are_minted_in_the_order_of_the_placement_and_the_event_follows_it():
    net = stock(crate_first, bake)
    crate_ids = net.place_named("Crates").token_ids
    (jar_id,) = net.place_named("Shelf").token_ids
    assert fire(net, "Restock").landed
    shelf = net.place_named("Shelf")
    assert shelf.tokens == ["jar", "crate 1", "loaf 2", "crate 2", "loaf 1"]
    jar, crate_1, loaf_2, crate_2, loaf_1 = shelf.token_ids
    assert (jar, crate_1, crate_2) == (jar_id, *crate_ids)
    assert loaf_2 < loaf_1, "the loaf placed first takes the first new id"
    assert landed(net) == [("crates_on", crate_1), ("loaves", loaf_2), ("crates_on", crate_2), ("loaves", loaf_1)]


def test_results_into_the_same_place_land_arc_by_arc_each_arcs_in_the_order_given():
    def by_name(crates: list[str]) -> Results:
        return Results(crates_on=[PassOn(crate) for crate in reversed(crates)], loaves=["loaf 2", "loaf 1"])

    net = stock(None, by_name)
    assert fire(net, "Restock").landed
    assert net.place_named("Shelf").tokens == ["jar", "loaf 2", "loaf 1", "crate 2", "crate 1"]


@pytest.mark.parametrize("back_first", [True, False])
def test_a_token_passed_back_to_its_own_place_keeps_its_position_whatever_the_list_says(back_first: bool):
    def hire(worker: str) -> tuple[PassOn[str], list[str]]:
        return PassOn(worker), ["trainee 1", "trainee 2"]

    def placed(result: tuple[PassOn[str], list[str]]) -> Placement:
        worker, trainees = result
        pairs = [("trainees", trainees[0]), ("trainees", trainees[1])]
        return Placement([("back", worker), *pairs] if back_first else [*pairs, ("back", worker)])

    net = NetOperations.build([
        Place("Pool", str, ["w1", "w2", "w3"]),
        Transition("Hire", hire, placement_function=placed, inputs=[Arcs.take("worker", "Pool")],
                   outputs=[Arcs.output("back", "Pool", passes_on="worker"),
                            Arcs.output("trainees", "Pool", count=2)]),
    ], exposed=True)
    pool = net.place_named("Pool")
    ids = pool.token_ids
    assert fire(net, "Hire").landed
    assert pool.tokens == ["w1", "w2", "w3", "trainee 1", "trainee 2"]
    assert pool.token_ids[:3] == ids


def test_a_batch_firing_places_one_token_a_pair_and_each_arc_counts_its_times():
    def pair_up(crates: list[str]) -> list[str]:
        return crates

    def placed(crates: list[str]) -> Placement:
        return Placement([("labels", f"label for {crate}") for crate in crates])

    net = NetOperations.build([
        Place("Crates", str, ["crate 1", "crate 2", "crate 3"]), Place("Labels", str),
        Transition("Label", pair_up, placement_function=placed, batch=True,
                   inputs=[Arcs.take("crates", "Crates", list_of=1)], outputs=[Arcs.output("labels", "Labels")]),
    ], exposed=True)
    assert fire(net, "Label").landed
    assert net.place_named("Labels").tokens == ["label for crate 1", "label for crate 2", "label for crate 3"]


def test_one_object_in_two_pairs_lands_as_itself_and_then_as_a_copy():
    class Note(BaseModel):
        text: str

    def write(order: str) -> Note:
        return Note(text=order)

    def twice(note: Note) -> Placement:
        return Placement([("kitchen", note), ("till", note)])

    net = NetOperations.build([
        Place("Orders", str, ["soup"]), Place("Kitchen", Note), Place("Till", Note),
        Transition("Write", write, placement_function=twice, inputs=[Arcs.take("order", "Orders")],
                   outputs=[Arcs.output("kitchen", "Kitchen"), Arcs.output("till", "Till")]),
    ], exposed=True)
    assert fire(net, "Write").landed
    [kitchen], [till] = net.place_named("Kitchen").tokens, net.place_named("Till").tokens
    assert kitchen == till and kitchen is not till


# --- only a placement function gives a placement -----------------------------------------------------------------


def placed_by_the_function(soups: list[str], salad: str):
    return soup_salad_soup(handed_on(soups, salad))


def placed_by_the_annotated_function(soups: list[str], salad: str) -> Placement:
    return soup_salad_soup(handed_on(soups, salad))


def pass_through(result: Any) -> Any:
    return result


@pytest.mark.parametrize("placement", [None, pass_through], ids=["no placement function", "one passing it on"])
def test_a_transition_function_that_returns_a_placement_fails_its_firing_as_it_lands(placement):
    net = counter(placement=placement, function=placed_by_the_function)
    outcome = fire(net, "Alternate")
    assert outcome.kind == "result"
    cause = outcome.error.__cause__
    assert isinstance(cause, TypeError)
    assert str(cause).startswith(
        "the transition function of transition 'Alternate' returned a Placement, which only a placement function gives."
    )
    assert net.place_named("Soups").tokens == ["leek", "pea"] and net.place_named("Salads").tokens == ["green"]
    assert net.place_named("Counter").tokens == []


@pytest.mark.parametrize("placement", [None, pass_through], ids=["no placement function", "one passing it on"])
@pytest.mark.parametrize("annotation", ["Placement", "Optional[Placement]", "an alias"])
def test_a_transition_function_whose_return_annotation_shows_a_placement_is_refused_when_the_net_is_built(placement, annotation):
    type Placed = Placement
    function = placed_by_the_annotated_function
    if annotation != "Placement":
        function = functools.wraps(placed_by_the_annotated_function)(lambda soups, salad: None)
        function.__annotations__ = {
            "soups": list[str], "salad": str, "return": Optional[Placement] if annotation != "an alias" else Placed,
        }
    with pytest.raises(TypeError, match=re.escape(
        "transition 'Alternate': its transition function's return annotation, ",
    )) as refused:
        counter(placement=placement, function=function)
    assert "shows a Placement, which only a placement function gives" in str(refused.value)


def test_a_placement_is_never_a_token():
    def given_as_a_value(soups: list[str], salad: str) -> Results:
        return Results(salad_out=Placement([("salad_out", salad)]), soup_out=[PassOn(soup) for soup in soups])

    net = counter(placement=None, function=given_as_a_value)
    outcome = fire(net, "Alternate")
    assert outcome.kind == "result"
    assert "a Placement is what a placement function answers, and is never a token" in str(outcome.error.__cause__)
    with pytest.raises(TypeError, match="a Placement is what a placement function answers, and is never a token"):
        NetOperations.build([Place("P", Any, [Placement([])])])


@pytest.mark.parametrize("answer, said", [
    (lambda result: Results(soup_out=result[0], salad_out=result[1]), "answered with Results"),
    (lambda result: [("soup_out", result[0][0])], "answered with list"),
    (lambda result: None, "answered with NoneType"),
], ids=["Results", "a list of pairs", "None"])
def test_a_placement_function_answers_a_placement_and_nothing_else(answer, said):
    net = counter(placement=Placements.function(answer, name="placed"))
    outcome = fire(net, "Alternate")
    assert outcome.kind == "result"
    assert str(outcome.error.__cause__) == (
        f"the placement function of transition 'Alternate', 'placed', {said}; it answers a Placement, an ordered "
        f"list of output arc names and tokens: return Placement([(\"arc\", token), ...])"
    )
    assert net.place_named("Soups").tokens == ["leek", "pea"] and net.place_named("Counter").tokens == []


# --- each pair is judged as the firing lands ---------------------------------------------------------------------


def faulty(*pairs_of: Callable[[list, Any], tuple[str, Any]]) -> PlacementFunction:
    """A placement function whose pairs are made from the soups and the salad."""
    def placed(result: tuple[list, Any]) -> Placement:
        soups, salad = result
        return Placement([pair(soups, salad) for pair in pairs_of])
    return Placements.function(placed, name="faulty")


SOUP_1 = lambda soups, salad: ("soup_out", soups[0])  # noqa: E731
SOUP_2 = lambda soups, salad: ("soup_out", soups[1])  # noqa: E731
SALAD = lambda soups, salad: ("salad_out", salad)  # noqa: E731

FAULTS: dict[str, tuple[PlacementFunction, type, str]] = {
    "an arc that is not the transition's": (
        faulty(SOUP_1, lambda soups, salad: ("bin", salad), SOUP_2), ValueError,
        "transition 'Alternate': pair 1 of its placement names 'bin', which is not an output arc of the transition; "
        "its output arcs are 'soup_out', 'salad_out'",
    ),
    "a token that does not fit": (
        faulty(SOUP_1, SALAD, SOUP_2, lambda soups, salad: ("salad_out", 7)), TypeError,
        "transition 'Alternate': pair 3 of its placement gives along output arc 'salad_out' to place 'Counter' a "
        "token of type int, which does not fit the place's type, str",
    ),
    "a passed-on token along the wrong arc": (
        faulty(SOUP_1, lambda soups, salad: ("soup_out", salad), SOUP_2), ValueError,
        "transition 'Alternate': output arc 'soup_out' to 'Counter' passes on the tokens of input arc 'soups', but "
        "the firing passed on along it a token input arc 'salad' took",
    ),
    "a passed-on token twice": (
        faulty(SOUP_1, SALAD, SOUP_1), ValueError, "along a second arc, to place 'Counter'",
    ),
    "a new token along an arc that passes on": (
        faulty(SOUP_1, SALAD, lambda soups, salad: ("soup_out", "fresh soup")), ValueError,
        "transition 'Alternate': output arc 'soup_out' to 'Counter' passes on the tokens of input arc 'soups', but "
        "the firing gave it a new token",
    ),
    "a number an arc does not allow": (
        faulty(SOUP_1, SALAD), ValueError,
        "transition 'Alternate': output arc 'soup_out' to 'Counter' declares as many as soups, 2 here for each "
        "firing, and this firing produced 1 along it",
    ),
    "a PassOn inside a token": (
        faulty(SOUP_1, SALAD, lambda soups, salad: ("soup_out", [soups[1]])), ValueError,
        "a PassOn inside the list that transition 'Alternate': pair 2 of its placement gives along output arc "
        "'soup_out'",
    ),
    "a Results as a token": (
        faulty(SOUP_1, SALAD, lambda soups, salad: ("soup_out", Results())), TypeError,
        "a Results gives a transition function's result by output arc name, and is never a token",
    ),
}


@pytest.mark.parametrize("fault", list(FAULTS))
def test_a_pair_at_fault_fails_the_firing_with_its_tokens_put_back(fault: str):
    placement, error, said = FAULTS[fault]
    net = counter(placement=placement)
    soups, salads = net.place_named("Soups"), net.place_named("Salads")
    ids = soups.token_ids, salads.token_ids
    outcome = fire(net, "Alternate")
    assert outcome.kind == "result"
    cause = outcome.error.__cause__
    assert isinstance(cause, error) and said in str(cause)
    assert (soups.tokens, salads.tokens) == (["leek", "pea"], ["green"])
    assert (soups.token_ids, salads.token_ids) == ids
    assert net.place_named("Counter").tokens == []
    assert [type(event).__name__ for event in net.drain_events() if isinstance(event, (Failed, Landed))] == ["Failed"]


def told(*pairs_of: Callable[[list, Any], tuple[str, Any]]) -> list[str]:
    """Each reason the firing fails for, in words."""
    return str(fire(counter(placement=faulty(*pairs_of)), "Alternate").error.__cause__).split("; also, ")


BIN = lambda soups, salad: ("bin", salad)  # noqa: E731
SEVEN = lambda soups, salad: ("salad_out", 7)  # noqa: E731
EIGHT = lambda soups, salad: ("soup_out", 8)  # noqa: E731
NO_BIN = "pair {} of its placement names 'bin', which is not an output arc of the transition; its output arcs are 'soup_out', 'salad_out'"
NO_FIT = "pair {} of its placement gives along output arc {!r} to place 'Counter' a token of type int"
TOO_FEW = "output arc 'soup_out' to 'Counter' declares as many as soups, 2 here for each firing, and this firing produced 1 along it"


@pytest.mark.parametrize("pairs, said", [
    ((BIN, SOUP_1, SALAD, SOUP_2, lambda soups, salad: ("floor", 1)),
     [NO_BIN.format(0), "pair 4 of its placement names 'floor', which is not an output arc"]),
    ((SEVEN, EIGHT, BIN), [NO_BIN.format(2), NO_FIT.format(1, "soup_out"), NO_FIT.format(0, "salad_out")]),
    ((SEVEN, SOUP_1, BIN), [NO_BIN.format(2), TOO_FEW, NO_FIT.format(0, "salad_out")]),
    ((SOUP_1, SOUP_2, SALAD, SEVEN, EIGHT), [NO_FIT.format(4, "soup_out"), NO_FIT.format(3, "salad_out")]),
    ((SOUP_1, SOUP_2, SEVEN, lambda soups, salad: ("salad_out", 9)), [NO_FIT.format(2, "salad_out")]),
], ids=["each name", "names, then arcs as declared", "a number", "a pair before its arc's number", "the first of one arc"])
def test_every_name_that_is_no_output_arc_is_told_and_then_the_first_fault_of_each_arc_in_the_order_declared(pairs, said):
    """As for a result by name (``rules/arcs.md`` 23), whatever the order of the pairs."""
    reasons = told(*pairs)
    assert len(reasons) == len(said) and all(each in reason for each, reason in zip(said, reasons)), reasons


def test_the_error_of_a_placement_wrong_twice_is_of_the_kind_of_the_first():
    assert isinstance(fire(counter(placement=faulty(SEVEN, BIN)), "Alternate").error.__cause__, ValueError)
    assert isinstance(fire(counter(placement=faulty(SEVEN, EIGHT)), "Alternate").error.__cause__, TypeError)


@pytest.mark.parametrize("pairs, said", [
    ("not a list", "a Placement is an ordered list of (output arc name, token) pairs, not str"),
    ({"soup_out": 1}, "a Placement is an ordered list of (output arc name, token) pairs, not dict"),
    ({("soup_out", 1)}, "a Placement is an ordered list of (output arc name, token) pairs, not set"),
    ([("soup_out", 1, 2)], "pair 0 of a Placement is ('soup_out', 1, 2); each pair is a tuple of an output arc's"),
    ([["soup_out", 1]], "pair 0 of a Placement is ['soup_out', 1]; each pair is a tuple"),
    ([(1, "leek")], "pair 0 of a Placement names its output arc by 1; an arc is named by a string"),
])
def test_a_placement_is_an_ordered_list_of_pairs_of_an_arc_name_and_a_token(pairs, said):
    with pytest.raises(TypeError, match=re.escape(said)):
        Placement(pairs)


def test_a_placement_is_frozen_and_compared_by_its_pairs():
    placement = Placement(pair for pair in [("a", 1), ("b", 2)])
    assert placement.pairs == (("a", 1), ("b", 2))
    assert placement == Placement([("a", 1), ("b", 2)]) != Placement([("b", 2), ("a", 1)])
    assert repr(placement) == "Placement([('a', 1), ('b', 2)])"
    with pytest.raises(AttributeError, match="a Placement cannot be changed"):
        placement._pairs = ()  # type: ignore[misc]
    with pytest.raises(TypeError, match="Placement cannot be subclassed"):
        type("Mine", (Placement,), {})


# --- its name ----------------------------------------------------------------------------------------------------


def test_a_function_goes_by_its_own_name_and_one_without_by_the_name_given():
    named = counter().transitions[0].placement_function
    assert named == PlacementFunction(function="soup_salad_soup", call=soup_salad_soup)
    given = Placements.function(lambda result: soup_salad_soup(result), name="interleave")
    assert counter(placement=given).transitions[0].placement_function is given
    assert Placements.function(soup_salad_soup).function == "soup_salad_soup"


class Interleaver:
    def __call__(self, result: Any) -> Placement:
        return soup_salad_soup(result)


@pytest.mark.parametrize("function", [
    lambda result: soup_salad_soup(result), functools.partial(soup_salad_soup), Interleaver(),
], ids=["a lambda", "a partial", "a callable object"])
def test_a_function_without_a_name_of_its_own_is_refused_unless_given_one(function):
    with pytest.raises(ValueError, match=re.escape(
        "the placement function of transition 'Alternate' is a lambda, a partial or a callable object, which has "
        "no name of its own: name it with Placements.function(f, name=\"...\"), or define the function with def"
    )):
        counter(placement=function)
    with pytest.raises(ValueError, match=re.escape(
        "Placements.function needs a name for a function without one of its own, a lambda, a partial or a callable "
        "object: give it name=\"...\", or define the function with def"
    )):
        Placements.function(function)
    assert fire(counter(placement=Placements.function(function, name="interleave")), "Alternate").landed


@pytest.mark.parametrize("name, said", [
    ("", "Placements.function is given a name of one character or more"),
    ("same_key", "'same_key' is a standard filter's or guard's name; a designer's function is named otherwise"),
])
def test_a_name_is_refused_as_a_guards_is(name, said):
    with pytest.raises(ValueError, match=re.escape(said)):
        Placements.function(soup_salad_soup, name=name)


def test_a_name_given_to_another_function_of_the_net_is_refused_when_the_net_is_built():
    def other(result: Any) -> Placement:
        return soup_salad_soup(result)

    def soups_are_hot(soups: list[str]) -> bool:
        return True

    with pytest.raises(ValueError, match=re.escape(
        "the guard of transition 'Alternate' is named 'soups_are_hot', as a function of the placement function of "
        "transition 'Alternate' is, but is another function; a name names one function in a net, among its filters, "
        "guards, priorities, selector, timings, deadlines, waits between tries, placement functions and binding "
        "functions: name the two apart"
    )):
        NetOperations.build([
            Place("Soups", str, ["leek", "pea"]), Place("Salads", str, ["green"]), Place("Counter", str),
            Transition(
                "Alternate", handed_on, guard=Guards.function(soups_are_hot),
                placement_function=Placements.function(other, name="soups_are_hot"),
                inputs=[Arcs.take("soups", "Soups", list_of=2), Arcs.take("salad", "Salads")],
                outputs=[
                    Arcs.output("soup_out", "Counter", passes_on="soups"),
                    Arcs.output("salad_out", "Counter", passes_on="salad"),
                ],
            ),
        ])


def test_one_function_given_to_two_transitions_is_one_name():
    shared = Placements.function(lambda x: Placement([("out", x)]), name="shared")
    net = NetOperations.build([
        Place("In", int, [1]), Place("Also", int, [2]), Place("Out", int),
        Transition("A", lambda x: x, placement_function=shared, inputs=[Arcs.take("x", "In")],
                   outputs=[Arcs.output("out", "Out")]),
        Transition("B", lambda x: x, placement_function=shared, inputs=[Arcs.take("x", "Also")],
                   outputs=[Arcs.output("out", "Out")]),
    ])
    assert [transition.placement_function for transition in net.transitions] == [shared, shared]


def test_anything_but_a_function_is_refused():
    with pytest.raises(TypeError, match="the placement function of transition 'Alternate' is a function, not str"):
        counter(placement="soup_salad_soup")  # type: ignore[arg-type]


def test_it_is_given_by_keyword_alone():
    with pytest.raises(TypeError, match="at most 6 positional"):
        Transition("T", handed_on, None, None, 0.0, None, soup_salad_soup)  # type: ignore[misc]


def test_it_is_drawn_in_its_transitions_box_after_the_guard():
    def soups_are_hot(soups: list[str]) -> bool:
        return True

    transition = counter().transitions[0].model_copy(update={"guard": Guards.function(soups_are_hot)})
    rows = [row for row, _what in NodeLabel.transition_rows(transition)]
    assert rows == ["Alternate", "[soups_are_hot]", "placement soup_salad_soup", "(handed_on)"]
    assert [row for row, _what in NodeLabel.transition_rows(counter(None, by_name).transitions[0])] == [
        "Alternate", "(by_name)",
    ]


def test_it_is_listed_on_the_wire_by_its_name_where_declared():
    given = Placements.function(lambda result: soup_salad_soup(result), name="interleave")
    [listed] = Topologies.of(counter(placement=given)).transitions
    assert listed.placement_function == {"function": "interleave"}
    assert listed.model_dump(exclude_none=True)["placement_function"] == {"function": "interleave"}
    [unlisted] = Topologies.of(counter(None, by_name)).transitions
    assert unlisted.placement_function is None


@pytest.mark.parametrize("given, said", [
    ({}, "a placement function is an object with its name as 'function', not {}"),
    ({"function": ""}, "a placement function is an object with its name as 'function'"),
    ({"function": "interleave", "arcs": []}, "placement function 'interleave' is its name alone, with no arcs"),
])
def test_a_reader_refuses_a_placement_function_with_no_name_or_with_more_than_its_name(given, said):
    [listed] = Topologies.of(counter()).transitions
    raw = {**listed.model_dump(exclude_none=True), "placement_function": given}
    with pytest.raises(ValueError, match=re.escape(said)):
        wire.TopologyTransition.model_validate(raw)
    assert wire.TopologyTransition.model_validate({**raw, "placement_function": {"function": "interleave"}})
