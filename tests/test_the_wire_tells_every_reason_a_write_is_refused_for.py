"""An ``inject`` or a press whose write is refused for several reasons answers with the first
one's code and tells the others in ``data.also``, each its code and its words, in the order
of PROTOCOL.md §3, with each net named as a request addresses it. ``data`` is absent where
there is one reason."""

import asyncio
from typing import Any

import pytest

from petritype import Arcs, Extend, Key, NestedNets, Net, NetOperations, Place, Remove, SetParam, Transition, petri_net
from petritype.runner.protocol import RefusedWrite
from petritype.runtime import ControlSpec
from tests.test_runner_owner import Harness, HeldStarts


def readable(book: str) -> str:
    if book == "torn":
        raise ValueError("no title")
    return book


def library() -> Net:
    """``Reference`` is no port, keeps 1, holds 2 at most; ``Read`` reads its oldest book."""
    return NetOperations.build([
        Place("Reference", str, ["atlas"], capacity=2, minimum=1, keys={"title": Key(readable, kind=str)}),
        Place("Desk", int, [1, 2, 3, 4], port=True), Place("Door", str, port=True, capacity=1),
        Transition("Read", lambda book, seat: None, inputs=[Arcs.read("book", "Reference"), Arcs.take("seat", "Desk")],
                   waits_for_launch=True, auto_concurrency=4),
    ], params={"lamps": 3}, template="Library")


@petri_net(name="library", controls={
    "remove": ControlSpec("", "button", "Remove", lambda _c, net: Remove("Reference", net.place("Reference").token_ids[0])),
    "give": ControlSpec("", "button", "Give", lambda _c: Extend("Reference", [5, "torn", "new"])),
    "lamps": ControlSpec("", "button", "Lamps", lambda _c: SetParam("lamps", "many")),
})
def the_library() -> Net:
    return library()


@petri_net(name="town")
def town() -> Net:
    """``Visit`` reads the library's token on a thread."""
    return NetOperations.build([
        Place("Libraries", Net, [library()], nested=True, stepping="passive"), Place("Days", int, [1, 2]),
        Transition("Visit", lambda library, day: None, inputs=[Arcs.read("library", "Libraries"), Arcs.take("day", "Days")],
                   auto_concurrency=2),
    ])


async def loaded(net: Any, name: str) -> Harness:
    h = Harness(net)
    await h.loaded(name)
    return h


def error(lines: list[dict]) -> dict:
    [line] = lines
    return line["error"]


def also(answer: dict) -> list[str]:
    return [each["code"] for each in answer["data"]["also"]]


@pytest.mark.asyncio
async def test_a_press_tells_the_minimum_and_the_firing_that_reads_the_token():
    h = await loaded(the_library, "library")
    await h.send("fire", {"transition": "Read"})
    net = h.owner._loaded.outer.net
    [token] = net.place("Reference").token_ids
    assert error(await h.send("press", {"control": "remove"})) == {
        "code": "below_minimum",
        "message": "a press of 'remove' is refused: place 'Reference' keeps 1, and it would be left with 0 of the 1 present; "
                   f"also, firing 1 of transition 'Read' reads token {token}, until it lands",
        "data": {"also": [{
            "code": "tokens_being_read", "message": f"firing 1 of transition 'Read' reads token {token}, until it lands",
        }]},
    }


