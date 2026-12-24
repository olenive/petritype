"""An arc that ``same_key`` pairs with an earlier one is offered the tokens with that arc's
key, and its filter is asked of those alone, each as the search comes to it
(``rules/enabling.md`` 3): a filter that raises for a token of another key hides no
binding. Where the paired arc could not use a token of its own key, or a later arc of its
place finds none, the search goes back to the arc it is paired with, whose next token may
have another key.

``T`` takes ``a`` from ``Q`` and ``b`` from ``P``, paired by the key ``k``: the tokens are
``(key, number)``, and a key of 0 stands for none. Each filter and guard records what it is
asked."""

import itertools
import random
from typing import Any, Callable, Iterator, Optional

import pytest

from petritype import Arcs, Filters, Guards, Key, NetOperations, Place, Transition, TransitionStatuses
from petritype.core.net_components import EnablingDegrees, Net

pytestmark = pytest.mark.counts_calls

Token = tuple[int, int]
Accepts = Callable[[Token], bool]


class NoAnswer(Exception):
    """A filter raised."""


def recorded(name: str, asked: list[str], accepts: Accepts) -> Any:
    def accept(token: Token) -> bool:
        asked.append(f"{name}{token}")
        return accepts(token)

    return Filters.function(accept, name=f"{name} accepts")


def place(name: str, tokens: list[Token]) -> Place:
    return Place(name, tuple[int, int], tokens, keys={"k": Key(lambda token: token[0] or None, kind=int, optional=True)})


def paired(q: list[Token], p: list[Token], filter: Any, *, auto_concurrency: int = 1) -> Net:
    return NetOperations.build([
        place("Q", q), place("P", p),
        Transition("T", lambda a, b: None, guard=Guards.same_key(("a", "k"), ("b", "k")), auto_concurrency=auto_concurrency,
                   inputs=[Arcs.take("a", "Q"), Arcs.take("b", "P", filter=filter)]),
    ])


def bound(net: Net) -> Optional[dict[str, Token]]:
    """The token each arc of ``T`` is given, ``None`` where it is not enabled."""
    binding, _launchable = EnablingDegrees.oldest(net, net.transitions[0])
    if binding is None:
        return None
    return {item.arc.name: item.place.tokens[item.indices[0]] for item in (*binding.incoming, *binding.reads)}


def raises_for(*keys: int) -> Accepts:
    def accept(token: Token) -> bool:
        if token[0] in keys:
            raise NoAnswer(token)
        return True

    return accept


@pytest.mark.parametrize("p", [[(1, 1), (9, 1)], [(9, 1), (1, 1)]], ids=["behind", "before"])
def test_a_filter_that_raises_for_a_token_of_another_key_hides_no_binding(p):
    asked: list[str] = []
    net = paired([(1, 0)], p, recorded("b", asked, raises_for(9)))
    status = TransitionStatuses.of(net, "T")
    assert status.enabling.enabled and not status.enabling_failed
    assert bound(net) == {"a": (1, 0), "b": (1, 1)}
    assert asked[0] == "b(1, 1)" and set(asked) == {"b(1, 1)"}


def test_one_that_raises_for_a_token_of_that_key_is_told():
    net = paired([(9, 0)], [(1, 1), (9, 1)], recorded("b", [], raises_for(9)))
    assert TransitionStatuses.of(net, "T").enabling_failed
    with pytest.raises(NoAnswer):
        bound(net)


def test_it_is_asked_of_each_token_of_the_key_in_turn_until_one_does_then_of_the_next_key_s():
    asked: list[str] = []
    net = paired(
        [(1, 0), (2, 0), (3, 0)], [(3, 1), (2, 1), (1, 1), (2, 2), (1, 2), (2, 3), (0, 1)],
        recorded("b", asked, lambda token: token == (2, 2)),
    )
    assert bound(net) == {"a": (2, 0), "b": (2, 2)}
    assert asked == ["b(1, 1)", "b(1, 2)", "b(2, 1)", "b(2, 2)"]


def test_counting_the_enabling_degree_asks_of_each_token_once():
    """Four firings of one key, behind forty tokens the filter refuses: counting each reads
    on from where the last left off."""
    asked: list[str] = []
    refused, wanted = [(1, number) for number in range(40)], [(1, number) for number in range(100, 104)]
    net = paired([(1, number) for number in range(4)], [*refused, *wanted, (2, 0)],
                 recorded("b", asked, lambda token: token[1] >= 100), auto_concurrency=9)
    assert TransitionStatuses.of(net, "T").enabling.enabling_degree == 4
    assert asked == [f"b{token}" for token in (*refused, *wanted)]


