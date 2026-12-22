"""What a net asks of a binding function that picks the tokens of an arc of a
number, recorded call by call, as ``tests/test_what_a_net_asks_of_its_binding_function.py``
records one that decides an arc of all: worked example 2 of the rules.

``Shelf`` holds p1 to p10, weighing 3 9 4 9 1 7 2 8 5 6 kg; ``Pallets`` holds
``small`` (up to 15 kg), then ``large`` (up to 20). ``Load`` takes two parcels, which
its binding function ``heaviest_two`` picks, and a pallet, which the engine picks;
its guard ``fits`` asks that the parcels are within the pallet's limit. The engine
picks ``small``; ``heaviest_two`` answers p2 and p4, 18 kg; ``fits`` refuses; the
search goes back to ``large``, where ``heaviest_two`` is handed the same and its kept
answer serves; ``fits`` passes. ``Weigh``, reserved before the act, reads one parcel,
which is then no candidate; where that leaves fewer parcels than two, ``heaviest_two`` is
not asked and ``Load`` waits for a free parcel with the oldest two, which ``fits`` is
asked of, as of any binding a transition waits with. ``|`` marks where a program's
next call begins. Nothing
waits: every transition function is inline, and nothing reads a clock."""

import functools
from typing import Any, Callable, Optional

import pytest
from pydantic import BaseModel, ConfigDict

from petritype import (
    Arcs, BindingFunctions, Candidates, Filters, Guards, Net, NetOperations, Place, RunContext, Runner, Transition,
    TransitionStatuses, petri_net,
)
from tests.test_runner_owner import Harness
from tests.test_what_a_net_asks_of_its_functions import repeats_marked

pytestmark = [pytest.mark.asyncio, pytest.mark.counts_calls]


class Parcel(BaseModel):
    model_config = ConfigDict(frozen=True)

    name: str
    weight: int


class Pallet(BaseModel):
    model_config = ConfigDict(frozen=True)

    name: str
    limit: int


WEIGHTS = (3, 9, 4, 9, 1, 7, 2, 8, 5, 6)


def _said(handed: Any) -> str:
    if isinstance(handed, (Candidates, list)):
        return "[" + ", ".join(_said(each) for each in handed) + "]"
    return handed.name


class Asked:
    """The calls of a net's functions, each as ``name(arguments)``, in order: a token
    by its name, a list or ``Candidates`` as the names of its tokens."""

    def __init__(self) -> None:
        self.calls: list[str] = []

    def records(self, function: Callable[..., Any]) -> Callable[..., Any]:
        @functools.wraps(function)
        def call(*handed: Any, **named: Any) -> Any:
            self.calls.append(f"{function.__name__}({', '.join(_said(each) for each in (*handed, *named.values()))})")
            return function(*handed, **named)
        return call


def first(parcel: Parcel) -> bool:
    return parcel.name == "p4"


def second(parcel: Parcel) -> bool:
    return parcel.name == "p2"


def weigh(parcel: Parcel) -> str:
    return parcel.name


def net_of(situation: str, asked: Asked) -> Net:
    """The net of ``situation``: ``goes_back``, the whole shelf; ``read``, ``Weigh``
    reading p4; ``fails``, ``heaviest_two`` answering three parcels; ``short``, one
    parcel on the shelf; ``waiting``, two, ``Weigh`` reading p2."""

    @asked.records
    def heaviest_two(parcels: Candidates[Parcel]) -> Optional[dict[str, list[Parcel]]]:
        heaviest = sorted(parcels, key=lambda parcel: -parcel.weight)  # stable: the older first among equals
        return {"parcels": heaviest[:3 if situation == "fails" else 2]}

    @asked.records
    def fits(parcels: list[Parcel], pallet: Pallet) -> bool:
        return sum(parcel.weight for parcel in parcels) <= pallet.limit

    @asked.records
    def load(parcels: list[Parcel], pallet: Pallet) -> str:
        return pallet.name

    count = {"short": 1, "waiting": 2}.get(situation, 10)
    return NetOperations.build([
        Place("Shelf", Parcel, [Parcel(name=f"p{n}", weight=weight) for n, weight in enumerate(WEIGHTS[:count], 1)]),
        Place("Pallets", Pallet, [Pallet(name="small", limit=15), Pallet(name="large", limit=20)]),
        Place("Vans", str), Place("Weighed", str),
        Transition(
            "Load", load, inline=True, guard=Guards.function(fits), binding_function=BindingFunctions.function(heaviest_two),
            inputs=[Arcs.take("parcels", "Shelf", list_of=2), Arcs.take("pallet", "Pallets")],
            outputs=[Arcs.output("van", "Vans")],
        ),
        Transition(
            "Weigh", weigh, inline=True, waits_for_launch=True,
            inputs=[Arcs.read("parcel", "Shelf", filter=Filters.function(second if situation == "waiting" else first))],
            outputs=[Arcs.output("weighed", "Weighed")],
        ),
    ], exposed=True)


