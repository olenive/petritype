"""The delivery van and its depot, for the tests of completion criteria and the key ``completed``
(``rules/nets-inside-nets.md`` 25).

A van's net has the places ``To deliver``, ``Delivered`` and ``Returned``, and ``Deliver``, which
moves one parcel from the first to the second. It is completed while ``Delivered`` holds at least 4
and ``To deliver`` none. The depot around it holds vans in ``Vans``, and ``Park`` takes one whose
key ``completed`` is true. The clock is simulated and stands still."""

import datetime
import threading
from typing import Any, Literal, Optional, Sequence, Union

from pydantic import BaseModel, ConfigDict

from petritype import (
    Arcs, Clock, CompletionCriterion, Filter, Filters, Net, NetOperations, Place, Query, Timings, Transition, TransitionStatuses,
)
from petritype.core.firings import Firing

NINE = datetime.datetime(2026, 12, 31, 9, 0, tzinfo=datetime.timezone.utc)
MINUTE = datetime.timedelta(minutes=1)
COMPLETED = Filters.equal("completed", True)
LOST = Filters.equal("mark", "lost")
WAYS = ("reserved", "in flight", "between tries")


class Parcel(BaseModel):
    """A parcel, with what is written on it."""

    model_config = ConfigDict(frozen=True)

    mark: str = ""


def deliver(parcel: Parcel) -> Parcel:
    return parcel


class Held:
    """A transition function whose firing stays under way, in one of the ``WAYS``, until the test
    ends it (``end``): it then hands ``gives`` back, or without one what it was handed."""

    def __init__(self, way: str, gives: Any = None) -> None:
        self.way, self.gives, self.calls, self.gate = way, gives, 0, threading.Event()

    def __call__(self, parcel: Any) -> Any:
        self.calls += 1
        if self.way == "between tries" and self.calls == 1:
            raise ValueError("nobody is at home")
        if self.way == "in flight":
            assert self.gate.wait(10), "the test never ended the firing"
        return parcel if self.gives is None else self.gives

    def __deepcopy__(self, _memo: dict) -> "Held":
        return self

    @property
    def declares(self) -> dict[str, Any]:
        """What a transition with this function declares."""
        return {
            "reserved": {"inline": True, "waits_for_launch": True}, "in flight": {},
            "between tries": {"inline": True, "tries": 2, "wait_between_tries": Timings.after(MINUTE)},
        }[self.way]

    async def begin(self, net: Net, transition: str) -> Firing:
        """A firing of ``transition``, whose function this is, under way."""
        firing = await NetOperations.fire(net, transition)
        assert firing is not None and firing.outcome is None
        return firing

    async def end(self, net: Net, firing: Firing, outermost: Net) -> None:
        """``firing`` of ``net`` lands. ``outermost`` is the net whose simulated clock is moved on."""
        self.gate.set()
        if self.way == "reserved":
            await NetOperations.launch(net, firing=firing.id)
        elif self.way == "between tries":
            NetOperations.advance(outermost, by=MINUTE)
        await NetOperations.wait(net, [firing])
        assert firing.outcome is not None and firing.outcome.landed, firing


# What a van declares unless a test says otherwise.
CRITERIA = (CompletionCriterion("Delivered", at_least=4), CompletionCriterion("To deliver", at_most=0))


class Vans:
    """Functions that build vans and depots, and read the key."""

    @staticmethod
    def van(
        to_deliver: Union[int, Sequence[Parcel]] = 0, delivered: Union[int, Sequence[Parcel]] = 0,
        returned: Union[int, Sequence[Parcel]] = 0, *more: Any, criteria: Sequence[CompletionCriterion] = CRITERIA,
        deliver: Any = deliver, params: Optional[dict] = None, **declared: Any,
    ) -> Net:
        """A van with so many parcels, or with those given, in each of its places; ``more`` are parts
        declared after them."""
        def parcels(given: Union[int, Sequence[Parcel]]) -> list[Parcel]:
            return [Parcel()] * given if isinstance(given, int) else list(given)

        declared.setdefault("inline", True)
        return NetOperations.build([
            Place("To deliver", Parcel, parcels(to_deliver), keys=("mark",)),
            Place("Delivered", Parcel, parcels(delivered), keys=("mark",)),
            Place("Returned", Parcel, parcels(returned), keys=("mark",)),
            Transition("Deliver", deliver, inputs=[Arcs.take("parcel", "To deliver")],
                       outputs=[Arcs.output("delivered", "Delivered")], **declared),
            *more, *criteria,
        ], params=params or {}, exposed=True)

    @staticmethod
    def job(
        name: str, held: Held, inputs: Sequence[Any], outputs: Sequence[Any],
    ) -> Transition:
        """A transition of a van whose firing stays under way."""
        return Transition(name, held, inputs=list(inputs), outputs=list(outputs), **held.declares)

    @staticmethod
    def depot(
        *vans: Any, filter: Optional[Filter] = COMPLETED, autonomous: bool = True, more: Sequence[Any] = (), type: Any = Net,
        park: Any = None, exposed: bool = True, clock: Optional[Clock] = None, **declared: Any,
    ) -> Net:
        """A depot with ``vans`` in its place ``Vans``."""
        def parks(van: Any) -> int:
            return 1

        return NetOperations.build([
            Place("Vans", type, list(vans), nested=True, autonomous=autonomous), Place("Parked", int),
            Transition("Park", park or parks, inline=True, inputs=[Arcs.take("van", "Vans", filter=filter)],
                       outputs=[Arcs.output("parked", "Parked")], **declared),
            *more,
        ], exposed=exposed, clock=clock or Clock.simulated(NINE))

    @staticmethod
    def keys(net: Net, place: str = "Vans") -> list[Union[bool, Literal["absent"]]]:
        """The key ``completed`` of each token of ``place``, by queries, oldest first."""
        found: dict[int, Any] = {}
        for filter, value in (
            (Filters.equal("completed", True), True), (Filters.equal("completed", False), False), (Filters.absent("completed"), "absent"),
        ):
            for match in Query.matches(net, filter, places=[place]):
                assert match.token_id not in found, "a token has one value of the key"
                found[match.token_id] = value
        ids = list(net.place(place).token_ids)
        assert sorted(found) == ids, "each token has the key, or it is absent"
        return [found[each] for each in ids]

    @staticmethod
    def may_park(depot: Net) -> bool:
        return TransitionStatuses.of(depot, "Park").enabling.enabled

    @staticmethod
    def parked(depot: Net) -> int:
        return len(depot.place("Parked").tokens)
