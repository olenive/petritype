"""Event records: what a ``Net`` tells its observers (``NetOperations.observe``) and
keeps while ``record_events`` is on, and makes only then (``NetEvents``).

Passive, frozen dataclasses: the engine and the runtime construct them, an observer
is handed each as it happens, and a caller reads the record back with
``Net.drain_events()``. They are the Python
counterpart of the Rust crate's ``Event`` and map one to one onto the protocol's
state notifications (PROTOCOL.md §7.1), except ``Resynced``, which becomes
``reloaded {reason: "resync"}`` (§7.2), and ``CommandRefused``, which changes nothing in
the net and has no line on the wire, and ``AmountAdded`` and ``AmountRemoved``, which
have none yet. Python has none for ``mutated``, which
only Rust's replace of a token sends.

Tokens are named by ``(place, token_id)`` pairs, where ``token_id`` is the
stable integer id the net gave the token when it entered a place (see
``Net.next_token_id``) and ``place`` is a ``PlaceKey``: a place of
the net's own by its name, or a port place of one of its subnet places by the
pair, ``Port("Level 3", "Lobby")``. An amount, which has no id, is told by its place alone
(``AmountAdded``, ``AmountRemoved``).

A firing is told at both its moments: ``Launched`` when its tokens are taken,
then ``Landed`` when its outputs are placed, or ``Failed``; a firing with tries
left after a failed try is told ``TryFailed``, and each later try ``TryLaunched``. A firing of a
transition that waits for its launch (``Transition.waits_for_launch``) is told
``Reserved`` when its tokens are taken, and ``Launched`` only when it is launched
(``NetOperations.launch``). Every one carries the
firing's id (``firing``), a whole number counted per net from 1, never used twice
in one net, a reset included; a restored or duplicated net goes on from its landed and
failed firings. The fields are the protocol's, under the same names (PROTOCOL.md §7.1).

An event inside an inner net (a net held by a token of a ``nested`` place, or
the subnet of a subnet place, see ``NestedNets``) reaches the outer net's log
wrapped in a ``Nested`` record carrying the path to the net it happened in and
that net's stable id, so a reader that knows nothing of nesting sees only
records it already knows.

A change is told once, by the net through which it was made. A port place is a
place of its subnet that the net around it reaches too, so a firing of the outer
net that takes from a port or puts into one is told by the outer net, naming the
port by its ``Port`` pair, and a firing of the subnet that does so is told by
the subnet, naming the place by its own name, and lifted as ``Nested``.

A path is a tuple of ``PathStep`` values, one per level, never text: no
character in a name means anything. ``InnerFiring`` is how a deep step tells a
firing inside an inner net, by that path and the transition's own name. These
two are named tuples rather than dataclasses so that they compare and hash by
value and pydantic dumps them as it dumps a tuple. ``Port`` is one too, so it
compares and hashes by value wherever a place's name would go: an arc's field, a
dictionary key, an event.
"""

import datetime
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal, NamedTuple, Optional, Union

if TYPE_CHECKING:
    from petritype.core.binding_functions import Level


class Port(NamedTuple):
    """A port place as the net around its subnet names it: ``place``, the
    subnet place, and ``port``, the port's own name in the subnet. There is no
    combined name: ``Port("Level 3", "Lobby")`` is the lobby of level 3 and
    nothing else, whatever characters the two names hold, and it never equals a
    place's name. An arc names a port with it where it would name a place, and
    the outer net's events name a port with it where they would name a place."""

    place: str
    port: str


# How a net names one of the places its transitions reach: a place of its own
# by its name, or a port place of one of its subnet places by the ``Port`` pair.
type PlaceKey = Union[str, Port]

type PlaceTokenId = tuple[PlaceKey, int]


class PathStep(NamedTuple):
    """One level of the way down to an inner net. For a net carried by a token:
    ``place``, the nested place of the net above that holds the token;
    ``token``, that token's id; ``net``, the net's name within the token (``""``
    for a token that is itself a net). For a subnet: ``place``, the subnet
    place, with no token and no net, ``PathStep("Level 3")``. A path is a tuple
    of steps, outermost first, so the cabin of token 17 in ``Depot`` is
    ``(PathStep("Depot", 17, "cabin"),)`` and the net of token 4 in the port
    ``Lobby`` of level 3 is ``(PathStep("Level 3"), PathStep("Lobby", 4,
    "metabolism"))``: a port is a place of its subnet, so its tokens' nets are
    reached through the subnet. Names are taken whole, whatever characters they
    hold. The protocol runner's ``wire.PathStep`` is the same step as the wire
    spells it, the token id as a string."""

    place: str
    token: Optional[int] = None
    net: Optional[str] = None

    @property
    def is_subnet(self) -> bool:
        """Whether this step goes into the subnet of a subnet place."""
        return self.token is None


