"""The binding a transition fires with held to a plain enumeration, on small nets made from
a seed (``enabling.md`` 3): the arcs of a number in declaration order, each arc's tokens
oldest first, every choice tried in turn; then the binding function, the arcs of all
beside what they left, the places' limits and the guard judge the choice; the first
choice that passes is the binding. The enumeration knows no short cut: it prunes nothing,
joins nothing and goes back one step at a time, so what ties arcs together is found
only by trying.

``T`` has arcs of a number that take or read, one token or two, reset and survey arcs on
two places of numbers, and arcs that take a net from ``Nets``, whose reach puts into the
net's ``Bays`` a fixed number or as many as a reset arc takes. What ties them together
varies with the seed: a place shared, "same key", a guard naming some of the arcs, one
or two reaches that follow an arc of all, minimums, a capacity its output arcs feed, a
reset arc that puts back twice what it took where that must fit, a function that decides
some arcs, a reaching one among them, and tokens in use. The engine and the enumeration
must agree on the tokens each arc is given, by id, on whether a firing can launch with
them, and on the enabling degree."""

import asyncio
import inspect
import itertools
import random
from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Callable, Iterator, Optional, Union

import pytest

from petritype import (
    Arcs, BindingFunctions, Candidates, EnablingDegrees, Filters, Guards, Net, NetOperations, Place, Results,
    Transition, TransitionStatuses,
)


def even(token: int) -> bool:
    return token % 2 == 0


def small(token: int) -> bool:
    return token < 6


def third(token: int) -> int:
    return token % 3


def evens(tokens: list[int]) -> list[int]:
    return [token for token in tokens if token % 2 == 0]


FILTERS: dict[str, Callable[[int], bool]] = {"even": even, "small": small, "evens": even}


@dataclass(frozen=True)
class Arc:
    """An input arc of ``T``: ``number`` tokens or ``"all"``, ``listed`` where it declares
    its number. An arc on ``Nets`` puts ``puts`` tokens into the bays, or as many as the
    arc of all ``follows`` takes, at the most (``"most"``) or exactly (``"exactly"``), and
    removes ``removes`` there."""

    name: str
    place: str
    does: str
    number: Union[int, str]
    listed: bool = True
    filter: Optional[str] = None
    at_least: int = 0
    follows: tuple[str, str] = ("", "")
    puts: int = 0
    removes: int = 0


@dataclass
class Shape:
    """A net to build: its arcs, tokens, limits, guard, binding function and tokens in use."""

    seed: int
    arcs: list[Arc]
    numbers: dict[str, list[int]]
    nets: list[tuple[Optional[int], int, bool]]  # each net's capacity, how many it holds, and whether it is in use
    minimum: dict[str, int]
    capacity: int
    feeds: list[tuple[str, int]]  # an output arc into ``Out`` that follows an arc, or of a number
    doubled: Optional[str] = None  # a reset arc that puts back twice what it took, into its own place
    spare: int = 0  # the room in that place
    pair: Optional[tuple[str, str]] = None
    guard: Optional[tuple[tuple[str, ...], int, int]] = None
    decides: tuple[str, ...] = ()
    asks: tuple[str, ...] = ()
    read: tuple[int, ...] = ()
    auto_concurrency: int = 1
    by_name: dict[str, Arc] = field(init=False)

    def __post_init__(self) -> None:
        self.by_name = {arc.name: arc for arc in self.arcs}


