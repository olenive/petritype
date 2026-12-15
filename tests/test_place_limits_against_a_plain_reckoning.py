"""The engine's reading of a place's limits held to a plain reckoning, on random small
nets with capacities and minimums (``PlaceLimits``).

The reckoning, kept here, works out what each place holds from the firings reserved
or in flight themselves, the tokens each took and the most each of its output arcs
may carry beyond those, never from what the engine keeps; and whether each
transition is enabled by trying every choice of tokens for its arcs against the
arcs, the guard and the limits, as the rules state them. A net drawn with a limit
no firing could ever meet must be refused when it is built, and no other net for
that, and is drawn again. On nets built from a fixed seed, after each of a run of
random acts (firings by name, reservations and their launches, cancellations, and
puts and takes from outside), the engine and the reckoning must agree on what each
place holds, on the room each firing reserved, on which transitions are enabled,
on how many tokens an arc that takes all takes, and, for a transition with no
guard and its arcs on places of their own, on the enabling degree; a write from
outside is refused exactly where the reckoning says it breaks a limit; and no
place ever holds more than its capacity, nor, once it has reached its minimum,
fewer."""

import asyncio
import inspect
import itertools
import random
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

import pytest

from petritype import (
    Arcs, BelowMinimumError, Filters, Guards, HeldByBodyError, Net, NetOperations, NestedNets, NotEnabledError, PassOn, Place,
    PlaceFullError, PlaceLimits, Results, Transition,
)
from petritype.core.net_components import EnablingDegrees, FiringCounts

from firing_helpers import landed


def even(x: int) -> bool:
    return x % 2 == 0


def small(x: int) -> bool:
    return x < 3


FILTERS: dict[str, Callable[[int], bool]] = {"even": even, "small": small}


@dataclass
class Spec:
    """What the reckoning knows of one transition: each input arc as (name, kind,
    place, count, at_least, filter name), each output arc as built, its guard's arc and
    bound, its auto-concurrency."""

    name: str
    inputs: list[tuple[str, str, str, Any, int, Optional[str]]] = field(default_factory=list)
    outputs: list[Any] = field(default_factory=list)
    guard: Optional[tuple[str, int]] = None
    auto: int = 1


def _body(spec: Spec) -> Callable[..., Results]:
    """A body that gives each output arc the least it allows: one new token, two for
    ``count=2``, as many new tokens as an input arc took, none for a range from 0, and
    every token an arc took passed on."""
    lists = {name for name, kind, _p, count, _l, _f in spec.inputs if count != 1}

    def run(**given: Any) -> Results:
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
        return Results(**by_arc)

    names = [name for name, *_rest in spec.inputs]
    run.__signature__ = inspect.Signature(  # type: ignore[attr-defined]
        [inspect.Parameter(name, inspect.Parameter.KEYWORD_ONLY) for name in names],
        return_annotation=Results,
    )
    run.__annotations__ = {name: (list[int] if name in lists else int) for name in names} | {"return": Results}
    return run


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


def never_met(places: list[Place], specs: dict[str, Spec]) -> Optional[str]:
    """A limit no firing of ``specs`` could ever meet, in words, or ``None``, judged
    against a place with a capacity: the tokens a firing needs present there, above
    the capacity. An arc that takes needs its fixed number, or the least of its take
    of all, and the place's minimum besides; the arcs of one transition that take
    fixed numbers from one place need their sum and the minimum; an arc that reads
    needs its number, or its least. An output arc needs room for its exact count or
    most, a fixed number or as many as an input arc that takes a fixed number, or, as
    many as one that takes all, for that arc's least."""
    by_name = {place.name: place for place in places}
    for spec in specs.values():
        taken: dict[str, int] = {}
        for name, kind, place, count, at_least, _f in spec.inputs:
            capacity = by_name[place].capacity
            needs = at_least if count == "all" else count
            keeps = by_name[place].minimum if kind == "take" else 0
            if capacity is not None and needs + keeps > capacity:
                return f"{spec.name}'s {name} {kind}s {count}, at least {at_least}, from {place}"
            if kind == "take" and count != "all":
                taken[place] = taken.get(place, 0) + count
        for place, count in taken.items():
            capacity = by_name[place].capacity
            if capacity is not None and count + by_name[place].minimum > capacity:
                return f"{spec.name} takes {count} from {place} by several arcs"
        took = {
            name: at_least if count == "all" else count
            for name, kind, _p, count, at_least, _f in spec.inputs if kind == "take"
        }
        for arc in spec.outputs:
            capacity = by_name[arc.place].capacity
            named = Arcs.counted_by(arc)
            fixed = Arcs.allows(arc)[1] if named is None else took.get(named)
            if capacity is not None and fixed is not None and fixed > capacity:
                return f"{spec.name}'s {arc.name} carries {fixed} into {arc.place}"
    return None


