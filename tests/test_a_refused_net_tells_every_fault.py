"""A net refused as it is built tells every fault it has at once (``petritype.core.faults``):
the first as it is told alone, and the error's kind, each other after ``; also, ``. They come
in the order declared: the net's settings and parameters, its places, then its transitions,
each with its settings, its input arcs and its output arcs. A fault of two parts is told at the
later. A fault that follows from another is left out, a refused net has changed nothing, and no
function of the designer is asked twice.

Python makes the parts of a net first, so a part refused as it is made is refused before there is a
net: it tells every fault of its own."""

import datetime
import re
from typing import Any, Callable, Optional

import pytest
from pydantic import ValidationError

from petritype import (
    Arcs, Clock, Filters, Guards, Key, Net, NestedNets, NetOperations, Parameter, ParamNotSerializableError,
    Place, Port, Priorities, QuantitativePlace, Results, Selectors, SubnetPlace, Timings, Transition,
)
from petritype.core.serialisation import NetJson, Templates
from petritype.runner import protocol as wire

ALSO = "; also, "


def refused(build: Callable[[], Any]) -> tuple[type, str]:
    """The kind of error ``build`` raises, that of the first fault, and its whole message."""
    with pytest.raises((TypeError, ValueError)) as raised:
        build()
    error = raised.value
    if not isinstance(error, ValidationError):
        return type(error), str(error)
    [detail] = error.errors()  # one error, however many faults
    assert detail["type"] == "value_error"
    return ValidationError, str(detail["ctx"]["error"])


def told(build: Callable[[], Any]) -> list[str]:
    return refused(build)[1].split(ALSO)


def label(n: int) -> str:
    return str(n)


def weight(n: int) -> float:
    return n / 2


def one(x: Any) -> None: ...
def lists(xs: list[Any]) -> None: ...
def moves(xs: list[Any]) -> Any: ...
def nothing() -> None: ...
def makes() -> Any: ...


TAKES_ALL_BATCH = (
    "transition 'Work' fires in batches, but input arc 'xs' takes all; a batch firing takes a number of tokens each "
    "time, so an arc of it that takes declares a number: list_of=n"
)
NO_LIST_BATCH = (
    "transition 'Work' fires in batches, but input arc 'y' takes one token and declares no list; along an arc that "
    "takes, a batch firing hands its transition function a list of its times times the arc's weight, so the arc "
    "declares a list: list_of=1 for one token each time"
)
NEVER_PRESENT = (
    "input arc 'xs' from place 'In' to transition 'Work' takes 2 tokens, but its place has a capacity of 3 and keeps "
    "2: a firing needs 4 present, to leave 2 behind, more than the place may hold, so transition 'Work' could never be "
    "enabled. Take fewer, or declare a larger capacity or a smaller minimum"
)
NEVER_ROOM = (
    "output arc 'y' of transition 'Work' to 'Out' carries 2 tokens, but its place has a capacity of 1, and a firing "
    "reserves room for the most its arc may carry as it takes its tokens, so transition 'Work' could never be enabled. "
    "Declare no more than 1 along the arc, or a larger capacity"
)


def takes_all_and_one(xs: list[Any], y: int) -> None: ...


CASES: dict[str, tuple[Callable[[], Any], list[str]]] = {
    "two filters of one arc": (
        lambda: NetOperations.build([
            Place("N", int, keys={"weight": Key(weight, kind=float)}),
            Transition("Work", one, inputs=[Arcs.take("x", "N", filter=Filters.all_of(
                Filters.equal("colour", "red"), Filters.equal("weight", 1.5),
            ))]),
        ]), [
            "input arc 'x' of transition 'Work': filter 'equal' names key 'colour', which 'N' does not declare",
            "input arc 'x' of transition 'Work': filter 'equal' asks whether key 'weight' of 'N' is equal, but it is a "
            "number with a fraction, which is compared by order only",
        ],
    ),
    "a minimum above its capacity, and more tokens than it": (
        lambda: Place("In", str, ["a", "b", "c"], capacity=2, minimum=3), [
            "place 'In' has minimum 3 above its capacity 2; it could never keep that many",
            "place 'In' is built with 3 tokens, over its capacity 2; give it no more than 2",
        ],
    ),
    "a take and a put that never fit": (
        lambda: NetOperations.build([
            Place("In", str, capacity=3, minimum=2), Place("Out", str, capacity=1),
            Transition("Work", moves, inputs=[Arcs.take("xs", "In", list_of=2)], outputs=[Arcs.output("y", "Out", count=2)]),
        ]), [NEVER_PRESENT, NEVER_ROOM],
    ),
    "two arcs that no batch may have": (
        lambda: Transition("Work", takes_all_and_one, inputs=[
            Arcs.take("xs", "In", list_of="all"), Arcs.take("y", "N"),
        ], batch=True), [TAKES_ALL_BATCH, NO_LIST_BATCH],
    ),
    "three settings": (
        lambda: Transition("Work", nothing, tries=0, real_time_limit=0, auto_concurrency=0), [
            "the real_time_limit of transition 'Work' is 0; it is above zero and finite, since every firing ends in a "
            "known time",
            "the auto_concurrency of transition 'Work' is 0; it is a whole number, at least 1: the most of its firings "
            "that may be reserved, in flight or between tries at once",
            "the tries of transition 'Work' is 0; it is a whole number, 1 or more: how many times a firing's function may "
            "be started",
        ],
    ),
}


