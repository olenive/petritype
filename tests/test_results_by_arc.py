"""A transition function's result by output arc name, ``Results(arc=value, ...)``, and
a placement function's answer, a ``Placement``, are the forms landing reads. A sink's
``None`` and a bare value given by type are turned into a ``Results`` first
(``ResultsByArc``). By type means exactly one output place fits; one object named for
two arcs is copied for the second unless it is frozen; a tuple is always one token;
and a ``Results`` is never a token."""

import asyncio
from typing import Annotated, Any, Optional

import pytest
from pydantic import BaseModel

from petritype import (
    Arcs,
    Extend,
    Landed,
    Net,
    NetOperations,
    PassOn,
    Place,
    Placement,
    Placements,
    Results,
    RunContext,
    Runner,
    Shared,
    Transition,
    TransitionFailedError,
    petri_net,
)
from petritype.core.net_components import MapTransitionNames, NestedNets, ResultsByArc
from petritype.core.type_comparisons import CompareTypes
from petritype.runner.owner import Owner
from petritype.runner.registry import Registry
from petritype.runtime import ExecutionMode
from firing_helpers import fire_and_land

HOW = ["execute_net", "sequential", "concurrent"]

type Words = list[str]

# A place of lists, its list type written plainly and wrapped each way.
PLACES_OF_LISTS = [
    pytest.param(list[str], id="list"),
    pytest.param(Words, id="a type alias"),
    pytest.param(Annotated[list[str], "words"], id="annotated"),
    pytest.param(Optional[list[str]], id="optional"),
]


async def fire(net: Net, how: str, firings: Optional[int] = 1) -> None:
    if how == "execute_net":
        await fire_and_land(net, times=firings)
    else:
        await Runner.run(RunContext(net=net, mode=ExecutionMode(how)), stop_after_n_firings=firings)


class Order(BaseModel):
    item: str
    note: str = ""


class Frozen(BaseModel, frozen=True):
    item: str


class Box:
    """A plain object, compared by its content, holding what it holds."""

    def __init__(self, content: Any) -> None:
        self.content = content


class Batch(BaseModel):
    """Not frozen: copied, the copy sharing what its ``Shared`` field holds."""

    name: str
    frame: Shared[Box]


# What an output arc declares for a firing that may give it none, or one.
NONE_OR_ONE = {"at_least": 0, "at_most": 1}


def shop(
    function, *, order: Any = None, kind: Any = Order, receipts: Any = str, priced_arc: Optional[dict] = None,
    receipts_arc: Optional[dict] = None, **settings,
) -> Net:
    """``Orders -Price-> Priced, Receipts``, each arc declaring what ``priced_arc``
    and ``receipts_arc`` give, one token unless they give something."""
    return NetOperations.build([
        Place("Orders", kind, [order if order is not None else Order(item="Kite")]),
        Place("Priced", kind),
        Place("Receipts", receipts),
        Transition("Price", function, inputs=[Arcs.take("order", "Orders")], outputs=[
            Arcs.output("priced", "Priced", **(priced_arc or {})),
            Arcs.output("receipts", "Receipts", **(receipts_arc or {})),
        ]),
    ], **settings)


def tokens(net: Net, place: str) -> list:
    return list(net.place(place).tokens)


def giving(value: Any):
    """A transition function that gives ``value`` by type, its return annotated
    ``Any``, which leaves where it lands to the landing; a place that admits
    ``None`` along an arc of one needs an annotation
    (``NetCheck.ensure_none_token_is_annotated``)."""
    def function(order) -> Any:
        return value

    return function


def fails_as_it_lands(net: Net, said: str, how: str = "execute_net") -> TransitionFailedError:
    before = {place.name: (tokens(net, place.name), net.place(place.name).token_ids) for place in net.places}
    with pytest.raises(TransitionFailedError) as failed:
        asyncio.run(fire(net, how))
    assert "as it landed" in str(failed.value)
    assert said in str(failed.value.__cause__)
    after = {place.name: (tokens(net, place.name), net.place(place.name).token_ids) for place in net.places}
    assert after == before, "nothing lands and the tokens are back"
    return failed.value


