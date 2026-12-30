"""A program changes a net only through the library, which checks each token where
it enters. Read directly, a place's tokens are a ``ReadOnlyTokens``, a net's
parameters a ``ReadOnlyParams`` and its switches a frozenset: every edit through
them, and every assignment, is refused, in a net and in a net inside it alike, and
the net is as it was. What the engine relies on is fixed when it is built, a place
belongs to one net, the engine's own writers are private, and a token is removed or
replaced by its id through ``NestedNets.remove`` and ``replace``. A copy of a place
or a net has places of its own, and saving, loading, copying and pickling keep the
read-only forms."""

import asyncio
import copy
import pickle
import threading
from typing import Any, Callable

import pytest
from pydantic import BaseModel

from petritype.core.events import Mutated, Removed
from petritype.core.net_components import (
    Arcs,
    EncapsulatedNetError,
    HeldByFiringError,
    Key,
    KeyFailedError,
    Net,
    NetOperations,
    NetParams,
    NestedNets,
    Place,
    ReadOnlyParams,
    ReadOnlyTokens,
    SubnetPlace,
    Transition,
)
from petritype.core.serialisation import NetJson, Templates


def move(x: int) -> int:
    return x


def inner(template: str | None = None) -> Net:
    """A small net with a port, a place of its own, a parameter and a transition."""
    return NetOperations.build([
        Place("Lobby", int, [1, 2], port=True),
        Place("Back", int, [3]),
        Transition("Move", move, inputs=[Arcs.take("x", "Lobby")], outputs=[Arcs.output("out", "Back")]),
    ], params={"speed": 1}, record_events=True, template=template)


def world() -> Net:
    """A net with a net inside it twice over: the subnet of ``Level``, and the net a
    token of ``Shelf`` is."""
    return NetOperations.build([
        Place("Door", int, [7]),
        SubnetPlace("Level", inner()),
        Place("Shelf", Net, [inner()], nested=True),
        Transition("Enter", move, inputs=[Arcs.take("x", "Door")], outputs=[Arcs.output("in", "Door")]),
    ], params={"speed": 1}, record_events=True)


# Each net the edits are tried on, from the world, with the place tried there.
NETS: dict[str, Callable[[Net], tuple[Net, str]]] = {
    "the net": lambda net: (net, "Door"),
    "its subnet": lambda net: (net.subnet("Level"), "Lobby"),
    "a net a token carries": lambda net: (net.place_named("Shelf").tokens[0], "Back"),
}


def assign(target: Any, name: str, value: Any) -> None:
    setattr(target, name, value)


def augment(target: Any, name: str, value: Any) -> None:
    current = getattr(target, name)
    current += value
    setattr(target, name, current)


def merge(target: Any, name: str, value: Any) -> None:
    current = getattr(target, name)
    current |= value
    setattr(target, name, current)


def repeat(target: Any, name: str) -> None:
    current = getattr(target, name)
    current *= 2
    setattr(target, name, current)


# Every edit of a place's tokens a program could make, and what it raises.
TOKEN_EDITS: dict[str, tuple[Callable[[Place], Any], type[Exception]]] = {
    "assign": (lambda place: assign(place, "tokens", [9]), AttributeError),
    "delete": (lambda place: delattr(place, "tokens"), AttributeError),
    "append": (lambda place: place.tokens.append(9), TypeError),
    "extend": (lambda place: place.tokens.extend([9]), TypeError),
    "insert": (lambda place: place.tokens.insert(0, 9), TypeError),
    "pop": (lambda place: place.tokens.pop(), TypeError),
    "remove": (lambda place: place.tokens.remove(place.tokens[0]), TypeError),
    "clear": (lambda place: place.tokens.clear(), TypeError),
    "sort": (lambda place: place.tokens.sort(), TypeError),
    "reverse": (lambda place: place.tokens.reverse(), TypeError),
    "set an item": (lambda place: place.tokens.__setitem__(0, 9), TypeError),
    "set a slice": (lambda place: place.tokens.__setitem__(slice(None), []), TypeError),
    "delete an item": (lambda place: place.tokens.__delitem__(0), TypeError),
    "+=": (lambda place: augment(place, "tokens", [9]), TypeError),
    "*=": (lambda place: repeat(place, "tokens"), TypeError),
}

