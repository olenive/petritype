"""A read arc names a whole subnet (``rules/nets-inside-nets.md`` 5): the tests that Python and Rust
write under the same names. The net is the harbour and its ship's hold (``harbour``).

"Under way" means that a firing is reserved, in flight or between tries, and that a test runs with
each (``Held``)."""

import asyncio
import copy
import datetime
import pickle
import threading
from typing import Any, Callable, Iterator

import pytest

from petritype import (
    AbandonedFunctions, Arcs, BindingFunctions, Candidates, ClockWaiting, CompletionCriterion, ExecutionMode, Filters, FreeTokenWaiting, Guards, Launched,
    LaunchWaiting, NestedNets, Net, NetHeldError, NetJson, NetOperations, NotEnabledError, PassOn, PathStep, Place,
    QuantitativePlace, RunContext, Runner, SubnetHeldError, SubnetInUseError, SubnetPlace, Templates, Timings, Transition, TransitionStatuses,
    WaitingToken, petri_net,
)
from petritype.core.firings import Firing
from petritype.core.net_components import Firable, NetParams
from petritype.plotting.rustworkx_graph import RustworkxGraph
from petritype.plotting.rustworkx_to_graphviz import RustworkxToGraphviz
from petritype.plotting.simple_graphviz import SimpleGraphvizVisualization
from delivery_van import WAYS, Held
from harbour import COMPLETED, HATCH, NINE, QUAY, QUIESCENT, STOWED, Harbour, same
from tests.test_a_subnet_is_held_still_by_a_firing_on_its_port import ACTS, ASKED, called, standing, worker
from tests.test_nets_launch_in_turn import listening
from tests.test_runner_owner import Harness, result

UNDER_WAY = pytest.mark.parametrize("way", WAYS)
MINUTE = datetime.timedelta(minutes=1)
HALF = datetime.timedelta(seconds=30)
THE_HOLD = WaitingToken(place="Hold")
SAID = {"reserved": "reserved", "in flight": "in flight", "between tries": "between tries"}
STATES = {"reserved": "reserved", "in flight": "in_flight", "between tries": "between_tries"}


def sailing(held: Held) -> Callable:
    """The function of a transition that reads the hold, whose firing stays under way until the test ends it."""
    def sail(hold: Net, order: int) -> None:
        held(order)

    return sail


def moving(held: Held) -> Callable:
    """The same of a transition that moves a crate."""
    def move(crate: str) -> str:
        return held(crate)

    return move


def sinking(held: Held) -> Callable:
    def sink(crate: str) -> None:
        held(crate)

    return sink


def firable(net: Net, name: str = "Sail") -> bool:
    """Whether a firing of the transition could launch now."""
    return TransitionStatuses.of(net, name).enabling.enabling_degree > 0


def waits(net: Net, name: str = "Sail") -> bool:
    enabling = TransitionStatuses.of(net, name).enabling
    assert enabling.enabling_degree == 0 or not enabling.waiting_for_free_token
    return enabling.waiting_for_free_token


async def begun(net: Net, name: str) -> Firing:
    firing = await NetOperations.fire(net, name)
    assert firing is not None and firing.outcome is None
    return firing


async def refused(net: Net, name: str) -> SubnetInUseError:
    with pytest.raises(SubnetInUseError) as refusal:
        await NetOperations.fire(net, name)
    return refusal.value


# --- 1 to 3: what is read ------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_read_arc_reads_a_whole_subnet():
    handed: list[tuple[Net, list[str]]] = []

    def sail(hold: Net, order: int) -> None:
        handed.append((hold, list(hold.place("Crates").tokens)))
        assert NetOperations.completed(hold) is True

    hold = Harbour.hold(hatch=["tea"], crates=["silk", "rice", "salt"])
    harbour = Harbour.harbour(hold, Harbour.sail(function=sail))
    told: list[Any] = []
    NetOperations.observe(harbour, lambda event, _path, _net: told.append(event))
    firing = await NetOperations.fire(harbour, "Sail")
    assert firing is not None and firing.outcome is not None and firing.outcome.landed
    [(read, crates)] = handed
    assert read is hold and crates == ["silk", "rice", "salt"]
    assert [list(hold.place(name).tokens) for name in ("Hatch", "Quay", "Crates")] == [["tea"], [], crates]
    [launched] = [event for event in told if isinstance(event, Launched)]
    assert [(token.arc, token.place) for token in launched.tokens or ()] == [("order", "Orders")], "a subnet is no token"
    assert harbour.place_named("Hold").tokens == ()


def test_the_function_is_handed_what_a_read_arc_at_a_place_of_nets_hands_over():
    """The same function reads a hold in ``Ships``, a place of nets, and one in the subnet place."""
    handed: list[Any] = []

    def reads(hold: Net, order: int) -> None:
        handed.append((type(hold), hold.net_id, sorted(hold.params)))
        with pytest.raises(ValueError, match="read|reads"):
            NestedNets.put(hold, "Hatch", ["tar"])

    ship, hold = Harbour.hold(params={"rate": 1}), Harbour.hold(params={"rate": 1})
    harbour = Harbour.harbour(
        hold, Place("Ships", Net, [ship], nested=True, autonomous=False), Harbour.sail(function=reads),
        Transition("Look over", reads, inline=True, inputs=[Arcs.read("hold", "Ships"), Arcs.take("order", "Orders")]), orders=2,
    )

    async def main() -> None:
        for name in ("Sail", "Look over"):
            firing = await NetOperations.fire(harbour, name, wait=True)
            assert firing is not None and firing.outcome is not None and not firing.outcome.landed, "for the write it caught"

    asyncio.run(main())
    assert handed == [(Net, hold.net_id, ["rate"]), (Net, ship.net_id, ["rate"])]


async def one_after_another(net: Net, how: str) -> None:
    """Everything that ``net`` launches, by fires, by runs, or by a step of each net in turn."""
    if how == "fires":
        while await NetOperations.fire(net) is not None:
            pass
    elif how == "steps":
        for _ in range(4):
            for each in (net, net.subnet("Hold")):
                await NetOperations.step(each)
    else:
        await Runner.run(RunContext(net, mode=ExecutionMode[how.upper()]))


HOW = pytest.mark.parametrize("how", ["fires", "steps", "sequential", "concurrent"])


@HOW
def test_a_read_arc_on_a_subnet_filters_on_quiescent(how: str):
    hold = Harbour.hold(hatch=["tea", "silk"])
    harbour = Harbour.harbour(hold, Harbour.sail(QUIESCENT))
    heard = listening(harbour, {"hold": hold})
    assert not TransitionStatuses.of(harbour, "Sail").enabling.enabled
    asyncio.run(one_after_another(harbour, how))
    assert heard == ["hold", "hold", "Depot"]  # ``listening`` names the net it is given so


