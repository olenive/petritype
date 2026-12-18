"""Stage 1 property tests: binding search, key lookups, filters, and enabling degree.

Each property compares the engine against a plain brute-force nested-loop oracle
derived directly from ``rules/arcs.md``, ``rules/enabling.md``, ``rules/places.md``,
and ``rules/firing.md``.
"""

from __future__ import annotations

import asyncio
import inspect
import itertools
from typing import Any, Callable, Mapping, Optional, Sequence

import pytest
from hypothesis import given, strategies as st

from petritype import (
    Arcs,
    Enabling,
    EnablingDegrees,
    Filter,
    Filters,
    Guard,
    Guards,
    Net,
    NetOperations,
    NestedNets,
    Parameter,
    Place,
    Query,
    Transition,
)
from petritype.core.events import Launched

from .strategies import (
    DEFAULT_ITEM_PARAMS,
    ITEM_KEYS,
    ITEM_KEY_KINDS,
    TAGS,
    Item,
    item_bags,
    item_params,
    optional_standard_filter,
    standard_filter,
)

pytestmark = pytest.mark.property


# --- Brute-force oracle helpers ----------------------------------------------------------------


def _oracle_key_value(item: Item, key: str) -> Any:
    """Read key value directly from ``Item`` (``None`` means absent)."""
    return getattr(item, key)


def _oracle_compare(op: str, value: Any, target: Any) -> bool:
    """Plain comparison matching ``arcs.md`` 12-13 and ``nets-and-tokens.md`` 10-11."""
    if value is None or target is None:
        return op == "not_equal"
    if type(value) is float and type(target) is int:
        target = float(target)
    if type(value) is not type(target):
        return op == "not_equal"
    if op == "equal":
        return value == target
    if op == "not_equal":
        return value != target
    if op == "less_than":
        return value < target
    if op == "at_most":
        return value <= target
    if op == "greater_than":
        return value > target
    if op == "at_least":
        return value >= target
    raise AssertionError(f"unexpected op {op!r}")


def _oracle_filter_accepts(flt: Optional[Filter], item: Item, params: Mapping[str, Any]) -> bool:
    """Plain recursive evaluator for standard filters over ``Item``."""
    if flt is None:
        return True
    fn = flt.function
    if fn == "all_of":
        return all(_oracle_filter_accepts(part, item, params) for part in (flt.filters or ()))
    assert flt.key is not None
    value = _oracle_key_value(item, flt.key)
    if fn == "absent":
        return value is None
    if fn == "present":
        return value is not None
    if fn == "one_of":
        return value is not None and any(_oracle_compare("equal", value, v) for v in (flt.values or ()))
    target = params[flt.parameter] if flt.parameter is not None else flt.value
    return _oracle_compare(fn, value, target)


def _hold_tokens_by_read(
    net: Net,
    place_name: str,
    held_indices: set[int],
    holder_name: str = "__hold_reader__",
) -> None:
    """Reserve a read-all transition so exactly ``held_indices`` of ``place_name`` are read-held."""
    if not held_indices:
        return
    firing = asyncio.run(NetOperations.fire(net, holder_name))
    assert firing is not None and firing.reserved


def _make_hold_reader(place_name: str, tokens: list[Item], held_indices: set[int], name: str = "__hold_reader__") -> Transition:
    """A waits-for-launch survey transition that holds exactly ``held_indices`` as read-held."""
    target_ids = {id(tokens[i]) for i in held_indices}

    def pick_held(all_tokens: list[Item]) -> list[Item]:
        # Match by position against the original snapshot using object identity on first pass.
        chosen = []
        remaining = dict.fromkeys(sorted(held_indices))
        for idx, tok in enumerate(all_tokens):
            if idx in remaining and id(tok) in target_ids:
                chosen.append(tok)
        return chosen

    def noop(held: list[Item]) -> None:
        return None

    return Transition(
        name,
        noop,
        inputs=[Arcs.read("held", place_name, list_of="all", filter=Filters.over_all(pick_held, name=f"pick_{name}"))],
        waits_for_launch=True,
        inline=True,
    )


def _typed_body(
    fn: Callable[..., Any],
    arg_types: dict[str, Any],
    return_type: Any = None,
) -> Callable[..., Any]:
    """Attach explicit keyword-only signature and type annotations to a generated body."""
    fn.__signature__ = inspect.Signature(  # type: ignore[attr-defined]
        [inspect.Parameter(name, inspect.Parameter.KEYWORD_ONLY, annotation=tp) for name, tp in arg_types.items()],
        return_annotation=return_type,
    )
    fn.__annotations__ = {**arg_types, "return": return_type}
    return fn


def _oracle_same_key_ok(
    tokens_by_arc: dict[str, Item],
    pairs: Sequence[tuple[tuple[str, str], tuple[str, str]]],
) -> bool:
    for (arc_a, key_a), (arc_b, key_b) in pairs:
        va = _oracle_key_value(tokens_by_arc[arc_a], key_a)
        vb = _oracle_key_value(tokens_by_arc[arc_b], key_b)
        if va is None or vb is None:
            return False
        if type(va) is not type(vb) or va != vb:
            return False
    return True


# --- 1. Standard filters, keys, and Query ------------------------------------------------------


@given(
    bag=item_bags(min_size=0, max_size=10),
    params1=item_params(),
    params2=item_params(),
    flt=standard_filter(allow_params=True, max_conjuncts=3),
    distinct_key=st.sampled_from(tuple(ITEM_KEY_KINDS)),
)
def test_standard_filters_and_queries_match_oracle(
    bag: list[Item],
    params1: dict[str, Any],
    params2: dict[str, Any],
    flt: Filter,
    distinct_key: str,
) -> None:
    net = NetOperations.build(
        [Place("P", Item, list(bag), keys=ITEM_KEYS)],
        params=dict(params1),
        exposed=True,
    )

    # Check Query.matches under initial params
    expected_indices = [i for i, item in enumerate(bag) if _oracle_filter_accepts(flt, item, params1)]
    matches = Query.matches(net, flt)
    ids = net.place("P").token_ids
    assert [m.token_id for m in matches] == [ids[i] for i in expected_indices]
    assert [m.token for m in matches] == [bag[i] for i in expected_indices]

    # Check Query.distinct preserves order of first appearance and strict type distinction
    expected_distinct: list[Any] = []
    seen: set[tuple[type, Any]] = set()
    for item in bag:
        v = _oracle_key_value(item, distinct_key)
        if v is not None and (type(v), v) not in seen:
            seen.add((type(v), v))
            expected_distinct.append(v)
    assert Query.distinct(net, distinct_key) == expected_distinct

    # Mutate all parameters and verify Query.matches updates accordingly
    for name, value in params2.items():
        NestedNets.set_param(net, name, value)
    expected_indices_2 = [i for i, item in enumerate(bag) if _oracle_filter_accepts(flt, item, params2)]
    matches_2 = Query.matches(net, flt)
    assert [m.token_id for m in matches_2] == [ids[i] for i in expected_indices_2]