PARAM_EDITS: dict[str, tuple[Callable[[Net], Any], type[Exception]]] = {
    "assign": (lambda net: assign(net, "params", {"speed": 9}), AttributeError),
    "delete": (lambda net: delattr(net, "params"), AttributeError),
    "set one": (lambda net: net.params.__setitem__("speed", 9), TypeError),
    "delete one": (lambda net: net.params.__delitem__("speed"), TypeError),
    "update": (lambda net: net.params.update(speed=9), TypeError),
    "clear": (lambda net: net.params.clear(), TypeError),
    "pop": (lambda net: net.params.pop("speed"), TypeError),
    "popitem": (lambda net: net.params.popitem(), TypeError),
    "setdefault": (lambda net: net.params.setdefault("fast", 9), TypeError),
    "|=": (lambda net: merge(net, "params", {"speed": 9}), TypeError),
}

SWITCH_EDITS: dict[str, tuple[Callable[[Net], Any], type[Exception]]] = {
    "assign": (lambda net: assign(net, "switched_off", {"Move"}), AttributeError),
    "delete": (lambda net: delattr(net, "switched_off"), AttributeError),
    "add": (lambda net: net.switched_off.add("Move"), AttributeError),  # type: ignore[attr-defined]
    "discard": (lambda net: net.switched_off.discard("Move"), AttributeError),  # type: ignore[attr-defined]
    "update": (lambda net: net.switched_off.update({"Move"}), AttributeError),  # type: ignore[attr-defined]
    "|=": (lambda net: merge(net, "switched_off", {"Move"}), AttributeError),
}


def state(net: Net) -> tuple:
    """What a program can read of a net: each place's tokens and ids, the next id,
    the parameters and the switches."""
    places = tuple(
        (place.name, list(place.tokens), place.token_ids) for place in net.places if isinstance(place, Place)
    )
    return places, net.next_token_id, dict(net.params), net.switched_off


class TestWhatAProgramReads:

    def test_a_place_reads_its_tokens_as_a_read_only_sequence_equal_to_a_list(self):
        given = [1, 2, 3]
        place = Place("P", int, given)
        assert type(place.tokens) is ReadOnlyTokens
        assert place.tokens == [1, 2, 3] and [1, 2, 3] == place.tokens and place.tokens == (1, 2, 3)
        assert place.tokens[0] == 1 and place.tokens[1:] == [2, 3] and len(place.tokens) == 3 and 2 in place.tokens
        assert repr(place.tokens) == "[1, 2, 3]" and place.tokens != [1, 2]
        given.append(4)
        assert place.tokens == [1, 2, 3], "the list given is copied, so changing it changes nothing"

    def test_a_net_reads_its_parameters_as_a_read_only_mapping_and_its_switches_as_a_frozenset(self):
        given = {"speed": 1}
        net = NetOperations.build([Place("P", int)], params=given)
        assert type(net.params) is ReadOnlyParams and net.params == {"speed": 1} and net.params["speed"] == 1
        assert type(net.switched_off) is frozenset and net.switched_off == frozenset()
        given["speed"] = 9
        assert net.params == {"speed": 1}, "the dict given is copied, so changing it changes nothing"


