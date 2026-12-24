"""A save holds only landed work, at any moment.

A token a firing reserved or in flight took stays the engine's until the firing
lands, so a saved net, an exported marking, a copy and a pickle write it in its
place, where it was among the others by order of arrival, as if the firing had not
been made: a token being read is in its place and is written there once, a take at
a port of a subnet is written in the subnet, and a token that carries a net is
written with that net as it was, since what a transition function writes into it
lands with the firing. The firing itself is not saved and its counts are not yet
landed or failed, so after a restore its tokens are free and its transition fires
again.
"""

import asyncio
import copy
import pickle
import threading

import pytest

from petritype import (
    Arcs, Counts, Filters, FiringCounts, Net, NestedNets, NetJson, NetOperations, PassOn, Place, Port,
    SubnetPlace, Templates, Transition,
)


class Gate:
    """Transition functions on threads that wait until the test opens the gate;
    each entry is counted, so the test knows how many are in flight. The
    transition functions are plain functions, which a copy of a net shares, where
    a bound method's gate, and its lock, would be copied."""

    def __init__(self) -> None:
        self.entered = threading.Semaphore(0)
        self.open = threading.Event()
        entered, opened = self.entered, self.open

        def wait() -> None:
            entered.release()
            assert opened.wait(5), "the test never opened the gate"

        def function(n: int) -> int:
            wait()
            return n * 2

        def checked(n: int, rule: str) -> str:
            wait()
            return f"{n} {rule}"

        self.wait, self.function, self.checked = wait, function, checked

    def entries(self, count: int) -> None:
        for _ in range(count):
            assert self.entered.acquire(timeout=5), "a transition function never started"


def is_even(n: int) -> bool:
    return n % 2 == 0


def is_two(n: int) -> bool:
    return n == 2


@pytest.fixture
def templates():
    """Register templates for the test, each forgotten after it."""
    names: list[str] = []

    def register(name: str, factory) -> None:
        Templates.register(name, factory)
        names.append(name)

    yield register
    for name in names:
        Templates.forget(name)


def tokens_and_ids(net: Net, place) -> list[tuple[int, int]]:
    node = net.place(place)
    return list(zip(node.tokens, node.token_ids))


async def land(net: Net) -> None:
    while NetOperations.firings_in_flight(net):
        await NetOperations.until_returned(net)
        await NetOperations.catch_up(net)


def test_tokens_two_firings_took_are_written_where_they_were_before_one_put_meanwhile(templates):
    gate = Gate()
    templates("Doubler", lambda: NetOperations.build([
        Place("Inbox", int, [1, 2, 3, 4]),
        Place("Out", int),
        Transition("Double", gate.function, inputs=[Arcs.take("n", "Inbox", filter=Filters.function(is_even))],
                   outputs=[Arcs.output("out", "Out")], auto_concurrency=2),
    ], template="Doubler", exposed=True))
    net = Templates.build("Doubler")

    async def go():
        gate.open.set()
        await NetOperations.fire(net, "Double", wait=True)  # one landed: 2 doubled
        NestedNets.put(net, "Inbox", [2])
        gate.open.clear()
        before = tokens_and_ids(net, "Inbox")
        assert [token for token, _ in before] == [1, 3, 4, 2]
        await NetOperations.fire(net, "Double")
        await NetOperations.fire(net, "Double")
        gate.entries(2)
        NestedNets.put(net, "Inbox", [5])
        assert net.place("Inbox").tokens == [1, 3, 5], "4 and the later 2 are with their firings"

        saved = NetJson.save(net)
        assert saved["marking"] == {"Inbox": [1, 3, 4, 2, 5], "Out": [4]}, "each where it was, 5 after them"
        assert net.export_marking() == saved["marking"]
        assert net.model_dump(mode="json") == saved
        assert saved["counts"] == {"Double": {"landed": 1, "failed": 0}}, "the firings in flight not yet counted"

        restored = NetJson.restore(saved)
        assert restored.place("Inbox").tokens == [1, 3, 4, 2, 5]
        assert NetOperations.firings_in_flight(restored) == () and restored.in_flight == set()
        assert FiringCounts.of_net(restored) == Counts(reserved=1, launched=1, landed=1)

        gate.open.set()
        await land(net)
        landed = net.place("Out").tokens
        assert landed[0] == 4 and sorted(landed[1:]) == [4, 8], "no order is promised between the two"
        assert net.place("Inbox").tokens == [1, 3, 5]
        for _ in range(2):
            await NetOperations.fire(restored, "Double", wait=True)
        assert restored.place("Out").tokens == [4, 8, 4], "each firing runs again after the restore"

    asyncio.run(go())