@given(
    op=st.sampled_from(("equal", "not_equal", "one_of")),
    float_key=st.sampled_from(("score", "opt_float")),
)
def test_float_equality_filters_refused_at_build(op: str, float_key: str) -> None:
    flt = Filters.one_of(float_key, [1.0]) if op == "one_of" else getattr(Filters, op)(float_key, 1.0)
    with pytest.raises(ValueError):
        NetOperations.build(
            [
                Place("P", Item, [], keys=ITEM_KEYS),
                Transition("T", lambda x: None, inputs=[Arcs.take("x", "P", filter=flt)], inline=True),
            ]
        )


@given(op=st.sampled_from(("less_than", "at_most", "greater_than", "at_least")))
def test_bool_order_filters_refused_at_build(op: str) -> None:
    flt = getattr(Filters, op)("flag", True)
    with pytest.raises(ValueError):
        NetOperations.build(
            [
                Place("P", Item, [], keys=ITEM_KEYS),
                Transition("T", lambda x: None, inputs=[Arcs.take("x", "P", filter=flt)], inline=True),
            ]
        )


@given(
    bad_case=st.sampled_from(
        [
            Filters.equal("missing_key", 1),
            Filters.equal("num", True),
            Filters.equal("num", 1.5),
            Filters.equal("num", "a"),
            Filters.equal("flag", 1),
            Filters.equal("tag", 1),
            Filters.equal("num", Parameter("no_such_param")),
        ]
    )
)
def test_misdeclared_standard_filters_refused_at_build(bad_case: Filter) -> None:
    with pytest.raises(ValueError):
        NetOperations.build(
            [
                Place("P", Item, [], keys=ITEM_KEYS),
                Transition("T", lambda x: None, inputs=[Arcs.take("x", "P", filter=bad_case)], inline=True),
            ],
            params=dict(DEFAULT_ITEM_PARAMS),
        )


# --- 2. Input arcs sharing a place -------------------------------------------------------------


# One input arc of the shared-place cases: name, "take" or "read", a weight or "all",
# what it declares as list_of, its at_least, and its filter.
_ArcSpec = tuple[str, str, Any, Any, int, Optional[Filter]]
_NEW = Item(tag="a", num=0, flag=False, score=0.0)


@st.composite
def _shared_place_case(draw: st.DrawFn) -> dict[str, Any]:
    """Two or three arcs of a number, each taking or reading, and at times a reset
    arc and a survey arc, all on ``P``, declared in any order; tokens read by a
    firing of another transition; a minimum; and at times an output arc of new
    tokens back into ``P``, which then has a capacity."""
    params = draw(item_params())

    def maybe_filter() -> Optional[Filter]:
        # None often, and a tag often, so that the arcs' choices collide and the search goes back.
        return draw(st.one_of(
            st.none(), st.builds(Filters.equal, st.just("tag"), st.sampled_from(TAGS)),
            optional_standard_filter(allow_params=True),
        ))

    arcs_spec: list[_ArcSpec] = []
    for i in range(draw(st.integers(min_value=2, max_value=3))):
        does = draw(st.sampled_from(("take", "take", "read")))
        weight = draw(st.sampled_from((1, 1, 2)))
        list_of = weight if (weight > 1 or draw(st.booleans())) else None
        arcs_spec.append((f"a{i}", does, weight, list_of, 0, maybe_filter()))
    for name, does in (("reset", "take"), ("survey", "read")):
        if draw(st.booleans()):
            at_least = draw(st.integers(min_value=0, max_value=2))
            arcs_spec.append((name, does, "all", "all", at_least, maybe_filter()))
    arcs_spec = draw(st.permutations(arcs_spec))
    bag = draw(item_bags(min_size=0, max_size=8))
    held_indices = set(
        draw(st.lists(st.integers(min_value=0, max_value=max(0, len(bag) - 1)), max_size=min(3, len(bag))))
        if bag
        else []
    )
    back = draw(st.sampled_from((None, None, 1, 2, 3)))
    minimum = draw(st.sampled_from((0, 0, 1, 2)))
    capacity = None if back is None else max(len(bag) + draw(st.integers(min_value=0, max_value=2)), minimum, 1)
    return {
        "bag": bag,
        "params": params,
        "arcs_spec": arcs_spec,
        "use_guard": draw(st.booleans()),
        "guard_bound": draw(st.integers(min_value=-2, max_value=5)),
        "held_indices": held_indices,
        "auto_concurrency": draw(st.integers(min_value=1, max_value=3)),
        "minimum": minimum,
        "capacity": capacity,
        "back": back,
    }


def _oracle_never_fits(case: dict[str, Any]) -> bool:
    """Whether no firing could ever fit ``P``'s capacity (``places.md`` 15), so the
    build refuses the net: the output arc's count above it, an arc's own need, or
    what the arcs take together plus the larger of the minimum and what they read."""
    capacity, minimum = case["capacity"], case["minimum"]
    if capacity is None:
        return False
    if case["back"] > capacity:
        return True
    took = read = 0
    for _name, does, weight, _list_of, at_least, _flt in case["arcs_spec"]:
        number = at_least if weight == "all" else weight
        if (number + minimum if does == "take" else number) > capacity:
            return True
        if does == "take":
            took += number
        else:
            read += number
    return took + max(minimum, read) > capacity


