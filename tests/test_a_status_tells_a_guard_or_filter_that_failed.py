"""A guard or a filter that raises as a transition's enabling is worked out is told
in its status, ``enabling_failed``, and never raised from a status, one or the
whole listing. Where it raised before a binding was found, the transition is not
enabled, not firable, holds nothing back and is held back by nothing
(``TransitionStatus``), and a fire, a step and a run still raise the function's
error; where it raised as why a place's limit holds the transition back was worked
out, the status and a named fire's refusal, which ask why, tell it, and a choice,
which does not, goes on; where it raised as the enabling degree was counted, the
transition is enabled with the firings counted before it, firable as for its binding
(``tests/test_a_transition_with_a_lawful_binding_is_enabled_though_its_enabling_degree_failed.py``).
The status read keeps what the function raised for its piece of work, so what needs
that answer there raises the same error without asking again, and the next piece of
work asks again the call that failed alone: what the
other calls answered stands (``rules/nets-and-tokens.md`` 13, 14).
On the wire a state and ``enabled`` carry ``enabling_failed: true`` while it holds
(PROTOCOL.md §5.2, §7.2)."""

import pytest

from petritype import (
    Arcs, Counts, Enabling, Filters, Firable, FiringCounts, Guards, Net, NetOperations, Outranker, Place, RunContext,
    Runner, Transition, TransitionStatus, TransitionStatuses, petri_net,
)
from petritype.core.firings import Launching
from petritype.core.net_components import PlaceLimits, ThreadLimits
from tests.test_runner_owner import Harness, result

pytestmark = pytest.mark.asyncio

WHERE = ("guard", "filter", "filter_over_all", "inhibitor_filter")


class Broken:
    """Functions that record each call, and raise where the test says."""

    def __init__(self, where: str, raises_from: int = 1) -> None:
        self.where = where
        self.raises_from = raises_from
        self.asked: list[str] = []
        self.error = RuntimeError(f"the {where} fails")

    def guard(self, x: int) -> bool:
        self.asked.append(f"guard({x})")
        if self.where == "guard" and x >= self.raises_from:
            raise self.error
        return True

    def filter(self, token: int) -> bool:
        self.asked.append(f"filter({token})")
        if self.where == "filter" and token >= self.raises_from:
            raise self.error
        return True

    def over_all(self, tokens: list[int]) -> list[int]:
        self.asked.append(f"over_all({tokens})")
        if self.where == "filter_over_all":
            raise self.error
        return tokens

    def inhibitor(self, token: int) -> bool:
        self.asked.append(f"inhibitor({token})")
        if self.where == "inhibitor_filter":
            raise self.error
        return False

    def box_filter(self, box: Net) -> bool:
        self.asked.append(f"box_filter({box.place('Slot').tokens})")
        return True

    def box_guard(self, box: Net) -> bool:
        self.asked.append(f"box_guard({box.place('Slot').tokens})")
        if self.where == "box_guard":
            raise self.error
        return True


def keep(x: int, bin: list[int]) -> int:
    return x


def lower(y: int) -> int:
    return y


def pack(box: Net) -> int:
    return 1


def net_of(broken: Broken, high: float = 5.0, auto_concurrency: int = 1) -> Net:
    """``High``, of priority ``high``, takes ``x`` from ``P``, with a guard and a filter,
    an arc that takes all from ``Bin`` and an inhibitor arc on ``Stop``, each of which
    may raise as ``broken`` says; ``Low``, of priority 0, takes from ``R`` and asks no
    designer's function."""
    return NetOperations.build([
        Place("P", int, [1, 2]), Place("Bin", int, [3]), Place("Stop", int, [9]), Place("Q", int),
        Place("R", int, [7]), Place("S", int),
        Transition(
            "High", keep, inline=True, priority=high, auto_concurrency=auto_concurrency,
            guard=Guards.function(broken.guard, name="guard"),
            inputs=[
                Arcs.take("x", "P", filter=Filters.function(broken.filter, name="filter")),
                Arcs.take("bin", "Bin", list_of="all", filter=Filters.over_all(broken.over_all, name="over_all")),
                Arcs.inhibit("stop", "Stop", filter=Filters.function(broken.inhibitor, name="inhibitor")),
            ],
            outputs=[Arcs.output("y", "Q")],
        ),
        Transition("Low", lower, inline=True, inputs=[Arcs.take("y", "R")], outputs=[Arcs.output("z", "S")]),
    ], exposed=True)


