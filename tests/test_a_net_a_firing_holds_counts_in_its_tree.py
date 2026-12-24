"""A net a firing holds, taken with its token by a firing reserved or in flight, stays in
the tree of the net it was taken from, from an ordinary place and through a subnet's port
alike: a summary counts its firings (``rules/firing.md`` 7, PROTOCOL.md §6.3, §7.2), and
what is due in it is due in that tree, so that a clock that stands still is not advanced
past it (``rules/time.md`` 15). The till rests at ``Bay`` and ``Move`` takes it. No test
sleeps: the clock stands still, and a function on a thread waits at a gate."""

import asyncio
import datetime
import threading
from typing import Any, Optional

import pytest

from petritype import (
    Arcs, Clock, ExecutionMode, ExternalState, Net, NetOperations, PassOn, Place, Port, RunContext, Runner, SubnetPlace,
    Timings, Transition, TransitionStatuses, petri_net,
)
from petritype.core.net_components import DueFirstError
from petritype.runner.owner import Beat
from tests.test_runner_owner import Harness, result
from tests.test_the_wire_tells_the_clock import STILL, at

NINE = datetime.datetime(2026, 12, 12, 9, 0, tzinfo=datetime.timezone.utc)
MINUTE = datetime.timedelta(minutes=1)

# Where ``Move`` takes the till from, as the net asked sees it.
WHERE = ["a place", "a port", "a place of a net inside", "a port of a net inside"]
WHAT = ["a try", "a timed transition", "a deadline", "a recheck"]
HELD = ["reserved", "in flight"]


class Declined(Exception):
    """The card was declined."""


def charge(order: int) -> int:
    raise Declined("declined")


def same(x: Any) -> Any:
    return x


def till(what: str) -> Net:
    """A net with something due a minute past nine, once ``begun`` has touched it."""
    if what in ("a try", "a deadline"):
        wait, more = (MINUTE, {}) if what == "a try" else (2 * MINUTE, {"net_time_deadline": Timings.after(MINUTE)})
        return NetOperations.build([
            Place("Orders", int, [1]), Place("Paid", int),
            Transition("Charge", charge, inputs=[Arcs.take("order", "Orders")], outputs=[Arcs.output("paid", "Paid")],
                       inline=True, tries=2, wait_between_tries=Timings.after(wait), **more),
        ], exposed=True)
    more = {"timing": Timings.after(MINUTE)} if what == "a timed transition" else \
        {"reads_external_state": ExternalState(what="the sky", recheck_every=MINUTE)}
    return NetOperations.build([
        Place("Bells", int, [1]), Place("Rung", int),
        Transition("Ring", same, inputs=[Arcs.take("x", "Bells")], outputs=[Arcs.output("y", "Rung")], inline=True,
                   **more),
    ], exposed=True)


async def begun(inner: Net, what: str) -> None:
    if what in ("a try", "a deadline"):
        firing = await NetOperations.fire(inner, "Charge")
        assert firing is not None and firing.between_tries
    elif what == "a recheck":
        TransitionStatuses.of(inner, "Ring")  # a reading: the answer is kept, for a minute


class Yard:
    """The net asked, ``net``; ``holder``, the net ``Move`` is a transition of; and
    ``desk``, the subnet whose port the till rests at, where it is one."""

    def __init__(self, where: str, inner: Net) -> None:
        self.gate, self.till = threading.Event(), inner

        def move(till: Net) -> PassOn[Net]:
            assert self.gate.wait(5), "the test never opened the gate"
            return PassOn(till)

        port = "port" in where
        bay = Place("Bay", Net, [inner], nested=True, stepping="passive", port=port)
        self.desk = NetOperations.build([bay], exposed=True) if port else None
        inside = "inside" in where
        self.holder = NetOperations.build([
            bay if self.desk is None else SubnetPlace("Desk", self.desk), Place("Moved", Net, nested=True, stepping="passive"),
            Transition("Move", move, inputs=[Arcs.take("till", Port("Desk", "Bay") if port else "Bay")],
                       outputs=[Arcs.output("till", "Moved", passes_on="till")], waits_for_launch=True),
        ], exposed=True, **({} if inside else {"clock": Clock.simulated(NINE)}))
        self.net = self.holder if not inside else NetOperations.build(
            [SubnetPlace("Block", NetOperations.build([SubnetPlace("Yard", self.holder)], exposed=True))],
            exposed=True, clock=Clock.simulated(NINE),
        )

    async def take(self, how: str) -> None:
        reserved = await NetOperations.fire(self.holder, "Move")
        assert reserved is not None and reserved.reserved
        if how == "in flight":
            await NetOperations.launch(self.holder, "Move")

    async def let_go(self, how: str) -> None:
        """``Move`` lands, or, reserved, is cancelled."""
        self.gate.set()
        if how == "reserved":
            await NetOperations.cancel(self.holder, "Move")
        else:
            await NetOperations.until_returned(self.holder)
            await NetOperations.catch_up(self.holder)


