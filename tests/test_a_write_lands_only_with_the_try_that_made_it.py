"""What a transition function writes into a net its firing took, and the note it hands
back, belong to the try that made them: they land with that try, or go with it as it
fails, and never with a later try (``rules/firing.md`` 25). A write is kept on its
firing under the lock its end takes, so the end settles it whichever of the function's
thread and the call that ends the try comes first: kept while the try is live, it is
cleared with the try; asked once the try has ended, it is refused at once as an
abandoned function's change is. A note set once the try has ended is dropped.

The function runs on a thread, held where the test says by events; time passes only when
the test moves a source by hand."""

import asyncio
import datetime
import threading
from typing import Any, Callable, Optional

import pytest

from petritype import (
    AbandonedFunctions, Arcs, Clock, Firing, FiringInfo, Landed, ManualTime, NestedNets, Net, NetOperations, PassOn,
    Place, ReadOnlyError, Timings, Transition,
)
from petritype.core.net_components import EncapsulatedNets
from petritype.core.outside_writes import OutsideWrites
from tests.test_a_write_past_its_firing_s_limit_is_refused_at_once import LIMIT, NINE, PAST, garage, refusal_words


class Retried:
    """``Garages -(Park)-> Garages``: ``Park``, on a thread, takes the garage, reaching
    its port ``Bay`` to put cars and remove any, and passes it back; two tries, no wait
    between them, and a real-time limit of 5 s on a real clock read from ``source``.
    Each call runs ``does`` with the garage and its firing, and notes its thread."""

    def __init__(self, does: Callable[[int, Net, FiringInfo], None]) -> None:
        self.does = does
        self.source = ManualTime(NINE)
        self.threads: list[threading.Thread] = []
        self.garage = garage()
        self.net = NetOperations.build([
            Place("Garages", Net, [self.garage], nested=True),
            Transition(
                "Park", self.park,
                inputs=[Arcs.take("garage", "Garages", reaches=[Arcs.reach("Bay", at_most="any", removes_at_most="any")])],
                outputs=[Arcs.output("back", "Garages", passes_on="garage")], real_time_limit=LIMIT, tries=2,
                wait_between_tries=Timings.after(datetime.timedelta(0)),
            ),
        ], clock=Clock.real(self.source), record_events=True)

    def park(self, garage: Net, firing: FiringInfo) -> PassOn[Net]:
        self.threads.append(threading.current_thread())
        self.does(len(self.threads), garage, firing)
        return PassOn(garage)

    async def first_try_ended(self, firing: Firing) -> None:
        """The first try runs out of its limit and a call ends it, its function still
        running, abandoned: the firing waits between tries for that function's return."""
        self.source.move_on(PAST["timed_out"])
        assert await NetOperations.catch_up(self.net) == []
        assert firing.between_tries and firing.try_number == 1
        assert [record.firing for record in AbandonedFunctions.of(self.net)] == [firing.id]

    async def second_try_landed(self, firing: Firing) -> None:
        """The first try's function has returned; a call tells it, launches the second
        try and lands it."""
        await asyncio.to_thread(self.threads[0].join, 5)
        assert not self.threads[0].is_alive()
        flight = firing._flight
        assert flight is not None and flight.firing_ids.writes == [], "nothing kept for a later try"
        [outcome] = await NetOperations.wait(self.net, [firing])
        assert outcome is not None and outcome.landed and firing.try_number == 2, outcome

    def bay(self) -> list:
        [back] = self.net.place("Garages").tokens
        return list(back.place("Bay").tokens)


WRITES: dict[str, Callable[[Net], Any]] = {
    "a put at place 'Bay'": lambda garage: NestedNets.put(garage, "Bay", ["stale car"]),
    "a take at place 'Bay'": lambda garage: NestedNets.take(garage, "Bay"),
    "a removal at place 'Bay'": lambda garage: NestedNets.remove(garage, "Bay", garage.place("Bay")._token_ids[0]),
}


@pytest.mark.parametrize("act", list(WRITES))
def test_a_write_whose_try_ends_between_its_checks_and_its_record_is_refused_and_lands_with_no_later_try(
    act: str, monkeypatch: pytest.MonkeyPatch,
):
    """The first try's write passes its checks and is held before it is recorded; its
    try then ends past its limit and fails, a second to follow. Let go on, the write is
    refused, saying the firing ran out of time, and kept nowhere: the second try, which
    writes nothing, lands, and the bay holds what it held."""
    checked, go_on = threading.Event(), threading.Event()
    answers: list[Optional[BaseException]] = []
    looked = OutsideWrites.ensure

    def held(*args: Any, **kwargs: Any) -> Any:
        keys = looked(*args, **kwargs)
        if not checked.is_set():
            checked.set()
            assert go_on.wait(5), "the test never let the write go on"
        return keys

    monkeypatch.setattr(OutsideWrites, "ensure", held)

    def does(call: int, garage: Net, _firing: FiringInfo) -> None:
        if call == 1:
            try:
                WRITES[act](garage)
            except ReadOnlyError as refusal:
                answers.append(refusal)
            else:
                answers.append(None)

    retried = Retried(does)

    async def go() -> Firing:
        firing = await NetOperations.fire(retried.net, "Park")
        assert firing is not None
        assert await asyncio.to_thread(checked.wait, 5), "the write never reached its record"
        await retried.first_try_ended(firing)
        go_on.set()
        await retried.second_try_landed(firing)
        return firing

    firing = asyncio.run(go())
    [refusal] = answers
    assert isinstance(refusal, ReadOnlyError), "refused at once, as it was recorded"
    assert str(refusal) == refusal_words(firing.id, "ran out of time", act)
    assert retried.bay() == ["Old car"], "the first try's write lands with no later try"
    assert retried.garage.drain_events() == [], "the garage told nothing"


