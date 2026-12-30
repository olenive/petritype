"""Nets as tokens: saving and loading markings, templates, the JSON form of a
nested token, and duplicating.

The acceptance net is the transit example: saving, loading, continuing and
comparing markings is pinned here through JSON text, saving while the bus is in
transit and again once every passenger has arrived, and continuing by plain
stepping.
"""

import asyncio
import json
import sys
from copy import deepcopy
from pathlib import Path

import pytest
from pydantic import BaseModel

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from examples.tokens_as_nets.transit import PASSENGERS, Vehicle, build_cabin, build_city, journey, step  # noqa: E402
from petritype.core.events import Resynced  # noqa: E402
from petritype.core.net_components import (  # noqa: E402
    Arcs,
    Net,
    NetOperations,
    Transition,
    Place,
    NestedNets,
)
from petritype.core.serialisation import JsonForm, NetJson, Templates  # noqa: E402
from petritype.runner.translate import Serializable  # noqa: E402
from firing_helpers import fire_and_land
from saved_form_helpers import saved_form


def run(coroutine):
    return asyncio.run(coroutine)


def tokens(net, place):
    return list(net.place_named(place).tokens)


class Parcel(BaseModel):
    id: int
    deferrals: int = 0


def sort(parcel: Parcel) -> Parcel:
    return parcel


def build_parcels(seed=(1, 2, 3), template=None) -> Net:
    return NetOperations.build([
        Place("Receiving", Parcel, [Parcel(id=i) for i in seed]),
        Transition("Sort", sort, inputs=[Arcs.take("parcel", "Receiving")], outputs=[Arcs.output("sorted", "Sorted")]),
        Place("Sorted", Parcel),
    ], params={"limit": 3}, template=template, record_events=True)


# --- export and import a marking -------------------------------------------------------------


class TestMarkingRoundTrip:

    def test_a_plain_net_round_trips_through_json_text(self):
        net = build_parcels()
        run(fire_and_land(net, times=1))
        text = json.dumps(net.export_marking())
        assert json.loads(text) == {
            "Receiving": [{"id": 2, "deferrals": 0}, {"id": 3, "deferrals": 0}],
            "Sorted": [{"id": 1, "deferrals": 0}],
        }
        other = build_parcels(seed=())
        other.import_marking(json.loads(text))
        assert tokens(other, "Receiving") == [Parcel(id=2), Parcel(id=3)]
        assert tokens(other, "Sorted") == [Parcel(id=1)]
        run(fire_and_land(other, times=None))
        assert [p.id for p in tokens(other, "Sorted")] == [1, 2, 3]

    def test_ids_are_fresh_and_each_place_records_resynced(self):
        net = build_parcels()
        net.drain_events()
        net.import_marking({"Sorted": [{"id": 9}]})
        assert net.place_named("Receiving").token_ids == ()
        assert net.place_named("Sorted").token_ids == (4,)
        assert net.drain_events() == [Resynced("Receiving"), Resynced("Sorted")]

    def test_a_missing_place_loads_empty_and_an_unknown_one_is_an_error(self):
        net = build_parcels()
        with pytest.raises(KeyError, match="no place 'Loading Bay'"):
            net.import_marking({"Loading Bay": []})
        assert [p.id for p in tokens(net, "Receiving")] == [1, 2, 3], "nothing changed"
        net.import_marking({})
        assert tokens(net, "Receiving") == [] and tokens(net, "Sorted") == []

    def test_decoding_is_strict_and_checked_before_anything_changes(self):
        net = build_parcels()
        with pytest.raises(ValueError, match="does not decode"):
            net.import_marking({"Receiving": [{"id": "9"}]})
        assert [p.id for p in tokens(net, "Receiving")] == [1, 2, 3]
        with pytest.raises(ValueError, match="must be a list"):
            net.import_marking({"Receiving": {"id": 9}})

    def test_a_place_without_a_json_form_cannot_be_saved(self):
        net = NetOperations.build([Place("Things", object, [object()])])
        with pytest.raises(TypeError, match="'Things'.*no JSON form"):
            net.export_marking()

    def test_a_scalar_place_round_trips(self):
        net = NetOperations.build([Place("Names", str, ["Ada", "Bram"])])
        marking = net.export_marking()
        assert marking == {"Names": ["Ada", "Bram"]}
        net.import_marking({"Names": ["Cato"]})
        assert tokens(net, "Names") == ["Cato"]
        with pytest.raises(ValueError):
            net.import_marking({"Names": [1]})