# --- Results ----------------------------------------------------------------------------------


class TestResults:

    @pytest.mark.parametrize("how", HOW)
    def test_each_value_goes_along_the_arc_it_names(self, how):
        def price(order: Order) -> Results:
            return Results(receipts=f"receipt for {order.item}", priced=Order(item=order.item, note="priced"))

        net = shop(price, record_events=True)
        asyncio.run(fire(net, how))
        assert tokens(net, "Priced") == [Order(item="Kite", note="priced")]
        assert tokens(net, "Receipts") == ["receipt for Kite"]
        [landed] = [event for event in net.drain_events() if isinstance(event, Landed)]
        assert [(token.arc, token.place) for token in landed.produced] == [
            ("priced", "Priced"), ("receipts", "Receipts"),
        ], "in the order the arcs are declared"

    @pytest.mark.parametrize("how", HOW)
    def test_with_pass_on_the_token_keeps_its_id(self, how):
        def price(order: Order) -> Results:
            return Results(priced=PassOn(order), receipts="receipt")

        net = shop(price, priced_arc={"passes_on": "order"})
        [kept] = net.place("Orders").token_ids
        asyncio.run(fire(net, how))
        assert net.place("Priced").token_ids == (kept,) and tokens(net, "Receipts") == ["receipt"]

    def test_with_a_list_a_place_of_one_token_takes_each_and_a_place_of_lists_the_whole(self):
        def split(order: Order) -> Results:
            return Results(priced=[order, Order(item="Bell")], receipts=["a", "b"])

        net = shop(split, receipts=list[str], priced_arc={"count": 2})
        asyncio.run(fire(net, "execute_net"))
        assert tokens(net, "Priced") == [Order(item="Kite"), Order(item="Bell")]
        assert tokens(net, "Receipts") == [["a", "b"]]

    @pytest.mark.parametrize("left_out", [{}, {"receipts": None}], ids=["left out", "given None"])
    def test_an_arc_left_out_gets_no_token(self, left_out):
        def price(order: Order) -> Results:
            return Results(priced=order, **left_out)

        net = shop(price, receipts_arc=NONE_OR_ONE)
        asyncio.run(fire(net, "execute_net"))
        assert tokens(net, "Priced") == [Order(item="Kite")] and tokens(net, "Receipts") == []

    @pytest.mark.parametrize("left_out", [{}, {"receipts": None}], ids=["left out", "given None"])
    def test_an_arc_left_out_that_carries_one_token_fails_the_firing(self, left_out):
        def price(order: Order) -> Results:
            return Results(priced=order, **left_out)

        fails_as_it_lands(
            shop(price), "transition 'Price': output arc 'receipts' to 'Receipts' declares no number, so it carries "
                         "one token for each firing, and this firing produced 0 along it",
        )

    @pytest.mark.parametrize("how", HOW)
    def test_a_name_that_is_no_output_arc_fails_the_firing(self, how):
        def price(order: Order) -> Results:
            return Results(priced=order, invoice="no such arc")

        fails_as_it_lands(
            shop(price), "the result names 'invoice', which is not an output arc of its transition; its output "
                         "arcs are 'priced', 'receipts'", how,
        )

    def test_a_name_that_is_no_python_identifier_is_given_through_double_star(self):
        def price(order: Order) -> Results:
            return Results(**{"priced order": order, "a receipt": "receipt"})

        net = NetOperations.build([
            Place("Orders", Order, [Order(item="Kite")]),
            Place("Priced", Order),
            Place("Receipts", str),
            Transition("Price", price, inputs=[Arcs.take("order", "Orders")],
                       outputs=[Arcs.output("priced order", "Priced"), Arcs.output("a receipt", "Receipts")]),
        ])
        asyncio.run(fire(net, "execute_net"))
        assert tokens(net, "Priced") == [Order(item="Kite")] and tokens(net, "Receipts") == ["receipt"]
        assert repr(Results(**{"odd name": 1}, a=2)) == "Results(a=2, **{'odd name': 1})"

    def test_it_cannot_be_changed_or_subclassed_and_holds_what_it_was_given(self):
        given = Results(priced=1, receipts=[2])
        assert dict(given.by_arc) == {"priced": 1, "receipts": [2]}
        with pytest.raises(AttributeError):
            given.by_arc = {}  # type: ignore[misc]
        with pytest.raises(TypeError):
            given.by_arc["priced"] = 3  # type: ignore[index]
        with pytest.raises(TypeError):
            type("Mine", (Results,), {})
        with pytest.raises(TypeError):
            Results(1)  # type: ignore[call-arg]
        assert repr(given) == "Results(priced=1, receipts=[2])"