@HOW
def test_a_read_arc_on_a_subnet_filters_on_completed(how: str):
    """The hold has 2 crates, and 2 more to stow. ``Sail`` goes once the third is stowed: the harbour has its
    turn before the hold's next one, and a round of a concurrent run launches one crate at a time."""
    hold = Harbour.hold(hatch=["tea", "silk"], crates=["rice", "salt"], auto_concurrency=1)
    harbour = Harbour.harbour(hold, Harbour.sail(COMPLETED))
    heard = listening(harbour, {"hold": hold})
    stowed: list[int] = []
    NetOperations.observe(harbour, lambda event, path, _net: stowed.append(len(hold.place("Crates").tokens))
                          if isinstance(event, Launched) and not path else None)
    assert not TransitionStatuses.of(harbour, "Sail").enabling.enabled
    asyncio.run(one_after_another(harbour, how))
    assert heard.count("Depot") == 1 and stowed[0] >= 3


def test_a_hold_without_criteria_is_told_as_such():
    hold = Harbour.hold(crates=["tea"] * 3, criteria=())
    harbour = Harbour.harbour(hold, Harbour.sail(COMPLETED))
    status = TransitionStatuses.of(harbour, "Sail")
    assert not status.enabling.enabled and status.no_completion_criteria == THE_HOLD
    with pytest.raises(NotEnabledError) as refusal:
        asyncio.run(NetOperations.fire(harbour, "Sail"))
    assert str(refusal.value).endswith(
        "no binding; key 'completed' of the subnet of 'Hold' is absent: it declares no completion criteria"
    )


def test_a_function_that_fails_inside_the_hold_is_named():
    def broken(crate: str) -> bool:
        raise ValueError("the label cannot be read")

    hold = Harbour.hold(
        ["tea"], ["silk"], (), Transition(
            "Weigh", lambda crate: None, inline=True, inputs=[Arcs.take("crate", "Quay", filter=Filters.function(broken, name="weighs"))],
        ), waits_for_launch=True,
    )
    NetOperations.switch_off(hold, "Stow")
    harbour = Harbour.harbour(hold, Harbour.sail(QUIESCENT))
    failure = TransitionStatuses.of(harbour, "Sail").failure_inside
    assert failure is not None
    assert (failure.key, failure.place, failure.token, failure.path, failure.transition) == (
        "quiescent", "Hold", None, (PathStep("Hold"),), "Weigh",
    )
    with pytest.raises(NotEnabledError) as refusal:
        asyncio.run(NetOperations.fire(harbour, "Sail"))
    assert str(refusal.value).endswith(
        "key 'quiescent' of the subnet of 'Hold' is false because transition 'Weigh' in it could not be judged: "
        "ValueError: the label cannot be read"
    )


def test_a_filter_of_the_designer_reads_the_subnet():
    hold = Harbour.hold(quay=["tea"])
    light = Filters.function(lambda hold: not hold.place("Quay").tokens, name="nothing on the quay")
    harbour = Harbour.harbour(hold, Harbour.sail(light))
    assert not firable(harbour)
    NestedNets.take(harbour, QUAY)
    assert firable(harbour)


# --- 4 to 6: what the firing that reads holds ----------------------------------------------------


@UNDER_WAY
@pytest.mark.asyncio
@pytest.mark.parametrize("inside", [False, True], ids=["the hold", "a net inside it"])
@pytest.mark.parametrize("act", ACTS)
async def test_a_subnet_read_by_a_firing_changes_only_by_that_firing(act: str, inside: bool, way: str):
    work = worker()
    hold = NetOperations.build([Place("Lobby", int, port=True), SubnetPlace("Room", work)], exposed=True) if inside else work
    held = Held(way)
    harbour = Harbour.harbour(hold, Harbour.sail(function=sailing(held), **{"inline": False, **held.declares}))
    reservation = await NetOperations.fire(work, "Wait")
    assert reservation is not None and reservation.reserved
    sails = await begun(harbour, "Sail")
    before = standing(work)
    ASKED.clear()
    with pytest.raises(SubnetHeldError) as refusal:
        await called(ACTS[act], work)
    within = ", which it is inside," if inside else ""
    assert (
        f"on net 'Worker' is refused: the subnet of 'Hold'{within} is held still while firing {sails.id} of transition 'Sail', "
        f"which reads the whole subnet, is {SAID[way]}"
    ) in str(refusal.value), str(refusal.value)
    assert (refusal.value.place, refusal.value.transition_name, refusal.value.firing) == ("Hold", "Sail", sails.id)
    assert standing(work) == before and ASKED == []
    await held.end(harbour, sails, harbour)
    await NetOperations.fire(work, "Go", wait=True)


@UNDER_WAY
@pytest.mark.asyncio
async def test_no_other_firing_uses_a_port_of_a_subnet_that_is_read(way: str):
    held = Held(way)
    hold = Harbour.hold(quay=["silk"])
    harbour = Harbour.harbour(
        hold, Harbour.sail(function=sailing(held), **{"inline": False, **held.declares}), Harbour.load(),
        Transition("Lift", lambda crate: None, inline=True, inputs=[Arcs.take("crate", QUAY)]), lorry=["tea"],
    )
    sails = await begun(harbour, "Sail")
    for name, does in (("Load", "puts into"), ("Lift", "takes from")):
        assert waits(harbour, name)
        refusal = await refused(harbour, name)
        assert (refusal.transition, refusal.place, refusal.holder, refusal.firing) == (name, "Hold", "Sail", sails.id)
        assert f"transition {name!r}, which {does} a port of the subnet of 'Hold', waits: firing {sails.id} of transition 'Sail'" \
            in str(refusal), str(refusal)
    assert await NetOperations.fire(harbour) is None
    waiting = NetOperations.waiting(harbour)
    if way == "in flight":
        assert isinstance(waiting, FreeTokenWaiting) and waiting.transition == "Load"
        assert (waiting.token, waiting.use, waiting.holder.firing, waiting.holder.transition, waiting.holder.state, waiting.holder.path) == (
            THE_HOLD, "change", sails.id, "Sail", "reads", (),
        )
    await held.end(harbour, sails, harbour)
    assert firable(harbour, "Load") and firable(harbour, "Lift")
    await NetOperations.fire(harbour, "Load")
    assert list(hold.place("Hatch").tokens) == ["tea"]


