"""A step binds a transition again only when a launch may have changed what its
binding reads (``Launching.maximal_step`` in ``petritype.core.firings``, which a
``step`` and a run's launch phase take).

These tests hold it to a sweep that binds every transition of the step again each time
round and gathers the tokens read in flight afresh for every binding, kept here as
``_reference_sweep``: the same maximal step, its members the
transitions offered as it starts, each launching only at the priority level fixed
then, and only while its transition function fits the run's thread limit.
On random nets built from a fixed seed the two must launch the same transitions in the
same order, hand the selector the same lists, apply the same ``Fire`` commands and leave
the same marking. How often a guard or a priority is asked is not promised, so their
asks are not compared. Then the cases a kept binding could get wrong, one by one."""

import asyncio
import inspect
import random
import re
from dataclasses import dataclass
from typing import Optional

import pytest

from petritype import PassOn, Results, runtime
from petritype.core.net_components import (
    Key,
    Arcs,
    Counts,
    FiringCounts,
    HeldTokens,
    Net,
    NetOperations,
    Transition,
    Place,
    NestedNets,
    ThreadLimits,
    Firable,
    Selection,
)
from petritype.core.filters import Filter, Filters, Guard, Guards
from petritype.core.firings import Flights, Launching
from petritype.core.priorities import Priorities, Selectors
from petritype.runtime import ExecutionMode, Fire, RunContext, Runner

construct = NetOperations.build


# --- the sweep bound again each time round ------------------------------------------------


def _reference_launchable(net, transition, maps, held, bindings=None):
    """The binding a step launches a member with, with nothing kept: bound afresh,
    against ``held``, for a transition switched on with fewer firings in flight than its
    auto-concurrency, counted from what was launched and has not ended."""
    place_nodes, incoming, read = maps
    counts = FiringCounts.of_transition(net, transition.name)
    if transition.name in net.switched_off or counts.launched - counts.landed - counts.failed >= transition.auto_concurrency:
        return None
    return NetOperations.bind_stage_1(  # the search, which asks the guard
        transition=transition,
        transition_names_to_incoming_arcs=incoming,
        place_names_to_nodes=place_nodes,
        transition_names_to_read_arcs=read,
        net_params=net.params,
        held=held,
    )


def _reference_sweep(
    net, thread_limit, *, before_launch=None, after_launch=None, timed_chosen=frozenset(), begun=None, goes_on=None,
    due_by=None, in_a_run=False,
):
    """One maximal step: the transitions offered as it starts are its members; each time
    round every member is bound again, and those with a binding at the step's priority
    level whose transition functions fit the thread limit are handed to the selector. These
    nets have no timed transition, so none is chosen before the step. The net is noted in
    ``begun``, as a step notes it."""
    assert not timed_chosen and due_by is None
    if Firable.holding_it(net) is not None:
        return []
    if begun is not None:
        begun.append(net)
    maps = NetOperations.maps(net)
    place_nodes = maps[0]
    net._kept = {}  # nothing kept: the offer is worked out afresh
    offer = Firable.offer(net, maps, HeldTokens.by_place(net, place_nodes), thread_limit)
    Firable._hold(net, offer)
    level = offer.level
    members = set(offer.bindings)
    launched: list = []
    while goes_on is None or goes_on():
        candidates = []
        bindings = {}
        held = HeldTokens.by_place(net, place_nodes)
        for transition in net.transitions:
            if transition.name not in members:
                continue
            binding = _reference_launchable(net, transition, maps, held)
            if binding is None or Firable.priority(net, transition, binding) != level:
                continue
            if not ThreadLimits.fits(thread_limit, transition):
                continue
            candidates.append(transition)
            bindings[transition.name] = binding
        if not candidates:
            break
        chosen = Selection.pick(net, candidates)
        if before_launch is not None:
            before_launch(net, chosen)
        flight = Flights._launch(net, chosen, maps, bindings[chosen.name], level, thread_limit)
        launched.append(flight)
        Flights.start(flight)  # an inline transition function runs as it launches
        if after_launch is not None:
            after_launch(flight)
    if launched:
        Firable._hold(net, Firable.offer(net, maps, HeldTokens.by_place(net, place_nodes), thread_limit))
    if launched and in_a_run:
        NestedNets.took_own_turn(net)
    return launched


