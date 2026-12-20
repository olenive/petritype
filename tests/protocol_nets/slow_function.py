"""A net whose one transition function sleeps, ``slow-function``, for watching what
the wire carries while a Python transition function runs
(``tests/test_runner_slow_function.py``, and the viewer's process tests in
``petritype-bevy/tests/remote_process.rs``).

``In -Work-> Out``, seeded with two jobs. ``Work`` sleeps ``delay_s`` seconds (a
load parameter, default 1.0) and passes its job on. Two jobs, so that after one
firing there is a token left in ``In`` and one in ``Out``.

``Job`` is a pydantic model, so every place is ``serializable``.
"""

import time

from pydantic import BaseModel

from petritype import PassOn, petri_net
from petritype.core.net_components import (
    Arcs,
    Net,
    NetOperations,
    Transition,
    Place,
)


class Job(BaseModel):
    """A job to work on."""

    id: int


@petri_net(name="slow-function", description="One transition whose transition function sleeps")
def slow_function(delay_s: float = 1.0) -> Net:
    def work(job: Job) -> PassOn[Job]:
        time.sleep(delay_s)
        return PassOn(job)

    return NetOperations.build([
        Place("In", Job, [Job(id=1), Job(id=2)]),
        Place("Out", Job),
        Transition("Work", work, inputs=[Arcs.take("job", "In")], outputs=[Arcs.output("job", "Out", passes_on="job")]),
    ])
