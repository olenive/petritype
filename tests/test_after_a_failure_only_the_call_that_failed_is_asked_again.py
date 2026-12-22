"""After a designer's function fails as a transition's binding is searched for, or as
its priority is asked, the answers the other calls gave stand, kept as they would be
had nothing failed: the next piece of work asks again the call that failed alone, a
failure being no answer. Within one piece of work nothing is asked twice. A
transition that reads external state is asked everything afresh in each piece of work
(``rules/nets-and-tokens.md`` 14). Each function records its call, and every
transition function is inline. The twin of the Rust library's test of the same name,
with its nets and its lists."""

from datetime import datetime, timedelta, timezone
from typing import Callable, Optional

import pytest

from petritype import (
    Arcs, BindingFunctions, Candidates, Clock, ExternalState, Filters, Guards, Net, NetOperations, Place,
    Priorities, Timings, Transition, TransitionStatuses,
)

pytestmark = pytest.mark.asyncio

NINE = datetime(2026, 12, 12, 9, 0, tzinfo=timezone.utc)


class Bench:
    """A net with a function that fails, the transition it belongs to, the record of
    its calls, the words it fails with, and whether its guard still fails, where the
    test may stop it."""

    def __init__(self, failing: str, words: str) -> None:
        self.failing = failing
        self.words = words
        self.calls: list[str] = []
        self.still_failing = True
        self.net: Optional[Net] = None

    def record(self, name: str, *handed: object) -> None:
        self.calls.append(f"{name}({', '.join(str(each) for each in handed)})")

    def take(self) -> list[str]:
        """The calls recorded since the last take."""
        taken, self.calls = self.calls, []
        return taken


def load(x: int, b: list[int]) -> None:
    return None


def filter_then_guard(declared: str = "plain") -> Bench:
    """``T`` takes ``x`` from ``P``, holding 1 and 2, through its filter, which refuses
    1, and its guard, which fails: the filter answers for two tokens before the guard
    is asked. ``declared``: ``plain``; ``external``, it reads external state; or
    ``timed``, so it is noted enabled as its net is built, outside any piece of work."""
    bench = Bench("T", "the guard fails")

    def wanted(x: int) -> bool:
        bench.record("filter", x)
        return x != 1

    def fits(x: int) -> bool:
        bench.record("guard", x)
        raise RuntimeError("the guard fails")

    bench.net = NetOperations.build([
        Place("P", int, [1, 2]),
        Transition(
            "T", lambda x: None, inline=True, inputs=[Arcs.take("x", "P", filter=Filters.function(wanted))],
            guard=Guards.function(fits),
            reads_external_state=ExternalState() if declared == "external" else None,
            timing=Timings.after(timedelta(seconds=30)) if declared == "timed" else None,
        ),
    ], clock=Clock.simulated(NINE))
    return bench


def guard_on_the_second_choice() -> Bench:
    """``T`` takes ``x`` from ``P``, holding 1 and 2, through its filter, which accepts
    both, and its guard, which refuses 1 and, while the bench says it still fails,
    fails of 2, else passes it: the second choice of the search."""
    bench = Bench("T", "the guard fails")

    def wanted(x: int) -> bool:
        bench.record("filter", x)
        return True

    def fits(x: int) -> bool:
        bench.record("guard", x)
        if x == 2 and bench.still_failing:
            raise RuntimeError("the guard fails")
        return x == 2

    bench.net = NetOperations.build([
        Place("P", int, [1, 2]),
        Transition(
            "T", lambda x: None, inline=True, inputs=[Arcs.take("x", "P", filter=Filters.function(wanted))],
            guard=Guards.function(fits),
        ),
    ])
    return bench


def binding_after_filters() -> Bench:
    """``T`` takes ``x`` from ``P``, holding 1, through its filter, and every token of
    ``B``, holding 10 and 20, through a filter of its own, which its binding function
    ``bind`` decides, handed ``x`` and those candidates; ``bind`` fails."""
    bench = Bench("T", "the binding function fails")

    def wanted(x: int) -> bool:
        bench.record("filter", x)
        return True

    def binned(token: int) -> bool:
        bench.record("filter", token)
        return True

    def bind(x: int, b: Candidates[int]) -> Optional[dict[str, list[int]]]:
        bench.record("bind", x, list(b))
        raise RuntimeError("the binding function fails")

    bench.net = NetOperations.build([
        Place("P", int, [1]), Place("B", int, [10, 20]),
        Transition(
            "T", load, inline=True, binding_function=BindingFunctions.function(bind),
            inputs=[
                Arcs.take("x", "P", filter=Filters.function(wanted)),
                Arcs.take("b", "B", list_of="all", filter=Filters.function(binned)),
            ],
        ),
    ])
    return bench


