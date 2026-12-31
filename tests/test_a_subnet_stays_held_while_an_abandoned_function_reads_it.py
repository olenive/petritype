"""A subnet that a firing reads whole stays held while the firing's abandoned function still reads it
(``rules/nets-inside-nets.md`` 5, ``rules/enabling.md`` 8, ``rules/firing.md`` 18), in every way in which the net of
a token does. The net is the harbour and its ship's hold (``harbour``).

No test waits by time: the clock and the source of real time stand still until a test moves them, and a function
waits at a gate."""

import asyncio
import datetime
import threading
from typing import Any, Callable, Iterator, Optional

import pytest

from petritype import (
    AbandonedFunctions, Arcs, Clock, ClockWaiting, ExecutionMode, FreeTokenWaiting, FunctionStillRunningError, HeldByFiringError,
    HeldWaiting, LaunchWaiting, ManualTime, NestedNets, Net, NetJson, NetOperations, Place, QuantitativePlace, RunContext,
    Runner, SubnetHeldError, SubnetPlace, Templates, Timings, Transition, TransitionStatuses, WaitingToken, petri_net,
)
from petritype.core.firings import Firing
from petritype.core.waiting import Outstanding
from petritype.runner.owner import Beat
from delivery_van import Held
from harbour import HATCH, NINE, QUAY, Harbour
from tests.test_a_subnet_is_held_still_by_a_firing_on_its_port import ACTS, ASKED, PORT_WRITES, called, standing, worker
from tests.test_runner_owner import Harness, methods, result

MINUTE = datetime.timedelta(minutes=1)
HALF = datetime.timedelta(seconds=30)
THE_HOLD = WaitingToken(place="Hold")
# How the firing ends while its function goes on, and what the library says of it.
ENDS = {
    "its limit": "its firing ran out of time", "its deadline": "its firing passed its deadline",
    "a cancel": "its firing was cancelled",
}
ENDED = pytest.mark.parametrize("ends", ENDS)
KEEPS = (
    "a firing that ran out of time, passed its deadline or was cancelled keeps the subnet it read in use while its "
    "function, abandoned, has not returned"
)
READS = "a firing reads a subnet only while no other changes it, so that what it read is still true when it lands"


class Adrift:
    """A harbour whose ``Sail`` reads the whole of ``Hold`` on a thread. Its firing ends as ``ends`` says, while its
    function goes on until ``returns``. With ``ship``, the same net is a token in ``Ships``, and ``Sail`` reads that."""

    def __init__(self, hold: Net, *parts: Any, ends: str = "a cancel", ship: bool = False, tries: int = 1, reads: Any = None,
                 inputs: tuple = (), rate: float = 0.0, **settings: Any) -> None:
        self.gate, self.begun, self.source = threading.Event(), threading.Event(), ManualTime(NINE)
        self.ends, self.hold, self.sails = ends, hold, None

        def sail(hold: Net, order: int) -> None:
            self.goes_on()

        declared: dict[str, Any] = {
            "its limit": {"real_time_limit": 60.0}, "its deadline": {"net_time_deadline": Timings.after(MINUTE)}, "a cancel": {},
        }[ends]
        if tries > 1:
            declared.update(tries=tries, wait_between_tries=Timings.after(MINUTE))
        arcs = [Arcs.read("hold", "Ships" if ship else "Hold"), Arcs.take("order", "Orders"), *inputs]
        self.harbour = NetOperations.build([
            Place("Ships", Net, [hold], nested=True) if ship else SubnetPlace("Hold", hold),
            Place("Orders", int, [1, 2, 3]), Place("Lorry", str, ["tea"]),
            Transition("Sail", reads(self) if reads else sail, inputs=arcs, **declared), *parts,
        ], exposed=True, clock=Clock.simulated(NINE, rate=rate, source=self.source), **settings)

    def goes_on(self) -> None:
        self.begun.set()
        assert self.gate.wait(10), "the test never opened the gate"

    async def begin(self) -> "Adrift":
        """``Sail`` in flight, its function reading."""
        self.sails = await NetOperations.fire(self.harbour, "Sail")
        assert self.sails is not None and self.sails.outcome is None
        assert await asyncio.to_thread(self.begun.wait, 10), "Sail never began"
        return self

    async def end(self) -> "Adrift":
        """The firing ends, or its try does, and its function is abandoned."""
        if self.ends == "a cancel":
            await NetOperations.cancel_in_flight(self.harbour)
        else:
            if self.ends == "its limit":
                self.source.move_on(MINUTE)
            else:
                NetOperations.advance(self.harbour, by=MINUTE)
            await NetOperations.catch_up(self.harbour)
        assert len(AbandonedFunctions.of(self.harbour)) == 1
        return self

    async def adrift(self) -> "Adrift":
        await self.begin()
        return await self.end()

    async def function_returns(self) -> None:
        """The function returns, and no call on the net has looked."""
        [record] = AbandonedFunctions.of(self.harbour)
        self.gate.set()
        await asyncio.wait_for(AbandonedFunctions.returned(record), 10)

    async def returns(self) -> None:
        """The function returns, and the harbour is told so."""
        await self.function_returns()
        await NetOperations.catch_up(self.harbour)
        assert AbandonedFunctions.of(self.harbour) == ()

    @property
    def said(self) -> str:
        """Who keeps the hold, in the words of a refusal."""
        assert self.sails is not None
        return f"the function of firing {self.sails.id} of transition 'Sail' of net "


