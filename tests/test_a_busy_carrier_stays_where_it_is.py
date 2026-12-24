"""A busy carrier stays where it is (rules/from-outside.md, rule 4): while a net a
token carries has a firing reserved or in flight, in that net or in any net inside it,
the token is not taken out, removed, replaced or set away, by the program or by a
command, since the firing lands in the tree it began in. The refusal is the one a net
with such a firing meets as it enters a tree on another clock (``HeldByFiringError``,
``holder`` ``"in_flight"``), after every refusal the write had before, and a control's
command so refused answers ``carrier_busy`` on the wire (PROTOCOL.md §3). A load into
the net around is refused until the firing has landed or is cancelled; the runner's load
and reset cancel the firings first.
"""

import asyncio
import datetime
import logging
import threading
from typing import Any, Callable

import pytest

from petritype import (
    Arcs,
    BeingReadError,
    BelowMinimumError,
    Clock,
    ControlSpec,
    EncapsulatedNetError,
    HeldByFiringError,
    InFlightError,
    NestedNets,
    Net,
    NetJson,
    NetOperations,
    Place,
    Remove,
    Replace,
    RunContext,
    Runner,
    Transition,
    petri_net,
)
from petritype.runtime import SetTokens, by_control
from tests.test_runner_owner import Harness, result
from firing_helpers import refusals_told

NINE = datetime.datetime(2026, 12, 12, 9, 0, tzinfo=datetime.timezone.utc)


def worker(gate: threading.Event, **build: Any) -> Net:
    """``In -(Work)-> Out``, ``Work`` waiting for its launch, its transition function
    held until the test opens ``gate``."""

    def held(x: int) -> int:
        assert gate.wait(5), "the test never opened the gate"
        return x

    return NetOperations.build([
        Place("In", int, [1], port=True), Place("Out", int),
        Transition("Work", held, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")],
                   waits_for_launch=True),
    ], template="Worker", **build)


def carrying(work: Net, depth: int) -> Net:
    """The net the token at ``Dock`` carries: ``work`` itself, or a net whose token
    carries it, one level deeper."""
    if depth == 0:
        return work
    return NetOperations.build([Place("Seats", Net, [work], nested=True, port=True)], template="Middle")


def docked(carried: Net, **place: Any) -> Net:
    """An exposed net whose one token at ``Dock`` carries ``carried``."""
    return NetOperations.build([Place("Dock", Net, [carried], nested=True, **place)], exposed=True, record_events=True)


def strictly(net: Net, command: Any) -> int:
    """``command`` applied by the runtime under ``strict``, as a program drains its input."""
    inbox: asyncio.Queue = asyncio.Queue()
    inbox.put_nowait(command)
    return Runner.drain_inbox(RunContext(net=net, inbox=inbox, strict=True))


def empty() -> Net:
    return NetOperations.build([])


# Each write that would send the token at ``Dock`` away, given the net, the token's id
# and the net it carries.
WRITES: dict[str, Callable[[Net, int, Net], Any]] = {
    "a take": lambda net, token, carried: NestedNets.take(net, "Dock"),
    "a removal": lambda net, token, carried: NestedNets.remove(net, "Dock", token),
    "a replacement": lambda net, token, carried: NestedNets.replace(net, "Dock", token, empty()),
    "a Remove": lambda net, token, carried: strictly(net, Remove("Dock", token)),
    "a Replace": lambda net, token, carried: strictly(net, Replace("Dock", token, empty())),
    "a SetTokens": lambda net, token, carried: strictly(net, SetTokens("Dock", [])),
    "a SetTokens that names the net again": lambda net, token, carried: strictly(net, SetTokens("Dock", [carried])),
    "a replacement that names the net again": lambda net, token, carried: NestedNets.replace(
        net, "Dock", token, carried),
    "a Replace that names the net again": lambda net, token, carried: strictly(net, Replace("Dock", token, carried)),
    "a control's Remove": lambda net, token, carried: strictly(net, by_control(Remove("Dock", token))),
    "a control's Replace": lambda net, token, carried: strictly(net, by_control(Replace("Dock", token, empty()))),
    "a control's SetTokens": lambda net, token, carried: strictly(net, by_control(SetTokens("Dock", []))),
}