def counted(net: Optional[Net]) -> Optional[tuple[int, int, int]]:
    """A summary's firings reserved, in flight and between tries."""
    if net is None:
        return None
    summary = NetOperations.in_flight_summary(net)
    return summary.reserved, summary.in_flight, summary.between_tries


@pytest.mark.parametrize("how", HELD)
@pytest.mark.parametrize("where", WHERE)
def test_a_summary_counts_the_firings_of_a_net_a_firing_holds(where: str, how: str):
    """The till's one firing is between tries throughout: counted at rest, while
    ``Move`` holds the till, and once ``Move`` has let it go, in the net around and in
    the subnet it was taken from until it has landed elsewhere."""
    async def go() -> None:
        yard = Yard(where, till("a try"))
        await begun(yard.till, "a try")
        subnet = None if yard.desk is None else (0, 0, 1)
        assert (counted(yard.net), counted(yard.desk)) == ((0, 0, 1), subnet)
        await yard.take(how)
        move = (1, 0, 1) if how == "reserved" else (0, 1, 1)
        assert (counted(yard.net), counted(yard.holder), counted(yard.desk)) == (move, move, subnet)
        assert counted(yard.till) == (0, 0, 1), "as the net held says"
        await yard.let_go(how)
        landed = None if yard.desk is None else subnet if how == "reserved" else (0, 0, 0)
        assert (counted(yard.net), counted(yard.desk)) == ((0, 0, 1), landed)

    asyncio.run(go())


@pytest.mark.parametrize("how", HELD)
@pytest.mark.parametrize("what", WHAT)
@pytest.mark.parametrize("where", WHERE)
def test_what_is_due_in_a_net_a_firing_holds_is_due_in_its_tree(where: str, what: str, how: str):
    """At nine and a minute, at rest, held and let go; and no advance passes it."""
    async def go() -> None:
        yard = Yard(where, till(what))
        await begun(yard.till, what)
        due = NINE + MINUTE
        asked = [each for each in (yard.net, yard.holder, yard.desk, yard.till) if each is not None]
        assert [NetOperations.next_due(each) for each in asked] == [due] * len(asked)
        await yard.take(how)
        assert [NetOperations.next_due(each) for each in asked] == [due] * len(asked), "held"
        with pytest.raises(DueFirstError):
            NetOperations.advance(yard.net, by=2 * MINUTE)
        assert NetOperations.advance(yard.net) == due, "to it, and no further"
        with pytest.raises(DueFirstError):
            NetOperations.advance(yard.net, by=MINUTE)
        yard.gate.set()

    asyncio.run(go())


@pytest.mark.parametrize("mode", [ExecutionMode.SEQUENTIAL, ExecutionMode.CONCURRENT])
@pytest.mark.parametrize("where", WHERE)
def test_a_run_until_an_instant_stops_at_what_is_due_in_a_net_a_reservation_holds(where: str, mode: ExecutionMode):
    async def go() -> Any:
        yard = Yard(where, till("a timed transition"))
        await yard.take("reserved")
        summary = await Runner.run(RunContext(yard.net, mode=mode), until=NINE + 2 * MINUTE)
        assert NetOperations.now(yard.net) == NINE + MINUTE, "it comes to it and goes no further"
        return summary.waiting

    waiting = asyncio.run(go())
    assert (waiting.kind, waiting.transition) == ("launch", "Move")
    assert (waiting.clock.transition, waiting.clock.at) == ("Ring", NINE + MINUTE)
    steps = [*(["Block", "Yard"] if "inside" in where else []), *(["Desk"] if "port" in where else []), "Bay"]
    assert [step.place for step in waiting.clock.path] == steps, "where the till was taken from"


