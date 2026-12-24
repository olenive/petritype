"""A function is asked once in one piece of work, and its one answer stands
(``rules/nets-and-tokens.md`` 14): a guard that says no is not asked again to see
whether it now says yes, so its transition is not enabled there, holds no lower
priority back, and gets its next chance at the next piece of work. No net waits on a
transition none of whose tokens is in use, whether or not it declares that it reads
external state, and whatever changes the net while it is worked out. What a function
raises is kept for its piece of work as an answer is."""

import threading
from typing import Any, Callable

import pytest

from petritype import (
    Arcs, Enabling, EnablingDegrees, ExternalState, Filters, Guards, Net, NetOperations, NestedNets, Place,
    Priorities, RunContext, Runner, Transition, TransitionStatuses, petri_net,
)
from tests.test_runner_owner import Harness, result

pytestmark = [pytest.mark.asyncio, pytest.mark.counts_calls]


def letter_post() -> Net:
    return NetOperations.build([Place("Inbox", str, ["x"], port=True)], exposed=True)


def grab(post: Net) -> int:
    return 1


def grab_each(post: list[Net]) -> list[int]:
    return [1]


def low(coin: int) -> int:
    return coin


def posts(door: Callable[[Any], bool], declared: bool, batch: bool = False, beside: bool = True, post: bool = True) -> Net:
    """``Grab``, of priority 5, takes a post, a net, where its guard ``door`` lets it,
    from a place whose tokens may be in use; ``Low``, of priority 0, is ``beside`` it."""
    return NetOperations.build([
        Place("Posts", Net, [letter_post()] if post else [], nested=True, stepping="passive"), Place("Out", int),
        Place("Coins", int, [1] if beside else []), Place("Spent", int),
        Transition("Grab", grab_each if batch else grab, guard=Guards.function(door), priority=5, inline=True,
                   inputs=[Arcs.take("post", "Posts", list_of=1 if batch else None)], outputs=[Arcs.output("n", "Out")],
                   reads_external_state=ExternalState(what="a door") if declared else None, batch=batch),
        Transition("Low", low, inputs=[Arcs.take("coin", "Coins")], outputs=[Arcs.output("coin", "Spent")], inline=True),
    ], exposed=True)


def open_door(post: Any) -> bool:
    return True


def flipping() -> tuple[Callable[[Any], bool], list[bool]]:
    """A door that says no, then yes, then no, and so on, and what it has said."""
    said: list[bool] = []

    def door(post: Any) -> bool:
        said.append(len(said) % 2 == 1)
        return said[-1]

    return door, said


@pytest.mark.parametrize("batch", [False, True])
@pytest.mark.parametrize("declared", [False, True])
async def test_a_guard_that_says_no_leaves_its_transition_not_enabled_and_holding_nothing_back(declared: bool, batch: bool):
    door, said = flipping()
    statuses = TransitionStatuses.of_net(posts(door, declared, batch))
    assert said == [False], "asked once: the no stands"
    assert statuses["Grab"].enabling == Enabling() and statuses["Grab"].priority is None
    assert not statuses["Grab"].firable and statuses["Low"].firable and statuses["Low"].outranked_by is None
    door, said = flipping()
    assert [firing.transition for firing in await NetOperations.step(posts(door, declared, batch))] == ["Low"]
    assert said == [False]


async def test_a_transition_that_reads_external_state_gets_its_next_chance_at_the_next_piece_of_work():
    door, said = flipping()
    net = posts(door, declared=True)
    assert [firing.transition for firing in await NetOperations.step(net)] == ["Low"] and said == [False]
    assert [firing.transition for firing in await NetOperations.step(net)] == ["Grab"] and said == [False, True]


async def test_a_transition_that_declares_nothing_keeps_its_answer_until_a_change_reaches_it():
    door, said = flipping()
    net = posts(door, declared=False)
    summary = await Runner.run(RunContext(net=net))
    assert said == [False] and summary.quiesced and summary.waiting is None
    assert summary.counts.launched == 1 and list(net.place("Spent").tokens) == [1]
    NestedNets.put(net, "Posts", [letter_post()])
    assert TransitionStatuses.of(net, "Grab").enabling.enabled and said == [False, True], "asked afresh"


@pytest.mark.parametrize("batch", [False, True])
@pytest.mark.parametrize("declared", [False, True])
async def test_no_net_waits_on_a_transition_with_no_token_in_use(declared: bool, batch: bool):
    door, said = flipping()
    net = posts(door, declared, batch, beside=False)
    assert NetOperations.waiting(net) is None and said == [False], "nothing is enabled, so nothing waits"
    fired = await NetOperations.fire(net)
    assert (fired is not None) == declared, "a new piece of work asks external state again, and nothing else"


