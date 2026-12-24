"""The protocol runner and declared tries: each transition's topology carries its
``tries`` and ``switched_off_when_failed``, and one with more than 1 try its
``wait_between_tries``; a try that fails and is followed is told ``try_failed``, a
later try ``try_launched``; the firing is listed under its transition's
``between_tries`` and counted apart by the heartbeat. A ``launch`` naming it is
refused, a ``fire`` that waits answers with it between tries on a clock that stands
still, and a started net carries on past a failure that switches its transition off,
waiting for the return of a function such a firing left behind. Clocks stand still or
read real time moved by hand, and transition functions wait on gates."""

import asyncio
import datetime
import threading

import pytest

from petritype import Arcs, ControlSpec, ManualTime, Net, NetOperations, Place, SetParam, Timings, Transition, petri_net
from petritype.runner.owner import Owner
from petritype.runner.registry import Registry
from tests.test_runner_owner import Harness as OwnerHarness

pytestmark = pytest.mark.asyncio

NINE = "2026-12-14T09:00:00.000Z"


class Declined(Exception):
    """The card was declined."""


def charge_once_declined():
    """A transition function that declines each order the first time it sees it."""
    seen: set[int] = set()

    def charge(order: int) -> int:
        if order not in seen:
            seen.add(order)
            raise Declined(f"order {order} declined")
        return order

    return charge


@petri_net(name="till")
def till() -> Net:
    return NetOperations.build([
        Place("Orders", int, [7]), Place("Paid", int),
        Transition("Charge", charge_once_declined(), inputs=[Arcs.take("order", "Orders")],
                   outputs=[Arcs.output("paid", "Paid")], inline=True, tries=3),
        Transition("Refund", lambda order: None, inputs=[Arcs.take("order", "Paid")], outputs=[]),
    ], exposed=True)


GATE = threading.Event()
BEGUN = threading.Event()


def hanging(order: int) -> int:
    """Says it has begun, then waits for ``GATE``, far past its limit."""
    BEGUN.set()
    GATE.wait(5)
    return order


@petri_net(name="hanging-till", mode="24/7")
def hanging_till() -> Net:
    return NetOperations.build([
        Place("Orders", int, [7]), Place("Paid", int), Place("Refunds", int, [9]),
        Transition("Charge", hanging, inputs=[Arcs.take("order", "Orders")], outputs=[Arcs.output("paid", "Paid")],
                   real_time_limit=0.05, switched_off_when_failed=True),
        Transition("Refund", lambda order: None, inputs=[Arcs.take("order", "Refunds")], outputs=[], priority=-1.0),
    ], exposed=True)


class CopiedOnce:
    """An order whose copy raises from the second on: the first try is handed one,
    the next try cannot be."""

    def __init__(self, number: int) -> None:
        self.number = number
        self.copies = 0

    def __deepcopy__(self, memo: dict) -> "CopiedOnce":
        self.copies += 1
        if self.copies > 1:
            raise RuntimeError("this order cannot be copied again")
        return CopiedOnce(self.number)


@petri_net(name="fragile-till")
def fragile_till() -> Net:
    return NetOperations.build([
        Place("Orders", CopiedOnce, [CopiedOnce(7)]), Place("Paid", int), Place("Rest", int, [9]),
        Transition("Charge", charge_once_declined_of_number(), inputs=[Arcs.take("order", "Orders")],
                   outputs=[Arcs.output("paid", "Paid")], inline=True, tries=3),
        Transition("Refund", lambda order: None, inputs=[Arcs.take("order", "Rest")], outputs=[], inline=True),
    ], exposed=True)


@petri_net(name="late-till", mode="24/7")
def late_till() -> Net:
    """``till`` whose firing must land within half a second of its launch, on the
    net's clock: the deadline passes before the next try, a second after the first."""
    return NetOperations.build([
        Place("Orders", int, [7]), Place("Paid", int),
        Transition("Charge", charge_once_declined(), inputs=[Arcs.take("order", "Orders")],
                   outputs=[Arcs.output("paid", "Paid")], inline=True, tries=3,
                   net_time_deadline=Timings.after(datetime.timedelta(milliseconds=500))),
    ], exposed=True)


def charge_once_declined_of_number():
    """``charge_once_declined`` for an order that carries its number."""
    charge = charge_once_declined()
    return lambda order: charge(order.number)