@pytest.mark.parametrize("name", CASES)
def test_the_whole_message(name):
    build, faults = CASES[name]
    assert refused(build) == (ValidationError, ALSO.join(faults))


# --- a part refused as it is made -----------------------------------------------------------------


@pytest.mark.parametrize("make, faults", [
    (lambda: Arcs.take("", "In", list_of=0, at_least=2, at_most=3), [
        "an input arc on 'In' is named by the empty string; a name holds at least one character",
        "input arc '' on 'In' has list_of=0; a list is of 1 token or more. Declare no list_of for one token",
        "input arc '' on 'In' has at_least=2, which goes with list_of=\"all\"",
        "input arc '' on 'In' has at_most=3, which goes with list_of=\"all\": an arc that moves a fixed number of tokens "
        "always moves that many",
    ]),
    (lambda: Arcs.take("xs", "In", list_of="all", at_least=-1, at_most=0), [
        "input arc 'xs' on 'In' has at_least=-1; a least is a number of tokens, 0 or more",
        "input arc 'xs' on 'In' has at_most=0; a most is a number of tokens, 1 or more",
    ]),
    (lambda: Arcs.output("", "Out", count=0, passes_on=""), [
        "an output arc to 'Out' is named by the empty string; a name holds at least one character",
        "output arc '' to 'Out' has count 0; an exact count is 1 or more. For an arc that may carry none, declare a "
        "range: at_least=0 and a most",
        "the input arc output arc '' to 'Out' passes on is named by the empty string; a name holds at least one character",
    ]),
    (lambda: Arcs.reach("Door", at_least=-1, at_most=-2, removes=0), [
        "the reach of 'Door' has at_least=-1; a least is a number of tokens, 0 or more",
        "the reach of 'Door' has at_most=-2; a most is 1 or more",
        "the reach of 'Door' has removes=0; an exact removal is 1 or more. For a transition function that removes nothing "
        "there, declare no removal; for one that may remove none, removes_at_most=n",
    ]),
    (lambda: Place("", int, capacity=0, minimum=-1, keys={"a": 3, "b": lambda n: n}, group=""), [
        "a place is named by the empty string; a name holds at least one character",
        "place '' has capacity 0; a capacity is the most tokens a place may hold, 1 or more. Leave it out for a place "
        "with no limit",
        "place '' has minimum -1; a minimum is a number of tokens, 0 or more",
        "key 'a' of place '' is given int; a key is a function or a Key",
        "the kind of key 'b' of place '' cannot be known: its function has no return annotation. Declare it outright, "
        "Key(function, kind), with kind str, int, bool or float",
        "the group of place '' is named by the empty string; a name holds at least one character",
    ]),
    (lambda: QuantitativePlace("Vat", "whole", 9, capacity=5, minimum=8, port="perhaps"), [  # type: ignore[arg-type]
        "quantitative place 'Vat': the minimum 8 is above the capacity 5",
        "the initial number 9 is above the capacity 5",
        "port: Input should be a valid boolean",
    ]),
    (lambda: SubnetPlace("", NetOperations.build([]), port=True, capacity=2), [  # type: ignore[call-arg]
        "a subnet place is named by the empty string; a name holds at least one character",
        "subnet place '' cannot be a port: a port is an ordinary place or a nested place, so that no arc crosses two "
        "borders",
        "subnet place '' declares capacity; a subnet place holds its one net for good, so it has no limits. A port of its "
        "subnet declares its own, Place(..., port=True, capacity=n), in the net that owns it",
    ]),
], ids=["an input arc", "its limits", "an output arc", "a reach", "a place", "a quantitative place", "a subnet place"])
def test_a_part_tells_every_fault_of_its_own(make, faults):
    assert refused(make) == (ValidationError, ALSO.join(faults))