# --- random nets -------------------------------------------------------------------------


@dataclass
class Tok:
    kind: str
    n: int


KINDS = ("a", "b", "c")
KEYS = {"kind": Key(lambda token: token.kind, kind=str), "n": Key(lambda token: token.n % 3, kind=int)}
ONE_TOKEN = ("take", "take with a filter", "read", "read with a filter")
MANY_TOKENS = ("take all, at least 1", "reset", "survey, at least 1", "survey")
EVERY = {"take all, at least 1": "reset", "reset": "reset", "survey, at least 1": "survey", "survey": "survey"}
TAKES = ("take", "take with a filter", "paired take", "take all, at least 1", "reset")  # the arcs that take
PAIRED = ("paired take", "paired read")  # arcs ``same_key`` pairs with an earlier arc
PAIRABLE = ("take", "take with a filter", "read", "read with a filter")  # the earlier arcs it may pair
SELECTORS = ("none", "none", "none", "none", "middle", "last", "decline", "reverse", "by_parameter", "not_offered")


def _filter(rng: random.Random) -> Filter:
    return Filters.equal("kind", rng.choice(KINDS)) if rng.random() < 0.6 else Filters.equal("n", rng.randint(0, 2))


def _arc(label: str, place: str, argument: str, where: Optional[Filter]):
    if label == "take":
        return Arcs.take(argument, place)
    if label == "take all, at least 1":
        return Arcs.take(argument, place, list_of="all", at_least=1)
    if label == "reset":
        return Arcs.take(argument, place, list_of="all")
    if label in ("take with a filter", "paired take"):
        return Arcs.take(argument, place, filter=where)
    if label == "read":
        return Arcs.read(argument, place)
    if label in ("read with a filter", "paired read"):
        return Arcs.read(argument, place, filter=where)
    if label == "survey, at least 1":
        return Arcs.read(argument, place, list_of="all", at_least=1)
    assert label == "survey"
    return Arcs.read(argument, place, list_of="all")


def _inputs(rng: random.Random, places: list[str]) -> tuple[list[tuple[str, str, Optional[Filter]]], list[Guard]]:
    """One to three input arcs, as (label, place, filter), that a built net accepts, and
    the ``same_key`` guards that pair them: any arcs share a place, but for two reset
    arcs or two survey arcs, a paired arc often on the place of the arc it is paired
    with, and each arc is in one pair at most."""
    chosen: list[tuple[str, str, Optional[Filter]]] = []
    pairs: list[Guard] = []
    paired: set[int] = set()  # the arcs in a pair
    every: set[tuple[str, str]] = set()  # a reset arc's or a survey arc's kind and place
    for _ in range(rng.randint(1, 3)):
        roll = rng.random()
        if not chosen and roll < 0.85:  # mostly a transition that consumes
            label = rng.choice(("take", "take", "take with a filter", "take all, at least 1", "reset"))
        elif chosen and roll < 0.2:
            label = rng.choice(PAIRED)
        else:
            label = rng.choice(ONE_TOKEN + MANY_TOKENS)
        if label in PAIRED:
            sources = [i for i, (k, _p, _where) in enumerate(chosen) if k in PAIRABLE and i not in paired]
            if not sources:
                continue
            source = rng.choice(sources)
            place = rng.choice([chosen[source][1], *places])
            key = rng.choice(("kind", "n"))
            pairs.append(Guards.same_key((f"a{source}", key), (f"a{len(chosen)}", key)))
            where = Filters.equal("kind", rng.choice(KINDS)) if rng.random() < 0.3 else None
            paired.update((source, len(chosen)))
            chosen.append((label, place, where))
            continue
        options = [p for p in [*(p for _k, p, _w in chosen), *places] if (EVERY.get(label), p) not in every]
        if not options:
            continue
        place = rng.choice(options)  # an earlier arc's place drawn often, so that the arcs share it
        if label in EVERY:
            every.add((EVERY[label], place))
        where = _filter(rng) if label in ("take with a filter", "read with a filter") else None
        chosen.append((label, place, where))
    return chosen, pairs


