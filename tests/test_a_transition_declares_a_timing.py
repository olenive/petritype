"""A transition may declare a timing (``Transition.timing``), made by ``Timings``: a
standard one, ``after``, ``every`` or ``daily_at``, which carries its arguments, each a
value or a net parameter, or a designer's function by its name. A transition without
one is untimed, and nothing changes for it; a copy of the net keeps the timing. The
timing is handed the instant its transition became enabled, the start, and the
parameters it names, and answers the instant the transition is due, a whole
millisecond, never before the start. It is asked as a question, which changes no net.
One name names one function in a net, timings included, and a parameter a timing asks
for, once set, works its due instant out again from the same start. A bad argument is
refused where the timing is declared, a parameter's value when it is read; a timing
that fails is treated as a failing priority function is. The box of a timed
transition has a row for its timing. No test here sleeps: every clock stands still,
and only ``advance`` moves it."""

import asyncio
import copy
import datetime
import json
import pickle
import shutil
import subprocess
from typing import Any, Optional

import pytest

from petritype import (
    Arcs, Clock, Counts, ExecutionMode, ExternalState, Filters, FiringCounts, Guards, Net, NetOperations, Parameter,
    Place, Priorities, ReadOnlyError, RunContext, Runner, Timing, Timings, Transition, TransitionStatuses,
)
from petritype.core.net_components import NestedNets, NetParams

UTC = datetime.timezone.utc
NINE = datetime.datetime(2026, 12, 12, 9, 0, tzinfo=UTC)
NEXT_DAY = NINE + datetime.timedelta(days=1)
MS = datetime.timedelta(milliseconds=1)
US = datetime.timedelta(microseconds=1)
SECOND = datetime.timedelta(seconds=1)
MINUTE = datetime.timedelta(minutes=1)
HOUR = datetime.timedelta(hours=1)
PLUS_ONE = datetime.timezone(HOUR)


def keep(x: int) -> int:
    return x