@UNDER_WAY
@pytest.mark.asyncio
@pytest.mark.parametrize("due", ["a try", "a deadline"])
async def test_nothing_goes_on_inside_a_subnet_that_is_read(way: str, due: str):
    """``Mend``, in the hold, fails its first try. Its second comes due while ``Sail`` is under way, or its
    deadline passes. Where ``Sail`` is between tries, that is at the instant of its own next try, since no
    simulated clock moves past a thing that is due."""
    mended: list[int] = []

    def mend(tear: int) -> None:
        mended.append(tear)
        if len(mended) == 1:
            raise ValueError("the thread broke")

    later = MINUTE if way == "between tries" else HALF
    timing = {"wait_between_tries": Timings.after(later)} if due == "a try" else {
        "wait_between_tries": Timings.after(5 * MINUTE), "net_time_deadline": Timings.after(later),
    }
    hold = Harbour.hold(
        ["tea"], (), (), Place("Tears", int, [1]), Place("Ropes", int, [1]),
        Transition("Mend", mend, inline=True, tries=2, inputs=[Arcs.take("tear", "Tears")], **timing),
        Transition("Tie", lambda rope: None, inline=True, waits_for_launch=True, inputs=[Arcs.take("rope", "Ropes")]),
    )
    held = Held(way)
    harbour = Harbour.harbour(hold, Harbour.sail(function=sailing(held), **{"inline": False, **held.declares}))
    mends = await NetOperations.fire(hold, "Mend")
    ties = await NetOperations.fire(hold, "Tie")
    assert mends is not None and mends.between_tries and ties is not None and ties.reserved
    sails = await begun(harbour, "Sail")
    ended: list[str] = []
    NetOperations.observe(harbour, lambda event, _path, _net: ended.append(getattr(event, "event", event).transition)
                          if type(getattr(event, "event", event)).__name__ in ("Landed", "Failed", "TryLaunched") else None)
    NetOperations.advance(harbour, by=later)
    if way != "between tries":
        assert await NetOperations.fire(harbour) is None
        await NetOperations.catch_up(harbour)
    assert len(mended) == 1 and mends.outcome is None and ties.reserved and list(hold.place("Hatch").tokens) == ["tea"]
    if way != "between tries":  # else its own try can launch
        waiting = NetOperations.waiting(harbour)
        assert isinstance(waiting, LaunchWaiting) and isinstance(waiting.clock, ClockWaiting), "for Tie, and for the clock beside it"
        assert waiting.clock.transition == "Mend" and waiting.clock.holder is not None
        assert (waiting.clock.holder.firing, waiting.clock.holder.transition, waiting.clock.what) == (
            sails.id, "Sail", "try" if due == "a try" else "deadline",
        )
    if way == "between tries":
        await NetOperations.wait(harbour, [sails])
        assert sails.outcome is not None and sails.outcome.landed
    else:
        await held.end(harbour, sails, harbour)
    await NetOperations.catch_up(harbour)
    assert ended.index("Mend") > max(at for at, name in enumerate(ended) if name == "Sail"), ended
    assert mends.outcome is not None and ties.reserved
    if due == "a try":
        assert mends.outcome.landed and len(mended) == 2
    else:
        assert mends.outcome.kind == "deadline_passed" and len(mended) == 1
        assert mends.outcome.error is not None
        assert f"firing {sails.id} of transition 'Sail'" in str(mends.outcome.error.__cause__)
    await NetOperations.launch(hold, "Tie")
    assert firable(hold, "Stow")


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", list(ExecutionMode))
async def test_a_run_goes_on_once_the_subnet_that_it_waits_for_is_let_go(mode: ExecutionMode):
    """A run of the harbour with ``Sail`` in flight launches nothing in the hold until it lands."""
    gate = threading.Event()

    def sail(hold: Net, order: int) -> None:
        assert gate.wait(10)

    hold = Harbour.hold()
    harbour = Harbour.harbour(hold, Harbour.sail(function=sail, inline=False))
    heard = listening(harbour, {"hold": hold})
    sails = await begun(harbour, "Sail")
    assert not hold.place("Hatch").tokens
    with pytest.raises(SubnetHeldError):
        NestedNets.put(hold, "Hatch", ["tea"])
    asyncio.get_running_loop().call_soon(gate.set)
    await Runner.run(RunContext(harbour, mode=mode))
    assert sails.outcome is not None and heard == ["Depot"]


# --- 7 to 9: what a transition that reads waits for ----------------------------------------------


def nested_in(inner: Net) -> Net:
    """A hold that carries ``inner`` in ``Boxes``, a place of nets, with nothing to do itself."""
    return NetOperations.build([
        Place("Boxes", Net, [inner], nested=True), Place("Hatch", str, port=True), Place("Quay", str, port=True),
    ], exposed=True)


@pytest.mark.asyncio
@pytest.mark.parametrize("inside", [False, True], ids=["the hold", "a net inside it"])
async def test_a_reading_transition_waits_for_a_firing_in_flight_in_the_subnet(inside: bool):
    held = Held("in flight")
    work = Harbour.hold(hatch=["tea", "silk"], stow=moving(held), inline=False, auto_concurrency=2)
    hold = nested_in(work) if inside else work
    harbour = Harbour.harbour(hold, Harbour.sail(), orders=2)
    stows = await begun(work, "Stow")
    assert waits(harbour)
    refusal = await refused(harbour, "Sail")
    assert (refusal.place, refusal.holder, refusal.firing) == ("Hold", "Stow", stows.id)
    assert "transition 'Sail', which reads the whole subnet of 'Hold', waits: a firing of transition 'Stow' is in flight in" in str(refusal), str(refusal)
    assert firable(work, "Stow")
    assert await NetOperations.fire(harbour) is None, "the hold is held still for Sail"
    assert Firable.holder(work) is not None and Firable.holder(hold) is not None
    with pytest.raises(NetHeldError):
        await NetOperations.fire(work, "Stow")
    waiting = NetOperations.waiting(harbour)
    assert isinstance(waiting, FreeTokenWaiting)
    below = (PathStep("Hold"), *((PathStep("Boxes", hold.place("Boxes").token_ids[0], ""),) if inside else ()))
    assert (waiting.token, waiting.use, waiting.holder.firing, waiting.holder.state, waiting.holder.path) == (
        THE_HOLD, "read", stows.id, "in_flight", below,
    )
    heard = listening(harbour, {"hold": work})
    await held.end(harbour, stows, harbour)
    assert firable(harbour)
    sails = await NetOperations.fire(harbour)
    assert sails is not None and heard == ["Depot"]


@pytest.mark.asyncio
@pytest.mark.parametrize("way", ["reserved", "between tries"])
@pytest.mark.parametrize("inside", [False, True], ids=["the hold", "a net inside it"])
async def test_a_reading_transition_waits_for_no_reserved_firing_and_no_wait_between_tries(way: str, inside: bool):
    held = Held(way)
    work = Harbour.hold(hatch=["tea"], stow=moving(held), **held.declares)
    harbour = Harbour.harbour(nested_in(work) if inside else work, Harbour.sail())
    stows = await begun(work, "Stow")
    assert firable(harbour)
    sails = await NetOperations.fire(harbour)
    assert sails is not None and sails.transition == "Sail" and sails.outcome is not None and sails.outcome.landed
    await held.end(work, stows, harbour)


USES: dict[str, tuple[Callable[[Held], Transition], str]] = {
    "puts a crate": (lambda held: Harbour.load(moving(held), **{"inline": False, **held.declares}), "Load"),
    "takes a crate": (lambda held: Transition("Lift", sinking(held), inputs=[Arcs.take("crate", QUAY)], **held.declares), "Lift"),
    "puts an amount": (lambda held: Transition(
        "Fill", sinking(held), inputs=[Arcs.take("crate", "Lorry")], outputs=[Arcs.output("fuel", FUEL, amount=2)], **held.declares,
    ), "Fill"),
    "takes an amount": (lambda held: Transition(
        "Drain", sinking(held), inputs=[Arcs.take("crate", "Lorry"), Arcs.take("fuel", FUEL, amount=2)], **held.declares,
    ), "Drain"),
}
FUEL = type(HATCH)("Hold", "Fuel")


