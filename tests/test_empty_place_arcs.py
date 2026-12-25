"""Input arcs that accept an empty place: a reset arc, ``Arcs.take(..., list_of="all")``,
takes every token of its place, and a survey arc, ``Arcs.read(..., list_of="all")``, reads
every token, zero or more, and neither holds its transition back.

Two example nets are the acceptance nets, one per arc. The shop of
``examples/arcs_on_empty_places/shop.py`` surveys its promotions: the survey tests, and
those of what each promotion takes off an order, run on it. The traffic light of
``examples/arcs_on_empty_places/traffic_light.py`` takes every waiting car while the light
is green, and reads the light with a read arc: the reset arc tests run on it. Where neither
net can express a case, a small net is built inline. The light is one place, ``Light``, whose token
is its colour: ``Change`` cycles the light, unguarded, and ``Go`` takes every token of
``Waiting`` and reads ``Light``, guarded on green and someone waiting. The read always has a
token to read, so the guard is what holds the cars at amber and red; and the guard is what
keeps ``Go`` from firing on an empty queue, so the reset arc's zero case is shown with the guard
taken off. ``Hold`` reads the light too and waits for its launch, chosen only by name."""

from unittest.mock import ANY
import asyncio
from copy import deepcopy
import dataclasses
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from examples.arcs_on_empty_places import traffic_light as light_example  # noqa: E402
from examples.arcs_on_empty_places.shop import (  # noqa: E402
    PROMOTIONS, SCRIPT, SHIPPING, Order, Promotion, Receipt, build_shop, enabled, order, price_order, promotion, put,
    shop, step,
)
from examples.arcs_on_empty_places.traffic_light import (  # noqa: E402
    Colour, build_traffic_light, go, green_and_waiting, traffic_light,
)
from petritype import Counts, FiringCounts, Guards, PassOn, Results, petri_net  # noqa: E402
from petritype.core.events import ArcToken, Failed, Landed, Launched, LaunchedToken  # noqa: E402
from petritype.core.net_components import (  # noqa: E402
    Arcs,
    InputArc,
    Net,
    NetCheck,
    NetOperations,
    Transition,
    Place,
    TransitionFailedError,
)
from petritype.runner.owner import Owner  # noqa: E402
from petritype.runner.registry import Registry  # noqa: E402
from petritype.runtime import ControlSpec, ExecutionMode, Extend, Fire, Launch, RunContext, Runner  # noqa: E402
from firing_helpers import fire_and_land

# The shop after each step of its script: each receipt's order, savings and total, each
# saving, and the promotions running.
SHOP_AFTER_EACH_STEP = (
    {"Priced": [(1, (), 1200 + SHIPPING)], "Savings": [], "Promotions": []},
    {"Priced": [(1, (), 1200 + SHIPPING), (2, (("10% off", 280), ("Free shipping", SHIPPING)), 2800 - 280)],
     "Savings": [(2, "10% off", 280), (2, "Free shipping", SHIPPING)],
     "Promotions": ["10% off", "£5 off orders over £30", "Free shipping"]},
)

# The traffic light after each step of ``tests/protocol/08_traffic_light.json``.
LIGHT_AFTER_EACH_STEP = (
    {"Light": ["green"], "Waiting": [], "Passed": []},
    {"Light": ["amber"], "Waiting": [], "Passed": []},
    {"Light": ["red"], "Waiting": ["Car 1", "Car 2"], "Passed": []},
    {"Light": ["green"], "Waiting": ["Car 1", "Car 2"], "Passed": []},
    {"Light": ["green"], "Waiting": [], "Passed": ["Car 1", "Car 2"]},
    {"Light": ["green"], "Waiting": [], "Passed": ["Car 1", "Car 2", "Car 3"]},
    {"Light": ["amber"], "Waiting": [], "Passed": ["Car 1", "Car 2", "Car 3"]},
)


def is_green(light: Colour) -> bool:
    """Half of ``Go``'s guard: the light it reads is green, whoever is waiting."""
    return light == "green"


GREEN = Guards.function(is_green)
GREEN_AND_WAITING = Guards.function(green_and_waiting)


def timeless(events):
    """The events with every landing's ``duration_ms``, the one value that varies
    from run to run, set to zero, so a whole log compares by equality."""
    return [dataclasses.replace(event, duration_ms=0.0) if isinstance(event, Landed) else event for event in events]


def ids(net, place):
    return net.place_named(place).token_ids


def with_changes(net, *changes):
    """``net``'s places and transitions with ``changes`` applied: ``(drop, add)`` pairs
    where ``drop`` is a predicate over a component and ``add`` makes, from the first
    component dropped (``None`` when nothing is), what takes its place, so a replaced
    transition keeps its place in the declaration order (which the tie-break reads), or
    goes at the end when nothing is dropped."""
    components = [*(deepcopy(place) for place in net.places), *net.transitions]  # a place belongs to one net
    for drop, add in changes:
        kept, at, dropped = [], None, None
        for component in components:
            if not drop(component):
                kept.append(component)
            elif at is None:
                at, dropped = len(kept), component
        at = len(kept) if at is None else at
        components = [*kept[:at], *add(dropped), *kept[at:]]
    return components


def values(net, places):
    """The tokens of ``places``, by place name."""
    return {place: list(net.place_named(place).tokens) for place in places}


def the_shop(net):
    """The shop's marking in plain values (``SHOP_AFTER_EACH_STEP``)."""
    return {
        "Priced": [
            (r.order.number, tuple((s.promotion, s.amount) for s in r.savings), r.total)
            for r in net.place_named("Priced").tokens
        ],
        "Savings": [(s.order, s.promotion, s.amount) for s in net.place_named("Savings").tokens],
        "Promotions": [p.name for p in net.place_named("Promotions").tokens],
    }