class TestAResultsIsNeverAToken:

    def test_no_type_takes_one(self):
        assert not CompareTypes.between_value_and_type(Results(), Any)
        assert not CompareTypes.between_value_and_type(Results(), object)

    def test_a_place_built_with_one_is_refused(self):
        with pytest.raises(TypeError, match="a Results gives a transition function's result by output arc name, and is never a token"):
            Place("Anything", Any, [Results(a=1)])

    def test_one_given_as_a_value_fails_the_firing(self):
        def nested(order: Order) -> Results:
            return Results(priced=order, receipts=Results(receipts="x"))

        fails_as_it_lands(shop(nested, receipts=Any), "offered to place 'Receipts' as a token")

    def test_one_in_a_list_fails_the_firing(self):
        def nested(order: Order) -> Results:
            return Results(receipts=["x", Results()])

        fails_as_it_lands(shop(nested, receipts=Any, priced_arc=NONE_OR_ONE), "offered to place 'Receipts' as a token")

    def test_one_given_by_type_fits_no_place(self):
        net = shop(giving([Results()]), receipts=Any)
        fails_as_it_lands(net, "No output place of transition \"Price\" matches its result")

    def test_an_extend_and_a_put_are_refused(self):
        net = NetOperations.build([Place("Anything", Any)], exposed=True)
        ctx = RunContext(net=net, inbox=asyncio.Queue(), strict=True)
        ctx.inbox.put_nowait(Extend("Anything", [Results(a=1)]))
        with pytest.raises(ValueError, match="is never a token"):
            Runner.drain_inbox(ctx)
        with pytest.raises(TypeError, match="is never a token"):
            NestedNets.put(net, "Anything", [Results(a=1)])
        assert tokens(net, "Anything") == []


# --- by type ------------------------------------------------------------------------------------


