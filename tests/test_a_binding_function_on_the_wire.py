"""A binding function on the wire (``binding_function_rules`` 28; PROTOCOL.md §5.1,
§5.2, §7.2). A transition's topology carries ``binding_function`` in a filter's
shape: a designer's by its name alone, a standard one with its members as declared,
``arcs`` for ``declaration_order`` and ``even_shares``, ``arc`` and, where given,
``least`` and ``most`` for ``as_much_as_fits``, a bound that is a net parameter as
``{"parameter": name}``. Each input arc it decides carries
``chosen_by: "binding_function"``. A state and ``enabled`` carry
``binding_failed: true`` while it fails, and nothing otherwise; a ``step`` that meets
the failure is answered ``net_function_failed``, as for a guard.

To serve the wire, a standard binding function's members are public fields, and
``BindingFunctions.arcs_of`` reads which arcs a transition's binding function
decides."""

import re
from typing import Any, Optional

import pytest
from pydantic import ValidationError

from petritype import (
    Arcs, BindingFunction, BindingFunctions, Candidates, Net, NetOperations, Parameter, PassOn, Place, Results,
    Transition, petri_net,
)
from petritype.runner import protocol as wire
from petritype.runner.translate import Topologies
from tests.test_runner_owner import Harness, result


def merge(a: list[str], b: list[str]) -> Results:
    return Results(from_a=[PassOn(token) for token in a], from_b=[PassOn(token) for token in b])


def merging(binding: Optional[BindingFunction], params: Optional[dict[str, Any]] = None) -> Net:
    """``Merge`` passes on all of ``A`` and all of ``B``, at least 1 of each, into
    ``C``, whose capacity is 5 (worked example 1 of the rules)."""
    return NetOperations.build([
        Place("A", str, ["a1", "a2", "a3"]), Place("B", str, ["b1", "b2", "b3", "b4"]),
        Place("C", str, capacity=5),
        Transition(
            "Merge", merge, inline=True, binding_function=binding,
            inputs=[Arcs.take("a", "A", list_of="all", at_least=1), Arcs.take("b", "B", list_of="all", at_least=1)],
            outputs=[Arcs.output("from_a", "C", passes_on="a"), Arcs.output("from_b", "C", passes_on="b")],
        ),
    ], params=params)


def heaviest_two(parcels: Candidates[int], spare: Candidates[int], pallet: int) -> Optional[dict[str, list[int]]]:
    return {"parcels": sorted(parcels, key=lambda weight: -weight)[:2], "spare": list(spare)}


def loading(mood: str = "fine") -> Net:
    """``Load`` takes two parcels from ``Shelf``, which its binding function picks,
    every spare from ``Spares``, which it decides too, and a pallet, which the engine
    picks; ``Wait``, beside it, has none."""

    def load(parcels: list[int], spare: list[int], pallet: int) -> int:
        return sum(parcels)

    def picky(parcels: Candidates[int], spare: Candidates[int], pallet: int, mood: str) -> Optional[dict]:
        if mood == "bad":
            raise ValueError("a bad mood")
        return heaviest_two(parcels, spare, pallet)

    return NetOperations.build([
        Place("Shelf", int, [3, 9, 4, 8]), Place("Spares", int, [1]), Place("Pallets", int, [20]),
        Place("Loaded", int), Place("Idle", int, [0]), Place("Done", int),
        Transition(
            "Load", load, inline=True, binding_function=BindingFunctions.function(picky, name="heaviest_two"),
            inputs=[Arcs.take("parcels", "Shelf", list_of=2), Arcs.take("spare", "Spares", list_of="all"),
                    Arcs.take("pallet", "Pallets")],
            outputs=[Arcs.output("loaded", "Loaded")],
        ),
        Transition("Wait", lambda x: x, inline=True, inputs=[Arcs.take("x", "Idle")],
                   outputs=[Arcs.output("y", "Done")]),
    ], params={"mood": mood})


def topology_of(net: Net, transition: str) -> tuple[Optional[dict], dict[str, Any]]:
    """The ``binding_function`` the topology lists for ``transition``, and the
    ``chosen_by`` of each of its arcs, by direction and name, as the wire writes
    them."""
    dumped = Topologies.of(net).model_dump(exclude_none=True)
    [listed] = [each for each in dumped["transitions"] if each["name"] == transition]
    marks = {
        (arc["direction"], arc["name"]): arc.get("chosen_by") for arc in dumped["arcs"] if arc["transition"] == transition
    }
    return listed.get("binding_function"), marks


