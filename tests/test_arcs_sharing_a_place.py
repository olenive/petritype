"""Several input arcs of one transition on one place, each with tokens of its own
(``arcs.md`` 10): the arcs of a number choose by the search, then a reset arc takes
what they left, then a survey arc reads what is left, whatever the order declared.
The transition is enabled only when a binding that fits exists, a launch refuses
without taking anything when none does, and a failed firing puts its tokens back
in their order. Two reset arcs, or two survey arcs, on one place are refused when
the net is built.

Several output arcs of one transition into one place, each carrying something else
(``arcs.md`` 21): their tokens arrive in the order declared, a token passed back to
its own place in its old position, and the place needs room for the sum of their
mosts (``places.md`` 8). Two arcs of new tokens, or two passing on one input arc,
into one place are refused when the net is built.
"""

import asyncio
import json
import re
import shutil
import subprocess
from dataclasses import dataclass

import pytest

from petritype import (
    Guards, HeldBack, NotEnabledError, PassOn, Placement, PlaceLimits, Results, TokensBeingReadError,
    TransitionStatuses,
)
from petritype.core.filters import Filters
from petritype.core.net_components import (
    Arcs,
    HeldTokens,
    InputArc,
    NestedNets,
    Net,
    NetOperations,
    Transition,
    Place,
    TransitionFailedError,
)
from firing_helpers import fire_and_land


def test_multiple_consuming_arcs_same_place_require_enough_tokens():
    def add(a: int, b: int) -> int:
        return a + b

    net = NetOperations.build(
        [
            Place("P", int, tokens=[10]),
            Place("Out", int),
            Transition(
                "Add", add,
                inputs=[Arcs.take("a", "P"), Arcs.take("b", "P")],
                outputs=[Arcs.output("out", "Out")],
            ),
        ],
        exposed=True,
    )
    places, incoming, reads = NetOperations.maps(net)
    transition = net.transitions[0]

    assert not TransitionStatuses.of(net, transition.name).enabling.enabled
    # Taking the tokens directly must raise without popping or losing the single token.
    with pytest.raises(ValueError):
        NetOperations._stage_1_extract_argument_tokens_from_places(
            transition, incoming, places, transition_names_to_read_arcs=reads, net_params=net.params
        )
    assert net.place_named("P").tokens == [10]

    # With a second token, it becomes enabled and consumes both in FIFO order.
    NestedNets.put(net, "P", [25])
    assert TransitionStatuses.of(net, transition.name).enabling.enabled
    fired = asyncio.run(fire_and_land(net, times=1))
    assert fired == 1
    assert net.place_named("P").tokens == []
    assert net.place_named("Out").tokens == [35]


def test_multiple_consuming_arcs_same_place_put_back_in_order_on_failure():
    def boom(a: int, b: int) -> int:
        raise RuntimeError(f"boom {a} {b}")

    net = NetOperations.build(
        [
            Place("P", int, tokens=[1, 2, 3]),
            Place("Out", int),
            Transition(
                "Boom", boom,
                inputs=[Arcs.take("a", "P"), Arcs.take("b", "P")],
                outputs=[Arcs.output("out", "Out")],
            ),
        ],
    )
    with pytest.raises(TransitionFailedError):
        asyncio.run(fire_and_land(net, times=1))
    assert net.place_named("P").tokens == [1, 2, 3]


def a_and_b(a, b) -> int:
    return 0


def a_and_bs(a, b: list[int]) -> int:
    return 0


def as_and_b(a: list[int], b) -> int:
    return 0


def as_and_bs(a: list[int], b: list[int]) -> int:
    return 0


FUNCTIONS = {(False, False): a_and_b, (False, True): a_and_bs, (True, False): as_and_b, (True, True): as_and_bs}


def on_p(a: InputArc, b: InputArc) -> Net:
    """``T`` with arcs ``a`` and ``b``, a transition function that agrees with what
    they hand it, and ``P`` holding two tokens."""
    function = FUNCTIONS[(a.list_of is not None, b.list_of is not None)]
    return NetOperations.build([
        Place("P", int, tokens=[1, 2]),
        Place("Out", int),
        Transition("T", function, inputs=[a, b], outputs=[Arcs.output("out", "Out")]),
    ])


TAKE, RESET, WEIGHT = Arcs.take("a", "P"), Arcs.take("a", "P", list_of="all"), Arcs.take("a", "P", list_of=2)
SURVEY = Arcs.read("a", "P", list_of="all")

# The pairs refused, as the message names the two arcs, in declaration order.
REFUSED = {
    "two reset arcs": (RESET, Arcs.take("b", "P", list_of="all"), "reset arc 'a' and reset arc 'b'"),
    "two survey arcs": (SURVEY, Arcs.read("b", "P", list_of="all", at_least=1), "survey arc 'a' and survey arc 'b'"),
}


@pytest.mark.parametrize("case", REFUSED, ids=list(REFUSED))
def test_two_reset_arcs_or_two_survey_arcs_on_one_place_are_refused(case):
    """Each would claim every token the arcs before it left."""
    a, b, named = REFUSED[case]
    with pytest.raises(ValueError, match=re.escape(f"transition 'T' has {named} on 'P'; ")):
        on_p(a, b)


def test_the_refusal_says_what_to_write_instead():
    with pytest.raises(ValueError, match=re.escape(
        "transition 'T' has reset arc 'a' and reset arc 'b' on 'P'; of one transition on one place at most one arc "
        "takes all and one reads all, since each is given all its filter accepts that the arcs before it left. Join "
        "the two into one arc whose filter accepts what both would, or split the work between two transitions ["
    )):
        on_p(RESET, Arcs.take("b", "P", list_of="all"))


def test_the_refusal_names_the_first_arc_of_all_declared_with_another_of_its_kind():
    def function(a: list[int], b: list[int], c: int, d: list[int], e: list[int], f: list[int]) -> int:
        return 0

    with pytest.raises(ValueError, match=re.escape("transition 'T' has survey arc 'b' and survey arc 'd' on 'Q'; ")):
        NetOperations.build([
            Place("P", int), Place("Q", int), Place("R", int),
            Transition("T", function, inputs=[
                Arcs.take("a", "P", list_of="all"), Arcs.read("b", "Q", list_of="all"), Arcs.take("c", "Q"),
                Arcs.read("d", "Q", list_of="all"), Arcs.take("e", "R", list_of="all"),
                Arcs.take("f", "R", list_of="all"),
            ]),
        ])


SHARED = {
    "two takes": (TAKE, Arcs.take("b", "P")),
    "a take beside a weight": (TAKE, Arcs.take("b", "P", list_of=2)),
    "a take and a filtered take": (TAKE, Arcs.take("b", "P", filter=Filters.function(lambda n: True, name="any"))),
    "a take beside a reset arc": (TAKE, Arcs.take("b", "P", list_of="all")),
    "a reset arc beside a take": (RESET, Arcs.take("b", "P")),
    "a weight beside a reset arc with a least": (WEIGHT, Arcs.take("b", "P", list_of="all", at_least=1)),
    "a take beside a read arc": (TAKE, Arcs.read("b", "P")),
    "a reset arc beside a survey arc": (RESET, Arcs.read("b", "P", list_of="all")),
    "two read arcs": (Arcs.read("a", "P"), Arcs.read("b", "P")),
    "a reset arc beside a read arc": (RESET, Arcs.read("b", "P")),
    "a read arc beside a take": (Arcs.read("a", "P"), Arcs.take("b", "P")),
}
INHIBITED = {
    "a take": TAKE, "a reset arc": RESET, "a weight": WEIGHT, "a read arc": Arcs.read("a", "P"),
    "a survey arc": Arcs.read("a", "P", list_of="all"), "an inhibitor arc": Arcs.inhibit("a", "P", count=3),
}


