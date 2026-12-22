"""A transition is frozen once built, as in the Rust library.

Setting or deleting any attribute of a built transition raises ``AttributeError``,
saying what to do instead: build a new transition with the change, and a new net
with it. Unfrozen, an assignment skipped the transition's own checks and the
checks its net made when it was built, and let a constant change mid-run.

Its constants are read-only to the program, and a transition function is handed
its own copy of each at each firing, of the type declared, as it is handed copies
of its tokens. ``model_copy(update=...)`` builds a new transition through every
check.
"""

import asyncio
import copy
import datetime
import pickle
from collections.abc import Mapping

import pytest
from pydantic import ValidationError

from petritype import (
    Arcs, BindingFunctions, ExternalState, Guards, NetOperations, Place, Placement, Priorities, ReadOnlyConstants,
    Timings, Transition,
)
from firing_helpers import fire_and_land


def bill(order: int, rate: int) -> int:
    return order * rate


def pay(order: int) -> int:
    return order


def to_invoices(result: int) -> Placement:
    return Placement([("invoice", result)])


def small(order: int) -> bool:
    return order < 10


def urgency(order: int) -> float:
    return float(order)


def any_order(order: int) -> dict[str, list[int]]:
    return {}


def built() -> Transition:
    """A transition that gives every field a value of its own, but ``per_thread``,
    which an inline transition function, using no thread, leaves at 1."""
    return Transition(
        "Bill", bill, {"rate": 2}, Guards.function(small), Priorities.function(urgency), "Till",
        placement_function=to_invoices,
        inputs=[Arcs.take("order", "Orders")], outputs=[Arcs.output("invoice", "Invoices")],
        inline=True, real_time_limit=5.0, auto_concurrency=2,
    )


def net_of(transition: Transition):
    return NetOperations.build([Place("Orders", int, [3, 4]), transition, Place("Invoices", int)])


# A value each field could take, each one a transition built afresh accepts.
VALID = {
    "name": "Charge",
    "function": pay,
    "binding_function": BindingFunctions.function(any_order),
    "placement_function": None,
    "kwargs": {"rate": 3},
    "guard": None,
    "priority": 1.0,
    "group": "Counter",
    "inputs": (Arcs.take("order", "Orders"),),
    "outputs": (Arcs.output("invoice", "Invoices"),),
    "inline": False,
    "real_time_limit": 1.0,
    "auto_concurrency": 3,
    "per_thread": 4,
    "reads_external_state": ExternalState(what="the clock"),
    "waits_for_launch": True,
    "timing": Timings.every(datetime.timedelta(seconds=10)),
    "net_time_deadline": Timings.after(datetime.timedelta(minutes=5)),
    "tries": 3,
    "wait_between_tries": Timings.doubling(datetime.timedelta(seconds=2)),
    "switched_off_when_failed": True,
    "batch": True,
    "batch_at_least": 2,
    "batch_at_most": 4,
}


def refusal(field: str, act: str) -> str:
    return (
        f"transition 'Bill' cannot be changed once built, so '{field}' cannot be {act}: build a new transition "
        f"with the change, and a new net with it"
    )


def test_every_field_has_a_value_in_the_table():
    assert set(VALID) == set(Transition.model_fields), "a new field is tested here too"


@pytest.mark.parametrize("field", list(VALID))
def test_an_assignment_to_each_field_is_refused_saying_what_to_do_instead(field):
    transition = built()
    before = getattr(transition, field)
    with pytest.raises(AttributeError) as refused:
        setattr(transition, field, VALID[field])
    assert str(refused.value) == refusal(field, "set on it")
    assert getattr(transition, field) is before


@pytest.mark.parametrize("field", list(VALID))
def test_a_deletion_of_each_field_is_refused(field):
    transition = built()
    with pytest.raises(AttributeError) as refused:
        delattr(transition, field)
    assert str(refused.value) == refusal(field, "deleted from it")
    assert field in transition.__dict__


def test_an_attribute_that_is_no_field_is_refused_too():
    transition = built()
    with pytest.raises(AttributeError) as refused:
        transition.note = "later"  # type: ignore[attr-defined]
    assert str(refused.value) == refusal("note", "set on it")
    assert "note" not in transition.__dict__