class TestByType:

    @pytest.mark.parametrize("how", HOW)
    def test_a_value_goes_to_the_one_place_it_fits(self, how):
        net = shop(lambda order: f"receipt for {order.item}", priced_arc=NONE_OR_ONE, receipts_arc=NONE_OR_ONE)
        asyncio.run(fire(net, how))
        assert tokens(net, "Receipts") == ["receipt for Kite"] and tokens(net, "Priced") == []

    @pytest.mark.parametrize("how", HOW)
    def test_a_value_that_fits_more_than_one_place_fails_the_firing(self, how):
        net = shop(giving("a word"), receipts=str, kind=Any, order="Kite")
        fails_as_it_lands(
            net, "the result of transition 'Price', of type str, fits more than one of its output arcs, output arc "
                 "'priced' to place 'Priced', output arc 'receipts' to place 'Receipts'; a result given by type goes "
                 "along exactly one. Name the arcs it goes along with Results(arc=value, ...)", how,
        )

    @pytest.mark.parametrize("receipts", PLACES_OF_LISTS)
    def test_a_list_that_fits_a_place_of_lists_and_a_place_of_its_elements_fails_the_firing(self, receipts):
        net = shop(giving(["a", "b"]), kind=str, receipts=receipts, order="Kite")
        fails_as_it_lands(
            net, "fits more than one of its output arcs, output arc 'priced' to place 'Priced', output arc 'receipts' "
                 "to place 'Receipts'",
        )

    @pytest.mark.parametrize("receipts", PLACES_OF_LISTS)
    def test_an_empty_list_lands_where_it_is_one_token(self, receipts):
        net = shop(giving([]), kind=str, receipts=receipts, order="Kite", priced_arc=NONE_OR_ONE)
        asyncio.run(fire(net, "execute_net"))
        assert tokens(net, "Receipts") == [[]] and tokens(net, "Priced") == []

    def test_an_empty_list_lands_nowhere_where_no_place_holds_lists(self):
        """A place of ``Any`` holds no lists: an empty list there is an empty batch."""
        net = shop(lambda order: [], kind=str, receipts=Any, order="Kite", priced_arc=NONE_OR_ONE,
                   receipts_arc=NONE_OR_ONE)
        asyncio.run(fire(net, "execute_net"))
        assert tokens(net, "Receipts") == [] and tokens(net, "Priced") == []

    def test_a_value_that_fits_no_place_fails_the_firing_as_before(self):
        fails_as_it_lands(shop(lambda order: 3), "No output place of transition \"Price\" matches its result")

    @pytest.mark.parametrize("annotation, places", [
        (str, (str, str)),
        (Optional[str], (Any, str)),
        (int | str, (str, str)),
        (list[str], (str, list[str])),
        (list[str], (str, Words)),
        (list[str], (str, Optional[list[str]])),
    ], ids=["one type", "optional, into any", "an arm of a union", "a list", "a list, into an alias",
            "a list, into an optional"])
    def test_a_return_annotation_that_fits_more_than_one_place_is_refused_at_build(self, annotation, places):
        def function(order):
            return order

        function.__annotations__ = {"order": Order, "return": annotation}
        with pytest.raises(TypeError) as refused:
            NetOperations.build([
                Place("Orders", Order),
                Place("Priced", places[0]),
                Place("Receipts", places[1]),
                Place("Others", int),
                Transition("Price", function, inputs=[Arcs.take("order", "Orders")], outputs=[
                    Arcs.output("priced", "Priced"), Arcs.output("receipts", "Receipts"),
                    *([Arcs.output("others", "Others")] if annotation == int | str else []),
                ]),
            ])
        message = str(refused.value)
        assert "transition 'Price' returns" in message
        assert "output arc 'priced' to place 'Priced', output arc 'receipts' to place 'Receipts'" in message
        assert "Name the arcs it goes along with Results(arc=value, ...)" in message

    @pytest.mark.parametrize("annotation, places", [
        (str | list[int], (str, list[int])),
        (int | str, (int, str)),
        (Any, (str, str)),
        (Results, (str, str)),
        (Results | str, (Order, str)),
    ], ids=["a place of lists", "a union, one arm each", "any", "by name", "by name or by type"])
    def test_a_return_annotation_that_fits_one_place_each_way_builds(self, annotation, places):
        def function(order):
            return order

        function.__annotations__ = {"order": Order, "return": annotation}
        NetOperations.build([
            Place("Orders", Order),
            Place("Priced", places[0]),
            Place("Receipts", places[1]),
            Transition("Price", function, inputs=[Arcs.take("order", "Orders")],
                       outputs=[Arcs.output("priced", "Priced"), Arcs.output("receipts", "Receipts")]),
        ])

    def test_a_sink_returns_none(self):
        net = NetOperations.build([Place("Orders", Order, [Order(item="Kite")]),
                                   Transition("Drop", lambda order: None, inputs=[Arcs.take("order", "Orders")])])
        assert ResultsByArc.of(net.transitions[0], None, {}).by_arc == {}
        asyncio.run(fire(net, "execute_net"))
        assert tokens(net, "Orders") == []


# --- one object along two arcs -----------------------------------------------------------------


def along_both(token_value: Any, kind: Any) -> Net:
    def both(order) -> Results:
        return Results(priced=token_value, receipts=token_value)

    return NetOperations.build([
        Place("Orders", int, [1]),
        Place("Priced", kind),
        Place("Receipts", kind),
        Transition("Price", both, inputs=[Arcs.take("order", "Orders")],
                   outputs=[Arcs.output("priced", "Priced"), Arcs.output("receipts", "Receipts")]),
    ], record_events=True)