class CarriedPlace(NamedTuple):
    """A place of a net a token carries, as a firing that took the token names it
    where it reserved room there (``room_reserved``, ``LeftBehind``): ``path``, the
    way down to the net from the firing's own net, its last step the token's place,
    the id the token had there and the net's name within the token; and ``place``,
    the place's name in that net. So
    ``CarriedPlace((PathStep("Field", 3, "unit"),), "Orders In")`` is the port
    ``Orders In`` of the net ``unit`` of token 3, taken from ``Field``."""

    path: tuple[PathStep, ...]
    place: str


class InnerFiring(NamedTuple):
    """A firing inside an inner net, as a deep step tells it to the net it was
    taken on: ``path`` from that net down to the net the transition fired in,
    and ``transition``, the transition's own name there. So
    ``InnerFiring((PathStep("Depot", 1, "cabin"),), "Sit")`` is the bus's
    cabin seating a passenger. A ``Firing`` that ``NetOperations.fire``
    naming none hands back for such a firing has that path; the firing is counted, and named in
    ``last_landed``, by the net it happened in, not by the nets around it
    (``FiringCounts``). A firing of the net's own transition is told by
    the transition's name alone."""

    path: tuple[PathStep, ...]
    transition: str


@dataclass(frozen=True)
class LaunchedToken:
    """A token a firing took or read at its launch: ``arc``, the name of the input
    arc that did it; ``place`` and ``id``, where the token was and its id there;
    ``does``, ``"take"`` or ``"read"`` as the arc does."""

    arc: str
    place: PlaceKey
    id: int
    does: Literal["take", "read"]


@dataclass(frozen=True)
class ArcToken:
    """A token as an arc of a firing placed it or put it back: ``arc``, the arc's
    name; ``place`` and ``id``, where the token is and its id there."""

    arc: str
    place: PlaceKey
    id: int


@dataclass(frozen=True)
class FiringAmount:
    """An amount a firing moves along one arc, or reads and holds until it ends: ``arc``, the
    arc's name; ``place``, the quantitative place; ``does``, ``"take"``, ``"read"`` or
    ``"put"``; ``amount``, a number of the place's
    kind; and ``level``, the place's level as the event that tells it left it, so that a reader
    adds nothing up. Of an output arc that leaves its amount to the transition function,
    ``amount`` is the most it declares, for which room is kept, and nothing is told where that is
    any, until ``Landed`` tells what the function gave."""

    arc: str
    place: PlaceKey
    does: Literal["take", "read", "put"]
    amount: Union[int, float]
    level: "Union[Level[int], Level[float]]"


# What a launch may hand a firing (``NetOperations.launch``): none, a boolean, a
# finite number or a text.
type LaunchValue = Union[None, bool, int, float, str]


@dataclass(frozen=True)
class LeftBehind:
    """Tokens an arc that takes all left in its place because a limit held its take
    back (``PlaceLimits``): ``arc``, the input arc; ``left``, how many of the tokens
    its filter accepted it left; ``place``, the place whose limit it was, and
    ``limit``, which: ``"minimum"``, the arc's own place keeping its minimum, or
    ``"room"``, a place with a capacity that an output arc taking its number from
    the arc feeds, or a reach entry into a place of a carried net
    (``CarriedPlace``), which had no room for more."""

    arc: str
    left: int
    place: Union[PlaceKey, CarriedPlace]
    limit: Literal["minimum", "room"]


