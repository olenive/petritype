"""Stage 3 property and stateful tests: simulated clock, timed transitions, deadlines, and retries.

Covers ``rules/time.md`` and the timing/deadline rules of ``rules/firing.md``:
- Stateless arithmetic properties for ``after``, ``every`` (arbitrary anchors
  and sub-millisecond rounding), ``daily_at`` (arbitrary UTC offsets, midnight
  wrap, leap days), and ``doubling``.
- Stateful machine on a simulated clock at rate 0 interleaving ``advance`` (to
  instant, by length, to next due), ``fire``, ``step``, ``catch_up``,
  ``set_parameter``, ``switch_on``/``switch_off``, ``net_time_deadline``, and
  multi-try waits, with a guard that may fail at any stage of the working out, and
  the status of each transition its entry in the listing throughout.
"""

from __future__ import annotations

import asyncio
import datetime
from typing import Any, Optional

import pytest
from hypothesis import given, settings, strategies as st
from hypothesis.stateful import RuleBasedStateMachine, initialize, invariant, rule

from petritype import (
    Arcs,
    Clock,
    DueFirstError,
    Guards,
    FiringCounts,
    Net,
    NetOperations,
    NestedNets,
    NotDueError,
    Parameter,
    PetritypeError,
    Place,
    Timings,
    Transition,
    TransitionStatuses,
)
from petritype.core.clock import ClockStates, EPOCH

from .strategies import utc_ms_datetimes

pytestmark = pytest.mark.property

UTC = datetime.timezone.utc
MS = datetime.timedelta(milliseconds=1)
SECOND = datetime.timedelta(seconds=1)


def _to_ms(dt: datetime.datetime) -> int:
    return (dt.astimezone(UTC) - EPOCH) // MS