def shop_with(*changes):
    return with_changes(build_shop(), *changes)


def light_with(*changes):
    return with_changes(build_traffic_light(), *changes)


def replacing(name, function, **settings):
    """A change replacing the transition called ``name`` with one of ``function`` and
    ``settings`` that declares the same arcs."""
    return (
        lambda c: isinstance(c, Transition) and c.name == name,
        lambda old: [Transition(name, function, inputs=old.inputs, outputs=old.outputs, **settings)],
    )


def seeding(name, place):
    """A change replacing the place called ``name`` with ``place``."""
    return (lambda c: isinstance(c, Place) and c.name == name, lambda _old: [place])


def at_green(net):
    """``net`` stepped from the seed, red, to green: one ``Change``."""
    assert light_example.step(net) == 1 and net.last_landed == "Change"
    assert light_example.colour(net) == "green"
    return net


async def send_all(owner, requests):
    """Each request in turn through ``owner``, each launch awaited and landed; the lines
    each one caused."""
    out_lines = []
    for n, (method, params) in enumerate(requests, 1):
        out = await owner.handle({"id": str(n), "method": method, "params": params or {}})
        lines = list(out.lines)
        queue = list(out.launches)
        while queue:
            out = await owner.completed(await queue.pop(0).coroutine)
            lines.extend(out.lines)
            queue.extend(out.launches)
        out_lines.append(lines)
    return out_lines


class TestTheShopSurveys:

    def test_the_script(self):
        net = build_shop()
        for tokens, expected in zip(SCRIPT, SHOP_AFTER_EACH_STEP, strict=True):
            put(net, tokens)
            assert step(net) == 1
            assert net.last_landed == "Price Order"
            assert the_shop(net) == expected
        assert enabled(net) == [] and step(net) == 0, "then the net is quiescent"
        assert values(net, ("Orders",)) == {"Orders": []}

    def test_price_order_waits_for_an_order_whatever_promotions_hold(self):
        net = build_shop()
        assert enabled(net) == []
        for running in PROMOTIONS:
            put(net, {"Promotions": [running]})
            assert "Price Order" not in enabled(net), "Orders is empty"
        put(net, {"Orders": [order(1, "Tea for two")]})
        assert enabled(net) == ["Price Order"]

    def test_an_empty_promotions_does_not_hold_price_order_back(self):
        net = build_shop()
        put(net, {"Orders": [order(1, "Tea for two")]})
        assert enabled(net) == ["Price Order"], "Promotions is empty and does not hold it back"

    def test_the_survey_moves_nothing(self):
        net = build_shop()
        put(net, SCRIPT[1])
        promotions = ids(net, "Promotions")
        (taken,) = ids(net, "Orders")
        net.drain_events()
        step(net)
        assert timeless(net.drain_events()) == [
            Launched(1, "Price Order", ANY, (
                LaunchedToken("order", "Orders", taken, "take"),
                *(LaunchedToken("promotions", "Promotions", running, "read") for running in promotions),
            )),
            Landed(1, "Price Order", (
                ArcToken("priced", "Priced", 5), ArcToken("savings", "Savings", 6), ArcToken("savings", "Savings", 7),
            ), 0.0),
        ], "a survey takes nothing: every promotion is listed as read"
        assert ids(net, "Promotions") == promotions, "the promotions stay, with their ids"

    def test_an_order_no_promotion_applies_to_gives_savings_nothing(self):
        """The second output gets no token when nothing applies: no promotion running,
        or none the order qualifies for."""
        net = build_shop()
        put(net, {"Promotions": [promotion("£5 off orders over £30")], "Orders": [order(1, "Teapot")]})
        (running,), (taken,) = ids(net, "Promotions"), ids(net, "Orders")
        net.drain_events()
        assert step(net) == 1
        assert timeless(net.drain_events()) == [
            Launched(1, "Price Order", ANY, (
                LaunchedToken("order", "Orders", taken, "take"), LaunchedToken("promotions", "Promotions", running, "read"),
            )),
            Landed(1, "Price Order", (ArcToken("priced", "Priced", ids(net, "Priced")[0]),), 0.0),
        ]
        assert the_shop(net)["Priced"] == [(1, (), 2800 + SHIPPING)]

    def test_the_transition_function_gets_a_list_oldest_first_possibly_empty(self):
        seen = []

        def record(order: Order, promotions: list[Promotion]) -> Results:
            seen.append((order.number, [p.name for p in promotions]))
            return price_order(order, promotions)

        net = NetOperations.build(shop_with(
            replacing("Price Order", record),
        ))
        for tokens in SCRIPT:
            put(net, tokens)
            step(net)
        assert seen == [(1, []), (2, ["10% off", "£5 off orders over £30", "Free shipping"])]

    def test_a_survey_hands_over_a_copy(self):
        def scribble(order: str, notes: list[list]) -> str:
            for note in notes:
                note.append("scribbled")
            notes.clear()
            return order

        net = NetOperations.build([
            Place("Orders", str, ["Order 1"]),
            Place("Notes", list, [["fragile"], ["gift"]]),
            Place("Priced", str),
            Transition(
                "Price Order", scribble,
                inputs=[Arcs.take("order", "Orders"), Arcs.read("notes", "Notes", list_of="all")],
                outputs=[Arcs.output("priced", "Priced")],
            ),
        ], record_events=True)
        before = ids(net, "Notes")
        net.drain_events()
        assert step(net) == 1
        assert net.place_named("Notes").tokens == [["fragile"], ["gift"]], "the place is untouched"
        assert ids(net, "Notes") == before
        assert timeless(net.drain_events()) == [
            Launched(1, "Price Order", ANY, (
                LaunchedToken("order", "Orders", 1, "take"),
                *(LaunchedToken("notes", "Notes", note, "read") for note in before),
            )),
            Landed(1, "Price Order", (ArcToken("priced", "Priced", 4),), 0.0),
        ], "the notes are listed as read, and no event tells of a change to them"

    def test_a_guard_still_holds_it_back(self):
        net = NetOperations.build(shop_with(
            replacing("Price Order", price_order, guard=Guards.function(lambda order: False, name="refuses")),
        ))
        put(net, {"Orders": [order(1, "Tea for two")]})
        assert enabled(net) == [] and step(net) == 0

    def test_the_concurrent_runner_runs_the_script_too(self):
        net = build_shop()
        for tokens in SCRIPT:
            put(net, tokens)
            asyncio.run(Runner.run(RunContext(net=net, mode=ExecutionMode.CONCURRENT)))
        assert the_shop(net) == SHOP_AFTER_EACH_STEP[-1]


