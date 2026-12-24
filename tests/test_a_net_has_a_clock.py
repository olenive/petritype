"""A tree of nets has one clock: real, following the time of day of its source, or
simulated, with a start, a rate and ``advance``. The clock is chosen when the
outermost net is built and is the real clock unless said; the net holds its state, so
two nets built from one setting have two clocks. A net inside another goes by the
outermost net's clock, and only the outermost net's clock is moved. A net that
leaves a tree, a copy and a duplicate go by a copy of the clock they had; a save
keeps no clock. Every reading is a whole millisecond and never goes back. No test
here sleeps: a source moved by hand (``ManualTime``) stands for real time."""

import asyncio
import copy
import datetime
import math
import pickle
import threading

import pytest
from pydantic import PrivateAttr

from petritype import (
    Arcs, Clock, ClockNotSimulatedError, FiringCounts, FiringInfo, HeldByFiringError, ManualTime, Net, NetJson,
    NetOperations, NotCarriedError, Place, ReadOnlyError, RealTime, SubnetPlace, Templates, Transition,
    TransitionStatuses,
)
from petritype.core.net_components import NestedNets

UTC = datetime.timezone.utc
NINE = datetime.datetime(2026, 12, 12, 9, 0, tzinfo=UTC)
SECOND = datetime.timedelta(seconds=1)
MINUTE = datetime.timedelta(minutes=1)


def bare(clock=None, **build) -> Net:
    return NetOperations.build([Place("P", int, [1])], clock=clock, **build)


class Wall(RealTime):
    """A source whose time of day the test sets, back as well as forward."""

    _at: datetime.datetime = PrivateAttr()

    def __init__(self, at: datetime.datetime) -> None:
        super().__init__()
        self._at = at

    def set(self, at: datetime.datetime) -> None:
        self._at = at

    def time_of_day(self) -> datetime.datetime:
        return self._at

    def elapsed(self) -> float:
        return 0.0


# --- B1: real or simulated, and a rate ------------------------------------------------------


def test_a_clock_is_real_or_simulated_with_a_start_and_a_rate_zero_unless_given():
    assert Clock.real().kind == "real"
    still = Clock.simulated(NINE)
    assert (still.kind, still.start, still.rate) == ("simulated", NINE, 0)
    assert Clock.simulated(NINE, rate=60).rate == 60
    assert Clock.simulated(NINE, 0.5).rate == 0.5
    assert Clock.real().source is None and Clock.simulated(NINE).source is None, "a clock names no source unless given"
    source = ManualTime(NINE)
    assert Clock.real(source).source is source
    assert Clock.simulated(NINE, source=source).source is source


@pytest.mark.parametrize("rate", [-1, -0.001, math.inf, math.nan, True, False, "1", None])
def test_a_rate_that_is_no_finite_number_zero_or_more_is_refused_where_the_clock_is_made(rate):
    with pytest.raises(ValueError, match="rate"):
        Clock.simulated(NINE, rate=rate)


def test_a_start_is_an_instant():
    with pytest.raises(ValueError, match="names no time zone"):
        Clock.simulated(datetime.datetime(2026, 12, 12, 9))
    with pytest.raises(ValueError):
        Clock(kind="simulated")
    with pytest.raises(ValueError, match="no start and no rate"):
        Clock(kind="real", rate=1)
    elsewhere = datetime.timezone(datetime.timedelta(hours=2))
    assert Clock.simulated(datetime.datetime(2026, 12, 12, 11, tzinfo=elsewhere)).start == NINE


def test_a_simulated_clock_starts_no_earlier_than_1970():
    epoch = datetime.datetime(1970, 1, 1, tzinfo=UTC)
    assert NetOperations.now(bare(Clock.simulated(epoch))) == epoch
    for start in (epoch - datetime.timedelta(milliseconds=1), datetime.datetime(1900, 1, 1, tzinfo=UTC)):
        with pytest.raises(ValueError, match="no earlier than 1970-01-01T00:00:00Z"):
            Clock.simulated(start)


LAST = datetime.datetime(9999, 12, 31, 23, 59, 59, 999000, tzinfo=UTC)


def test_a_simulated_clock_starts_no_later_than_the_last_instant_a_nets_clock_keeps():
    assert NetOperations.now(bare(Clock.simulated(LAST))) == LAST
    for start in (LAST + datetime.timedelta(microseconds=1), datetime.datetime.max.replace(tzinfo=UTC)):
        with pytest.raises(ValueError, match="no later than 9999-12-31T23:59:59.999Z, the last instant a net's clock"):
            Clock.simulated(start)