def _net(seed: int) -> tuple[Optional[tuple[Net, dict[str, Spec]]], int]:
    """A random small net with limits, or ``None`` where the builder refuses it, and
    how many nets were drawn before it with a limit no firing could ever meet
    (``never_met``), each of which the builder must refuse, and no other for that."""
    refused = 0
    for attempt in itertools.count():
        rng = random.Random(seed if attempt == 0 else f"{seed}.{attempt}")
        places, specs, transitions = _draw(rng)
        never = never_met(places, specs)
        try:
            net = NetOperations.build([*places, *transitions], exposed=True)
        except (ValueError, TypeError) as error:
            if never is not None:
                assert "could never be enabled" in str(error), f"net {seed}.{attempt}: {never}, refused: {error}"
                refused += 1
                continue
            assert "could never be enabled" not in str(error), f"net {seed}.{attempt} refused: {error}"
            return None, refused
        assert never is None, f"net {seed}.{attempt} built though {never}"
        return (net, specs), refused
    raise AssertionError("unreachable")


def _draw(rng: random.Random) -> tuple[list[Place], dict[str, Spec], list[Transition]]:
    """The places, the specs of the transitions with input arcs, and those
    transitions, of a random small net with limits."""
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
        used: dict[str, str] = {}
        for i in range(rng.randint(1, 2)):
            kind = rng.choice(("take", "take", "take2", "all", "all_least", "read"))
            place = rng.choice(names)
            if place in used and not (used[place] in ("take", "take2") and kind in ("take", "take2")):
                continue
            used[place] = kind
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
            else:
                spec.inputs.append((arc, "read", place, 1, 0, filter))
        takes = [name for name, kind, _p, _c, _l, _f in spec.inputs if kind == "take"]
        out_places = rng.sample(names, rng.randint(0, 2))
        passed: set[str] = set()  # a token taken once is passed on along one arc
        for j, place in enumerate(out_places):
            choice = rng.choice(("plain", "plain", "two", "range", "as_many", "most_as_many", "passes_on"))
            name = f"o{j}"
            unpassed = [take for take in takes if take not in passed]
            if choice in ("as_many", "most_as_many") and not takes or choice == "passes_on" and not unpassed:
                choice = "plain"
            if choice == "plain":
                arc = Arcs.output(name, place)
            elif choice == "two":
                arc = Arcs.output(name, place, count=2)
            elif choice == "range":
                arc = Arcs.output(name, place, at_least=0, at_most=rng.randint(1, 2))
            elif choice == "as_many":
                arc = Arcs.output(name, place, count=Arcs.as_many_as(rng.choice(takes)))
            elif choice == "most_as_many":
                arc = Arcs.output(name, place, at_least=0, at_most=Arcs.as_many_as(rng.choice(takes)))
            else:
                passed.add(source := rng.choice(unpassed))
                arc = Arcs.output(name, place, passes_on=source)
            spec.outputs.append(arc)
        if spec.inputs and rng.random() < 0.3:
            spec.guard = (rng.choice([name for name, *_rest in spec.inputs]), rng.randint(2, 8))
        specs[spec.name] = spec
        if not spec.inputs:
            continue
        inputs = []
        for name, kind, place, count, at_least, filter in spec.inputs:
            made = Arcs.take if kind == "take" else Arcs.read
            settings: dict[str, Any] = {"list_of": None if count == 1 else count}
            if at_least:
                settings["at_least"] = at_least
            if filter is not None:
                settings["filter"] = Filters.function(FILTERS[filter])
            inputs.append(made(name, place, **settings))
        transitions.append(Transition(
            spec.name, _body(spec), inline=True, inputs=inputs, outputs=spec.outputs,
            guard=_guard(spec) if spec.guard else None, auto_concurrency=spec.auto,
            waits_for_launch=rng.random() < 0.4,
        ))
    return places, {name: spec for name, spec in specs.items() if spec.inputs}, transitions