@UNDER_WAY
@pytest.mark.asyncio
@pytest.mark.parametrize("uses", USES)
async def test_a_reading_transition_waits_for_a_firing_that_uses_a_port(way: str, uses: str):
    held = Held(way)
    transition, name = USES[uses][0](held), USES[uses][1]
    hold = Harbour.hold((), ["silk"], (), QuantitativePlace("Fuel", "whole", 5, port=True))
    harbour = Harbour.harbour(hold, Harbour.sail(), transition, lorry=["tea"])
    assert firable(harbour)
    uses_it = await begun(harbour, name)
    assert waits(harbour)
    refusal = await refused(harbour, "Sail")
    assert (refusal.holder, refusal.firing, refusal.between_tries) == (name, uses_it.id, way == "between tries")
    assert await NetOperations.fire(harbour) is None
    assert Firable.holder(hold) is None, "nothing is in flight in the hold"
    if way == "in flight":
        waiting = NetOperations.waiting(harbour)
        assert isinstance(waiting, FreeTokenWaiting) and (waiting.use, waiting.holder.state, waiting.holder.path) == ("read", "in_flight", ())
    await held.end(harbour, uses_it, harbour)
    assert firable(harbour)


# --- 10 to 14: beside other firings, and the subnet read by a firing that uses its ports ---------


@UNDER_WAY
@pytest.mark.asyncio
async def test_several_firings_read_one_subnet_at_the_same_time(way: str):
    first, second = Held(way), Held("in flight")
    hold = Harbour.hold(hatch=["tea"])
    harbour = Harbour.harbour(
        hold, Harbour.sail(function=sailing(first), **{"inline": False, **first.declares}),
        Harbour.sail(function=sailing(second), name="Inspect", inline=False), orders=2,
    )
    sails = await begun(harbour, "Sail")
    inspects = await begun(harbour, "Inspect")
    with pytest.raises(SubnetHeldError) as refusal:
        await NetOperations.fire(hold)
    assert [refusal.value.firing, *(each.firing for each in refusal.value.also)] == [sails.id, inspects.id]
    await second.end(harbour, inspects, harbour)
    with pytest.raises(SubnetHeldError):
        await NetOperations.fire(hold)
    await first.end(harbour, sails, harbour)
    assert await NetOperations.fire(hold) is not None


@UNDER_WAY
@pytest.mark.asyncio
async def test_a_reader_of_a_port_and_an_inhibitor_arc_go_on_beside_a_reader_of_the_subnet(way: str):
    held, looking = Held(way), Held("in flight")

    def look(crate: str) -> None:
        looking(crate)

    harbour = Harbour.harbour(
        Harbour.hold(quay=["silk"]), Harbour.sail(function=sailing(held), **{"inline": False, **held.declares}),
        Transition("Look", look, inputs=[Arcs.read("crate", QUAY)]),
        Transition("Wave", lambda order: None, inline=True, inputs=[Arcs.take("order", "Orders"), Arcs.inhibit("crates", HATCH)]), orders=3,
    )
    sails = await begun(harbour, "Sail")
    looks = await begun(harbour, "Look")
    waves = await NetOperations.fire(harbour, "Wave")
    assert waves is not None and waves.outcome is not None and waves.outcome.landed
    await held.end(harbour, sails, harbour)
    assert looks.outcome is None and firable(harbour), "Sail can go while Look is in flight"
    await looking.end(harbour, looks, harbour)


def unload(function: Any = None, filter: Any = QUIESCENT, **declared: Any) -> Transition:
    """``Unload`` reads the hold, takes a crate from ``Quay`` and puts it into ``Hatch``."""
    def moves(hold: Net, crate: str) -> str:
        return crate

    declared.setdefault("inline", True)
    return Transition("Unload", function or moves, inputs=[
        Arcs.read("hold", "Hold", filter=filter), Arcs.take("crate", QUAY),
    ], outputs=[Arcs.output("hatch", HATCH)], **declared)


@pytest.mark.asyncio
async def test_a_firing_can_read_the_subnet_and_use_its_ports():
    """The filter accepts the hold while a crate is on the quay, which ``Unload`` takes."""
    seen: list[list[str]] = []

    def moves(hold: Net, crate: str) -> str:
        seen.append(list(hold.place("Quay").tokens))
        return crate

    laden = Filters.function(lambda hold: len(hold.place("Quay").tokens) == 1, name="one crate on the quay")
    for filter in (laden, QUIESCENT):
        hold = Harbour.hold(quay=["silk"])
        harbour = Harbour.harbour(hold, unload(moves, filter=filter))
        firing = await NetOperations.fire(harbour)
        assert firing is not None and firing.transition == "Unload" and firing.outcome is not None and firing.outcome.landed
        assert [list(hold.place(name).tokens) for name in ("Hatch", "Quay")] == [["silk"], []]
    assert seen == [[], []]


@UNDER_WAY
@pytest.mark.asyncio
@pytest.mark.parametrize("first", ["Sail", "Unload"])
async def test_a_firing_that_uses_the_ports_waits_for_every_other_reader(way: str, first: str):
    held = Held(way)

    def moves(hold: Net, crate: str) -> str:
        return held(crate)

    declared = {"inline": False, **held.declares}
    harbour = Harbour.harbour(
        Harbour.hold(quay=["silk", "tea"]), Harbour.sail(function=sailing(held), **(declared if first == "Sail" else {})),
        unload(moves, filter=None, auto_concurrency=2, **(declared if first == "Unload" else {})),
    )
    assert TransitionStatuses.of(harbour, "Unload").enabling.enabling_degree == 1, "one firing of it waits for another"
    goes = await begun(harbour, first)
    for name in ("Unload", *(("Sail",) if first == "Unload" else ())):
        assert waits(harbour, name)
        refusal = await refused(harbour, name)
        assert (refusal.holder, refusal.firing) == (first, goes.id)
        said = {
            ("Sail", "Unload"): ("takes from and puts into a port of the subnet of 'Hold'", "reads it"),
            ("Unload", "Sail"): ("reads the whole subnet of 'Hold'", "takes from and puts into a port of it"),
            ("Unload", "Unload"): ("reads the whole subnet of 'Hold'", "takes from and puts into a port of it"),
        }[first, name]
        assert f"transition {name!r}, which {said[0]}, waits: firing {goes.id}" in str(refusal) and said[1] in str(refusal), str(refusal)
    await held.end(harbour, goes, harbour)
    assert firable(harbour, "Unload") and (first == "Sail" or firable(harbour, "Sail"))


@UNDER_WAY
@pytest.mark.asyncio
async def test_a_failed_firing_leaves_the_subnet_as_it_was(way: str):
    gate = threading.Event()

    def fails(hold: Net, crate: str) -> str:
        assert gate.wait(10)
        raise ValueError("the crane broke")

    declared: dict[str, Any] = {**Held(way).declares}
    hold = Harbour.hold(hatch=["tea"], quay=["silk", "rice"])
    harbour = Harbour.harbour(hold, unload(fails, filter=None, **{"inline": False, **declared}))
    if way != "in flight":
        gate.set()
    goes = await begun(harbour, "Unload")
    assert list(hold.place("Quay").tokens) == ["rice"] and await NetOperations.fire(harbour) is None
    gate.set()
    if way == "reserved":
        await NetOperations.launch(harbour, firing=goes.id)
    elif way == "between tries":
        NetOperations.advance(harbour, by=MINUTE)
    await NetOperations.wait(harbour, [goes])
    assert goes.outcome is not None and not goes.outcome.landed
    assert list(hold.place("Quay").tokens) == ["silk", "rice"] and list(hold.place("Hatch").tokens) == ["tea"]
    NetOperations.switch_off(harbour, "Unload")
    stows = await NetOperations.fire(harbour)
    assert stows is not None and stows.transition == "Stow" and list(hold.place("Crates").tokens) == ["tea"]