class TestWhatEachPromotionTakesOff:

    def test_a_promotion_with_a_minimum_applies_only_above_it(self):
        five_off = promotion("£5 off orders over £30")
        assert price_order(order(1, "Teapot"), [five_off]).by_arc["priced"].total == 2800 + SHIPPING
        assert price_order(order(2, "Hamper"), [five_off]).by_arc["priced"].total == 4500 + SHIPPING - 500

    def test_every_promotion_at_once_is_worked_out_on_the_order_as_it_stands(self):
        result = price_order(order(1, "Hamper"), list(PROMOTIONS))
        receipt = result.by_arc["priced"]
        assert [s.amount for s in receipt.savings] == [450, 500, SHIPPING]
        assert receipt.total == 4500 + SHIPPING - 450 - 500 - SHIPPING
        assert result.by_arc["savings"] == list(receipt.savings), "one saving along the arc per promotion applied"

    def test_a_receipt_never_comes_to_less_than_nothing(self):
        everything = Promotion(name="Everything off", amount_off=10_000)
        assert price_order(order(1, "Tea for two"), [everything]).by_arc["priced"].total == 0


class TestTheTrafficLightsResetArc:

    def test_the_transcripts_script(self):
        net = build_traffic_light()
        for (transition, tokens), expected in zip(light_example.SCRIPT, LIGHT_AFTER_EACH_STEP, strict=True):
            light_example.put(net, tokens)
            assert light_example.step(net) == 1, transition
            assert net.last_landed == transition
            assert light_example.marking(net) == expected, transition

    def test_the_light_goes_round_by_itself(self):
        net = build_traffic_light(record_events=True)
        net.drain_events()
        seen = [light_example.colour(net)]
        for firing in (1, 2, 3):
            (light,) = ids(net, "Light")
            assert light_example.step(net) == 1
            (fresh,) = ids(net, "Light")
            assert fresh != light, "the light goes back with a fresh token"
            assert timeless(net.drain_events()) == [
                Launched(firing, "Change", ANY, (LaunchedToken("light", "Light", light, "take"),)),
                Landed(firing, "Change", (ArcToken("light", "Light", fresh),), 0.0),
            ], "the light alone"
            seen.append(light_example.colour(net))
        assert seen == ["red", "green", "amber", "red"]
        assert FiringCounts.by_transition(net) == {
            "Go": Counts(), "Change": Counts(reserved=3, launched=3, landed=3), "Hold": Counts(),
        }, "Change alone, unguarded: nobody is waiting, and Hold is chosen only by name"

    def test_go_is_held_at_red_and_amber_and_with_nobody_waiting(self):
        net = build_traffic_light()
        assert light_example.enabled(net) == ["Change", "Hold"], "red, and nobody waiting"
        light_example.step(net)  # Change, to green
        assert light_example.enabled(net) == ["Change", "Hold"], \
            "green, but nobody waiting: the reset arc would accept the empty Waiting, and the guard holds Go"
        light_example.step(net)  # Change, to amber
        light_example.put(net, {"Waiting": ["Car 1"]})
        assert light_example.enabled(net) == ["Change", "Hold"], \
            "amber: the read has a colour to read, and the guard holds Car 1"
        light_example.step(net)  # Change, to red
        assert light_example.enabled(net) == ["Change", "Hold"], "red: Car 1 waits for green"
        light_example.step(net)  # Change, to green
        assert light_example.enabled(net) == ["Go", "Change", "Hold"]
        assert light_example.marking(net, ("Waiting", "Passed")) == {"Waiting": ["Car 1"], "Passed": []}

    def test_at_green_with_cars_waiting_both_are_enabled_and_go_fires(self):
        def cars_at_green(net):
            at_green(net)
            light_example.put(net, {"Waiting": ["Car 1", "Car 2"]})
            assert sorted(light_example.enabled(net)) == ["Change", "Go", "Hold"]
            light_example.step(net)
            return net.last_landed, light_example.marking(net)

        net = build_traffic_light()
        assert cars_at_green(net) == (
            "Go", {"Light": ["green"], "Waiting": [], "Passed": ["Car 1", "Car 2"]},
        ), "Go is declared before Change, and the runner fires the first declared"
        assert light_example.enabled(net) == ["Change", "Hold"], "and then the light changes"
        built = build_traffic_light()
        go_node, change = (built.transition_named(name) for name in ("Go", "Change"))
        change_first = NetOperations.build(with_changes(
            built, (lambda c: c is go_node or c is change, lambda _first: [change, go_node]),
        ))
        assert cars_at_green(change_first) == (
            "Change", {"Light": ["amber"], "Waiting": ["Car 1", "Car 2"], "Passed": []},
        ), "declared the other way round, Change always wins at green"
        assert all(light_example.step(change_first) == 1 for _ in range(30))
        assert FiringCounts.by_transition(change_first) == {
            "Change": Counts(reserved=32, launched=32, landed=32), "Go": Counts(), "Hold": Counts(),
        }, "and the cars never go"

    def test_the_reset_arc_takes_every_car_oldest_first(self):
        net = at_green(build_traffic_light())
        light_example.put(net, {"Waiting": ["Car 1", "Car 2", "Car 3"]})
        cars, (light,) = ids(net, "Waiting"), ids(net, "Light")
        net.drain_events()
        assert light_example.step(net) == 1 and net.last_landed == "Go"
        assert timeless(net.drain_events()) == [
            Launched(2, "Go", ANY, (
                *(LaunchedToken("cars", "Waiting", car, "take") for car in cars),
                LaunchedToken("light", "Light", light, "read"),
            )),
            Landed(2, "Go", tuple(ArcToken("passed", "Passed", car) for car in cars), 0.0),
        ], "every car taken, oldest first, and the light only read; one token a car, each passed on with its id"
        assert light_example.marking(net) == {
            "Light": ["green"], "Waiting": [], "Passed": ["Car 1", "Car 2", "Car 3"],
        }

    def test_go_leaves_the_lights_token_as_it_was(self):
        net = at_green(build_traffic_light())
        (light,) = ids(net, "Light")
        for car in ("Car 1", "Car 2"):
            light_example.put(net, {"Waiting": [car]})
            assert light_example.step(net) == 1 and net.last_landed == "Go"
            assert ids(net, "Light") == (light,), "the read leaves the light as it was, with its id"
        assert light_example.marking(net, ("Light", "Passed")) == {"Light": ["green"], "Passed": ["Car 1", "Car 2"]}
        assert light_example.step(net) == 1 and net.last_landed == "Change"
        assert ids(net, "Light") != (light,), "Change takes it and puts back a fresh one"

    def test_the_transition_function_gets_every_car_oldest_first_and_the_colour(self):
        seen = []

        def record(cars: list[str], light: Colour) -> list[PassOn[str]]:
            seen.append((cars, light))
            return go(cars, light)

        net = NetOperations.build(light_with(
            replacing("Go", record, guard=GREEN_AND_WAITING),
        ))
        for _, tokens in light_example.SCRIPT:
            light_example.put(net, tokens)
            light_example.step(net)
        assert seen == [(["Car 1", "Car 2"], "green"), (["Car 3"], "green")]

    @pytest.mark.parametrize("guard", [None, GREEN], ids=["no guard", "green alone"])
    def test_without_its_guard_go_fires_at_green_with_nobody_waiting_and_takes_nothing(self, guard):
        seen = []

        def record(cars: list[str], light: Colour) -> list[PassOn[str]]:
            seen.append(cars)
            return go(cars, light)

        net = NetOperations.build(light_with(
            seeding("Light", Place("Light", Colour, [Colour("green")])),
            replacing("Go", record, guard=guard),
        ), record_events=True)
        (light,) = ids(net, "Light")
        assert light_example.enabled(net) == ["Go", "Change", "Hold"], "an empty Waiting does not hold the reset arc back"
        net.drain_events()
        assert light_example.step(net) == 1 and net.last_landed == "Go"
        assert timeless(net.drain_events()) == [
            Launched(1, "Go", ANY, (LaunchedToken("light", "Light", light, "read"),)),
            Landed(1, "Go", (), 0.0),
        ], "the reset arc's zero case: nothing taken, nothing put, the light only read"
        assert seen == [[]] and ids(net, "Light") == (light,)
        assert all(light_example.step(net) == 1 for _ in range(5))
        assert FiringCounts.by_transition(net) == {
            "Go": Counts(reserved=6, launched=6, landed=6), "Change": Counts(), "Hold": Counts(),
        }, "Go, declared first, wins every step: the light sticks on green"
        assert light_example.marking(net) == {"Light": ["green"], "Waiting": [], "Passed": []}
        with pytest.raises(ValueError, match="Go") as raised:
            NetCheck.assert_no_source_transitions(net)
        assert "Change" not in str(raised.value), "a source: Go's only consuming arc is the reset arc"

    def test_the_read_alone_would_let_a_car_through_at_red(self):
        net = NetOperations.build(light_with(
            replacing("Go", go),
        ))
        light_example.put(net, {"Waiting": ["Car 1"]})
        assert light_example.enabled(net) == ["Go", "Change", "Hold"], \
            "Light is never empty, so without its guard the read lets Car 1 through at red"
        assert light_example.step(net) == 1 and net.last_landed == "Go"
        assert light_example.marking(net) == {"Light": ["red"], "Waiting": [], "Passed": ["Car 1"]}

    def test_the_light_never_stops(self):
        net = build_traffic_light()
        assert all(light_example.step(net) == 1 for _ in range(30))
        assert FiringCounts.by_transition(net) == {
            "Go": Counts(), "Change": Counts(reserved=30, launched=30, landed=30), "Hold": Counts(),
        }
        assert light_example.marking(net, ("Light",)) == {"Light": ["red"]}

    def test_a_guard_still_holds_the_reset_arc_back(self):
        net = NetOperations.build(light_with(
            replacing("Go", go, guard=Guards.function(lambda light: False, name="refuses")),
        ))
        light_example.put(at_green(net), {"Waiting": ["Car 1"]})
        assert light_example.enabled(net) == ["Change", "Hold"]
        assert light_example.step(net) == 1 and net.last_landed == "Change"
        assert light_example.marking(net, ("Waiting",)) == {"Waiting": ["Car 1"]}

    @pytest.mark.parametrize("cars", [["Car 1", "Car 2"], []])
    def test_a_failed_go_puts_the_cars_back_oldest_first_with_their_ids(self, cars):
        def fail(cars: list[str], light: Colour) -> list[PassOn[str]]:
            raise RuntimeError("the road is closed")

        # Guarded on green alone, so that it fires on an empty Waiting too.
        net = NetOperations.build(light_with(
            replacing("Go", fail, guard=GREEN),
        ), record_events=True)
        light_example.put(at_green(net), {"Waiting": cars})
        before = {place: ids(net, place) for place in ("Light", "Waiting")}
        net.drain_events()
        with pytest.raises(TransitionFailedError) as raised:
            light_example.step(net)
        assert raised.value.consumed == {"cars": cars}, "the read consumed nothing"
        assert light_example.marking(net, ("Light", "Waiting")) == {"Light": ["green"], "Waiting": cars}
        assert {place: ids(net, place) for place in before} == before
        (light,) = before["Light"]
        assert net.drain_events() == [
            Launched(2, "Go", ANY, (
                *(LaunchedToken("cars", "Waiting", car, "take") for car in before["Waiting"]),
                LaunchedToken("light", "Light", light, "read"),
            )),
            Failed(2, "Go", "transition_function", "RuntimeError: the road is closed", tuple(
                ArcToken("cars", "Waiting", car) for car in before["Waiting"]
            )),
        ], "the cars are put back oldest first; the light, only read, never left"

    def test_the_concurrent_runner_runs_the_script_too(self):
        net = build_traffic_light()
        for (transition, tokens), expected in zip(light_example.SCRIPT, LIGHT_AFTER_EACH_STEP, strict=True):
            light_example.put(net, tokens)
            summary = asyncio.run(Runner.run(RunContext(net=net, mode=ExecutionMode.CONCURRENT),
                                             stop_after_n_firings=1))
            assert summary.transition_counts == {transition: Counts(reserved=1, launched=1, landed=1)}, transition
            assert not summary.quiesced, transition
            assert light_example.marking(net) == expected, transition


