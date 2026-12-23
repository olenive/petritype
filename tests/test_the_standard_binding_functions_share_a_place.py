"""What each standard binding function answers where up to three arcs of all share a
place, their filters overlapping, held to a plain reckoning of ``enabling.md`` 22 on
small nets made from a seed; and how the work of answering grows with the tokens,
counted, never timed.

``T`` takes all along ``a``, ``b`` and ``c``, from ``S`` or ``R``, each with a filter
and a least, and may pass each on into ``C``, which may have a capacity; ``S`` may keep
a minimum. Its binding function decides them all, or all but one, which stands alone on
``R`` and takes what fits after."""

import random
from dataclasses import dataclass
from typing import Any, Optional

import pytest

from petritype import (
    Arcs, BindingFunction, BindingFunctions, EnablingDegrees, Filters, Net, NetOperations, Place, Results, Transition,
)
from petritype.core.net_components import Bindings

FILTERS = {"even": lambda token: token % 2 == 0, "low": lambda token: token < 3, "high": lambda token: token > 1}


@dataclass(frozen=True)
class Shape:
    """Each arc's place, filter and least, in declaration order; what holds them back; and
    the binding function, with the arcs it decides."""

    arcs: dict[str, tuple[str, Optional[str], int]]
    tokens: dict[str, list[int]]
    minimum: int
    room: Optional[int]
    into_c: tuple[str, ...]
    function: str
    decides: tuple[str, ...]
    least: Optional[int]
    most: Optional[int]


def shape_of(seed: int) -> Shape:
    rng = random.Random(seed)
    names = ["a", "b", "c"][:rng.choice((1, 2, 2, 3, 3))]
    rng.shuffle(names)
    function = rng.choice(("declaration_order", "even_shares")) if len(names) > 1 else rng.choice(
        ("declaration_order", "even_shares", "as_much_as_fits", "as_much_as_fits"))
    left_out = rng.choice(names) if len(names) > 1 and rng.random() < 0.3 else None
    if left_out is not None and len(names) == 2 and rng.random() < 0.7:
        function = "as_much_as_fits"
    arcs = {
        name: (
            "R" if name == left_out else "S", rng.choice((None, "even", "low", "high")), rng.choice((0, 0, 1, 2)),
        )
        for name in names
    }
    into_c = tuple(name for name in names if rng.random() < 0.6)
    decides = tuple(name for name in names if name != left_out)
    least = None if rng.random() < 0.5 else arcs[decides[0]][2] + rng.randint(0, 1)
    return Shape(
        arcs, {"S": list(range(rng.randint(0, 7))), "R": list(range(rng.randint(0, 3)))}, rng.choice((0, 0, 1, 2)),
        None if rng.random() < 0.3 else sum(arcs[name][2] for name in into_c) + rng.randint(0, 5) or 1, into_c,
        function, decides, least, None if rng.random() < 0.5 else max(least or arcs[decides[0]][2], 1) + rng.randint(0, 2),
    )


def function_of(shape: Shape) -> BindingFunction:
    if shape.function == "as_much_as_fits":
        return BindingFunctions.as_much_as_fits(shape.decides[0], least=shape.least, most=shape.most)
    named = shape.decides if len(shape.decides) < len(shape.arcs) else ()
    return getattr(BindingFunctions, shape.function)(*named)


def one(a: list[int]) -> Results: ...
def two(a: list[int], b: list[int]) -> Results: ...
def three(a: list[int], b: list[int], c: list[int]) -> Results: ...


def net_of(shape: Shape) -> Net:
    return NetOperations.build([
        Place("S", int, shape.tokens["S"], minimum=shape.minimum), Place("R", int, shape.tokens["R"]),
        Place("C", int, capacity=shape.room),
        Transition(
            "T", (one, two, three)[len(shape.arcs) - 1],
            inputs=[
                Arcs.take(name, place, list_of="all", at_least=least,
                          filter=None if filter is None else Filters.function(FILTERS[filter], name=filter))
                for name, (place, filter, least) in shape.arcs.items()
            ],
            outputs=[Arcs.output(f"{name}_on", "C", passes_on=name) for name in shape.into_c],
            binding_function=function_of(shape),
        ),
    ])


