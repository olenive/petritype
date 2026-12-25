"""A net a token carries is saved within the token and restored through its template, so a
net comes back as it was or not at all (rules/from-outside.md 10): a save of a net one of
whose tokens carries a net that no template built, at any depth, is refused, since no
restore could build it. A refused save tells every reason, as a refused load does."""

import asyncio

import pytest
from pydantic import BaseModel, ConfigDict

from petritype import Arcs, Net, NetJson, NetOperations, Place, SubnetPlace, Templates, Transition

UNBUILT = "the net was not built from a template, so it cannot be rebuilt"


class Bus(BaseModel):
    model_config = ConfigDict(arbitrary_types_allowed=True)

    name: str
    cabin: Net

    def __petritype_nets__(self) -> dict[str, Net]:
        return {"cabin": self.cabin}


class Crate(BaseModel):
    """Holds a net the library is not told of: its place is not declared ``nested``."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    inside: Net


def cabin() -> Net:
    return NetOperations.build([Place("Seats", str, ["Ada"])])


def drive(bus: Bus) -> None:
    return None


def depot(*buses: Bus) -> Net:
    return NetOperations.build([
        Place("Depot", Bus, list(buses), nested=True),
        Transition("Drive", drive, inputs=[Arcs.take("bus", "Depot")], waits_for_launch=True, inline=True),
    ])


@pytest.fixture
def templates():
    Templates.register("Unbuilt Cabin", cabin)
    Templates.register("Unbuilt Depot", lambda: depot(Bus(name="1", cabin=cabin())))
    yield
    for name in ("Unbuilt Cabin", "Unbuilt Depot"):
        Templates.forget(name)


SAVES = {
    "save": NetJson.save, "export_marking": NetJson.export_marking,
    "model_dump_json": lambda net: net.model_dump_json(), "model_dump": lambda net: net.model_dump(mode="json"),
}


@pytest.mark.parametrize("save", SAVES.values(), ids=SAVES)
def test_a_carried_net_no_template_built_refuses_the_save(save):
    with pytest.raises(ValueError) as refused:
        save(depot(Bus(name="1", cabin=cabin())))
    assert f"token 1 of 'Depot' will not encode as JSON: {UNBUILT}" in str(refused.value)


def test_the_refusal_keeps_its_cause():
    with pytest.raises(ValueError) as refused:
        NetJson.save(depot(Bus(name="1", cabin=cabin())))
    assert str(refused.value) == f"token 1 of 'Depot' will not encode as JSON: {UNBUILT}"
    assert str(refused.value.__cause__) == UNBUILT


@pytest.mark.parametrize("kind, token", [(Net, cabin), (Crate, lambda: Crate(inside=cabin()))], ids=["a net", "a crate"])
def test_so_does_a_token_that_is_a_net_and_one_whose_net_the_library_is_not_told_of(kind, token):
    nested = kind is Net
    with pytest.raises(ValueError, match=f"^token 1 of 'Yard' will not encode as JSON: {UNBUILT}$"):
        NetJson.save(NetOperations.build([Place("Yard", kind, [token()], nested=nested)]))


def test_so_does_one_a_firing_has_taken():
    net = depot(Bus(name="1", cabin=cabin()))
    asyncio.run(NetOperations.fire(net, "Drive"))
    assert not net.place("Depot").tokens
    with pytest.raises(ValueError, match=f"^token 1 of 'Depot' will not encode as JSON: {UNBUILT}$"):
        NetJson.save(net)


def test_so_does_one_deeper(templates):
    """In a net, built from a template, that a token carries, and in a subnet."""
    carrying = NetOperations.build([Place("Yard", Net, [Templates.build("Unbuilt Depot")], nested=True)])
    around = NetOperations.build([SubnetPlace("Yard", Templates.build("Unbuilt Depot"))])
    for net in (carrying, around):
        with pytest.raises(ValueError, match=f"token 1 of 'Depot' will not encode as JSON: {UNBUILT}$"):
            NetJson.save(net)


def test_a_refused_save_tells_every_reason(templates):
    """In the order of the places and of their tokens: the first raised, each other after it,
    one in a subnet naming its subnet place."""
    net = NetOperations.build([
        Place("Depot", Bus, [
            Bus(name="1", cabin=cabin()), Bus(name="2", cabin=Templates.build("Unbuilt Cabin")), Bus(name="3", cabin=cabin()),
        ], nested=True),
        SubnetPlace("Yard", Templates.build("Unbuilt Depot")),
    ])
    subnetless = NetOperations.build([SubnetPlace("Shed", cabin()), Place("Speed", float, [float("nan")])])
    with pytest.raises(ValueError) as refused:
        NetJson.save(net)
    assert str(refused.value) == (
        f"token 1 of 'Depot' will not encode as JSON: {UNBUILT}; also, token 3 of 'Depot' will not encode as JSON: {UNBUILT}; "
        f"also, in subnet place 'Yard': token 1 of 'Depot' will not encode as JSON: {UNBUILT}"
    )
    with pytest.raises(TypeError) as refused_too:
        NetJson.save(subnetless)
    assert str(refused_too.value) == (
        "subnet place 'Shed' holds a net built without a template, so the net cannot be saved; also, token 1 of 'Speed' "
        "will not encode as JSON: Out of range float values are not JSON compliant: nan"
    )


def test_past_three_reasons_a_refused_save_says_how_many_more():
    with pytest.raises(ValueError) as refused:
        NetJson.save(depot(*(Bus(name=str(number), cabin=cabin()) for number in range(5))))
    said = str(refused.value)
    assert said.count(UNBUILT) == 3 and said.endswith(f"token 3 of 'Depot' will not encode as JSON: {UNBUILT}, and 2 more")


def test_a_net_whose_carried_nets_templates_built_comes_back(templates):
    net = depot(Bus(name="2", cabin=Templates.build("Unbuilt Cabin")))
    back = depot()
    NetJson.load_into(back, NetJson.save(net))
    assert back.place("Depot").tokens[0].cabin.place("Seats").tokens == ["Ada"]


def test_a_net_no_template_built_is_itself_still_saved():
    """It is loaded into a net built the same way (``NetJson.load_into``)."""
    net, saved = cabin(), NetJson.save(cabin())
    assert "template" not in saved and saved == cabin().model_dump(mode="json")
    NetJson.load_into(net, saved)
    assert net.place("Seats").tokens == ["Ada"]