class TestBuildChecks:

    @pytest.mark.parametrize("arc", [Arcs.take, Arcs.read], ids=["reset", "survey"])
    def test_a_plain_argument_is_refused(self, arc):
        def function(light: str, cars: str) -> None:
            return None

        with pytest.raises(TypeError, match=r"input arc 'cars' .*'cars' must be annotated list\[str\]"):
            NetOperations.build([
                Place("Light", str), Place("Waiting", str),
                Transition("Go", function, inputs=[Arcs.take("light", "Light"), arc("cars", "Waiting", list_of="all")]),
            ])

    def test_an_unannotated_argument_is_refused(self):
        with pytest.raises(TypeError, match="it has no annotation"):
            NetOperations.build([
                Place("Light", str), Place("Waiting", str),
                Transition(
                    "Go", lambda light, cars: None,
                    inputs=[Arcs.take("light", "Light"), Arcs.take("cars", "Waiting", list_of="all")],
                ),
            ])

    def test_a_list_of_another_type_is_refused(self):
        def function(light: str, cars: list[int]) -> None:
            return None

        with pytest.raises(TypeError):
            NetOperations.build([
                Place("Light", str), Place("Waiting", str),
                Transition("Go", function, inputs=[Arcs.take("light", "Light"), Arcs.take("cars", "Waiting", list_of="all")]),
            ])

    def test_a_reset_arc_on_a_place_of_lists_hands_over_a_list_of_lists(self):
        def function(baskets: list[list[str]]) -> int:
            return len(baskets)

        net = NetOperations.build([
            Place("Baskets", list[str], [["a"], ["b", "c"]]),
            Place("Counted", int),
            Transition(
                "Count", function,
                inputs=[Arcs.take("baskets", "Baskets", list_of="all")],
                outputs=[Arcs.output("counted", "Counted")],
            ),
        ])
        step(net)
        assert net.place_named("Counted").tokens == [2] and net.place_named("Baskets").tokens == []
        with pytest.raises(TypeError, match=r"list\[list\[str\]\]"):
            NetOperations.build([
                Place("Baskets", list[str]),
                Transition("Count", lambda baskets: 0, inputs=[Arcs.take("baskets", "Baskets", list_of="all")]),
            ])

    def test_the_arcs_declare_what_the_engine_reads(self):
        """The survey and the reset arc are what their arcs declare: every token, with no
        least, so neither holds its transition back; every other arc needs a token."""
        shop_net, light_net = build_shop(), build_traffic_light()
        inputs = [(t.name, arc) for t in shop_net.transitions for arc in t.inputs]
        (survey,) = [arc for _, arc in inputs if arc.does == "read"]
        assert (survey.place, survey.list_of, survey.at_least) == ("Promotions", "all", 0)
        assert not NetCheck.requires_presence(survey)
        assert all(NetCheck.requires_presence(arc) for _, arc in inputs if arc.does == "take")

        inputs = [(t.name, arc) for t in light_net.transitions for arc in t.inputs]
        [(go, reset)] = [(name, arc) for name, arc in inputs if arc.does == "take" and arc.list_of == "all"]
        reads = {name: arc for name, arc in inputs if arc.does == "read"}
        assert (reset.place, go, reset.at_least) == ("Waiting", "Go", 0)
        assert not NetCheck.requires_presence(reset)
        assert all(NetCheck.requires_presence(arc) for _, arc in inputs if arc is not reset)
        assert {name: (read.place, read.list_of) for name, read in reads.items()} == {
            "Go": ("Light", None), "Hold": ("Light", None),
        }
        assert all(NetCheck.requires_presence(read) for read in reads.values()), \
            "a read arc needs a token to read (Light always has one: the guard holds the cars back)"