def _oracle_find_shared_binding(
    case: dict[str, Any],
    guard_fn: Optional[Callable[[dict[str, list[Item]]], bool]],
    aside: set[int],
    in_use: Optional[set[int]],
    coming: int,
) -> Optional[dict[str, tuple[int, ...]]]:
    """Every choice tried, as ``arcs.md`` 10 and ``enabling.md`` 1-3 state it: the
    arcs of a number in declaration order, oldest combinations first, each passing
    over what an earlier one chose and, for an arc that takes, the tokens ``in_use``;
    then the reset arc given what its filter accepts of the rest, no more than the
    tokens present less the minimum and less what the arcs of a number take, waiting
    while one of them is in use; then the survey arc what is left; then the guard and
    the limits (``places.md`` 8, 9). ``aside`` is what firings counted before take,
    and ``coming`` the room they hold. ``None`` when no choice does."""
    bag: list[Item] = case["bag"]
    params: dict[str, Any] = case["params"]
    numbers = [spec for spec in case["arcs_spec"] if spec[2] != "all"]
    reset = next((spec for spec in case["arcs_spec"] if spec[2] == "all" and spec[1] == "take"), None)
    survey = next((spec for spec in case["arcs_spec"] if spec[2] == "all" and spec[1] == "read"), None)
    present = len(bag) - len(aside)
    minimum, capacity, back = case["minimum"], case["capacity"], case["back"]

    def accepted(flt: Optional[Filter]) -> list[int]:
        return [i for i, item in enumerate(bag) if i not in aside and _oracle_filter_accepts(flt, item, params)]

    def finish(used: set[int], chosen: dict[str, tuple[int, ...]]) -> Optional[dict[str, tuple[int, ...]]]:
        chosen = dict(chosen)
        took = sum(weight for _n, does, weight, *_rest in numbers if does == "take")
        if reset is not None:
            rest = [i for i in accepted(reset[5]) if i not in used]
            if minimum:
                rest = rest[:max(present - minimum - took, 0)]
            if len(rest) < reset[4] or (in_use is not None and any(i in in_use for i in rest)):
                return None
            chosen[reset[0]] = tuple(rest)
            used = used | set(rest)
            took += len(rest)
        if survey is not None:
            rest = [i for i in accepted(survey[5]) if i not in used]
            if len(rest) < survey[4]:
                return None
            chosen[survey[0]] = tuple(rest)
        if guard_fn is not None and not guard_fn({name: [bag[i] for i in idxs] for name, idxs in chosen.items()}):
            return None
        if minimum and took and present - took < minimum:
            return None
        if back is not None and max(back - took, 0) > capacity - len(bag) - coming:
            return None
        return {name: chosen[name] for name, *_rest in case["arcs_spec"]}

    def backtrack(pos: int, used: set[int], chosen: dict[str, tuple[int, ...]]) -> Optional[dict[str, tuple[int, ...]]]:
        if pos == len(numbers):
            return finish(used, chosen)
        name, does, weight, _list_of, _least, flt = numbers[pos]
        avail = [
            i for i in accepted(flt)
            if i not in used and not (does == "take" and in_use is not None and i in in_use)
        ]
        for combo in itertools.combinations(avail, weight):
            res = backtrack(pos + 1, used | set(combo), {**chosen, name: combo})
            if res is not None:
                return res
        return None

    return backtrack(0, set(), {})


@given(case=_shared_place_case())
def test_input_arcs_sharing_a_place_match_oracle(case: dict[str, Any]) -> None:
    bag: list[Item] = case["bag"]
    params: dict[str, Any] = case["params"]
    arcs_spec: list[_ArcSpec] = case["arcs_spec"]
    use_guard: bool = case["use_guard"]
    guard_bound: int = case["guard_bound"]
    held_indices: set[int] = case["held_indices"]
    auto_concurrency: int = case["auto_concurrency"]
    back: Optional[int] = case["back"]

    # An optional designer's guard: the sum of the first two arcs' nums at most guard_bound.
    list_names = {name for name, _d, _w, list_of, _l, _f in arcs_spec if list_of is not None}

    def oracle_guard(handed: dict[str, list[Item]]) -> bool:
        return sum(x.num for x in handed["a0"]) + sum(x.num for x in handed["a1"]) <= guard_bound

    guard: Optional[Guard] = None
    if use_guard:
        def engine_guard(a0: Any, a1: Any) -> bool:
            l0 = a0 if "a0" in list_names else [a0]
            l1 = a1 if "a1" in list_names else [a1]
            return sum(x.num for x in l0) + sum(x.num for x in l1) <= guard_bound

        guard = Guards.function(engine_guard, name="sum_fits")

    received: list[dict[str, list[Item]]] = []

    def body(**kwargs: Any) -> Any:
        received.append(
            {name: (list(kwargs[name]) if name in list_names else [kwargs[name]]) for name, *_ in arcs_spec}
        )
        return None if back is None else _NEW if back == 1 else [_NEW] * back

    returns = None if back is None else Item if back == 1 else list[Item]
    _typed_body(body, {name: (list[Item] if name in list_names else Item) for name, *_ in arcs_spec}, returns)

    made = {"take": Arcs.take, "read": Arcs.read}
    input_arcs = [
        made[does](name, "P", list_of=list_of, filter=flt, **({"at_least": at_least} if at_least else {}))
        for name, does, _w, list_of, at_least, flt in arcs_spec
    ]
    nodes: list[Any] = [
        Place("P", Item, list(bag), keys=ITEM_KEYS, capacity=case["capacity"], minimum=case["minimum"]),
        Transition(
            "T", body, guard=guard, inputs=input_arcs, auto_concurrency=auto_concurrency, inline=True,
            outputs=[] if back is None else [Arcs.output("back", "P", count=back)],
        ),
    ]
    if held_indices:
        nodes.append(_make_hold_reader("P", bag, held_indices))

    never = _oracle_never_fits(case)
    try:
        net = NetOperations.build(nodes, params=dict(params), record_events=True)
    except ValueError as error:
        assert never and "could never be enabled" in str(error), str(error)
        return
    assert not never, "a net no firing could ever fit is refused when built"
    _hold_tokens_by_read(net, "P", held_indices)

    # The enabling degree (enabling.md 7): each firing counted sets aside what it would
    # take, holds what it would read in use to an arc that takes, and holds its room.
    gfn = oracle_guard if use_guard else None
    aside: set[int] = set()
    in_use: set[int] = set(held_indices)
    coming = 0
    oracle_bindings: list[dict[str, tuple[int, ...]]] = []
    for _ in range(auto_concurrency):
        b = _oracle_find_shared_binding(case, gfn, aside, in_use, coming)
        if b is None:
            break
        oracle_bindings.append(b)
        took = 0
        for name, does, *_rest in arcs_spec:
            (aside if does == "take" else in_use).update(b[name])
            took += len(b[name]) if does == "take" else 0
        coming += max(back - took, 0) if back is not None else 0

    if oracle_bindings:
        expected_enabling = Enabling(enabled=True, enabling_degree=len(oracle_bindings), waiting_for_free_token=False)
    elif _oracle_find_shared_binding(case, gfn, set(), None, 0) is not None:
        expected_enabling = Enabling(enabled=True, enabling_degree=0, waiting_for_free_token=True)
    else:
        expected_enabling = Enabling(enabled=False, enabling_degree=0, waiting_for_free_token=False)

    t = net.transition_named("T")
    assert t is not None
    assert EnablingDegrees.of(net, t) == expected_enabling

    # If launchable, fire once and check the exact tokens each arc is handed, and their ids.
    if oracle_bindings:
        firing = asyncio.run(NetOperations.fire(net, "T", wait=True))
        assert firing is not None and firing.outcome is not None and firing.outcome.landed
        first = oracle_bindings[0]
        assert received == [{name: [bag[i] for i in idxs] for name, idxs in first.items()}]
        launched = [e for e in net.drain_events() if isinstance(e, Launched) and e.transition == "T"]
        assert len(launched) == 1
        expected_ids = [(name, idx + 1) for name, idxs in first.items() for idx in idxs]
        assert [(tok.arc, tok.id) for tok in launched[0].tokens] == expected_ids


