"""A question changes no net.

The library calls a transition's guard, priority and binding function, a place's key
functions and a transition selector to decide what fires. While one of them runs, the library's own
functions refuse every change to every net with ``ReadOnlyError``: a put, a take,
setting a parameter, loading a marking. Whatever asked fails, also when the function
caught the error: a sequential step, a concurrent run, a put, or, for a key function
asked as a firing lands its token, the firing. Reading is not restricted, and once
the function has returned the program and the transition functions write as before. A
placement function, which runs with the transition function, is refused a change the same,
its firing failing as for a transition function that raised
(``test_a_placement_function_runs_with_its_transition_function``).

A guard is handed the tokens of its transition's arcs and the net's parameters,
never the net. Here ``Move``'s guard is handed the unit it moves, a net, and a guard
that must reach the net around it to ask for a change there closes over it, which
the rule forbids and nothing enforces."""

import asyncio
import io
from contextlib import redirect_stderr
from typing import Callable, Optional, Union

import pytest

from petritype import (
    Arcs,
    BindingFunction,
    BindingFunctions,
    Candidates,
    ControlSpec,
    Net,
    NetOperations,
    ExecutionMode,
    Filters,
    Guard,
    Guards,
    Transition,
    Place,
    Placement,
    NestedNets,
    NetJson,
    PetritypeError,
    Priorities,
    Priority,
    Query,
    ReadOnlyError,
    RunContext,
    Runner,
    Selector,
    Selectors,
    TransitionFailedError,
    apply_control,
    petri_net,
)
from petritype.core.keys import Keys
from petritype.core.net_components import NetParams
from petritype.runner.owner import Owner
from petritype.runner.registry import Registry
from firing_helpers import fire_and_land


def unit(exposed: bool = False) -> Net:
    """A net with one port, one private place and one parameter."""
    return NetOperations.build([
        Place("Orders In", str, ["standing order"], port=True),
        Place("Log", str),
    ], params={"speed": 1}, exposed=exposed)


def same(x):
    return x


def field(
    guard: Optional[Guard] = None,
    priority: Union[float, Priority] = 0,
    selector: Optional[Selector] = None,
    placement: Optional[Callable] = None,
    function: Callable = same,
    exposed: bool = False,
    binding: Optional[BindingFunction] = None,
) -> Net:
    """A net with one unit in ``Field`` and a transition ``Move`` that carries it
    to ``Done``, with the questions given."""
    net = NetOperations.build([
        Place("Field", Net, [unit(exposed)], nested=True, port=True),
        Place("Done", Net, nested=True),
        Transition(
            "Move", function, guard=guard, priority=priority, placement_function=placement, binding_function=binding,
            inputs=[Arcs.take("x", "Field", reaches=("Orders In",))],
            outputs=[Arcs.output("done", "Done")],
        ),
    ], params={"speed": 1}, exposed=exposed, transition_selector=selector)
    return net


def the_unit(net: Net) -> Net:
    return (net.place("Field").tokens or net.place("Done").tokens)[0]


def orders(net: Net) -> list[str]:
    return list(the_unit(net).place("Orders In").tokens)


async def step(net: Net) -> None:
    await fire_and_land(net, times=1)


async def run_concurrently(net: Net) -> None:
    await asyncio.wait_for(
        Runner.run_to_completion(RunContext(net=net, mode=ExecutionMode.CONCURRENT)), timeout=5.0,
    )


def closing_over_the_field(question: Callable[[Net, Net], bool]) -> Net:
    """``field`` whose guard, handed the unit ``x``, answers ``question(field, unit)``:
    it closes over the field to reach it."""
    def asks(x: Net) -> bool:
        return question(net, x)

    net = field(guard=Guards.function(asks))
    return net


# Each takes the field and the unit the guard is handed, and asks to change a net.
WRITES = {
    "a put at a port": lambda net, x: NestedNets.put(x, "Orders In", ["new"]),
    "a take at a port": lambda net, x: NestedNets.take(x, "Orders In"),
    "a put into its own net": lambda net, x: NestedNets.put(net, "Field", [unit()]),
    "a parameter of its own net": lambda net, x: NetParams.set(net, "speed", 9),
    "a parameter of a net inside": lambda net, x: NestedNets.set_param(x, "speed", 9),
    "loading a marking": lambda net, x: NetJson.import_marking(net, NetJson.export_marking(net)),
}