def _outputs(rng: random.Random, places: list[str], inputs: list, output: bool) -> list:
    """The output arcs: the transition function's result into a place where it has
    one, and, now and then, an arc passing on what an arc that takes took, often into
    the place of the result or into the place the tokens came from, so that two or
    more output arcs of the transition share a place, each carrying something
    else."""
    arcs = [Arcs.output("result", rng.choice(places))] if output else []
    for i, (label, place, _where) in enumerate(inputs):
        if label in TAKES and rng.random() < 0.35:
            into = rng.choice([place, *(arc.place for arc in arcs), *places])
            arcs.append(Arcs.output(f"passes_a{i}", into, passes_on=f"a{i}"))
    return arcs


def _guard(rng: random.Random, name: str, labels: list[str]) -> Guard:
    """A designer's guard of some of the transition's own arcs, of the net's parameter
    ``most``, or of both: the ``n`` of the tokens its arcs hand it add up to no more
    than a bound of its own, or, when it asks for the parameter, to no more than the
    parameter less that bound."""
    arcs = [f"a{i}" for i in range(len(labels)) if rng.random() < 0.6]
    on_parameter = not arcs or rng.random() < 0.4
    bound = rng.randint(0, 6)
    lists = {f"a{i}" for i, label in enumerate(labels) if label in MANY_TOKENS}

    def fits(**given) -> bool:
        total = sum(
            token.n for argument in arcs for token in (given[argument] if argument in lists else [given[argument]])
        )
        return total + bound <= given["most"] if on_parameter else total <= bound

    asked = arcs + ["most"] if on_parameter else arcs
    fits.__signature__ = inspect.Signature(  # type: ignore[attr-defined]
        [inspect.Parameter(argument, inspect.Parameter.KEYWORD_ONLY) for argument in asked]
    )
    return Guards.function(fits, name=f"{name}_fits")


def _function(
    name: str, labels: list[str], log: list, asynchronous: bool, output: bool, threaded: bool = False,
    passes: tuple[str, ...] = (),
):
    """A transition function of arguments a0, a1, ... annotated as the arcs want, that
    logs its run, unless it runs on a thread beside others, and returns a token made
    from its inputs if it has an output place, else None; by arc name, beside what the
    arguments in ``passes`` took passed on along ``passes_`` and the argument's name,
    where it passes any on."""
    arguments = [f"a{i}" for i in range(len(labels))]
    lists = {f"a{i}" for i, label in enumerate(labels) if label in MANY_TOKENS}

    def result(given: dict) -> tuple[Optional[Tok | Results], int]:
        total = 0
        for argument, value in given.items():
            tokens = value if argument in lists else [value]
            total += len(tokens) + sum(token.n for token in tokens)
        if not threaded:
            log.append(("function", name, total))
        made = Tok(KINDS[total % 3], total % 5) if output else None
        if not passes:
            return made, total % 3
        passed = {
            f"passes_{argument}": [PassOn(token) for token in (given[argument] if argument in lists else [given[argument]])]
            for argument in passes
        }
        return Results(**({"result": made} if output else {}), **passed), total % 3

    async def run_async(**given):
        made, pause = result(given)
        for _ in range(pause):
            await asyncio.sleep(0)
        return made

    def run_sync(**given):
        return result(given)[0]

    signature = ", ".join(arguments)
    passed = ", ".join(f"{argument}={argument}" for argument in arguments)
    source = (
        f"async def function({signature}):\n    return await run({passed})\n"
        if asynchronous
        else f"def function({signature}):\n    return run({passed})\n"
    )
    scope: dict = {"run": run_async if asynchronous else run_sync}
    exec(source, scope)
    function = scope["function"]
    function.__annotations__ = {
        **{argument: list[Tok] if argument in lists else Tok for argument in arguments},
        "return": Results if passes else Tok if output else None,
    }
    return function


