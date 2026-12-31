"""Token keys, the asking of filters, and queries.

A place may declare *keys*: named values worked out from each token, by field,
``keys=("name", "diet")``, or by function, ``keys={"species": species_of}``, each
of one of four kinds, a string, a whole number, true or false, or a number with
a fraction, which the field's or the function's annotation says or a ``Key``
declares outright (``Key(lambda s: s.name, kind=str)``). ``1`` and ``True`` are
different values. A key may be absent where its declaration says so: an
``Optional`` field or return annotation, or ``Key(..., optional=True)``; the
token then has no value for it, which ``None`` from its function says. A key
function is handed the token itself, never a copy: changing it there is bad
practice and at the designer's own risk, which a frozen token type rules out.

A token's keys are worked out once, as it lands in its place, a key that cannot
be read refusing it (``Keys.ensure_landing``), and kept with it while it
rests there or a firing holds it: every read of them, by an arc, a query, the
wire or a drawing, asks no key function (``Keys.kept_at``). They are worked out
again when the token is replaced, and as a net it carries changes, at any depth,
once, as the change is whole (``Keys._worked_out_again``), or by the first read
before that: a program's call, each part of a run (``_KeptKeys.settled``), or a
request or wake of the protocol runner (``_KeptKeys.collected``). A token passed back
to its place, its nets unchanged, keeps them. A token changed in place keeps the keys it
landed with; it is changed with ``NestedNets.replace``.

A filter (``petritype.core.filters``) is what an input arc, a query and a
connection's view share. ``Filtering`` asks one of a token. ``Query.matches``
returns the tokens a filter keeps, within some places by name or by name prefix,
in place order then token order, each with its place, id, keys and value;
``Query.distinct`` the distinct values of a key in order of first appearance.

A query on a net with subnet places covers their ports too, each at its subnet
place's position, named by its ``Port`` pair; ``places`` names a port by that pair,
and ``prefix`` is tested against the port's own name. A port's keys are the ones
its subnet's definition declares, and a port's token ids are its subnet's.
"""

from __future__ import annotations

import functools
import typing
from dataclasses import dataclass, field
from typing import Any, Callable, Iterator, Mapping, Optional, Sequence

from petritype.core.characters import Characters, JsonWords
from petritype.core.events import PlaceKey, Port
from petritype.core.finite_numbers import FiniteNumbers
from petritype.core.filters import (
    COMPARISONS, COMPLETED, EQUALITIES, NET_KEYS, NOTHING_IN_FLIGHT_INSIDE, ORDERS, QUIESCENT, STANDARD, Filter, KeyValue,
)
from petritype.core.net_keys import NetKeys, Taken
from petritype.core.net_components import (
    _ASKED, _NETS_BY_ID, Containment, EncapsulatedNets, Key, KeyFailedError, Net, PetritypeError, Place,
    MapPlaceNames, Questions, _QuantitativePlaces, _place_words,
    _Asked, _Change, _Keyless, _KeptKeys, _KeyFailure, _KIND_WORDS, _named, _Refusals,
)

__all__ = ["Filtering", "Key", "KeyValue", "Keys", "Match", "Query"]

# What a key function gives for a key the token has no value for.
_MISSING: Any = object()


def _checks(place: Place) -> bool:
    """Whether the net ``place`` belongs to checks what it keeps (``NetOperations.check_kept_answers``)."""
    owner = None if place._net is None else _NETS_BY_ID.get(place._net)
    return owner is not None and owner._check


def _typed(keys: Mapping[str, KeyValue]) -> dict[str, tuple[type, KeyValue]]:
    """``keys`` with each value's type beside it, so that ``1`` and ``True`` differ."""
    return {name: (type(value), value) for name, value in keys.items()}