# --- templates -------------------------------------------------------------------------------


class TestTemplates:

    def test_a_registered_template_stamps_its_name_and_rebuilds(self):
        try:
            factory = Templates.register("Parcels", build_parcels)
            assert factory().template == "Parcels"
            assert Templates.build("Parcels").template == "Parcels"
            assert "Parcels" in Templates.names()
        finally:
            Templates.forget("Parcels")
        with pytest.raises(LookupError, match="no template named 'Parcels'"):
            Templates.build("Parcels")

    def test_the_example_templates_are_registered(self):
        assert {"Cabin", "Deck", "Pod"} <= set(Templates.names())
        assert build_cabin().template == "Cabin"
        assert Templates.build("Deck").template == "Deck"

    def test_a_template_must_build_a_net(self):
        try:
            Templates.register("Broken", lambda: 42)
            with pytest.raises(TypeError, match="built int"):
                Templates.build("Broken")
        finally:
            Templates.forget("Broken")


# --- the saved form of a net and of a nested token -------------------------------------------


class TestSavedForm:

    def test_save_and_restore_a_net(self):
        cabin = build_cabin()
        NestedNets.put(cabin, "Door", ["Ada", "Bram"])
        NestedNets.set_param(cabin, "seats", 3)
        NetOperations.switch_off(cabin, "Stand")
        saved = NetJson.save(cabin)
        assert saved == {
            "template": "Cabin",
            "marking": {"Door": ["Ada", "Bram"], "Seats": [], "Standing": [], "Announcements": [],
                        "Doors Open": ["Front"], "Doors Closed": [], "Departure Signal": []},
            "params": {"seats": 3, "capacity": 6},
            "built_with": {"seats": 2, "capacity": 6},
            "switched_on": {"Sit": True, "Stand": False, "Go To Door": True, "Go To Door From Standing": True,
                        "Close Doors": True, "Clear Announcement": True},
            "autonomous": {},
            "counts": {},
            "highest_firing": 0,
        }
        restored = NetJson.restore(json.loads(json.dumps(saved)))
        assert restored is not cabin and restored.net_id != cabin.net_id
        assert NetJson.save(restored) == saved
        assert restored.switched_off == {"Stand"}
        run(fire_and_land(restored, times=None))
        assert tokens(restored, "Seats") == ["Ada", "Bram"], "a switched-off Stand is not enabled"

    def test_load_into_checks_everything_first(self):
        cabin = build_cabin()
        with pytest.raises(KeyError, match="no parameter 'speed'"):
            NetJson.load_into(cabin, saved_form(cabin, {}, params={"speed": 1}))
        with pytest.raises(KeyError, match="no transition 'Fly'"):
            NetJson.load_into(cabin, saved_form(cabin, {}, switched_on={"Fly": True}))
        with pytest.raises(ValueError, match="saved net is a 'Deck'"):
            NetJson.load_into(cabin, {**saved_form(cabin, {}), "template": "Deck"})
        with pytest.raises(KeyError, match="no key 'extra'"):
            NetJson.load_into(cabin, saved_form(cabin, {}, extra=1))
        assert cabin.params == {"seats": 2, "capacity": 6}

    def test_restore_needs_a_template(self):
        with pytest.raises(LookupError, match="names the template"):
            NetJson.restore({"marking": {}})
        with pytest.raises(LookupError, match="no template named 'Zeppelin'"):
            NetJson.restore({"template": "Zeppelin", "marking": {}})

    def test_load_into_deep_copies_mutable_params(self):
        net = NetOperations.build(
            [Place("In", int, [1])],
            params={"tags": ["initial"], "config": {"nested": [1, 2]}},
        )
        saved_params = {"tags": ["loaded"], "config": {"nested": [3, 4]}}
        saved = {"marking": {"In": [1]}, "params": saved_params, "switched_on": {}, "autonomous": {}}
        NetJson.load_into(net, saved)

        # Mutate the input dictionary and its nested containers after load_into.
        saved_params["tags"].append("mutated")
        saved_params["config"]["nested"].append(99)
        saved_params["config"]["extra"] = True

        assert net.params == {"tags": ["loaded"], "config": {"nested": [3, 4]}}

    def test_restore_deep_copies_mutable_params(self):
        @Templates.template("Inbox With Mutable Params")
        def make_net() -> Net:
            return NetOperations.build(
                [Place("In", int)],
                params={"items": [], "meta": {"k": "v"}},
            )

        try:
            saved = {
                "template": "Inbox With Mutable Params",
                "marking": {"In": [7]},
                "params": {"items": ["a"], "meta": {"k": "loaded"}},
                "built_with": {"items": [], "meta": {"k": "v"}},
                "switched_on": {},
                "autonomous": {},
            }
            restored = NetJson.restore(saved)
            saved["params"]["items"].append("b")
            saved["params"]["meta"]["k"] = "mutated"
            assert restored.params == {"items": ["a"], "meta": {"k": "loaded"}}
        finally:
            Templates.forget("Inbox With Mutable Params")

    def test_a_net_dumps_as_its_saved_form_in_json_mode_only(self):
        cabin = build_cabin()
        assert json.loads(cabin.model_dump_json()) == NetJson.save(cabin)
        assert cabin.model_dump(mode="json") == NetJson.save(cabin)
        assert "places" in cabin.model_dump()

    def test_a_nested_token_has_the_json_form_of_the_design(self):
        city = build_city()
        assert run(step(city)) == "Board Depot", "Ada boards, by the encapsulated city's own route into the cabin"
        bus = tokens(city, "Depot")[0]
        assert JsonForm.encode(bus) == {
            "name": "Bus 1", "kind": "Bus", "destination": None,
            "cabin": {
                "template": "Cabin",
                "marking": {"Door": ["Ada"], "Seats": [], "Standing": [], "Announcements": [],
                            "Doors Open": ["Front"], "Doors Closed": [], "Departure Signal": []},
                "params": {"seats": 2, "capacity": 6},
                "switched_on": {"Sit": True, "Stand": True, "Go To Door": True, "Go To Door From Standing": True,
                            "Close Doors": True, "Clear Announcement": True},
                "autonomous": {},
                "counts": {},
                "highest_firing": 0,
            },
        }
        assert Serializable.place_type(Vehicle) and Serializable.place_type(Net)

    def test_a_nested_token_decodes_strictly_and_rebuilds_its_net(self):
        saved = {"name": "Bus 2", "kind": "Bus", "destination": "Central",
                 "cabin": saved_form(build_cabin(), {"Seats": ["Ada"]}, params={"seats": 3}, switched_on={"Sit": False})}
        bus = JsonForm.decode(Vehicle, saved)
        assert bus.name == "Bus 2" and bus.destination == "Central"
        assert bus.cabin.template == "Cabin" and tokens(bus.cabin, "Seats") == ["Ada"]
        assert bus.cabin.params == {"seats": 3, "capacity": 6}
        assert bus.cabin.switched_off == {"Sit"}
        with pytest.raises(ValueError, match="not a saved net"):
            JsonForm.decode(Vehicle, {**saved, "cabin": {"template": "Zeppelin", "marking": {}}})
        with pytest.raises(ValueError, match="a token of 'Seats' does not decode"):
            JsonForm.decode(Vehicle, {**saved, "cabin": saved_form(build_cabin(), {"Seats": [1]})})

    def test_a_net_validates_from_its_saved_form(self):
        cabin = Net.model_validate(saved_form(Templates.build("Pod"), {"Door": ["Ada"]}))
        assert cabin.template == "Pod" and tokens(cabin, "Door") == ["Ada"]