def unchanged(net: Net) -> bool:
    return (
        orders(net) == ["standing order"] and net.params == {"speed": 1}
        and the_unit(net).params == {"speed": 1} and len(net.place("Field").tokens) == 1
    )


class TestAGuardChangesNoNet:
    @pytest.mark.asyncio
    @pytest.mark.parametrize("write", WRITES)
    async def test_a_sequential_step_fails_and_nothing_is_changed(self, write):
        def writes(net: Net, x: Net) -> bool:
            WRITES[write](net, x)
            return True

        net = closing_over_the_field(writes)
        with pytest.raises(ReadOnlyError) as raised:
            await step(net)
        assert raised.value.asked == "the guard of transition 'Move'"
        assert "guard of transition 'Move'" in str(raised.value) \
            and "Make the change in a transition function" in str(raised.value)
        assert isinstance(raised.value, PetritypeError) and isinstance(raised.value, RuntimeError)
        assert unchanged(net)

    @pytest.mark.asyncio
    @pytest.mark.parametrize("write", WRITES)
    async def test_a_concurrent_run_fails_and_nothing_is_changed(self, write):
        def writes(net: Net, x: Net) -> bool:
            WRITES[write](net, x)
            return True

        net = closing_over_the_field(writes)
        with pytest.raises(ReadOnlyError):
            await run_concurrently(net)
        assert unchanged(net)

    @pytest.mark.asyncio
    @pytest.mark.parametrize("run", [step, run_concurrently])
    async def test_a_guard_that_catches_the_refusal_fails_all_the_same(self, run):
        def puts(x: Net) -> bool:
            try:
                NestedNets.put(x, "Orders In", ["new"])
            except ReadOnlyError:
                pass
            return True

        net = field(guard=Guards.function(puts))
        with pytest.raises(ReadOnlyError):
            await run(net)
        assert unchanged(net)

    @pytest.mark.asyncio
    @pytest.mark.parametrize("run", [step, run_concurrently])
    async def test_a_guard_presses_no_control(self, run):
        """A control is the net's own, so its command lands at any place; a guard
        that presses one is refused all the same."""
        add = ControlSpec.inject("Done", lambda _pressed: unit(), "Add")

        def presses(net: Net, x: Net) -> bool:
            ctx = RunContext(net=net, inbox=asyncio.Queue(), strict=True)
            try:
                apply_control(ctx, add, None)
                Runner.drain_inbox(ctx)
            except PetritypeError:
                pass
            return True

        net = closing_over_the_field(presses)
        with pytest.raises(ReadOnlyError):
            await run(net)
        assert unchanged(net) and net.place("Done").tokens == []

    @pytest.mark.asyncio
    async def test_a_net_declared_exposed_is_no_exception(self):
        def puts(x: Net) -> bool:
            NestedNets.put(x, "Log", ["new"])
            return True

        net = field(guard=Guards.function(puts), exposed=True)
        with pytest.raises(ReadOnlyError) as raised:
            await step(net)
        assert raised.value.act == "a put at place 'Log'"
        assert the_unit(net).place("Log").tokens == []

    @pytest.mark.asyncio
    async def test_a_net_the_guard_built_itself_is_no_exception(self):
        def builds(x: Net) -> bool:
            NestedNets.put(unit(), "Orders In", ["new"])
            return True

        with pytest.raises(ReadOnlyError):
            await step(field(guard=Guards.function(builds)))

    @pytest.mark.asyncio
    async def test_a_guard_reads_whatever_it_likes(self):
        """The unit it is handed is a net: its places, its parameters, whether it can
        fire and a query of it."""
        def reads(x: Net) -> bool:
            return (
                x.place("Orders In").tokens == ["standing order"] and x.params["speed"] == 1
                and not NestedNets.can_fire(x) and len(Query.matches(x)) == 1
            )

        net = field(guard=Guards.function(reads))
        await step(net)
        assert len(net.place("Done").tokens) == 1

    @pytest.mark.asyncio
    async def test_once_the_guard_has_returned_the_program_and_the_transition_function_write_as_before(self):
        def puts(x: Net) -> bool:
            try:
                NestedNets.put(x, "Orders In", ["from the guard"])
            except ReadOnlyError:
                return False
            return True

        def passes(x: Net) -> bool:
            return True

        def function(x: Net) -> Net:
            NestedNets.put(x, "Orders In", ["from the transition function"])
            return x

        # Declared exposed, so that the program reaches the unit's port: an encapsulated field
        # would shield it.
        refused = field(guard=Guards.function(puts), exposed=True)
        with pytest.raises(ReadOnlyError):
            await step(refused)
        NestedNets.put(the_unit(refused), "Orders In", ["from the program"])
        assert orders(refused) == ["standing order", "from the program"]

        net = field(guard=Guards.function(passes), function=function)
        await step(net)
        assert orders(net) == ["standing order", "from the transition function"]


