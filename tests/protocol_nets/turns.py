"""The shared conformance net ``turns`` (PROTOCOL.md §11, §12.3): places that hold nets, whose
nets launch in turn with the net around them, a second level, and a place whose nets are
driven, so that a transcript shows which transition each ``fire`` fires.

Its names, places, transitions, seeds and templates match its Rust twin's (PROTOCOL.md §11), so that both
runners replay ``tests/protocol/10_turns.json``. Every transition function
passes its token on (``PassOn``), and every token is an integer or a net, so that both
runtimes write the same lines.

The outer net holds, in this order, ``Pool`` with two workers, ``Crew`` with a ``Team``, whose
own ``Helpers`` place holds a worker, the second level, and ``Shelf``, whose nets are driven,
with a worker; then ``Inbox`` and ``Outbox`` with ``Forward`` between them. From the seed, one
firing a ``fire``: ``Forward``, the ``Work`` of each worker of the pool, the team's ``Plan``;
``Forward``, the first worker's ``Work``, the helper's ``Work``; ``Forward``, the helper's
``Work``; then nothing, the shelf's worker being the program's to fire.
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
    """``Todo -Plan-> Done`` with one job, and ``Helpers``, holding one worker with two jobs."""
    return NetOperations.build([
        Place("Todo", int, [0]),
        Place("Done", int),
        Place("Helpers", Net, [worker(jobs=2)], nested=True),
        Transition("Plan", pass_on, inputs=[Arcs.take("job", "Todo")],
                   outputs=[Arcs.output("job", "Done", passes_on="job")]),
    ])


@petri_net(name="turns", description="A net and the nets inside it launch in turn, but for a driven one")
def turns() -> Net:
    return NetOperations.build([
        Place("Pool", Net, [worker(jobs=2), worker(jobs=1)], nested=True),
        Place("Crew", Net, [team()], nested=True),
        Place("Shelf", Net, [worker(jobs=5)], nested=True, autonomous=False),
        Place("Inbox", int, [0, 1, 2]),
        Place("Outbox", int),
        Transition("Forward", pass_on, inputs=[Arcs.take("job", "Inbox")],
                   outputs=[Arcs.output("job", "Outbox", passes_on="job")]),
    ])