def around(work: Net) -> Net:
    """A net with ``work`` in the subnet place ``Room``."""
    return NetOperations.build([Place("Lobby", int, port=True), SubnetPlace("Room", work)], exposed=True)


def firable(net: Net, name: str) -> bool:
    return TransitionStatuses.of(net, name).enabling.enabling_degree > 0


def waits(net: Net, name: str) -> bool:
    enabling = TransitionStatuses.of(net, name).enabling
    return enabling.enabling_degree == 0 and enabling.waiting_for_free_token


def lift() -> Transition:
    return Transition("Lift", lambda crate: None, inline=True, inputs=[Arcs.take("crate", QUAY)])


@pytest.fixture
def registered() -> Iterator[None]:
    Templates.register("hold", lambda: Harbour.hold(hatch=["tea"], quay=["silk"]))
    Templates.register("crew", worker)
    Templates.register("lobby", lambda: around(Templates.build("crew")))
    yield
    for name in ("hold", "crew", "lobby"):
        Templates.forget(name)


# --- what is refused -------------------------------------------------------------------------------


@ENDED
@pytest.mark.asyncio
@pytest.mark.parametrize("inside", [False, True], ids=["the hold", "a net inside it"])
@pytest.mark.parametrize("act", ACTS)
async def test_a_subnet_stays_held_while_an_abandoned_function_still_reads_it(act: str, inside: bool, ends: str):
    work = worker()
    adrift = Adrift(around(work) if inside else work, ends=ends)
    reservation = await NetOperations.fire(work, "Wait")
    assert reservation is not None and reservation.reserved
    await adrift.adrift()
    try:
        assert adrift.sails is not None and adrift.sails.outcome is not None, "its firing has ended"
        before = standing(work)
        ASKED.clear()
        with pytest.raises(HeldByFiringError) as refusal:
            await called(ACTS[act], work)
        said = str(refusal.value)
        assert f"on net 'Worker' is refused: {adrift.said}" in said, said
        within = ", which the net is inside" if inside else ""
        assert (
            f", abandoned when {ENDS[ends]}, was handed the whole subnet of 'Hold'{within}, until it returns, and {KEEPS}. "
            f"Make the change once the function has returned"
        ) in said, said
        assert (refusal.value.firing, refusal.value.transition, refusal.value.holder) == (adrift.sails.id, "Sail", "other")
        assert not refusal.value.between_tries
        assert standing(work) == before and ASKED == [], "nothing changed, and the control was asked nothing"
        await adrift.returns()
        NestedNets.put(work, "In", [9])
        fires = await NetOperations.fire(work, "Go", wait=True)
        assert fires is not None and fires.outcome is not None and fires.outcome.landed
    finally:
        adrift.gate.set()


@ENDED
@pytest.mark.asyncio
@pytest.mark.parametrize("write", PORT_WRITES)
async def test_a_write_at_a_port_through_the_net_around_is_refused_while_an_abandoned_function_reads_the_subnet(
    write: str, ends: str,
):
    work = worker()
    adrift = await Adrift(work, ends=ends).adrift()
    port = type(HATCH)("Hold", "In")
    try:
        with pytest.raises(HeldByFiringError) as refusal:
            PORT_WRITES[write](adrift.harbour, port)
        said = str(refusal.value)
        assert "at port 'In' of subnet place 'Hold' on net" in said and adrift.said in said and KEEPS in said, said
        assert "was handed the whole subnet of 'Hold', until it returns" in said
        assert list(work.place("In").tokens) == [1]
        await adrift.returns()
        PORT_WRITES[write](adrift.harbour, port)
        assert list(work.place("In").tokens) == [1, 9]
    finally:
        adrift.gate.set()