def shape_of(seed: int) -> Shape:
    rng = random.Random(seed)
    arcs: list[Arc] = []
    numbers = {place: rng.sample(range(10), rng.randint(2, 5)) for place in ("X", "Y")}
    for at in range(rng.choice((0, 1, 1, 2, 2, 3))):
        number = rng.choice((1, 1, 1, 2))
        arcs.append(Arc(
            f"n{at}", rng.choice("XY"), rng.choice(("take", "take", "take", "read")), number,
            listed=number > 1 or rng.random() < 0.2, filter=rng.choice((None, None, None, "even", "small")),
        ))
    resets = []
    for place in "XY":
        if rng.random() < 0.6:
            resets.append(Arc(
                f"all{place}", place, "take", "all", filter=rng.choice((None, None, None, "small", "evens")),
                at_least=rng.choice((0, 0, 1, 2)),
            ))
        if rng.random() < 0.2:
            arcs.append(Arc(f"survey{place}", place, "read", "all", filter=rng.choice((None, "even")), at_least=rng.choice((0, 1))))
    for at in range(rng.choice((0, 1, 1, 1, 2)) if resets else rng.choice((0, 1))):
        removes = rng.choice((0, 0, 0, 1))
        if resets and rng.random() < 0.8:
            arcs.append(Arc(
                f"net{at}", "Nets", "take", 1, listed=False,
                follows=(rng.choice(resets).name, rng.choice(("most", "exactly"))), removes=removes,
            ))
        else:
            arcs.append(Arc(f"net{at}", "Nets", "take", 1, listed=False, puts=rng.randint(1, 2), removes=removes))
    arcs += resets
    rng.shuffle(arcs)
    takes = [arc for arc in arcs if arc.place != "Nets" and arc.does == "take"]
    feeds: list[tuple[str, int]] = []
    if takes and rng.random() < 0.4:
        feeds.append((rng.choice(takes).name, 0))
        if rng.random() < 0.4:
            feeds.append(("", 1))
    by_name = {arc.name: arc for arc in arcs}
    needs = sum(
        number or (by_name[name].at_least if by_name[name].number == "all" else int(by_name[name].number))
        for name, number in feeds
    )
    shape = Shape(
        seed, arcs, numbers,
        [
            (rng.choice((None, 2, 3, 4)), rng.randint(0, 2), rng.random() < 0.15)
            for _ in range(rng.randint(1, 4))
        ],
        {place: rng.choice((0, 0, 0, 1)) for place in "XY"}, max(needs, 1) + rng.randint(0, 2), feeds,
        read=tuple(rng.sample(numbers["X"], rng.choice((0, 0, 1)))), auto_concurrency=rng.choice((1, 2, 3)),
    )
    again = [arc.name for arc in resets if arc.name not in [name for name, _number in feeds]]
    if again and rng.random() < 0.4:
        shape.doubled, shape.spare = rng.choice(again), rng.randint(0, 3)
    singles = [arc.name for arc in arcs if arc.number == 1 and not arc.listed and arc.place != "Nets"]
    if len(singles) > 1 and rng.random() < 0.4:
        shape.pair = tuple(rng.sample(singles, 2))  # type: ignore[assignment]
    if rng.random() < 0.6 and arcs:
        named = tuple(arc.name for arc in arcs if rng.random() < 0.6) or (arcs[0].name,)
        modulus = rng.choice((2, 2, 3))
        shape.guard = (named, modulus, rng.randrange(modulus))
    if rng.random() < 0.35:
        followed = {arc.follows[0] for arc in arcs}
        may = [
            arc.name for arc in arcs
            if arc.does == "take" and arc.name not in followed and arc.filter != "evens" and arc.name not in (shape.pair or ())
        ]
        shape.decides = tuple(name for name in may if rng.random() < 0.6)
        if shape.decides:
            shape.asks = tuple(
                arc.name for arc in arcs if arc.name not in shape.decides and arc.number != "all" and rng.random() < 0.4
            )
    return shape


def capacity_of(shape: Shape, place: str) -> Optional[int]:
    """The capacity of ``place`` where a reset arc doubles its tokens: what it holds and
    ``spare`` more, and no less than the fixed numbers of ``T`` need there."""
    if shape.doubled is None or shape.by_name[shape.doubled].place != place:
        return None
    arcs = [arc for arc in shape.arcs if arc.place == place]
    fixed = {does: sum(int(arc.number) for arc in arcs if arc.number != "all" and arc.does == does) for does in ("take", "read")}
    least = shape.by_name[shape.doubled].at_least
    return max(len(shape.numbers[place]) + shape.spare, 2 * least + fixed["take"] + fixed["read"] + shape.minimum[place] + 1)


def value(token: Any) -> int:
    """What the guard and the binding function read of a token: a number, or a net's
    place among the nets, in its template's name."""
    return int(token.template[4:]) if isinstance(token, Net) else token


