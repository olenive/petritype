"""The engine's reading of a place's limits held to a plain reckoning, on random small
nets with capacities and minimums (``PlaceLimits``).

The reckoning, kept here, works out what each place holds from the firings reserved
or in flight themselves, the tokens each took and read and the most its output arcs
into each place may carry together beyond those, never from what the engine keeps;
and whether each transition is enabled by trying every choice of tokens for its arcs
of a number, then giving a reset arc and a survey arc what is left, against the
arcs, the guard and the limits, as the rules state them. A transition gives its
tokens by arc name, or through a placement function in an order shuffled at each
firing, which changes nothing the reckoning reads. A net drawn with a limit
no firing could ever meet, or with arcs of one transition that may not share a
place, must be refused when it is built, and no other net for that, and is drawn
again. On nets built from a fixed seed, after each of a run of random acts (firings
by name, reservations and their launches, cancellations, and puts and takes from
outside), the engine and the reckoning must agree on what each place holds, on the
room each firing reserved, on which transitions are enabled, on the tokens the
binding a launch would take hands each arc, and on the enabling degree; a
transition that waits for a token in use is refused, nothing changed, for the token
the reckoning says, one it would take or, for a reset arc whose filter is over all,
one its filter would be handed, naming a firing that reads it; a write from outside
is refused exactly where the reckoning says it breaks a limit; and no place ever
holds more than its capacity, nor, once it has reached its minimum, fewer."""

import asyncio
import inspect
import itertools
import random
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

import pytest

from petritype import (
    Arcs, BelowMinimumError, Filters, Guards, HeldByFiringError, Net, NetOperations, NestedNets, NotEnabledError,
    PassOn, Place, PlaceFullError, PlaceLimits, Placement, PlacementFunction, Placements, Results,
    TokensBeingReadError, Transition, TransitionStatuses,
)
from petritype.core.net_components import EnablingDegrees, FiringCounts

from firing_helpers import landed


def even(x: int) -> bool:
    return x % 2 == 0


def small(x: int) -> bool:
    return x < 3


FILTERS: dict[str, Callable[[int], bool]] = {"even": even, "small": small}


def even_all(tokens: list[int]) -> list[int]:
    return [x for x in tokens if even(x)]


def small_all(tokens: list[int]) -> list[int]:
    return [x for x in tokens if small(x)]


# The same filters over all, for a reset arc, handed every token free to the arc.
OVER_ALL: dict[str, Callable[[list[int]], list[int]]] = {"even": even_all, "small": small_all}


@dataclass
class Spec:
    """What the reckoning knows of one transition: each input arc as (name, kind,
    place, count, at_least, filter name), the kind "take" or "read" and the count a
    number or "all", each output arc as built, its guard's arc and bound, its
    auto-concurrency, and the reset arcs whose filter is over all."""

    name: str
    inputs: list[tuple[str, str, str, Any, int, Optional[str]]] = field(default_factory=list)
    outputs: list[Any] = field(default_factory=list)
    guard: Optional[tuple[str, int]] = None
    auto: int = 1
    over_all: set[str] = field(default_factory=set)


def _function(spec: Spec, placed: bool = False) -> Callable[..., Any]:
    """A transition function that gives each output arc the least it allows: one new
    token, two for ``count=2``, as many new tokens as an input arc took, none for a
    range from 0, and every token an arc took passed on. By arc name, or, ``placed``,
    as a dict of the same for a placement function (``_placement``)."""
    lists = {name for name, kind, _p, count, _l, _f in spec.inputs if count != 1}

    def run(**given: Any) -> Any:
        def taken(name: str) -> list[int]:
            value = given[name]
            return value if name in lists else [value]

        by_arc: dict[str, Any] = {}
        for arc in spec.outputs:
            if arc.passes_on is not None:
                by_arc[arc.name] = [PassOn(token) for token in taken(arc.passes_on)]
            elif arc.at_least == 0:
                by_arc[arc.name] = None
            elif arc.count is not None and not isinstance(arc.count, int):
                by_arc[arc.name] = [token + 1 for token in taken(arc.count.arc)]
            elif arc.count == 2:
                by_arc[arc.name] = [1, 2]
            else:
                by_arc[arc.name] = 7
        return by_arc if placed else Results(**by_arc)

    names = [name for name, *_rest in spec.inputs]
    returned = dict[str, Any] if placed else Results
    run.__signature__ = inspect.Signature(  # type: ignore[attr-defined]
        [inspect.Parameter(name, inspect.Parameter.KEYWORD_ONLY) for name in names],
        return_annotation=returned,
    )
    run.__annotations__ = {name: (list[int] if name in lists else int) for name in names} | {"return": returned}
    return run