class TestOneObjectAlongTwoArcs:

    @pytest.mark.parametrize("how", HOW)
    def test_is_copied_for_the_second(self, how):
        order = Order(item="Kite")
        net = along_both(order, Order)
        asyncio.run(fire(net, how))
        [first], [second] = tokens(net, "Priced"), tokens(net, "Receipts")
        assert first is order and second == order and second is not order
        assert net.place("Priced").token_ids != net.place("Receipts").token_ids, "two new tokens"

    @pytest.mark.parametrize("value", [Frozen(item="Kite"), ("Kite", 1), "Kite"], ids=["model", "tuple", "text"])
    def test_lands_as_itself_along_each_when_frozen(self, value):
        net = along_both(value, type(value))
        asyncio.run(fire(net, "execute_net"))
        [first], [second] = tokens(net, "Priced"), tokens(net, "Receipts")
        assert first is value and second is value

    def test_a_shared_field_is_shared_by_the_copy(self):
        batch = Batch(name="May", frame=Shared(Box([1.0, 2.0])))
        net = along_both(batch, Batch)
        asyncio.run(fire(net, "execute_net"))
        [first], [second] = tokens(net, "Priced"), tokens(net, "Receipts")
        assert second is not first and second.frame is first.frame
        assert second.frame.value is batch.frame.value

    def test_an_element_of_two_lists_is_copied_for_the_second(self):
        order = Order(item="Kite")

        def both(n: int) -> Results:
            return Results(priced=[order], receipts=[order, Order(item="Bell")])

        net = NetOperations.build([
            Place("Orders", int, [1]),
            Place("Priced", Order),
            Place("Receipts", Order),
            Transition("Price", both, inputs=[Arcs.take("n", "Orders")],
                       outputs=[Arcs.output("priced", "Priced"), Arcs.output("receipts", "Receipts", count=2)]),
        ])
        asyncio.run(fire(net, "execute_net"))
        [first], [second, _bell] = tokens(net, "Priced"), tokens(net, "Receipts")
        assert first is order and second == order and second is not order

    def test_a_copy_that_raises_fails_the_firing(self):
        class Fragile:
            def __deepcopy__(self, memo):
                raise RuntimeError("this token cannot be copied")

        fails_as_it_lands(along_both(Fragile(), Any), "this token cannot be copied")


# --- a tuple is one token -----------------------------------------------------------------------


@pytest.mark.parametrize("how", HOW)
def test_a_tuple_lands_as_one_token_in_a_place_of_tuples(how):
    def pair(order: Order) -> tuple[str, int]:
        return order.item, len(order.item)

    net = NetOperations.build([
        Place("Orders", Order, [Order(item="Kite")]),
        Place("Pairs", tuple[str, int]),
        Transition("Pair", pair, inputs=[Arcs.take("order", "Orders")], outputs=[Arcs.output("pairs", "Pairs")]),
    ])
    asyncio.run(fire(net, how))
    assert tokens(net, "Pairs") == [("Kite", 4)]


# --- a placement function ----------------------------------------------------------------------


def routed(placement) -> Net:
    return NetOperations.build([
        Place("Orders", Order, [Order(item="Kite", note="gift")]),
        Place("Gifts", Order),
        Place("Plain", Order),
        Transition("Route", lambda order: order, placement_function=placement,
                   inputs=[Arcs.take("order", "Orders")],
                   outputs=[Arcs.output("gifts", "Gifts", **NONE_OR_ONE), Arcs.output("plain", "Plain", **NONE_OR_ONE)]),
    ])