class TestTheOtherQuestionsChangeNoNet:
    @pytest.mark.asyncio
    @pytest.mark.parametrize("run", [step, run_concurrently])
    async def test_a_priority(self, run):
        def priority(x):
            NestedNets.put(x, "Orders In", ["new"])
            return 1.0

        net = field(priority=Priorities.function(priority))
        with pytest.raises(ReadOnlyError) as raised:
            await run(net)
        assert raised.value.asked == "the priority of transition 'Move'"
        assert unchanged(net)

    @pytest.mark.asyncio
    @pytest.mark.parametrize("run", [step, run_concurrently])
    async def test_a_binding_function(self, run):
        def binding(x: Candidates[Net]) -> Optional[dict[str, list[Net]]]:
            NestedNets.put(x[0], "Orders In", ["new"])
            return {"x": list(x)}

        net = field(binding=BindingFunctions.function(binding))
        with pytest.raises(ReadOnlyError) as raised:
            await run(net)
        assert raised.value.asked == "the binding function of transition 'Move'"
        assert unchanged(net)

    @pytest.mark.asyncio
    @pytest.mark.parametrize("run", [step, run_concurrently])
    async def test_a_selector_of_the_nets_own(self, run):
        def selector(names):
            NestedNets.put(the_unit(net), "Orders In", ["new"])
            return names[0]

        net = field(selector=Selectors.function(selector))
        with pytest.raises(ReadOnlyError) as raised:
            await run(net)
        assert raised.value.asked == "the transition selector"
        assert unchanged(net)

    @pytest.mark.asyncio
    async def test_a_selector_setting_the_parameter_it_is_handed(self):
        """A selector is handed a parameter's value, and setting it is refused as any
        change is."""
        def selector(names, speed):
            NetParams.set(net, "speed", speed + 8)
            return names[0]

        net = field(selector=Selectors.function(selector))
        with pytest.raises(ReadOnlyError):
            await fire_and_land(net, times=1)
        assert unchanged(net)

    @pytest.mark.asyncio
    @pytest.mark.parametrize("catches", [False, True])
    async def test_a_placement_function_fails_its_firing(self, catches):
        def placement(result):
            try:
                NestedNets.put(result, "Orders In", ["new"])
            except ReadOnlyError:
                if not catches:
                    raise
            return Placement([("done", result)])

        net = field(placement=placement)
        with pytest.raises(TransitionFailedError) as raised:
            await step(net)
        assert isinstance(raised.value.__cause__, ReadOnlyError)
        assert raised.value.__cause__.asked == "the placement function of transition 'Move'"
        assert net.place("Done").tokens == []

    @staticmethod
    def shelf(target: Net, catches: bool = False) -> Net:
        """A net whose places derive a key by a function that, once the net is
        built, puts a token into ``target``, and a transition that takes by that key
        from ``Shelf`` and lands what it took in ``Out``, which works out its keys.
        While the place is built the function writes nothing, since a key function
        that raises refuses the tokens it is asked of."""
        built: list[bool] = []

        def kind(token: str) -> str:
            if built:
                try:
                    NestedNets.put(target, "Orders In", [token])
                except ReadOnlyError:
                    if not catches:
                        raise
            return token[0]

        net = NetOperations.build([
            Place("Shelf", str, ["apple", "bread"], keys={"kind": kind}, port=True),
            Place("Out", str, keys={"kind": kind}),
            Transition(
                "Pick", same,
                inputs=[Arcs.take("x", "Shelf", filter=Filters.equal("kind", "b"))],
                outputs=[Arcs.output("out", "Out")],
            ),
        ])
        built.append(True)
        return net

    @pytest.mark.asyncio
    @pytest.mark.reads_outside_its_token
    @pytest.mark.parametrize("run", [step, run_concurrently])
    @pytest.mark.parametrize("catches", [False, True])
    async def test_a_key_function_asked_as_a_firing_lands_its_token_fails_the_firing(self, run, catches):
        """The keyed arc reads the keys its tokens landed with, asking nothing."""
        target = unit()
        net = self.shelf(target, catches)
        with pytest.raises(TransitionFailedError) as raised:
            await run(net)
        assert isinstance(raised.value.__cause__, ReadOnlyError)
        assert raised.value.__cause__.asked == "a key function of place 'Out'"
        assert target.place("Orders In").tokens == ["standing order"]
        assert net.place("Shelf").tokens == ["apple", "bread"]
        assert net.place("Out").tokens == []

    @pytest.mark.parametrize("catches", [False, True])
    def test_a_key_function_asked_as_a_token_is_put(self, catches):
        target = unit()
        net = self.shelf(target, catches)
        with pytest.raises(ReadOnlyError) as raised:
            NestedNets.put(net, "Shelf", ["cherry"])
        assert raised.value.asked == "a key function of place 'Shelf'"
        assert net.place("Shelf").tokens == ["apple", "bread"]
        assert target.place("Orders In").tokens == ["standing order"]

    @pytest.mark.reads_outside_its_token
    @pytest.mark.parametrize("catches", [False, True])
    def test_a_query_reads_the_keys_its_tokens_landed_with_and_asks_no_key_function(self, catches):
        target = unit()
        net = self.shelf(target, catches)
        assert [match.token for match in Query.matches(net, Filters.equal("kind", "a"))] == ["apple"]
        assert Query.distinct(net, "kind") == ["a", "b"]
        assert target.place("Orders In").tokens == ["standing order"]

    @pytest.mark.asyncio
    async def test_a_guard_that_catches_what_a_key_function_it_asked_was_refused_fails_too(self):
        """The guard closes over another net, ``shelf``, and works out a key of one
        of its tokens afresh (``Keys.of``)."""
        target = unit()
        shelf = self.shelf(target)

        def asks(x: Net) -> bool:
            try:
                Keys.of(shelf.place("Shelf"), "apple")
            except ReadOnlyError:
                pass
            return True

        with pytest.raises(ReadOnlyError) as raised:
            await step(field(guard=Guards.function(asks)))
        assert raised.value.asked == "a key function of place 'Shelf'"

    @pytest.mark.asyncio
    async def test_a_transition_function_that_catches_what_a_key_function_it_asked_was_refused_fails_its_firing(self):
        target = unit()
        shelf = self.shelf(target)

        def function(x: Net) -> Net:
            try:
                Keys.of(shelf.place("Shelf"), "apple")
            except ReadOnlyError:
                pass
            return x

        net = field(function=function)
        with pytest.raises(TransitionFailedError) as raised:
            await step(net)
        assert isinstance(raised.value.__cause__, ReadOnlyError)
        assert target.place("Orders In").tokens == ["standing order"]