def _placement(spec: Spec, seed: str) -> PlacementFunction:
    """A placement function for ``spec``'s function given ``placed``
    (``_function``): each token it gives an arc as a pair, ``None`` none, in an
    order shuffled afresh at each firing from ``seed``."""
    order = random.Random(seed)

    def placed(by_arc: dict[str, Any]) -> Placement:
        pairs = [
            (name, token) for name, value in by_arc.items()
            for token in (value if isinstance(value, list) else [] if value is None else [value])
        ]
        order.shuffle(pairs)
        return Placement(pairs)

    return Placements.function(placed, name=f"placed_{spec.name}")


def _guard(spec: Spec) -> Any:
    assert spec.guard is not None
    arc, bound = spec.guard
    is_list = next(count for name, _k, _p, count, _l, _f in spec.inputs if name == arc) != 1

    def fits(**given: Any) -> bool:
        tokens = given[arc] if is_list else [given[arc]]
        return sum(tokens) <= bound

    fits.__signature__ = inspect.Signature(  # type: ignore[attr-defined]
        [inspect.Parameter(arc, inspect.Parameter.KEYWORD_ONLY)]
    )
    return Guards.function(fits, name=f"{spec.name}_fits")


def _declared_most(spec: Spec, arc: Any) -> int:
    """The most an output arc of ``spec`` may carry, as the build judges it and as a
    reset arc's share counts the other output arcs (``places.md`` 11, 15): a fixed
    number, as many as an input arc that takes a fixed number, or, following an arc
    that takes all, that arc's least."""
    named = Arcs.counted_by(arc)
    if named is None:
        most = Arcs.allows(arc)[1]
    else:
        count, at_least = next((count, at_least) for name, _k, _p, count, at_least, _f in spec.inputs if name == named)
        most = Arcs.allows(arc, at_least if count == "all" else count)[1]
    assert most is not None
    return most


def never_met(places: list[Place], specs: dict[str, Spec]) -> Optional[str]:
    """A limit no firing of ``specs`` could ever meet, in words, or ``None``, judged
    against a place with a capacity (``places.md`` 15): the arcs of one transition
    that take fixed numbers there, or all with a least, n in all, and those that read
    fixed numbers there, or all with a least, r in all, where n plus the larger of the
    minimum and r is above the capacity, a firing needing that many present; or the
    mosts of its output arcs into the place above the capacity in all, each a fixed
    number, as many as an input arc that takes a fixed number, or, following one that
    takes all, that arc's least."""
    by_name = {place.name: place for place in places}
    for spec in specs.values():
        taken: dict[str, int] = {}
        read: dict[str, int] = {}
        for _name, kind, place, count, at_least, _f in spec.inputs:
            into = taken if kind == "take" else read
            into[place] = into.get(place, 0) + (at_least if count == "all" else count)
        for place in {*taken, *read}:
            node = by_name[place]
            needs = taken.get(place, 0) + max(node.minimum, read.get(place, 0))
            if node.capacity is not None and needs > node.capacity:
                return f"{spec.name} takes {taken.get(place, 0)} from {place} and reads {read.get(place, 0)}"
        mosts: dict[str, int] = {}
        for arc in spec.outputs:
            mosts[arc.place] = mosts.get(arc.place, 0) + _declared_most(spec, arc)
        for place, most in mosts.items():
            capacity = by_name[place].capacity
            if capacity is not None and most > capacity:
                return f"{spec.name}'s output arcs carry {most} into {place}"
    return None


def refused_pairs(specs: dict[str, Spec]) -> list[tuple[str, str]]:
    """Each two arcs of one transition that may not share a place, in words, and what
    the builder's refusal says: two reset arcs, or two survey arcs, on one place
    (``arcs.md`` 10); two output arcs into one place that both carry new tokens, or
    both pass on one input arc (``arcs.md`` 22)."""
    found: list[tuple[str, str]] = []
    for spec in specs.values():
        every: set[tuple[str, str]] = set()
        for _name, kind, place, count, _l, _f in spec.inputs:
            if count == "all" and (kind, place) in every:
                found.append((f"{spec.name} has two arcs that {kind} all from {place}", "one arc takes all and one reads all"))
            if count == "all":
                every.add((kind, place))
        carried: set[tuple[str, Optional[str]]] = set()
        for arc in spec.outputs:
            if (arc.place, arc.passes_on) in carried and arc.passes_on is None:
                found.append((f"{spec.name} has two output arcs of new tokens into {arc.place}", "carries new tokens"))
            elif (arc.place, arc.passes_on) in carried:
                found.append((f"{spec.name} passes {arc.passes_on} on twice into {arc.place}", "passes on each input arc"))
            carried.add((arc.place, arc.passes_on))
    return found