def packing(broken: Broken) -> Net:
    """``High``, of priority 5, takes a box whose ``Slot`` is full, to put a token
    there, with a filter and a guard; ``Low`` as in ``net_of``. The search for a
    launch asks the filter and passes the box over for the room it lacks, so that the
    guard is asked only by the search without the limits, for what holds ``High``
    back."""
    box = NetOperations.build([Place("Slot", int, [1], capacity=1)], exposed=True)
    return NetOperations.build([
        Place("Boxes", Net, [box], nested=True), Place("Packed", int), Place("R", int, [7]), Place("S", int),
        Transition(
            "High", pack, inline=True, priority=5, guard=Guards.function(broken.box_guard, name="box_guard"),
            inputs=[Arcs.take("box", "Boxes", reaches=[Arcs.reach("Slot", count=1)],
                              filter=Filters.function(broken.box_filter, name="box_filter"))],
            outputs=[Arcs.output("y", "Packed")],
        ),
        Transition("Low", lower, inline=True, inputs=[Arcs.take("y", "R")], outputs=[Arcs.output("z", "S")]),
    ], exposed=True)


# Each stage of the working out at which a guard or a filter may fail: the search for a
# launch, at the oldest token; the enabling degree, at the token after the one the
# first binding takes; and what a place's limit holds the transition back by, which
# searches without the limits (``packing``).
STAGES = [
    *(("search", where) for where in WHERE),
    ("degree", "guard"), ("degree", "filter"), ("limit", "box_guard"),
]


def failing_at(stage: str, where: str) -> tuple[Broken, Net]:
    """A net whose ``High`` fails at ``stage`` of its working out, by ``where``."""
    if stage == "limit":
        broken = Broken(where)
        return broken, packing(broken)
    broken = Broken(where, raises_from=2 if stage == "degree" else 1)
    return broken, net_of(broken, auto_concurrency=2 if stage == "degree" else 1)


FAILED = TransitionStatus(enabling=Enabling(), enabling_failed=True)
# ``High`` where the count of its enabling degree met the failure: enabled with token 1, one firing counted.
COUNT_STOPPED = TransitionStatus(
    enabling=Enabling(enabled=True, enabling_degree=1), priority=5.0, firable=True, enabling_failed=True,
)


@pytest.mark.parametrize("where", WHERE)
async def test_a_listing_tells_the_failure_raises_nothing_and_holds_nothing_back(where: str):
    net = net_of(Broken(where))
    statuses = TransitionStatuses.of_net(net)
    assert statuses["High"] == FAILED
    assert statuses["Low"].firable and statuses["Low"].outranked_by is None, "held back by nothing that failed"
    assert not statuses["Low"].enabling_failed


@pytest.mark.parametrize("where", WHERE)
async def test_a_status_of_one_tells_the_failure_and_raises_nothing(where: str):
    assert TransitionStatuses.of(net_of(Broken(where)), "High") == FAILED
    low = TransitionStatuses.of(net_of(Broken(where)), "Low")
    assert low.firable and low.outranked_by is None and not low.enabling_failed, "asks High, which failed"


async def test_a_function_that_raises_as_the_enabling_degree_is_worked_out_is_told_so_too():
    """The guard passes the oldest token and raises on the next, which only the
    enabling degree asks of: the transition is enabled with the one firing counted
    before the failure, firable, and marked."""
    broken = Broken("guard", raises_from=2)
    net = net_of(broken, auto_concurrency=2)
    assert TransitionStatuses.of_net(net)["High"] == COUNT_STOPPED
    assert broken.asked == ["inhibitor(9)", "filter(1)", "guard(1)", "over_all([3])", "filter(2)", "guard(2)"]
    assert TransitionStatuses.of(net_of(Broken("guard", raises_from=2), auto_concurrency=2), "High") == COUNT_STOPPED