@pytest.mark.parametrize("case", SHARED, ids=list(SHARED))
def test_any_other_two_input_arcs_share_a_place(case):
    on_p(*SHARED[case])


@pytest.mark.parametrize("case", INHIBITED, ids=list(INHIBITED))
def test_an_inhibitor_arc_shares_a_place_with_any_arc(case):
    arc = INHIBITED[case]

    def one(a) -> int:
        return 0

    def every(a: list[int]) -> int:
        return 0

    def nothing() -> int:
        return 0

    function = nothing if arc.does == "inhibit" else every if arc.list_of is not None else one
    NetOperations.build([
        Place("P", int, tokens=[1, 2]),
        Transition("T", function, inputs=[arc, Arcs.inhibit("held", "P", count=3)]),
    ])


def test_take_plus_weight_same_place_needs_a_token_for_each():
    """A take and a weight of two on one place: the take gets the front token and
    the weight the two behind it, so one token is not enough; with three, each arc
    gets its own."""

    def split(a: int, rest: list[int]) -> int:
        return a * 100 + sum(rest)

    net = NetOperations.build(
        [
            Place("P", int, tokens=[1]),
            Place("Out", int),
            Transition(
                "Split", split,
                inputs=[Arcs.take("a", "P"), Arcs.take("rest", "P", list_of=2)],
                outputs=[Arcs.output("out", "Out")],
            ),
        ],
        exposed=True,
    )
    places, incoming, reads = NetOperations.maps(net)
    transition = net.transitions[0]
    assert not TransitionStatuses.of(net, transition.name).enabling.enabled
    with pytest.raises(ValueError):
        NetOperations._stage_1_extract_argument_tokens_from_places(
            transition, incoming, places, transition_names_to_read_arcs=reads, net_params=net.params
        )
    assert net.place_named("P").tokens == [1]

    NestedNets.put(net, "P", [2, 3])
    assert TransitionStatuses.of(net, transition.name).enabling.enabled
    binding = NetOperations.bind_stage_1(transition, incoming, places, reads, net.params)
    assert binding is not None
    assert [(tuple(item.indices), len(item.indices)) for item in binding.incoming] == [((0,), 1), ((1, 2), 2)]
    fired = asyncio.run(fire_and_land(net, times=1))
    assert fired == 1
    assert net.place_named("P").tokens == []
    assert net.place_named("Out").tokens == [105]


def pair_of(a: int) -> Results:
    return Results(first=a, second=a + 1)


def out_and_also(a: int) -> Results:
    return Results(out=a, also=a + 1)


def same(a: int) -> int:
    return a


@pytest.mark.parametrize("function", [same, pair_of], ids=["by type", "by arc name"])
def test_two_output_arcs_of_new_tokens_into_one_place_are_refused_at_construction(function):
    """Refused before what the places take is checked: one arc with a count or a
    range says the same."""
    with pytest.raises(ValueError, match="transition 'T' has two output arcs to 'Out'") as refused:
        NetOperations.build([
            Place("In", int, [1]), Place("Out", int),
            Transition("T", function, inputs=[Arcs.take("a", "In")],
                       outputs=[Arcs.output("first", "Out"), Arcs.output("second", "Out")]),
        ])
    assert "declare one arc with a count, count=2, or a range, at_least=0, at_most=2" in str(refused.value)
    assert "list" not in str(refused.value), "a list on one arc is no longer the advice"


def test_output_arcs_from_one_transition_to_two_places_and_from_two_transitions_to_one_place_stay_allowed():
    net = NetOperations.build([
        Place("In", int, [1]), Place("Also In", int, [5]),
        Place("Out", int), Place("Also", int),
        Transition(
            "T", out_and_also,
            inputs=[Arcs.take("a", "In")],
            outputs=[Arcs.output("out", "Out"), Arcs.output("also", "Also")],
        ),
        Transition("U", same, inputs=[Arcs.take("a", "Also In")], outputs=[Arcs.output("out", "Out")]),
    ])
    asyncio.run(fire_and_land(net, times=None))
    assert net.place_named("Out").tokens == [1, 5] and net.place_named("Also").tokens == [2]


# --- the examples of the rules for arcs sharing a place --------------------------------------------


def fire(net: Net, name: str) -> None:
    """Fire ``name`` and land it: a failure raises."""
    firing = asyncio.run(NetOperations.fire(net, name, wait=True))
    assert firing is not None


@dataclass(frozen=True)
class Person:
    name: str
    years: int


@pytest.mark.parametrize("senior_first", [True, False])
def test_two_read_arcs_each_read_a_token_of_their_own(senior_first):
    def review(senior: Person, junior: Person) -> str:
        return f"{senior.name} reviews {junior.name}"

    senior = Arcs.read("senior", "Staff", filter=Filters.at_least("years", 5))
    junior = Arcs.read("junior", "Staff", filter=Filters.less_than("years", 5))
    staff = [Person("Ann", 2), Person("Bo", 7), Person("Cy", 1)]
    net = NetOperations.build([
        Place("Staff", Person, staff, keys=("years",)), Place("Done", str),
        Transition("Review", review, inputs=[senior, junior] if senior_first else [junior, senior],
                   outputs=[Arcs.output("done", "Done")]),
    ])
    fire(net, "Review")
    assert net.place_named("Done").tokens == ["Bo reviews Ann"]
    assert net.place_named("Staff").tokens == staff


@pytest.mark.parametrize("refuse_a, seen", [(False, "A, then B C"), (True, "B, then A C")])
def test_a_survey_declared_first_reads_what_the_take_left(refuse_a, seen):
    def compare(rest: list[str], order: str) -> str:
        return f"{order}, then {' '.join(rest)}"

    def not_a(order: str) -> bool:
        return order != "A"

    net = NetOperations.build([
        Place("Queue", str, ["A", "B", "C"]), Place("Seen", str),
        Transition(
            "Compare", compare, guard=Guards.function(not_a) if refuse_a else None,
            inputs=[Arcs.read("rest", "Queue", list_of="all"), Arcs.take("order", "Queue")],
            outputs=[Arcs.output("seen", "Seen")],
        ),
    ])
    fire(net, "Compare")
    assert net.place_named("Seen").tokens == [seen]


def test_a_take_and_a_reset_on_one_place_put_back_as_they_were_when_the_transition_function_fails():
    def fail(one: int, rest: list[int]) -> None:
        raise RuntimeError("no")

    net = NetOperations.build([
        Place("P", int, [1, 2, 3]),
        Transition("T", fail, inputs=[Arcs.take("one", "P"), Arcs.take("rest", "P", list_of="all")]),
    ], exposed=True)
    before = list(net.place_named("P").token_ids)
    with pytest.raises(TransitionFailedError):
        asyncio.run(fire_and_land(net))
    assert net.place_named("P").tokens == [1, 2, 3] and list(net.place_named("P").token_ids) == before


