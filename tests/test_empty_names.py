"""No name is empty, and none holds half a character (a surrogate alone). A name may
hold any whole character, and at least one: any other is refused where each name is
given, with ``ValueError`` (pydantic's ``ValidationError``, a ``ValueError``, for a node
or a net).

The names the library takes, and where such a one is refused:

- a place, a subnet place and a transition, as the node is built, and so a port,
  which is a place of its subnet; a ``Port`` pair naming an empty port finds no
  port, as before;
- the group of each of the three;
- a key of a place, given as a dict or as attribute names;
- a keyword of a transition, as the node is built;
- a parameter of the net, its template and the argument of an input arc, as the
  net is built;
- a net, in ``petri_net``, and a control, in ``petri_net`` when the control-map is
  a dict, and when the protocol runner loads the net, a callable's map included;
- a designer's function of each kind, however it is built.

A token that is itself a net carries it under the empty name (``""`` in
``__petritype_nets__`` and in a path), which is the one empty name with a meaning,
and stays. A control's ``node`` of ``""`` says it targets no node, as before."""

import asyncio
import re

import pytest

from petritype import petri_net
from petritype.core.binding_functions import BindingFunction
from petritype.core.events import Port
from petritype.core.filters import Filter, Guard
from petritype.core.priorities import Priority, Selector
from petritype.core.results import PlacementFunction
from petritype.core.serialisation import Templates
from petritype.core.timings import Timing
from petritype.core.net_components import (
    Key,
    Arcs,
    Net,
    NetOperations,
    Transition,
    Place,
    SubnetPlace,
)
from petritype.runner.owner import Owner
from petritype.runner.registry import Registry
from petritype.runtime import ControlSpec

construct = NetOperations.build


def same(x: int) -> int:
    return x


def keyed(x: int, k: int = 1) -> int:
    return x


def first(names: list[str]) -> str:
    return names[0]


def at(start):
    return start


def pipe(**settings) -> Net:
    return construct([
        Place("In", int, port=True), Place("Out", int, port=True),
        Transition("Pass", same, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("out", "Out")]),
    ], **settings)


def taking(arc) -> list:
    """A net whose ``T`` reads ``A`` through ``arc``."""
    return [Place("A", int), Place("B", int), Transition("T", same, inputs=[arc], outputs=[Arcs.output("b", "B")])]


NAMED = {
    "place": lambda name: Place(name, int),
    "port": lambda name: Place(name, int, port=True),
    "subnet place": lambda name: SubnetPlace(name, pipe()),
    "transition": lambda name: Transition(name, same),
    "group of a place": lambda name: Place("A", int, group=name),
    "group of a subnet place": lambda name: SubnetPlace("S", pipe(), group=name),
    "group of a transition": lambda name: Transition("T", same, group=name),
    "key": lambda name: Place("A", int, keys={name: lambda token: token}),
    "key by attribute": lambda name: Place("A", int, keys=[name]),
    "keyword": lambda name: Transition("T", keyed, kwargs={name: 2}),
    "parameter": lambda name: pipe(params={"speed": 1, name: 2}),
    "template": lambda name: pipe(template=name),
    "argument": lambda name: construct(taking(Arcs.take(name, "A"))),
    "read argument": lambda name: construct(taking(Arcs.read(name, "A"))),
    "output": lambda name: Arcs.output(name, "B"),
    "place reached": lambda name: Arcs.take("x", "A", reaches=[name]),
    "filter": lambda name: Filter(function=name, call=same),
    "guard": lambda name: Guard(function=name, call=same),
    "priority": lambda name: Priority(function=name, call=same),
    "selector": lambda name: Selector(function=name, call=first),
    "timing": lambda name: Transition("T", same, timing=Timing(function=name, call=at)),
    "deadline": lambda name: Transition("T", same, net_time_deadline=Timing(function=name, call=at)),
    "standard timing": lambda name: Timing(function=name),
    "placement function": lambda name: PlacementFunction(function=name, call=same),
    "binding function": lambda name: BindingFunction(function=name, call=same),
    "net": lambda name: petri_net(name=name)(pipe),
    "control": lambda name: petri_net(name="pipe", controls={name: ControlSpec.fire("Pass", "Pass")})(pipe),
}
HALF = "a\ud83d"  # the first half of a character that UTF-16 writes in two


