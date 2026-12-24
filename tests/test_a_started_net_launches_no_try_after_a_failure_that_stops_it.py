"""Where a started net's wake or turn meets a failure that ends its run, a firing's or a
key's, the run launches nothing more, a try due included (rules/firing.md 4): it stops.
The try, due and free to launch once the net is not running, launches in the next call
that lands, which on a clock that moves the runner makes itself, at once (PROTOCOL.md
§6.3). No test waits by time: functions on threads wait at a gate, and the clock stands
still or reads a source moved by hand."""

import asyncio
from typing import Any, Callable

import pytest

from petritype import Arcs, Key, ManualTime, Net, NetOperations, Place, SubnetPlace, Timings, Transition, petri_net
from petritype.core.firings import Launching
from tests.test_a_run_that_ends_at_its_instant_names_what_it_left_due import Held
from tests.test_a_run_until_an_instant_ends_alike_on_either_clock import MOVING, NINE, SECOND, STILL, Declined
from tests.test_runner_owner import Harness
from tests.test_the_wire_tells_what_a_net_waits_for import stopped

pytestmark = pytest.mark.asyncio

CLOCKS = pytest.mark.parametrize("clock", [STILL, MOVING], ids=["stands still", "moves"])


def tried(name: str, times: int, **more: Any) -> list[Any]:
    """``name``, inline, of two tries, the first ``times`` failing, its second due 5
    seconds after its first."""
    calls: list[int] = []

    def work(x: int) -> None:
        calls.append(x)
        if len(calls) <= times:
            raise Declined("not yet")

    return [Place(f"{name} in", int, [1]), Transition(
        name, work, inputs=[Arcs.take("x", f"{name} in")], inline=True, tries=2,
        wait_between_tries=Timings.after(5 * SECOND), **more,
    )]


def mixing(held: Held, *, fails: bool = True) -> list[Any]:
    """``Mix``, on a thread, which waits at the gate and then ``fails``."""
    def mix(job: int) -> int:
        held.function(job)
        if fails:
            raise Declined("the oven is cold")
        return job

    return [
        Place("Jobs", int, [1]), Place("Done", int),
        Transition("Mix", mix, inputs=[Arcs.take("job", "Jobs")], outputs=[Arcs.output("done", "Done")],
                   real_time_limit=600),
    ]


def ticking() -> list[Any]:
    return [Place("Ticks", int, [1]), Transition("Tick", lambda x: None, inputs=[Arcs.take("x", "Ticks")], inline=True)]


class Shop:
    """The net ``nodes`` make, loaded on ``clock``, whose reading ``on`` moves."""

    def __init__(self, clock: dict, nodes: Callable[[], list[Any]]) -> None:
        @petri_net(name="shop")
        def build() -> Net:
            return NetOperations.build(nodes(), exposed=True)

        self.clock, self.source = clock, ManualTime(NINE)
        self.h = Harness(build, real_time=self.source)

    @property
    def net(self) -> Net:
        assert self.h.owner._loaded is not None
        return self.h.owner._loaded.outer.net

    async def load(self) -> None:
        lines = await self.h.send("load", {"net": "shop", "params": {}, "threads": 4, "clock": self.clock})
        assert "result" in lines[-1], lines

    def on(self, seconds: int) -> None:
        if self.clock is STILL:
            NetOperations.advance(self.net, by=seconds * SECOND)
        else:
            self.source.move_on(seconds * SECOND)

    async def handed(self, what: str) -> list[dict]:
        """What the runner writes for the oldest of ``what`` it handed out, wakes or turns."""
        [first, *_] = [launch for launch in self.h.pending if (launch.coroutine.cr_code.co_name == "_turn") == (what == "turn")]
        self.h.pending.remove(first)
        self.h.pending.insert(0, first)
        return await asyncio.wait_for(self.h.land(again=False), 5)

    async def next_call(self) -> list[dict]:
        """What the next call that lands tells: a wake at once on a clock that moves, else
        a request's."""
        lines: list[dict] = []
        if self.clock is STILL:
            lines = await self.h.send("cancel", {"firing": 99}, land=False)
        while self.h.pending and not lines:
            lines = await asyncio.wait_for(self.h.land(again=False), 5)
        for launch in self.h.pending:
            launch.coroutine.close()
        self.h.pending = []
        return lines


def moments(lines: list[dict]) -> list[tuple[str, str]]:
    """Each line about a firing, in the loaded net or one inside it: its method and
    transition, and that the net stopped."""
    told = [line["params"].get("event", line) for line in lines if "params" in line]
    return [
        (line["method"], line["params"].get("transition", "")) for line in told
        if "transition" in line["params"] or line["method"] == "execution_stopped"
    ]


def after_the_stop(lines: list[dict]) -> None:
    """``Other``'s try, held back by the failure, launched and landed, the net not running."""
    assert moments(lines)[:2] == [("try_launched", "Other"), ("landed", "Other")]
    assert not any(line["params"]["running"] for line in lines if "params" in line)