@pytest.mark.parametrize("paired_first", [True, False])
def test_a_filter_two_arcs_share_is_asked_once_of_a_token(paired_first):
    """``c`` takes from ``P`` too, with the filter of ``b``, and is paired with nothing."""
    asked: list[str] = []
    filter = recorded("f", asked, lambda token: token[1] != 1)
    late = [Arcs.take("b", "P", filter=filter), Arcs.take("c", "P", filter=filter)]
    net = NetOperations.build([
        place("Q", [(2, 0)]), place("P", [(1, 1), (2, 1), (2, 2), (1, 2), (3, 2)]),
        Transition("T", lambda a, b, c: None, guard=Guards.same_key(("a", "k"), ("b", "k")),
                   inputs=[Arcs.take("a", "Q"), *(late if paired_first else reversed(late))]),
    ])
    assert bound(net) == {"a": (2, 0), "b": (2, 2), "c": (1, 2)}
    assert len(asked) == len(set(asked)) and "f(3, 2)" not in asked


@pytest.mark.parametrize("known", [True, False], ids=["no filter", "a filter not asked yet"])
def test_a_later_arc_that_finds_none_goes_back_to_the_arc_the_paired_one_is_paired_with(known):
    """``c`` accepts key 1 alone, which ``b`` has until ``a`` takes the token of key 2."""
    asked: list[str] = []
    net = NetOperations.build([
        place("Q", [(1, 0), (2, 0)]), place("P", [(1, 1), (2, 1)]),
        Transition("T", lambda a, b, c: None, guard=Guards.same_key(("a", "k"), ("b", "k")), inputs=[
            Arcs.take("a", "Q"),
            Arcs.take("b", "P", filter=None if known else recorded("b", asked, lambda token: True)),
            Arcs.take("c", "P", filter=Filters.function(lambda token: token[0] == 1, name="first")),
        ]),
    ])
    assert bound(net) == {"a": (2, 0), "b": (2, 1), "c": (1, 1)}


def test_but_not_where_no_token_of_another_key_would_leave_it_one():
    """``c`` accepts keys 1 and 2, and ``b`` could have no other: ``a`` tries no other token,
    so its guard is asked of the first alone."""
    asked: list[str] = []

    def lone(a: Token) -> bool:
        asked.append(f"guard{a}")
        return True

    net = NetOperations.build([
        place("Q", [(1, 0), (2, 0)]), place("P", [(1, 1)]),
        Transition("T", lambda a, b, c: None,
                   guard=Guards.all_of(Guards.same_key(("a", "k"), ("b", "k")), Guards.function(lone)),
                   inputs=[Arcs.take("a", "Q"), Arcs.take("b", "P"), Arcs.take("c", "P")]),
    ])
    assert bound(net) is None
    assert asked == ["guard(1, 0)"]


def asked_alone(q: list[Token], p: list[Token], b: Accepts, c: Accepts, asked: list[str]) -> Net:
    """``T`` of three arcs, ``b`` paired with ``a`` and ``c`` with nothing, both from ``P``, and
    a guard of ``a`` alone, which tells what ``a`` tried."""

    def lone(a: Token) -> bool:
        asked.append(f"guard{a}")
        return True

    return NetOperations.build([
        place("Q", q), place("P", p),
        Transition("T", lambda a, b, c: None,
                   guard=Guards.all_of(Guards.same_key(("a", "k"), ("b", "k")), Guards.function(lone)), inputs=[
                       Arcs.take("a", "Q"), Arcs.take("b", "P", filter=recorded("b", asked, b)),
                       Arcs.take("c", "P", filter=recorded("c", asked, c)),
                   ]),
    ])


def test_nor_where_the_filter_has_refused_every_such_token():
    """``b`` refused the one token of key 2 when ``a`` had that key."""
    asked: list[str] = []
    net = asked_alone([(2, 0), (1, 0), (1, 9)], [(1, 1), (2, 1)], lambda t: t[0] == 1, lambda t: t[0] == 1, asked)
    assert bound(net) is None
    assert [each for each in asked if each.startswith("guard")] == ["guard(2, 0)", "guard(1, 0)"]


def test_nor_where_only_a_token_of_its_own_key_might_which_its_filter_then_refuses():
    asked: list[str] = []
    net = asked_alone([(1, 0), (1, 9)], [(1, 1), (1, 2)], lambda t: t[1] == 1, lambda t: t[1] == 1, asked)
    assert bound(net) is None
    assert asked == ["guard(1, 0)", "b(1, 1)", "c(1, 1)", "c(1, 2)", "b(1, 2)"]


