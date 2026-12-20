"""``Shared``: a value a token holds that a transition function is handed as
itself, never copied, for data too large to copy at every firing and for a value
that cannot be copied. A ``Shared`` counts as frozen, as an object and as a field's
annotation; a copy of it is itself; it cannot be changed, is equal to another by
what it holds being the very same object, and validates and dumps in a pydantic
model as what it holds."""

import asyncio
import copy
import pickle
import threading
from dataclasses import dataclass
from typing import Annotated, Any, Literal, NewType, Optional, TypeVar

import pytest
from pydantic import BaseModel, ValidationError
from pydantic_core import PydanticSerializationError

from petritype import Shared, petri_net
from petritype.core.net_components import (
    Arcs,
    Copies,
    Net,
    NetOperations,
    Place,
    Transition,
    TransitionFailedError,
)
from petritype.core.serialisation import JsonForm
from petritype.core.type_comparisons import CompareTypes
from petritype.runner.owner import Owner
from petritype.runner.registry import Registry
from petritype.runtime import ExecutionMode, RunContext, Runner
from firing_helpers import fire_and_land


HOW = ["execute_net", "sequential", "concurrent"]


async def fire(net: Net, how: str) -> None:
    if how == "execute_net":
        await fire_and_land(net, times=None)
    else:
        await Runner.run(RunContext(net=net, mode=ExecutionMode(how)))


# --- token types ------------------------------------------------------------------------------


class Frame:
    """Large data pydantic has no schema for, whose ``==`` cannot be asked, as a data
    frame's cannot."""

    def __init__(self, rows: list[int]):
        self.rows = rows

    def __eq__(self, other):
        raise ValueError("the truth value of a frame is ambiguous")

    __hash__ = object.__hash__


@dataclass(frozen=True)
class FrozenBatch:
    name: str
    frame: Shared[Frame]


class Batch(BaseModel, frozen=True):
    name: str
    frame: Shared[Frame]


class Load(BaseModel):
    """Not frozen, for its list."""
    name: str
    notes: list[str]
    frame: Shared[Frame]


@dataclass
class Crate:
    label: str
    items: list
    store: Shared[bytearray]


@dataclass
class Guarded:
    """A token holding a lock, which cannot be copied, in a ``Shared``."""
    label: str
    lock: Shared[Any]


@dataclass
class Unguarded:
    """The same token with its lock bare."""
    label: str
    lock: Any


class Counted(BaseModel):
    name: str
    count: Shared[int]


class Framed(BaseModel):
    name: str
    frame: Shared[Frame]


# --- the wrapper ------------------------------------------------------------------------------


class TestTheWrapper:

    def test_a_copy_shallow_or_deep_is_the_shared_itself(self):
        shared = Shared([1, 2])
        assert copy.copy(shared) is shared and copy.deepcopy(shared) is shared
        holder = {"shared": shared, "list": [3]}
        copied = copy.deepcopy(holder)
        assert copied["shared"] is shared and copied["list"] is not holder["list"]

    def test_it_cannot_be_changed(self):
        shared = Shared([1, 2])
        with pytest.raises(AttributeError, match="cannot be changed"):
            shared.value = [3]
        with pytest.raises(AttributeError, match="cannot be changed"):
            shared.other = 1
        with pytest.raises(AttributeError, match="cannot be changed"):
            del shared.value
        assert shared.value == [1, 2] and not hasattr(shared, "__dict__")

    def test_it_cannot_be_subclassed(self):
        with pytest.raises(TypeError, match="cannot be subclassed"):
            class Mine(Shared):
                pass

    def test_two_are_equal_when_they_hold_the_very_same_object_and_hash_by_it(self):
        frame = Frame([1])
        assert Shared(frame) == Shared(frame) and hash(Shared(frame)) == hash(Shared(frame))
        assert Shared(frame) != Shared(Frame([1])), "never asks the frame for =="
        assert Shared([1]) != Shared([1]) and Shared(1) != 1
        assert len({Shared(frame), Shared(frame), Shared(Frame([1]))}) == 2

    def test_comparing_two_tokens_never_compares_what_they_share(self):
        frame = Frame([1])
        assert FrozenBatch("a", Shared(frame)) == FrozenBatch("a", Shared(frame))
        assert FrozenBatch("a", Shared(frame)) != FrozenBatch("a", Shared(Frame([1])))
        assert Batch(name="a", frame=Shared(frame)) == Batch(name="a", frame=Shared(frame))
        assert Load(name="a", notes=[], frame=Shared(frame)) != Load(name="a", notes=[], frame=Shared(Frame([1])))
        assert hash(Batch(name="a", frame=Shared(frame))) == hash(Batch(name="a", frame=Shared(frame)))

    def test_its_repr_is_short(self):
        large = bytearray(10**6)
        text = repr(Shared(large))
        assert text == f"Shared(<bytearray at {id(large):#x}>)"
        assert "Shared(<Frame at" in repr(Batch(name="a", frame=Shared(Frame([1]))))

    def test_a_pickle_holds_a_copy_of_what_it_holds(self):
        shared = Shared([1, 2])
        again = pickle.loads(pickle.dumps(shared))
        assert isinstance(again, Shared) and again.value == [1, 2] and again.value is not shared.value


