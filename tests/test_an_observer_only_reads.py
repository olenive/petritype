"""An observer reads the net it is told of and changes no net of its tree
(``rules/from-outside.md``): every change made from inside its call is refused with
``ReadOnlyError``, as a guard's is, and nothing changes. What it starts for later is the
program's own."""

import asyncio
import datetime
import logging
import pickle
import threading
from collections.abc import Callable
from copy import deepcopy
from typing import Any, Optional

import pytest

from petritype import (
    Added, Arcs, ControlSpec, Firing, Launched, NestedNets, Net, NetOperations, PassOn, Place, ReadOnlyError,
    SubnetPlace, Timings, Transition, petri_net,
)
from petritype.core.clock import Clock
from petritype.core.net_components import NetParams, ThreadLimits
from petritype.core.serialisation import NetJson
from petritype.runner.owner import Owner
from petritype.runner.registry import Registry
from petritype.runtime import Cancel, Extend, Fire, Launch, RunContext, Runner, SwitchOn, apply_control
from test_a_transition_function_changes_no_net_of_its_tree import ACTS, commanded, drive, first_step, spares

NINE = datetime.datetime(2026, 12, 24, 9, tzinfo=datetime.UTC)
ONLY_READS = (
    "is refused: an observer asked for it, and an observer reads the net it is told of and changes no net of its tree, "
    "since it is called while a change is being made. Make the change after that: from the program, in a task the "
    "observer creates, or by a command it sends to a run's inbox."
)


def pressed(give: Any) -> Callable[[Net], Any]:
    """A press of a control whose function gives ``give``."""
    spec = ControlSpec(node="Spare", kind="button", label="Do", to_command=lambda _value: give)
    return lambda net: apply_control(RunContext(net=net, inbox=asyncio.Queue()), spec, None)


# Every change a program can make, by name, that a transition function's table lacks.
MORE: dict[str, Callable[[Net], Any]] = {
    "NetParams.set": lambda net: NetParams.set(net, "speed", 2),
    "launch": lambda net: first_step(NetOperations.launch(net, "Idle")),
    "launch by id": lambda net: first_step(NetOperations.launch(net, firing=1)),
    "cancel": lambda net: first_step(NetOperations.cancel(net, "Idle")),
    "catch_up": lambda net: first_step(NetOperations.catch_up(net)),
    "cancel_in_flight": lambda net: first_step(NetOperations.cancel_in_flight(net)),
    "run_to_completion": lambda net: first_step(Runner.run_to_completion(RunContext(net=net))),
    "run_indefinitely": lambda net: first_step(Runner.run_indefinitely(RunContext(net=net))),
    "the thread limit": lambda net: ThreadLimits.set(net, 3),
    "advance": lambda net: NetOperations.advance(net),
    "set_clock_rate": lambda net: NetOperations.set_clock_rate(net, 2),
    "set_clock": lambda net: NetOperations.set_clock(net, Clock.simulated(NINE)),
    "SwitchOn": lambda net: commanded(net, SwitchOn("Idle")),
    "Launch": lambda net: commanded(net, Launch("Idle")),
    "Cancel": lambda net: commanded(net, Cancel("Idle")),
    "a press that fires": pressed(Fire("Idle")),
}
CHANGES = {**{name: do for name, (do, targets) in ACTS.items() if name != "subnet_scope"}, **MORE}


class Town:
    """A tree of nets: ``world`` holds ``room`` in its place ``Rooms`` and ``annex`` in its
    subnet place ``Annex``. ``told`` is every event of the tree, by kind and the net's
    template, in the order an observer attached last hears it."""

    def __init__(self) -> None:
        self.room = spares("Room")
        self.annex = spares("Annex")
        self.world = spares("World", Place("Rooms", Net, [self.room], nested=True), SubnetPlace("Annex", self.annex))
        self.told: list[tuple[str, Optional[str]]] = []

    def nets(self) -> dict[str, Net]:
        return {"room": self.room, "world": self.world, "annex": self.annex}

    def once(self, observed: str, do: Callable[[], Any]) -> list[Optional[Exception]]:
        """Attach an observer to the net ``observed`` that does ``do`` at the first event it
        is told, then one that notes all of the tree's; what ``do`` raised, or ``None``."""
        met: list[Optional[Exception]] = []

        def acts(_event: Any, _path: Any, _net: Net) -> None:
            if met:
                return
            met.append(None)
            try:
                do()
            except Exception as error:
                met[0] = error

        NetOperations.observe(self.nets()[observed], acts)
        NetOperations.observe(self.world, lambda event, _path, net: self.told.append((type(event).__name__, net.template)))
        return met

    def state(self) -> dict[str, tuple]:
        return {
            name: (
                {place.name: (place.token_ids, tuple(place.tokens)) for place in net.places if isinstance(place, Place)},
                dict(net.params), net.switched_off, net.record_events, net._last_pick, net._clock, net._check,
                net._threads, dict(net._live),
            )
            for name, net in self.nets().items()
        }


