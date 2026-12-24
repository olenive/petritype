"""The shared conformance net ``stepping-rules`` (PROTOCOL.md §11, §12.3): places
that hold nets under each of the four stepping rules, and a second level, so that
a transcript shows which transition each ``step`` fires.

Its names, places, transitions, seeds and templates match its Rust twin's (PROTOCOL.md §11), so that both
runners replay ``tests/protocol/10_stepping_rules.json``. Every transition function
passes its token on (``PassOn``), and every token is an integer or a net, so that both
runtimes write the same lines.

The outer net holds, in this order, ``Late`` (outer first), ``Ring`` (take turns),
``Early`` (inner first) and ``Shelf`` (passive), each with one net, then ``Inbox``
and ``Outbox`` with ``Forward`` between them. ``Early``'s net is a ``Team``, whose
own ``Helpers`` place takes turns with it: the second level. From the seed, one
deep step a ``step``: the team's ``Plan``, its helper's ``Work`` twice, then the
outer net and the ring's worker in turn (``Forward``, ``Work``, ``Forward``,
``Work``, ``Forward``), then the late worker's ``Work``; then nothing, the
shelf's worker being passive.
"""

from petritype import PassOn, petri_net
from petritype.core.net_components import (
    Arcs,
    Net,
    NetOperations,
    Transition,
    Place,
)
from petritype.core.serialisation import Templates


def pass_on(job: int) -> PassOn[int]:
    return PassOn(job)


@Templates.template("Worker")
def worker(jobs: int = 0) -> Net:
    """``Todo -Work-> Done``, with the jobs ``0`` to ``jobs - 1`` to do."""
    return NetOperations.build([
        Place("Todo", int, list(range(jobs))),
        Place("Done", int),
        Transition("Work", pass_on, inputs=[Arcs.take("job", "Todo")],
                   outputs=[Arcs.output("job", "Done", passes_on="job")]),
    ])


@Templates.template("Team")
def team() -> Net:
    """``Todo -Plan-> Done`` with one job, and ``Helpers``, a place of nets that
    takes turns with the team, holding one worker with two jobs."""
    return NetOperations.build([
        Place("Todo", int, [0]),
        Place("Done", int),
        Place("Helpers", Net, [worker(jobs=2)], nested=True, stepping="take_turns"),
        Transition("Plan", pass_on, inputs=[Arcs.take("job", "Todo")],
                   outputs=[Arcs.output("job", "Done", passes_on="job")]),
    ])


@petri_net(name="stepping-rules", description="Nets under each stepping rule take their turns")
def stepping_rules() -> Net:
    return NetOperations.build([
        Place("Late", Net, [worker(jobs=1)], nested=True, stepping="outer_first"),
        Place("Ring", Net, [worker(jobs=2)], nested=True, stepping="take_turns"),
        Place("Early", Net, [team()], nested=True, stepping="inner_first"),
        Place("Shelf", Net, [worker(jobs=5)], nested=True, stepping="passive"),
        Place("Inbox", int, [0, 1, 2]),
        Place("Outbox", int),
        Transition("Forward", pass_on, inputs=[Arcs.take("job", "Inbox")],
                   outputs=[Arcs.output("job", "Outbox", passes_on="job")]),
    ])
