"""A write from outside a firing, held to a plain reckoning of the reasons it is refused for
(``rules/from-outside.md`` 2).

A small net has one place written to, ``P``: of numbers with a key, or of nets, a port or
not, with a capacity and a minimum or without. The net is exposed or not, and may be the
subnet of a net around it, or rest in a place of one, itself exposed or not. Firings that wait
for their launch read tokens of ``P``, go on in the nets its tokens carry, and hold the net or
the subnet. The reckoning is told what was drawn, reads no refusal of the library's, and
writes down each reason as the rule words it. The library must tell the same ones, in the
same order, change nothing, and ask the key function of each number given once.

Then each reason's cause is removed, in an order drawn, the write tried again after each: the
reasons left are those of the reckoning at every step, and with the last cause gone the write
lands."""

import asyncio
from collections import Counter
from typing import Any, Callable, Optional

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from petritype import (
    Arcs, BeingReadError, BelowMinimumError, EncapsulatedNetError, Extend, HeldByFiringError, InFlightError, Key,
    KeyFailedError, NestedNets, Net, NetInTwoPlacesError, NetOperations, NoSuchTokenError, PetritypeError, Place,
    PlaceFullError, Port, Remove, Replace, RunContext, Runner, SetTokens, SubnetHeldError, SubnetPlace, TooFewTokensError,
    Transition, TypeMismatchError,
)

pytestmark = pytest.mark.property

# A reason as the reckoning writes it: the refusal's type, and what tells it from another of its kind.
Reason = tuple[Any, ...]
BAD_KEY = -1
WRONG_TYPE = "wrong"
OF_ANOTHER_TYPE = ("wrong", "van")  # what is told for its type alone, whatever it carries
NO_TOKEN = 10**6


class Tag:
    """``P``'s key function, which keeps what it was asked and cannot read ``BAD_KEY``."""

    def __init__(self) -> None:
        self.asked: list[int] = []

    def __call__(self, number: int) -> int:
        self.asked.append(number)
        if number == BAD_KEY:
            raise ValueError("no tag")
        return number


class Van:
    """A token of no place here, which carries a net: one that rests elsewhere and has a firing."""

    def __init__(self, load: Net) -> None:
        self.load = load

    def __petritype_nets__(self) -> dict[str, Net]:
        return {"load": self.load}


def reserved(net: Net, transition: str) -> int:
    firing = asyncio.run(NetOperations.fire(net, transition))
    assert firing is not None and firing.reserved
    return firing.id


def cargo(firings: int = 0) -> Net:
    """A net that a token of ``P`` is, which ``firings`` of its own can wait in."""
    return NetOperations.build([
        Place("In", int, [0] * firings),
        Transition("Work", lambda n: None, inputs=[Arcs.take("n", "In")], waits_for_launch=True, auto_concurrency=9),
    ], exposed=True)


@st.composite
def scenes(draw: Any) -> dict[str, Any]:
    nested = draw(st.booleans())
    held = draw(st.lists(st.integers(0, 2 if nested else 0), max_size=3))
    kinds = ["fits", "fits", "wrong"] + (["busy", "elsewhere", "van"] if nested else ["bad_key"])
    limits = draw(st.sampled_from([True, True, False]))
    return {
        "nested": nested,
        "held": held,  # the tokens of P: how many firings wait in the net each is
        "readers": draw(st.integers(0, 2)) if held else 0,  # how many firings read P's oldest token
        "capacity": max(1, len(held) + draw(st.integers(0, 1))) if limits else None,
        "minimum": draw(st.sampled_from([len(held), len(held), 1, 0])) if limits else 0,
        "port": draw(st.booleans()),
        "exposed": draw(st.booleans()),
        "around": draw(st.sampled_from([None, "carried", "subnet"])),
        "around_exposed": draw(st.booleans()),
        "holders": draw(st.integers(0, 2)),  # how many firings of the net around hold it
        "write": draw(st.sampled_from(["put", "extend", "set", "take", "remove", "Remove", "replace", "Replace"])),
        "given": draw(st.lists(st.sampled_from(kinds), min_size=draw(st.sampled_from([1, 1, 0])), max_size=3)),
        "of": draw(st.integers(0, 3)),  # the token a removal or a replacement names, or how many a take asks for
        "order": draw(st.randoms(use_true_random=False)),
    }