class TestEveryDirectEditIsRefused:

    @pytest.mark.parametrize("where", NETS)
    @pytest.mark.parametrize("edit", TOKEN_EDITS)
    def test_of_a_places_tokens(self, where, edit):
        net, place = NETS[where](world())
        before = state(net)
        action, kind = TOKEN_EDITS[edit]
        with pytest.raises(kind, match="change only through the library" if edit != "delete" else "deleted"):
            action(net.place_named(place))
        assert state(net) == before and net.drain_events() == []

    @pytest.mark.parametrize("where", NETS)
    @pytest.mark.parametrize("edit", PARAM_EDITS)
    def test_of_a_nets_parameters(self, where, edit):
        net, _ = NETS[where](world())
        before = state(net)
        action, kind = PARAM_EDITS[edit]
        with pytest.raises(kind):
            action(net)
        assert state(net) == before and net.drain_events() == []

    @pytest.mark.parametrize("where", NETS)
    @pytest.mark.parametrize("edit", SWITCH_EDITS)
    def test_of_a_nets_switches(self, where, edit):
        net, _ = NETS[where](world())
        before = state(net)
        action, kind = SWITCH_EDITS[edit]
        with pytest.raises(kind):
            action(net)
        assert state(net) == before and net.drain_events() == []

    def test_the_refusals_name_the_librarys_calls(self):
        net = inner()
        with pytest.raises(TypeError, match="NestedNets.put"):
            net.place_named("Back").tokens.append(4)
        with pytest.raises(TypeError, match="NetParams.set"):
            net.params.__setitem__("speed", 2)
        with pytest.raises(AttributeError, match="NetOperations.switch_on"):
            net.switched_off = frozenset({"Move"})


class TestTheLibrarysCalls:

    def test_set_a_parameter_and_switch_a_transition_off_and_on(self):
        net = inner()
        view = net.params
        NetParams.set(net, "speed", 2)
        assert net.params == {"speed": 2} and view["speed"] == 2, "a view follows the net"
        NetOperations.switch_off(net, "Move")
        assert net.switched_off == frozenset({"Move"})
        NetOperations.switch_off(net, "Move")
        NetOperations.switch_on(net, "Move")
        assert net.switched_off == frozenset()
        from petritype.core.events import ParamChanged, Switched
        assert net.drain_events() == [ParamChanged("speed"), Switched("Move", False), Switched("Move", True)]

    def test_a_switch_of_a_transition_the_net_does_not_have_is_refused(self):
        from petritype.core.net_components import UnknownTransitionError
        net = inner()
        with pytest.raises(UnknownTransitionError):
            NetOperations.switch_off(net, "Nowhere")
        assert net.switched_off == frozenset() and net.drain_events() == []

    def test_a_view_of_a_places_tokens_follows_the_place_and_stays_read_only(self):
        net = inner()
        view = net.place_named("Lobby").tokens
        NestedNets.put(net, "Lobby", [5])
        assert view == [1, 2, 5]
        NestedNets.take(net, "Lobby", 3)
        assert view == []
        with pytest.raises(TypeError):
            view.append(6)