# --- 3. same_key pairing and all_of guards -----------------------------------------------------


@st.composite
def _same_key_case(draw: st.DrawFn) -> dict[str, Any]:
    n_places = draw(st.sampled_from((2, 3)))
    bags = [draw(item_bags(min_size=0, max_size=6)) for _ in range(n_places)]
    params = draw(item_params())
    does = [draw(st.sampled_from(("take", "read"))) for _ in range(n_places)]
    if all(d == "read" for d in does):
        does[0] = "take"
    flts = [draw(optional_standard_filter(allow_params=True)) for _ in range(n_places)]

    # Keys eligible for same_key (str, int, bool - required or optional; never float)
    key_choices = ("tag", "num", "flag", "opt_int", "opt_str")
    k01 = draw(st.sampled_from(key_choices))
    pairs: list[tuple[tuple[str, str], tuple[str, str]]] = [(("a0", k01), ("a1", k01))]

    # Optionally pair a0 and a1 on a second key too!
    if draw(st.booleans()):
        k01_b = draw(st.sampled_from(tuple(k for k in key_choices if k != k01)))
        pairs.append((("a0", k01_b), ("a1", k01_b)))

    # If 3 places, pair a0 with a2 (fan-out from a0; chains are refused by rules)
    if n_places == 3:
        k02 = draw(st.sampled_from(key_choices))
        pairs.append((("a0", k02), ("a2", k02)))

    use_extra_guard = draw(st.booleans())
    guard_limit = draw(st.integers(min_value=-2, max_value=5))
    held = [
        set(
            draw(st.lists(st.integers(min_value=0, max_value=max(0, len(b) - 1)), max_size=min(2, len(b))))
            if b
            else []
        )
        for b in bags
    ]
    auto_concurrency = draw(st.integers(min_value=1, max_value=3))
    return {
        "bags": bags,
        "params": params,
        "does": does,
        "flts": flts,
        "pairs": pairs,
        "use_extra_guard": use_extra_guard,
        "guard_limit": guard_limit,
        "held": held,
        "auto_concurrency": auto_concurrency,
    }


def _oracle_same_key_binding(
    bags: list[list[Item]],
    does: list[str],
    flts: list[Optional[Filter]],
    pairs: list[tuple[tuple[str, str], tuple[str, str]]],
    params: dict[str, Any],
    extra_guard: Optional[Callable[[dict[str, Item]], bool]],
    aside: list[set[int]],
    held: list[set[int]],
) -> Optional[tuple[int, ...]]:
    """Brute-force Cartesian product in declaration order (oldest first)."""
    n = len(bags)
    elig: list[list[int]] = []
    for p in range(n):
        blocked = aside[p] | (held[p] if does[p] == "take" else set())
        elig.append(
            [i for i, item in enumerate(bags[p]) if i not in blocked and _oracle_filter_accepts(flts[p], item, params)]
        )
    for idxs in itertools.product(*elig):
        by_arc = {f"a{p}": bags[p][idxs[p]] for p in range(n)}
        if not _oracle_same_key_ok(by_arc, pairs):
            continue
        if extra_guard is not None and not extra_guard(by_arc):
            continue
        return idxs
    return None


@given(case=_same_key_case())
def test_same_key_and_all_of_guards_match_oracle(case: dict[str, Any]) -> None:
    bags: list[list[Item]] = case["bags"]
    params: dict[str, Any] = case["params"]
    does: list[str] = case["does"]
    flts: list[Optional[Filter]] = case["flts"]
    pairs: list[tuple[tuple[str, str], tuple[str, str]]] = case["pairs"]
    use_extra_guard: bool = case["use_extra_guard"]
    guard_limit: int = case["guard_limit"]
    held: list[set[int]] = case["held"]
    auto_concurrency: int = case["auto_concurrency"]
    n = len(bags)

    guard_parts: list[Guard] = [Guards.same_key(left, right) for left, right in pairs]

    def oracle_extra(by_arc: dict[str, Item]) -> bool:
        return by_arc["a0"].num + by_arc["a1"].num <= guard_limit

    if use_extra_guard:
        def sum_ok(a0: Item, a1: Item) -> bool:
            return a0.num + a1.num <= guard_limit

        guard_parts.append(Guards.function(sum_ok, name="sum_ok"))

    guard = guard_parts[0] if len(guard_parts) == 1 else Guards.all_of(*guard_parts)

    received: list[tuple[Item, ...]] = []

    def body(**kwargs: Any) -> None:
        received.append(tuple(kwargs[f"a{p}"] for p in range(n)))

    input_arcs = [
        (Arcs.take if does[p] == "take" else Arcs.read)(f"a{p}", f"P{p}", filter=flts[p])
        for p in range(n)
    ]
    nodes: list[Any] = [Place(f"P{p}", Item, list(bags[p]), keys=ITEM_KEYS) for p in range(n)]
    nodes.append(Transition("T", body, guard=guard, inputs=input_arcs, auto_concurrency=auto_concurrency, inline=True))
    for p in range(n):
        if held[p]:
            nodes.append(_make_hold_reader(f"P{p}", bags[p], held[p], name=f"__hold_{p}__"))

    net = NetOperations.build(nodes, params=dict(params))
    for p in range(n):
        _hold_tokens_by_read(net, f"P{p}", held[p], holder_name=f"__hold_{p}__")

    extra = oracle_extra if use_extra_guard else None
    aside: list[set[int]] = [set() for _ in range(n)]
    oracle_bindings: list[tuple[int, ...]] = []
    for _ in range(auto_concurrency):
        b = _oracle_same_key_binding(bags, does, flts, pairs, params, extra, aside, held)
        if b is None:
            break
        oracle_bindings.append(b)
        for p in range(n):
            if does[p] == "take":
                aside[p].add(b[p])

    if oracle_bindings:
        expected = Enabling(enabled=True, enabling_degree=len(oracle_bindings), waiting_for_free_token=False)
    else:
        empty_held = [set() for _ in range(n)]
        empty_aside = [set() for _ in range(n)]
        if _oracle_same_key_binding(bags, does, flts, pairs, params, extra, empty_aside, empty_held) is not None:
            expected = Enabling(enabled=True, enabling_degree=0, waiting_for_free_token=True)
        else:
            expected = Enabling(enabled=False, enabling_degree=0, waiting_for_free_token=False)

    t = net.transition_named("T")
    assert t is not None
    assert EnablingDegrees.of(net, t) == expected

    if oracle_bindings:
        firing = asyncio.run(NetOperations.fire(net, "T", wait=True))
        assert firing is not None and firing.outcome is not None and firing.outcome.landed
        first = oracle_bindings[0]
        assert received == [tuple(bags[p][first[p]] for p in range(n))]


