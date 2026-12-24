"""A ``reset`` and a ``load`` end what is under way in the net they replace, which changes
the nets its tokens carry. A key that fails there is told once, before ``reloaded``: by a
``key_failed`` notification, its ``data`` naming the innermost, or by the answer that
waited for the firing whose end it was. The request itself is done, and says so
(PROTOCOL.md §6.3, §13.1).

The net's ``Docks`` holds a dock whose ``Bays`` holds a bay, both places keyed. ``Pack``, in
the bay, is reserved, or in flight, an answer waiting for it."""

import asyncio

import pytest

from petritype import Arcs, Key, Net, NetOperations, Place, Transition, petri_net
from petritype.runner.translate import Paths
from tests.test_runner_owner import AT_REST, Harness, methods, note

pytestmark = [pytest.mark.asyncio, pytest.mark.counts_calls]

METHODS = pytest.mark.parametrize("method, params", [("reset", {}), ("load", {"net": "docks"})], ids=["reset", "load"])


class Docks:
    """The factory of the net, ``net`` the first it built: ``fails`` the places whose keys
    fail there, ``asked`` those asked."""

    def __init__(self, waits: bool = True) -> None:
        self.waits = waits
        self.fails: set[str] = set()
        self.asked: list[str] = []
        self.built: list[Net] = []

    def keyed(self, name: str, net: Net, first: bool) -> Place:
        def boxes(_net: Net) -> int:
            if first:
                self.asked.append(name)
                if name in self.fails:
                    raise RuntimeError(f"the {name} key broke")
            return 1

        return Place(name, Net, [net], nested=True, stepping="inner_first", keys={"boxes": Key(boxes, kind=int)})

    def factory(self):
        async def pack(box: int) -> int:
            await asyncio.Event().wait()
            return box

        @petri_net(name="docks", mode="24/7")
        def docks() -> Net:
            first = not self.built
            bay = NetOperations.build([
                Place("Boxes", int, [1]), Place("Packed", int),
                Transition("Pack", pack, inputs=[Arcs.take("box", "Boxes")], outputs=[Arcs.output("out", "Packed")],
                           waits_for_launch=self.waits),
            ])
            dock = NetOperations.build([self.keyed("Bays", bay, first)])
            net = NetOperations.build([self.keyed("Docks", dock, first)])
            self.built.append(net)
            return net

        return docks

    def data(self, place: str) -> dict:
        """The key of the token in ``place`` of the first net, as the wire names it."""
        if place == "Docks":
            return {"key": "boxes", "place": "Docks", "token": "1"}
        [dock] = self.built[0].place_named("Docks").tokens
        path = [Paths.step("Docks", 1, "").wire()]
        return {"key": "boxes", "place": "Bays", "token": "1", "path": path, "nested_id": str(dock.net_id)}


def words(place: str) -> str:
    return f"key 'boxes' of token 1 in '{place}' cannot be read: its function raised RuntimeError: the {place} key broke"


BOTH = (
    f"{words('Bays')}; the keys of a token whose net changed could not be worked out again either: KeyFailedError: "
    f"{words('Docks')}"
)


@METHODS
@pytest.mark.parametrize("running", [False, True], ids=["at rest", "running"])
@pytest.mark.parametrize("fails, message", [((), None), (("Docks",), words("Docks")), (("Bays", "Docks"), BOTH)],
                         ids=["none fails", "the outer fails", "both fail"])
async def test_a_notification_tells_it_before_reloaded(method, params, running, fails, message):
    """With the ``failed`` of the reservation before it, the run of a running net over
    already; each key asked once."""
    docks = Docks()
    h = Harness(docks.factory())
    await h.loaded("docks")
    await h.send("fire")
    if running:
        await h.send("start")
    assert h.owner.running == running
    docks.asked.clear()
    docks.fails.update(fails)
    lines = await h.send(method, params)
    told = ["key_failed"] if fails else []
    assert [each for each in methods(lines) if each != "load_progress"] == ["nested", "nested", *told, "reloaded", "result"]
    ended = [line["params"]["event"]["method"] for line in lines if line.get("method") == "nested"]
    assert ended == ["failed", "enabled"]
    if fails:
        [line] = [line for line in lines if line.get("method") == "key_failed"]
        assert line == note(
            "key_failed", 0, running_stamp=2 if running else 0,
            data=docks.data(fails[0]), error_type="KeyFailedError", message=message,
        )
    assert docks.asked == ["Bays", "Docks"]
    assert lines[-1]["result"]["generation"] == 2


@METHODS
async def test_the_answer_that_waited_for_the_firing_tells_it(method, params):
    """In place of the notification: one telling."""
    docks = Docks(waits=False)
    h = Harness(docks.factory())
    await h.loaded("docks")
    await h.send("fire", {"wait": True}, land=False)
    docks.fails.update({"Bays", "Docks"})
    lines = await h.send(method, params, land=False)
    assert "key_failed" not in methods(lines)
    at = [line.get("id") for line in lines].index("2")
    assert lines[at] == {"id": "2", "error": {
        "code": "key_failed", "message": f"KeyFailedError: {BOTH}", "data": docks.data("Bays"),
    }}
    assert methods(lines)[at + 1:] == ["reloaded", "result"]
    assert AT_REST.items() <= lines[-1]["result"].items()
    for launch in h.pending:
        launch.coroutine.close()  # the wake of the net replaced
