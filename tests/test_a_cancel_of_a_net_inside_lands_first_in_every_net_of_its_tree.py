"""``NetOperations.cancel_in_flight`` of a net inside others first lands what has returned
and fails what is out of time in every net of its tree, from the outermost down
(rules/firing.md 2), then cancels what is under way in its net and the nets inside it
alone (rules/firing.md 23). No test waits by time: the clocks stand still, and a function
on a thread waits at a gate."""

import asyncio
import threading
from typing import Any

import pytest

from petritype import (
    Arcs, Clock, Failed, Firing, HeldByFiringError, Landed, ManualTime, Net, NetOperations, Place, SubnetPlace, Timings,
    Transition,
)
from petritype.core.firings import Flights
from tests.test_what_is_due_in_a_net_a_firing_holds_waits_for_it_to_let_go import MINUTE, NINE, Yard


def ends(firings: list[Firing]) -> list[tuple[str, Any]]:
    """Each firing's transition and how it failed, ``None`` where it landed, ``"under
    way"`` where it has not ended."""
    return [(each.transition, "under way" if each.outcome is None else each.outcome.kind) for each in firings]


class Nest:
    """Four nets: ``Out``, which holds ``Mid`` and, after it, ``Beside``; and ``In``, inside
    ``Mid``. In each, of its name: ``Ret``, on a thread, whose function returns once
    ``gate`` opens; ``Late``, between tries, its deadline a minute on; ``Slow``, on a thread,
    out of real time then; and ``Hold``, reserved."""

    NAMES = ("Out", "Mid", "In", "Beside")

    def __init__(self) -> None:
        self.gate, self.end, self.source = threading.Event(), threading.Event(), ManualTime(NINE)
        self.nets: dict[str, Net] = {}
        for name, inside in (("In", []), ("Mid", ["In"]), ("Beside", []), ("Out", ["Mid", "Beside"])):
            self.nets[name] = NetOperations.build([
                *self.nodes(name), *(SubnetPlace(f"{each} place", self.nets[each]) for each in inside),
            ], exposed=True, clock=Clock.simulated(NINE, source=self.source), record_events=True)
        self.firings: dict[str, list[Firing]] = {name: [] for name in self.NAMES}

    def nodes(self, name: str) -> list[Any]:
        def declined(x: int) -> None:
            raise ValueError("declined")

        def until(gate: threading.Event) -> Any:
            def wait(x: int) -> None:
                assert gate.wait(5), "the test never opened the gate"
            return wait

        def takes(kind: str) -> list[Any]:
            return [Arcs.take("x", f"{kind} {name} in")]

        return [
            *(Place(f"{kind} {name} in", int, [1]) for kind in ("Ret", "Late", "Slow", "Hold")),
            Transition(f"Ret {name}", until(self.gate), inputs=takes("Ret")),
            Transition(f"Late {name}", declined, inputs=takes("Late"), inline=True, tries=2,
                       wait_between_tries=Timings.after(2 * MINUTE), net_time_deadline=Timings.after(MINUTE)),
            Transition(f"Slow {name}", until(self.end), inputs=takes("Slow"), real_time_limit=60),
            Transition(f"Hold {name}", lambda x: None, inputs=takes("Hold"), waits_for_launch=True, inline=True),
        ]

    async def under_way(self) -> None:
        """All launched in each net, ``Ret`` returned everywhere, and a minute gone by."""
        for name in self.NAMES:
            for kind in ("Ret", "Late", "Slow", "Hold"):
                firing = await NetOperations.fire(self.nets[name], f"{kind} {name}")
                assert firing is not None
                self.firings[name].append(firing)
        self.gate.set()
        for name in self.NAMES:
            await Flights.until_any_returns([self.firings[name][0]._flight])
        NetOperations.advance(self.nets["Out"], by=MINUTE)
        self.source.move_on(MINUTE)
        self.nets["Out"].drain_events()

    def told(self) -> list[str]:
        """The transition of each firing told ended, in the outermost net's log."""
        events = [getattr(event, "event", event) for event in self.nets["Out"].drain_events()]
        return [event.transition for event in events if isinstance(event, (Landed, Failed))]


ENDED = {"Ret": None, "Late": "deadline_passed", "Slow": "timed_out"}


@pytest.mark.parametrize("of, inside", [
    ("Out", ["Out", "Mid", "In", "Beside"]), ("Mid", ["Mid", "In"]), ("In", ["In"]), ("Beside", ["Beside"]),
])
def test_a_cancel_lands_and_fails_first_in_every_net_and_cancels_in_its_own(of: str, inside: list[str]):
    async def go() -> None:
        nest = Nest()
        try:
            await nest.under_way()
            handed = ends(await NetOperations.cancel_in_flight(nest.nets[of]))
        finally:
            nest.end.set()
        for name in nest.NAMES:
            assert ends(nest.firings[name]) == [
                *((f"{kind} {name}", how) for kind, how in ENDED.items()),
                (f"Hold {name}", "cancelled" if name in inside else "under way"),
            ]
            [*_, hold] = nest.firings[name]
            assert name in inside or hold._flight.cancel is None, "no cancel of it was asked"
        assert handed == [
            *((f"{kind} {name}", how) for name in inside for kind, how in ENDED.items()),
            *((f"Hold {name}", "cancelled") for name in inside),
        ]
        told = nest.told()
        first = [
            [each for each in told if each.endswith(f" {name}") and not each.startswith("Hold")] for name in nest.NAMES
        ]
        assert [sorted(each) for each in first] == [sorted(f"{kind} {name}" for kind in ENDED) for name in nest.NAMES]
        assert told[:12] == [each for net in first for each in net], "a net before the nets inside it"
        assert told[12:] == [f"Hold {name}" for name in inside]

    asyncio.run(go())


@pytest.mark.parametrize("under_way", [True, False], ids=["a firing beside", "nothing"])
def test_a_cancel_of_a_net_with_nothing_under_way_lands_in_the_others(under_way: bool):
    async def go() -> None:
        till = NetOperations.build([Place("Orders", int, [7])], exposed=True)
        net = NetOperations.build([
            SubnetPlace("Till", till), Place("Jobs", int, [1]),
            Transition("Mix", lambda x: None, inputs=[Arcs.take("x", "Jobs")]),
        ], exposed=True)
        firing = None
        if under_way:
            firing = await NetOperations.fire(net, "Mix")
            await NetOperations.until_returned(net)
        assert await NetOperations.cancel_in_flight(till) == []
        assert firing is None or firing.outcome is not None and firing.outcome.landed

    asyncio.run(go())


@pytest.mark.parametrize("holds", ["reads its token", "takes its token"])
def test_a_cancel_of_a_net_a_firing_holds_is_refused(holds: str):
    """As a cancel of one firing there is (rules/nets-inside-nets.md 20)."""
    async def go() -> None:
        yard = Yard(holds, "a timed transition")
        await yard.held("reserved")
        with pytest.raises(HeldByFiringError):
            await NetOperations.cancel_in_flight(yard.till)
        yard.gate.set()

    asyncio.run(go())
