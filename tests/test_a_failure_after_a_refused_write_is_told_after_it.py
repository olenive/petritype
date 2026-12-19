"""A firing whose function met a refused write, went on from it, and then failed again
before the firing ended fails once, told by the first failure in time: the refused write
sets the kind, ``transition_function``, and leads the error, and the later failure is told
after it, ``"<the refusal>; then <what failed>: <what it would have said alone>"``, the
refusal less the full stop that ends it, what failed being its transition function, its
placement function or its result, which could not be placed. So on ``Failed``, on ``TryFailed`` and on the protocol runner's ``failed``
and ``execution_stopped``, which name the nets in both in their own words.

A refused write alone, and a later failure alone, are told as before; and so is a
function that passes the refusal on, raising it, raising its own error from it or while
handling it: it failed once, decided by the exceptions themselves, never by their words.
A second refusal the function raises as its own error is a later failure. The firing's
outcome keeps the refusal as the cause of its ``TransitionFailedError``. The net and
names are those of the Rust library's tests, with more ways a result cannot be placed."""

import asyncio
import copy
import datetime
from typing import Any, Optional

import pytest

from petritype import (
    Arcs, Failed, Firing, Net, NestedNets, NetOperations, PassOn, Place, Placement, Timings, Transition, TryFailed,
    petri_net,
)
from petritype.core.firings import Flights
from petritype.core.net_components import EncapsulatedNetError, NetEvents, ReadOnlyError, _Refusals
from petritype.runner.owner import Owner
from petritype.runner.registry import Registry

THENS = ("errs", "placement_raises", "strays")
LATER = {
    "errs": "its transition function failed: Broke: the pen broke",
    "placement_raises": "its placement function failed: Broke: no tray for receipt 7",
    "strays": (
        "its result could not be placed: ValueError: transition 'File': pair 1 of its placement names 'stray', "
        "which is not an output arc of the transition; its output arcs are 'field', 'receipt'"
    ),
}
ALONE = {"errs": "transition_function", "placement_raises": "placement_function", "strays": "result"}
# Each way a result cannot be placed that the landing checks: an arc that is not the
# transition's, a number along an arc it does not allow, a token passed on that the firing
# did not take, a key that cannot be read, and writes that leave a place below its minimum.
UNPLACED = ("strays", "counts", "passes_on_a_stranger", "keys", "removes")


class Broke(Exception):
    """What failed after the refused write."""


def unit() -> Net:
    """A unit, encapsulated: ``Orders In``, a port holding an order, of capacity 2,
    which keeps 1, and ``Notes``, which is no port."""
    return NetOperations.build([
        Place("Orders In", str, ["Order"], port=True, capacity=2, minimum=1), Place("Notes", str),
    ], template="Unit")


