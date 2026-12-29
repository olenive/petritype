"""Python refuses to turn a text of more than 4,300 digits into a number. An id so long
names nothing, as any id that nothing has, wherever the runner reads one: of a token, of a
net, in a step of a path, and in an error's own words that the runner reads out. A heartbeat's
period longer than a thread can wait is the longest it can. A number so long in a request is
not read, and refused as that, under the request's id (PROTOCOL.md 3)."""

import asyncio
import threading

import pytest

from petritype import Arcs, Net, NetOperations, Place, Transition, petri_net
from petritype.runner.process import HEARTBEAT_ENV, CommandLine, Malformed, Reading
from petritype.runner.protocol import Request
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


# --- a number in a request ---

INJECT = '{"id": %s, "method": "inject", "params": {"place": "In", "token": %s}}'
TOO_LONG = "a request holds a number too long to read, of 5000 digits: a whole number of at most 4300 is read"


@pytest.mark.parametrize("line, id", [
    (INJECT % ('"7"', NINES), "7"), (INJECT % ('"7"', "-" + NINES), "7"), (INJECT % ('"7"', f"[1, {NINES}, {NINES}]"), "7"),
    (INJECT % (NINES, "1"), ""), (INJECT % ('"\\ud83d"', NINES), ""), (INJECT % ("7", NINES), ""), (NINES, ""),
    ('{"params": {"token": %s}, "method": "inject", "id": "7"}' % NINES, "7"),
    (INJECT % ('"7"', f"[{'9' * 4300}, {NINES}]"), "7"),
], ids=[
    "a token", "below 0", "within a token", "the id", "beside half a character in the id", "beside an id that is a number",
    "the line", "before the id", "after the longest that is read",
])
def test_a_number_too_long_to_read_is_refused_as_one_under_the_request_s_id(line, id):
    assert Reading.parse(line.encode()) == Malformed(id, TOO_LONG)


@pytest.mark.parametrize("line, words", [
    (INJECT % ('"7"', NINES) + "}", "a request line must be JSON: Extra data"),
    (INJECT % ('"7"', f"[{NINES}, NaN]"), "a request line must be JSON: NaN is not JSON"),
], ids=["more after the object", "a word that is not JSON"])
def test_a_line_with_such_a_number_that_is_not_json_is_refused_as_that(line, words):
    refused = Reading.parse(line.encode())
    assert isinstance(refused, Malformed) and refused.id == "" and refused.message.startswith(words)


@pytest.mark.parametrize("digits", [4299, 4300])
def test_the_longest_number_python_reads_is_read(digits):
    request = Reading.parse((INJECT % ('"7"', "9" * digits)).encode())
    assert isinstance(request, Request) and request.params["token"] == 10**digits - 1


@pytest.mark.asyncio
async def test_the_answer_carries_the_id_and_the_net_is_as_it_was():
    ran = Harness(ferry)
    await ran.send("load", {"net": "ferry"})
    [answer] = (await ran.owner.handle(Reading.parse((INJECT % ('"7"', NINES)).encode()))).lines
    assert answer == {"id": "7", "error": {"code": "invalid_params", "message": TOO_LONG}}
    assert ran.owner._loaded.outer.net.place("In").tokens == [1, 2]
