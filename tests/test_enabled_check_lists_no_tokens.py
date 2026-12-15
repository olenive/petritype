"""Asking whether a transition can fire costs no time in proportion to the tokens of
a place that one of its arcs takes or reads every token of (a take of all with a
least, a reset arc, a survey arc with a least or without). A binding
knows how many tokens such an arc gets without listing them
(``NetOperations.bind_stage_1``), and a firing lists them as it reads
them; the answer and the binding come from that one function."""

import time

import pytest

from petritype.core.net_components import (
    Arcs,
    NetCheck,
    NetOperations,
    Transition,
    Place,
)


class Unlisted(list):
    """A place's tokens that refuse to be listed or indexed; their count is known."""

    def __iter__(self):
        raise AssertionError("the tokens were listed")

    def __getitem__(self, index):
        raise AssertionError("a token was read")


def count(xs: list[int]) -> int:
    return len(xs)


ARCS = {
    "take all, at least 1": Arcs.take("xs", "In", list_of="all", at_least=1),
    "reset": Arcs.take("xs", "In", list_of="all"),
    "survey": Arcs.read("xs", "In", list_of="all"),
    "survey, at least 1": Arcs.read("xs", "In", list_of="all", at_least=1),
}


@pytest.mark.parametrize("arc", ARCS.values(), ids=ARCS.keys())
def test_asking_whether_an_arc_on_every_token_can_fire_lists_none_of_them(arc):
    net = NetOperations.build([
        Place("In", int, [1]),
        Transition("Count", count, inputs=[arc]),
    ])
    # The place's own list, which the engine reads, swapped for one that refuses to
    # be listed: a place's tokens are read-only to a program, so this goes past them.
    net.place_named("In").tokens._list = Unlisted(range(200_000))
    places, incoming, reads = NetOperations.maps(net)
    transition = net.transitions[0]
    started = time.perf_counter()
    for _ in range(50):
        assert NetCheck.transition_is_enabled(transition, net, incoming, places, reads)
    elapsed = time.perf_counter() - started
    # About 0.2 ms; listing every index, as the binding once did, took about 250 ms.
    assert elapsed < 0.025, f"50 checks took {elapsed * 1000:.1f} ms"
