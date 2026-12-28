"""A whole number too large for a float, 1 and 400 zeros say, is JSON, and a number out of range
wherever a number with a fraction belongs: refused with the code of any bad value there
(PROTOCOL.md §6.3, §6.4), never ``internal``, and nothing changes. Where a whole number
belongs it is one."""

import asyncio
import math
import sys
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Optional, Union

import pytest
from pydantic import AliasChoices, BaseModel, Field, RootModel

from petritype import (
    Arcs, Clock, Filters, Key, NestedNets, Net, NetOperations, Place, QuantitativePlace, Query, Transition, TypeMismatchError,
    UnfitAmountError, petri_net,
)
from petritype.core.firings import Launching
from petritype.core.net_components import NetParams, ParamNotSerializableError, ParamTypeMismatchError
from petritype.core.serialisation import JsonForm, NetJson
from petritype.runner.process import Reading
from tests.test_a_token_s_keys_are_worked_out_as_it_lands import Wire

HUGE = 10**400
HUGES = pytest.mark.parametrize("huge", [HUGE, -HUGE], ids=["huge", "huge below 0"])
START = {"kind": "simulated", "start": "2026-01-01T00:00:00Z"}


class Celsius(float):
    pass


class Crate(BaseModel):
    kilograms: int


def oven(
    heat: float = 1.0, most: Optional[float] = None, rest: timedelta = timedelta(seconds=1), many: int = 1,
) -> Net:
    return NetOperations.build([
        Place("Readings", float), Place("Degrees", Celsius), Place("Counts", int),
        Place("Crates", Crate, keys={"kilograms": Key(lambda crate: crate.kilograms, float)}),
    ], params={"heat": heat, "most": most, "rest": rest, "many": many}, exposed=True)


def answers(*requests: tuple[str, dict[str, Any]], clock: Optional[dict[str, Any]] = None) -> list[dict[str, Any]]:
    """The answers to ``requests``, each read from its line, once an oven is loaded with ``clock``."""
    async def go() -> list[dict[str, Any]]:
        wire = Wire(petri_net(name="oven")(oven))
        await wire.answer("load", {"net": "oven", "clock": clock or START})
        return [await wire.answer(method, params) for method, params in requests]

    return asyncio.run(go())


def test_its_line_is_read():
    line = '{"id": "a", "method": "inject", "params": {"place": "Readings", "token": 1%s}}' % ("0" * 400)
    assert Reading.parse(line.encode()).params["token"] == HUGE


@HUGES
@pytest.mark.parametrize("place", ["Readings", "Degrees"])
def test_an_inject_at_a_place_of_floats_is_an_invalid_token(place, huge):
    refused, tokens = answers(("inject", {"place": place, "token": huge}), ("get_place_tokens", {"place": place}))
    assert refused["error"]["code"] == "invalid_token"
    assert "expected a finite number" in refused["error"]["message"]
    assert tokens["result"]["tokens"] == []


@HUGES
def test_an_inject_whose_key_would_be_one_is_refused_as_for_a_key_not_finite(huge):
    refused, tokens = answers(
        ("inject", {"place": "Crates", "token": {"kilograms": huge}}), ("get_place_tokens", {"place": "Crates"}),
    )
    assert refused["error"]["code"] == "invalid_token"
    assert "a key with a fraction is a finite number" in refused["error"]["message"]
    assert tokens["result"]["tokens"] == []


@HUGES
@pytest.mark.parametrize("method, params", [
    ("advance", lambda huge: {"by": huge}),
    ("set_clock_rate", lambda huge: {"rate": huge}),
    ("load", lambda huge: {"net": "oven", "clock": {**START, "rate": huge}}),
    *[
        (method, lambda huge, method=method, name=name: (
            {"param": name, "value": huge} if method == "set_param" else {"net": "oven", "params": {name: huge}}
        ))
        for method in ("load", "set_param") for name in ("heat", "most", "rest")
    ],
], ids=["advance", "set_clock_rate", "load's rate", *[
    f"{method} {name}" for method in ("load", "set_param") for name in ("heat", "most", "rest")
]])
def test_every_other_number_with_a_fraction_is_an_invalid_param(method, params, huge):
    before, refused, after = answers(("get_state", {}), (method, params(huge)), ("get_state", {}))
    assert refused["error"]["code"] == "invalid_params", refused
    assert "result" in before and before["result"] == after["result"]