@pytest.mark.parametrize("reset_first", [True, False])
def test_a_reset_arc_chooses_before_a_survey_arc_whatever_the_order_declared(reset_first):
    def sort(odd: list[int], rest: list[int]) -> str:
        return f"{odd} {rest}"

    odd = Arcs.take("odd", "Shelf", list_of="all", filter=Filters.function(lambda n: n % 2 == 1, name="odd"))
    rest = Arcs.read("rest", "Shelf", list_of="all")
    net = NetOperations.build([
        Place("Shelf", int, [1, 2, 3]), Place("Seen", str),
        Transition("Sort", sort, inputs=[odd, rest] if reset_first else [rest, odd],
                   outputs=[Arcs.output("seen", "Seen")]),
    ])
    fire(net, "Sort")
    assert net.place_named("Seen").tokens == ["[1, 3] [2]"] and net.place_named("Shelf").tokens == [2]


def test_a_reset_arc_beside_a_take_leaves_the_minimum():
    def function(one: int, rest: list[int]) -> str:
        return f"{one} {rest}"

    net = NetOperations.build([
        Place("P", int, [1, 2, 3, 4, 5], minimum=2), Place("Seen", str),
        Transition("T", function, inputs=[Arcs.take("one", "P"), Arcs.take("rest", "P", list_of="all")],
                   outputs=[Arcs.output("seen", "Seen")]),
    ])
    fire(net, "T")
    assert net.place_named("Seen").tokens == ["1 [2, 3]"] and net.place_named("P").tokens == [4, 5]


def test_a_reset_arc_held_back_by_the_minimum_is_told_with_what_the_take_beside_it_takes():
    def function(one: int, rest: list[int]) -> None:
        return None

    net = NetOperations.build([
        Place("P", int, [1, 2, 3, 4, 5], minimum=2),
        Transition("T", function, inputs=[Arcs.take("one", "P"), Arcs.take("rest", "P", list_of="all", at_least=3)]),
    ])
    assert TransitionStatuses.of(net, "T").held_back == HeldBack(limit="minimum", arc="rest", place="P", asked=4, had=3)
    with pytest.raises(NotEnabledError, match=re.escape(
        "place 'P' keeps 2: 5 are present and the firing would take 4"
    )):
        fire(net, "T")


@pytest.mark.parametrize("arcs, said", [
    ((Arcs.take("one", "P"), Arcs.read("two", "P", list_of=2)),
     "input arc 'one' takes 1 token and read arc 'two' reads 2 tokens from place 'P' to transition 'T', but their "
     "place has a capacity of 2: a firing needs 3 present"),
    ((Arcs.take("two", "P", list_of=2), Arcs.take("rest", "P", list_of="all", at_least=2)),
     "input arc 'two' takes 2 tokens and reset arc 'rest' takes all with at_least=2 from place 'P' to transition "
     "'T', but their place has a capacity of 2"),
    ((Arcs.read("one", "P"), Arcs.read("rest", "P", list_of="all", at_least=2)),
     "read arc 'one' reads 1 token and survey arc 'rest' reads all with at_least=2 from place 'P'"),
])
def test_arcs_on_one_place_that_no_firing_could_ever_fit_are_refused_when_built(arcs, said):
    def function(**given) -> None:
        return None

    lists = {arc.name for arc in arcs if arc.list_of is not None}
    function.__annotations__ = {arc.name: list[int] if arc.name in lists else int for arc in arcs} | {"return": None}
    with pytest.raises(ValueError, match=re.escape(said) + ".* could never be enabled"):
        NetOperations.build([Place("P", int, capacity=2), Transition("T", function, inputs=list(arcs))])


def test_a_take_beside_a_read_fits_where_what_it_reads_is_within_the_minimum():
    def function(one: int, two: list[int]) -> None:
        return None

    NetOperations.build([
        Place("P", int, capacity=3, minimum=2),
        Transition("T", function, inputs=[Arcs.take("one", "P"), Arcs.read("two", "P", list_of=2)]),
    ])


def test_a_read_arc_declared_first_reads_the_token_another_firing_reads():
    def look(one: int) -> None:
        return None

    def function(seen: int, kept: int) -> str:
        return f"read {seen}, took {kept}"

    net = NetOperations.build([
        Place("P", int, [2, 1]), Place("Seen", str),
        Transition("Hold", look, inputs=[Arcs.read("one", "P", filter=Filters.function(lambda n: n == 1, name="one"))],
                   waits_for_launch=True),
        Transition("T", function, inputs=[Arcs.read("seen", "P"), Arcs.take("kept", "P")],
                   outputs=[Arcs.output("out", "Seen")]),
    ])
    held = asyncio.run(NetOperations.fire(net, "Hold"))
    assert held is not None and held.reserved
    fire(net, "T")
    assert net.place_named("Seen").tokens == ["read 1, took 2"]


def test_a_batch_survey_reads_what_is_left_after_every_time_and_its_least_bounds_the_times():
    def pack(item: list[int], left: list[int]) -> list[str]:
        return [f"{item} {left}"] * len(item)

    net = NetOperations.build([
        Place("Shelf", int, [1, 2, 3, 4, 5]), Place("Seen", str),
        Transition("Pack", pack, batch=True,
                   inputs=[Arcs.take("item", "Shelf", list_of=1), Arcs.read("left", "Shelf", list_of="all", at_least=2)],
                   outputs=[Arcs.output("seen", "Seen")]),
    ])
    fire(net, "Pack")
    assert net.place_named("Seen").tokens == ["[1, 2, 3] [4, 5]"] * 3
    assert net.place_named("Shelf").tokens == [4, 5]


@pytest.mark.parametrize("take_first", [True, False])
def test_a_batch_never_takes_the_token_its_read_arc_read(take_first):
    def function(item: list[int], seen: int) -> list[str]:
        return [f"{item} {seen}"] * len(item)

    item, seen = Arcs.take("item", "P", list_of=1), Arcs.read("seen", "P")
    net = NetOperations.build([
        Place("P", int, [1, 2, 3]), Place("Seen", str),
        Transition("T", function, batch=True, inputs=[item, seen] if take_first else [seen, item],
                   outputs=[Arcs.output("seen", "Seen")]),
    ])
    fire(net, "T")
    expected = "[1, 3] 2" if take_first else "[2, 3] 1"
    assert net.place_named("Seen").tokens == [expected] * 2
    assert net.place_named("P").tokens == ([2] if take_first else [1])


@dataclass(frozen=True)
class Player:
    name: str
    rank: int


def test_same_key_pairs_two_arcs_on_one_place_and_a_token_is_never_its_own_partner():
    def match(first: Player, second: Player) -> str:
        return f"{first.name} and {second.name}"

    net = NetOperations.build([
        Place("Lobby", Player, [Player("Ann", 3), Player("Ben", 5), Player("Cy", 3)], keys=("rank",)),
        Place("Games", str),
        Transition("Match", match, guard=Guards.same_key(("first", "rank"), ("second", "rank")),
                   inputs=[Arcs.take("first", "Lobby"), Arcs.take("second", "Lobby")],
                   outputs=[Arcs.output("game", "Games")]),
    ])
    fire(net, "Match")
    assert net.place_named("Games").tokens == ["Ann and Cy"]
    assert [player.name for player in net.place_named("Lobby").tokens] == ["Ben"]