class Harness:
    """Feeds the owner, follows every launch it hands out, and keeps what it hands
    over to await as functions are abandoned. Real time is moved by hand (``source``)."""

    def __init__(self) -> None:
        self.source = ManualTime(datetime.datetime(2026, 12, 14, 9, tzinfo=datetime.timezone.utc))
        self.owner = Owner(Registry.from_factories([till, hanging_till, fragile_till, late_till]), real_time=self.source)
        self.next_id = 0
        self.returning: list = []

    async def follow(self, out) -> list[dict]:
        lines = list(out.lines)
        self.returning.extend(out.returning)
        queue = list(out.launches)
        while queue:
            out = await self.owner.completed(await queue.pop(0).coroutine)
            lines.extend(out.lines)
            self.returning.extend(out.returning)
            queue.extend(out.launches)
        return lines

    async def send(self, method: str, params: dict | None = None) -> list[dict]:
        self.next_id += 1
        request = {"id": str(self.next_id), "method": method, "params": params or {}}
        return await self.follow(await self.owner.handle(request))


def methods(lines: list[dict]) -> list[str]:
    return [line.get("method", "answer") for line in lines]


def answer(lines: list[dict]) -> dict:
    return next(line for line in lines if "id" in line)


async def test_the_runner_tells_a_try_and_lists_the_firing_between_tries():
    h = Harness()
    await h.send("load", {"net": "till", "clock": {"kind": "simulated", "start": NINE}})
    lines = await h.send("fire", {"transition": "Charge", "wait": True})
    assert methods(lines)[:2] == ["launched", "try_failed"]
    failed = lines[1]["params"]
    assert (failed["try_number"], failed["kind"], failed["next_try_at"]) == (1, "transition_function", "2026-12-14T09:00:01.000Z")
    assert answer(lines)["result"]["firings"] == [{"firing": 1, "transition": "Charge"}], "between tries: no status"
    state = answer(await h.send("get_state"))["result"]
    charge = next(each for each in state["topology"]["transitions"] if each["name"] == "Charge")
    refund = next(each for each in state["topology"]["transitions"] if each["name"] == "Refund")
    assert (charge["tries"], charge["switched_off_when_failed"]) == (3, False)
    assert charge["wait_between_tries"] == {"function": "doubling", "length": 1.0}
    assert (refund["tries"], "wait_between_tries" in refund) == (1, False)
    between = state["transitions"]["Charge"]["between_tries"]
    assert [(each["firing"], each["try_number"], each["next_try_at"]) for each in between] == [
        (1, 1, "2026-12-14T09:00:01.000Z"),
    ]
    assert state["transitions"]["Charge"]["in_flight"] == [] and state["clock"]["next_due"] == between[0]["next_try_at"]
    beat = h.owner.beat
    assert beat is not None and (beat.reserved, beat.in_flight, beat.between_tries) == (0, 0, 1)
    refused = answer(await h.send("launch", {"firing": 1}))
    assert refused["error"]["code"] == "not_reserved" and "between tries" in refused["error"]["message"]
    assert answer(await h.send("advance", {"by": 2}))["error"]["code"] == "due_first"
    await h.send("advance")
    lines = await h.send("step")
    assert methods(lines)[:2] == ["try_launched", "landed"]
    assert lines[0]["params"]["try_number"] == 2


async def test_a_started_net_waits_for_a_function_of_a_transition_switched_off_when_failed():
    GATE.clear()
    BEGUN.clear()
    h = Harness()
    await h.send("load", {"net": "hanging-till", "clock": {"kind": "simulated", "start": NINE}})
    started = asyncio.ensure_future(h.send("start"))
    assert await asyncio.to_thread(BEGUN.wait, 5)
    h.source.move_on(datetime.timedelta(seconds=1))  # Charge runs out of its limit
    lines = await asyncio.wait_for(started, 5)
    told = methods(lines)
    assert "failed" in told and "switched" in told and "execution_stopped" not in told
    assert told.index("failed") < told.index("switched")
    assert not any(line.get("params", {}).get("transition") == "Refund" for line in lines), "Refund waits"
    await h.send("stop")
    assert answer(await h.send("start"))["result"]["status"] == "started", "a start waits for such a function"
    GATE.set()
    returned = await asyncio.wait_for(h.returning[0], 5)
    lines = await h.follow(await h.owner.function_returned(returned))
    told = methods(lines)
    assert told.index("function_returned") < told.index("launched")
    assert next(line for line in lines if line.get("method") == "launched")["params"]["transition"] == "Refund"


