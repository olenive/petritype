"""Python refuses to turn a text of more than 4,300 digits into a number. An id so long
names nothing, as any id that nothing has, wherever the runner reads one: of a token, of a
net, in a step of a path, and in an error's own words that the runner reads out. A heartbeat's
period longer than a thread can wait is the longest it can."""

import asyncio
import threading

import pytest

from petritype import Arcs, Net, NetOperations, Place, Transition, petri_net
from petritype.runner.process import HEARTBEAT_ENV, CommandLine
from petritype.runner.translate import NetNames
from tests.test_runner_owner import Harness, result

NINES = "9" * 5000


@petri_net(name="ferry")
def ferry():
    def carry(crate: int) -> int:
        raise ValueError(f"lost at sea near net '#{NINES}'")

    return NetOperations.build([
        Place("In", int, [1, 2]),
        Transition("Carry", carry, inputs=[Arcs.take("crate", "In")], outputs=[Arcs.output("out", "Out")], inline=True),
        Place("Out", int), Place("Boats", Net, nested=True),
    ])


@pytest.mark.asyncio
@pytest.mark.parametrize("method, params, code, words", [
    ("get_token", {"id": NINES}, "unknown_token", f"no live token {NINES!r}"),
    ("get_state", {"nested_id": NINES}, "unknown_net", f"no live inner net {NINES!r}"),
    ("get_state", {"path": [{"place": "Boats", "token": NINES, "net": ""}]}, "unknown_net",
     f"step 0 of the path: no token {NINES!r} in 'Boats'"),
])
async def test_an_id_too_long_for_a_number_names_nothing(method, params, code, words):
    ran = Harness(ferry)
    await ran.send("load", {"net": "ferry"})
    refused = (await ran.send(method, params))[-1]["error"]
    assert (refused["code"], refused["message"]) == (code, words)


@pytest.mark.asyncio
async def test_a_failure_that_names_a_net_by_so_long_an_id_is_told():
    ran = Harness(ferry)
    result(await ran.send("load", {"net": "ferry"}))
    lines = await asyncio.wait_for(ran.send("fire", {"transition": "Carry"}), 5)
    [failed] = [line["params"] for line in lines if line.get("method") == "failed"]
    assert "lost at sea near a net that is not loaded" in failed["error"]


def test_so_long_an_id_is_read_out_as_a_net_that_is_not_loaded():
    assert NetNames.read_out(f"net '#{NINES}' is full", NetNames.unknown) == "a net that is not loaded is full"


@pytest.mark.parametrize("digits", [15, 400])
def test_a_heartbeat_longer_than_a_thread_can_wait_is_the_longest_it_can(digits):
    period = CommandLine.heartbeat_period({HEARTBEAT_ENV: "9" * digits})
    assert period == threading.TIMEOUT_MAX
    stopping = threading.Event()
    stopping.set()
    assert stopping.wait(period)
