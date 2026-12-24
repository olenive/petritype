"""The traffic light: cars wait at a light that cycles red, green and amber, and all go when
it turns green.

The conformance net ``traffic-light`` of PROTOCOL.md §11, and the example of the arc that
*takes* every token of a place beside a read arc. Every place holds strings. The light is one
place, ``Light``, holding one token whose value is its colour: ``"red"``, ``"green"`` or ``"amber"``,
going round in that order (``next_colour``). The token is a ``Colour``, a ``str`` whose JSON form
is that plain string and whose ``fill`` is the lamp's hex (red ``#ff6347``, green ``#32cd32``,
amber ``#ffa500``), which the protocol carries as the token's colour. Cars wait in ``Waiting``,
oldest first, and go to ``Passed``. Three transitions, one that moves the cars, one that
changes the light and one that holds it:

- ``Go``, while the light is green and someone is waiting, *takes* every car in ``Waiting`` (a
  reset arc, ``Arcs.take(..., list_of="all")``: every car waiting, oldest first, all consumed)
  and *reads* ``Light`` (a read arc, ``Arcs.read``: the colour is looked at, not taken), and
  puts the cars in ``Passed``, one token each, oldest first. Everyone who waited at red goes
  once the light is green, and a car arriving while it is green goes straight through. The
  light's token is untouched.
- ``Change`` takes the light and puts the next colour back: red to green, green to amber,
  amber to red. It is unguarded, so it can always fire: the light cycles by itself and the
  net never quiesces, like a real junction: run it a step at a time.
- ``Hold``, an officer holding the light at its colour, *reads* ``Light`` and waits for its
  launch (``waits_for_launch``): a firing chosen for it is reserved, not launched, and holds
  the light it reads, so ``Change``, which takes the light, waits for a free token and the
  light stays as it is. The officer lets it go with a ``launch`` that carries the reason
  (``release``): ``Hold``'s function runs only then, reads the reason as its firing's
  ``launch_value``, notes the hold in ``Holds``, ``"held at red for the parade"``, and hands
  back the firing's note, ``"held for the parade"``, told with its landing; and the light is
  free to change.

They are declared in that order, and the runner fires one transition a step, the first
declared: at green with cars waiting ``Go`` and ``Change`` can fire, and ``Go`` does;
``Hold``, declared last, is chosen only when asked for by name. ``Go`` is guarded on
someone waiting as well as on green because a reset arc with no least accepts an empty
place: without that, ``Go`` would fire at every green step taking nothing and ``Change``
would never fire (the light would stick on green); declared the other way round, ``Change``
would always win at green and the cars would never go. The guard hands the step to
``Change`` when the queue is empty, so this example never fires the reset arc on an empty
queue (the shop's survey, ``shop.py``, shows the zero case). The read arc hands the
transition function the colour and shows the dependency in the picture; ``Light`` is never empty, so
it is the guard that holds the cars at amber and red.

``Go``'s only consuming arc is a reset arc, which may take nothing, and ``Hold`` only reads, so
both are structurally what ``assert_no_source_transitions`` flags; ``Go``'s guard makes it safe,
and ``Hold`` is chosen only by name, so this example does not call that check. ``Change`` takes the light from ``Light`` and puts it back, a loop, so
``assert_acyclic`` would reject the net as well. Cars come from outside, put into ``Waiting``
as an ``inject`` does, so ``Waiting`` is the net's port: the net is encapsulated, as every net not
declared exposed is, and takes tokens from outside only there.

The net declares, beside it, four controls and a place style (PROTOCOL.md §5.1), which a viewer
draws without knowing the net and runs with ``press``, the code being here: ``car`` (``+ Car``,
a text box, acting on ``Waiting``) adds a car named as typed, or ``Car N`` when nothing is typed,
``N`` one more than the cars in ``Waiting`` and ``Passed`` together; ``change`` (``Change``, a
button) fires ``Change`` if it is enabled; ``hold`` (``Hold``, a button) fires ``Hold``, which
reserves it; ``release`` (``Release``, a select of reasons) launches ``Hold``'s reservation with
the reason chosen, lit while one stands. ``Light`` is filled with its token's colour
(``PlaceStyle(fill="token")``)::

    @petri_net(name="traffic-light", ..., controls=CONTROLS, place_styles=PLACE_STYLES)

Run it to see the transcript's script, what each firing does and the marking it ends on::

    uv run python examples/arcs_on_empty_places/traffic_light.py

The notebook beside it draws the junction firing by firing, with cars arriving on a
schedule or by hand, and the light held and let go::

    uv run --extra examples marimo edit examples/arcs_on_empty_places/traffic_light_junction.py
"""

