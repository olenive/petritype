"""A key declares its kind: a string, a whole number, true or false, or a number
with a fraction. The kind is read from the field's annotation, or the function's
return annotation, or is declared outright with ``Key``; a key whose kind cannot be
known is refused when its place is built. A value of another kind, or a fraction
that is not finite, fails the firing that lands its token or refuses the inject. A
key with a fraction is compared by order only, so a filter that asks for equality,
or a ``same_key`` guard, is refused on it. A key may be absent where its declaration says so: an
``Optional`` annotation or ``Key(..., optional=True)``."""

from unittest.mock import ANY
import asyncio
import math
from typing import Annotated, Literal, NewType, Optional

import pytest
from pydantic import BaseModel, ValidationError

from petritype import (
    ArcToken, Arcs, ExecutionMode, Extend, Failed, Guards, Key, KeyFailedError, Launched, LaunchedToken, NestedNets,
    NetJson, NetOperations, Place, RunContext, Runner, SetTokens, Transition, TransitionFailedError, petri_net,
)
from petritype.core.filters import Filters, Parameter
from petritype.core.keys import Keys, Query
from petritype.runner.owner import Owner
from petritype.runner.registry import Registry
from firing_helpers import fire_and_land

Table = NewType("Table", int)


class Order(BaseModel):
    model_config = {"strict": True}

    item: str
    table: int
    price: float
    paid: bool
    size: Literal["small", "large"] = "small"
    seat: Annotated[Table, "a table"] = Table(1)
    note: Optional[str] = None


def order(item="Tea", table=3, price=2.5, paid=False) -> Order:
    return Order.model_construct(item=item, table=table, price=price, paid=paid)


def item_of(order: Order) -> str:
    return order.item


def either(order: Order) -> int | str:
    return order.item


def maybe_either(order: Order) -> Optional[int | str]:
    return order.item


def note_of(order: Order) -> str | None:
    return order.note


def maybe_size(order: Order) -> Optional[Literal["small", "large"]]:
    return order.size


class TestTheKindIsRead:

    def test_from_the_fields_annotation(self):
        place = Place("Orders", Order, keys=("item", "table", "price", "paid", "size", "seat"))
        assert place.key_kinds == {
            "item": str, "table": int, "price": float, "paid": bool, "size": str, "seat": int,
        }

    def test_from_the_functions_return_annotation(self):
        assert Place("Orders", Order, keys={"item": item_of}).key_kinds == {"item": str}

    def test_or_declared_outright_by_position_or_by_keyword(self):
        place = Place("Orders", Order, keys={"t": Key(lambda o: o.table, int), "p": Key(lambda o: o.price, kind=float)})
        assert place.key_kinds == {"t": int, "p": float}
        assert Keys.of(place, order()) == {"t": 3, "p": 2.5}

    @pytest.mark.parametrize("keys, why", [
        ({"item": lambda o: o.item}, "its function has no return annotation"),
        (("missing",), "Order declares no field 'missing' with a type"),
        ({"either": either}, "its function's return annotation .* is none of str, int, bool and float"),
        ({"maybe_either": maybe_either}, "its function's return annotation .* is none of str, int, bool and float"),
    ], ids=["a lambda", "no such field", "a union of two kinds", "an optional union of two kinds"])
    def test_a_key_whose_kind_cannot_be_known_is_refused(self, keys, why):
        with pytest.raises(ValueError, match=f"the kind of key .* of place 'Orders' cannot be known: {why}"):
            Place("Orders", Order, keys=keys)

    @pytest.mark.parametrize("keys", [("item", "table", "item"), ["table", "table"]], ids=["a tuple", "a list"])
    def test_a_field_named_twice_is_refused_naming_the_place_and_the_key(self, keys):
        """A filter asks for a key by name, so a place has one key of a name: a
        field given twice is refused, not kept as one key."""
        twice = keys[-1]
        with pytest.raises(ValueError, match=f"place 'Orders' declares the key '{twice}' twice; a filter asks for a "
                                             f"key by name"):
            Place("Orders", Order, keys=keys)

    def test_a_field_key_on_a_place_whose_type_is_no_class_is_refused(self):
        with pytest.raises(ValueError, match="cannot be known"):
            Place("Mixed", int | str, keys=("real",))

    def test_a_kind_is_one_of_four(self):
        with pytest.raises((TypeError, ValueError)):
            Key(lambda o: [o], list)  # type: ignore[arg-type]