def _selector(kind: str, log: list):
    """A net's selector that logs what it is offered and what it answers."""
    def recorded(choose):
        def selector(names, most):
            log.append(("offered", list(names)))
            chosen = choose(names, most)
            log.append(("chose", chosen))
            return chosen
        return Selectors.function(selector, name=f"choose_{kind}")

    return recorded({
        "middle": lambda names, most: names[len(names) // 2],
        "last": lambda names, most: names[-1],
        "decline": lambda names, most: None if len(names) >= 3 else names[0],
        "reverse": lambda names, most: (names.reverse(), names[0])[1],
        "by_parameter": lambda names, most: names[most % len(names)],
        "not_offered": lambda names, most: "nowhere",
    }[kind])


def _priority(rng: random.Random, name: str, labels: list[str]):
    """A priority: a number, or a designer's function of one of the transition's own
    arcs and of the net's parameter ``most``, a weight times the ``n`` of the tokens the
    arc hands it, less the parameter now and then, so that it changes as the tokens do."""
    if rng.random() < 0.5:
        return rng.choice((-1, 0, 1, 2))
    arcs = [f"a{i}" for i, label in enumerate(labels)]
    argument = rng.choice(arcs)
    is_list = labels[arcs.index(argument)] in MANY_TOKENS
    weight = rng.choice((-1.0, 1.0, 2.0))
    on_parameter = rng.random() < 0.3

    def ranks(**given) -> float:
        tokens = given[argument] if is_list else [given[argument]]
        total = weight * sum(token.n for token in tokens)
        return total - given["most"] if on_parameter else total

    asked = [argument, "most"] if on_parameter else [argument]
    ranks.__signature__ = inspect.Signature(  # type: ignore[attr-defined]
        [inspect.Parameter(argument, inspect.Parameter.KEYWORD_ONLY) for argument in asked]
    )
    return Priorities.function(ranks, name=f"{name}_ranks")


def _net(seed: int, asynchronous: bool, log: list, threaded: bool = False) -> tuple[Net, dict, list[Fire], int]:
    """A random net, a transition of it switched off now and then, the RunContext
    arguments to run it with, the Fire commands in its inbox at the start, and the cap
    on its firings. ``threaded``: synchronous transition functions on threads of their
    own, each transition with a ``per_thread`` of 1 to 3 and the run with 1 to 3
    threads."""
    rng = random.Random(seed)
    # Drawn apart too, so that the nets are those drawn before the thread limit.
    sharing = random.Random(-1000 - seed)
    places = [f"P{i}" for i in range(rng.randint(2, 5))]
    nodes: list = [
        Place(
            name, Tok, [Tok(rng.choice(KINDS), rng.randint(0, 5)) for _ in range(rng.randint(0, 6))], keys=KEYS,
        )
        for name in places
    ]
    names = [f"T{i}" for i in range(rng.randint(2, 8))]
    # Drawn apart, so that the nets are those drawn before auto-concurrency, each
    # transition's raised above 1 one time in three.
    concurrency = random.Random(-1 - seed)
    # Drawn apart too, so that the nets are those drawn before output arcs that pass on.
    passing = random.Random(-2000 - seed)
    for name in names:
        inputs, parts = _inputs(rng, places)
        labels = [label for label, _place, _where in inputs]
        priority = 0
        if rng.random() < 0.4:
            parts.append(_guard(rng, name, labels))
        guard = None if not parts else parts[0] if len(parts) == 1 else Guards.all_of(*parts)
        if inputs and rng.random() < 0.4:
            priority = _priority(rng, name, labels)
        output = rng.random() < 0.8
        outputs = _outputs(passing, places, inputs, output)
        passes = tuple(arc.passes_on for arc in outputs if arc.passes_on is not None)
        function = _function(name, labels, log, asynchronous, output, threaded, passes)
        nodes.append(Transition(
            name, function, guard=guard, priority=priority,
            inputs=[_arc(label, place, f"a{i}", where) for i, (label, place, where) in enumerate(inputs)],
            outputs=outputs,
            # Inline, so that the order the transition functions run in is the order they
            # were launched.
            inline=not asynchronous and not threaded,
            auto_concurrency=concurrency.choice((1, 1, 2, 3)),
            per_thread=sharing.choice((1, 1, 2, 3)) if threaded else 1,
        ))
    selector = rng.choice(SELECTORS)
    net = construct(
        nodes, tie_break=rng.choice(("first_declared", "last_declared", "round_robin")),
        params={"most": rng.randint(2, 10)},
        transition_selector=None if selector == "none" else _selector(selector, log),
    )
    if rng.random() < 0.2:
        NetOperations.switch_off(net, rng.choice(names))
    context = {"error_after_n_firings": rng.randint(3, 30) if rng.random() < 0.15 else None}
    if threaded:
        context["threads"] = sharing.randint(1, 3)
    fires = [Fire(rng.choice(names)) for _ in range(rng.choice((0, 0, 1, 2)))]
    return net, context, fires, rng.randint(1, 40)


class _InLaunchOrder:
    """``asyncio`` for the runtime module, but, with ``every``, for transition
    functions on threads, which end in no fixed order: so that two runs of one net land
    the same firings in the same rounds, a run waits for the transition function of
    every firing launched to return before its next round (``sleep``, the turn of the
    loop between rounds) and before its land phase (``landing``). The land phase lands
    in the order launched whatever order they end in."""

    def __init__(self, launched: list, every: bool = False):
        self._launched = launched
        self._every = every

    def __getattr__(self, name):
        return getattr(asyncio, name)

    async def _all_returned(self):
        while True:
            pending = [flight for flight in self._launched if flight.started and flight.done is None]
            if not pending:
                return
            await Flights.until_any_returns(pending)

    async def sleep(self, delay, *args):
        if self._every:
            await self._all_returned()
        return await asyncio.sleep(delay, *args)

    def landing(self, land):
        """The land phase ``land``, and the landing a round begins with, after every
        transition function launched has returned, with ``every``: a transition function
        on a thread lands in the round it has returned by."""
        async def at_once(ctx, *args, **kwargs):
            if self._every:
                await self._all_returned()
            return await land(ctx, *args, **kwargs)
        return at_once


def _run(seed: int, asynchronous: bool, reference: bool, monkeypatch, threaded: bool = False) -> dict:
    """Run net ``seed`` concurrently, under the sweep as it is or the reference sweep;
    what happened, in order, and the marking it left."""
    log: list = []
    net, context, fires, cap = _net(seed, asynchronous, log, threaded)
    launch, fire_now = Flights._launch, runtime._fire_now
    launched: list = []

    def recorded_launch(net, transition, *args, **kwargs):
        log.append(("launch", transition.name))
        flight = launch(net, transition, *args, **kwargs)
        launched.append(flight)
        return flight

    def recorded_fire_now(ctx, cmd):
        fired = fire_now(ctx, cmd)
        log.append(("fire", cmd.transition, fired))
        return fired

    with monkeypatch.context() as patch:
        if reference:
            patch.setattr(Launching, "maximal_step", staticmethod(_reference_sweep))
        patch.setattr(Flights, "_launch", staticmethod(recorded_launch))
        patch.setattr(runtime, "_fire_now", recorded_fire_now)
        in_order = _InLaunchOrder(launched, every=threaded)
        patch.setattr(runtime, "asyncio", in_order)
        patch.setattr(runtime, "_land_returned", in_order.landing(runtime._land_returned))

        async def go():
            inbox: asyncio.Queue = asyncio.Queue()
            for command in fires:
                inbox.put_nowait(command)
            calls = 0

            def observer(_event, _path, _net):
                nonlocal calls
                calls += 1
                if calls in (3, 6):  # a Fire drained while transition functions may be in flight
                    inbox.put_nowait(Fire(net.transitions[calls % len(net.transitions)].name))

            NetOperations.observe(net, observer)
            ctx = RunContext(net=net, mode=ExecutionMode.CONCURRENT, inbox=inbox, **context)
            try:
                summary = await Runner.run(ctx, stop_after_n_firings=cap)
                return ("returned", summary.quiesced, summary.counts)
            except Exception as error:  # noqa: BLE001 - compared, not handled
                # A repr names a transition function by its address, which differs between
                # the two nets.
                return ("raised", type(error).__name__, re.sub(r" at 0x[0-9a-f]+", "", str(error)))

        ending = asyncio.run(go())
    marking = {
        place.name: ([(token.kind, token.n) for token in place.tokens], list(place.token_ids))
        for place in net.places
    }
    return {"ending": ending, "log": log, "marking": marking, "counts": FiringCounts.by_transition(net)}


@pytest.mark.parametrize(
    "asynchronous, threaded", [(False, False), (True, False), (False, True)],
    ids=["synchronous", "asynchronous", "on threads"],
)
def test_the_sweep_does_what_binding_everything_again_did(asynchronous, threaded, monkeypatch):
    """Sixty random nets: takes of one token and of all with a least, reset arcs, read
    arcs, survey arcs with a least or without, arcs with a filter and arcs paired by
    ``same_key``, any of them sharing a place but two reset arcs or two survey arcs;
    output arcs passing on what an arc took, beside the result in its place or back
    into the place the tokens came from; priorities that are numbers or functions of the
    transition's own arcs and of a parameter, guards of the transition's own arcs and
    of a parameter, every tie-break, net selectors (one that reorders the list it is
    handed, one that asks for a parameter, one that declines, one that answers a name it
    was not offered), auto-concurrency of 1 to 3, a transition switched off, the fuse,
    and ``Fire`` commands, some drained while transition functions are in flight.
    Synchronous transition functions, declared inline, land before the next sweep
    (transition functions on threads of their own run at once, in no fixed order);
    asynchronous ones wait a few turns of the loop, so later sweeps run beside the reads
    of firings still in flight. On threads, each transition counts 1 to 3 calls of its
    transition function for each thread, each on a thread of its own, and the run has 1
    to 3 threads, so a step stops where nothing more fits the thread limit; every firing in flight
    lands before the next sweep."""
    launches = 0
    for seed in range(60):
        expected = _run(seed, asynchronous, True, monkeypatch, threaded)
        actual = _run(seed, asynchronous, False, monkeypatch, threaded)
        assert actual == expected, f"net {seed}"
        launches += sum(1 for entry in actual["log"] if entry[0] == "launch")
    assert launches > 400  # the nets do launch


# --- the cases a kept binding could get wrong --------------------------------------------


def _same(x: int) -> int:
    return x


@pytest.mark.asyncio
async def test_of_two_transitions_after_one_token_only_the_first_launches():
    """``First`` launches and takes the token; ``Second``'s binding, made on the same
    marking, names the token that is gone, and is made again: it does not launch."""
    net = construct([
        Place("In", int, [1]), Place("Out", int),
        Transition("First", _same, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("out", "Out")]),
        Transition("Second", _same, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("out", "Out")]),
    ])
    summary = await Runner.run(RunContext(net=net, mode=ExecutionMode.CONCURRENT))
    assert summary.quiesced is True
    assert FiringCounts.by_transition(net) == {"First": Counts(reserved=1, launched=1, landed=1), "Second": Counts()}
    assert net.place_named("Out").tokens == [1]