def filing(writes: bool, then: str, tries: int = 1, runs: str = "thread") -> Net:
    """``Field`` holding an encapsulated unit, ``Receipts``, ``Elsewhere`` and an empty
    ``Pens``. ``File`` takes the unit, reaching its port ``Orders In`` to put one order
    and remove any, and, where ``writes``, puts a note into its ``Notes``, which is no
    port, and goes on from the refusal; then does as ``then`` says, its placement
    function placing the unit back along ``field`` and its receipt, 7, along
    ``receipt``: ``"files"``; ``"errs"``, the pen broke; ``"placement_raises"``, no tray
    for the receipt; ``"strays"``, its receipt along ``stray``, an output arc of
    ``Stray`` and not of ``File``; ``"counts"``, the receipt twice; ``"passes_on_a_stranger"``,
    7 passed on; ``"keys"``, a receipt whose key cannot be read; ``"removes"``, the
    unit's order taken; ``"puts"``, another order put; ``"passes_on"``, raising the
    refusal; ``"raises_from"``, raising its own error from it; ``"raises_in_except"``,
    raising its own error while handling it; ``"second_refusal"`` and
    ``"second_refusal_in_except"``, a take from ``Notes``, refused too and let go on, after
    handling the first or while. ``Stray`` takes a pen and never fires. ``File`` has
    ``tries``, the next at once, and runs on a thread, inline or as a task, as ``runs``
    says."""

    def go_on(field: Net) -> tuple[PassOn[Net], int]:
        if writes:
            try:
                NestedNets.put(field, "Notes", ["Forged"])
            except EncapsulatedNetError as refusal:
                if then == "passes_on":
                    raise
                if then == "raises_from":
                    raise Broke("could not file") from refusal
                if then == "raises_in_except":
                    raise Broke("could not file")  # noqa: B904, raised while handling the refusal
                if then == "second_refusal_in_except":
                    NestedNets.take(field, "Notes")
        if then == "second_refusal":
            NestedNets.take(field, "Notes")
        if then == "errs":
            raise Broke("the pen broke")
        if then == "removes":
            NestedNets.take(field, "Orders In")
        if then == "puts":
            NestedNets.put(field, "Orders In", ["Rush order"])
        return PassOn(field), 7

    def file(field: Net) -> tuple[PassOn[Net], int]:
        return go_on(field)

    async def file_async(field: Net) -> tuple[PassOn[Net], int]:
        return go_on(field)

    def place(returned: tuple[PassOn[Net], int]) -> Placement:
        field, receipt = returned
        if then == "placement_raises":
            raise Broke(f"no tray for receipt {receipt}")
        if then == "counts":
            return Placement([("field", field), ("receipt", receipt), ("receipt", receipt)])
        if then == "passes_on_a_stranger":
            return Placement([("field", field), ("receipt", PassOn(receipt))])
        return Placement([("field", field), ("stray" if then == "strays" else "receipt", receipt)])

    def odd(receipt: int) -> bool:
        if then == "keys":
            raise Broke(f"no key for receipt {receipt}")
        return receipt % 2 == 1

    tried: dict[str, Any] = {"tries": tries, "wait_between_tries": Timings.after(datetime.timedelta(0))} \
        if tries > 1 else {}
    return NetOperations.build([
        Place("Field", Net, [unit()], nested=True), Place("Receipts", int, keys={"odd": odd}),
        Place("Elsewhere", int), Place("Pens", int),
        Transition("Stray", stray, inputs=[Arcs.take("pen", "Pens")], outputs=[Arcs.output("stray", "Elsewhere")]),
        Transition(
            "File", file_async if runs == "async" else file,
            inputs=[Arcs.take("field", "Field", reaches=[Arcs.reach("Orders In", at_most=1, removes_at_most="any")])],
            outputs=[Arcs.output("field", "Field", passes_on="field"), Arcs.output("receipt", "Receipts")],
            placement_function=place, inline=runs == "inline", **tried,
        ),
    ], record_events=True)


def stray(pen: int) -> int:
    return pen


async def file_once(net: Net) -> tuple[Firing, list[Any]]:
    """``File`` fired by name and waited for, and what it told as its tries and its
    firing failed; the unit is back in ``Field``, and nothing was placed."""
    firing = await NetOperations.fire(net, "File", wait=True)
    assert firing is not None and firing.outcome is not None and not firing.outcome.landed
    told = [event for event in net.drain_events() if isinstance(event, (TryFailed, Failed))]
    assert len(net.place("Field").tokens) == 1 and net.place("Receipts").tokens == []
    assert net.place("Elsewhere").tokens == [] and net.place("Field").tokens[0].place("Notes").tokens == []
    assert net.place("Field").tokens[0].place("Orders In").tokens == ["Order"], "nothing it wrote landed"
    return firing, told


def refusal_of(firing: Firing) -> EncapsulatedNetError:
    """The refusal the firing failed with, its outcome's cause."""
    assert firing.outcome is not None and firing.outcome.error is not None
    cause = firing.outcome.error.__cause__
    assert isinstance(cause, EncapsulatedNetError) and cause.place == "Notes", cause
    return cause


def words(error: BaseException) -> str:
    return f"{type(error).__name__}: {error}"


def leading(error: BaseException) -> str:
    """A refusal's words as they lead a joined text: less the full stop that ends them."""
    said = words(error)
    assert said.endswith(".") and not said.endswith(".."), said
    return said[:-1]


@pytest.mark.parametrize("runs", ["thread", "inline", "async"])
@pytest.mark.parametrize("then", THENS)
def test_a_failure_after_a_refused_write_is_told_after_the_refusal(then: str, runs: str):
    async def go() -> None:
        firing, told = await file_once(filing(True, then, runs=runs))
        assert firing.outcome is not None and firing.outcome.kind == "transition_function", "the refusal's kind"
        refusal = refusal_of(firing)
        [failed] = told
        assert isinstance(failed, Failed) and failed.kind == "transition_function"
        assert failed.error == f"{leading(refusal)}; then {LATER[then]}", "both, in order"
        assert _Refusals.kept_on(failed) is not None, "the refusal kept for a reader that names nets its own way"
        kept = _Refusals.later_on(failed)
        assert kept is not None and (kept.first, kept.kind) == (words(refusal), ALONE[then])
        copied = copy.copy(failed)
        assert copied == failed and _Refusals.later_on(copied) is None, "a copy keeps no private attribute"

    asyncio.run(go())


