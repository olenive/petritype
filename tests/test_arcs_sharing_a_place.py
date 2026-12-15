"""Several input arcs of one transition on one place. Arcs that take a number of
tokens share a place: the transition is enabled only when the place holds a token
for each, a launch refuses without taking anything when it does not, and takes them
oldest first, arc by arc, when it does; a failed firing puts them back in that
order. An inhibitor arc shares a place with any arc. Every other pair
of arcs on one place is refused when the net is built.
"""

import asyncio
import re

import pytest

from petritype import Results
from petritype.core.filters import Filters
from petritype.core.net_components import (
    Arcs,
    InputArc,
    NestedNets,
    Net,
    NetCheck,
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

    assert not NetCheck.transition_is_enabled(transition, net, incoming, places, reads)
    # Taking the tokens directly must raise without popping or losing the single token.
    with pytest.raises(ValueError):
        NetOperations._stage_1_extract_argument_tokens_from_places(
            transition, incoming, places, transition_names_to_read_arcs=reads, net_params=net.params
        )
    assert net.place_named("P").tokens == [10]

    # With a second token, it becomes enabled and consumes both in FIFO order.
    NestedNets.put(net, "P", [25])
    assert NetCheck.transition_is_enabled(transition, net, incoming, places, reads)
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


BODIES = {(False, False): a_and_b, (False, True): a_and_bs, (True, False): as_and_b, (True, True): as_and_bs}


def on_p(a: InputArc, b: InputArc) -> Net:
    """``T`` with arcs ``a`` and ``b``, a body that agrees with what they hand it, and
    ``P`` holding two tokens."""
    body = BODIES[(a.list_of is not None, b.list_of is not None)]
    return NetOperations.build([
        Place("P", int, tokens=[1, 2]),
        Place("Out", int),
        Transition("T", body, inputs=[a, b], outputs=[Arcs.output("out", "Out")]),
    ])


TAKE, RESET, WEIGHT = Arcs.take("a", "P"), Arcs.take("a", "P", list_of="all"), Arcs.take("a", "P", list_of=2)

# Every pair that may not share a place, as the message names the two arcs, in declaration order.
REFUSED = {
    "a take beside a reset arc": (TAKE, Arcs.take("b", "P", list_of="all"), "input arc 'a' and reset arc 'b'"),
    "a reset arc beside a take": (RESET, Arcs.take("b", "P"), "reset arc 'a' and input arc 'b'"),
    "a weight beside a reset arc with a least": (
        WEIGHT, Arcs.take("b", "P", list_of="all", at_least=1), "input arc 'a' and reset arc 'b'"),
    "two reset arcs": (RESET, Arcs.take("b", "P", list_of="all"), "reset arc 'a' and reset arc 'b'"),
    "a take beside a read arc": (TAKE, Arcs.read("b", "P"), "input arc 'a' and read arc 'b'"),
    "a reset arc beside a survey arc": (RESET, Arcs.read("b", "P", list_of="all"), "reset arc 'a' and survey arc 'b'"),
    "two read arcs": (Arcs.read("a", "P"), Arcs.read("b", "P"), "read arc 'a' and read arc 'b'"),
    "a reset arc beside a read arc": (RESET, Arcs.read("b", "P"), "reset arc 'a' and read arc 'b'"),
    "a read arc beside a take": (Arcs.read("a", "P"), Arcs.take("b", "P"), "read arc 'a' and input arc 'b'"),
}


@pytest.mark.parametrize("case", REFUSED, ids=list(REFUSED))
def test_two_arcs_on_one_place_are_refused_unless_each_takes_a_number(case):
    """Each would be handed a token another arc of the same firing may take."""
    a, b, named = REFUSED[case]
    with pytest.raises(ValueError, match=re.escape(f"transition 'T' has {named} on 'P'; ")):
        on_p(a, b)


def test_the_refusal_says_what_to_write_instead():
    with pytest.raises(ValueError, match=re.escape(
        "transition 'T' has input arc 'a' and reset arc 'b' on 'P'; only arcs that take a number of tokens share a "
        "place, each taking its own, and inhibitor arcs, which take none. Take a number through each arc, take or "
        "read every token through one arc of list_of=\"all\", or split the work between two transitions ["
    )):
        on_p(TAKE, Arcs.take("b", "P", list_of="all"))


def test_the_refusal_names_the_first_place_shared_and_the_first_arc_there_that_may_not_share():
    """As the Rust library reports it: the place of the first arc, in declaration
    order, that shares a place with an arc that may not."""
    def body(a, b, c, d, e, f) -> int:
        return 0

    with pytest.raises(ValueError, match=re.escape("transition 'T' has input arc 'b' and read arc 'd' on 'Q'; ")):
        NetOperations.build([
            Place("P", int), Place("Q", int), Place("R", int),
            Transition("T", body, inputs=[
                Arcs.take("a", "P"), Arcs.take("b", "Q"), Arcs.take("c", "Q"), Arcs.read("d", "Q"),
                Arcs.read("e", "R"), Arcs.read("f", "R"),
            ]),
        ])


SHARED = {
    "two takes": (TAKE, Arcs.take("b", "P")),
    "a take beside a weight": (TAKE, Arcs.take("b", "P", list_of=2)),
    "a take and a filtered take": (TAKE, Arcs.take("b", "P", filter=Filters.function(lambda n: True, name="any"))),
}
INHIBITED = {
    "a take": TAKE, "a reset arc": RESET, "a weight": WEIGHT, "a read arc": Arcs.read("a", "P"),
    "a survey arc": Arcs.read("a", "P", list_of="all"), "an inhibitor arc": Arcs.inhibit("a", "P", count=3),
}


@pytest.mark.parametrize("case", SHARED, ids=list(SHARED))
def test_arcs_that_take_a_number_share_a_place(case):
    on_p(*SHARED[case])


@pytest.mark.parametrize("case", INHIBITED, ids=list(INHIBITED))
def test_an_inhibitor_arc_shares_a_place_with_any_arc(case):
    arc = INHIBITED[case]

    def body(a) -> int:
        return 0

    def every(a: list[int]) -> int:
        return 0

    def nothing() -> int:
        return 0

    function = nothing if arc.does == "inhibit" else every if arc.list_of is not None else body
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
    assert not NetCheck.transition_is_enabled(transition, net, incoming, places, reads)
    with pytest.raises(ValueError):
        NetOperations._stage_1_extract_argument_tokens_from_places(
            transition, incoming, places, transition_names_to_read_arcs=reads, net_params=net.params
        )
    assert net.place_named("P").tokens == [1]

    NestedNets.put(net, "P", [2, 3])
    assert NetCheck.transition_is_enabled(transition, net, incoming, places, reads)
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


@pytest.mark.parametrize("body", [same, pair_of], ids=["by type", "by arc name"])
def test_two_output_arcs_from_one_transition_to_one_place_are_refused_at_construction(body):
    """Refused before what the places take is checked: the two would
    land in one place what the drawing shows as two arcs."""
    with pytest.raises(ValueError, match="transition 'T' has two output arcs to 'Out'") as refused:
        NetOperations.build([
            Place("In", int, [1]), Place("Out", int),
            Transition("T", body, inputs=[Arcs.take("a", "In")],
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
