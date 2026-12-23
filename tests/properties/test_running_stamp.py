"""``running_stamp`` held to a plain count of the changes of ``running`` (PROTOCOL.md §4):
from line to line it rises by one where ``running`` changes and stays where it does not,
so, counted from 0 at rest, it is odd exactly while the net runs. Two nets, one that
idles at rest and one that stops there, are loaded, reset, started, stopped and driven
in any order, on a clock that stands still, by requests numbered and not: runs end by a
request, at rest, at their ``until``, on a failure of a firing and of a choice, with
firings reserved and between tries."""

import asyncio
import datetime

import pytest
from hypothesis import given
from hypothesis import strategies as st

from petritype import Arcs, Guards, Net, NetOperations, Place, Timings, Transition, petri_net
from petritype.runner.owner import Owner
from petritype.runner.process import Gauges
from petritype.runner.registry import Registry

pytestmark = pytest.mark.property

NINE = "2026-12-23T09:00:00.000Z"
SECOND = datetime.timedelta(seconds=1)
# A job ``Work`` and ``Repair`` fail at every try, and one ``Work``'s guard fails for.
FAILS, UNDECIDED = 0, -1


def work(job: int) -> int:
    if job == FAILS:
        raise ValueError("the job fails")
    return job


def decided(job: int) -> bool:
    if job == UNDECIDED:
        raise LookupError("the guard fails")
    return True


def office() -> Net:
    return NetOperations.build([
        Place("Jobs", int, [1], port=True), Place("Done", int), Place("Forms", int, [1], port=True),
        Place("Signed", int), Place("Bells", int, [1], port=True), Place("Repairs", int, port=True),
        Transition("Work", work, inline=True, guard=Guards.function(decided),
                   inputs=[Arcs.take("job", "Jobs")], outputs=[Arcs.output("done", "Done")]),
        Transition("Repair", work, inline=True, tries=2, wait_between_tries=Timings.after(SECOND),
                   inputs=[Arcs.take("job", "Repairs")], outputs=[Arcs.output("done", "Done")]),
        Transition("Sign", lambda form: form, inline=True, waits_for_launch=True,
                   inputs=[Arcs.take("form", "Forms")], outputs=[Arcs.output("signed", "Signed")]),
        Transition("Ring", lambda bell: None, inline=True, timing=Timings.after(2 * SECOND),
                   inputs=[Arcs.take("bell", "Bells")]),
    ])


@petri_net(name="idles", mode="24/7")
def idles() -> Net:
    return office()


@petri_net(name="stops", mode="manual")
def stops() -> Net:
    return office()


REGISTRY = Registry.from_factories([idles, stops])


def load(net: str) -> tuple[str, dict]:
    return "load", {"net": net, "clock": {"kind": "simulated", "start": NINE}}


# Half of what is asked starts the net or brings it a token, so that most runs end by themselves.
STARTED = st.sampled_from([("start", {}), ("start", {}), ("start", {"until": "2026-12-23T09:00:03.000Z"})])
BROUGHT = st.tuples(st.sampled_from(["Jobs", "Repairs", "Forms", "Bells"]), st.sampled_from([FAILS, UNDECIDED, 1])).map(
    lambda brought: ("inject", {"place": brought[0], "token": brought[1]}),
)
OTHER = st.sampled_from([
    ("stop", {}), ("reset", {}), load("idles"), load("stops"), load("nowhere"), ("fire", {}),
    ("fire", {"transition": "Work"}), ("step", {}), ("launch", {"transition": "Sign"}),
    ("cancel", {"transition": "Sign"}), ("switch_off", {"transition": "Work"}), ("switch_on", {"transition": "Work"}),
    ("advance", {}), ("advance", {"by": 1}), ("get_state", {}),
])
ASKED = st.one_of(STARTED, BROUGHT, OTHER, OTHER)
NUMBERED = st.one_of(st.just({}), st.just({}), st.builds(
    lambda viewer, number: {"viewer": viewer, "request_number": number},
    st.sampled_from(["anna", "ben"]), st.integers(min_value=1, max_value=9),
))


def told(line: dict) -> list[tuple[bool, int]]:
    """The pairs a line says: a notification's, that of the event a ``nested`` wraps, a
    result's, and an ``overtaken``'s; none for another error."""
    body = line.get("params") or line.get("result") or line["error"].get("data") or {}
    pairs = [(body["running"], body["running_stamp"])] if "running_stamp" in body else []
    return pairs + (told(body["event"]) if line.get("method") == "nested" else [])


@given(st.sampled_from(["idles", "stops"]), st.lists(st.tuples(ASKED, NUMBERED), min_size=10, max_size=30))
def test_running_stamp_is_odd_exactly_while_the_net_runs(net: str, asked: list) -> None:
    async def lines_of(owner: Owner, request: dict):
        """Each batch of lines the request causes, each wake and turn followed."""
        out = await owner.handle(request)
        launches = list(out.launches)
        yield out.lines
        while launches:
            out = await owner.completed(await launches.pop(0).coroutine)
            launches.extend(out.launches)
            yield out.lines

    async def go() -> None:
        owner = Owner(REGISTRY)
        running, stamp = False, 0
        for index, ((method, params), numbers) in enumerate([(load(net), {}), *asked]):
            request = {"id": str(index), "method": method, "params": {**params, **numbers}}
            async for lines in lines_of(owner, request):
                pairs = [pair for line in lines for pair in told(line)]
                beat = Gauges.of(owner).heartbeat()
                assert beat is not None
                for now, counted in [*pairs, *told(beat)]:
                    stamp += now is not running
                    running = now
                    assert counted == stamp and counted % 2 == int(now), (request, lines)

    asyncio.run(go())