def test_a_token_being_read_is_written_once_in_its_place(templates):
    gate = Gate()
    templates("Checker", lambda: NetOperations.build([
        Place("Rules", str, ["strict"]),
        Place("Inbox", int, [1, 2]),
        Place("Out", str),
        Transition("Check", gate.checked, inputs=[Arcs.take("n", "Inbox"), Arcs.read("rule", "Rules")],
                   outputs=[Arcs.output("out", "Out")]),
    ], template="Checker"))
    net = Templates.build("Checker")

    async def go():
        await NetOperations.fire(net, "Check")
        gate.entries(1)
        saved = NetJson.save(net)
        assert saved["marking"] == {"Rules": ["strict"], "Inbox": [1, 2], "Out": []}
        restored = NetJson.restore(saved)
        gate.open.set()
        await land(net)
        for _ in range(2):
            await NetOperations.fire(restored, "Check", wait=True)
        assert list(restored.place("Out").tokens) == [*net.place("Out").tokens, "2 strict"]

    asyncio.run(go())


def test_a_reserved_firing_s_token_is_written_and_a_restore_reserves_afresh(templates):
    templates("Approvals", lambda: NetOperations.build([
        Place("Orders", str, ["a", "b"]),
        Place("Approved", str),
        Transition("Approve", lambda order: order.upper(), inputs=[Arcs.take("order", "Orders")],
                   outputs=[Arcs.output("out", "Approved")], waits_for_launch=True, inline=True),
    ], template="Approvals"))
    net = Templates.build("Approvals")

    async def go():
        reserved = await NetOperations.fire(net, "Approve")
        assert reserved is not None and reserved.reserved and net.place("Orders").tokens == ["b"]
        saved = NetJson.save(net)
        assert saved["marking"]["Orders"] == ["a", "b"]
        assert copy.deepcopy(net).place("Orders").tokens == ["a", "b"]
        restored = NetJson.restore(saved)
        assert NetOperations.firings_reserved(restored) == () and FiringCounts.of_net(restored) == Counts()
        again = await NetOperations.fire(restored, "Approve")
        assert again is not None and again.reserved and restored.place("Orders").tokens == ["b"]
        await NetOperations.launch(net, firing=reserved.id, wait=True)
        assert net.place("Approved").tokens == ["A"]

    asyncio.run(go())


def level() -> Net:
    return NetOperations.build([
        Place("Lobby", int, [1, 2, 3], port=True),
        Place("Arena", int),
    ], template="Mid Flight Level")


def world(gate: Gate):
    """A factory of worlds, each holding a level as the subnet ``Level``, whose
    ``Leave`` takes the 2 from the level's port ``Lobby``, held at ``gate``."""
    def build() -> Net:
        return NetOperations.build([
            SubnetPlace("Level", level()),
            Place("Gone", int),
            Transition("Leave", gate.function, inputs=[Arcs.take("n", Port("Level", "Lobby"), filter=Filters.function(is_two))],
                       outputs=[Arcs.output("out", "Gone")]),
        ], template="Mid Flight World")
    return build


def test_a_token_the_net_around_took_at_a_port_is_written_in_the_subnet(templates):
    gate = Gate()
    templates("Mid Flight Level", level)
    templates("Mid Flight World", world(gate))
    outer = Templates.build("Mid Flight World")
    subnet = outer.subnet("Level")

    async def go():
        await NetOperations.fire(outer, "Leave")
        gate.entries(1)
        assert subnet.place("Lobby").tokens == [1, 3]
        saved = NetJson.save(outer)
        assert saved["marking"]["Level"][0]["marking"] == {"Lobby": [1, 2, 3], "Arena": []}
        assert NetJson.save(subnet)["marking"] == subnet.export_marking() == {"Lobby": [1, 2, 3], "Arena": []}
        restored = NetJson.restore(saved)
        assert restored.subnet("Level").place("Lobby").tokens == [1, 2, 3]
        gate.open.set()
        await land(outer)
        await NetOperations.fire(restored, "Leave", wait=True)
        assert restored.place("Gone").tokens == outer.place("Gone").tokens == [4]
        assert restored.subnet("Level").place("Lobby").tokens == [1, 3]

    asyncio.run(go())