class TestCopies:

    def test_a_copy_of_a_place_has_a_list_of_its_own(self):
        for copied in (lambda place: place.model_copy(), copy.copy):
            place = Place("P", int, [1, 2])
            again = copied(place)
            assert again.tokens == [1, 2] and again.tokens._list is not place.tokens._list
            NestedNets.put(net := NetOperations.build([again], exposed=True), "P", [3])
            assert net.place_named("P").tokens == [1, 2, 3] and place.tokens == [1, 2]

    def test_a_copy_of_a_place_with_changes_is_built_through_every_check(self):
        place = Place("P", int, [1, 2])
        assert place.model_copy(update={"tokens": [3]}).tokens == [3] and place.tokens == [1, 2]
        with pytest.raises(TypeError):
            place.model_copy(update={"tokens": ["three"]})

    def test_a_copy_of_a_net_is_a_new_net_with_places_of_its_own(self):
        Templates.register("Test Copies", lambda: inner(template="Test Copies"))
        try:
            for copied in (lambda net: net.model_copy(), copy.copy, lambda net: net.model_copy(deep=True), copy.deepcopy):
                net = inner(template="Test Copies")
                again = copied(net)
                restored = NetJson.restore(NetJson.save(net))
                assert again.net_id != net.net_id and state(again) == state(restored), "as a save and a restore give it"
                assert [list(place.tokens) for place in again.places] == [[1, 2], [3]]
                assert all(a is not b for a, b in zip(again.places, net.places))
                NetParams.set(again, "speed", 2)
                NestedNets.put(again, "Lobby", [5])
                assert net.params == {"speed": 1} and net.place_named("Lobby").tokens == [1, 2]
                assert type(again.params) is ReadOnlyParams and type(again.place_named("Lobby").tokens) is ReadOnlyTokens
        finally:
            Templates.forget("Test Copies")

    def test_a_copy_of_a_net_with_changes_refuses_what_assignment_refuses(self):
        net = inner()
        assert net.model_copy(update={"record_events": False}).record_events is False
        for update in ({"params": {"speed": 9}}, {"switched_off": {"Move"}}):
            with pytest.raises(AttributeError):
                net.model_copy(update=update)

    def test_a_pickle_keeps_the_read_only_forms(self):
        net = pickle.loads(pickle.dumps(inner()))
        assert type(net.params) is ReadOnlyParams and net.params == {"speed": 1}
        assert type(net.place_named("Lobby").tokens) is ReadOnlyTokens and net.place_named("Lobby").tokens == [1, 2]
        with pytest.raises(TypeError):
            net.place_named("Lobby").tokens.append(3)

    def test_a_dump_writes_a_list_and_a_dict_and_a_save_round_trips(self):
        net = inner(template="Test Edits")
        Templates.register("Test Edits", lambda: inner(template="Test Edits"))
        try:
            dumped = net.model_dump()
            assert dumped["places"][0]["tokens"] == [1, 2] and type(dumped["places"][0]["tokens"]) is list
            assert dumped["params"] == {"speed": 1} and type(dumped["params"]) is dict
            NetOperations.switch_off(net, "Move")
            restored = NetJson.restore(NetJson.save(net))
            assert [list(place.tokens) for place in restored.places] == [[1, 2], [3]]
            assert restored.params == {"speed": 1} and restored.switched_off == frozenset({"Move"})
            assert type(restored.params) is ReadOnlyParams and type(restored.switched_off) is frozenset
        finally:
            Templates.forget("Test Edits")


# --- what the engine relies on is fixed when it is built ---------------------------------------


PLACE_FIXED = {"name": "Q", "type": str, "nested": True, "keys": None, "port": False, "group": "Store"}
SUBNET_PLACE_FIXED = {"name": "Other", "subnet": None, "group": "Store"}
NET_FIXED = {
    "places": (), "transitions": (), "real_time_limit": 9.0, "exposed": True, "template": "Other",
    "tie_break": "round_robin", "transition_selector": None,
}
NET_BY_THE_LIBRARY = {"in_flight": {"Move"}, "next_token_id": 99, "last_landed": "Move", "net_id": 99}