class TestWhatTheFreezeKeeps:
    """The changes an assignment made unchecked, each refused on a transition in a
    built net, which runs as it was built."""

    def test_an_auto_concurrency_the_constructor_refuses(self):
        transition = built()
        with pytest.raises(AttributeError):
            transition.auto_concurrency = 0
        assert transition.auto_concurrency == 2

    def test_a_per_thread_on_an_inline_transition_function_which_the_constructor_refuses(self):
        transition = built()
        with pytest.raises(AttributeError):
            transition.per_thread = 4
        assert transition.per_thread == 1

    def test_an_arc_on_a_place_the_net_does_not_have(self):
        transition = built()
        net = net_of(transition)
        with pytest.raises(AttributeError):
            transition.inputs = (Arcs.take("order", "Nowhere"),)
        assert net.transition_named("Bill").inputs == (Arcs.take("order", "Orders"),)

    def test_a_constant_changed_mid_run(self):
        transition = built()
        net = net_of(transition)
        asyncio.run(fire_and_land(net, times=1))
        with pytest.raises(AttributeError):
            transition.kwargs = {"rate": 100}
        constants = transition.kwargs
        assert constants is not None
        with pytest.raises(TypeError):
            constants["rate"] = 100
        asyncio.run(fire_and_land(net))
        assert net.place("Invoices").tokens == [6, 8]


def constants_of(transition: Transition) -> ReadOnlyConstants:
    constants = transition.kwargs
    assert constants is not None
    return constants


def edit_in_place(constants) -> None:
    """``|=``, which Python cannot spell on an attribute without assigning it."""
    constants |= {"rate": 100}


def constants_words(act: str) -> str:
    return (
        f"the constants of transition 'Bill' are read-only once it is built, so {act}: build a new transition "
        f"with the change, and a new net with it"
    )


class TestItsConstantsAreReadOnly:

    @pytest.mark.parametrize("change, act", [
        (lambda constants: constants.__setitem__("rate", 100), "'rate' cannot be set"),
        (lambda constants: constants.__setitem__("bonus", 1), "'bonus' cannot be set"),
        (lambda constants: constants.__delitem__("rate"), "'rate' cannot be deleted"),
        (lambda constants: constants.update(rate=100), "they cannot be updated"),
        (lambda constants: constants.update({"bonus": 1}), "they cannot be updated"),
        (lambda constants: constants.clear(), "they cannot be cleared"),
        (lambda constants: constants.pop("rate"), "'rate' cannot be popped"),
        (lambda constants: constants.pop("bonus", None), "'bonus' cannot be popped"),
        (lambda constants: constants.popitem(), "none of them can be popped"),
        (lambda constants: constants.setdefault("bonus", 1), "'bonus' cannot be set by default"),
        (edit_in_place, "nothing can be merged into them"),
    ], ids=[
        "an assignment", "a new key", "a deletion", "an update", "an update from a dict", "a clear", "a pop",
        "a pop with a default", "a popitem", "a setdefault", "a merge in place",
    ])
    def test_each_change_is_refused_saying_what_to_do_instead(self, change, act):
        transition = built()
        with pytest.raises(TypeError) as refused:
            change(constants_of(transition))
        assert str(refused.value) == constants_words(act)
        assert transition.kwargs == {"rate": 2}

    def test_they_read_as_a_mapping_equal_to_what_was_given(self):
        constants = constants_of(built())
        assert isinstance(constants, Mapping) and not isinstance(constants, dict)
        assert constants == {"rate": 2} and dict(constants) == {"rate": 2} and list(constants.items()) == [("rate", 2)]
        assert constants["rate"] == 2 and constants.get("bonus") is None and "rate" in constants and len(constants) == 1

    def test_what_was_given_is_copied_when_it_is_built(self):
        given = {"limits": [1, 2], "table": {"a": [3]}}
        transition = Transition("Bill", bill, kwargs=given)
        given["limits"].append(9)
        given["table"]["a"].append(9)
        given["bonus"] = 1
        assert transition.kwargs == {"limits": [1, 2], "table": {"a": [3]}}

    def test_a_list_or_a_dict_read_from_them_is_a_copy_of_its_own(self):
        transition = Transition("Bill", bill, kwargs={"limits": [1, 2], "table": {"a": [3]}})
        constants = constants_of(transition)
        constants["limits"].append(9)
        constants["table"]["a"].append(9)
        constants["table"]["b"] = 1
        for value in constants.values():
            value.clear()
        assert transition.kwargs == {"limits": [1, 2], "table": {"a": [3]}}
        assert constants["limits"] is not constants["limits"]

    def test_a_transition_built_with_the_constants_of_another_has_its_own(self):
        other = Transition("Charge", pay, kwargs=constants_of(built()))
        assert other.kwargs == {"rate": 2}
        with pytest.raises(TypeError, match="the constants of transition 'Charge' are read-only"):
            constants_of(other)["rate"] = 3

    def test_constants_that_are_no_mapping_are_refused(self):
        with pytest.raises(ValidationError, match="the constants of transition 'Bill' are \\[1\\], of type list"):
            Transition("Bill", bill, kwargs=[1])  # type: ignore[arg-type]