def test_a_try_that_fails_after_a_refused_write_tells_both():
    """Both tries ran; each try's failure and the firing's tell both, and nothing either
    try produced is placed."""
    async def go() -> None:
        net = filing(True, "strays", tries=2)
        firing, told = await file_once(net)
        both = f"{leading(refusal_of(firing))}; then {LATER['strays']}"
        assert [(type(event).__name__, event.kind, event.error) for event in told] == [
            ("TryFailed", "transition_function", both), ("Failed", "transition_function", both),
        ]
        assert firing.try_number == 2

    asyncio.run(go())


def test_the_first_text_leads_less_one_full_stop_that_ends_it():
    """Joined, the first text drops one full stop that ends it, and only that; the
    later text keeps its own, and a text told alone is not joined."""
    assert NetEvents.then_words("A: it was refused.", "result", "B: no room.") == (
        "A: it was refused; then its result could not be placed: B: no room."
    )
    assert NetEvents.then_words("A: it ran out", "transition_function", "B: it broke") == (
        "A: it ran out; then its transition function failed: B: it broke"
    )
    assert NetEvents.then_words("A: wait..", "placement_function", "B") == (
        "A: wait.; then its placement function failed: B"
    )


@pytest.mark.parametrize("then", THENS)
def test_a_refused_write_alone_and_a_failure_alone_are_told_alone(then: str):
    async def go() -> None:
        firing, [failed] = await file_once(filing(True, "files"))
        refusal = refusal_of(firing)
        assert (failed.kind, failed.error) == ("transition_function", words(refusal)), "the refusal alone"
        assert _Refusals.later_on(failed) is None and firing.outcome is not None
        assert firing.outcome.error is not None and firing.outcome.error._later is None

        firing, [failed] = await file_once(filing(False, then))
        assert firing.outcome is not None and firing.outcome.kind == ALONE[then] == failed.kind
        assert failed.error == LATER[then].split(": ", 1)[1], "the later failure alone, as before"
        assert _Refusals.later_on(failed) is None

        net = filing(False, "files")
        landed = await NetOperations.fire(net, "File", wait=True)
        assert landed is not None and landed.outcome is not None and landed.outcome.landed
        assert net.place("Receipts").tokens == [7]

    asyncio.run(go())


@pytest.mark.parametrize("then", UNPLACED)
def test_every_way_a_result_cannot_be_placed_is_told_after_the_refusal(then: str):
    """What follows the refusal is what the result's landing would have said alone, the
    landing judged with nothing changed: the unit's order still there, nothing placed."""
    async def go() -> None:
        _firing, [alone] = await file_once(filing(False, then))
        assert alone.kind == "result"
        firing, [failed] = await file_once(filing(True, then))
        assert failed.kind == "transition_function"
        assert failed.error == f"{leading(refusal_of(firing))}; then its result could not be placed: {alone.error}"

    asyncio.run(go())


@pytest.mark.parametrize("tries", [1, 2])
def test_writes_within_the_room_the_firing_holds_are_no_later_failure(tries: int):
    """A put within its reach fills room its firing reserved, which the landing's judge
    counts as the firing's own, so the refusal is told alone, on each try."""
    async def go() -> None:
        firing, told = await file_once(filing(True, "puts", tries=tries))
        refusal = words(refusal_of(firing))
        assert [(event.kind, event.error) for event in told] == [("transition_function", refusal)] * tries

        net = filing(False, "puts", tries=tries)
        landed = await NetOperations.fire(net, "File", wait=True)
        assert landed is not None and landed.outcome is not None and landed.outcome.landed
        assert net.place("Field").tokens[0].place("Orders In").tokens == ["Order", "Rush order"]

    asyncio.run(go())


@pytest.mark.parametrize("then", ["passes_on", "raises_from", "raises_in_except"])
def test_a_function_that_passes_the_refusal_on_fails_with_it_alone(then: str):
    async def go() -> None:
        firing, [failed] = await file_once(filing(True, then))
        refusal = refusal_of(firing)
        assert (failed.kind, failed.error) == ("transition_function", words(refusal))
        assert _Refusals.later_on(failed) is None

    asyncio.run(go())


@pytest.mark.parametrize("then", ["second_refusal", "second_refusal_in_except"])
def test_a_second_refusal_it_raises_is_its_own_failure_told_after_the_first(then: str):
    """Only the first refusal fails the firing; one the function raises as its own error
    after it, or while handling it, is a later failure of the function's."""
    async def go() -> None:
        firing, [failed] = await file_once(filing(True, then))
        first = words(refusal_of(firing))
        assert first.startswith("EncapsulatedNetError: a put at place 'Notes'")
        assert failed.kind == "transition_function"
        assert failed.error == (
            f"{leading(refusal_of(firing))}; then its transition function failed: "
            f"{first.replace('a put at', 'a take at', 1)}"
        ), "the later keeps its full stop"

    asyncio.run(go())


