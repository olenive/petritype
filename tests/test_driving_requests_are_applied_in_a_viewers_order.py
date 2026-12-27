"""A viewer numbers its driving requests, those that change the net or whether it runs,
with ``viewer`` and ``request_number``. One numbered at or below the highest the runner
has applied from that viewer is refused ``overtaken`` before anything else it asks is
looked at, and changes nothing; a request with neither param is applied as it arrives
(PROTOCOL.md §6.7)."""

import asyncio
import threading
from datetime import datetime, timedelta, timezone

import pytest

from petritype import (
    Arcs, Cancel, ControlSpec, Extend, Guards, ManualTime, Net, NetOperations, NotEnabledError, Place, SetParam, SetTokens,
    SubnetPlace, SwitchOff, Transition, petri_net,
)
from petritype.runner.owner import DRIVING, METHODS, VIEWERS_KEPT, Owner
from petritype.runner.protocol import ErrorCode, ProtocolError
from tests.protocol_nets.shop import shop
from tests.test_a_token_s_keys_are_worked_out_as_it_lands import recorded_tanks
from tests.test_runner_owner import ANSWERED, Harness, at_the_desk, broken, chain, methods, result, runs, watcher
from tests.test_the_wire_says_how_much_launched_before_an_error import shipping, trying, watched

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