@dataclass(frozen=True)
class Reserved:
    """A firing reserved: a firing of a transition that waits for its launch
    (``Transition.waits_for_launch``) took its tokens and waits, its transition
    function not started, until it is launched (``NetOperations.launch``) or
    cancelled. ``firing`` is its id, ``reserved_at`` the time of its reservation on
    its net's clock, the one ``NetOperations.firings_reserved`` gives for it,
    ``tokens`` every token it took or read, as ``Launched`` lists them, and
    ``due_at`` the due instant a firing of a timed transition was chosen for,
    ``None`` for an untimed one. ``left_behind`` tells each arc that takes all and
    took fewer tokens than its filter accepted, held back by a place's limit
    (``LeftBehind``), and ``room_reserved`` the room it reserved for tokens coming,
    by place, as its ``FiringReserved`` gives it: a reservation holds its room from
    the moment it is made. ``times`` is how many times a batch firing does its
    transition, fixed now (``Batches``), ``None`` for a firing of any other
    transition. ``amounts`` tells every amount it moves or reads at a quantitative place
    (``FiringAmount``), those it takes, those it reads and then those it puts, each as
    declared: what it takes is out from now, what it reads is held, and room is kept for
    what it puts. What a survey hands is not told: it holds nothing."""

    firing: int
    transition: str
    reserved_at: datetime.datetime
    tokens: tuple[LaunchedToken, ...]
    due_at: Optional[datetime.datetime] = None
    left_behind: tuple[LeftBehind, ...] = ()
    room_reserved: tuple[tuple[Union[PlaceKey, CarriedPlace], int], ...] = ()
    times: Optional[int] = None
    amounts: tuple[FiringAmount, ...] = ()


@dataclass(frozen=True)
class Launched:
    """A firing launched: its transition function is about to run.
    ``firing`` is its id, and ``launched_at`` the time of its launch on its net's
    clock, the one ``NetOperations.firings_in_flight`` gives for it. ``tokens`` lists every
    token it took or read, input arc by input arc as declared, each arc's in the
    order taken (a take of "all" oldest first, the order PROTOCOL.md §5.1 promises
    a reader). An arc given no token lists nothing, and an inhibitor arc, which
    hands over nothing, never lists one. For a firing that was reserved ``tokens``
    is ``None``: its ``Reserved`` told them. ``launch_value`` is the value its
    launch handed it, ``None`` for none and for every firing launched at once.
    ``due_at`` is the due instant a firing of a timed transition was chosen for,
    never after it was chosen, ``None`` for an untimed one; ``deadline_at`` its
    net-time deadline (``Transition.net_time_deadline``), worked out at its launch,
    ``None`` for a transition that declares none and where its deadline function
    failed, which fails the firing. ``left_behind``, ``room_reserved`` and ``times``
    are as for ``Reserved``, told with the tokens: empty, and ``None``, for a firing
    that was reserved, whose ``Reserved`` told them; and so is ``amounts``."""

    firing: int
    transition: str
    launched_at: datetime.datetime
    tokens: Optional[tuple[LaunchedToken, ...]]
    launch_value: LaunchValue = None
    due_at: Optional[datetime.datetime] = None
    deadline_at: Optional[datetime.datetime] = None
    left_behind: tuple[LeftBehind, ...] = ()
    room_reserved: tuple[tuple[Union[PlaceKey, CarriedPlace], int], ...] = ()
    times: Optional[int] = None
    amounts: tuple[FiringAmount, ...] = ()


@dataclass(frozen=True)
class Landed:
    """A firing landed: its transition function returned and its outputs are
    placed. ``produced`` is in the order they were deposited, each with the output
    arc it went along. A token passed on (``PassOn``) is in ``produced`` under the
    id it had, or under its new id when it went into another net. ``duration_ms``
    is the wall time of the transition function, and ``note`` the note it handed
    back (``FiringInfo.note``), ``None`` when it set none. ``amounts`` is as its
    ``Launched``, or ``Reserved``, told them, each now with the level the landing left:
    what it took is gone, and what it puts is there."""

    firing: int
    transition: str
    produced: tuple[ArcToken, ...]
    duration_ms: float
    note: Optional[str] = None
    amounts: tuple[FiringAmount, ...] = ()