class Keys:
    """Functions that read the keys a place works out from its tokens."""

    @staticmethod
    def checked(place: Place, name: str, key: Key, value: Any) -> Optional[KeyValue]:
        """``value`` as key ``name`` of ``place``, of the key's kind, or ``None``
        when the key may be absent and the token has no value for it:
        ``TypeError`` for a value of another kind (``None`` for a key that always
        has a value), ``ValueError`` for a number with a fraction that is not
        finite and for text that holds half a character. A whole number is taken as
        its ``float`` for a key with a fraction; ``True`` is not."""
        value, unlawful = Keys._lawful(key, value)
        if unlawful is not None:
            kind, said = unlawful
            raise kind(f"key {name!r} of a token in {place.name!r} {said}")
        return value

    @staticmethod
    def _lawful(key: Key, value: Any) -> tuple[Any, Optional[tuple[type[Exception], str]]]:
        """``value`` as ``checked`` takes it, and what is unlawful about it, ``None``
        where nothing is: the kind of error ``checked`` raises and its words after the
        key and the token are named, ``"is str; the key is declared ..."``."""
        if value is None and key.optional:
            return None, None
        if key.kind is float and type(value) in (int, float):
            if not FiniteNumbers.fits(value):
                return value, (ValueError, f"is {value}; a key with a fraction is a finite number")
            value = float(value)
        if type(value) is not key.kind:
            return value, (
                TypeError, f"is {type(value).__name__}; the key is declared {_KIND_WORDS[key.kind]} ({key.kind.__name__})",
            )
        half = Characters.shown_half(value)
        if half is not None:  # no state that lists its token could be written
            return value, (ValueError, f"is {half}")
        return value, None

    @staticmethod
    def of(
        place: Place, token: Any, kept: Optional[Mapping[str, KeyValue]] = None, piece: Optional[int] = None,
        net: Optional[Net] = None,
    ) -> dict[str, KeyValue]:
        """The token's keys: ``kept``, those its place keeps for it (``kept_at``),
        when given, asking no key function; otherwise as the place works them out
        now, each checked against its kind (``checked``), a key the token has no
        value for left out, the functions asked as one question (``Questions``):
        one that asks to change a net is refused with ``ReadOnlyError``. After them each of the library's
        keys that the state of ``net``, or without it of the place's own net, shows there
        (``NetKeys.shown``), one that is absent left out, read in the piece of work numbered ``piece``, or without one in a
        piece of work of its own."""
        keys = dict(Keys._as_kept(place, token, kept)) if kept is not None else Keys._now(place, token)
        shown = NetKeys.shown(net or _NETS_BY_ID.get(place._net or 0), place) if place.nested else ()
        if shown:
            keys.update(NetKeys.values(shown, place, token, NetKeys.new_piece() if piece is None else piece))
        return keys

    @staticmethod
    def _as_kept(place: Place, token: Any, kept: Mapping[str, KeyValue]) -> Mapping[str, KeyValue]:
        """``kept``, the keys kept for ``token`` in ``place``. Where the place's net
        checks what it keeps (``NetOperations.check_kept_answers``), they are worked
        out afresh too, and ``KeptAnswerError`` is raised where that does not give them,
        but for a token that rests without keys (``_Keyless``)."""
        if not _checks(place) or isinstance(kept, _Keyless):
            return kept
        net = _NETS_BY_ID[typing.cast(int, place._net)]
        said = f"kept keys {dict(kept)!r} for a token in place {place.name!r}"
        why = (
            "A key function depends only on its token: what it reads elsewhere, or a change made to the token in "
            "place, is not seen"
        )
        try:
            fresh = Keys._now(place, token)
        except Exception as error:
            raised = f"{type(error).__name__}: {error}"
            raise _Refusals.kept_answer(
                net, lambda named: f"{named} {said}, and working them out afresh raises {raised}. {why}",
            ) from error
        if _typed(fresh) != _typed(kept):
            raise _Refusals.kept_answer(net, lambda named: f"{named} {said}, which worked out afresh are {fresh!r}. {why}")
        return kept

    @staticmethod
    def _now(place: Place, token: Any) -> dict[str, KeyValue]:
        """The token's keys as the place works them out now (``of``)."""
        keys: dict[str, KeyValue] = {}
        if not place.keys:
            return keys
        # ``Questions.ask`` written out, once for all the place's keys: this runs
        # for every token a keyed arc or a query looks at.
        asked = _Asked("keys", place.name, _ASKED.get())
        marker = _ASKED.set(asked)
        try:
            for name, key in place.keys.items():
                value = Keys.checked(place, name, key, key.function(token))
                if value is not None:
                    keys[name] = value
        finally:
            _ASKED.reset(marker)
        if asked.refusal is not None:
            raise asked.refusal
        return keys

    @staticmethod
    def one(place: Place, token: Any, key: str, kept: Optional[Mapping[str, KeyValue]] = None) -> Optional[KeyValue]:
        """One key of ``token``: from ``kept``, those its place keeps for it
        (``kept_at``), when given, as for ``of``; otherwise as ``place`` works it out
        now, without running the other keys' functions, checked against its kind
        (``checked``), asked as a question. ``None`` when the token has no value for
        it. ``KeyError`` if the place does not declare ``key``."""
        declared = (place.keys or {})[key]
        if kept is not None:
            return Keys._as_kept(place, token, kept).get(key)
        return Keys.checked(place, key, declared, Questions.ask("keys", place.name, declared.function, token))

    @staticmethod
    def kept_at(place: Place, index: int, token: Any) -> Optional[dict[str, KeyValue]]:
        """The keys ``place`` keeps for ``token``, resting at ``index`` of it, as
        worked out when it landed or last worked out again, asking no key function;
        empty for a token that rests without keys (``_Keyless``). Where a net the token
        carries has changed since (its count of changes, ``Net._changes``, has moved),
        they are worked out again now: for the change being made on this thread, as
        that change works them out (``_worked_out_again``), and otherwise, a read on
        another thread in the middle of a change, as a read does (``again``), and
        kept with the counts as they stand. ``None`` where there
        are none to use, and the keys are then worked out as they are read (``of``):
        for a place that declares no key or belongs to no net, and where a read's
        working them out again fails. Each entry is kept beside its token
        (``Place._keys``), so that a reader on another thread never pairs a token with
        another's keys, and stores what it works out only in place of the very entry
        it read, never changing the list's length."""
        if not place.keys or place._net is None:
            return None
        entries = place._keys
        try:
            entry = entries[index]
        except IndexError:
            return None
        resting, keys, carried = entry
        if resting is not token:
            return None
        if keys is not None and (not carried or all(inner._changes == count for inner, count in carried)):
            return keys
        change = _KeptKeys.pending(token)
        if change is not None:
            return Keys._as_changed(place, index, token, change)
        carried = _KeptKeys.carried(place, token)
        keys = Keys.again(place, token)
        if keys is None:
            return None
        try:
            if entries[index] is entry:
                entries[index] = (token, keys, carried)
        except IndexError:
            pass
        return keys

    @staticmethod
    def kept_for(place: Place, token: Any) -> Optional[dict[str, KeyValue]]:
        """``kept_at`` for ``token`` wherever it rests in ``place``, looked for by
        identity from the newest token back."""
        if place._net is None or not place.keys:
            return None
        entries = place._keys
        for index in range(len(entries) - 1, -1, -1):
            try:
                resting = entries[index][0]
            except IndexError:
                continue
            if resting is token:
                return Keys.kept_at(place, index, token)
        return None

    @staticmethod
    def _worked_out_again(place: Place, inner: Net, change: _Change) -> None:
        """The keys of the token resting in ``place`` that carries ``inner`` worked
        out again, ``inner`` having changed in ``change``, which is whole now, unless a
        read worked them out since (``kept_at``), or the token has left the place, or
        the place's net is used up (``_KeptKeys.gone``)."""
        entries, tokens = place._keys, place._tokens
        for index, (resting, keys, carried) in enumerate(list(entries)):
            if index < len(tokens) and tokens[index] is resting and any(
                each is inner for each in Containment.carried(resting)
            ):
                if (keys is None or not carried or any(net._changes != count for net, count in carried)) \
                        and not _KeptKeys.gone(place):
                    Keys._as_changed(place, index, resting, change)
                return

    @staticmethod
    def _as_changed(place: Place, index: int, token: Any, change: _Change) -> dict[str, KeyValue]:
        """The keys of ``token``, resting at ``index`` of ``place``, worked out again
        for ``change`` (``_asked_again``) and kept beside it with its nets' counts of
        changes as they stand, a failure left to ``change``, for its call to raise once
        the change is whole."""
        carried = _KeptKeys.carried(place, token)
        ids = place._token_ids
        keys, failure = Keys._asked_again(place, token, ids[index] if index < len(ids) else None)
        if failure is not None:
            change.failures.append(failure)
        entries = place._keys
        try:
            if entries[index][0] is token:
                entries[index] = (token, keys, carried)
        except IndexError:
            pass
        return keys

    @staticmethod
    def _asked_again(
        place: Place, token: Any, token_id: Optional[int],
    ) -> tuple[dict[str, KeyValue], Optional[_KeyFailure]]:
        """The keys of ``token``, the token ``token_id`` of ``place``, worked out again, a
        net it carries having changed, each asked as a landing asks it (``_landing``);
        where one fails, none (``_Keyless``), and the failure."""
        keys: dict[str, KeyValue] = {}
        name = ""
        try:
            for name, key in (place.keys or {}).items():
                value = Keys._landing(place, name, key, token, token_id)
                if value is not None:
                    keys[name] = value
        except Exception as error:
            return _Keyless(), _KeyFailure(error, name, place, token_id, tuple(Containment.carried(token)))
        return keys, None

    @staticmethod
    def again(place: Place, token: Any) -> Optional[dict[str, KeyValue]]:
        """The keys of ``token`` in ``place`` worked out again, at a read after a
        net it carries changed, not by the change being made on its thread: a read on
        another thread in the middle of a change, which that change answers for; ``None``
        where that fails, a key function raising or giving an unlawful value
        (``checked``), nothing kept, and the read works the keys out as it is made
        (``of``, ``one``)."""
        try:
            return Keys._now(place, token)
        except Exception:
            return None

    @staticmethod
    def ensure_landing(place: Place, tokens: Any) -> list[dict[str, KeyValue]]:
        """The keys of each of ``tokens`` as they land in ``place``, to be kept
        with them (``Place._keys``), each a key the token has no value for left out;
        ``[]`` for a place that declares no key. Raise for the first key of the
        first token that cannot be read, before any of ``tokens`` lands: what fails
        a firing that lands it, and refuses an inject or a place built with it, so
        that no token lies in a place with a key nobody can read; each key asked as
        ``_landing`` asks it."""
        landing: list[dict[str, KeyValue]] = []
        if not place.keys:
            return landing
        for token in tokens:
            keys: dict[str, KeyValue] = {}
            for name, key in place.keys.items():
                value = Keys._landing(place, name, key, token, None)
                if value is not None:
                    keys[name] = value
            landing.append(keys)
        return landing

    @staticmethod
    def landing(place: Place, tokens: Any) -> tuple[list[dict[str, KeyValue]], list[PetritypeError]]:
        """``ensure_landing`` that goes on past a key that cannot be read: the keys of
        each of ``tokens``, and each failure as ``_landing`` raises it, every key of every
        token asked once."""
        landing: list[dict[str, KeyValue]] = []
        failures: list[PetritypeError] = []
        for token in tokens:
            keys: dict[str, KeyValue] = {}
            for name, key in (place.keys or {}).items():
                try:
                    value = Keys._landing(place, name, key, token, None)
                except PetritypeError as failure:
                    failures.append(failure)
                    continue
                if value is not None:
                    keys[name] = value
            landing.append(keys)
        return landing, failures

    @staticmethod
    def _landing(place: Place, name: str, key: Key, token: Any, token_id: Optional[int]) -> Optional[KeyValue]:
        """Key ``name`` of ``token`` in ``place``, asked as a question (``Questions``)
        and checked against its kind (``checked``), whose failure is raised as a
        landing raises it: a refusal the function met as it is, and else
        ``KeyFailedError``, naming the key, the place and the token, ``token_id``,
        ``None`` for one landing, its cause the function's error, or for an unlawful
        answer the error ``checked`` raises."""
        try:
            answer = Questions.ask("keys", place.name, key.function, token)
        except Exception as error:
            if _Refusals.keeping(error):
                raise
            raise KeyFailedError(name, place.name, token_id, error) from error
        value, unlawful = Keys._lawful(key, answer)
        if unlawful is None:
            return value
        kind, said = unlawful
        check = kind(f"key {name!r} of a token in {place.name!r} {said}")
        raise KeyFailedError(name, place.name, token_id, check, _answer=said) from check


