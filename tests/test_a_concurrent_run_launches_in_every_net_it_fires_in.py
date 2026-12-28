"""A round of a concurrent run launches in the run's net and in every net inside it where
the run fires, each net a maximal step in its turn, net after net until nothing more
launches; between its first launch of a new firing and its last nothing lands and nothing
fails; and firings land net by net, a net before the nets inside it (``rules/firing.md``
4). A stepping rule orders launches and makes no net wait for a function that is running
(``rules/nets-inside-nets.md`` 23).

Transition functions here are inline, or async at a gate that an event of the run opens,
so that no test waits for a length of time: a gate that never opens fails its function
after ``GIVES_UP`` seconds, which is how a run that waited for one firing where it may go
on shows. ``Rounds`` is an inbox that marks each round between its input and its launches."""

import asyncio
import datetime
import threading
from typing import Any, Callable, Optional

import pytest

from petritype import (
    Arcs, Clock, Counts, ExecutionMode, Extend, ExternalState, Failed, Firable, FiringCounts, Guards, KeyFailedError, Landed, Launched,
    ManualTime, Nested, NestedNets, Net, NetOperations, PassOn, Place, Port, RunContext, Runner, SubnetPlace, SwitchOff,
    Timings, TooManyFiringsError, Transition, TransitionFailedError, TryLaunched,
)
from petritype.core.net_components import Key, KeptAnswers

NINE = datetime.datetime(2026, 1, 1, 9, tzinfo=datetime.timezone.utc)
SECOND = datetime.timedelta(seconds=1)
GIVES_UP = 5


def keep(x: Any) -> Any:
    return x


def fails(x: int) -> int:
    raise ValueError(f"no {x}")


def work(name: str, function: Callable = keep, source: str = "In", inline: bool = True, **options) -> Transition:
    """``source -(name)-> Out``, one token a firing."""
    return Transition(
        name, function, inline=inline, inputs=[Arcs.take("x", source)], outputs=[Arcs.output("y", "Out")], **options,
    )


def bench(*transitions: Transition, tokens=(1, 2), places=(), **options) -> Net:
    """A net with ``tokens`` in ``In``, a port, an ``Out``, and ``places``."""
    return NetOperations.build(
        [Place("In", int, list(tokens), port=True), Place("Out", Any), *places, *transitions], **options,
    )


def holding(name: str, net: Net, stepping: str = "take_turns") -> SubnetPlace:
    return SubnetPlace(name, net, stepping=stepping)


def said(event, path=()) -> Optional[str]:
    """``launched WA#1`` for the events a firing's life is told by, and ``None`` for others."""
    kind = {Launched: "launched", Landed: "landed", Failed: "failed", TryLaunched: "tried"}.get(type(event))
    return None if kind is None else f"{kind} {event.transition}#{event.firing}"


class Rounds(asyncio.Queue):
    """An inbox that adds ``round`` to ``story`` as a round has taken its input."""

    def __init__(self, story: list[str]) -> None:
        super().__init__()
        self.story = story

    def get_nowait(self):
        try:
            return super().get_nowait()
        except asyncio.QueueEmpty:
            self.story.append("round")
            raise


def told(net: Net, gates: Optional[dict[str, asyncio.Event]] = None) -> list[str]:
    """What is told in ``net`` and inside it from now on, as ``said`` words it; an event
    ``gates`` names opens its gate."""
    story: list[str] = []

    def observe(event, _path, _net) -> None:
        words = said(event)
        if words is not None:
            story.append(words)
            if gates is not None and words in gates:
                gates[words].set()

    NetOperations.observe(net, observe)
    return story


def until(gate: asyncio.Event) -> Callable:
    """An async transition function that returns once ``gate`` is open."""
    async def function(x: int) -> int:
        await asyncio.wait_for(gate.wait(), GIVES_UP)
        return x
    return function


async def run(net: Net, mode: ExecutionMode = ExecutionMode.CONCURRENT, until=None, stop=None, **options):
    return await Runner.run(RunContext(net, mode=mode, **options), stop_after_n_firings=stop, until=until)


# --- firings overlap --------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("stepping", ["inner_first", "take_turns", "outer_first"])
async def test_firings_in_two_nets_inside_are_in_flight_together(stepping):
    """Each function returns only once the other net's firing has launched."""
    gates = {"launched WA#1": asyncio.Event(), "launched WB#1": asyncio.Event()}
    net = bench(tokens=(), places=[
        holding("Ring A", bench(work("WA", until(gates["launched WB#1"]), inline=False), tokens=[1]), stepping),
        holding("Ring B", bench(work("WB", until(gates["launched WA#1"]), inline=False), tokens=[1]), stepping),
    ])
    story = told(net, gates)
    assert (await run(net)).quiesced
    assert story == ["launched WA#1", "launched WB#1", "landed WA#1", "landed WB#1"]