from __future__ import annotations

import asyncio
import json

from petritype import FiringInfo, Guards, PassOn, TransitionStatuses, petri_net
from petritype.runtime import ControlSpec, PlaceStyle
from petritype.core.net_components import (
    Arcs,
    Net,
    NestedNets,
    NetOperations,
    Transition,
    Place,
)

COLOURS = ("red", "green", "amber")
PLACES = ("Light", "Waiting", "Passed")
# Why an officer holds the light: the options of the ``release`` control.
REASONS = ("ambulance", "parade", "roadworks")
# The lamp each colour lights, as the hex a viewer draws the light's token in (the junction
# notebook's tomato, limegreen and orange).
LAMPS = {"red": "#ff6347", "green": "#32cd32", "amber": "#ffa500"}


class Colour(str):
    """The light's token: the string ``"red"``, ``"green"`` or ``"amber"``, which is also its JSON
    form, whose ``fill`` is the lamp's hex (``LAMPS``), the token's colour on the wire. Any other
    string is refused, so an ``inject`` of ``"blue"`` into ``Light`` is ``invalid_token``."""

    def __new__(cls, value: str) -> "Colour":
        if value not in LAMPS:
            raise ValueError(f"a light is red, green or amber, not {value!r}")
        return super().__new__(cls, value)

    @property
    def fill(self) -> str:
        return LAMPS[self]


def next_colour(colour: Colour) -> Colour:
    """The colour after ``colour``: red, green, amber and red again."""
    return Colour(COLOURS[(COLOURS.index(colour) + 1) % len(COLOURS)])


def colour(net: Net) -> Colour | None:
    """The light's colour, ``"red"``, ``"green"`` or ``"amber"``: the token in ``Light``.
    ``None`` while a firing has taken the light and not yet put it back."""
    light = net.place("Light").tokens
    return light[0] if light else None


# --- the guard: the light's colour and the queue, as the arcs hand them ----------------------


def green_and_waiting(light: Colour, cars: list[str]) -> bool:
    """``Go``'s guard, handed the light it reads and the cars it would take: the light is green
    and a car is waiting. Without the second half the reset arc, which accepts an empty place,
    would let ``Go`` fire at every green taking nothing."""
    return light == "green" and bool(cars)


# --- transition functions -------------------------------------------------------------------


def go(cars: list[str], light: Colour) -> list[PassOn[str]]:
    """Every car waiting, oldest first, and the light's colour, green, read: every car is
    passed on past the light, and the light stays green."""
    return [PassOn(car) for car in cars]


def change(light: Colour) -> Colour:
    """The light: it goes on round, red to green, green to amber, amber to red."""
    return next_colour(light)


def written(value: bool | int | float | str) -> str:
    """A launch's value as the wire writes it: a text as it is, ``true``, and ``3`` for ``3.0``."""
    if isinstance(value, str):
        return value
    return json.dumps(int(value) if isinstance(value, float) and value.is_integer() else value)


def hold(light: Colour, firing: FiringInfo) -> str:
    """The officer lets the light go: the hold noted, with the reason its launch handed it
    (``launch_value``), ``"held at red for the parade"``, or ``"held at red"`` for none. A
    reason is also the firing's note, ``"held for the parade"``, told with its landing."""
    reason = firing.launch_value
    if reason is None:
        return f"held at {light}"
    firing.note(f"held for the {written(reason)}")
    return f"held at {light} for the {written(reason)}"