@pytest.mark.asyncio
async def test_a_launch_that_takes_from_a_guarded_arcs_place_binds_the_guarded_transition_again():
    """``Gated`` takes from a place of its own and reads ``Signal``; its guard passes
    only a signal above nought, so bound on the first marking it reads the signal 1.
    ``Clear``, launched first, takes that signal, and the token at the front of
    ``Signal`` is now 0. ``Gated`` is bound again, its guard passes no token there, and
    it does not launch; a binding kept from before would hand it the 0."""

    def signal_up(signal: int) -> bool:
        return signal > 0

    def gated(x: int, signal: int) -> int:
        return x

    net = construct([
        Place("Signal", int, [1, 0]), Place("Ticket", int, [0]), Place("Work", int, [7]), Place("Out", int),
        Transition(
            "Clear", lambda x, ticket: x,
            inputs=[Arcs.take("x", "Signal"), Arcs.take("ticket", "Ticket")],
            outputs=[Arcs.output("out", "Out")],
        ),
        Transition(
            "Gated", gated, guard=Guards.function(signal_up),
            inputs=[Arcs.take("x", "Work"), Arcs.read("signal", "Signal")],
            outputs=[Arcs.output("out", "Out")],
        ),
    ])
    summary = await Runner.run(RunContext(net=net, mode=ExecutionMode.CONCURRENT))
    assert summary.quiesced is True
    assert FiringCounts.by_transition(net) == {"Clear": Counts(reserved=1, launched=1, landed=1), "Gated": Counts()}
    assert net.place_named("Work").tokens == [7]
    assert net.place_named("Signal").tokens == [0]
    assert net.place_named("Out").tokens == [1]