def test_the_enabling_degree_counts_no_firing_whose_only_token_another_counted_firing_reads():
    """The first firing counted takes 1 and reads 2, the second takes 3 and reads
    2, and a third would have only 2, which they read, to take."""
    def function(kept: int, seen: int) -> None:
        return None

    net = NetOperations.build([
        Place("P", int, [1, 2, 3]),
        Transition("T", function, inputs=[Arcs.take("kept", "P"), Arcs.read("seen", "P")], auto_concurrency=3,
                   waits_for_launch=True),
    ])
    transition = net.transition_named("T")
    assert transition is not None
    assert TransitionStatuses.of(net, transition.name).enabling.enabling_degree == 2
    for _ in range(2):
        firing = asyncio.run(NetOperations.fire(net, "T"))
        assert firing is not None and firing.reserved
    assert not TransitionStatuses.of(net, transition.name).enabling.enabled
    with pytest.raises(NotEnabledError):
        asyncio.run(NetOperations.fire(net, "T"))


@pytest.mark.parametrize("reaching_first", [False, True])
def test_two_arcs_on_one_place_of_nets_find_the_binding_that_fits_whatever_the_order_declared(reaching_first):
    """``Rank`` holds a taxi with room in its ``Driver`` and one whose ``Driver`` is
    full; arc ``b`` may put a driver in, so it needs the first, and ``a`` takes the
    other."""
    def taxi(driver: list[str]) -> Net:
        return NetOperations.build([Place("Driver", str, driver, capacity=1)], exposed=True)

    def function(a: Net, b: Net) -> None:
        return None

    room, full = taxi([]), taxi(["Ann"])
    a, b = Arcs.take("a", "Rank"), Arcs.take("b", "Rank", reaches=[Arcs.reach("Driver", at_most=1)])
    net = NetOperations.build([
        Place("Rank", Net, [room, full], nested=True, stepping="passive"),
        Transition("T", function, inputs=[b, a] if reaching_first else [a, b], inline=True),
    ], exposed=True)
    transition = net.transition_named("T")
    assert transition is not None
    assert TransitionStatuses.of(net, transition.name).enabling.enabled
    fire(net, "T")
    assert net.place_named("Rank").tokens == []


def test_the_search_goes_back_where_a_limit_refuses_what_the_arcs_chose():
    """An output arc of three tokens into the place the arcs take from: the take of
    1 leaves the reset only 3, too few to make room, so the take goes on to 2 and
    the reset takes 1 and 3."""
    def function(one: int, odd: list[int]) -> list[int]:
        return [one, *odd]

    net = NetOperations.build([
        Place("P", int, [1, 2, 3], capacity=3),
        Transition("T", function, inputs=[
            Arcs.take("one", "P"), Arcs.take("odd", "P", list_of="all", filter=Filters.function(
                lambda n: n % 2 == 1, name="odd")),
        ], outputs=[Arcs.output("back", "P", count=3)]),
    ])
    fire(net, "T")
    assert net.place_named("P").tokens == [2, 1, 3]


def test_the_search_goes_back_to_an_arc_that_took_the_one_token_a_later_arc_accepts():
    def function(any_one: int, the_one: int) -> str:
        return f"{any_one} {the_one}"

    net = NetOperations.build([
        Place("P", int, [1, 2]), Place("Seen", str),
        Transition("T", function, inputs=[
            Arcs.take("any_one", "P"), Arcs.take("the_one", "P", filter=Filters.function(lambda n: n == 1, name="one")),
        ], outputs=[Arcs.output("seen", "Seen")]),
    ])
    fire(net, "T")
    assert net.place_named("Seen").tokens == ["2 1"]


def test_the_search_goes_back_to_a_read_arc_that_could_read_the_token_in_use_a_reset_arc_would_take():
    """Token 2 is read by a reserved firing, so the reset arc may not take it; the
    read arc reads it instead, and the reset arc takes the others."""
    def look(two: int) -> None:
        return None

    def function(seen: int, rest: list[int]) -> str:
        return f"{seen} {rest}"

    net = NetOperations.build([
        Place("P", int, [1, 2, 3]), Place("Seen", str),
        Transition("Hold", look, inputs=[Arcs.read("two", "P", filter=Filters.function(lambda n: n == 2, name="two"))],
                   waits_for_launch=True),
        Transition("T", function, inputs=[Arcs.read("seen", "P"), Arcs.take("rest", "P", list_of="all")],
                   outputs=[Arcs.output("out", "Seen")]),
    ])
    held = asyncio.run(NetOperations.fire(net, "Hold"))
    assert held is not None and held.reserved
    fire(net, "T")
    assert net.place_named("Seen").tokens == ["2 [1, 3]"]


def test_the_search_goes_back_where_the_guard_refuses_what_a_survey_arc_is_left():
    def function(one: int, rest: list[int]) -> str:
        return f"{one} {rest}"

    def small(rest: list[int]) -> bool:
        return sum(rest) <= 4

    net = NetOperations.build([
        Place("P", int, [1, 2, 3]), Place("Seen", str),
        Transition("T", function, guard=Guards.function(small),
                   inputs=[Arcs.take("one", "P"), Arcs.read("rest", "P", list_of="all")],
                   outputs=[Arcs.output("seen", "Seen")]),
    ])
    fire(net, "T")
    assert net.place_named("Seen").tokens == ["2 [1, 3]"]


def test_the_search_goes_back_to_an_arc_whose_token_would_spare_a_reset_arc_the_token_in_use():
    """Minimum 1 bounds the reset arc to the oldest even token left. Token 2 is in
    use: with ``b`` = 0 or ``a`` = 0 the reset arc's one token is 2, so the search
    goes back until ``b`` = 4 and ``a`` = 1 leave it 0."""
    def look(two: int) -> None:
        return None

    def function(b: int, a: int, r: list[int]) -> str:
        return f"{b} {a} {r}"

    even = Filters.function(lambda n: n % 2 == 0, name="even")
    net = NetOperations.build([
        Place("P", int, [0, 2, 1, 4], minimum=1), Place("Seen", str),
        Transition("Hold", look, inputs=[Arcs.read("two", "P", filter=TWO)], waits_for_launch=True),
        Transition("T", function, inputs=[
            Arcs.take("b", "P", filter=even), Arcs.take("a", "P"), Arcs.take("r", "P", list_of="all", filter=even),
        ], outputs=[Arcs.output("seen", "Seen")]),
    ])
    held = asyncio.run(NetOperations.fire(net, "Hold"))
    assert held is not None and held.reserved
    fire(net, "T")
    assert net.place_named("Seen").tokens == ["4 1 [0]"]