# --- the net ---------------------------------------------------------------------------------


def build_traffic_light(record_events: bool = True) -> Net:
    return NetOperations.build([
        Place("Light", Colour, [Colour("red")]),
        Place("Waiting", str, port=True),
        Place("Passed", str),
        # At green with someone waiting, every car waiting goes; the light is read.
        Transition(
            "Go", go, guard=Guards.function(green_and_waiting),
            inputs=[Arcs.take("cars", "Waiting", list_of="all"), Arcs.read("light", "Light")],
            outputs=[Arcs.output("passed", "Passed", passes_on="cars")],
        ),
        # Whatever the colour, the light goes on round.
        Transition("Change", change, inputs=[Arcs.take("light", "Light")], outputs=[Arcs.output("light", "Light")]),
        # An officer holds the light: reserved, it reads the light until its launch lets it go.
        Place("Holds", str),
        Transition(
            "Hold", hold, inputs=[Arcs.read("light", "Light")], outputs=[Arcs.output("note", "Holds")],
            waits_for_launch=True,
        ),
    ], record_events=record_events)


# --- what the net declares beside it: its controls and the light's style ----------------------


def car(name: str, net: Net) -> str:
    """The car a press of ``+ Car`` adds to ``Waiting``: ``name`` when one was typed, else
    ``Car N`` with ``N`` one more than the cars in ``Waiting`` and ``Passed`` together. Read off
    the marking, with no counter of its own, so every runtime names it alike."""
    if name:
        return name
    return f"Car {len(net.place('Waiting').tokens) + len(net.place('Passed').tokens) + 1}"


# In the order a viewer lists them.
CONTROLS = {
    "car": ControlSpec.inject("Waiting", car, "+ Car", kind="text", config={"placeholder": "name"}),
    "change": ControlSpec.fire("Change", "Change"),
    "hold": ControlSpec.fire("Hold", "Hold"),
    "release": ControlSpec.launch("Hold", "Release", kind="select", config={"options": list(REASONS), "value": "parade"}),
}
# The light's place is filled with its token's colour.
PLACE_STYLES = {"Light": PlaceStyle(fill="token")}


@petri_net(
    name="traffic-light",
    description="Cars wait at a light that cycles red, green and amber, and all go when it turns green",
    controls=CONTROLS,
    place_styles=PLACE_STYLES,
)
def traffic_light() -> Net:
    return build_traffic_light()


# --- the transcript's script -----------------------------------------------------------------

# The transition each step fires, and the cars that arrive before it (``08_traffic_light.json``): the
# light goes green with nobody waiting, then amber; two cars arrive at amber and wait through
# red; the light goes green and both go; a car arriving at green goes straight through; the
# light goes amber.
SCRIPT = (
    ("Change", {}),
    ("Change", {}),
    ("Change", {"Waiting": ["Car 1", "Car 2"]}),
    ("Change", {}),
    ("Go", {}),
    ("Go", {"Waiting": ["Car 3"]}),
    ("Change", {}),
)


def put(net: Net, tokens: dict[str, list[str]]) -> None:
    """Put tokens into ports, with fresh ids, as an ``inject`` does."""
    for place, values in tokens.items():
        NestedNets.put(net, place, list(values))


def enabled(net: Net) -> list[str]:
    """The transitions that could fire now, in declaration order."""
    return [name for name, status in TransitionStatuses.of_net(net).items() if status.enabling.enabled]


def step(net: Net) -> int:
    """Fire one transition, the net's choice, and land it; how many fired (0 or 1). A
    firing that fails raises its ``TransitionFailedError``."""
    firing = asyncio.run(NetOperations.fire(net, wait=True))
    if firing is None:
        return 0
    if firing.outcome is not None and firing.outcome.error is not None:
        raise firing.outcome.error
    return 1