def test_a_copy_of_a_subnet_has_the_token_the_net_around_took_at_its_port_once(templates):
    gate = Gate()
    templates("Mid Flight Level", level)
    outer = world(gate)()
    subnet = outer.subnet("Level")

    async def go():
        await NetOperations.fire(outer, "Leave")
        gate.entries(1)
        restored = tokens_and_ids(NetJson.restore(NetJson.save(subnet)), "Lobby")
        assert [token for token, _ in restored] == [1, 2, 3]
        for copied in (copy.deepcopy(subnet), pickle.loads(pickle.dumps(subnet)), copy.deepcopy(outer).subnet("Level")):
            assert tokens_and_ids(copied, "Lobby") == restored, "where it was, once, with the id a restore gives it"
        gate.open.set()
        await land(outer)

    asyncio.run(go())


def garage() -> Net:
    return NetOperations.build([Place("Bays", int, port=True)], template="Mid Flight Garage", exposed=True)


def test_a_net_a_firing_took_is_written_as_it_was_though_its_transition_function_wrote_into_it(templates):
    gate = Gate()

    def park(garage: Net) -> PassOn:
        NestedNets.put(garage, "Bays", [7])
        gate.wait()
        return PassOn(garage)

    templates("Mid Flight Garage", garage)
    templates("Mid Flight Depot", lambda: NetOperations.build([
        Place("Garages", Net, [garage()], nested=True, stepping="passive"),
        Transition("Park", park, inputs=[Arcs.take("garage", "Garages", reaches=["Bays"])],
                   outputs=[Arcs.output("garage", "Garages", passes_on="garage")]),
    ], template="Mid Flight Depot", exposed=True))
    depot = Templates.build("Mid Flight Depot")

    def bays(saved: dict) -> list:
        [garage_saved] = saved["marking"]["Garages"]
        return garage_saved["marking"]["Bays"]

    async def go():
        await NetOperations.fire(depot, "Park")
        gate.entries(1)
        assert depot.place("Garages").tokens == []
        saved = NetJson.save(depot)
        assert bays(saved) == [], "the garage in its place, as it was: the 7 lands with the firing"
        restored = NetJson.restore(saved)
        gate.open.set()
        await land(depot)
        assert bays(NetJson.save(depot)) == [7]
        await NetOperations.fire(restored, "Park", wait=True)
        assert bays(NetJson.save(restored)) == [7], "the firing runs again after the restore"

    asyncio.run(go())


def crates(gate: Gate):
    """A factory of crates, each a net whose ``Work`` is held at ``gate``."""
    def crate() -> Net:
        return NetOperations.build([
            Place("Todo", int, [1, 2]),
            Place("Done", int),
            Transition("Work", gate.function, inputs=[Arcs.take("n", "Todo")], outputs=[Arcs.output("out", "Done")]),
        ], template="Mid Flight Crate")
    return crate


def test_a_firing_in_flight_inside_a_carried_net_has_its_token_written_there(templates):
    gate = Gate()
    crate = crates(gate)
    templates("Mid Flight Crate", crate)
    templates("Mid Flight Yard", lambda: NetOperations.build([
        Place("Crates", Net, [crate()], nested=True, stepping="passive"),
    ], template="Mid Flight Yard"))
    yard = Templates.build("Mid Flight Yard")
    [inner] = yard.place("Crates").tokens

    async def go():
        await NetOperations.fire(inner, "Work")
        gate.entries(1)
        assert inner.place("Todo").tokens == [2]
        saved = NetJson.save(yard)
        [crate_saved] = saved["marking"]["Crates"]
        assert crate_saved["marking"] == {"Todo": [1, 2], "Done": []}
        [restored_crate] = NetJson.restore(saved).place("Crates").tokens
        assert restored_crate.place("Todo").tokens == [1, 2] and NetOperations.firings_in_flight(restored_crate) == ()
        gate.open.set()
        await land(inner)
        assert inner.place("Done").tokens == [2]

    asyncio.run(go())