@pytest.mark.asyncio
async def test_an_amount_at_a_port_stays_as_it_is_while_an_abandoned_function_reads_the_subnet():
    fuel = type(HATCH)("Hold", "Fuel")
    adrift = await Adrift(Harbour.hold((), (), (), QuantitativePlace("Fuel", "whole", 5, port=True))).adrift()
    try:
        for net, place in ((adrift.harbour, fuel), (adrift.hold, "Fuel")):
            with pytest.raises(HeldByFiringError, match="was handed the whole subnet of 'Hold', until it returns"):
                NestedNets.add_amount(net, place, 1)
        await adrift.returns()
        NestedNets.add_amount(adrift.harbour, fuel, 1)
    finally:
        adrift.gate.set()


@pytest.mark.asyncio
@pytest.mark.parametrize("inside", [False, True], ids=["the hold", "a net inside it"])
async def test_a_load_of_the_net_around_and_a_scope_wait_for_an_abandoned_function_that_reads_the_subnet(
    registered: None, inside: bool,
):
    """A load of the net around replaces the tokens of the subnet too."""
    hold = Templates.build("lobby" if inside else "crew")
    work = hold.subnet("Room") if inside else hold
    assert work is not None
    adrift = Adrift(hold)
    saved = NetJson.export_marking(adrift.harbour)
    outer, place = (adrift.hold, "Room") if inside else (adrift.harbour, "Hold")
    await adrift.adrift()
    try:
        before = standing(work)
        for load in (lambda: NetJson.import_marking(adrift.harbour, saved), lambda: NetJson.import_marking(adrift.hold, {})):
            with pytest.raises(HeldByFiringError) as refusal:
                load()
            assert "loading a marking on net" in str(refusal.value) and adrift.said in str(refusal.value)
            assert KEEPS in str(refusal.value), str(refusal.value)
        with pytest.raises(HeldByFiringError) as refusal:
            with NestedNets.subnet_scope(outer, place):
                pass
        assert f"a scope of subnet place {place!r} on net" in str(refusal.value) and adrift.said in str(refusal.value)
        assert standing(work) == before
        await adrift.returns()
        NetJson.import_marking(adrift.harbour, saved)
        with NestedNets.subnet_scope(outer, place):
            pass
    finally:
        adrift.gate.set()


@pytest.mark.asyncio
@pytest.mark.parametrize("first", ["the function returns", "the firing is cancelled"])
async def test_a_function_of_a_try_that_ran_out_of_time_keeps_the_subnet_that_its_firing_reads(first: str):
    """The firing is between tries. Its function and the firing itself hold the hold, and one refusal tells both."""
    adrift = await Adrift(worker(), ends="its limit", tries=2).adrift()
    work, sails = adrift.hold, adrift.sails
    try:
        assert sails is not None and sails.between_tries
        with pytest.raises(HeldByFiringError) as refusal:
            NestedNets.put(work, "In", [9])
        said = str(refusal.value)
        assert (
            "abandoned when its firing ran out of time, was handed the whole subnet of 'Hold', until it returns, and the firing, "
            f"between tries, reads it, until it lands, fails for good or is cancelled, and {READS}, and {KEEPS}. Make the change "
            f"once the function has returned and that firing has ended."
        ) in said, said
        assert said.count("firing 1 ") == 1 and refusal.value.between_tries and not refusal.value.also
        if first == "the function returns":
            await adrift.returns()
            with pytest.raises(SubnetHeldError, match="which reads the whole subnet, is between tries"):
                NestedNets.put(work, "In", [9])
            await NetOperations.cancel_in_flight(adrift.harbour)
        else:
            await NetOperations.cancel_in_flight(adrift.harbour)
            with pytest.raises(HeldByFiringError) as refusal:
                NestedNets.put(work, "In", [9])
            assert str(refusal.value).endswith("Make the change once the function has returned."), str(refusal.value)
            await adrift.returns()
        NestedNets.put(work, "In", [9])
        assert list(work.place("In").tokens) == [1, 9]
    finally:
        adrift.gate.set()


SEES: dict[str, Callable[[Adrift], Any]] = {
    "a catch-up": lambda adrift: NetOperations.catch_up(adrift.harbour),
    "a fire": lambda adrift: NetOperations.fire(adrift.harbour),
    "a step": lambda adrift: NetOperations.step(adrift.harbour),
    "a cancel of every firing": lambda adrift: NetOperations.cancel_in_flight(adrift.harbour),
    "a run": lambda adrift: Runner.run(RunContext(adrift.harbour)),
    "a wait": lambda adrift: NetOperations.wait(adrift.harbour, [other_firing(adrift)]),
    "a catch-up of the net read": lambda adrift: NetOperations.catch_up(adrift.hold),
    "a fire in the net read": lambda adrift: NetOperations.fire(adrift.hold, "Go", wait=True),
    "a write": lambda adrift: NestedNets.put(adrift.hold, "In", [9]),
}