class TestStaticChecks:

    def test_the_shop_has_no_source_and_no_cycle(self):
        net = build_shop()
        NetCheck.assert_no_source_transitions(net)
        NetCheck.assert_acyclic(net)

    def test_the_traffic_lights_go_is_structurally_a_source_and_its_light_goes_round_a_cycle(self):
        # The check reads arcs, not guards: Go's only consuming arc is its reset arc, so it is
        # named, guard and all (the example does not call the check; the unguarded Go above
        # shows what the guard prevents), and Hold, which only reads. Change takes the light,
        # so it is not.
        net = build_traffic_light()
        with pytest.raises(ValueError, match="Go, Hold") as raised:
            NetCheck.assert_no_source_transitions(net)
        assert "Change" not in str(raised.value)
        with pytest.raises(ValueError, match="Light → Change → Light"):
            NetCheck.assert_acyclic(net)

    def test_a_loop_closed_through_a_reset_arc_is_not_a_cycle(self):
        # Built inline: the traffic light's own loop is a cycle of take arcs, so it cannot show this.
        def open_gate(signal: str, queue: list[str]) -> list[str]:
            return queue

        def rejoin(item: str) -> str:
            return item

        net = NetOperations.build([
            Place("Gate", str, ["open"]),
            Place("Queue", str, ["a", "b"]),
            Place("Through", str),
            Transition(
                "Open Gate", open_gate,
                inputs=[Arcs.take("signal", "Gate"), Arcs.take("queue", "Queue", list_of="all")],
                outputs=[Arcs.output("through", "Through", count=Arcs.as_many_as("queue"))],
            ),
            Transition(
                "Rejoin", rejoin,
                inputs=[Arcs.take("item", "Through")],
                outputs=[Arcs.output("queue", "Queue")],
            ),
        ], expect_acyclic=True)
        NetCheck.assert_no_source_transitions(net)
        fired = asyncio.run(fire_and_land(net, times=None))
        assert fired == 3, "Open Gate once, Rejoin twice: every round costs a Gate token"
        assert values(net, ("Queue", "Through", "Gate")) == {"Queue": ["a", "b"], "Through": [], "Gate": []}

    def test_a_loop_closed_through_a_take_is_still_a_cycle(self):
        def rerun(receipt: Receipt) -> Order:
            return receipt.order

        with pytest.raises(ValueError, match="Orders → Price Order → Priced → Rerun → Orders"):
            NetOperations.build(shop_with((lambda c: False, lambda _none: [
                Transition(
                    "Rerun", rerun,
                    inputs=[Arcs.take("receipt", "Priced")],
                    outputs=[Arcs.output("orders", "Orders")],
                ),
            ])), expect_acyclic=True)