def test_the_settings_of_a_transition_come_in_the_order_the_rules_name_them_and_then_its_arcs():
    """Whatever order the program writes them in (``rules/README.md`` lists the files)."""
    def broken() -> Transition:
        return Transition(
            "Work", takes_all_and_one, kwargs={"a": object()}, switched_off_when_failed="no", per_thread=0, inline=2,  # type: ignore[arg-type]
            tries=0, waits_for_launch="yes", auto_concurrency=0, real_time_limit=0, batch_at_most=0,  # type: ignore[arg-type]
            batch_at_least=0, batch="all", reads_external_state=3, placement_function=3, binding_function=3,  # type: ignore[arg-type]
            wait_between_tries=3, net_time_deadline=3, timing=3, priority="high", guard=3, group="",  # type: ignore[arg-type]
            outputs=[Arcs.output("y", "Out", passes_on="z")], inputs=[Arcs.take("xs", "In"), Arcs.take("xs", "In")],
        )

    first_words = [fault.split(" of transition")[0].split(" is ")[0] for fault in told(broken)]
    assert first_words == [
        "the group", "the guard", "the priority", "the timing", "the net-time deadline", "the wait_between_tries",
        "the binding function", "the placement function", "the reads_external_state", "the batch", "the batch_at_least",
        "the batch_at_most", "the real_time_limit", "the auto_concurrency", "the waits_for_launch", "the tries",
        "inline: Input should be a valid boolean, unable to interpret input", "the per_thread",
        "the switched_off_when_failed", "the constant 'a'",
        "transition 'Work' has two input arcs named 'xs'; each of its input arcs has a name of its own",
        "output arc 'y'",
    ]


def test_the_first_fault_gives_the_error_its_kind():
    """A guard that is no ``Guard`` alone is a ``TypeError``, and so is the error it leads."""
    kind, words = refused(lambda: Transition("Work", nothing, guard=3, tries=0))  # type: ignore[arg-type]
    assert kind is TypeError and words.startswith("the guard of transition 'Work' is a Guard made by Guards, not int; also, ")
    kind, words = refused(lambda: Transition("Work", nothing, wait_between_tries=3, group=""))  # type: ignore[arg-type]
    assert kind is ValidationError and words.endswith("; also, the wait_between_tries of transition 'Work' is a Timing made by "
                                                     "Timings (after, every, daily_at, doubling, wait_function), not int")


# --- the order of a net's faults ------------------------------------------------------------------


def every_kind() -> Net:
    """One net with a fault of every kind that can stand beside the others."""
    elsewhere = Place("Elsewhere", int)
    NetOperations.build([elsewhere])
    vat = QuantitativePlace("Vat", "whole", 1, capacity=5)

    def asks(x: int, lost: int) -> int: ...
    def hold(x: int) -> str: ...

    minute = datetime.timedelta(minutes=1)
    return NetOperations.build([
        elsewhere, Place("In", int, capacity=3, minimum=2, keys={"label": Key(label, kind=str)}), Place("In", int), vat,
        Place("Small", int, capacity=1), Place("Text", str),
        Transition("Asks", asks, inputs=[Arcs.take("x", "Small")], guard=Guards.function(lambda y: True, name="g"),
                   priority=Priorities.function(lambda z: 1.0, name="p"),
                   timing=Timings.after(Parameter("grace")), net_time_deadline=Timings.after(minute)),
        Transition("Asks", nothing, wait_between_tries=Timings.after(minute)),
        Transition("Takes", lists, inputs=[Arcs.take("xs", "Small", list_of=2), Arcs.take("water", "Vat", amount=9)],
                   outputs=[Arcs.output("out", "Nowhere"), Arcs.output("many", "Small", at_least=0, at_most="any")]),
        Transition("Holds", hold, inputs=[Arcs.take("x", "Text")], outputs=[Arcs.output("y", "Small")]),
        Transition("Reads", lists, inputs=[Arcs.take("xs", "Text", reaches=["Door"], cancels_reserved=True)]),
    ], params={"": 1}, template="", tries=0, real_time_limit=-1, transition_selector=Selectors.function(lambda names, k: names[0], name="s"))


