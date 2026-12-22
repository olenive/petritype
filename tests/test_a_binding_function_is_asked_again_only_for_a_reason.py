"""A net keeps a binding function's answer with its transition's, and asks the
function again only where what it reads changes (``rules/nets-and-tokens.md`` 13,
14; ``KeptAnswers``): a token arriving in or leaving a place whose level it is
handed, an output arc's place without a capacity among them; a parameter it names;
and a firing that took from a place without a capacity whose level it reads,
landing, through a port too. A change it does not read asks it nothing, and one
whose transition reads external state is asked again in each piece of work. A timed
transition's delay runs while its answer gives a binding."""

import datetime
from typing import Optional

import pytest

from petritype import (
    Arcs, BindingFunctions, Candidates, Clock, Level, NestedNets, Net, NetOperations, Place, Port, SubnetPlace,
    Timings, Transition, TransitionStatuses,
)
from petritype.core.net_components import NetParams

pytestmark = pytest.mark.asyncio

NINE = datetime.datetime(2026, 12, 22, 9, 0, tzinfo=datetime.timezone.utc)


def keep(xs: list[int]) -> int:
    return len(xs)


def hold(x: int) -> int:
    return x


def enabled(net: Net, name: str) -> bool:
    return TransitionStatuses.of_net(net)[name].enabling.enabled