def test_a_heartbeat_and_a_state_tell_a_net_a_port_s_firing_holds():
    """The heartbeat counts what the held net's own state lists, and the loaded net's
    state says when it is next due."""
    made: list[Yard] = []

    @petri_net(name="yard")
    def yard() -> Net:
        inner = till("a try")
        made.append(Yard("a port", inner))
        return made[-1].net

    async def go() -> None:
        h = Harness(yard)
        assert "result" in (await h.send("load", {"net": "yard", "params": {}, "clock": STILL}))[-1]
        await begun(made[-1].till, "a try")
        await h.send("fire", {"transition": "Move"})
        state = result(await h.send("get_state", {"nested_id": str(made[-1].till.net_id)}))
        assert len(state["transitions"]["Charge"]["between_tries"]) == 1
        assert h.owner.beat == Beat(in_flight=0, abandoned=0, reserved=1, between_tries=1)
        assert result(await h.send("get_state"))["clock"]["next_due"] == at(60)
        refused = (await h.send("advance", {"by": 120}))[-1]
        assert refused["error"]["code"] == "due_first"

    asyncio.run(go())


# --- a reservation in a net held, and a net it holds in turn -----------------------------------------------


def desk_nodes() -> list[Any]:
    """``Approve``, whose firing waits for its launch."""
    return [
        Place("Papers", int, [1]), Place("Approved", int),
        Transition("Approve", same, inputs=[Arcs.take("x", "Papers")], outputs=[Arcs.output("y", "Approved")],
                   waits_for_launch=True),
    ]


@pytest.mark.parametrize("where", WHERE)
def test_a_firing_reserved_in_a_net_a_firing_in_flight_holds_waits_for_its_launch(where: str):
    """``Move`` in flight holds the net ``Approve`` is reserved in: the nets around say that
    they wait for that launch, by where the token was taken from. That net itself, and the
    subnet whose port ``Move`` took the token from, are held, and name ``Move``, since nothing
    launches there."""
    steps = [*(["Block", "Yard"] if "inside" in where else []), *(["Desk"] if "port" in where else []), "Bay"]

    async def go() -> None:
        yard = Yard(where, NetOperations.build(desk_nodes(), exposed=True))
        await NetOperations.fire(yard.till, "Approve")
        await yard.take("in flight")
        ways = [(yard.net, steps), (yard.holder, [step for step in steps if step not in ("Block", "Yard")])]
        for held in (yard.till, *(() if yard.desk is None else (yard.desk,))):
            named: Any = NetOperations.waiting(held)
            assert (named.kind, named.holder.transition, named.path) == ("held", "Move", ())
            assert named.words.startswith("the net has a firing reserved and is held by ")
        for asked, way in ways:
            waiting: Any = NetOperations.waiting(asked)
            assert (waiting.kind, waiting.transition) == ("launch", "Approve")
            assert [step.place for step in waiting.path] == way
        yard.gate.set()

    asyncio.run(go())


def test_a_net_taken_out_of_a_net_a_firing_holds_is_read_by_its_nested_id():
    """``Grab``, reserved in the net ``Move`` then takes, holds a net of its own: both
    are live, and each firing reserved, at each level, is counted."""
    made: list[tuple[Yard, Net]] = []

    @petri_net(name="yard")
    def yard() -> Net:
        inmost = NetOperations.build(desk_nodes(), exposed=True)
        inner = NetOperations.build([
            Place("Box", Net, [inmost], nested=True, stepping="passive"), Place("Out", Net, nested=True),
            Transition("Grab", lambda paper: PassOn(paper), inputs=[Arcs.take("paper", "Box")],
                       outputs=[Arcs.output("out", "Out", passes_on="paper")], waits_for_launch=True, inline=True),
        ], exposed=True)
        made.append((Yard("a place", inner), inmost))
        return made[-1][0].net

    async def go() -> None:
        h = Harness(yard)
        await h.loaded("yard")
        held, inmost = made[-1]
        await NetOperations.fire(inmost, "Approve")
        await NetOperations.fire(held.till, "Grab")
        await h.send("fire", {"transition": "Move"})
        assert h.owner.beat == Beat(in_flight=0, abandoned=0, reserved=3)
        listed = [
            result(await h.send("get_state", {"nested_id": str(net.net_id)}))["transitions"][name]["reserved"]
            for net, name in ((held.till, "Grab"), (inmost, "Approve"))
        ]
        assert [len(each) for each in listed] == [1, 1]

    asyncio.run(go())
