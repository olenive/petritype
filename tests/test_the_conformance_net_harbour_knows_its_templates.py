"""The conformance net ``harbour`` registers its templates, ``Ship`` and ``Hold``, by name, as
its twins in the other libraries do: a saved net of either is read, and one restored holds
what was saved. A subnet is loaded into the one its ship's template builds, so a saved ship
alone does not show that ``Hold`` is registered: a saved hold is tried as a token too."""

import asyncio

import pytest

from petritype import NetOperations
from petritype.core.net_components import Net
from petritype.core.serialisation import NetJson
from petritype.runner.owner import Owner
from petritype.runner.registry import Registry
from tests.protocol_nets.harbour import harbour


def a_ship() -> Net:
    """The ship at the quay once ``Stow`` has moved its crate into its hold, whose ``Settle``
    is switched off."""
    [ship] = harbour().place("Quay").tokens
    asyncio.run(NetOperations.fire(ship, "Stow", wait=True))
    NetOperations.switch_off(hold_of(ship), "Settle")
    return ship


def hold_of(ship: Net) -> Net:
    return ship.subnet("Hold")


@pytest.mark.parametrize("template", ["Ship", "Hold"])
def test_a_saved_net_of_either_template_is_read_as_a_token(template):
    """``Quay`` is no port, so an ``inject`` there is refused; were the token not read, the
    refusal would tell ``invalid_token`` too."""
    ship = a_ship()
    saved = NetJson.save(ship if template == "Ship" else hold_of(ship))
    assert saved["template"] == template

    async def injected() -> dict:
        owner = Owner(Registry.from_factories([harbour]))
        await owner.handle({"id": "1", "method": "load", "params": {"net": "harbour"}})
        out = await owner.handle({"id": "2", "method": "inject", "params": {"place": "Quay", "token": saved}})
        return out.lines[-1]["error"]

    error = asyncio.run(injected())
    assert error["code"] == "encapsulated_net" and "also" not in error.get("data", {}), error


@pytest.mark.parametrize("template", ["Ship", "Hold"])
def test_a_saved_net_of_either_template_is_restored_as_it_was(template):
    ship = a_ship()
    saved = NetJson.save(ship if template == "Ship" else hold_of(ship))
    restored = NetJson.restore(saved)
    hold = hold_of(restored) if template == "Ship" else restored
    assert hold.place("Hatch").tokens == ["Crate"] and hold.place("Bay").tokens == []
    assert set(hold.switched_off) == {"Settle"}
    assert NetJson.save(restored) == saved