@pytest.mark.asyncio
@pytest.mark.parametrize("stepping", ["inner_first", "take_turns", "outer_first"])
async def test_two_firings_of_one_net_inside_are_in_flight_together(stepping):
    gates = {"launched WA#2": asyncio.Event()}
    net = bench(tokens=(), places=[holding("Ring A", bench(
        work("WA", until(gates["launched WA#2"]), inline=False, auto_concurrency=2),
    ), stepping)])
    story = told(net, gates)
    assert (await run(net)).quiesced
    assert story == ["launched WA#1", "launched WA#2", "landed WA#1", "landed WA#2"]


@pytest.mark.asyncio
async def test_a_net_inside_launches_a_maximal_step_so_two_that_compete_there_both_fire():
    """``First`` and ``Second`` each fire once a round, as in the net run by itself. One
    firing inside a round gave every token to ``First``, declared first."""
    def rivals() -> Net:
        return bench(work("First"), work("Second"), tokens=[1, 2, 3, 4])

    net, alone = bench(tokens=(), places=[holding("Ring A", rivals())]), rivals()
    story, by_itself = told(net), told(alone)
    await run(net)
    await run(alone)
    a_round = [["launched First", "launched Second", "landed First", "landed Second"]] * 2
    assert [[words.split("#")[0] for words in story[at:at + 4]] for at in (0, 4)] == a_round
    assert story == by_itself


@pytest.mark.asyncio
async def test_a_net_two_levels_down_has_a_turn_of_its_own():
    """One round launches in the outermost net, in the net in its place and in the net
    in that one's. All three then land, a net before the nets inside it."""
    deep = bench(work("Deep"))
    middle = bench(work("Middle"), places=[holding("Ring C", deep)])
    net = bench(work("Own"), places=[holding("Mid", middle)])
    story = told(net)
    await run(net)
    assert story == [
        "launched Own#1", "launched Middle#1", "launched Deep#1", "landed Own#1", "landed Middle#1", "landed Deep#1",
        "launched Own#2", "launched Middle#2", "launched Deep#2", "landed Own#2", "landed Middle#2", "landed Deep#2",
    ]


@pytest.mark.asyncio
async def test_a_timed_transition_in_a_net_inside_launches_once_a_round():
    """``Timed`` is due again at once and may fire twice at a time: once a round all the
    same, though ``Plain`` launches in between and the net is gone over again."""
    inside = bench(
        work("Timed", auto_concurrency=2, timing=Timings.after(datetime.timedelta(0))), work("Plain", source="Also"),
        places=[Place("Also", int, [1])],
    )
    net = bench(tokens=(), places=[holding("Ring A", inside)])
    story: list[str] = told(net)
    await run(net, inbox=Rounds(story))
    assert story[:7] == [
        "round", "launched Timed#1", "launched Plain#2", "landed Timed#1", "landed Plain#2", "round", "launched Timed#3",
    ]


@pytest.mark.asyncio
async def test_what_a_launch_alone_lets_launch_does_in_the_same_round_net_after_net():
    """``Second`` waits for ``In`` to be empty, which ``First``'s launch makes it: a later
    step of the round launches it, after the other net's turn. The record of the net
    around keeps the events in that order too."""
    def pair(name: str) -> Net:
        return NetOperations.build([
            Place("In", int, [1]), Place("Also", int, [2]), Place("Out", Any),
            work(f"{name}1"),
            Transition(f"{name}2", keep, inline=True, inputs=[Arcs.take("x", "Also"), Arcs.inhibit("none", "In")],
                       outputs=[Arcs.output("y", "Out")]),
        ])

    net = bench(tokens=(), places=[holding("Ring A", pair("A")), holding("Ring B", pair("B"))], record_events=True)
    story: list[str] = told(net)
    await run(net, inbox=Rounds(story))
    assert story[:9] == [
        "round", "launched A1#1", "launched B1#1", "launched A2#2", "launched B2#2",
        "landed A1#1", "landed A2#2", "landed B1#1", "landed B2#2",
    ]
    kept = [said(event.event) for event in net.drain_events() if isinstance(event, Nested)]
    assert [words for words in kept if words is not None] == [words for words in story if words != "round"]