# --- 4. Reset, read, survey, and inhibitor arcs ------------------------------------------------


@st.composite
def _reset_survey_inhibitor_case(draw: st.DrawFn) -> dict[str, Any]:
    main_bag = draw(item_bags(min_size=0, max_size=7))
    inh_same_place = draw(st.booleans())
    inh_bag = main_bag if inh_same_place else draw(item_bags(min_size=0, max_size=5))
    params = draw(item_params())
    arc_kind = draw(st.sampled_from(("reset", "survey")))
    at_least = draw(st.integers(min_value=0, max_value=3))
    filter_kind = draw(st.sampled_from(("none", "standard", "over_all_even_pos")))
    main_filter = draw(standard_filter(allow_params=True, max_conjuncts=2)) if filter_kind == "standard" else None

    minimum = draw(st.integers(min_value=0, max_value=2)) if arc_kind == "reset" else 0
    # Optional output arc following the reset arc into a capped place
    cap_out: Optional[int] = None
    if arc_kind == "reset" and draw(st.booleans()):
        cap_out = draw(st.integers(min_value=max(1, at_least), max_value=5))
    out_initial = draw(st.integers(min_value=0, max_value=cap_out)) if cap_out is not None else 0

    use_inhibitor = draw(st.booleans())
    inh_count = draw(st.integers(min_value=1, max_value=4))
    inh_filter = draw(optional_standard_filter(allow_params=True))

    held_main = set(
        draw(st.lists(st.integers(min_value=0, max_value=max(0, len(main_bag) - 1)), max_size=min(3, len(main_bag))))
        if main_bag
        else []
    )
    return {
        "main_bag": main_bag,
        "inh_same_place": inh_same_place,
        "inh_bag": inh_bag,
        "params": params,
        "arc_kind": arc_kind,
        "at_least": at_least,
        "filter_kind": filter_kind,
        "main_filter": main_filter,
        "minimum": minimum,
        "cap_out": cap_out,
        "out_initial": out_initial,
        "use_inhibitor": use_inhibitor,
        "inh_count": inh_count,
        "inh_filter": inh_filter,
        "held_main": held_main,
    }


@given(case=_reset_survey_inhibitor_case())
def test_reset_survey_and_inhibitor_arcs_match_oracle(case: dict[str, Any]) -> None:
    main_bag: list[Item] = case["main_bag"]
    inh_same_place: bool = case["inh_same_place"]
    inh_bag: list[Item] = case["inh_bag"]
    params: dict[str, Any] = case["params"]
    arc_kind: str = case["arc_kind"]
    at_least: int = case["at_least"]
    filter_kind: str = case["filter_kind"]
    main_filter: Optional[Filter] = case["main_filter"]
    minimum: int = case["minimum"]
    cap_out: Optional[int] = case["cap_out"]
    out_initial: int = case["out_initial"]
    use_inhibitor: bool = case["use_inhibitor"]
    inh_count: int = case["inh_count"]
    inh_filter: Optional[Filter] = case["inh_filter"]
    held_main: set[int] = case["held_main"]

    if filter_kind == "over_all_even_pos":
        def pick_even_positions(toks: list[Item]) -> list[Item]:
            return [t for idx, t in enumerate(toks) if idx % 2 == 0]

        arc_filter: Optional[Filter] = Filters.over_all(pick_even_positions, name="even_pos")
    else:
        arc_filter = main_filter

    received: list[list[Item]] = []
    outputs = []
    if cap_out is not None:
        outputs.append(Arcs.output("out", "Out", count=Arcs.as_many_as("xs")))

        def body(xs: list[Item]) -> list[int]:
            received.append(list(xs))
            return [1] * len(xs)
    else:
        def body(xs: list[Item]) -> None:
            received.append(list(xs))

    main_arc = (
        Arcs.take("xs", "Main", list_of="all", at_least=at_least, filter=arc_filter)
        if arc_kind == "reset"
        else Arcs.read("xs", "Main", list_of="all", at_least=at_least, filter=arc_filter)
    )
    inputs = [main_arc]
    places: list[Any] = [Place("Main", Item, list(main_bag), keys=ITEM_KEYS, minimum=minimum)]
    if cap_out is not None:
        places.append(Place("Out", int, [0] * out_initial, capacity=cap_out))
    if use_inhibitor:
        inh_place = "Main" if inh_same_place else "Inh"
        if not inh_same_place:
            places.append(Place("Inh", Item, list(inh_bag), keys=ITEM_KEYS))
        inputs.append(Arcs.inhibit("inh", inh_place, count=inh_count, filter=inh_filter))

    nodes: list[Any] = [
        *places,
        Transition("T", body, inputs=inputs, outputs=outputs, inline=True),
    ]
    if held_main:
        nodes.append(_make_hold_reader("Main", main_bag, held_main))

    net = NetOperations.build(nodes, params=dict(params))
    _hold_tokens_by_read(net, "Main", held_main)

    # --- Oracle ---
    inhibited = False
    if use_inhibitor:
        inh_matches = sum(1 for item in inh_bag if _oracle_filter_accepts(inh_filter, item, params))
        inhibited = inh_matches >= inh_count

    if inhibited:
        expected = Enabling(enabled=False, enabling_degree=0, waiting_for_free_token=False)
        oracle_chosen: Optional[list[int]] = None
    else:
        if filter_kind == "over_all_even_pos":
            matched = [i for i in range(len(main_bag)) if i % 2 == 0]
        else:
            matched = [i for i, item in enumerate(main_bag) if _oracle_filter_accepts(main_filter, item, params)]

        if arc_kind == "reset":
            max_take = max(0, len(main_bag) - minimum)
            if cap_out is not None:
                max_take = min(max_take, cap_out - out_initial)
            bounded = matched[:max_take]
            if len(bounded) < at_least:
                expected = Enabling(enabled=False, enabling_degree=0, waiting_for_free_token=False)
                oracle_chosen = None
            elif any(i in held_main for i in bounded):
                # Reset arc cannot launch while any token it would take is read-held (arcs.md 6)
                expected = Enabling(enabled=True, enabling_degree=0, waiting_for_free_token=True)
                oracle_chosen = None
            else:
                expected = Enabling(enabled=True, enabling_degree=1, waiting_for_free_token=False)
                oracle_chosen = bounded
        else:
            # Survey reads all matching tokens; read-held tokens CAN be read by another reader!
            if len(matched) < at_least:
                expected = Enabling(enabled=False, enabling_degree=0, waiting_for_free_token=False)
                oracle_chosen = None
            else:
                expected = Enabling(enabled=True, enabling_degree=1, waiting_for_free_token=False)
                oracle_chosen = matched

    t = net.transition_named("T")
    assert t is not None
    assert EnablingDegrees.of(net, t) == expected

    if oracle_chosen is not None:
        firing = asyncio.run(NetOperations.fire(net, "T", wait=True))
        assert firing is not None and firing.outcome is not None and firing.outcome.landed
        assert received == [[main_bag[i] for i in oracle_chosen]]


