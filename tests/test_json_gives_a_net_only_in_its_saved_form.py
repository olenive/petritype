"""JSON gives a net in its saved form alone (PROTOCOL.md §12.5): anything else in its place, no
object at all or the fields a ``Net`` is built with in Python, does not decode, wherever a request
or a saved form gives it. The net it was given to is as it was."""

import asyncio
from typing import Any, Iterator, Optional

import pytest
from pydantic import BaseModel, ValidationError

from petritype import Net, NetOperations, Place, TypeMismatchError, petri_net
from petritype.core.serialisation import JsonForm, NetJson, Templates
from tests.test_a_token_s_keys_are_worked_out_as_it_lands import Wire

NO_SAVED_NETS = [
    "x", 5, 1.5, True, None, [], ["x"], {}, {"places": 5}, {"places": "ab"}, {"places": [5], "transitions": []},
    {"places": [], "transitions": []}, {"places": [], "transitions": 5},
]


class Bus(BaseModel):
    cabin: Net

    def __petritype_nets__(self) -> dict[str, Net]:
        return {"cabin": self.cabin}


def cabin() -> Net:
    return NetOperations.build([Place("Seats", str, ["Ada"])], exposed=True)


@pytest.fixture(autouse=True)
def the_template() -> Iterator[None]:
    Templates.register("Cabin of a bus", cabin)
    yield
    Templates.forget("Cabin of a bus")


def garage() -> Net:
    return NetOperations.build([
        Place("Cabins", Net, nested=True, stepping="passive"), Place("Buses", Bus, nested=True, stepping="passive"),
    ], exposed=True)


def given(place: str, net: Any) -> Any:
    """The token of ``place`` that carries what is given as ``net``."""
    return net if place == "Cabins" else {"cabin": net}


@pytest.mark.parametrize("place", ["Cabins", "Buses"])
@pytest.mark.parametrize("no_net", NO_SAVED_NETS, ids=repr)
def test_an_inject_of_what_is_no_saved_net_is_an_invalid_token(place, no_net):
    async def go() -> None:
        wire = Wire(petri_net(name="garage")(garage))
        await wire.send("load", {"net": "garage"})
        error = (await wire.answer("inject", {"place": place, "token": given(place, no_net)}))["error"]
        assert error["code"] == "invalid_token"
        assert error["message"].startswith(f"an inject at place '{place}' is refused: ")
        assert "a saved net names the template that rebuilds it" in error["message"]
        assert (await wire.answer("get_place_tokens", {"place": place}))["result"]["tokens"] == []
        saved = NetJson.save(Templates.build("Cabin of a bus"))
        assert "result" in await wire.answer("inject", {"place": place, "token": given(place, saved)})

    asyncio.run(go())


@pytest.mark.parametrize("no_net", ["x", 5, {"places": 5}, {"places": [], "transitions": []}], ids=repr)
def test_a_load_whose_parameter_is_no_saved_net_has_invalid_params(no_net):
    @petri_net(name="garage")
    def factory(first: Optional[Bus] = None) -> Net:
        return garage()

    async def go() -> None:
        error = (await Wire(factory).answer("load", {"net": "garage", "params": {"first": {"cabin": no_net}}}))["error"]
        assert error["code"] == "invalid_params" and error["message"].startswith("parameter 'first' ")

    asyncio.run(go())


@pytest.mark.parametrize("place", ["Cabins", "Buses"])
@pytest.mark.parametrize("no_net", NO_SAVED_NETS, ids=repr)
def test_a_load_of_a_marking_that_gives_no_saved_net_is_refused(place, no_net):
    net = garage()
    with pytest.raises(TypeMismatchError, match="a saved net names the template that rebuilds it"):
        NetJson.import_marking(net, {place: [given(place, no_net)]})
    assert net.place_named(place).tokens == []


def test_a_form_that_names_its_template_and_no_marking_tells_what_it_leaves_out():
    with pytest.raises(ValueError, match="the saved net leaves out 'marking', 'params', 'switched_on'"):
        JsonForm.decode(Net, {"template": "Cabin of a bus"})


class Tram(Net):
    pass


@pytest.mark.parametrize("no_net", ["x", b"x", 5, 1.5, True, None, [], ["x"], object()], ids=lambda given: type(given).__name__)
def test_python_that_gives_no_net_no_saved_form_and_no_fields_is_a_validation_error(no_net):
    with pytest.raises(ValidationError, match="a saved net names the template that rebuilds it"):
        Net.model_validate(no_net)
    with pytest.raises(ValidationError, match="a saved net names the template that rebuilds it") as refused:
        Bus(cabin=no_net)
    assert [error["loc"] for error in refused.value.errors()] == [("cabin",)]


def test_a_net_is_taken_as_it_is_but_not_for_a_net_of_another_class():
    net = cabin()
    assert Net.model_validate(net) is net and Bus(cabin=net).cabin is net
    tram = Tram(places=[], transitions=[])
    assert Net.model_validate(tram) is tram
    with pytest.raises(ValidationError):
        Tram.model_validate(net)