def passes(shape: Shape, handed: dict[str, Any]) -> bool:
    assert shape.guard is not None
    _named, modulus, wanted = shape.guard
    listed = [each if isinstance(each, list) else [each] for each in handed.values()]
    return (sum(value(token) for each in listed for token in each) + sum(map(len, listed))) % modulus == wanted


def picks(shape: Shape, handed: dict[str, list[Any]], engine: dict[str, Any]) -> Optional[dict[str, list[Any]]]:
    """What the binding function answers, by what it is handed alone: for each arc it
    decides some of its candidates at random, none a token an arc before it was given."""
    said = {name: [value(token) for token in tokens] for name, tokens in handed.items()}
    told = {name: [value(token) for token in (each if isinstance(each, list) else [each])] for name, each in engine.items()}
    chooser = random.Random(f"{shape.seed}:{sorted(said.items())}:{sorted(told.items())}")
    if any(len(tokens) < 2 for tokens in handed.values()) and shape.seed % 3 == 0:
        return None  # moves only where there is a choice
    chosen: dict[str, list[Any]] = {}
    used: set[tuple[str, int]] = set()
    for name in shape.decides:
        arc = shape.by_name[name]
        free = [token for token in handed[name] if (arc.place, value(token)) not in used]
        number = chooser.randint(0, len(free)) if arc.number == "all" else int(arc.number)
        if len(free) < number:
            return None
        chosen[name] = chooser.sample(free, number)
        used.update((arc.place, value(token)) for token in chosen[name])
    return chosen


# --- the net -----------------------------------------------------------------------------


def named(function: Callable[..., Any], names: tuple[str, ...], hints: dict[str, Any], label: str) -> Callable[..., Any]:
    """``function``, which is handed its arguments as a dict, with the signature ``names``."""

    def called(**given: Any) -> Any:
        return function(given)

    called.__name__ = label
    called.__signature__ = inspect.Signature(  # type: ignore[attr-defined]
        [inspect.Parameter(name, inspect.Parameter.KEYWORD_ONLY) for name in names],
    )
    called.__annotations__ = hints
    return called


def input_arc(arc: Arc) -> Any:
    if arc.place == "Nets":
        name, how = arc.follows
        number: dict[str, Any] = {"count": arc.puts} if not name else (
            {"count": Arcs.as_many_as(name)} if how == "exactly" else {"at_most": Arcs.as_many_as(name)}
        )
        if arc.removes:
            number["removes"] = arc.removes
        return Arcs.take(arc.name, "Nets", reaches=[Arcs.reach("Bays", **number)])
    declared: dict[str, Any] = {}
    if arc.filter is not None:
        declared["filter"] = Filters.over_all(evens) if arc.filter == "evens" else Filters.function(FILTERS[arc.filter])
    if arc.listed:
        declared["list_of"] = arc.number
    if arc.at_least:
        declared["at_least"] = arc.at_least
    return (Arcs.take if arc.does == "take" else Arcs.read)(arc.name, arc.place, **declared)


