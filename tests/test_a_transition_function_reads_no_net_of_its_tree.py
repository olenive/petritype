"""A transition function reads no net of the tree its own net is in, nor of the tree
of a transition function whose call launched its firing, but a net a token its firing
took or read carries, or a net inside one (``EncapsulatedNets.ensure_may_read``).
Every reading the library offers as a function or a method is refused with
``NotCarriedError`` naming the net, the transition and the reading; the firing fails
with it, kind ``transition_function``, its tokens back, also when the function caught
it, and the refused reading keeps nothing. A transition function on a thread, an
async one and an inline one alike, and one whose firing has ended, which holds
nothing.

A net the transition function built, a net no place holds and a net of another tree
stay the function's to read; so do the library's own readings as it serves the
function's call, and the readings of a question (``Questions``), which this rule
leaves as they were."""

import asyncio
import copy
import pickle
import threading
from typing import Any, Callable, Optional

import pytest

from petritype import Firing, FiringOutcome, Guards, NotCarriedError, PassOn, Query
from petritype.core.net_components import (
    AbandonedFunctions,
    Arcs,
    EnablingDegrees,
    Firable,
    FiringCounts,
    HeldByFiringError,
    KeptAnswers,
    Net,
    NetCheck,
    NetOperations,
    NestedNets,
    Place,
    ReadOnlyError,
    SubnetPlace,
    ThreadLimits,
    ThreadLimit,
    Transition,
    TransitionStatuses,
    UndeclaredReachError,
)
from petritype.core.serialisation import NetJson

KINDS = ["thread", "async", "inline"]


def first_step(coroutine: Any) -> None:
    """Run ``coroutine`` up to where it first waits: a refusal comes before that."""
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
        async def peek_async(a: int) -> int:
            attempt()
            return a
        return peek_async, False

    def peek(a: int) -> int:
        attempt()
        return a
    return peek, kind == "inline"


def spares(template: str, *nodes: Any) -> Net:
    """An exposed net with a place ``Spare`` holding one token, a parameter ``speed`` and
    a transition ``Idle`` that never fires, beside ``nodes``."""
    return NetOperations.build([
        Place("Spare", int, [7]), Place("Never", int), *nodes,
        Transition("Idle", lambda x: x, inputs=[Arcs.take("x", "Never")], outputs=[Arcs.output("x", "Never")]),
    ], params={"speed": 1}, template=template, exposed=True)


# The id of the token in ``Spare`` in every net of the tree, read by the program.
SPARE = 1