class TestWhatItReads:
    @pytest.mark.counts_calls
    async def test_a_token_arriving_in_an_output_place_without_a_capacity_asks_it_again(self):
        asked: list[int] = []

        def until_two(xs: Candidates[int], count: Level) -> Optional[dict[str, list[int]]]:
            asked.append(count.amount)
            return {"xs": list(xs)[:1]} if count.amount < 2 else None

        net = NetOperations.build([
            Place("Stock", int, [1, 2, 3]), Place("Out", int), Place("Other", int),
            Transition("Take", keep, inline=True, binding_function=BindingFunctions.function(until_two),
                       inputs=[Arcs.take("xs", "Stock", list_of="all")], outputs=[Arcs.output("count", "Out")]),
        ], exposed=True)
        assert enabled(net, "Take") and asked == [0]
        NestedNets.put(net, "Other", [9])
        assert enabled(net, "Take") and asked == [0], "a place it does not read asks it nothing"
        NestedNets.put(net, "Out", [7, 8])
        assert not enabled(net, "Take") and asked == [0, 2]
        assert not enabled(net, "Take") and asked == [0, 2], "kept until what it reads changes"

    @pytest.mark.counts_calls
    async def test_a_parameter_it_names_set_asks_it_again(self):
        asked: list[int] = []

        def up_to(xs: Candidates[int], most: int) -> dict[str, list[int]]:
            asked.append(most)
            return {"xs": list(xs)[:most]}

        net = NetOperations.build([
            Place("Stock", int, [1, 2, 3]), Place("Out", int),
            Transition("Take", keep, inline=True, binding_function=BindingFunctions.function(up_to),
                       inputs=[Arcs.take("xs", "Stock", list_of="all")], outputs=[Arcs.output("count", "Out")]),
        ], params={"most": 1, "other": 0})
        enabled(net, "Take")
        NetParams.set(net, "other", 5)
        enabled(net, "Take")
        assert asked == [1], "a parameter it does not name asks it nothing"
        NetParams.set(net, "most", 2)
        enabled(net, "Take")
        assert asked == [1, 2]
        await NetOperations.fire(net)
        assert list(net.place("Out").tokens) == [2]

    async def test_a_firing_that_took_from_a_place_it_reads_landing_asks_it_again(self):
        asked: list[int] = []

        def while_none_out(xs: Candidates[int]) -> Optional[dict[str, list[int]]]:
            asked.append(xs.level.out)
            return {"xs": []} if xs.level.out == 0 else None

        net = NetOperations.build([
            Place("Stock", int, [1, 2, 3]), Place("Out", int), Place("Held", int),
            Transition("Hold", hold, inline=True, waits_for_launch=True, inputs=[Arcs.take("x", "Stock")],
                       outputs=[Arcs.output("x", "Held")]),
            Transition("Take", keep, inline=True, binding_function=BindingFunctions.function(while_none_out),
                       inputs=[Arcs.take("xs", "Stock", list_of="all")], outputs=[Arcs.output("count", "Out")]),
        ])
        held = await NetOperations.fire(net, "Hold")
        assert held is not None
        assert not enabled(net, "Take") and asked == [1], "the fire by name asked nothing of Take, no higher"
        await NetOperations.launch(net, firing=held.id)
        assert list(net.place("Held").tokens) == [1], "landed"
        assert enabled(net, "Take") and asked == [1, 0], "its token is out no longer"

    async def test_a_firing_of_the_net_around_that_took_from_a_port_landing_asks_it_again(self):
        asked: list[int] = []

        def while_none_out(xs: Candidates[int]) -> Optional[dict[str, list[int]]]:
            asked.append(xs.level.out)
            return {"xs": []} if xs.level.out == 0 else None

        inner = NetOperations.build([
            Place("Bay", int, [1, 2], port=True), Place("Out", int),
            Transition("Take", keep, inline=True, binding_function=BindingFunctions.function(while_none_out),
                       inputs=[Arcs.take("xs", "Bay", list_of="all")], outputs=[Arcs.output("count", "Out")]),
        ], template="Garage")
        outer = NetOperations.build([
            SubnetPlace("Garage", inner), Place("Held", int),
            Transition("Hold", hold, inline=True, waits_for_launch=True, inputs=[Arcs.take("x", Port("Garage", "Bay"))],
                       outputs=[Arcs.output("x", "Held")]),
        ])
        assert enabled(inner, "Take") and asked == [0]
        held = await NetOperations.fire(outer, "Hold")
        assert held is not None
        assert not enabled(inner, "Take") and asked == [0, 1]
        await NetOperations.launch(outer, firing=held.id)
        assert enabled(inner, "Take") and asked == [0, 1, 0]

    async def test_a_firing_inside_that_took_from_a_port_the_net_around_reads_landing_asks_it_again(self):
        asked: list[int] = []

        def while_none_out(xs: Candidates[int]) -> Optional[dict[str, list[int]]]:
            asked.append(xs.level.out)
            return {"xs": []} if xs.level.out == 0 else None

        inner = NetOperations.build([
            Place("Bay", int, [1, 2], port=True), Place("Held", int),
            Transition("Hold", hold, inline=True, waits_for_launch=True, inputs=[Arcs.take("x", "Bay")],
                       outputs=[Arcs.output("x", "Held")]),
        ], template="Garage")
        assert TransitionStatuses.of_net(inner)["Hold"].enabling.enabled, "its index is worked out before"
        outer = NetOperations.build([
            SubnetPlace("Garage", inner), Place("Out", int),
            Transition("Take", keep, inline=True, binding_function=BindingFunctions.function(while_none_out),
                       inputs=[Arcs.take("xs", Port("Garage", "Bay"), list_of="all")],
                       outputs=[Arcs.output("count", "Out")]),
        ])
        assert enabled(outer, "Take") and asked == [0]
        held = await NetOperations.fire(inner, "Hold")
        assert held is not None
        assert not enabled(outer, "Take") and asked == [0, 1]
        await NetOperations.launch(inner, firing=held.id)
        assert enabled(outer, "Take") and asked == [0, 1, 0]

    @pytest.mark.counts_calls
    async def test_a_landing_that_changes_no_level_it_reads_asks_it_nothing(self):
        asked: list[int] = []

        def every(xs: Candidates[int]) -> dict[str, list[int]]:
            asked.append(len(xs))
            return {"xs": []}

        net = NetOperations.build([
            Place("Stock", int, [1, 2]), Place("Elsewhere", int, [5]), Place("Out", int), Place("Held", int),
            Transition("Hold", hold, inline=True, waits_for_launch=True, inputs=[Arcs.take("x", "Elsewhere")],
                       outputs=[Arcs.output("x", "Held")]),
            Transition("Take", keep, inline=True, binding_function=BindingFunctions.function(every),
                       inputs=[Arcs.take("xs", "Stock", list_of="all")], outputs=[Arcs.output("count", "Out")]),
        ])
        held = await NetOperations.fire(net, "Hold")
        assert held is not None
        enabled(net, "Take")
        await NetOperations.launch(net, firing=held.id)
        enabled(net, "Take")
        assert asked == [2]


class TestATimedTransition:
    async def test_its_delay_runs_while_its_answer_gives_a_binding(self):
        def when_open(xs: Candidates[int], open: bool) -> Optional[dict[str, list[int]]]:
            return {"xs": list(xs)} if open else None

        net = NetOperations.build([
            Place("Stock", int, [1]), Place("Out", int),
            Transition("Take", keep, inline=True, timing=Timings.after(datetime.timedelta(seconds=10)),
                       binding_function=BindingFunctions.function(when_open),
                       inputs=[Arcs.take("xs", "Stock", list_of="all")], outputs=[Arcs.output("count", "Out")]),
        ], params={"open": False}, clock=Clock.simulated(NINE))
        told = TransitionStatuses.of(net, "Take")
        assert (told.enabling.enabled, told.enabled_since, told.due) == (False, None, None)
        NetOperations.advance(net, by=datetime.timedelta(seconds=5))
        NetParams.set(net, "open", True)
        told = TransitionStatuses.of(net, "Take")
        later = NINE + datetime.timedelta(seconds=5)
        assert (told.enabling.enabled, told.enabled_since, told.due) == (
            True, later, later + datetime.timedelta(seconds=10),
        )