class Scene:
    """What a drawn scene is now: the nets built, and what the reckoning needs of them, kept
    by the scene itself and changed as each cause is removed."""

    def __init__(self, drawn: dict[str, Any]) -> None:
        self.drawn = drawn
        self.nested: bool = drawn["nested"]
        self.tag = Tag()
        self.port, self.exposed, self.around_exposed = drawn["port"], drawn["exposed"], drawn["around_exposed"]
        self.capacity, self.minimum = drawn["capacity"], min(drawn["minimum"], drawn["capacity"] or 9)
        self.write: str = drawn["write"]
        self.busy = list(drawn["held"])
        self.readers, self.holders = drawn["readers"], drawn["holders"] if drawn["around"] else 0
        self.given = list(drawn["given"])
        if self.write in ("replace", "Replace"):
            self.given = self.given[:1] or ["fits"]
        elif self.write in ("take", "remove", "Remove"):
            self.given = []
        self.of = drawn["of"]
        self.build()

    def build(self) -> None:
        """The nets as the scene is now, afresh, each firing that waits made again."""
        self.tokens = [cargo(firings) if self.nested else 7 + at for at, firings in enumerate(self.busy)]
        room = {} if self.capacity is None and not self.minimum else {"capacity": self.capacity, "minimum": self.minimum}
        node = Place("P", Net if self.nested else int, list(self.tokens), port=self.port, nested=self.nested, **room, **(
            {"stepping": "passive"} if self.nested else {"keys": {"tag": Key(self.tag, kind=int)}}
        ))
        self.net = NetOperations.build([
            node, Place("Turns", int, [0] * 2), Place("Door", int, [0] * 2, port=True),
            Transition("Read", lambda token, turn: None, inputs=[Arcs.read("token", "P"), Arcs.take("turn", "Turns")],
                       waits_for_launch=True, auto_concurrency=9),
        ], exposed=self.exposed)
        around = self.drawn["around"]
        if around == "carried":
            self.around: Optional[Net] = NetOperations.build([
                Place("Nets", Net, [self.net], nested=True, stepping="passive"), Place("Days", int, [0] * 2),
                Transition("Hold", lambda net, day: None, inputs=[Arcs.read("net", "Nets"), Arcs.take("day", "Days")],
                           waits_for_launch=True, auto_concurrency=9),
            ], exposed=self.around_exposed)
        elif around == "subnet":
            self.around = NetOperations.build([
                SubnetPlace("Net", self.net),
                Transition("Hold", lambda n: None, inputs=[Arcs.take("n", Port("Net", "Door"))], waits_for_launch=True,
                           auto_concurrency=9),
            ], exposed=self.around_exposed)
        else:
            self.around = None
        for token, firings in zip(self.tokens, self.busy):
            for _each in range(firings):
                assert isinstance(token, Net)
                reserved(token, "Work")
        for _each in range(self.readers):
            reserved(self.net, "Read")
        for _each in range(self.holders):
            assert self.around is not None
            reserved(self.around, "Hold")
        self.ids = list(self.net.place("P").token_ids)
        self.elsewhere = NetOperations.build([Place("Shed", Net, nested=True, stepping="passive")], exposed=True)
        self.values = [self.value(kind) for kind in self.given]
        self.tag.asked.clear()

    def value(self, kind: str) -> Any:
        if kind == "wrong":
            return WRONG_TYPE
        if kind == "bad_key":
            return BAD_KEY
        if not self.nested:
            return 100
        net = cargo(1)
        if kind in ("elsewhere", "van"):
            NestedNets.put(self.elsewhere, "Shed", [net])
        if kind in ("busy", "van"):
            reserved(net, "Work")
        return Van(net) if kind == "van" else net

    # --- the write ---

    def leaving(self) -> list[int]:
        """The positions in ``P`` of the tokens there that the write takes out."""
        if self.write == "set":
            return list(range(len(self.busy)))
        if self.write == "take":
            return list(range(min(self.of, len(self.busy))))
        if self.write in ("remove", "Remove", "replace", "Replace"):
            return [self.of] if self.of < len(self.busy) else []
        return []

    def run(self) -> Any:
        token = self.ids[self.of] if self.of < len(self.ids) else NO_TOKEN
        write: dict[str, Callable[[], Any]] = {
            "put": lambda: NestedNets.put(self.net, "P", self.values),
            "extend": lambda: self.command(Extend("P", self.values)),
            "set": lambda: self.command(SetTokens("P", self.values)),
            "take": lambda: NestedNets.take(self.net, "P", self.of),
            "remove": lambda: NestedNets.remove(self.net, "P", token),
            "Remove": lambda: self.command(Remove("P", token)),
            "replace": lambda: NestedNets.replace(self.net, "P", token, self.values[0]),
            "Replace": lambda: self.command(Replace("P", token, self.values[0])),
        }
        return write[self.write]()

    def command(self, command: Any) -> None:
        inbox: asyncio.Queue = asyncio.Queue()
        inbox.put_nowait(command)
        assert Runner.drain_inbox(RunContext(net=self.net, inbox=inbox, strict=True)) == 1

    # --- the reckoning ---

    def reckoned(self) -> list[Reason]:
        """Every reason, by the rule's order, from what the scene says alone."""
        found: list[Reason] = [(TypeMismatchError,) for kind in self.given if kind in OF_ANOTHER_TYPE]
        found += [(KeyFailedError,) for kind in self.given if kind == "bad_key"]
        found += [(NetInTwoPlacesError,) for kind in self.given if kind == "elsewhere"]
        found += [(EncapsulatedNetError, "itself")] if not self.exposed and not self.port else []
        found += [(EncapsulatedNetError, "around")] if self.around is not None and not self.around_exposed else []
        names_one = self.write in ("remove", "Remove", "replace", "Replace")
        now, leaving = len(self.busy), self.leaving()
        after = now - len(leaving) + len(self.given)
        if names_one and not leaving:
            found.append((NoSuchTokenError,))
        elif self.write == "take" and self.of > now:
            found.append((TooFewTokensError,))
        elif self.capacity is not None and after > now and after > self.capacity:
            found.append((PlaceFullError,))
        elif after < now and after < self.minimum:
            found.append((BelowMinimumError,))
        holds = SubnetHeldError if self.drawn["around"] == "subnet" else HeldByFiringError
        found += [(holds, firing) for firing in range(1, self.holders + 1)]
        if 0 in leaving:
            found += [(BeingReadError, self.ids[0], firing) for firing in range(1, self.readers + 1)]
        found += [(InFlightError, None, 1) for kind in self.given if kind == "busy"]
        found += [(InFlightError, self.ids[at], firing) for at in leaving for firing in range(1, self.busy[at] + 1)]
        return found

    @staticmethod
    def as_reckoned(refusal: Exception) -> Reason:
        """``refusal`` as the reckoning writes a reason."""
        if isinstance(refusal, EncapsulatedNetError):
            return EncapsulatedNetError, "itself" if refusal.around is None else "around"
        if isinstance(refusal, (BeingReadError, InFlightError)):
            return type(refusal), refusal.token, refusal.firing
        if isinstance(refusal, HeldByFiringError):
            return type(refusal), refusal.firing
        return (type(refusal),)

    # --- removing a cause ---

    def remove(self, reason: Reason) -> None:
        """Do away with what ``reason`` says, and with nothing that another of the reasons
        reckoned says."""
        kind, *which = reason
        now = len(self.busy)
        if kind is TypeMismatchError:
            self.given[next(at for at, given in enumerate(self.given) if given in OF_ANOTHER_TYPE)] = "fits"
        elif kind is KeyFailedError:
            self.given[self.given.index("bad_key")] = "fits"
        elif kind is NetInTwoPlacesError:
            self.given[self.given.index("elsewhere")] = "fits"
        elif kind is EncapsulatedNetError and which == ["itself"]:
            self.port = True
        elif kind is EncapsulatedNetError:
            self.around_exposed = True
        elif kind is PlaceFullError:
            self.capacity = now - len(self.leaving()) + len(self.given)
        elif kind is BelowMinimumError:
            self.minimum = 0
        elif kind in (NoSuchTokenError, TooFewTokensError):
            self.busy += [0] * (self.of + 1 - now)
            self.capacity = None if self.capacity is None else max(self.capacity, len(self.busy))
            self.minimum = 0
        elif kind in (HeldByFiringError, SubnetHeldError):
            self.holders -= 1
        elif kind is BeingReadError:
            self.readers -= 1
        elif which[0] is None:
            self.given[self.given.index("busy")] = "fits"
        else:
            self.busy[self.ids.index(which[0])] -= 1