def test_a_filter_that_raises_for_a_later_token_of_the_key_hides_no_binding_either():
    """``c`` finds none until ``d`` takes another; ``b`` is not come back to."""
    asked: list[str] = []
    net = NetOperations.build([
        place("Q", [(1, 0)]), place("P", [(1, 1), (1, 2), (2, 1)]),
        Transition("T", lambda a, b, d, c: None, guard=Guards.same_key(("a", "k"), ("b", "k")), inputs=[
            Arcs.take("a", "Q"),
            Arcs.take("b", "P", filter=recorded("b", asked, lambda token: raises_for(2)((token[1], 0)))),
            Arcs.take("d", "P"),
            Arcs.take("c", "P", filter=Filters.function(lambda token: token[0] == 1, name="key 1")),
        ]),
    ])
    assert bound(net) == {"a": (1, 0), "b": (1, 1), "d": (2, 1), "c": (1, 2)}
    assert asked == ["b(1, 1)"]


def test_an_arc_that_takes_all_goes_back_to_the_arc_that_would_have_the_paired_one_take_from_its_list():
    """The guard wants ``c`` to take ``(3, 1)`` alone, which it does once ``b`` has ``(2, 1)``."""

    def wanted(c: list[Token]) -> bool:
        return c == [(3, 1)]

    def load(a: Token, b: Token, c: list[Token]) -> None:
        return None

    net = NetOperations.build([
        place("Q", [(1, 0), (2, 0)]), place("P", [(1, 1), (2, 1), (3, 1)]),
        Transition("T", load,
                   guard=Guards.all_of(Guards.same_key(("a", "k"), ("b", "k")), Guards.function(wanted)), inputs=[
                       Arcs.take("a", "Q"), Arcs.take("b", "P"),
                       Arcs.take("c", "P", list_of="all", filter=Filters.function(lambda token: token[0] > 1, name="above 1")),
                   ]),
    ])
    binding, _launchable = EnablingDegrees.oldest(net, net.transitions[0])
    assert binding is not None
    assert {item.arc.name: list(item.indices) for item in binding.incoming} == {"a": [1], "b": [1], "c": [2]}


@pytest.mark.parametrize("paired_first", [True, False])
def test_a_filter_two_arcs_share_is_asked_once_of_a_token_in_every_reading(paired_first):
    """Finding the binding asks it of some tokens, by key and in the order of the place;
    counting the enabling degree, a later piece of work, of the others."""
    asked: list[str] = []
    filter = recorded("f", asked, lambda token: token[1] != 1)
    late = [Arcs.take("b", "P", filter=filter), Arcs.take("c", "P", filter=filter)]
    p = [(key, number) for number in range(4) for key in (1, 2, 3)]
    net = NetOperations.build([
        place("Q", [(3, 0), (3, 1), (2, 0), (1, 0)]), place("P", p),
        Transition("T", lambda a, b, c: None, guard=Guards.same_key(("a", "k"), ("b", "k")), auto_concurrency=9,
                   inputs=[Arcs.take("a", "Q"), *(late if paired_first else reversed(late))]),
    ])
    assert bound(net) is not None
    first = len(asked)
    assert TransitionStatuses.of(net, "T").enabling.enabling_degree > 1
    assert 0 < first < len(asked) == len(set(asked))


# --- against a plain reckoning ----------------------------------------------------------------


ARCS = "abcd"


class Drawn:
    """A net drawn by chance: each arc's place, ``Q`` or ``P``, and whether it reads; what
    its filter and the guard that names it alone answer of each token, ``None`` where the
    filter raises; and by each paired arc, the earlier one it is paired with."""

    def __init__(self, chance: random.Random) -> None:
        self.tokens = {
            name: [(chance.randint(0, 3), number) for number in range(chance.randint(1, 5))] for name in "QP"
        }
        self.arcs = {name: (chance.choice("QPP"), chance.random() < 0.3) for name in ARCS[:chance.randint(2, 4)]}
        names = list(self.arcs)
        self.source: dict[str, str] = {}
        for at, late in enumerate(names):
            if at and (at == 1 or chance.random() < 0.5):  # with an arc that is paired with none before it
                self.source[late] = chance.choice([name for name in names[:at] if name not in self.source])
        fails = chance.choice([0.0, 0.1, 0.25])
        every = [token for tokens in self.tokens.values() for token in tokens]
        self.filters = {
            name: {token: None if chance.random() < fails else chance.random() < 0.6 for token in every}
            for name in names if chance.random() < 0.7
        }
        self.guards = {name: {token: chance.random() < 0.7 for token in every} for name in names if chance.random() < 0.4}


    def searched_as_one(self) -> bool:
        """Whether a pair or one place joins all its arcs: the search takes those that do not
        bear on each other apart, one part after another, which the reckoning does not."""
        places = {place for place, _reads in self.arcs.values()}
        return len(places) == 1 or any(self.arcs[late][0] != self.arcs[early][0] for late, early in self.source.items())