# --- whose turn it is ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_the_net_and_its_take_turns_nets_go_on_after_the_one_that_launched_last():
    """A limit of one launch a run shows whose turn is next."""
    net = bench(work("Own"), places=[holding("Ring A", bench(work("WA"))), holding("Ring B", bench(work("WB")))])
    story = told(net)
    for _ in range(6):
        await run(net, stop=1)
    assert [words for words in story if words.startswith("launched")] == [
        "launched Own#1", "launched WA#1", "launched WB#1", "launched Own#2", "launched WA#2", "launched WB#2",
    ]


@pytest.mark.asyncio
async def test_a_net_whose_step_launched_before_the_run_s_fuse_blew_has_had_its_turn():
    """The run's fuse blows in the net's own step, after it launched ``Own``: that was the
    net's turn, so the next fire is the net inside's."""
    net = bench(work("Own", auto_concurrency=2), places=[holding("Ring A", bench(work("WA")))])
    with pytest.raises(TooManyFiringsError):
        await run(net, error_after_n_firings=1)
    fired = await NetOperations.fire(net)
    assert fired is not None and fired.transition == "WA"


@pytest.mark.asyncio
async def test_a_net_inside_whose_step_launched_before_the_run_s_fuse_blew_has_had_its_turn():
    net = bench(tokens=(), places=[
        holding("Ring A", bench(work("WA", auto_concurrency=2))), holding("Ring B", bench(work("WB"))),
    ])
    with pytest.raises(TooManyFiringsError):
        await run(net, error_after_n_firings=1)
    fired = await NetOperations.fire(net)
    assert fired is not None and fired.transition == "WB"


@pytest.mark.asyncio
async def test_a_net_launches_in_the_round_after_a_slow_firing_was_launched_in_its_inner_first_nets():
    """``WA``'s function returns only once ``Own`` has landed: ``Own`` launches in the next
    round, not in the one that launched ``WA``, and waits for nothing that runs. The
    take-turns net goes with it."""
    gates = {"landed Own#1": asyncio.Event()}
    net = bench(work("Own"), tokens=[1], places=[
        holding("Ring A", bench(work("WA", until(gates["landed Own#1"]), inline=False), tokens=[1]), "inner_first"),
        holding("Ring B", bench(work("WB"), tokens=[1])),
    ])
    story: list[str] = told(net, gates)
    await run(net, inbox=Rounds(story))
    assert story[:7] == [
        "round", "launched WA#1", "round", "launched Own#1", "launched WB#1", "landed Own#1", "landed WB#1",
    ]
    assert [words for words in story[7:] if words != "round"] == ["landed WA#1"]


@pytest.mark.asyncio
@pytest.mark.parametrize("busy", ["the net around", "its take-turns net"])
async def test_an_outer_first_net_launches_in_the_round_after_a_slow_firing_was_launched_before_its_turn(busy):
    """``Slow`` returns only once the outer-first net's ``WC`` has landed."""
    gates = {"landed WC#1": asyncio.Event()}
    slow = work("Slow", until(gates["landed WC#1"]), inline=False)
    late = holding("Ring C", bench(work("WC"), tokens=[1]), "outer_first")
    net = bench(slow, tokens=[1], places=[late]) if busy == "the net around" else bench(
        tokens=(), places=[late, holding("Ring B", bench(slow, tokens=[1]))],
    )
    story: list[str] = told(net, gates)
    await run(net, inbox=Rounds(story))
    assert story[:5] == ["round", "launched Slow#1", "round", "launched WC#1", "landed WC#1"]
    assert [words for words in story[5:] if words != "round"] == ["landed Slow#1"]


