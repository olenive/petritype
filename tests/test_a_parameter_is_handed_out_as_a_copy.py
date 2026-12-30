"""A net's parameter changes only through ``NetParams.set`` and the library's other calls
that set one, which check that it is data a save keeps.

Whatever hands a parameter out hands a copy: reading ``net.params`` in any way, what a
transition function, a guard, a priority, a timing, a deadline, a wait between tries, a
binding function and a selector are handed, a subnet's and a carried net's parameters, and
what the runner reads. The value given to a net is copied too. So a change made to either
changes nothing in the net, and is no error. A value that cannot change is handed as itself.
"""

import asyncio
import copy
import datetime
import enum
import pickle
from typing import Any, Callable, Optional

import pytest
from pydantic import BaseModel, ConfigDict

from petritype import (
    Arcs, BindingFunctions, Candidates, Clock, Guards, NestedNets, Net, NetJson, NetOperations,
    ParamNotSerializableError, Place, Priorities, RunContext, Runner, Selectors, SetParam, SubnetPlace, Timings,
    Transition, petri_net,
)
from petritype.core.net_components import NetParams

NINE = datetime.datetime(2026, 12, 24, 9, tzinfo=datetime.timezone.utc)
SECOND = datetime.timedelta(seconds=1)
KEPT = {"tags": ["a", {"k": [1]}]}


def desk(*nodes: Any, **settings: Any) -> Net:
    return NetOperations.build(
        [Place("In", int, port=True), *nodes], params={"tags": ["a", {"k": [1]}]}, record_events=True, template="Desk",
        **settings,
    )


def spoil(tags: list) -> None:
    """Change ``tags`` as deep as it goes, once it is seen to be what was set."""
    assert tags == KEPT["tags"], "a change made to an earlier copy shows here"
    tags[1]["k"].append({3})
    tags.append((1, 2))


@pytest.mark.parametrize("appended", [(1, 2), {1, 2}], ids=["a pair", "a set"])
def test_a_value_appended_to_what_was_read_reaches_neither_the_net_nor_its_save(appended):
    net = desk()
    net.params["tags"].append(appended)
    assert net.params == KEPT and net.drain_events() == []
    again = NetJson.load_into(desk(), NetJson.save(net))
    assert again.params == KEPT and [type(each) for each in again.params["tags"]] == [str, dict]


READS: dict[str, Callable[[Net], Any]] = {
    "by name": lambda net: net.params["tags"],
    "get": lambda net: net.params.get("tags"),
    "values": lambda net: next(iter(net.params.values())),
    "items": lambda net: dict(net.params.items())["tags"],
    "as a dict": lambda net: dict(net.params)["tags"],
    "unpacked": lambda net: {**net.params}["tags"],
    "a copy of them": lambda net: copy.copy(net.params)["tags"],
    "a net's fields": lambda net: net.model_dump()["params"]["tags"],
    "a save": lambda net: NetJson.save(net)["params"]["tags"],
}


@pytest.mark.parametrize("read", READS.values(), ids=READS)
def test_each_way_to_read_a_parameter_hands_a_copy(read):
    net = desk()
    spoil(read(net))
    assert net.params == KEPT and read(net) == KEPT["tags"]


def test_a_copy_of_the_parameters_is_of_their_own():
    net = desk()
    for other in (copy.copy(net.params), copy.deepcopy(net.params), pickle.loads(pickle.dumps(net.params))):
        assert type(other) is type(net.params) and other == net.params
    given = net.params
    again = desk()
    NetParams.set(again, "tags", given["tags"])
    NetParams.set(net, "tags", [])
    assert again.params == KEPT and net.params == {"tags": []} == given, "what was read follows the net it was read from"


def commanded(net: Net, command: SetParam) -> None:
    ctx = RunContext(net=net, inbox=asyncio.Queue(), strict=True)
    ctx.inbox.put_nowait(command)
    assert Runner.drain_inbox(ctx) == 1


WAYS_IN: dict[str, Callable[[Net, Any], Any]] = {
    "a call": lambda net, value: NetParams.set(net, "tags", value),
    "a command": lambda net, value: commanded(net, SetParam("tags", value)),
    "a load": lambda net, value: NetJson.load_into(
        net, {"marking": {}, "params": {"tags": value}, "built_with": net.built_with, "switched_on": {}, "autonomous": {}, "counts": {}},
    ),
}


