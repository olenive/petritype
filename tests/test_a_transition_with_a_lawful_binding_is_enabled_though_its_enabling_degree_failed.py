"""A transition whose search finds a lawful first binding is enabled, though a guard,
a filter or its binding function fails as its enabling degree is counted: its status
shows it enabled and firable as it would be for that binding, its enabling degree the
firings counted before the failure, and ``enabling_failed``, or ``binding_failed``
where its binding function failed, beside it, saying the count stopped at a failure.
A fire that takes the lawful binding fires it and asks nothing of the tokens it does
not take; the next call, which asks of the token the function fails for, raises.
Where no lawful binding is found before the failure, the transition is not enabled,
with the mark, and a fire raises (``rules/enabling.md`` 7). On the wire a state and
``enabled`` carry ``firable: true`` and the degree beside the mark (PROTOCOL.md §5.2,
§7.2). Every transition function is inline, and each designer's function records its
call."""

from typing import Any, Callable, Optional

import pytest

from petritype import (
    Arcs, BindingFunctions, Candidates, Counts, Enabling, EnablingDegrees, ExecutionMode, Firable, FiringCounts, Guards,
    Net, NetOperations, Outranker, Place, RunContext, Runner, Transition, TransitionStatus, TransitionStatuses,
    petri_net,
)
from tests.test_runner_owner import Harness, result

pytestmark = pytest.mark.asyncio


def ship(parcel: int) -> int:
    return parcel


def ship_with_crates(parcel: int, crates: list[int]) -> int:
    return parcel


def idle(x: int) -> int:
    return x


def harbour(
    calls: list[str], fails: str = "guard", fails_for: int = 2, strict: bool = True,
    still: Callable[[], bool] = lambda: True,
) -> Net:
    """``Ship``, of priority 5 and auto-concurrency 2, takes a parcel from ``Dock``,
    holding 1 and 2, where its guard ``inspect`` lets it; with ``fails`` ``binding``
    it also takes crates from ``Crates``, holding 10 and 20, which its binding function
    ``load`` decides, the oldest candidate. ``inspect``, or ``load``, raises for parcel
    ``fails_for`` while the parameter ``strict`` holds and ``still`` says so, and
    passes every other.
    ``Idle``, of priority 0, takes from ``Bench`` and asks no designer's function."""

    def inspect(parcel: int, strict: bool) -> bool:
        calls.append(f"inspect({parcel})")
        if fails == "guard" and strict and still() and parcel == fails_for:
            raise RuntimeError(f"parcel {parcel} cannot be inspected")
        return True

    def load(parcel: int, crates: Candidates[int], strict: bool) -> Optional[dict[str, list[int]]]:
        calls.append(f"load({parcel}, {list(crates)})")
        if strict and still() and parcel == fails_for:
            raise RuntimeError(f"parcel {parcel} cannot be loaded")
        return {"crates": list(crates)[:1]}

    binding = fails == "binding"
    inputs = [Arcs.take("parcel", "Dock")]
    if binding:
        inputs.append(Arcs.take("crates", "Crates", list_of="all"))
    return NetOperations.build([
        Place("Dock", int, [1, 2]), Place("Crates", int, [10, 20]), Place("Shipped", int), Place("Bench", int, [7]),
        Place("Done", int),
        Transition(
            "Ship", ship_with_crates if binding else ship, inline=True, priority=5, auto_concurrency=2,
            guard=None if binding else Guards.function(inspect),
            binding_function=BindingFunctions.function(load) if binding else None,
            inputs=inputs, outputs=[Arcs.output("out", "Shipped")],
        ),
        Transition("Idle", idle, inline=True, inputs=[Arcs.take("x", "Bench")], outputs=[Arcs.output("y", "Done")]),
    ], params={"strict": strict})


FAILS = ("guard", "binding")
# What the listing asks, by what fails: the first binding, then the count of a second firing.
COUNTED = {"guard": ["inspect(1)", "inspect(2)"], "binding": ["load(1, [10, 20])", "load(2, [20])"]}
WORDS = {"guard": "parcel 2 cannot be inspected", "binding": "parcel 2 cannot be loaded"}


def counted_to_a_failure(fails: str) -> TransitionStatus:
    """``Ship``'s status: enabled and firable for parcel 1, one firing counted before
    the failure, the mark of what failed beside it."""
    return TransitionStatus(
        enabling=Enabling(enabled=True, enabling_degree=1), priority=5.0, firable=True,
        enabling_failed=fails == "guard", binding_failed=fails == "binding",
    )