@pytest.mark.asyncio
async def test_with_inline_functions_each_group_fires_all_it_can_before_the_next_as_one_firing_at_a_time_does():
    """What an inline firing puts out rests at the end of its round, so the work it
    enables inside goes before the net around. Concurrently and one firing at a time the
    same firings happen, and each group's before the next group's."""
    def chain(name: str) -> Net:
        return NetOperations.build([
            Place("In", int, [1, 2]), Place("Mid", int), Place("Out", int),
            Transition(f"{name}1", keep, inline=True, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Mid")]),
            Transition(f"{name}2", keep, inline=True, inputs=[Arcs.take("x", "Mid")], outputs=[Arcs.output("y", "Out")]),
        ])

    async def fired(mode: ExecutionMode) -> list[str]:
        net = bench(work("Own"), places=[
            holding("Late", chain("Late"), "outer_first"), holding("Early", chain("Early"), "inner_first"),
            holding("Ring", chain("Ring")), holding("Also early", chain("Also")), holding("Idle", chain("Idle"), "passive"),
        ])
        net.place_named("Also early").stepping = "inner_first"
        story = told(net)
        assert (await run(net, mode)).quiesced
        return [words.removeprefix("landed ") for words in story if words.startswith("landed")]

    one_at_a_time, together = await fired(ExecutionMode.SEQUENTIAL), await fired(ExecutionMode.CONCURRENT)
    groups = [{"Early", "Also"}, {"Own", "Ring"}, {"Late"}]
    for story in (one_at_a_time, together):
        at = [next(k for k, names in enumerate(groups) if words.split("#")[0].rstrip("12") in names) for words in story]
        assert at == sorted(at), story
    assert sorted(one_at_a_time) == sorted(together) and len(together) == 18


@pytest.mark.asyncio
async def test_a_firing_reserved_in_an_inner_first_net_is_no_launch_and_holds_nothing_back():
    """The net inside reserves ``WA``, which waits for its launch: the net around launches
    in the same round."""
    net = bench(work("Own"), tokens=[1], places=[
        holding("Ring A", bench(work("WA", waits_for_launch=True), tokens=[1]), "inner_first"),
    ])
    story: list[str] = told(net)
    await run(net, inbox=Rounds(story))
    assert story[:3] == ["round", "launched Own#1", "landed Own#1"]


# --- landing and failing --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_firings_land_net_by_net_whatever_the_order_they_launched_in():
    """The net's own turn was the last before the run, so the nets inside launch first in
    it; its own firing lands first."""
    net = bench(work("Own"), tokens=[1, 2], places=[
        holding("Ring A", bench(work("WA"), tokens=[1])), holding("Ring B", bench(work("WB"), tokens=[1])),
    ])
    await NetOperations.fire(net)
    story = told(net)
    await run(net)
    assert story == [
        "launched WA#1", "launched WB#1", "launched Own#2", "landed Own#2", "landed WA#1", "landed WB#1",
    ]


@pytest.mark.asyncio
async def test_what_has_returned_as_a_round_begins_lands_in_the_same_order():
    """Three async functions return in one turn of the loop, the last launched first."""
    gates = [asyncio.Event() for _ in range(3)]
    net = bench(work("Own", until(gates[0]), inline=False), tokens=[1], places=[
        holding("Ring A", bench(work("WA", until(gates[1]), inline=False), tokens=[1])),
        holding("Ring B", bench(work("WB", until(gates[2]), inline=False), tokens=[1])),
    ])
    NestedNets.took_own_turn(net)  # as after its own firing: the nets inside go first
    story = told(net)
    going = asyncio.ensure_future(run(net))
    for _ in range(50):
        await asyncio.sleep(0)
    for gate in reversed(gates):
        gate.set()
    await going
    assert story == [
        "launched WA#1", "launched WB#1", "launched Own#1", "landed Own#1", "landed WA#1", "landed WB#1",
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("where", ["a net inside", "the net around"])
async def test_an_inline_function_that_fails_is_found_once_every_net_has_launched(where):
    """Its failure ends the run, which launches nothing more, and what the round launched
    beside it lands."""
    good, bad = bench(work("Good")), bench(work("Bad", fails), tokens=[1])
    if where == "a net inside":
        net = bench(work("Own"), places=[holding("Ring A", bad), holding("Ring B", good)])
        expected = ["launched Own#1", "launched Bad#1", "launched Good#1", "landed Own#1", "failed Bad#1", "landed Good#1"]
    else:
        net = bench(work("Bad", fails), places=[holding("Ring B", good)])
        expected = ["launched Bad#1", "launched Good#1", "failed Bad#1", "landed Good#1"]
    story = told(net)
    with pytest.raises(TransitionFailedError, match="Bad"):
        await run(net)
    assert story == expected


@pytest.mark.asyncio
async def test_no_firing_out_of_time_fails_between_two_launches_of_a_round():
    """``Slow`` runs past its real-time limit while ``WA``'s inline function has the
    thread: it fails once ``WB`` has launched too, net by net with the landings."""
    source = ManualTime(NINE)

    def takes_long(x: int) -> int:
        source.move_on(10 * SECOND)
        return x

    async def never(x: int) -> int:
        await asyncio.Event().wait()
        return x

    net = bench(work("Slow", never, inline=False, real_time_limit=1), tokens=[1], places=[
        holding("Ring A", bench(work("WA", takes_long), tokens=[1])), holding("Ring B", bench(work("WB"), tokens=[1])),
    ], clock=Clock.simulated(NINE, rate=0, source=source))
    story = told(net)
    with pytest.raises(TransitionFailedError, match="Slow"):
        await run(net)
    assert story == [
        "launched Slow#1", "launched WA#1", "launched WB#1", "failed Slow#1", "landed WA#1", "landed WB#1",
    ]


@pytest.mark.asyncio
async def test_a_key_that_a_launch_inside_makes_unreadable_ends_the_run_once_every_net_has_launched():
    """The key of the token that carries ``Ring A``'s net counts the tokens at ``In``,
    and cannot be worked out once ``WA``'s launch has taken the last: the error is met
    after ``WB`` has launched, and what was launched lands."""
    def first_waiting(token: Net) -> int:
        return token.place("In").tokens[0]

    net = NetOperations.build([
        Place("Ring A", Net, [bench(work("WA"), tokens=[1])], nested=True, stepping="take_turns",
              keys={"first": Key(first_waiting, kind=int)}),
        Place("Ring B", Net, [bench(work("WB"), tokens=[1])], nested=True, stepping="take_turns"),
    ])
    story = told(net)
    with pytest.raises(KeyFailedError):
        await run(net)
    assert story == ["launched WA#1", "launched WB#1", "landed WA#1", "landed WB#1"]


@pytest.mark.asyncio
async def test_a_key_that_a_launch_inside_makes_unreadable_ends_the_run_though_the_landing_would_mend_it():
    """``Round`` puts back the token it took, so the key fails as the launches are whole
    and could be read again once it has landed."""
    inside = NetOperations.build([
        Place("In", int, [1]),
        Transition("Round", keep, inline=True, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "In")]),
    ])
    net = NetOperations.build([Place(
        "Ring A", Net, [inside], nested=True, keys={"first": Key(lambda token: token.place("In").tokens[0], kind=int)},
    )])
    with pytest.raises(KeyFailedError):
        await run(net, stop=1)


