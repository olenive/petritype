"""A net a firing holds through a token it took is reached by its ``nested_id`` between
the firing's tries too, as while the firing is reserved or in flight (PROTOCOL.md §12.1,
§12.3): a read is answered, naming the holder ``between_tries``, a change is refused
``held_by_firing``, and the net's version goes on across the wait. It was ``unknown_net``
until the next try launched, and its version began again at 0."""

import datetime

import pytest

from petritype import (
    Arcs, ManualTime, Net, NetOperations, PassOn, Place, SubnetPlace, Timings, Transition, petri_net,
)
from tests.test_a_run_until_an_instant_ends_alike_on_either_clock import MOVING, NINE
from tests.test_runner_owner import Harness, methods, result

pytestmark = pytest.mark.asyncio


class Quay:
    """``Yards -(Move)-> Moved``: a yard, a net with ``Bays``, a place holding a bay,
    and the subnet ``Office``. ``Move`` declines its first try, its second due 5 s
    later, and passes the yard on. With ``inside``, all of it in the subnet ``Port``."""

    def __init__(self, inside: bool = False) -> None:
        self.calls: list[str] = []
        self.bay = NetOperations.build([Place("Crates", int, [1, 2])], exposed=True)
        self.office = NetOperations.build([Place("Papers", int, [3])], exposed=True)
        self.yard = NetOperations.build(
            [Place("Bays", Net, [self.bay], nested=True), Place("Gate", int), SubnetPlace("Office", self.office)],
            exposed=True,
        )

        def move(yard: Net) -> PassOn[Net]:
            self.calls.append("Move")
            if len(self.calls) == 1:
                raise RuntimeError("the crane jammed")
            return PassOn(yard)

        @petri_net(name="quay")
        def build() -> Net:
            own = NetOperations.build([
                Place("Yards", Net, [self.yard], nested=True), Place("Moved", Net, nested=True),
                Transition("Move", move, inputs=[Arcs.take("yard", "Yards")],
                           outputs=[Arcs.output("yard", "Moved", passes_on="yard")], inline=True, tries=2,
                           wait_between_tries=Timings.after(datetime.timedelta(seconds=5))),
            ], exposed=True)
            return NetOperations.build([SubnetPlace("Port", own)], exposed=True) if inside else own

        self.h = Harness(build, real_time=ManualTime(NINE))

    async def loaded(self) -> None:
        lines = await self.h.send("load", {"net": "quay", "params": {}, "threads": 4, "clock": MOVING}, land=False)
        assert "result" in lines[-1], lines

    async def state(self, net: Net) -> dict:
        return result(await self.h.send("get_state", {"nested_id": str(net.net_id)}, land=False))


def code(lines: list[dict]) -> str:
    return lines[-1]["error"]["code"]


@pytest.mark.parametrize("inside", [False, True], ids=["in the loaded net", "in a net inside"])
async def test_every_net_the_token_carries_is_read_and_no_change_to_it_is_taken(inside: bool):
    quay = Quay(inside)
    h = quay.h
    await quay.loaded()
    assert "try_failed" in str(await h.send("fire", land=False))
    yard = await quay.state(quay.yard)
    [holder] = yard["held_by"]
    assert (holder["firing"], holder["transition"], holder["between_tries"]) == (1, "Move", True)
    port = [{"place": "Port"}] if inside else []
    assert yard["path"] == [*port, {"place": "Yards", "token": "1", "net": ""}], "where its token was taken from"
    assert (await quay.state(quay.bay))["marking"]["places"]["Crates"]["count"] == 2
    assert (await quay.state(quay.office))["marking"]["places"]["Papers"]["count"] == 1
    for net, place in ((quay.yard, "Gate"), (quay.bay, "Crates"), (quay.office, "Papers")):
        lines = await h.send("inject", {"nested_id": str(net.net_id), "place": place, "token": 5}, land=False)
        assert code(lines) == "held_by_firing", lines
    [launch] = h.pending
    launch.coroutine.close()


async def test_its_version_and_its_state_go_on_across_the_wait():
    """The yard's lines, one ``held`` at each change of who holds it, count its version
    on from the launch to the landing."""
    quay = Quay()
    h = quay.h
    await quay.loaded()
    before = (await quay.state(quay.yard))["marking_version"]
    lines = await h.send("fire", {"transition": "Move"}, land=False)
    after_try = (await quay.state(quay.yard))["marking_version"]
    h.real_time.move_on(datetime.timedelta(seconds=5))
    lines += await h.land(again=False)
    for launch in h.pending:
        launch.coroutine.close()
    assert "landed" in methods(lines)
    versions = [
        line["params"]["event"]["params"]["marking_version"] for line in lines
        if line.get("method") == "nested" and line["params"]["event"]["method"] == "held"
    ]
    assert len(versions) >= 2 and versions == list(range(before + 1, before + 1 + len(versions)))
    assert before < after_try <= versions[-1]
    assert (await quay.state(quay.yard))["marking_version"] == versions[-1]