# --- 5. Batch times and batch_at_least / batch_at_most -----------------------------------------


@st.composite
def _batch_case(draw: st.DrawFn) -> dict[str, Any]:
    bag_a = draw(item_bags(min_size=0, max_size=7))
    use_b = draw(st.booleans())
    bag_b = draw(item_bags(min_size=0, max_size=6)) if use_b else []
    use_r = draw(st.booleans())
    bag_r = draw(item_bags(min_size=0, max_size=4)) if use_r else []
    params = draw(item_params())

    weight_a = draw(st.sampled_from((1, 2)))
    flt_a = draw(optional_standard_filter(allow_params=True))
    flt_b = draw(optional_standard_filter(allow_params=True)) if use_b else None
    flt_r = draw(optional_standard_filter(allow_params=True)) if use_r else None

    # Optional same_key on batch (firing.md 34: only when weight_a == 1)
    same_key_target: Optional[str] = None
    same_key_name: Optional[str] = None
    if weight_a == 1 and (use_b or use_r) and draw(st.booleans()):
        choices = [t for t, enabled in (("b", use_b), ("r", use_r)) if enabled]
        same_key_target = draw(st.sampled_from(choices))
        same_key_name = draw(st.sampled_from(("tag", "num", "flag", "opt_int")))

    batch_at_least = draw(st.integers(min_value=1, max_value=3))
    batch_at_most = draw(st.one_of(st.none(), st.integers(min_value=batch_at_least, max_value=4)))
    out_per_time = draw(st.sampled_from((1, 2)))

    min_a = draw(st.integers(min_value=0, max_value=2))
    min_b = draw(st.integers(min_value=0, max_value=2)) if use_b else 0

    # Ensure build-time capacity check passes (places.md 15, 20): capacity >= batch_at_least * out_per_time
    min_cap = batch_at_least * out_per_time
    out_capacity = draw(st.one_of(st.none(), st.integers(min_value=min_cap, max_value=min_cap + 6)))
    out_initial = draw(st.integers(min_value=0, max_value=out_capacity)) if out_capacity is not None else 0

    held_a = set(
        draw(st.lists(st.integers(min_value=0, max_value=max(0, len(bag_a) - 1)), max_size=min(2, len(bag_a))))
        if bag_a
        else []
    )
    auto_concurrency = draw(st.integers(min_value=1, max_value=3))
    return {
        "bag_a": bag_a,
        "use_b": use_b,
        "bag_b": bag_b,
        "use_r": use_r,
        "bag_r": bag_r,
        "params": params,
        "weight_a": weight_a,
        "flt_a": flt_a,
        "flt_b": flt_b,
        "flt_r": flt_r,
        "same_key_target": same_key_target,
        "same_key_name": same_key_name,
        "batch_at_least": batch_at_least,
        "batch_at_most": batch_at_most,
        "out_per_time": out_per_time,
        "min_a": min_a,
        "min_b": min_b,
        "out_capacity": out_capacity,
        "out_initial": out_initial,
        "held_a": held_a,
        "auto_concurrency": auto_concurrency,
    }


def _oracle_batch_one(
    case: dict[str, Any],
    aside_a: set[int],
    aside_b: set[int],
    held_a: set[int],
    out_used: int,
) -> Optional[tuple[int, list[int], list[int], Optional[int]]]:
    """Compute one batch firing: ``(times, taken_a, taken_b, read_r)`` or ``None``."""
    bag_a: list[Item] = case["bag_a"]
    bag_b: list[Item] = case["bag_b"]
    bag_r: list[Item] = case["bag_r"]
    use_b: bool = case["use_b"]
    use_r: bool = case["use_r"]
    params: dict[str, Any] = case["params"]
    weight_a: int = case["weight_a"]
    flt_a: Optional[Filter] = case["flt_a"]
    flt_b: Optional[Filter] = case["flt_b"]
    flt_r: Optional[Filter] = case["flt_r"]
    same_key_target: Optional[str] = case["same_key_target"]
    same_key_name: Optional[str] = case["same_key_name"]
    batch_at_least: int = case["batch_at_least"]
    batch_at_most: Optional[int] = case["batch_at_most"]
    out_per_time: int = case["out_per_time"]
    min_a: int = case["min_a"]
    min_b: int = case["min_b"]
    out_capacity: Optional[int] = case["out_capacity"]

    cur_aside_a = set(aside_a)
    cur_aside_b = set(aside_b)
    cur_out = out_used
    taken_a: list[int] = []
    taken_b: list[int] = []
    fixed_r: Optional[int] = None
    times = 0

    while batch_at_most is None or times < batch_at_most:
        # Check place limits for one more time
        if len(bag_a) - len(cur_aside_a) - weight_a < min_a:
            break
        if use_b and (len(bag_b) - len(cur_aside_b) - 1 < min_b):
            break
        if out_capacity is not None and cur_out + out_per_time > out_capacity:
            break

        elig_a = [
            i for i, item in enumerate(bag_a)
            if i not in cur_aside_a and i not in held_a and _oracle_filter_accepts(flt_a, item, params)
        ]
        elig_b = (
            [i for i, item in enumerate(bag_b) if i not in cur_aside_b and _oracle_filter_accepts(flt_b, item, params)]
            if use_b
            else [None]
        )
        if use_r:
            if fixed_r is not None:
                elig_r: list[Optional[int]] = [fixed_r]
            else:
                elig_r = [i for i, item in enumerate(bag_r) if _oracle_filter_accepts(flt_r, item, params)]
        else:
            elig_r = [None]

        found: Optional[tuple[tuple[int, ...], Optional[int], Optional[int]]] = None
        for ca in itertools.combinations(elig_a, weight_a):
            for ib in elig_b:
                for ir in elig_r:
                    if same_key_target is not None and same_key_name is not None:
                        va = _oracle_key_value(bag_a[ca[0]], same_key_name)
                        other = bag_b[ib] if (same_key_target == "b" and ib is not None) else bag_r[ir]  # type: ignore[index]
                        vb = _oracle_key_value(other, same_key_name)
                        if va is None or vb is None or type(va) is not type(vb) or va != vb:
                            continue
                    found = (ca, ib, ir)
                    break
                if found is not None:
                    break
            if found is not None:
                break

        if found is None:
            break
        ca, ib, ir = found
        times += 1
        taken_a.extend(ca)
        cur_aside_a.update(ca)
        if ib is not None:
            taken_b.append(ib)
            cur_aside_b.add(ib)
        if use_r and fixed_r is None:
            fixed_r = ir
        cur_out += out_per_time

    if times < batch_at_least:
        return None
    return times, taken_a, taken_b, fixed_r