# --- the reckoning -----------------------------------------------------------------------


def _most(arc: Any, took: dict[str, int]) -> int:
    named = Arcs.counted_by(arc)
    most = Arcs.allows(arc, took.get(named, 0) if named is not None else None)[1]
    assert most is not None
    return most


def firings(net: Net) -> tuple[dict[str, tuple[int, int]], dict[int, tuple[tuple[str, int], ...]]]:
    """What each place holds, worked out from the firings reserved or in flight, as
    (out, coming): coming, only in a place with a capacity, is the most each firing's
    output arc into it may carry beyond the tokens that firing took from it. And the
    room each of those firings reserved, by its id: that room by place, in the order
    of its output arcs, where it is more than none."""
    found = {place.name: [0, 0] for place in net.places}
    rooms: dict[int, tuple[tuple[str, int], ...]] = {}
    for firing, flight in list(net._live.items()):
        firing_ids = flight.firing_ids
        took = {name: len(tokens) for name, tokens in firing_ids.taken.items()}
        out: dict[str, int] = {}
        for name, (key, _ids) in firing_ids.consumed.items():
            out[key] = out.get(key, 0) + took[name]
        coming: dict[str, int] = {}
        for arc in flight.transition.outputs:
            if net.place(arc.place).capacity is not None:
                coming[arc.place] = max(_most(arc, took) - out.get(arc.place, 0), 0)
        for place in set(out) | set(coming):
            found[place][0] += out.get(place, 0)
            found[place][1] += coming.get(place, 0)
        rooms[firing] = tuple(
            (arc.place, coming[arc.place]) for arc in flight.transition.outputs if coming.get(arc.place, 0)
        )
    return {name: (entry[0], entry[1]) for name, entry in found.items()}, rooms


def held(net: Net) -> dict[str, tuple[int, int]]:
    """What each place holds over the firings reserved or in flight (``firings``)."""
    return firings(net)[0]


def room(net: Net, place: str, holds: dict[str, tuple[int, int]]) -> Optional[int]:
    node = net.place(place)
    if node.capacity is None:
        return None
    return node.capacity - len(node.tokens) - sum(holds[place])