EVERY_KIND = [
    "a parameter of the net is named by the",
    "the net's template is named by the empty string;",
    "the net's selector 's' asks for 'k', which is",
    "the real_time_limit of the net is -1; it is",
    "the tries of the net is 0; it is",
    "place 'Elsewhere' belongs to a net: a place belongs",
    "Place names must be unique",
    "the guard of transition 'Asks', 'g', asks for 'y',",
    "the priority of transition 'Asks', 'p', asks for 'z',",
    "the timing of transition 'Asks', 'after', asks for 'grace',",
    "transition 'Asks': the transition function's argument 'lost' has no",
    "Transition names must be unique",
    "input arc 'xs' from place 'Small' to transition 'Takes'",
    "input arc 'water' of transition 'Takes' on place 'Vat':",
    "Output arc references unknown place: Nowhere",
    "output arc 'many' of transition 'Takes' to 'Small' may",
    "input arc 'x' from place 'Text' to transition 'Holds':",
    "Type mismatch for return arc from transition 'Holds' to",
    "the input arc 'xs' from 'Text' to transition 'Reads'",
    "the input arc 'xs' from 'Text' to transition 'Reads'",
    "input arc 'xs' from place 'Text' to transition 'Reads':",
]


def test_one_net_with_a_fault_of_every_kind_tells_them_in_the_order_declared():
    faults = [re.sub(r"net '#\d+'", "a net", fault) for fault in told(every_kind)]
    assert [" ".join(fault.split()[:9]) for fault in faults] == EVERY_KIND


def fits(x: Any) -> Any: ...


def test_a_fault_of_two_parts_is_told_at_the_later():
    """Two places of one name, two transitions of one name, and two functions of one name, the
    first a transition's timing and the later the next one's guard."""
    def build() -> Net:
        return NetOperations.build([
            Place("In", int), Place("In", int), Place("Out", int, port=True),
            Transition("Work", one, inputs=[Arcs.take("x", "Out")], timing=Timings.function(fits, name="f")),
            Transition("Work", one, inputs=[Arcs.take("x", "Lost")], guard=Guards.function(fits, name="f")),
        ])

    assert told(build) == [
        "Place names must be unique", "Transition names must be unique",
        "the guard of transition 'Work' is named 'f', as a function of the timing of transition 'Work' is, but it is a guard "
        "where that is a timing, and so another function; a name names one function in a net, among its filters, guards, "
        "priorities, selector, timings, deadlines, waits between tries, placement functions and binding functions: name the "
        "two apart",
        "Input arc references unknown place: Lost",
    ]


def test_a_function_named_as_a_later_one_is_told_at_the_later():
    """Also where the sentence begins with the earlier, a guard here."""
    def build() -> Net:
        return NetOperations.build([
            Place("In", int),
            Transition("First", one, inputs=[Arcs.take("x", "Lost")], guard=Guards.function(fits, name="f")),
            Transition("Second", one, inputs=[Arcs.take("x", "In")], timing=Timings.function(fits, name="f")),
        ])

    assert [fault.split(" is named")[0] for fault in told(build)] == [
        "Input arc references unknown place: Lost", "the guard of transition 'First'",
    ]


def test_an_arc_on_a_name_two_places_have_is_not_judged():
    assert told(lambda: NetOperations.build([
        Place("In", int, capacity=1), Place("In", str), Transition("Work", moves, inputs=[Arcs.take("xs", "In", list_of=2)]),
    ])) == ["Place names must be unique."]


def test_a_fault_of_a_setting_and_an_arc_is_told_at_the_arc():
    """After every fault of a setting alone, and in the order of the arcs."""
    def work(x: int, y: int, more: int) -> str: ...

    def build() -> Net:
        return NetOperations.build([
            Place("In", int, keys={"k": Key(label, kind=str), "n": Key(len, kind=int)}), Place("Out", int),
            Transition(
                "Work", work, inputs=[Arcs.take("x", "In"), Arcs.take("y", "In"), Arcs.inhibit("full", "Out")],
                outputs=[Arcs.output("out", "Out")], guard=Guards.all_of(
                    Guards.function(lambda full: True, name="g"), Guards.same_key(("x", "k"), ("y", "n")),
                ),
                priority=Priorities.function(lambda lost: 1.0, name="p"), tries=1,
                wait_between_tries=Timings.after(datetime.timedelta(minutes=1)),
            ),
        ])

    assert [" ".join(fault.split()[:9]) for fault in told(build)] == [
        "the priority of transition 'Work', 'p', asks for 'lost',",
        "transition 'Work': the transition function's argument 'more' has no",
        "transition 'Work' declares a wait_between_tries, but its tries come",
        "the guard of transition 'Work' pairs key 'k' of",
        "the guard of transition 'Work', 'g', asks for 'full',",
        "Type mismatch for return arc from transition 'Work' to",
    ]