@given(case=_batch_case())
def test_batch_times_and_bounds_match_oracle(case: dict[str, Any]) -> None:
    bag_a: list[Item] = case["bag_a"]
    use_b: bool = case["use_b"]
    bag_b: list[Item] = case["bag_b"]
    use_r: bool = case["use_r"]
    bag_r: list[Item] = case["bag_r"]
    params: dict[str, Any] = case["params"]
    weight_a: int = case["weight_a"]
    flt_a: Optional[Filter] = case["flt_a"]
    flt_b: Optional[Filter] = case["flt_b"]
    flt_r: Optional[Filter] = case["flt_r"]
    same_key_target: Optional[str] = case["same_key_target"]
    same_key_name: Optional[str] = case["same_key_name"]
    batch_at_least: int = case["batch_at_least"]
    batch_at_most: Optional[int] = case["batch_at_most"]
    out_per_time: int = case["out_per_time"]
    min_a: int = case["min_a"]
    min_b: int = case["min_b"]
    out_capacity: Optional[int] = case["out_capacity"]
    out_initial: int = case["out_initial"]
    held_a: set[int] = case["held_a"]
    auto_concurrency: int = case["auto_concurrency"]

    guard: Optional[Guard] = None
    if same_key_target is not None and same_key_name is not None:
        guard = Guards.same_key(("a", same_key_name), (same_key_target, same_key_name))

    received: list[dict[str, Any]] = []

    def body(**kwargs: Any) -> list[int]:
        times = len(kwargs["a"]) // weight_a
        received.append(
            {
                "a": list(kwargs["a"]),
                "b": list(kwargs["b"]) if use_b else [],
                "r": kwargs["r"] if use_r else None,
                "times": times,
            }
        )
        return [1] * (times * out_per_time)

    arg_types: dict[str, Any] = {"a": list[Item]}
    if use_b:
        arg_types["b"] = list[Item]
    if use_r:
        arg_types["r"] = Item
    _typed_body(body, arg_types, list[int])

    inputs = [Arcs.take("a", "A", list_of=weight_a, filter=flt_a)]
    places: list[Any] = [
        Place("A", Item, list(bag_a), keys=ITEM_KEYS, minimum=min_a),
        Place("Out", int, [0] * out_initial, capacity=out_capacity),
    ]
    if use_b:
        places.append(Place("B", Item, list(bag_b), keys=ITEM_KEYS, minimum=min_b))
        inputs.append(Arcs.take("b", "B", list_of=1, filter=flt_b))
    if use_r:
        places.append(Place("R", Item, list(bag_r), keys=ITEM_KEYS))
        inputs.append(Arcs.read("r", "R", filter=flt_r))

    nodes: list[Any] = [
        *places,
        Transition(
            "Batch",
            body,
            guard=guard,
            inputs=inputs,
            outputs=[Arcs.output("out", "Out", count=out_per_time)],
            batch=True,
            batch_at_least=batch_at_least,
            batch_at_most=batch_at_most,
            auto_concurrency=auto_concurrency,
            inline=True,
        ),
    ]
    if held_a:
        nodes.append(_make_hold_reader("A", bag_a, held_a))

    net = NetOperations.build(nodes, params=dict(params), record_events=True)
    _hold_tokens_by_read(net, "A", held_a)

    # Oracle enabling degree (repeated batch firings up to auto_concurrency)
    aside_a: set[int] = set()
    aside_b: set[int] = set()
    out_used = out_initial
    oracle_batches: list[tuple[int, list[int], list[int], Optional[int]]] = []
    for _ in range(auto_concurrency):
        res = _oracle_batch_one(case, aside_a, aside_b, held_a, out_used)
        if res is None:
            break
        times, ta, tb, rr = res
        oracle_batches.append(res)
        aside_a.update(ta)
        aside_b.update(tb)
        out_used += times * out_per_time

    if oracle_batches:
        expected = Enabling(enabled=True, enabling_degree=len(oracle_batches), waiting_for_free_token=False)
    else:
        ignoring_held = _oracle_batch_one(case, set(), set(), set(), out_initial)
        if ignoring_held is not None:
            expected = Enabling(enabled=True, enabling_degree=0, waiting_for_free_token=True)
        else:
            expected = Enabling(enabled=False, enabling_degree=0, waiting_for_free_token=False)

    t = net.transition_named("Batch")
    assert t is not None
    assert EnablingDegrees.of(net, t) == expected

    if oracle_batches:
        firing = asyncio.run(NetOperations.fire(net, "Batch", wait=True))
        assert firing is not None and firing.outcome is not None and firing.outcome.landed
        o_times, o_ta, o_tb, o_rr = oracle_batches[0]
        assert received == [
            {
                "a": [bag_a[i] for i in o_ta],
                "b": [bag_b[i] for i in o_tb],
                "r": bag_r[o_rr] if o_rr is not None else None,
                "times": o_times,
            }
        ]
        launched = [e for e in net.drain_events() if isinstance(e, Launched) and e.transition == "Batch"]
        assert len(launched) == 1 and launched[0].times == o_times


# --- 6. A batch transition whose arcs share a place ---------------------------------------------