@HUGES
def test_a_whole_number_may_be_as_large(huge):
    for answer in answers(
        ("inject", {"place": "Counts", "token": huge}), ("set_param", {"param": "many", "value": huge}),
        ("load", {"net": "oven", "params": {"many": huge}}),
    ):
        assert "result" in answer


@HUGES
def test_a_saved_form_that_gives_one_is_refused(huge):
    net = oven()
    saved = NetJson.save(net)
    with pytest.raises(TypeMismatchError, match="expected a finite number"):
        NetJson.import_marking(net, {"Readings": [20.5, huge]})
    for name in ("heat", "rest"):
        with pytest.raises(ParamTypeMismatchError):
            NetJson.load_into(net, {**saved, "params": {**saved["params"], name: huge}})
    assert NetJson.save(net) == saved


@HUGES
def test_a_program_is_refused_one_as_a_parameter_and_as_a_clock_s_rate(huge):
    net = oven()
    with pytest.raises(ParamTypeMismatchError, match="parameter 'heat' is a number with a fraction, .* too large"):
        NetParams.set(net, "heat", huge)
    assert net.params["heat"] == 1.0
    with pytest.raises(ParamNotSerializableError, match="too large"):
        petri_net(name="oven")(oven)(heat=huge)
    with pytest.raises(ValueError, match="a clock's rate is a finite number"):
        Clock.simulated(datetime(2026, 1, 1, tzinfo=timezone.utc), rate=huge)


# --- a number with a fraction inside a model, a list or a dict ----------------------------------


class Line(BaseModel):
    price: float


@dataclass
class Weight:
    kilograms: float


@dataclass(slots=True)
class Size:
    metres: float


class Height(RootModel[float]):
    pass


class Order(BaseModel):
    number: int = 1
    subtotal: float = 1.0
    unit_price: float = Field(1.0, alias="unit-price")
    either: Union[int, float] = 1
    lines: list[Line] = []
    weight: Optional[Weight] = None
    size: Optional[Size] = None
    rates: dict[str, float] = {}
    by_weight: dict[float, str] = {}
    pair: tuple[int, float] = (1, 1.0)
    depth: float = Field(1.0, validation_alias=AliasChoices("depth", "how deep"))
    steps: deque[float] = deque()
    height: Optional[Height] = None
    most: float = math.inf  # no most, which no order gives


class Within(BaseModel):
    share: float = 1.0
    grains: int = Field(ge=10**350)


ORDER, RATES, PRICES = Order(), [1.0], {"a": 1.0}


def shop(order: Order = ORDER, rates: list[float] = RATES, prices: dict[str, float] = PRICES, plain=1.0) -> Net:
    return NetOperations.build([
        Place("Orders", Order), Place("Shares", Within),
    ], params={"rates": rates, "prices": prices, "plain": plain}, exposed=True)


def asked(*requests: tuple[str, dict[str, Any]]) -> list[dict[str, Any]]:
    async def go() -> list[dict[str, Any]]:
        wire = Wire(petri_net(name="shop")(shop))
        await wire.answer("load", {"net": "shop"})
        return [await wire.answer(method, params) for method, params in requests]

    return asyncio.run(go())