# --- the judgement ----------------------------------------------------------------------------


class TestTheJudgement:

    @pytest.mark.parametrize("token", [Shared(Frame([1])), Shared(threading.Lock()), Shared([1])])
    def test_a_shared_is_frozen_and_handed_as_itself(self, token):
        assert Copies.frozen(token, {})
        assert Copies.handed(token, {}, {}) is token

    @pytest.mark.parametrize("kind", [FrozenBatch, Batch])
    def test_a_frozen_class_with_a_shared_field_is_frozen_whatever_it_holds(self, kind):
        judged: dict = {}
        token = kind(name="a", frame=Shared(Frame([1])))
        assert Copies.frozen(token, judged) and judged == {kind: True}
        assert Copies.handed(token, judged, {}) is token

    def test_a_shared_field_is_frozen_with_any_parameter_or_none(self):
        @dataclass(frozen=True)
        class Loose:
            bare: Shared
            maybe: Optional[Shared[list[int]]]
            anything: Shared[Any]

        judged: dict = {}
        token = Loose(Shared([1]), None, Shared({}))
        assert Copies.frozen(token, judged) and judged == {Loose: True}
        assert Copies.handed(token, judged, {}) is token

    def test_a_token_that_is_not_frozen_is_copied_but_for_its_shared_fields(self):
        token = Load(name="a", notes=["n"], frame=Shared(Frame([1])))
        handed = Copies.handed(token, {}, {})
        assert handed is not token and handed.notes == ["n"] and handed.notes is not token.notes
        assert handed.frame is token.frame


# --- in a firing ------------------------------------------------------------------------------


def frozen_net(kind: type, does: str, seen: list) -> Net:
    """Two orders, each fired with a batch taken or read."""
    def look(order: str, batch: Any) -> str:
        seen.append(batch)
        return order

    look.__annotations__["batch"] = kind
    return NetOperations.build([
        Place("Orders", str, ["x", "y"]),
        Place("Batches", kind, [kind(name="a", frame=Shared(Frame([1]))), kind(name="b", frame=Shared(Frame([2])))]),
        Place("Done", str),
        Transition(
            "Look", look,
            inputs=[Arcs.take("order", "Orders"),
                    Arcs.take("batch", "Batches") if does == "take" else Arcs.read("batch", "Batches")],
            outputs=[Arcs.output("done", "Done")],
        ),
    ])