KINDS = [
    pytest.param(
        BindingFunctions.as_much_as_fits("a"), None,
        {"function": "as_much_as_fits", "arc": "a"}, {"a"}, id="as much as fits",
    ),
    pytest.param(
        BindingFunctions.as_much_as_fits("a", least=1, most=2), None,
        {"function": "as_much_as_fits", "arc": "a", "least": 1, "most": 2}, {"a"}, id="as much as fits, bounded",
    ),
    pytest.param(
        BindingFunctions.as_much_as_fits("b", least=Parameter("low"), most=Parameter("high")), {"low": 1, "high": 3},
        {"function": "as_much_as_fits", "arc": "b", "least": {"parameter": "low"}, "most": {"parameter": "high"}},
        {"b"}, id="as much as fits, bounded by parameters",
    ),
    pytest.param(
        BindingFunctions.declaration_order(), None,
        {"function": "declaration_order", "arcs": []}, {"a", "b"}, id="declaration order of every arc of all",
    ),
    pytest.param(
        BindingFunctions.declaration_order("b", "a"), None,
        {"function": "declaration_order", "arcs": ["b", "a"]}, {"a", "b"}, id="declaration order, as named",
    ),
    pytest.param(
        BindingFunctions.even_shares("a", "b"), None,
        {"function": "even_shares", "arcs": ["a", "b"]}, {"a", "b"}, id="even shares",
    ),
]


class TestTheTopology:
    @pytest.mark.parametrize("binding, params, listed, decided", KINDS)
    def test_a_standard_one_is_listed_with_its_members_and_marks_each_arc_it_decides(
        self, binding, params, listed, decided,
    ):
        function, marks = topology_of(merging(binding, params), "Merge")
        assert function == listed
        assert marks == {
            ("in", "a"): "binding_function" if "a" in decided else None,
            ("in", "b"): "binding_function" if "b" in decided else None,
            ("out", "from_a"): None, ("out", "from_b"): None,
        }

    def test_a_designer_s_is_listed_by_its_name_alone_and_marks_each_arc_it_decides_of_a_number_or_of_all(self):
        function, marks = topology_of(loading(), "Load")
        assert function == {"function": "heaviest_two"}
        assert marks == {
            ("in", "parcels"): "binding_function", ("in", "spare"): "binding_function", ("in", "pallet"): None,
            ("out", "loaded"): None,
        }

    def test_without_one_nothing_is_listed_or_marked(self):
        function, marks = topology_of(loading(), "Wait")
        assert function is None and set(marks.values()) == {None}
        dumped = Topologies.of(merging(BindingFunctions.even_shares())).model_dump(exclude_none=True)
        assert all("binding_function" not in each for each in dumped["transitions"][1:])