TOO_LARGE = "got a whole number too large for a number with a fraction"
FIELDS = pytest.mark.parametrize("given, at", [
    (lambda huge: {"subtotal": huge}, "subtotal"),
    (lambda huge: {"unit-price": huge}, "unit-price"),
    (lambda huge: {"number": huge, "lines": [{"price": 1}, {"price": huge}]}, "lines[1].price"),
    (lambda huge: {"weight": {"kilograms": huge}}, "weight.kilograms"),
    (lambda huge: {"size": {"metres": huge}}, "size.metres"),
    (lambda huge: {"rates": {"a": 1, "b": huge}}, "rates['b']"),
    (lambda huge: {"by_weight": {str(huge): "x"}}, "by_weight[{inf}]"),
    (lambda huge: {"pair": [huge, huge]}, "pair[1]"),
    (lambda huge: {"how deep": huge}, "depth"),
    (lambda huge: {"steps": [1, huge]}, "steps[1]"),
    (lambda huge: {"height": huge}, "height"),
])


@HUGES
@FIELDS
def test_a_field_of_a_token_is_an_invalid_token_that_names_the_field(given, at, huge):
    refused, tokens = asked(("inject", {"place": "Orders", "token": given(huge)}), ("get_place_tokens", {"place": "Orders"}))
    at = at.replace("{inf}", "inf" if huge > 0 else "-inf")
    assert refused["error"] == {
        "code": "invalid_token",
        "message": f"an inject at place 'Orders' is refused: not a Order: expected a finite number at {at}, {TOO_LARGE}",
    }
    assert tokens["result"]["tokens"] == []


@HUGES
def test_a_field_that_may_be_a_whole_number_keeps_it_and_an_infinity_of_the_type_s_own_stays(huge):
    refused_none, listed = asked(
        ("inject", {"place": "Orders", "token": {"number": huge, "either": huge}}), ("get_place_tokens", {"place": "Orders"}),
    )
    assert "result" in refused_none and len(listed["result"]["tokens"]) == 1
    order = JsonForm.decode(Order, {"number": huge, "either": huge})
    assert (order.number, order.either, order.most) == (huge, huge, math.inf)


def test_one_is_refused_where_the_type_would_refuse_the_largest_number_a_float_holds():
    with pytest.raises(ValueError, match=f"^expected a finite number at share, {TOO_LARGE}$"):
        JsonForm.decode(Within, {"grains": HUGE, "share": HUGE})


def test_the_largest_whole_numbers_a_float_holds_are_read():
    largest = int(sys.float_info.max)
    order = JsonForm.decode(Order, {"subtotal": largest, "pair": [HUGE, -largest]})
    assert (order.subtotal, order.pair) == (sys.float_info.max, (HUGE, -sys.float_info.max))
    with pytest.raises(ValueError, match=f"^expected a finite number at subtotal, {TOO_LARGE}$"):
        JsonForm.decode(Order, {"subtotal": 2 * 10**308})  # of as many digits, 309


@HUGES
@pytest.mark.parametrize("name, value, at", [
    ("rates", lambda huge: [1, huge], " at [1]"), ("prices", lambda huge: {"b": huge}, " at ['b']"),
    ("order", lambda huge: {"subtotal": huge}, " at subtotal"), ("plain", lambda huge: huge, ""),
])
def test_a_parameter_that_holds_one_at_any_depth_is_an_invalid_param(name, value, at, huge):
    requests = []
    if name != "plain":  # the factory says no type of it, so a load hands it the whole number as it is
        requests.append(("load", {"net": "shop", "params": {name: value(huge)}}))
    if name != "order":  # the net has no such parameter, its factory alone
        requests.append(("set_param", {"param": name, "value": value(huge)}))
    for answer in asked(*requests):
        assert answer["error"]["code"] == "invalid_params", answer
        assert f"expected a finite number{at}, {TOO_LARGE}" in answer["error"]["message"]


@HUGES
def test_a_saved_form_that_gives_a_field_one_is_refused(huge):
    net = shop()
    saved = NetJson.save(net)
    with pytest.raises(TypeMismatchError, match=f"expected a finite number at subtotal, {TOO_LARGE}"):
        NetJson.import_marking(net, {"Orders": [{"subtotal": huge}]})
    with pytest.raises(ParamTypeMismatchError):
        NetJson.load_into(net, {**saved, "params": {**saved["params"], "plain": huge}})