def reckoned(shape: Shape) -> Optional[dict[str, list[int]]]:
    """The tokens each arc takes, or ``None`` where nothing can move."""
    candidates = {
        name: [token for token in shape.tokens[place] if filter is None or FILTERS[filter](token)]
        for name, (place, filter, _least) in shape.arcs.items()
    }
    leasts = {name: least for name, (_place, _filter, least) in shape.arcs.items()}
    if shape.function == "as_much_as_fits" and shape.least is not None:
        leasts[shape.decides[0]] = max(shape.least, leasts[shape.decides[0]])
    taking = {name: leasts[name] if name in shape.decides else shape.arcs[name][2] for name in shape.arcs}
    given: dict[str, list[int]] = {}

    def fits(name: str) -> int:
        """The most ``name`` may take beside what the others take."""
        place = shape.arcs[name][0]
        found = len(shape.tokens[place])
        if place == "S" and shape.minimum:
            beside = sum(taking[other] for other in taking if other != name and shape.arcs[other][0] == "S")
            found = max(found - shape.minimum - beside, 0)
        if name in shape.into_c and shape.room is not None:
            found = min(found, max(shape.room - sum(taking[other] for other in shape.into_c if other != name), 0))
        return found

    def free(name: str, gone: list[tuple[str, int]]) -> list[int]:
        place = shape.arcs[name][0]
        used = [token for other, tokens in given.items() for token in tokens if shape.arcs[other][0] == place]
        return [token for token in candidates[name] if token not in used and (place, token) not in gone]

    def leaves(later: tuple[str, ...], place: str, taken: list[int]) -> bool:
        """Whether each arc of ``later`` can still have its least once ``taken`` have left ``place``."""
        gone = [(place, token) for token in taken]
        for name in later:
            left = free(name, gone)
            if len(left) < leasts[name]:
                return False
            gone += [(shape.arcs[name][0], token) for token in left[:leasts[name]]]
        return True

    if shape.function == "even_shares":
        for name in shape.decides:
            if len(free(name, [])) < leasts[name]:
                return None
            given[name] = free(name, [])[:leasts[name]]
        if any(fits(name) < leasts[name] for name in shape.decides):
            return None
        moved = True
        while moved:
            moved = False
            for name in shape.decides:
                if fits(name) > taking[name] and free(name, []):
                    given[name].append(free(name, [])[0])
                    taking[name] += 1
                    moved = True
    else:
        most = shape.most if shape.function == "as_much_as_fits" else None
        for at, name in enumerate(shape.decides):
            left = free(name, [])
            count = min(len(left), fits(name), len(left) if most is None else most)
            while count >= leasts[name] and not leaves(shape.decides[at + 1:], shape.arcs[name][0], left[:count]):
                count -= 1
            if count < leasts[name]:
                return None
            given[name], taking[name] = left[:count], count
    for name in shape.arcs:
        if name not in shape.decides:
            given[name] = candidates[name][:fits(name)]
            if len(given[name]) < leasts[name]:
                return None
    return {name: sorted(tokens) for name, tokens in given.items()}


def test_every_standard_binding_function_answers_what_the_rules_give():
    enabled = refused = shared = 0
    for seed in range(2000):
        shape = shape_of(seed)
        net = net_of(shape)
        transition = net.transition_named("T")
        assert transition is not None
        binding, _launchable = EnablingDegrees.oldest(net, transition)
        expected = reckoned(shape)
        told = None if binding is None else {
            item.arc.name: [item.place.tokens[index] for index in item.indices] for item in binding.incoming
        }
        assert told == expected, f"net {seed}: {shape}"
        enabled += expected is not None
        refused += expected is None
        shared += expected is not None and len(shape.decides) > 1
    assert min(enabled, refused, shared) >= 300, (enabled, refused, shared)


class Counted(int):
    """A token's index that counts each time it is looked at: compared or hashed."""

    looks = 0

    def __eq__(self, other: object) -> bool:
        Counted.looks += 1
        return int(self) == other

    def __lt__(self, other: Any) -> bool:
        Counted.looks += 1
        return int(self) < other

    def __hash__(self) -> int:
        Counted.looks += 1
        return hash(int(self))


@pytest.mark.parametrize("least", [0, "half"], ids=["no least", "a later least that overlaps"])
@pytest.mark.parametrize("function", ["declaration_order", "even_shares"])
def test_the_work_grows_with_the_tokens_and_not_with_their_square(function, least, monkeypatch):
    """``c`` accepts the older half and, with a least, needs every token of it, so in
    declaration order ``a`` has to give way to it down to none."""
    answering = Bindings._standard

    def counted(transition: Any, engine: Any, handed: dict[str, list[int]], *rest: Any) -> Any:
        return answering(transition, engine, {name: [Counted(index) for index in each] for name, each in handed.items()}, *rest)

    monkeypatch.setattr(Bindings, "_standard", staticmethod(counted))

    def looks(tokens: int) -> int:
        net = NetOperations.build([
            Place("S", int, list(range(tokens))),
            Transition("T", three, outputs=[], binding_function=getattr(BindingFunctions, function)(), inputs=[
                Arcs.take("a", "S", list_of="all"), Arcs.take("b", "S", list_of="all"),
                Arcs.take("c", "S", list_of="all", at_least=tokens // 2 if least else 0,
                          filter=Filters.function(lambda token: token < tokens // 2, name="older half")),
            ]),
        ])
        transition = net.transition_named("T")
        assert transition is not None
        Counted.looks = 0
        assert EnablingDegrees.oldest(net, transition)[0] is not None
        return Counted.looks

    counts = [looks(tokens) for tokens in (64, 128, 256, 512)]
    assert counts[0] >= 64, "each token is looked at"
    for few, many in zip(counts, counts[1:]):
        assert many <= 2.5 * few, counts