def _net(seed: int) -> tuple[Optional[tuple[Net, dict[str, Spec]]], int, int]:
    """A random small net with limits, or ``None`` where the builder refuses it; how
    many nets were drawn before it with a limit no firing could ever meet
    (``never_met``), and how many with arcs that may not share a place
    (``refused_pairs``), each of which the builder must refuse, and no other for that."""
    refused = paired = 0
    for attempt in itertools.count():
        where = f"net {seed}.{attempt}"
        rng = random.Random(seed if attempt == 0 else f"{seed}.{attempt}")
        places, specs, transitions = _draw(rng)
        never = never_met(places, specs)
        pairs = refused_pairs(specs)
        try:
            net = NetOperations.build([*places, *transitions], exposed=True)
        except (ValueError, TypeError) as error:
            said = str(error)
            if pairs:  # refused for one of the pairs, or, where it has one too, for a limit never met
                assert any(refusal in said for _w, refusal in pairs) or never is not None and "could never be enabled" in said, (
                    f"{where}: {pairs}, refused: {error}"
                )
                paired += 1
                continue
            if never is not None:
                assert "could never be enabled" in said, f"{where}: {never}, refused: {error}"
                refused += 1
                continue
            assert "could never be enabled" not in said, f"{where} refused: {error}"
            return None, refused, paired
        assert not pairs, f"{where} built though {pairs}"
        assert never is None, f"{where} built though {never}"
        return (net, specs), refused, paired
    raise AssertionError("unreachable")