def priority_after_two_searches() -> Bench:
    """``A`` takes from ``P``, holding 1, through its filter, and is ranked by a
    priority function; ``B`` takes from ``R``, holding 5, through its filter and its
    guard, and its priority function fails. ``A`` is declared first, so its search and
    its priority, and ``B``'s search, answer before ``B``'s priority is asked."""
    bench = Bench("B", "the priority fails")

    def wanted(x: int) -> bool:
        bench.record("filter", x)
        return True

    def rank(x: int) -> float:
        bench.record("priority", x)
        return 0.0

    def kept(y: int) -> bool:
        bench.record("filter", y)
        return True

    def fits(y: int) -> bool:
        bench.record("guard", y)
        return True

    def urgency(y: int) -> float:
        bench.record("priority", y)
        raise RuntimeError("the priority fails")

    bench.net = NetOperations.build([
        Place("P", int, [1]), Place("R", int, [5]),
        Transition(
            "A", lambda x: None, inline=True, inputs=[Arcs.take("x", "P", filter=Filters.function(wanted))],
            priority=Priorities.function(rank),
        ),
        Transition(
            "B", lambda y: None, inline=True, inputs=[Arcs.take("y", "R", filter=Filters.function(kept))],
            guard=Guards.function(fits), priority=Priorities.function(urgency),
        ),
    ])
    return bench


def net_of(bench: Bench) -> Net:
    assert bench.net is not None
    return bench.net


async def act(bench: Bench, act: str) -> None:
    """``act`` on ``bench``, one piece of work: a listing of every transition's status
    tells the failure, and an unnamed fire raises its error."""
    if act == "listing":
        status = TransitionStatuses.of_net(net_of(bench))[bench.failing]
        assert status.enabling_failed or status.binding_failed or status.priority_failed, (act, status)
    else:
        assert act == "fire", act
        with pytest.raises(RuntimeError) as raised:
            await NetOperations.fire(net_of(bench))
        assert str(raised.value) == bench.words, act


# A case: what fails, the bench, the calls of the first piece of work, and of each
# after it, which asks again the call that failed alone.
CASES: list[tuple[str, Callable[[], Bench], list[str], list[str]]] = [
    (
        "a guard fails after a filter answered for two tokens", filter_then_guard,
        ["filter(1)", "filter(2)", "guard(2)"],  # the search; the filter refuses 1, so 2 is asked
        ["guard(2)"],  # the call that failed; the filter's answers stand
    ),
    (
        "a guard fails on the second choice after answering for the first", guard_on_the_second_choice,
        ["filter(1)", "guard(1)", "filter(2)", "guard(2)"],  # the search; the guard refuses 1, so 2 is asked
        ["guard(2)"],  # the call that failed; the answers for 1 and the filter's for 2 stand
    ),
    (
        "a binding function fails after the filters answered", binding_after_filters,
        ["filter(1)", "filter(10)", "filter(20)", "bind(1, [10, 20])"],  # the filters of x and of b, a token each
        ["bind(1, [10, 20])"],  # the call that failed; the filters' answers stand
    ),
    (
        "a priority function fails after two searches answered", priority_after_two_searches,
        [
            "filter(1)", "priority(1)",  # A's search and its priority
            "filter(5)", "guard(5)", "priority(5)",  # B's search and its priority
        ],
        ["priority(5)"],  # the call that failed; both searches and A's priority stand
    ),
]
IDS = [case for case, _bench, _first, _second in CASES]
ORDERS = [("listing", "listing"), ("fire", "fire"), ("listing", "fire")]


@pytest.mark.counts_calls
@pytest.mark.parametrize(("one", "other"), ORDERS, ids=[f"{one}-{other}" for one, other in ORDERS])
@pytest.mark.parametrize(("case", "bench_of", "first", "second"), CASES, ids=IDS)
async def test_the_next_piece_of_work_asks_again_the_call_that_failed_alone(
    case: str, bench_of: Callable[[], Bench], first: list[str], second: list[str], one: str, other: str,
):
    """The first piece of work asks each function once and meets the failure; the
    second, a listing or a fire alike, asks again the call that failed alone, and
    meets it again."""
    bench = bench_of()
    await act(bench, one)
    assert bench.take() == first, "the first"
    await act(bench, other)
    assert bench.take() == second, "the second"