def _of_kind(value: Any, kind: type) -> bool:
    """Whether ``value`` is a value of a key of ``kind``: a whole number stands for
    a number with a fraction where a ``float`` holds it, and true and false are never numbers."""
    return type(value) is kind or (kind is float and type(value) is int and FiniteNumbers.fits(value))


def _kind_said(value: Any, kind: type) -> str:
    """What ``value``, none of a key of ``kind`` (``_of_kind``), is, in words."""
    if kind is float and type(value) is int:
        return "a whole number too large for a number with a fraction"
    return _KIND_WORDS.get(type(value), type(value).__name__)


def _unfit_parameter(part: Filter, key: str, kind: type, value: Any, place: str) -> Optional[str]:
    """Why the standard filter ``part`` cannot compare ``key``, of ``kind``, of ``place``
    with ``value``, what its parameter holds or would, or ``None``: it is none of the
    key's kind."""
    if _of_kind(value, kind):
        return None
    return (
        f"filter {part.function!r} compares key {key!r} of {place}, {_KIND_WORDS[kind]}, with parameter "
        f"{part.parameter!r}, which is {JsonWords.of(value)}, {_kind_said(value, kind)}"
    )


def _one_kind(value: Any, target: Any) -> Optional[tuple[Any, Any]]:
    """``value`` and ``target`` as two values of one kind, a whole number target
    standing for a number with a fraction; ``None`` for two kinds, which are
    not equal and have no order."""
    if type(value) is type(target):
        return value, target
    if type(value) is float and type(target) is int:
        return value, float(target)
    return None