@pytest.mark.asyncio
async def test_one_reason_has_no_data_and_a_press_is_from_inside_the_net():
    h = await loaded(the_library, "library")
    answer = error(await h.send("press", {"control": "remove"}))
    assert answer["code"] == "below_minimum" and "data" not in answer
    answer = error(await h.send("press", {"control": "lamps"}))
    assert answer["code"] == "invalid_params" and "data" not in answer
    answer = error(await h.send("press", {"control": "give"}))
    assert (answer["code"], also(answer)) == ("invalid_token", ["invalid_token", "place_full"])
    assert answer["data"]["also"][0]["message"] == (
        "key 'title' of a token in 'Reference' cannot be read: its function raised ValueError: no title"
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("token, lead, others", [
    ("new", "encapsulated_net", []), ("torn", "invalid_token", ["encapsulated_net"]), (5, "invalid_token", ["encapsulated_net"]),
])
async def test_an_inject_at_a_place_that_is_no_port(token: Any, lead: str, others: list[str]):
    h = await loaded(the_library, "library")
    answer = error(await h.send("inject", {"place": "Reference", "token": token}))
    assert (answer["code"], also(answer) if others else answer.get("data", [])) == (lead, others)
    assert answer["message"].startswith("an inject at place 'Reference' ")
    if others:
        assert answer["data"]["also"][0]["message"].startswith("net 'library' is encapsulated and place 'Reference' is not one")


@pytest.mark.asyncio
async def test_a_token_that_does_not_decode_at_a_place_that_is_full():
    h = await loaded(the_library, "library")
    await h.send("inject", {"place": "Door", "token": "one"})
    answer = error(await h.send("inject", {"place": "Door", "token": 5}))
    assert (answer["code"], also(answer)) == ("invalid_token", ["place_full"])
    assert answer["message"].startswith("an inject at place 'Door' is refused: not a str: ")
    assert answer["message"].endswith("; also, place 'Door' has a capacity of 1 and holds 1, so it has room for 0 and not for 1")


@pytest.mark.asyncio
async def test_each_reason_names_its_net_as_a_request_addresses_it(monkeypatch):
    """Into a library a visitor holds, inside an encapsulated town, by a token that decodes to none."""
    h = await loaded(town, "town")
    held = HeldStarts(monkeypatch)
    for _each in range(2):
        await h.send("fire", {"transition": "Visit"}, land=False)
    net = h.owner._loaded.outer.net
    [token] = net.place("Libraries").token_ids
    path = [{"place": "Libraries", "token": str(token), "net": ""}]
    answer = error(await h.send("inject", {"place": "Reference", "token": 5, "path": path}))
    assert (answer["code"], also(answer)) == (
        "invalid_token", ["encapsulated_net", "encapsulated_net", "held_by_firing", "held_by_firing"],
    )
    inner = f"net 'Library' (nested_id {net.place('Libraries').tokens[0].net_id})"
    said = [each["message"] for each in answer["data"]["also"]]
    assert said[0].startswith(f"{inner} is encapsulated and place 'Reference' is not one of its ports")
    assert said[1].startswith(f"{inner} is inside net 'town', which is encapsulated, so from outside net 'town' nothing")
    assert said[2:] == [
        f"firing {firing} of transition 'Visit' of net 'town' reads the token that carries the net, until it lands" for firing in (1, 2)
    ]
    assert all(each.removesuffix(".") in answer["message"] for each in said) and "'#" not in str(answer)
    held.open.set()
    await h.land()


@pytest.mark.asyncio
async def test_every_reason_is_told_in_the_data_and_three_of_a_kind_in_the_message():
    h = await loaded(the_library, "library")
    for _each in range(4):
        await h.send("fire", {"transition": "Read"})
    answer = error(await h.send("press", {"control": "remove"}))
    assert also(answer) == ["tokens_being_read"] * 4
    assert "firing 3 of" in answer["message"] and "firing 4 of" not in answer["message"]
    assert answer["message"].endswith("until it lands, and 1 more")


def test_the_protocol_s_type_reads_the_data_and_a_code_it_does_not_know():
    data = {"also": [{"code": "place_full", "message": "full"}, {"code": "of_a_later_version", "message": "?"}]}
    read = RefusedWrite.model_validate(data)
    assert [each.code for each in read.also] == ["place_full", "of_a_later_version"] and read.wire() == data


def test_a_refused_inject_changes_nothing():
    async def go() -> None:
        h = await loaded(the_library, "library")
        net = h.owner._loaded.outer.net
        before = list(net.place("Reference").tokens), h.owner.marking_stamp
        await h.send("inject", {"place": "Reference", "token": 5})
        assert (list(net.place("Reference").tokens), h.owner.marking_stamp) == before
        NestedNets.put(net, "Desk", [9])  # and the net goes on taking writes

    asyncio.run(go())