def _draw(rng: random.Random) -> tuple[list[Place], dict[str, Spec], list[Transition]]:
    """The places, the specs of the transitions with input arcs, and those
    transitions, of a random small net with limits. Any input arcs of a transition
    may share a place, a second reset arc or survey arc there now and then; its
    output arcs may share a place where each carries something else, and now and
    then two of new tokens, or two passing on one input arc, do."""
    names = [f"P{i}" for i in range(rng.randint(3, 4))]
    places = []
    for name in names:
        capacity = None if rng.random() < 0.4 else rng.randint(1, 4)
        minimum = 0 if rng.random() < 0.5 else rng.randint(1, 2)
        if capacity is not None:
            minimum = min(minimum, capacity)
        tokens = [rng.randint(0, 5) for _ in range(rng.randint(0, capacity if capacity is not None else 4))]
        places.append(Place(name, int, tokens, capacity=capacity, minimum=minimum))
    specs: dict[str, Spec] = {}
    transitions = []
    for t in range(rng.randint(2, 4)):
        spec = Spec(f"T{t}", auto=rng.choice((1, 1, 2)))
        for i in range(rng.randint(1, 3)):
            kind = rng.choice(("take", "take", "take2", "all", "all_least", "read", "read", "survey"))
            place = rng.choice(names)
            every = "read" if kind == "survey" else "take" if kind in ("all", "all_least") else None
            if any((k, p, c) == (every, place, "all") for _n, k, p, c, _l, _f in spec.inputs) and rng.random() < 0.85:
                continue  # a second reset arc or survey arc on one place, refused, only now and then
            filter = rng.choice((None, None, "even", "small"))
            arc = f"a{i}"
            if kind == "take":
                spec.inputs.append((arc, "take", place, 1, 0, filter))
            elif kind == "take2":
                spec.inputs.append((arc, "take", place, 2, 0, filter))
            elif kind == "all":
                spec.inputs.append((arc, "take", place, "all", 0, filter))
            elif kind == "all_least":
                spec.inputs.append((arc, "take", place, "all", rng.randint(1, 3), filter))
            elif kind == "survey":
                spec.inputs.append((arc, "read", place, "all", rng.choice((0, 0, 1, 2)), filter))
            else:
                spec.inputs.append((arc, "read", place, 1, 0, filter))
        takes = {name: place for name, kind, place, _c, _l, _f in spec.inputs if kind == "take"}
        resets = [name for name, _k, _p, count, _l, _f in spec.inputs if count == "all" and name in takes]
        passed: dict[str, str] = {}  # a token taken once is passed on along one arc: into which place
        fed: set[str] = set()  # places an output arc of new tokens enters
        if resets and rng.random() < 0.4:  # two arcs into one place, one or both following a reset arc
            reset, place = rng.choice(resets), rng.choice(names)
            others = [name for name in takes if name != reset]
            pattern = rng.choice(("twice", "twice", "beside new", "beside passed")[:4 if others else 3])
            source = rng.choice(others) if pattern == "beside passed" else reset
            if pattern == "beside new":
                new = Arcs.output("s0", place, count=rng.choice((1, 2)))
            elif rng.random() < 0.5:
                new = Arcs.output("s0", place, count=Arcs.as_many_as(reset))
            else:
                new = Arcs.output("s0", place, at_least=0, at_most=Arcs.as_many_as(reset))
            spec.outputs += rng.sample([new, Arcs.output("s1", place, passes_on=source)], 2)
            passed[source] = place
            fed.add(place)
        for j in range(rng.randint(0, 3)):
            choice = rng.choice(("plain", "plain", "two", "range", "as_many", "most_as_many", "passes_on", "passes_on"))
            name = f"o{j}"
            unpassed = [take for take in takes if take not in passed]
            if choice in ("as_many", "most_as_many") and not takes or choice == "passes_on" and not unpassed:
                choice = "plain"
            if choice == "passes_on":
                source = rng.choice(unpassed)
                if passed and rng.random() < 0.05:  # a second arc passing one input arc on into its place: refused
                    source = rng.choice(list(passed))
                    place = passed[source]
                else:  # back into its own place, beside an arc that follows it or another, or anywhere
                    beside = [arc.place for arc in spec.outputs if Arcs.counted_by(arc) == source]
                    place = rng.choice([takes[source], *beside * 3, *(arc.place for arc in spec.outputs), *names])
                passed.setdefault(source, place)
                spec.outputs.append(Arcs.output(name, place, passes_on=source))
                continue
            place = rng.choice([*(arc.place for arc in spec.outputs), *names])
            if place in fed and rng.random() < 0.9:
                place = rng.choice([other for other in names if other not in fed] or names)
            fed.add(place)  # a second arc of new tokens into one place, refused, only now and then
            if choice == "plain":
                arc = Arcs.output(name, place)
            elif choice == "two":
                arc = Arcs.output(name, place, count=2)
            elif choice == "range":
                arc = Arcs.output(name, place, at_least=0, at_most=rng.randint(1, 2))
            elif choice == "as_many":
                arc = Arcs.output(name, place, count=Arcs.as_many_as(rng.choice(list(takes))))
            else:
                arc = Arcs.output(name, place, at_least=0, at_most=Arcs.as_many_as(rng.choice(list(takes))))
            spec.outputs.append(arc)
        if spec.inputs and rng.random() < 0.3:
            spec.guard = (rng.choice([name for name, *_rest in spec.inputs]), rng.randint(2, 8))
        specs[spec.name] = spec
        if not spec.inputs:
            continue
        inputs = []
        # Whether a reset arc's filter is over all, drawn apart from ``rng``, which draws the same nets as before.
        apart = random.Random(f"{rng.getstate()[1][:8]} {spec.name} over all")
        for name, kind, place, count, at_least, filter in spec.inputs:
            made = Arcs.take if kind == "take" else Arcs.read
            settings: dict[str, Any] = {"list_of": None if count == 1 else count}
            if at_least:
                settings["at_least"] = at_least
            if filter is not None and kind == "take" and count == "all" and apart.random() < 0.5:
                spec.over_all.add(name)
                settings["filter"] = Filters.over_all(OVER_ALL[filter])
            elif filter is not None:
                settings["filter"] = Filters.function(FILTERS[filter])
            inputs.append(made(name, place, **settings))
        # Whether it gives its tokens through a placement function, drawn apart from ``rng``,
        # which draws the same nets as before.
        placing = random.Random(f"{rng.getstate()[1][:8]} {spec.name}")
        placed = placing.random() < 0.5
        transitions.append(Transition(
            spec.name, _function(spec, placed), inline=True, inputs=inputs, outputs=spec.outputs,
            placement_function=_placement(spec, str(placing.random())) if placed else None,
            guard=_guard(spec) if spec.guard else None, auto_concurrency=spec.auto,
            waits_for_launch=rng.random() < 0.4,
        ))
    # Beside a reset arc whose filter is over all, a transition that reads a token at its place and waits for its
    # launch, drawn apart from ``rng``, which draws the same nets as before: while a firing of it is reserved, the
    # reset arc waits for that token, one its filter would be handed or one it would take (``arcs.md`` 6).
    over = [place for spec in specs.values() for arc, _k, place, *_rest in spec.inputs if arc in spec.over_all]
    if over:
        place = random.Random(f"{rng.getstate()[1][:8]} reader").choice(over)
        reader = Spec("Reader", inputs=[("a0", "read", place, 1, 0, None)])
        specs[reader.name] = reader
        transitions.append(Transition(
            reader.name, _function(reader), inline=True, inputs=[Arcs.read("a0", place)], waits_for_launch=True,
        ))
    return places, {name: spec for name, spec in specs.items() if spec.inputs}, transitions


# --- the reckoning -----------------------------------------------------------------------


def _most(arc: Any, took: dict[str, int]) -> int:
    named = Arcs.counted_by(arc)
    most = Arcs.allows(arc, took.get(named, 0) if named is not None else None)[1]
    assert most is not None
    return most


def _mosts(outputs: list[Any], took: dict[str, int]) -> dict[str, int]:
    """The sum of the mosts of ``outputs`` into each place, as many as an input arc
    read as what it took (``places.md`` 8)."""
    found: dict[str, int] = {}
    for arc in outputs:
        found[arc.place] = found.get(arc.place, 0) + _most(arc, took)
    return found