@pytest.mark.parametrize("move", [
    {"to": LAST + datetime.timedelta(microseconds=500)},
    {"to": datetime.datetime.max.replace(tzinfo=UTC)},
    {"by": 2 * MINUTE},
    {"by": datetime.timedelta.max},
])
def test_advance_past_the_last_instant_a_nets_clock_keeps_is_refused_and_moves_nothing(move):
    net = bare(Clock.simulated(LAST - MINUTE))
    with pytest.raises(ValueError, match="past 9999-12-31T23:59:59.999Z, the last instant a net's clock keeps"):
        NetOperations.advance(net, **move)
    assert NetOperations.now(net) == LAST - MINUTE
    assert NetOperations.advance(net, to=LAST) == LAST, "to the last instant itself"


@pytest.mark.parametrize("kind", ["simulated", "simulated, an hour a minute", "real"])
def test_a_clock_that_moves_holds_at_the_last_instant_and_reads_no_later(kind):
    source = ManualTime(LAST - SECOND)
    clock = {
        "simulated": Clock.simulated(LAST - SECOND, rate=1, source=source),
        "simulated, an hour a minute": Clock.simulated(LAST - SECOND, rate=60, source=source),
        "real": Clock.real(source),
    }[kind]
    net = bare(clock)
    for length in (2 * SECOND, datetime.timedelta(days=1)):
        source.move_on(length)
        assert NetOperations.now(net) == LAST, "it holds there"
    if kind != "real":
        assert NetOperations.advance(net, by=datetime.timedelta(0)) == LAST
        NetOperations.set_clock_rate(net, 0)
        assert NetOperations.now(net) == LAST


# --- B2: chosen when the outermost net is built; a setting, not a state ------------------------


def test_a_net_goes_by_the_real_clock_unless_its_build_chooses_another():
    plain = bare()
    with pytest.raises(ClockNotSimulatedError):
        NetOperations.advance(plain, by=SECOND)
    source = ManualTime(NINE)
    assert NetOperations.now(bare(Clock.real(source))) == NINE
    assert NetOperations.now(bare(Clock.simulated(NINE))) == NINE


def test_the_real_clock_of_the_machine_reads_the_machine_time_of_day():
    before = datetime.datetime.now(UTC).replace(microsecond=0)
    reading = NetOperations.now(bare())
    after = datetime.datetime.now(UTC)
    assert before <= reading <= after


def test_two_nets_built_from_one_setting_have_two_clocks():
    setting = Clock.simulated(NINE)
    first, second = bare(setting), bare(setting)
    NetOperations.advance(first, by=MINUTE)
    assert NetOperations.now(first) == NINE + MINUTE
    assert NetOperations.now(second) == NINE


def test_a_clock_is_a_clock_value():
    with pytest.raises(TypeError, match="Clock"):
        bare(NINE)  # type: ignore[arg-type]


# --- B3: a whole millisecond, never back ----------------------------------------------------


def test_a_reading_is_an_aware_utc_instant_of_whole_milliseconds_taken_down():
    source = ManualTime(NINE)
    net = bare(Clock.simulated(NINE, rate=1, source=source))
    source.move_on(datetime.timedelta(microseconds=1999))
    reading = NetOperations.now(net)
    assert reading == NINE + datetime.timedelta(milliseconds=1)
    assert reading.tzinfo is not None and reading.utcoffset() == datetime.timedelta(0)
    real = bare(Clock.real(ManualTime(NINE + datetime.timedelta(microseconds=2999))))
    assert NetOperations.now(real) == NINE + datetime.timedelta(milliseconds=2)


def test_a_reading_never_goes_back_when_the_time_of_day_is_set_back():
    wall = Wall(NINE)
    net = bare(Clock.real(wall))
    assert NetOperations.now(net) == NINE
    wall.set(NINE - datetime.timedelta(hours=1))
    assert NetOperations.now(net) == NINE, "it holds"
    wall.set(NINE - datetime.timedelta(minutes=1))
    assert NetOperations.now(net) == NINE
    wall.set(NINE + datetime.timedelta(milliseconds=1))
    assert NetOperations.now(net) == NINE + datetime.timedelta(milliseconds=1), "until the machine passes it again"