class TestInAFiring:

    @pytest.mark.parametrize("how", HOW)
    @pytest.mark.parametrize("does", ["take", "read"])
    @pytest.mark.parametrize("kind", [FrozenBatch, Batch])
    def test_a_frozen_token_with_a_shared_field_is_handed_as_itself(self, kind, does, how, monkeypatch):
        asked = []
        fields = Copies._fields
        monkeypatch.setattr(Copies, "_fields", staticmethod(lambda each: asked.append(each) or fields(each)))
        seen: list = []
        net = frozen_net(kind, does, seen)
        tokens = list(net.place("Batches").tokens)
        asyncio.run(fire(net, how))
        assert len(seen) == 2 and all(any(each is token for token in tokens) for each in seen)
        assert asked == [kind], "judged once per net, for two firings"
        assert net._frozen == {kind: True}

    @pytest.mark.parametrize("does", ["take", "read"])
    def test_a_token_that_is_not_frozen_is_handed_a_copy_sharing_its_shared_fields(self, does):
        seen: list = []

        def look(load: Load) -> str:
            seen.append(load)
            load.notes.append("changed")
            return load.name

        token = Load(name="a", notes=["n"], frame=Shared(Frame([1])))
        net = NetOperations.build([
            Place("Loads", Load, [token]),
            Place("Names", str),
            Transition(
                "Look", look,
                inputs=[Arcs.take("load", "Loads") if does == "take" else Arcs.read("load", "Loads")],
                outputs=[Arcs.output("names", "Names")],
            ),
        ])
        asyncio.run(fire_and_land(net, times=1))
        [handed] = seen
        assert handed is not token and handed.notes is not token.notes and token.notes == ["n"]
        assert handed.frame is token.frame
        assert net._frozen == {Load: False}

    @pytest.mark.parametrize("does", ["take", "read"])
    def test_a_bare_shared_token_in_a_place_of_shared_is_handed_as_itself(self, does):
        seen: list = []

        def look(frame: Shared[Frame]) -> int:
            seen.append(frame)
            return len(frame.value.rows)

        token = Shared(Frame([1, 2]))
        net = NetOperations.build([
            Place("Frames", Shared[Frame], [token]),
            Place("Sizes", int),
            Transition(
                "Look", look,
                inputs=[Arcs.take("frame", "Frames") if does == "take" else Arcs.read("frame", "Frames")],
                outputs=[Arcs.output("sizes", "Sizes")],
            ),
        ])
        asyncio.run(fire_and_land(net, times=1))
        assert seen == [token] and seen[0] is token
        assert net.place("Sizes").tokens == [2]

    @pytest.mark.parametrize("how", HOW)
    @pytest.mark.parametrize("does", ["take", "read"])
    @pytest.mark.parametrize("kind", [Guarded, Unguarded])
    def test_a_lock_in_a_shared_no_longer_fails_the_launch(self, kind, does, how):
        seen: list = []

        def use(order: str, token: Any) -> str:
            seen.append(token)
            return order

        use.__annotations__["token"] = kind
        lock = threading.Lock()
        token = kind("a", Shared(lock) if kind is Guarded else lock)
        net = NetOperations.build([
            Place("Orders", str, ["Order"]),
            Place("Locks", kind, [token]),
            Place("Done", str),
            Transition(
                "Use", use,
                inputs=[Arcs.take("order", "Orders"),
                        Arcs.take("token", "Locks") if does == "take" else Arcs.read("token", "Locks")],
                outputs=[Arcs.output("done", "Done")],
            ),
        ])
        if kind is Unguarded:
            # The copy's own error, as a guard's would be: an error before launch.
            locks = net.place("Locks").token_ids
            with pytest.raises(TypeError, match="lock") as raised:
                asyncio.run(fire(net, how))
            assert type(raised.value) is TypeError
            assert raised.value.__notes__ == [
                f"Transition 'Use' did not launch: copying the token {locks[0]} of place 'Locks', which its arc "
                f"'token' {does}s, raised this before any token was taken, so nothing changed and no firing was "
                "recorded."
            ]
            assert net.place("Orders").tokens == ["Order"] and net.place("Locks").tokens == [token]
            return
        asyncio.run(fire(net, how))
        [handed] = seen
        assert handed is not token and handed.lock is token.lock and handed.lock.value is lock
        assert net.place("Done").tokens == ["Order"]

    @pytest.mark.parametrize("how", HOW)
    def test_a_failed_firing_puts_back_a_token_with_the_same_shared_object(self, how):
        def spoil(crate: Crate) -> Crate:
            crate.items.append("broken")
            crate.label = "changed"
            crate.store.value[0] = 7  # bad practice: the shared value is the designer's word
            raise RuntimeError("dropped")

        first = Crate("a", ["apple"], Shared(bytearray(3)))
        second = Crate("b", [], Shared(bytearray(3)))
        store = first.store
        net = NetOperations.build([
            Place("Crates", Crate, [first, second]),
            Place("Out", Crate),
            Transition("Spoil", spoil, inputs=[Arcs.take("crate", "Crates")], outputs=[Arcs.output("out", "Out")]),
        ])
        ids = net.place("Crates").token_ids
        with pytest.raises(TransitionFailedError):
            asyncio.run(fire(net, how))
        back = net.place("Crates").tokens
        assert back[0] is first and back[1] is second and net.place("Crates").token_ids == ids
        assert first.label == "a" and first.items == ["apple"]
        assert first.store is store and store.value == bytearray([7, 0, 0]), "the change to what is shared stays"


# --- places -----------------------------------------------------------------------------------


class TestPlaces:

    def test_a_place_of_shared_checks_the_class_of_what_it_holds(self):
        Place("Counts", Shared[int], [Shared(3)])
        Place("Anything", Shared, [Shared("a"), Shared(Frame([1]))])
        with pytest.raises(TypeError):
            Place("Counts", Shared[int], [Shared("3")])
        with pytest.raises(TypeError):
            Place("Counts", Shared[int], [3])

    def test_only_the_outermost_class_is_checked_so_a_large_value_costs_nothing_more(self):
        Place("Lists", Shared[list[int]], [Shared(["a"])])
        with pytest.raises(TypeError):
            Place("Lists", Shared[list[int]], [Shared(("a",))])