async def test_a_copy_that_raises_at_a_tries_launch_is_told_as_the_firings_failure():
    h = Harness()
    await h.send("load", {"net": "fragile-till", "clock": {"kind": "simulated", "start": NINE}})
    lines = await h.send("fire", {"transition": "Charge", "wait": True})
    assert methods(lines)[:2] == ["launched", "try_failed"]
    assert lines[1]["params"]["error"] == ITS_TRY.split(": ", 1)[1], "the try, as try_failed told it"
    await h.send("advance")
    lines = await h.send("fire", {"transition": "Refund", "wait": True})
    assert methods(lines)[0] == "failed" and "try_launched" not in methods(lines)
    failed = lines[0]["params"]
    assert (failed["firing"], failed["transition"], failed["kind"], failed["error"]) == (
        1, "Charge", "token_copy", f"RuntimeError: this order cannot be copied again; {ITS_TRY}",
    )
    assert [(token["place"], token["id"]) for token in failed["put_back"]] == [("Orders", "1")]
    assert "result" in answer(lines), "the fire goes on"
    state = answer(await h.send("get_state"))["result"]
    charge = state["transitions"]["Charge"]
    assert (charge["reserved"], charge["in_flight"], charge["between_tries"]) == ([], [], [])
    assert charge["counts"] == {"reserved": 1, "launched": 1, "landed": 0, "failed": 1}


BETWEEN_TRIES = (
    "DeadlinePassedError: firing 1 of transition 'Charge' had not landed by its net-time deadline, "
    "2026-12-14T09:00:00.500Z: it was between tries, and its next try never runs"
)
ITS_TRY = "its try had failed: Declined: order 7 declined"


@pytest.mark.parametrize("method", ["step", "start"])
async def test_a_deadline_between_tries_is_told_with_the_try_it_ended_after_it(method: str):
    """The deadline passes while the firing waits between tries: ``failed`` tells it,
    ``deadline_passed``, then the try as its ``try_failed`` told it; and a started net
    stops with the same words."""
    h = Harness()
    await h.send("load", {"net": "late-till", "clock": {"kind": "simulated", "start": NINE}})
    if method == "step":
        await h.send("fire", {"transition": "Charge", "wait": True})
        await h.send("advance")
        lines = await h.send("step")
    else:
        assert "try_failed" in methods(await h.send("start"))
        lines = await h.send("advance")
    [failed] = [line["params"] for line in lines if line.get("method") == "failed"]
    assert (failed["kind"], failed["error"]) == ("deadline_passed", f"{BETWEEN_TRIES}; {ITS_TRY}")
    if method == "start":
        [stopped] = [line["params"] for line in lines if line.get("method") == "execution_stopped"]
        assert (stopped["error_type"], stopped["message"]) == (
            "DeadlinePassedError", f"{BETWEEN_TRIES.split(': ', 1)[1]}; {ITS_TRY}",
        )


async def test_a_copy_that_raises_at_a_tries_launch_stops_a_started_net_with_the_try_after_it():
    h = Harness()
    await h.send("load", {"net": "fragile-till", "clock": {"kind": "simulated", "start": NINE}})
    assert "try_failed" in methods(await h.send("fire", {"transition": "Charge", "wait": True}))
    await h.send("advance")
    lines = await h.send("start")
    [failed] = [line["params"] for line in lines if line.get("method") == "failed"]
    copy = "this order cannot be copied again"
    assert (failed["kind"], failed["error"]) == ("token_copy", f"RuntimeError: {copy}; {ITS_TRY}")
    [stopped] = [line["params"] for line in lines if line.get("method") == "execution_stopped"]
    assert (stopped["error_type"], stopped["message"]) == ("RuntimeError", f"{copy}; {ITS_TRY}")


async def test_a_cancel_between_tries_is_told_with_the_try_it_ended_after_it():
    h = Harness()
    await h.send("load", {"net": "till", "clock": {"kind": "simulated", "start": NINE}})
    assert methods(await h.send("fire", {"transition": "Charge", "wait": True}))[:2] == ["launched", "try_failed"]
    lines = await h.send("cancel", {"firing": 1})
    [failed] = [line["params"] for line in lines if line.get("method") == "failed"]
    told = f"CancelledError: the firing was cancelled before it landed; {ITS_TRY}"
    assert (failed["kind"], failed["error"]) == ("cancelled", told)
    assert answer(lines)["result"]["firings"][0]["error"] == told, "and the answer to the cancel"