def other_firing(adrift: Adrift) -> Firing:
    return next(flight.handle for flight in adrift.harbour._live.values())


@pytest.mark.asyncio
@pytest.mark.parametrize("sees", SEES)
async def test_the_call_that_sees_the_function_return_lets_the_subnet_go_as_it_does_the_net_of_a_token(sees: str):
    """After the return, each call does to a subnet that was read what it does to a net that a token carries."""
    told: list[tuple[Optional[str], Optional[str]]] = []
    for ship in (False, True):
        bell = [Place("Bells", int, [1, 2]), Transition("Ring", lambda x: None, inline=True, inputs=[Arcs.take("x", "Bells")])]
        adrift = Adrift(worker(), *bell, Place("Slips", int, [1]), Transition(
            "Pay", lambda x: None, inputs=[Arcs.take("x", "Slips")],
        ), ship=ship, ends="its deadline")
        try:
            await adrift.begin()
            if sees == "a wait":
                await NetOperations.fire(adrift.harbour, "Pay")
            NetOperations.advance(adrift.harbour, by=MINUTE)
            await NetOperations.catch_up(adrift.harbour)
            with pytest.raises(HeldByFiringError):
                NestedNets.put(adrift.hold, "In", [8])
            NetOperations.switch_off(adrift.harbour, "Sail")
            await adrift.function_returns()
            refusals: list[Optional[str]] = []
            for call in (SEES[sees], lambda adrift: NestedNets.put(adrift.hold, "In", [8])):
                try:
                    await called(call, adrift)
                except HeldByFiringError as error:
                    refusals.append(type(error).__name__)
                else:
                    refusals.append(None)
            told.append((refusals[0], refusals[1]))
        finally:
            adrift.gate.set()
    assert told[0] == told[1]
    if "read" not in sees and sees != "a write":
        assert told[0] == (None, None)


# --- who else launches -----------------------------------------------------------------------------


@ENDED
@pytest.mark.asyncio
@pytest.mark.parametrize("checks", [False, True], ids=["", "with the kept answers checked"])
async def test_a_firing_at_a_port_waits_for_an_abandoned_function_that_reads_the_subnet(ends: str, checks: bool):
    """No firing launches in the tree meanwhile (``rules/firing.md`` 19). What would change the hold says besides that it
    waits for the function that reads it."""
    adrift = Adrift(Harbour.hold(quay=["silk"]), Harbour.load(), lift(), Harbour.sail(name="Unload"), Transition(
        "Shift", lambda hold, crate: None, inline=True, inputs=[Arcs.read("hold", "Hold"), Arcs.take("crate", QUAY)],
    ), Transition(
        "Winch", lambda crate: crate, inline=True, timing=Timings.after(5 * MINUTE), inputs=[Arcs.take("crate", "Lorry")],
        outputs=[Arcs.output("hatch", HATCH)],
    ), ends=ends)
    harbour = adrift.harbour
    NetOperations.check_kept_answers(harbour, checks)
    try:
        assert all(firable(harbour, name) for name in ("Load", "Lift", "Shift", "Unload"))
        await adrift.adrift()
        assert adrift.sails is not None
        found = [name for name in ("Load", "Lift", "Shift", "Unload", "Winch") if waits(harbour, name)]
        assert found == ["Load", "Lift", "Shift", "Winch"], "Unload only reads, and Winch is due later"
        for name in ("Load", "Lift", "Shift"):
            with pytest.raises(FunctionStillRunningError):
                await NetOperations.fire(harbour, name)
        NetOperations.switch_off(harbour, "Sail")
        for name in ("Unload", "Shift", "Lift", "Winch"):
            NetOperations.switch_off(harbour, name)
        waiting = NetOperations.waiting(harbour)
        assert isinstance(waiting, FreeTokenWaiting), waiting
        assert (waiting.transition, waiting.token, waiting.use) == ("Load", THE_HOLD, "change")
        assert (waiting.holder.firing, waiting.holder.transition, waiting.holder.state, waiting.holder.path) == (
            adrift.sails.id, "Sail", "keeps", (),
        )
        assert waiting.words == (
            f"transition 'Load', which puts into a port of the subnet of 'Hold', waits: the function of firing {adrift.sails.id} of "
            f"transition 'Sail', abandoned when {ENDS[ends]}, was handed the whole subnet, until it returns, and {KEEPS}. Fire it "
            f"again once the function has returned"
        )
        await adrift.function_returns()
        await NetOperations.catch_up(harbour)
        assert firable(harbour, "Load")
        loads = await NetOperations.fire(harbour)
        assert loads is not None and loads.transition == "Load" and list(adrift.hold.place("Hatch").tokens) == ["tea"]
    finally:
        adrift.gate.set()


