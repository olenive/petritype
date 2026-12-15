"""Shared Hypothesis strategies for petritype property-based and stateful tests.

Strategies draw from small, bounded domains so generated nets and token bags
produce frequent duplicates, collisions, boundary hits, and readable shrinks
without relying on ``assume()`` filtering.
"""

from __future__ import annotations

import datetime
from typing import Any, Optional

from hypothesis import strategies as st
from pydantic import BaseModel

from petritype import Filter, Filters, Key, Parameter

UTC = datetime.timezone.utc

# Small domains encourage duplicates, key collisions, and boundary conditions.
TAGS = ("a", "b", "c")
SMALL_INTS = st.integers(min_value=-2, max_value=4)
FINITE_FLOATS = st.one_of(
    st.sampled_from([-2.5, -1.0, -0.5, -0.0, 0.0, 0.5, 1.0, 1.5, 2.5, 3.0]),
    st.floats(min_value=-10.0, max_value=10.0, allow_nan=False, allow_infinity=False, width=32),
)


class Item(BaseModel, frozen=True):
    """Token covering every key kind (str, int, bool, finite float) plus optional keys."""

    tag: str
    num: int
    flag: bool
    score: float
    opt_int: Optional[int] = None
    opt_str: Optional[str] = None
    opt_float: Optional[float] = None


ITEM_KEYS: dict[str, Key] = {
    "tag": Key(lambda item: item.tag, str),
    "num": Key(lambda item: item.num, int),
    "flag": Key(lambda item: item.flag, bool),
    "score": Key(lambda item: item.score, float),
    "opt_int": Key(lambda item: item.opt_int, int, optional=True),
    "opt_str": Key(lambda item: item.opt_str, str, optional=True),
    "opt_float": Key(lambda item: item.opt_float, float, optional=True),
}

ITEM_KEY_KINDS: dict[str, tuple[type, bool]] = {
    "tag": (str, False),
    "num": (int, False),
    "flag": (bool, False),
    "score": (float, False),
    "opt_int": (int, True),
    "opt_str": (str, True),
    "opt_float": (float, True),
}

DEFAULT_ITEM_PARAMS: dict[str, Any] = {
    "p_tag": "a",
    "p_num": 1,
    "p_flag": True,
    "p_score": 1.0,
    "p_score_int": 1,
}


def items() -> st.SearchStrategy[Item]:
    """Generate ``Item`` tokens with frequent duplicates and absent optional keys."""
    return st.builds(
        Item,
        tag=st.sampled_from(TAGS),
        num=SMALL_INTS,
        flag=st.booleans(),
        score=FINITE_FLOATS,
        opt_int=st.one_of(st.none(), st.integers(min_value=0, max_value=3)),
        opt_str=st.one_of(st.none(), st.sampled_from(TAGS)),
        opt_float=st.one_of(st.none(), st.sampled_from([-1.0, 0.0, 0.5, 1.5, 2.0])),
    )


def item_bags(min_size: int = 0, max_size: int = 8) -> st.SearchStrategy[list[Item]]:
    """Generate a list of ``Item`` tokens, possibly with exact duplicates."""
    return st.lists(items(), min_size=min_size, max_size=max_size)


def item_params() -> st.SearchStrategy[dict[str, Any]]:
    """Generate parameter dictionaries matching ``DEFAULT_ITEM_PARAMS`` kinds."""
    return st.fixed_dictionaries(
        {
            "p_tag": st.sampled_from(TAGS),
            "p_num": SMALL_INTS,
            "p_flag": st.booleans(),
            "p_score": FINITE_FLOATS,
            "p_score_int": SMALL_INTS,
        }
    )


@st.composite
def standard_leaf_filter(draw: st.DrawFn, *, allow_params: bool = True) -> Filter:
    """Generate any valid standard leaf filter for an ``Item`` place.

    Respects all rules in ``arcs.md`` 12-14:
    - equality (``equal``, ``not_equal``, ``one_of``) only on str, int, bool keys,
    - order (``less_than``, ``at_most``, ``greater_than``, ``at_least``) only on str, int, float keys,
    - ``int`` values may also be compared against ``float`` keys,
    - ``absent`` / ``present`` on any declared key (required or optional).
    """
    key_name = draw(st.sampled_from(tuple(ITEM_KEY_KINDS)))
    kind, _optional = ITEM_KEY_KINDS[key_name]

    ops: list[str] = ["absent", "present"]
    if kind is not float:
        ops.extend(["equal", "not_equal", "one_of"])
    if kind is not bool:
        ops.extend(["less_than", "at_most", "greater_than", "at_least"])

    op = draw(st.sampled_from(ops))
    if op == "absent":
        return Filters.absent(key_name)
    if op == "present":
        return Filters.present(key_name)

    if op == "one_of":
        values = draw(st.lists(_value_for_kind(kind), min_size=1, max_size=3))
        return Filters.one_of(key_name, values)

    use_param = allow_params and draw(st.booleans())
    if use_param:
        if kind is str:
            target: Any = Parameter("p_tag")
        elif kind is int:
            target = Parameter("p_num")
        elif kind is bool:
            target = Parameter("p_flag")
        else:
            target = Parameter(draw(st.sampled_from(("p_score", "p_score_int"))))
    else:
        target = draw(_value_for_kind(kind))

    return getattr(Filters, op)(key_name, target)


def _value_for_kind(kind: type) -> st.SearchStrategy[Any]:
    if kind is str:
        return st.sampled_from(TAGS)
    if kind is int:
        return SMALL_INTS
    if kind is bool:
        return st.booleans()
    return st.one_of(FINITE_FLOATS, SMALL_INTS)


@st.composite
def standard_filter(draw: st.DrawFn, *, allow_params: bool = True, max_conjuncts: int = 3) -> Filter:
    """Generate a standard leaf filter or an ``all_of`` conjunction of them."""
    count = draw(st.integers(min_value=1, max_value=max_conjuncts))
    if count == 1:
        return draw(standard_leaf_filter(allow_params=allow_params))
    parts = [draw(standard_leaf_filter(allow_params=allow_params)) for _ in range(count)]
    return Filters.all_of(*parts)


def optional_standard_filter(*, allow_params: bool = True) -> st.SearchStrategy[Optional[Filter]]:
    """Generate either ``None`` (unfiltered) or a valid standard filter for ``Item``."""
    return st.one_of(st.none(), standard_filter(allow_params=allow_params, max_conjuncts=2))


def utc_ms_datetimes(
    min_year: int = 2020,
    max_year: int = 2030,
) -> st.SearchStrategy[datetime.datetime]:
    """Aware UTC datetimes with whole-millisecond precision."""
    min_dt = datetime.datetime(min_year, 1, 1)
    max_dt = datetime.datetime(max_year, 12, 31, 23, 59, 59)
    return st.datetimes(min_value=min_dt, max_value=max_dt).map(
        lambda dt: dt.replace(microsecond=(dt.microsecond // 1000) * 1000, tzinfo=UTC)
    )
