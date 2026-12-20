"""A transition function asks for its firing through its own signature, by an
argument named ``firing``, as it asks for a net parameter by its name: it is
handed a read-only ``FiringInfo`` with the firing's id, the real time left before its
limit, and whether the engine has abandoned it. A transition function that does not
ask is called as before. An input arc, a constant or a net parameter named ``firing``
is refused when the net is built, since the transition function would be handed one
for the other."""

import asyncio
import datetime
import threading

import pytest
from pydantic import ValidationError

from petritype import (
    Arcs,
    Clock,
    ExecutionMode,
    FiringInfo,
    Launched,
    ManualTime,
    Net,
    NetOperations,
    Place,
    RunContext,
    Runner,
    Transition,
)
from petritype.core.net_components import AbandonedFunctions
from firing_helpers import fire_and_land


def one_step(function, tokens=(1,), clock=None, **transition) -> Net:
    return NetOperations.build([
        Place("In", int, list(tokens)),
        Place("Out", int),
        Transition("Work", function, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")], **transition),
    ], record_events=True, exposed=True, clock=clock)


def sync_function(seen: list):
    def function(x: int, firing: FiringInfo) -> int:
        seen.append((firing.id, firing.real_time_left, firing.abandoned))
        return x
    return function


def async_function(seen: list):
    async def function(x: int, firing: FiringInfo) -> int:
        seen.append((firing.id, firing.real_time_left, firing.abandoned))
        return x
    return function


FUNCTIONS = {
    "on a thread": (sync_function, {}),
    "inline": (sync_function, {"inline": True}),
    "async": (async_function, {}),
}


@pytest.mark.parametrize("mode", [ExecutionMode.SEQUENTIAL, ExecutionMode.CONCURRENT])
@pytest.mark.parametrize("kind", FUNCTIONS)
def test_a_transition_function_that_asks_is_handed_its_firing(kind, mode):
    seen: list = []
    make, settings = FUNCTIONS[kind]
    net = one_step(make(seen), tokens=(1, 2), real_time_limit=10, **settings)
    asyncio.run(Runner.run(RunContext(net=net, mode=mode)))
    launched = [event.firing for event in net.drain_events() if isinstance(event, Launched)]
    assert sorted(firing for firing, _left, _abandoned in seen) == sorted(launched) == [1, 2]
    assert all(0 < left <= 10 for _firing, left, _abandoned in seen)
    assert not any(abandoned for _firing, _left, abandoned in seen)


def test_the_firing_is_read_only():
    kept: list = []

    def function(x: int, firing: FiringInfo) -> int:
        kept.append(firing)
        for name, value in (("id", 9), ("abandoned", True), ("real_time_left", 1.0), ("_ids", None)):
            with pytest.raises(AttributeError):
                setattr(firing, name, value)
        with pytest.raises(AttributeError):
            del firing.id
        return x

    net = one_step(function)
    asyncio.run(fire_and_land(net))
    assert net.place("Out").tokens == [1] and kept[0].id == 1
    assert repr(kept[0]).startswith("FiringInfo(id=1, ")


def test_an_abandoned_transition_function_learns_that_it_was_abandoned_and_has_no_time_left():
    """Real time is moved past the limit by hand once the transition function has
    begun: a transition function that has not begun by then never runs."""
    begun, abandoned, done = threading.Event(), threading.Event(), threading.Event()
    seen: list = []
    source = ManualTime(datetime.datetime(2026, 12, 12, 9, tzinfo=datetime.timezone.utc))

    def function(x: int, firing: FiringInfo) -> int:
        begun.set()
        while not firing.abandoned:
            if abandoned.wait(0.005):
                break
        seen.append((firing.abandoned, firing.real_time_left))
        done.set()
        return x

    net = one_step(function, clock=Clock.real(source), real_time_limit=0.03)

    async def go():
        firing = await NetOperations.fire(net)
        assert firing is not None
        assert await asyncio.to_thread(begun.wait, 5), "the transition function began"
        source.move_on(datetime.timedelta(seconds=1))
        [outcome] = await NetOperations.wait(net, [firing])
        assert outcome is not None and outcome.kind == "timed_out"
        assert done.wait(2)
        for record in AbandonedFunctions.of(net):
            await asyncio.wait_for(AbandonedFunctions.returned(record), 5)
        await NetOperations.catch_up(net)  # the next call on the net tells the return
        assert AbandonedFunctions.of(net) == ()

    asyncio.run(go())
    assert seen == [(True, 0.0)]


def test_a_transition_function_that_does_not_ask_is_called_as_before():
    handed: list = []

    def function(x: int, **rest) -> int:
        handed.append(rest)
        return x

    net = one_step(function, kwargs={"scale": 2})
    asyncio.run(fire_and_land(net))
    assert handed == [{"scale": 2}], "no firing is handed to a transition function that did not name it"


@pytest.mark.parametrize("where", ["an input arc", "a constant", "a net parameter"])
def test_the_name_firing_is_kept_for_the_firing(where):
    def function(firing: int) -> int:
        return firing

    with pytest.raises(ValidationError, match="'firing', which is the argument by which a transition function asks for its firing"):
        if where == "an input arc":
            Transition("Work", function, inputs=[Arcs.take("firing", "In")])
        elif where == "a constant":
            Transition("Work", lambda x: x, kwargs={"firing": 1}, inputs=[Arcs.take("x", "In")])
        else:
            NetOperations.build([Place("In", int)], params={"firing": 1})