def told(scene: Scene) -> list[Reason]:
    """The reasons the library tells for the scene's write, empty where it lands; with that
    the write changes nothing where it is refused, and what it asks the key function."""
    before = [(place.name, list(place.tokens), list(place.token_ids)) for place in scene.net.places if isinstance(place, Place)]
    numbers = [value for value in scene.values if isinstance(value, int)]
    try:
        scene.run()
    except PetritypeError as refusal:
        after = [(place.name, list(place.tokens), list(place.token_ids)) for place in scene.net.places if isinstance(place, Place)]
        assert after == before, "a refused write changes nothing"
        found = [scene.as_reckoned(each) for each in (refusal, *refusal.also)]
        kinds = Counter(reason[0] if reason[0] is not InFlightError else (reason[0], reason[1] is None) for reason in found)
        assert str(refusal).count("; also, ") == sum(min(many, 3) for many in kinds.values()) - 1, "three of a kind in the words"
    else:
        found = []
    assert scene.tag.asked == numbers, "each number given is asked once, the write refused or not"
    return found


@settings(max_examples=max(200, settings().max_examples))  # quick, and each kind of reason is met many times
@given(drawn=scenes())
def test_the_reasons_told_are_those_reckoned_and_without_their_causes_the_write_lands(drawn: dict[str, Any]) -> None:
    scene = Scene(drawn)
    reckoned = scene.reckoned()
    assert told(scene) == reckoned
    for _each in range(40):
        if not reckoned:
            break
        scene.remove(drawn["order"].choice(reckoned))
        scene.build()
        left = scene.reckoned()
        assert len(left) < len(reckoned) or {reason[0] for reason in reckoned} & {NoSuchTokenError, TooFewTokensError}
        assert told(scene) == left
        reckoned = left
    assert not reckoned, "every cause was removed"