# --- B4: start, plus what it was advanced, plus rate times real time -------------------------


def test_a_simulated_reading_is_its_start_plus_its_advances_plus_its_rate_times_the_real_time_passed():
    source = ManualTime(NINE)
    net = bare(Clock.simulated(NINE, rate=60, source=source))
    source.move_on(SECOND)
    assert NetOperations.now(net) == NINE + MINUTE, "at 60 an hour a minute"
    assert NetOperations.advance(net, by=5 * SECOND) == NINE + MINUTE + 5 * SECOND
    source.move_on(SECOND / 2)
    assert NetOperations.now(net) == NINE + MINUTE + 35 * SECOND
    NetOperations.set_clock_rate(net, 0)
    source.move_on(datetime.timedelta(hours=1))
    assert NetOperations.now(net) == NINE + MINUTE + 35 * SECOND, "at 0 it stands still"
    NetOperations.set_clock_rate(net, 1)
    source.move_on(2 * SECOND)
    assert NetOperations.now(net) == NINE + MINUTE + 37 * SECOND, "at 1 at the speed of real time"


@pytest.mark.parametrize("rates, milliseconds, read", [
    ((0.2, 0.4, 0.4), (1, 1, 1), 1), ((0.2, 0.9, 0.9), (7, 6, 8), 14), ((0.3,), (10,), 3), ((1,), (1001,), 1001), ((1 / 3,), (3,), 1),
    ((1 / 60,), (60,), 1), ((0.999,), (1,), 0), ((0.333333333333,), (3,), 0),
], ids=str)
def test_a_reading_is_what_the_rates_add_up_to_taken_down_once(rates, milliseconds, read):
    """Summed in floats of milliseconds since 1970, each change of the rate lost up to a
    quarter of a microsecond."""
    source, millisecond = ManualTime(NINE), datetime.timedelta(milliseconds=1)
    net = bare(Clock.simulated(NINE, source=source))
    for rate, length in zip(rates, milliseconds):
        NetOperations.set_clock_rate(net, rate)
        source.move_on(length * millisecond)
    for each in (net, copy.deepcopy(net), pickle.loads(pickle.dumps(net))):
        assert NetOperations.now(each) == NINE + read * millisecond
        assert NetOperations.clock_rate(each) == rates[-1]


def test_a_part_of_a_millisecond_an_advance_leaves_is_kept_exactly():
    net = bare(Clock.simulated(NINE))
    microsecond = datetime.timedelta(microseconds=1)
    for _ in range(999):
        assert NetOperations.advance(net, by=microsecond) == NINE
    assert NetOperations.advance(net, by=microsecond) == NINE + 1000 * microsecond
    assert NetOperations.advance(net, to=NINE + 2001 * microsecond) == NINE + 2000 * microsecond
    assert NetOperations.advance(net, by=999 * microsecond) == NINE + 3000 * microsecond


# --- B5: advance ----------------------------------------------------------------------------


def test_advance_goes_to_an_instant_or_by_a_length_and_hands_back_the_reading():
    net = bare(Clock.simulated(NINE))
    assert NetOperations.advance(net, to=NINE + MINUTE) == NINE + MINUTE
    assert NetOperations.advance(net, by=MINUTE) == NINE + 2 * MINUTE
    assert NetOperations.now(net) == NINE + 2 * MINUTE
    assert NetOperations.advance(net, to=NINE + 2 * MINUTE) == NINE + 2 * MINUTE, "to the reading changes nothing"
    assert NetOperations.advance(net, by=datetime.timedelta(0)) == NINE + 2 * MINUTE


def test_advance_by_nothing_or_to_the_reading_is_allowed_when_a_due_instant_is_earlier():
    """When a due instant lies strictly before the clock's reading (e.g. a shortened
    delay parameter), advancing by 0 or to the reading changes nothing and is allowed."""
    from petritype import Parameter, Timings
    from petritype.core.net_components import NestedNets

    net = NetOperations.build(
        [
            Place("In", int, [1]),
            Place("Out", int),
            Transition(
                "T",
                lambda x: x,
                timing=Timings.after(Parameter("delay")),
                inputs=[Arcs.take("x", "In")],
                outputs=[Arcs.output("out", "Out")],
                inline=True,
            ),
        ],
        params={"delay": datetime.timedelta(milliseconds=500)},
        clock=Clock.simulated(NINE, rate=0),
        exposed=True,
    )
    now = NetOperations.advance(net)
    assert now == NINE + datetime.timedelta(milliseconds=500)
    NestedNets.set_param(net, "delay", datetime.timedelta(0))
    assert TransitionStatuses.of(net, "T").due == NINE
    assert NetOperations.advance(net, by=datetime.timedelta(0)) == now
    assert NetOperations.advance(net, to=now) == now