@pytest.mark.counts_calls
@pytest.mark.parametrize("fails", FAILS)
async def test_the_status_shows_it_enabled_and_firable_with_the_firings_counted_before_the_failure(fails: str):
    calls: list[str] = []
    statuses = TransitionStatuses.of_net(harbour(calls, fails))
    assert calls == COUNTED[fails]
    assert statuses["Ship"] == counted_to_a_failure(fails)
    idle_status = statuses["Idle"]
    assert idle_status.enabling.enabled and not idle_status.firable
    assert idle_status.outranked_by == Outranker(transition="Ship", priority=5.0), "Ship holds lower ones back"


@pytest.mark.counts_calls
@pytest.mark.parametrize("fails", FAILS)
async def test_the_status_of_one_transition_is_its_entry_in_the_listing(fails: str):
    """On a net of its own and on the net listed, in the next piece of work. The status
    of ``Idle`` asks ``Ship`` its binding and priority, which hold ``Idle`` back, and
    not its enabling degree, which changes nothing there."""
    calls: list[str] = []
    net = harbour(calls, fails)
    listing = TransitionStatuses.of_net(net)
    for name in ("Ship", "Idle"):
        assert TransitionStatuses.of(harbour([], fails), name) == listing[name], name
        assert TransitionStatuses.of(net, name) == listing[name], name
    calls.clear()
    assert TransitionStatuses.of(harbour(calls, fails), "Idle") == listing["Idle"]
    assert calls == COUNTED[fails][:1], "the first binding alone"


@pytest.mark.counts_calls
@pytest.mark.parametrize("fails", FAILS)
async def test_a_call_that_asks_for_the_enabling_degree_meets_the_failure(fails: str):
    """``EnablingDegrees.with_binding`` asks for the enabling degree itself, so it
    meets what stops the count, which a status tells beside it."""
    calls: list[str] = []
    net = harbour(calls, fails)
    with pytest.raises(RuntimeError) as raised:
        EnablingDegrees.with_binding(net, net.transitions[0])
    assert str(raised.value) == WORDS[fails] and calls == COUNTED[fails]


@pytest.mark.counts_calls
@pytest.mark.parametrize("named", [False, True], ids=["unnamed", "named"])
@pytest.mark.parametrize("fails", FAILS)
async def test_a_fire_takes_the_lawful_binding_and_the_next_call_meets_the_failure(fails: str, named: bool):
    """In the piece of work of the listing, the choice offers ``Ship`` with parcel 1,
    asking nothing; a fire in the next takes parcel 1 and asks nothing of parcel 2; the
    fire after it asks of parcel 2 and raises."""
    calls: list[str] = []
    net = harbour(calls, fails)
    assert TransitionStatuses.of_net(net)["Ship"] == counted_to_a_failure(fails)
    calls.clear()
    offer = Firable._offer(net)  # within the piece of work the listing began
    assert [transition.name for transition in offer.offered] == ["Ship"] and calls == []
    fired = await NetOperations.fire(net, "Ship" if named else None)
    assert fired is not None and fired.transition == "Ship" and calls == [], "parcel 2 is not asked of"
    assert (list(net.place("Dock").tokens), list(net.place("Shipped").tokens)) == ([2], [1])
    with pytest.raises(RuntimeError) as raised:
        await NetOperations.fire(net, "Ship" if named else None)
    assert str(raised.value) == WORDS[fails]
    assert calls == COUNTED[fails][1:], "the call for parcel 2, the one the fire would take"
    assert FiringCounts.by_transition(net)["Ship"] == Counts(reserved=1, launched=1, landed=1)


@pytest.mark.counts_calls
@pytest.mark.parametrize("fails", FAILS)
async def test_a_step_launches_the_lawful_binding_and_meets_the_failure_at_the_next_firing(fails: str):
    """A step after the listing launches ``Ship`` with parcel 1, asking nothing, then
    looks for the next firing its auto-concurrency allows, asks of parcel 2 and raises,
    what it launched staying in flight until the next call lands it
    (``rules/firing.md`` 22)."""
    calls: list[str] = []
    net = harbour(calls, fails)
    TransitionStatuses.of_net(net)
    calls.clear()
    with pytest.raises(RuntimeError) as raised:
        await NetOperations.step(net)
    assert str(raised.value) == WORDS[fails] and calls == COUNTED[fails][1:]
    assert net.in_flight == {"Ship"} and list(net.place("Dock").tokens) == [2]
    await NetOperations.catch_up(net)
    assert list(net.place("Shipped").tokens) == [1]


