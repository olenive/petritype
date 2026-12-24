"""An abandoned transition function's own net is its own. Once its firing has ended from
outside while it runs on, cancelled, out of time or past its deadline, every change it
asks of a net of the tree it was fired in is refused at once, as before, naming the act,
the net, the transition and why its firing ended, and its readings of that tree are
refused as before. A net it built itself, which no place of that tree holds, is in a
tree of its own: it may put into it, take, set a parameter or a switch, fire it, step it,
launch and cancel there, wait, catch up, run it, load it and read it. Nothing of it
reaches the tree, since whatever the function returns is refused, and nothing of the
tree moves into it: a token is in one place, so the net the function was handed, which
its firing holds or a place holds again, is refused to a net it built.

``Park``, on a thread, takes a garage, reaching its port ``Bay``. It builds ``Shelf``,
says it has begun and waits at a gate; the test ends its firing, then lets it go on.
Functions wait at events the test sets, and time moves only by hand."""

import asyncio
import datetime
import threading
from typing import Any, Callable

import pytest

from petritype import (
    Arcs, Clock, ExecutionMode, Failed, FunctionReturned, ManualTime, Net, NestedNets, NetOperations,
    NotCarriedError, PassOn, Place, ReadOnlyError, RunContext, Runner, SubnetPlace, Timings, Transition,
)
from tests.test_a_write_past_its_firing_s_limit_is_refused_at_once import WHY, garage, refusal_words

NINE = datetime.datetime(2026, 12, 21, 9, tzinfo=datetime.timezone.utc)
REACH = [Arcs.reach("Bay", at_most="any", removes_at_most="any")]


def shelf() -> Net:
    """A net a function builds: ``Double`` and ``Hold``, inline, the second waiting for
    its launch, and the subnet place ``Back``, whose subnet's port is ``Door``."""
    back = NetOperations.build([Place("Door", int, port=True)], exposed=True, template="Back")
    return NetOperations.build([
        Place("In", int, [1, 2, 3, 4]), Place("Out", int), Place("Asks", int, [10, 20]), SubnetPlace("Back", back),
        Transition("Double", lambda x, k: x * k, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")],
                   inline=True),
        Transition("Hold", lambda a: a, inputs=[Arcs.take("a", "Asks")], outputs=[Arcs.output("y", "Out")],
                   inline=True, waits_for_launch=True),
    ], params={"k": 2}, exposed=True, template="Shelf")


def on_its_own_net(built: Net) -> dict[str, Callable[[], Any]]:
    """Every act asked of a net built by the function, by name, in order; an async call
    runs on a loop of the function's thread's own."""

    def scope() -> None:
        with NestedNets.subnet_scope(built, "Back") as back:
            NestedNets.put(back, "Door", [5])

    def reserve_and_cancel() -> None:
        assert asyncio.run(NetOperations.fire(built, "Hold")) is not None
        asyncio.run(NetOperations.cancel(built, "Hold"))

    def reserve_and_launch() -> None:
        assert asyncio.run(NetOperations.fire(built, "Hold")) is not None
        asyncio.run(NetOperations.launch(built, "Hold"))

    def reserve_and_cancel_in_flight() -> None:
        assert asyncio.run(NetOperations.fire(built, "Hold")) is not None
        assert len(asyncio.run(NetOperations.cancel_in_flight(built))) == 1

    def reserve_and_catch_up() -> None:
        handle = asyncio.run(NetOperations.fire(built, "Hold"))
        asyncio.run(NetOperations.catch_up(built))
        asyncio.run(NetOperations.wait(built, [handle]))
        asyncio.run(NetOperations.cancel(built, "Hold"))

    def step_and_cancel() -> None:
        step = asyncio.run(NetOperations.step(built, wait=True))
        assert sorted(firing.transition for firing in step) == ["Double", "Hold"]
        asyncio.run(NetOperations.cancel(built, "Hold"))

    def run_once() -> None:
        NetOperations.switch_off(built, "Hold")
        asyncio.run(Runner.run(RunContext(net=built, mode=ExecutionMode.SEQUENTIAL), stop_after_n_firings=1))

    return {
        "a put": lambda: NestedNets.put(built, "In", [5]),
        "a take": lambda: NestedNets.take(built, "In"),
        "a removal": lambda: NestedNets.remove(built, "In", built.place("In")._token_ids[0]),
        "a replacement": lambda: NestedNets.replace(built, "In", built.place("In")._token_ids[0], 6),
        "a parameter": lambda: NestedNets.set_param(built, "k", 3),
        "a switch": lambda: (NetOperations.switch_off(built, "Double"), NetOperations.switch_on(built, "Double")),
        "a scope": scope,
        "its record of events": lambda: setattr(built, "record_events", True),
        "draining its events": lambda: built.drain_events(),
        "its check of what it keeps": lambda: NetOperations.check_kept_answers(
            built, NetOperations.checks_kept_answers(built),
        ),
        "a fire": lambda: asyncio.run(NetOperations.fire(built, "Double", wait=True)),
        "a launch": reserve_and_launch,
        "a cancel": reserve_and_cancel,
        "a catch-up and a wait": reserve_and_catch_up,
        "a cancellation": reserve_and_cancel_in_flight,
        "a step": step_and_cancel,
        "a run": run_once,
        "a load": lambda: built.import_marking(built.export_marking()),
        "a reading": lambda: NetOperations.firings_in_flight(built),
    }