ALL = "[p1, p2, p3, p4, p5, p6, p7, p8, p9, p10]"
LEFT = "[p1, p3, p5, p6, p7, p8, p9, p10]"
BACK = f"heaviest_two({ALL}) fits([p2, p4], small) fits([p2, p4], large)"
READ = "heaviest_two([p1, p2, p3, p5, p6, p7, p8, p9, p10]) fits([p2, p8], small) fits([p2, p8], large)"

ASKED: dict[str, dict[str, str]] = {
    "goes_back": {
        "listing": f"{BACK} | |",
        "fire": f"{BACK} load([p2, p4], large)",
        "step": f"{BACK} load([p2, p4], large)",
        "run": f"{BACK} load([p2, p4], large) heaviest_two({LEFT}) fits([p6, p8], small) load([p6, p8], small)",
        "runner_load": BACK,
        "runner_step": f"load([p2, p4], large) heaviest_two({LEFT}) fits([p6, p8], small)",
    },
    "read": {
        "listing": f"{READ} | |",
        "fire": f"{READ} load([p2, p8], large)",
    },
    "fails": {
        "listing": f"heaviest_two({ALL}) | heaviest_two({ALL}) | heaviest_two({ALL})",
        "fire": f"heaviest_two({ALL})",
        "runner_load": f"heaviest_two({ALL})",
        "runner_step": f"heaviest_two({ALL})",
    },
    "short": {"listing": "| |"},
    "waiting": {"listing": "fits([p1, p2], small) | |"},
}

# Why a situation's functions are asked of several inputs, and why that is right.
DIFFERENT_INPUTS = {
    "goes_back": "a run asks of the shelf the first firing left",
    "fails": "what a function raised is kept for its piece of work alone, so each new one asks afresh",
}


async def asked_by(act: str, situation: str) -> list[str]:
    """What ``act`` asks in ``situation``, on a net of its own, after ``Weigh`` is
    reserved where it reads: the ``listing`` a program reads, then the status of
    ``Load`` alone and what the net waits for; an unnamed ``fire``; a ``step``; a
    ``run`` to rest; and the runner's ``load`` and ``step``. A failure the act
    raises is the binding function's."""
    asked = Asked()
    if act.startswith("runner"):
        @petri_net(name="net")
        def factory() -> Net:
            return net_of(situation, asked)

        runner = Harness(factory)
        loaded = await runner.send("load", {"net": "net", "params": {}, "threads": 4})
        assert "result" in loaded[-1], loaded
        if act == "runner_load":
            return asked.calls
        asked.calls.clear()
        out = await runner.send("step")
        if situation == "fails":
            assert out[-1]["error"]["code"] == "net_function_failed", out
        return asked.calls
    net = net_of(situation, asked)
    if situation in ("read", "waiting"):
        assert await NetOperations.fire(net, "Weigh") is not None
        asked.calls.clear()
    try:
        if act == "listing":
            TransitionStatuses.of_net(net)
            asked.calls.append("|")
            TransitionStatuses.of(net, "Load")
            asked.calls.append("|")
            NetOperations.waiting(net)
        elif act == "fire":
            await NetOperations.fire(net, "Load")
        elif act == "step":
            await NetOperations.step(net)
        else:
            await Runner.run(RunContext(net=net))
    except ValueError as error:
        assert situation == "fails" and "answered 3 tokens for input arc 'parcels', which takes 2" in str(error), error
    return asked.calls


CASES = [(situation, act) for situation, acts in ASKED.items() for act in acts]


@pytest.mark.parametrize("situation, act", CASES)
async def test_an_act_asks_what_is_recorded(situation: str, act: str):
    assert repeats_marked(await asked_by(act, situation), situation == "fails") == ASKED[situation][act]


@pytest.mark.parametrize("situation, act", CASES)
async def test_no_act_asks_a_function_twice_with_the_same_inputs_in_one_piece_of_work(situation: str, act: str):
    calls = repeats_marked(await asked_by(act, situation), situation == "fails").split()
    assert not [call for call in calls if call.endswith("~")]


async def test_every_situation_that_asks_of_several_inputs_says_why():
    several = {
        situation for situation, acts in ASKED.items()
        if any(len({call for call in line.split() if call.startswith("heaviest_two")}) > 1 for line in acts.values())
    }
    assert several <= set(DIFFERENT_INPUTS)


async def test_where_a_token_in_use_would_make_up_its_number_the_status_says_it_waits():
    asked = Asked()
    net = net_of("waiting", asked)
    assert TransitionStatuses.of_net(net)["Load"].enabling.enabled
    assert await NetOperations.fire(net, "Weigh") is not None
    told = TransitionStatuses.of_net(net)["Load"]
    assert (told.enabling.enabled, told.enabling.waiting_for_free_token, told.firable) == (True, True, True), (
        "firable, it cannot launch until p2 is free"
    )


async def test_with_one_parcel_on_the_shelf_it_is_not_enabled_and_does_not_wait():
    told = TransitionStatuses.of_net(net_of("short", Asked()))["Load"]
    assert (told.enabling.enabled, told.enabling.waiting_for_free_token) == (False, False)
