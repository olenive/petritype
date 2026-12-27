"""A net with quantitative places for ``tests/test_an_amount_is_written_over_the_wire.py``, imported by a
runner subprocess through ``--module``."""

from petritype import Arcs, NetOperations, QuantitativePlace, Transition, petri_net


@petri_net(name="tank", description="Drains an amount")
def tank():
    return NetOperations.build([
        QuantitativePlace("Tank", "real", 1.5, capacity=4), QuantitativePlace("Drain", "real"),
        Transition("Empty", None, inputs=[Arcs.take("water", "Tank", amount=1)],
                   outputs=[Arcs.output("drain", "Drain", amount=1)]),
    ], exposed=True)