class TestAFraction:

    def test_a_whole_number_is_taken_as_its_fraction_and_true_is_not(self):
        place = Place("Orders", Order, keys=("price",))
        assert Keys.of(place, order(price=4)) == {"price": 4.0}
        assert type(Keys.of(place, order(price=4))["price"]) is float
        with pytest.raises(TypeError, match="key 'price' of a token in 'Orders' is bool"):
            Keys.of(place, order(price=True))

    @pytest.mark.parametrize("value", [math.nan, math.inf, -math.inf])
    def test_one_that_is_not_finite_is_refused_where_the_place_is_built(self, value):
        with pytest.raises(ValueError, match="a key with a fraction is a finite number"):
            Place("Orders", Order, [order(price=value)], keys=("price",))

    def test_a_value_of_another_kind_is_refused_where_the_place_is_built(self):
        """``KeyFailedError``, a ``ValueError``, which the build refuses with as pydantic does."""
        with pytest.raises(ValidationError, match="key 'table' of a token in 'Orders' is str; the key is declared a whole"):
            Place("Orders", Order, [order(table="3")], keys=("table",))  # type: ignore[arg-type]

    def test_its_distinct_values_are_listed_and_a_query_with_no_filter_finds_it(self):
        net = NetOperations.build([Place("Orders", Order, [order(price=2.5), order(price=4), order(price=2.5)],
                                         keys=("price",))])
        assert Query.distinct(net, "price") == [2.5, 4.0]
        assert [match.keys for match in Query.matches(net)] == [{"price": 2.5}, {"price": 4.0}, {"price": 2.5}]


class TestEqualityIsRefusedOnAFraction:

    def build(self, filter=None, params=None, guard=None):
        def function(order: Order, tab: Order) -> None:
            return None

        return NetOperations.build([
            Place("Orders", Order, [order()], keys=("item", "price")),
            Place("Tabs", Order, [order()], keys=("item", "price")),
            Transition("Bill", function, guard=guard,
                       inputs=[Arcs.take("order", "Orders"), Arcs.take("tab", "Tabs", filter=filter)]),
        ], params=params or {})

    @pytest.mark.parametrize("filter, said", [
        (Filters.equal("price", 2), "filter 'equal' asks whether key 'price' of 'Tabs' is equal"),
        (Filters.not_equal("price", Parameter("limit")), "filter 'not_equal' asks whether key 'price' of 'Tabs'"),
        (Filters.one_of("price", [2.5, 4]), "filter 'one_of' asks whether key 'price' of 'Tabs'"),
        (Filters.all_of(Filters.present("item"), Filters.equal("price", 2)), "filter 'equal' asks whether key 'price'"),
    ], ids=["a fixed value", "a parameter", "a set of values", "inside all_of"])
    def test_by_an_arcs_filter_at_build(self, filter, said):
        with pytest.raises(ValueError, match=said):
            self.build(filter, {"limit": 2.0})

    @pytest.mark.parametrize("pairing, said", [
        ((("tab", "price"), ("order", "item")), "pairs arc 'tab' by key 'price', a number with a fraction on 'Tabs'"),
        ((("order", "price"), ("tab", "item")), "pairs arc 'order' by key 'price', a number with a fraction on "
                                                "'Orders'"),
    ], ids=["the key of one arc", "the key of the other"])
    def test_by_same_key_at_build(self, pairing, said):
        with pytest.raises(ValueError, match=f"the guard of transition 'Bill' {said}, which is compared by order only; "
                                             f"same_key compares for equality"):
            self.build(guard=Guards.same_key(*pairing))
        assert self.build(guard=Guards.same_key(("order", "item"), ("tab", "item"))) is not None

    def test_an_order_comparison_on_it_and_equality_of_another_key_are_built(self):
        assert self.build(Filters.equal("item", "Tea")).transition_named("Bill") is not None
        assert self.build(Filters.at_least("price", 2)).transition_named("Bill") is not None

    def test_by_a_query(self):
        net = self.build(Filters.equal("item", "Tea"))
        with pytest.raises(ValueError, match="asks whether key 'price' of 'Orders' is equal"):
            Query.matches(net, Filters.equal("price", 2))
        with pytest.raises(ValueError, match="asks whether key 'price' of 'Tabs' is equal"):
            Query.matches(net, Filters.one_of("price", [2]), places=["Tabs"])