# --- what follows from a fault told -----------------------------------------------------------------


@pytest.mark.parametrize("build, only", [
    (lambda: NetOperations.build([Place("In", int), Transition("Work", one, inputs=[Arcs.take("y", "In")])]),
     "input arc 'y' from place 'In' to transition 'Work': the arc hands the transition function its tokens under the name"),
    (lambda: NetOperations.build([
        Place("In", int), Transition("Work", lists, inputs=[Arcs.take("xs", "Lost", list_of=2, filter=Filters.equal("k", 1))]),
    ]), "Input arc references unknown place: Lost"),
    (lambda: NetOperations.build([
        Place("Out", int), Transition("Work", makes, outputs=[Arcs.output("y", "Out", at_least=3, at_most=2)]),
    ]), "output arc 'y' to 'Out' has at_least=3 above at_most=2"),
    (lambda: Place("In", int, capacity=0, minimum=2), "place 'In' has capacity 0"),
    (lambda: Place("In", 3, ["a"], keys=["size"]), "Expected type to be a class"),
    (lambda: NetOperations.build([
        Place("In", int, [1]), Transition("Work", one, inputs=[Arcs.take("x", "In")], wait_between_tries=Timings.after(
            datetime.timedelta(minutes=1))),
    ], tries=0), "the tries of the net is 0"),
], ids=["an argument no arc fills, by an arc no argument receives", "a filter, a list and a limit, by a place that is not there",
        "a room, by a range", "a minimum, by a capacity", "keys and tokens, by a type",
        "a wait, by the tries"])
def test_what_follows_from_a_fault_told_is_left_out(build, only):
    [fault, *others] = told(build)
    assert fault.startswith(only) and others == []


def test_what_rests_on_arcs_that_are_none_is_left_out():
    """A batch takes nothing here, and passes on what no arc takes, for want of its arcs."""
    faults = told(lambda: Transition(
        "Work", nothing, inputs=3, batch=True, outputs=[Arcs.output("y", "Out", passes_on="x")], tries=0,  # type: ignore[arg-type]
    ))
    assert faults[0].startswith("the tries of transition 'Work' is 0") and faults[1:] == ["inputs: Input should be a valid tuple"]


def test_an_arc_on_a_subnet_place_hides_no_fault_of_an_arc_on_its_port():
    def build() -> Net:
        inner = NetOperations.build([Place("Keg", int, port=True, capacity=1)])
        return NetOperations.build([
            SubnetPlace("Cellar", inner), Transition("Into", one, inputs=[Arcs.take("x", "Cellar")]),
            Transition("Of", moves, inputs=[Arcs.take("xs", Port("Cellar", "Keg"), list_of=2)]),
        ])

    assert [fault.split(",")[0] for fault in told(build)] == [
        "transition 'Into' has an arc on subnet place 'Cellar'",
        "input arc 'xs' from port 'Keg' of subnet place 'Cellar' to transition 'Of' takes 2 tokens",
    ]


def test_two_arcs_on_one_place_that_is_not_there_tell_it_once():
    def two(x: int, y: int) -> None: ...
    assert told(lambda: NetOperations.build([
        Transition("Work", two, inputs=[Arcs.take("x", "Lost"), Arcs.take("y", "Lost")]),
    ])) == ["Input arc references unknown place: Lost"]


def test_of_many_tokens_refused_for_one_reason_three_are_told_and_how_many_more():
    faults = told(lambda: Place("In", int, ["a", "b", 3, "c", "d", "e"], capacity=5))
    assert faults[0] == "place 'In' is built with 6 tokens, over its capacity 5; give it no more than 5"
    assert [fault.split("Token: ")[1] for fault in faults[1:]] == ["a", "b", "c, and 2 more"]


# --- what a refused net asks and changes ------------------------------------------------------------