@pytest.mark.asyncio
async def test_a_launch_that_reads_a_token_holds_back_a_consumer_of_it_in_the_same_sweep(monkeypatch):
    """``Reader`` takes only its gate, and reads the one token of ``Shared``; the
    launch takes nothing ``Taker``'s binding reads, but its read holds the token
    ``Taker`` would take, so ``Taker`` is bound again, passing over the token, and
    cannot launch until the read lands."""
    order: list[str] = []

    async def reader(box: int, _gate: int) -> int:
        order.append("read starts")
        await asyncio.sleep(0.01)
        order.append("read ends")
        return box

    def taker(box: int) -> int:
        order.append(f"take {box}")
        return box

    net = construct([
        Place("Shared", int, [5]), Place("Gate", int, [0]), Place("Out", int),
        Transition(
            "Reader", reader,
            inputs=[Arcs.read("box", "Shared"), Arcs.take("_gate", "Gate")],
            outputs=[Arcs.output("out", "Out")],
        ),
        Transition(
            "Taker", taker,
            inputs=[Arcs.take("box", "Shared")],
            outputs=[Arcs.output("out", "Out")],
        ),
    ])
    launched: list[list[str]] = []
    sweep = Launching.maximal_step

    def watched(net, *args, **kwargs):
        flights = sweep(net, *args, **kwargs)
        launched.append(sorted({flight.transition.name for flight in net._live.values()}))  # in flight after it
        return flights

    monkeypatch.setattr(Launching, "maximal_step", staticmethod(watched))
    summary = await Runner.run(RunContext(net=net, mode=ExecutionMode.CONCURRENT))
    assert summary.quiesced is True
    assert launched[0] == ["Reader"]
    assert order == ["read starts", "read ends", "take 5"]