@pytest.mark.parametrize("target", ["world", "room", "annex"])
@pytest.mark.parametrize("act", list(CHANGES))
def test_a_change_of_a_net_of_its_tree_is_refused_and_nothing_changes(act: str, target: str):
    town = Town()
    if act in ("switch_on", "SwitchOn"):
        NetOperations.switch_off(town.nets()[target], "Idle")
    met = town.once("room", lambda: CHANGES[act](town.nets()[target]))
    before = town.state()
    [added] = NestedNets.put(town.room, "Never", [5])
    [refusal] = met
    assert isinstance(refusal, ReadOnlyError), f"{act} on the {target} was not refused: {refusal!r}"
    label = town.nets()[target].template
    assert (refusal.asked, refusal.net) == ("an observer", label)
    assert str(refusal) == f"{refusal.act} on net {label!r} {ONLY_READS}"
    assert town.told == [("Added", "Room")], "no event but that of the program's put"
    NestedNets.remove(town.room, "Never", added)
    after = town.state()
    assert after == before, "nothing changed"


def test_each_act_is_named():
    said = {}
    for act, do in CHANGES.items():
        town = Town()
        [refusal] = (met := town.once("world", lambda do=do, town=town: do(town.world)), NestedNets.put(town.world, "Never", [5]))[0]
        assert isinstance(refusal, ReadOnlyError)
        said[act] = refusal.act
    assert said == {
        "put": "a put at place 'Spare'", "take": "a take at place 'Spare'", "remove": "a removal at place 'Spare'",
        "replace": "a replacement at place 'Spare'", "set_param": "setting parameter 'speed'",
        "NetParams.set": "setting parameter 'speed'", "switch_off": "switching 'Idle' off",
        "switch_on": "switching 'Idle' on", "fire": "a firing", "fire by name": "firing 'Idle' by name",
        "step": "a step", "take_turn": "a turn", "run": "a run", "run_to_completion": "a run",
        "run_indefinitely": "a run", "launch": "launching 'Idle'", "launch by id": "launching firing 1",
        "cancel": "cancelling 'Idle'", "catch_up": "a catch-up", "cancel_in_flight": "a cancellation",
        "import_marking": "loading a marking", "load_into": "loading a saved form", "drain_events": "draining its events",
        "forget_cursors": "forgetting its cursors",
        "default selector": "choosing with the default selector, which moves its tie-break cursor",
        "record_events": "switching its record of events", "check_kept_answers": "switching its check of what it keeps",
        "autonomous": "changing whether the nets of place 'Spare' are autonomous",
        "the thread limit": "stating the thread limit", "advance": "advancing the clock",
        "set_clock_rate": "setting the clock's rate", "set_clock": "setting the clock",
        "a control": "pressing control 'Add'", "a press that fires": "pressing control 'Do'",
        "Extend": "an Extend at place 'Spare'", "SetTokens": "a SetTokens at place 'Spare'",
        "Remove": "a Remove at place 'Spare'", "Replace": "a Replace at place 'Spare'",
        "SetParam": "setting parameter 'speed'", "SwitchOff": "switching 'Idle' off", "SwitchOn": "switching 'Idle' on",
        "Fire": "firing 'Idle' by name", "Launch": "launching 'Idle'", "Cancel": "cancelling 'Idle'",
    }


def test_a_scope_of_a_subnet_place_is_refused():
    town = Town()
    [refusal] = (met := town.once("world", lambda: ACTS["subnet_scope"][0](town.world)), NestedNets.put(town.world, "Never", [5]))[0]
    assert isinstance(refusal, ReadOnlyError) and refusal.act == "a scope of subnet place 'Annex'"


# --- what stays free ---