@dataclass(frozen=True)
class Failed:
    """A firing failed after its launch, or a reservation was cancelled before its
    launch (``Reserved``), as ``"cancelled"``. ``kind`` says how:
    ``"transition_function"``, its transition's function raised or did what it may
    not, also where it caught the refusal; ``"placement_function"``, its placement
    function raised or did what it may not; ``"net_function"``, a function its net
    was given failed during the firing: its deadline function at the launch, or its
    wait between tries; ``"token_copy"``, a copy of a token it holds raised as a later
    try launched; ``"parameter_copy"``, a copy of a net parameter its function reads
    failed as a later try launched, which a Rust net alone tells and a Python net never
    does; ``"result"``, its result could not be placed (given by an
    arc name it does not have, of the wrong type, a key that could not be worked
    out, and the like); ``"timed_out"``, it ran out of its transition's real-time
    limit; ``"deadline_passed"``, it had not landed when its net's clock read its
    net-time deadline (``Transition.net_time_deadline``); ``"cancelled"``, its transition function
    was cancelled, or the run let go of it before it landed. A function the engine
    let go of while it still ran, or on a thread not yet called,
    is abandoned, its result and its changes to its tree refused, until ``FunctionReturned``;
    ``abandoned`` says so, true only then, so a ``"timed_out"``, ``"deadline_passed"``
    or ``"cancelled"`` without it left nothing running. ``put_back`` are the tokens it
    took, every one of them back in its place with its id, where it was among the
    others, as the arc that took it names it; a token it read never left. ``amounts`` is
    as its ``Launched``, or ``Reserved``, told them, each now with the level the failure
    left: what it took is present again, and nothing it would have put is there. Nothing
    it would have produced is anywhere. ``error`` names the original exception
    (``"TypeName: message"``). A firing that failed again before it ended, a write
    refused to its function, or its limit passed, and then the function's own failure
    say, is told by the first, whenever the net looked; a limit or a cancel goes first
    of all, then a write refused, else the function's failure. The first sets
    ``kind``, and ``error`` goes on with the later, ``"<first>; then its transition function failed:
    <later>"``, ``<first>`` less a full stop that ends it, or its placement function
    failed, or its result could not be placed. A wait between tries that fails is
    ``"net_function"`` and leads, the try it followed after it as its ``TryFailed``
    would have told it, ``"<wait's error>; its try had failed: <try's error>"``; so
    does a deadline or a cancel that ends a firing between tries, and a copy of a token
    that fails as its next try launches, its kind as ever, the try it last failed after
    it as its ``TryFailed`` told it.

    When that exception was a refusal that names a net (``EncapsulatedNetError``,
    ``UndeclaredReachError``, ``HeldByFiringError``, ``ReadOnlyError``), or quoted one, the library keeps it on the event too,
    in a private attribute, and so the later failure, so that the protocol runner names the net in ``error``
    as its requests address it. It is no field: it takes no part
    in equality or the repr, and a copy or a pickle leaves it out."""

    firing: int
    transition: str
    kind: Literal[
        "transition_function", "placement_function", "net_function", "token_copy", "parameter_copy", "result",
        "timed_out", "deadline_passed", "cancelled",
    ]
    error: str
    put_back: tuple[ArcToken, ...]
    abandoned: bool = False
    amounts: tuple[FiringAmount, ...] = ()

    def __getstate__(self) -> dict:
        state = dict(self.__dict__)
        state.pop("_refusal", None)
        state.pop("_later_words", None)
        return state


@dataclass(frozen=True)
class TryFailed:
    """A try of a firing failed and another follows (``Transition.tries``): the firing
    keeps its tokens and its room and waits between tries. ``try_number`` is the try
    that failed, 1 for the first; ``kind`` how, ``"transition_function"``,
    ``"placement_function"`` or ``"timed_out"``, and
    ``error`` the original exception (``"TypeName: message"``), as ``Failed`` gives
    them; ``next_try_at`` the instant on its net's clock its next try is due; and
    ``abandoned`` whether its function was abandoned (``FunctionReturned``). The last try's
    failure is told as ``Failed`` alone. A refusal that names a net, and a later failure,
    are kept on it privately as on ``Failed``, for the protocol runner."""

    firing: int
    transition: str
    try_number: int
    kind: Literal["transition_function", "placement_function", "timed_out"]
    error: str
    next_try_at: datetime.datetime
    abandoned: bool = False

    def __getstate__(self) -> dict:
        state = dict(self.__dict__)
        state.pop("_refusal", None)
        state.pop("_later_words", None)
        return state


@dataclass(frozen=True)
class TryLaunched:
    """A try of a firing after the first was launched (``TryFailed``): ``try_number``,
    2 or more, and ``launched_at``, the instant of this try's launch on its net's
    clock. The firing's first try is told by its ``Launched``."""

    firing: int
    transition: str
    try_number: int
    launched_at: datetime.datetime


@dataclass(frozen=True)
class FunctionReturned:
    """The function of a failed firing, which the engine abandoned
    (``AbandonedFunctions``), returned, or its thread let go of it uncalled: the net
    launches again once every one abandoned in it, in the nets around it and inside
    them, has returned. ``firing`` is the
    firing's id, ``transition`` its transition. What the function returned went
    nowhere. ``error`` is what it raised after it was abandoned, worded and kept as
    ``Failed`` words and keeps an error, and ``None`` where it raised nothing then;
    the library's own stopping of an async function is no error. Such an error is
    logged at warning level too, as the function ends."""

    firing: int
    transition: str
    error: Optional[str] = None

    def __getstate__(self) -> dict:
        state = dict(self.__dict__)
        state.pop("_refusal", None)
        return state