class TestFixedAtBuild:

    @pytest.mark.parametrize("field", PLACE_FIXED)
    def test_a_places_declaration(self, field):
        net = inner()
        place = net.place_named("Lobby")
        before = getattr(place, field)
        with pytest.raises(AttributeError, match=f"place 'Lobby' is fixed once built, so '{field}' cannot be set on it: "
                                                 f"build a new place with the change, and a new net with it"):
            setattr(place, field, PLACE_FIXED[field])
        with pytest.raises(AttributeError, match="cannot be deleted from it"):
            delattr(place, field)
        assert getattr(place, field) == before and net.place_named("Lobby") is place

    def test_whether_a_place_s_nets_are_autonomous_is_still_assigned_and_its_group_is_not(self):
        """A group is part of a net's definition, as a transition's is: the net's
        groups and its drawing read it."""
        net = world()
        place = net.place_named("Shelf")
        place.autonomous = False
        assert place.autonomous is False
        for each in (place, net.place_named("Level")):
            with pytest.raises(AttributeError, match="so 'group' cannot be set on it"):
                each.group = "Store"
            assert each.group is None
        assert net.groups == ()

    @pytest.mark.parametrize("field", SUBNET_PLACE_FIXED)
    def test_a_subnet_places_name_and_subnet(self, field):
        net = world()
        level = net.place_named("Level")
        subnet = net.subnet("Level")
        value = inner() if field == "subnet" else SUBNET_PLACE_FIXED[field]
        with pytest.raises(AttributeError, match=f"subnet place 'Level' is fixed once built, so '{field}' cannot be"):
            setattr(level, field, value)
        assert net.subnet("Level") is subnet and level.name == "Level"

    @pytest.mark.parametrize("field", NET_FIXED)
    def test_a_nets_definition(self, field):
        net = inner(template="Test Edits")
        before = getattr(net, field)
        with pytest.raises(AttributeError, match=f"so '{field}' cannot be set on it: build a new net with it, "
                                                 f"NetOperations.build"):
            setattr(net, field, NET_FIXED[field])
        with pytest.raises(AttributeError, match="cannot be deleted from it"):
            delattr(net, field)
        assert getattr(net, field) == before

    @pytest.mark.parametrize("field", NET_BY_THE_LIBRARY)
    def test_what_only_the_library_writes(self, field):
        net = inner()
        before = state(net), getattr(net, field)
        with pytest.raises(AttributeError, match=f"'{field}' cannot be assigned"):
            setattr(net, field, NET_BY_THE_LIBRARY[field])
        with pytest.raises(AttributeError, match=f"'{field}' cannot be deleted"):
            delattr(net, field)
        assert (state(net), getattr(net, field)) == before

    def test_a_nets_places_and_transitions_are_tuples(self):
        net = inner()
        assert type(net.places) is tuple and type(net.transitions) is tuple
        with pytest.raises(AttributeError):
            net.places.append(Place("Spare", int))  # type: ignore[attr-defined]

    def test_record_events_is_the_programs_to_switch(self):
        net = inner()
        net.record_events = False
        NestedNets.put(net, "Lobby", [5])
        assert net.drain_events() == []


# --- a place belongs to one net ---------------------------------------------------------------


class TestAPlaceBelongsToOneNet:

    def test_a_net_built_from_a_place_of_another_is_refused_and_the_other_is_unchanged(self):
        first = inner(template="Test Owner")
        before = state(first)
        with pytest.raises(ValueError, match="place 'Lobby' belongs to net 'Test Owner': a place belongs to one net"):
            NetOperations.build([first.place_named("Lobby")])
        assert state(first) == before

    def test_a_subnet_place_of_another_net_is_refused(self):
        net = world()
        with pytest.raises(ValueError, match="subnet place 'Level' belongs to net"):
            NetOperations.build([net.place_named("Level")])

    def test_a_subnet_that_rests_in_another_net_is_refused(self):
        net = world()
        with pytest.raises(ValueError, match="the subnet of subnet place 'Again'.* is inside net .* already"):
            NetOperations.build([SubnetPlace("Again", net.subnet("Level"))])
        carried = net.place_named("Shelf").tokens[0]
        with pytest.raises(ValueError, match="is inside net"):
            NetOperations.build([SubnetPlace("Again", carried)])

    @pytest.mark.parametrize("copied", [
        lambda place: place.model_copy(), copy.copy, copy.deepcopy,
    ], ids=["model_copy", "copy", "deepcopy"])
    def test_a_copy_of_a_place_belongs_to_no_net(self, copied):
        first = inner()
        again = NetOperations.build([copied(first.place_named("Lobby"))])
        assert again.place_named("Lobby").tokens == [1, 2] and again.place_named("Lobby").token_ids == (1, 2)
        assert first.place_named("Lobby").token_ids == (1, 2)

    def test_a_copy_of_a_net_has_places_of_its_own(self):
        for copied in (copy.deepcopy, lambda net: pickle.loads(pickle.dumps(net))):
            net = copied(inner())
            with pytest.raises(ValueError, match="belongs to net"):
                NetOperations.build([net.place_named("Back")])

    def test_a_net_refused_claims_no_place(self):
        place = Place("P", int, [1])
        with pytest.raises(ValueError, match="Place names must be unique"):
            NetOperations.build([place, Place("P", int)])
        with pytest.raises(ValueError, match="unknown place"):
            NetOperations.build([place, Transition("T", move, inputs=[Arcs.take("x", "Nowhere")])])
        assert NetOperations.build([place]).place_named("P") is place