@pytest.mark.asyncio
async def test_a_firing_that_reads_the_subnet_and_uses_a_port_waits_for_its_own_abandoned_function():
    """``Sail`` takes a crate from the quay too. Another firing of it would change what the function reads, and
    ``Inspect``, which reads the hold, does not wait for it: an abandoned function changes nothing."""
    def shifts(adrift: Adrift) -> Any:
        def shift(hold: Net, order: int, crate: str) -> None:
            adrift.goes_on()

        return shift

    adrift = await Adrift(
        Harbour.hold(quay=["silk", "rice"]), Harbour.sail(name="Inspect"), reads=shifts, inputs=(Arcs.take("crate", QUAY),),
    ).adrift()
    try:
        assert list(adrift.hold.place("Quay").tokens) == ["silk", "rice"], "the crate is back"
        assert waits(adrift.harbour, "Sail") and firable(adrift.harbour, "Inspect")
        await adrift.returns()
        assert firable(adrift.harbour, "Sail")
    finally:
        adrift.gate.set()


@pytest.mark.asyncio
async def test_a_wait_names_the_function_and_the_firing_between_tries_that_reads_the_subnet():
    adrift = await Adrift(Harbour.hold(), Harbour.load(), ends="its limit", tries=2).adrift()
    try:
        [load] = [each for each in Outstanding.of(adrift.harbour) if each.transition == "Load"]
        [by] = [each for each in load.held_back_by if each.kind == "token"]
        assert by.holder is not None and (by.holder.state, by.use, by.next_try_at) == ("keeps", "change", NINE + MINUTE)
        assert (
            "was handed the whole subnet, until it returns, and the firing, between tries, reads it, until it lands, fails for good "
            "or is cancelled"
        ) in load.words, load.words
        assert load.words.endswith("Fire it again once the function has returned and that firing has ended"), load.words
    finally:
        adrift.gate.set()