@HUGES
def test_a_launch_value_and_an_amount_never_come_out_as_an_infinity(huge):
    assert Launching.checked_value(huge) == huge and type(Launching.checked_value(huge)) is int
    net = NetOperations.build([QuantitativePlace("Water", "real", 1.0)], exposed=True)
    for write in (NestedNets.add_amount, NestedNets.set_amount):
        with pytest.raises(UnfitAmountError):
            write(net, "Water", huge)
    assert NestedNets.level(net, "Water").amount == 1.0


# --- a filter's value beside a key with a fraction -----------------------------------------------


def scales(most: int = 1) -> Net:
    return NetOperations.build([
        Place("Crates", Crate, [Crate(kilograms=2)], keys={
            "kilograms": Key(lambda crate: crate.kilograms / 2, float), "grams": Key(lambda crate: crate.kilograms * 1000, int),
            "name": Key(lambda crate: "a", str),
        }),
    ], params={"most": most}, exposed=True)


ORDERS = pytest.mark.parametrize("function", ["at_most", "at_least", "less_than", "greater_than"])


def too_large(function: str, huge: int, given: str = "") -> str:
    return (
        f"filter '{function}' compares key 'kilograms' of 'Crates', a number with a fraction, with {given}{huge}, a "
        f"whole number too large for a number with a fraction"
    )


@HUGES
@ORDERS
def test_a_filter_with_one_on_a_key_with_a_fraction_is_an_invalid_param(function, huge):
    async def go() -> None:
        wire = Wire(petri_net(name="scales")(scales))
        await wire.answer("load", {"net": "scales"})
        fixed = {"function": function, "key": "kilograms", "value": huge}
        named = {"function": function, "key": "kilograms", "parameter": "most"}
        joined = {"function": "all_of", "filters": [{"function": "present", "key": "grams"}, fixed]}
        assert "result" in await wire.answer("query", {"filter": named})
        await wire.answer("set_param", {"param": "most", "value": huge})
        before = (await wire.answer("get_state", {}))["result"]["marking"]
        for method in ("query", "set_filter"):
            for filter, given in ((fixed, ""), (joined, ""), (named, "parameter 'most', which is ")):
                answer = await wire.answer(method, {"filter": filter})
                assert answer["error"]["code"] == "invalid_params"
                assert answer["error"]["message"] == too_large(function, huge, given)
        assert (await wire.answer("get_state", {}))["result"]["marking"] == before
        whole = await wire.answer("query", {"filter": {"function": function, "key": "grams", "value": huge}})
        assert whole["result"]["count"] == ((huge > 0) == (function in ("at_most", "less_than")))

    asyncio.run(go())


@HUGES
@ORDERS
def test_the_library_refuses_such_a_filter_as_one_of_a_value_of_another_kind(function, huge):
    net = scales()
    wrong_kind, too_long = [getattr(Filters, function)("kilograms", value) for value in ("heavy", huge)]
    with pytest.raises(ValueError, match="with \"heavy\", a string$") as refused:
        Query.matches(net, wrong_kind)
    with pytest.raises(ValueError) as met:
        Query.matches(net, too_long)
    with pytest.raises(ValueError, match=f"with {huge}, a whole number$"):
        Query.matches(net, getattr(Filters, function)("name", huge))
    assert type(met.value) is type(refused.value)
    assert str(met.value) == too_large(function, huge)
    with pytest.raises(ValueError, match="too large for a number with a fraction"):
        NetOperations.build([
            Place("Crates", Crate, keys={"kilograms": Key(lambda crate: crate.kilograms / 2, float)}),
            Transition("Ship", lambda crate: None, inputs=[Arcs.take("crate", "Crates", filter=too_long)]),
        ])