@petri_net(name="switched-till", controls={"charging": ControlSpec.switch("Charge", "Charging")})
def switched_till() -> Net:
    return till()


@pytest.mark.parametrize("by", ["switch_on", "a press"])
async def test_the_runner_wakes_for_a_try_that_came_due_while_its_transition_was_switched_off(by: str):
    """On a clock that moves, once a request switches ``Charge`` on: before, no wake is out."""
    source = ManualTime(datetime.datetime(2026, 12, 14, 9, tzinfo=datetime.timezone.utc))
    h = OwnerHarness(switched_till, real_time=source)
    loading = {"net": "switched-till", "params": {}, "threads": 4,
               "clock": {"kind": "simulated", "start": NINE, "rate": 1}}
    assert "result" in (await h.send("load", loading))[-1]
    await h.send("fire", {"transition": "Charge"}, land=False)
    await h.send("switch_off", {"transition": "Charge"}, land=False)
    source.move_on(datetime.timedelta(seconds=6))
    await asyncio.wait_for(h.land(again=False), 5)  # the wake handed out before the switch
    assert not h.pending, "the try is due nowhere"
    method, params = ("switch_on", {"transition": "Charge"}) if by == "switch_on" \
        else ("press", {"control": "charging", "value": True})
    assert "try_launched" not in methods(await h.send(method, params, land=False)), "a setting launches nothing"
    assert len(h.pending) == 1, "a wake is out"
    told = methods(await asyncio.wait_for(h.land(again=False), 5))
    assert [each for each in told if each != "enabled"] == ["try_launched", "landed"] and not h.pending


@petri_net(name="paused-till", controls={
    "pause": ControlSpec("Charge", "slider", "Pause", lambda value: SetParam("pause", value), {"min": 0, "max": 100}),
})
def paused_till() -> Net:
    """``till`` with the parameter ``pause`` for its wait between tries."""
    return NetOperations.build([
        Place("Orders", int, [7]), Place("Paid", int),
        Transition("Charge", charge_once_declined(), inputs=[Arcs.take("order", "Orders")],
                   outputs=[Arcs.output("paid", "Paid")], inline=True, tries=3,
                   wait_between_tries=Timings.wait_function(paused)),
    ], params={"pause": 60.0}, exposed=True)


def paused(start: datetime.datetime, _number: int, pause: float) -> datetime.datetime:
    return start + datetime.timedelta(seconds=pause)


@pytest.mark.parametrize("by", ["set_param", "a press"])
@pytest.mark.parametrize("seconds, wakes_at", [(1.0, 6), (8.0, 8)], ids=["already past", "sooner than it was"])
async def test_the_runner_wakes_for_a_try_whose_wait_a_request_shortened(by: str, seconds: float, wakes_at: int):
    """On a clock that moves, 6 s after the try failed. Before, the runner's wake was the
    one for the wait of a minute."""
    source = ManualTime(datetime.datetime(2026, 12, 14, 9, tzinfo=datetime.timezone.utc))
    h = OwnerHarness(paused_till, real_time=source)
    loading = {"net": "paused-till", "params": {}, "threads": 4,
               "clock": {"kind": "simulated", "start": NINE, "rate": 1}}
    assert "result" in (await h.send("load", loading))[-1]
    await h.send("fire", {"transition": "Charge"}, land=False)
    [first] = h.pending
    source.move_on(datetime.timedelta(seconds=6))
    method, params = ("set_param", {"param": "pause", "value": seconds}) if by == "set_param" \
        else ("press", {"control": "pause", "value": seconds})
    assert "try_launched" not in methods(await h.send(method, params, land=False)), "a setting launches nothing"
    assert len(h.pending) == 2, "a wake is out in place of the first"
    first.coroutine.close()
    h.pending = h.pending[1:]
    landing = asyncio.ensure_future(h.land(again=False))
    await asyncio.sleep(0)
    source.move_on(datetime.timedelta(seconds=wakes_at - 6))
    told = methods(await asyncio.wait_for(landing, 5))
    assert [each for each in told if each != "enabled"] == ["try_launched", "landed"] and not h.pending