# --- 15 and 16: driven and encapsulated subnets, and what is refused as the net is built ----------


@pytest.mark.asyncio
@pytest.mark.parametrize("exposed", [False, True], ids=["encapsulated", "exposed"])
async def test_a_read_arc_on_a_driven_or_encapsulated_subnet(exposed: bool):
    """``Stow`` is enabled in a hold that only the program fires, so the hold is quiescent, but for a firing
    under way there. Once the hold is autonomous it is not."""
    held = Held("reserved")
    hold = NetOperations.build([
        Place("Hatch", str, ["tea", "silk"], port=True), Place("Crates", str),
        Transition("Stow", moving(held), inputs=[Arcs.take("crate", "Hatch")], outputs=[Arcs.output("crates", "Crates")], **held.declares),
    ], exposed=exposed)
    harbour = Harbour.harbour(hold, Harbour.sail(QUIESCENT), orders=3, autonomous=False, exposed=exposed)
    assert firable(harbour)
    sails = await NetOperations.fire(harbour)
    assert sails is not None and sails.transition == "Sail" and sails.outcome is not None and sails.outcome.landed
    stows = await begun(hold, "Stow")
    assert not TransitionStatuses.of(harbour, "Sail").enabling.enabled
    await NetOperations.cancel(hold, firing=stows.id)
    assert firable(harbour)
    harbour.place_named("Hold").autonomous = True
    assert not TransitionStatuses.of(harbour, "Sail").enabling.enabled
    harbour.place_named("Hold").autonomous = False
    assert firable(harbour)


def test_every_other_arc_on_a_subnet_place_must_name_a_port():
    """Every fault is told at once, in the order declared."""
    def handed(hold: Any) -> None:
        pass

    def listed(hold: list[Net]) -> None:
        pass

    def refusal(name: str) -> str:
        return (
            f"transition {name!r} has an arc on subnet place 'Hold', which holds no tokens of its own; an arc reaches it "
            f"through one of its ports, Port('Hold', port), and only a read arc can name the whole subnet"
        )

    colour = Filters.equal("colour", "red")
    with pytest.raises(ValueError) as refused:
        Harbour.harbour(
            Harbour.hold(),
            Transition("Take", handed, inputs=[Arcs.take("hold", "Hold")]),
            Transition("Inhibit", lambda order: None, inputs=[Arcs.take("order", "Orders"), Arcs.inhibit("hold", "Hold")]),
            Transition("Put", same, inputs=[Arcs.take("crate", "Lorry")], outputs=[Arcs.output("hold", "Hold")]),
            Transition("Number", listed, inputs=[Arcs.read("hold", "Hold", list_of=2)]),
            Transition("Survey", listed, inputs=[Arcs.read("hold", "Hold", list_of="all")]),
            Transition("Key", handed, inputs=[Arcs.read("hold", "Hold", filter=colour)]),
        )
    said = str(refused.value)
    whole = "reads the whole subnet of 'Hold', which is always one net, and declares list_of="
    told = [
        refusal("Take"), refusal("Inhibit"), refusal("Put"), f"input arc 'hold' of transition 'Number' {whole}2; leave that out",
        f"input arc 'hold' of transition 'Survey' {whole}'all'; leave that out",
        "input arc 'hold' of transition 'Key': filter 'equal' names key 'colour', which 'Hold' does not declare",
    ]
    at = [said.find(each) for each in told]
    assert -1 not in at and at == sorted(at), said


def test_an_argument_that_is_no_net_is_refused():
    def reads(hold: str) -> None:
        pass

    with pytest.raises(TypeError, match="argument 'hold' must be annotated Net"):
        Harbour.harbour(Harbour.hold(), Transition("Sail", reads, inputs=[Arcs.read("hold", "Hold")]))


# --- 17 and 18: what the net keeps ----------------------------------------------------------------


def heavy(crate: str) -> bool:
    return True


CHANGES: dict[str, tuple[Any, Callable[[Net], Any], bool, bool]] = {
    # Each with the filter of ``Sail``, what changes the hold, and whether ``Sail`` is enabled before and after.
    "a crate put at a port": (QUIESCENT, lambda net: NestedNets.put(net, HATCH, ["tea"]), True, False),
    "a crate taken from a port": (QUIESCENT, lambda net: NestedNets.take(net, QUAY), False, True),
    "a landing": (COMPLETED, lambda net: NetOperations.fire(net.subnet("Hold"), "Lift"), False, True),
    "a reservation": (QUIESCENT, lambda net: NetOperations.fire(net.subnet("Hold"), "Tie"), True, False),
    "a switch": (QUIESCENT, lambda net: NetOperations.switch_off(net.subnet("Hold"), "Lift"), False, True),
    "a parameter": (QUIESCENT, lambda net: NetParams.set(net.subnet("Hold"), "open", False), False, True),
    "a change further inside": (
        QUIESCENT, lambda net: NestedNets.put(net.subnet("Hold").place("Boxes").tokens[0], "Hatch", ["tea"]), True, False,
    ),
    "a reservation of a firing that puts at a port": (Filters.equal("completed", True), lambda net: NetOperations.fire(net, "Load"), True, False),
}


@pytest.mark.parametrize("checks", [False, True], ids=["", "with the kept answers checked"])
@pytest.mark.parametrize("change", CHANGES)
def test_a_kept_answer_misses_no_change_in_a_subnet_that_is_read(change: str, checks: bool):
    filter, changes, before, after = CHANGES[change]

    def lifts(crate: str) -> str:
        return crate

    busy = change in ("a crate taken from a port", "a landing", "a switch", "a parameter")
    box = Harbour.hold()
    hold = Harbour.hold(
        (), ["silk"] if busy else (), ["tea"] * (2 if change == "a landing" else 3),
        Place("Boxes", Net, [box], nested=True), Place("Ropes", int, [1]),
        Transition("Lift", lifts, inline=True, inputs=[Arcs.take("crate", "Quay")], outputs=[Arcs.output("crates", "Crates")],
                   guard=Guards.function(lambda open: open, name="is open")),
        Transition("Tie", lambda rope: None, inline=True, waits_for_launch=True, inputs=[Arcs.take("rope", "Ropes")]),
        criteria=(*STOWED, CompletionCriterion("Hatch", at_most=0)), params={"open": True},
    )
    if change != "a reservation":
        NetOperations.switch_off(hold, "Tie")
    harbour = Harbour.harbour(hold, Harbour.sail(filter), Harbour.load(waits_for_launch=True), lorry=["tea"], autonomous=change != "a reservation")
    NetOperations.check_kept_answers(harbour, checks)

    async def main() -> None:
        assert TransitionStatuses.of(harbour, "Sail").enabling.enabled is before
        found = changes(harbour)
        if asyncio.iscoroutine(found):
            await found
        assert TransitionStatuses.of(harbour, "Sail").enabling.enabled is after

    asyncio.run(main())