def test_a_note_set_once_its_try_has_ended_is_not_told_by_a_later_try():
    """The first try's function is held until its try has ended past its limit, then
    hands back a note and returns. The second try, which hands back none, lands with
    none."""
    began, let_go = threading.Event(), threading.Event()

    def does(call: int, _garage: Net, firing: FiringInfo) -> None:
        if call == 1:
            began.set()
            assert let_go.wait(5), "the test never let it go on"
            firing.note("the first try's note")

    retried = Retried(does)

    async def go() -> Firing:
        firing = await NetOperations.fire(retried.net, "Park")
        assert firing is not None
        assert await asyncio.to_thread(began.wait, 5), "the function never began"
        await retried.first_try_ended(firing)
        let_go.set()
        await retried.second_try_landed(firing)
        return firing

    firing = asyncio.run(go())
    assert firing.outcome is not None and firing.outcome.note is None
    [landed] = [event for event in retried.net.drain_events() if isinstance(event, Landed)]
    assert landed.note is None


def test_a_write_held_as_a_call_finds_its_limit_passed_is_refused_at_once(monkeypatch: pytest.MonkeyPatch):
    """The first try's write passes its checks and is held before it is recorded; its
    limit passes, and a call finds it so without ending the try (``until_returned``).
    Let go on, the write is refused at once, as a write made past the limit is; the try
    then fails by its limit, and the second lands, the bay as it was."""
    checked, go_on = threading.Event(), threading.Event()
    answers: list[Optional[BaseException]] = []
    looked = OutsideWrites.ensure

    def held(*args: Any, **kwargs: Any) -> Any:
        keys = looked(*args, **kwargs)
        if not checked.is_set():
            checked.set()
            assert go_on.wait(5), "the test never let the write go on"
        return keys

    monkeypatch.setattr(OutsideWrites, "ensure", held)

    def does(call: int, garage: Net, _firing: FiringInfo) -> None:
        if call == 1:
            try:
                NestedNets.put(garage, "Bay", ["late car"])
            except ReadOnlyError as refusal:
                answers.append(refusal)
            else:
                answers.append(None)

    retried = Retried(does)

    async def go() -> Firing:
        firing = await NetOperations.fire(retried.net, "Park")
        assert firing is not None
        assert await asyncio.to_thread(checked.wait, 5), "the write never reached its record"
        retried.source.move_on(PAST["timed_out"])
        await NetOperations.until_returned(retried.net)
        assert firing.outcome is None and not firing.between_tries, "found past its limit, and not ended"
        go_on.set()
        await asyncio.to_thread(retried.threads[0].join, 5)
        [outcome] = await NetOperations.wait(retried.net, [firing])
        assert outcome is not None and outcome.landed and firing.try_number == 2, outcome
        return firing

    firing = asyncio.run(go())
    [refusal] = answers
    assert isinstance(refusal, ReadOnlyError), "refused at once, as it was recorded"
    assert str(refusal) == refusal_words(firing.id, "ran out of time")
    assert retried.bay() == ["Old car"]


@pytest.mark.parametrize("act", list(WRITES))
def test_a_write_whose_firing_ends_as_it_is_judged_is_refused_as_an_abandoned_function_s(
    act: str, monkeypatch: pytest.MonkeyPatch,
):
    """The first try's write is held once it is known who makes it; its try then ends past
    its limit. Let go on, it finds no firing to land with, and says why."""
    judged, go_on = threading.Event(), threading.Event()
    answers: list[Optional[BaseException]] = []
    may_write = EncapsulatedNets.ensure_may_write

    def held(*args: Any) -> None:
        may_write(*args)
        judged.set()
        assert go_on.wait(5), "the test never let the write go on"

    monkeypatch.setattr(EncapsulatedNets, "ensure_may_write", held)

    def does(call: int, garage: Net, _firing: FiringInfo) -> None:
        if call == 1:
            try:
                WRITES[act](garage)
            except Exception as refusal:
                answers.append(refusal)

    retried = Retried(does)

    async def go() -> Firing:
        firing = await NetOperations.fire(retried.net, "Park")
        assert firing is not None
        assert await asyncio.to_thread(judged.wait, 5), "the write was never judged"
        await retried.first_try_ended(firing)
        go_on.set()
        await retried.second_try_landed(firing)
        return firing

    firing = asyncio.run(go())
    [refusal] = answers
    assert isinstance(refusal, ReadOnlyError) and str(refusal) == refusal_words(firing.id, "ran out of time", act)
    assert retried.bay() == ["Old car"]