def _key(filter: Filter) -> str:
    """The key a standard filter names, which it always has (``unfit_members``)."""
    if filter.key is None:
        raise ValueError(f"filter {filter.function!r} names no key")
    return filter.key


def _call(filter: Filter) -> Callable[..., Any]:
    """A designer's filter's function, which it always has (``unfit_members``)."""
    if filter.call is None:
        raise ValueError(f"filter {filter.function!r} is a standard filter, with no function of a designer's")
    return filter.call


def _compares(function: str, value: Any, target: Any) -> bool:
    """Whether a comparison ``function`` accepts a key's ``value`` against
    ``target``. A missing value or target, or one of another kind, is equal to
    nothing and has no order: only ``not_equal`` accepts it."""
    if value is _MISSING or target is _MISSING:
        return function == "not_equal"
    pair = _one_kind(value, target)
    if pair is None:
        return function == "not_equal"
    a, b = pair
    if function == "equal":
        return a == b
    if function == "not_equal":
        return a != b
    if function == "less_than":
        return a < b
    if function == "at_most":
        return a <= b
    if function == "greater_than":
        return a > b
    return a >= b  # at_least


class WithNetKeys(Mapping[str, KeyValue]):
    """The keys of a token at a place that holds nets: ``declared``, those the place declares, and
    the library's own (``NET_KEYS``). ``passes``, handed the name of one of these and which of its values
    are taken, ``None`` standing for its absence, says whether it has such a value, and works it out:
    it is asked only where a filter comes to a part that takes some of them and refuses the
    others (``accepted_by``)."""

    __slots__ = ("_declared", "_passes")

    def __init__(self, declared: Mapping[str, KeyValue], passes: Callable[[str, Taken], bool]) -> None:
        self._declared = declared
        self._passes = passes

    def accepted_by(self, part: Filter, params: Mapping[str, Any]) -> bool:
        """Whether ``part``, a standard filter that names one of the library's keys, accepts the token."""
        name = _key(part)
        takes: dict[Optional[bool], bool] = {
            value: Filtering.accepts(part, None, {name: value}, params) for value in (True, False)
        }
        if name == COMPLETED:  # which may be absent
            takes[None] = Filtering.accepts(part, None, {}, params)
        answers = set(takes.values())
        return answers.pop() if len(answers) == 1 else self._passes(name, takes)

    def __getitem__(self, name: str) -> KeyValue:
        if name not in NET_KEYS:
            return self._declared[name]
        if name not in self:
            raise KeyError(name)
        return self._passes(name, {True: True, False: False, None: False})

    def __contains__(self, name: object) -> bool:
        if name == COMPLETED:
            return self._passes(COMPLETED, {True: True, False: True, None: False})
        return name == QUIESCENT or name in self._declared

    def __iter__(self) -> Iterator[str]:
        yield from self._declared
        yield from (name for name in NET_KEYS if name in self)

    def __len__(self) -> int:
        return len(list(iter(self)))