def collecting(seen: list):
    """A transition function that keeps what it was handed and changes it, at every depth."""
    def function(order: int, limits: list, table: dict, rate: int) -> int:
        seen.append((limits, table))
        limits.append(order)
        table["seen"] = order
        table["inner"]["low"].append(order)
        return order * rate
    return function


class TestATransitionFunctionIsHandedItsOwnCopy:

    def run_twice(self, given: dict) -> tuple[list, Transition]:
        seen: list = []
        transition = Transition(
            "Bill", collecting(seen), kwargs=given,
            inputs=[Arcs.take("order", "Orders")], outputs=[Arcs.output("invoice", "Invoices")],
        )
        net = net_of(transition)
        asyncio.run(fire_and_land(net, times=None))
        assert net.place("Invoices").tokens == [6, 8]
        return seen, transition

    GIVEN = {"limits": [1], "table": {"inner": {"low": [0]}}, "rate": 2}

    def test_what_a_firing_does_to_its_copy_no_later_firing_sees(self):
        seen, transition = self.run_twice(copy.deepcopy(self.GIVEN))
        assert seen == [([1, 3], {"inner": {"low": [0, 3]}, "seen": 3}), ([1, 4], {"inner": {"low": [0, 4]}, "seen": 4})]
        assert seen[0][0] is not seen[1][0] and seen[0][1]["inner"] is not seen[1][1]["inner"]
        assert transition.kwargs == self.GIVEN

    def test_each_copy_is_of_the_type_declared(self):
        seen, _transition = self.run_twice(copy.deepcopy(self.GIVEN))
        for limits, table in seen:
            assert type(limits) is list and type(table) is dict and type(table["inner"]) is dict
            assert type(table["inner"]["low"]) is list

    def test_a_change_the_program_makes_to_what_it_read_reaches_no_firing(self):
        seen: list = []
        transition = Transition(
            "Bill", collecting(seen), kwargs=copy.deepcopy(self.GIVEN),
            inputs=[Arcs.take("order", "Orders")], outputs=[Arcs.output("invoice", "Invoices")],
        )
        constants_of(transition)["limits"].append(100)
        constants_of(transition)["table"]["inner"]["low"].append(100)
        asyncio.run(fire_and_land(net_of(transition), times=1))
        assert seen[0] == ([1, 3], {"inner": {"low": [0, 3]}, "seen": 3})