# --- the engine's writers are private ---------------------------------------------------------


class TestTheEnginesWritersArePrivate:

    @pytest.mark.parametrize("owner, name", [
        ("NetOperations", "add_tokens_to_places"), ("NetOperations", "stage_1_extract_argument_tokens_from_places"),
        ("NetOperations", "put_back_taken"), ("NetOperations", "deposit_and_record"),
        ("NetOperations", "handle_failed_firing"), ("NetOperations", "drop_firing"),
        ("TokenIds", "append"), ("TokenIds", "put_told"), ("TokenIds", "insert"), ("TokenIds", "remove_oldest_told"),
        ("TokenIds", "allocate"), ("TokenIds", "stamps"), ("TokenIds", "seed"),
        ("CarriedWrites", "apply"), ("FiringCounts", "count"), ("FiringCounts", "load"),
        ("HeldTokens", "hold"), ("HeldTokens", "let_go"), ("HeldTokens", "let_go_abandoned"),
        ("NetEvents", "record_launched"), ("NetEvents", "record_landed"), ("NetEvents", "record_failed"),
        ("Firable", "hold"), ("AbandonedFunctions", "let_go"), ("AbandonedFunctions", "sweep"),
        ("AbandonedFunctions", "carry_over"), ("Containment", "note"), ("Containment", "note_all"),
        ("Containment", "note_subnets"),
    ])
    def test_no_public_name_writes_past_the_entry_checks(self, owner, name):
        from petritype.core import net_components
        assert not hasattr(getattr(net_components, owner), name)

    def test_nor_does_the_launch_or_the_landing_of_what_returned(self):
        from petritype.core.firings import Flights
        assert not hasattr(Flights, "launch") and not hasattr(Flights, "land_returned")


# --- removing and replacing one token by its id -----------------------------------------------


class Item(BaseModel):
    name: str
    size: int


def shelf(*items: Item, exposed: bool = True) -> Net:
    return NetOperations.build([
        Place("Shelf", Item, list(items), keys={"size": Key(lambda item: item.size, int)}),
        Place("Out", Item),
        Transition("Look", lambda item: item, inputs=[Arcs.read("item", "Shelf")], outputs=[Arcs.output("o", "Out")]),
    ], record_events=True, exposed=exposed)