Small = NewType("Small", int)
Bounded = TypeVar("Bounded", bound=int)
Free = TypeVar("Free")


class TestTheOutermostClass:

    @pytest.mark.parametrize("value, annotation, fits", [
        (["a"], list[int], True),
        (("a",), list[int], False),
        ({}, dict[str, int], True),
        (True, int, False),
        (1, int, True),
        (None, Optional[int], True),
        ("a", Optional[int], False),
        (1, int | str, True),
        (1, Annotated[int, "count"], True),
        ("b", Literal["a"], False),
        (3, Small, True),
        ("3", Small, False),
        (3, Bounded, True),
        ("3", Bounded, False),
        ("3", Free, True),
        (3, "Frame", True),
        (3, Any, True),
    ])
    def test_outermost(self, value, annotation, fits):
        assert CompareTypes.outermost(value, annotation) is fits


# --- pydantic ---------------------------------------------------------------------------------


class TestPydantic:

    def test_a_shared_of_a_type_pydantic_knows(self):
        held = Shared(3)
        assert Counted(name="a", count=held).count is held, "taken as it is"
        built = Counted(name="a", count=3)
        assert isinstance(built.count, Shared) and built.count.value == 3
        for wrong in (Shared("3"), "three", Shared(True)):
            with pytest.raises(ValidationError):
                Counted(name="a", count=wrong)
        assert built.model_dump() == {"name": "a", "count": 3}
        assert built.model_dump_json() == '{"name":"a","count":3}'
        assert Counted.model_json_schema()["properties"]["count"]["type"] == "integer"

    def test_a_token_with_a_shared_of_a_type_pydantic_knows_is_built_from_json(self):
        assert JsonForm.place_type(Counted)
        token = JsonForm.decode(Counted, {"name": "a", "count": 3})
        assert isinstance(token.count, Shared) and token.count.value == 3
        assert JsonForm.encode(token) == {"name": "a", "count": 3}
        assert Counted.model_validate_json('{"name": "a", "count": 4}').count.value == 4
        with pytest.raises(ValueError):
            JsonForm.decode(Counted, {"name": "a", "count": "3"})  # strict, as every token from JSON

    def test_a_shared_of_a_type_pydantic_does_not_know_needs_no_arbitrary_types(self):
        frame = Frame([1])
        held = Shared(frame)
        assert Framed(name="a", frame=held).frame is held
        assert Framed(name="a", frame=frame).frame.value is frame, "wrapped, never copied"
        for wrong in (Shared(3), 3, [1]):
            with pytest.raises(ValidationError, match=r"Shared\[Frame\] holds Frame"):
                Framed(name="a", frame=wrong)
        assert Framed(name="a", frame=held).model_dump()["frame"] is frame

    def test_a_value_json_cannot_hold_has_no_json_form(self):
        token = Framed(name="a", frame=Shared(Frame([1])))
        assert not JsonForm.place_type(Framed)
        with pytest.raises(PydanticSerializationError):
            token.model_dump_json()
        with pytest.raises(PydanticSerializationError):
            JsonForm.encode(token)
        with pytest.raises(ValueError):
            JsonForm.decode(Framed, {"name": "a", "frame": {"rows": [1]}})

    def test_the_runner_refuses_an_inject_where_a_value_json_cannot_hold_is_shared(self):
        @petri_net(name="frames")
        def frames():
            return NetOperations.build([
                Place("Framed", Framed, [Framed(name="a", frame=Shared(Frame([1])))]),
                Place("Counted", Counted, [Counted(name="b", count=2)]),
            ], exposed=True)

        owner = Owner(Registry.from_factories([frames]))

        async def session() -> None:
            async def send(method: str, params: dict) -> list:
                return list((await owner.handle({"id": "1", "method": method, "params": params})).lines)

            assert "result" in (await send("load", {"net": "frames", "params": {}}))[-1]
            [state] = await send("get_state", {})
            places = state["result"]["topology"]["places"]
            assert {place["name"]: place["serializable"] for place in places} == {"Framed": False, "Counted": True}
            [refused] = await send("inject", {"place": "Framed", "token": {"name": "c", "frame": {"rows": [1]}}})
            assert refused["error"]["code"] == "not_serializable"
            [shown] = await send("get_token", {"id": "1"})
            assert shown["result"]["kind"] == "text" and "Shared(<Frame at" in shown["result"]["text"]
            [shown] = await send("get_token", {"id": "2"})
            assert shown["result"]["kind"] == "json" and shown["result"]["value"] == {"name": "b", "count": 2}
            injected = await send("inject", {"place": "Counted", "token": {"name": "c", "count": 5}})
            assert injected[-1]["result"]["status"] == "injected"

        asyncio.run(session())