@pytest.mark.asyncio
class TestTheRunner:
    @pytest.mark.parametrize("binding, params, listed, decided", KINDS)
    async def test_a_net_with_a_standard_one_loads_and_its_state_lists_it(self, binding, params, listed, decided):
        @petri_net(name="merging")
        def factory() -> Net:
            return merging(binding, params)

        h = Harness(factory)
        await h.loaded("merging")
        topology = result(await h.send("get_state"))["topology"]
        [merge_listed] = topology["transitions"]
        assert merge_listed["binding_function"] == listed
        assert {arc["name"] for arc in topology["arcs"] if arc.get("chosen_by") == "binding_function"} == decided
        assert all(arc.get("chosen_by") in (None, "binding_function") for arc in topology["arcs"])

    async def test_a_net_with_a_designer_s_loads_its_state_lists_it_and_it_fires(self):
        @petri_net(name="loading")
        def factory() -> Net:
            return loading()

        h = Harness(factory)
        await h.loaded("loading")
        state = result(await h.send("get_state"))
        [load, wait] = state["topology"]["transitions"]
        assert load["binding_function"] == {"function": "heaviest_two"} and "binding_function" not in wait
        assert [arc["name"] for arc in state["topology"]["arcs"] if "chosen_by" in arc] == ["parcels", "spare"]
        assert "binding_failed" not in state["transitions"]["Load"]
        lines = await h.send("fire", {"transition": "Load", "wait": True})
        [launched] = [line for line in lines if line.get("method") == "launched"]
        assert [token["arc"] for token in launched["params"]["tokens"]] == ["parcels", "parcels", "spare", "pallet"]
        [landed] = [line for line in lines if line.get("method") == "landed"]
        assert [token["label"] for token in landed["params"]["produced"]] == ["17"], "9 and 8, the heaviest two"

    async def test_a_failing_one_shows_binding_failed_in_a_state_and_in_enabled_and_a_step_meets_it(self):
        @petri_net(name="moody")
        def factory(mood: str = "fine") -> Net:
            return loading(mood)

        h = Harness(factory)
        await h.loaded("moody")
        assert "binding_failed" not in result(await h.send("get_state"))["transitions"]["Load"]
        lines = await h.send("set_param", {"param": "mood", "value": "bad"})
        [enabled] = [line for line in lines if line.get("method") == "enabled"]
        assert enabled["params"]["transitions"]["Load"] == {
            "enabling_degree": 0, "waiting_for_free_token": False, "firable": False, "waiting_for_thread": False,
            "binding_failed": True,
        }
        load = result(await h.send("get_state"))["transitions"]["Load"]
        assert (load["enabled"], load["firable"], load["binding_failed"]) == (False, False, True)
        assert "enabling_failed" not in load and "priority_failed" not in load and "priority" not in load
        fired = await h.send("fire", {"transition": "Load"})
        assert fired[-1]["error"]["code"] == "net_function_failed" and "a bad mood" in fired[-1]["error"]["message"]
        lines = await h.send("set_param", {"param": "mood", "value": "fine"})
        [enabled] = [line for line in lines if line.get("method") == "enabled"]
        assert "binding_failed" not in enabled["params"]["transitions"]["Load"]
        assert enabled["params"]["transitions"]["Load"]["firable"] is True

    async def test_a_step_that_meets_the_failure_is_answered_net_function_failed_as_for_a_guard(self):
        @petri_net(name="moody")
        def factory(mood: str = "bad") -> Net:
            return loading(mood)

        h = Harness(factory)
        await h.loaded("moody")
        stepped = await h.send("step")
        assert stepped[-1]["error"]["code"] == "net_function_failed", stepped
        assert "ValueError: a bad mood" in stepped[-1]["error"]["message"]
        assert result(await h.send("get_state"))["transitions"]["Load"]["binding_failed"] is True