# --- save, load, continue: the transit example -------------------------------------------------


async def to_departure(city):
    """Fires of the engine's own choice until the bus has left the depot: boarding, settling, the
    doors closing and ``Depart Depot``, ten firings from the seed."""
    while await step(city) != "Depart Depot":
        pass


def saved_through_text(city) -> dict:
    return json.loads(json.dumps(NetJson.save(city)))


class TestSaveAndLoadTheCity:

    def test_step_six(self):
        straight = build_city()
        run(to_departure(straight))
        in_transit = saved_through_text(straight)
        bus_in_transit = in_transit["marking"]["In Transit"][0]
        assert bus_in_transit["destination"] == "Central"
        assert bus_in_transit["cabin"]["marking"] == {
            "Door": [], "Seats": ["Ada", "Bram"], "Standing": ["Cato"], "Announcements": [],
            "Doors Open": [], "Doors Closed": ["Front"], "Departure Signal": [],
        }
        assert bus_in_transit["cabin"]["params"] == {"seats": 2, "capacity": 6}
        assert in_transit["params"] == {"destination": None}

        loaded = NetJson.load_into(build_city(), in_transit)
        assert NetJson.save(loaded) == in_transit
        run(journey(straight))
        run(journey(loaded))
        assert NetJson.save(loaded) == NetJson.save(straight), "inner and outer markings equal after continuing"
        assert tokens(loaded, "Arrived") == list(PASSENGERS)
        assert [[vehicle.name for vehicle in tokens(loaded, place)] for place in ("Airport", "In Transit")] == [
            ["Ferry 1"], ["Bus 1"],
        ]

        arrived = saved_through_text(straight)
        loaded_again = NetJson.load_into(build_city(), arrived)
        assert NetJson.save(loaded_again) == arrived
        [ferry] = tokens(loaded_again, "Airport")
        assert ferry.cabin.template == "Deck" and ferry.cabin.net_id != tokens(straight, "Airport")[0].cabin.net_id
        assert tokens(ferry.cabin, "Doors Open") == ["Bow", "Stern"], "the door tokens are saved with the cabin"
        assert tokens(ferry.cabin, "Announcements") == ["Arrived at Airport"]

    def test_the_outer_marking_alone_round_trips_too(self):
        city = build_city()
        run(to_departure(city))
        marking = json.loads(json.dumps(city.export_marking()))
        other = build_city()
        other.import_marking(marking)
        assert other.export_marking() == marking
        assert [v.name for v in tokens(other, "In Transit")] == ["Bus 1"]


# --- duplicating ------------------------------------------------------------------------------


class TestDuplicate:

    def test_a_duplicate_is_a_new_net_with_the_same_marking(self):
        city = build_city()
        assert run(step(city)) == "Board Depot", "Ada boards, by the encapsulated city's own route into the cabin"
        bus = tokens(city, "Depot")[0]
        duplicate = NestedNets.duplicate(bus)
        assert duplicate is not bus and duplicate.cabin is not bus.cabin
        assert duplicate.cabin.net_id != bus.cabin.net_id
        assert NetJson.save(duplicate.cabin) == NetJson.save(bus.cabin)
        run(fire_and_land(duplicate.cabin, times=None))
        assert tokens(duplicate.cabin, "Seats") == ["Ada"] and tokens(bus.cabin, "Door") == ["Ada"]

    def test_every_deep_copy_of_a_net_is_a_new_net(self):
        cabin = build_cabin()
        copy = deepcopy(cabin)
        assert copy.net_id != cabin.net_id and copy.template == cabin.template