@pytest.mark.parametrize(("stage", "where"), STAGES, ids=[f"{stage}-{where}" for stage, where in STAGES])
async def test_the_status_of_one_transition_is_its_entry_in_the_listing_whatever_stage_failed(stage: str, where: str):
    """``Low``'s status asks of ``High``, whose priority is above its own, what holds
    ``Low`` back: where ``High`` failed before a binding was found, it holds ``Low``
    back in neither; where the count of its enabling degree met the failure, it is
    firable with its binding and holds ``Low`` back in both."""
    listing = TransitionStatuses.of_net(failing_at(stage, where)[1])
    if stage == "degree":
        assert listing["High"] == COUNT_STOPPED
        assert not listing["Low"].firable and listing["Low"].outranked_by == Outranker(transition="High", priority=5.0)
    else:
        assert listing["High"] == FAILED
        assert listing["Low"].firable and listing["Low"].outranked_by is None
    for name in ("High", "Low"):
        assert TransitionStatuses.of(failing_at(stage, where)[1], name) == listing[name], name


@pytest.mark.counts_calls
async def test_the_status_of_a_lower_transition_asks_the_binding_of_one_above_it_and_not_its_enabling_degree():
    """``High`` holds ``Low`` back with its binding whatever its enabling degree's count
    meets, so ``Low``'s status asks nothing of token 2."""
    broken = Broken("guard", raises_from=2)
    low = TransitionStatuses.of(net_of(broken, auto_concurrency=2), "Low")
    assert not low.firable and low.outranked_by == Outranker(transition="High", priority=5.0)
    assert broken.asked == ["inhibitor(9)", "filter(1)", "guard(1)", "over_all([3])"]


async def test_a_transition_that_succeeds_says_nothing_failed():
    statuses = TransitionStatuses.of_net(net_of(Broken("none")))
    assert statuses["High"].firable and not statuses["High"].enabling_failed
    assert statuses["Low"].outranked_by is not None


@pytest.mark.parametrize("where", WHERE)
async def test_a_fire_a_step_and_a_run_still_raise_the_function_s_error(where: str):
    for act in (
        lambda net: NetOperations.fire(net),
        lambda net: NetOperations.fire(net, "High"),
        lambda net: NetOperations.step(net),
        lambda net: Runner.run(RunContext(net=net)),
    ):
        broken = Broken(where)
        net = net_of(broken)
        assert TransitionStatuses.of_net(net)["High"].enabling_failed
        with pytest.raises(RuntimeError) as raised:
            await act(net)
        assert raised.value is broken.error
        assert FiringCounts.by_transition(net) == {"High": Counts(), "Low": Counts()}, "nothing fired"
        assert (net.place("Q").tokens, net.place("S").tokens) == ([], []), "nothing landed"


@pytest.mark.counts_calls
@pytest.mark.parametrize(("raises_from", "again"), [(1, ["guard(1)"]), (2, ["guard(2)"])])
async def test_a_choice_in_the_piece_of_work_of_the_status_asks_nothing_again(raises_from: int, again: list[str]):
    """Within the piece of work of the listing, a choice raises what the search for a
    binding raised without asking again, or, where the count of the enabling degree
    met the failure, offers ``High`` with its binding, asking nothing. The next piece
    of work asks again the call that failed alone: the guard of token 1 where the
    search failed, and of token 2 where the enabling degree failed."""
    broken = Broken("guard", raises_from=raises_from)
    net = net_of(broken, auto_concurrency=raises_from)
    assert TransitionStatuses.of_net(net)["High"].enabling_failed
    asked = list(broken.asked)
    if raises_from == 1:
        with pytest.raises(RuntimeError) as raised:
            Firable._offer(net)  # within the piece of work the listing began
        assert raised.value is broken.error
    else:
        assert [transition.name for transition in Firable._offer(net).offered] == ["High"]
    assert broken.asked == asked, "kept, not asked again"
    assert TransitionStatuses.of_net(net)["High"].enabling_failed
    assert broken.asked[len(asked):] == again, "the next piece of work"