class Abandoned:
    """``Garages -(Park)-> Garages`` on a clock read from ``source``: a real one, with a
    real-time limit of 5 s, or, for ``"deadline_passed"``, a simulated one that moves
    with it, with a net-time deadline a minute after the launch. ``Park``'s function
    builds ``Shelf``, says it has begun and waits at ``gate``; then it asks every act on
    ``Shelf`` and, of its own tree, a put into the bay, a parameter of its net, a fire of
    its net and a reading of its net, keeping what each came to, and returns."""

    def __init__(self, ended: str) -> None:
        self.ended = ended
        self.source = ManualTime(NINE)
        self.began, self.gate, self.done = threading.Event(), threading.Event(), threading.Event()
        self.answers: dict[str, Any] = {}
        self.tree: dict[str, BaseException] = {}
        self.built: list[Net] = []
        clock = Clock.simulated(NINE, rate=1, source=self.source) if ended == "deadline_passed" \
            else Clock.real(self.source)
        limits: dict[str, Any] = {"real_time_limit": 5} if ended == "timed_out" else {
            "net_time_deadline": Timings.after(datetime.timedelta(minutes=1)),
        } if ended == "deadline_passed" else {}
        self.garage = garage()
        self.net = NetOperations.build([
            Place("Garages", Net, [self.garage], nested=True),
            Transition("Park", self.park, inputs=[Arcs.take("garage", "Garages", reaches=REACH)],
                       outputs=[Arcs.output("back", "Garages", passes_on="garage")], **limits),
        ], params={"lane": 1}, clock=clock, record_events=True, template="Lot")
        self.garage.drain_events()

    def park(self, garage: Net) -> PassOn[Net]:
        built = shelf()
        self.built.append(built)
        self.began.set()
        assert self.gate.wait(5), "the test never opened the gate"
        for act, ask in on_its_own_net(built).items():
            try:
                ask()
            except Exception as error:  # noqa: BLE001 - what each act came to is the test's to read
                self.answers[act] = error
            else:
                self.answers[act] = None
        for act, ask in {
            "a put at place 'Bay'": lambda: NestedNets.put(garage, "Bay", ["car"]),
            "setting parameter 'lane'": lambda: NestedNets.set_param(self.net, "lane", 2),
            "firing 'Park' by name": lambda: asyncio.run(NetOperations.fire(self.net, "Park")),
            "a reading": lambda: NetOperations.firings_in_flight(self.net),
        }.items():
            try:
                ask()
            except Exception as error:  # noqa: BLE001
                self.tree[act] = error
        self.done.set()
        return PassOn(garage)

    async def end_and_let_go(self) -> None:
        firing = await NetOperations.fire(self.net, "Park")
        assert firing is not None
        assert await asyncio.to_thread(self.began.wait, 5), "Park never began"
        if self.ended == "cancelled":
            await NetOperations.cancel_in_flight(self.net)
        else:
            self.source.move_on(datetime.timedelta(minutes=2))
            await NetOperations.catch_up(self.net)
        assert firing.outcome is not None and firing.outcome.kind == self.ended
        self.gate.set()
        assert await asyncio.to_thread(self.done.wait, 5), "Park never finished"
        [record] = [record for record in self.net._abandoned]
        assert await asyncio.to_thread(record.returned.wait, 5)
        await NetOperations.catch_up(self.net)


@pytest.mark.parametrize("ended", ["cancelled", "timed_out", "deadline_passed"])
def test_an_abandoned_function_does_as_it_will_with_a_net_it_built(ended: str):
    """Every act on ``Shelf`` is done: what each changed is there to see."""
    abandoned = Abandoned(ended)
    asyncio.run(abandoned.end_and_let_go())
    assert abandoned.answers == {act: None for act in on_its_own_net(shelf())}, abandoned.answers
    [built] = abandoned.built
    assert built.params["k"] == 3
    # 5 put, 1 taken, 2 removed, 3 replaced by 6; then 6, 4 and 5 doubled by 3, by the fire, the step and the run.
    assert built.place("In").tokens == []
    assert built.place("Out").tokens == [18, 10, 12, 15], "and 10 launched"
    assert built.place("Asks").tokens == [20], "back from each cancel, the step's reservation's among them"
    back = built.subnet("Back")
    assert back is not None and back.place("Door").tokens == [5]
    assert built.record_events


