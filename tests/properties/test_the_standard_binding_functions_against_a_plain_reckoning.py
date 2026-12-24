"""The three standard binding functions held to a plain reckoning of the limits
(``binding_function_rules`` 3, 23 to 25), and ``as_much_as_fits`` on a lone arc of
all held to the default.

``T`` takes all from ``A`` along ``a`` and all from ``B`` along ``b``, each with a
least, declared ``a`` first or ``b`` first, and optionally one token along ``x`` from
``X``. It puts a new token into ``C``, which has a capacity, for ``x``, passes ``a``
on into ``C``, and ``b`` into ``C`` or into ``E``, which has none. ``A`` and ``B`` may
keep a minimum. Its binding function is one of the standard ones, deciding both arcs
or one of them, the other left to the default.

The reckoning works out, from the room in ``C`` and the tokens above each minimum,
the most each arc may take beside what the others take, the arcs not yet decided and
the arc left to the default counted at their leasts, and deals as each function
says; the default arc then takes what fits. The engine and the reckoning must agree,
firing after firing, on whether ``T`` is enabled, on every place's tokens, and,
where the function decides both arcs, on what holds it back. So a standard
function's answer always fits: it is never held back where a binding exists."""

import asyncio
from typing import Any, Optional

import pytest
from hypothesis import given
from hypothesis import strategies as st

from petritype import (
    Arcs, BindingFunctions, Filters, HeldBack, NetOperations, Parameter, PassOn, Place, Results, Transition,
    TransitionStatuses,
)

pytestmark = pytest.mark.property

INFINITE = 10**9


def even(token: int) -> bool:
    return token % 2 == 0


FUNCTIONS = ("as_much_as_fits_a", "as_much_as_fits_b", "declaration_order", "declaration_order_b", "even_shares",
             "even_shares_a")


@st.composite
def shapes(draw: Any) -> dict[str, Any]:
    la, lb = draw(st.integers(0, 2)), draw(st.integers(0, 2))
    x = draw(st.booleans())
    b_into = draw(st.sampled_from(["C", "E"]))
    need = la + (lb if b_into == "C" else 0) + (1 if x else 0)
    function = draw(st.sampled_from(FUNCTIONS))
    decided_least = la if function == "as_much_as_fits_a" else lb
    least = draw(st.sampled_from([None, decided_least, decided_least + 1]))
    floor = decided_least if least is None else least
    c = list(range(70, 70 + draw(st.integers(0, 3))))
    return {
        "a": list(range(10, 10 + draw(st.integers(0, 6)))),
        "b": list(range(50, 50 + draw(st.integers(0, 6)))),
        "xs": list(range(30, 30 + draw(st.integers(0, 2)))),
        "c": c,
        "la": la, "lb": lb, "x": x, "b_into": b_into,
        "capacity": max(need, len(c), 1) + draw(st.integers(0, 6)),
        "a_minimum": draw(st.integers(0, 2)), "b_minimum": draw(st.integers(0, 1)),
        "filtered": draw(st.booleans()), "b_first": draw(st.booleans()),
        "function": function, "least": least,
        "most": draw(st.sampled_from([None, max(floor, 1), max(floor, 1) + 2])),
        "parameters": draw(st.booleans()),
    }


def binding_of(shape: dict[str, Any]):
    function = shape["function"]
    if function.startswith("as_much_as_fits"):
        least, most = shape["least"], shape["most"]
        if shape["parameters"]:
            least = None if least is None else Parameter("least")
            most = None if most is None else Parameter("most")
        return BindingFunctions.as_much_as_fits(function[-1], least=least, most=most)
    if function == "declaration_order":
        return BindingFunctions.declaration_order()
    if function == "declaration_order_b":
        return BindingFunctions.declaration_order("b")
    if function == "even_shares":
        return BindingFunctions.even_shares()
    return BindingFunctions.even_shares("a")