# --- limits -------------------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_the_limit_on_launches_is_asked_before_each_launch_in_the_order_the_nets_are_visited():
    """Two inner-first nets of two tokens, and a limit of two: one launch in each, where a
    run that launched one firing inside a round gave both to ``Ring A``."""
    net = bench(tokens=(), places=[
        holding("Ring A", bench(work("WA")), "inner_first"), holding("Ring B", bench(work("WB")), "inner_first"),
    ])
    story = told(net)
    summary = await run(net, stop=2)
    assert not summary.quiesced and summary.counts == Counts(reserved=2, launched=2, landed=2)
    assert story == ["launched WA#1", "launched WB#1", "landed WA#1", "landed WB#1"]


@pytest.mark.asyncio
async def test_the_limit_ends_a_step_of_a_net_inside_and_the_nets_after_it():
    net = bench(tokens=(), places=[
        holding("Ring A", bench(work("WA", auto_concurrency=3), tokens=[1, 2, 3])), holding("Ring B", bench(work("WB"))),
    ])
    story = told(net)
    await run(net, stop=2)
    assert story == ["launched WA#1", "launched WA#2", "landed WA#1", "landed WA#2"]


@pytest.mark.asyncio
async def test_once_the_limit_is_spent_no_net_is_asked_what_it_would_launch():
    asked: list[int] = []

    def ready(x: int) -> bool:
        asked.append(x)
        return True

    net = bench(tokens=(), places=[
        holding("Ring A", bench(work("WA"), tokens=[1])),
        holding("Ring B", bench(work("WB", guard=Guards.function(ready)), tokens=[2])),
    ])
    del asked[:]
    await run(net, stop=1)
    assert asked == []


@pytest.mark.asyncio
async def test_a_run_s_fuse_blows_at_the_launch_that_passes_it_in_whichever_net():
    """Three launches allowed: ``WB``'s second is one more, named with its net, and
    ``WA``'s, launched in the same round, lands as the run ends."""
    net = bench(tokens=(), places=[
        holding("Ring A", bench(work("WA")), "inner_first"), holding("Ring B", bench(work("WB")), "inner_first"),
    ])
    story = told(net)
    with pytest.raises(TooManyFiringsError, match="'WB'.*'Ring B'"):
        await run(net, error_after_n_firings=3)
    assert story == [
        "launched WA#1", "launched WB#1", "landed WA#1", "landed WB#1", "launched WA#2", "landed WA#2",
    ]


@pytest.mark.asyncio
async def test_a_run_launches_in_no_net_once_its_instant_has_passed_in_the_middle_of_a_round():
    """``WA``'s inline function ends past the run's instant: ``WB``, next in the round,
    does not launch."""
    source = ManualTime(NINE)

    def takes_long(x: int) -> int:
        source.move_on(10 * SECOND)
        return x

    net = bench(tokens=(), places=[
        holding("Ring A", bench(work("WA", takes_long), tokens=[1])), holding("Ring B", bench(work("WB"), tokens=[1])),
    ], clock=Clock.simulated(NINE, rate=1, source=source))
    story = told(net)
    await run(net, until=NINE + SECOND)
    assert story == ["launched WA#1", "landed WA#1"]