def test_reading_is_free():
    town = Town()
    read: list[Any] = []

    def reads(_event: Any, _path: Any, net: Net) -> None:
        for each in town.nets().values():
            read.append((
                list(each.place("Spare").tokens), dict(each.params), each.switched_off, NestedNets.can_fire(each),
                NetOperations.waiting(each), NetOperations.next_due(each), NetOperations.now(each),
                NetOperations.recheck_in(each), NetOperations.firings_in_flight(each), NetJson.save(each),
                each.export_marking(), NetOperations.in_flight_summary(each), NestedNets.token_count(each),
            ))

    NetOperations.observe(town.world, reads, stop_on_failure=True)
    NestedNets.put(town.world, "Never", [5])
    assert len(read) == 3 and town.world.observer_failures == 0


def test_a_copy_an_observer_makes_is_the_observer_s_own():
    """Built, copied, duplicated or unpickled while the original's observer is called."""
    lot = NetOperations.build([Place("Spare", int, [7]), Place("Never", int)], exposed=True)
    copies: list[Net] = []

    def copy(_event: Any, _path: Any, net: Net) -> None:
        for each in (deepcopy(net), NestedNets.duplicate(net), pickle.loads(pickle.dumps(net)), spares("New")):
            NestedNets.put(each, "Spare", [8])
            copies.append(each)

    NetOperations.observe(lot, copy, stop_on_failure=True)
    NestedNets.put(lot, "Never", [5])
    assert [list(each.place("Spare").tokens) for each in copies] == [[7, 8]] * 4


def test_an_observer_attaches_and_detaches():
    town = Town()
    heard: list[str] = []

    def swap(_event: Any, _path: Any, net: Net) -> None:
        NetOperations.unobserve(net, first)
        NetOperations.observe(net, lambda event, _path, _net: heard.append(type(event).__name__))

    first = NetOperations.observe(town.world, swap, stop_on_failure=True)
    NestedNets.put(town.world, "Never", [5, 6])
    assert heard == ["Added"]


def test_an_observer_changes_a_net_of_another_tree():
    town, log = Town(), spares("Log")
    [failure] = (met := town.once("room", lambda: (
        NestedNets.put(log, "Spare", [8]), drive(NetOperations.fire(log, wait=True)),
        commanded(log, Extend("Never", [9])),
    )), NestedNets.put(town.room, "Never", [5]))[0]
    assert failure is None
    assert log.place("Spare").tokens == [7, 8]


def test_an_observer_of_another_tree_changed_within_the_call_is_refused_too():
    """``town``'s observer puts into ``log``, whose observer puts into ``town``."""
    town, log = Town(), spares("Log")
    met: list[ReadOnlyError] = []

    def back(_event: Any, _path: Any, _net: Net) -> None:
        with pytest.raises(ReadOnlyError) as refused:
            NestedNets.put(town.world, "Spare", [8])
        met.append(refused.value)

    NetOperations.observe(log, back, stop_on_failure=True)
    [failure] = (seen := town.once("room", lambda: NestedNets.put(log, "Spare", [8])), NestedNets.put(town.room, "Never", [5]))[0]
    assert failure is None and [each.net for each in met] == ["World"]


def test_a_command_sent_to_a_run_s_inbox_is_applied_after():
    town = Town()
    ctx = RunContext(net=town.world, inbox=asyncio.Queue())
    assert ctx.inbox is not None
    [failure] = (met := town.once("world", lambda: ctx.inbox.put_nowait(Extend("Spare", [8]))), NestedNets.put(town.world, "Never", [5]))[0]
    assert failure is None and town.world.place("Spare").tokens == [7]
    assert Runner.drain_inbox(ctx) == 1 and town.world.place("Spare").tokens == [7, 8]


def test_another_thread_s_transition_function_writes_into_the_net_it_took_meanwhile():
    """While an observer is being told on the loop's thread, a transition function on a
    thread of its own puts into the net its firing took: its firing's write, no observer's."""
    garage = NetOperations.build([Place("Bays", int, port=True)], template="Garage")
    began, told, wrote = threading.Event(), threading.Event(), threading.Event()

    def park(net: Net) -> PassOn:
        began.set()
        told.wait()
        try:
            NestedNets.put(net, "Bays", [5])
        finally:
            wrote.set()
        return PassOn(net)

    net = NetOperations.build([
        Place("Garages", Net, [garage], nested=True), Place("Bell", int),
        Transition("Park", park, inputs=[Arcs.take("net", "Garages", reaches=("Bays",))],
                   outputs=[Arcs.output("net", "Garages", passes_on="net")]),
    ], exposed=True)

    def heard(event: Any, _path: Any, _net: Net) -> None:
        if isinstance(event, Added) and event.place == "Bell":
            told.set()
            wrote.wait()

    async def go() -> None:
        firing = await NetOperations.fire(net, "Park")
        assert firing is not None
        began.wait()
        NetOperations.observe(net, heard)
        NestedNets.put(net, "Bell", [1])
        [outcome] = await NetOperations.wait(net, [firing])
        assert outcome is not None and outcome.landed, outcome

    asyncio.run(go())
    assert garage.place("Bays").tokens == [5]