@pytest.mark.parametrize("depth", [0, 1], ids=["in the carried net", "one level deeper"])
@pytest.mark.parametrize("write", WRITES)
def test_a_token_whose_net_has_a_firing_reserved_or_in_flight_is_not_sent_away(write, depth):
    gate = threading.Event()
    work = worker(gate)
    carried = carrying(work, depth)
    net = docked(carried)
    [token] = net.place("Dock").token_ids
    where = "a firing of its transition 'Work'" if depth == 0 else (
        "a firing of transition 'Work' of net 'Worker', inside it,"
    )

    def refused(state: str) -> None:
        net.drain_events()
        with pytest.raises(HeldByFiringError) as refusal:
            WRITES[write](net, token, carried)
        assert refusal.value.holder == "in_flight"
        assert refusal.value.net == ("Worker" if depth == 0 else "Middle")
        said = str(refusal.value)
        assert f"{where} {state}" in said, said
        assert f"token {token} there carries the net; a firing lands in the tree it began in" in said, said
        assert net.place("Dock").token_ids == (token,) and net.place("Dock").tokens == [carried]
        by_command = any(word[0].isupper() for word in write.split())
        assert refusals_told(net) == ([refusal.value] if by_command else []), "nothing else told"

    async def go() -> None:
        assert await NetOperations.fire(work, "Work") is not None
        refused("is reserved")
        launched = await NetOperations.launch(work, "Work")
        assert launched is not None
        refused("is in flight until it lands")
        gate.set()
        await NetOperations.wait(work, [launched])
        assert NestedNets.take(net, "Dock") == [carried], "free once the firing has landed"

    asyncio.run(go())


def test_a_carrier_whose_reservation_is_cancelled_is_free_to_go():
    work = worker(threading.Event())
    net = docked(work)
    [token] = net.place("Dock").token_ids

    async def go() -> None:
        await NetOperations.fire(work, "Work")
        with pytest.raises(HeldByFiringError, match="Cancel the firing, or make the change once it has landed"):
            NestedNets.remove(net, "Dock", token)
        await NetOperations.cancel_in_flight(work)
        assert NestedNets.remove(net, "Dock", token) is work

    asyncio.run(go())


def test_the_programs_command_that_would_send_a_busy_carrier_away_is_dropped_and_logged_when_not_strict(caplog):
    work = worker(threading.Event())
    net = docked(work)
    [token] = net.place("Dock").token_ids

    async def go() -> None:
        await NetOperations.fire(work, "Work")
        inbox: asyncio.Queue = asyncio.Queue()
        inbox.put_nowait(Remove("Dock", token))
        with caplog.at_level(logging.WARNING):
            assert Runner.drain_inbox(RunContext(net=net, inbox=inbox)) == 0, "not applied"
        assert net.place("Dock").token_ids == (token,)
        assert any(f"token {token} there carries the net" in record.getMessage() for record in caplog.records), "logged"
        await NetOperations.cancel_in_flight(work)

    asyncio.run(go())


# --- the refusals a write had come first ---------------------------------------------------------


def test_every_refusal_a_write_had_comes_before_the_busy_carrier():
    """No such place, an encapsulated net, too few tokens, the minimum, a token being
    read and a new net that may not enter are each refused as before, though the token
    is a busy carrier too."""
    gate, looked = threading.Event(), threading.Event()
    work = worker(gate)

    def look(n: Net) -> int:
        assert looked.wait(5), "the test never opened the gate"
        return 1

    net = NetOperations.build([
        Place("Dock", Net, [work], nested=True, port=True, minimum=1), Place("Seen", int),
        Place("Hold", Net, [worker(gate)], nested=True),
        Transition("Look", look, inputs=[Arcs.read("n", "Dock")], outputs=[Arcs.output("m", "Seen")],
                   waits_for_launch=True),
    ])
    [token] = net.place("Dock").token_ids
    [held] = net.place("Hold").token_ids
    [hold] = net.place("Hold").tokens

    async def go() -> None:
        await NetOperations.fire(work, "Work")
        await NetOperations.fire(hold, "Work")
        with pytest.raises(KeyError):
            NestedNets.take(net, "Nowhere")
        for refused in (
            lambda: NestedNets.take(net, "Hold"), lambda: NestedNets.remove(net, "Hold", held),
            lambda: NestedNets.replace(net, "Hold", held, empty()), lambda: strictly(net, Remove("Hold", held)),
        ):
            with pytest.raises(EncapsulatedNetError):
                refused()
        with pytest.raises(ValueError, match="holds 1 token, not 2") as too_few:
            NestedNets.take(net, "Dock", 2)
        assert not isinstance(too_few.value, HeldByFiringError)
        for refused in (
            lambda: NestedNets.take(net, "Dock"), lambda: NestedNets.remove(net, "Dock", token),
            lambda: strictly(net, Remove("Dock", token)), lambda: strictly(net, SetTokens("Dock", [])),
        ):
            with pytest.raises(BelowMinimumError):
                refused()
        stranger = worker(threading.Event(), clock=Clock.simulated(NINE))
        await NetOperations.fire(stranger, "Work")
        for refused in (
            lambda: NestedNets.replace(net, "Dock", token, stranger),
            lambda: strictly(net, Replace("Dock", token, stranger)),
        ):
            with pytest.raises(HeldByFiringError, match="the net would go by the clock of the net it enters"):
                refused()
        await NetOperations.fire(net, "Look")
        await NetOperations.launch(net, "Look")
        for refused in (
            lambda: NestedNets.take(net, "Dock"), lambda: NestedNets.remove(net, "Dock", token),
            lambda: strictly(net, Remove("Dock", token)),
        ):
            with pytest.raises(BelowMinimumError) as every:
                refused()
            assert [type(each) for each in every.value.also] == [BeingReadError, InFlightError]
        for refused in (
            lambda: NestedNets.replace(net, "Dock", token, empty()),
            lambda: strictly(net, Replace("Dock", token, empty())), lambda: strictly(net, SetTokens("Dock", [empty()])),
        ):
            with pytest.raises(BeingReadError, match="reads a token there") as being_read:
                refused()
            assert being_read.value.holder == "other"
            assert [type(each) for each in being_read.value.also] == [InFlightError]
        assert net.place("Dock").token_ids == (token,)
        looked.set()
        while NetOperations.firings_in_flight(net):
            await asyncio.wait_for(NetOperations.until_returned(net), 5)
            await NetOperations.catch_up(net)
        with pytest.raises(HeldByFiringError, match="token .* there carries the net"):
            NestedNets.replace(net, "Dock", token, empty())
        for each in (net, stranger):
            await NetOperations.cancel_in_flight(each)

    asyncio.run(go())