@pytest.mark.asyncio
async def test_a_run_s_last_round_launches_in_a_net_inside_only_what_was_due_by_its_instant():
    """The machine sleeps past both due instants: the round that begins then launches the
    transition due by the run's instant, and leaves the one due after it."""
    source = ManualTime(NINE)
    net = bench(tokens=(), places=[
        holding("Ring A", bench(work("Late", timing=Timings.after(3 * SECOND)), tokens=[1])),
        holding("Ring B", bench(work("Due", timing=Timings.after(SECOND)), tokens=[1])),
    ], clock=Clock.simulated(NINE, rate=1, source=source))
    story = told(net)
    going = asyncio.ensure_future(run(net, until=NINE + 2 * SECOND))
    for _ in range(50):
        await asyncio.sleep(0)
    source.move_on(10 * SECOND)
    await asyncio.wait_for(going, GIVES_UP)
    assert story == ["launched Due#1", "landed Due#1"]


@pytest.mark.asyncio
async def test_with_one_thread_a_net_whose_work_waits_for_it_has_nothing_to_launch():
    """``WA`` has the only thread. ``Ring B``'s work waits for it, which holds nothing
    back: ``Own``, inline, launches in the next round, though both nets are inner first,
    and ``WA`` returns only once ``Own`` has landed."""
    landed = threading.Event()

    def held(x: int) -> int:
        assert landed.wait(GIVES_UP)
        return x

    net = bench(work("Own"), tokens=[1], places=[
        holding("Ring A", bench(work("WA", held, inline=False)), "inner_first"),
        holding("Ring B", bench(work("WB", inline=False), tokens=[1]), "inner_first"),
    ])
    NetOperations.observe(net, lambda event, _path, _net: landed.set() if said(event) == "landed Own#1" else None)
    story: list[str] = told(net)
    await run(net, threads=1, inbox=Rounds(story))
    assert story[:5] == ["round", "launched WA#1", "round", "launched Own#1", "landed Own#1"]
    told_of = [words for words in story[5:] if words != "round"]
    assert told_of == [
        "landed WA#1", "launched WA#2", "landed WA#2", "launched WB#1", "landed WB#1",
    ], "one at a time, the first net first while it has work"


# --- what happens beside a function that runs in a net inside -------------------------------------------


async def beside(opens: str, net_of: Callable[[Callable], Net], meanwhile=None, fails: bool = False) -> list[str]:
    """The story of a run of ``net_of(function)``, where ``function``, a net inside's,
    returns only once ``opens`` is told; ``meanwhile``, given, is called by the program
    with the run's context once a firing of it, ``Slow``, is in flight."""
    gates = {opens: asyncio.Event(), "launched Slow#1": asyncio.Event()}
    net = net_of(until(gates[opens]))
    story = told(net, gates)
    ctx = RunContext(net, mode=ExecutionMode.CONCURRENT, inbox=asyncio.Queue())

    async def program() -> None:
        await gates["launched Slow#1"].wait()
        if meanwhile is not None:
            meanwhile(ctx)

    acting = asyncio.ensure_future(program())
    if fails:
        with pytest.raises(TransitionFailedError):
            await Runner.run(ctx)
    else:
        await Runner.run(ctx)
    await acting
    return story


@pytest.mark.asyncio
@pytest.mark.parametrize("stepping", ["inner_first", "take_turns"])
async def test_the_net_around_lands_and_launches_again_while_a_function_inside_runs(stepping):
    story = await beside("landed Own#3", lambda function: bench(work("Own"), tokens=[1, 2, 3], places=[
        holding("Ring A", bench(work("Slow", function, inline=False), tokens=[1]), stepping),
    ]))
    assert story[-1] == "landed Slow#1" and story.count("landed Own#3") == 1


@pytest.mark.asyncio
async def test_a_real_time_limit_in_the_net_around_is_noticed_while_a_function_inside_runs():
    """``Own`` never returns, and is failed at its limit, 20 ms of real time."""
    async def never(x: int) -> int:
        await asyncio.Event().wait()
        return x

    story = await beside("failed Own#1", lambda function: bench(
        work("Own", never, inline=False, real_time_limit=0.02), tokens=[1],
        places=[holding("Ring A", bench(work("Slow", function, inline=False), tokens=[1]))],
    ), fails=True)
    assert story == ["launched Own#1", "launched Slow#1", "failed Own#1", "landed Slow#1"]