class TestRemoveAndReplace:

    def test_remove_takes_one_token_by_its_id_and_tells_removed(self):
        net = inner()
        assert NestedNets.remove(net, "Lobby", 1) == 1
        assert net.place_named("Lobby").tokens == [2] and net.place_named("Lobby").token_ids == (2,)
        assert net.drain_events() == [Removed("Lobby", 1)]

    def test_replace_keeps_the_id_and_the_position_and_tells_mutated(self):
        net = shelf(Item(name="a", size=1), Item(name="b", size=2), Item(name="c", size=3))
        NestedNets.replace(net, "Shelf", 2, Item(name="B", size=20))
        place = net.place_named("Shelf")
        assert [item.name for item in place.tokens] == ["a", "B", "c"] and place.token_ids == (1, 2, 3)
        assert net.drain_events() == [Mutated("Shelf", 2)]

    def test_an_observer_is_told_mutated(self):
        net = shelf(Item(name="a", size=1))
        told = []
        NetOperations.observe(net, lambda event, path, at: told.append((event, list(at.place_named("Shelf").tokens))))
        NestedNets.replace(net, "Shelf", 1, Item(name="A", size=1))
        assert told == [(Mutated("Shelf", 1), [Item(name="A", size=1)])], "told with the net as the change left it"

    def test_a_token_the_place_does_not_hold_is_refused(self):
        net = inner()
        before = state(net)
        with pytest.raises(KeyError, match="holds no token 9"):
            NestedNets.remove(net, "Lobby", 9)
        with pytest.raises(KeyError, match="holds no token 3"):
            NestedNets.replace(net, "Lobby", 3, 7)  # token 3 is Back's
        assert state(net) == before and net.drain_events() == []

    def test_the_new_token_is_checked_as_a_put_checks_one(self):
        net = shelf(Item(name="a", size=1))
        with pytest.raises(TypeError):
            NestedNets.replace(net, "Shelf", 1, "not an item")
        with pytest.raises(KeyFailedError):
            NestedNets.replace(net, "Shelf", 1, Item.model_construct(name="x", size="big"))  # a key of the wrong kind
        assert net.place_named("Shelf").tokens == [Item(name="a", size=1)] and net.drain_events() == []

    def test_an_encapsulated_net_is_written_at_its_ports_alone(self):
        net = inner()
        for act in (lambda: NestedNets.remove(net, "Back", 3), lambda: NestedNets.replace(net, "Back", 3, 4)):
            with pytest.raises(EncapsulatedNetError):
                act()
        NestedNets.replace(net, "Lobby", 1, 10)
        assert net.place_named("Lobby").tokens == [10, 2] and net.place_named("Back").tokens == [3]

    def test_a_token_a_firing_in_flight_reads_stays_until_it_lands(self):
        gate = threading.Event()

        def look(item: Item) -> Item:
            gate.wait(5)
            return item

        net = NetOperations.build([
            Place("Shelf", Item, [Item(name="a", size=1)]), Place("Out", Item),
            Transition("Look", look, inputs=[Arcs.read("item", "Shelf")], outputs=[Arcs.output("o", "Out")]),
        ], exposed=True)
        firing = asyncio.run(NetOperations.fire(net, "Look"))
        for act in (lambda: NestedNets.remove(net, "Shelf", 1), lambda: NestedNets.replace(net, "Shelf", 1, Item(name="b", size=2))):
            with pytest.raises(HeldByFiringError):
                act()
        gate.set()
        asyncio.run(NetOperations.wait(net, [firing]))
        NestedNets.replace(net, "Shelf", 1, Item(name="b", size=2))
        assert NestedNets.remove(net, "Shelf", 1) == Item(name="b", size=2)

    def test_a_transition_function_removes_from_a_net_it_took_as_its_firing_lands_and_replaces_nothing(self):
        def unload(truck: Net) -> Net:
            assert NestedNets.remove(truck, "Lobby", 2) == 2
            assert truck.place_named("Lobby").tokens == [1, 2], "a transition function does not see its own removal"
            return truck

        def repaint(truck: Net) -> Net:
            NestedNets.replace(truck, "Lobby", 1, 5)
            return truck

        for function, lobby in ((unload, [1]), (repaint, [1, 2])):
            net = NetOperations.build([
                Place("Yard", Net, [inner()], nested=True), Place("Done", Net, nested=True),
                Transition("Go", function, inputs=[Arcs.take("truck", "Yard", reaches=[Arcs.reach("Lobby", at_most="any", removes_at_most="any")])],
                           outputs=[Arcs.output("done", "Done")]),
            ])
            firing = asyncio.run(NetOperations.fire(net, "Go", wait=True))
            truck = (net.place_named("Done").tokens or net.place_named("Yard").tokens)[0]
            assert truck.place_named("Lobby").tokens == lobby
            assert firing.outcome is not None and (firing.outcome.error is None) == (function is unload)