class TestOverTheWire:

    @pytest.mark.asyncio
    async def test_the_shop_lists_its_survey_and_consumes_nothing_through_it(self):
        owner = Owner(Registry.from_factories([shop]))
        _, state, injected, fired = await send_all(owner, [
            ("load", {"net": "shop"}),
            ("get_state", None),
            ("inject", {"place": "Orders", "token": order(1, "Tea for two").model_dump()}),
            ("fire", {"wait": True}),
        ])
        inputs = {(e["place"], e["transition"]): e
                  for e in state[-1]["result"]["topology"]["arcs"] if e["direction"] == "in"}
        assert inputs == {
            ("Orders", "Price Order"): {"name": "order", "place": "Orders", "transition": "Price Order",
                                        "direction": "in", "does": "take"},
            ("Promotions", "Price Order"): {"name": "promotions", "place": "Promotions", "transition": "Price Order",
                                            "direction": "in", "does": "read", "list_of": "all", "at_least": 0},
        }
        assert fired[0]["method"] == "launched" and fired[0]["params"]["firing"] == 1
        assert fired[0]["params"]["tokens"] == [
            {"arc": "order", "place": "Orders", "id": injected[-1]["result"]["id"], "does": "take"},
        ], "nothing from Promotions, which is empty and only read"

    @pytest.mark.asyncio
    async def test_the_traffic_light_lists_its_reset_arc_and_its_read_and_consumes_nothing_through_the_read(self):
        owner = Owner(Registry.from_factories([traffic_light]))
        _, state, changed, injected, gone = await send_all(owner, [
            ("load", {"net": "traffic-light"}),
            ("get_state", None),
            ("fire", {"wait": True}),
            ("inject", {"place": "Waiting", "token": "Car 1"}),
            ("fire", {"wait": True}),
        ])
        result = state[-1]["result"]
        inputs = {(e["place"], e["transition"]): (e["name"], e["does"], e.get("list_of"), e.get("at_least"))
                  for e in result["topology"]["arcs"] if e["direction"] == "in"}
        assert inputs == {
            ("Waiting", "Go"): ("cars", "take", "all", 0),
            ("Light", "Go"): ("light", "read", None, None),
            ("Light", "Change"): ("light", "take", None, None),
            ("Light", "Hold"): ("light", "read", None, None),
        }
        (light,) = result["marking"]["places"]["Light"]["tokens"]
        assert changed[0]["method"] == "launched" and changed[0]["params"]["transition"] == "Change"
        assert changed[0]["params"]["firing"] == 1
        assert changed[0]["params"]["tokens"] == [
            {"arc": "light", "place": "Light", "id": light["id"], "does": "take"},
        ], "the light alone"
        (green,) = next(line for line in changed if line.get("method") == "landed")["params"]["produced"]
        assert gone[0]["method"] == "launched" and gone[0]["params"]["transition"] == "Go"
        assert gone[0]["params"]["firing"] == 2
        assert gone[0]["params"]["tokens"] == [
            {"arc": "cars", "place": "Waiting", "id": injected[-1]["result"]["id"], "does": "take"},
            {"arc": "light", "place": "Light", "id": green["id"], "does": "read"},
        ], "the car taken; the light only read"


