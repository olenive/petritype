"""A simulated clock held to a plain reckoning (``time.md`` 2, 3 and 5): its start, plus
each length it was advanced by, plus each rate times the real time that passed at it,
summed in fractions and taken down to the whole millisecond once, as it is told. The
reading is told now and then on the way, which changes nothing of the sum."""

import datetime
import math
from fractions import Fraction

import pytest
from hypothesis import example, given
from hypothesis import strategies as st

from petritype import Clock, ManualTime, NetOperations, Place

pytestmark = pytest.mark.property

UTC = datetime.timezone.utc
MICROSECOND = datetime.timedelta(microseconds=1)

# A rate as it is written, and the number it says: a decimal, or a fraction no decimal says exactly.
rates = st.one_of(
    st.integers(0, 2000).map(lambda n: (n / 1000, Fraction(n, 1000))),
    st.integers(1, 9_999_999).map(lambda n: (float(f"{n}e-7"), Fraction(n, 10**7))),
    st.tuples(st.integers(1, 90), st.integers(1, 90)).map(lambda pair: (pair[0] / pair[1], Fraction(*pair))),
)
lengths = st.one_of(st.integers(0, 20).map(lambda n: n * 1000), st.integers(0, 5_000_000), st.integers(0, 10**13))
steps = st.lists(st.tuples(st.sampled_from(["run", "run", "advance"]), rates, lengths, st.booleans()), max_size=8)
starts = st.integers(0, 4 * 10**15).map(lambda us: datetime.datetime(1970, 1, 1, tzinfo=UTC) + us * MICROSECOND)

FIFTH, TWO_FIFTHS, NINE_TENTHS = (0.2, Fraction(1, 5)), (0.4, Fraction(2, 5)), (0.9, Fraction(9, 10))
NINE = datetime.datetime(2026, 12, 12, 9, tzinfo=UTC)


@given(start=starts, moved=st.integers(0, 10**13), steps=steps)
@example(start=NINE, moved=0, steps=[("run", rate, 1000, False) for rate in (FIFTH, TWO_FIFTHS, TWO_FIFTHS)])
@example(start=NINE, moved=0, steps=[
    ("run", FIFTH, 7000, False), ("run", NINE_TENTHS, 6000, False), ("run", NINE_TENTHS, 8000, False),
])
def test_a_simulated_clock_reads_the_exact_sum_taken_down_once(start, moved, steps):
    source = ManualTime(NINE)
    source.move_on(moved * MICROSECOND)
    net = NetOperations.build([Place("P", int)], clock=Clock.simulated(start, source=source))
    epoch = datetime.datetime(1970, 1, 1, tzinfo=UTC)
    exact = Fraction((start - epoch) // MICROSECOND)
    for does, (rate, number), length, told in steps:
        if does == "advance":
            NetOperations.set_clock_rate(net, 0)
            NetOperations.advance(net, by=length * MICROSECOND)
            exact += length
        else:
            NetOperations.set_clock_rate(net, rate)
            source.move_on(length * MICROSECOND)
            exact += number * length
        if told:
            assert (NetOperations.now(net) - epoch) // MICROSECOND == math.floor(exact / 1000) * 1000
    assert (NetOperations.now(net) - epoch) // MICROSECOND == math.floor(exact / 1000) * 1000