async def functions_returned(net: Net) -> None:
    """Every function that a cancel abandoned has returned, and the net has been told so."""
    records = AbandonedFunctions.in_tree(net)
    if records:
        await AbandonedFunctions._until_one_returns(records)
        await NetOperations.catch_up(net)


@UNDER_WAY
@pytest.mark.asyncio
@pytest.mark.parametrize("checks", [False, True], ids=["", "with the kept answers checked"])
@pytest.mark.parametrize("ends", ["lands", "is cancelled"])
async def test_a_kept_wait_ends_with_the_firing_waited_for(way: str, ends: str, checks: bool):
    """``Sail`` waits for ``Load``, and then ``Load`` for ``Sail``. A step, which asks for each transition once
    before its launches, launches only one of them."""
    loads, sails = Held(way), Held(way)
    harbour = Harbour.harbour(
        Harbour.hold(), Harbour.load(moving(loads), **{"inline": False, **loads.declares}),
        Harbour.sail(function=sailing(sails), **{"inline": False, **sails.declares}), lorry=["tea"],
    )
    NetOperations.check_kept_answers(harbour, checks)
    [first] = await NetOperations.step(harbour)
    assert first.transition == "Load" and waits(harbour, "Sail")
    if ends == "lands":
        await loads.end(harbour, first, harbour)
        assert firable(harbour, "Sail")
        second = await begun(harbour, "Sail")
        NestedNets.put(harbour, "Lorry", ["silk"])
        assert waits(harbour, "Load")
        await sails.end(harbour, second, harbour)
    else:
        await NetOperations.cancel_in_flight(harbour)
        loads.gate.set()
        await functions_returned(harbour)
        assert firable(harbour, "Sail")
        second = await begun(harbour, "Sail")
        assert waits(harbour, "Load")
        await NetOperations.cancel_in_flight(harbour)
        sails.gate.set()
        await functions_returned(harbour)
    assert firable(harbour, "Load")


@pytest.mark.parametrize("filter", [None, Filters.function(lambda hold: True, name="any hold")], ids=["no filter", "a designer's"])
def test_a_net_that_reads_no_subnet_works_out_no_key(filter: Any):
    """The guard and the filter of the hold are asked nothing on account of a key that no arc reads."""
    asked: list[str] = []

    def hold() -> Net:
        return Harbour.hold(
            ["tea"], (), (), CompletionCriterion("Hatch", at_most=0, filter=Filters.function(lambda crate: asked.append("filter") is None, name="counts")),
            guard=Guards.function(lambda crate: asked.append("guard") is None, name="asks"),
        )

    without = Harbour.harbour(hold(), Harbour.load(), lorry=["silk"], autonomous=False)
    reading = Harbour.harbour(hold(), Harbour.sail(filter), autonomous=False)

    async def main() -> None:
        for net, name in ((without, "Load"), (reading, "Sail")):
            assert firable(net, name) and NetOperations.waiting(net) is None
            firing = await NetOperations.fire(net)
            assert firing is not None and firing.transition == name
            assert await NetOperations.fire(net) is None

    asyncio.run(main())
    assert asked == []


# --- 19: a guard, a binding function and a reach beside the arc ------------------------------------


def test_a_reach_and_a_binding_function_beside_a_read_subnet():
    """``Tally`` reads the hold and takes as many slips as it has crates. Its guard asks for the hold too, and
    its function puts one into the van that it took."""
    seen: list[tuple[str, Net]] = []

    def share(hold: Net, slips: Candidates[int]) -> dict[str, Any]:
        seen.append(("binding", hold))
        return {"slips": list(slips)[:len(hold.place("Crates").tokens)]}

    def laden(hold: Net) -> bool:
        seen.append(("guard", hold))
        return bool(hold.place("Crates").tokens)

    def tally(hold: Net, slips: list[int], van: Net) -> PassOn[Net]:
        seen.append(("function", hold))
        NestedNets.put(van, "Slips", [sum(slips)])
        return PassOn(van)

    van = NetOperations.build([Place("Slips", int, port=True)])
    hold = Harbour.hold(crates=["tea", "silk"])
    harbour = Harbour.harbour(
        hold, Place("Slips", int, [1, 2, 4]), Place("Vans", Net, [van], nested=True),
        Transition("Tally", tally, inline=True, guard=Guards.function(laden), binding_function=BindingFunctions.function(share), inputs=[
            Arcs.read("hold", "Hold"), Arcs.take("slips", "Slips", list_of="all"), Arcs.take("van", "Vans", reaches=["Slips"]),
        ], outputs=[Arcs.output("van", "Vans", passes_on="van")]),
    )
    firing = asyncio.run(NetOperations.fire(harbour, "Tally"))
    assert firing is not None and firing.outcome is not None and firing.outcome.landed
    assert list(van.place("Slips").tokens) == [3] and list(harbour.place("Slips").tokens) == [4]
    assert {who for who, _hold in seen} == {"binding", "guard", "function"} and all(read is hold for _who, read in seen)


# --- 20 and 21: the wire, a save and the drawing ---------------------------------------------------


@petri_net(name="harbour")
def harbour_of_the_wire() -> Net:
    return Harbour.harbour(
        Templates.build("hold"), Harbour.sail(COMPLETED, waits_for_launch=True, name="Sail"),
        Harbour.sail(name="Inspect", waits_for_launch=True, place="Permits"), Place("Permits", int, [1]), Harbour.load(), lorry=["tea"],
    )


@pytest.mark.asyncio
async def test_the_wire_and_a_save_beside_a_subnet_that_is_read(registered: None):
    h = Harness(harbour_of_the_wire)
    await h.loaded("harbour")
    state = result(await h.send("get_state"))
    arcs = [arc for arc in state["topology"]["arcs"] if arc["transition"] == "Sail" and arc["place"] == "Hold"]
    assert arcs == [{
        "name": "hold", "place": "Hold", "transition": "Sail", "direction": "in", "does": "read",
        "filter": {"function": "equal", "key": "completed", "value": True},
    }]
    answer = result(await h.send("fire", {"transition": "Sail"}))
    assert answer["reserved"] == [{"firing": 1, "transition": "Sail"}]
    state = result(await h.send("get_state"))
    load = state["transitions"]["Load"]
    assert load["waiting_for_free_token"] is True and load["enabling_degree"] == 0
    [reserved] = state["transitions"]["Sail"]["reserved"]
    assert [(token["arc"], token["place"]) for token in reserved["tokens"]] == [("order", "Orders")], "a subnet is no token"
    hold = {"path": [{"place": "Hold"}]}
    inner = result(await h.send("get_state", hold))
    assert "held_by" not in inner, "as for a firing at a port"
    refused = (await h.send("inject", {**hold, "place": "Hatch", "token": "tar"}))[-1]["error"]
    assert refused["code"] == "held_by_firing" and "firing 1 of transition 'Sail', which reads the whole subnet, is reserved" in refused["message"]
    refused = (await h.send("fire", {"transition": "Load"}))[-1]["error"]
    assert refused["code"] == "tokens_being_read" and "firing 1 of transition 'Sail', reserved, reads it" in refused["message"]


