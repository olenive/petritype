"""What a transition function is handed, and how it runs, hold alike in its net and in
every copy of it: the net's deep copy, its copy, its ``model_copy``, its pickle, and a
net built with its transition copied, deep, by ``model_copy`` or with a change. Each
function is handed its token, the net parameter it names and its firing; one on a
thread runs on a thread of its own, an inline one on the engine's thread, an async one
as a task of the event loop; and a builtin whose signature cannot be read is handed
its tokens alone.

A transition works out once, as it is built, what of its function the engine asks
at every firing: the names of its arguments and whether it is async. These must go
with every copy. A function whose reading raises is refused where it was before, and
in the same words: one whose signature raises as it is read when its net is built,
one whose attributes raise as they are read when its transition is built, after a
name the transition refuses."""

import asyncio
import copy
import pickle
import threading

import pytest
from pydantic import ValidationError

from petritype import Arcs, FiringInfo, Net, NetOperations, Place, Transition


def on_a_thread(x: int, rate: int, firing: FiringInfo) -> int:
    assert threading.current_thread() is not threading.main_thread()
    return x * rate + firing.id


def inline(x: int, rate: int, firing: FiringInfo) -> int:
    assert threading.current_thread() is threading.main_thread()
    return x * rate + firing.id


async def run_as_a_task(x: int, rate: int, firing: FiringInfo) -> int:
    assert asyncio.current_task() is not None
    return x * rate + firing.id


FUNCTIONS = {"on a thread": (on_a_thread, False), "inline": (inline, True), "async": (run_as_a_task, False)}


def net_of(transition: Transition) -> Net:
    return NetOperations.build([Place("In", int, [1, 2]), transition, Place("Out", int)], params={"rate": 10})


def gathering_net_of(transition: Transition) -> Net:
    return NetOperations.build([Place("In", list[int], [[3, 1, 2]]), transition, Place("Out", dict)], params={"rate": 10})


def transition_of(function, is_inline: bool) -> Transition:
    return Transition(
        "Work", function, inline=is_inline, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")],
    )


# Each copy, of a net and of the function that builds a net of its transition.
COPIES = {
    "the net": lambda net, build: net,
    "its deep copy": lambda net, build: copy.deepcopy(net),
    "its copy": lambda net, build: copy.copy(net),
    "its model_copy": lambda net, build: net.model_copy(),
    "its pickle": lambda net, build: pickle.loads(pickle.dumps(net)),
    "a net of its transition copied": lambda net, build: build(net.transitions[0].model_copy()),
    "a net of its transition copied deep": lambda net, build: build(copy.deepcopy(net.transitions[0])),
    "a net of its transition copied with a change": lambda net, build: build(
        net.transitions[0].model_copy(update={"group": "Shop"}),
    ),
}


@pytest.mark.parametrize("copied", list(COPIES))
@pytest.mark.parametrize("how", list(FUNCTIONS))
def test_a_transition_function_is_handed_its_token_a_parameter_and_its_firing_in_every_copy(how, copied):
    function, is_inline = FUNCTIONS[how]
    net = COPIES[copied](net_of(transition_of(function, is_inline)), net_of)

    async def go():
        for _ in range(2):
            firing = await NetOperations.fire(net, wait=True)
            assert firing is not None and firing.outcome is not None and firing.outcome.landed, firing

    asyncio.run(go())

    assert list(net.place("Out").tokens) == [11, 22]


@pytest.mark.parametrize("copied", list(COPIES))
def test_a_builtin_whose_signature_cannot_be_read_is_handed_its_tokens_alone_in_every_copy(copied):
    builtin = Transition(
        "Gather", dict, inline=True, inputs=[Arcs.take("numbers", "In")], outputs=[Arcs.output("y", "Out")],
    )
    net = COPIES[copied](gathering_net_of(builtin), gathering_net_of)

    async def go():
        firing = await NetOperations.fire(net, wait=True)
        assert firing is not None and firing.outcome is not None and firing.outcome.landed, firing

    asyncio.run(go())

    assert list(net.place("Out").tokens) == [{"numbers": [3, 1, 2]}], "no parameter and no firing handed"


class SignatureRaises:
    """A callable object whose signature raises as it is read."""

    @property
    def __signature__(self):
        raise RuntimeError("no signature today")

    def __call__(self, x: int) -> int:
        return x


class AttributesRaise:
    """A callable object that looks up every attribute it lacks in an empty table."""

    def __getattr__(self, name: str):
        return {}[name]

    def __call__(self, x: int) -> int:
        return x


def test_a_function_whose_signature_raises_as_it_is_read_is_refused_by_its_net():
    transition = Transition(
        "Work", SignatureRaises(), inline=True, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")],
    )

    with pytest.raises(RuntimeError, match="^no signature today$"):
        net_of(transition)


def test_a_function_whose_attributes_raise_as_they_are_read_is_refused_by_its_transition_after_its_name():
    arcs = {"inputs": [Arcs.take("x", "In")], "outputs": [Arcs.output("y", "Out")]}

    with pytest.raises(KeyError):
        Transition("Work", AttributesRaise(), **arcs)
    with pytest.raises(ValidationError, match="a transition is named by the empty string"):
        Transition("", AttributesRaise(), **arcs)
