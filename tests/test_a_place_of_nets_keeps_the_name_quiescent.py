"""The name ``quiescent`` is the library's at a place that holds nets, and the key is read by the
filter of an arc and by a query alone (``rules/nets-inside-nets.md`` 24)."""

import pytest

from petritype import Arcs, Filters, Guards, Key, Net, NetOperations, Place, Transition, TransitionStatuses
from petritype.plotting.rustworkx_to_graphviz import ArcMarks
from scrapped_cars import QUIESCENT, Yard

RESERVED = "place 'Cars' declares a key 'quiescent', a name that the library keeps at a place that holds nets; give the key another name"


def test_a_designers_key_of_the_reserved_name_is_refused():
    keys = {"quiescent": Key(lambda token: True, kind=bool)}
    with pytest.raises(ValueError) as refused:
        Place("Cars", Net, nested=True, keys=keys)
    assert RESERVED in str(refused.value)
    with pytest.raises(ValueError) as refused:
        Place("Cars", Net, nested=True, keys=keys, capacity=0)
    assert RESERVED in str(refused.value) and "place 'Cars' has capacity 0" in str(refused.value)

    labels = NetOperations.build([
        Place("Labels", int, [7], keys=keys), Place("Orders", int, [7], keys=keys), Place("Out", int),
        Transition("Pair", lambda label, order: label, inline=True, outputs=[Arcs.output("out", "Out")],
                   inputs=[Arcs.take("label", "Labels", filter=QUIESCENT), Arcs.take("order", "Orders")],
                   guard=Guards.same_key(("label", "quiescent"), ("order", "quiescent"))),
    ])
    assert TransitionStatuses.of(labels, "Pair").enabling.enabled, "at a place that holds no nets the name is free"


def test_a_pairing_guard_cannot_read_the_key():
    with pytest.raises(ValueError) as refused:
        Yard.yard(Yard.car(), more=(
            Place("Orders", bool, [True], keys={"done": Key(lambda order: order, kind=bool)}), Place("Out", int),
            Transition("Pair", lambda car, order: 1, inline=True, outputs=[Arcs.output("out", "Out")],
                       inputs=[Arcs.take("car", "Cars"), Arcs.take("order", "Orders")],
                       guard=Guards.same_key(("car", "quiescent"), ("order", "done"))),
        ))
    assert (
        "the guard of transition 'Pair': guard 'same_key' pairs by key 'quiescent' of place 'Cars', which only the filter of an "
        "arc or a query reads"
    ) in str(refused.value)


@pytest.mark.parametrize(("filter", "why"), [
    (Filters.equal("quiescent", "yes"), "compares key 'quiescent' of 'Cars', true or false, with \"yes\""),
    (Filters.less_than("quiescent", 3), "asks for an order of key 'quiescent' of 'Cars', but it is true or false"),
], ids=["another kind", "an order"])
def test_a_standard_filter_that_could_not_be_asked_of_the_key_is_refused(filter, why):
    with pytest.raises(ValueError) as refused:
        Yard.yard(filter=filter)
    assert why in str(refused.value)


def test_the_key_is_drawn_at_the_arc_as_any_other():
    arc = Yard.yard(Yard.car()).transition_named("Crush").inputs[0]
    assert ArcMarks.of(arc)["tooltip"] == "quiescent = true"