@petri_net(name="a harbour of a driven hold")
def driven_harbour() -> Net:
    return Harbour.harbour(
        Templates.build("hold"), Harbour.sail(COMPLETED), Harbour.sail(QUIESCENT, name="Inspect"),
        Harbour.load(waits_for_launch=True), lorry=["tea"], autonomous=False,
    )


@pytest.mark.asyncio
async def test_the_wire_tells_how_a_transition_that_reads_a_subnet_stands(registered: None):
    """The hold has 3 crates, and nothing is under way there. A firing that is to put at its port, and its end,
    each send an ``enabled`` line of the transitions that read the hold."""
    h = Harness(driven_harbour)
    await h.loaded("a harbour of a driven hold")

    async def told(method: str, **params: Any) -> dict[str, tuple[int, bool]]:
        lines = [line["params"]["transitions"] for line in await h.send(method, params) if line.get("method") == "enabled"]
        return {
            name: (each["enabling_degree"], each["waiting_for_free_token"]) for line in lines for name, each in line.items() if name != "Load"
        }

    state = result(await h.send("get_state"))["transitions"]
    assert [state[name]["enabling_degree"] for name in ("Sail", "Inspect")] == [1, 1]
    assert await told("fire", transition="Load") == {"Sail": (0, True), "Inspect": (0, True)}
    waiting = result(await h.send("get_state"))["waiting"]
    assert waiting["kind"] == "launch", "the reservation is waited for first"
    assert await told("cancel", transition="Load") == {"Sail": (1, False), "Inspect": (1, False)}


@pytest.fixture
def registered() -> Iterator[None]:
    Templates.register("harbour", harbour_of_the_wire)
    Templates.register("hold", lambda: Harbour.hold(quay=["silk"], crates=["tea"] * 3))
    yield
    Templates.forget("harbour")
    Templates.forget("hold")


@pytest.mark.asyncio
async def test_a_save_beside_a_subnet_that_is_read_is_as_for_a_firing_at_a_port(registered: None):
    """The save holds the order that the firing took where it was. The restored net and a copy hold no
    firing, so nothing there is held, and a load of the hold waits until the firing has ended."""
    harbour = Templates.build("harbour")
    hold = harbour.subnet("Hold")
    assert hold is not None
    fresh = NetJson.save(harbour)["marking"]
    sails = await begun(harbour, "Sail")
    assert NetJson.save(harbour)["marking"] == fresh
    for other in (NetJson.restore(NetJson.save(harbour)), copy.deepcopy(harbour)):
        assert firable(other) and firable(other, "Load") and list(other.place("Orders").tokens) == [0]
        again = await begun(other, "Sail")
        assert waits(other, "Load") and not waits(harbour, "Inspect") and again.transition == "Sail"
        with pytest.raises(SubnetHeldError):
            NestedNets.put(other, HATCH, ["tar"])
    with pytest.raises(SubnetHeldError):
        NetJson.load_into(hold, NetJson.save(hold))
    await NetOperations.cancel(harbour, firing=sails.id)
    NetJson.load_into(hold, NetJson.save(hold))


def test_a_drawing_ends_the_arc_at_the_head_of_the_subnet():
    harbour = Harbour.harbour(Harbour.hold(), Harbour.sail(QUIESCENT), Harbour.load())
    node, edge = RustworkxToGraphviz.activation_coloured_attr_functions(harbour)
    graph = RustworkxGraph.from_net(harbour)
    [hold] = [each for each in graph.nodes() if isinstance(each, SubnetPlace)]
    assert node(hold)["label"].startswith("{<whole> Hold")
    arcs = {(arc.transition, arc.place): edge(arc) for arc in graph.edges()}
    assert arcs["Sail", "Hold"]["tailport"] == "whole" and arcs["Load", HATCH]["headport"] == "port0"
    without = Harbour.harbour(Harbour.hold(), Harbour.load())
    node, _edge = RustworkxToGraphviz.activation_coloured_attr_functions(without)
    assert node(without.place_named("Hold"))["label"].startswith("{Hold")
    [simple] = [
        SimpleGraphvizVisualization.flow_node_attr_fn(each, read_whole=frozenset(("Hold",))) for each in graph.nodes()
        if isinstance(each, SubnetPlace)
    ]
    assert simple["label"].startswith("{<whole> Hold")


@pytest.mark.asyncio
async def test_the_summary_of_a_run_says_who_waits_for_the_subnet():
    held = Held("reserved")
    harbour = Harbour.harbour(
        Harbour.hold(), Harbour.sail(function=sailing(held), **held.declares), Harbour.load(), lorry=["tea"],
    )
    sails = await begun(harbour, "Sail")
    summary = await Runner.run(RunContext(harbour))
    [load] = [each for each in summary.waits_for if each.transition == "Load"]
    [by] = load.held_back_by
    assert (by.kind, by.token, by.use, by.holder and by.holder.firing) == ("token", THE_HOLD, "change", sails.id)
    assert load.words.startswith("transition 'Load', which puts into a port of the subnet of 'Hold', waits: firing 1 of transition 'Sail'")


# --- beside the shared cases -----------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("way", ["in flight", "reserved"])
async def test_the_hold_goes_on_for_a_launched_firing_at_a_port_and_not_for_one_reserved(way: str):
    """``Sail`` waits for ``Stow``, in flight in the hold, which is held still for it. ``Stow`` lands while
    ``Load`` is under way, for which ``Sail`` then waits. The next step ends the hold where only a request
    could end that wait (``rules/nets-inside-nets.md`` 21)."""
    stowing, loading = Held("in flight"), Held(way)
    hold = Harbour.hold(hatch=["tea"], stow=moving(stowing), inline=False)
    harbour = Harbour.harbour(hold, Harbour.sail(), Harbour.load(moving(loading), **{"inline": False, **loading.declares}), lorry=["silk"])
    stows = await begun(hold, "Stow")
    loads = await begun(harbour, "Load")
    assert await NetOperations.step(harbour) == [] and Firable.holder(hold) is not None
    await stowing.end(harbour, stows, harbour)
    assert await NetOperations.step(harbour) == []
    assert (Firable.holder(hold) is not None) is (way == "in flight")
    await loading.end(harbour, loads, harbour)
    [sails] = await NetOperations.step(harbour)
    assert sails.transition == "Sail" and Firable.holder(hold) is None


@UNDER_WAY
@pytest.mark.asyncio
async def test_a_batch_transition_that_reads_a_subnet_waits_as_any_other(way: str):
    held = Held(way)
    taken: list[int] = []

    def sail(hold: Net, orders: list[int]) -> None:
        taken.extend(orders)

    batch = Harbour.harbour(
        Harbour.hold(), Harbour.load(moving(held), **{"inline": False, **held.declares}),
        Transition("Sail", sail, inline=True, batch=True, batch_at_most=2, inputs=[
            Arcs.read("hold", "Hold"), Arcs.take("orders", "Orders", list_of=1),
        ]), lorry=["tea"], orders=3,
    )
    loads = await begun(batch, "Load")
    assert waits(batch)
    await held.end(batch, loads, batch)
    sails = await NetOperations.fire(batch, "Sail")
    assert sails is not None and sails.outcome is not None and sails.outcome.landed and taken == [0, 1]


