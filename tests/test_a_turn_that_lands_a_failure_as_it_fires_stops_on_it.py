"""A started net whose turn lands a failing firing inside its own ``fire`` chooses and
launches nothing after it, and stops on that failure, the first told (PROTOCOL.md §6.3):
it launched what it chose, or stopped on an error its choice met, or as at its ``until``.
``Mix``, launched by a request, returns as the turn's ``fire`` begins, once its catch-up
has looked. No test sleeps or polls: functions on threads wait at gates."""

from typing import Any

import pytest

from petritype import Arcs, Guards, ManualTime, Net, NetOperations, Place, Transition, petri_net
from petritype.core.firings import Launching
from tests.test_a_run_that_ends_at_its_instant_names_what_it_left_due import Held
from tests.test_a_run_until_an_instant_ends_alike_on_either_clock import MOVING, NINE, Declined
from tests.test_runner_owner import Harness, methods
from tests.test_the_wire_tells_the_clock import at
from tests.test_the_wire_tells_what_a_net_waits_for import same, stopped


@pytest.mark.asyncio
@pytest.mark.parametrize("until", [None, 0], ids=["without until", "in its last turn"])
@pytest.mark.parametrize("choice", ["raises", "finds nothing", "would launch it again"])
async def test_a_turn_that_lands_a_failure_within_its_fire_stops_on_it(
    choice: str, until: Any, monkeypatch: pytest.MonkeyPatch,
):
    held = Held()

    def mix(job: int) -> int:
        held.function(job)
        raise Declined("the oven is cold")

    def look(x: int) -> bool:
        raise ValueError("no light")

    @petri_net(name="shop")
    def shop() -> Net:
        return NetOperations.build([
            Place("Jobs", int, [1]), Place("Done", int),
            Transition("Mix", mix, inputs=[Arcs.take("job", "Jobs")], outputs=[Arcs.output("done", "Done")],
                       real_time_limit=600),
            *([] if choice != "raises" else [
                Place("In", int, [1]), Place("Out", int),
                Transition("Look", same, guard=Guards.function(look), inputs=[Arcs.take("x", "In")],
                           outputs=[Arcs.output("y", "Out")], inline=True),
            ]),
        ], exposed=True)

    h = Harness(shop, real_time=ManualTime(NINE))
    assert "result" in (await h.send("load", {"net": "shop", "params": {}, "threads": 4, "clock": MOVING}))[-1]
    await h.send("fire", {"transition": "Mix"}, land=False)
    fire = Launching.fire

    async def once_mix_has_returned(net: Net, *arguments: Any, **more: Any) -> Any:
        held.gate.set()
        await NetOperations.until_returned(net)
        return await fire(net, *arguments, **more)

    monkeypatch.setattr(Launching, "fire", staticmethod(once_mix_has_returned))
    if choice == "finds nothing":
        await h.send("switch_off", {"transition": "Mix"}, land=False)
    lines = await h.send("start", {} if until is None else {"until": at(until)}, land=False)
    assert [each for each in methods(lines) if each != "enabled"] == ["result", "failed", "execution_stopped"]
    assert {key: stopped(lines)[key] for key in ("reason", "error_type", "message")} == {
        "reason": "transition_failed", "error_type": "Declined", "message": "the oven is cold",
    }
    for launch in h.pending:  # the wake for Mix's return, which the turn landed
        launch.coroutine.close()