def reckon(net: Net, spec: Spec, holds: dict[str, tuple[int, int]]) -> Optional[dict[str, int]]:
    """How many tokens each input arc takes in a firing of ``spec`` that fits, or
    ``None`` when no choice of tokens does: every choice tried."""
    counts = FiringCounts.of_transition(net, spec.name)
    if counts.unended >= spec.auto:
        return None
    outputs_by_counted: dict[str, list[Any]] = {}
    for arc in spec.outputs:
        named = Arcs.counted_by(arc)
        if named is not None:
            outputs_by_counted.setdefault(named, []).append(arc)

    def accepted(place: str, filter: Optional[str], used: set[int]) -> list[int]:
        tokens = net.place(place).tokens
        return [
            index for index, token in enumerate(tokens)
            if index not in used and (filter is None or FILTERS[filter](token))
        ]

    def bound(name: str, place: str) -> Optional[int]:
        node = net.place(place)
        found: list[int] = []
        if node.minimum:
            found.append(max(len(node.tokens) - node.minimum, 0))
        for arc in outputs_by_counted.get(name, ()):
            if arc.place != place and net.place(arc.place).capacity is not None:
                fixed = sum(
                    count for _n, kind, other, count, _l, _f in spec.inputs
                    if kind == "take" and other == arc.place and count != "all"
                )
                found.append(max(room(net, arc.place, holds) or 0, 0) + fixed)
        return min(found) if found else None

    def fits(choice: dict[str, tuple[int, ...]]) -> bool:
        took = {name: len(indices) for name, indices in choice.items()}
        taken: dict[str, int] = {}
        for name, kind, place, *_rest in spec.inputs:
            if kind == "take":
                taken[place] = taken.get(place, 0) + took[name]
        for place, number in taken.items():
            node = net.place(place)
            if number and node.minimum and len(node.tokens) - number < node.minimum:
                return False
        for arc in spec.outputs:
            node = net.place(arc.place)
            if node.capacity is None:
                continue
            needs = _most(arc, took) - taken.get(arc.place, 0)
            left = room(net, arc.place, holds)
            assert left is not None
            if needs > 0 and needs > left:
                return False
        if spec.guard is not None:
            arc, most = spec.guard
            place = next(place for name, _k, place, *_rest in spec.inputs if name == arc)
            tokens = net.place(place).tokens
            if sum(tokens[index] for index in choice[arc]) > most:
                return False
        return True

    def tries(at: int, choice: dict[str, tuple[int, ...]], used: dict[str, set[int]]) -> Optional[dict[str, int]]:
        if at == len(spec.inputs):
            return {name: len(indices) for name, indices in choice.items()} if fits(choice) else None
        name, kind, place, count, at_least, filter = spec.inputs[at]
        free = accepted(place, filter, used.get(place, set()))
        if count == "all":
            most = bound(name, place) if kind == "take" else None
            chosen = free if most is None else free[:most]
            options = [tuple(chosen)] if len(chosen) >= at_least else []
        else:
            options = list(itertools.combinations(free, count))
        for option in options:
            within = {**used, place: used.get(place, set()) | (set(option) if kind == "take" else set())}
            found = tries(at + 1, {**choice, name: option}, within)
            if found is not None:
                return found
        return None

    return tries(0, {}, {})


def reckon_degree(net: Net, spec: Spec, holds: dict[str, tuple[int, int]]) -> int:
    """The enabling degree of a transition with no guard and its arcs on places of
    their own: firings counted one after another, each taking the oldest tokens its
    arcs accept that are left and holding what it holds, while auto-concurrency allows."""
    present = {place.name: list(range(len(place.tokens))) for place in net.places}
    extra = {place.name: 0 for place in net.places}
    allowed = spec.auto - FiringCounts.of_transition(net, spec.name).unended
    degree = 0
    while degree < allowed:
        took: dict[str, int] = {}
        chosen: dict[str, list[int]] = {}
        for name, kind, place, count, at_least, filter in spec.inputs:
            tokens = net.place(place).tokens
            free = [index for index in present[place] if filter is None or FILTERS[filter](tokens[index])]
            if count == "all":
                most: Optional[int] = None
                node = net.place(place)
                limits = []
                if kind == "take" and node.minimum:
                    limits.append(max(len(present[place]) - node.minimum, 0))
                if kind == "take":
                    for arc in spec.outputs:
                        if Arcs.counted_by(arc) == name and arc.place != place and net.place(arc.place).capacity is not None:
                            cap = net.place(arc.place).capacity
                            assert cap is not None
                            limits.append(max(cap - len(present[arc.place]) - sum(holds[arc.place]) - extra[arc.place], 0))
                most = min(limits) if limits else None
                pick = free if most is None else free[:most]
                if len(pick) < at_least:
                    return degree
            else:
                if len(free) < count:
                    return degree
                pick = free[:count]
            chosen[name] = pick if kind == "take" else []
            took[name] = len(pick)
        taken: dict[str, int] = {}
        for name, kind, place, *_rest in spec.inputs:
            if kind == "take":
                taken[place] = taken.get(place, 0) + took[name]
        for place, number in taken.items():
            node = net.place(place)
            if number and node.minimum and len(present[place]) - number < node.minimum:
                return degree
        coming: dict[str, int] = {}
        for arc in spec.outputs:
            node = net.place(arc.place)
            if node.capacity is None:
                continue
            coming[arc.place] = max(_most(arc, took) - taken.get(arc.place, 0), 0)
            left = node.capacity - len(present[arc.place]) - sum(holds[arc.place]) - extra[arc.place]
            if coming[arc.place] and coming[arc.place] > left:
                return degree
        for name, pick in chosen.items():
            place = next(place for each, _k, place, *_rest in spec.inputs if each == name)
            present[place] = [index for index in present[place] if index not in pick]
        for place in set(taken) | set(coming):
            if net.place(place).capacity is not None:
                extra[place] += taken.get(place, 0) + coming.get(place, 0)
        degree += 1
    return degree


