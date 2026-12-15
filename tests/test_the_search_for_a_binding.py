"""The search for a binding.

A transition is enabled exactly when a binding exists: a choice of tokens for
every input arc that the arcs' filters accept. Arcs are tried in declaration
order, each arc's candidates oldest first, a weight's sets of that many in order
of age, and the first whole choice that passes is the binding. Arcs that share a
place go back: a token an earlier arc chose is no candidate for a later one, and
when a later arc finds none the earlier arc tries its next candidate. A launch
fires the binding the search found, in every execution mode."""

import asyncio

import pytest
from pydantic import BaseModel

from petritype import Arcs, Counts, Net, NetCheck, NetOperations, Place, Transition, petri_net
from petritype.core.filters import Filters
from petritype.runner.owner import Owner
from petritype.runner.registry import Registry
from petritype.runtime import ExecutionMode, Fire, RunContext, Runner
from firing_helpers import fire_and_land, land_in_flight


class Worker(BaseModel):
    name: str
    electrician: bool
    supervisor: bool


ELECTRICIAN = Filters.equal("electrician", True)
SUPERVISOR = Filters.equal("supervisor", True)


def crew(electrician: Worker, supervisor: Worker) -> str:
    return f"{electrician.name} with {supervisor.name}"


def staff(*workers: Worker) -> Net:
    """An electrician and a supervisor taken from one place, the electrician's arc
    declared first."""
    return NetOperations.build([
        Place("Staff", Worker, list(workers), keys=("electrician", "supervisor")),
        Place("Crews", str),
        Transition(
            "Form Crew", crew,
            inputs=[
                Arcs.take("electrician", "Staff", filter=ELECTRICIAN),
                Arcs.take("supervisor", "Staff", filter=SUPERVISOR),
            ],
            outputs=[Arcs.output("crew", "Crews")],
        ),
    ])


# Both an electrician and a supervisor, and older; then an electrician alone.
ADA = Worker(name="Ada", electrician=True, supervisor=True)
BRAM = Worker(name="Bram", electrician=True, supervisor=False)


def enabled(net: Net, name: str) -> bool:
    places, incoming, reads = NetOperations.maps(net)
    transition = net.transition_named(name)
    assert transition is not None
    return NetCheck.transition_is_enabled(transition, net, incoming, places, reads)


def tokens(net: Net, place: str) -> list:
    return list(net.place(place).tokens)


class TestArcsSharingAPlace:

    def test_a_later_arc_that_finds_no_token_sends_the_search_back(self):
        """Greedy, the electrician's arc would take Ada, the oldest, and the
        supervisor's arc find nobody; the search gives the electrician's arc Bram."""
        net = staff(ADA, BRAM)
        assert enabled(net, "Form Crew")
        asyncio.run(fire_and_land(net, times=None))
        assert tokens(net, "Crews") == ["Bram with Ada"] and tokens(net, "Staff") == []

    def test_the_oldest_whole_choice_is_the_binding(self):
        """With a choice, the electrician's arc takes the oldest that leaves a
        supervisor: Ada, the oldest, and Cleo, the next supervisor."""
        cleo = Worker(name="Cleo", electrician=False, supervisor=True)
        net = staff(ADA, BRAM, cleo)
        asyncio.run(fire_and_land(net, times=1))
        assert tokens(net, "Crews") == ["Ada with Cleo"] and tokens(net, "Staff") == [BRAM]

    def test_no_binding_takes_nothing(self):
        net = staff(BRAM, Worker(name="Dev", electrician=True, supervisor=False))
        assert not enabled(net, "Form Crew")
        fired = asyncio.run(fire_and_land(net, times=None))
        assert fired == 0 and len(tokens(net, "Staff")) == 2

    def test_a_weight_tries_its_sets_in_order_of_age(self):
        """Two electricians and then a supervisor from one place. The sets of two go
        (Ada, Bram), (Ada, Dev), (Bram, Dev), and only the last leaves Ada, the one
        supervisor, to the second arc."""

        def pair(electricians: list[Worker], supervisor: Worker) -> str:
            return f"{'+'.join(worker.name for worker in electricians)} under {supervisor.name}"

        dev = Worker(name="Dev", electrician=True, supervisor=False)
        net = NetOperations.build([
            Place("Staff", Worker, [ADA, BRAM, dev], keys=("electrician", "supervisor")),
            Place("Crews", str),
            Transition(
                "Form Crew", pair,
                inputs=[
                    Arcs.take("electricians", "Staff", list_of=2, filter=ELECTRICIAN),
                    Arcs.take("supervisor", "Staff", filter=SUPERVISOR),
                ],
                outputs=[Arcs.output("crew", "Crews")],
            ),
        ])
        asyncio.run(fire_and_land(net, times=1))
        assert tokens(net, "Crews") == ["Bram+Dev under Ada"]

    def test_the_search_goes_back_past_an_arc_that_has_no_bearing(self):
        """A third arc on its own place takes nothing either arc on Staff wants, and
        the search over Staff still finds Bram and Ada."""

        def three(electrician: Worker, supervisor: Worker, van: str) -> str:
            return f"{electrician.name} with {supervisor.name} in {van}"

        net = NetOperations.build([
            Place("Staff", Worker, [ADA, BRAM], keys=("electrician", "supervisor")),
            Place("Vans", str, ["van 1"]),
            Place("Crews", str),
            Transition(
                "Form Crew", three,
                inputs=[
                    Arcs.take("electrician", "Staff", filter=ELECTRICIAN),
                    Arcs.take("van", "Vans"),
                    Arcs.take("supervisor", "Staff", filter=SUPERVISOR),
                ],
                outputs=[Arcs.output("crew", "Crews")],
            ),
        ])
        asyncio.run(fire_and_land(net, times=1))
        assert tokens(net, "Crews") == ["Bram with Ada in van 1"]