class Filtering:
    """Functions that ask a filter (``petritype.core.filters``) of tokens, and
    check what a place and a net's parameters let it ask."""

    @staticmethod
    def parts(filter: Filter) -> Iterator[Filter]:
        """``filter`` and every filter ``all_of`` joins inside it, depth first."""
        yield filter
        for each in filter.filters or ():
            yield from Filtering.parts(each)

    @staticmethod
    def ask(filter: Filter, handed: Any) -> Any:
        """What a designer's filter answers, ``handed`` one token or, over all, a list
        of them, asked as a question (``Questions``)."""
        return Questions.ask("filter", filter.function, _call(filter), handed)

    @staticmethod
    def accepts(
        filter: Filter, token: Any, keys: Mapping[str, KeyValue], params: Mapping[str, Any],
        ask: Optional[Callable[[Filter, Any], Any]] = None, inside: Optional[Callable[[], None]] = None,
    ) -> bool:
        """Whether ``filter`` accepts ``token``, whose keys are ``keys`` (those it
        has no value for left out), with ``params`` the net's parameters. A
        designer's filter is asked by ``ask``, which may have its answer already
        (``_Asks.once``), where given, and its answer taken as true or false, as a guard's is; what
        it raises fails whatever asked. A part that asks for nothing in flight inside is asked
        last, and ``inside``, given, is called where that alone refuses the token. A filter
        over all is not asked of one token: ``ValueError``."""
        if type(keys) is WithNetKeys and filter.key in NET_KEYS:
            return keys.accepted_by(filter, params)
        function = filter.function
        if function in COMPARISONS:
            if filter.parameter is not None:
                target = params.get(filter.parameter, _MISSING)
            else:
                target = filter.value
            return _compares(function, keys.get(_key(filter), _MISSING), target)
        if function == "one_of":
            value = keys.get(_key(filter), _MISSING)
            return value is not _MISSING and any(_compares("equal", value, each) for each in filter.values or ())
        if filter.asks_inside:
            if not all(Filtering.accepts(each, token, keys, params, ask) for each in filter._others):
                return False
            if Containment.firing_in_flight(token) is None:
                return True
            if inside is not None:
                inside()
            return False
        if function == "all_of":
            return all(Filtering.accepts(each, token, keys, params, ask) for each in filter.filters or ())
        if function == "absent":
            return filter.key not in keys
        if function == "present":
            return filter.key in keys
        if filter.over is not None:
            raise ValueError(
                f"the filter over all {function!r} is handed every token at once and returns the ones to use; it "
                f"is not asked of one token"
            )
        return bool((ask or Filtering.ask)(filter, token))

    @staticmethod
    def declared_by(filter: Filter, place: Place) -> bool:
        """Whether ``place`` has every key ``filter`` names, declared by it or, at a place that
        holds nets, one of the library's (``NET_KEYS``): a place that does not keeps no token through it, whichever
        standard filter names the key."""
        names = filter.keys_named
        if place.nested and filter.net_keys:
            names = names - filter.net_keys
        return not names or (place.keys is not None and names <= place.keys.keys())

    @staticmethod
    def kinds(place: Place) -> dict[str, type]:
        """The kind of each key that a filter may name at ``place``: those it declares, and
        the library's, true or false, where it holds nets."""
        return {**place.key_kinds, **dict.fromkeys(NET_KEYS, bool)} if place.nested else place.key_kinds

    @staticmethod
    def keeps(
        filter: Filter, place: Place, token: Any, params: Mapping[str, Any],
        kept: Optional[Mapping[str, KeyValue]] = None, ask: Optional[Callable[[Filter, Any], Any]] = None,
        inside: Optional[Callable[[], None]] = None, net_key: Optional[Callable[[str, Taken], bool]] = None,
    ) -> bool:
        """Whether ``token``, resting in ``place``, passes ``filter``
        (``accepts``, which asks by ``ask`` and calls ``inside``), with ``params`` the net's parameters, its keys ``kept`` when
        given (``Keys.of``); never when the place does not have a key the filter
        names (``declared_by``). At a place that holds nets, ``net_key`` says whether one of the
        library's keys is what a part of the filter takes (``WithNetKeys``); without it, the key is
        worked out in a piece of work of its own (``NetKeys.new_piece``)."""
        if not Filtering.declared_by(filter, place):
            return False
        if not filter.keys_named:
            keys: Mapping[str, KeyValue] = {}
        elif kept is not None:
            keys = Keys._as_kept(place, token, kept)
        else:
            keys = Keys._now(place, token)
        if place.nested and filter.net_keys:
            keys = WithNetKeys(keys, net_key or functools.partial(NetKeys.passes, place, token, NetKeys.new_piece()))
        return Filtering.accepts(filter, token, keys, params, ask, inside)

    @staticmethod
    def choose(
        filter: Filter, tokens: Sequence[Any], where: str, ask: Optional[Callable[[Filter, Any], Any]] = None,
    ) -> list[int]:
        """The positions in ``tokens`` of those a filter over all returns, in
        ``tokens``' order, which is oldest first: ``filter``'s function is handed
        ``tokens`` as a list, asked by ``ask`` as ``accepts`` asks. A returned token
        is known by identity, so two equal tokens stay two. ``TypeError`` for a
        return that is no collection of tokens, and ``ValueError`` for one that
        holds a token it was not handed, or one token twice; ``where`` names the
        arc for the message. Either fails whatever asked, as a guard that raises
        does."""
        handed = list(tokens)
        returned = (ask or Filtering.ask)(filter, handed)
        try:
            items = list(returned)
        except TypeError:
            raise TypeError(
                f"the filter over all {filter.function!r} of {where} returned {type(returned).__name__}; it returns "
                f"the tokens to use, some of those it was handed"
            ) from None
        free: dict[int, list[int]] = {}
        for position, token in enumerate(handed):
            free.setdefault(id(token), []).append(position)
        chosen = []
        for item in items:
            positions = free.get(id(item))
            if not positions:
                raise ValueError(
                    f"the filter over all {filter.function!r} of {where} returned a token it was not handed, or "
                    f"one token twice; it returns some of the tokens it was handed, each once"
                )
            chosen.append(positions.pop(0))
        return sorted(chosen)

    @staticmethod
    def unfit(
        filter: Filter, kinds: Mapping[str, type], params: Mapping[str, Any], place: str, nested: bool = False,
    ) -> Optional[str]:
        """The first of ``every_unfit``, or ``None``."""
        return next(Filtering.every_unfit(filter, kinds, params, place, nested), None)

    @staticmethod
    def every_unfit(
        filter: Filter, kinds: Mapping[str, type], params: Mapping[str, Any], place: str, nested: bool = False,
    ) -> Iterator[str]:
        """Why ``filter``'s standard parts cannot be asked of ``place``, named so
        for the message, whose keys have ``kinds``, with ``params`` the net's
        parameters, each reason of each part: a key
        the place does not declare; ``equal``, ``not_equal`` or ``one_of`` on a
        number with a fraction, compared by order only; an order comparison on
        true or false, which has none; a fixed value, or a parameter's value as it
        stands, not of its key's kind; a parameter the net does not have; and nothing in
        flight inside at a place that holds no nets, as it does where ``nested``. A
        designer's filter needs no key."""
        for part in Filtering.parts(filter):
            function = part.function
            if function not in STANDARD or function == "all_of":
                continue
            if function == NOTHING_IN_FLIGHT_INSIDE:
                if not nested:
                    yield f"filter {function!r} asks of the nets a token carries, and {place} holds no nets"
                continue
            key = _key(part)
            if key not in kinds:
                yield f"filter {function!r} names key {key!r}, which {place} does not declare"
                continue
            kind = kinds[key]
            if function in EQUALITIES and kind is float:
                yield (
                    f"filter {function!r} asks whether key {key!r} of {place} is equal, but it is a number with a "
                    f"fraction, which is compared by order only"
                )
                continue
            if function in ORDERS and kind is bool:
                yield (
                    f"filter {function!r} asks for an order of key {key!r} of {place}, but it is true or false, "
                    f"which has none"
                )
                continue
            fixed = [part.value] if part.value is not None else list(part.values or ())
            for value in fixed:
                if not _of_kind(value, kind):
                    yield (
                        f"filter {function!r} compares key {key!r} of {place}, {_KIND_WORDS[kind]}, with {JsonWords.of(value)}, "
                        f"{_kind_said(value, kind)}"
                    )
            if part.parameter is not None:
                if part.parameter not in params:
                    yield (
                        f"filter {function!r} on key {key!r} of {place} names parameter {part.parameter!r}, which "
                        f"the net does not have"
                    )
                    continue
                why = _unfit_parameter(part, key, kind, params[part.parameter], place)
                if why is not None:
                    yield why

    @staticmethod
    def parameters_serve(filter: Filter, kinds: Mapping[str, type], params: Mapping[str, Any]) -> bool:
        """Whether each parameter that ``filter``'s standard parts compare a key of ``kinds``
        with holds, in ``params``, a value of its key's kind, so that the two can be compared."""
        return all(
            _of_kind(params.get(part.parameter), kinds[key])
            for part in Filtering.parts(filter)
            if part.function in STANDARD and part.parameter is not None and (key := _key(part)) in kinds
        )

    @staticmethod
    def unfit_parameters(
        filter: Filter, kinds: Mapping[str, type], values: Mapping[str, Any], place: str,
    ) -> list[tuple[str, str]]:
        """Of the parameters ``filter``'s standard parts compare a key with, each that
        ``values`` would give a value not of its key's kind, with why, in the words
        ``unfit`` has for one a net is built with."""
        return [
            (part.parameter, why) for part in Filtering.parts(filter)
            if part.function in STANDARD and part.parameter is not None and part.parameter in values
            and (key := _key(part)) in kinds
            and (why := _unfit_parameter(part, key, kinds[key], values[part.parameter], place)) is not None
        ]


