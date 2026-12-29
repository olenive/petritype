"""A connection's filter compares a key with a net parameter. Where a set or a load has
since given the parameter a value that cannot be compared with the key, the filter shows
no token until the value serves: it refuses no set, limits nothing in the net, and no
request is answered ``internal`` (PROTOCOL.md §13.4)."""

from typing import Any

import pytest
from pydantic import BaseModel

from petritype import Arcs, NetOperations, Place, Transition, petri_net
from tests.test_runner_keys import Harness, error, methods, result

pytestmark = pytest.mark.asyncio

TOO_LARGE = 10**400


class Crate(BaseModel):
    grams: float


def grams(crate: Crate) -> float:
    return crate.grams


def send_on(crate: Crate) -> Crate:
    return crate


def number(ball: int) -> int:
    return ball


def roll(ball: int) -> None:
    return None


@petri_net(name="crates")
def crates(most: Any = 1):
    return NetOperations.build([
        Place("Crates", Crate, [Crate(grams=0.5), Crate(grams=2.5)], keys={"grams": grams}, port=True),
        Transition("Send", send_on, inputs=[Arcs.take("crate", "Crates")], outputs=[Arcs.output("out", "Sent")],
                   inline=True),
        Place("Sent", Crate, keys={"grams": grams}),
    ], params={"most": most})


async def viewed(function: str, load: Any = 1) -> Harness:
    harness = Harness(crates)
    await harness.send("load", {"net": "crates", "params": {"most": load}})
    result(await harness.send("set_filter", {"filter": {"function": function, "key": "grams", "parameter": "most"}}))
    return harness


async def shown(harness: Harness) -> list[str]:
    """The ids listed at ``Crates``, as every reading tells them alike."""
    place = result(await harness.send("get_state"))["marking"]["places"]["Crates"]
    ids = [each["id"] for each in place["tokens"]]
    page = result(await harness.send("get_place_tokens", {"place": "Crates"}))
    assert [each["id"] for each in page["tokens"]] == ids and page["matching"] == place["matching"] == len(ids)
    assert place["count"] == 2, "the count is the truth"
    found = result(await harness.send("query"))["matches"]
    assert [each["token"]["id"] for each in found if each["place"] == "Crates"] == ids
    for token in ("1", "2"):
        lines = await harness.send("get_token", {"id": token})
        assert "result" in lines[-1] if token in ids else error(lines) == "unknown_token"
    return ids


@pytest.mark.parametrize("function, before", [
    ("at_most", ["1"]), ("less_than", ["1"]), ("at_least", ["2"]), ("greater_than", ["2"]),
])
@pytest.mark.parametrize("value", [TOO_LARGE, -TOO_LARGE])
async def test_it_shows_none_until_the_value_serves(function, before, value):
    harness = await viewed(function)
    assert await shown(harness) == before
    lines = await harness.send("set_param", {"param": "most", "value": value})
    assert methods(lines) == ["param_changed", "removed", "result"]
    assert lines[1]["params"]["id"] == before[0]
    assert await shown(harness) == []
    lines = await harness.send("set_param", {"param": "most", "value": 1})
    assert methods(lines) == ["param_changed", "added", "result"]
    assert await shown(harness) == before


@pytest.mark.parametrize("value", [None, "heavy", True, TOO_LARGE])
async def test_not_equal_shows_none_too(value):
    """A comparison that would hold of every token where the two are of two kinds."""
    @petri_net(name="kinds")
    def kinds(kind: object = 1):
        return NetOperations.build([
            Place("Balls", int, [1, 2], keys={"number": number}),
            Transition("Roll", roll, inputs=[Arcs.take("ball", "Balls")]),
        ], params={"kind": kind})

    harness = Harness(kinds)
    await harness.send("load", {"net": "kinds"})
    different = {"function": "not_equal", "key": "number", "parameter": "kind"}
    result(await harness.send("set_filter", {"filter": different}))
    result(await harness.send("set_param", {"param": "kind", "value": value}))
    place = result(await harness.send("get_state"))["marking"]["places"]["Balls"]
    # A whole number of any size is of the key's kind, so it serves.
    assert place["matching"] == (2 if value == TOO_LARGE else 0) and place["count"] == 2


async def test_it_limits_nothing_in_the_net():
    harness = await viewed("at_most")
    result(await harness.send("set_param", {"param": "most", "value": TOO_LARGE}))
    lines = await harness.send("fire", {"transition": "Send"})
    assert "landed" in methods(lines) and "result" in lines[-1]
    lines = await harness.send("inject", {"place": "Crates", "token": {"grams": 0.25}})
    assert methods(lines)[0] == "hidden" and "result" in lines[-1]


async def test_a_new_filter_on_a_parameter_that_does_not_serve_is_refused_as_before():
    harness = await viewed("at_most")
    result(await harness.send("set_param", {"param": "most", "value": TOO_LARGE}))
    again = {"filter": {"function": "at_least", "key": "grams", "parameter": "most"}}
    assert error(await harness.send("set_filter", again)) == "invalid_params"
    assert error(await harness.send("query", again)) == "invalid_params"
    assert await shown(harness) == [], "the filter set before stands"