@pytest.mark.parametrize("ended", ["cancelled", "timed_out", "deadline_passed"])
def test_every_change_it_asks_of_its_tree_is_still_refused_and_nothing_reaches_it(ended: str):
    """Of the tree it was fired in, each change is refused with ``ReadOnlyError``, saying
    the act, the net, the transition and why the firing ended, and a reading with
    ``NotCarriedError``. The firing failed as it ended, the garage is back as it was, the
    net's parameter is unchanged, and the return is told with no error."""
    abandoned = Abandoned(ended)
    asyncio.run(abandoned.end_and_let_go())
    net = abandoned.net
    told = net.drain_events()
    [failed] = [event for event in told if isinstance(event, Failed)]
    assert (failed.kind, failed.abandoned) == (ended, True)
    for act in ("a put at place 'Bay'", "setting parameter 'lane'", "firing 'Park' by name"):
        refusal = abandoned.tree[act]
        assert isinstance(refusal, ReadOnlyError), (act, refusal)
        where = "Garage" if act.endswith("'Bay'") else "Lot"
        assert str(refusal) == refusal_words(failed.firing, WHY[ended], act, where), act
    assert isinstance(abandoned.tree["a reading"], NotCarriedError)
    [returned] = [event for event in told if isinstance(event, FunctionReturned)]
    assert returned.error is None
    [back] = net.place("Garages").tokens
    assert back.place("Bay").tokens == ["Old car"] and abandoned.garage.drain_events() == []
    assert net.params["lane"] == 1


# What a put of the garage into a net the function built is refused with, as the garage stood then.
ONE_PLACE = "a token is in one place, and a net is carried by one token alone"
PUT_WHILE_HELD = (
    "a put into place 'Racks' is refused: a token that carries a net, net: 1, enters with a net that a firing holds, "
    f"net 'Garage', taken with its token by firing 1 of transition 'Park' of net 'Lot': {ONE_PLACE}. Once that firing "
    "has ended, take it out of whichever place holds it then, or use a copy, NestedNets.duplicate(token)."
)
PUT_ONCE_BACK = (
    "a put into place 'Racks' is refused: a token that carries a net, net: 1, enters with a net that rests in a place, "
    f"net 'Garage', in place 'Garages' of net 'Lot': {ONE_PLACE}. Take it out of its place first, or use a copy, "
    "NestedNets.duplicate(token)."
)


@pytest.mark.parametrize("when", ["before its firing ends", "after a cancel put it back", "after its firing landed"])
def test_a_net_of_its_tree_is_never_put_into_a_net_it_built(when):
    """``Park`` builds ``Racks`` and puts the garage it was handed there: while its firing
    holds the garage; abandoned, once a cancel has put the garage back in ``Garages``; and,
    from a thread it started, once its firing has landed the garage there. A token is in
    one place, so each put is refused and ``Racks`` stays empty. The garage stays of the
    tree it was fired in: abandoned, the function's put into its bay is refused too, and
    nothing reaches the tree."""
    gate, began, done = threading.Event(), threading.Event(), threading.Event()
    answers: dict[str, BaseException] = {}
    racks: list[Net] = []
    held = garage()

    def put_it(garage: Net, into_the_bay: bool) -> None:
        built = NetOperations.build([Place("Racks", Net, nested=True)], exposed=True, template="Racks")
        racks.append(built)
        try:
            NestedNets.put(built, "Racks", [garage])
        except ValueError as refusal:
            answers["racks"] = refusal
        if into_the_bay:
            try:
                NestedNets.put(garage, "Bay", ["car"])
            except ReadOnlyError as refusal:
                answers["bay"] = refusal
        done.set()

    def park(garage: Net) -> PassOn[Net]:
        began.set()
        if when == "after its firing landed":
            threading.Thread(target=lambda: gate.wait(5) and put_it(garage, False)).start()
        else:
            if when == "after a cancel put it back":
                assert gate.wait(5), "the test never opened the gate"
            put_it(garage, when == "after a cancel put it back")
        return PassOn(garage)

    net = NetOperations.build([
        Place("Garages", Net, [held], nested=True),
        Transition("Park", park, inputs=[Arcs.take("garage", "Garages", reaches=REACH)],
                   outputs=[Arcs.output("back", "Garages", passes_on="garage")]),
    ], template="Lot")

    async def go() -> None:
        firing = await NetOperations.fire(net, "Park")
        assert firing is not None
        assert await asyncio.to_thread(began.wait, 5), "Park never began"
        if when == "after a cancel put it back":
            await NetOperations.cancel_in_flight(net)
            gate.set()
            [record] = list(net._abandoned)
            assert await asyncio.to_thread(record.returned.wait, 5)
            await NetOperations.catch_up(net)
            assert firing.outcome is not None and firing.outcome.kind == "cancelled"
        else:
            [outcome] = await NetOperations.wait(net, [firing])
            assert outcome is not None and outcome.landed
            gate.set()
        assert await asyncio.to_thread(done.wait, 5), "the put was never asked"

    asyncio.run(go())
    refused = PUT_WHILE_HELD if when == "before its firing ends" else PUT_ONCE_BACK
    assert isinstance(answers.get("racks"), ValueError) and str(answers["racks"]) == refused
    [built] = racks
    assert built.place("Racks").tokens == [] and net.place("Garages").tokens == [held]
    assert held.place("Bay").tokens == ["Old car"], "nothing reaches the tree"
    if when == "after a cancel put it back":
        assert isinstance(answers.get("bay"), ReadOnlyError), "a change to its tree is refused"