def test_advance_is_refused_on_a_real_clock():
    with pytest.raises(ClockNotSimulatedError) as refused:
        NetOperations.advance(bare(Clock.real(ManualTime(NINE))), to=NINE + MINUTE)
    assert refused.value.act == "advancing the clock"
    assert isinstance(refused.value, RuntimeError)


def test_advance_refuses_going_back_both_kinds_of_target_a_negative_length_and_nothing_due():
    net = bare(Clock.simulated(NINE))
    with pytest.raises(ValueError, match="never goes back"):
        NetOperations.advance(net, to=NINE - datetime.timedelta(milliseconds=1))
    with pytest.raises(ValueError, match="not both"):
        NetOperations.advance(net, to=NINE + MINUTE, by=MINUTE)
    with pytest.raises(ValueError, match="not negative"):
        NetOperations.advance(net, by=-SECOND)
    with pytest.raises(ValueError, match="nothing is due"):
        NetOperations.advance(net)
    with pytest.raises(ValueError, match="names no time zone"):
        NetOperations.advance(net, to=datetime.datetime(2026, 12, 12, 10))
    with pytest.raises(TypeError):
        NetOperations.advance(net, by=60)  # type: ignore[arg-type]
    assert NetOperations.now(net) == NINE, "nothing refused moved it"


def test_advance_refuses_a_net_inside_first_then_a_real_clock_then_a_target_behind():
    inner = NetOperations.build([Place("Seat", int)])
    outer = NetOperations.build([Place("Dock", Net, [inner], nested=True, port=True)], clock=Clock.real(ManualTime(NINE)))
    for target in ({"by": -SECOND}, {"to": NINE - MINUTE}, {"by": SECOND}):
        with pytest.raises(ValueError, match="inside another"):
            NetOperations.advance(inner, **target)
    assert NetOperations.now(outer) == NINE
    real = bare(Clock.real(ManualTime(NINE)))
    for target in ({"by": -SECOND}, {"to": NINE - MINUTE}):
        with pytest.raises(ClockNotSimulatedError):
            NetOperations.advance(real, **target)


def test_a_fraction_of_a_millisecond_is_kept_while_the_reading_stays_whole():
    net = bare(Clock.simulated(NINE))
    half = datetime.timedelta(microseconds=500)
    assert NetOperations.advance(net, by=half) == NINE
    assert NetOperations.advance(net, by=half) == NINE + datetime.timedelta(milliseconds=1)
    assert NetOperations.advance(net, by=SECOND / 4) == NINE + datetime.timedelta(milliseconds=251)