def net_of(shape: Shape) -> Net:
    def never(given: dict[str, Any]) -> Any:
        raise AssertionError("never launched")

    def rest(tokens: list[int]) -> None:
        raise AssertionError("never launched")

    def in_use(tokens: list[int]) -> list[int]:
        return [token for token in tokens if token in shape.read]

    hints = {"return": Results} | {name: list[int] if arc.listed else Any for name, arc in shape.by_name.items()}
    guards = []
    if shape.pair is not None:
        guards.append(Guards.same_key(*[(name, "third") for name in shape.pair]))  # type: ignore[arg-type]
    if shape.guard is not None:
        guards.append(Guards.function(named(lambda given: passes(shape, given), shape.guard[0], {}, "counted")))
    binding = None
    if shape.decides:
        asked = (*shape.decides, *shape.asks)
        binding = BindingFunctions.function(named(
            lambda given: picks(
                shape, {name: list(given[name]) for name in shape.decides}, {name: given[name] for name in shape.asks},
            ),
            asked, {name: Candidates if name in shape.decides else Any for name in asked}, "picks",
        ))
    nets = [
        NetOperations.build(
            [
                Place("Bays", int, list(range(present)), port=True, capacity=capacity),
                Transition("Hold", lambda: None, waits_for_launch=True),
            ],
            template=f"net {at}",
        )
        for at, (capacity, present, _busy) in enumerate(shape.nets)
    ]
    net = NetOperations.build([
        *[Place(place, int, tokens, minimum=shape.minimum[place], capacity=capacity_of(shape, place), keys={"third": third}) for place, tokens in shape.numbers.items()],
        Place("Nets", Net, nets, nested=True, stepping="passive"),
        Place("Out", int, capacity=shape.capacity),
        Transition(
            "T", named(never, tuple(shape.by_name), hints, "never"), inputs=[input_arc(arc) for arc in shape.arcs],
            outputs=[
                Arcs.output(f"o{at}", "Out", count=number) if number else Arcs.output(f"o{at}", "Out", passes_on=name)
                for at, (name, number) in enumerate(shape.feeds)
            ] + ([] if shape.doubled is None else [
                Arcs.output("back", shape.by_name[shape.doubled].place, passes_on=shape.doubled),
                Arcs.output("copies", shape.by_name[shape.doubled].place, count=Arcs.as_many_as(shape.doubled)),
            ]),
            waits_for_launch=True, guard=Guards.all_of(*guards) if len(guards) > 1 else guards[0] if guards else None,
            binding_function=binding, auto_concurrency=shape.auto_concurrency,
        ),
        Transition(
            "Rest", rest, inputs=[Arcs.read("tokens", "X", list_of="all", filter=Filters.over_all(in_use))],
            waits_for_launch=True,
        ),
    ])
    for inner, (_capacity, _present, busy) in zip(nets, shape.nets):
        if busy:
            asyncio.run(NetOperations.fire(inner, "Hold"))
    if shape.read:
        asyncio.run(NetOperations.fire(net, "Rest"))
    return net


# --- the enumeration ---------------------------------------------------------------------


@dataclass
class Marking:
    """What the enumeration reads: the tokens present in each place with their ids, the ids
    in use to an arc that takes, and the room left in each place with a capacity."""

    present: dict[str, list[tuple[int, Any]]]
    in_use: set[int]
    room: dict[str, int]


def comes(shape: Shape, took: dict[str, int]) -> dict[str, int]:
    """The room a firing that takes ``took`` tokens along its arcs needs, by place: what its
    output arcs carry there, less what it takes from there."""
    needs = {"Out": sum(number or took[name] for name, number in shape.feeds)}
    if shape.doubled is not None:
        place = shape.by_name[shape.doubled].place
        taken = sum(took[arc.name] for arc in shape.arcs if arc.place == place and arc.does == "take")
        needs[place] = max(2 * took[shape.doubled] - taken, 0)
    return needs