def marking(net: Net, places=PLACES) -> dict[str, list[str]]:
    return {place: list(net.place(place).tokens) for place in places}


def cars(names: list[str]) -> str:
    """``["Car 1", "Car 2", "Car 3"]`` as ``"Car 1, Car 2 and Car 3"``."""
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"


def explain(fired: str, went: list[str], waiting: list[str], light: str, came_at_green: bool = False) -> str:
    """A firing in words: ``went`` are the cars it sent past the light, ``waiting`` the cars
    left waiting after it, ``light`` the colour it left the light, ``came_at_green`` whether
    every car that went arrived while the light was already green."""
    if fired == "Go" and came_at_green:
        return f"Go fired: {cars(went)} went straight through"
    if fired == "Go":
        return f"Go fired: the reset arc took {cars(went)} past the light; the light was read and left {light}"
    if fired == "Change" and waiting and light == "green":
        return f"Change fired: the light went green; {cars(waiting)} can go"
    if fired == "Change" and waiting:
        wait = "waits" if len(waiting) == 1 else "wait"
        return f"Change fired: the light went {light}; {cars(waiting)} {wait} for green"
    if fired == "Change":
        return f"Change fired: the light went {light}"
    return f"{fired} fired"


async def fire(net: Net) -> str | None:
    """One firing, the first enabled transition in declaration order, as the protocol's
    ``step`` chooses; what it did in words, or ``None`` when nothing could fire (never, from
    the seed: the light always has somewhere to go)."""
    before = len(net.place("Passed").tokens)
    # A new token's id is higher than every id before it, and the light is a new token at
    # every Change, as a waiting car is when it comes (neither is passed on), so a car whose
    # id is higher than the light's arrived after the light last changed: while it was green.
    light_ids = net.place("Light").token_ids
    came_at_green = bool(light_ids) and all(car > light_ids[0] for car in net.place("Waiting").token_ids)
    fired = 0 if await NetOperations.fire(net, wait=True) is None else 1
    if not fired:
        return None
    went = list(net.place("Passed").tokens[before:])
    return explain(net.last_landed, went, list(net.place("Waiting").tokens), colour(net),
                   came_at_green)


async def hold_light(net: Net) -> str:
    """An officer holds the light: ``Hold`` fired by name, which reserves it, the light read
    and held. What happened, in words."""
    await NetOperations.fire(net, "Hold")
    return f"Hold reserved: an officer holds the light at {colour(net)}, and Change waits for it"


async def release(net: Net, reason: str) -> str:
    """The officer lets the light go: ``Hold``'s reservation launched with ``reason`` and
    landed, with its note. What happened, in words."""
    firing = await NetOperations.launch(net, "Hold", value=reason, wait=True)
    note = firing.outcome.note if firing.outcome is not None else None
    return (
        f"Hold launched for the {reason}, landing with the note {note!r}: {net.place('Holds').tokens[-1]!r} "
        f"is noted, and the light may change"
    )


def main() -> None:
    net = build_traffic_light(record_events=False)
    print(f"The light is {colour(net)} and nobody is waiting. Enabled: {enabled(net)}")
    for n, (_, tokens) in enumerate(SCRIPT, 1):
        if tokens:
            arriving = tokens["Waiting"]
            light = colour(net)
            put(net, tokens)
            print(f"{cars(arriving)} {'arrives' if len(arriving) == 1 else 'arrive'} while the light is "
                  f"{light}. Enabled: {enabled(net)}")
        print(f"Step {n}. {asyncio.run(fire(net))}.")
    print(f"{asyncio.run(hold_light(net))}.")
    print(f"A step: {asyncio.run(fire(net)) or 'nothing fires, the light is held'}.")
    print(f"{asyncio.run(release(net, 'parade'))}.")
    print(f"A step: {asyncio.run(fire(net))}.")
    print(f"The marking: {marking(net, (*PLACES, 'Holds'))}")
    print(f"Enabled: {enabled(net)}. The light keeps going round, so the net never quiesces.")


if __name__ == "__main__":
    main()