def test_the_search_goes_back_to_an_arc_that_took_the_one_token_a_reset_arc_left_a_survey_arc():
    def function(one: int, odd: list[int], rest: list[int]) -> str:
        return f"{one} {odd} {rest}"

    net = NetOperations.build([
        Place("P", int, [2, 1, 3]), Place("Seen", str),
        Transition("T", function, inputs=[
            Arcs.take("one", "P"), Arcs.take("odd", "P", list_of="all", filter=Filters.function(
                lambda n: n % 2 == 1, name="odd")), Arcs.read("rest", "P", list_of="all", at_least=1),
        ], outputs=[Arcs.output("seen", "Seen")]),
    ])
    fire(net, "T")
    assert net.place_named("Seen").tokens == ["1 [3] [2]"]


# --- output arcs sharing a place (stage 2) ----------------------------------------------------------


@dataclass(frozen=True)
class Dancer:
    name: str
    lady: bool


def dance(lady: Dancer, gentleman: Dancer) -> Results:
    return Results(lady_back=PassOn(lady), gentleman_back=PassOn(gentleman))


def ballroom(function=dance, **transition: object) -> Net:
    """``Ballroom`` of [Ann, Bob, Cy, Dee]; ``Dance`` takes a lady and a gentleman and
    passes both back."""
    return NetOperations.build([
        Place("Ballroom", Dancer, [Dancer("Ann", True), Dancer("Bob", False), Dancer("Cy", True), Dancer("Dee", False)]),
        Transition(
            "Dance", function,
            inputs=[
                Arcs.take("lady", "Ballroom", filter=Filters.function(lambda d: d.lady, name="lady")),
                Arcs.take("gentleman", "Ballroom", filter=Filters.function(lambda d: not d.lady, name="gentleman")),
            ],
            outputs=[
                Arcs.output("lady_back", "Ballroom", passes_on="lady"),
                Arcs.output("gentleman_back", "Ballroom", passes_on="gentleman"),
            ],
            **transition,
        ),
    ])


def test_dance_passes_a_lady_and_a_gentleman_back_each_in_its_old_position_with_its_id():
    net = ballroom()
    place = net.place_named("Ballroom")
    ids = place.token_ids
    fire(net, "Dance")
    assert [dancer.name for dancer in place.tokens] == ["Ann", "Bob", "Cy", "Dee"]
    assert place.token_ids == ids


def test_a_placement_function_names_the_output_arcs_that_share_a_place():
    """Each pair of its placement names its arc, so it needs nothing new to route into
    one place."""
    def pair(lady: Dancer, gentleman: Dancer) -> tuple:
        return lady, gentleman

    def routed(both: tuple) -> Placement:
        lady, gentleman = both
        return Placement([("lady_back", PassOn(lady)), ("gentleman_back", PassOn(gentleman))])

    net = ballroom(pair, placement_function=routed)
    ids = net.place_named("Ballroom").token_ids
    fire(net, "Dance")
    assert [dancer.name for dancer in net.place_named("Ballroom").tokens] == ["Ann", "Bob", "Cy", "Dee"]
    assert net.place_named("Ballroom").token_ids == ids


def test_hire_passes_a_worker_back_and_puts_a_new_trainee_into_the_pool():
    def hire(worker: str) -> Results:
        return Results(back=PassOn(worker), trainee="trainee")

    net = NetOperations.build([
        Place("Pool", str, ["w1", "w2"]),
        Transition("Hire", hire, inputs=[Arcs.take("worker", "Pool")],
                   outputs=[Arcs.output("back", "Pool", passes_on="worker"), Arcs.output("trainee", "Pool")]),
    ])
    place = net.place_named("Pool")
    w1, w2 = place.token_ids
    fire(net, "Hire")
    assert place.tokens == ["w1", "w2", "trainee"]
    assert place.token_ids[:2] == (w1, w2) and place.token_ids[2] not in (w1, w2)


@pytest.mark.parametrize("outputs, said", [
    ([Arcs.output("a", "Out"), Arcs.output("b", "Out", at_least=0, at_most=2)],
     "transition 'T' has two output arcs to 'Out' that carry new tokens, 'a' and 'b'; of one transition into one "
     "place at most one output arc carries new tokens"),
    ([Arcs.output("a", "Out", passes_on="x"), Arcs.output("b", "Out", passes_on="x", at_least=0)],
     "transition 'T' has two output arcs to 'Out' that pass on input arc 'x', 'a' and 'b'; of one transition into "
     "one place at most one output arc passes on each input arc. Declare one arc with passes_on='x'"),
], ids=["two of new tokens", "two passing on one input arc"])
def test_two_output_arcs_into_one_place_that_carry_the_same_thing_are_refused_when_built(outputs, said):
    def function(x: list[int]) -> Results:
        return Results()

    with pytest.raises(ValueError, match=re.escape(said)):
        NetOperations.build([
            Place("In", int, [1, 2]), Place("Out", int),
            Transition("T", function, inputs=[Arcs.take("x", "In", list_of=2)], outputs=outputs),
        ])


def test_output_arcs_passing_on_two_input_arcs_and_new_tokens_share_a_place():
    def function(x: int, y: int) -> Results:
        return Results(a=PassOn(x), b=PassOn(y), c=[7, 8])

    net = NetOperations.build([
        Place("In", int, [1]), Place("Also", int, [2]), Place("Out", int, [0]),
        Transition("T", function, inputs=[Arcs.take("x", "In"), Arcs.take("y", "Also")], outputs=[
            Arcs.output("a", "Out", passes_on="x"), Arcs.output("b", "Out", passes_on="y"),
            Arcs.output("c", "Out", count=2),
        ]),
    ])
    fire(net, "T")
    assert net.place_named("Out").tokens == [0, 1, 2, 7, 8]


def room_for(capacity: int) -> Net:
    """``P`` of [1, 2] with ``capacity``; ``T`` takes one, passes it back and puts
    a new token beside it."""
    def function(x: int) -> Results:
        return Results(back=PassOn(x), new=9)

    return NetOperations.build([
        Place("P", int, [1, 2], capacity=capacity),
        Transition("T", function, inputs=[Arcs.take("x", "P")],
                   outputs=[Arcs.output("back", "P", passes_on="x"), Arcs.output("new", "P")]),
    ])


def test_output_arcs_into_one_place_need_room_for_the_sum_of_their_mosts_less_what_the_firing_takes():
    """Room for 2 less the 1 taken: there is none at capacity 2, so it is not
    enabled, and the refusal names the place, its capacity and the first arc."""
    net = room_for(2)
    status = TransitionStatuses.of(net, "T")
    assert not status.enabling.enabled
    assert status.held_back == HeldBack(limit="room", arc="back", place="P", asked=1, had=0)
    with pytest.raises(NotEnabledError, match=re.escape("no room in place 'P': it has room for 0 and the firing needs 1")):
        asyncio.run(NetOperations.fire(net, "T"))
    assert net.place_named("P").tokens == [1, 2]

    roomy = room_for(3)
    fire(roomy, "T")
    assert roomy.place_named("P").tokens == [1, 2, 9]