def ticking(
    timing: Optional[Timing], *, at: datetime.datetime = NINE, params: Optional[dict[str, Any]] = None,
    tokens: tuple[int, ...] = (1,),
) -> Net:
    """In -(Tick)-> Out, In a port holding ``tokens``, on a clock that stands still at ``at``."""
    return NetOperations.build([
        Place("In", int, list(tokens), port=True), Place("Out", int),
        Transition("Tick", keep, timing=timing, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")]),
    ], params=params or {}, clock=Clock.simulated(at))


def due_from(timing: Timing, start: datetime.datetime, params: Optional[dict[str, Any]] = None) -> datetime.datetime:
    """When ``timing`` says Tick is due, enabled at ``start``."""
    net = ticking(timing, at=start, params=params)
    tick = TransitionStatuses.of(net, "Tick")
    assert tick.enabled_since == start
    assert tick.due is not None, "the timing did not fail"
    return tick.due


def beside_idle(timing: Optional[Timing], params: Optional[dict[str, Any]] = None, priority: Any = 1) -> Net:
    """Tick, timed and of ``priority``, beside Idle, untimed and of priority 0, each with a token of its own."""
    return NetOperations.build([
        Place("In", int, [1]), Place("Out", int), Place("Spare", int, [1]), Place("Idled", int),
        Transition("Tick", keep, priority=priority, timing=timing,
                   inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")]),
        Transition("Idle", keep, inputs=[Arcs.take("x", "Spare")], outputs=[Arcs.output("y", "Idled")]),
    ], params=params or {}, clock=Clock.simulated(NINE))


def at_the_next_minute(start: datetime.datetime) -> datetime.datetime:
    """Due at the first whole minute after the start."""
    return start.replace(second=0, microsecond=0) + MINUTE


def graced(start: datetime.datetime, grace: datetime.timedelta) -> datetime.datetime:
    """Due ``grace`` after the start."""
    return start + grace


def shut(start: datetime.datetime) -> datetime.datetime:
    raise RuntimeError("the shop is shut")


def naive(start: datetime.datetime) -> datetime.datetime:
    return start.replace(tzinfo=None) + 10 * SECOND


def a_length(start: datetime.datetime) -> datetime.timedelta:
    return 10 * SECOND


def nothing(start: datetime.datetime) -> Optional[datetime.datetime]:
    return None


def the_last(start: datetime.datetime) -> datetime.datetime:
    return datetime.datetime.max.replace(tzinfo=UTC)


def rows(transition: Transition) -> list[str]:
    """The rows of the transition's box, as drawn."""
    pytest.importorskip("rustworkx")
    from petritype.plotting.rustworkx_to_graphviz import NodeLabel
    return [row for row, _what in NodeLabel.transition_rows(transition)]


# --- A1: a transition may declare a timing; an untimed one is as before, and a copy keeps it ---------


def test_an_untimed_transition_has_no_start_and_no_due_instant_and_fires_by_name_at_once():
    net = ticking(None)
    assert net.transition_named("Tick").timing is None
    status = TransitionStatuses.of_net(net)["Tick"]
    assert (status.firable, status.enabled_since, status.due, status.timing_failed) == (True, None, None, False)
    assert TransitionStatuses.of(net, "Tick") == status, "alone, its status is its entry"
    assert NetOperations.next_due(net) is None
    asyncio.run(NetOperations.fire(net, "Tick", wait=True))
    assert net.place_named("Out").tokens == [1]


@pytest.mark.parametrize("timing, due", [
    (Timings.every(10 * SECOND, anchor=NINE + 7 * SECOND), NINE + 7 * SECOND),
    (Timings.function(at_the_next_minute), NINE + MINUTE),
], ids=["standard", "designer"])
def test_a_copy_and_a_pickle_of_the_net_keep_the_timing(timing, due):
    net = ticking(timing)
    for kept in (copy.deepcopy(net), pickle.loads(pickle.dumps(net))):
        assert kept.transition_named("Tick").timing == timing
        assert TransitionStatuses.of(kept, "Tick").due == due


def test_a_copy_of_the_transition_keeps_its_timing():
    timing = Timings.after(30 * SECOND)
    tick = Transition("Tick", keep, timing=timing, inputs=[Arcs.take("x", "In")])
    assert tick.model_copy().timing == timing
    assert tick.model_copy(update={"name": "Tock"}).timing == timing


# --- A2: declared as a guard is; handed the start and the parameters it names; asked as a question ---


def test_a_timing_is_given_by_keyword_and_is_a_timing_never_a_bare_function():
    with pytest.raises(TypeError, match=r"a Timing made by Timings, not a bare function: Timings\.function\(f\)"):
        Transition("Tick", keep, timing=at_the_next_minute)  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="at most 6 positional"):
        Transition("Tick", keep, None, None, 0, None, Timings.after(SECOND))  # type: ignore[misc]


def test_a_designers_timing_is_handed_the_start_and_the_parameters_its_other_arguments_name():
    asked = []

    def opening(start: datetime.datetime, grace: datetime.timedelta, shift: str) -> datetime.datetime:
        asked.append((start, grace, shift))
        return start + grace

    net = ticking(Timings.function(opening), tokens=(), params={"grace": 30 * SECOND, "shift": "early", "other": 1})
    NetOperations.advance(net, by=3 * SECOND)
    assert asked == [], "not enabled, not asked"
    NestedNets.put(net, "In", [1])
    assert set(asked) == {(NINE + 3 * SECOND, 30 * SECOND, "early")}, "the start it became enabled, and two parameters"
    start = asked[0][0]
    assert start.utcoffset() == datetime.timedelta(0), "an aware datetime in UTC"
    tick = TransitionStatuses.of(net, "Tick")
    assert start == tick.enabled_since
    assert tick.due == NINE + 33 * SECOND


def test_a_designers_timing_reads_no_token_so_one_that_asks_for_an_arc_is_refused_when_built():
    def by_token(start: datetime.datetime, x: int) -> datetime.datetime:
        return start

    with pytest.raises(ValueError, match="the timing of transition 'Tick', 'by_token', asks for 'x', which is no parameter"):
        ticking(Timings.function(by_token))


@pytest.mark.parametrize("call, name, refused", [
    (lambda start: start, None, ValueError),
    (lambda *, start: start, "keyword", TypeError),
    (lambda *starts: starts[0], "starred", TypeError),
    (lambda start, *rest: start, "rest", TypeError),
], ids=["a lambda without a name", "no start in place", "a starred start", "starred parameters"])
def test_a_designers_timing_is_refused_where_declared_when_it_cannot_be_asked_as_one(call, name, refused):
    with pytest.raises(refused):
        Timings.function(call, name=name)


async def _opening_hours(start: datetime.datetime) -> datetime.datetime:
    return start


def test_a_designers_timing_answers_at_once_so_an_async_function_is_refused():
    with pytest.raises(TypeError, match="answers at once"):
        Timings.function(_opening_hours)


@pytest.mark.parametrize("caught", [False, True], ids=["raised", "caught"])
@pytest.mark.parametrize("change", ["set a parameter", "put a token"])
def test_a_designers_timing_is_asked_as_a_question_so_a_change_it_makes_is_refused_and_fails_it(change, caught):
    other = NetOperations.build([Place("Box", int, port=True)], params={"n": 0})

    def write() -> None:
        if change == "set a parameter":
            NetParams.set(other, "n", 1)
        else:
            NestedNets.put(other, "Box", [1])

    def meddling(start: datetime.datetime) -> datetime.datetime:
        if caught:
            try:
                write()
            except ReadOnlyError:
                pass
        else:
            write()
        return start + SECOND

    net = ticking(Timings.function(meddling))
    tick = TransitionStatuses.of(net, "Tick")
    assert tick.timing_failed, "refused, and raised again once it returns"
    assert tick.due is None
    assert other.params == {"n": 0} and other.place_named("Box").tokens == [], "nothing changed"
    with pytest.raises(ReadOnlyError, match="the timing of transition 'Tick' asked for it"):
        asyncio.run(NetOperations.fire(net))


@pytest.mark.parametrize("timing, params, asks, due", [
    (Timings.after(Parameter("grace")), {"grace": 30 * SECOND}, ("grace",), NINE + 30 * SECOND),
    (Timings.every(Parameter("cadence")), {"cadence": 7 * SECOND}, ("cadence",), NINE + 5 * SECOND),
    (Timings.every(10 * SECOND, anchor=Parameter("anchor")), {"anchor": NINE + 3 * SECOND}, ("anchor",),
     NINE + 3 * SECOND),
    (Timings.daily_at(Parameter("time"), Parameter("offset")), {"time": "10:30", "offset": "+01:00"},
     ("time", "offset"), NINE + 30 * MINUTE),
], ids=["after", "every", "an anchor", "daily_at"])
def test_a_standard_timings_argument_may_be_a_parameter_read_as_it_stands(timing, params, asks, due):
    # The epoch's grid of 7s passes 08:59:58 and 09:00:05.
    assert timing.asks == asks
    assert due_from(timing, NINE, params) == due


# --- A3: the standard three ----------------------------------------------------------------------


@pytest.mark.parametrize("start, length", [
    (NINE, 30 * SECOND), (NINE + 3 * SECOND, 90 * MINUTE), (NINE + 250 * MS, 250 * MS),
])
def test_after_is_due_at_the_start_plus_its_length(start, length):
    assert due_from(Timings.after(length), start) == start + length


def test_after_a_length_of_nothing_is_due_at_the_start_so_it_is_firable_at_once():
    net = ticking(Timings.after(datetime.timedelta(0)))
    assert TransitionStatuses.of(net, "Tick").due == NINE
    assert TransitionStatuses.of_net(net)["Tick"].firable
    asyncio.run(NetOperations.fire(net, "Tick", wait=True))
    assert net.place_named("Out").tokens == [1]


@pytest.mark.parametrize("start, timing, due", [
    (NINE + 3 * SECOND, Timings.every(10 * SECOND), NINE + 10 * SECOND),
    (NINE, Timings.every(10 * SECOND), NINE + 10 * SECOND),
    (NINE, Timings.every(10 * SECOND, anchor=NINE), NINE + 10 * SECOND),
    (NINE, Timings.every(10 * SECOND, anchor=NINE - 53 * SECOND), NINE + 7 * SECOND),
    (NINE, Timings.every(10 * SECOND, anchor=NINE + HOUR + 7 * SECOND), NINE + 7 * SECOND),
    (NINE + 3 * SECOND, Timings.every(5 * MINUTE), NINE + 5 * MINUTE),
    (NINE, Timings.every(HOUR, anchor=datetime.datetime(2026, 1, 1, 10, 30, tzinfo=PLUS_ONE)), NINE + 30 * MINUTE),
], ids=[
    "from the epoch", "a start on the grid: the next point", "an anchor at the start: the next point",
    "an anchor before the start", "an anchor after the start", "five minutes", "an anchor in another zone",
])
def test_every_is_due_at_the_first_point_of_its_grid_strictly_after_the_start(start, timing, due):
    assert due_from(timing, start) == due


@pytest.mark.parametrize("time, offset, due", [
    ("10:30", "+00:00", NINE + 90 * MINUTE),
    ("08:00", "+00:00", NEXT_DAY - HOUR),
    ("09:00", "+00:00", NEXT_DAY),
    ("09:00:30", "+00:00", NINE + 30 * SECOND),
    ("10:30", "+01:00", NINE + 30 * MINUTE),
    ("08:00", "+01:00", NEXT_DAY - 2 * HOUR),
    ("10:00", "+01:00", NEXT_DAY),
    ("05:00", "-05:00", NINE + HOUR),
    ("03:00", "-05:00", NEXT_DAY - HOUR),
    ("00:30", "+01:00", NINE + 14 * HOUR + 30 * MINUTE),
    ("23:00", "-05:00", NEXT_DAY - 5 * HOUR),
], ids=[
    "later the same day", "passed: the next day", "the start itself: the next day", "HH:MM:SS",
    "east of UTC, later the same day", "east of UTC, passed", "east of UTC, the start itself",
    "west of UTC, later the same day", "west of UTC, passed",
    "east of UTC, the next day there and this day in UTC", "west of UTC, this day there and the next in UTC",
])
def test_daily_at_is_due_at_the_first_instant_strictly_after_the_start_at_that_time_of_day(time, offset, due):
    assert due_from(Timings.daily_at(time, offset), NINE) == due


def test_after_refuses_a_negative_length_where_declared():
    with pytest.raises(ValueError, match="the length of Timings.after is -1 seconds; it is 0 or more"):
        Timings.after(-SECOND)


@pytest.mark.parametrize("length", [datetime.timedelta(0), -SECOND])
def test_every_refuses_a_length_of_nothing_or_less_where_declared(length):
    with pytest.raises(ValueError, match="the length of Timings.every is .* seconds; it is above 0"):
        Timings.every(length)


@pytest.mark.parametrize("declare", [
    lambda: Timings.after(30), lambda: Timings.after("30s"), lambda: Timings.every(10.0),
], ids=["after a number", "after a text", "every a number"])
def test_a_length_that_is_no_timedelta_is_refused_where_declared(declare):
    with pytest.raises(TypeError, match="is a timedelta, not"):
        declare()


def test_every_refuses_an_anchor_that_names_no_instant_where_declared():
    with pytest.raises(ValueError, match="the anchor of Timings.every is an aware datetime"):
        Timings.every(SECOND, anchor=datetime.datetime(2026, 12, 12, 9, 0))
    with pytest.raises(TypeError, match="the anchor of Timings.every is an aware datetime, not str"):
        Timings.every(SECOND, anchor="2026-12-12T09:00:00Z")  # type: ignore[arg-type]


@pytest.mark.parametrize("time", ["8:00", "24:00", "12:60", "12:00:60", "noon", "08:00:00.5", " 08:00"])
def test_daily_at_refuses_a_time_that_is_no_hh_mm_or_hh_mm_ss_where_declared(time):
    with pytest.raises(ValueError, match="the time of Timings.daily_at is the text HH:MM or HH:MM:SS"):
        Timings.daily_at(time, "+00:00")


@pytest.mark.parametrize("offset", ["+1:00", "01:00", "+24:00", "+01:60", "UTC", "Europe/London", "Z", "+0100"])
def test_daily_at_refuses_an_offset_that_is_no_plus_or_minus_hh_mm_where_declared(offset):
    with pytest.raises(ValueError, match="the offset from UTC of Timings.daily_at is the text"):
        Timings.daily_at("08:00", offset)


@pytest.mark.parametrize("time, offset", [
    (800, "+00:00"), (datetime.time(8), "+00:00"), ("08:00", 1), ("08:00", datetime.timezone.utc),
])
def test_daily_at_refuses_a_time_or_an_offset_that_is_no_text_where_declared(time, offset):
    with pytest.raises(TypeError, match="is the text"):
        Timings.daily_at(time, offset)


# A timing built directly, without its maker, as a timing and as a deadline.
DECLARED = {
    "timing": lambda timing: Transition("Tick", keep, timing=timing),
    "deadline": lambda timing: Transition("Tick", keep, net_time_deadline=timing),
}


@pytest.mark.parametrize("declare", DECLARED.values(), ids=DECLARED)
@pytest.mark.parametrize("build, refused", [
    (lambda: Timing(function="nope"), "'nope' is no standard timing, and a designer's timing is given its function"),
    (lambda: Timing(function="after"), "timing 'after' needs its length"),
    (lambda: Timing(function="every"), "timing 'every' needs its length"),
    (lambda: Timing(function="every", anchor=NINE), "timing 'every' needs its length"),
    (lambda: Timing(function="daily_at"), "timing 'daily_at' needs its time, utc_offset"),
    (lambda: Timing(function="daily_at", time="08:00"), "timing 'daily_at' needs its utc_offset"),
    (lambda: Timing(function="daily_at", utc_offset="+01:00"), "timing 'daily_at' needs its time"),
    (lambda: Timing(function="after", length=SECOND, anchor=NINE), "timing 'after' has no anchor"),
    (lambda: Timing(function="every", length=SECOND, time="08:00"), "timing 'every' has no time"),
    (lambda: Timing(function="daily_at", time="08:00", utc_offset="+01:00", length=SECOND),
     "timing 'daily_at' has no length"),
    (lambda: Timing(function="after", length=-SECOND), "the length of timing 'after' is -1 seconds; it is 0 or more"),
    (lambda: Timing(function="every", length=datetime.timedelta(0)),
     "the length of timing 'every' is 0 seconds; it is above 0"),
    (lambda: Timing(function="every", length=SECOND, anchor=datetime.datetime(2026, 12, 12, 9, 0)),
     "the anchor of timing 'every' is an aware datetime"),
    (lambda: Timing(function="daily_at", time="24:00", utc_offset="+01:00"),
     "the time of timing 'daily_at' is the text HH:MM or HH:MM:SS"),
    (lambda: Timing(function="daily_at", time="08:00", utc_offset="Europe/London"),
     "the offset from UTC of timing 'daily_at' is the text"),
    (lambda: Timing(function="graced", call=graced, length=SECOND),
     "a designer's timing 'graced' is its function alone, with no length"),
], ids=[
    "no function", "after without a length", "every without a length", "every with an anchor alone",
    "daily_at without either", "daily_at without an offset", "daily_at without a time", "after with an anchor",
    "every with a time", "daily_at with a length", "after a negative length", "every a length of nothing",
    "every an anchor that names no instant", "daily_at a time out of the day", "daily_at a zone's name",
    "a designer's with a length",
])
def test_a_timing_built_without_its_maker_is_refused_as_its_maker_refuses_it(build, refused, declare):
    """A timing built directly fits its function as one its maker made does, so
    none is accepted that would fail when its due instant or deadline is worked out,
    or never be asked."""
    with pytest.raises(ValueError, match=refused):
        declare(build())


def test_a_timing_built_directly_that_fits_its_function_is_the_one_its_maker_makes():
    assert Timing(function="after", length=SECOND) == Timings.after(SECOND)
    assert Timing(function="every", length=SECOND, anchor=NINE) == Timings.every(SECOND, anchor=NINE)
    assert Timing(function="daily_at", time="08:00", utc_offset="+01:00") == Timings.daily_at("08:00", "+01:00")
    assert Timing(function="after", length=Parameter("grace")).asks == ("grace",)
    assert due_from(Timing(function="after", length=MINUTE), NINE) == NINE + MINUTE


# --- A4: a due instant is a whole millisecond, never before the start ------------------------------


@pytest.mark.parametrize("start, timing, due", [
    (NINE, Timings.after(1500 * US), NINE + 2 * MS),
    (NINE + MS, Timings.after(1500 * US), NINE + 3 * MS),
    (NINE, Timings.every(1500 * US), NINE + 2 * MS),
    (NINE + 3 * MS, Timings.every(1500 * US), NINE + 5 * MS),
    (NINE + 2 * MS, Timings.every(1500 * US, anchor=NINE), NINE + 3 * MS),
], ids=["after", "after, a later start", "every", "every, a start on the grid", "every, a point on a millisecond"])
def test_a_due_instant_between_two_milliseconds_is_taken_up_to_the_later(start, timing, due):
    # NINE is on the epoch's grid of 1.5ms: its points fall on and between milliseconds in turn.
    assert due_from(timing, start) == due


@pytest.mark.parametrize("answer, due", [
    (NINE + 10 * SECOND + US, NINE + 10 * SECOND + MS),
    (NINE + 10 * SECOND + 999 * US, NINE + 10 * SECOND + MS),
    (NINE + 10 * SECOND, NINE + 10 * SECOND),
    ((NINE + 10 * SECOND).astimezone(PLUS_ONE), NINE + 10 * SECOND),
], ids=["a microsecond past", "a microsecond short of the next", "on a millisecond", "in another zone"])
def test_a_designers_answer_between_two_milliseconds_is_taken_up_to_the_later(answer, due):
    assert due_from(Timings.function(lambda start: answer, name="fixed"), NINE) == due


@pytest.mark.parametrize("before", [US, SECOND, datetime.timedelta(days=1)])
def test_a_designers_answer_before_the_start_is_due_at_the_start(before):
    net = ticking(Timings.function(lambda start: start - before, name="early"), at=NINE + 3 * SECOND)
    assert TransitionStatuses.of(net, "Tick").due == NINE + 3 * SECOND
    assert TransitionStatuses.of_net(net)["Tick"].firable


# --- A5: one name names one function; a parameter a timing asks for works it out again -------------


@pytest.mark.parametrize("alike", ["guard", "priority", "filter"])
def test_a_designers_timing_named_as_another_function_of_the_net_is_refused_when_built(alike):
    timing = Timings.function(lambda start: start, name="opening")
    other = {
        "guard": {"guard": Guards.function(lambda x: True, name="opening")},
        "priority": {"priority": Priorities.function(lambda x: 1.0, name="opening")},
        "filter": {"inputs": [Arcs.take("x", "In", filter=Filters.function(lambda x: True, name="opening"))]},
    }[alike]
    with pytest.raises(ValueError, match="named 'opening', as a function of .* is, but is another function; .* name the two apart"):
        NetOperations.build([
            Place("In", int, [1]), Place("Spare", int, [1]),
            Transition("Tick", keep, timing=timing, inputs=[Arcs.take("x", "Spare")]),
            Transition("Other", keep, **{"inputs": [Arcs.take("x", "In")], **other}),
        ])


def test_one_function_may_be_the_timing_of_two_transitions():
    timing = Timings.function(at_the_next_minute)
    net = NetOperations.build([
        Place("In", int, [1, 2]),
        Transition("Tick", keep, timing=timing, inputs=[Arcs.take("x", "In")]),
        Transition("Tock", keep, timing=Timings.function(at_the_next_minute), inputs=[Arcs.take("x", "In")]),
    ], clock=Clock.simulated(NINE))
    assert TransitionStatuses.of(net, "Tick").due == TransitionStatuses.of(net, "Tock").due == NINE + MINUTE


@pytest.mark.parametrize("timing, function", [
    (Timings.function(graced), "graced"), (Timings.after(Parameter("grace")), "after"),
    (Timings.daily_at("08:00", Parameter("offset")), "daily_at"),
], ids=["designer", "after", "daily_at"])
def test_a_timing_that_asks_for_a_parameter_the_net_lacks_is_refused_when_built(timing, function):
    asked = timing.asks[0]
    with pytest.raises(ValueError, match=f"the timing of transition 'Tick', '{function}', asks for '{asked}', which is no parameter of the net"):
        ticking(timing, params={"other": 1})


@pytest.mark.parametrize("name", ["after", "every", "daily_at"])
def test_a_designers_timing_is_never_named_as_a_standard_timing(name):
    with pytest.raises(ValueError, match=f"'{name}' is a standard timing's name"):
        Timings.function(lambda start: start, name=name)
    def own(start: datetime.datetime) -> datetime.datetime:
        return start

    own.__name__ = name
    with pytest.raises(ValueError, match=f"'{name}' is a standard timing's name"):
        Timings.function(own)


@pytest.mark.parametrize("asked_as", ["guard", "filter"])
def test_a_guard_or_a_filter_may_be_named_as_a_standard_timing(asked_as):
    def every(x: int) -> bool:
        return True

    guard = Guards.function(every) if asked_as == "guard" else None
    filter = Filters.function(every) if asked_as == "filter" else None

    net = NetOperations.build([
        Place("In", int, [1]), Place("Out", int),
        Transition("Tick", keep, guard=guard, timing=Timings.every(10 * SECOND),
                   inputs=[Arcs.take("x", "In", filter=filter)], outputs=[Arcs.output("y", "Out")]),
    ], clock=Clock.simulated(NINE))
    assert TransitionStatuses.of(net, "Tick").due == NINE + 10 * SECOND


@pytest.mark.parametrize("timing", [Timings.after(Parameter("grace")), Timings.function(graced)], ids=["standard", "designer"])
def test_setting_a_parameter_the_timing_asks_for_works_its_due_instant_out_again_from_the_same_start(timing):
    net = ticking(timing, params={"grace": 30 * SECOND})
    NetOperations.advance(net, by=10 * SECOND)
    NetParams.set(net, "grace", 60 * SECOND)
    tick = TransitionStatuses.of(net, "Tick")
    assert tick.enabled_since == NINE, "the start stays"
    assert tick.due == NINE + 60 * SECOND, "from the start, not from the reading"
    NetParams.set(net, "grace", 5 * SECOND)
    assert TransitionStatuses.of(net, "Tick").due == NINE + 5 * SECOND
    assert TransitionStatuses.of_net(net)["Tick"].firable, "due before the reading: firable now"


def test_setting_a_parameter_the_timing_does_not_ask_for_changes_nothing():
    net = ticking(Timings.function(graced), params={"grace": 30 * SECOND, "colour": "red"})
    NetOperations.advance(net, by=10 * SECOND)
    NetParams.set(net, "colour", "blue")
    tick = TransitionStatuses.of(net, "Tick")
    assert (tick.enabled_since, tick.due) == (NINE, NINE + 30 * SECOND)


@pytest.mark.counts_calls
def test_a_timing_is_not_asked_again_for_a_parameter_it_does_not_ask_for():
    asked = []

    def counted(start: datetime.datetime, grace: datetime.timedelta) -> datetime.datetime:
        asked.append(start)
        return start + grace

    net = ticking(Timings.function(counted), params={"grace": 30 * SECOND, "colour": "red"})
    NetOperations.advance(net, by=10 * SECOND)
    assert asked == [NINE]
    NetParams.set(net, "colour", "blue")
    assert TransitionStatuses.of(net, "Tick").due == NINE + 30 * SECOND
    assert asked == [NINE], "set, a parameter it does not ask for reaches it not"
    NetParams.set(net, "grace", 20 * SECOND)
    assert TransitionStatuses.of(net, "Tick").due == NINE + 20 * SECOND
    assert asked == [NINE, NINE], "asked again, from the same start"


# --- A6: a timing that fails is treated as a failing priority function is -----------------------------


FAILURES = [
    pytest.param(Timings.function(shut), {}, RuntimeError, "the shop is shut", id="raises"),
    pytest.param(Timings.function(naive), {}, ValueError, "'naive', answered datetime", id="answers a naive datetime"),
    pytest.param(Timings.function(a_length), {}, ValueError, "'a_length', answered datetime.timedelta",
                 id="answers no datetime"),
    pytest.param(Timings.function(nothing), {}, ValueError, "'nothing', answered None", id="answers nothing"),
    pytest.param(Timings.function(the_last), {}, ValueError,
                 "'the_last', answered .* due after 9999-12-31T23:59:59.999Z, the last instant a net's clock keeps",
                 id="answers an instant the clock cannot keep"),
    pytest.param(Timings.after(Parameter("grace")), {"grace": datetime.timedelta(days=3_000_000)}, ValueError,
                 "the timing of transition 'Tick' is due after 9999-12-31T23:59:59.999Z", id="after past the last instant"),
    pytest.param(Timings.every(Parameter("grace")), {"grace": datetime.timedelta(days=3_000_000)}, ValueError,
                 "the timing of transition 'Tick' is due after 9999-12-31T23:59:59.999Z", id="every past the last instant"),
    pytest.param(Timings.after(Parameter("grace")), {"grace": "soon"}, TypeError,
                 "the length of the timing of transition 'Tick' is a timedelta", id="a length that is text"),
    pytest.param(Timings.after(Parameter("grace")), {"grace": -SECOND}, ValueError,
                 "the length of the timing of transition 'Tick' is -1 seconds", id="a negative length"),
    pytest.param(Timings.every(Parameter("grace")), {"grace": datetime.timedelta(0)}, ValueError,
                 "it is above 0", id="every a length of nothing"),
    pytest.param(Timings.every(SECOND, anchor=Parameter("anchor")), {"anchor": "nine"}, TypeError,
                 "the anchor of the timing of transition 'Tick' is an aware datetime", id="an anchor that is text"),
    pytest.param(Timings.daily_at(Parameter("time"), "+00:00"), {"time": "noon"}, ValueError,
                 "the time of the timing of transition 'Tick'", id="a time that is no time"),
    pytest.param(Timings.daily_at("08:00", Parameter("offset")), {"offset": "Europe/London"}, ValueError,
                 "the offset from UTC of the timing of transition 'Tick'", id="a zone's name"),
]


@pytest.mark.parametrize("timing, params, raised, said", FAILURES)
def test_a_timing_that_fails_leaves_its_transition_not_firable_and_holding_nothing_back(timing, params, raised, said):
    net = beside_idle(timing, params)
    statuses = TransitionStatuses.of_net(net)
    assert statuses["Tick"].timing_failed and statuses["Tick"].due is None
    assert statuses["Tick"].enabling.enabled and not statuses["Tick"].firable
    assert not statuses["Tick"].priority_failed
    assert statuses["Idle"].firable and statuses["Idle"].outranked_by is None, "it holds no lower priority back"
    with pytest.raises(raised, match=said):
        asyncio.run(NetOperations.fire(net))
    assert FiringCounts.of_net(net) == Counts() and net.place_named("In").tokens == [1]


@pytest.mark.parametrize("how", ["fire", "step", "sequential", "concurrent"])
@pytest.mark.parametrize("fails", ["priority", "timing"])
def test_a_choice_and_a_run_raise_what_a_failing_timing_raised_as_for_a_failing_priority(fails, how):
    def closed(x: int) -> float:
        raise RuntimeError("the shop is shut")

    if fails == "priority":
        net = beside_idle(None, priority=Priorities.function(closed))
    else:
        net = beside_idle(Timings.function(shut))
    status = TransitionStatuses.of_net(net)["Tick"]
    assert (status.priority_failed, status.timing_failed) == (fails == "priority", fails == "timing")

    async def choose() -> None:
        if how == "fire":
            await NetOperations.fire(net)
        elif how == "step":
            await NetOperations.step(net)
        else:
            await Runner.run(RunContext(net=net, mode=ExecutionMode(how)), stop_after_n_firings=1)

    with pytest.raises(RuntimeError, match="the shop is shut"):
        asyncio.run(choose())
    assert FiringCounts.of_net(net) == Counts()


def test_a_parameter_set_right_makes_a_failed_timing_firable_again_from_the_same_start():
    net = beside_idle(Timings.after(Parameter("grace")), {"grace": -SECOND})
    NetOperations.advance(net, by=SECOND)
    assert TransitionStatuses.of(net, "Tick").timing_failed
    NetParams.set(net, "grace", datetime.timedelta(0))
    statuses = TransitionStatuses.of_net(net)
    assert not statuses["Tick"].timing_failed
    assert (statuses["Tick"].enabled_since, statuses["Tick"].due) == (NINE, NINE)
    assert statuses["Tick"].firable
    assert not statuses["Idle"].firable and statuses["Idle"].outranked_by is not None
    assert statuses["Idle"].outranked_by.transition == "Tick", "due, it holds the lower priority back again"
    asyncio.run(NetOperations.fire(net, wait=True))
    assert net.place_named("Out").tokens == [1] and net.place_named("Idled").tokens == []


# --- A7: drawn: the box of a timed transition has a row for its timing ----------------------------------


@pytest.mark.parametrize("timing, row", [
    (Timings.every(10 * SECOND), "every 10s"),
    (Timings.after(30 * SECOND), "after 30s"),
    (Timings.every(5 * MINUTE), "every 5min"),
    (Timings.after(90 * SECOND), "after 90s"),
    (Timings.after(2 * 60 * MINUTE), "after 2h"),
    (Timings.every(24 * 60 * MINUTE), "every 1d"),
    (Timings.after(250 * MS), "after 250ms"),
    (Timings.after(1500 * MS), "after 1500ms"),
    (Timings.after(datetime.timedelta(microseconds=1500)), "after 1.5ms"),
    (Timings.after(datetime.timedelta(microseconds=500)), "after 0.5ms"),
    (Timings.after(datetime.timedelta(0)), "after 0s"),
    (Timings.every(10 * SECOND, anchor=NINE + 7 * SECOND), "every 10s from 2026-12-12T09:00:07.000Z"),
    (Timings.every(10 * SECOND, anchor=(NINE + 7 * SECOND).astimezone(PLUS_ONE)), "every 10s from 2026-12-12T09:00:07.000Z"),
    (Timings.daily_at("08:00", "+01:00"), "daily at 08:00 +01:00"),
    (Timings.daily_at("17:30:15", "-05:00"), "daily at 17:30:15 -05:00"),
    (Timings.after(Parameter("grace")), "after <grace>"),
    (Timings.every(Parameter("cadence"), anchor=Parameter("anchor")), "every <cadence> from <anchor>"),
    (Timings.every(10 * SECOND, anchor=Parameter("anchor")), "every 10s from <anchor>"),
    (Timings.daily_at(Parameter("time"), Parameter("offset")), "daily at <time> <offset>"),
    (Timings.daily_at("08:00", Parameter("offset")), "daily at 08:00 <offset>"),
    (Timings.function(at_the_next_minute), "at_the_next_minute"),
    (Timings.function(lambda start: start, name="opening"), "opening"),
])
def test_the_box_of_a_timed_transition_has_a_row_for_its_timing(timing, row):
    assert timing.words() == row
    assert rows(Transition("T", keep, timing=timing)) == ["T", row, "(keep)"]


def test_the_timing_row_stands_directly_after_the_priority_row():
    transition = Transition(
        "Load", keep, priority=5, auto_concurrency=2, guard=Guards.function(lambda x: True, name="fits"),
        timing=Timings.every(10 * SECOND), reads_external_state=ExternalState(what="the sky"), waits_for_launch=True,
        inputs=[Arcs.take("x", "P")],
    )
    assert rows(transition) == [
        "Load", "×2", "priority 5", "every 10s", "[fits]", "reads external state: the sky", "waits for launch", "(keep)",
    ]
    from petritype.plotting.rustworkx_to_graphviz import NodeLabel
    assert any(line.startswith("every 10s: its timing") for line in NodeLabel.transition_tooltip(transition).split("\\n"))


def test_a_net_parameter_in_a_timing_row_is_written_in_angle_brackets_and_its_tooltip_line_quotes_it():
    """As petritype-dot writes it, and as the binding function's row writes a bound."""
    from petritype.plotting.rustworkx_to_graphviz import NodeLabel
    transition = Transition("Chase", keep, timing=Timings.after(Parameter("grace")), inputs=[Arcs.take("x", "P")])
    assert NodeLabel.transition_tooltip(transition).split("\\n")[1] == (
        "after <grace>: its timing: once enabled, it is firable from the instant its timing answers for when it "
        "became enabled or was last chosen"
    )


def test_graphviz_draws_each_net_parameter_of_a_box_in_angle_brackets():
    """A timing's, a net-time deadline's and a wait between tries' parameter, each in
    angle brackets, drawn with no warning."""
    pytest.importorskip("rustworkx")
    if shutil.which("dot") is None:
        pytest.skip("Graphviz is not installed")
    from petritype.plotting.rustworkx_graph import RustworkxGraph
    from petritype.plotting.rustworkx_to_graphviz import RustworkxToGraphviz
    net = NetOperations.build([
        Place("In", int, [1]), Place("Out", int),
        Transition("Chase", keep, timing=Timings.every(Parameter("cadence"), anchor=Parameter("anchor")),
                   net_time_deadline=Timings.after(Parameter("grace")), tries=3,
                   wait_between_tries=Timings.doubling(Parameter("pause")),
                   inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")]),
    ], params={"cadence": MINUTE, "anchor": NINE, "grace": 5 * MINUTE, "pause": SECOND}, clock=Clock.simulated(NINE))
    node_attrs, arc_attrs = RustworkxToGraphviz.activation_coloured_attr_functions(net)
    source = RustworkxToGraphviz.dot_source(RustworkxGraph.from_net(net), node_attrs, arc_attrs)
    result = subprocess.run(["dot", "-Tjson"], input=source.encode(), capture_output=True, check=True)
    assert b"Warning" not in result.stderr, result.stderr
    [box] = [node for node in json.loads(result.stdout)["objects"] if node.get("shape") == "box"]
    assert box["label"] == (
        "Chase\nevery <cadence> from <anchor>\nlands by after <grace>\ntries 3, waits <pause> doubling\n(keep)"
    )


def test_an_untimed_transition_has_no_timing_row():
    assert rows(Transition("T", keep, priority=5, auto_concurrency=2)) == ["T", "×2", "priority 5", "(keep)"]


@pytest.mark.parametrize("length, words", [
    (5 * MINUTE, "5min"),
    (90 * SECOND, "90s"),
    (2 * HOUR, "2h"),
    (24 * HOUR, "1d"),
    (1500 * MS, "1500ms"),
    (1500 * US, "1.5ms"),
    (500 * US, "0.5ms"),
    (1001 * US, "1.001ms"),
    (datetime.timedelta(0), "0s"),
])
def test_a_length_is_written_by_the_one_public_writer_as_a_drawing_writes_it(length, words):
    assert Timings.length_words(length) == words


def test_the_writer_of_a_length_refuses_one_below_zero_and_one_that_is_no_timedelta():
    with pytest.raises(ValueError, match="is -1 seconds; it is 0 or more"):
        Timings.length_words(-SECOND)
    with pytest.raises(TypeError, match="is a timedelta, not int"):
        Timings.length_words(5)  # type: ignore[arg-type]


def test_a_timings_words_a_rechecks_and_the_drawing_write_a_length_with_the_one_writer(monkeypatch):
    """Every row that writes a length writes it with ``Timings.length_words``."""
    monkeypatch.setattr(Timings, "length_words", staticmethod(lambda length: f"<{length.total_seconds():g}>"))
    transition = Transition(
        "Load", keep, timing=Timings.every(10 * SECOND), net_time_deadline=Timings.after(MINUTE),
        reads_external_state=ExternalState(what="the sky", recheck_every=SECOND), inputs=[Arcs.take("x", "P")],
    )
    assert Timings.after(90 * SECOND).words() == "after <90>"
    assert ExternalState(recheck_every=SECOND).words() == "reads external state, rechecked every <1>"
    assert rows(transition) == [
        "Load", "every <10>", "lands by after <60>", "reads external state: the sky, rechecked every <1>", "(keep)",
    ]
