"""A firing whose function met a refused write, went on from it, and then failed again
before the firing ended fails once, told by the first failure in time: the refused write
sets the kind, ``transition_function``, and leads the error, and the later failure is told
after it, ``"<the refusal>; then <what failed>: <what it would have said alone>"``, the
refusal less the full stop that ends it, what failed being its transition function, its
placement function or its result, which could not be placed. So on ``Failed``, on
``TryFailed`` and on the protocol runner's ``failed``, ``try_failed`` and
``execution_stopped``, which name the nets in both in their own words, the try a failing
wait followed included. A try is tried again only where each of the
two alone would be: a result that cannot be placed, a passed deadline and a cancel end
the firing whatever tries remain.

A firing ended by the clock, out of time or past its deadline, or by a cancel, after its
function met a refused write, is told by the limit or the cancel, which sets the kind, and
then the refused write, of the kind of the function that met it, whenever a call looks:
on a thread, inline or async, on a try, for ``cancel_in_flight`` and for a run's own
cancel. A failure of the function's own that came after both is not told on the firing:
it is the limit's or the cancel's error's cause, and logged where an async function
raised it as it was stopped.

A refused write alone, and a later failure alone, are told as before; and so is a
function that passes the refusal on, raising it, raising its own error from it or while
handling it: it failed once, decided by the exceptions themselves, never by their words.
A second refusal the function raises as its own error is a later failure. The firing's
outcome keeps the refusal as the cause of its ``TransitionFailedError``, and the later
failure as its ``later``, a ``LaterFailure``; ``None`` where there was one failure. The
net and names are those of the Rust library's tests, with more ways a result cannot be
placed."""

import asyncio
import copy
import dataclasses
import datetime
import logging
import pickle
import threading
from typing import Any, Callable, Optional

import pytest

import petritype
from petritype import (
    Arcs, Clock, ExecutionMode, Failed, Firing, FunctionReturned, LaterFailure, ManualTime, Net, NestedNets,
    NetOperations, PassOn, Place, Placement, RunContext, Runner, Timing, Timings, Transition, TryFailed, petri_net,
)
from petritype.core.firings import Flights
from petritype.core.net_components import EncapsulatedNetError, EncapsulatedNets, NetEvents, ReadOnlyError, _Refusals
from petritype.runner.owner import Owner
from petritype.runner.registry import Registry