def binding_of(shape: Shape, marking: Marking, counting: bool) -> Optional[dict[str, list[int]]]:
    """The first binding, by arc the ids of its tokens; ``counting`` the tokens in use
    as if they were free."""
    engine = [arc for arc in shape.arcs if arc.number != "all" and arc.name not in shape.decides]

    def accepts(arc: Arc, token: Any) -> bool:
        if arc.place != "Nets":
            return arc.filter is None or FILTERS[arc.filter](token)
        capacity, present, _busy = shape.nets[value(token)]
        if present < arc.removes:
            return False
        source, how = arc.follows
        needs = arc.puts if not source else shape.by_name[source].at_least if how == "exactly" else 0
        return capacity is None or capacity - present >= needs - arc.removes

    def free(arc: Arc, used: set[int], in_use_too: bool) -> list[tuple[int, Any]]:
        return [
            (token_id, token) for token_id, token in marking.present[arc.place]
            if token_id not in used and accepts(arc, token)
            and (in_use_too or arc.does == "read" or token_id not in marking.in_use)
        ]

    def choices(at: int, picked: dict[str, list[tuple[int, Any]]]) -> Iterator[dict[str, list[tuple[int, Any]]]]:
        if at == len(engine):
            yield picked
            return
        arc = engine[at]
        used = {token_id for tokens in picked.values() for token_id, _token in tokens}
        for tokens in itertools.combinations(free(arc, used, counting), int(arc.number)):
            yield from choices(at + 1, {**picked, arc.name: list(tokens)})

    def handed(name: str, tokens: list[tuple[int, Any]]) -> Any:
        listed = [token for _token_id, token in tokens]
        return listed if shape.by_name[name].listed else listed[0]

    def finished(chosen: dict[str, list[tuple[int, Any]]]) -> bool:
        """Add to ``chosen`` what the other arcs are given; whether every part accepts."""
        used = {token_id for tokens in chosen.values() for token_id, _token in tokens}
        if shape.decides:
            candidates = {name: free(shape.by_name[name], used, False) for name in shape.decides}
            for name, tokens in candidates.items():
                arc = shape.by_name[name]
                if len(tokens) < (arc.at_least if arc.number == "all" else int(arc.number)):
                    return False
            answer = picks(
                shape, {name: [token for _token_id, token in tokens] for name, tokens in candidates.items()},
                {name: handed(name, chosen[name]) for name in shape.asks},
            )
            if answer is None:
                return False
            for name, tokens in answer.items():
                if len(tokens) < shape.by_name[name].at_least:
                    return False
                chosen[name] = [each for each in candidates[name] if any(each[1] is token for token in tokens)]
                used |= {token_id for token_id, _token in chosen[name]}

        def takes(place: str) -> int:
            return sum(len(tokens) for name, tokens in chosen.items()
                       if shape.by_name[name].place == place and shape.by_name[name].does == "take")

        def carries(name: str, number: int) -> int:
            """What an output arc into ``Out`` carries, an arc of all not chosen yet at its least."""
            return number or (len(chosen[name]) if name in chosen else shape.by_name[name].at_least)

        for arc in (each for each in shape.arcs if each.number == "all" and each.does == "take" and each.name not in chosen):
            left = [each for each in marking.present[arc.place] if each[0] not in used]
            in_use = [token_id for token_id, _token in left if token_id in marking.in_use]
            if arc.filter == "evens" and in_use and not counting:
                return False  # its filter may be handed no token in use
            bounds = [len(left), max(len(marking.present[arc.place]) - shape.minimum[arc.place] - takes(arc.place), 0)]
            if any(name == arc.name for name, _number in shape.feeds):
                beside = sum(carries(*feed) for feed in shape.feeds if feed[0] != arc.name)
                bounds.append(max(marking.room["Out"] - beside, 0))
            for reaching in shape.arcs:
                if reaching.follows[0] == arc.name:
                    capacity, present, _busy = shape.nets[value(chosen[reaching.name][0][1])]
                    if capacity is not None:
                        bounds.append(capacity - present + reaching.removes)
            taken = [each for each in left if accepts(arc, each[1])][:min(bounds)]
            if len(taken) < arc.at_least or (not counting and any(token_id in in_use for token_id, _token in taken)):
                return False
            chosen[arc.name] = taken
            used |= {token_id for token_id, _token in taken}
        for arc in (each for each in shape.arcs if each.number == "all" and each.does == "read"):
            chosen[arc.name] = free(arc, used, True)
            if len(chosen[arc.name]) < arc.at_least:
                return False
        for place, minimum in shape.minimum.items():
            if takes(place) and len(marking.present[place]) - takes(place) < minimum:
                return False
        needs = comes(shape, {name: len(tokens) for name, tokens in chosen.items()})
        if any(needed > marking.room[place] for place, needed in needs.items()):
            return False
        if shape.pair is not None:
            first, second = shape.pair
            if third(chosen[first][0][1]) != third(chosen[second][0][1]):
                return False
        return shape.guard is None or passes(shape, {name: handed(name, chosen[name]) for name in shape.guard[0]})

    for picked in choices(0, {}):
        chosen = dict(picked)
        if finished(chosen):
            return {name: [token_id for token_id, _token in tokens] for name, tokens in chosen.items()}
    return None


