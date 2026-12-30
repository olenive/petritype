"""The scrapyard, for the tests of the key ``quiescent`` (``rules/nets-inside-nets.md`` 24).

The place ``Cars`` holds cars, each a net. ``Crush`` takes one car, with the filter
"``quiescent`` equals true". A car has ``Oil`` and ``Drain oil``, which takes it. The clock
is simulated and stands still."""

import datetime
import threading
from typing import Any, Callable, Optional, Union

from petritype import (
    AbandonedFunctions, Arcs, Clock, ExternalState, Filter, Filters, Guards, Net, NetOperations, Place, Query, Results, Timings, Transition,
)
from petritype.core.firings import Firing

NINE = datetime.datetime(2026, 12, 30, 9, 0, tzinfo=datetime.timezone.utc)
MINUTE = datetime.timedelta(minutes=1)
QUIESCENT = Filters.equal("quiescent", True)


class Gate:
    """A transition function on a thread that waits until the test opens the gate."""

    def __init__(self) -> None:
        self.gate = threading.Event()

    def __call__(self, oil: int) -> int:
        assert self.gate.wait(10), "the test never opened the gate"
        return oil

    def __deepcopy__(self, _memo: dict) -> "Gate":
        return self

    def open(self) -> None:
        self.gate.set()


class Counted:
    """A guard that counts its calls and answers what ``says`` holds, or raises it."""

    def __init__(self, says: Union[bool, Exception] = True) -> None:
        self.says, self.calls = says, 0

    def __call__(self, oil: int) -> bool:
        self.calls += 1
        if isinstance(self.says, Exception):
            raise self.says
        return self.says

    def __deepcopy__(self, _memo: dict) -> "Counted":
        return self

    def asked(self) -> int:
        """How often it was asked since the last look."""
        calls, self.calls = self.calls, 0
        return calls


def external(guard: Any, **declared: Any) -> dict[str, Any]:
    """What a transition declares whose guard ``guard`` reads external state."""
    return {"guard": Guards.function(guard, name="willing"), "reads_external_state": ExternalState(what="the valve", **declared)}


def drain(oil: int) -> int:
    return oil


class Yard:
    """Functions that build cars and yards, and read the key."""

    @staticmethod
    def car(oil: int = 1, drains: Callable[[int], Any] = drain, *more: Any, params: Optional[dict] = None, **declared: Any) -> Net:
        """A car with ``oil`` tokens, whose ``Drain oil`` runs ``drains``, inline for a plain
        function; ``more`` are places and transitions declared after it."""
        declared.setdefault("inline", not isinstance(drains, Gate))
        return NetOperations.build([
            Place("Oil", int, [1] * oil), Place("Drained", int),
            Transition("Drain oil", drains, inputs=[Arcs.take("oil", "Oil")], outputs=[Arcs.output("drained", "Drained")], **declared),
            *more,
        ], params=params or {}, exposed=True)

    @staticmethod
    def yard(
        *cars: Any, filter: Optional[Filter] = QUIESCENT, stepping: Any = "take_turns", more: tuple = (), type: Any = Net,
        clock: Optional[Clock] = None, crush: Any = None, params: Optional[dict] = None, keys: Any = None, **declared: Any,
    ) -> Net:
        """A yard whose place ``Cars`` holds ``cars``."""
        def crushes(car: Any) -> Results:
            return Results(scrap=1)

        return NetOperations.build([
            Place("Cars", type, list(cars), nested=True, stepping=stepping, keys=keys), Place("Scrap", int),
            Transition("Crush", crush or crushes, inline=True, inputs=[Arcs.take("car", "Cars", filter=filter)],
                       outputs=[Arcs.output("scrap", "Scrap")], **declared),
            *more,
        ], params=params or {}, exposed=True, clock=clock or Clock.simulated(NINE))

    @staticmethod
    def trailer_in(car: Net, *trailers: Net, stepping: Any = "take_turns") -> Net:
        """A net that does nothing itself, with ``car`` and ``trailers`` in its place ``Hitch``."""
        return NetOperations.build([Place("Hitch", Net, [car, *trailers], nested=True, stepping=stepping)], exposed=True)

    @staticmethod
    def quiescent(net: Net, place: str = "Cars") -> list[bool]:
        """The key of each token of ``place``, by a query, oldest first."""
        found = [match.token_id for match in Query.matches(net, QUIESCENT, places=[place])]
        others = [match.token_id for match in Query.matches(net, Filters.equal("quiescent", False), places=[place])]
        ids = list(net.place(place).token_ids)
        assert sorted((*found, *others)) == ids, "each token has the key, and one value of it"
        return [each in found for each in ids]

    @staticmethod
    def crushed(net: Net) -> int:
        return len(net.place("Scrap").tokens)

    @staticmethod
    async def abandoned(car: Net, yard: Net) -> Firing:
        """``Drain oil`` of ``car``, launched with a deadline of a minute, past it: its function
        runs on, abandoned, and its transition is switched off by the failure."""
        firing = await NetOperations.fire(car, "Drain oil")
        assert firing is not None
        NetOperations.advance(yard, by=MINUTE)
        await NetOperations.wait(car, [firing])
        assert firing.outcome is not None and firing.outcome.kind == "deadline_passed", firing.outcome
        assert "Drain oil" in car.switched_off and len(AbandonedFunctions.of(car)) == 1
        return firing

    @staticmethod
    async def has_returned(car: Net) -> None:
        """Until the function ``car`` abandoned has returned; its net has not heard it yet."""
        [record] = AbandonedFunctions.of(car)
        await AbandonedFunctions.returned(record)


# What ``Drain oil`` declares to be abandoned (``Yard.abandoned``).
GIVEN_UP = {"net_time_deadline": Timings.after(MINUTE), "switched_off_when_failed": True, "tries": 1}