def test_a_key_is_asked_once_of_each_token_whatever_else_is_wrong():
    asked: list[Any] = []

    def size(n: int) -> int:
        asked.append(n)
        if n == 2:
            raise ValueError("two has no size")
        return n

    faults = told(lambda: Place("In", int, [1, "a", 2, 3], keys={"size": Key(size, kind=int), "b": 3}, capacity=0))
    assert asked == [1, 2, 3] and len(faults) == 4
    assert "two has no size" in faults[3]

    asked.clear()
    place = Place("Sound", int, [1], keys={"size": Key(size, kind=int)})
    told(lambda: NetOperations.build([place, Transition("Work", one, inputs=[Arcs.take("x", "A")], group="g"),
                                      Transition("Work", one, inputs=[Arcs.take("x", "B")])], tries=0))
    assert asked == [1]


def test_a_key_of_a_net_changed_since_its_place_was_built_is_asked_once_and_told_with_the_rest():
    asked: list[int] = []

    def waiting(net: Net) -> int:
        asked.append(len(net.place("In").tokens))
        if asked[-1]:
            raise ValueError("someone waits")
        return 0

    inner = NetOperations.build([Place("In", int)], exposed=True)
    yard = Place("Yard", Net, [inner], nested=True, keys={"waiting": Key(waiting, kind=int)})
    NestedNets.put(inner, "In", [3])
    faults = told(lambda: NetOperations.build([yard, Transition("Work", one, inputs=[Arcs.take("x", "Lost")])], tries=0))
    assert asked == [0, 1]
    assert faults[0].startswith("the tries of the net") and "someone waits" in faults[1]
    assert faults[2:] == ["Input arc references unknown place: Lost"]


def test_a_refused_net_claims_no_place_and_leaves_the_net_of_another_as_it_was():
    taken, free = Place("Taken", int, [1]), Place("Free", int, [2])
    owner = NetOperations.build([taken])
    ids = taken.token_ids
    faults = told(lambda: NetOperations.build([taken, free, Transition("Work", one, inputs=[Arcs.take("x", "Lost")])], tries=0))
    assert [fault.split()[0] for fault in faults] == ["the", "place", "Input"]
    assert taken.token_ids == ids and owner.place("Taken") is taken
    told(lambda: NetOperations.build([free, Transition("Work", one, inputs=[Arcs.take("x", "Lost")])]))
    told(lambda: NetOperations.build([free], tries=0))
    assert NetOperations.build([free]).place("Free") is free


# --- each place a net is built from -------------------------------------------------------------------


def kitchen(capacity: Optional[int] = None) -> Net:
    """Sound with no ``capacity``; two faults with one below 2."""
    return NetOperations.build([
        Place("In", str, capacity=3, minimum=2 if capacity else 0), Place("Out", str, capacity=capacity),
        Transition("Work", moves, inputs=[Arcs.take("xs", "In", list_of=2)], outputs=[Arcs.output("y", "Out", count=2)]),
    ], params={"capacity": capacity})


BOTH = f"{NEVER_PRESENT}{ALSO}{NEVER_ROOM}"


def test_built_by_a_template():
    template = Templates.register("every fault kitchen", kitchen)
    template()
    assert refused(lambda: template(1)) == (ValidationError, BOTH)


def test_restored_from_a_save():
    template = Templates.register("every fault kitchen", kitchen)
    saved = NetJson.save(template())
    with pytest.raises(ValueError) as raised:
        NetJson.restore({**saved, "params": {"capacity": 1}, "built_with": {"capacity": 1}})
    assert BOTH in str(raised.value)


def test_arriving_in_a_token():
    """A token that carries a saved net is refused with every fault of it, as an inject is."""
    template = Templates.register("every fault kitchen", kitchen)
    saved = NetJson.save(template())
    around = NetOperations.build([Place("Kitchens", Net, nested=True)], exposed=True)
    with pytest.raises(ValueError) as raised:
        NetJson.import_marking(around, {"Kitchens": [{**saved, "params": {"capacity": 1}, "built_with": {"capacity": 1}}]})
    assert BOTH in str(raised.value)


