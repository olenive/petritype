"""Any story of writes to a quantitative place, against a plain reckoning: each is done or
refused as the limits say, by the one or the other reason, the events add up to the number, and
a save restored and a copy hold it."""

import copy
import json
from fractions import Fraction
from typing import Any

import pytest
from hypothesis import given, strategies as st

from petritype import AmountAdded, AmountRemoved, BelowMinimumError, NestedNets, NetOperations, PlaceFullError, QuantitativePlace

pytestmark = pytest.mark.property

ACTS = st.lists(st.tuples(st.sampled_from(["add", "remove", "set"]), st.integers(1, 80), st.booleans()), max_size=12)


@given(st.sampled_from(["whole", "real"]), st.integers(-20, 20), st.none() | st.integers(0, 40), st.integers(-30, 40), ACTS)
def test_any_story_of_writes_is_that_of_a_plain_reckoning(kind, minimum, span, start, acts):
    scale = 1 if kind == "whole" else 8

    def number(units: int) -> Any:
        return units if kind == "whole" else units / scale

    capacity = None if span is None else minimum + span
    now = start if capacity is None else min(start, capacity)
    net = NetOperations.build([QuantitativePlace(
        "Vat", kind, number(now), minimum=number(minimum), capacity=None if capacity is None else number(capacity),
    )], exposed=True, record_events=True)
    told = Fraction(number(now))
    for act, amount, below in acts:
        given_, reasons = amount, set()
        if act == "set":
            given_ = -amount if below else amount
            after = given_
        else:
            after = now + amount if act == "add" else now - amount
        if capacity is not None and after > capacity and act != "remove":
            reasons.add(PlaceFullError)
        if after < minimum and after < now:
            reasons.add(BelowMinimumError)
        write = {"add": NestedNets.add_amount, "remove": NestedNets.remove_amount, "set": NestedNets.set_amount}[act]
        if reasons:
            with pytest.raises((PlaceFullError, BelowMinimumError)) as met:
                write(net, "Vat", number(given_))
            assert {type(met.value), *map(type, met.value.also)} == reasons
            assert net.drain_events() == []
        else:
            write(net, "Vat", number(given_))
            now = after
            events = net.drain_events()
            for event in events:
                assert isinstance(event, (AmountAdded, AmountRemoved))
                told += Fraction(event.amount) if isinstance(event, AmountAdded) else -Fraction(event.amount)
            assert events[-1].level == NestedNets.level(net, "Vat")
        assert NestedNets.level(net, "Vat").amount == number(now) == told
    marking = json.loads(json.dumps(net.export_marking()))
    assert marking == copy.deepcopy(net).export_marking() == {"Vat": number(now)}
    other = NetOperations.build([net.place_named("Vat").model_copy(update={"amount": number(minimum)})], exposed=True)
    other.import_marking(marking)
    assert NestedNets.level(other, "Vat") == NestedNets.level(net, "Vat")