class Tree:
    """The tree a transition function peeks into: ``world`` holds ``room``, the net its
    transition ``Peek`` is in, and ``sibling`` in its place ``Rooms``, and ``annex`` in
    its subnet place ``Annex``. ``met`` is what each attempt met, ``None`` for nothing;
    ``told`` is every event of the tree, by kind."""

    def __init__(self, kind: str, attempt: Callable[["Tree"], None]) -> None:
        self.met: list[Optional[BaseException]] = []

        def attempting() -> None:
            try:
                attempt(self)
            except (NotCarriedError, ReadOnlyError) as refusal:
                self.met.append(refusal)
            else:
                self.met.append(None)

        function, inline = function_of(kind, attempting)
        self.room = spares(
            "Room", Place("In", int, [1]), Place("Out", int),
            Transition("Peek", function, inline=inline, inputs=[Arcs.take("a", "In")],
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
        """What a reading might change in each net of the tree, its observers included."""
        return {
            name: (
                {place.name: place.token_ids for place in net.places if isinstance(place, Place)},
                dict(net.params), net.switched_off, len(net._observers),
            )
            for name, net in self.nets().items()
        }

    def fire(self) -> FiringOutcome:
        """The program's deep step of the world, which fires ``Peek``, landed."""
        async def go() -> Optional[Firing]:
            return await NetOperations.fire(self.world, wait=True)
        firing = asyncio.run(go())
        assert firing is not None and firing.transition == "Peek"
        assert firing.outcome is not None
        return firing.outcome


def idle(net: Net) -> Transition:
    """The net's transition ``Idle``, through the plain attribute the rule cannot judge."""
    return next(transition for transition in net.transitions if transition.name == "Idle")


# Every reading the library offers of a net, by name and kind, with what the refusal
# says was refused. The arguments after the net are never looked at: the reading is
# refused first.
READS: dict[str, tuple[Callable[[Net], Any], str]] = {
    # the marking and a place's tokens
    "Net.place": (lambda net: net.place("Spare"), "reading place 'Spare'"),
    "Net.place_named": (lambda net: net.place_named("Spare"), "reading place 'Spare'"),
    "Net.export_marking": (lambda net: net.export_marking(), "reading the marking"),
    "NetJson.export_marking": (lambda net: NetJson.export_marking(net), "reading the marking"),
    "NestedNets.token_place": (lambda net: NestedNets.token_place(net, "Spare"), "reading place 'Spare'"),
    "NestedNets.token_count": (lambda net: NestedNets.token_count(net), "reading the count of its tokens"),
    "Query.matches": (lambda net: Query.matches(net), "reading the tokens a filter keeps"),
    "Query.distinct": (lambda net: Query.distinct(net, "colour"), "reading the values of a key"),
    # the structure
    "Net.transition_named": (lambda net: net.transition_named("Idle"), "reading transition 'Idle'"),
    "Net.subnet": (lambda net: net.subnet("Annex"), "reading subnet place 'Annex'"),
    "NetOperations.maps": (lambda net: NetOperations.maps(net), "reading its arcs and places"),
    "NetCheck.token_flow": (lambda net: NetCheck.token_flow(net), "reading its token flow"),
    "NetCheck.port_paths": (lambda net: NetCheck.port_paths(net), "reading the paths between its ports"),
    # what is enabled and why not
    "NestedNets.can_fire": (lambda net: NestedNets.can_fire(net), "reading whether it can fire"),
    "NestedNets.any_enabled": (lambda net: NestedNets.any_enabled(net), "reading whether a net inside it can fire"),
    "EnablingDegrees.of_net": (lambda net: EnablingDegrees.of_net(net), "reading where its transitions stand"),
    "EnablingDegrees.of": (lambda net: EnablingDegrees.of(net, idle(net)), "reading where its transitions stand"),
    "EnablingDegrees.oldest": (lambda net: EnablingDegrees.oldest(net, idle(net)), "reading where its transitions stand"),
    "EnablingDegrees.with_binding": (
        lambda net: EnablingDegrees.with_binding(net, idle(net)), "reading where its transitions stand",
    ),
    "EnablingDegrees.room": (lambda net: EnablingDegrees.room(net, idle(net)), "reading where its transitions stand"),
    "TransitionStatuses.of_net": (lambda net: TransitionStatuses.of_net(net), "reading where its transitions stand"),
    "TransitionStatuses.of": (lambda net: TransitionStatuses.of(net, "Idle"), "reading where its transitions stand"),
    "Firable.offer": (lambda net: Firable.offer(net), "reading what it could launch"),
    "NetCheck.transition_is_enabled": (
        lambda net: NetCheck.transition_is_enabled(idle(net), net, {}, {}), "reading whether a transition is enabled",
    ),
    "NetCheck.enabled_binding": (
        lambda net: NetCheck.enabled_binding(idle(net), net, {}, {}), "reading the binding of a transition",
    ),
    "ThreadLimits.waiting": (
        lambda net: ThreadLimits.waiting(net, ThreadLimit(limit=1)), "reading what waits for a thread",
    ),
    "NetOperations.recheck_in": (lambda net: NetOperations.recheck_in(net), "reading when it looks again"),
    "NetOperations.waiting": (lambda net: NetOperations.waiting(net), "reading what it waits for"),
    # firings in flight and functions abandoned
    "NetOperations.firings_in_flight": (lambda net: NetOperations.firings_in_flight(net), "reading the firings in flight"),
    "NetOperations.in_flight_summary": (lambda net: NetOperations.in_flight_summary(net), "reading the firings in flight"),
    "Firable.in_flight": (lambda net: Firable.in_flight(net), "reading the firings in flight"),
    "ThreadLimits.in_flight_of": (lambda net: ThreadLimits.in_flight_of(net), "reading the functions it has running on threads"),
    "ThreadLimits.of_net": (lambda net: ThreadLimits.of_net(net), "reading its thread limit"),
    "AbandonedFunctions.of": (lambda net: AbandonedFunctions.of(net), "reading its abandoned functions"),
    "AbandonedFunctions.in_tree": (
        lambda net: AbandonedFunctions.in_tree(net), "reading the abandoned functions of its tree",
    ),
    "NetOperations.until_returned": (
        lambda net: first_step(NetOperations.until_returned(net)), "waiting for a transition function of it to return",
    ),
    # holders
    "NetOperations.net_held_by": (lambda net: NetOperations.net_held_by(net), "reading who holds it"),
    "NetOperations.token_held_by": (lambda net: NetOperations.token_held_by(net, "Spare", SPARE), "reading who holds a token"),
    "Firable.holder": (lambda net: Firable.holder(net), "reading who holds it"),
    "Firable.holding_it": (lambda net: Firable.holding_it(net), "reading who holds it"),
    "NestedNets.held_subnets": (lambda net: NestedNets.held_subnets(net), "reading who holds its subnets"),
    # outranking and priorities
    "NetOperations.outranked_by": (lambda net: NetOperations.outranked_by(net, "Idle"), "reading what outranks a transition"),
    "NetOperations.priority_failed": (
        lambda net: NetOperations.priority_failed(net, "Idle"), "reading whether a priority failed",
    ),
    "Firable.outranked": (lambda net: Firable.outranked(net, None, idle(net)), "reading what outranks a transition"),
    "Firable.priority": (lambda net: Firable.priority(net, idle(net), None), "reading a priority"),
    # counts
    "FiringCounts.of_net": (lambda net: FiringCounts.of_net(net), "reading the counts of its firings"),
    "FiringCounts.of_transition": (lambda net: FiringCounts.of_transition(net, "Idle"), "reading the counts of its firings"),
    "FiringCounts.in_flight": (lambda net: FiringCounts.in_flight(net, "Idle"), "reading the counts of its firings"),
    "FiringCounts.by_transition": (lambda net: FiringCounts.by_transition(net), "reading the counts of its firings"),
    # events, and how it keeps what it works out
    "NetOperations.observe": (lambda net: NetOperations.observe(net, lambda *_: None), "observing its events"),
    "NetOperations.unobserve": (lambda net: NetOperations.unobserve(net, None), "observing its events"),
    "NetOperations.checks_kept_answers": (
        lambda net: NetOperations.checks_kept_answers(net), "reading whether it checks what it keeps",
    ),
    # a state made of the net: a saved form, a copy, a summary
    "NetJson.save": (lambda net: NetJson.save(net), "saving it"),
    "NestedNets.duplicate": (lambda net: NestedNets.duplicate(net), "copying it"),
    "copy.deepcopy": (lambda net: copy.deepcopy(net), "copying it"),
    "copy.copy": (lambda net: copy.copy(net), "copying it"),
    "Net.model_copy": (lambda net: net.model_copy(), "copying it"),
    "pickle": (lambda net: pickle.dumps(net), "pickling it"),
    "NestedNets.summary": (lambda net: NestedNets.summary(net), "reading a summary"),
    # a search of the nets inside
    "NestedNets.of": (lambda net: NestedNets.of(net), "reading the nets a token carries"),
    "NestedNets.walk": (lambda net: list(NestedNets.walk(net)), "reading the nets inside it"),
    "NestedNets.members": (lambda net: NestedNets.members(net), "reading the nets inside it"),
    "NestedNets.resolve": (lambda net: NestedNets.resolve(net, ()), "reading the nets inside it"),
    "NestedNets.find": (lambda net: NestedNets.find(net, net.net_id), "reading the nets inside it"),
    "NestedNets.any_nested": (lambda net: NestedNets.any_nested(net), "reading the nets inside it"),
    "NestedNets.turns": (lambda net: NestedNets.turns(net, "ahead"), "reading the turns of its round"),
}
EVERY_NET = ("room", "world", "sibling", "annex")
CASES = [(read, target) for read in READS for target in EVERY_NET]


def refused_alike(outcome: FiringOutcome, tree: Tree, before: dict, target: str, act: str) -> None:
    """``Peek`` met one refusal of ``act`` on the net ``target`` and caught it, and
    its firing failed with it: nothing changed, no event but the firing's own."""
    [refusal] = tree.met
    assert isinstance(refusal, NotCarriedError), f"{act} on the {target} was not refused"
    label = tree.nets()[target].template
    assert (refusal.asked, refusal.net, refusal.act) == ("the transition function of transition 'Peek'", label, act)
    assert str(refusal).startswith(f"{act} of net {label!r} is refused: the transition function of transition 'Peek' asked for it")
    assert "its tokens through its arcs, its parameters by name and its firing by `firing`" in str(refusal)
    assert not outcome.landed and outcome.kind == "transition_function"
    assert outcome.error is not None and outcome.error.__cause__ is refusal, "the firing fails, though the transition function caught it"
    assert tree.state() == before, "nothing changed, the transition function's token back in its place"
    assert tree.room.place("In").tokens == [1] and tree.room.place("Out").tokens == []
    assert tree.told == ["Launched", "Failed"], "no event but the firing's own"


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize(("read", "target"), CASES, ids=[f"{read}-{target}" for read, target in CASES])
def test_a_reading_of_a_net_of_its_tree_is_refused_and_fails_the_firing(read: str, target: str, kind: str):
    do, act = READS[read]
    tree = Tree(kind, lambda tree: do(tree.nets()[target]))
    before = tree.state()
    outcome = tree.fire()
    refused_alike(outcome, tree, before, target, act)


DRAWINGS: dict[str, Callable[[Net], Any]] = {
    "RustworkxGraph.from_net": lambda net: __import__(
        "petritype.plotting.rustworkx_graph", fromlist=["RustworkxGraph"],
    ).RustworkxGraph.from_net(net),
    "NodeLabel.net_caption": lambda net: __import__(
        "petritype.plotting.rustworkx_to_graphviz", fromlist=["NodeLabel"],
    ).NodeLabel.net_caption(net),
    "RustworkxToGraphviz.activation_coloured_attr_functions": lambda net: __import__(
        "petritype.plotting.rustworkx_to_graphviz", fromlist=["RustworkxToGraphviz"],
    ).RustworkxToGraphviz.activation_coloured_attr_functions(net),
}


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("drawing", list(DRAWINGS))
def test_a_drawing_of_a_net_of_its_tree_is_refused(drawing: str, kind: str):
    pytest.importorskip("rustworkx")
    tree = Tree(kind, lambda tree: DRAWINGS[drawing](tree.world))
    before = tree.state()
    outcome = tree.fire()
    refused_alike(outcome, tree, before, "world", "drawing it")


@pytest.mark.parametrize("kind", ["thread", "async"])
def test_a_transition_function_that_lets_the_refusal_go_on_fails_with_it(kind: str):
    function_met: list[BaseException] = []

    def attempt(tree: Tree) -> None:
        try:
            tree.world.export_marking()
        except NotCarriedError as refusal:
            function_met.append(refusal)
            raise

    tree = Tree(kind, attempt)
    outcome = tree.fire()
    assert not outcome.landed and outcome.kind == "transition_function"
    assert outcome.error is not None and outcome.error.__cause__ is function_met[0]


def depot(kind: str, attempt: Callable[[Net, Net], None], reaches: tuple[str, ...] = ("Bays",)) -> Net:
    """A net whose ``Park`` takes a garage, a net its token carries, by an arc that
    reaches its port ``Bays`` unless ``reaches`` says otherwise, with a loft in its
    subnet place ``Loft``, and reads a map, a net another token carries; it makes its
    ``attempt`` on the garage and the map and passes the garage on."""
    loft = NetOperations.build([Place("Boxes", int, [3], port=True)], template="Loft")
    garage = NetOperations.build(
        [Place("Bays", int, [4], port=True), SubnetPlace("Loft", loft)], template="Garage",
    )
    plan = NetOperations.build([Place("Streets", str, ["High"])], template="Map")
    if kind == "async":
        async def park_async(garage_net: Net, plan_net: Net) -> PassOn:
            attempt(garage_net, plan_net)
            return PassOn(garage_net)
        function: Callable = park_async
    else:
        def park(garage_net: Net, plan_net: Net) -> PassOn:
            attempt(garage_net, plan_net)
            return PassOn(garage_net)
        function = park
    return NetOperations.build([
        Place("Garages", Net, [garage], nested=True),
        Place("Maps", Net, [plan], nested=True, stepping="passive"),
        Transition("Park", function, inline=kind == "inline",
                   inputs=[Arcs.take("garage_net", "Garages", reaches=reaches), Arcs.read("plan_net", "Maps")],
                   outputs=[Arcs.output("garage_net", "Garages", passes_on="garage_net")]),
    ], template="Depot")


def fired(net: Net) -> FiringOutcome:
    async def go() -> Optional[Firing]:
        return await NetOperations.fire(net, wait=True)
    firing = asyncio.run(go())
    assert firing is not None and firing.outcome is not None
    return firing.outcome


@pytest.mark.parametrize("kind", KINDS)
def test_a_transition_function_reads_the_nets_its_firing_took_or_read_and_the_nets_inside_them(kind: str):
    """The nets a token its firing took or read carries, and a net inside one: the
    library reads them for the transition function, also as the function's write into
    the garage lands."""
    seen: dict[str, Any] = {}

    def attempt(garage: Net, plan: Net) -> None:
        loft = garage.subnet("Loft")
        assert loft is not None
        seen["bays"] = list(garage.place("Bays").tokens)
        seen["garage"] = NetJson.export_marking(garage)["Bays"]
        seen["loft"] = NestedNets.token_count(loft)
        seen["inside"] = [step.place for step, _inner in NestedNets.walk(garage)]
        seen["map"] = plan.export_marking()
        seen["map stands"] = sorted(TransitionStatuses.of_net(plan))
        seen["held by"] = [holder.transition for holder in NetOperations.net_held_by(plan)]
        NestedNets.put(garage, "Bays", [5])

    net = depot(kind, attempt)
    [garage] = net.place("Garages").tokens
    outcome = fired(net)
    assert outcome.landed, outcome.error
    assert seen == {
        "bays": [4], "garage": [4], "loft": 1, "inside": ["Loft"], "map": {"Streets": ["High"]},
        "map stands": [], "held by": ["Park"],
    }
    assert garage.place("Bays").tokens == [4, 5], "the write landed with the firing"


def doubling() -> Net:
    """A net a transition function builds: what comes in at ``In`` goes out doubled at ``Out``."""
    return NetOperations.build([
        Place("In", int, port=True), Place("Out", int, port=True),
        Transition("Double", lambda x: 2 * x, inline=True, inputs=[Arcs.take("x", "In")],
                   outputs=[Arcs.output("x", "Out")]),
    ], template="Doubling")


@pytest.mark.parametrize("kind", KINDS)
def test_a_transition_function_reads_a_net_it_built_a_net_in_no_place_and_a_net_of_another_tree(kind: str):
    """A net in a tree of its own: one the transition function built, which it runs,
    one the program built, and one the program took out of the transition function's
    tree."""
    seen: dict[str, Any] = {}
    ledger = NetOperations.build([Place("Entries", int, [1])], template="Ledger")
    other = Tree("inline", lambda tree: None)
    taken: list[Net] = []

    def attempt(tree: Tree) -> None:
        own = doubling()
        NestedNets.put(own, "In", [21])
        assert NestedNets.can_fire(own)
        firing = drive(NetOperations.fire(own, wait=True))
        assert firing.outcome.landed
        seen["own"] = own.export_marking()
        seen["counts"] = FiringCounts.of_net(own).landed
        seen["ledger"] = ledger.place("Entries").tokens
        seen["taken"] = NetJson.export_marking(taken[0])["Spare"]
        seen["other"] = len(NestedNets.members(other.world))

    tree = Tree(kind, attempt)
    taken.append(NestedNets.remove(tree.world, "Rooms", tree.world.place("Rooms").token_ids[1]))
    assert taken[0] is tree.sibling
    outcome = tree.fire()
    assert outcome.landed and tree.met == [None]
    assert seen == {"own": {"In": [], "Out": [42]}, "counts": 1, "ledger": [1], "taken": [7], "other": 3}


@pytest.mark.parametrize("kind", KINDS)
def test_a_function_of_a_net_a_transition_function_runs_reads_no_net_of_that_function_s_tree(kind: str):
    """The transition function of a net another built and fires is held to the tree of the
    one that fired it too, and to its own net's: its firing fails, and the outer one's
    goes on."""
    inner: list[FiringOutcome] = []
    met: list[NotCarriedError] = []

    def attempt(tree: Tree) -> None:
        def scribble(x: int) -> int:
            for read in (lambda: tree.world.export_marking(), lambda: own.place("In")):
                try:
                    read()
                except NotCarriedError as refusal:
                    met.append(refusal)
            return x
        own = NetOperations.build([
            Place("In", int, [1]), Place("Out", int),
            Transition("Scribble", scribble, inline=True, inputs=[Arcs.take("x", "In")],
                       outputs=[Arcs.output("x", "Out")]),
        ], template="Scribbling")
        inner.append(drive(NetOperations.fire(own, wait=True)).outcome)

    tree = Tree(kind, attempt)
    outcome = tree.fire()
    assert outcome.landed and tree.met == [None]
    [scribbled] = inner
    assert not scribbled.landed and scribbled.kind == "transition_function"
    assert [(refusal.asked, refusal.net, refusal.act) for refusal in met] == [
        ("the transition function of transition 'Scribble'", "World", "reading the marking"),
        ("the transition function of transition 'Scribble'", "Scribbling", "reading place 'In'"),
    ]
    assert scribbled.error is not None and scribbled.error.__cause__ is met[0], "the first refusal, though caught"


@pytest.mark.parametrize("kind", KINDS)
def test_a_question_a_transition_function_has_asked_reads_as_before(kind: str):
    """A guard is no transition function: the guard of a net the transition
    function built, asked as the function fires that net, reads the function's
    tree as it did."""
    guarded: list[list[int]] = []

    def attempt(tree: Tree) -> None:
        def open_if_spare(x: int) -> bool:
            guarded.append(list(tree.world.place("Spare").tokens))
            return True
        own = NetOperations.build([
            Place("In", int, [1]), Place("Out", int),
            Transition("Pass", lambda x: x, inline=True, guard=Guards.function(open_if_spare),
                       inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("x", "Out")]),
        ], template="Guarded")
        assert drive(NetOperations.fire(own, wait=True)).outcome.landed

    tree = Tree(kind, attempt)
    outcome = tree.fire()
    assert outcome.landed and tree.met == [None]
    assert guarded and all(tokens == [7] for tokens in guarded)


def write(net: Net) -> None:
    NestedNets.put(net, "Spare", [8])


ORDERS: dict[str, tuple[Callable[[Tree], None], Callable[[Tree], None], type]] = {
    "a reading, then a change": (lambda tree: tree.world.export_marking(), lambda tree: write(tree.world), NotCarriedError),
    "a change, then a reading": (lambda tree: write(tree.world), lambda tree: tree.world.export_marking(), ReadOnlyError),
}


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("order", list(ORDERS))
def test_the_first_refusal_is_the_one_the_firing_fails_with(order: str, kind: str):
    first, then, kept = ORDERS[order]
    met: list[BaseException] = []

    def attempt(tree: Tree) -> None:
        for each in (first, then):
            try:
                each(tree)
            except (NotCarriedError, ReadOnlyError) as refusal:
                met.append(refusal)

    tree = Tree(kind, attempt)
    outcome = tree.fire()
    assert [type(refusal) for refusal in met] == [kept, ReadOnlyError if kept is NotCarriedError else NotCarriedError]
    assert not outcome.landed and outcome.error is not None and outcome.error.__cause__ is met[0]


# Two refusals a transition function of the depot meets and catches, in order, each on a net
# its firing holds, the garage it took or the map it read, or a reading of its own net.
HOLD_STEPS: dict[str, tuple[Callable[[Net, Net, Net], Any], type]] = {
    "a reading of its own net": (lambda depot, _garage, _plan: depot.export_marking(), NotCarriedError),
    "a write at a port of the garage its arc does not reach": (
        lambda _depot, garage, _plan: NestedNets.put(garage, "Bays", [5]), UndeclaredReachError,
    ),
    "a write into the map it read": (lambda _depot, _garage, plan: NestedNets.put(plan, "Streets", ["Low"]), HeldByFiringError),
}
HOLD_ORDERS = [
    ("a reading of its own net", "a write at a port of the garage its arc does not reach"),
    ("a write at a port of the garage its arc does not reach", "a reading of its own net"),
    ("a reading of its own net", "a write into the map it read"),
    ("a write into the map it read", "a reading of its own net"),
]


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("order", HOLD_ORDERS, ids=[" then ".join(order) for order in HOLD_ORDERS])
def test_the_first_refusal_is_kept_beside_one_on_a_net_it_holds(order: tuple[str, str], kind: str):
    """Whichever hold a refusal is kept on, the garage's, the first, or the map's, the
    second, the firing fails with the first its transition function met."""
    met: list[BaseException] = []
    depots: list[Net] = []

    def attempt(garage: Net, plan: Net) -> None:
        for name in order:
            try:
                HOLD_STEPS[name][0](depots[0], garage, plan)
            except (NotCarriedError, UndeclaredReachError, HeldByFiringError) as refusal:
                met.append(refusal)

    depots.append(depot(kind, attempt, reaches=()))
    outcome = fired(depots[0])
    assert [type(refusal) for refusal in met] == [HOLD_STEPS[name][1] for name in order]
    assert not outcome.landed and outcome.error is not None
    assert outcome.error.__cause__ is met[0], "the firing fails with the first refusal"


@pytest.mark.parametrize("kind", KINDS)
def test_a_refused_reading_keeps_nothing(kind: str):
    """A reading refused keeps no answer in the net it was refused, where the same
    reading of a net of another tree keeps them."""
    other = spares("Other")
    kept: dict[str, Any] = {}

    def attempt(tree: Tree) -> None:
        for name, net in (("sibling", tree.sibling), ("other", other)):
            KeptAnswers.forget(net)
            before = (dict(net._kept), net._tree, net._quiet)
            for reading in (TransitionStatuses.of_net, EnablingDegrees.of_net, NestedNets.can_fire, Firable.offer):
                try:
                    reading(net)
                except NotCarriedError:
                    pass
            kept[name] = (before, (dict(net._kept), net._tree, net._quiet))

    tree = Tree(kind, attempt)
    outcome = tree.fire()
    assert not outcome.landed
    before, after = kept["sibling"]
    assert after == before == ({}, None, None), "the refused reading kept nothing"
    before, after = kept["other"]
    assert before == ({}, None, None) and after[0], "the same reading of a net of another tree keeps its answers"


@pytest.mark.parametrize("kind", ["thread"])
def test_an_abandoned_function_reads_no_net_of_its_tree_and_reads_a_net_of_another(kind: str):
    """A function whose firing ended without landing holds nothing: the garage its
    firing took is back in its place, a net of its tree, and refused it; a net of
    another tree is still its to read. Begun before the program cancelled it, and
    held open until then: a transition function that has not begun never runs."""
    begun = threading.Event()
    cancelled = threading.Event()
    finished = threading.Event()
    other = spares("Other")
    found: list[Any] = []

    def attempt(garage: Net, _plan: Net) -> None:
        begun.set()
        cancelled.wait()
        try:
            garage.place("Bays")
        except NotCarriedError as refusal:
            found.append(refusal)
        found.append(other.export_marking()["Spare"])
        finished.set()

    net = depot(kind, attempt)
    [garage] = net.place("Garages").tokens

    async def go() -> list[Firing]:
        firing = await NetOperations.fire(net)
        assert firing is not None
        assert await asyncio.to_thread(begun.wait, 5), "the transition function never began"
        return await NetOperations.cancel_in_flight(net)

    [firing] = asyncio.run(go())
    assert firing.outcome is not None and firing.outcome.kind == "cancelled"
    assert net.place("Garages").tokens == [garage], "the garage is back, in the transition function's tree"
    cancelled.set()
    assert finished.wait(10)
    refusal, spare = found
    assert isinstance(refusal, NotCarriedError) and (refusal.asked, refusal.net) == (
        f"the abandoned transition function of firing {firing.id} of transition 'Park'", "Garage",
    )
    assert spare == [7]
