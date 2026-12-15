"""No name is empty. A name may hold any character, and at
least one: the empty string is refused where each name is given, with
``ValueError`` (pydantic's ``ValidationError``, a ``ValueError``, for a node or a
net), as the build refuses an empty entry of an arc's ``reaches``. Until then
only that entry was refused.

The names the library takes, and where an empty one is refused:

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
- a designer's priority, selector, timing and deadline, however each is built, as
  a designer's filter and guard are.

A token that is itself a net carries it under the empty name (``""`` in
``__petritype_nets__`` and in a path), which is the one empty name with a meaning,
and stays. A control's ``node`` of ``""`` says it targets no node, as before."""

import asyncio

import pytest

from petritype import petri_net
from petritype.core.events import Port
from petritype.core.priorities import Priority, Selector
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


EMPTY = {
    "place": lambda: Place("", int),
    "port": lambda: Place("", int, port=True),
    "subnet place": lambda: SubnetPlace("", pipe()),
    "transition": lambda: Transition("", same),
    "group of a place": lambda: Place("A", int, group=""),
    "group of a subnet place": lambda: SubnetPlace("S", pipe(), group=""),
    "group of a transition": lambda: Transition("T", same, group=""),
    "key": lambda: Place("A", int, keys={"": lambda token: token}),
    "key by attribute": lambda: Place("A", int, keys=[""]),
    "keyword": lambda: Transition("T", keyed, kwargs={"": 2}),
    "parameter": lambda: pipe(params={"speed": 1, "": 2}),
    "template": lambda: pipe(template=""),
    "argument": lambda: construct(taking(Arcs.take("", "A"))),
    "read argument": lambda: construct(taking(Arcs.read("", "A"))),
    "output": lambda: Arcs.output("", "B"),
    "priority": lambda: Priority(function="", call=same),
    "selector": lambda: Selector(function="", call=first),
    "timing": lambda: Transition("T", same, timing=Timing(function="", call=at)),
    "deadline": lambda: Transition("T", same, net_time_deadline=Timing(function="", call=at)),
    "standard timing": lambda: Timing(function=""),
}


@pytest.mark.parametrize("make", EMPTY.values(), ids=EMPTY)
def test_an_empty_name_is_refused_as_it_is_given(make):
    with pytest.raises(ValueError, match="named by the empty string; a name holds at least one character"):
        make()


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


def test_a_net_and_a_control_need_a_name():
    with pytest.raises(ValueError, match="a net is named by the empty string"):
        petri_net(name="")(pipe)
    with pytest.raises(ValueError, match="a control of net 'pipe' is named by the empty string"):
        petri_net(name="pipe", controls={"": ControlSpec.fire("Pass", "Pass")})(pipe)


def test_the_runner_refuses_to_load_a_net_whose_control_map_names_a_control_by_the_empty_string():
    @petri_net(name="pipe", controls=lambda: {"": ControlSpec.fire("Pass", "Pass")})
    def built() -> Net:
        return pipe()

    async def go():
        owner = Owner(Registry.from_factories([built]))
        out = await owner.handle({"id": "1", "method": "load", "params": {"net": "pipe"}})
        assert out.lines[-1]["error"]["code"] == "load_failed"
        assert "empty string" in out.lines[-1]["error"]["message"]
    asyncio.run(go())


def test_a_token_that_is_a_net_carries_it_under_the_empty_name():
    net = pipe()
    assert net.__petritype_nets__() == {"": net}
