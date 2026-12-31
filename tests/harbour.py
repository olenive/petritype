"""The harbour and its ship's hold, for the tests of a read arc that names a whole subnet
(``rules/nets-inside-nets.md`` 5).

The harbour has the subnet place ``Hold``. Its net has the ports ``Hatch`` and ``Quay``, the place
``Crates`` and the transition ``Stow``, which moves a crate from ``Hatch`` to ``Crates``. It is completed
with 3 crates in ``Crates``. In the harbour ``Sail`` reads the whole of ``Hold`` and takes an order, and
``Load`` puts a crate from ``Lorry`` into ``Hatch``. Every net is exposed, and the clock is simulated and
stands still."""

import datetime
from typing import Any, Callable, Optional, Sequence

from petritype import Arcs, Clock, CompletionCriterion, Filter, Filters, Net, NetOperations, Place, Port, SubnetPlace, Transition

NINE = datetime.datetime(2026, 12, 31, 9, 0, tzinfo=datetime.timezone.utc)
QUIESCENT = Filters.equal("quiescent", True)
COMPLETED = Filters.equal("completed", True)
HATCH, QUAY = Port("Hold", "Hatch"), Port("Hold", "Quay")
STOWED = (CompletionCriterion("Crates", at_least=3),)


def same(crate: str) -> str:
    return crate


def sinks(hold: Net, order: int) -> None:
    pass


class Harbour:
    """Functions that build holds and harbours."""

    @staticmethod
    def hold(
        hatch: Sequence[str] = (), quay: Sequence[str] = (), crates: Sequence[str] = (), *more: Any, stow: Any = same,
        criteria: Sequence[CompletionCriterion] = STOWED, params: Optional[dict] = None, **declared: Any,
    ) -> Net:
        """A ship's hold; ``declared`` is of ``Stow``, whose function is ``stow``, and ``more`` are parts after it."""
        declared.setdefault("inline", True)
        return NetOperations.build([
            Place("Hatch", str, list(hatch), port=True), Place("Quay", str, list(quay), port=True),
            Place("Crates", str, list(crates)),
            Transition("Stow", stow, inputs=[Arcs.take("crate", "Hatch")], outputs=[Arcs.output("crates", "Crates")], **declared),
            *more, *criteria,
        ], params=params or {}, exposed=True)

    @staticmethod
    def sail(filter: Optional[Filter] = None, function: Any = sinks, name: str = "Sail", place: str = "Orders", **declared: Any) -> Transition:
        """``Sail``, or another transition that reads the whole of ``Hold`` and takes a token from ``place``."""
        declared.setdefault("inline", True)
        return Transition(name, function, inputs=[
            Arcs.read("hold", "Hold", filter=filter), Arcs.take("order", place),
        ], **declared)

    @staticmethod
    def load(function: Callable = same, **declared: Any) -> Transition:
        declared.setdefault("inline", True)
        return Transition(
            "Load", function, inputs=[Arcs.take("crate", "Lorry")], outputs=[Arcs.output("hatch", HATCH)], **declared,
        )

    @staticmethod
    def harbour(
        hold: Net, *parts: Any, orders: int = 1, lorry: Sequence[str] = (), autonomous: bool = True, exposed: bool = True,
        clock: Optional[Clock] = None, **settings: Any,
    ) -> Net:
        """A harbour with ``hold`` in ``Hold``, and ``parts`` after its places."""
        return NetOperations.build([
            SubnetPlace("Hold", hold, autonomous=autonomous), Place("Orders", int, [*range(orders)]), Place("Lorry", str, list(lorry)),
            *parts,
        ], exposed=exposed, clock=clock or Clock.simulated(NINE), **settings)
