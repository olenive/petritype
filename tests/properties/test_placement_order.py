"""A firing's tokens held to a plain reckoning of the order they land in
(``arcs.md`` 20 and 21): through a placement function, in the order of its list;
by arc name, arc by arc as declared. Three output arcs share ``Shelf``: one of new
tokens, one passing on the crates taken from ``Crates``, one passing back the
oldest token taken from ``Shelf`` itself, which keeps its old position whatever
the list says. New tokens take new ids in the order they land, a token passed on
keeps its id, and the ``Landed`` event tells them in the order they landed."""

import asyncio

import pytest
from hypothesis import given
from hypothesis import strategies as st

from petritype import Arcs, Landed, NetOperations, PassOn, Place, Placement, Results, Transition

pytestmark = pytest.mark.property


@given(
    shelved=st.integers(min_value=1, max_value=3),
    crates=st.integers(min_value=1, max_value=3),
    new=st.integers(min_value=0, max_value=3),
    placed=st.booleans(),
    data=st.data(),
)
def test_tokens_land_in_the_order_reckoned(shelved: int, crates: int, new: int, placed: bool, data) -> None:
    labels = [("new", i) for i in range(new)] + [("crates_on", i) for i in range(crates)] + [("old_back", 0)]
    order = data.draw(st.permutations(labels)) if placed else labels

    def stock(crates: list[int], old: int) -> tuple[list[int], list[PassOn[int]], PassOn[int]]:
        return [300 + i for i in range(new)], [PassOn(crate) for crate in crates], PassOn(old)

    def placement(result: tuple[list[int], list[PassOn[int]], PassOn[int]]) -> Placement:
        news, passed, old = result
        tokens = {"new": news, "crates_on": passed, "old_back": [old]}
        return Placement([(arc, tokens[arc][i]) for arc, i in order])

    def by_name(crates: list[int], old: int) -> Results:
        news, passed, back = stock(crates, old)
        return Results(new=news, crates_on=passed, old_back=back)

    net = NetOperations.build([
        Place("Shelf", int, [100 + i for i in range(shelved)]), Place("Crates", int, [200 + i for i in range(crates)]),
        Transition(
            "Stock", stock if placed else by_name, placement_function=placement if placed else None,
            inputs=[Arcs.take("crates", "Crates", list_of=crates), Arcs.take("old", "Shelf")],
            outputs=[
                Arcs.output("new", "Shelf", count=new) if new else Arcs.output("new", "Shelf", at_least=0, at_most=1),
                Arcs.output("crates_on", "Shelf", passes_on="crates"),
                Arcs.output("old_back", "Shelf", passes_on="old"),
            ],
        ),
    ], record_events=True, exposed=True)
    shelf, crate_place = net.place_named("Shelf"), net.place_named("Crates")
    ids = {token: token_id for place in (shelf, crate_place) for token, token_id in zip(place.tokens, place.token_ids)}

    firing = asyncio.run(NetOperations.fire(net, "Stock", wait=True))
    assert firing is not None and firing.outcome is not None and firing.outcome.landed

    # The reckoning: the oldest shelved token goes back where it stood, and the rest land after what stayed.
    value = {"new": lambda i: 300 + i, "crates_on": lambda i: 200 + i, "old_back": lambda i: 100}
    landing = [(arc, value[arc](i)) for arc, i in order]
    assert list(shelf.tokens) == [100 + i for i in range(shelved)] + [token for arc, token in landing if arc != "old_back"]
    new_ids = [token_id for token, token_id in zip(shelf.tokens, shelf.token_ids) if token >= 300]
    assert new_ids == sorted(new_ids), "new ids in the order the tokens land"
    for token, token_id in zip(shelf.tokens, shelf.token_ids):
        if token < 300:
            assert ids[token] == token_id, "a token passed on keeps its id"
    by_token = dict(zip(shelf.tokens, shelf.token_ids))
    [event] = [event for event in net.drain_events() if isinstance(event, Landed)]
    assert [(token.arc, token.id) for token in event.produced] == [(arc, by_token[token]) for arc, token in landing]