@pytest.mark.asyncio
@pytest.mark.parametrize("ends", ["its limit", "its deadline"])
@pytest.mark.parametrize("checks", [False, True], ids=["", "with the kept answers checked"])
async def test_other_firings_read_a_subnet_that_an_abandoned_function_still_reads(ends: str, checks: bool):
    """``Inspect`` reads the hold whole and ``Look`` at its quay. Both are as free as beside a ship in a token that the
    function reads, and ``Survey``, in flight since before, lands."""
    told: list[Any] = []
    for ship in (False, True):
        where, surveying = "Ships" if ship else "Hold", Held("in flight")

        def survey(hold: Net, order: int, surveying: Held = surveying) -> None:
            surveying(order)

        def reads(hold: Net, order: int) -> None:
            pass

        adrift = Adrift(
            Harbour.hold(quay=["silk"]),
            Transition("Survey", survey, inputs=[Arcs.read("hold", where), Arcs.take("order", "Orders")]),
            Transition("Inspect", reads, inline=True, inputs=[Arcs.read("hold", where), Arcs.take("order", "Orders")]),
            *([] if ship else [Transition("Look", lambda crate: None, inline=True, inputs=[Arcs.read("crate", QUAY)])]),
            ship=ship, ends=ends,
        )
        harbour = adrift.harbour
        NetOperations.check_kept_answers(harbour, checks)
        try:
            await adrift.begin()
            surveys = await NetOperations.fire(harbour, "Survey")
            assert surveys is not None
            await adrift.end()
            enabling = TransitionStatuses.of(harbour, "Inspect").enabling
            told.append((enabling.enabled, enabling.enabling_degree, enabling.waiting_for_free_token))
            if not ship:
                assert firable(harbour, "Look")
                with pytest.raises(HeldByFiringError) as refusal:
                    NestedNets.put(adrift.hold, "Hatch", ["tar"])
                assert [refusal.value.firing, *(each.firing for each in refusal.value.also)] == [adrift.sails and adrift.sails.id, surveys.id]
                assert "which reads the whole subnet, is in flight" in str(refusal.value)
                with pytest.raises(HeldByFiringError) as refusal:
                    with NestedNets.subnet_scope(harbour, "Hold"):
                        pass
                assert [each.firing for each in refusal.value.also] == [surveys.id]
            surveying.gate.set()
            await NetOperations.wait(harbour, [surveys])
            assert surveys.outcome is not None and surveys.outcome.landed
            with pytest.raises(HeldByFiringError):
                NestedNets.put(adrift.hold, "Hatch", ["tar"])
            await adrift.returns()
            inspects = await NetOperations.fire(harbour, "Inspect")
            assert inspects is not None and inspects.outcome is not None and inspects.outcome.landed
        finally:
            adrift.gate.set()
            surveying.gate.set()
    assert told[0] == told[1] and told[0][0] and not told[0][2], told


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", list(ExecutionMode))
async def test_a_run_goes_on_once_the_abandoned_function_that_reads_the_subnet_has_returned(mode: ExecutionMode):
    """A failure switches ``Sail`` off, so the run waits for its function, and then stows the crate."""
    adrift = await Adrift(Harbour.hold(hatch=["tea"]), Harbour.load(), ends="its limit", switched_off_when_failed=True).adrift()
    try:
        asyncio.get_running_loop().call_soon(adrift.gate.set)
        await Runner.run(RunContext(adrift.harbour, mode=mode))
        assert list(adrift.hold.place("Crates").tokens) == ["tea", "tea"]
    finally:
        adrift.gate.set()


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", list(ExecutionMode))
async def test_a_run_inside_the_subnet_goes_on_once_the_function_has_returned(mode: ExecutionMode):
    """The run of the hold sleeps when ``Sail`` begins. Its crate is due while the function still reads, and is stowed
    once that has returned, as in a ship that a token carries. The clock moves with the source of real time."""
    for ship in (False, True):
        hold = Harbour.hold(hatch=["tea"], timing=Timings.after(HALF))
        adrift = Adrift(hold, ship=ship, ends="its limit", rate=1.0, switched_off_when_failed=True)
        told: list[str] = []
        stowed = asyncio.Event()

        def hears(event: Any, _path: Any, _net: Net, told: list[str] = told, stowed: asyncio.Event = stowed) -> None:
            inner = getattr(event, "event", event)
            told.append(f"{type(inner).__name__} {getattr(inner, 'transition', '')}")
            if told[-1] == "Landed Stow":
                stowed.set()

        NetOperations.observe(adrift.harbour, hears)
        try:
            run = asyncio.ensure_future(Runner.run(RunContext(hold, mode=mode), until=NINE + 3 * MINUTE))
            await asyncio.sleep(0)
            await adrift.adrift()
            assert list(hold.place("Hatch").tokens) == ["tea"] and not run.done()
            adrift.gate.set()
            await asyncio.wait_for(stowed.wait(), 10)
            assert told == ["Launched Sail", "Failed Sail", "Switched Sail", "FunctionReturned Sail", "Launched Stow", "Landed Stow"]
            adrift.source.move_on(3 * MINUTE)
            await asyncio.wait_for(run, 10)
        finally:
            adrift.gate.set()


# --- what waits ------------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_net_says_that_an_abandoned_function_keeps_the_subnet():
    """Both are what is said where the function keeps a token that carries the net."""
    told: list[Any] = []
    for ship in (False, True):
        adrift = await Adrift(Harbour.hold(hatch=["tea"]), ship=ship).adrift()
        try:
            assert adrift.sails is not None
            NetOperations.switch_off(adrift.harbour, "Sail")
            itself, around_it = NetOperations.waiting(adrift.hold), NetOperations.waiting(adrift.harbour)
            assert isinstance(itself, HeldWaiting) and isinstance(around_it, HeldWaiting), (itself, around_it)
            assert itself.words.startswith("the net has something enabled and is held by the function of firing 1 of transition 'Sail'")
            told.append([(each.path, each.holder) for each in (itself, around_it)])
            [holder] = NetOperations.net_held_by(adrift.hold)
            assert (holder.firing, holder.transition, holder.net) == (adrift.sails.id, "Sail", adrift.harbour)
            if not ship:
                assert around_it.token == THE_HOLD
                assert around_it.words == (
                    "the subnet of 'Hold' has something enabled and is held still: the function of firing 1 of transition 'Sail', "
                    "abandoned when its firing was cancelled, was handed the whole subnet, until it returns"
                )
            await adrift.returns()
            assert NetOperations.waiting(adrift.harbour) is None and NetOperations.net_held_by(adrift.hold) == ()
        finally:
            adrift.gate.set()
    assert told[0] == told[1] and told[0][0][1].state == "keeps"