# --- queries ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class Match:
    """One token a query found: where it rests (a place's name, or a port's
    ``Port`` pair), its id, its keys and the value."""

    place: PlaceKey
    token_id: int
    keys: dict[str, KeyValue] = field(compare=False)
    token: Any = field(compare=False)


class Query:
    """Functions that ask a net for tokens by their keys. A filter over all has
    no meaning in a query and is refused (``ValueError``), and so is a filter a
    place it covers, declaring the keys it names, cannot ask (``Filtering.unfit``):
    such a place is not skipped, since the answer would be wrong. A place that
    does not declare a key the filter names contributes nothing. A quantitative place,
    which holds no tokens, is refused where ``places`` names it, and passed by otherwise."""

    @staticmethod
    def _ensure_of_tokens(net: Net, places: Optional[Sequence[PlaceKey]]) -> None:
        """Refuse a query of ``net`` limited to ``places`` that names a quantitative one."""
        for key in places or ():
            _QuantitativePlaces.ensure_none(net, key, f"asking for the tokens of {_place_words(key)}")

    @staticmethod
    def covers(key: PlaceKey, places: Optional[Sequence[PlaceKey]] = None, prefix: Optional[str] = None) -> bool:
        """Whether a query limited to ``places`` and to names that begin with
        ``prefix`` considers the place ``key`` at all: a place by its name, or a
        port by its pair, whose own name the prefix is tested against. A subnet
        place named alone covers nothing, since it holds no tokens."""
        if places is not None and key not in places:
            return False
        own = key.port if isinstance(key, Port) else key
        return prefix is None or own.startswith(prefix)

    @staticmethod
    def ensure_askable(filter: Optional[Filter], place: Place, params: Mapping[str, Any], key: Optional[PlaceKey] = None) -> bool:
        """Whether ``place`` can contribute to a query by ``filter``: ``False``
        when it does not declare a key the filter names; ``ValueError`` when it
        declares them and the filter cannot be asked of it (``Filtering.unfit``),
        or the filter is one over all. ``key`` names the place for the message."""
        if filter is None:
            return True
        if filter.over is not None:
            raise ValueError(
                f"the filter over all {filter.function!r} chooses tokens for an arc that takes or reads all; it "
                f"has no meaning in a query"
            )
        if filter.asks_inside:
            raise ValueError(
                f"the filter {NOTHING_IN_FLIGHT_INSIDE!r} is for an arc, whose transition waits for work inside a token "
                f"to end; it has no meaning in a query"
            )
        if not Filtering.declared_by(filter, place):
            return False
        where = key if key is not None else place.name
        why = Filtering.unfit(filter, Filtering.kinds(place), params, _named(where))
        if why is not None:
            raise ValueError(why)
        return True

    @staticmethod
    def matches(
        net: Net, filter: Optional[Filter] = None, *, places: Optional[Sequence[PlaceKey]] = None,
        prefix: Optional[str] = None,
    ) -> list[Match]:
        """Every token ``filter`` keeps (every token without one), in place order
        then token order, the ports of a subnet place at its position
        (``MapPlaceNames``), within ``places`` and the places whose name begins
        with ``prefix`` when given."""
        EncapsulatedNets.ensure_may_read(net, "reading the tokens a filter keeps")
        Query._ensure_of_tokens(net, places)
        found: list[Match] = []
        piece = NetKeys.new_piece()  # the reading of the library's keys, one for the whole query
        for key, place in MapPlaceNames.to_places(net).items():
            if not Query.covers(key, places, prefix) or not Query.ensure_askable(filter, place, net.params, key):
                continue
            ids = place.token_ids
            for index, token in enumerate(place.tokens):
                keys = Keys.of(place, token, Keys.kept_at(place, index, token), piece, net)
                given: Mapping[str, KeyValue] = keys
                if filter is not None and filter.net_keys and place.nested:
                    given = WithNetKeys(keys, functools.partial(NetKeys.passes, place, token, piece))
                if filter is None or Filtering.accepts(filter, token, given, net.params):
                    found.append(Match(key, ids[index] if index < len(ids) else -1, keys, token))
        return found

    @staticmethod
    def distinct(net: Net, key: str, places: Optional[Sequence[PlaceKey]] = None) -> list[KeyValue]:
        """The distinct values of ``key`` over the net (or ``places``, a port by
        its pair), in order of first appearance in place order then token order,
        ports included; a token without a value for it adds none, and a key no
        place declares gives ``[]``."""
        EncapsulatedNets.ensure_may_read(net, "reading the values of a key")
        Query._ensure_of_tokens(net, places)
        piece = NetKeys.new_piece()
        seen: list[KeyValue] = []
        seen_typed: set[tuple[type, KeyValue]] = set()
        for place_key, place in MapPlaceNames.to_places(net).items():
            if places is not None and place_key not in places:
                continue
            inside = place.nested and key in NET_KEYS
            if not inside and (not place.keys or key not in place.keys):
                continue
            for index, token in enumerate(place.tokens):
                value = NetKeys.value(key, place, token, piece) if inside \
                    else Keys.one(place, token, key, Keys.kept_at(place, index, token))
                if value is None:
                    continue
                typed = (type(value), value)
                if typed not in seen_typed:
                    seen_typed.add(typed)
                    seen.append(value)
        return seen