def test_a_placement_function_that_goes_on_from_its_own_refusal_is_told_after_it():
    """A placement function that catches the refusal of a write of its own and raises
    fails its firing with the refusal, of its own kind, then its error; one that lets
    the refusal go on out of it fails with the refusal alone, as before."""
    shelf = NetOperations.build([Place("Shelf", str)], exposed=True)

    def placing(goes_on: bool):
        def place(pot: str) -> Placement:
            try:
                NestedNets.put(shelf, "Shelf", ["Shard"])
            except ReadOnlyError:
                if goes_on:
                    raise Broke(f"no room for {pot}") from None
                raise
            return Placement([("pot", pot)])
        return place

    async def go() -> None:
        for goes_on in (True, False):
            net = NetOperations.build([
                Place("Rack", str, ["Teapot"]), Place("Kiln", str),
                Transition("Load", lambda pot: pot, inputs=[Arcs.take("pot", "Rack")],
                           outputs=[Arcs.output("pot", "Kiln")], placement_function=placing(goes_on)),
            ], record_events=True)
            firing = await NetOperations.fire(net, "Load", wait=True)
            assert firing is not None and firing.outcome is not None
            assert firing.outcome.kind == "placement_function", "the refusal is its placement function's"
            assert firing.outcome.error is not None
            refusal = firing.outcome.error.__cause__
            assert isinstance(refusal, ReadOnlyError) and "the placement function of transition 'Load'" in str(refusal)
            [failed] = [event for event in net.drain_events() if isinstance(event, Failed)]
            told = f"{leading(refusal)}; then its placement function failed: Broke: no room for Teapot" if goes_on \
                else words(refusal)
            assert (failed.kind, failed.error) == ("placement_function", told)
            assert net.place("Rack").tokens == ["Teapot"] and shelf.place("Shelf").tokens == []

    asyncio.run(go())


def test_a_firing_let_go_of_after_both_is_told_as_a_landing_tells_it():
    """A run that ends lets go of a firing whose function has come to both, landing
    nothing (``Flights.drop``): it is told by the refusal, then its function's failure."""
    async def go() -> None:
        net = filing(True, "errs")
        firing = await NetOperations.fire(net, "File")
        assert firing is not None
        await NetOperations.until_returned(net)
        flight = firing._flight
        assert flight is not None and flight.done is not None
        Flights.drop(flight)
        [failed] = [event for event in net.drain_events() if isinstance(event, Failed)]
        assert (failed.kind, failed.error) == ("transition_function", f"{leading(refusal_of(firing))}; then {LATER['errs']}")

    asyncio.run(go())


@petri_net(name="filing")
def filing_room() -> Net:
    return filing(True, "errs")


class Wire:
    """Feeds the owner, landing every launch at once."""

    def __init__(self) -> None:
        self.owner = Owner(Registry.from_factories([filing_room]))
        self.next_id = 0

    async def send(self, method: str, params: Optional[dict] = None) -> list[dict]:
        self.next_id += 1
        out = await self.owner.handle({"id": str(self.next_id), "method": method, "params": params or {}})
        lines, queue = list(out.lines), list(out.launches)
        while queue:
            out = await self.owner.completed(await queue.pop(0).coroutine)
            lines.extend(out.lines)
            queue.extend(out.launches)
        return lines


@pytest.mark.parametrize("method", ["fire", "start"])
def test_the_runner_tells_both_in_its_own_words(method: str):
    """The runner names the carried net in the refusal as its requests address it, and
    tells the later failure after it, on ``failed``, the log and ``execution_stopped``."""
    async def go() -> None:
        wire = Wire()
        assert "result" in (await wire.send("load", {"net": "filing"}))[-1]
        lines = await wire.send(method, {"transition": "File", "wait": True} if method == "fire" else {})
        [failed] = [line["params"] for line in lines if line.get("method") == "failed"]
        assert failed["kind"] == "transition_function"
        first, then = failed["error"].split("; then ", 1)
        assert first.startswith("EncapsulatedNetError: a put at place 'Notes' of net 'Unit' (nested_id "), (
            "the net named as the runner's requests address it"
        )
        assert first.endswith(", or declare the net exposed"), "less the full stop that ends it"
        assert then == LATER["errs"]
        [log] = (await wire.send("get_log"))[-1]["result"]["entries"]
        assert log["error"] == failed["error"]
        if method == "start":
            [stopped] = [line["params"] for line in lines if line.get("method") == "execution_stopped"]
            assert stopped["error_type"] == "EncapsulatedNetError"
            assert stopped["message"] == failed["error"].split(": ", 1)[1]

    asyncio.run(go())