@st.composite
def _batch_shared_case(draw: st.DrawFn) -> dict[str, Any]:
    """A batch transition with an arc that takes a list of 1 or 2 from ``P`` and, at
    times, a read arc of one token and a survey arc on ``P`` too, declared in any
    order; tokens read by a firing of another transition; a minimum."""
    bag = draw(item_bags(min_size=0, max_size=8))

    def maybe_filter() -> Optional[Filter]:
        return draw(st.one_of(
            st.none(), st.builds(Filters.equal, st.just("tag"), st.sampled_from(TAGS)),
            optional_standard_filter(allow_params=True),
        ))

    weight = draw(st.sampled_from((1, 2)))
    arcs_spec: list[_ArcSpec] = [("a", "take", weight, weight, 0, maybe_filter())]
    if draw(st.booleans()):
        arcs_spec.append(("r", "read", 1, None, 0, maybe_filter()))
    if draw(st.booleans()):
        arcs_spec.append(("s", "read", "all", "all", draw(st.integers(min_value=0, max_value=2)), maybe_filter()))
    at_least = draw(st.integers(min_value=1, max_value=2))
    return {
        "bag": bag,
        "params": draw(item_params()),
        "arcs_spec": draw(st.permutations(arcs_spec)),
        "batch_at_least": at_least,
        "batch_at_most": draw(st.one_of(st.none(), st.integers(min_value=at_least, max_value=4))),
        "minimum": draw(st.sampled_from((0, 0, 1, 2))),
        "held_indices": set(
            draw(st.lists(st.integers(min_value=0, max_value=max(0, len(bag) - 1)), max_size=min(2, len(bag))))
            if bag
            else []
        ),
    }


def _oracle_batch_shared(
    case: dict[str, Any], in_use: Optional[set[int]],
) -> Optional[tuple[int, list[int], Optional[int], Optional[list[int]]]]:
    """One batch firing, as ``firing.md`` 30-32 state it: each time every choice tried
    for the arcs of a number in declaration order, with what earlier times took set
    aside, the read arc held to the token the first time read, which no time takes,
    and the survey given what is left, meeting its least; the minimum kept each time.
    ``(times, taken, read, surveyed)``, the survey's what the last time left, or
    ``None`` below the least."""
    bag: list[Item] = case["bag"]
    params: dict[str, Any] = case["params"]
    numbers = [spec for spec in case["arcs_spec"] if spec[2] != "all"]
    survey = next((spec for spec in case["arcs_spec"] if spec[2] == "all"), None)
    weight = next(spec[2] for spec in numbers if spec[0] == "a")
    most = case["batch_at_most"]
    aside: set[int] = set()
    taken: list[int] = []
    read: Optional[int] = None
    surveyed: Optional[list[int]] = None
    times = 0

    def accepted(flt: Optional[Filter]) -> list[int]:
        return [i for i, item in enumerate(bag) if i not in aside and _oracle_filter_accepts(flt, item, params)]

    def one_time() -> Optional[tuple[tuple[int, ...], Optional[int], Optional[list[int]]]]:
        def backtrack(pos: int, used: set[int], chosen: dict[str, tuple[int, ...]]) -> Optional[Any]:
            if pos == len(numbers):
                rest = None
                if survey is not None:
                    rest = [i for i in accepted(survey[5]) if i not in used]
                    if len(rest) < survey[4]:
                        return None
                return chosen["a"], chosen["r"][0] if "r" in chosen else None, rest
            name, does, size, _l, _least, flt = numbers[pos]
            if name == "r" and read is not None:
                options: list[tuple[int, ...]] = [] if read in used else [(read,)]
            else:
                avail = [
                    i for i in accepted(flt)
                    if i not in used and not (does == "take" and in_use is not None and i in in_use)
                ]
                options = list(itertools.combinations(avail, size))
            for combo in options:
                found = backtrack(pos + 1, used | set(combo), {**chosen, name: combo})
                if found is not None:
                    return found
            return None

        return backtrack(0, set(), {})

    while most is None or times < most:
        if case["minimum"] and len(bag) - len(aside) - weight < case["minimum"]:
            break
        found = one_time()
        if found is None:
            break
        combo, this_read, rest = found
        times += 1
        taken.extend(combo)
        aside.update(combo)
        read = this_read if read is None else read
        surveyed = rest
    if times < case["batch_at_least"]:
        return None
    return times, taken, read, surveyed


@given(case=_batch_shared_case())
def test_a_batch_whose_arcs_share_a_place_matches_oracle(case: dict[str, Any]) -> None:
    bag: list[Item] = case["bag"]
    arcs_spec: list[_ArcSpec] = case["arcs_spec"]
    held_indices: set[int] = case["held_indices"]
    names = [name for name, *_rest in arcs_spec]
    received: list[dict[str, Any]] = []

    def body(**kwargs: Any) -> None:
        received.append(dict(kwargs))

    _typed_body(body, {name: Item if name == "r" else list[Item] for name in names}, None)
    made = {"take": Arcs.take, "read": Arcs.read}
    inputs = [
        made[does](name, "P", list_of=list_of, filter=flt, **({"at_least": least} if least else {}))
        for name, does, _w, list_of, least, flt in arcs_spec
    ]
    nodes: list[Any] = [
        Place("P", Item, list(bag), keys=ITEM_KEYS, minimum=case["minimum"]),
        Transition("Batch", body, inputs=inputs, batch=True, batch_at_least=case["batch_at_least"],
                   batch_at_most=case["batch_at_most"], inline=True),
    ]
    if held_indices:
        nodes.append(_make_hold_reader("P", bag, held_indices))
    net = NetOperations.build(nodes, params=dict(case["params"]), record_events=True)
    _hold_tokens_by_read(net, "P", held_indices)

    launch = _oracle_batch_shared(case, held_indices)
    if launch is not None:
        expected = Enabling(enabled=True, enabling_degree=1, waiting_for_free_token=False)
    elif _oracle_batch_shared(case, None) is not None:
        expected = Enabling(enabled=True, enabling_degree=0, waiting_for_free_token=True)
    else:
        expected = Enabling(enabled=False, enabling_degree=0, waiting_for_free_token=False)
    t = net.transition_named("Batch")
    assert t is not None
    assert EnablingDegrees.of(net, t) == expected

    if launch is not None:
        firing = asyncio.run(NetOperations.fire(net, "Batch", wait=True))
        assert firing is not None and firing.outcome is not None and firing.outcome.landed
        times, taken, read, surveyed = launch
        handed: dict[str, Any] = {"a": [bag[i] for i in taken]}
        if "r" in names:
            assert read is not None
            handed["r"] = bag[read]
        if "s" in names:
            assert surveyed is not None
            handed["s"] = [bag[i] for i in surveyed]
        assert received == [handed]
        launched = [e for e in net.drain_events() if isinstance(e, Launched) and e.transition == "Batch"]
        assert len(launched) == 1 and launched[0].times == times