def enumerated(shape: Shape, net: Net) -> tuple[Optional[dict[str, list[int]]], bool, int]:
    """The first binding, whether a firing can launch with it, and the enabling degree."""
    present = {name: list(zip(net.place(name).token_ids, net.place(name).tokens)) for name in ("X", "Y", "Nets")}
    in_use = {token_id for token_id, token in present["X"] if token in shape.read}
    in_use |= {token_id for token_id, token in present["Nets"] if shape.nets[value(token)][2]}
    room = {"Out": shape.capacity}
    for place in ("X", "Y"):
        capacity = capacity_of(shape, place)
        if capacity is not None:
            room[place] = capacity - len(present[place])
    marking = Marking(present, in_use, room)
    first = binding_of(shape, marking, counting=False)
    if first is None:
        return binding_of(shape, marking, counting=True), False, 0
    degree, found = 0, first
    while found is not None:
        degree += 1
        if degree == shape.auto_concurrency:
            break
        gone = {token_id for name, ids in found.items() if shape.by_name[name].does == "take" for token_id in ids}
        marking.in_use |= {token_id for name, ids in found.items() if shape.by_name[name].does == "read" for token_id in ids}
        for place, needed in comes(shape, {name: len(ids) for name, ids in found.items()}).items():
            marking.room[place] -= needed
        marking.present = {
            place: [each for each in tokens if each[0] not in gone] for place, tokens in marking.present.items()
        }
        found = binding_of(shape, marking, counting=False)
    return first, True, degree


# --- the comparison ----------------------------------------------------------------------


def compared(seed: int) -> Counter:
    """The engine and the enumeration compared on the net of ``seed``; what it had, counted."""
    shape = shape_of(seed)
    net = net_of(shape)
    transition = net.transition_named("T")
    assert transition is not None
    binding, launchable = EnablingDegrees.oldest(net, transition)
    expected, may_launch, degree = enumerated(shape, net)
    told = None if binding is None else {
        item.arc.name: [item.place.token_ids[index] for index in item.indices] for item in (*binding.incoming, *binding.reads)
    }
    assert (told, launchable) == (expected, may_launch), f"net {seed}: {shape}"
    enabling = TransitionStatuses.of(net, "T").enabling
    assert (enabling.enabled, enabling.enabling_degree) == (expected is not None, degree), f"net {seed}: {shape}"
    followed = any(arc.follows[0] for arc in shape.arcs)
    places = [arc.place for arc in shape.arcs]
    had = {
        "enabled": expected is not None, "not enabled": expected is None,
        "a reach that follows": followed and expected is not None,
        "a reach that follows, not the oldest net": followed and expected is not None and any(
            expected[arc.name][0] != net.place("Nets").token_ids[0] for arc in shape.arcs if arc.follows[0]
        ),
        "a place shared": len(set(places)) < len(places) and expected is not None,
        "a place filled again": shape.doubled is not None and expected is not None,
        "a pair": shape.pair is not None and expected is not None,
        "a guard": shape.guard is not None and expected is not None,
        "a function that decides a net": any(shape.by_name[name].place == "Nets" for name in shape.decides) and expected is not None,
        "a function that decides": bool(shape.decides) and expected is not None,
        "waiting for a token in use": expected is not None and not may_launch,
        "a degree above 1": degree > 1,
    }
    return Counter(name for name, holds in had.items() if holds)


@pytest.mark.parametrize("block", range(5))
def test_the_first_binding_is_the_one_a_plain_enumeration_finds(block: int):
    """Five hundred nets each block."""
    had: Counter = Counter()
    for seed in range(block * 500, block * 500 + 500):
        had += compared(seed)
    assert min(had["enabled"], had["not enabled"]) >= 150, f"the nets vary: {had}"
    assert min(had["a reach that follows"], had["a place shared"], had["a guard"], had["a place filled again"], had["a function that decides"]) >= 20, had
    assert min(had["a reach that follows, not the oldest net"], had["a pair"], had["a function that decides a net"]) >= 5, had
    assert min(had["waiting for a token in use"], had["a degree above 1"]) >= 5, had
