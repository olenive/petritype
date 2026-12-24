"""The shared conformance net ``bakery`` (PROTOCOL.md §5.1, §5.2, §6.3, §7, §11): timed
transitions and a net-time deadline on a clock that stands still, so that the transcripts
show what the wire tells of time: each timing as declared, since when a transition has been
enabled and when it is due, the next instant anything is due, a firing refused before it is
due, ``advance`` refused while something is due, a parameter that moves a due instant, due
order, a firing's due instant and deadline, runs that go until an instant or stop to wait
for the clock, and the instant at which a transition that reads outside state is asked again.

Its names, places, transitions, parameter, seed and timings match its Rust twin's (PROTOCOL.md
§11). Every token is a string, every arc is named ``token``, and every transition function
passes its token on to its output place. The net is declared exposed, so that a transcript
injects into any place.

- ``Rest`` takes from ``Kneaded`` to ``Rested``; its timing is the designer's ``rested``, due
  ``rising`` after its start.
- ``Rise`` takes from ``Shaped`` to ``Risen``; its timing is ``after(rising)``.
- ``Stir`` takes from ``Starter`` back to ``Starter``, every 30 minutes from 06:10 UTC, at
  priority 1, above every other transition's 0.
- ``Open`` takes from ``Door`` back to ``Door``, daily at 07:30 at +01:00, and waits for its
  launch.
- ``Proof`` takes from ``Tray`` to ``Proofed``, and must land within ``proving`` of its launch
  on the net's clock, its net-time deadline ``after(proving)``; its function, on a thread, is
  held open until a ``Ring`` lets it go, so that a step that launches both lands both.
- ``Ring`` takes from ``Bell`` to ``Rung``, untimed; its function lets one ``Proof`` go.
- ``Look`` takes from ``Window`` to ``Lit``; its guard, the designer's ``dark``, is always
  false, and reads outside state, ``the daylight``, asked again every 12 hours.

Every transition function but ``Proof``'s is inline, so a step that launches several tells
them in one order. ``Shaped``, ``Starter``, ``Door`` and ``Window`` start with one token each;
the others start empty. ``rising`` and ``proving`` are lengths, an hour and five minutes unless the load
says otherwise.
"""

import threading
from datetime import datetime, timedelta, timezone

from petritype import (
    Arcs, ExternalState, Guards, Net, NetOperations, Parameter, PassOn, Place, Timings, Transition, petri_net,
)

# How long ``Proof``'s function waits for a ``Ring`` before it gives up, in seconds of real
# time: far longer than any transcript, so that only a ``Ring`` lets it go there.
HELD_AT_MOST = 30.0


def rested(start: datetime, rising: timedelta) -> datetime:
    """The designer's timing of ``Rest``: due ``rising`` after its start."""
    return start + rising


def dark(token: str) -> bool:
    """The guard of ``Look``: it never gets light."""
    return False


def passed_on(token: str) -> PassOn[str]:
    """The transition function of every transition but ``Proof`` and ``Ring``."""
    return PassOn(token)


@petri_net(
    name="bakery",
    description="Dough rests and rises, a starter is stirred, the door opens, and buns proof until the bell",
    mode="manual",
)
def bakery(rising: timedelta = timedelta(hours=1), proving: timedelta = timedelta(minutes=5)) -> Net:
    oven = threading.Semaphore(0)

    def proof(token: str) -> PassOn[str]:
        """Held open until a ``Ring`` lets it go."""
        if not oven.acquire(timeout=HELD_AT_MOST):
            raise TimeoutError("no bell rang")
        return PassOn(token)

    def ring(token: str) -> PassOn[str]:
        """Lets one ``Proof`` go, now or when one next starts."""
        oven.release()
        return PassOn(token)

    return NetOperations.build([
        Place("Kneaded", str), Place("Rested", str),
        Place("Shaped", str, ["loaf"]), Place("Risen", str),
        Place("Starter", str, ["starter"]),
        Place("Door", str, ["door"]),
        Place("Tray", str), Place("Proofed", str),
        Place("Bell", str), Place("Rung", str),
        Place("Window", str, ["window"]), Place("Lit", str),
        Transition("Rest", passed_on, inputs=[Arcs.take("token", "Kneaded")],
                   outputs=[Arcs.output("token", "Rested", passes_on="token")],
                   inline=True, timing=Timings.function(rested)),
        Transition("Rise", passed_on, inputs=[Arcs.take("token", "Shaped")],
                   outputs=[Arcs.output("token", "Risen", passes_on="token")],
                   inline=True, timing=Timings.after(Parameter("rising"))),
        Transition("Stir", passed_on, inputs=[Arcs.take("token", "Starter")],
                   outputs=[Arcs.output("token", "Starter", passes_on="token")], inline=True, priority=1.0,
                   timing=Timings.every(timedelta(minutes=30), anchor=datetime(2026, 12, 12, 6, 10, tzinfo=timezone.utc))),
        Transition("Open", passed_on, inputs=[Arcs.take("token", "Door")],
                   outputs=[Arcs.output("token", "Door", passes_on="token")],
                   inline=True, waits_for_launch=True, timing=Timings.daily_at("07:30", "+01:00")),
        Transition("Proof", proof, inputs=[Arcs.take("token", "Tray")],
                   outputs=[Arcs.output("token", "Proofed", passes_on="token")],
                   net_time_deadline=Timings.after(Parameter("proving"))),
        Transition("Ring", ring, inputs=[Arcs.take("token", "Bell")],
                   outputs=[Arcs.output("token", "Rung", passes_on="token")],
                   inline=True),
        Transition("Look", passed_on, inputs=[Arcs.take("token", "Window")],
                   outputs=[Arcs.output("token", "Lit", passes_on="token")], guard=Guards.function(dark),
                   inline=True, reads_external_state=ExternalState(what="the daylight", recheck_every=timedelta(hours=12))),
    ], params={"rising": rising, "proving": proving}, exposed=True)