@dataclass
class Order:
    courier: str


@dataclass
class Courier:
    name: str


@pytest.mark.asyncio
@pytest.mark.parametrize("source_arc", [Arcs.take, Arcs.read], ids=["taken", "read"])
async def test_a_paired_arc_gets_a_new_binding_when_a_launch_takes_from_the_arc_it_is_paired_with(source_arc):
    """``Load`` pairs an order with the courier it names (``same_key``): the oldest
    order with a courier, ``y`` at the middle of ``Orders``. ``Cancel``, launched first,
    takes the front order, so the order ``y`` moves to the front; a binding kept from
    before would hand ``Load`` the order behind it, ``z``, beside courier ``y``."""
    paired: list[tuple[str, str]] = []

    def load(order: Order, courier: Courier) -> str:
        paired.append((order.courier, courier.name))
        return courier.name

    net = construct([
        Place("Orders", Order, [Order("x"), Order("y"), Order("z")], keys={"courier": Key(lambda o: o.courier, kind=str)}),
        Place("Couriers", Courier, [Courier("y")], keys={"name": Key(lambda c: c.name, kind=str)}),
        Place("Cancelled", Order), Place("Loaded", str),
        Transition(
            "Cancel", lambda order: order,
            inputs=[Arcs.take("order", "Orders")],
            outputs=[Arcs.output("cancelled", "Cancelled")],
        ),
        Transition(
            "Load", load, guard=Guards.same_key(("order", "courier"), ("courier", "name")),
            inputs=[source_arc("order", "Orders"), Arcs.take("courier", "Couriers")],
            outputs=[Arcs.output("loaded", "Loaded")],
        ),
    ])
    await Runner.run(RunContext(net=net, mode=ExecutionMode.CONCURRENT, threads=2), stop_after_n_firings=2)
    assert [order.courier for order in net.place_named("Cancelled").tokens] == ["x"]
    assert paired == [("y", "y")]