class TestAKeyThatMayBeAbsent:

    def test_is_read_off_an_optional_annotation_or_declared_outright(self):
        place = Place("Orders", Order, keys={
            "note": "note", "noted": note_of, "size": maybe_size, "seat": Key(lambda o: None, int, optional=True),
            "item": "item",
        })
        assert {name: (key.kind, key.optional) for name, key in place.keys.items()} == {
            "note": (str, True), "noted": (str, True), "size": (str, True), "seat": (int, True), "item": (str, False),
        }

    def test_a_token_without_it_has_it_left_out_and_distinct_lists_only_values(self):
        net = NetOperations.build([Place("Orders", Order, [
            Order(item="Tea", table=1, price=1.0, paid=False, note="hot"), Order(item="Pie", table=2, price=2.0, paid=False),
        ], keys=("item", "note"))])
        orders = net.place("Orders")
        assert [Keys.of(orders, token) for token in orders.tokens] == [{"item": "Tea", "note": "hot"}, {"item": "Pie"}]
        assert Keys.one(orders, orders.tokens[1], "note") is None
        assert Query.distinct(net, "note") == ["hot"]
        assert [match.token.item for match in Query.matches(net, Filters.absent("note"))] == ["Pie"]
        assert [match.token.item for match in Query.matches(net, Filters.not_equal("note", "hot"))] == ["Pie"]
        assert [match.token.item for match in Query.matches(net, Filters.present("note"))] == ["Tea"]
        assert Query.matches(net, Filters.less_than("note", "zzz"))[0].token.item == "Tea", "a missing key has no order"
        assert len(Query.matches(net, Filters.less_than("note", "zzz"))) == 1

    def test_a_key_that_always_has_a_value_refuses_none_as_its_token_lands(self):
        with pytest.raises(ValidationError, match="key 'note' of a token in 'Orders' is NoneType"):
            Place("Orders", Order, [order()], keys={"note": Key(lambda o: o.note, str)})

    def test_absent_and_present_on_a_key_that_always_has_a_value_answer_no_and_yes(self):
        def taken(filter):
            net = NetOperations.build([
                Place("Orders", Order, [order()], keys=("item",)),
                Place("Done", Order),
                Transition("Take", lambda order: order, inputs=[Arcs.take("order", "Orders", filter=filter)],
                           outputs=[Arcs.output("done", "Done")]),
            ])
            asyncio.run(fire_and_land(net))
            return len(net.place("Done").tokens)

        assert taken(Filters.absent("item")) == 0 and taken(Filters.present("item")) == 1

    def test_the_wire_says_it_may_be_absent_and_leaves_it_off_the_token(self):
        @petri_net(name="notes")
        def notes():
            return NetOperations.build([Place("Orders", Order, [
                Order(item="Tea", table=1, price=1.0, paid=False, note="hot"), Order(item="Pie", table=2, price=2.0, paid=False),
            ], keys=("item", "note"), port=True)])

        async def go():
            owner = Owner(Registry.from_factories([notes]))
            await owner.handle({"id": "1", "method": "load", "params": {"net": "notes"}})
            state = (await owner.handle({"id": "2", "method": "get_state"})).lines[-1]["result"]
            distinct = (await owner.handle({"id": "3", "method": "distinct", "params": {"key": "note"}})).lines[-1]
            return state, distinct

        state, distinct = asyncio.run(go())
        assert state["topology"]["places"][0]["keys"] == [
            {"name": "item", "kind": "string"}, {"name": "note", "kind": "string", "optional": True},
        ]
        assert [token["keys"] for token in state["marking"]["places"]["Orders"]["tokens"]] == [
            {"item": "Tea", "note": "hot"}, {"item": "Pie"},
        ]
        assert distinct["result"]["values"] == ["hot"]


def priced(price):
    """A transition function that turns an order into a bill of ``price``, of the key's kind or not."""
    def bill(order: Order) -> Order:
        return Order.model_construct(item=order.item, table=order.table, price=price, paid=order.paid)
    return bill


def billing(function) -> object:
    return NetOperations.build([
        Place("Orders", Order, [order()]),
        Place("Bills", Order, keys=("price",)),
        Transition("Bill", function, inputs=[Arcs.take("order", "Orders")], outputs=[Arcs.output("bill", "Bills")]),
    ], record_events=True)