# --- every execution mode -------------------------------------------------------------------------


@petri_net(name="electricians", description="An electrician and a supervisor make a crew")
def electricians() -> Net:
    return staff(ADA, BRAM)


class TestEveryMode:

    @pytest.mark.parametrize("mode", [ExecutionMode.SEQUENTIAL, ExecutionMode.CONCURRENT])
    def test_the_runner_fires_the_binding_the_search_found(self, mode):
        net = staff(ADA, BRAM)
        summary = asyncio.run(Runner.run(RunContext(net=net, mode=mode)))
        assert summary.transition_counts == {"Form Crew": Counts(reserved=1, launched=1, landed=1)}
        assert tokens(net, "Crews") == ["Bram with Ada"]

    def test_a_fire_command_fires_it(self):
        net = staff(ADA, BRAM)
        ctx = RunContext(net=net, mode=ExecutionMode.CONCURRENT, inbox=asyncio.Queue())
        ctx.inbox.put_nowait(Fire("Form Crew"))
        assert Runner.drain_inbox(ctx) == 1
        asyncio.run(land_in_flight(net))
        assert tokens(net, "Crews") == ["Bram with Ada"]

    @pytest.mark.asyncio
    async def test_the_protocol_runner_shows_it_enabled_and_fires_it(self):
        owner = Owner(Registry.from_factories([electricians]))
        sent = []

        async def send(method: str, params=None) -> list[dict]:
            sent.append(method)
            out = await owner.handle({"id": str(len(sent)), "method": method, "params": params or {}})
            lines = list(out.lines)
            queue = list(out.launches)
            while queue:
                out = await owner.completed(await queue.pop(0).coroutine)
                lines.extend(out.lines)
                queue.extend(out.launches)
            return lines

        await send("load", {"net": "electricians"})
        state = (await send("get_state"))[-1]["result"]
        assert state["transitions"]["Form Crew"]["enabled"] is True
        lines = await send("fire", {"wait": True})
        launched = next(line["params"] for line in lines if line.get("method") == "launched")
        ada, bram = "1", "2"  # token ids, in the order the place was seeded
        assert launched["firing"] == 1 and launched["transition"] == "Form Crew"
        assert launched["tokens"] == [
            {"arc": "electrician", "place": "Staff", "id": bram, "does": "take"},
            {"arc": "supervisor", "place": "Staff", "id": ada, "does": "take"},
        ], "each arc's token, in the order the arcs are declared"
        assert lines[-1]["result"]["firings"][0]["status"] == "landed"