# --- the failure ---


def test_a_refused_change_is_the_observer_s_failure_and_the_change_is_whole():
    town = Town()

    def puts(_event: Any, _path: Any, net: Net) -> None:
        NestedNets.put(net, "Spare", [8])

    NetOperations.observe(town.world, puts)
    NetOperations.observe(town.world, lambda event, _path, net: town.told.append((type(event).__name__, net.template)))
    NestedNets.put(town.world, "Never", [5, 6])
    assert town.world.observer_failures == 2 and town.told == [("Added", "World")] * 2
    assert town.world.place("Never").tokens == [5, 6] and town.world.place("Spare").tokens == [7]
    NetOperations.observe(town.world, puts, stop_on_failure=True)
    with pytest.raises(ReadOnlyError, match="a put at place 'Spare' on net 'World' is refused: an observer asked"):
        NestedNets.put(town.world, "Never", [1])
    assert town.world.place("Never").tokens == [5, 6, 1]


@pytest.mark.parametrize("raised", [ValueError, KeyboardInterrupt])
def test_the_net_is_free_again_once_its_observer_has_raised(raised: type[BaseException]):
    town = Town()

    def fails(_event: Any, _path: Any, _net: Net) -> None:
        raise raised("stop")

    observation = NetOperations.observe(town.room, fails, stop_on_failure=True)
    with pytest.raises(raised):
        NestedNets.put(town.room, "Never", [5])
    NetOperations.unobserve(town.room, observation)
    for net in town.nets().values():
        NestedNets.put(net, "Spare", [8])
        assert net.place("Spare").tokens == [7, 8]


# --- the net told of goes into no place of another ---


@pytest.mark.parametrize("way", ["put", "build", "a landing"])
def test_the_net_told_of_enters_no_other_net(way: str):
    """Within another net it would go by that net's clock, and be told of as inside it."""
    lot = spares("Lot")
    yard = NetOperations.build([
        Place("Go", int, [1]), Place("Nets", Net, nested=True),
        Transition("Let in", lambda x: lot, inline=True, inputs=[Arcs.take("x", "Go")], outputs=[Arcs.output("net", "Nets")]),
    ], template="Yard", exposed=True)
    met: list[ReadOnlyError] = []

    def enters(_event: Any, _path: Any, net: Net) -> None:
        with pytest.raises(ReadOnlyError) as refused:
            if way == "put":
                NestedNets.put(yard, "Nets", [net])
            elif way == "a landing":
                firing = drive(NetOperations.fire(yard, wait=True))
                raise firing.outcome.error.__cause__
            else:
                NetOperations.build([Place("Nets", Net, [net], nested=True)])
        met.append(refused.value)

    NetOperations.observe(lot, enters, stop_on_failure=True)
    clock = lot._clock
    NestedNets.put(lot, "Never", [5])
    [refusal] = met
    assert (refusal.asked, refusal.net) == ("an observer", "Lot")
    assert yard.place("Nets").tokens == [] and lot._clock is clock and lot._inside is None


# --- async calls: judged where they do their work ---


@pytest.mark.parametrize("call", [NetOperations.fire, NetOperations.step, NetOperations.cancel_in_flight, NetOperations.catch_up])
@pytest.mark.parametrize("eager", [True, False])
def test_a_task_made_in_an_observer_is_refused_only_where_it_runs_within_the_call(eager: bool, call: Callable):
    async def go() -> None:
        net = moving(inline=True)
        tasks: list[asyncio.Task] = []

        def acts(event: Any, _path: Any, told: Net) -> None:
            if isinstance(event, Launched) and not tasks:
                loop = asyncio.get_running_loop()
                tasks.append(asyncio.Task(call(told), loop=loop, eager_start=eager))

        heard = hears(net, acts)
        firing = await NetOperations.fire(net, "Move", wait=True)
        assert firing is not None and firing.outcome is not None and firing.outcome.landed
        assert heard == [("Launched", 1), ("Landed", 1)]
        if eager:
            with pytest.raises(ReadOnlyError):
                await tasks[0]
        else:
            await tasks[0]
        landed = 1 if eager or call in (NetOperations.cancel_in_flight, NetOperations.catch_up) else 2
        assert len(net.place("Out").tokens) == landed

    asyncio.run(go())