# After a later stage failed, by stage and function: what the first piece of work asks;
# and what the next asks once the function no longer fails, which goes on from the
# call that failed, ``over_all([])`` for the bin the first firing found would empty.
LATER = {
    ("degree", "guard"): (
        ["inhibitor(9)", "filter(1)", "guard(1)", "over_all([3])", "filter(2)", "guard(2)"],
        ["guard(2)", "over_all([])"],
    ),
    ("degree", "filter"): (
        ["inhibitor(9)", "filter(1)", "guard(1)", "over_all([3])", "filter(2)"],
        ["filter(2)", "guard(2)", "over_all([])"],
    ),
    ("limit", "box_guard"): (["box_filter([1])", "box_guard([1])"], ["box_guard([1])"]),
}


@pytest.mark.counts_calls
@pytest.mark.parametrize(("stage", "where"), list(LATER), ids=[f"{stage}-{where}" for stage, where in LATER])
async def test_after_a_later_stage_failed_the_next_piece_of_work_asks_again_only_what_failed(stage: str, where: str):
    """What the stages before the one that failed asked, and what that stage asked
    before the call that failed, stands: the next piece of work asks the call that
    failed alone, however often it fails, and once it answers goes on from there."""
    first, after = LATER[(stage, where)]
    failed = first[-1]
    told = COUNT_STOPPED if stage == "degree" else FAILED
    broken, net = failing_at(stage, where)
    assert TransitionStatuses.of_net(net)["High"] == told
    assert broken.asked == first
    for _ in range(2):
        broken.asked.clear()
        assert TransitionStatuses.of_net(net)["High"] == told
        assert broken.asked == [failed]
    broken.where = "none"  # it no longer fails
    broken.asked.clear()
    high = TransitionStatuses.of_net(net)["High"]
    assert broken.asked == after
    assert (high.enabling.enabling_degree, high.held_back is not None) == ((2, False) if stage == "degree" else (0, True))
    broken.asked.clear()
    assert TransitionStatuses.of_net(net)["High"] == high and broken.asked == [], "kept"


WHY = ["box_filter([1])", "box_guard([1])"]  # the search for a launch; then the one that says why


def listed(net: Net) -> list[str]:
    """What a listing's piece of work tells: ``High`` failed, ``Low`` firable."""
    statuses = TransitionStatuses.of_net(net)
    assert statuses["High"] == FAILED and statuses["Low"].firable
    return ["High", "Low"]


@pytest.mark.counts_calls
async def test_a_choice_in_the_piece_of_work_of_a_listing_is_not_ended_by_a_failure_of_why():
    """A choice never asks why a limit holds ``High`` back: whether it can fire was
    answered before the guard failed. In the listing's own piece of work the choice
    offers ``Low`` and launches it, asking nothing, while who asks why there again
    meets the failure, not asked again."""
    broken = Broken("box_guard")
    net = packing(broken)
    listed(net)
    assert broken.asked == WHY
    assert [transition.name for transition in Firable._offer(net).offered] == ["Low"]
    with pytest.raises(RuntimeError) as raised:
        PlaceLimits.why_held_back(net, net.transition_named("High"), NetOperations.maps(net))
    assert raised.value is broken.error
    # As a run's round chooses in the reading its fuse's check began.
    flight = Launching.own_choice(net, ThreadLimits.of_net(net), begun=[net])
    assert flight is not None and flight.transition.name == "Low"
    assert broken.asked == WHY, "nothing asked again"


@pytest.mark.counts_calls
@pytest.mark.parametrize("act", ["fire", "step", "run"])
@pytest.mark.parametrize("listing_first", [True, False], ids=["listing_first", "act_first"])
async def test_a_choice_and_a_listing_in_turn_ask_only_what_each_needs(act: str, listing_first: bool):
    """The choice asks the filter alone, and a listing the guard too, whichever comes
    first; the choice fires ``Low`` in either order."""
    broken = Broken("box_guard")
    net = packing(broken)

    async def choose() -> None:
        if act == "fire":
            assert await NetOperations.fire(net) is not None
        elif act == "step":
            assert [firing.transition for firing in await NetOperations.step(net)] == ["Low"]
        else:
            await Runner.run(RunContext(net=net))
        assert FiringCounts.by_transition(net)["Low"].landed == 1

    if listing_first:
        listed(net)
        assert broken.asked == WHY
        await choose()
        assert broken.asked == WHY, "the choice asks nothing"
    else:
        await choose()
        assert broken.asked == WHY[:1], "the choice asks the search alone"
    assert TransitionStatuses.of_net(net)["High"] == FAILED
    assert broken.asked == [*WHY, *(WHY[1:] if listing_first else [])], "the listing asks why"