@pytest.mark.parametrize("make", NAMED.values(), ids=NAMED)
def test_an_empty_name_is_refused_as_it_is_given(make):
    with pytest.raises(ValueError, match="named by the empty string; a name holds at least one character"):
        make("")


@pytest.mark.parametrize("make", NAMED.values(), ids=NAMED)
def test_a_name_that_holds_half_a_character_is_refused_as_it_is_given(make):
    """It cannot be written as UTF-8, so it could be neither saved nor sent."""
    with pytest.raises(ValueError, match=re.escape(r" is named 'a\ud83d', which holds half a character")):
        make(HALF)


def test_a_template_registered_under_half_a_character_is_refused():
    with pytest.raises(ValueError, match=re.escape(r"a template is named 'a\ud83d', which holds half a character")):
        Templates.register(HALF, pipe)
    assert HALF not in Templates.names()


@pytest.mark.parametrize("name", ["\U0001f600", "caf\u00e9", "\u0416", "\uffff"])
def test_a_name_of_any_whole_characters_is_a_name(name):
    net = construct([
        Place(name, int, [1], group=name, keys={name: Key(lambda token: token, kind=int)}), Place("B", int),
        Transition("T", same, group=name, inputs=[Arcs.take("x", name)], outputs=[Arcs.output("b", "B")]),
    ], params={name: 1}, template=name)
    assert net.groups == (name,) and net.params == {name: 1}


def test_a_port_pair_naming_no_port_is_refused_as_before():
    with pytest.raises(ValueError, match="port"):
        construct([
            SubnetPlace("S", pipe()),
            Transition(
                "T", same,
                inputs=[Arcs.take("x", Port("S", ""))],
                outputs=[Arcs.output("out", Port("S", "Out"))],
            ),
        ])


def test_a_name_of_one_space_is_a_name():
    net = construct([
        Place(" ", int, [1], group=" ", keys={" ": Key(lambda token: token, kind=int)}),
        Place("B", int),
        Transition(
            "  ", keyed, kwargs={"k": 2}, group=" ",
            inputs=[Arcs.take("x", " ")],
            outputs=[Arcs.output("b", "B")],
        ),
    ], params={" ": 1}, template=" ")
    assert net.groups == (" ",) and net.params == {" ": 1}


@pytest.mark.parametrize("name, how", [("", "by the empty string"), (HALF, repr(HALF))], ids=["empty", "half"])
def test_a_net_and_a_control_need_a_name(name, how):
    with pytest.raises(ValueError, match=re.escape(f"a net is named {how}")):
        petri_net(name=name)(pipe)
    with pytest.raises(ValueError, match=re.escape(f"a control of net 'pipe' is named {how}")):
        petri_net(name="pipe", controls={name: ControlSpec.fire("Pass", "Pass")})(pipe)


@pytest.mark.parametrize("name, how", [("", "by the empty string"), (HALF, repr(HALF))], ids=["empty", "half"])
def test_the_runner_refuses_to_load_a_net_whose_control_map_names_a_control_so(name, how):
    @petri_net(name="pipe", controls=lambda: {name: ControlSpec.fire("Pass", "Pass")})
    def built() -> Net:
        return pipe()

    async def go():
        owner = Owner(Registry.from_factories([built]))
        out = await owner.handle({"id": "1", "method": "load", "params": {"net": "pipe"}})
        assert out.lines[-1]["error"]["code"] == "load_failed"
        assert f"a control is named {how}" in out.lines[-1]["error"]["message"]
    asyncio.run(go())


def test_a_token_that_is_a_net_carries_it_under_the_empty_name():
    net = pipe()
    assert net.__petritype_nets__() == {"": net}
