"""A guard or a filter that raises as a transition's enabling is worked out is told
in its status, ``enabling_failed``, and never raised from a status, one or the
whole listing: the transition is not enabled, not firable, holds nothing back and
is held back by nothing (``TransitionStatus``). A fire, a step and a run still raise
the function's error. The status read keeps what the function raised for its piece
of work, so a choice in that piece of work raises the same error without asking
again, and the next piece of work asks afresh (``rules/nets-and-tokens.md`` 13, 14).
On the wire a state and ``enabled`` carry ``enabling_failed: true`` while it holds
(PROTOCOL.md §5.2, §7.2)."""

import pytest

from petritype import (
    Arcs, Enabling, Filters, Firable, Guards, NestedNets, Net, NetOperations, Place, RunContext, Runner, Transition,
    TransitionStatus, TransitionStatuses, petri_net,
)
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


def keep(x: int, bin: list[int]) -> int:
    return x


def lower(y: int) -> int:
    return y


def net_of(broken: Broken, high: float = 5.0, auto_concurrency: int = 1, keeps: int = 0) -> Net:
    """``High``, of priority ``high``, takes ``x`` from ``P``, which keeps ``keeps``,
    with a guard and a filter, an arc that takes all from ``Bin`` and an inhibitor arc
    on ``Stop``, each of which may raise as ``broken`` says; ``Low``, of priority 0,
    takes from ``R`` and asks no designer's function."""
    return NetOperations.build([
        Place("P", int, [1, 2], minimum=keeps), Place("Bin", int, [3]), Place("Stop", int, [9]), Place("Q", int),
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


FAILED = TransitionStatus(enabling=Enabling(), enabling_failed=True)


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
    enabling degree asks of: the transition is not enabled either."""
    broken = Broken("guard", raises_from=2)
    net = net_of(broken, auto_concurrency=2)
    assert TransitionStatuses.of_net(net)["High"] == FAILED
    assert broken.asked == ["inhibitor(9)", "filter(1)", "guard(1)", "over_all([3])", "filter(2)", "guard(2)"]
    assert TransitionStatuses.of(net_of(Broken("guard", raises_from=2), auto_concurrency=2), "High") == FAILED


# Each stage of the working out at which a guard or a filter may fail, with what makes it
# fail there: the search for a launch, at the oldest token; the enabling degree, at the
# token after the one the first binding takes; and what a place's limit holds it back
# by, which searches without the limits, ``P`` keeping 2.
STAGES = [
    *(("search", where, 1, {}) for where in WHERE),
    *(("degree", where, 2, {"auto_concurrency": 2}) for where in ("guard", "filter")),
    *(("limit", where, 1, {"keeps": 2}) for where in ("guard", "filter")),
]


@pytest.mark.parametrize(
    ("stage", "where", "raises_from", "options"), STAGES, ids=[f"{stage}-{where}" for stage, where, _r, _o in STAGES],
)
async def test_the_status_of_one_transition_is_its_entry_in_the_listing_whatever_stage_failed(
    stage: str, where: str, raises_from: int, options: dict,
):
    """``Low``'s status asks of ``High``, whose priority is above its own, every stage
    the listing asks: ``High`` failed, and holds ``Low`` back in neither."""
    listing = TransitionStatuses.of_net(net_of(Broken(where, raises_from), **options))
    assert listing["High"] == FAILED
    assert listing["Low"].firable and listing["Low"].outranked_by is None
    for name in ("High", "Low"):
        assert TransitionStatuses.of(net_of(Broken(where, raises_from), **options), name) == listing[name], name


@pytest.mark.counts_calls
async def test_the_status_of_a_lower_transition_asks_the_enabling_degree_of_one_above_it_once():
    broken = Broken("guard", raises_from=2)
    assert TransitionStatuses.of(net_of(broken, auto_concurrency=2), "Low").firable
    assert broken.asked == ["inhibitor(9)", "filter(1)", "guard(1)", "over_all([3])", "filter(2)", "guard(2)"]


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
        assert NestedNets.token_count(net) == 5, "nothing fired"


@pytest.mark.counts_calls
@pytest.mark.parametrize("raises_from", [1, 2])
async def test_a_choice_in_the_piece_of_work_of_the_status_raises_what_it_kept_without_asking(raises_from: int):
    broken = Broken("guard", raises_from=raises_from)
    net = net_of(broken, auto_concurrency=raises_from)
    assert TransitionStatuses.of_net(net)["High"].enabling_failed
    asked = list(broken.asked)
    with pytest.raises(RuntimeError) as raised:
        Firable._offer(net)  # within the piece of work the listing began
    assert raised.value is broken.error and broken.asked == asked, "kept, not asked again"
    assert TransitionStatuses.of_net(net)["High"].enabling_failed
    assert broken.asked == asked * 2, "the next piece of work asks afresh"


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