@petri_net(name="spare-lamps", description="Lamps of the light's colours, brought in from outside")
def spare_lamps() -> Net:
    return NetOperations.build([Place("Spares", Colour, port=True)])


class TestTheTrafficLightsControls:
    """What the traffic light declares beside the net (PROTOCOL.md §5.1): the light's
    ``Colour``, the controls ``car``, ``change``, ``hold`` and ``release``, and the light's
    place style."""


    def test_a_colour_is_a_string_with_the_lamps_hex(self):
        assert {name: Colour(name).fill for name in light_example.COLOURS} == {
            "red": "#ff6347", "green": "#32cd32", "amber": "#ffa500",
        }
        assert Colour("red") == "red" and isinstance(Colour("red"), str)
        assert type(light_example.next_colour(Colour("amber"))) is Colour
        with pytest.raises(ValueError):
            Colour("blue")

    @pytest.mark.asyncio
    async def test_a_colour_round_trips_through_inject_and_get_token(self):
        """In through a port of colours, since ``Light`` is the light's own place and no
        port: an inject there is refused, and only ``Change`` changes the light. Out of
        ``Light`` as of any place."""
        owner = Owner(Registry.from_factories([spare_lamps]))
        _, injected, blue = await send_all(owner, [
            ("load", {"net": "spare-lamps"}),
            ("inject", {"place": "Spares", "token": "green"}),
            ("inject", {"place": "Spares", "token": "blue"}),
        ])
        assert injected[0]["method"] == "added" and injected[0]["params"]["fill"] == "#32cd32"
        assert blue[-1]["error"]["code"] == "invalid_token"
        spares = owner._loaded.outer.net.place_named("Spares").tokens
        assert type(spares[-1]) is Colour and spares == ["green"]
        (token,) = await send_all(owner, [("get_token", {"id": injected[-1]["result"]["id"]})])
        assert token[-1]["result"]["value"] == "green" and token[-1]["result"]["kind"] == "json"

        owner = Owner(Registry.from_factories([traffic_light]))
        _, refused, state = await send_all(owner, [
            ("load", {"net": "traffic-light"}),
            ("inject", {"place": "Light", "token": "green"}),
            ("get_state", None),
        ])
        assert refused[-1]["error"]["code"] == "encapsulated_net"
        (light,) = state[-1]["result"]["marking"]["places"]["Light"]["tokens"]
        (token,) = await send_all(owner, [("get_token", {"id": light["id"]})])
        assert token[-1]["result"]["value"] == "red" and token[-1]["result"]["kind"] == "json"

    @pytest.mark.asyncio
    async def test_the_four_controls_and_the_style_in_the_topology(self):
        owner = Owner(Registry.from_factories([traffic_light]))
        _, state = await send_all(owner, [("load", {"net": "traffic-light"}), ("get_state", None)])
        result = state[-1]["result"]
        assert result["topology"]["controls"] == [
            {"name": "car", "label": "+ Car", "kind": "text", "node": "Waiting", "action": "inject",
             "config": {"placeholder": "name"}},
            {"name": "change", "label": "Change", "kind": "button", "node": "Change", "action": "fire"},
            {"name": "hold", "label": "Hold", "kind": "button", "node": "Hold", "action": "fire"},
            {"name": "release", "label": "Release", "kind": "select", "node": "Hold", "action": "launch",
             "config": {"options": ["ambulance", "parade", "roadworks"], "value": "parade"}},
        ]
        assert [place.get("style") for place in result["topology"]["places"]] == [{"fill": "token"}, None, None, None]
        (light,) = result["marking"]["places"]["Light"]["tokens"]
        assert light["fill"] == "#ff6347"

    def test_an_empty_name_numbers_the_car_from_the_marking(self):
        car = light_example.CONTROLS["car"]
        assert ControlSpec.command(car, "", build_traffic_light()) == Extend("Waiting", ["Car 1"])
        # Passed is no port: its cars are in the net's definition.
        net = NetOperations.build(light_with(seeding("Passed", Place("Passed", str, ["Bus", "Car 2"]))))
        light_example.put(net, {"Waiting": ["Car 1"]})
        assert ControlSpec.command(car, "", net) == Extend("Waiting", ["Car 4"])
        assert ControlSpec.command(car, "Taxi", net) == Extend("Waiting", ["Taxi"])

    @pytest.mark.asyncio
    async def test_pressing_car_adds_a_car_with_no_fill(self):
        owner = Owner(Registry.from_factories([traffic_light]))
        _, first, named = await send_all(owner, [
            ("load", {"net": "traffic-light"}),
            ("press", {"control": "car", "value": ""}),
            ("press", {"control": "car", "value": "Taxi"}),
        ])
        assert [line.get("method") for line in first] == ["added", None]
        assert "fill" not in first[0]["params"] and first[-1]["result"]["status"] == "pressed"
        assert named[-1]["result"]["status"] == "pressed"
        assert light_example.marking(owner._loaded.outer.net)["Waiting"] == ["Car 1", "Taxi"]

    @pytest.mark.asyncio
    async def test_pressing_change_fires_change_unless_it_is_switched_off(self):
        """A press is a ``fire`` of ``Change``: answered at its launch, the landing told after,
        and refused while ``Change`` is switched off."""
        owner = Owner(Registry.from_factories([traffic_light]))
        _, changed, _, held = await send_all(owner, [
            ("load", {"net": "traffic-light"}),
            ("press", {"control": "change"}),
            ("switch_off", {"transition": "Change"}),
            ("press", {"control": "change"}),
        ])
        assert [line.get("method") for line in changed] == ["launched", "enabled", None, "landed", "enabled"], \
            "the launch takes the light, so nothing is enabled while Change is in flight"
        assert changed[2] == {"id": "2", "result": {
            "status": "pressed", "firings": [{"firing": 1, "transition": "Change"}], "marking_stamp": 1,
            "running": False, "running_stamp": 0,
        }}, "answered at the launch"
        assert changed[3]["params"]["produced"] == [
            {"arc": "light", "place": "Light", "id": "2", "label": "'green'", "fill": "#32cd32"},
        ], "the new light carries its colour"
        assert held == [{"id": "4", "error": {"code": "not_enabled", "message": (
            "a press of 'change' is refused: transition 'Change' is not enabled: switched off"
        )}}]
        assert light_example.colour(owner._loaded.outer.net) == "green"


