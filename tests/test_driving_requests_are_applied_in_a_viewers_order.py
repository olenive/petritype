"""A viewer numbers its driving requests, those that change the net or whether it runs,
with ``viewer`` and ``request_number``. One numbered at or below the highest the runner
has applied from that viewer is refused ``overtaken`` before anything else it asks is
looked at, and changes nothing; a request with neither param is applied as it arrives
(PROTOCOL.md §6.7)."""

import asyncio

import pytest

from petritype import Arcs, Net, NetOperations, Place, Transition, petri_net
from petritype.runner.owner import DRIVING, METHODS, VIEWERS_KEPT, Owner
from petritype.runner.protocol import ErrorCode, ProtocolError
from tests.protocol_nets.shop import shop
from tests.test_a_token_s_keys_are_worked_out_as_it_lands import recorded_tanks
from tests.test_runner_owner import ANSWERED, Harness, at_the_desk, broken, chain, methods, result, runs, watcher
from tests.test_the_wire_says_how_much_launched_before_an_error import shipping, watched

pytestmark = pytest.mark.asyncio

LARGEST = 2**53 - 1
READS = METHODS - DRIVING - {"describe", "shutdown"}


def numbered(viewer: str, number: int, **params) -> dict:
    return {**params, "viewer": viewer, "request_number": number}


def refusal(lines: list) -> tuple[str, dict | None]:
    """The code of a request answered with an error alone, nothing told before it, and
    its ``data``."""
    [line] = lines
    return line["error"]["code"], line["error"].get("data")


def overtaken(last_applied: int, running: bool = False, running_stamp: int = 0) -> tuple[str, dict]:
    return "overtaken", {"last_applied": last_applied, "running": running, "running_stamp": running_stamp}


async def highest(h: Harness, viewer: str) -> int:
    """The highest number applied from ``viewer``, 0 for none, as the refusal of a request
    numbered below any other tells it. Such a request is never applied: it asks for a
    transition no net has."""
    [line] = await h.send("fire", numbered(viewer, 1, transition="Nowhere"))
    return line["error"].get("data", {"last_applied": 0})["last_applied"]


async def test_the_driving_requests_are_the_fifteen_that_change_the_net_or_whether_it_runs():
    assert DRIVING == {
        "load", "reset", "start", "stop", "fire", "step", "launch", "cancel", "inject", "switch_on", "switch_off",
        "set_param", "press", "advance", "set_clock_rate",
    }
    assert DRIVING < METHODS


async def test_a_viewers_requests_are_applied_in_its_order_and_an_overtaken_one_is_refused():
    """The requests ``07_shop`` ends with, after its own ``start`` and ``stop``."""
    h = Harness(shop)
    await h.loaded("shop")
    await h.send("start")
    await h.send("stop")

    lines = await h.send("start", numbered("anna", 2))
    assert methods(lines) == ["result", "idle"] and set(runs(lines)) == {(True, 3)}
    assert refusal(await h.send("stop", numbered("anna", 1))) == overtaken(2, True, 3)
    assert refusal(await h.send("start", numbered("anna", 2))) == overtaken(2, True, 3), "a number repeated"
    assert runs(await h.send("stop", numbered("ben", 1))) == [(False, 4)], "another viewer's lower number"
    assert runs(await h.send("stop", numbered("anna", 5))) == [(False, 4)], "numbers may be left out"
    assert refusal(await h.send("fire", numbered("anna", 7, transition="Nowhere"))) == ("unknown_transition", None)
    lines = await h.send("inject", numbered("anna", 6, place="Promotions", token={"name": "Half price"}))
    assert methods(lines) == ["added", "result"], "the number refused was not taken"
    assert refusal(await h.send("stop", {"viewer": "anna"})) == ("invalid_params", None)
    assert refusal(await h.send("start", {"viewer": "anna", "request_number": "8"})) == ("invalid_params", None)
    assert result(await h.send("get_log", numbered("anna", 1, after=2))) == {
        "entries": [], "running": False, "running_stamp": 4,
    }, "a read ignores both"
    assert runs(await h.send("start", numbered("anna", 8))) == [(True, 5)] * 2
    lines = await h.send("reset", numbered("anna", 9))
    assert methods(lines) == ["reloaded", "result"] and set(runs(lines)) == {(False, 6)}
    assert refusal(await h.send("start", numbered("anna", 8))) == overtaken(9, False, 6), "kept through the reset"
    assert runs(await h.send("start")) == [(True, 7)] * 2, "neither param"
    assert runs(await h.send("stop")) == [(False, 8)]


async def test_an_overtaken_request_is_told_which_was_applied():
    h = Harness(watcher)
    await h.loaded("watcher")
    await h.send("stop", numbered("k3v9", 6))
    assert await h.send("start", numbered("k3v9", 5)) == [{"id": "3", "error": {
        "message": "request 5 of viewer 'k3v9' is overtaken: its request 6 is applied already", "code": "overtaken",
        "data": {"last_applied": 6, "running": False, "running_stamp": 0},
    }}]