@pytest.mark.parametrize("give", WAYS_IN.values(), ids=WAYS_IN)
def test_a_value_changed_after_it_was_set_changes_nothing_in_the_net(give):
    net, value = desk(), ["b", {"k": [2]}]
    give(net, value)
    assert net.params == {"tags": ["b", {"k": [2]}]}
    value[1]["k"].append({3})
    value.append((1, 2))
    assert net.params == {"tags": ["b", {"k": [2]}]}


def test_a_value_changed_after_the_net_was_built_with_it_changes_nothing_in_the_net():
    value: list[Any] = ["a", {"k": [1]}]
    net = NetOperations.build([Place("In", int)], params={"tags": value})
    spoil(value)
    assert net.params == KEPT


def asked(net: Net) -> None:
    """Fire what ``net`` may, twice, so that every function of it is asked with the
    parameters as they stand after an earlier one changed what it was handed."""
    async def go() -> None:
        for _ in range(2):
            assert await NetOperations.fire(net) is not None
    asyncio.run(go())


def passing(**settings: Any) -> tuple[Any, ...]:
    """A transition ``Go`` that carries ints from In to Out, with ``settings``."""
    return (
        Place("Out", int),
        Transition("Go", settings.pop("function", lambda n: n), inputs=[Arcs.take("n", "In")],
                   outputs=[Arcs.output("out", "Out")], **{"inline": True, **settings}),
    )


def spoiling(answer: Any) -> Callable[..., Any]:
    """A function that changes the parameter it is handed, then answers ``answer``."""
    def ask(tags: list) -> Any:
        spoil(tags)
        return answer
    return ask


def due_at_once(start: datetime.datetime, tags: list) -> datetime.datetime:
    spoil(tags)
    return start


def due_later(start: datetime.datetime, tags: list) -> datetime.datetime:
    spoil(tags)
    return start + 5 * SECOND


def choosing(names: list[str], tags: list) -> str:
    spoil(tags)
    return names[0]


def listed(n: list[int]) -> list[int]:
    return n


def taking_one(n: Candidates[int], tags: list) -> dict:
    spoil(tags)
    return {"n": list(n)[:1]}


def carrying(n: int, tags: list) -> int:
    spoil(tags)
    return n


async def carrying_async(n: int, tags: list) -> int:
    spoil(tags)
    return n


HANDED: dict[str, Callable[[], Net]] = {
    "a transition function": lambda: desk(*passing(function=carrying)),
    "a guard": lambda: desk(*passing(guard=Guards.function(spoiling(True)))),
    "a priority": lambda: desk(*passing(priority=Priorities.function(spoiling(1)))),
    "a timing": lambda: desk(*passing(timing=Timings.function(due_at_once))),
    "a deadline": lambda: desk(*passing(net_time_deadline=Timings.function(due_later))),
    "a selector": lambda: desk(*passing(), transition_selector=Selectors.function(choosing)),
    "a binding function": lambda: desk(
        Place("Out", int),
        Transition("Go", listed, inline=True, binding_function=BindingFunctions.function(taking_one),
                   inputs=[Arcs.take("n", "In", list_of="all", at_least=1)],
                   outputs=[Arcs.output("out", "Out", at_most="any")]),
    ),
}


@pytest.mark.parametrize("make", HANDED.values(), ids=HANDED)
def test_a_function_that_changes_its_argument_leaves_the_nets_parameter_as_it_was(make):
    net = make()
    NestedNets.put(net, "In", [1, 2])
    asked(net)
    assert net.params == KEPT and list(net.place_named("Out").tokens) == [1, 2]


@pytest.mark.parametrize("function", [carrying, carrying_async], ids=["on a thread", "async"])
def test_a_transition_function_that_does_not_run_inline_is_handed_a_copy_too(function):
    net = desk(*passing(function=function, inline=False))
    NestedNets.put(net, "In", [1, 2])
    asyncio.run(Runner.run(RunContext(net=net)))
    assert net.params == KEPT and list(net.place_named("Out").tokens) == [1, 2]


def test_a_wait_between_tries_is_handed_a_copy_each_time_it_is_asked():
    asked_with: list[int] = []

    def wait(start: datetime.datetime, try_number: int, tags: list) -> datetime.datetime:
        spoil(tags)
        asked_with.append(try_number)
        return start

    def failing(n: int) -> int:
        raise ValueError("no")

    net = desk(
        *passing(function=failing, tries=3, wait_between_tries=Timings.wait_function(wait)), clock=Clock.simulated(NINE),
    )
    NestedNets.put(net, "In", [1])

    async def go() -> None:
        await NetOperations.fire(net)
        while net._live:
            await NetOperations.catch_up(net)
    asyncio.run(go())
    assert asked_with == [1, 2] and net.params == KEPT


