"""A transition function changes no net of the tree its own net is in, but a net a
token its firing took carries, where what it writes lands with the firing
(``EncapsulatedNets.ensure_may_change``). The tree is the net the firing is in,
every net around it and every net inside any of those: two nets are in one tree when
they have one outermost net (``Containment.outermost``). A transition function on a
thread, an async one and an inline one alike: every change it asks of such a net is
refused with ``ReadOnlyError`` naming the net and its transition, nothing changes, no
event but its firing's own is told, and the firing fails with that error, kind
``transition_function``, its tokens back, also when the function caught it. A
transition function whose firing another launched is held to that one's tree too.

A net in a tree of its own is the program's business: a net the transition function
built, which it fills and runs to the end, and a net no place holds, such as one the
program took out of the tree."""

import asyncio
import threading
from typing import Any, Callable, Optional

import pytest

from petritype import ControlSpec, Firing, FiringOutcome, PassOn
from petritype.core.net_components import (
    Arcs,
    Net,
    NetOperations,
    NestedNets,
    Place,
    ReadOnlyError,
    SubnetPlace,
    Transition,
    default_transition_selector,
)
from petritype.core.serialisation import NetJson
from petritype.runtime import (
    Extend, Fire, Remove, Replace, RunContext, Runner, SetParam, SetTokens, SwitchOff, apply_control,
)
from saved_form_helpers import saved_form

KINDS = ["thread", "async", "inline"]


def first_step(coroutine: Any) -> None:
    """Run ``coroutine`` up to where it first waits: a refusal comes before that, so a
    transition function of any kind meets it without a loop of its own."""
    try:
        coroutine.send(None)
    except StopIteration:
        pass
    finally:
        coroutine.close()


def drive(coroutine: Any) -> Any:
    """Run ``coroutine``, which never waits, to its end, and hand back what it returns."""
    try:
        coroutine.send(None)
    except StopIteration as done:
        return done.value
    coroutine.close()
    raise AssertionError("the coroutine waited")


def function_of(kind: str, attempt: Callable[[], None]) -> tuple[Callable, bool]:
    """A transition function of ``kind`` that makes its ``attempt`` and passes
    its token on, and whether it is inline."""
    if kind == "async":
        async def meddle_async(a: int) -> int:
            attempt()
            return a
        return meddle_async, False

    def meddle(a: int) -> int:
        attempt()
        return a
    return meddle, kind == "inline"


def spares(template: str, *nodes: Any) -> Net:
    """An exposed net with a place ``Spare`` holding one token, a parameter ``speed`` and
    a transition ``Idle`` that never fires, beside ``nodes``."""
    return NetOperations.build([
        Place("Spare", int, [7]), Place("Never", int), *nodes,
        Transition("Idle", lambda x: x, inputs=[Arcs.take("x", "Never")], outputs=[Arcs.output("x", "Never")]),
    ], params={"speed": 1}, template=template, exposed=True)


# The id of the token in ``Spare`` in every net of the tree, which the program reads
# before the firing: a transition function reads no net of its tree.
SPARE = 1


class Tree:
    """The tree a transition function meddles in: ``world`` holds ``room``, the net its
    transition ``Meddle`` is in, and ``sibling`` in its place ``Rooms``, and ``annex``
    in its subnet place ``Annex``. Every net is exposed, so the program could make each
    change here; ``told`` is every event of the tree, by kind."""

    def __init__(self, kind: str, attempt: Callable[["Tree"], None]) -> None:
        self.met: list[Optional[ReadOnlyError]] = []

        def attempting() -> None:
            try:
                attempt(self)
            except ReadOnlyError as refusal:
                self.met.append(refusal)
            else:
                self.met.append(None)

        function, inline = function_of(kind, attempting)
        self.room = spares(
            "Room", Place("In", int, [1]), Place("Out", int),
            Transition("Meddle", function, inline=inline, inputs=[Arcs.take("a", "In")],
                       outputs=[Arcs.output("a", "Out")]),
        )
        self.sibling = spares("Sibling")
        self.annex = spares("Annex")
        self.world = spares(
            "World", Place("Rooms", Net, [self.room, self.sibling], nested=True), SubnetPlace("Annex", self.annex),
        )
        self.told: list[str] = []
        NetOperations.observe(self.world, lambda event, _path, _net: self.told.append(type(event).__name__))
        assert all(net.place("Spare").token_ids == (SPARE,) for net in self.nets().values())

    def nets(self) -> dict[str, Net]:
        return {"room": self.room, "world": self.world, "sibling": self.sibling, "annex": self.annex}

    def state(self) -> dict[str, tuple]:
        """What a change would change in each net of the tree."""
        return {
            name: (
                {place.name: place.token_ids for place in net.places if isinstance(place, Place)},
                dict(net.params), net.switched_off, net.record_events,
            )
            for name, net in self.nets().items()
        }

    def fire(self) -> FiringOutcome:
        """The program's deep step of the world, which fires ``Meddle``, landed."""
        async def go() -> Optional[Firing]:
            return await NetOperations.fire(self.world, wait=True)
        firing = asyncio.run(go())
        assert firing is not None and firing.transition == "Meddle"
        assert firing.outcome is not None
        return firing.outcome