def build(shape: dict[str, Any], binding: Any):
    def function(a: list[int], b: list[int], x: Any = None) -> Results:
        results: dict[str, Any] = {"from_a": [PassOn(token) for token in a], "from_b": [PassOn(token) for token in b]}
        if x is not None:
            results["for_x"] = 100 + x
        return Results(**results)

    a = Arcs.take("a", "A", list_of="all", at_least=shape["la"], filter=Filters.function(even) if shape["filtered"] else None)
    b = Arcs.take("b", "B", list_of="all", at_least=shape["lb"])
    inputs = [b, a] if shape["b_first"] else [a, b]
    outputs = []
    if shape["x"]:
        inputs.append(Arcs.take("x", "X"))
        outputs.append(Arcs.output("for_x", "C"))
    outputs += [Arcs.output("from_a", "C", passes_on="a"), Arcs.output("from_b", shape["b_into"], passes_on="b")]
    params = {}
    if shape["parameters"]:
        params = {name: shape[name] for name in ("least", "most") if shape[name] is not None}
    return NetOperations.build([
        Place("A", int, shape["a"], minimum=shape["a_minimum"]), Place("B", int, shape["b"], minimum=shape["b_minimum"]),
        Place("X", int, shape["xs"]), Place("C", int, shape["c"], capacity=shape["capacity"]), Place("E", int),
        Transition("T", function, inline=True, binding_function=binding, inputs=inputs, outputs=outputs),
    ], params=params, exposed=True)


def reckoned(shape: dict[str, Any], marking: dict[str, list[int]]) -> Optional[dict[str, list[int]]]:
    """The tokens each arc of ``T`` takes at ``marking``, or ``None`` for none."""
    if shape["x"] and not marking["X"]:
        return None
    candidates = {"a": [token for token in marking["A"] if not shape["filtered"] or even(token)], "b": marking["B"]}
    leasts = {"a": shape["la"], "b": shape["lb"]}
    present = {"a": len(marking["A"]), "b": len(marking["B"])}
    minimum = {"a": shape["a_minimum"], "b": shape["b_minimum"]}
    into_c = {"a": True, "b": shape["b_into"] == "C"}
    room = shape["capacity"] - len(marking["C"]) - (1 if shape["x"] else 0)
    if room < 0:
        return None
    order = ["b", "a"] if shape["b_first"] else ["a", "b"]
    function = shape["function"]
    decided = {
        "as_much_as_fits_a": ["a"], "as_much_as_fits_b": ["b"], "declaration_order_b": ["b"], "even_shares_a": ["a"],
    }.get(function, order)
    most = INFINITE
    if function.startswith("as_much_as_fits"):
        arc = decided[0]
        leasts[arc] = leasts[arc] if shape["least"] is None else max(shape["least"], leasts[arc])
        most = INFINITE if shape["most"] is None else shape["most"]
    taking = dict(leasts)

    def bound(arc: str) -> int:
        found = max(present[arc] - minimum[arc], 0) if minimum[arc] else INFINITE
        if into_c[arc]:
            others = sum(taking[other] for other in ("a", "b") if other != arc and into_c[other])
            found = min(found, max(room - others, 0))
        return found

    if function.startswith("even_shares"):
        if any(len(candidates[arc]) < leasts[arc] or bound(arc) < leasts[arc] for arc in decided):
            return None
        moved = True
        while moved:
            moved = False
            for arc in decided:
                if taking[arc] < len(candidates[arc]) and taking[arc] + 1 <= bound(arc):
                    taking[arc] += 1
                    moved = True
    else:
        for arc in decided:
            taking[arc] = min(len(candidates[arc]), bound(arc), most)
            if taking[arc] < leasts[arc]:
                return None
    for arc in order:
        if arc not in decided:
            taking[arc] = min(len(candidates[arc]), bound(arc))
            if taking[arc] < leasts[arc]:
                return None
    binding = {arc: candidates[arc][:taking[arc]] for arc in ("a", "b")}
    if shape["x"]:
        binding["x"] = [marking["X"][0]]
    return binding


def held(shape: dict[str, Any], marking: dict[str, list[int]]) -> Optional[HeldBack]:
    """Where the function decides both arcs and there is no binding, what holds it
    back: the first limit its leasts do not fit, unless too few tokens do."""
    if shape["x"] and not marking["X"]:
        return None
    if shape["filtered"] and len([token for token in marking["A"] if even(token)]) < shape["la"]:
        return None
    if len(marking["A"]) < shape["la"] or len(marking["B"]) < shape["lb"]:
        return None
    for arc in (["b", "a"] if shape["b_first"] else ["a", "b"]):
        least, minimum = shape[f"l{arc}"], shape[f"{arc}_minimum"]
        if least and minimum and len(marking[arc.upper()]) - least < minimum:
            return HeldBack(limit="minimum", arc=arc, place=arc.upper())
    needs = shape["la"] + (shape["lb"] if shape["b_into"] == "C" else 0) + (1 if shape["x"] else 0)
    if needs > shape["capacity"] - len(marking["C"]):
        return HeldBack(limit="room", arc="for_x" if shape["x"] else "from_a", place="C")
    return None


