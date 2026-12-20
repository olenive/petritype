"""Interactive traffic monitor (toy).

A net samples a traffic level every five minutes and classifies it. `AutoSample`
has no input arcs, so it is always enabled; its timing, `Timings.every(SAMPLE_EVERY)`,
makes it due every five minutes on the net's clock, drawn as the row `every 5min`.
The net goes by a simulated clock that stands still at 09:00: a run given `until`
moves it to each instant something is due, fires what is due there, and ends with
the clock at `until`. A firing tells its transition function the instant it was due
(`FiringInfo.due_at`), so a sample reads the level for that instant and is stamped
with it, and the function keeps nothing between firings.

At any point the program, the driver below or the companion notebook's Inject
button, puts a UserRequest at `Requests` to override with a level of its own: an
`Extend` on a `RunContext`'s inbox, which the `Runner` applies between firings.
`Requests` is the net's port: the net is encapsulated, as every net not declared
exposed is, so a write from outside lands there and nowhere else. Three priorities
order what is firable at one instant: `InjectReading` (2) holds back `Classify`
(1), which holds back `AutoSample` (0), so a pending request goes first, then the
readings waiting to be classified, then a sample that is due: "throw a switch"
responsiveness, without preemption.

The key pattern: the user supplies only a simple, validated scalar (a float),
but token *construction* stays inside the net. `inject_reading` is an ordinary
transition whose constrained return type (Reading) guarantees a well-formed
token -- exactly as `auto_sample` does for API-sourced data. The net owns the
typing, not the caller.

Run the headless demo from the repository root:
    uv run python examples/toy/interactive_traffic_monitor.py

For a live UI (run five minutes at a time, slider + inject button), see the
companion marimo notebook `interactive_traffic_monitor_notebook.py`.
"""

import asyncio
import math
from datetime import datetime, timedelta, timezone

from pydantic import BaseModel

from petritype import (
    Arcs, Clock, Extend, FiringInfo, Net, NetOperations, Place, RunContext, Runner, Timings, Transition,
)

ANOMALY_THRESHOLD = 0.8
START = datetime(2026, 12, 12, 9, 0, tzinfo=timezone.utc)  # the net's clock reads this when built
SAMPLE_EVERY = timedelta(minutes=5)


class UserRequest(BaseModel):
    level: float  # the only thing crossing the boundary: a simple, validated scalar


class Reading(BaseModel):
    level: float
    source: str  # "auto" | "user"
    at: datetime  # on the net's clock: the instant a sample was due, or a request was handled


class Classification(BaseModel):
    level: float
    source: str
    at: datetime
    verdict: str  # "ok" | "ANOMALY"


def traffic_at(instant: datetime) -> float:
    """A stand-in for the traffic API: the level at an instant, rising and falling
    within each hour between 0.3 and 0.7."""
    return round(0.5 + 0.2 * math.sin((instant.minute + instant.second / 60) * math.pi / 30), 3)


def auto_sample(firing: FiringInfo) -> Reading:
    """Source transition (no inputs), due every five minutes: a routine reading
    'from the API' for the instant its firing was due."""
    due_at = firing.due_at
    assert due_at is not None, "the firing of a timed transition tells the instant it was due"
    return Reading(level=traffic_at(due_at), source="auto", at=due_at)


def inject_reading(request: UserRequest, firing: FiringInfo) -> Reading:
    """Builder transition: turn the user's parameter into a Reading, just as
    auto_sample produces an API reading. The constrained return type means the
    net -- not the caller -- guarantees a well-formed token."""
    return Reading(level=request.level, source="user", at=firing.launched_at)


def classify(reading: Reading) -> Classification:
    verdict = "ANOMALY" if reading.level > ANOMALY_THRESHOLD else "ok"
    return Classification(level=reading.level, source=reading.source, at=reading.at, verdict=verdict)


def build_interactive_monitor() -> Net:
    """A pending user injection wins, then classifying pending readings, then a
    sample that is due: the injected input acted on before the net generates
    anything new."""
    return NetOperations.build([
        # === PLACES ===
        Place("Requests", UserRequest, port=True),  # external input lands here: the port
        Place("Readings", Reading),
        Place("Log", Classification),

        # === TRANSITIONS ===
        Transition(
            "AutoSample", auto_sample, timing=Timings.every(SAMPLE_EVERY),
            outputs=[Arcs.output("readings", "Readings")],
        ),
        Transition(
            "InjectReading", inject_reading, priority=2,
            inputs=[Arcs.take("request", "Requests")],
            outputs=[Arcs.output("readings", "Readings")],
        ),
        Transition(
            "Classify", classify, priority=1,
            inputs=[Arcs.take("reading", "Readings")],
            outputs=[Arcs.output("log", "Log")],
        ),
    ], clock=Clock.simulated(START))


async def main() -> Net:
    ctx = RunContext(net=build_interactive_monitor(), inbox=asyncio.Queue())

    # 1. A run until 09:15: samples due at 09:05, 09:10 and 09:15, each classified.
    await Runner.run(ctx, until=START + 3 * SAMPLE_EVERY)

    # 2. The user "throws a switch": an arbitrary high level, put at the port as an
    #    Extend on the inbox. The Runner applies it before its next firing.
    ctx.inbox.put_nowait(Extend("Requests", [UserRequest(level=0.97)]))

    # 3. A run until 09:20: the injection is handled first, at 09:15, and
    #    classified; then the sample due at 09:20.
    await Runner.run(ctx, until=START + 4 * SAMPLE_EVERY)

    log = ctx.net.place("Log").tokens
    print(f"\nLog, the net's clock at {NetOperations.now(ctx.net):%H:%M}:")
    for entry in log:
        print(f"  {entry.at:%H:%M} {entry.source:5} level={entry.level:.3f} -> {entry.verdict}")
    return ctx.net


if __name__ == "__main__":
    asyncio.run(main())