@pytest.mark.parametrize("call", ["a fire that waits", "a wait that launched a try"])
def test_a_wait_begun_before_and_stepped_within_the_call_is_refused_and_lands_nothing(call: str):
    """The program steps a call by hand to where it waits for the transition function on a
    thread; an observer steps it on once the function has returned."""
    async def go() -> None:
        goes_on = threading.Event()
        tried: list[int] = []

        def slowly(x: int) -> int:
            tried.append(x)
            if call == "a wait that launched a try" and len(tried) == 1:
                raise ValueError("not yet")
            goes_on.wait()
            return x

        minute = datetime.timedelta(minutes=1)
        net = moving(inline=False, function=slowly, tries=2, wait_between_tries=Timings.after(minute))
        if call == "a fire that waits":
            waiting: Any = NetOperations.fire(net, "Move", wait=True)
        else:
            firing = await NetOperations.fire(net, "Move", wait=True)
            assert firing is not None and firing.between_tries
            NetOperations.advance(net, by=minute)
            waiting = NetOperations.wait(net, [firing])
        waits_on = waiting.send(None)
        [flight] = net._live.values()
        met: list[ReadOnlyError] = []

        def steps(event: Any, _path: Any, _net: Net) -> None:
            if isinstance(event, Added) and not met:
                with pytest.raises(ReadOnlyError) as refused:
                    waiting.send(None)
                met.append(refused.value)

        heard = hears(net, steps)
        goes_on.set()
        await NetOperations.until_returned(net)
        while not waits_on.done():
            await asyncio.sleep(0)
        NestedNets.put(net, "In", [9])
        assert [each.act for each in met] == ["a wait"]
        assert heard == [("Added", None)] and flight.handle.outcome is None, "in flight still"
        await NetOperations.catch_up(net)
        assert flight.handle.outcome is not None and flight.handle.outcome.landed

    asyncio.run(go())


@pytest.mark.parametrize("method, params, act", [
    ("inject", {"place": "Spare", "token": 8}, "an Extend at place 'Spare'"), ("reset", {}, "a reset"),
    ("load", {"net": "lot"}, "a load"),
])
def test_a_request_the_protocol_runner_would_serve_within_the_call_is_refused(method: str, params: dict, act: str):
    nets: list[Net] = []

    @petri_net(name="lot")
    def lot() -> Net:
        nets.append(spares("lot"))
        return nets[-1]

    async def go() -> None:
        owner = Owner(Registry.from_factories([lot]))
        await owner.handle({"id": "1", "method": "load", "params": {"net": "lot"}})
        answers: list[dict] = []

        def asks(_event: Any, _path: Any, _net: Net) -> None:
            answers.append(drive(owner.handle({"id": "2", "method": method, "params": params})).lines[-1])

        NetOperations.observe(nets[0], asks)
        out = await owner.handle({"id": "3", "method": "inject", "params": {"place": "Never", "token": 5}})
        [answer] = answers
        assert answer["error"]["code"] == "internal"
        assert f"ReadOnlyError: {act} on net 'lot' {ONLY_READS}" in answer["error"]["message"]
        assert "result" in out.lines[-1] and nets[0].observer_failures == 0
        state = (await owner.handle({"id": "4", "method": "get_state"})).lines[-1]["result"]
        assert state["generation"] == 1 and nets[0].place("Never").tokens == [5] and nets[0].place("Spare").tokens == [7]

    asyncio.run(go())


# --- what an observer that wrote used to break ---