def commanded(net: Net, command: Any) -> int:
    """``command`` applied to ``net`` by the runtime, as a program drains its input."""
    ctx = RunContext(net=net, inbox=asyncio.Queue())
    assert ctx.inbox is not None
    ctx.inbox.put_nowait(command)
    return Runner.drain_inbox(ctx)


def scope(net: Net) -> None:
    with NestedNets.subnet_scope(net, "Annex"):
        pass


BUTTON = ControlSpec(node="Spare", kind="button", label="Add", to_command=lambda value: Extend("Spare", [8]))

# Every change a transition function asks of a net of its tree, by name, with the nets it is
# asked of: a catch-up and a cancellation change a net only where a firing is in flight, the
# transition function's own in the room, and only the world has a subnet place.
EVERY_NET = ("room", "world", "sibling", "annex")
ACTS: dict[str, tuple[Callable[[Net], Any], tuple[str, ...]]] = {
    "put": (lambda net: NestedNets.put(net, "Spare", [8]), EVERY_NET),
    "take": (lambda net: NestedNets.take(net, "Spare"), EVERY_NET),
    "remove": (lambda net: NestedNets.remove(net, "Spare", SPARE), EVERY_NET),
    "replace": (lambda net: NestedNets.replace(net, "Spare", SPARE, 9), EVERY_NET),
    "set_param": (lambda net: NestedNets.set_param(net, "speed", 2), EVERY_NET),
    "switch_off": (lambda net: NetOperations.switch_off(net, "Idle"), EVERY_NET),
    "switch_on": (lambda net: NetOperations.switch_on(net, "Idle"), EVERY_NET),
    "fire": (lambda net: first_step(NetOperations.fire(net)), EVERY_NET),
    "fire by name": (lambda net: first_step(NetOperations.fire(net, "Idle")), EVERY_NET),
    "step": (lambda net: first_step(NetOperations.step(net)), EVERY_NET),
    "take_turn": (lambda net: first_step(NestedNets.take_turn(net, "ahead")), EVERY_NET),
    "run": (lambda net: first_step(Runner.run(RunContext(net=net))), EVERY_NET),
    "catch_up": (lambda net: first_step(NetOperations.catch_up(net)), ("room",)),
    "cancel_in_flight": (lambda net: first_step(NetOperations.cancel_in_flight(net)), ("room", "world")),
    "import_marking": (lambda net: net.import_marking({"Spare": [1]}), EVERY_NET),
    "load_into": (lambda net: NetJson.load_into(net, saved_form(net, {"Spare": [1]})), EVERY_NET),
    "drain_events": (lambda net: net.drain_events(), EVERY_NET),
    "forget_cursors": (lambda net: net.forget_cursors(), EVERY_NET),
    "default selector": (lambda net: default_transition_selector(net, list(net.transitions)), EVERY_NET),
    "record_events": (lambda net: setattr(net, "record_events", True), EVERY_NET),
    "a stepping rule": (lambda net: setattr(net.places[0], "stepping", "passive"), EVERY_NET),
    "check_kept_answers": (lambda net: NetOperations.check_kept_answers(net), EVERY_NET),
    "subnet_scope": (scope, ("world",)),
    "a control": (lambda net: apply_control(RunContext(net=net, inbox=asyncio.Queue()), BUTTON, None), EVERY_NET),
    "Extend": (lambda net: commanded(net, Extend("Spare", [8])), EVERY_NET),
    "SetTokens": (lambda net: commanded(net, SetTokens("Spare", [8])), EVERY_NET),
    "Remove": (lambda net: commanded(net, Remove("Spare", SPARE)), EVERY_NET),
    "Replace": (lambda net: commanded(net, Replace("Spare", SPARE, 9)), EVERY_NET),
    "SetParam": (lambda net: commanded(net, SetParam("speed", 2)), EVERY_NET),
    "SwitchOff": (lambda net: commanded(net, SwitchOff("Idle")), EVERY_NET),
    "Fire": (lambda net: commanded(net, Fire("Idle")), EVERY_NET),
}
CASES = [(act, target) for act, (_do, targets) in ACTS.items() for target in targets]


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize(("act", "target"), CASES, ids=[f"{act}-{target}" for act, target in CASES])
def test_a_change_to_a_net_of_its_tree_is_refused_and_fails_the_firing(act: str, target: str, kind: str):
    do, _targets = ACTS[act]
    tree = Tree(kind, lambda tree: do(tree.nets()[target]))
    if act == "switch_on":
        NetOperations.switch_off(tree.nets()[target], "Idle")
        tree.told.clear()
    before = tree.state()
    outcome = tree.fire()
    [refusal] = tree.met
    assert isinstance(refusal, ReadOnlyError), f"{act} on the {target} was not refused"
    label = tree.nets()[target].template
    assert (refusal.asked, refusal.net) == ("the transition function of transition 'Meddle'", label)
    assert f"on net {label!r} is refused: the transition function of transition 'Meddle' asked for it" in str(refusal)
    assert not outcome.landed and outcome.kind == "transition_function"
    assert outcome.error is not None and outcome.error.__cause__ is refusal, "the firing fails, though the transition function caught it"
    assert tree.state() == before, "nothing changed, the transition function's token back in its place"
    assert tree.room.place("In").tokens == [1] and tree.room.place("Out").tokens == []
    assert tree.told == ["Launched", "Failed"], "no event but the firing's own"