def test_the_room_a_firing_reserves_is_the_sum_over_its_output_arcs_into_a_place():
    def function(x: int) -> Results:
        return Results(a=[x, x], b=[x])

    net = NetOperations.build([
        Place("In", int, [1, 2]), Place("Out", int, capacity=5),
        Transition("T", function, inputs=[Arcs.take("x", "In")], outputs=[
            Arcs.output("a", "Out", passes_on="x", at_least=0, at_most=1), Arcs.output("b", "Out", count=2),
        ], waits_for_launch=True),
    ])
    firing = asyncio.run(NetOperations.fire(net, "T"))
    assert firing is not None and firing.reserved
    assert PlaceLimits.holding(net, "Out").room == 2


@pytest.mark.parametrize("outputs, said", [
    ([Arcs.output("a", "Out", count=2), Arcs.output("b", "Out", passes_on="x")],
     "the output arcs of transition 'T' to 'Out' may carry 3 tokens in all, 2 along 'a' and 1 along 'b', but its "
     "place has a capacity of 2"),
    ([Arcs.output("a", "Out", passes_on="r"), Arcs.output("b", "Out", count=Arcs.as_many_as("r"))],
     "the output arcs of transition 'T' to 'Out' may carry 4 tokens in all, 2 along 'a' and 2 along 'b'"),
], ids=["fixed numbers", "as many as an arc that takes all at its least"])
def test_output_arcs_into_one_place_whose_mosts_no_room_could_hold_together_are_refused_when_built(outputs, said):
    def function(x: int, r: list[int]) -> Results:
        return Results()

    with pytest.raises(ValueError, match=re.escape(said)):
        NetOperations.build([
            Place("In", int), Place("All", int), Place("Out", int, capacity=2),
            Transition("T", function, inputs=[Arcs.take("x", "In"), Arcs.take("r", "All", list_of="all", at_least=2)],
                       outputs=outputs),
        ])


def test_a_reset_arc_feeding_a_place_along_two_output_arcs_takes_what_fits_beside_the_others():
    """Room for 5 beside 1 token passed on: the reset takes 2, each passed on and
    copied."""
    def function(r: list[int], x: int) -> Results:
        return Results(a=[PassOn(each) for each in r], b=PassOn(x), c=list(r))

    net = NetOperations.build([
        Place("All", int, [1, 2, 3, 4]), Place("In", int, [0]), Place("Out", int, capacity=5),
        Transition("T", function, inputs=[Arcs.take("r", "All", list_of="all"), Arcs.take("x", "In")], outputs=[
            Arcs.output("a", "Out", passes_on="r"), Arcs.output("b", "Out", passes_on="x"),
            Arcs.output("c", "Out", count=Arcs.as_many_as("r")),
        ]),
    ])
    fire(net, "T")
    assert net.place_named("All").tokens == [3, 4]
    assert net.place_named("Out").tokens == [1, 2, 0, 1, 2]


def test_a_reset_arc_held_back_by_its_share_of_a_place_is_told_with_the_whole_place():
    """Room for 5 in ``Out``: the reset arc's least of 3, passed on and copied
    beside 1 token passed on, needs 7 there."""
    def function(r: list[int], x: int) -> Results:
        return Results(a=[PassOn(each) for each in r], b=PassOn(x), c=list(r))

    net = NetOperations.build([
        Place("All", int, [1, 2, 3, 4]), Place("In", int, [0]), Place("Out", int, [9, 9], capacity=7),
        Transition("T", function, inputs=[Arcs.take("r", "All", list_of="all", at_least=3), Arcs.take("x", "In")], outputs=[
            Arcs.output("a", "Out", passes_on="r"), Arcs.output("b", "Out", passes_on="x"),
            Arcs.output("c", "Out", count=Arcs.as_many_as("r")),
        ]),
    ])
    assert TransitionStatuses.of(net, "T").held_back == HeldBack(limit="room", arc="a", place="Out", asked=7, had=5)
    with pytest.raises(NotEnabledError, match=re.escape("no room in place 'Out': it has room for 5 and the firing needs 7")):
        asyncio.run(NetOperations.fire(net, "T"))


def two_into_one(function) -> list:
    return [
        Place("In", int, [1]), Place("Out", int),
        Transition("T", function, inputs=[Arcs.take("x", "In")],
                   outputs=[Arcs.output("a", "Out"), Arcs.output("b", "Out", passes_on="x")]),
    ]


def test_a_result_by_type_that_fits_two_output_arcs_into_one_place_is_refused_naming_the_arcs():
    def typed(x: int) -> int:
        return x

    def untyped(x: int):
        return x

    def named(x: int) -> Results:
        return Results(a=5, b=PassOn(x))

    with pytest.raises(TypeError, match=re.escape(
        "transition 'T' returns int by type, which fits more than one of its output arcs, output arc 'a' to "
        "place 'Out', output arc 'b' to place 'Out'; a result given by type goes along exactly one"
    )):
        NetOperations.build(two_into_one(typed))
    net = NetOperations.build(two_into_one(untyped), exposed=True)
    with pytest.raises(TransitionFailedError) as failed:
        asyncio.run(fire_and_land(net))
    assert "fits more than one of its output arcs, output arc 'a' to place 'Out', output arc 'b' to place 'Out'" in str(
        failed.value.__cause__)
    assert net.place_named("In").tokens == [1] and net.place_named("Out").tokens == []
    by_name = NetOperations.build(two_into_one(named))
    fire(by_name, "T")
    assert by_name.place_named("Out").tokens == [5, 1]


@pytest.mark.parametrize("passes_first, landed", [(True, [1, 2]), (False, [2, 1])])
def test_tokens_into_one_place_arrive_in_the_order_the_arcs_are_declared(passes_first, landed):
    def function(x: int) -> Results:
        return Results(on=PassOn(x), new=2)

    on, new = Arcs.output("on", "P", passes_on="x"), Arcs.output("new", "P")
    net = NetOperations.build([
        Place("Q", int, [1]), Place("P", int),
        Transition("T", function, inputs=[Arcs.take("x", "Q")], outputs=[on, new] if passes_first else [new, on]),
    ])
    fire(net, "T")
    assert net.place_named("P").tokens == landed


# --- a reset arc's filter over all and the tokens in use ----------------------------------------------


ODD = Filters.over_all(lambda tokens: [n for n in tokens if n % 2], name="odd")
TWO = Filters.function(lambda n: n == 2, name="two")


def held_while_read(inputs: list[InputArc], function) -> Net:
    """``P`` of [1, 2, 3, 5], token 2 read by a reserved firing of ``Hold``, and ``T``
    with ``inputs`` on ``P``."""
    def look(two: int) -> None:
        return None

    net = NetOperations.build([
        Place("P", int, [1, 2, 3, 5]), Place("Seen", str),
        Transition("Hold", look, inputs=[Arcs.read("two", "P", filter=TWO)], waits_for_launch=True),
        Transition("T", function, inputs=inputs, outputs=[Arcs.output("out", "Seen")]),
    ])
    held = asyncio.run(NetOperations.fire(net, "Hold"))
    assert held is not None and held.reserved
    return net