@pytest.mark.asyncio
async def test_a_deadline_in_the_hold_waits_for_the_firing_that_reads_it_whole():
    """``Look``, which only reads at the quay, began before ``Sail``. A deadline in the hold would not wait for it."""
    looking, held = Held("in flight"), Held("in flight")

    def look(crate: str) -> None:
        looking(crate)

    def mend(tear: int) -> None:
        raise ValueError("the thread broke")

    hold = Harbour.hold(
        (), ["silk"], (), Place("Tears", int, [1]),
        Transition("Mend", mend, inline=True, tries=2, wait_between_tries=Timings.after(5 * MINUTE), net_time_deadline=Timings.after(HALF),
                   inputs=[Arcs.take("tear", "Tears")]),
    )
    harbour = Harbour.harbour(
        hold, Harbour.sail(function=sailing(held), inline=False), Transition("Look", look, inputs=[Arcs.read("crate", QUAY)]),
    )
    mends = await begun(hold, "Mend")
    looks = await begun(harbour, "Look")
    sails = await begun(harbour, "Sail")
    NetOperations.advance(harbour, by=HALF)
    waiting = NetOperations.waiting(harbour)
    assert isinstance(waiting, ClockWaiting) and waiting.what == "deadline" and waiting.holder is not None
    assert waiting.holder.transition == "Sail"
    await held.end(harbour, sails, harbour)
    await NetOperations.catch_up(harbour)
    assert mends.outcome is not None and mends.outcome.kind == "deadline_passed", "Look goes on and holds no deadline up"
    await looking.end(harbour, looks, harbour)


@pytest.mark.asyncio
async def test_a_cancel_of_everything_ends_the_firings_of_a_subnet_that_is_read_once_it_is_let_go():
    """As in a net that a token carries, which a firing reads (``rules/firing.md`` 23)."""
    def nets() -> tuple[Net, Net, Net]:
        def tied() -> Net:
            return NetOperations.build([
                Place("Ropes", int, [1]),
                Transition("Tie", lambda rope: None, inline=True, waits_for_launch=True, inputs=[Arcs.take("rope", "Ropes")]),
            ], exposed=True)

        def reads(hold: Net) -> None:
            pass

        hold, ship = tied(), tied()
        return NetOperations.build([
            SubnetPlace("Hold", hold), Transition("Sail", reads, inline=True, waits_for_launch=True, inputs=[Arcs.read("hold", "Hold")]),
        ], exposed=True), NetOperations.build([
            Place("Ships", Net, [ship], nested=True),
            Transition("Sail", reads, inline=True, waits_for_launch=True, inputs=[Arcs.read("hold", "Ships")]),
        ], exposed=True), hold

    told: list[list[tuple[str, bool]]] = []
    in_a_subnet, in_a_place, hold = nets()
    for net, inner in ((in_a_subnet, hold), (in_a_place, in_a_place.place("Ships").tokens[0])):
        await begun(inner, "Tie")
        await begun(net, "Sail")
        ended = await NetOperations.cancel_in_flight(net)
        await NetOperations.catch_up(net)
        told.append([(firing.transition, firing.ended) for firing in ended])
        assert list(inner.place("Ropes").tokens) == [1] and NetOperations.firings_reserved(inner) == ()
    assert told[0] == told[1]


@pytest.mark.asyncio
async def test_a_filter_for_nothing_in_flight_inside_waits_for_the_work_in_the_subnet():
    """The transition is then not enabled, and holds nothing still."""
    held = Held("in flight")
    hold = Harbour.hold(hatch=["tea"], stow=moving(held), inline=False)
    harbour = Harbour.harbour(hold, Harbour.sail(Filters.nothing_in_flight_inside()))
    stows = await begun(hold, "Stow")
    status = TransitionStatuses.of(harbour, "Sail")
    work = status.waiting_for_work_inside
    assert not status.enabling.enabled and work is not None
    assert (work.token, work.holder.firing, work.holder.path) == (THE_HOLD, stows.id, (PathStep("Hold"),))
    with pytest.raises(NotEnabledError) as refusal:
        await NetOperations.fire(harbour, "Sail")
    assert "it waits for work in the subnet of 'Hold' to end: a firing of transition 'Stow' is in flight in net" in str(refusal.value)
    await held.end(harbour, stows, harbour)
    assert firable(harbour)


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", list(ExecutionMode))
async def test_a_timed_transition_is_noted_as_the_subnet_that_it_reads_changes(mode: ExecutionMode):
    """``Sail`` is due a minute after the hold has come to rest, which it does at its last crate."""
    hold = Harbour.hold(hatch=["tea"], timing=Timings.after(HALF))
    harbour = Harbour.harbour(hold, Harbour.sail(QUIESCENT, timing=Timings.after(MINUTE)))
    waiting = NetOperations.waiting(harbour)
    assert isinstance(waiting, ClockWaiting) and waiting.transition == "Stow"
    await Runner.run(RunContext(harbour, mode=mode), until=NINE + MINUTE)
    waiting = NetOperations.waiting(harbour)
    assert isinstance(waiting, ClockWaiting) and (waiting.transition, waiting.at) == ("Sail", NINE + HALF + MINUTE)
    await Runner.run(RunContext(harbour, mode=mode), until=NINE + 2 * MINUTE)
    assert not harbour.place("Orders").tokens


@pytest.mark.asyncio
@pytest.mark.parametrize("act", ["a press", "a parameter", "a fire by name"])
async def test_a_transition_function_of_another_tree_is_refused_in_the_same_words(act: str):
    held, met = Held("reserved"), []
    work = worker()
    harbour = Harbour.harbour(work, Harbour.sail(function=sailing(held), **held.declares))
    sails = await begun(harbour, "Sail")

    async def tries(order: int) -> None:
        with pytest.raises(SubnetHeldError) as refusal:
            await called(ACTS[act], work)
        met.append(str(refusal.value))

    other = NetOperations.build([Place("Orders", int, [1]), Transition("Try", tries, inputs=[Arcs.take("order", "Orders")])])
    await NetOperations.fire(other, "Try", wait=True)
    assert len(met) == 1 and f"firing {sails.id} of transition 'Sail', which reads the whole subnet, is reserved" in met[0]


def test_a_copy_and_a_pickle_read_their_own_subnet():
    harbour = Harbour.harbour(Harbour.hold(crates=["tea"] * 3), Transition("Sail", reads_a_hold, inline=True, inputs=[
        Arcs.read("hold", "Hold", filter=COMPLETED), Arcs.take("order", "Orders"),
    ]))
    for other in (copy.deepcopy(harbour), copy.copy(harbour), pickle.loads(pickle.dumps(harbour))):
        assert firable(other) and firable(harbour)
        NetOperations.maps(other)
        NestedNets.take(other.subnet("Hold"), "Crates")
        assert not firable(other) and firable(harbour), "each reads its own"


def reads_a_hold(hold: Net, order: int) -> None:
    pass
