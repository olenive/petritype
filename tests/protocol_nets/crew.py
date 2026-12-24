"""The shared conformance net ``crew`` (PROTOCOL.md §11, §13.5): the search for a
binding, so that a transcript shows a transition enabled exactly when a binding
exists, and a firing taking the tokens the search chose.

``Form Crew`` takes two electricians and a supervisor from ``Staff`` through two
filtered arcs on that one place, the electricians' arc a weight of 2 declared
first. Ada, the oldest, is both an electrician and a supervisor, so the oldest
two electricians would leave no supervisor: the search tries the electricians'
sets in order of age until one leaves Ada for the supervisor's arc.

``Send Worker`` sends a worker of a job's site to the job, an electrical job
only an electrician: its guard joins ``same_key`` on the two arcs' ``site`` with
the designer's guard ``qualified``, which reads both. Cy, at the site of the
electrical job, is no electrician, so the guard refuses the oldest pair, and the
search goes on to a later worker for that job or, failing one, to a later job.

Seeded so that neither transition is enabled at load, although each arc alone
has a token it accepts. The transcript ``tests/protocol/24_the_search_for_a_binding.json``
injects at ``Staff``, the net's one port, the workers that give each a binding.
The Rust twin copies the names, keys, seeds and transition functions below exactly.
"""

from pydantic import BaseModel

from petritype import Guards, petri_net
from petritype.core.filters import Filters
from petritype.core.net_components import Arcs, Net, NetOperations, Place, Transition


class Worker(BaseModel):
    """A member of staff: an electrician, a supervisor, both or neither, and the site they work at."""

    name: str
    electrician: bool
    supervisor: bool
    site: str


class Job(BaseModel):
    """A task at a site, and whether it is electrical work."""

    task: str
    site: str
    electrical: bool


def form_crew(electricians: list[Worker], supervisor: Worker) -> str:
    """``"<electrician> and <electrician> with <supervisor>"``, the electricians oldest first."""
    return f"{electricians[0].name} and {electricians[1].name} with {supervisor.name}"


def send_worker(job: Job, worker: Worker) -> str:
    """``"<worker> to <task>"``."""
    return f"{worker.name} to {job.task}"


def qualified(job: Job, worker: Worker) -> bool:
    """An electrical job needs an electrician; any worker may do another."""
    return worker.electrician or not job.electrical


@petri_net(
    name="crew",
    description="Two electricians and a supervisor form a crew, and a job is sent a worker of its site who can do it",
)
def crew() -> Net:
    return NetOperations.build([
        Place("Staff", Worker, [
            Worker(name="Ada", electrician=True, supervisor=True, site="South"),
            Worker(name="Bram", electrician=True, supervisor=False, site="South"),
            Worker(name="Cy", electrician=False, supervisor=False, site="North"),
        ], keys=("electrician", "supervisor", "site"), port=True),
        Place("Jobs", Job, [
            Job(task="rewire the hall", site="North", electrical=True),
            Job(task="sweep the yard", site="East", electrical=False),
        ], keys=("site", "electrical")),
        Place("Crews", str),
        Place("At Work", str),
        Transition(
            "Form Crew", form_crew,
            inputs=[
                Arcs.take("electricians", "Staff", list_of=2, filter=Filters.equal("electrician", True)),
                Arcs.take("supervisor", "Staff", filter=Filters.equal("supervisor", True)),
            ],
            outputs=[Arcs.output("crew", "Crews")],
        ),
        Transition(
            "Send Worker", send_worker,
            guard=Guards.all_of(Guards.same_key(("job", "site"), ("worker", "site")), Guards.function(qualified)),
            inputs=[Arcs.take("job", "Jobs"), Arcs.take("worker", "Staff")],
            outputs=[Arcs.output("assignment", "At Work")],
        ),
    ])