# On a clock that stands still, a ``load``'s too, so that two readings of a state are alike.
STILL = {"clock": {"kind": "simulated", "start": "2026-12-23T09:00:00.000Z"}}
DRIVES = [
    (method, {**params, **STILL} if method == "load" else params) for method, params in ANSWERED if method in DRIVING
]


@pytest.mark.parametrize("method, params", DRIVES, ids=[" ".join([m, p.get("control", "")]).strip() for m, p in DRIVES])
async def test_every_driving_request_takes_its_number_and_changes_nothing_once_overtaken(method, params):
    """Sent once it is applied, and sent again under its own number it is refused, the
    state as it left it."""
    assert {method for method, _params in DRIVES} == DRIVING, "every one is asked"
    h = await at_the_desk(running=True)
    assert await highest(h, "anna") == 0
    assert "result" in methods(await h.send(method, {**params, **numbered("anna", 4)}))
    assert await highest(h, "anna") == 4
    before = result(await h.send("get_state"))
    refused = await h.send(method, {**params, **numbered("anna", 4)})
    assert refusal(refused) == overtaken(4, before["running"], before["running_stamp"])
    assert result(await h.send("get_state")) == before


@pytest.mark.parametrize("method", sorted(READS))
async def test_a_request_that_drives_nothing_ignores_both(method):
    """Even of the wrong kind, and it takes no number (§2)."""
    h = await at_the_desk(running=False)
    await h.send("stop", numbered("anna", 3))
    [params] = [params for each, params in ANSWERED if each == method]
    for both in (numbered("anna", 1), numbered("anna", 9), {"viewer": 7}, {"request_number": "x"}):
        assert "result" in (await h.send(method, {**params, **both}))[-1], both
    assert await highest(h, "anna") == 3


@pytest.mark.parametrize("both", [
    {"viewer": "anna"}, {"request_number": 1}, {"viewer": "anna", "request_number": None},
    {"viewer": None, "request_number": 1},
    {"viewer": "", "request_number": 1}, {"viewer": "a" * 101, "request_number": 1},
    {"viewer": 7, "request_number": 1}, {"viewer": ["anna"], "request_number": 1},
    {"viewer": "anna", "request_number": 0}, {"viewer": "anna", "request_number": -1},
    {"viewer": "anna", "request_number": LARGEST + 1}, {"viewer": "anna", "request_number": 5.0},
    {"viewer": "anna", "request_number": True}, {"viewer": "anna", "request_number": "5"},
    {"viewer": "anna", "request_number": [5]},
], ids=repr)
async def test_one_without_the_other_or_of_another_kind_is_refused(both):
    h = Harness(watcher)
    await h.loaded("watcher")
    assert refusal(await h.send("start", both)) == ("invalid_params", None)
    assert refusal(await h.send("fire", {**both, "transition": "Nowhere"})) == ("invalid_params", None), "judged first"
    assert not h.owner.running and await highest(h, "anna") == 0


@pytest.mark.parametrize("viewer, number", [
    ("a", 1), ("a" * 100, LARGEST), ("\N{SNOWMAN}" * 100, 2), ("\N{GRINNING FACE}" * 100, 2),
], ids=["least", "most", "characters, not bytes", "characters, not halves of one"])
async def test_the_least_and_the_most_of_each_are_taken(viewer, number):
    h = Harness(watcher)
    await h.loaded("watcher")
    assert result(await h.send("stop", numbered(viewer, number)))["status"] == "stopped"
    assert await highest(h, viewer) == number


async def test_null_for_both_is_neither():
    h = Harness(watcher)
    await h.loaded("watcher")
    assert "result" in (await h.send("start", {"viewer": None, "request_number": None}))[0]


async def test_a_number_is_judged_before_anything_else_the_request_asks():
    """Before a missing param, a net no runner carries and a net not loaded; after the
    method's name and that its params are an object."""
    h = Harness(watcher)
    assert refusal(await h.send("start", {"viewer": "anna"})) == ("invalid_params", None)
    assert refusal(await h.send("start", numbered("anna", 1))) == ("not_loaded", None)
    await h.send("load", numbered("anna", 1, net="watcher"))
    for method, params in (("inject", {}), ("load", {"net": "nowhere"}), ("start", {"path": []}), ("launch", {})):
        assert refusal(await h.send(method, numbered("anna", 1, **params))) == overtaken(1), method
        assert refusal(await h.send(method, numbered("anna", 2, **params)))[0] != "overtaken", method
    assert refusal(await h.send("nothing", numbered("anna", 1))) == ("unknown_method", None)


async def test_the_numbers_are_kept_through_a_load_and_a_load_takes_one():
    h = Harness(watcher, chain, broken)
    await h.send("load", numbered("anna", 3, net="watcher"))
    assert refusal(await h.send("load", numbered("anna", 2, net="chain"))) == overtaken(3)
    refused = await h.send("load", numbered("anna", 4, net="broken"))
    assert refused[-1]["error"]["code"] == "load_failed" and await highest(h, "anna") == 3, "nothing was loaded"
    await h.send("load", {"net": "chain"})
    assert await highest(h, "anna") == 3