def stamped(post: Any) -> bool:
    """Whether the post, or the one post of a batch firing's time, carries a stamp."""
    carried = post[0] if isinstance(post, list) else post
    return list(carried.place("Inbox").tokens) == ["stamped"]


@pytest.mark.parametrize("call", [1, 2])
@pytest.mark.parametrize("reading", ["waiting", "listing"])
@pytest.mark.parametrize("batch", [False, True])
@pytest.mark.parametrize("declared", [False, True])
async def test_a_change_between_the_stages_of_a_working_out_leaves_no_net_waiting_on_free_tokens(
    monkeypatch: pytest.MonkeyPatch, declared: bool, batch: bool, reading: str, call: int,
):
    """Another thread puts a post in between the search for a launch and the search
    that counts tokens in use, in each of the first ``call`` workings out of ``Grab``,
    the last of them the one post its guard lets through. What the two stages found is
    of neither net: ``Grab`` is not enabled there, no net waits on it, and the next
    reading, of a net that stands still, finds it can launch."""
    net = posts(stamped, declared, batch, beside=False, post=False)
    between = EnablingDegrees._may_be_in_use
    calls = 0

    def changed_between(transition: Transition, *more: Any) -> bool:
        nonlocal calls
        if transition.name == "Grab" and calls < call:
            calls += 1
            post = NetOperations.build([Place("Inbox", str, ["stamped" if calls == call else "plain"])], exposed=True)
            thread = threading.Thread(target=NestedNets.put, args=(net, "Posts", [post]))
            thread.start()
            thread.join()
        return between(transition, *more)

    monkeypatch.setattr(EnablingDegrees, "_may_be_in_use", staticmethod(changed_between))
    if reading == "waiting":
        assert NetOperations.waiting(net) is None
    else:
        assert not any(TransitionStatuses.of_net(net)["Grab"].enabling.waiting_for_free_token for _ in range(call))
    assert calls == call
    assert NetOperations.waiting(net) is None
    assert TransitionStatuses.of_net(net)["Grab"].enabling == Enabling(enabled=True, enabling_degree=1)


def failing(asked: list[str], fails: str, declared: bool) -> Net:
    """``T``, whose guard or priority function raises, as ``fails`` says, after its
    filter passed the token; each records its call."""
    def fits(token: int) -> bool:
        asked.append("filter")
        return True

    def passes(coin: int) -> bool:
        asked.append("guard")
        if fails == "guard":
            raise RuntimeError("the guard fails")
        return True

    def rank(coin: int) -> float:
        asked.append("priority")
        raise RuntimeError("the priority function fails")

    return NetOperations.build([
        Place("P", int, [1]), Place("Q", int),
        Transition("T", low, inputs=[Arcs.take("coin", "P", filter=Filters.function(fits))], inline=True,
                   outputs=[Arcs.output("coin", "Q")], guard=Guards.function(passes, name="passes"),
                   priority=Priorities.function(rank, name="rank"),
                   reads_external_state=ExternalState() if declared else None),
    ], exposed=True)


@pytest.mark.parametrize("fails", ["guard", "priority"])
@pytest.mark.parametrize("declared", [False, True])
async def test_a_function_that_raises_is_asked_once_in_one_piece_of_work_and_again_in_the_next(declared: bool, fails: str):
    """A state the runner tells is one piece of work, the listing and what the net waits
    for: what a function raised there is kept for it, and the next asks again the call
    that failed alone, or everything where the transition reads external state."""
    asked: list[str] = []
    once = ["filter", "guard"] if fails == "guard" else ["filter", "guard", "priority"]
    again = once if declared else [fails]

    @petri_net(name="failing")
    def factory() -> Net:
        return failing(asked, fails, declared)

    runner = Harness(factory)
    await runner.loaded("failing")
    for _ in range(2):
        asked.clear()
        state = result(await runner.send("get_state"))
        assert asked == again and not state["transitions"]["T"]["firable"]
    asked.clear()
    assert "error" in (await runner.send("step"))[-1] and asked == again, "the step meets the error, asked again"


async def test_a_net_inside_whose_guard_raises_is_not_passed_over_as_at_rest():
    asked: list[str] = []
    outer = NetOperations.build([Place("Units", Net, [failing(asked, "guard", False)], nested=True)], exposed=True)
    for times in (1, 2):
        with pytest.raises(RuntimeError, match="the guard fails"):
            await NetOperations.fire(outer)
        assert asked == ["filter", "guard"] + ["guard"] * (times - 1), "the guard that failed alone asked again"