@pytest.mark.parametrize("kind", ["thread", "async"])
def test_a_wait_for_a_firing_of_its_own_net_is_refused(kind: str):
    """A transition function waits for no firing of a net of its tree, its own
    included: the wait lands what it waits for. An inline transition function has
    no handle to wait with: it runs within its launch."""
    handles: list[Firing] = []
    ready = threading.Event()

    def attempt(tree: Tree) -> None:
        ready.wait()  # the program hands over the handle as the launch returns
        first_step(NetOperations.wait(tree.room, handles))

    tree = Tree(kind, attempt)

    async def go() -> list[FiringOutcome]:
        firing = await NetOperations.fire(tree.room, "Meddle")
        assert firing is not None
        handles.append(firing)
        ready.set()
        return await NetOperations.wait(tree.room, [firing])

    [outcome] = asyncio.run(go())
    [refusal] = tree.met
    assert isinstance(refusal, ReadOnlyError) and refusal.act == "a wait" and refusal.net == "Room"
    assert not outcome.landed and outcome.kind == "transition_function"
    assert outcome.error is not None and outcome.error.__cause__ is refusal
    assert tree.room.place("In").tokens == [1]


@pytest.mark.parametrize("kind", KINDS)
def test_a_transition_function_that_lets_the_refusal_go_on_fails_with_it(kind: str):
    def attempt(tree: Tree) -> None:
        NestedNets.put(tree.world, "Spare", [8])

    function_met: list[BaseException] = []

    def lets_it_go(tree: Tree) -> None:
        try:
            attempt(tree)
        except ReadOnlyError as refusal:
            function_met.append(refusal)
            raise

    tree = Tree(kind, lets_it_go)
    outcome = tree.fire()
    assert not outcome.landed and outcome.kind == "transition_function"
    assert outcome.error is not None and outcome.error.__cause__ is function_met[0]
    assert tree.world.place("Spare").tokens == [7]