def moving(inline: bool, function: Callable[[int], int] = lambda x: x, **more: Any) -> Net:
    return NetOperations.build([
        Place("In", int, [1, 2, 3]), Place("Out", int),
        Transition("Move", function, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")], inline=inline, **more),
    ], clock=Clock.simulated(NINE), exposed=True)


def hears(net: Net, acts: Callable[[Any, Any, Net], None]) -> list[tuple[str, Optional[int]]]:
    """Attach ``acts``, then a second observer, whose events, by kind and firing, are given."""
    heard: list[tuple[str, Optional[int]]] = []
    NetOperations.observe(net, acts)
    NetOperations.observe(net, lambda event, _path, _net: heard.append((type(event).__name__, getattr(event, "firing", None))))
    return heard


@pytest.mark.parametrize("inline", [True, False], ids=["inline", "on a thread"])
def test_a_cancel_from_an_observer_leaves_the_firing_to_land(inline: bool):
    """It put an inline firing's token back twice and told ``Failed`` twice, and raised a
    bare ``AssertionError`` out of a fire on a thread."""
    async def go() -> None:
        net = moving(inline)

        def cancels(event: Any, _path: Any, told: Net) -> None:
            if isinstance(event, Launched):
                drive(NetOperations.cancel_in_flight(told))

        heard = hears(net, cancels)
        firing: Optional[Firing] = await NetOperations.fire(net, "Move", wait=True)
        assert firing is not None and firing.outcome is not None and firing.outcome.landed
        assert net.place("In").tokens == [2, 3] and net.place("Out").tokens == [1]
        assert heard == [("Launched", 1), ("Landed", 1)] and net.observer_failures == 1

    asyncio.run(go())


@pytest.mark.parametrize("does", [
    lambda net: NestedNets.put(net, "In", [9]),
    lambda net: drive(NetOperations.fire(net)),
], ids=["puts", "fires"])
def test_every_observer_hears_the_events_in_the_order_they_happen(does: Callable[[Net], Any]):
    async def go() -> None:
        net = moving(inline=True)
        heard = hears(net, lambda event, _path, told: does(told) if getattr(event, "firing", 0) == 1 else None)
        await NetOperations.fire(net, wait=True)
        await NetOperations.fire(net, wait=True)
        assert heard == [("Launched", 1), ("Landed", 1), ("Launched", 2), ("Landed", 2)]

    asyncio.run(go())


def test_a_place_holds_no_more_than_its_capacity_though_an_observer_puts_within_a_put():
    net = NetOperations.build([Place("Bay", int, capacity=2)], exposed=True)

    def puts(_event: Any, _path: Any, told: Net) -> None:
        NestedNets.put(told, "Bay", [8])

    NetOperations.observe(net, puts)
    NestedNets.put(net, "Bay", [5, 6])
    assert net.place("Bay").tokens == [5, 6] and net.observer_failures == 2


def test_an_observer_of_a_net_a_firing_used_up_changes_not_the_net_it_was_taken_from():
    """``Scrap`` writes into the net it took and returns nothing, so the net rests in no
    place as the write is told, within the landing: ``yard``'s tree is still told of."""
    lorry = NetOperations.build([Place("Bays", int, port=True)], template="Lorry", exposed=True)

    def scrap(net: Net) -> None:
        NestedNets.put(net, "Bays", [5])

    yard = NetOperations.build([
        Place("Lorries", Net, [lorry], nested=True), Place("Log", int),
        Transition("Scrap", scrap, inline=True, inputs=[Arcs.take("net", "Lorries", reaches=("Bays",))]),
    ], template="Yard", exposed=True)
    met: list[Any] = []

    def logs(_event: Any, _path: Any, _net: Net) -> None:
        with pytest.raises(ReadOnlyError) as refused:
            NestedNets.put(yard, "Log", [1])
        met.append(refused.value.net)

    NetOperations.observe(lorry, logs, stop_on_failure=True)
    heard = hears(yard, lambda *_told: None)
    asyncio.run(NetOperations.fire(yard, "Scrap", wait=True))
    assert met == ["Yard"] and heard == [("Launched", 1), ("Landed", 1)]


# --- a log handler ---


@pytest.mark.parametrize("act", ["put", "fire by name", "cancel_in_flight"])
def test_a_log_handler_called_for_an_observer_s_failure_changes_no_net_either(act: str):
    """It is called within the call to the observer, in the middle of the change told of."""
    met: list[Optional[Exception]] = []

    class Handler(logging.Handler):
        def emit(self, _record: logging.LogRecord) -> None:
            try:
                CHANGES[act](town.world)
            except ReadOnlyError as refusal:
                met.append(refusal)
            else:
                met.append(None)

    def fails(_event: Any, _path: Any, _net: Net) -> None:
        raise ValueError("stop")

    town, handler, log = Town(), Handler(), logging.getLogger("petritype.core.net_components")
    NetOperations.observe(town.world, fails)
    NetOperations.observe(town.world, lambda event, _path, net: town.told.append((type(event).__name__, net.template)))
    log.addHandler(handler)
    try:
        NestedNets.put(town.world, "Never", [5, 6])
    finally:
        log.removeHandler(handler)
    assert [type(each) for each in met] == [ReadOnlyError] * 2
    assert town.told == [("Added", "World")] * 2 and town.world.place("Spare").tokens == [7]