class TestACopyWithAChangeIsChecked:
    """``model_copy(update=...)`` builds a new transition through every check."""

    @pytest.mark.parametrize("update, said", [
        ({"auto_concurrency": 0}, "the auto_concurrency of transition 'Bill' is 0"),
        ({"per_thread": 4}, "declares per_thread=4, but its transition function runs inline"),
        ({"real_time_limit": -1.0}, "real_time_limit"),
        ({"kwargs": {"rate": (1, 2)}}, "the constant 'rate' of transition 'Bill' is (1, 2), of type tuple"),
        ({"kwargs": {"firing": 1}}, "names an input arc or a constant 'firing'"),
        ({"name": ""}, "a transition is named by the empty string"),
        ({"note": "later"}, "Extra inputs are not permitted"),
    ], ids=["auto_concurrency", "per_thread", "real_time_limit", "a constant", "a reserved name", "a name",
            "no field"])
    def test_a_change_the_constructor_refuses_is_refused(self, update, said):
        transition = built()
        with pytest.raises(ValidationError) as refused:
            transition.model_copy(update=update)
        assert said in str(refused.value)

    def test_a_valid_change_is_a_new_transition_and_the_old_is_as_it_was(self):
        transition = built()
        changed = transition.model_copy(update={"kwargs": {"rate": 3}, "auto_concurrency": 3})
        assert changed is not transition and (changed.kwargs, changed.auto_concurrency) == ({"rate": 3}, 3)
        assert (changed.name, changed.inline, changed.real_time_limit, changed.group) == ("Bill", True, 5.0, "Till")
        assert (transition.kwargs, transition.auto_concurrency) == ({"rate": 2}, 2)
        with pytest.raises(TypeError, match="read-only"):
            constants_of(changed)["rate"] = 4

    @pytest.mark.skipif(not hasattr(copy, "replace"), reason="copy.replace is new in Python 3.13")
    def test_copy_replace_is_checked_too(self):
        with pytest.raises(ValidationError, match="the auto_concurrency of transition 'Bill' is 0"):
            copy.replace(built(), auto_concurrency=0)  # type: ignore[attr-defined]
        assert copy.replace(built(), auto_concurrency=3).auto_concurrency == 3  # type: ignore[attr-defined]

    def test_a_field_left_out_stays_left_out(self):
        transition = Transition("Bill", bill, kwargs={"rate": 2})
        changed = transition.model_copy(update={"group": "Till"})
        assert changed.real_time_limit is None and changed.group == "Till"

    def test_a_copy_without_a_change_is_equal_and_frozen(self):
        transition = built()
        for again in (transition.model_copy(), transition.model_copy(deep=True), transition.model_copy(update={})):
            assert again == transition and again is not transition
            with pytest.raises(AttributeError):
                again.group = "Elsewhere"


class TestAChangeIsANewTransition:

    def test_a_new_transition_with_the_change_is_checked_as_any_is(self):
        with pytest.raises(ValueError, match="auto_concurrency of transition 'Bill' is 0"):
            Transition("Bill", bill, kwargs={"rate": 2}, inputs=[Arcs.take("order", "Orders")], auto_concurrency=0)
        changed = Transition(
            "Bill", bill, kwargs={"rate": 3}, inputs=[Arcs.take("order", "Orders")],
            outputs=[Arcs.output("invoice", "Invoices")], auto_concurrency=3,
        )
        assert (changed.kwargs, changed.auto_concurrency) == ({"rate": 3}, 3)

    def test_a_new_net_with_it_is_checked_as_any_is(self):
        moved = Transition(
            "Bill", bill, kwargs={"rate": 2}, inputs=[Arcs.take("order", "Nowhere")],
            outputs=[Arcs.output("invoice", "Invoices")],
        )
        with pytest.raises(ValueError, match="Input arc references unknown place: Nowhere"):
            net_of(moved)

    def test_the_old_transition_and_its_net_are_as_they_were(self):
        transition = built()
        net = net_of(transition)
        net_of(Transition(
            "Bill", bill, kwargs={"rate": 3}, inputs=[Arcs.take("order", "Orders")],
            outputs=[Arcs.output("invoice", "Invoices")],
        ))
        assert net.transition_named("Bill") is transition and transition.kwargs == {"rate": 2}


class TestCopies:

    def test_a_copy_a_deep_copy_and_a_pickle_are_equal_and_frozen(self):
        transition = built()
        for again in (copy.copy(transition), copy.deepcopy(transition), pickle.loads(pickle.dumps(transition))):
            assert again == transition and again is not transition
            with pytest.raises(AttributeError):
                again.group = "Elsewhere"

    def test_a_copied_net_has_frozen_transitions(self):
        net = net_of(built())
        for again in (copy.deepcopy(net), pickle.loads(pickle.dumps(net))):
            with pytest.raises(AttributeError):
                again.transitions[0].auto_concurrency = 1

    def test_it_is_not_hashable_as_before_since_its_constants_are_a_mapping(self):
        with pytest.raises(TypeError):
            hash(built())