def depot(kind: str) -> Net:
    """A net whose ``Park`` takes the garage, a net its token carries, puts a token at
    its port ``Bays`` and passes it on."""
    garage = NetOperations.build([Place("Bays", int, port=True)], template="Garage")

    def put(garage_net: Net) -> None:
        NestedNets.put(garage_net, "Bays", [5])
        assert garage_net.place("Bays").tokens == [], "the put lands with the firing"

    if kind == "async":
        async def park_async(garage_net: Net) -> PassOn:
            put(garage_net)
            return PassOn(garage_net)
        function: Callable = park_async
    else:
        def park(garage_net: Net) -> PassOn:
            put(garage_net)
            return PassOn(garage_net)
        function = park
    return NetOperations.build([
        Place("Garages", Net, [garage], nested=True),
        Transition("Park", function, inline=kind == "inline",
                   inputs=[Arcs.take("garage_net", "Garages", reaches=("Bays",))],
                   outputs=[Arcs.output("garage_net", "Garages", passes_on="garage_net")]),
    ], exposed=True)


@pytest.mark.parametrize("kind", KINDS)
def test_a_write_into_a_net_its_firing_took_lands_with_the_firing(kind: str):
    net = depot(kind)
    [garage] = net.place("Garages").tokens

    async def go() -> Optional[Firing]:
        return await NetOperations.fire(net, wait=True)

    firing = asyncio.run(go())
    assert firing is not None and firing.outcome is not None and firing.outcome.landed
    assert garage.place("Bays").tokens == [5]


def doubling() -> Net:
    """A net a transition function builds: what comes in at ``In`` goes out doubled at ``Out``."""
    return NetOperations.build([
        Place("In", int, port=True), Place("Out", int, port=True),
        Transition("Double", lambda x: 2 * x, inline=True, inputs=[Arcs.take("x", "In")],
                   outputs=[Arcs.output("x", "Out")]),
    ], template="Doubling")


@pytest.mark.parametrize("kind", KINDS)
def test_a_transition_function_fills_and_runs_a_net_it_built_and_returns_its_result(kind: str):
    results: list[int] = []

    def attempt(tree: Tree) -> None:
        own = doubling()
        NestedNets.put(own, "In", [21])
        firing = drive(NetOperations.fire(own, wait=True))
        assert firing.outcome.landed
        results.append(own.place("Out").tokens[0])

    tree = Tree(kind, attempt)
    outcome = tree.fire()
    assert outcome.landed and tree.met == [None]
    assert results == [42]


@pytest.mark.parametrize("kind", KINDS)
def test_a_transition_function_writes_a_net_in_no_place_at_once(kind: str):
    """The line: a net no place holds is in a tree of its own, also one that was in
    the transition function's tree until the program took it out, its note still
    naming the place."""
    ledger = NetOperations.build([Place("Entries", int)], template="Ledger", exposed=True)
    taken: list[Net] = []

    def attempt(tree: Tree) -> None:
        NestedNets.put(ledger, "Entries", [1])
        NestedNets.put(taken[0], "Spare", [8])
        assert ledger.place("Entries").tokens == [1] and taken[0].place("Spare").tokens == [7, 8], "at once"

    tree = Tree(kind, attempt)
    taken.append(NestedNets.remove(tree.world, "Rooms", tree.world.place("Rooms").token_ids[1]))
    assert taken[0] is tree.sibling
    outcome = tree.fire()
    assert outcome.landed and tree.met == [None]


@pytest.mark.parametrize("kind", KINDS)
def test_a_function_of_a_net_a_transition_function_runs_changes_no_net_of_that_function_s_tree(kind: str):
    """The transition function of a net another built and fires is held to the tree
    of the one that fired it too: its firing fails, and the outer one's goes on."""
    inner: list[FiringOutcome] = []

    def attempt(tree: Tree) -> None:
        def scribble(x: int) -> int:
            NestedNets.put(tree.world, "Spare", [8])
            return x
        own = NetOperations.build([
            Place("In", int, [1]), Place("Out", int),
            Transition("Scribble", scribble, inline=True, inputs=[Arcs.take("x", "In")],
                       outputs=[Arcs.output("x", "Out")]),
        ], template="Scribbling")
        inner.append(drive(NetOperations.fire(own, wait=True)).outcome)

    tree = Tree(kind, attempt)
    before = tree.state()
    outcome = tree.fire()
    assert outcome.landed and tree.met == [None]
    [scribbled] = inner
    assert not scribbled.landed and scribbled.kind == "transition_function"
    refusal = scribbled.error.__cause__
    assert isinstance(refusal, ReadOnlyError)
    assert (refusal.asked, refusal.net, refusal.act) == ("the transition function of transition 'Scribble'", "World", "a put at place 'Spare'")
    after = tree.state()
    assert after["world"] == before["world"] and after["sibling"] == before["sibling"]