# --- a load and a reset ----------------------------------------------------------------------------


def test_a_load_of_the_net_around_a_busy_carrier_is_refused_until_its_firing_is_cancelled():
    """A load would replace the net the token carries under its firing
    (``EncapsulatedNets.firing_in_flight``): it is refused, nothing changed, and goes
    ahead once the program has cancelled the firing."""
    work = worker(threading.Event())
    net = docked(work)

    async def go() -> None:
        await NetOperations.fire(work, "Work")
        [token] = net.place("Dock").token_ids
        with pytest.raises(HeldByFiringError) as refused:
            NetJson.import_marking(net, {"Dock": []})
        assert str(refused.value) == (
            f"loading a marking on net '#{net.net_id}' is refused: a firing of transition 'Work' is reserved in net "
            f"'Worker', which token {token} at place 'Dock' carries, and loading replaces the tokens of every place. "
            f"Cancel the firing, or load once it has landed."
        )
        assert net.place("Dock").tokens == [work] and len(NetOperations.firings_reserved(work)) == 1
        await NetOperations.cancel_in_flight(net)
        NetJson.import_marking(net, {"Dock": []})
        assert net.place("Dock").tokens == []

    asyncio.run(go())


def dock_with_controls() -> Net:
    return NetOperations.build([Place("Dock", Net, [worker(threading.Event())], nested=True)])


def first(net: Net) -> int:
    return net.place("Dock").token_ids[0]


@petri_net(name="dock", controls={
    "remove": ControlSpec("", "button", "Remove", lambda _clicked, net: Remove("Dock", first(net))),
    "replace": ControlSpec("", "button", "Replace", lambda _clicked, net: Replace("Dock", first(net), empty())),
    "set": ControlSpec("", "button", "Set", lambda _clicked, net: SetTokens("Dock", [])),
})
def dock() -> Net:
    return dock_with_controls()


def loaded_net(h: Harness) -> Net:
    loaded = h.owner._loaded
    assert loaded is not None
    return loaded.outer.net


def busy(net: Net) -> Net:
    [carried] = net.place("Dock").tokens
    return carried


@pytest.mark.asyncio
async def test_a_controls_command_that_would_send_a_busy_carrier_away_is_carrier_busy():
    h = Harness(dock)
    await h.loaded("dock")
    net = loaded_net(h)
    [token] = net.place("Dock").token_ids
    await NetOperations.fire(busy(net), "Work")
    for control in ("remove", "replace", "set"):
        [line] = await h.send("press", {"control": control})
        assert line["error"] == {"code": "carrier_busy", "message": (
            f"a press of {control!r} at place 'Dock' on net 'Worker' (nested_id {busy(net).net_id}) is refused: a "
            f"firing of its transition 'Work' is reserved, and token {token} there carries the net; a firing lands "
            f"in the tree it began in, so a token that carries a net leaves its place between firings. Cancel the "
            f"firing, or make the change once it has landed."
        )}, control
    assert net.place("Dock").token_ids == (token,), "it stays"


@pytest.mark.asyncio
@pytest.mark.parametrize("method", ["reset", "load"])
async def test_a_reset_and_a_load_cancel_the_firings_of_a_busy_carrier_first(method):
    h = Harness(dock)
    await h.loaded("dock")
    before = busy(loaded_net(h))
    await NetOperations.fire(before, "Work")
    if method == "reset":
        assert result(await h.send("reset"))["status"] == "reset"
    else:
        await h.loaded("dock")
    assert loaded_net(h).place("Dock").tokens != [before], "a net built afresh"
    assert not NetOperations.firings_reserved(before), "its reservation cancelled"