@pytest.mark.counts_calls
@pytest.mark.parametrize("mode", [ExecutionMode.SEQUENTIAL, ExecutionMode.CONCURRENT])
@pytest.mark.parametrize("fails", FAILS)
async def test_a_run_fires_the_lawful_binding_and_ends_with_the_failure(fails: str, mode: ExecutionMode):
    """A run after the listing fires ``Ship`` with parcel 1 and ends as a failed firing
    ends it, raising the error, as it meets the failure: one at a time in the round
    after, which asks of parcel 2 for its first binding; concurrently in the same
    round, whose step looks for a second firing. Either way parcel 1 has landed and
    nothing else fired."""
    calls: list[str] = []
    net = harbour(calls, fails)
    TransitionStatuses.of_net(net)
    calls.clear()
    with pytest.raises(RuntimeError) as raised:
        await Runner.run(RunContext(net=net, mode=mode))
    assert str(raised.value) == WORDS[fails] and calls == COUNTED[fails][1:]
    assert (list(net.place("Dock").tokens), list(net.place("Shipped").tokens)) == ([2], [1])
    assert FiringCounts.by_transition(net) == {"Ship": Counts(reserved=1, launched=1, landed=1), "Idle": Counts()}


@pytest.mark.counts_calls
@pytest.mark.parametrize("fails", FAILS)
async def test_with_no_lawful_binding_before_the_failure_it_is_not_enabled_and_a_fire_raises(fails: str):
    calls: list[str] = []
    net = harbour(calls, fails, fails_for=1)
    statuses = TransitionStatuses.of_net(net)
    assert statuses["Ship"] == TransitionStatus(
        enabling_failed=fails == "guard", binding_failed=fails == "binding",
    )
    assert statuses["Idle"].firable and statuses["Idle"].outranked_by is None
    assert calls == ["inspect(1)" if fails == "guard" else "load(1, [10, 20])"]
    with pytest.raises(RuntimeError, match="parcel 1 cannot be"):
        await NetOperations.fire(net)
    assert FiringCounts.by_transition(net) == {"Ship": Counts(), "Idle": Counts()}


@pytest.mark.parametrize("fails", FAILS)
async def test_the_check_of_what_a_net_keeps_agrees_with_a_count_made_again_from_what_stood(fails: str):
    """A net that checks what it keeps passes over a count that stopped at a failure,
    which a count afresh would stop at too, and finds the degree counted again from
    the answers that stood, once the call that failed answers, the one a count afresh
    gives: each reading below would raise ``KeptAnswerError`` were it otherwise."""
    failing = [True]
    net = harbour([], fails, still=lambda: failing[0])
    NetOperations.check_kept_answers(net)
    assert TransitionStatuses.of_net(net)["Ship"] == counted_to_a_failure(fails)
    assert TransitionStatuses.of(net, "Ship") == counted_to_a_failure(fails)
    failing[0] = False
    ship = TransitionStatuses.of_net(net)["Ship"]
    assert ship.enabling == Enabling(enabled=True, enabling_degree=2) and ship.firable
    assert not (ship.enabling_failed or ship.binding_failed)
    assert TransitionStatuses.of(net, "Ship") == ship


# --- on the wire ---------------------------------------------------------------------------


@pytest.mark.parametrize("fails", FAILS)
async def test_a_state_and_an_enabled_line_tell_it_firable_with_its_degree_and_the_mark(fails: str):
    @petri_net(name="harbour")
    def factory(strict: bool = False) -> Net:
        return harbour([], fails, strict=strict)

    mark = "enabling_failed" if fails == "guard" else "binding_failed"
    h = Harness(factory)
    await h.loaded("harbour")
    told: dict[str, Any] = result(await h.send("get_state"))["transitions"]["Ship"]
    assert (told["enabling_degree"], told["firable"], mark in told) == (2, True, False)
    lines = await h.send("set_param", {"param": "strict", "value": True})
    [enabled] = [line for line in lines if line.get("method") == "enabled"]
    assert enabled["params"]["transitions"]["Ship"] == {
        "enabling_degree": 1, "waiting_for_free_token": False, "firable": True, "waiting_for_thread": False,
        mark: True,
    }
    told = result(await h.send("get_state"))["transitions"]["Ship"]
    assert (told["enabled"], told["enabling_degree"], told["firable"], told[mark]) == (True, 1, True, True)
    assert told["priority"] == 5.0
