"""A whole number in a request that 64 bits cannot hold is refused as
``invalid_params``, its field named, as one below its least is (PROTOCOL.md §6): the
pages of ``get_place_tokens``, ``get_log``, ``get_state`` and ``query``, ``load``'s
``threads``, and the ``firing`` of ``launch`` and ``cancel``."""

import pytest

from petritype import Arcs, NetOperations, Place, Transition, petri_net
from tests.test_runner_owner import Harness, result

pytestmark = pytest.mark.asyncio

LARGEST = 2**64 - 1
PAGES = [
    ("get_place_tokens", {"place": "In"}, "limit"),
    ("get_place_tokens", {"place": "In"}, "offset"),
    ("get_log", {}, "after"),
    ("get_log", {}, "limit"),
    ("get_state", {}, "token_limit"),
    ("query", {}, "token_limit"),
]


def refusal(lines):
    return lines[-1]["error"]


def carry(crate: int) -> int:
    return crate


@petri_net(name="ferry")
def ferry():
    return NetOperations.build([
        Place("In", int, [1, 2]),
        Transition("Carry", carry, inputs=[Arcs.take("crate", "In")], outputs=[Arcs.output("out", "Out")]),
        Place("Out", int),
    ])


@pytest.mark.parametrize("method, params, field", PAGES)
async def test_a_page_past_64_bits_is_refused(method, params, field):
    ran = Harness(ferry)
    await ran.send("load", {"net": "ferry"})
    for number in (LARGEST + 1, 10**400):
        refused = refusal(await ran.send(method, {**params, field: number}))
        assert refused["code"] == "invalid_params"
        assert refused["message"] == f"'{field}' must be a non-negative integer, 18446744073709551615 or less"


@pytest.mark.parametrize("method, params, field", PAGES)
async def test_the_largest_number_of_64_bits_is_taken_in_a_page(method, params, field):
    ran = Harness(ferry)
    await ran.send("load", {"net": "ferry"})
    result(await ran.send(method, {**params, field: LARGEST}))


async def test_a_thread_limit_past_64_bits_is_refused_and_no_net_is_loaded():
    ran = Harness(ferry)
    refused = refusal(await ran.send("load", {"net": "ferry", "threads": LARGEST + 1}))
    assert refused["code"] == "invalid_params"
    assert refused["message"] == (
        "\"threads\" must be a whole number of 18446744073709551615 or less, how many threads the net's transition "
        "functions may use at once, not 18446744073709551616"
    )
    assert refusal(await ran.send("get_state"))["code"] == "not_loaded"


async def test_the_largest_number_of_64_bits_is_taken_as_a_thread_limit():
    ran = Harness(ferry)
    result(await ran.send("load", {"net": "ferry", "threads": LARGEST}))
    assert result(await ran.send("get_state"))["threads"]["limit"] == LARGEST


@pytest.mark.parametrize("method", ["launch", "cancel"])
async def test_a_firing_numbered_past_64_bits_is_refused(method):
    ran = Harness(ferry)
    await ran.send("load", {"net": "ferry"})
    for number in (LARGEST + 1, 10**400):
        refused = refusal(await ran.send(method, {"firing": number}))
        assert refused["code"] == "invalid_params"
        assert refused["message"] == "'firing' must be a non-negative integer, 18446744073709551615 or less"
    assert refusal(await ran.send(method, {"firing": LARGEST}))["code"] == "not_reserved"