@pytest.mark.counts_calls
@pytest.mark.parametrize(("case", "bench_of", "first", "second"), CASES, ids=IDS)
async def test_the_same_net_read_twice_then_fired_asks_the_call_that_failed_in_each(
    case: str, bench_of: Callable[[], Bench], first: list[str], second: list[str],
):
    """The same net read twice, by a listing and by the status of the transition
    alone, which is its entry in the listing, then fired, which ends with the failure,
    and listed again: each piece of work after the first asks the call that failed,
    and only it."""
    bench = bench_of()
    net = net_of(bench)
    listed = TransitionStatuses.of_net(net)[bench.failing]
    assert bench.take() == first, "the listing"
    assert TransitionStatuses.of(net, bench.failing) == listed, "the status alone is its entry"
    assert bench.take() == second, "the status alone"
    await act(bench, "fire")
    assert bench.take() == second, "the fire"
    assert TransitionStatuses.of_net(net)[bench.failing] == listed, "told as before"
    assert bench.take() == second, "the next listing"


@pytest.mark.counts_calls
async def test_once_the_call_that_failed_answers_the_search_goes_on_from_what_stands():
    """Once the call that failed answers, the search goes on from the answers that
    stand and finds its binding, which is kept: the piece of work after asks nothing,
    and a fire takes the token the search found."""
    bench = guard_on_the_second_choice()
    net = net_of(bench)
    await act(bench, "listing")
    bench.take()
    bench.still_failing = False
    answered = TransitionStatuses.of_net(net)["T"]
    assert bench.take() == ["guard(2)"], "the call that failed, which passes 2 now"
    assert answered.enabling.enabled and answered.firable, answered
    assert TransitionStatuses.of_net(net)["T"] == answered, "kept"
    assert bench.take() == [], "kept"
    assert await NetOperations.fire(net) is not None, "T fires"
    assert bench.take() == [], "the fire"
    assert list(net.place("P").tokens) == [1], "the fire took 2, the binding the search found"


async def test_the_check_of_what_a_net_keeps_agrees_with_a_search_made_from_what_stood():
    """A net that checks what it keeps against answers worked out afresh passes over a
    search that failed, which it cannot work out afresh without failing, and finds the
    binding later searched for from the answers that stood the one a search afresh
    finds: each reading, the status alone and the fire below would raise
    ``KeptAnswerError`` were it otherwise."""
    bench = guard_on_the_second_choice()
    net = net_of(bench)
    NetOperations.check_kept_answers(net)
    await act(bench, "listing")
    await act(bench, "fire")
    bench.still_failing = False
    answered = TransitionStatuses.of_net(net)["T"]
    assert answered.enabling.enabled and answered.firable, answered
    assert TransitionStatuses.of(net, "T") == answered
    assert await NetOperations.fire(net) is not None, "T fires"
    assert not TransitionStatuses.of_net(net)["T"].enabling.enabled, "1 is refused"


@pytest.mark.counts_calls
async def test_a_failure_outside_any_piece_of_work_keeps_what_answered_before_it():
    """A failure met outside any piece of work, as a timed transition is noted enabled
    when its net is built, keeps what answered before it as one met in a piece of
    work does: each piece of work after asks again the call that failed alone."""
    bench = filter_then_guard("timed")
    assert bench.take() == ["filter(1)", "filter(2)", "guard(2)"], "noting T enabled; the filter refuses 1"
    for one in ("listing", "fire", "listing"):
        await act(bench, one)
        assert bench.take() == ["guard(2)"], f"a {one}: the call that failed; the filter's answers stand"


@pytest.mark.counts_calls
@pytest.mark.parametrize("one", ["listing", "fire"])
async def test_a_transition_that_reads_external_state_is_asked_everything_afresh(one: str):
    """A transition that reads external state is asked everything afresh in each piece
    of work, a failure or none."""
    everything = ["filter(1)", "filter(2)", "guard(2)"]  # the search; the filter refuses 1, so 2 is asked
    bench = filter_then_guard("external")
    await act(bench, one)
    assert bench.take() == everything, "the first"
    await act(bench, one)
    assert bench.take() == everything, "the second"