class TestAValueOfAnotherKindAsATokenLands:

    @pytest.mark.parametrize("how", ["execute_net", "sequential", "concurrent"])
    @pytest.mark.parametrize("price, error, said", [
        ("free", TypeError, "is str; the key is declared a number with a fraction"),
        (math.inf, ValueError, "is inf; a key with a fraction is a finite number"),
    ], ids=["another kind", "not finite"])
    def test_fails_the_firing_as_a_token_that_does_not_fit_its_place_does(self, how, price, error, said):
        """A deposit that raises fails the firing, the error its cause, ``KeyFailedError``
        behind which is the check of the key: the firing is told as failed, nothing
        lands, and the order it took is back with its id."""
        net = billing(priced(price))

        async def go():
            if how == "execute_net":
                await fire_and_land(net)
            else:
                await Runner.run(RunContext(net=net, mode=ExecutionMode(how)))

        with pytest.raises(TransitionFailedError, match="'Bill' failed as it landed") as raised:
            asyncio.run(go())
        key = raised.value.__cause__
        assert type(key) is KeyFailedError and said in str(key) and type(key.__cause__) is error
        assert raised.value.consumed == {"order": order()}
        assert net.place("Bills").tokens == [] and net.place("Orders").tokens == [order()]
        assert net.place("Orders").token_ids == (1,)
        assert net.drain_events() == [
            Launched(1, "Bill", ANY, (LaunchedToken("order", "Orders", 1, "take"),)),
            Failed(
                1, "Bill", "result", f"KeyFailedError: {key}", (ArcToken("order", "Orders", 1),),
            ),
        ]

    def test_a_key_of_its_kind_lands(self):
        net = billing(priced(2.5))
        asyncio.run(fire_and_land(net))
        assert Keys.of(net.place("Bills"), net.place("Bills").tokens[0]) == {"price": 2.5}

    def test_a_key_whose_function_raises_refuses_a_place_built_with_the_token(self):
        """No token lies in a place with a key nobody can read."""
        def broken(order: Order) -> str:
            raise RuntimeError("no item")

        with pytest.raises(ValueError, match="key 'item' of a token in 'Orders' cannot be read: its function "
                                             "raised RuntimeError: no item"):
            Place("Orders", Order, [order()], keys={"item": broken})


# A paid order costs nothing more, which a careless key says is infinite.
KEYS = {"price": Key(lambda o: o.price, float), "owed": Key(lambda o: math.inf if o.paid else o.price, float)}


class TestAnInjectOfAValueOfAnotherKind:

    def net(self):
        return NetOperations.build([Place("Orders", Order, [order()], keys=KEYS, port=True)])

    def test_is_refused_by_a_put(self):
        net = self.net()
        with pytest.raises(ValueError, match="key 'owed' of a token in 'Orders' is inf"):
            NestedNets.put(net, "Orders", [order(paid=True)])
        assert len(net.place("Orders").tokens) == 1

    @pytest.mark.parametrize("command", [Extend, SetTokens])
    def test_is_refused_by_a_command_and_the_place_is_left_as_it_was(self, command):
        net = self.net()
        ctx = RunContext(net=net, strict=True, inbox=asyncio.Queue())
        ctx.inbox.put_nowait(command("Orders", [order(price="x")]))  # type: ignore[arg-type]
        with pytest.raises(ValueError, match="key 'price' of a token in 'Orders' is str"):
            Runner.drain_inbox(ctx)
        assert [o.price for o in net.place("Orders").tokens] == [2.5]

    def test_is_refused_by_a_marking_loaded(self):
        net = self.net()
        with pytest.raises(ValueError, match="key 'owed'"):
            NetJson.import_marking(net, {"Orders": [{"item": "Tea", "table": 3, "price": 1.5, "paid": True}]})
        assert [o.price for o in net.place("Orders").tokens] == [2.5]


@petri_net(name="till")
def till():
    return NetOperations.build([Place("Orders", Order, [order(price=2.5), order(price=4)], keys=KEYS, port=True)])


class TestOnTheWire:

    def test_a_key_with_a_fraction_is_a_json_number_on_its_token_and_refuses_equality(self):
        async def go():
            owner = Owner(Registry.from_factories([till]))
            await owner.handle({"id": "1", "method": "load", "params": {"net": "till"}})
            state = (await owner.handle({"id": "2", "method": "get_state"})).lines[-1]["result"]
            distinct = (await owner.handle({"id": "3", "method": "distinct", "params": {"key": "price"}})).lines[-1]
            injected = (await owner.handle({"id": "4", "method": "inject", "params": {
                "place": "Orders", "token": {"item": "Pie", "table": 1, "price": 3.0, "paid": True},
            }})).lines[-1]
            by_price = {"function": "equal", "key": "price", "value": 2}
            refused = [
                (await owner.handle({"id": "5", "method": method, "params": {"filter": by_price}})).lines[-1]
                for method in ("query", "set_filter")
            ]
            after = (await owner.handle({"id": "6", "method": "get_state"})).lines[-1]
            return state, distinct, injected, refused, after

        state, distinct, injected, refused, after = asyncio.run(go())
        assert [line["error"]["code"] for line in refused] == ["invalid_params", "invalid_params"]
        assert "compared by order only" in refused[0]["error"]["message"]
        assert "result" in after, "the refused filter was not kept as the connection's"
        assert [token["keys"] for token in state["marking"]["places"]["Orders"]["tokens"]] == [
            {"price": 2.5, "owed": 2.5}, {"price": 4.0, "owed": 4.0},
        ]
        assert distinct["result"]["values"] == [2.5, 4.0]
        assert injected["error"]["code"] == "invalid_token" and "key 'owed'" in injected["error"]["message"]