def test_a_parameter_no_save_can_hold_leads_and_keeps_the_others():
    def build() -> Net:
        return NetOperations.build([Transition("Work", one, inputs=[Arcs.take("x", "Lost")])],
                                   params={"a": object(), "b": object()}, template="T")

    with pytest.raises(ParamNotSerializableError) as raised:
        build()
    assert [str(each) for each in raised.value.also][1:] == ["Input arc references unknown place: Lost"]
    assert str(raised.value).split(ALSO)[-1] == "Input arc references unknown place: Lost" and raised.value.also[0].parameter == "b"  # type: ignore[attr-defined]


def test_what_build_is_given_beside_a_net_is_told_with_it():
    """What is no part of a net, a clock that is none, and a cycle where there is to be none."""
    loop = [Place("A", int), Transition("Round", lambda x: x, inputs=[Arcs.take("x", "A")], outputs=[Arcs.output("y", "A")])]
    kind, words = refused(lambda: NetOperations.build([*loop, 3], clock="noon", tries=0, expect_acyclic=True))  # type: ignore[list-item, arg-type]
    assert kind is ValidationError
    assert [" ".join(fault.split()[:5]) for fault in words.split(ALSO)] == [
        "the tries of the net", "a net's clock is a", "a net is built of", "Token flow contains a cycle:",
    ]
    kind, words = refused(lambda: NetOperations.build([*loop, 3], clock=Clock.real()))  # type: ignore[list-item]
    assert kind is ValueError and words.startswith("a net is built of places, transitions and completion criteria, not int")
    assert told(lambda: NetOperations.build([*loop, Transition("Lost", one, inputs=[Arcs.take("x", "B")])], expect_acyclic=True))[1:] == [
        "Token flow contains a cycle: A → Round → A",
    ]


TOPOLOGY: dict[str, Any] = {
    "places": [{"name": "In", "type_name": "int", "serializable": True}, {"name": "Vat", "quantity": "whole"}],
    "transitions": [], "tie_break": "first_declared",
    "arcs": [
        {"name": "x", "place": "In", "transition": "Work", "direction": "in", "does": "take", "count": 2, "cancels_reserved": True},
        {"name": "v", "place": "Vat", "transition": "Work", "direction": "in", "does": "take"},
        {"name": "y", "place": "In", "transition": "Work", "direction": "out", "count": 0, "list_of": 2},
        {"name": "w", "place": "Vat", "transition": "Work", "direction": "out"},
    ],
}


def test_read_from_a_topology():
    with pytest.raises(ValidationError) as raised:
        wire.Topology.model_validate(TOPOLOGY)
    [detail] = raised.value.errors()
    assert str(detail["ctx"]["error"]).split(ALSO) == [
        "input arc 'x' takes and has count 2; an arc that takes or reads carries list_of where it declares one, and an "
        "inhibitor arc alone a count",
        "input arc 'v' is on quantitative place 'Vat' and carries no amount",
        "output arc 'y' has list_of 2; an output arc carries a count or a range",
        "output arc 'y' has count 0; an exact count is 1 or more",
        "output arc 'w' carries neither a count nor a range; it carries one or the other",
    ]


def test_a_topology_that_lacks_a_field_says_that_first():
    with pytest.raises(ValidationError) as raised:
        wire.Topology.model_validate({name: value for name, value in TOPOLOGY.items() if name != "tie_break"})
    [detail] = raised.value.errors()
    faults = str(detail["ctx"]["error"]).split(ALSO)
    assert faults[0].startswith("Topology lacks 'tie_break', which version ") and faults[1].startswith("input arc 'x' takes and")


# --- a result ---------------------------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("given, faults", [
    (Results(z=1), [
        "the result names 'z', which is not an output arc of its transition; its output arcs are 'y', 'w'",
        "transition 'T': output arc 'y' to 'Out' declares no number, so it carries one token for each firing, and this "
        "firing produced 0 along it: to let it carry another number, declare a count, or a range: at_least=0, at_most=1 "
        "for none or one (Arcs.output)",
    ]),
    (Results(z=1, y=1), ["the result names 'z', which is not an output arc of its transition; its output arcs are 'y', 'w'"]),
    (Results(y="a", w=["b"]), [
        "Expected token to be of type <class 'int'> in Out, got <class 'str'>.\nToken: a",
        "Expected token item to be of type <class 'int'> in More, got <class 'str'>.\nToken item: b",
    ]),
], ids=["a name that is no arc, and an arc left out", "a name alone", "two arcs"])
async def test_a_result_tells_every_fault(given, faults):
    """The first of each output arc, in the order declared."""
    def work(x: int) -> Any:
        return given

    net = NetOperations.build([
        Place("In", int, [3]), Place("Out", int), Place("More", int),
        Transition("T", work, inline=True, inputs=[Arcs.take("x", "In")], outputs=[
            Arcs.output("y", "Out"), Arcs.output("w", "More", at_least=0, at_most=2),
        ]),
    ])
    firing = await NetOperations.fire(net, "T", wait=True)
    assert firing is not None and firing.outcome is not None and firing.outcome.kind == "result"
    assert firing.outcome.error is not None
    assert str(firing.outcome.error.__cause__).split(ALSO) == faults
    assert list(net.place("In").tokens) == [3] and list(net.place("Out").tokens) == []