@pytest.mark.asyncio
async def test_input_is_taken_while_a_function_inside_runs():
    story = await beside("landed Own#1", lambda function: bench(work("Own"), tokens=(), places=[
        holding("Ring A", bench(work("Slow", function, inline=False), tokens=[1])),
    ]), meanwhile=lambda ctx: ctx.inbox.put_nowait(Extend("In", [7])))
    assert story == ["launched Slow#1", "launched Own#1", "landed Own#1", "landed Slow#1"]


@pytest.mark.asyncio
async def test_a_timed_transition_fires_as_it_comes_due_while_a_function_inside_runs():
    story = await beside("landed Own#1", lambda function: bench(
        work("Own", timing=Timings.after(SECOND)), tokens=[1],
        places=[holding("Ring A", bench(work("Slow", function, inline=False), tokens=[1]))],
        clock=Clock.simulated(NINE, rate=0),
    ), meanwhile=lambda ctx: NetOperations.advance(ctx.net, by=SECOND))
    assert story == ["launched Slow#1", "launched Own#1", "landed Own#1", "landed Slow#1"]


@pytest.mark.asyncio
async def test_a_try_launches_as_it_comes_due_while_a_function_inside_runs():
    tries: list[int] = []

    def second_time(x: int) -> int:
        tries.append(x)
        if len(tries) == 1:
            raise ValueError("the first try")
        return x

    story = await beside("landed Own#1", lambda function: bench(
        work("Own", second_time, tries=2, wait_between_tries=Timings.after(SECOND)), tokens=[1],
        places=[holding("Ring A", bench(work("Slow", function, inline=False), tokens=[1]))],
        clock=Clock.simulated(NINE, rate=0),
    ), meanwhile=lambda ctx: NetOperations.advance(ctx.net, by=SECOND))
    assert story == ["launched Own#1", "launched Slow#1", "tried Own#1", "landed Own#1", "landed Slow#1"]


# --- where a run does not fire ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_passive_net_and_a_net_held_at_a_port_launch_nothing_and_their_neighbour_does():
    """``Enter`` has an arc on a port of ``Ring A``, which launches nothing until it
    lands, though its firing in flight there lands meanwhile."""
    gates = {name: asyncio.Event() for name in ("launched Enter#1", "landed WB#2", "landed WA#1")}
    held = bench(work("WA", until(gates["launched Enter#1"]), inline=False), tokens=[1, 2])
    idle = bench(work("Never"))
    net = NetOperations.build([
        Place("Out", int), Place("Go", int),
        Transition("Enter", until(gates["landed WA#1"]), inputs=[Arcs.take("x", "Go")],
                   outputs=[Arcs.output("y", Port("Ring A", "In"))]),
        holding("Ring A", held), holding("Ring B", bench(work("WB"))), holding("Idle", idle, "passive"),
    ], exposed=True)
    story = told(net, gates)
    ctx = RunContext(net, mode=ExecutionMode.CONCURRENT, inbox=asyncio.Queue())
    ctx.inbox.put_nowait(Extend("Go", [3]))
    NestedNets.took_own_turn(net)  # the nets inside launch before Enter does
    await Runner.run(ctx)
    assert story[:3] == ["launched WA#1", "launched WB#1", "launched Enter#1"]
    enters = story.index("landed Enter#1")
    assert "landed WA#1" in story[:enters] and "launched WA#2" not in story[:enters]
    assert "launched WA#3" in story[enters:] or "launched WA#2" in story[enters:]
    assert FiringCounts.of_net(idle) == Counts() and FiringCounts.of_net(held).landed == 3


def garage(function: Callable, stepping: str = "take_turns") -> tuple[Net, Net]:
    """A yard with a car whose net has three jobs for ``Sit``, and ``Drive``, which needs
    ``Key``'s token beside a car and takes it to the road, where only the program fires;
    and that car."""
    car = NetOperations.build([Place("In", int, [1, 2, 3]), Place("Out", Any), work("Sit", function, inline=False)])
    net = NetOperations.build([
        Place("In", int, [1]), Place("Out", int),
        Place("Yard", Net, [car], nested=True, stepping=stepping), Place("Road", Net, nested=True, stepping="passive"),
        work("Key"),
        Transition("Drive", lambda key, car: PassOn(car), inline=True, inputs=[Arcs.take("key", "Out"), Arcs.take("car", "Yard")],
                   outputs=[Arcs.output("car", "Road", passes_on="car")]),
    ])
    return net, car