def test_advance_fires_nothing_and_launches_nothing():
    net = NetOperations.build([
        Place("In", int, [1, 2]), Place("Out", int),
        Transition("Move", lambda x: x, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")]),
    ], clock=Clock.simulated(NINE), record_events=True)
    NetOperations.advance(net, by=datetime.timedelta(days=1))
    assert net.drain_events() == []
    assert FiringCounts.of_net(net).launched == 0
    assert net.place("In").tokens == [1, 2]


# --- B6: set_clock_rate ---------------------------------------------------------------------


def test_a_rate_set_leaves_the_reading_as_it_was():
    source = ManualTime(NINE)
    net = bare(Clock.simulated(NINE, rate=1, source=source))
    source.move_on(10 * SECOND)
    before = NetOperations.now(net)
    NetOperations.set_clock_rate(net, 60)
    assert NetOperations.now(net) == before == NINE + 10 * SECOND
    source.move_on(SECOND)
    assert NetOperations.now(net) == NINE + 70 * SECOND


def test_a_rate_is_refused_on_a_real_clock_and_where_it_is_no_finite_number_zero_or_more():
    with pytest.raises(ClockNotSimulatedError):
        NetOperations.set_clock_rate(bare(), 1)
    net = bare(Clock.simulated(NINE))
    for rate in (-1, math.inf, math.nan, True, "2"):
        with pytest.raises(ValueError, match="rate"):
            NetOperations.set_clock_rate(net, rate)  # type: ignore[arg-type]


def test_set_clock_rate_refuses_a_net_inside_first_then_a_real_clock_then_a_bad_rate():
    for clock in (Clock.real(), Clock.simulated(NINE)):
        _outer, sub, _carried = tree(clock)
        with pytest.raises(ValueError, match="inside another"):
            NetOperations.set_clock_rate(sub, -1)
    with pytest.raises(ClockNotSimulatedError):
        NetOperations.set_clock_rate(bare(), -1)
    with pytest.raises(ClockNotSimulatedError):
        NetOperations.set_clock_rate(bare(), math.nan)


def test_the_source_of_real_time_is_read_of_the_clock_and_a_net_inside_tells_the_trees():
    assert type(NetOperations.real_time(bare())) is RealTime, "the machine's unless another is given"
    source = ManualTime(NINE)
    assert NetOperations.real_time(bare(Clock.real(source))) is source
    assert NetOperations.real_time(bare(Clock.simulated(NINE, source=source))) is source
    outer, sub, carried = tree(Clock.simulated(NINE, source=source))
    assert NetOperations.real_time(sub) is NetOperations.real_time(carried) is source, "built with others, they read the tree's"
    other = ManualTime(NINE)
    NetOperations.set_clock(outer, Clock.real(other))
    assert NetOperations.real_time(outer) is NetOperations.real_time(sub) is other


def test_the_rate_is_read_of_a_simulated_clock_and_none_of_a_real_one_and_a_net_inside_tells_the_trees():
    assert NetOperations.clock_rate(bare()) is None
    assert NetOperations.clock_rate(bare(Clock.real(ManualTime(NINE)))) is None
    net = bare(Clock.simulated(NINE, rate=60, source=ManualTime(NINE)))
    assert NetOperations.clock_rate(net) == 60
    NetOperations.set_clock_rate(net, 0.5)
    assert NetOperations.clock_rate(net) == 0.5
    outer, sub, carried = tree(Clock.simulated(NINE, rate=2, source=ManualTime(NINE)))
    assert NetOperations.clock_rate(sub) == NetOperations.clock_rate(carried) == 2
    assert NetOperations.clock_rate(tree(Clock.real())[1]) is None, "built simulated, it goes by the real clock"


# --- B7: one clock for a tree ---------------------------------------------------------------


def tree(clock: Clock) -> tuple[Net, Net, Net]:
    """An outer net with a subnet and a net its token carries, each built with a clock
    of its own."""
    sub = NetOperations.build([Place("Bay", int, port=True)], clock=Clock.simulated(NINE - datetime.timedelta(days=1)))
    carried = NetOperations.build([Place("Hold", int)], clock=Clock.real(ManualTime(NINE + datetime.timedelta(days=9))))
    outer = NetOperations.build([
        SubnetPlace("Level", sub), Place("Dock", Net, [carried], nested=True, port=True),
    ], clock=clock)
    return outer, sub, carried


def test_a_net_inside_goes_by_the_clock_of_the_outermost_net_whatever_it_was_built_with():
    outer, sub, carried = tree(Clock.simulated(NINE))
    assert NetOperations.now(sub) == NetOperations.now(carried) == NINE
    NetOperations.advance(outer, by=MINUTE)
    assert NetOperations.now(sub) == NetOperations.now(carried) == NINE + MINUTE


def test_the_clock_of_a_tree_is_moved_through_its_outermost_net_only():
    outer, sub, carried = tree(Clock.simulated(NINE))
    for inner in (sub, carried):
        with pytest.raises(ValueError, match="inside another"):
            NetOperations.advance(inner, by=MINUTE)
        with pytest.raises(ValueError, match="inside another"):
            NetOperations.set_clock_rate(inner, 1)
    assert NetOperations.now(outer) == NINE


def test_a_net_that_enters_a_tree_goes_by_its_clock_from_then_on():
    traveller = NetOperations.build([Place("Seat", int)], clock=Clock.simulated(NINE - datetime.timedelta(days=3)))
    inside = NetOperations.build([Place("Bunk", int)], clock=Clock.simulated(NINE - datetime.timedelta(days=5)))
    outer = NetOperations.build([Place("Dock", Net, nested=True, port=True)], clock=Clock.simulated(NINE))
    carrier = NetOperations.build([Place("Deck", Net, [inside], nested=True, port=True)])
    NestedNets.put(outer, "Dock", [traveller, carrier])
    assert NetOperations.now(traveller) == NetOperations.now(carrier) == NetOperations.now(inside) == NINE
    NetOperations.advance(outer, by=SECOND)
    assert NetOperations.now(inside) == NINE + SECOND


# --- B8: a net that leaves, a copy, a duplicate ------------------------------------------------


def test_a_net_that_leaves_a_tree_goes_by_a_copy_of_the_clock_it_had():
    source = ManualTime(NINE)
    traveller = NetOperations.build([Place("Seat", int)])
    outer = NetOperations.build(
        [Place("Dock", Net, [traveller], nested=True, port=True)], clock=Clock.simulated(NINE, rate=1, source=source),
    )
    source.move_on(10 * SECOND)
    [taken] = NestedNets.take(outer, "Dock")
    assert taken is traveller
    assert NetOperations.now(traveller) == NINE + 10 * SECOND, "the same reading"
    source.move_on(5 * SECOND)
    assert NetOperations.now(traveller) == NINE + 15 * SECOND, "the same rate and source"
    NetOperations.advance(outer, by=datetime.timedelta(hours=1))
    assert NetOperations.now(traveller) == NINE + 15 * SECOND, "the tree's clock moves it no more"
    NetOperations.advance(traveller, by=MINUTE)
    assert NetOperations.now(traveller) == NINE + MINUTE + 15 * SECOND
    assert NetOperations.now(outer) == NINE + datetime.timedelta(hours=1, seconds=15)


def test_a_net_that_left_and_is_moved_first_leaves_the_tree_its_clock():
    traveller = NetOperations.build([Place("Seat", int)])
    outer = NetOperations.build([Place("Dock", Net, [traveller], nested=True, port=True)], clock=Clock.simulated(NINE))
    NestedNets.take(outer, "Dock")
    NetOperations.advance(traveller, by=MINUTE)
    assert NetOperations.now(outer) == NINE
    NetOperations.set_clock_rate(traveller, 5)
    NetOperations.advance(outer, by=SECOND)
    assert NetOperations.now(traveller) == NINE + MINUTE


def test_a_copy_goes_by_a_clock_of_its_own_that_starts_as_a_copy():
    source = ManualTime(NINE)
    net = bare(Clock.simulated(NINE, rate=1, source=source))
    NetOperations.advance(net, by=MINUTE)
    for twin in (copy.deepcopy(net), copy.copy(net), net.model_copy()):
        assert NetOperations.now(twin) == NetOperations.now(net)
        NetOperations.advance(twin, by=datetime.timedelta(hours=1))
        assert NetOperations.now(net) == NINE + MINUTE
    twin = copy.deepcopy(net)
    source.move_on(SECOND)
    assert NetOperations.now(twin) == NetOperations.now(net) == NINE + MINUTE + SECOND, "the same source"
    with pytest.raises(ClockNotSimulatedError):
        NetOperations.advance(copy.deepcopy(bare(Clock.real(source))), by=SECOND)


def test_a_duplicate_of_a_net_inside_takes_a_copy_of_the_tree_clock_and_its_nets_go_by_it():
    outer, sub, carried = tree(Clock.simulated(NINE))
    duplicate = copy.deepcopy(carried)
    assert NetOperations.now(duplicate) == NINE
    NetOperations.advance(duplicate, by=MINUTE)
    assert NetOperations.now(outer) == NINE
    whole = copy.deepcopy(outer)
    [inner] = whole.place("Dock").tokens
    NetOperations.advance(whole, by=SECOND)
    assert NetOperations.now(inner) == NetOperations.now(whole.subnet("Level")) == NINE + SECOND
    assert NetOperations.now(outer) == NINE


def test_a_pickled_net_keeps_the_kind_reading_and_rate_of_its_clock():
    net = bare(Clock.simulated(NINE, rate=2, source=ManualTime(NINE)))
    NetOperations.set_clock_rate(net, 0)
    NetOperations.advance(net, by=MINUTE)
    loaded = pickle.loads(pickle.dumps(net))
    assert NetOperations.now(loaded) == NINE + MINUTE
    NetOperations.advance(loaded, by=MINUTE)
    assert NetOperations.now(net) == NINE + MINUTE


# --- B9: a transition function moves no clock ---------------------------------------------------


def test_a_transition_function_moves_no_clock_of_its_tree_and_reads_it_from_its_firing():
    met: list[BaseException] = []
    seen: list[datetime.datetime] = []

    def tick(x: int, firing: FiringInfo) -> int:
        seen.append(firing.launched_at)
        for act in (
            lambda: NetOperations.advance(net, by=MINUTE),
            lambda: NetOperations.set_clock_rate(net, 1),
            lambda: NetOperations.now(net),
        ):
            try:
                act()
            except (ReadOnlyError, NotCarriedError) as error:
                met.append(error)
        return x

    net = NetOperations.build([
        Place("In", int, [1]), Place("Out", int),
        Transition("Tick", tick, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")]),
    ], clock=Clock.simulated(NINE))
    firing = asyncio.run(NetOperations.fire(net, wait=True))
    assert [type(error) for error in met] == [ReadOnlyError, ReadOnlyError, NotCarriedError]
    assert firing is not None and firing.outcome is not None and not firing.outcome.landed, "the refusal fails it"
    assert seen == [NINE] and NetOperations.now(net) == NINE


def test_a_transition_function_moves_the_clock_of_a_net_of_another_tree():
    other = bare(Clock.simulated(NINE))
    done = threading.Event()

    def tick(x: int) -> int:
        NetOperations.advance(other, by=MINUTE)
        done.set()
        return x

    net = NetOperations.build([
        Place("In", int, [1]), Place("Out", int),
        Transition("Tick", tick, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")]),
    ])
    firing = asyncio.run(NetOperations.fire(net, wait=True))
    assert firing is not None and firing.outcome is not None and firing.outcome.landed and done.is_set()
    assert NetOperations.now(other) == NINE + MINUTE


def test_a_transition_function_gives_no_clock_to_a_net_of_its_tree_and_reads_no_rate_or_source_of_it():
    met: list[BaseException] = []

    def tick(x: int) -> int:
        for act in (
            lambda: NetOperations.set_clock(net, Clock.simulated(NINE)), lambda: NetOperations.clock_rate(net),
            lambda: NetOperations.real_time(net),
        ):
            try:
                act()
            except (ReadOnlyError, NotCarriedError) as error:
                met.append(error)
        return x

    net = NetOperations.build([
        Place("In", int, [1]), Place("Out", int),
        Transition("Tick", tick, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")]),
    ], clock=Clock.simulated(NINE, rate=3, source=ManualTime(NINE)))
    asyncio.run(NetOperations.fire(net, wait=True))
    assert [type(error) for error in met] == [ReadOnlyError, NotCarriedError, NotCarriedError]
    assert NetOperations.clock_rate(net) == 3


# --- giving a net a new clock ---------------------------------------------------------------------


DAY = datetime.timedelta(days=1)


def test_a_new_clock_made_from_a_setting_is_the_clock_of_the_net_and_every_net_inside_it():
    outer, sub, carried = tree(Clock.real(ManualTime(NINE)))
    NetOperations.set_clock(outer, Clock.simulated(NINE - DAY, rate=2))
    for net in (outer, sub, carried):
        assert (NetOperations.now(net), NetOperations.clock_rate(net)) == (NINE - DAY, 2)
    NetOperations.set_clock_rate(outer, 0)
    NetOperations.advance(outer, by=MINUTE)
    assert NetOperations.now(sub) == NetOperations.now(carried) == NINE - DAY + MINUTE
    NetOperations.set_clock(outer, Clock.real(ManualTime(NINE + DAY)))
    assert (NetOperations.now(carried), NetOperations.clock_rate(carried)) == (NINE + DAY, None)


def test_a_new_clock_reads_the_source_of_the_clock_it_replaces_unless_its_setting_names_one():
    source = ManualTime(NINE)
    net = bare(Clock.real(source))
    NetOperations.set_clock(net, Clock.simulated(NINE - DAY, rate=1))
    source.move_on(5 * SECOND)
    assert NetOperations.now(net) == NINE - DAY + 5 * SECOND, "the source of the clock it replaced"
    other = ManualTime(NINE + DAY)
    NetOperations.set_clock(net, Clock.real(other))
    source.move_on(MINUTE)
    other.move_on(SECOND)
    assert NetOperations.now(net) == NINE + DAY + SECOND, "the source it names"


def test_a_net_that_left_the_tree_keeps_a_copy_of_the_clock_the_tree_replaces():
    traveller = NetOperations.build([Place("Seat", int)])
    outer = NetOperations.build([Place("Dock", Net, [traveller], nested=True, port=True)], clock=Clock.simulated(NINE))
    NestedNets.take(outer, "Dock")
    NetOperations.set_clock(outer, Clock.simulated(NINE + DAY))
    assert NetOperations.now(traveller) == NINE and NetOperations.now(outer) == NINE + DAY
    NetOperations.advance(traveller, by=MINUTE)
    assert NetOperations.now(outer) == NINE + DAY


def test_a_new_clock_is_refused_for_a_net_inside_and_for_anything_but_a_clock():
    outer, sub, carried = tree(Clock.simulated(NINE))
    for inner in (sub, carried):
        with pytest.raises(ValueError, match="inside another"):
            NetOperations.set_clock(inner, Clock.real())
    with pytest.raises(TypeError, match="is a Clock"):
        NetOperations.set_clock(outer, "real")  # type: ignore[arg-type]
    assert NetOperations.now(sub) == NINE and NetOperations.clock_rate(outer) == 0


def test_a_new_clock_is_refused_while_a_firing_anywhere_in_the_tree_is_reserved_or_in_flight_as_a_load_is():
    gate = threading.Event()

    def held(x: int) -> int:
        assert gate.wait(5), "the test never opened the gate"
        return x

    def worker(**transition) -> Net:
        return NetOperations.build([
            Place("In", int, [1]), Place("Out", int),
            Transition("Work", held, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")], **transition),
        ], clock=Clock.simulated(NINE))

    def refusal(act) -> HeldByFiringError:
        with pytest.raises(HeldByFiringError) as refused:
            act()
        assert refused.value.holder == "in_flight"
        return refused.value

    async def go():
        net = worker(waits_for_launch=True)
        await NetOperations.fire(net, "Work")
        loaded = refusal(lambda: NetJson.import_marking(net, {"In": [], "Out": []}))
        given = refusal(lambda: NetOperations.set_clock(net, Clock.simulated(NINE + DAY)))
        assert "'Work' is reserved" in str(given) and "'Work' is reserved" in str(loaded)
        await NetOperations.launch(net, "Work")
        assert "'Work' is in flight" in str(refusal(lambda: NetOperations.set_clock(net, Clock.real())))
        inner = worker(waits_for_launch=True)
        outer = NetOperations.build([Place("Dock", Net, [inner], nested=True, port=True)], clock=Clock.simulated(NINE))
        await NetOperations.fire(inner, "Work")
        assert f"#{inner.net_id}" in str(refusal(lambda: NetOperations.set_clock(outer, Clock.real()))), "inside"
        assert NetOperations.now(outer) == NINE
        gate.set()
        while NetOperations.firings_in_flight(net):
            await asyncio.wait_for(NetOperations.until_returned(net), 5)
            await NetOperations.catch_up(net)
        NetOperations.set_clock(net, Clock.simulated(NINE + DAY))
        assert NetOperations.now(net) == NINE + DAY, "given once the firing has landed"

    asyncio.run(go())


def test_a_restored_net_goes_by_the_real_clock_until_it_is_given_another():
    net = bare(Clock.simulated(NINE))
    restored = NetJson.load_into(bare(), NetJson.save(net))
    assert NetOperations.clock_rate(restored) is None
    NetOperations.set_clock(restored, Clock.simulated(NINE))
    assert (NetOperations.now(restored), NetOperations.clock_rate(restored)) == (NINE, 0)


# --- B10: a save keeps no clock -----------------------------------------------------------------


@pytest.mark.parametrize("chosen", [None, Clock.simulated(NINE)], ids=["real", "simulated"])
def test_a_save_keeps_no_clock_and_a_restored_net_goes_by_the_clock_its_template_builds(chosen):
    """A save keeps the marking, not the clock: the net its template builds goes by the
    real clock unless the template chooses another, which starts afresh."""

    def factory() -> Net:
        return NetOperations.build([Place("P", int, [1])], clock=chosen)

    Templates.register("Clocked", factory)
    try:
        net = Templates.build("Clocked")
        if chosen is not None:
            NetOperations.advance(net, by=MINUTE)
        saved = NetJson.save(net)
        assert "clock" not in saved
        restored = NetJson.restore(saved)
        if chosen is None:
            with pytest.raises(ClockNotSimulatedError):
                NetOperations.advance(restored, by=MINUTE)
        else:
            assert NetOperations.now(restored) == NINE, "at its start, not where the saved net's clock stood"
    finally:
        Templates.forget("Clocked")