def guarded_by_a_writer(x: Net) -> bool:
    NestedNets.put(x, "Orders In", ["new"])
    return True


@petri_net(name="writing-guard", description="A net whose guard asks to change a net")
def writing_guard() -> Net:
    return field(guard=Guards.function(guarded_by_a_writer))


class TestTheProtocolRunner:
    @pytest.mark.asyncio
    async def test_the_refusal_is_an_error_that_the_step_answers_and_nothing_fires(self):
        """As any guard that raises (PROTOCOL.md §5.2): the state shows the
        transition not enabled, and the step is answered ``net_function_failed``, an
        error before launch, naming the refusal."""
        owner = Owner(Registry.from_factories([writing_guard]))
        said = io.StringIO()
        with redirect_stderr(said):
            loaded = await owner.handle({"id": "1", "method": "load", "params": {"net": "writing-guard"}})
            state = await owner.handle({"id": "2", "method": "get_state", "params": {}})
            stepped = await owner.handle({"id": "3", "method": "step", "params": {}})
        assert "result" in loaded.lines[-1]
        assert state.lines[-1]["result"]["transitions"]["Move"]["enabled"] is False
        [answer] = stepped.lines
        assert answer["error"]["code"] == "net_function_failed"
        assert "ReadOnlyError: a put at place 'Orders In'" in answer["error"]["message"]
        assert "the guard of transition 'Move'" in answer["error"]["message"]
        assert said.getvalue() == ""