class TestAPlacementFunction:

    @pytest.mark.parametrize("how", HOW)
    def test_answers_by_arc_name(self, how):
        net = routed(Placements.function(
            lambda order: Placement([("gifts" if order.note == "gift" else "plain", order)]), name="by_note",
        ))
        asyncio.run(fire(net, how))
        assert tokens(net, "Gifts") == [Order(item="Kite", note="gift")] and tokens(net, "Plain") == []

    @pytest.mark.parametrize("how", HOW)
    def test_a_dict_is_refused_and_says_to_return_a_placement(self, how):
        fails_as_it_lands(
            routed(Placements.function(lambda order: {"Gifts": order}, name="as_a_dict")),
            "the placement function of transition 'Route', 'as_a_dict', answered with dict; it answers a Placement, "
            "an ordered list of output arc names and tokens: return Placement([(\"arc\", token), ...])", how,
        )

    def test_is_handed_what_the_transition_function_returned_and_may_name_one_object_twice(self):
        net = routed(Placements.function(lambda order: Placement([("gifts", order), ("plain", order)]), name="both"))
        asyncio.run(fire(net, "execute_net"))
        [gift], [plain] = tokens(net, "Gifts"), tokens(net, "Plain")
        assert gift == plain and gift is not plain


# --- the maps a firing runs on ---------------------------------------------------------------------


def test_a_firing_runs_on_three_maps_with_none_of_output_arcs():
    """Landing reads the result by output arc name, so a firing is handed no map of output arcs."""
    def finish(order: Order) -> Order:
        return order

    net = NetOperations.build([
        Place("Orders", Order, [Order(item="Kite")]),
        Place("Done", Order),
        Transition("Finish", finish, inputs=[Arcs.take("order", "Orders")], outputs=[Arcs.output("done", "Done")]),
    ])
    assert len(NetOperations.maps(net)) == 3, "places, incoming arcs and arcs that read"
    firing = asyncio.run(NetOperations.fire(net, wait=True))
    assert firing is not None and firing.transition == "Finish"
    assert tokens(net, "Done") == [Order(item="Kite")]
    assert not hasattr(MapTransitionNames, "to_outgoing_arcs")


# --- the runner, end to end ----------------------------------------------------------------------


def priced(order: Order) -> Results:
    return Results(priced=PassOn(order), receipts=[f"receipt for {order.item}", "thank you"])


@petri_net(name="results-shop", description="Orders priced, with receipts, given by arc name")
def results_shop() -> Net:
    return shop(priced, priced_arc={"passes_on": "order"}, receipts_arc={"count": 2}, exposed=True)


def test_the_runner_lands_a_result_given_by_arc_name():
    async def go() -> tuple[dict, list[dict], dict]:
        owner = Owner(Registry.from_factories([results_shop]))
        sent = 0

        async def send(method: str, params: Optional[dict] = None) -> list[dict]:
            nonlocal sent
            sent += 1
            out = await owner.handle({"id": str(sent), "method": method, "params": params or {}})
            lines = list(out.lines)
            queue = list(out.launches)
            while queue:
                out = await owner.completed(await queue.pop(0).coroutine)
                lines.extend(out.lines)
                queue.extend(out.launches)
            return lines

        await send("load", {"net": "results-shop"})
        before = (await send("get_state"))[-1]["result"]
        lines = await send("fire", {"wait": True})
        after = (await send("get_state"))[-1]["result"]
        return before, lines, after

    before, lines, after = asyncio.run(go())
    outputs = [arc for arc in before["topology"]["arcs"] if arc["direction"] == "out"]
    assert outputs == [
        {"name": "priced", "place": "Priced", "transition": "Price", "direction": "out",
         "count": {"as_many_as": "order"}, "passes_on": "order"},
        {"name": "receipts", "place": "Receipts", "transition": "Price", "direction": "out", "count": 2},
    ]
    [kite] = [token["id"] for token in before["marking"]["places"]["Orders"]["tokens"]]
    [landed] = [line["params"] for line in lines if line.get("method") == "landed"]
    assert [(entry["place"], entry["id"]) for entry in landed["produced"]][0] == ("Priced", kite)
    assert [(entry["arc"], entry["place"]) for entry in landed["produced"]] == [
        ("priced", "Priced"), ("receipts", "Receipts"), ("receipts", "Receipts"),
    ]
    places = after["marking"]["places"]
    assert [token["id"] for token in places["Priced"]["tokens"]] == [kite]
    assert [token["label"] for token in places["Receipts"]["tokens"]] == ["'receipt for Kite'", "'thank you'"]