@pytest.mark.parametrize("beside", [None, "take", "survey"], ids=["alone", "beside a take", "beside a survey"])
def test_a_reset_arc_whose_filter_is_over_all_waits_while_a_token_it_is_not_handed_is_in_use(beside):
    """Its filter is handed no token in use and so cannot say it would not take
    token 2, which it would refuse: the transition waits for it to be free. A survey
    arc reads what the reset arc leaves, so it leaves its filter every token."""
    def alone(rest: list[int]) -> str:
        return f"{rest}"

    def taking(one: int, rest: list[int]) -> str:
        return f"{one} {rest}"

    def surveying(rest: list[int], left: list[int]) -> str:
        return f"{rest} {left}"

    reset = Arcs.take("rest", "P", list_of="all", filter=ODD)
    net = held_while_read(*{
        None: ([reset], alone),
        "take": ([Arcs.take("one", "P"), reset], taking),
        "survey": ([reset, Arcs.read("left", "P", list_of="all")], surveying),
    }[beside])
    found = TransitionStatuses.of(net, "T").enabling
    assert found.enabled and found.waiting_for_free_token
    with pytest.raises(TokensBeingReadError) as refused:
        asyncio.run(NetOperations.fire(net, "T"))
    assert (refused.value.transition, refused.value.holder, refused.value.firing) == ("T", "Hold", 1)
    assert str(refused.value) == (
        "firing 'T' by name is refused: transition 'T' waits for a free token: firing 1 of transition 'Hold' reads "
        "a token its filter would be handed, until it lands, and its filter is handed every token the other arcs "
        "leave, none in use, so it waits while one is. Fire it again once that firing has landed."
    )


def test_a_reset_arc_whose_filter_is_over_all_fires_where_another_arc_reads_the_token_in_use():
    def function(seen: int, rest: list[int]) -> str:
        return f"{seen} {rest}"

    net = held_while_read(
        [Arcs.read("seen", "P", filter=TWO), Arcs.take("rest", "P", list_of="all", filter=ODD)], function,
    )
    fire(net, "T")
    assert net.place_named("Seen").tokens == ["2 [1, 3, 5]"]


@pytest.mark.parametrize("read", [1, 2, 5], ids=["one it would take", "one its filter refuses", "one the limit cuts"])
@pytest.mark.parametrize("limits", [{"P": {"minimum": 2}}, {"Out": {"capacity": 2}}], ids=["minimum", "capacity"])
def test_a_reset_arc_whose_filter_is_over_all_waits_under_a_limit_while_any_token_is_in_use(limits, read):
    """``T``'s reset arc on ``P``, [1, 2, 3, 5], has a filter over all that returns the
    odd tokens, and a limit holds it to the oldest two: a minimum of 2 on ``P``, or a
    capacity of 2 on ``Out``, which it passes all it takes on to. A reserved firing
    reads 1, which it would take, 2, which its filter refuses, or 5, which the limit
    cuts. Its filter is handed no token in use, so it waits for that token; once the
    reader is cancelled it takes 1 and 3."""
    handed: list[list[int]] = []

    def odd(tokens: list[int]) -> list[int]:
        handed.append(list(tokens))
        return [n for n in tokens if n % 2]

    def look(seen: int) -> None:
        return None

    def keep(rest: list[int]) -> list[PassOn]:
        return [PassOn(n) for n in rest]

    net = NetOperations.build([
        Place("P", int, [1, 2, 3, 5], **limits.get("P", {})), Place("Out", int, **limits.get("Out", {})),
        Transition("Hold", look, inputs=[Arcs.read("seen", "P", filter=Filters.function(lambda n: n == read, name="it"))],
                   waits_for_launch=True),
        Transition("T", keep, inputs=[Arcs.take("rest", "P", list_of="all", filter=Filters.over_all(odd, name="odd"))],
                   outputs=[Arcs.output("out", "Out", passes_on="rest")]),
    ])
    held = asyncio.run(NetOperations.fire(net, "Hold"))
    assert held is not None and held.reserved
    found = TransitionStatuses.of(net, "T").enabling
    assert found.enabled and found.waiting_for_free_token
    handed.clear()
    places, incoming, reads = NetOperations.maps(net)
    launch = NetOperations.bind_stage_1(
        net.transition_named("T"), incoming, places, reads, net.params, held=HeldTokens.by_place(net, places), net=net,
    )
    assert launch is None and all(read not in tokens for tokens in handed), handed
    what, why = (
        ("a token it would take", "a firing that takes a token needs it alone") if read == 1
        else ("a token its filter would be handed", "its filter is handed every token the other arcs leave")
    )
    told = f"firing 1 of transition 'Hold' reads {what}, until it lands, and {why}"
    with pytest.raises(TokensBeingReadError, match=told) as refused:
        asyncio.run(NetOperations.fire(net, "T"))
    assert (refused.value.holder, refused.value.firing) == ("Hold", 1)
    assert net.place_named("P").tokens == [1, 2, 3, 5]
    asyncio.run(NetOperations.cancel(net, "Hold"))
    fire(net, "T")
    assert net.place_named("Out").tokens == [1, 3] and net.place_named("P").tokens == [2, 5]


# --- the drawing ----------------------------------------------------------------------------------------


def drawn_arcs(net: Net) -> dict[str, dict[str, str]]:
    """Each arc of ``net``'s drawing by name, its Graphviz attributes as the drawing
    of a living net and the plain drawing give them, which agree here."""
    from petritype.plotting.rustworkx_graph import RustworkxGraph
    from petritype.plotting.rustworkx_to_graphviz import ArcMarks, RustworkxToGraphviz

    _nodes, living = RustworkxToGraphviz.activation_coloured_attr_functions(net)
    found = {}
    for _source, _target, data in RustworkxGraph.from_net(net).weighted_edge_list():
        plain = ArcMarks.of_edge(data)
        assert {key: value for key, value in living(data).items() if key in plain} == plain
        found[data.arc.name] = plain
    return found


def test_the_drawing_of_dance_writes_the_name_of_each_arc_that_shares_its_place():
    labels = {name: attrs.get("label") for name, attrs in drawn_arcs(ballroom()).items()}
    assert labels == {
        "lady": "lady", "gentleman": "gentleman", "lady_back": "lady_back", "gentleman_back": "gentleman_back",
    }


def pair(x: int, y: int) -> int:
    return x + y


@pytest.mark.skipif(shutil.which("dot") is None, reason="needs the Graphviz dot program")
def test_graphviz_draws_the_name_of_an_arc_that_shares_its_place():
    """``to_dot`` quotes a ``label`` itself, so a name the library quoted too was no
    Graphviz source at all: ``dot`` reads the drawing and writes each name."""
    from petritype.plotting.rustworkx_graph import RustworkxGraph
    from petritype.plotting.rustworkx_to_graphviz import RustworkxToGraphviz

    net = NetOperations.build([
        Place("P", int, [1, 2]), Place("Q", int),
        Transition("T", pair, inputs=[Arcs.take("x", "P"), Arcs.take("y", "P")], outputs=[Arcs.output("z", "Q")]),
    ])
    nodes, arcs = RustworkxToGraphviz.activation_coloured_attr_functions(net)
    source = RustworkxToGraphviz.dot_source(RustworkxGraph.from_net(net), nodes, arcs)
    result = subprocess.run(["dot", "-Tjson"], input=source.encode("utf-8"), capture_output=True)
    assert result.returncode == 0, result.stderr.decode()
    assert sorted(edge["label"] for edge in json.loads(result.stdout)["edges"] if edge.get("label")) == ["x", "y"]


