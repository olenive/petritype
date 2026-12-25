"""A ``Net`` given what is no place where its places go, or no transition where its transitions go,
is refused with pydantic's ``ValidationError``, in the library's words, which name what was given."""

import re

import pytest
from pydantic import BaseModel, ValidationError

from petritype import Net, NetOperations, Place, SubnetPlace, Transition


class Depot(BaseModel):
    yard: Net


def seats() -> Place:
    return Place("Seats", str)


def drive() -> Transition:
    return Transition("Drive", lambda: None)


KINDS = "places, quantitative places and subnet places"


@pytest.mark.parametrize("given, said", [
    (lambda: {"places": 5}, f"a net's places are a sequence of {KINDS}, not 5"),
    (lambda: {"places": None, "transitions": []}, f"a net's places are a sequence of {KINDS}, not None"),
    (lambda: {"places": "Seats", "transitions": []}, f"a net's places are a sequence of {KINDS}, not 'Seats'"),
    (lambda: {"places": {"Seats": seats()}, "transitions": []}, f"a net's places are a sequence of {KINDS}, not {{"),
    (lambda: {"places": [], "transitions": 5}, "a net's transitions are a sequence of transitions, not 5"),
    (lambda: {"places": [5], "transitions": []}, f"a net's places are {KINDS}, not 5, given at position 0"),
    (lambda: {"places": [seats(), {"name": "A"}], "transitions": []},
     f"a net's places are {KINDS}, not {{'name': 'A'}}, given at position 1"),
    (lambda: {"places": [Place], "transitions": []}, f"a net's places are {KINDS}, not <class "),
    (lambda: {"places": [seats()], "transitions": ["Drive"]},
     "a net's transitions are transitions, not 'Drive', given at position 0"),
    (lambda: {"places": [drive()], "transitions": []}, f"a net's places are {KINDS}, not Transition("),
    (lambda: {"places": [], "transitions": [seats()]}, "a net's transitions are transitions, not Place("),
], ids=[
    "a number", "None", "a text", "a dict", "a number for the transitions", "a number among them", "a dict among them",
    "a class", "a name among the transitions", "a transition among the places", "a place among the transitions",
])
def test_it_is_a_validation_error_that_names_what_was_given(given, said):
    for build in (lambda: Net(**given()), lambda: Net.model_validate(given()), lambda: Depot(yard=given())):
        with pytest.raises(ValidationError, match=re.escape(said)):
            build()


def test_what_leaves_one_out_is_told_as_before():
    with pytest.raises(ValidationError, match="Field required"):
        Net(places=[seats()])


def test_places_and_transitions_in_any_sequence_build_a_net():
    subnet = NetOperations.build([seats()])
    for sequence in (list, tuple):
        net = Net(places=sequence([seats()]), transitions=sequence([drive()]))
        assert [node.name for node in (*net.places, *net.transitions)] == ["Seats", "Drive"]
    assert Net(places=[SubnetPlace("Yard", subnet)], transitions=()).subnet("Yard") is subnet