async def test_the_driving_requests_are_the_seventeen_that_change_the_net_or_whether_it_runs():
    assert DRIVING == {
        "load", "reset", "start", "stop", "fire", "step", "launch", "cancel", "inject", "switch_on", "switch_off",
        "set_param", "press", "advance", "set_clock_rate", "remove_amount", "set_amount",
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


async def test_an_error_nothing_foresaw_that_changed_nothing_takes_no_number(monkeypatch):
    """``internal``, as a refusal."""
    def broken_stop(_owner, _request_id, _params, _out) -> None:
        raise RuntimeError("no stop")

    h = Harness(watcher)
    await h.loaded("watcher")
    with monkeypatch.context() as patched:
        patched.setattr(Owner, "_stop", broken_stop)
        assert refusal(await h.send("stop", numbered("anna", 4))) == ("internal", None)
    assert await highest(h, "anna") == 0


CHANGES = frozenset({"Added", "Removed", "Switched", "ParamChanged"})


def told_to(raises: type[Exception]):
    """The factory of an exposed net with an observer that raises ``raises`` as it is told of any
    change but a firing's, the call then failing, the change made. Of its controls
    ``broken`` raises and ``no command`` gives what is none."""
    def gives(command) -> ControlSpec:
        return ControlSpec("Desk", "button", "Press", lambda _value: command)

    def broken_control(_value):
        raise raises("the control broke")

    @petri_net(name="told", controls={
        "add": gives(Extend("Desk", [7])), "replace all": gives(SetTokens("Desk", [8, 9])), "set": gives(SetParam("limit", 5)),
        "off": gives(SwitchOff("File")), "broken": ControlSpec("Desk", "button", "Break", broken_control),
        "no command": gives(7),
    })
    def told(limit: int = 1) -> Net:
        tray = NetOperations.build([Place("Tray", int, port=True)])
        net = NetOperations.build([
            Place("Desk", int, [1], port=True), Place("Filed", int), SubnetPlace("Office", tray),
            Transition("File", lambda paper: paper, inputs=[Arcs.take("paper", "Desk")],
                       outputs=[Arcs.output("filed", "Filed")]),
        ], params={"limit": limit}, exposed=True)

        def seen(event, _path, _net) -> None:
            if type(event).__name__ in CHANGES:
                raise raises("the observer broke")

        NetOperations.observe(net, seen, inside=True, stop_on_failure=True)
        return net

    return told


@pytest.mark.parametrize("raises", [KeyError, RuntimeError, ValueError], ids=lambda raises: raises.__name__)
@pytest.mark.parametrize("method, params, change", [
    ("inject", {"place": "Desk", "token": 7}, "added"),
    ("inject", {"place": "Office", "port": "Tray", "token": 7}, "added"),
    ("set_param", {"param": "limit", "value": 5}, "param_changed"),
    ("switch_off", {"transition": "File"}, "switched"),
    ("press", {"control": "add"}, "added"),
    ("press", {"control": "replace all"}, "removed"),
    ("press", {"control": "set"}, "param_changed"),
    ("press", {"control": "off"}, "switched"),
], ids=lambda each: each if isinstance(each, str) else next(iter(each.values())))
async def test_a_change_that_stands_though_an_observer_failed_takes_its_number(raises, method, params, change):
    """Answered ``internal``, whatever the observer raised, a ``ValueError`` as the refusals
    of a token or a value are among them, after the change's own lines. Sent again it is
    refused, and nothing is applied twice."""
    h = Harness(told_to(raises))
    await h.loaded("told")
    *lines, answer = await h.send(method, {**params, **numbered("anna", 4)})
    assert answer["error"]["code"] == "internal" and answer["error"]["message"].startswith(f"{raises.__name__}: ")
    assert "the observer broke" in answer["error"]["message"]
    assert methods(lines)[0] == change, "told before the answer"
    assert await highest(h, "anna") == 4
    before = result(await h.send("get_state"))["marking"]
    assert refusal(await h.send(method, {**params, **numbered("anna", 4)})) == overtaken(4)
    assert result(await h.send("get_state"))["marking"] == before


@pytest.mark.parametrize("control", ["broken", "no command"])
async def test_a_control_that_failed_before_any_change_takes_no_number(control):
    h = Harness(told_to(RuntimeError))
    await h.loaded("told")
    assert refusal(await h.send("press", numbered("anna", 4, control=control))) == ("internal", None)
    assert await highest(h, "anna") == 0


@pytest.mark.parametrize("method, params, fails", [
    ("start", {}, "_result"), ("reset", {}, "_result"), ("load", {"net": "told"}, "_result"),
    ("advance", {"by": 1}, "_tell_clock"), ("set_clock_rate", {"rate": 2}, "_tell_clock"),
], ids=["start", "reset", "load", "advance", "set_clock_rate"])
async def test_a_change_of_the_run_the_net_or_its_clock_that_stands_takes_its_number(monkeypatch, method, params, fails):
    """Where the runner itself fails once the change is made. No failure of a net's own
    leaves such a request ``internal``."""
    def broken_step(*_args, **_more) -> None:
        raise RuntimeError("broke")

    h = Harness(told_to(RuntimeError))
    await h.send("load", {"net": "told", **STILL})
    with monkeypatch.context() as patched:
        patched.setattr(Owner, fails, broken_step)
        lines = await h.send(method, {**params, **numbered("anna", 4)})
    assert [line["error"]["code"] for line in lines if "id" in line] == ["internal"]
    assert await highest(h, "anna") == 4


def filing(
    told: str, raises: type[Exception] = RuntimeError, breaks_at: int = 0, of: str = "", posts: bool = True,
):
    """The factory of a net that files papers: ``File`` waits for its launch, and its guard
    raises for the paper ``breaks_at``; ``Post``, async, returns at once, or never unless it
    ``posts``, its limit five seconds. An observer raises
    ``raises`` as it is told of the event named ``told``, ``of`` a transition alone where given,
    the call then failing."""
    def fits(paper: int) -> bool:
        if paper == breaks_at:
            raise RuntimeError("the guard broke")
        return True

    async def post(letter: int) -> int:
        if not posts:
            await asyncio.Event().wait()
        return letter

    @petri_net(name="filing", controls={
        "file": ControlSpec.fire("File", "File"), "file it": ControlSpec.launch("File", "File"),
        "cancel": ControlSpec.cancel("File", "Cancel"), "cancel 1": ControlSpec("File", "button", "1", lambda _v: Cancel(firing=1)),
        "cancel 2": ControlSpec("File", "button", "2", lambda _v: Cancel(firing=2)),
    })
    def factory() -> Net:
        net = NetOperations.build([
            Place("Papers", int, [1, 2, 3]), Place("Filed", int), Place("Letters", int, [7]), Place("Posted", int),
            Transition("File", lambda paper: paper, inline=True, waits_for_launch=True, auto_concurrency=3,
                       guard=Guards.function(fits),
                       inputs=[Arcs.take("paper", "Papers")], outputs=[Arcs.output("filed", "Filed")]),
            Transition("Post", post, inputs=[Arcs.take("letter", "Letters")], outputs=[Arcs.output("posted", "Posted")],
                       real_time_limit=5),
        ])

        def seen(event, _path, _net) -> None:
            if type(event).__name__ == told and event.transition.startswith(of):
                raise raises(*(("File", "an observer's fire", "why") if raises is NotEnabledError else ("the observer broke",)))

        NetOperations.observe(net, seen, inside=True, stop_on_failure=True)
        return net

    return factory


def reserved(h: Harness) -> list[int]:
    """The ids of the firings of ``File`` reserved now."""
    return [flight.handle.id for flight in h.owner._loaded.outer.net._live.values() if flight.handle.reserved]


CANCELS = [
    ("cancel", {"transition": "File"}, "cancelling 'File'"), ("cancel", {"firing": 1}, "cancelling firing 1"),
    ("press", {"control": "cancel"}, "a press of 'cancel'"), ("press", {"control": "cancel 1"}, "a press of 'cancel 1'"),
]


@pytest.mark.parametrize("method, params, act", CANCELS, ids=[" ".join(map(str, p.values())) + f" by {m}" for m, p, _ in CANCELS])
async def test_a_cancel_an_observer_met_takes_its_number_and_is_applied_once(method, params, act):
    """Told after its own lines, and sent again it cancels no other reservation."""
    h = Harness(filing("Failed"))
    await h.loaded("filing")
    for _ in range(2):
        await h.send("fire", {"transition": "File"})
    lines = await h.send(method, {**params, **numbered("anna", 1)})
    assert methods(lines) == ["failed", "enabled", "error"] and lines[0]["params"]["firing"] == 1
    assert lines[-1]["error"] == {
        "message": f"{act} met an error after the cancel: RuntimeError: the observer broke", "code": "net_function_failed",
    }
    assert refusal(await h.send(method, {**params, **numbered("anna", 1)})) == overtaken(1)
    assert reserved(h) == [2]


@pytest.mark.parametrize("method, params, act", CANCELS[::2], ids=["cancel", "press"])
async def test_an_error_met_before_the_cancel_takes_no_number(method, params, act):
    """An observer raises as the request fails ``Post``, out of time, before it cancels anything."""
    h = Harness(filing("Failed", of="Post", posts=False), real_time=ManualTime(datetime(2026, 12, 23, 9, tzinfo=timezone.utc)))
    await h.loaded("filing")
    await h.send("fire", {"transition": "File"})
    await h.send("fire", {"transition": "Post"}, land=False)
    await asyncio.sleep(0)  # Post, a task, begins
    h.real_time.move_on(timedelta(seconds=5))
    lines = await h.send(method, {**params, **numbered("anna", 1)}, land=False)
    assert methods(lines)[0] == "failed"
    assert lines[-1]["error"]["message"] == f"{act} met an error before any launch: RuntimeError: the observer broke"
    assert reserved(h) == [1] and await highest(h, "anna") == 0
    lines = await h.send(method, {**params, **numbered("anna", 1)}, land=False)
    assert methods(lines) == ["failed", "enabled", "result"], "sent again, it cancels"
    assert reserved(h) == [] and await highest(h, "anna") == 1
    for launch in h.pending:
        launch.coroutine.close()


@pytest.mark.parametrize("method, params, act", CANCELS[::2], ids=["cancel", "press"])
async def test_an_error_met_as_what_had_returned_lands_first_is_no_request_s(method, params, act):
    """An observer raises as ``Post`` lands, which the runner logs, as at a wake. The request
    is then served, and takes its number."""
    h = Harness(filing("Landed"))
    await h.loaded("filing")
    await h.send("fire", {"transition": "File"})
    await h.send("fire", {"transition": "Post"}, land=False)
    [flight] = [each for each in h.owner._loaded.outer.net._live.values() if each.task is not None]
    await asyncio.wait([flight.task])
    lines = await h.send(method, {**params, **numbered("anna", 1)}, land=False)
    assert methods(lines) == ["landed", "failed", "enabled", "result"]
    assert reserved(h) == [] and await highest(h, "anna") == 1
    for launch in h.pending:
        launch.coroutine.close()


@pytest.mark.parametrize("method, params, act", [
    ("fire", {"transition": "File"}, "firing 'File' by name"), ("fire", {}, "a firing"), ("step", {}, "a step"),
    ("press", {"control": "file"}, "a press of 'file'"),
], ids=["named fire", "fire", "step", "press"])
async def test_a_reservation_an_observer_met_takes_its_number_and_is_made_once(method, params, act):
    h = Harness(filing("Reserved"))
    await h.loaded("filing")
    lines = await h.send(method, {**params, **numbered("anna", 1)})
    assert methods(lines) == ["reserved", "enabled", "error"]
    assert lines[-1]["error"] == {
        "message": f"{act} met an error after 1 reservation: RuntimeError: the observer broke",
        "code": "net_function_failed",
    }
    assert refusal(await h.send(method, {**params, **numbered("anna", 1)})) == overtaken(1)
    assert reserved(h) == [1]


@pytest.mark.parametrize("breaks_at, when, made", [
    (1, "before any launch", []), (2, "after 1 reservation", [1]), (3, "after 2 reservations", [1, 2]),
])
async def test_a_step_whose_guard_failed_after_a_reservation_takes_its_number(breaks_at, when, made):
    """No observer: the step reserves a firing for each paper before the one its guard fails for."""
    h = Harness(filing("nothing", breaks_at=breaks_at))
    await h.loaded("filing")
    [*_told, answer] = await h.send("step", numbered("anna", 1))
    assert answer["error"]["message"] == f"a step met an error {when}: RuntimeError: the guard broke"
    assert reserved(h) == made and await highest(h, "anna") == (1 if made else 0)


@pytest.mark.parametrize("told, before, method, params, met", [
    ("Failed", True, "cancel", {"transition": "File"}, "cancelling 'File' met an error after the cancel"),
    ("Failed", True, "press", {"control": "cancel"}, "a press of 'cancel' met an error after the cancel"),
    ("Launched", True, "launch", {"transition": "File"}, "launching 'File' met an error after 1 launch"),
    ("Launched", True, "press", {"control": "file it"}, "a press of 'file it' met an error after 1 launch"),
    ("Reserved", False, "fire", {"transition": "File"}, "firing 'File' by name met an error after 1 reservation"),
    ("Reserved", False, "press", {"control": "file"}, "a press of 'file' met an error after 1 reservation"),
    ("Reserved", False, "step", {}, "a step met an error after 1 reservation"),
    ("Launched", False, "fire", {"transition": "Post"}, "firing 'Post' by name met an error after 1 launch"),
], ids=["cancel", "press of a cancel", "launch", "press of a launch", "a reservation", "press of one", "step", "fire"])
async def test_an_error_of_a_refusals_type_after_the_change_is_no_refusal(told, before, method, params, met):
    """An observer raises what the library refuses a launch with, once the change is made:
    ``net_function_failed``, the change told, its words saying what was done, and the number
    taken."""
    h = Harness(filing(told, NotEnabledError))
    await h.loaded("filing")
    if before:
        await h.send("fire", {"transition": "File"})
    [first, *_more, answer] = await h.send(method, {**params, **numbered("anna", 1)}, land=False)
    assert first["method"] == told.lower()
    assert answer["error"] == {
        "message": f"{met}: NotEnabledError: {NotEnabledError('File', "an observer's fire", 'why')}",
        "code": "net_function_failed",
    }
    assert await highest(h, "anna") == 1
    for launch in h.pending:
        launch.coroutine.close()


@pytest.mark.parametrize("method, params, code", [
    ("fire", {"transition": "Post"}, "not_enabled"), ("press", {"control": "file"}, "not_enabled"),
    ("launch", {"transition": "File"}, "not_enabled"), ("launch", {"transition": "Post"}, "not_reserved"),
    ("cancel", {"transition": "Post"}, "not_reserved"), ("press", {"control": "cancel 2"}, "not_reserved"),
], ids=["fire", "press", "launch switched off", "launch", "cancel", "press of a cancel"])
async def test_a_refusal_by_the_library_keeps_its_code(method, params, code):
    """Nothing changed, nothing is told before it, and it takes no number, though an observer
    would raise the same type at any change."""
    h = Harness(filing("Launched", NotEnabledError))
    await h.loaded("filing")
    await h.send("fire", {"transition": "File"})
    for name in ("File", "Post"):
        await h.send("switch_off", {"transition": name})
    refused = await h.send(method, {**params, **numbered("anna", 1)}, land=False)
    assert [line["error"]["code"] for line in refused] == [code]
    assert reserved(h) == [1] and await highest(h, "anna") == 0


async def test_a_step_the_library_refuses_keeps_its_code():
    """While a function on a thread, its firing cancelled, has not returned."""
    begun, gate = threading.Event(), threading.Event()

    def work(job: int) -> None:
        begun.set()
        gate.wait(30)  # reached only where the test fails before it opens the gate

    @petri_net(name="working")
    def working() -> Net:
        return NetOperations.build([Place("Jobs", int, [1]), Transition("Work", work, inputs=[Arcs.take("job", "Jobs")])])

    h = Harness(working)
    await h.loaded("working")
    try:
        await h.send("fire", {"transition": "Work"}, land=False)
        assert await asyncio.to_thread(begun.wait, 30)
        await NetOperations.cancel_in_flight(h.owner._loaded.outer.net)
        *_told, answer = await h.send("step", numbered("anna", 1), land=False)
        assert answer["error"]["code"] == "function_still_running" and await highest(h, "anna") == 0
    finally:
        gate.set()
        for handed in (*[launch.coroutine for launch in h.pending], *h.returning):
            handed.close()


@pytest.mark.parametrize("open_to_ship, code, applied", [(False, "not_enabled", 0), (True, "net_function_failed", 1)])
async def test_a_try_a_request_found_due_leaves_a_launch_and_not_its_own_change(open_to_ship, code, applied):
    """``Ship`` launches nothing: refused, the request takes no number, though a try
    launched; where a function failed after that launch, it does (§6.7)."""
    h = Harness(trying)
    await h.send("load", {"net": "trying", **STILL})
    await h.send("step")
    await h.send("switch_off", {"transition": "Charge"})
    await h.send("advance", {"by": 1})
    await h.send("switch_on", {"transition": "Charge"})
    await h.send("set_param", {"param": "open", "value": open_to_ship})
    lines = await h.send("fire", numbered("anna", 1, transition="Ship"))
    assert methods(lines)[0] == "try_launched" and lines[-1]["error"]["code"] == code
    assert await highest(h, "anna") == applied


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