@pytest.mark.skipif(shutil.which("dot") is None, reason="needs the Graphviz dot program")
@pytest.mark.parametrize("conformance_net", ["ballroom", "kitchen", "depot"])
def test_graphviz_draws_each_conformance_net_whose_arcs_share_a_place(conformance_net):
    import importlib

    from petritype.plotting.rustworkx_graph import RustworkxGraph
    from petritype.plotting.rustworkx_to_graphviz import RustworkxToGraphviz

    net = getattr(importlib.import_module(f"tests.protocol_nets.{conformance_net}"), conformance_net)()
    nodes, arcs = RustworkxToGraphviz.activation_coloured_attr_functions(net)
    source = RustworkxToGraphviz.dot_source(RustworkxGraph.from_net(net), nodes, arcs)
    result = subprocess.run(["dot", "-Tjson"], input=source.encode("utf-8"), capture_output=True)
    assert result.returncode == 0, result.stderr.decode()
    assert any(edge.get("label") for edge in json.loads(result.stdout)["edges"]), "an arc's name is drawn"


def test_an_arc_is_named_only_beside_another_of_its_transition_in_the_same_direction():
    def function(x: int, y: int) -> Results:
        return Results(a=x, b=PassOn(y))

    net = NetOperations.build([
        Place("P", int, [1, 2]), Place("Q", int),
        Transition("T", function, inputs=[Arcs.take("x", "P"), Arcs.take("y", "Q")],
                   outputs=[Arcs.output("a", "Q"), Arcs.output("b", "P", passes_on="y")]),
        Transition("U", same, inputs=[Arcs.take("a", "P")], outputs=[Arcs.output("out", "Q")]),
    ])
    assert all("label" not in attrs for attrs in drawn_arcs(net).values())


def test_an_inhibitor_arc_is_neither_named_nor_counted_in_the_drawing():
    """A take and a read on one place are named; the two inhibitor arcs there are
    not, and do not make the take on ``Q`` beside them named either."""
    def function(x: int, y: int, z: int) -> int:
        return x

    net = NetOperations.build([
        Place("P", int, [1, 2]), Place("Q", int, [3]), Place("Out", int),
        Transition(
            "T", function,
            inputs=[
                Arcs.take("x", "P"), Arcs.read("y", "P"), Arcs.inhibit("stop", "P", count=3),
                Arcs.take("z", "Q"), Arcs.inhibit("full", "Q", count=2), Arcs.inhibit("fuller", "Q", count=3),
            ],
            outputs=[Arcs.output("out", "Out")],
        ),
    ])
    labels = {name: attrs.get("label") for name, attrs in drawn_arcs(net).items()}
    assert labels == {
        "x": "x", "y": "y", "stop": None, "z": None, "full": None, "fuller": None, "out": None,
    }


def test_the_drawing_of_a_take_beside_an_inhibitor_arc_on_one_place_is_unchanged():
    """Byte for byte the drawing made before arcs were named."""
    from petritype.plotting.rustworkx_graph import RustworkxGraph
    from petritype.plotting.rustworkx_to_graphviz import ArcMarks, RustworkxToGraphviz

    net = NetOperations.build([
        Place("P", int, [1, 2]), Place("Q", int),
        Transition("T", same, inputs=[Arcs.take("a", "P"), Arcs.inhibit("stop", "P", count=3)],
                   outputs=[Arcs.output("out", "Q")]),
    ])
    graph = RustworkxGraph.from_net(net)
    nodes, arcs = RustworkxToGraphviz.activation_coloured_attr_functions(net)
    assert RustworkxToGraphviz.dot_source(graph, nodes, arcs).split("\n0 -> 2")[1:] == [
        " [color=black, penwidth=1];",
        ''' [arrowhead=odot, color=dimgray, penwidth=1, style=dotted, taillabel=3];
2 -> 1 [color=black, penwidth=1];
}
''',
    ]
    assert RustworkxToGraphviz.dot_source(graph, None, ArcMarks.of_edge) == '''\
digraph {
0 ;
1 ;
2 ;
0 -> 2 [color=black, penwidth=1];
0 -> 2 [arrowhead=odot, color=dimgray, penwidth=1, style=dotted, taillabel=3];
2 -> 1 ;
}
'''


def test_the_drawing_of_a_net_in_which_no_arcs_share_a_place_is_unchanged():
    """Byte for byte the drawing made before arcs were named."""
    from petritype.plotting.rustworkx_graph import RustworkxGraph
    from petritype.plotting.rustworkx_to_graphviz import ArcMarks, RustworkxToGraphviz

    def sort(order: int, seen: int, rest: list[int], looked: list[int]) -> Results:
        return Results(kept=PassOn(order), note=str(seen))

    net = NetOperations.build([
        Place("Orders", int, [1, 2]), Place("Stock", int, [3]), Place("Bin", int, [4]), Place("Shelf", int, [5]),
        Place("Stop", int), Place("Done", int), Place("Notes", str),
        Transition(
            "Sort", sort,
            inputs=[
                Arcs.take("order", "Orders", filter=Filters.function(lambda n: n > 0, name="positive")),
                Arcs.read("seen", "Stock"), Arcs.take("rest", "Bin", list_of="all"),
                Arcs.read("looked", "Shelf", list_of="all", at_least=1), Arcs.inhibit("stop", "Stop"),
            ],
            outputs=[Arcs.output("kept", "Done", passes_on="order"), Arcs.output("note", "Notes")],
        ),
    ])
    graph = RustworkxGraph.from_net(net)
    nodes, arcs = RustworkxToGraphviz.activation_coloured_attr_functions(net)
    living = RustworkxToGraphviz.dot_source(graph, nodes, arcs)
    assert living.split("\n0 -> 7")[1:] == ['''\
 [color=black, penwidth=1, style=dashed, tooltip="positive"];
1 -> 7 [arrowhead=normal, color=dimgray, penwidth=1, style=dotted];
2 -> 7 [arrowtail=obox, color=black, dir=both, penwidth=1];
3 -> 7 [arrowhead=normal, arrowtail=box, color=dimgray, dir=both, penwidth=1, style=dotted];
4 -> 7 [arrowhead=odot, color=dimgray, penwidth=1, style=dotted];
7 -> 5 [color=black, headlabel="passes on order", penwidth=1];
7 -> 6 [color=black, penwidth=1];
}
''']
    assert RustworkxToGraphviz.dot_source(graph, None, ArcMarks.of_edge) == '''\
digraph {
0 ;
1 ;
2 ;
3 ;
4 ;
5 ;
6 ;
7 ;
0 -> 7 [color=black, penwidth=1, style=dashed, tooltip="positive"];
1 -> 7 [arrowhead=normal, color=dimgray, penwidth=1, style=dotted];
2 -> 7 [arrowtail=obox, color=black, dir=both, penwidth=1];
3 -> 7 [arrowhead=normal, arrowtail=box, color=dimgray, dir=both, penwidth=1, style=dotted];
4 -> 7 [arrowhead=odot, color=dimgray, penwidth=1, style=dotted];
7 -> 5 [headlabel="passes on order"];
7 -> 6 ;
}
'''