@given(shape=shapes())
def test_a_standard_binding_function_meets_the_reckoning(shape: dict[str, Any]) -> None:
    net = build(shape, binding_of(shape))

    def marking() -> dict[str, list[int]]:
        return {place.name: list(place.tokens) for place in net.places}

    for _firing in range(5):
        before = marking()
        binding = reckoned(shape, before)
        told = TransitionStatuses.of_net(net)["T"]
        assert told.enabling.enabled == (binding is not None), (shape, before)
        assert not told.binding_failed and not told.enabling.waiting_for_free_token
        if binding is None:
            if shape["function"] in ("declaration_order", "even_shares"):
                assert told.held_back == held(shape, before), (shape, before)
            return
        assert told.held_back is None
        asyncio.run(NetOperations.fire(net, "T"))
        after = marking()
        for_x = [100 + binding["x"][0]] if shape["x"] else []
        into_c = binding["b"] if shape["b_into"] == "C" else []
        assert after["C"] == before["C"] + for_x + binding["a"] + into_c, (shape, before)
        assert after["E"] == before["E"] + (binding["b"] if shape["b_into"] == "E" else []), (shape, before)
        assert after["A"] == [token for token in before["A"] if token not in binding["a"]]
        assert after["B"] == [token for token in before["B"] if token not in binding["b"]]


@st.composite
def lone_shapes(draw: Any) -> dict[str, Any]:
    least = draw(st.integers(0, 2))
    copies = draw(st.booleans())
    fixed = draw(st.integers(0, 1))
    c = list(range(70, 70 + draw(st.integers(0, 3))))
    return {
        "a": list(range(10, 10 + draw(st.integers(0, 8)))),
        "c": c,
        "least": least, "copies": copies, "fixed": fixed,
        "capacity": max(least * (2 if copies else 1) + (0 if copies else fixed), len(c), 1) + draw(st.integers(0, 6)),
        "minimum": draw(st.integers(0, 2)),
        "filtered": draw(st.booleans()),
        "engine": draw(st.booleans()),
    }


def lone(shape: dict[str, Any], binding: Any):
    def function(a: list[int], x: Any = None) -> Results:
        results: dict[str, Any] = {"from_a": [PassOn(token) for token in a]}
        if shape["copies"]:
            results["copies"] = [200 + token for token in a]
        if shape["fixed"]:
            results["stamp"] = 300
        return Results(**results)

    inputs = [Arcs.take("a", "A", list_of="all", at_least=shape["least"],
                        filter=Filters.function(even) if shape["filtered"] else None)]
    if shape["engine"]:
        inputs.append(Arcs.take("x", "A"))
    outputs = [Arcs.output("from_a", "C", passes_on="a")]
    if shape["copies"]:
        outputs.append(Arcs.output("copies", "C", count=Arcs.as_many_as("a")))
    if shape["fixed"]:
        outputs.append(Arcs.output("stamp", "D" if shape["copies"] else "C"))
    return NetOperations.build([
        Place("A", int, shape["a"], minimum=shape["minimum"]), Place("C", int, shape["c"], capacity=shape["capacity"]),
        Place("D", int),
        Transition("T", function, inline=True, binding_function=binding, inputs=inputs, outputs=outputs),
    ], exposed=True)


@given(shape=lone_shapes())
def test_as_much_as_fits_on_a_lone_arc_of_all_with_no_token_in_use_takes_what_the_default_takes(
    shape: dict[str, Any],
) -> None:
    standard, default = lone(shape, BindingFunctions.as_much_as_fits("a")), lone(shape, None)

    def marking(net: Any) -> dict[str, list[int]]:
        return {place.name: list(place.tokens) for place in net.places}

    for _firing in range(5):
        told, expected = TransitionStatuses.of_net(standard)["T"], TransitionStatuses.of_net(default)["T"]
        assert told.enabling == expected.enabling, (shape, marking(default))
        if not expected.enabling.enabled:
            return
        asyncio.run(NetOperations.fire(standard, "T"))
        asyncio.run(NetOperations.fire(default, "T"))
        assert marking(standard) == marking(default), shape