def test_the_parameters_of_a_subnet_and_of_a_carried_net_are_handed_out_as_copies():
    inner, carried = desk(), desk()
    outer = NetOperations.build([SubnetPlace("Room", inner), Place("Bags", Net, [carried], nested=True)])
    for net in (outer.subnet("Room"), outer.place_named("Bags").tokens[0]):
        assert net is not None
        spoil(net.params["tags"])
        assert net.params == KEPT


def test_a_transition_function_that_changes_a_parameter_of_a_net_it_holds_changes_a_copy():
    def inspect(bag: Net) -> str:
        spoil(bag.params["tags"])
        return "seen"

    outer = NetOperations.build([
        Place("Bags", Net, [desk()], nested=True), Place("Notes", str),
        Transition("Inspect", inspect, inline=True, inputs=[Arcs.read("bag", "Bags")],
                   outputs=[Arcs.output("note", "Notes")]),
    ])
    [bag] = outer.place_named("Bags").tokens

    async def go() -> Any:
        return await NetOperations.fire(outer)
    asyncio.run(go())
    assert list(outer.place_named("Notes").tokens) == ["seen"], "a change to a copy is no error"
    assert bag.params == KEPT


# --- a value that needs no copy ------------------------------------------------------------------------------


class Colour(str, enum.Enum):
    RED = "red"


class Address(BaseModel):
    model_config = ConfigDict(frozen=True)

    host: str
    ports: tuple[int, ...] = ()


class Settings(BaseModel):
    hosts: list[str]


UNCHANGING = {
    "nothing": None, "true": True, "a whole number": 10**30, "a fraction": 2.5, "a string": "x" * 50,
    "a tuple": (10**30, "a", 2.5), "an instant": NINE, "a length": 90 * SECOND, "an enumeration": Colour.RED,
    "a frozen model": Address(host="a", ports=(1, 2)),
}


@pytest.mark.parametrize("value", UNCHANGING.values(), ids=UNCHANGING)
def test_a_value_that_cannot_change_is_handed_as_itself(value):
    net = NetOperations.build([Place("In", int)], params={"p": value})
    assert net.params["p"] is value and dict(net.params)["p"] is value
    NetParams.set(net, "p", value)
    assert net.params["p"] is value


@pytest.mark.parametrize("value", [[1], {"a": 1}, ([1],), Settings(hosts=["a"])], ids=["list", "dict", "a list in a tuple", "model"])
def test_a_value_that_can_change_is_copied_each_time(value):
    net = NetOperations.build([Place("In", int)], params={"p": type(value)() if type(value) is not Settings else value})
    kind = net._param_kinds["p"]
    NetParams.set(net, "p", value)
    first, second = net.params["p"], net.params["p"]
    assert first == second == value and kind[0] is type(value)
    assert first is not second and first is not value


def test_a_parameter_set_from_one_kind_of_value_to_the_other_is_copied_only_where_it_needs_it():
    net = NetOperations.build([Place("In", int)], params={"p": (1,)})
    listed, plain = ([1],), (2, 3)
    NetParams.set(net, "p", listed)
    assert net.params["p"][0] is not net.params["p"][0]
    NetParams.set(net, "p", plain)
    assert net.params["p"] is plain
    assert net.params._copied == set(), "a copy of it would be work for nothing"  # type: ignore[attr-defined]


class Awkward(BaseModel):
    """Data that a save keeps, whose copy raises."""

    hosts: list[str]

    def __deepcopy__(self, memo: Any = None) -> Any:
        raise RuntimeError("no copies")


def test_a_value_that_cannot_be_copied_is_refused_as_it_is_set():
    @petri_net(name="awkward desk")
    def make(p: Optional[Awkward] = None) -> Net:
        return NetOperations.build([Place("In", int)], params={"p": p}, record_events=True)

    net = make()
    with pytest.raises(ParamNotSerializableError, match="a value of type Awkward cannot be copied: RuntimeError: no copies") as refused:
        NetParams.set(net, "p", Awkward(hosts=[]))
    assert isinstance(refused.value.__cause__, RuntimeError)
    assert net.params["p"] is None and net.drain_events() == []