# --- the comparison ----------------------------------------------------------------------


def _compare(net: Net, specs: dict[str, Spec], seed: int, step: int) -> dict[str, Optional[dict[str, int]]]:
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
    found: dict[str, Optional[dict[str, int]]] = {}
    standing = EnablingDegrees.of_net(net)
    for name, spec in specs.items():
        reckoned = reckon(net, spec, holds)
        found[name] = reckoned
        assert standing[name].enabled == (reckoned is not None), f"{where}: {name} enabled"
        if reckoned is None:
            continue
        transition = net.transition_named(name)
        assert transition is not None
        binding, _launchable = EnablingDegrees.oldest(net, transition)
        assert binding is not None
        for item in binding.incoming:
            if item.arc.list_of == "all":
                assert len(item.indices) == reckoned[item.arc.name], f"{where}: {name}'s take of all"
        alone = len({place for _n, _k, place, *_rest in spec.inputs}) == len(spec.inputs)
        if spec.guard is None and alone and standing[name].enabling_degree:
            assert standing[name].enabling_degree == reckon_degree(net, spec, holds), f"{where}: {name}'s degree"
    return found


async def _acts(net: Net, specs: dict[str, Spec], seed: int) -> tuple[int, int]:
    """Twenty random acts on ``net``, the engine and the reckoning compared before each
    and after the last; how many acts were made and how many transitions found enabled."""
    rng = random.Random(10_000 + seed)
    reached = {place.name: len(place.tokens) >= place.minimum for place in net.places}
    acts = enabled = 0
    for step in range(20):
        found = _compare(net, specs, seed, step)
        enabled += sum(1 for each in found.values() if each is not None)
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
            try:
                firing = await NetOperations.fire(net, name)
            except NotEnabledError as error:
                raise AssertionError(f"net {seed}: {name} enabled and refused: {error}") from None
            except ValueError:
                continue  # waits for a token in use: no limit's business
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
                except HeldByBodyError:
                    continue  # a firing reads the token: no limit's business
                except BelowMinimumError:
                    assert below, f"net {seed}: a take from {place.name} refused for its minimum"
                else:
                    assert not below, f"net {seed}: a take from {place.name} below its minimum"
            acts += 1
    _compare(net, specs, seed, 20)
    return acts, enabled


@pytest.mark.parametrize("block", range(4))
def test_the_engine_reads_the_limits_as_the_plain_reckoning_does(block: int):
    """Two hundred random nets, fifty for each block, of three or four places, each with a capacity or none and a
    minimum of 0 to 2, and two to four transitions: arcs that take one or two tokens,
    sharing a place now and then, arcs that take all with a least or none, read arcs,
    filters, guards, auto-concurrency 1 or 2, transitions that wait for their launch;
    output arcs of one token, two, a range from none, as many as an input arc took as a
    count or a most, and passing on. A net drawn with a limit no firing could ever meet
    is refused and drawn again. Twenty acts each."""
    built = refused = acts = enabled = 0
    for seed in range(block * 50, block * 50 + 50):
        made, never = _net(seed)
        refused += never
        if made is None:
            continue
        built += 1
        made_acts, made_enabled = asyncio.run(_acts(*made, seed))
        acts += made_acts
        enabled += made_enabled
    assert built >= 40, "the nets are built"
    assert refused >= 5, "nets with a limit no firing could ever meet are drawn, and refused"
    assert acts >= 300 and enabled >= 300, "the nets do something"
