"""How many times a batch firing may carry by the amounts its arcs move: the most for which
the whole firing fits, each arc's amount multiplied once by the times (``BatchAmounts``)."""

import pytest

from petritype.core.quantities import (
    BatchAmounts, BatchAmountsAt, QuantityHolds, QuantityLevels, QuantityLimits,
)

of_firing = QuantityHolds.of_firing
TOP = 2**63 - 1


def at(kind, number, *holds, minimum=0, capacity=None, absolute_tolerance=None, **arcs) -> BatchAmountsAt:
    limits = QuantityLimits(kind=kind, minimum=minimum, capacity=capacity, absolute_tolerance=absolute_tolerance)
    return BatchAmountsAt(standing=QuantityLevels.standing(limits, number, holds), **arcs)


def most(*places, limit=TOP) -> int:
    return BatchAmounts.most_times(places, limit)


def test_what_several_times_come_to_is_one_multiplication():
    assert BatchAmounts.of_times(3, 0.1) == 0.30000000000000004
    assert BatchAmounts.of_times(7, 0.1) == 0.7000000000000001 != QuantityHolds.total("real", [0.1] * 7)
    assert BatchAmounts.of_times(6, 0.1) == 0.6000000000000001 != BatchAmounts.of_times(5, 0.1) + 0.1
    assert BatchAmounts.of_times(TOP, 2) == 2 * TOP


def test_syrup_a_tenth_at_a_time():
    """0.7 for 7 bottles of 0.1, which come to 0.7000000000000001."""
    assert most(at("real", 0.7, take=0.1)) == 7
    assert most(at("real", 0.6999, take=0.1)) == 6
    assert most(at("real", 0.6999, take=0.1, absolute_tolerance=0.001)) == 7
    assert most(at("whole", 700, take=100)) == 7
    assert most(at("real", 0.3, take=0.1)) == 3


def test_syrup_and_crates():
    """Each time takes 3 of 20 and puts 2 where there is room for 5; 5 orders wait."""
    syrup, crates = at("whole", 20, take=3), at("whole", 4, capacity=9, put=2)
    assert (most(syrup, limit=5), most(crates, limit=5), most(syrup, crates, limit=5)) == (5, 2, 2)
    assert most(at("whole", 20, take=3, at_least=15), crates, limit=5) == 1, "17 are left"


def test_nothing_but_the_limit_given_bounds_it_where_no_amount_does():
    assert most(limit=5) == 5
    assert most(at("whole", 20, take=3), limit=0) == 0
    assert most(at("whole", 5, read=5), limit=4) == 4, "a read is made once"
    assert most(at("whole", 4, read=5), limit=4) == 0
    assert most(at("whole", 5, at_least=5), limit=4) == 4


def test_the_minimum_and_every_read_are_left_after_every_time():
    assert most(at("whole", 10, minimum=1, take=2)) == 4
    assert most(at("whole", 10, minimum=1, take=2, read=5)) == 2
    assert most(at("whole", 10, of_firing("whole", read=7), minimum=1, take=2)) == 1
    assert most(at("whole", -20, minimum=-30, take=3)) == 3


def test_a_put_is_judged_beside_what_the_whole_take_leaves():
    assert most(at("whole", 9, capacity=9, take=2, put=2)) == 4
    assert most(at("whole", 8, capacity=9, take=1, put=2)) == 1
    assert most(at("whole", 1, capacity=9, take=1, put=3)) == 1, "one more would leave less than 0"


def test_the_tolerance_counts_once_for_the_firing_and_not_for_each_time():
    assert most(at("real", 1.25, take=0.5, absolute_tolerance=0.25)) == 3
    assert most(at("real", 1.25, take=0.5, absolute_tolerance=0.2499)) == 2
    assert most(at("real", 1.0, take=0.5, absolute_tolerance=0.5)) == 2, "one time is no more than what is allowed"
    assert most(at("real", 1.0, capacity=2.0, put=0.5, absolute_tolerance=0.25)) == 2
    assert most(at("real", 1.0, take=0.25, at_least=0.5, absolute_tolerance=0.25)) == 3


def test_a_large_batch_is_worked_out_and_not_counted():
    assert most(at("whole", TOP, take=1)) == TOP
    assert most(at("whole", 0, put=3)) == TOP // 3, "the range holds a put where no capacity is declared"
    assert most(at("real", 0.0, put=1e-12)) == TOP
    assert most(at("real", 1e300, take=1e290)) == 10**10
    assert most(at("real", 1e300, take=1.0)) == 0, "one time is too small to change the number"
    assert most(at("real", 0.0, put=1e300)) == 179769313
    assert most(at("real", 1e9, take=1e-3, absolute_tolerance=1e-6)) == 10**12, "1 is allowed of 1e9, more than one time"