@CLOCKS
@pytest.mark.parametrize("inside", [False, True], ids=["its own net", "a subnet"])
@pytest.mark.parametrize("met_by", ["wake", "turn"])
async def test_a_failure_a_wake_or_a_turn_lands_stops_the_net_before_a_due_try_launches(
    met_by: str, inside: bool, clock: dict,
):
    held, till = Held(), []

    def nodes() -> list[Any]:
        till.append(NetOperations.build(tried("Other", 1), exposed=True) if inside else None)
        other = [SubnetPlace("Till", till[-1])] if inside else tried("Other", 1)
        return [*mixing(held), *other, *(ticking() if met_by == "turn" else [])]

    shop = Shop(clock, nodes)
    await shop.load()
    await NetOperations.fire(till[-1] or shop.net, "Other")
    await NetOperations.fire(shop.net, "Mix")
    begun = await shop.h.send("start", land=False)
    assert (("landed", "Tick") in moments(begun)) == (met_by == "turn")
    held.gate.set()
    await NetOperations.until_returned(shop.net)
    shop.on(5)
    lines = await shop.handed(met_by)
    assert moments(lines) == [("failed", "Mix"), ("execution_stopped", "")]
    assert (stopped(lines)["reason"], stopped(lines)["message"]) == ("transition_failed", "the oven is cold")
    after_the_stop(await shop.next_call())


@CLOCKS
@pytest.mark.parametrize("ends", ["its last try", "its deadline"])
async def test_a_firing_whose_try_or_deadline_was_due_first_fails_and_the_next_try_does_not_launch(
    ends: str, clock: dict,
):
    """``Bad`` fails for good as the wake tries it, or by its deadline as the wake looks,
    or, on a clock that stands still, as the turn an ``advance`` brings does: ``Other``'s
    try, due then too, launches once the net has stopped."""
    limit = {} if ends == "its last try" else {"net_time_deadline": Timings.after(5 * SECOND)}
    shop = Shop(clock, lambda: [*mixing(held), *tried("Bad", 2, **limit), *tried("Other", 1)])
    held = Held()
    await shop.load()
    for name in ("Bad", "Other", "Mix"):  # Mix keeps the run going, its wake out
        await NetOperations.fire(shop.net, name)
    await shop.h.send("start", land=False)
    if clock is STILL:
        lines = await shop.h.send("advance", {"by": 5}, land=False)
    else:
        shop.on(5)
        lines = await shop.handed("wake")
    tries = [("try_launched", "Bad")] if ends == "its last try" else []
    assert moments(lines) == [*tries, ("failed", "Bad"), ("execution_stopped", "")]
    after_the_stop(await shop.next_call())
    held.gate.set()


def bay(held: Held) -> tuple[Net, list[Any]]:
    """A net where ``Mix`` runs, and the place that holds it, whose key fails once
    ``Mix`` has landed."""
    inner = NetOperations.build(mixing(held, fails=False), exposed=True)

    def jobs(net: Net) -> int:
        if net.place("Done").tokens:
            raise LookupError("the key broke")
        return 1

    return inner, [Place("Bays", Net, [inner], nested=True, keys={"jobs": Key(jobs, kind=int)})]


@CLOCKS
async def test_a_key_that_fails_as_a_wake_lands_stops_the_net_before_a_due_try_launches(clock: dict):
    held, inners = Held(), []

    def nodes() -> list[Any]:
        inner, places = bay(held)
        inners.append(inner)
        return [*places, *tried("Other", 1)]

    shop = Shop(clock, nodes)
    await shop.load()
    await NetOperations.fire(shop.net, "Other")
    await NetOperations.fire(inners[-1], "Mix")
    await shop.h.send("start", land=False)
    held.gate.set()
    await NetOperations.until_returned(shop.net)
    shop.on(5)
    lines = await shop.handed("wake")
    assert moments(lines) == [("landed", "Mix"), ("execution_stopped", "")] and stopped(lines)["reason"] == "key_failed"
    after_the_stop(await shop.next_call())


async def test_a_key_that_fails_as_a_turn_s_fire_lands_stops_the_net_before_it_chooses(monkeypatch: pytest.MonkeyPatch):
    """``Mix`` returns as the turn's ``fire`` begins, once its catch-up has looked."""
    held, inners = Held(), []

    def nodes() -> list[Any]:
        inner, places = bay(held)
        inners.append(inner)
        return [*places, *ticking()]

    shop = Shop(STILL, nodes)
    await shop.load()
    await NetOperations.fire(inners[-1], "Mix")
    fire = Launching.fire

    async def once_mix_has_returned(net: Net, *arguments: Any, **more: Any) -> Any:
        held.gate.set()
        await NetOperations.until_returned(net)
        return await fire(net, *arguments, **more)

    monkeypatch.setattr(Launching, "fire", staticmethod(once_mix_has_returned))
    lines = await shop.h.send("start", land=False)
    assert moments(lines) == [("launched", "Mix"), ("landed", "Mix"), ("execution_stopped", "")]
    assert stopped(lines)["reason"] == "key_failed"
    for launch in shop.h.pending:
        launch.coroutine.close()


@CLOCKS
async def test_a_try_due_later_launches_at_its_instant_though_a_failure_stopped_the_net(clock: dict):
    """As before: the net not running, a wake at the try's instant launches it on a clock
    that moves, and a request on one that stands still."""
    held = Held()
    shop = Shop(clock, lambda: [*mixing(held), *tried("Other", 1)])
    await shop.load()
    await NetOperations.fire(shop.net, "Other")
    await NetOperations.fire(shop.net, "Mix")
    await shop.h.send("start", land=False)
    held.gate.set()
    assert moments(await shop.handed("wake")) == [("failed", "Mix"), ("execution_stopped", "")]
    shop.on(5)
    after_the_stop(await shop.next_call())