class TestAReader:
    def transition(self, binding: Any) -> dict[str, Any]:
        [listed] = Topologies.of(merging(BindingFunctions.even_shares())).transitions
        return {**listed.model_dump(exclude_none=True), "binding_function": binding}

    @pytest.mark.parametrize("binding", [
        {"function": "heaviest_two"},
        {"function": "as_much_as_fits", "arc": "a"},
        {"function": "as_much_as_fits", "arc": "a", "least": 0, "most": {"parameter": "high"}},
        {"function": "declaration_order", "arcs": []},
        {"function": "even_shares", "arcs": ["a", "b"]},
    ])
    def test_reads_each_shape(self, binding):
        assert wire.TopologyTransition.model_validate(self.transition(binding)).binding_function == binding

    @pytest.mark.parametrize("binding, said", [
        ({}, "a binding function is an object with its name as 'function', not {}"),
        ({"function": ""}, "a binding function is an object with its name as 'function'"),
        ({"function": "heaviest_two", "arcs": ["a"]}, "binding function 'heaviest_two' is a designer's, its name alone, "
         "with no arcs"),
        ({"function": "as_much_as_fits"}, "the binding function 'as_much_as_fits' takes arc and perhaps least, most, "
         "not []"),
        ({"function": "as_much_as_fits", "arcs": ["a"]}, "the binding function 'as_much_as_fits' takes arc and perhaps "
         "least, most, not ['arcs']"),
        ({"function": "even_shares"}, "the binding function 'even_shares' takes arcs, not []"),
        ({"function": "declaration_order", "arcs": ["a"], "most": 1}, "the binding function 'declaration_order' takes "
         "arcs, not ['arcs', 'most']"),
        ({"function": "as_much_as_fits", "arc": 3}, "the arc of the binding function 'as_much_as_fits' is 3, which "
         "does not fit it"),
        ({"function": "as_much_as_fits", "arc": "a", "least": -1}, "the least of the binding function "
         "'as_much_as_fits' is -1, which does not fit it"),
        ({"function": "as_much_as_fits", "arc": "a", "most": 0}, "the most of the binding function 'as_much_as_fits' "
         "is 0, which does not fit it"),
        ({"function": "as_much_as_fits", "arc": "a", "most": True}, "the most of the binding function "
         "'as_much_as_fits' is true, which does not fit it"),
        ({"function": "even_shares", "arcs": "ab"}, "the arcs of the binding function 'even_shares' is \"ab\", which "
         "does not fit it"),
        ({"function": "even_shares", "arcs": ["a", 1]}, "the arcs of the binding function 'even_shares' is [\"a\", 1], "
         "which does not fit it"),
    ])
    def test_refuses_one_with_no_name_or_whose_members_do_not_fit_it(self, binding, said):
        with pytest.raises(ValueError, match=re.escape(said)):
            wire.TopologyTransition.model_validate(self.transition(binding))

    def arc(self, **given: Any) -> dict[str, Any]:
        return {"name": "a", "place": "A", "transition": "Merge", "direction": "in", "does": "take", **given}

    def test_reads_chosen_by_on_an_arc_that_takes(self):
        assert wire.Arc.model_validate(self.arc(chosen_by="binding_function")).chosen_by == "binding_function"
        assert wire.Arc.model_validate(self.arc(list_of="all", at_least=0, chosen_by="binding_function")).chosen_by

    @pytest.mark.parametrize("given, said", [
        ({"does": "read"}, "input arc 'a' reads and has chosen_by; a binding function decides only arcs that take"),
        ({"does": "inhibit", "count": 1}, "input arc 'a' inhibits and has chosen_by; a binding function decides only "
         "arcs that take"),
        ({"direction": "out", "does": None, "count": 1}, "output arc 'a' has chosen_by; a binding function decides "
         "only arcs that take"),
    ])
    def test_refuses_chosen_by_on_any_other_arc(self, given, said):
        raw = {key: value for key, value in self.arc(chosen_by="binding_function", **given).items() if value is not None}
        with pytest.raises(ValidationError, match=re.escape(said)):
            wire.Arc.model_validate(raw)

    def test_refuses_any_other_chooser(self):
        with pytest.raises(ValidationError):
            wire.Arc.model_validate(self.arc(chosen_by="guard"))


class TestTheMembersAndTheArcsItDecides:
    def test_a_standard_one_s_members_are_its_fields_and_read_only(self):
        fits = BindingFunctions.as_much_as_fits("a", least=1, most=Parameter("most"))
        assert (fits.arc, fits.least, fits.most, fits.arcs) == ("a", 1, Parameter("most"), ())
        ordered = BindingFunctions.declaration_order("b", "a")
        assert (ordered.arcs, ordered.arc, ordered.least, ordered.most) == (("b", "a"), None, None, None)
        assert BindingFunctions.even_shares().arcs == ()
        with pytest.raises(ValidationError):
            fits.most = 3  # type: ignore[misc]

    def test_a_designer_s_has_none(self):
        made = BindingFunctions.function(heaviest_two)
        assert (made.arcs, made.arc, made.least, made.most) == ((), None, None, None)

    @pytest.mark.parametrize("members", [{"arcs": ("a",)}, {"arc": "a"}, {"least": 1}, {"most": 2}])
    def test_a_designer_s_is_refused_members(self, members):
        with pytest.raises(ValueError, match=re.escape(
            "the binding function 'heaviest_two' is a designer's, which names no arcs, arc, least or most: they are a "
            "standard binding function's, made by BindingFunctions.as_much_as_fits, .declaration_order or "
            ".even_shares"
        )):
            BindingFunction(function="heaviest_two", call=heaviest_two, **members)

    @pytest.mark.parametrize("binding, decided", [
        (BindingFunctions.as_much_as_fits("b"), ("b",)),
        (BindingFunctions.declaration_order(), ("a", "b")),
        (BindingFunctions.declaration_order("b", "a"), ("a", "b")),
        (BindingFunctions.even_shares("a"), ("a",)),
    ])
    def test_the_arcs_a_standard_one_decides_in_declaration_order(self, binding, decided):
        assert BindingFunctions.arcs_of(merging(binding).transitions[0]) == decided

    def test_the_arcs_a_designer_s_decides_are_those_it_asks_for_as_candidates(self):
        net = loading()
        assert BindingFunctions.arcs_of(net.transition_named("Load")) == ("parcels", "spare")
        assert BindingFunctions.arcs_of(net.transition_named("Wait")) == ()