class TestTheTrafficLightsHold:
    """``Hold`` waits for its launch: reserved, it holds the light it reads, so ``Change``
    waits and the light stays; launched, it notes the hold with the reason its launch
    handed it."""

    def test_a_hold_keeps_the_light_and_its_release_notes_the_reason(self):
        net = build_traffic_light()
        assert asyncio.run(light_example.hold_light(net)) == (
            "Hold reserved: an officer holds the light at red, and Change waits for it"
        )
        assert asyncio.run(light_example.fire(net)) is None, "Change waits for the light Hold reads"
        assert light_example.colour(net) == "red"
        assert asyncio.run(light_example.release(net, "parade")) == (
            "Hold launched for the parade, landing with the note 'held for the parade': "
            "'held at red for the parade' is noted, and the light may change"
        )
        assert net.place("Holds").tokens == ["held at red for the parade"]
        assert light_example.step(net) == 1 and net.last_landed == "Change", "the light is free again"

    def test_a_hold_launched_with_no_reason_is_noted_without_one(self):
        net = build_traffic_light()

        async def hold_and_release():
            await NetOperations.fire(net, "Hold")
            return await NetOperations.launch(net, "Hold", wait=True)

        firing = asyncio.run(hold_and_release())
        assert net.place("Holds").tokens == ["held at red"]
        assert firing.outcome is not None and firing.outcome.landed
        assert firing.outcome.note is None, "a launch with no reason hands back no note"

    @pytest.mark.parametrize("value, held, note", [
        (7, "held at red", None),
        (0, "held at red", None),
        (2.5, "held at red", None),
        (True, "held at red", None),
        (False, "held at red", None),
        ("7", "held at red for the 7", "held for the 7"),
        ("", "held at red for the ", "held for the "),
    ], ids=repr)
    def test_only_a_text_is_a_reason_the_empty_one_too(self, value, held, note):
        net = build_traffic_light()

        async def hold_and_release():
            await NetOperations.fire(net, "Hold")
            return await NetOperations.launch(net, "Hold", value=value, wait=True)

        firing = asyncio.run(hold_and_release())
        assert net.place("Holds").tokens == [held]
        assert firing.outcome is not None and firing.outcome.landed and firing.outcome.note == note

    def test_hold_reserves_and_release_launches_with_the_reason_chosen(self):
        assert ControlSpec.command(light_example.CONTROLS["hold"], None) == Fire("Hold")
        assert ControlSpec.command(light_example.CONTROLS["release"], "roadworks") == Launch("Hold", "roadworks")
        assert light_example.CONTROLS["release"].config["options"] == list(light_example.REASONS)


class TestTheVisualiser:

    @staticmethod
    def drawn_inputs(net):
        pytest.importorskip("rustworkx")
        from petritype.plotting.rustworkx_graph import RustworkxGraph
        from petritype.plotting.rustworkx_to_graphviz import RustworkxToGraphviz
        _, arc_attributes = RustworkxToGraphviz.activation_coloured_attr_functions(net)
        drawn = {}
        for arc in RustworkxGraph.from_net(net).edges():
            if isinstance(arc.arc, InputArc):
                drawn[(arc.place, arc.transition)] = arc_attributes(arc)
        return drawn

    def test_the_survey_is_dotted_with_an_arrowhead_and_a_hollow_square_at_its_place(self):
        drawn = self.drawn_inputs(build_shop())
        assert drawn[("Promotions", "Price Order")] == {
            "style": "dotted", "color": "dimgray", "arrowhead": "normal", "penwidth": "1",
            "dir": "both", "arrowtail": "obox",
        }
        assert "arrowhead" not in drawn[("Orders", "Price Order")], "a plain take keeps its plain head"

    def test_the_reset_arc_is_solid_with_a_hollow_square_at_its_place_and_the_read_dotted_with_an_arrowhead(self):
        drawn = self.drawn_inputs(build_traffic_light())
        assert drawn[("Waiting", "Go")] == {"color": "black", "penwidth": "1", "dir": "both", "arrowtail": "obox"}
        assert drawn[("Light", "Go")] == {
            "style": "dotted", "color": "dimgray", "arrowhead": "normal", "penwidth": "1",
        }
        assert "arrowhead" not in drawn[("Light", "Change")], "a plain take keeps its plain head"