# --- a quantitative place of a topology --------------------------------------------------------------------

ABOVE = "quantitative place 'Vat': the minimum 8.0 is above the capacity 5.0"
BELOW = "quantitative place 'Vat': the absolute tolerance is -1.0: it is 0 or more"
SHARE = "quantitative place 'Vat': the relative tolerance is 1.0: it is a share, less than 1"
TOO_LARGE = "quantitative place 'Vat': the absolute tolerance 4.0 and the relative tolerance 1e-09 allow a difference of 4.0"
NO_CAPACITY, NO_MINIMUM = "capacity.", "minimum."
EXACT = "quantitative place 'Vat': {} tolerance is declared, and whole numbers are compared exactly"


@pytest.mark.parametrize("numbers, begins", [
    ({"capacity": 5.0, "minimum": 8.0, "absolute_tolerance": -1.0}, [ABOVE, BELOW]),
    ({"capacity": 5.0, "minimum": 8.0, "absolute_tolerance": -1.0, "relative_tolerance": 1.0}, [ABOVE, BELOW, SHARE]),
    # A capacity that is no number is judged by nothing, and judges nothing.
    ({"capacity": "five", "minimum": 8.0, "absolute_tolerance": -1.0}, [BELOW, NO_CAPACITY]),
    ({"capacity": "five", "minimum": 8.0}, [NO_CAPACITY]),
    # Nor is it by the 0 that a place has for its minimum where it says none.
    ({"capacity": -18.0, "minimum": "low"}, [NO_MINIMUM]),
    ({"capacity": 5.0, "absolute_tolerance": 4.0}, [TOO_LARGE]),
    ({"capacity": 5.0, "minimum": "low", "absolute_tolerance": 4.0}, [NO_MINIMUM]),
    ({"capacity": 5.0, "absolute_tolerance": 4.0, "relative_tolerance": "none"}, ["relative_tolerance."]),
    # One that is no number is not one left out.
    ({"absolute_tolerance": None, "relative_tolerance": "none"}, [
        "quantitative place 'Vat': a real place carries its absolute_tolerance", "relative_tolerance.",
    ]),
    ({"quantity": "whole", "capacity": "five", "absolute_tolerance": 1, "relative_tolerance": 1}, [
        EXACT.format("an absolute"), EXACT.format("a relative"), NO_CAPACITY,
    ]),
    ({"quantity": "whole", "capacity": 2.5, "minimum": 1.5, "absolute_tolerance": None, "relative_tolerance": None}, [
        "quantitative place 'Vat': the minimum is 1.5", "quantitative place 'Vat': the capacity is 2.5",
    ]),
])
def test_every_contradiction_of_a_quantitative_place_read_from_a_topology_is_told(numbers, begins):
    vat = {"name": "Vat", "quantity": "real", "absolute_tolerance": 0.0, "relative_tolerance": 1e-9, **numbers}
    with pytest.raises(ValidationError) as raised:
        wire.TopologyQuantitativePlace.model_validate(vat)
    detail, *more = raised.value.errors()
    # A field alone at fault is told as pydantic tells it, each way it could be read.
    alone = {str(each["loc"][0]) for each in (detail, *more)} if detail["loc"] else set()
    faults = [f"{name}." for name in alone] or str(detail["ctx"]["error"]).split(ALSO)
    assert [fault[:len(begin)] for fault, begin in zip(faults, begins)] == begins, faults
    assert len(faults) == len(begins), faults


def test_a_quantitative_place_read_already_is_read_again():
    vat = wire.TopologyQuantitativePlace(name="Vat", quantity="real", absolute_tolerance=0.0, relative_tolerance=1e-9, capacity=5)
    assert wire.TopologyQuantitativePlace.model_validate(vat) == vat and vat.capacity == 5.0