def firings(net: Net) -> tuple[dict[str, tuple[int, int]], dict[int, tuple[tuple[str, int], ...]]]:
    """What each place holds, worked out from the firings reserved or in flight, as
    (out, coming): coming, only in a place with a capacity, is the sum of the mosts
    of each firing's output arcs into it beyond the tokens that firing took from it.
    And the room each of those firings reserved, by its id: that room by place, in
    the order of its output arcs, where it is more than none."""
    found = {place.name: [0, 0] for place in net.places}
    rooms: dict[int, tuple[tuple[str, int], ...]] = {}
    for firing, flight in list(net._live.items()):
        firing_ids = flight.firing_ids
        took = {name: len(tokens) for name, tokens in firing_ids.taken.items()}
        out: dict[str, int] = {}
        for name, (key, _ids) in firing_ids.consumed.items():
            out[key] = out.get(key, 0) + took[name]
        coming = {
            place: max(most - out.get(place, 0), 0)
            for place, most in _mosts(flight.transition.outputs, took).items()
            if net.place(place).capacity is not None
        }
        for place in set(out) | set(coming):
            found[place][0] += out.get(place, 0)
            found[place][1] += coming.get(place, 0)
        rooms[firing] = tuple(
            (place, coming[place]) for place in dict.fromkeys(arc.place for arc in flight.transition.outputs)
            if coming.get(place, 0)
        )
    return {name: (entry[0], entry[1]) for name, entry in found.items()}, rooms


def in_use(net: Net) -> dict[str, set[int]]:
    """The tokens in use to an arc that takes, by place, as indices: those a firing
    reserved or in flight reads (``enabling.md`` 8)."""
    found: dict[str, set[int]] = {}
    for flight in list(net._live.values()):
        for key, token_id in flight.firing_ids.read:
            found.setdefault(key, set()).add(net.place(key).token_ids.index(token_id))
    return found


def held(net: Net) -> dict[str, tuple[int, int]]:
    """What each place holds over the firings reserved or in flight (``firings``)."""
    return firings(net)[0]


def waits_for(
    net: Net, spec: Spec, binding: dict[str, tuple[int, ...]], use: dict[str, set[int]],
) -> Optional[tuple[str, str, set[int]]]:
    """What a fire of ``spec``'s transition, waiting with ``binding``, the oldest
    counting the tokens in ``use``, is refused for: the first arc that takes, in
    declaration order, with a token in use among those it would take, else, for a
    filter over all, among those the arcs of a number leave in its place
    (``arcs.md`` 6); the words, the place and those tokens in use."""
    numbers = {name for name, _k, _p, count, _l, _f in spec.inputs if count != "all"}
    for name, kind, place, *_rest in spec.inputs:
        if kind != "take":
            continue
        busy = use.get(place, set())
        if busy.intersection(binding[name]):
            return "a token it would take", place, busy.intersection(binding[name])
        if name in spec.over_all:
            left = set(range(len(net.place(place).tokens))) - {
                index for other, _k, at, *_rest in spec.inputs if other in numbers and at == place
                for index in binding[other]
            }
            if busy & left:
                return "a token its filter would be handed", place, busy & left
    return None


async def refused_for_a_token_in_use(
    net: Net, spec: Spec, binding: dict[str, tuple[int, ...]], where: str,
) -> bool:
    """Fire ``spec``'s transition, which the reckoning finds enabled with ``binding``
    and waiting for a token in use, and check the refusal: ``TokensBeingReadError``,
    saying what it waits for (``waits_for``) and naming a firing that reads one of
    those tokens, nothing changed. Whether it waits for a token only a filter over all
    would be handed."""
    said = waits_for(net, spec, binding, in_use(net))
    assert said is not None, f"{where}: {spec.name} waits for no token in use"
    what, place, tokens = said
    marking = [list(each.tokens) for each in net.places]
    with pytest.raises(TokensBeingReadError) as refused:
        await NetOperations.fire(net, spec.name)
    error = refused.value
    told = f"{where}: {spec.name} refused: {error}"
    assert f"reads {what}, until" in str(error) and error.firing in net._live, told
    reader = net._live[error.firing]
    assert reader.transition.name == error.holder, told
    ids = net.place(place).token_ids
    assert any(key == place and ids.index(token) in tokens for key, token in reader.firing_ids.read), told
    assert [list(each.tokens) for each in net.places] == marking, told
    return what == "a token its filter would be handed"


def _taken_by_numbers(spec: Spec) -> dict[str, int]:
    """What the arcs of ``spec`` that take a fixed number take from each place."""
    found: dict[str, int] = {}
    for _name, kind, place, count, _l, _f in spec.inputs:
        if kind == "take" and count != "all":
            found[place] = found.get(place, 0) + count
    return found