def test_rounding_makes_no_number_of_times_miss_at_a_full_place_given_back_what_is_taken():
    """2.1 less 0.2 leaves room for 0.19999999999999996, which is 0.2 there."""
    full = {"capacity": 2.1, "take": 0.1, "put": 0.1}
    vat = at("real", 2.1, **full)
    assert [BatchAmounts.fits(vat, times) for times in range(1, 6)] == [True] * 5
    assert [most(vat, limit=limit) for limit in range(1, 6)] == [1, 2, 3, 4, 5]


def at_the_edge() -> BatchAmountsAt:
    return at("real", 0.9, capacity=0.9000000000000002, take=0.1, put=0.10000000000000006)


def test_where_each_time_adds_a_step_or_so_rounding_may_still_make_one_number_miss_and_a_larger_one_fit():
    """Two steps of a float are left, and each time adds less than one. The answer always fits, found
    by halving."""
    vat = at_the_edge()
    assert [BatchAmounts.fits(vat, times) for times in range(1, 9)] == [True] * 4 + [False, True, False, False]
    assert [most(vat, limit=limit) for limit in range(4, 9)] == [4, 4, 4, 6, 6], "always halved the same way"


def test_beside_such_a_place_every_other_bounds_it_and_the_least_is_tried_where_the_halving_finds_less():
    vat = at_the_edge()
    assert most(vat, at("real", 0.301, take=0.1)) == 3
    assert most(at("whole", 6, take=1), vat, limit=6) == 4, "6 would fit, and halving passes it by"
    assert BatchAmounts.most_times((vat,), 6, least=6) == 6
    assert BatchAmounts.most_times((vat,), 6, least=5) == 4, "5 times do not fit, so the least is not had"


def test_the_whole_put_and_the_whole_take_are_finite_numbers():
    """1e300 may be moved 179769313 times: once more comes to an infinity, which no real number is."""
    end = 1.7976931348623157e308
    assert 179769313 * 1e300 < end and 179769314 * 1e300 == float("inf")
    assert most(at("real", 1e9, take=1.0, put=1e300), limit=10**9) == 179769313
    assert most(at("real", end, take=1e300, put=1e300), limit=10**9) == 179769313
    assert most(at("real", 0.0, put=1e300)) == most(at("real", end, take=1e300)) == 179769313
    assert BatchAmounts.most_times((at("real", 1e9, take=1.0, put=1e300),), 10**9, least=179769314) == 179769313


def test_the_whole_put_and_the_whole_take_are_64_bit_numbers():
    """A place whose range is all there takes no whole amount past 64 bits, though what the put adds
    beyond the take has room."""
    deep = {"minimum": -(2**63)}
    vat = at("whole", 0, **deep, take=2**61, put=2**62)
    assert [BatchAmounts.fits(vat, times) for times in (1, 2, 3)] == [True, False, False]
    assert most(vat) == most(at("whole", 0, **deep, put=2**62)) == most(at("whole", TOP, **deep, take=2**62)) == 1
    assert most(at("whole", 0, **deep, take=2**62 - 2, put=2**62 - 1)) == 2, "one less than the end, twice"
    assert most(at("whole", 0, **deep, take=1, put=TOP)) == most(at("whole", 0, put=TOP)) == 1, "the end itself fits"


def test_it_takes_few_reckonings_whatever_the_number(monkeypatch):
    """Past 2**53 the division is some steps out, and those are not gone through one by one."""
    def filled(room, **arcs):
        return at("real", 0.0, capacity=room, **arcs)

    fits, asked = BatchAmounts.fits, []
    monkeypatch.setattr(BatchAmounts, "fits", staticmethod(lambda place, times: (asked.append(times), fits(place, times))[1]))
    for place in (filled(7e16, put=0.3), filled(7e16, put=0.7), filled(9e16, put=0.3), at("whole", 10**18, take=7), at(
        "whole", 0, minimum=-(2**63), take=600, put=1000), at(
        "real", 0.0, minimum=-8081679119907268.0, take=0.0007761968982589478, at_least=-3409721626161520.5,
    )):
        asked.clear()
        times = most(place)
        assert fits(place, times) and not fits(place, times + 1) and len(asked) <= 24, (times, asked)


@pytest.mark.parametrize("kind", ["whole", "real"])
def test_it_is_the_most_found_by_trying_each(kind):
    for number in range(0, 40):
        for one in (1, 2, 3, 7):
            stock, each = (number, one) if kind == "whole" else (number / 10, one / 10)
            place = at(kind, stock, take=each, absolute_tolerance=None if kind == "whole" else 1e-9)
            tried = max(times for times in range(0, 45) if BatchAmounts.fits(place, times))
            assert most(place) == tried == number // one
