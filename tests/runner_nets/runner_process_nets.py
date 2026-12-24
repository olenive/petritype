"""Nets for ``tests/test_runner_process.py``, imported by a runner subprocess
through ``--module`` (this directory is put on its ``PYTHONPATH``)."""

from petritype import petri_net
from petritype.core.net_components import (
    Arcs,
    NetOperations,
    Transition,
    Place,
)


def greet(x: int) -> int:
    print("hello from a transition function")
    return x + 1


@petri_net(name="greeter", description="Prints from a transition function")
def greeter(n: int = 1):
    return NetOperations.build([
        Place("In", int, list(range(n))),
        Transition("Greet", greet, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("out", "Out")]),
        Place("Out", int),
    ])


@petri_net(name="watcher", mode="24/7")
def watcher():
    return greeter(n=1)
