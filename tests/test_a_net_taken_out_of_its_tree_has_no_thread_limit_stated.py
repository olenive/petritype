"""The thread limit in force is the tree's (``rules/firing.md`` 15). A net taken out
of its tree with its token forms a tree of its own, in which no call has stated one,
so it is judged by 16 until a call on it states one: what was stated in the tree it
left, and what was stated on it before it went into that tree, are not in force. So
is a net whose net around is gone.

Transition functions wait at gates the test opens; no test waits by time."""

import gc

import pytest

from petritype import (
    Arcs,
    Net,
    NestedNets,
    NetOperations,
    Place,
    SubnetPlace,
    ThreadCapacities,
    Transition,
)
from tests.test_a_firing_s_thread_is_held_until_its_result_has_landed import Gates, double

construct = NetOperations.build


def a_garage(gates: Gates) -> Net:
    """``Work``, on a thread at ``gates``, from ``Jobs``; ``Own``, on a thread, from
    ``More``."""
    return construct([
        Place("Jobs", int, [1]), Place("More", int, [5, 6, 7]), Place("Done", int),
        Transition("Work", gates.function, inputs=[Arcs.take("x", "Jobs")], outputs=[Arcs.output("y", "Done")]),
        Transition("Own", double, inputs=[Arcs.take("x", "More")], outputs=[Arcs.output("y", "Done")]),
    ], exposed=True)


def a_yard(garage: Net) -> Net:
    """``garage`` in a token at ``Garages``; ``Stamp``, on a thread, from ``Tickets``;
    and ``Scrap``, inline, which takes a garage and puts it nowhere."""
    return construct([
        Place("Garages", Net, [garage], nested=True), Place("Tickets", int, [3]), Place("Stamped", int),
        Transition("Stamp", double, inputs=[Arcs.take("x", "Tickets")], outputs=[Arcs.output("y", "Stamped")]),
        Transition("Scrap", lambda garage: None, inputs=[Arcs.take("garage", "Garages")], outputs=[], inline=True),
    ], exposed=True)


@pytest.mark.parametrize("out_by", ["a take", "a firing that puts it nowhere"])
@pytest.mark.asyncio
async def test_a_net_taken_out_of_its_tree_is_judged_by_sixteen_until_a_call_states_a_limit(out_by):
    """One thread is stated on the garage, the outermost net of its own tree; then it
    goes into the yard, whose tree has three stated. Taken out with its token, it reads
    16, and with ``Work`` holding one thread a fire of ``Own`` that states none
    launches beside it. A call that states two then makes two the limit in force."""
    gates = Gates(1)
    garage = a_garage(gates)
    own = await NetOperations.fire(garage, "Own", threads=1)
    assert own is not None
    await NetOperations.wait(garage, [own])
    assert ThreadCapacities.of_net(garage).cap == 1
    yard = a_yard(garage)
    assert ThreadCapacities.of_net(garage).cap == 16, "the yard's tree: none stated there"
    stamp = await NetOperations.fire(yard, "Stamp", threads=3)
    assert stamp is not None
    await NetOperations.wait(yard, [stamp])
    assert ThreadCapacities.of_net(garage).cap == 3, "the tree's limit"
    if out_by == "a take":
        assert NestedNets.take(yard, "Garages") == [garage]
    else:
        scrap = await NetOperations.fire(yard, "Scrap")
        assert scrap is not None and scrap.outcome is not None and scrap.outcome.landed
        assert yard.place("Garages").tokens == []
    assert ThreadCapacities.of_net(garage).cap == 16, "a tree of its own, where none was stated"
    assert ThreadCapacities.of_net(yard).cap == 3, "the yard keeps its own"
    work = await NetOperations.fire(garage, "Work")
    second = await NetOperations.fire(garage, "Own")
    assert work is not None and second is not None, "judged by 16, not by one"
    assert ThreadCapacities.of_net(garage).in_flight == {1: 2}
    gates.open[1].set()
    await NetOperations.wait(garage, [work, second])
    assert ThreadCapacities.of_net(garage).cap == 16
    third = await NetOperations.fire(garage, "Own", threads=2)
    assert third is not None
    await NetOperations.wait(garage, [third])
    assert ThreadCapacities.of_net(garage).cap == 2, "the limit a call on it states"


@pytest.mark.parametrize("held_in", ["a subnet place", "a token"])
@pytest.mark.asyncio
async def test_a_net_whose_net_around_is_gone_is_judged_by_sixteen(held_in):
    """One thread is stated on the garage, the outermost net of its own tree; then it
    is built into a net around, as its subnet or in a token, and that net is let go
    of. The garage is the outermost net of a tree of its own, in which none has been
    stated: 16."""
    gates = Gates(1)
    garage = a_garage(gates)
    own = await NetOperations.fire(garage, "Own", threads=1)
    assert own is not None
    await NetOperations.wait(garage, [own])
    held = SubnetPlace("Room", garage) if held_in == "a subnet place" else Place("Garages", Net, [garage], nested=True)
    around = construct([held], exposed=True)
    assert ThreadCapacities.of_net(garage).cap == 16, "the tree around it: none stated there"
    del around, held
    gc.collect()
    assert ThreadCapacities.of_net(garage).cap == 16, "a tree of its own, where none was stated"