@pytest.mark.counts_calls
async def test_a_named_fire_s_refusal_that_says_why_meets_the_failure():
    """A fire of ``High`` by name asks why it is refused, and so raises the guard's
    error, the next as well, asking that call alone; a fire of ``Low`` by name meets
    nothing of it."""
    broken = Broken("box_guard")
    net = packing(broken)
    for asked in (WHY, WHY[1:]):
        broken.asked.clear()
        with pytest.raises(RuntimeError) as raised:
            await NetOperations.fire(net, "High")
        assert raised.value is broken.error and broken.asked == asked
    broken.asked.clear()
    assert await NetOperations.fire(net, "Low") is not None
    assert broken.asked == []


async def test_a_net_inside_tells_its_own_failure():
    broken = Broken("filter")
    outer = NetOperations.build([Place("Units", Net, [net_of(broken)], nested=True)], exposed=True)
    inner = outer.place_named("Units").tokens[0]
    assert TransitionStatuses.of_net(inner)["High"] == FAILED
    assert not any(status.enabling_failed for status in TransitionStatuses.of_net(outer).values())


# --- on the wire ---------------------------------------------------------------------------


def moody_net(mood: str = "fine") -> Net:
    """``Act`` takes from ``In`` where its guard, which fails in a bad mood, lets it."""

    def by_mood(x: int, mood: str) -> bool:
        if mood == "bad":
            raise ValueError("a bad mood")
        return True

    return NetOperations.build([
        Place("In", int, [1]), Place("Out", int),
        Transition("Act", lambda x: x, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")],
                   guard=Guards.function(by_mood, name="by_mood")),
    ], params={"mood": mood})


async def test_a_state_and_an_enabled_line_tell_a_guard_that_starts_failing_and_stops():
    @petri_net(name="moody")
    def moody(mood: str = "fine") -> Net:
        return moody_net(mood)

    h = Harness(moody)
    await h.loaded("moody")
    assert "enabling_failed" not in result(await h.send("get_state"))["transitions"]["Act"]
    lines = await h.send("set_param", {"param": "mood", "value": "bad"})
    [enabled] = [line for line in lines if line.get("method") == "enabled"]
    assert enabled["params"]["transitions"]["Act"] == {
        "enabling_degree": 0, "waiting_for_free_token": False, "firable": False, "waiting_for_thread": False,
        "enabling_failed": True,
    }
    act = result(await h.send("get_state"))["transitions"]["Act"]
    assert (act["enabled"], act["firable"], act["enabling_failed"]) == (False, False, True)
    assert "priority" not in act and "priority_failed" not in act
    stepped = await h.send("step")
    assert stepped[-1]["error"]["code"] == "net_function_failed" and "a bad mood" in stepped[-1]["error"]["message"]
    lines = await h.send("set_param", {"param": "mood", "value": "fine"})
    [enabled] = [line for line in lines if line.get("method") == "enabled"]
    assert "enabling_failed" not in enabled["params"]["transitions"]["Act"]
    assert enabled["params"]["transitions"]["Act"]["firable"] is True


async def test_an_enabled_line_tells_a_failure_alone_where_nothing_else_changed():
    """``Act`` is not enabled whether its guard says no or raises: ``enabled`` still
    tells the change."""

    @petri_net(name="refusing")
    def refusing(mood: str = "no") -> Net:
        def by_mood(x: int, mood: str) -> bool:
            if mood == "bad":
                raise ValueError("a bad mood")
            return False

        return NetOperations.build([
            Place("In", int, [1]), Place("Out", int),
            Transition("Act", lambda x: x, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")],
                       guard=Guards.function(by_mood, name="by_mood")),
        ], params={"mood": mood})

    h = Harness(refusing)
    await h.loaded("refusing")
    lines = await h.send("set_param", {"param": "mood", "value": "bad"})
    [enabled] = [line for line in lines if line.get("method") == "enabled"]
    assert enabled["params"]["transitions"]["Act"]["enabling_failed"] is True