def _share(spec: Spec, name: str, place: str, present: int, minimum: int, room_in: Callable[[str], Optional[int]]) -> Optional[int]:
    """The most reset arc ``name`` of ``spec`` on ``place`` may take (``places.md``
    11), ``None`` for no bound: the tokens present less the minimum and less what the
    arcs of a number take there; and, for each other place with a capacity fed by
    output arcs that follow it, the room there plus what the arcs of a number take
    from it, less the mosts of the other output arcs into it, shared among the arcs
    that follow it."""
    numbers = _taken_by_numbers(spec)
    found = [max(present - minimum - numbers.get(place, 0), 0)]
    for fed in dict.fromkeys(arc.place for arc in spec.outputs if Arcs.counted_by(arc) == name):
        room = room_in(fed)
        if fed == place or room is None:  # an output arc back into its own place sets no bound
            continue
        following = [arc for arc in spec.outputs if arc.place == fed and Arcs.counted_by(arc) == name]
        others = sum(_declared_most(spec, arc) for arc in spec.outputs if arc.place == fed and arc not in following)
        found.append(max((room + numbers.get(fed, 0) - others) // len(following), 0))
    return min(found)


def reckon(
    net: Net, spec: Spec, holds: dict[str, tuple[int, int]], use: Optional[dict[str, set[int]]] = None,
    aside: Optional[dict[str, set[int]]] = None, coming: Optional[dict[str, int]] = None,
) -> Optional[dict[str, tuple[int, ...]]]:
    """The tokens each input arc of ``spec`` is handed, as indices, in the first
    choice of tokens that fits, or ``None`` when none does: the arcs of a number in
    declaration order, each trying every choice of the tokens its filter accepts that
    no earlier arc chose, oldest first, an arc that takes passing over those in
    ``use``; then each reset arc what its filter accepts of the rest that may leave
    (``_share``), no choice where one of those is in ``use``, or, for a filter over
    all, one of the rest, and each survey arc what is left (``arcs.md`` 6, 10,
    ``enabling.md`` 1-3); then the limits and the guard
    (``places.md`` 8, 9). ``aside`` is what firings counted before take, by place, and
    ``coming`` the room they hold beyond that."""
    use, aside, coming = use or {}, aside or {}, coming or {}
    numbers = [arc for arc in spec.inputs if arc[3] != "all"]
    every = sorted((arc for arc in spec.inputs if arc[3] == "all"), key=lambda arc: arc[1] == "read")

    def present(place: str) -> list[int]:
        return [index for index in range(len(net.place(place).tokens)) if index not in aside.get(place, ())]

    def accepted(place: str, filter: Optional[str], chosen: set[int]) -> list[int]:
        tokens = net.place(place).tokens
        return [
            index for index in present(place)
            if index not in chosen and (filter is None or FILTERS[filter](tokens[index]))
        ]

    def room_in(place: str) -> Optional[int]:
        node = net.place(place)
        if node.capacity is None:
            return None
        return node.capacity - len(node.tokens) - sum(holds[place]) - coming.get(place, 0)

    def fits(choice: dict[str, tuple[int, ...]]) -> bool:
        took = {name: len(indices) for name, indices in choice.items()}
        taken: dict[str, int] = {}
        for name, kind, place, *_rest in spec.inputs:
            if kind == "take":
                taken[place] = taken.get(place, 0) + took[name]
        for place, number in taken.items():
            minimum = net.place(place).minimum
            if number and minimum and len(present(place)) - number < minimum:
                return False
        for place, most in _mosts(spec.outputs, took).items():
            left = room_in(place)
            needs = most - taken.get(place, 0)
            if left is not None and needs > 0 and needs > left:
                return False
        if spec.guard is not None:
            arc, bound = spec.guard
            place = next(place for name, _k, place, *_rest in spec.inputs if name == arc)
            tokens = net.place(place).tokens
            if sum(tokens[index] for index in choice[arc]) > bound:
                return False
        return True

    def rest(choice: dict[str, tuple[int, ...]], chosen: dict[str, set[int]]) -> Optional[dict[str, tuple[int, ...]]]:
        choice, chosen = dict(choice), {place: set(indices) for place, indices in chosen.items()}
        for name, kind, place, _c, at_least, filter in every:
            free = accepted(place, filter, chosen.get(place, set()))
            # A filter over all is handed no token in use, so it waits while any token the other arcs leave is.
            if name in spec.over_all and any(
                index in use.get(place, ()) for index in accepted(place, None, chosen.get(place, set()))
            ):
                return None
            if kind == "take":
                most = _share(spec, name, place, len(present(place)), net.place(place).minimum, room_in)
                free = free if most is None else free[:most]
                if any(index in use.get(place, ()) for index in free):
                    return None
            if len(free) < at_least:
                return None
            choice[name] = tuple(free)
            chosen.setdefault(place, set()).update(free)
        return {name: choice[name] for name, *_rest in spec.inputs} if fits(choice) else None

    def tries(at: int, choice: dict[str, tuple[int, ...]], chosen: dict[str, set[int]]) -> Optional[dict[str, tuple[int, ...]]]:
        if at == len(numbers):
            return rest(choice, chosen)
        name, kind, place, count, _least, filter = numbers[at]
        free = [
            index for index in accepted(place, filter, chosen.get(place, set()))
            if kind == "read" or index not in use.get(place, ())
        ]
        for option in itertools.combinations(free, count):
            within = {**chosen, place: chosen.get(place, set()) | set(option)}
            found = tries(at + 1, {**choice, name: option}, within)
            if found is not None:
                return found
        return None

    return tries(0, {}, {})


def reckon_degree(net: Net, spec: Spec, holds: dict[str, tuple[int, int]], use: dict[str, set[int]]) -> int:
    """The enabling degree (``enabling.md`` 7): firings counted one after another
    while auto-concurrency allows, each the first choice that fits with the tokens in
    ``use`` passed over, setting aside what it takes, holding what it reads in use to
    an arc that takes, and holding the room it reserves."""
    allowed = spec.auto - FiringCounts.of_transition(net, spec.name).unended
    use = {place: set(indices) for place, indices in use.items()}
    aside: dict[str, set[int]] = {}
    coming: dict[str, int] = {}
    degree = 0
    while degree < allowed:
        found = reckon(net, spec, holds, use, aside, coming)
        if found is None:
            break
        took = {name: len(indices) for name, indices in found.items()}
        taken: dict[str, int] = {}
        for name, kind, place, *_rest in spec.inputs:
            (aside if kind == "take" else use).setdefault(place, set()).update(found[name])
            if kind == "take":
                taken[place] = taken.get(place, 0) + took[name]
        for place, most in _mosts(spec.outputs, took).items():
            if net.place(place).capacity is not None:
                coming[place] = coming.get(place, 0) + max(most - taken.get(place, 0), 0)
        degree += 1
    return degree


# --- the comparison ----------------------------------------------------------------------


def _compare(
    net: Net, specs: dict[str, Spec], seed: int, step: int,
) -> tuple[dict[str, Optional[dict[str, tuple[int, ...]]]], list[str]]:
    """The engine held to the reckoning; the binding of each transition the reckoning
    finds enabled, else ``None``, and those of them that wait for a token in use."""
    holds, rooms = firings(net)
    where = f"net {seed}, after act {step}"
    for place in net.places:
        holding = PlaceLimits.holding(net, place.name)
        out, coming = holds[place.name]
        if place.capacity is not None:
            assert (holding.out, holding.coming, holding.held) == (out, coming, len(place.tokens) + out + coming), where
            assert holding.held <= place.capacity, f"{where}: place {place.name} over its capacity"
            assert holding.room == place.capacity - holding.held
        else:
            assert (holding.out, holding.coming, holding.room) == (out, 0, None), where
    told = {
        firing.firing: firing.room_reserved
        for firing in (*NetOperations.firings_in_flight(net), *NetOperations.firings_reserved(net))
    }
    assert told == rooms, f"{where}: the room each firing reserved"
    found: dict[str, Optional[dict[str, tuple[int, ...]]]] = {}
    waiting: list[str] = []
    statuses = TransitionStatuses.of_net(net)
    use = in_use(net)
    for name, spec in specs.items():
        free = FiringCounts.of_transition(net, name).unended < spec.auto
        reckoned = reckon(net, spec, holds) if free else None
        found[name] = reckoned
        assert statuses[name].enabling.enabled == (reckoned is not None), f"{where}: {name} enabled"
        if reckoned is None:
            continue
        degree = reckon_degree(net, spec, holds, use)
        assert statuses[name].enabling.enabling_degree == degree, f"{where}: {name}'s degree"
        transition = net.transition_named(name)
        assert transition is not None
        binding, launchable = EnablingDegrees.oldest(net, transition)
        assert binding is not None and launchable == (degree > 0), f"{where}: {name} launchable"
        if not launchable:
            waiting.append(name)
        # The binding a launch would take, or, waiting for a free token, the oldest counting those in use.
        expected = reckon(net, spec, holds, use) if launchable else reckoned
        assert expected is not None
        handed = {item.arc.name: tuple(item.indices) for item in (*binding.incoming, *binding.reads)}
        assert handed == expected, f"{where}: the tokens {name}'s binding hands each arc"
    return found, waiting


async def _compare_and_refuse(net: Net, specs: dict[str, Spec], seed: int, step: int) -> tuple[
    dict[str, Optional[dict[str, tuple[int, ...]]]], list[str], int,
]:
    """``_compare``, then each transition that waits for a token in use fired and refused
    for it (``refused_for_a_token_in_use``); how many of those wait for a token only a
    filter over all would be handed."""
    found, waiting = _compare(net, specs, seed, step)
    handed = 0
    for name in waiting:
        binding = found[name]
        assert binding is not None
        handed += await refused_for_a_token_in_use(net, specs[name], binding, f"net {seed}, after act {step}")
    return found, waiting, handed


async def _acts(net: Net, specs: dict[str, Spec], seed: int) -> tuple[int, int, int, int]:
    """Twenty random acts on ``net``, the engine and the reckoning compared before each
    and after the last, and each transition that waits for a token in use refused for
    it; how many acts were made, how many transitions found enabled, how many found
    waiting for a token in use, and how many of those for one only a filter over all
    would be handed. Output arcs that share a place may double what a place with no
    capacity holds at each firing, so the acts stop once a place holds more than a
    dozen tokens, which every choice of them would make slow to try."""
    rng = random.Random(10_000 + seed)
    reached = {place.name: len(place.tokens) >= place.minimum for place in net.places}
    acts = enabled = waited = handed = 0
    for step in range(20):
        found, waiting, filtered = await _compare_and_refuse(net, specs, seed, step)
        enabled += sum(1 for each in found.values() if each is not None)
        waited += len(waiting)
        handed += filtered
        if max(len(place.tokens) for place in net.places) > 12:
            return acts, enabled, waited, handed
        for place in net.places:
            if reached[place.name]:
                assert len(place.tokens) >= place.minimum, f"net {seed}: {place.name} below its minimum"
            reached[place.name] = reached[place.name] or len(place.tokens) >= place.minimum
        roll = rng.random()
        if roll < 0.55:
            ready = [name for name, each in found.items() if each is not None]
            if not ready:
                continue
            name = rng.choice(ready)
            if name in waiting:
                continue  # refused for a token in use, as checked above
            try:
                firing = await NetOperations.fire(net, name)
            except NotEnabledError as error:
                raise AssertionError(f"net {seed}: {name} enabled and refused: {error}") from None
            assert firing is not None
            if firing.outcome is not None:
                landed(firing)
            acts += 1
        elif roll < 0.7:
            reserved = NetOperations.firings_reserved(net)
            if reserved:
                landed(await NetOperations.launch(net, firing=rng.choice(reserved).firing, wait=True))
                acts += 1
        elif roll < 0.75:
            await NetOperations.cancel_in_flight(net)
            acts += 1
        else:
            place = net.place(rng.choice([place.name for place in net.places]))
            number = rng.randint(1, 2)
            holds = held(net)
            present = len(place.tokens)
            if rng.random() < 0.5:
                if place.capacity is not None and present + sum(holds[place.name]) + number > place.capacity:
                    with pytest.raises(PlaceFullError):
                        NestedNets.put(net, place.name, [3] * number)
                else:
                    NestedNets.put(net, place.name, [3] * number)
            elif number <= present:
                below = bool(place.minimum) and present - number < place.minimum
                try:
                    NestedNets.take(net, place.name, number)
                except HeldByFiringError:
                    continue  # a firing reads the token: no limit's business
                except BelowMinimumError:
                    assert below, f"net {seed}: a take from {place.name} refused for its minimum"
                else:
                    assert not below, f"net {seed}: a take from {place.name} below its minimum"
            acts += 1
    _found, waiting, filtered = await _compare_and_refuse(net, specs, seed, 20)
    return acts, enabled, waited + len(waiting), handed + filtered


@pytest.mark.parametrize("block", range(4))
def test_the_engine_reads_the_limits_as_the_plain_reckoning_does(block: int):
    """Two hundred random nets, fifty for each block, of three or four places, each with a capacity or none and a
    minimum of 0 to 2, and two to four transitions: arcs that take one or two tokens
    or all with a least or none, read arcs and survey arcs, any of them sharing a place
    now and then, filters, a reset arc's now and then over all, guards, auto-concurrency 1 or 2, transitions that wait for
    their launch; output arcs of one token, two, a range from none, as many as an
    input arc took as a count or a most, and passing on, sharing a place now and then
    where each carries something else. A net drawn with a limit no firing could ever
    meet, or with arcs that may not share a place, is refused and drawn again. Beside
    a reset arc whose filter is over all, a transition that reads at its place and
    waits for its launch, so that the reset arc waits for a token in use. Twenty acts
    each."""
    built = refused = paired = acts = enabled = shared_in = shared_out = waited = handed = 0
    for seed in range(block * 50, block * 50 + 50):
        made, never, pairs = _net(seed)
        refused += never
        paired += pairs
        if made is None:
            continue
        built += 1
        for spec in made[1].values():
            shared_in += len({place for _n, _k, place, *_rest in spec.inputs}) < len(spec.inputs)
            shared_out += len({arc.place for arc in spec.outputs}) < len(spec.outputs)
        made_acts, made_enabled, made_waited, made_handed = asyncio.run(_acts(*made, seed))
        acts += made_acts
        enabled += made_enabled
        waited += made_waited
        handed += made_handed
    assert built >= 40, "the nets are built"
    assert refused >= 5, "nets with a limit no firing could ever meet are drawn, and refused"
    assert paired >= 2, "nets with arcs that may not share a place are drawn, and refused"
    assert shared_in >= 15 and shared_out >= 15, "input arcs share places, and output arcs do"
    assert acts >= 300 and enabled >= 300, "the nets do something"
    assert waited >= 20 and handed >= 5, "transitions wait for a token in use, a few for one only a filter is handed"