@pytest.mark.asyncio
@pytest.mark.parametrize("due", ["a try", "a deadline"])
async def test_nothing_goes_on_inside_a_subnet_that_an_abandoned_function_reads(due: str):
    """``Mend``, in the hold, is between tries. Its second try comes due while the function still reads, or its
    deadline passes. It goes on, or fails, once the function has returned."""
    mended: list[int] = []

    def mend(tear: int) -> None:
        mended.append(tear)
        if len(mended) == 1:
            raise ValueError("the thread broke")

    timing = {"wait_between_tries": Timings.after(HALF)} if due == "a try" else {
        "wait_between_tries": Timings.after(5 * MINUTE), "net_time_deadline": Timings.after(HALF),
    }
    hold = Harbour.hold((), (), (), Place("Tears", int, [1]), Transition(
        "Mend", mend, inline=True, tries=2, inputs=[Arcs.take("tear", "Tears")], **timing,
    ))
    adrift = Adrift(hold, ends="its limit")
    mends = await NetOperations.fire(hold, "Mend")
    await adrift.adrift()
    try:
        assert mends is not None and mends.between_tries
        NetOperations.advance(adrift.harbour, by=HALF)
        await NetOperations.catch_up(adrift.harbour)
        assert mends.between_tries and len(mended) == 1
        NetOperations.switch_off(adrift.harbour, "Sail")
        waiting = NetOperations.waiting(adrift.harbour)
        assert isinstance(waiting, ClockWaiting) and waiting.holder is not None
        assert (waiting.transition, waiting.what, waiting.holder.transition, waiting.holder.state) == (
            "Mend", "try" if due == "a try" else "deadline", "Sail", "keeps",
        )
        await adrift.returns()
        assert mends.outcome is not None
        if due == "a try":
            assert mends.outcome.landed and len(mended) == 2
        else:
            assert mends.outcome.kind == "deadline_passed" and len(mended) == 1 and mends.outcome.error is not None
            assert "the function of firing 1 of transition 'Sail' of net" in str(mends.outcome.error.__cause__)
    finally:
        adrift.gate.set()


@pytest.mark.asyncio
@pytest.mark.parametrize("ends", ["its limit", "a cancel"])
async def test_a_cancel_of_everything_leaves_what_waits_in_a_subnet_that_an_abandoned_function_reads(ends: str):
    """As in the net of a token (``rules/firing.md`` 23): the first call that lands once the function has returned ends it."""
    told: list[list[Any]] = []
    for ship in (False, True):
        work = worker()
        adrift = Adrift(work, ship=ship, ends=ends)
        reservation = await NetOperations.fire(work, "Wait")
        await adrift.adrift()
        try:
            handed = await NetOperations.cancel_in_flight(adrift.harbour)
            assert reservation is not None and not reservation.ended
            waiting = NetOperations.waiting(work)
            assert not isinstance(waiting, LaunchWaiting)
            told.append([each.transition for each in handed])
            await adrift.returns()
            assert reservation.outcome is not None and reservation.outcome.kind == "cancelled"
        finally:
            adrift.gate.set()
    assert told[0] == told[1]


@pytest.mark.asyncio
async def test_an_abandoned_function_that_was_handed_a_token_of_a_port_keeps_that_token_alone():
    """``Lift`` takes a crate from the quay and does not read the hold. Its function keeps the crate, which is back
    there, and the hold itself is let go as the firing ends."""
    lifting = threading.Event()
    begun = threading.Event()

    def lifts(crate: str) -> None:
        begun.set()
        assert lifting.wait(10)

    hold = Harbour.hold(quay=["silk"])
    harbour = Harbour.harbour(hold, Transition("Lift", lifts, inputs=[Arcs.take("crate", QUAY)]), Harbour.sail(name="Inspect"))
    try:
        await NetOperations.fire(harbour, "Lift")
        assert await asyncio.to_thread(begun.wait, 10)
        await NetOperations.cancel_in_flight(harbour)
        with pytest.raises(HeldByFiringError, match="was handed token 1, until it returns|was handed a token there, until it returns"):
            NestedNets.take(hold, "Quay")
        NestedNets.put(hold, "Hatch", ["tar"])
        assert firable(harbour, "Inspect") and NetOperations.net_held_by(hold) == ()
        [record] = AbandonedFunctions.of(harbour)
        lifting.set()
        await asyncio.wait_for(AbandonedFunctions.returned(record), 10)
        await NetOperations.catch_up(harbour)
        NestedNets.take(hold, "Quay")
    finally:
        lifting.set()