THENS = ("errs", "placement_raises", "strays")
LATER = {
    "errs": "its transition function failed: Broke: the pen broke",
    "placement_raises": "its placement function failed: Broke: no tray for receipt 7",
    "strays": (
        "its result could not be placed: ValueError: transition 'File': pair 1 of its placement names 'stray', "
        "which is not an output arc of the transition; its output arcs are 'field', 'receipt'; also, transition 'File': "
        "output arc 'receipt' to 'Receipts' declares no number, so it carries one token for each firing, and this firing "
        "produced 0 along it: to let it carry another number, declare a count, or a range: at_least=0, at_most=1 for none or one "
        "(Arcs.output)"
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


def filing(
    writes: bool, then: str, tries: int = 1, runs: str = "thread", meanwhile: Optional[Callable[[], Any]] = None,
    clock: Optional[Clock] = None, wait: Optional[Timing] = None, **limits: Any,
) -> Net:
    """``Field`` holding an encapsulated unit, ``Receipts``, ``Elsewhere`` and an empty
    ``Pens``. ``File`` takes the unit, reaching its port ``Orders In`` to put one order
    and remove any, and, where ``writes``, puts a note into its ``Notes``, which is no
    port, and goes on from the refusal; calls ``meanwhile``, if given, and awaits what
    it hands back as a task; then does as ``then`` says, its placement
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
    ``tries``, the next at once unless ``wait`` says when, and ``limits``, and runs on a
    thread, inline or as a task, as ``runs`` says, on ``clock``, else the net's own."""

    def writes_a_note(field: Net) -> None:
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

    def go_on(field: Net) -> tuple[PassOn[Net], int]:
        if then == "errs":
            raise Broke("the pen broke")
        if then == "removes":
            NestedNets.take(field, "Orders In")
        if then == "puts":
            NestedNets.put(field, "Orders In", ["Rush order"])
        return PassOn(field), 7

    def file(field: Net) -> tuple[PassOn[Net], int]:
        writes_a_note(field)
        if meanwhile is not None:
            meanwhile()
        return go_on(field)

    async def file_async(field: Net) -> tuple[PassOn[Net], int]:
        writes_a_note(field)
        if meanwhile is not None:
            await meanwhile()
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

    tried: dict[str, Any] = {"tries": tries, "wait_between_tries": wait or Timings.after(datetime.timedelta(0))} \
        if tries > 1 else {}
    return NetOperations.build([
        Place("Field", Net, [unit()], nested=True), Place("Receipts", int, keys={"odd": odd}),
        Place("Elsewhere", int), Place("Pens", int),
        Transition("Stray", stray, inputs=[Arcs.take("pen", "Pens")], outputs=[Arcs.output("stray", "Elsewhere")]),
        Transition(
            "File", file_async if runs == "async" else file,
            inputs=[Arcs.take("field", "Field", reaches=[Arcs.reach("Orders In", at_most=1, removes_at_most="any")])],
            outputs=[Arcs.output("field", "Field", passes_on="field"), Arcs.output("receipt", "Receipts")],
            placement_function=place, inline=runs == "inline", **tried, **limits,
        ),
    ], record_events=True, clock=clock)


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
        assert firing.outcome.error is not None
        later = firing.outcome.error.later
        assert isinstance(later, LaterFailure) and later.kind == ALONE[then], "the later failure on the outcome"
        assert LATER[then].endswith(words(later.error)), "its original error"
        assert isinstance(later.error, ValueError if then == "strays" else Broke)

    asyncio.run(go())


def test_the_later_failure_is_a_frozen_value_the_library_exports():
    later = LaterFailure("result", ValueError("no arc 'stray'"))
    assert petritype.LaterFailure is LaterFailure and "LaterFailure" in petritype.__all__
    assert later == LaterFailure("result", later.error) and (later.kind, str(later.error)) == ("result", "no arc 'stray'")
    with pytest.raises(dataclasses.FrozenInstanceError):
        later.kind = "transition_function"  # type: ignore[misc]


@pytest.mark.parametrize("then", ["errs", "placement_raises"])
def test_a_try_that_fails_after_a_refused_write_tells_both(then: str):
    """Both tries ran, each of the two failures alone being one a try is tried again
    for; each try's failure and the firing's tell both, and nothing either try produced
    is placed."""
    async def go() -> None:
        net = filing(True, then, tries=2)
        firing, told = await file_once(net)
        both = f"{leading(refusal_of(firing))}; then {LATER[then]}"
        assert [(type(event).__name__, event.kind, event.error) for event in told] == [
            ("TryFailed", "transition_function", both), ("Failed", "transition_function", both),
        ]
        assert firing.try_number == 2
        tried = told[0]
        kept, later = _Refusals.kept_on(tried), _Refusals.later_on(tried)
        assert isinstance(kept, EncapsulatedNetError) and kept.place == "Notes", (
            "the refusal kept for a reader that names nets its own way, as on the Failed"
        )
        assert later is not None and (later.kind, later.refusal) == (ALONE[then], None)
        for again in (copy.copy(tried), pickle.loads(pickle.dumps(tried))):
            assert again == tried and _Refusals.kept_on(again) is None and _Refusals.later_on(again) is None, (
                "a copy keeps no private attribute"
            )

    asyncio.run(go())


@pytest.mark.parametrize("runs", ["thread", "inline", "async"])
@pytest.mark.parametrize("then", UNPLACED)
def test_a_result_that_cannot_be_placed_after_a_refused_write_ends_the_firing_whatever_tries_remain(
    then: str, runs: str,
):
    """Alone, a result that cannot be placed ends the firing whatever tries remain; told
    after a refused write, it does the same: one ``Failed`` at the first try, no
    ``TryFailed``, the kind and the text as with one try."""
    async def go() -> None:
        _firing, [once] = await file_once(filing(True, then, runs=runs))
        firing, told = await file_once(filing(True, then, tries=2, runs=runs))
        assert [(type(event).__name__, event.kind, event.error) for event in told] == [
            ("Failed", "transition_function", once.error),
        ]
        assert "; then its result could not be placed: " in once.error
        assert firing.try_number == 1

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
    assert NetEvents.then_words("A: no wait.", "timed_out", "B: late.", tried=True) == (
        "A: no wait; its try had failed: B: late."
    ), "the try a failing wait followed, whatever its kind"


@pytest.mark.parametrize("then", THENS)
def test_a_refused_write_alone_and_a_failure_alone_are_told_alone(then: str):
    async def go() -> None:
        firing, [failed] = await file_once(filing(True, "files"))
        refusal = refusal_of(firing)
        assert (failed.kind, failed.error) == ("transition_function", words(refusal)), "the refusal alone"
        assert _Refusals.later_on(failed) is None and firing.outcome is not None
        assert firing.outcome.error is not None and firing.outcome.error.later is None, "one failure: no later"

        firing, [failed] = await file_once(filing(False, then))
        assert firing.outcome is not None and firing.outcome.kind == ALONE[then] == failed.kind
        assert failed.error == LATER[then].split(": ", 1)[1], "the later failure alone, as before"
        assert _Refusals.later_on(failed) is None
        assert firing.outcome.error is not None and firing.outcome.error.later is None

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
        later = first.replace("a put at", "a take at", 1).replace(
            "reaches=('Notes',)", "reaches=(Arcs.reach('Notes', removes_at_most=\"any\"),)",
        )
        assert failed.error == (
            f"{leading(refusal_of(firing))}; then its transition function failed: "
            f"{later.removesuffix('.')}; also, place 'Notes' holds 0 tokens, not 1"
        ), "each tells every reason it was refused for"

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


def no_wait(start: datetime.datetime, number: int) -> datetime.datetime:
    raise ValueError("no wait for you")


@petri_net(name="filing-unwaited")
def filing_unwaited() -> Net:
    return filing(True, "errs", tries=2, wait=Timings.wait_function(no_wait))


@petri_net(name="filing-twice")
def filing_twice() -> Net:
    return filing(True, "errs", tries=2)


@pytest.mark.parametrize("then", ["errs", "placement_raises"])
def test_a_try_that_failed_twice_is_told_whole_after_the_wait_that_then_failed(then: str):
    """A try fails after a refused write, and its wait between tries then fails: the
    wait's error leads, then the try as its ``TryFailed`` would have told it, both of
    its failures in order; the outcome's ``later`` is the try's first, the refusal,
    with the second as its own ``later``."""
    async def go() -> None:
        firing, [failed] = await file_once(filing(True, then, tries=2, wait=Timings.wait_function(no_wait)))
        assert firing.outcome is not None and firing.outcome.error is not None
        later = firing.outcome.error.later
        assert later is not None and later.kind == "transition_function"
        assert isinstance(later.error, EncapsulatedNetError) and later.error.place == "Notes"
        assert later.later is not None and later.later.kind == ALONE[then] and isinstance(later.later.error, Broke), (
            "what failed after the refusal in that try, its own later"
        )
        assert isinstance(failed, Failed) and failed.kind == "net_function"
        assert failed.error == (
            f"ValueError: no wait for you; its try had failed: {leading(later.error)}; then {LATER[then]}"
        )
        kept = _Refusals.later_on(failed)
        assert kept is not None and kept.tried and isinstance(kept.refusal, EncapsulatedNetError), (
            "the try's refusal kept, for the runner to name its net, as on its TryFailed"
        )
        assert kept.then is not None and kept.then.kind == ALONE[then] and kept.then.refusal is None, (
            "what failed after the refusal in that try"
        )

    asyncio.run(go())


class Wire:
    """Feeds the owner, landing every launch at once."""

    def __init__(self) -> None:
        self.owner = Owner(Registry.from_factories([filing_room, filing_unwaited, filing_twice]))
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
        assert first.endswith(", beside any it names already"), "every reason, less the full stop that ends it"
        assert then == LATER["errs"]
        [log] = (await wire.send("get_log"))[-1]["result"]["entries"]
        assert log["error"] == failed["error"]
        if method == "start":
            [stopped] = [line["params"] for line in lines if line.get("method") == "execution_stopped"]
            assert stopped["error_type"] == "EncapsulatedNetError"
            assert stopped["message"] == failed["error"].split(": ", 1)[1]

    asyncio.run(go())


@pytest.mark.parametrize("method", ["fire", "start"])
def test_the_runner_names_the_net_in_a_try_failed_as_in_the_failed(method: str):
    """Each try writes its note, refused, and then fails: the runner's ``try_failed``
    names the carried net in the refusal as its requests address it, as the firing's
    ``failed`` does, and tells the later failure after it; the two say the same."""
    async def go() -> None:
        wire = Wire()
        assert "result" in (await wire.send("load", {"net": "filing-twice"}))[-1]
        lines = await wire.send(method, {"transition": "File", "wait": True} if method == "fire" else {})
        [tried] = [line["params"] for line in lines if line.get("method") == "try_failed"]
        [failed] = [line["params"] for line in lines if line.get("method") == "failed"]
        assert (tried["try_number"], tried["kind"]) == (1, "transition_function")
        refusal, then = tried["error"].split("; then ", 1)
        assert refusal.startswith("EncapsulatedNetError: a put at place 'Notes' of net 'Unit' (nested_id "), (
            "the net named as the runner's requests address it"
        )
        assert then == LATER["errs"]
        assert failed["error"] == tried["error"], "the second try met the same refusal and failure"

    asyncio.run(go())


@pytest.mark.parametrize("method", ["fire", "start"])
def test_the_runner_tells_the_try_a_failing_wait_followed_as_its_try_failed_would_have(method: str):
    """The wait's error leads ``failed``, the log and ``execution_stopped``, and the try
    goes on after it in the words its ``try_failed`` would have had, which name the
    carried net as the runner's requests address it; no ``try_failed`` is told."""
    async def go() -> None:
        wire = Wire()
        assert "result" in (await wire.send("load", {"net": "filing-unwaited"}))[-1]
        lines = await wire.send(method, {"transition": "File", "wait": True} if method == "fire" else {})
        assert "try_failed" not in [line.get("method") for line in lines]
        [failed] = [line["params"] for line in lines if line.get("method") == "failed"]
        assert failed["kind"] == "net_function"
        wait, tried = failed["error"].split("; its try had failed: ", 1)
        assert wait == "ValueError: no wait for you"
        refusal, then = tried.split("; then ", 1)
        assert refusal.startswith("EncapsulatedNetError: a put at place 'Notes' of net 'Unit' (nested_id ")
        assert refusal.endswith(", beside any it names already"), "every reason, less the full stop that ends it"
        assert then == LATER["errs"]
        [log] = (await wire.send("get_log"))[-1]["result"]["entries"]
        assert log["error"] == failed["error"]
        if method == "start":
            [stopped] = [line["params"] for line in lines if line.get("method") == "execution_stopped"]
            assert stopped["error_type"] == "ValueError"
            assert stopped["message"] == failed["error"].split(": ", 1)[1]

    asyncio.run(go())


NINE = datetime.datetime(2026, 12, 12, 9, tzinfo=datetime.timezone.utc)
MINUTE = datetime.timedelta(minutes=1)
CANCELLED = "CancelledError: the firing was cancelled before it landed"
STOPPED = f"{CANCELLED}: its async function was stopped, and nothing runs on"


class Overrun:
    """``filing`` on a clock read from ``source``, moved by hand, ``File`` writing its
    note, refused, and going on past ``limit``: its real-time limit, 0.03 s on a
    real-time clock, or its net-time deadline, five minutes on a simulated clock. After
    the write its function, on a thread, says so and waits for ``open`` while the test
    moves the time on; inline, it moves the time on itself; async, it waits until the
    library stops it if ``stops`` says how, letting the stop go on (``"stops"``) or
    raising (``"raises"``), else moves the time on itself."""

    def __init__(self, runs: str, limit: str = "timed_out", then: str = "files", tries: int = 1,
                 stops: Optional[str] = None) -> None:
        self.runs, self.stops = runs, stops
        self.source = ManualTime(NINE)
        self.past = datetime.timedelta(seconds=1) if limit == "timed_out" else 6 * MINUTE
        self.entered, self.open = threading.Event(), threading.Event()
        self.threads: list[threading.Thread] = []
        limits: dict[str, Any] = {"real_time_limit": 0.03} if limit == "timed_out" else {
            "real_time_limit": 600, "net_time_deadline": Timings.after(5 * MINUTE),
        }
        clock = Clock.real(self.source) if limit == "timed_out" else Clock.simulated(NINE, rate=1, source=self.source)
        self.net = filing(
            True, then, tries=tries, runs=runs, meanwhile=self.after_async if runs == "async" else self.after,
            clock=clock, **limits,
        )

    def after(self) -> None:
        if self.runs == "thread":
            self.threads.append(threading.current_thread())
            self.entered.set()
            assert self.open.wait(5), "the test never let it go on"
        else:
            self.source.move_on(self.past)

    async def after_async(self) -> None:
        if self.stops is None:
            self.after()
            return
        self.entered.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            if self.stops == "raises":
                raise Broke("the pen broke as it was stopped") from None
            raise

    async def begun(self) -> Firing:
        """``File`` fired, its function past its refused write and waiting."""
        firing = await NetOperations.fire(self.net, "File")
        assert firing is not None
        assert await asyncio.to_thread(self.entered.wait, 5), "the function never began"
        return firing

    async def let_go(self) -> None:
        """The function on a thread let go on and ended, and what it did told."""
        self.open.set()
        [thread] = self.threads
        await asyncio.to_thread(thread.join, 5)
        assert not thread.is_alive()
        await NetOperations.catch_up(self.net)

    async def ended_late(self) -> Firing:
        """``File`` fired and, once its function has ended past its limit, no call on
        the net having looked meanwhile, landed."""
        if self.runs == "thread":
            firing = await self.begun()
            self.source.move_on(self.past)
            await self.let_go()
            return firing
        firing = await NetOperations.fire(self.net, "File")
        assert firing is not None
        if self.runs == "async":
            await NetOperations.until_returned(self.net)
        await NetOperations.catch_up(self.net)
        return firing

    def told(self) -> list[Any]:
        return [event for event in self.net.drain_events() if isinstance(event, (TryFailed, Failed))]


def refusal_after(firing: Firing, first: str, function: str = "transition") -> str:
    """What a firing ended by ``first``, the clock or a cancel, tells: ``first``, then
    the refused write, of its ``function``'s kind, kept after the outcome's cause."""
    assert firing.outcome is not None and firing.outcome.error is not None
    later = firing.outcome.error.later
    assert later is not None and later.kind == f"{function}_function"
    assert isinstance(later.error, (EncapsulatedNetError, ReadOnlyError)), later.error
    return f"{first}; then its {function} function failed: {words(later.error)}"


def cause_of(firing: Firing) -> BaseException:
    assert firing.outcome is not None and firing.outcome.error is not None
    cause = firing.outcome.error.__cause__
    assert cause is not None
    return cause


@pytest.mark.parametrize("runs", ["thread", "inline", "async"])
@pytest.mark.parametrize("limit", ["timed_out", "deadline_passed"])
@pytest.mark.parametrize("then", ["files", "errs"])
def test_a_refused_write_is_told_after_the_limit_its_function_then_ran_past(runs: str, limit: str, then: str):
    """Ended past its limit, the firing is told by the limit, then the refused write; a
    failure of the function's own after both is told by neither, and is the limit
    error's cause."""
    overrun = Overrun(runs, limit, then)
    firing = asyncio.run(overrun.ended_late())
    assert firing.outcome is not None and firing.outcome.kind == limit
    stop = cause_of(firing)
    assert str(stop).endswith(": it failed late" if then == "errs" else ": it ended late, and its result is refused")
    [failed] = overrun.told()
    assert (failed.kind, failed.abandoned) == (limit, False)
    assert failed.error == refusal_after(firing, words(stop))
    if then == "errs":
        assert isinstance(stop.__cause__, Broke) and "Broke" not in failed.error, "its own error the cause, not told"
    else:
        assert stop.__cause__ is None


def test_a_try_past_its_limit_after_a_refused_write_tells_both():
    overrun = Overrun("inline", tries=2)
    firing = asyncio.run(overrun.ended_late())
    both = refusal_after(firing, words(cause_of(firing)))
    assert [(type(event).__name__, event.kind, event.error) for event in overrun.told()] == [
        ("TryFailed", "timed_out", both), ("Failed", "timed_out", both),
    ]
    assert firing.try_number == 2


@pytest.mark.parametrize("ends", ["deadline_passed", "cancelled"])
def test_a_refused_write_after_a_deadline_or_a_cancel_ends_the_firing_whatever_tries_remain(ends: str):
    """A passed deadline and a cancel each end the firing alone, whatever tries remain,
    and so they do with a refused write told after them."""
    overrun = Overrun("thread", "deadline_passed" if ends == "deadline_passed" else "timed_out", tries=2)

    async def go() -> Firing:
        if ends == "deadline_passed":
            return await overrun.ended_late()
        firing = await overrun.begun()
        await NetOperations.cancel_in_flight(overrun.net)
        await overrun.let_go()
        return firing

    firing = asyncio.run(go())
    [failed] = overrun.told()
    assert isinstance(failed, Failed) and failed.kind == ends and firing.try_number == 1
    assert failed.error.split("; then ", 1)[1].startswith("its transition function failed: EncapsulatedNetError")


@pytest.mark.parametrize("limit", ["timed_out", "deadline_passed"])
def test_a_refused_write_is_told_after_the_limit_a_call_finds_its_function_still_running_past(limit: str):
    overrun = Overrun("thread", limit)

    async def go() -> None:
        firing = await overrun.begun()
        overrun.source.move_on(overrun.past)
        await NetOperations.wait(overrun.net, [firing])
        stop = cause_of(firing)
        assert str(stop).endswith(
            ": its function, abandoned, has not returned, and no net launches beside it until it returns"
        )
        [failed] = overrun.told()
        assert (failed.kind, failed.abandoned) == (limit, True)
        assert failed.error == refusal_after(firing, words(stop))
        await overrun.let_go()

    asyncio.run(go())


@pytest.mark.parametrize("stops", ["stops", "raises"])
@pytest.mark.parametrize("how", ["timed_out", "cancel_in_flight", "run"])
def test_a_refused_write_is_told_after_the_limit_or_the_cancel_that_stopped_its_async_function(
    caplog: pytest.LogCaptureFixture, how: str, stops: str,
):
    """What the function raised as it stopped, after its refused write, is not told on
    the firing: it is logged, and a limit error's cause."""
    overrun = Overrun("async", stops=stops)

    async def go() -> Optional[Firing]:
        if how == "run":
            run = asyncio.ensure_future(Runner.run(RunContext(net=overrun.net, mode=ExecutionMode.CONCURRENT)))
            assert await asyncio.to_thread(overrun.entered.wait, 5), "the function never began"
            run.cancel()
            with pytest.raises(asyncio.CancelledError):
                await run
            return None  # the run's own firing: no handle
        firing = await overrun.begun()
        if how == "timed_out":
            overrun.source.move_on(overrun.past)
            await NetOperations.wait(overrun.net, [firing])
        else:
            await NetOperations.cancel_in_flight(overrun.net)
        return firing

    with caplog.at_level(logging.WARNING):
        firing = asyncio.run(go())
    [failed] = overrun.told()
    kind = "timed_out" if how == "timed_out" else "cancelled"
    assert (failed.kind, failed.abandoned) == (kind, False)
    first, then = failed.error.split("; then ", 1)
    assert then.startswith("its transition function failed: EncapsulatedNetError: a put at place 'Notes'"), then
    assert "Broke" not in failed.error
    logged = [record for record in caplog.records if record.name == "petritype.core.firings"]
    assert len(logged) == (stops == "raises"), "what it raised as it stopped is logged"
    if firing is None:
        kept = _Refusals.later_on(failed)
        assert first == STOPPED and kept is not None and (kept.first, kept.kind) == (STOPPED, "transition_function")
    else:
        stop = cause_of(firing)
        assert failed.error == refusal_after(firing, words(stop) if kind == "timed_out" else STOPPED)
        assert isinstance(stop.__cause__, Broke) == (stops == "raises"), "the limit's or the cancel's cause"
        if stops == "stops":
            assert stop.__cause__ is None


def test_a_refused_write_is_told_after_the_cancel_of_a_function_on_a_thread():
    overrun = Overrun("thread")

    async def go() -> None:
        firing = await overrun.begun()
        [cancelled] = await NetOperations.cancel_in_flight(overrun.net)
        assert cancelled is firing
        [failed] = overrun.told()
        assert (failed.kind, failed.abandoned) == ("cancelled", True)
        assert failed.error == refusal_after(firing, CANCELLED)
        assert cause_of(firing).__cause__ is None, "its function had not ended"
        await overrun.let_go()

    asyncio.run(go())


def test_a_refused_write_is_told_after_the_cancel_and_the_error_its_function_ended_with_first_is_its_cause(
    monkeypatch: pytest.MonkeyPatch,
):
    """The function on a thread goes on from its refused write, raises and ends just
    before a cancel of what is in flight reaches its firing, once what had returned has
    landed. It is not abandoned: the cancel is told, then the refused write, the earlier
    of its two failures, and its own error, told on neither, is the cancel error's
    cause, as it would be a limit error's, so that a program can reach it."""
    overrun = Overrun("thread", then="errs")
    cancel = Flights.cancel

    async def once_its_function_ended(flights: Any, handed: list[Firing]) -> None:
        overrun.open.set()
        [thread] = overrun.threads
        thread.join(5)
        assert not thread.is_alive(), "the function ended"
        await cancel(flights, handed)

    async def go() -> None:
        firing = await overrun.begun()
        monkeypatch.setattr(Flights, "cancel", staticmethod(once_its_function_ended))
        [cancelled] = await NetOperations.cancel_in_flight(overrun.net)
        assert cancelled is firing
        await NetOperations.catch_up(overrun.net)
        told = overrun.net.drain_events()
        [failed] = [event for event in told if isinstance(event, Failed)]
        assert (failed.kind, failed.abandoned) == ("cancelled", False)
        assert failed.error == refusal_after(firing, CANCELLED) and "Broke" not in failed.error
        assert not any(isinstance(event, FunctionReturned) for event in told), "nothing ran on"
        stop = cause_of(firing)
        assert isinstance(stop, asyncio.CancelledError) and isinstance(stop.__cause__, Broke)
        assert str(stop.__cause__) == "the pen broke"

    asyncio.run(go())


def test_a_refused_write_is_told_after_the_cancel_and_the_error_that_then_ends_its_function_on_its_return(
    monkeypatch: pytest.MonkeyPatch,
):
    """The function on a thread goes on from its refused write, and as a cancel of what
    is in flight goes on, past its look at the firing, raises and ends: it was abandoned
    as it ran. The cancel is told, then the refused write, and the function's own error
    on its return; neither is lost."""
    overrun = Overrun("thread", then="errs")
    release = EncapsulatedNets.release
    gated: list[bool] = []

    def as_the_cancel_goes_on(firing_ids: Any) -> Optional[Exception]:
        if not gated:
            gated.append(True)
            overrun.open.set()
            [thread] = overrun.threads
            thread.join(5)
            assert not thread.is_alive(), "the function ended"
        return release(firing_ids)

    async def go() -> None:
        firing = await overrun.begun()
        monkeypatch.setattr(EncapsulatedNets, "release", staticmethod(as_the_cancel_goes_on))
        [cancelled] = await NetOperations.cancel_in_flight(overrun.net)
        assert cancelled is firing and gated
        await NetOperations.catch_up(overrun.net)
        told = overrun.net.drain_events()
        [failed] = [event for event in told if isinstance(event, Failed)]
        assert (failed.kind, failed.abandoned) == ("cancelled", True)
        assert failed.error == refusal_after(firing, CANCELLED)
        [returned] = [event for event in told if isinstance(event, FunctionReturned)]
        assert returned.error == "Broke: the pen broke"
        assert cause_of(firing).__cause__ is None, "it ended once abandoned: its error is its return's"

    asyncio.run(go())


def test_a_refused_write_is_told_after_the_cancel_of_a_firing_let_go_of_once_its_function_returned():
    """A run that ends lets go of a firing whose function returned after its refused
    write, landing nothing (``Flights.drop``): cancelled, then the refusal."""
    async def go() -> None:
        net = filing(True, "files")
        firing = await NetOperations.fire(net, "File")
        assert firing is not None
        await NetOperations.until_returned(net)
        flight = firing._flight
        assert flight is not None and flight.done is not None and flight.done[0], "it returned"
        Flights.drop(flight)
        [failed] = [event for event in net.drain_events() if isinstance(event, Failed)]
        assert failed.kind == "cancelled" and failed.error == refusal_after(firing, CANCELLED)
        assert cause_of(firing).__cause__ is None, "its function returned"

    asyncio.run(go())


@pytest.mark.parametrize("then", ["files", "errs"])
def test_a_refused_write_is_told_after_the_limit_of_a_firing_let_go_of_once_its_function_ended_past_it(then: str):
    """A run that ends lets go of a firing whose function went on from a refused write
    and ended past its limit, landing nothing (``Flights.drop``): the limit, then the
    refused write, as a landing tells it; a failure of the function's own is the limit
    error's cause."""
    overrun = Overrun("thread", then=then)

    async def go() -> Firing:
        firing = await overrun.begun()
        overrun.source.move_on(overrun.past)
        overrun.open.set()
        [thread] = overrun.threads
        await asyncio.to_thread(thread.join, 5)
        assert not thread.is_alive()
        flight = firing._flight
        assert flight is not None and flight.done is not None, "it ended, and nothing landed it"
        Flights.drop(flight)
        return firing

    firing = asyncio.run(go())
    [failed] = overrun.told()
    stop = cause_of(firing)
    assert (failed.kind, failed.abandoned) == ("timed_out", False)
    assert failed.error == refusal_after(firing, words(stop))
    assert isinstance(stop.__cause__, Broke) == (then == "errs")


def test_a_placement_function_s_refused_write_is_told_after_the_limit_in_its_words():
    """A placement function that goes on from a refused write of its own, its firing
    past its limit: the limit, then its placement function failed, the refusal."""
    source = ManualTime(NINE)
    shelf = NetOperations.build([Place("Shelf", str)], exposed=True)

    def load(pot: str) -> str:
        source.move_on(datetime.timedelta(seconds=1))
        return pot

    def place(pot: str) -> Placement:
        try:
            NestedNets.put(shelf, "Shelf", ["Shard"])
        except ReadOnlyError:
            pass
        return Placement([("pot", pot)])

    net = NetOperations.build([
        Place("Rack", str, ["Teapot"]), Place("Kiln", str),
        Transition("Load", load, inputs=[Arcs.take("pot", "Rack")], outputs=[Arcs.output("pot", "Kiln")],
                   placement_function=place, inline=True, real_time_limit=0.03),
    ], record_events=True, clock=Clock.real(source))
    firing = asyncio.run(NetOperations.fire(net, "Load"))
    assert firing is not None and firing.outcome is not None and firing.outcome.kind == "timed_out"
    [failed] = [event for event in net.drain_events() if isinstance(event, Failed)]
    assert failed.kind == "timed_out"
    assert failed.error == refusal_after(firing, words(cause_of(firing)), "placement")
    assert "the placement function of transition 'Load'" in failed.error.split("; then ", 1)[1]
    assert net.place("Rack").tokens == ["Teapot"] and shelf.place("Shelf").tokens == []


@pytest.mark.parametrize("how", ["task_cancelled", "system_exit"])
@pytest.mark.parametrize("ends", ["lands", "let_go"])
def test_a_refused_write_is_told_after_a_cancel_from_outside_the_library(how: str, ends: str):
    """A function whose task the program cancels, or that raises what no firing catches,
    after its refused write, fails its firing as cancelled as it lands, or as a run lets go
    of it unlanded: then the refused write."""
    tasks: list[asyncio.Task] = []
    entered = threading.Event()

    async def waits() -> None:
        task = asyncio.current_task()
        assert task is not None
        tasks.append(task)
        entered.set()
        await asyncio.Event().wait()

    def exits() -> None:
        raise SystemExit("the clerk went home")

    cancelled = how == "task_cancelled"
    net = filing(True, "files", runs="async" if cancelled else "thread", meanwhile=waits if cancelled else exits)

    async def go() -> Firing:
        firing = await NetOperations.fire(net, "File")
        assert firing is not None
        if cancelled:
            assert await asyncio.to_thread(entered.wait, 5), "the function never began"
            [task] = tasks
            task.cancel()
        if ends == "lands":
            await NetOperations.wait(net, [firing])
        else:
            await NetOperations.until_returned(net)
            flight = firing._flight
            assert flight is not None and flight.done is not None, "it ended, and nothing landed it"
            Flights.drop(flight)
        return firing

    firing = asyncio.run(go())
    [failed] = [event for event in net.drain_events() if isinstance(event, Failed)]
    first = "CancelledError: the transition function's task was cancelled" if cancelled else "SystemExit: the clerk went home"
    assert failed.kind == "cancelled" and failed.error == refusal_after(firing, first)
    assert words(cause_of(firing)) == first, "and the outcome's cause"