@pytest.mark.asyncio
async def test_a_step_of_the_net_around_holds_a_net_still_that_a_firing_of_the_run_made_busy():
    """``Drive`` becomes firable while the car's first ``Sit`` is in flight: the car is
    held, starts no other, and is taken as that one lands."""
    gate = asyncio.Event()
    net, car = garage(until(gate))
    story = told(net)
    going = asyncio.ensure_future(run(net))
    for _ in range(50):
        await asyncio.sleep(0)
    assert story == ["launched Key#1", "launched Sit#1", "landed Key#1"]
    assert Firable.holder(car) is not None and "Drive" in Firable.holder(car)
    gate.set()
    await going
    assert story[3:] == ["landed Sit#1", "launched Drive#2", "landed Drive#2"]
    assert net.place("Road").tokens == [car] and car.place("In").tokens == [2, 3]


@pytest.mark.asyncio
@pytest.mark.parametrize("depth", [0, 1])
async def test_a_net_let_go_of_by_a_step_launches_in_the_same_round_though_its_turn_came_before(depth):
    """The car, inner first, is held as ``Drive`` waits for it. ``Drive`` is switched off
    in the round that lands ``Sit``: the car, whose turn comes first, is passed over, the
    net's own step lets go of it, and it launches in that round; so too where the yard is
    itself in a net."""
    gate = asyncio.Event()
    yard, car = garage(until(gate), "inner_first")
    net = NetOperations.build([holding("Town", yard)], exposed=True) if depth else yard
    story: list[str] = told(net)
    ctx = RunContext(net, mode=ExecutionMode.CONCURRENT, inbox=Rounds(story))
    going = asyncio.ensure_future(Runner.run(ctx))
    for _ in range(50):
        await asyncio.sleep(0)
    assert Firable.holder(car) is not None
    if depth:
        NetOperations.switch_off(yard, "Drive")
    else:
        ctx.inbox.put_nowait(SwitchOff("Drive"))
    del story[:]
    gate.set()
    await going
    at = story.index("landed Sit#1")
    assert story[at:at + 3] == ["landed Sit#1", "round", "launched Sit#2"]
    assert FiringCounts.of_net(car).landed == 3


@pytest.mark.asyncio
async def test_a_run_is_at_rest_only_once_nothing_is_in_flight_in_its_tree():
    """On a clock that stands still a run until an instant advances it only then: ``Later``,
    due in a second, waits for ``Slow``, inside, which returns after the run has had
    turns enough to advance the clock."""
    async def slow(x: int) -> int:
        for _ in range(50):
            await asyncio.sleep(0)
        return x

    net = bench(work("Later", timing=Timings.after(SECOND)), tokens=[1], places=[
        holding("Ring A", bench(work("Slow", slow, inline=False), tokens=[1])),
    ], clock=Clock.simulated(NINE, rate=0))
    story = told(net)
    await run(net, until=NINE + 2 * SECOND)
    assert story == ["launched Slow#1", "landed Slow#1", "launched Later#1", "landed Later#1"]


@pytest.mark.asyncio
async def test_a_net_that_launches_nothing_is_asked_once_a_round_however_often_the_nets_are_gone_over():
    """``Idle``'s guard reads external state, so it is asked again each round: once in the
    round, though ``Busy`` launches and the nets are gone over again."""
    asked: list[int] = []

    def never(x: int) -> bool:
        asked.append(x)
        return False

    idle = bench(work("Wait", guard=Guards.function(never), reads_external_state=ExternalState()), tokens=[1])
    net = bench(tokens=(), places=[holding("Busy", bench(work("Work"), tokens=[1])), holding("Idle", idle)])
    story: list[str] = told(net)
    asked_by: list[int] = []
    rounds = Rounds(story)
    NetOperations.observe(net, lambda event, _path, _net: asked_by.append(len(asked)) if isinstance(event, Landed) else None)
    del asked[:]
    await run(net, inbox=rounds)
    assert story[:3] == ["round", "launched Work#1", "landed Work#1"]
    assert asked_by == [1], "once by the end of the round that launched Work"


@pytest.mark.asyncio
async def test_a_net_inside_with_nothing_left_to_fire_is_kept_quiet_so_later_rounds_pass_over_it():
    idle = bench(work("WA"), tokens=())
    net = bench(work("Own"), places=[holding("Ring A", idle)])
    quiet: list[bool] = []
    NetOperations.observe(net, lambda event, _path, _net: quiet.append(KeptAnswers.quiet(idle)) if isinstance(
        event, Landed) else None)
    await run(net)
    assert quiet == [True, True]