# --- the wire --------------------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("tries", [1, 2])
async def test_the_wire_says_that_an_abandoned_function_keeps_the_subnet(registered: None, tries: int):
    adrift = Adrift(Harbour.hold())  # for its gate, its source and its function

    def sail(hold: Net, order: int) -> None:
        adrift.goes_on()

    @petri_net(name="harbour")
    def harbour() -> Net:
        declared: dict[str, Any] = {"tries": 2, "wait_between_tries": Timings.after(MINUTE)} if tries == 2 else {}
        return NetOperations.build([
            SubnetPlace("Hold", Templates.build("hold")), Place("Orders", int, [1]), Place("Lorry", str, ["tea"]), Harbour.load(),
            Transition("Sail", sail, inputs=[Arcs.read("hold", "Hold"), Arcs.take("order", "Orders")], real_time_limit=60.0, **declared),
        ], exposed=True)

    h = Harness(harbour, real_time=adrift.source)
    where = {"path": [{"place": "Hold"}]}
    try:
        await h.send("load", {"net": "harbour", "params": {}, "threads": 4, "clock": {
            "kind": "simulated", "start": "2026-12-31T09:00:00.000Z", "rate": 0,
        }})
        await h.send("fire", {"transition": "Sail"}, land=False)
        assert await asyncio.to_thread(adrift.begun.wait, 10)
        assert "held_by" not in result(await h.send("get_state", where)), "as for a firing at a port"
        adrift.source.move_on(MINUTE)
        lines = await h.land()
        holder = {"firing": 1, "transition": "Sail", **({"between_tries": True} if tries == 2 else {})}
        assert held_lines(lines) == [[holder]], lines
        ended = next(line for line in lines if line.get("method") == ("failed" if tries == 1 else "try_failed"))
        assert ended["params"]["abandoned"] is True
        assert result(await h.send("get_state", where))["held_by"] == [holder]
        state = result(await h.send("get_state"))
        assert [each["transition"] for each in state["abandoned"]] == ["Sail"]
        assert state["transitions"]["Load"]["waiting_for_free_token"] is True
        if tries == 1:
            assert (state["waiting"]["kind"], state["waiting"]["token"], state["waiting"]["use"], state["waiting"]["holder"]) == (
                "free_token", {"place": "Hold"}, "change", {"firing": 1, "transition": "Sail", "state": "keeps"},
            )
            for name in ("Load", "Sail"):
                await h.send("switch_off", {"transition": name})
            waiting = result(await h.send("get_state"))["waiting"]
            assert (waiting["kind"], waiting["token"], waiting["holder"]["state"]) == ("held", {"place": "Hold"}, "keeps")
        refused = (await h.send("inject", {**where, "place": "Hatch", "token": "tar"}))[-1]["error"]
        assert refused["code"] == "held_by_firing" and "was handed the whole subnet of 'Hold', until it returns" in refused["message"]
        refused = (await h.send("fire", {"transition": "Load"}))[-1]["error"]
        assert refused["code"] == "function_still_running"
        assert h.owner.beat == Beat(in_flight=0, abandoned=1, reserved=0, between_tries=tries - 1)
        adrift.gate.set()
        lines = await h.returned()
        assert methods(lines)[0] == "function_returned" and held_lines(lines) == [[]], lines
        assert "held_by" not in result(await h.send("get_state", where))
        answer = (await h.send("inject", {**where, "place": "Hatch", "token": "tar"}))[-1]
        assert ("error" in answer) is (tries == 2)
    finally:
        adrift.gate.set()


@pytest.mark.asyncio
async def test_the_wire_says_nothing_more_of_a_subnet_whose_reader_failed_and_left_no_function(registered: None):
    def sail(hold: Net) -> None:
        raise ValueError("the wind dropped")

    @petri_net(name="harbour")
    def harbour() -> Net:
        return NetOperations.build([
            SubnetPlace("Hold", Templates.build("hold")),
            Transition("Sail", sail, inline=True, inputs=[Arcs.read("hold", "Hold")], tries=2, wait_between_tries=Timings.after(MINUTE)),
        ], exposed=True)

    h = Harness(harbour)
    await h.send("load", {"net": "harbour", "params": {}, "clock": {
        "kind": "simulated", "start": "2026-12-31T09:00:00.000Z", "rate": 0,
    }})
    lines = await h.send("fire", {"transition": "Sail"})
    lines += await h.send("cancel", {"transition": "Sail", "firing": 1})
    assert "try_failed" in methods(lines) and held_lines(lines) == [], lines


def held_lines(lines: list[dict]) -> list[Any]:
    """Who holds the hold, as each ``held`` line of ``lines`` says it."""
    inner = [line["params"] for line in lines if line.get("method") == "nested"]
    return [each["event"]["params"]["held_by"] for each in inner if each["event"]["method"] == "held"]