@dataclass(frozen=True)
class Added:
    """A token arrived from outside a firing (``Extend``, ``SetTokens``, a put).
    ``place`` is a ``PlaceKey``. ``firing`` is the id of the firing whose transition
    function made the write, a firing of the net around that took the token carrying
    this net, whose ``Landed`` follows (``CarriedWrites``); ``None`` for a write by a
    program's call."""

    place: PlaceKey
    token_id: int
    firing: Optional[int] = None


@dataclass(frozen=True)
class Removed:
    """A token was removed from outside a firing (``SetTokens``, a take, a
    removal by id, ``Remove``). ``place`` is a ``PlaceKey``; ``firing`` as for ``Added``."""

    place: PlaceKey
    token_id: int
    firing: Optional[int] = None


@dataclass(frozen=True)
class Mutated:
    """A token was replaced in place from outside a firing, keeping its id and
    its position among the place's tokens (``NestedNets.replace``, ``Replace``). A firing's own
    tokens never are: a transition function changes a token by taking it and putting a new one
    back. ``place`` is a ``PlaceKey``; ``firing`` as for ``Added``."""

    place: PlaceKey
    token_id: int
    firing: Optional[int] = None


@dataclass(frozen=True)
class AmountAdded:
    """An amount arrived at a quantitative place from outside a firing
    (``NestedNets.add_amount``, ``AddAmount``). ``place`` is a ``PlaceKey``, ``amount`` a number of
    the place's kind, and ``level`` the place's level as the change left it, so that a reader adds
    nothing up.

    A set of the number (``NestedNets.set_amount``, ``SetAmount``) is told as what was present,
    ``AmountRemoved``, and the number set, ``AmountAdded``, once both are done: each has the level
    the set left, and either amount may be 0 or below. A net told whole tells what is present at
    each quantitative place so."""

    place: PlaceKey
    amount: Union[int, float]
    level: "Union[Level[int], Level[float]]"


@dataclass(frozen=True)
class AmountRemoved:
    """An amount was removed from a quantitative place from outside a firing
    (``NestedNets.remove_amount``, ``RemoveAmount``, a set). The fields are as for
    ``AmountAdded``."""

    place: PlaceKey
    amount: Union[int, float]
    level: "Union[Level[int], Level[float]]"


@dataclass(frozen=True)
class Switched:
    """A transition was switched on or off (``SwitchOn``/``SwitchOff``)."""

    transition: str
    switched_on: bool


@dataclass(frozen=True)
class ParamChanged:
    """``NetParams.set`` set the net parameter ``param`` (``Net.params``). A
    transition's constants are fixed when the net is built, so no event tells of
    one."""

    param: str


@dataclass(frozen=True)
class CommandRefused:
    """A command taken from ``RunContext.inbox`` was refused, malformed ones included, and
    nothing in the net changed. ``command`` is the very command; ``refusal`` the error,
    which ``RunContext.strict`` raises after this is told: it leads with one reason, and
    where there are more its ``also`` holds the others (``PetritypeError``). A change asked by a
    call of the program's own raises to its caller and is not told here."""

    command: Any
    refusal: Exception


@dataclass(frozen=True)
class Resynced:
    """Every token of a place, or the number of a quantitative place, may have changed at
    once, each token with a fresh id: the
    place was loaded (``import_marking``, a saved form), or the net is told as it
    is after changes no one was told of (``NetEvents``). The events cannot describe
    what happened there; refetch the place."""

    place: str


@dataclass(frozen=True)
class Nested:
    """``event`` happened inside an inner net. ``path`` leads to that net from the
    net this record was drained from, one ``PathStep`` per level, so
    ``(PathStep("Depot", 17, "cabin"),)`` for the cabin of token 17 standing in
    Depot, ``(PathStep("Level 3"),)`` for the subnet of the subnet place
    ``Level 3``, and two steps for a net one level further down. The path is as
    it stood when the event was recorded (the place the token was in at the
    time); ``nested_id`` is the inner net's ``net_id``, which does not change
    when the token moves. One wrapper whatever the depth: ``event`` is never
    itself a ``Nested``. An inner event names the inner net's places by their
    own names, its port places included."""

    path: tuple[PathStep, ...]
    nested_id: int
    event: "Event"


Event = Union[
    Reserved, Launched, Landed, Failed, TryFailed, TryLaunched, FunctionReturned, Added, Removed, Mutated, AmountAdded,
    AmountRemoved, Switched, ParamChanged, CommandRefused, Resynced, Nested,
]