async def test_a_request_with_neither_param_takes_no_number_and_is_never_overtaken():
    h = Harness(watcher)
    await h.loaded("watcher")
    await h.send("start", numbered("anna", 8))
    assert result(await h.send("stop"))["status"] == "stopped"
    assert await highest(h, "anna") == 8


# --- an error that leaves something standing ----------------------------------------------------


async def test_a_change_that_stands_though_a_key_failed_takes_its_number():
    h = Harness(recorded_tanks([]))
    await h.loaded("tanks")
    [token] = result(await h.send("get_state"))["marking"]["places"]["Tanks"]["tokens"]
    into = {"place": "Level", "nested_id": token["nets"][0]["nested_id"], "token": -10}
    *told, answer = await h.send("inject", numbered("anna", 4, **into))
    assert "nested" in methods(told) and answer["error"]["code"] == "key_failed"
    assert answer["error"]["data"] == {"key": "level", "place": "Tanks", "token": "1"}
    assert await highest(h, "anna") == 4


@pytest.mark.parametrize("at_parcel, launched, applied", [(1, 0, 0), (2, 1, 4), (3, 2, 4)])
async def test_a_function_that_failed_after_a_launch_takes_the_number_and_before_any_none(at_parcel, launched, applied):
    h = Harness(shipping)
    await h.loaded("shipping", {"at_parcel": at_parcel})
    lines = await h.send("step", numbered("anna", 4))
    assert methods(lines).count("launched") == launched and lines[-1]["error"]["code"] == "net_function_failed"
    assert await highest(h, "anna") == applied


async def test_a_press_that_failed_after_its_launch_takes_the_number():
    h = Harness(watched)
    await h.loaded("watched")
    lines = await h.send("press", numbered("anna", 4, control="move"))
    assert "launched" in methods(lines) and lines[-1]["error"]["code"] == "net_function_failed"
    assert await highest(h, "anna") == 4


async def test_an_error_nothing_foresaw_takes_no_number(monkeypatch):
    """``internal``, as any refusal but the two above."""
    def broken_stop(_owner, _request_id, _params, _out) -> None:
        raise RuntimeError("no stop")

    h = Harness(watcher)
    await h.loaded("watcher")
    with monkeypatch.context() as patched:
        patched.setattr(Owner, "_stop", broken_stop)
        assert refusal(await h.send("stop", numbered("anna", 4))) == ("internal", None)
    assert await highest(h, "anna") == 0


async def test_a_request_that_waits_is_applied_as_it_launches():
    """Before its answer is written, so one sent before it that arrives now is refused."""
    gate = asyncio.Event()

    async def ring(x: int) -> int:
        await gate.wait()
        return x

    @petri_net(name="bells")
    def bells() -> Net:
        return NetOperations.build([
            Place("Bells", int, [1, 2]), Place("Rung", int),
            Transition("Ring", ring, auto_concurrency=2, inputs=[Arcs.take("x", "Bells")],
                       outputs=[Arcs.output("y", "Rung")]),
        ])

    h = Harness(bells)
    await h.loaded("bells")
    lines = await h.send("fire", numbered("anna", 4, wait=True), land=False)
    assert methods(lines) == ["launched", "enabled"], "its answer waits"
    assert refusal(await h.send("fire", numbered("anna", 3), land=False)) == overtaken(4)
    gate.set()
    assert methods(await h.land())[-1] == "result"
    assert await highest(h, "anna") == 4


# --- the viewers a runner keeps -------------------------------------------------------------------


async def test_a_viewer_is_kept_until_a_thousand_others_have_had_a_request_applied_since():
    """§6.7: ``anna`` stands while 999 others come after her last request, whatever number
    of requests they send, and may be forgotten at the thousandth."""
    assert VIEWERS_KEPT == 1000
    h = Harness(watcher)
    await h.loaded("watcher")
    await h.send("stop", numbered("anna", 5))
    for other in range(500):
        await h.send("stop", numbered(f"early {other}", 1))
    await h.send("stop", numbered("anna", 6))
    for other in range(999):
        await h.send("stop", numbered(f"late {other}", 1))
        await h.send("stop", numbered("late 0", other + 2))
    assert await highest(h, "anna") == 6, "refused and refused again, she has had none applied since"
    assert await highest(h, "early 499") == 0, "the runner forgets"
    await h.send("stop", numbered("the thousandth", 1))
    assert await highest(h, "anna") == 0
    assert (await highest(h, "late 1"), await highest(h, "the thousandth")) == (1, 1)


async def test_an_error_carries_data_and_whether_its_request_was_applied():
    plain = ProtocolError(ErrorCode.UNKNOWN_PLACE, "no")
    assert (plain.data, plain.applied) == (None, False)
    told = ProtocolError(ErrorCode.OVERTAKEN, "no", data={"last_applied": 2})
    assert (told.code, told.message, told.data, told.applied) == ("overtaken", "no", {"last_applied": 2}, False)
    assert ProtocolError(ErrorCode.NET_FUNCTION_FAILED, "no", applied=True).applied