def built(drawn: Drawn, asked: list[str]) -> Net:
    def filter_of(name: str) -> Any:
        if name not in drawn.filters:
            return None

        def accepts(token: Token) -> bool:
            answer = drawn.filters[name][token]
            if answer is None:
                raise NoAnswer(token)
            return answer

        return recorded(name, asked, accepts)

    def guard_of(name: str) -> Any:
        def passes(given: Token) -> bool:
            asked.append(f"guard {name}{given}")
            return drawn.guards[name][given]

        scope: dict[str, Any] = {"passes": passes}
        return Guards.function(eval(f"lambda {name}: passes({name})", scope), name=f"guard of {name}")

    parts = [Guards.same_key((early, "k"), (late, "k")) for late, early in drawn.source.items()]
    parts += [guard_of(name) for name in drawn.guards]
    function = eval(f"lambda {', '.join(drawn.arcs)}: None")
    return NetOperations.build([
        *[place(name, tokens) for name, tokens in drawn.tokens.items()],
        Transition("T", function, guard=parts[0] if len(parts) == 1 else Guards.all_of(*parts), inputs=[
            (Arcs.read if reads else Arcs.take)(name, on, filter=filter_of(name)) for name, (on, reads) in drawn.arcs.items()
        ]),
    ])


def reckoned(drawn: Drawn, asked: set[str]) -> Optional[dict[str, Token]]:
    """The binding found one step at a time: each arc in turn tries the tokens of its place
    oldest first, a paired one those with its partner's key alone, that its filter accepts
    and no arc before it took, and the arc before it its next where it finds none."""
    names = list(drawn.arcs)

    def offered(name: str, chosen: dict[str, Token]) -> Iterator[Token]:
        on = drawn.arcs[name][0]
        for token in drawn.tokens[on]:
            if name in drawn.source:
                key = chosen[drawn.source[name]][0]
                if not key or token[0] != key:
                    continue
            if name in drawn.filters:
                asked.add(f"{name}{token}")
                answer = drawn.filters[name][token]
                if answer is None:
                    raise NoAnswer(token)
                if not answer:
                    continue
            if not any(token == other and drawn.arcs[before][0] == on for before, other in chosen.items()):
                yield token

    def descend(chosen: dict[str, Token]) -> Optional[dict[str, Token]]:
        if len(chosen) == len(names):
            return chosen
        name = names[len(chosen)]
        for token in offered(name, chosen):
            if name in drawn.guards:
                asked.add(f"guard {name}{token}")
                if not drawn.guards[name][token]:
                    continue
            found = descend({**chosen, name: token})
            if found is not None:
                return found
        return None

    return descend({})


@pytest.mark.parametrize("block", range(20))
def test_the_search_finds_what_a_step_back_at_a_time_finds_and_asks_no_more(block):
    """Two hundred nets a block, drawn by a fixed seed."""
    chance = random.Random(block)
    kinds = {"bound beside a failure": 0, "bound": 0, "none": 0}
    for _net in range(200):
        drawn = Drawn(chance)
        if not drawn.searched_as_one():
            continue
        asked: list[str] = []
        net = built(drawn, asked)
        plainly: set[str] = set()
        try:
            expected = reckoned(drawn, plainly)
        except NoAnswer:
            try:
                bound(net)  # it may go back further at once, and so past the failure
            except NoAnswer:
                pass
            continue
        assert bound(net) == expected, vars(drawn)
        assert set(asked) <= plainly and len(set(asked)) == len(asked), (vars(drawn), sorted(set(asked) - plainly))
        raises = any(None in each.values() for each in drawn.filters.values())
        kinds["none" if expected is None else "bound beside a failure" if raises else "bound"] += 1
    assert all(kinds.values()), kinds


def test_the_drawn_nets_pair_arcs_of_one_place_and_of_two():
    drawn = [Drawn(random.Random(seed)) for seed in range(50)]
    same = [
        each.arcs[late][0] == each.arcs[early][0]
        for each in drawn for late, early in each.source.items()
    ]
    assert len(set(same)) == 2 and any(len(set(itertools.chain(each.source.values()))) > 1 for each in drawn)