def _ceil_ms(microseconds: int) -> int:
    return -((-microseconds) // 1000)


# --- Stateless timing arithmetic properties ----------------------------------------------------


@given(
    start1=utc_ms_datetimes(),
    delta_start_ms=st.integers(min_value=0, max_value=10_000_000),
    length_us=st.integers(min_value=0, max_value=7 * 86_400_000_000),
)
def test_after_timing_properties(
    start1: datetime.datetime,
    delta_start_ms: int,
    length_us: int,
) -> None:
    s1 = _to_ms(start1)
    s2 = s1 + delta_start_ms
    length = datetime.timedelta(microseconds=length_us)
    timing = Timings.after(length)

    d1 = Timings.standard_due(timing, s1, {}, "T")
    d2 = Timings.standard_due(timing, s2, {}, "T")

    # Whole millisecond, exact ceil rounding, never before start, monotonic in start
    assert isinstance(d1, int) and ClockStates.instant(d1).microsecond % 1000 == 0
    assert d1 >= s1
    assert d1 == _ceil_ms(s1 * 1000 + length_us)
    assert d1 <= d2


@given(
    start1=utc_ms_datetimes(),
    delta_start_ms=st.integers(min_value=0, max_value=100_000),
    length_us=st.one_of(
        st.integers(min_value=1, max_value=10_000),  # sub-ms and few-ms edge cases
        st.integers(min_value=1_000, max_value=3 * 86_400_000_000),
    ),
    use_anchor=st.booleans(),
    anchor_dt=st.datetimes(
        min_value=datetime.datetime(1970, 1, 1),
        max_value=datetime.datetime(2035, 12, 31, 23, 59, 59),
    ),
    anchor_offset_min=st.integers(min_value=-12 * 60, max_value=14 * 60),
)
def test_every_timing_properties(
    start1: datetime.datetime,
    delta_start_ms: int,
    length_us: int,
    use_anchor: bool,
    anchor_dt: datetime.datetime,
    anchor_offset_min: int,
) -> None:
    s1 = _to_ms(start1)
    s2 = s1 + delta_start_ms
    length = datetime.timedelta(microseconds=length_us)
    anchor: Optional[datetime.datetime] = None
    if use_anchor:
        tz = datetime.timezone(datetime.timedelta(minutes=anchor_offset_min))
        anchor = anchor_dt.replace(tzinfo=tz)

    timing = Timings.every(length, anchor=anchor)
    d1 = Timings.standard_due(timing, s1, {}, "T")
    d2 = Timings.standard_due(timing, s2, {}, "T")

    # Whole millisecond and strictly after start (time.md 5, 9)
    assert isinstance(d1, int) and ClockStates.instant(d1).microsecond % 1000 == 0
    assert d1 > s1
    assert d2 > s2

    # Exact grid property: first point strictly after start_us on anchor_us + k * length_us
    anchor_us = 0 if anchor is None else (anchor.astimezone(UTC) - EPOCH) // datetime.timedelta(microseconds=1)
    s1_us = s1 * 1000
    k = (s1_us - anchor_us) // length_us + 1
    grid_prev = anchor_us + (k - 1) * length_us
    grid_next = anchor_us + k * length_us
    assert grid_prev <= s1_us < grid_next
    assert d1 == _ceil_ms(grid_next)

    # Monotonic in start
    assert d1 <= d2


@given(
    start1=utc_ms_datetimes(),
    delta_start_ms=st.integers(min_value=0, max_value=2 * 86_400_000),
    hour=st.integers(min_value=0, max_value=23),
    minute=st.integers(min_value=0, max_value=59),
    second=st.one_of(st.none(), st.integers(min_value=0, max_value=59)),
    offset_sign=st.sampled_from(("+", "-")),
    offset_h=st.integers(min_value=0, max_value=23),
    offset_m=st.integers(min_value=0, max_value=59),
)
def test_daily_at_timing_properties(
    start1: datetime.datetime,
    delta_start_ms: int,
    hour: int,
    minute: int,
    second: Optional[int],
    offset_sign: str,
    offset_h: int,
    offset_m: int,
) -> None:
    time_text = f"{hour:02d}:{minute:02d}" if second is None else f"{hour:02d}:{minute:02d}:{second:02d}"
    offset_text = f"{offset_sign}{offset_h:02d}:{offset_m:02d}"
    expected_second = 0 if second is None else second

    s1 = _to_ms(start1)
    s2 = s1 + delta_start_ms
    timing = Timings.daily_at(time_text, offset_text)

    d1 = Timings.standard_due(timing, s1, {}, "T")
    d2 = Timings.standard_due(timing, s2, {}, "T")

    # Whole millisecond, strictly after start, at most 24h after start, monotonic in start
    assert isinstance(d1, int) and ClockStates.instant(d1).microsecond % 1000 == 0
    assert s1 < d1 <= s1 + 86_400_000
    assert d1 <= d2

    # In the declared fixed UTC offset, due lands on the exact requested time of day
    sign = -1 if offset_sign == "-" else 1
    tz = datetime.timezone(datetime.timedelta(minutes=sign * (offset_h * 60 + offset_m)))
    local = ClockStates.instant(d1).astimezone(tz)
    assert (local.hour, local.minute, local.second, local.microsecond) == (hour, minute, expected_second, 0)

    # No earlier occurrence on the same schedule is strictly after start1
    prev_ms = d1 - 86_400_000
    assert prev_ms <= s1


@given(
    start1=utc_ms_datetimes(),
    delta_start_ms=st.integers(min_value=0, max_value=100_000),
    length_us=st.integers(min_value=1, max_value=60_000_000),
    try1=st.integers(min_value=1, max_value=6),
    try_delta=st.integers(min_value=1, max_value=4),
)
def test_doubling_wait_properties(
    start1: datetime.datetime,
    delta_start_ms: int,
    length_us: int,
    try1: int,
    try_delta: int,
) -> None:
    s1 = _to_ms(start1)
    s2 = s1 + delta_start_ms
    try2 = try1 + try_delta
    timing = Timings.doubling(datetime.timedelta(microseconds=length_us))

    d1 = Timings.standard_due(timing, s1, {}, "T", what="wait between tries", try_number=try1)
    d2 = Timings.standard_due(timing, s1, {}, "T", what="wait between tries", try_number=try2)
    d1_later = Timings.standard_due(timing, s2, {}, "T", what="wait between tries", try_number=try1)

    assert d1 > s1
    assert d1 == _ceil_ms(s1 * 1000 + (length_us << (try1 - 1)))
    assert d2 == _ceil_ms(s1 * 1000 + (length_us << (try2 - 1)))
    assert d1 <= d2
    if length_us >= 1000:
        assert d1 < d2
    assert d1 <= d1_later


# --- Stateful simulated clock machine (rate 0) -------------------------------------------------


def _clock_snapshot(net: Net) -> dict[str, Any]:
    return {
        "now": NetOperations.now(net),
        "places": {p.name: (list(p.tokens), p.token_ids) for p in net.places if isinstance(p, Place)},
        "counts": FiringCounts.by_transition(net),
        "switched_off": net.switched_off,
        "params": dict(net.params),
        "between_tries": tuple(
            (f.firing, f.transition, f.try_number, f.next_try_at, f.deadline_at)
            for f in NetOperations.firings_between_tries(net)
        ),
    }


@st.composite
def _clock_spec(draw: st.DrawFn) -> dict[str, Any]:
    return {
        "start": draw(utc_ms_datetimes(min_year=2024, max_year=2027)),
        "delay_ms": draw(st.sampled_from((0, 500, 1000, 2500, 5000))),
        "retry_wait_ms": draw(st.sampled_from((500, 1000, 2000))),
        "deadline_ms": draw(st.sampled_from((800, 1500, 3500))),
        "fail_retry": draw(st.booleans()),
        "init_timed": draw(st.integers(min_value=0, max_value=3)),
        "init_low": draw(st.integers(min_value=0, max_value=3)),
        "init_retry": draw(st.integers(min_value=0, max_value=2)),
        "init_instant": draw(st.integers(min_value=0, max_value=2)),
        "init_picky": draw(st.integers(min_value=0, max_value=3)),
        "picky_fails": draw(st.booleans()),
    }


class PickyError(RuntimeError):
    """What ``Picky``'s guard raises."""


class SimulatedClockMachine(RuleBasedStateMachine):
    """Stateful machine on a still simulated clock (rate 0) exercising timing, priority, deadlines, and retries.

    ``Picky``, of priority 7, may fire twice at once, and its guard raises for any
    token but 0 while the parameter ``picky_fails`` holds: with 0 the oldest of two
    tokens or more, it fails only as its enabling degree is worked out, and with 0
    gone, as its binding is searched for. A fire or a step that meets the failure
    raises it."""

    def __init__(self) -> None:
        super().__init__()
        self.net: Optional[Net] = None
        self.prev_now: Optional[datetime.datetime] = None
        self.instant_function_calls: int = 0

    @initialize(spec=_clock_spec())
    def init_net(self, spec: dict[str, Any]) -> None:
        self.instant_function_calls = 0

        def timed_function(x: int) -> int:
            return x + 1

        def low_function(x: int) -> int:
            return x + 10

        def retry_function(x: int, fail_retry: bool) -> int:
            if fail_retry:
                raise RuntimeError("retry fail")
            return x + 100

        def instant_deadline_function(x: int) -> int:
            self.instant_function_calls += 1
            return x

        def picky_guard(x: int, picky_fails: bool) -> bool:
            if picky_fails and x != 0:
                raise PickyError(f"Picky's guard fails for {x}")
            return True

        self.net = NetOperations.build(
            [
                Place("TimedIn", int, list(range(spec["init_timed"]))),
                Place("LowIn", int, list(range(spec["init_low"]))),
                Place("RetryIn", int, list(range(spec["init_retry"]))),
                Place("InstantIn", int, list(range(spec["init_instant"]))),
                Place("PickyIn", int, list(range(spec["init_picky"]))),
                Place("Out", int),
                Transition(
                    "Timed",
                    timed_function,
                    priority=10,
                    timing=Timings.after(Parameter("delay")),
                    inputs=[Arcs.take("x", "TimedIn")],
                    outputs=[Arcs.output("out", "Out")],
                    inline=True,
                ),
                Transition(
                    "Low",
                    low_function,
                    priority=0,
                    inputs=[Arcs.take("x", "LowIn")],
                    outputs=[Arcs.output("out", "Out")],
                    inline=True,
                ),
                Transition(
                    "RetryDeadline",
                    retry_function,
                    priority=5,
                    tries=3,
                    wait_between_tries=Timings.after(Parameter("retry_wait")),
                    net_time_deadline=Timings.after(Parameter("deadline_len")),
                    inputs=[Arcs.take("x", "RetryIn")],
                    outputs=[Arcs.output("out", "Out")],
                    inline=True,
                ),
                Transition(
                    "InstantDeadline",
                    instant_deadline_function,
                    priority=-5,
                    net_time_deadline=Timings.after(datetime.timedelta(0)),
                    inputs=[Arcs.take("x", "InstantIn")],
                    outputs=[Arcs.output("out", "Out")],
                    inline=True,
                ),
                Transition(
                    "Picky",
                    lambda x: x,
                    priority=7,
                    auto_concurrency=2,
                    guard=Guards.function(picky_guard, name="picky_guard"),
                    inputs=[Arcs.take("x", "PickyIn")],
                    outputs=[Arcs.output("out", "Out")],
                    inline=True,
                ),
            ],
            params={
                "delay": datetime.timedelta(milliseconds=spec["delay_ms"]),
                "retry_wait": datetime.timedelta(milliseconds=spec["retry_wait_ms"]),
                "deadline_len": datetime.timedelta(milliseconds=spec["deadline_ms"]),
                "fail_retry": spec["fail_retry"],
                "picky_fails": spec["picky_fails"],
            },
            clock=Clock.simulated(spec["start"], rate=0),
            exposed=True,
            record_events=True,
        )
        self.prev_now = NetOperations.now(self.net)

    @rule(delta_ms=st.sampled_from((-1000, -1, 0, 1, 250, 500, 1000, 3000)))
    def advance_by(self, delta_ms: int) -> None:
        assert self.net is not None
        before = _clock_snapshot(self.net)
        now = before["now"]
        due = NetOperations.next_due(self.net)
        try:
            new_now = NetOperations.advance(self.net, by=datetime.timedelta(milliseconds=delta_ms))
        except ValueError:
            # Negative length must be refused with nothing changed
            assert delta_ms < 0
            assert _clock_snapshot(self.net) == before
            return
        except DueFirstError:
            # Must only be raised when advancing > 0 while something is due or past next_due
            assert delta_ms > 0
            assert due is not None and now + datetime.timedelta(milliseconds=delta_ms) > due
            assert _clock_snapshot(self.net) == before
            return
        assert delta_ms >= 0
        assert new_now == now + datetime.timedelta(milliseconds=delta_ms)
        if delta_ms > 0 and due is not None:
            assert new_now <= due

    @rule(offset_from_due_ms=st.sampled_from((-500, 0, 1, 500)))
    def advance_to_relative_due(self, offset_from_due_ms: int) -> None:
        assert self.net is not None
        before = _clock_snapshot(self.net)
        now = before["now"]
        due = NetOperations.next_due(self.net)
        target = (due if due is not None else now) + datetime.timedelta(milliseconds=offset_from_due_ms)
        try:
            new_now = NetOperations.advance(self.net, to=target)
        except ValueError:
            assert target < now
            assert _clock_snapshot(self.net) == before
            return
        except DueFirstError:
            assert target > now
            assert due is not None and target > due
            assert _clock_snapshot(self.net) == before
            return
        assert new_now == target
        if target > now and due is not None:
            assert target <= due

    @rule()
    def advance_to_next_due(self) -> None:
        assert self.net is not None
        before = _clock_snapshot(self.net)
        now = before["now"]
        due = NetOperations.next_due(self.net)
        try:
            new_now = NetOperations.advance(self.net)
        except ValueError:
            assert due is None
            assert _clock_snapshot(self.net) == before
            return
        except DueFirstError:
            # Already at or past due (something due has not happened)
            assert due is not None and due <= now
            assert _clock_snapshot(self.net) == before
            return
        assert due is not None and due > now
        assert new_now == due

    @rule(transition=st.one_of(st.none(), st.sampled_from(("Timed", "Low", "RetryDeadline", "InstantDeadline"))))
    def fire_transition(self, transition: Optional[str]) -> None:
        assert self.net is not None
        before = _clock_snapshot(self.net)
        # Per firing.md 2, fire first lands/fails overdue firings and launches due retries
        # before judging the requested transition; when none are pending, a refusal is fully atomic.
        had_pending_between = any(
            (f.deadline_at is not None and f.deadline_at <= before["now"])
            or (
                f.next_try_at is not None
                and f.next_try_at <= before["now"]
                and f.transition not in self.net.switched_off
            )
            for f in NetOperations.firings_between_tries(self.net)
        )
        try:
            firing = asyncio.run(NetOperations.fire(self.net, transition, wait=True))
        except NotDueError as err:
            assert transition == "Timed"
            assert err.due > before["now"]
            if not had_pending_between:
                assert _clock_snapshot(self.net) == before
            return
        except PickyError:
            if not had_pending_between:
                assert _clock_snapshot(self.net) == before
            return
        except PetritypeError:
            if not had_pending_between:
                assert _clock_snapshot(self.net) == before
            elif transition is not None:
                # Even if a due retry ran first, no new firing of the refused transition was reserved.
                assert (
                    FiringCounts.of_transition(self.net, transition).reserved
                    == before["counts"][transition].reserved
                )
            return
        if firing is not None and firing.transition == "InstantDeadline":
            # Deadline already reached at launch fails at once without running the transition
            # function (time.md 17)
            assert firing.outcome is not None
            assert not firing.outcome.landed
            assert firing.outcome.kind == "deadline_passed"
            assert self.instant_function_calls == 0

    @rule()
    def step_and_catch_up(self) -> None:
        assert self.net is not None
        try:
            asyncio.run(NetOperations.step(self.net, wait=True))
        except PickyError:
            pass  # what the step launched before it met the failure lands as it catches up
        ended = asyncio.run(NetOperations.catch_up(self.net))
        for f in ended:
            if f.transition == "InstantDeadline":
                assert f.outcome is not None and f.outcome.kind == "deadline_passed"

    @rule(new_delay_ms=st.sampled_from((0, 250, 1000, 3000, 6000)))
    def change_delay_param(self, new_delay_ms: int) -> None:
        """Changing a parameter recomputes ``due`` from the same ``enabled_since`` start (time.md 12)."""
        assert self.net is not None
        since_before = TransitionStatuses.of(self.net, "Timed").enabled_since
        new_delay = datetime.timedelta(milliseconds=new_delay_ms)
        NestedNets.set_param(self.net, "delay", new_delay)
        after = TransitionStatuses.of(self.net, "Timed")
        assert after.enabled_since == since_before
        if after.enabled_since is not None:
            expected_due = ClockStates.instant(
                Timings.standard_due(Timings.after(new_delay), _to_ms(after.enabled_since), {}, "Timed")
            )
            assert after.due == expected_due

    @rule(
        retry_wait_ms=st.sampled_from((500, 1500, 3000)),
        deadline_ms=st.sampled_from((800, 2000, 4000)),
        fail_retry=st.booleans(),
    )
    def change_retry_params(self, retry_wait_ms: int, deadline_ms: int, fail_retry: bool) -> None:
        assert self.net is not None
        NestedNets.set_param(self.net, "retry_wait", datetime.timedelta(milliseconds=retry_wait_ms))
        NestedNets.set_param(self.net, "deadline_len", datetime.timedelta(milliseconds=deadline_ms))
        NestedNets.set_param(self.net, "fail_retry", fail_retry)

    @rule(fails=st.booleans())
    def set_picky_fails(self, fails: bool) -> None:
        assert self.net is not None
        NestedNets.set_param(self.net, "picky_fails", fails)

    @rule(
        transition=st.sampled_from(("Timed", "Low", "RetryDeadline")),
        on=st.booleans(),
    )
    def toggle_switch(self, transition: str, on: bool) -> None:
        assert self.net is not None
        if on:
            NetOperations.switch_on(self.net, transition)
        else:
            NetOperations.switch_off(self.net, transition)

    @rule(place=st.sampled_from(("TimedIn", "LowIn", "RetryIn", "InstantIn", "PickyIn")))
    def add_token(self, place: str) -> None:
        assert self.net is not None
        if len(self.net.place(place).tokens) < 4:
            NestedNets.put(self.net, place, [1])

    @invariant()
    def check_clock_and_timing_invariants(self) -> None:
        assert self.net is not None
        now = NetOperations.now(self.net)
        assert now.microsecond % 1000 == 0
        assert self.prev_now is not None and now >= self.prev_now
        self.prev_now = now

        # InstantDeadline transition function can never have executed
        assert self.instant_function_calls == 0

        # Still-clock advance refusal invariants (time.md 15):
        # 1) While anything is due (next_due <= now), advancing by +1ms is refused atomically.
        # 2) While next_due > now, advancing past next_due is refused atomically.
        due = NetOperations.next_due(self.net)
        if due is not None:
            snap = _clock_snapshot(self.net)
            if due <= now:
                with pytest.raises(DueFirstError):
                    NetOperations.advance(self.net, by=MS)
                assert _clock_snapshot(self.net) == snap
            else:
                with pytest.raises(DueFirstError):
                    NetOperations.advance(self.net, to=due + MS)
                assert _clock_snapshot(self.net) == snap

        # Waiting transitions hold nothing of lower priority back; due transitions hold lower back (time.md 13, 14)
        statuses = TransitionStatuses.of_net(self.net)
        assert {name: TransitionStatuses.of(self.net, name) for name in statuses} == statuses, (
            "the status of one transition is its entry in the listing"
        )
        timed_s = statuses["Timed"]
        low_s = statuses["Low"]
        if timed_s.enabling.enabled:
            assert timed_s.due is not None
            if now < timed_s.due:
                assert not timed_s.firable
                # Timed is waiting: must NOT outrank Low!
                if low_s.enabling.enabled and low_s.outranked_by is not None:
                    assert low_s.outranked_by.transition != "Timed"
            else:
                # Timed is due (highest priority 10, untimed RetryDeadline is 5, Low is 0):
                assert timed_s.firable
                # Advancing by 0 keeps Timed due (time.md 14)
                NetOperations.advance(self.net, by=datetime.timedelta(0))
                assert TransitionStatuses.of_net(self.net)["Timed"].firable
                if low_s.enabling.enabled:
                    assert not low_s.firable
                    assert low_s.outranked_by is not None and low_s.outranked_by.transition == "Timed"


TestSimulatedClock = SimulatedClockMachine.TestCase
TestSimulatedClock.settings = settings(stateful_step_count=20)


@given(
    start=utc_ms_datetimes(min_year=2024, max_year=2027),
    retry_wait_ms=st.integers(min_value=100, max_value=5000),
    deadline_offset_ms=st.integers(min_value=1, max_value=4999),
)
def test_passing_deadline_between_tries_fails_firing_and_returns_token(
    start: datetime.datetime,
    retry_wait_ms: int,
    deadline_offset_ms: int,
) -> None:
    """When a firing's deadline falls before its next try is due, advancing to the deadline fails it (time.md 17)."""
    # Choose deadline strictly before retry_wait (or at retry_wait)
    deadline_ms = min(deadline_offset_ms, retry_wait_ms)
    if deadline_ms == retry_wait_ms:
        # Ensure deadline < retry_wait so deadline arrives strictly while waiting between tries
        retry_wait_ms += 100

    calls = 0

    def always_fail(x: int) -> int:
        nonlocal calls
        calls += 1
        raise RuntimeError("boom")

    net = NetOperations.build(
        [
            Place("In", int, [99]),
            Place("Out", int),
            Transition(
                "T",
                always_fail,
                tries=3,
                wait_between_tries=Timings.after(datetime.timedelta(milliseconds=retry_wait_ms)),
                net_time_deadline=Timings.after(datetime.timedelta(milliseconds=deadline_ms)),
                inputs=[Arcs.take("x", "In")],
                outputs=[Arcs.output("out", "Out")],
                inline=True,
            ),
        ],
        clock=Clock.simulated(start, rate=0),
        exposed=True,
    )
    orig_ids = net.place("In").token_ids

    firing = asyncio.run(NetOperations.fire(net, "T", wait=True))
    assert firing is not None and firing.between_tries and calls == 1
    assert net.place("In").tokens == ()

    # Next due on still clock must be the deadline (earlier than next_try_at)
    expected_deadline = start + datetime.timedelta(milliseconds=deadline_ms)
    assert firing.deadline_at == expected_deadline
    assert NetOperations.next_due(net) == expected_deadline

    # Advancing past the deadline is refused; advancing to the deadline and catching up fails it!
    with pytest.raises(DueFirstError):
        NetOperations.advance(net, to=expected_deadline + MS)
    NetOperations.advance(net, to=expected_deadline)
    ended = asyncio.run(NetOperations.catch_up(net))
    assert len(ended) == 1
    assert ended[0].outcome is not None
    assert not ended[0].outcome.landed
    assert ended[0].outcome.kind == "deadline_passed"
    assert calls == 1, "second try must not run after deadline passed"
    assert list(net.place("In").tokens) == [99]
    assert net.place("In").token_ids == orig_ids
