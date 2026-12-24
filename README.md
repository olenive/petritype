# Petritype

Typed, executable, visual Petri nets in Python.

Petritype turns [Petri nets](https://en.wikipedia.org/wiki/Petri_net) into a practical tool for building and visualising data processing pipelines. Places are typed containers, transitions are Python functions, and tokens are your actual data: Pydantic models, dataclasses, primitives. Types are checked at runtime, so a wiring error surfaces at once.

*Early stage — contributions and feedback welcome.*

This README is a tour. How a net behaves is set out in short numbered rules in [`rules/`](https://github.com/olenive/petritype/tree/main/rules), shared with the Rust library, and each name's docstring says the rest. [`CHANGELOG.md`](https://github.com/olenive/petritype/blob/main/CHANGELOG.md) lists what each release changes, what can break a program first.

<p align="center"><img src="https://raw.githubusercontent.com/olenive/petritype/main/images/docs/illustrations/readme_example/animation.gif" alt="Pipeline animation" width="380"></p>

**Contents:** [Core idea](#core-idea) · [Quickstart](#quickstart) · [Key features](#key-features) · [Runtime](#runtime--observable-interactive-nets) · [Net protocol](#net-protocol--run-a-net-as-a-process) · [When to use this](#when-to-use-this) · [Background](#background-what-is-a-petri-net) · [Not built yet](#not-built-yet) · [Installation](#installation) · [Examples](#examples)

## Core idea

A Petri net has two kinds of nodes connected by directed arcs:

- **Places** (blue ovals) — typed containers that hold tokens
- **Transitions** (green rectangles) — functions that take tokens from input places and put tokens into output places

A transition is **enabled** when it is switched on, a **binding** exists (a choice of tokens for its input arcs that their filters and its guard accept), its firing fits its places' limits, and fewer of its firings are reserved, in flight or between tries than its auto-concurrency, 1 unless declared. When it fires, it takes the tokens its input arcs take, calls its **transition function**, and puts the result along its output arcs. The tokens across all places, the **marking**, are the state of the system.

Each place declares the Python type it accepts, and every token is checked against it, so the net encodes the shape of your pipeline: what types flow where, what each function expects, and where each outcome ends up.

## Quickstart

```python whole
import asyncio
from petritype import Arcs, NetOperations, Place, Transition

# 1. Define your types and functions
def double(x: int) -> int:
    return x * 2

# 2. Build the net: a transition declares its arcs, each input named by its function's argument
net = NetOperations.build([
    Place('Input', int, [1, 2, 3]),
    Transition('Double', double, inputs=[Arcs.take('x', 'Input')], outputs=[Arcs.output('doubled', 'Output')]),
    Place('Output', int),
])

# 3. Fire: each call launches the net's choice and, with wait, lands it
async def fire_until_rest() -> int:
    fired = 0
    while await NetOperations.fire(net, wait=True):
        fired += 1
    return fired

fired = asyncio.run(fire_until_rest())

print(net.place('Output').tokens)  # [2, 4, 6]
```

`build` takes the places and the transitions, each transition with its function and its arcs: an input arc names the function's argument and its place, an output arc names a result and its place. `fire` launches one transition, the net's choice or the one named, and returns at launch, or with `wait=True` once the firing has ended; a later call on the net lands what has returned. Every name this README uses is imported from `petritype`; only the drawing modules, which need the `viz` extra, are imported by their own path.

## Key features

### Typed places

A place declares the type of its tokens, as `Place('Scores', float, [0.95, 0.87])` does, and a token is checked wherever it enters: a value of another type is refused, and a result that fits no output place fails its firing, or is refused when the net is built where the function's return annotation shows it. A value fits a type strictly: `True` is no `int` and `1` no `float` (`rules/in-python.md`).

For pipeline-shaped nets, `build(..., expect_acyclic=True)` (or `NetCheck.assert_acyclic(net)`) refuses token cycles, naming the path, and `NetCheck.assert_no_source_transitions(net)` refuses a transition that consumes nothing and so can fire forever; a net that passes both comes to rest. A net that cycles on purpose is bounded at run time instead (`RunContext.error_after_n_firings`).

### Arcs

A transition declares its arcs, `inputs` and `outputs`, in order, each named: an input by the transition function's argument it fills, an output by the result it carries. `Arcs` makes them:

```python whole
from petritype import Arcs, Filters, Transition

Transition("Cook", cook,
           inputs=[Arcs.take("eggs", "Eggs", list_of=3),                   # the three oldest eggs, as a list
                   Arcs.read("staff", "Staff", list_of="all", at_least=1), # every member of staff; one at least
                   Arcs.inhibit("urgent", "Orders", count=2,               # while fewer than two urgent orders wait
                                filter=Filters.equal("priority", "urgent"))],
           outputs=[Arcs.output("omelette", "Omelettes")])
```

| Input | Hands the function | Enabled while there are | Drawn |
| --- | --- | --- | --- |
| `Arcs.take(name, place)` | the oldest token, taken | one | solid arrow |
| `Arcs.take(..., list_of=n)` | the n oldest, taken, as a list | n | solid, `n` at the place |
| `Arcs.take(..., list_of="all", at_least=n)` | every token, taken, possibly `[]` | n | solid, a square at the place |
| `Arcs.read(name, place)` | the oldest token, left in place | one | dotted grey arrow |
| `Arcs.read(..., list_of=n)` | the n oldest, as a list | n | dotted, `n` at the place |
| `Arcs.read(..., list_of="all", at_least=n)` | every token, possibly `[]` | n | dotted, a square at the place |
| `Arcs.inhibit(name, place, count=n)` | nothing | fewer than n (1 by default) | dotted grey, a small circle at the transition |

In the literature's names an arc takes a number, a **reset arc** takes all, a **read arc** reads a number, and an **inhibitor arc** enables its transition only while its place holds fewer than its count; one that reads all is a **survey arc**, Petritype's own name. An arc that declares `list_of`, a 1 included, hands a list; the function's annotation must agree, which is checked when the net is built. A `filter` makes an arc **keyed**: it takes, reads or counts only the tokens the filter accepts ([token keys](#token-keys-and-queries)). Input arcs of one transition may share a place, each with tokens of its own.

An output arc carries one new token per firing unless it declares a `count` or a range (`at_least`, `at_most`), each a number, `Arcs.as_many_as("arc")` or, for a most, `"any"`; or `passes_on`, the input arc whose tokens it passes on:

| Output | Each firing produces along it | Drawn at the place |
| --- | --- | --- |
| `Arcs.output(name, place)` | one new token | nothing |
| `Arcs.output(..., count=n)` | n | `n` |
| `Arcs.output(..., at_least=0, at_most=1)` | none or one | `0..1` |
| `Arcs.output(..., at_least=1, at_most="any")` | one or more | `1..any` |
| `Arcs.output(..., count=Arcs.as_many_as("parcels"))` | as many as `parcels` took | `as many as parcels` |
| `Arcs.output(..., passes_on="parcels")` | every token `parcels` took, passed on | `passes on parcels` |
| `Arcs.output(..., passes_on="parcels", at_least=0)` | some of them, passed on | `passes on parcels`, `0..as many as parcels` |

Output arcs of one transition may share a place where each carries something else. What an arc declares is checked when the net is built, and a firing that produces a number its arc does not allow fails as it lands. The full rules, and how each arc is drawn, are in `rules/arcs.md`.

### What a transition function returns

A transition function gives its results by output arc name with `Results`, or returns a value that goes by type along the one output arc whose place it fits; an arc left out gets no token, which its arc must allow. For routing of its own, a transition declares a **placement function**, handed what the transition function returned, which answers a `Placement`: output arc names and tokens, in the order they land.

```python whole
from petritype import Arcs, Placement, Results, Transition

def price(order: Order, promotions: list[Promotion]) -> Results:
    savings = [saving(p, order) for p in promotions if applies(p, order)]
    return Results(priced=receipt(order, savings), savings=savings)

def route_result(result) -> Placement:
    return Placement([("approved" if result.score > 0.9 else "needs_review", result)])

Transition('Classify', classify, placement_function=route_result,
           inputs=[Arcs.take('item', 'Items')],
           outputs=[Arcs.output('approved', 'Approved', at_least=0, at_most=1),
                    Arcs.output('needs_review', 'Needs Review', at_least=0, at_most=1)])
```

A placement function runs with the transition function, under its real-time limit, and reads and changes no net. A function that sends on a token it took, unchanged, returns `PassOn(token)`, annotated `-> PassOn[Parcel]`, along an arc that declares `passes_on`; the token keeps its id within its net, where any other result is a new token.

How a `None`, a list and a return annotation are read is in `rules/in-python.md`.

### Guards, priorities, timings and selectors

The engine searches for a binding with the arcs in declaration order and each arc's tokens oldest first, and fires the first that passes, so a run that fires one firing at a time repeats.

- **`guard`** — a condition across a transition's arcs, made by `Guards`: `Guards.function(f)`, handed the input arcs and net parameters it names; `Guards.same_key(...)`, which pairs two arcs by a key of each; `Guards.all_of(...)`.
- **`priority`** — a finite number, 0 by default, or `Priorities.function(f)`. A transition is **firable** when it is enabled, due if it is timed, and no transition of higher priority in its net is firable or has a firing in flight.
- **`timing`** — when a transition is due on its net's clock, made by `Timings`: `after`, `every`, `daily_at` or `Timings.function(f)`. **`net_time_deadline`** is by when each firing must have landed.
- **`transition_selector`** — the net's one selector, `Selectors.function(f)`, handed the names of the firable transitions that can launch now; without one, `tie_break` chooses: `"first_declared"` (the default), `"last_declared"` or `"round_robin"`.

```python fragment: ... stands for arcs and nets left out
from petritype import Guards, Priorities, Selectors, Timings

def fits(parcel: Parcel, van: Van, margin: float) -> bool:   # two arcs and a net parameter
    return parcel.weight + margin <= van.room

Transition("Load", load, guard=Guards.all_of(Guards.same_key(("parcel", "zone"), ("van", "zone")), Guards.function(fits)),
           inputs=[Arcs.take("parcel", "Parcels"), Arcs.take("van", "Vans")])

Transition("Restock", restock, priority=5, inputs=[...])          # before anything else

def urgency(order: Order) -> float:                                # the order it would take
    return order.minutes_waiting

Transition("Serve", serve, priority=Priorities.function(urgency), inputs=[Arcs.take("order", "Orders")])

def cheapest(offered: list[str], budget: int) -> str:              # names, then parameters
    return offered[0] if budget > 10 else offered[-1]

NetOperations.build([...], params={"budget": 20}, transition_selector=Selectors.function(cheapest))

Transition("Ship", ship, net_time_deadline=Timings.after(timedelta(minutes=5)), inputs=[...])
```

**Questions change no net.** A guard, a filter, a key function, a priority, a timing, a deadline, a wait between tries, a selector and a binding function each answer a question. While one runs, every change to any net is refused with `ReadOnlyError`: a token moved between binding a firing and making it could already be promised to that firing. Those handed tokens get the tokens themselves, never copies, so changing one is at your own risk, which a frozen token type rules out.

**A net keeps their answers**, and asks again only where a change can reach. A guard, a filter, a priority or a binding function that reads anything but its tokens, levels and parameters marks its transition `reads_external_state=ExternalState(...)`, and is then asked again in each piece of work: a choice, a step, a round of a run, a state told. Within one, a filter is asked once of a token whatever arcs carry it, and a guard, a priority and a binding function once of the same tokens, levels and parameters, whatever transitions carry it and whatever changes beside them, and the one answer stands; a run about to end or to sleep rests on its round's answers. The rules are in `rules/enabling.md`, `rules/nets-and-tokens.md` and `rules/firing.md` 4.

### Binding functions

A transition's **binding function** says what a firing takes, before it starts: the arcs declare the limits, and it chooses within them. Each argument names an input arc, an output arc or a net parameter, and carries a type hint; an arc that takes annotated `Candidates[T]` is one it decides, handed its free tokens, oldest first, with its place's `Level`, and the engine picks every other arc's tokens as before. It answers the tokens each arc it decides takes, or `None` where nothing can move, and the answer is judged against every limit, never cut:

```python fragment: ... stands for arcs left out
from petritype import BindingFunctions, Candidates

def heaviest_two(parcels: Candidates[Parcel], pallet: Pallet) -> Optional[dict[str, list[Parcel]]]:
    return {"parcels": sorted(parcels, key=lambda p: -p.weight)[:2]}

Transition("Load", load, binding_function=BindingFunctions.function(heaviest_two), guard=Guards.function(fits),
           inputs=[Arcs.take("parcels", "Shelf", list_of=2), Arcs.take("pallet", "Pallets")], outputs=[...])
```

Three standard ones decide arcs of all, oldest token first: `BindingFunctions.as_much_as_fits("a", least=..., most=...)`, the most that fits along one arc; `declaration_order(*arcs)`, each in the order declared taking as much as fits; and `even_shares(*arcs)`, each its least, then the room dealt one token at a time. A transition that passes on the tokens of two arcs of all into one place with a capacity, or puts as many there, needs one to say how that room is shared. The rules, and what is drawn, are in `rules/enabling.md` 16 to 23.

### Launching and landing

A firing has two moments, its launch and its landing. `fire` and `step` return at launch with a `Firing` for each (its `id`, `transition`, `path` and, once it has ended, its `outcome`); a net changes only inside a call on a net of its tree, so a transition function's result waits until a call lands it.

```python whole
from petritype import NetOperations

firing = await NetOperations.fire(net, 'Double')     # by name, or the net's choice with none
firings = await NetOperations.step(net)              # a maximal step of the net's own transitions
await NetOperations.until_returned(net)              # woken, landing nothing, once there is something to land
ended = await NetOperations.catch_up(net)            # what has returned, without blocking: for a frame loop
outcomes = await NetOperations.wait(net, [firing, *firings])   # each landed, or failed with a kind and an error
ended = await NetOperations.cancel_in_flight(net)    # land what has returned, cancel the rest
```

`wait` gives `None` for a firing reserved, or left between tries that nothing it waits for can end. `cancel_in_flight` first lands what has returned, then cancels what was under way in the net and the nets inside it when it asked, and hands back both; a firing in a net that an abandoned function still keeps is handed back with no outcome, and ends as cancelled once that function has returned. `cancel(net, 'Approve')` cancels the oldest reservation of a transition, and `cancel(net, firing=id)` a firing reserved or between tries. A firing by name that cannot launch now is refused with the first reason that applies, and nothing changes (`NotEnabledError`, `OutrankedError`, `WaitingForThreadError` and the others the docstring of `fire` lists).

A synchronous transition function runs on a thread of its own, unless its transition declares `inline=True`, which runs it on the engine's thread; an async one runs as a task of the event loop running at its launch. The **thread limit** is how many threads the transition functions of a tree of nets may use at once: `threads=n` on `fire`, `step` or `launch`, or in a `RunContext`, states it, as `ThreadLimits.set(net, n)` does without launching, for the whole tree until stated again; 16 applies where none ever was. A call on a thread uses `1 / per_thread` of a thread from its launch until its firing lands or fails, or its try fails. In standard Python one thread runs Python code at a time whatever the limit, so threads overlap functions that wait.

A transition's `real_time_limit`, else its net's, else five minutes, is the real time each try of a firing may take from its launch. A firing that reaches it with no try left fails, its tokens back. An async function is cancelled; one on a thread cannot be stopped, so it is abandoned: nothing in its tree launches until it returns (`FunctionStillRunningError`, `AbandonedFunctions.of(net)`), and every change it asks of a net of its tree is refused. A run that would launch there ends with that error, or waits for the return where the function's transition declares `switched_off_when_failed`. A transition function asks for its firing with an argument named `firing`, a `FiringInfo` with its `real_time_left`, whether it was `abandoned`, and `note(...)` to hand back what the firing meant. The rules are in `rules/firing.md`.

### Failure and tries

If a transition function raises, the firing fails, its outcome's error a `TransitionFailedError` (a run raises it), and every token it took is back in its place with its id. Landing is all or nothing: every output is checked before any lands. The function is handed copies of what it takes or reads unless their type is frozen, so a change it made before failing is not in the place; what it writes into a net its token carries lands only with the firing, and what it did outside the nets stays done.

```python whole
from petritype import NetOperations

firing = await NetOperations.fire(net, 'Charge Card', wait=True)
e = firing.outcome.error   # a TransitionFailedError, or None when it landed
e.transition_name          # 'Charge Card'
e.consumed                 # {'order': <the token taken, now back in its place>}
e.__cause__                # the original exception
e.later                    # None, or a LaterFailure: a second failure of the same firing
```

`firing.outcome.kind` says what failed: the transition function, the placement function, the result, the real-time limit, a deadline or a cancel among them. *Expected* failures are the function's job: catch them and return an error token, and routing by type (`-> Receipt | FailedOrder`) delivers it to an error-handling place.

A transition, or its net for each transition that does not, may declare `tries`, how many times a firing's function may be started, and `wait_between_tries`, made by `Timings` (doubling from one second unless given); the firing keeps its tokens between tries. `switched_off_when_failed=True` switches the transition off when a firing of it fails, a cancel excepted, until `NetOperations.switch_on(net, "Charge")`; that failure ends no run:

```python fragment: ... stands for arcs left out
Transition("Charge", charge, tries=3, switched_off_when_failed=True, inputs=[...], outputs=[...])
```

Each of the library's own exceptions inherits from `PetritypeError`, which a caller can catch without catching unrelated Python errors, and from a standard base such as `ValueError` or `TimeoutError`. A write from outside a firing that is refused for several reasons at once raises the first, and its `also` holds the others, each an error of its own.

### Why nothing fires

`TransitionStatuses.of(net, name)` says where one transition stands, and `of_net(net)` where each does: its `enabling` (enabled or not, its enabling degree, whether it waits for a free token), whether it is `firable`, the place's limit that alone holds it back (`held_back`), what outranks it (`outranked_by`), when it is `due`, and which of its functions failed (`enabling_failed` for a guard or a filter, `binding_failed`, `priority_failed`, `timing_failed`).

`NetOperations.waiting(net)` says what a whole net waits for, and `RunSummary.waiting` what a run that ended with something left waits for: `held` where a firing holds the net asked itself and something in it is enabled or reserved, else the first of these that holds, in the order of `rules/time.md` 20, its names and instants as fields and `words` for people; or `None`.

| `kind`, class | The net waits for | What a program can do | Rule in `rules/` |
| --- | --- | --- | --- |
| `launch`, `LaunchWaiting` | the launch of a firing reserved | `launch` it or `cancel` it | `firing.md` 8, 9 |
| `thread`, `ThreadWaiting` | in a net inside another, a thread that a firing outside it has | run it again once that firing has ended | `firing.md` 15 |
| `clock`, `ClockWaiting` | something due at an instant, or due already in a net a firing holds | `advance` a clock that stands still; wait for that firing | `time.md` 20 |
| `switch`, `SwitchWaiting` | a firing between tries, its transition switched off | `switch_on` the transition, or `cancel` the firing | `firing.md` 27, 28 |
| `free_token`, `FreeTokenWaiting` | a token in use that an enabled transition needs | wait for the firing that holds it, or `cancel` it if reserved or between tries | `enabling.md` 8 |
| `held`, `HeldWaiting` | a firing that holds a token whose net has something enabled, or, `token` being `None`, the net asked itself | the same | `nets-inside-nets.md` 20 |

A firing that has taken or reads a token holds the nets the token carries, as does an abandoned function handed it; a firing with an arc on a subnet's port holds the subnet. Until it lets go, a write, a setting or a firing there is refused (`HeldByFiringError`, `SubnetHeldError`). `NetHeldError` refuses a launch in a net that a transition of the net around holds still while it waits for a token in use. `NetOperations.net_held_by(net)` and `token_held_by(net, place, id)` name the firings that hold a net a token carries, or a token, and `in_flight_summary(net)` counts the firings reserved, between tries and in flight in a net and inside it, and the abandoned functions of its tree.

### Large data: `Shared`

A field annotated `Shared[...]` holds one value that is never copied: it counts as frozen, so a frozen token is handed over as itself, and a token that is copied shares the field with the original. It suits a data frame, an array or a trained model, and a lock or a client, which cannot be copied at all:

```python whole
import pandas as pd
from petritype import Shared
from pydantic import BaseModel

class Batch(BaseModel, frozen=True):
    name: str
    frame: Shared[pd.DataFrame]      # read as batch.frame.value
```

The library cannot check that a transition function leaves a shared value unchanged: a failed firing puts the token back with the value as the function left it. A client that firings in flight at once share must be safe to use from several threads.

### A place's limits

A place may declare a `capacity`, the most tokens it may hold, and a `minimum`, how many a token leaving it must leave behind: `Place("Truck", Parcel, capacity=12, minimum=2)`. A transition is enabled only if its firing fits: room for what its output arcs may carry, and each place it takes from keeping its minimum. A write from outside that would break a limit is refused whole (`PlaceFullError`, `BelowMinimumError`), and a limit no firing could ever meet is refused when the net is built. The rules are in `rules/places.md`.

### Batch firing

A transition may declare that it fires in batches, `batch=True` or a bound, `batch_at_least` or `batch_at_most`: one firing does its transition as many times as the search finds a binding, up to the most, with one call of its transition function. Each arc that takes declares `list_of` and hands that many for each time, and the function gives a list along each output arc:

```python whole
import asyncio
from petritype import Arcs, NetOperations, Place, Transition

def throw(lumps: list[str], wheel: str) -> list[str]:   # one call: two lumps a time, in the order of the times
    return [f"pot of {a} and {b}" for a, b in zip(lumps[::2], lumps[1::2])]

net = NetOperations.build([
    Place("Clay", str, [f"lump {n}" for n in range(1, 8)]),
    Place("Wheel", str, ["wheel"]),
    Transition("Throw", throw, batch_at_least=2, batch_at_most=3,
               inputs=[Arcs.take("lumps", "Clay", list_of=2), Arcs.read("wheel", "Wheel")],
               outputs=[Arcs.output("pot", "Greenware")]),
    Place("Greenware", str),
])
asyncio.run(NetOperations.fire(net, "Throw", wait=True))
print(len(net.place("Greenware").tokens))   # 3: one firing, three times; the lump left is too few for another
```

### Nets inside nets

A token can hold nets of its own: declare the place `nested=True`, and each token is a `Net` or an object whose `__petritype_nets__()` names the nets it holds. A **subnet place**, `SubnetPlace("Level 1", level_net)`, holds one net for the whole life of the net around it, reached through the subnet's [ports](#ports-and-encapsulated-nets). The net around runs the nets inside it as part of running itself, in the order each place's **stepping rule** gives: `"inner_first"` (the default), `"take_turns"`, `"outer_first"` or `"passive"`, which leaves them to the program. An arc that takes a token which carries a net names in its `reaches` the places of that net its transition function writes, and the function passes the token on back to its place:

```python whole
from petritype import Arcs, NestedNets, Net, PassOn, Place, Port, SubnetPlace, Transition
from pydantic import BaseModel

class Vehicle(BaseModel):
    name: str
    cabin: Net                       # an inner net, built from a template
    def __petritype_nets__(self):
        return {"cabin": self.cabin}

def board(passenger: str, vehicle: Vehicle) -> PassOn[Vehicle]:
    NestedNets.put(vehicle.cabin, "Door", [passenger])   # the only way in: through the token, at a port
    return PassOn(vehicle)                               # back where it stood, with its id

Place("Depot", Vehicle, [Vehicle(name="Bus 7", cabin=cabin)], nested=True, stepping="outer_first")
Transition("Board Depot", board,
           inputs=[Arcs.take("passenger", "Platform"),
                   Arcs.take("vehicle", "Depot", reaches=("Door",))],   # the cabin marks "Door" port=True
           outputs=[Arcs.output("vehicle", "Depot", passes_on="vehicle")])

SubnetPlace("Level 1", level_1)                                         # a net whose "Lobby" is a port
Transition("Enter", moves, inputs=[Arcs.take("hero", "Door")],
           outputs=[Arcs.output("hero", Port("Level 1", "Lobby"), passes_on="hero")])
```

A transition function changes no net of its own tree but the nets carried by the tokens its firing took, where what it writes lands with the firing; a write at a place its arc's `reaches` does not name is refused with `UndeclaredReachError`. A net carried by a token is in one place at a time: take it out first, or put a copy, `NestedNets.duplicate(token)`. A net also carries **net parameters** (`build(..., params={"seats": 2})`), handed to a guard or a transition function that names them. A parameter is data that a save writes and reads back as it was, which is checked as it is declared and at every set (`ParamNotSerializableError`). A live connection is made by a transition function from details held in parameters, and a secret is no parameter's value, since parameters are saved and shown to readers of the wire.

### Ports and encapsulated nets

A net marks its **port** places, `Place("Orders In", str, port=True)`, where tokens may come in from outside. Every net is **encapsulated** unless it is built with `exposed=True`: from outside, tokens are put, taken and replaced only at its ports, and the program and the runner write no place of a net inside an encapsulated net. So the drawing of a net shows every way a token comes into it, and a write from outside at a place that is not a port is refused with `EncapsulatedNetError`:

```python whole
from petritype import NestedNets, NetOperations, Place

post = NetOperations.build([
    Place("Inbox", str, port=True),   # written from outside
    Place("Ledger", str),             # the post's own
])
NestedNets.put(post, "Inbox", ["Dear Ada"])   # lands
NestedNets.put(post, "Ledger", ["IOU"])       # EncapsulatedNetError
```

To make a refused write land, start the net with the token in its definition, mark the place as a port, or, for a net meant to be written anywhere, declare it exposed. A place's tokens, a net's `params` and its `switched_off` are read-only, but Python cannot stop a program changing a token object in place, which the net does not see, or a transition function keeping a reference to one: change a token through the library, `NestedNets.replace(net, place, token_id, token)`. The rules are in `rules/nets-inside-nets.md` and `rules/from-outside.md`.

### Groups

A **group** is a named set of places and transitions of one net, set with `group="Walk"` on each node, that only drawings read: it changes nothing about how the net runs. The Graphviz drawing frames each group with a dotted line titled with its name, and `net.groups` lists them. A group is a label on parts of one net that share places freely; a part that is really separate, with its own tokens and reached only through ports, is a subnet place.

### Token keys and queries

A place can declare **keys**, named values worked out from each token as it lands, and a net can then be asked for the tokens a filter accepts:

```python fragment: ... stands for tokens left out
from petritype import Filters, Key, Parameter, Query

Place("Dock", Parcel, [...], keys=("weight", "zone", "courier"))            # fields, of their annotated kinds
Place("Dock", Parcel, [...], keys={"zone": Key(lambda p: p.zone, kind=int)})

Query.matches(net, Filters.greater_than("weight", Parameter("limit")))       # every parcel over the limit
Query.matches(net, Filters.absent("courier"), places=["Dock"])               # in Dock, with no courier
Query.distinct(net, "courier")                                               # ['Ada', 'Ben', ...]
```

A key is a string, a whole number, true or false, or a number with a fraction. It is worked out again when a net its token carries changes; where that fails, the change stands, the token rests without keys until a later change gives it lawful ones, and the call or the run that made the change raises `KeyFailedError` (`rules/nets-and-tokens.md` 12).

A filter is made by `Filters`: the standard ones compare a key with a value or a net parameter, and `Filters.function(f)` is a designer's own. A filter makes an arc keyed and draws a filtered view, which says how many tokens it hides, and the standard ones drive the net protocol's queries.

### Visualisation

> Needs the [`viz` extra](#installation) and the Graphviz `dot` binary on your PATH (`brew install graphviz` / `apt install graphviz`).

Built-in Graphviz rendering shows the net structure, types and current tokens, and, in concurrent runs, the transitions whose firings are in flight. The example notebooks (marimo) step through and animate execution live.

```python fragment: it needs Graphviz, and a notebook to display in
from petritype.plotting.rustworkx_graph import RustworkxGraph
from petritype.plotting.simple_graphviz import SimpleGraphvizVisualization

# The renderer draws a rustworkx view of the net, built once from the net
pydigraph = RustworkxGraph.from_net(net)

# Static net image
SimpleGraphvizVisualization.graph(pydigraph)

# Step-by-step animation, inside a notebook (`display` comes from marimo/IPython)
async for step, diagram, fired in SimpleGraphvizVisualization.animate_execution_generator(
    net, pydigraph
):
    display(diagram)
```

What the drawing shows of each feature is in the `Drawn:` lines of `rules/`.

### Saving and loading

A net whose places all have a JSON form (pydantic models, scalars, nets) can be saved and loaded: `net.export_marking()` and `net.import_marking(...)` for the marking alone, `NetJson.save(net)` and `NetJson.restore(saved)` for the whole net, rebuilt through a template registered with `@Templates.template("Cabin")`. A save holds only landed work.

### Declaring a net

`@petri_net` marks a function as a net factory, with a mode (`manual`, `24/7`, `batch` or `cron`), for discovery and for the [protocol runner](#net-protocol--run-a-net-as-a-process); restarting a `24/7` net that failed is the host's job. Beside it a net can declare the controls a viewer shows for it and how its places are drawn:

```python whole
from petritype import ControlSpec, Net, PlaceStyle, petri_net

@petri_net(
    name="traffic-light",
    controls={
        "car": ControlSpec.inject("Waiting", car, "+ Car", kind="text", config={"placeholder": "name"}),
        "change": ControlSpec.fire("Change", "Change"),
        "release": ControlSpec.launch("Hold", "Release", kind="select", config={"options": list(REASONS), "value": "parade"}),
    },
    place_styles={"Light": PlaceStyle(fill="token")},
)
def traffic_light() -> Net:
    return build_traffic_light()
```

The protocol runner serves the controls in the topology and runs one when a viewer presses it, so a viewer draws the buttons without knowing the net; `petritype.marimo_controls` renders the same controls in a marimo notebook.

## Runtime — observable, interactive nets

Beyond firing by hand, `Runner` runs a net to rest or for as long as it is wanted, while you watch it and write to it. The net is the single source of truth; `Runner` is a set of functions, and the run's state is a `RunContext` the caller owns.

```python whole
from petritype import ExecutionMode, NetOperations, RunContext, Runner

watching = NetOperations.observe(net, render)   # render(event, path, net), at every change
ctx = RunContext(net=net, mode=ExecutionMode.CONCURRENT)
await Runner.run_to_completion(ctx)   # or Runner.run_indefinitely(ctx)
NetOperations.unobserve(net, watching)
```

- **Rounds** — a run goes by rounds: each lands what has returned, takes the input that has arrived, and launches what can fire. A run with nothing to do waits, without polling, for a function to return, input, a real-time limit, a due instant or a stop.
- **Two execution modes** — `SEQUENTIAL` (the default) fires one transition at a time; `CONCURRENT` overlaps the functions of firings that do not conflict. Any number of firings may read one token at once, and a firing that takes a token needs it alone.
- **Observation** — `NetOperations.observe(net, observer)` calls the observer at every change, in order, with the event (`Launched`, `Landed`, `Added` and the rest), the path to the net it happened in, and that net. With `record_events=True` a net also keeps its events for `net.drain_events()`. A net that keeps no record and has no observer makes no event.
- **Input** — typed commands put on `RunContext.inbox` are taken by each round: `Extend`, `SetTokens`, `Remove`, `Replace`, `SwitchOn`, `SwitchOff`, `Fire`, `SetParam`, `Launch` and `Cancel`, each applied whole or refused whole. `Extend` and `SetTokens` land only at a port of an encapsulated net. A UI only produces commands; the runner is the only thing that changes the net.
- **Waiting for a launch** — `Transition(..., waits_for_launch=True)`: a firing chosen for it is reserved, its tokens held, until `NetOperations.launch(net, "Approve", value=True)` launches it or `NetOperations.cancel` fails it.
- **A net's clock** — a tree of nets goes by one clock: the time of day, or `Clock.simulated(start)`, which stands still until a run or `NetOperations.advance` moves it, or runs at a `rate`. Timed transitions and deadlines fall due on it; the real-time limit stays real time.
- **Limits** — `Runner.run(ctx, stop_after_n_firings=N)` ends a run by its launches, its inbox left for the next run once they are spent, and `until=instant` at an instant on the net's clock, launching nothing after it. The `RunSummary` it returns tells by `quiesced` whether nothing was left to fire, and by `waiting` [what it left waiting](#why-nothing-fires), the first thing due by `until` that did not launch among it. `RunContext.error_after_n_firings` raises `TooManyFiringsError` before a net fires past it, never for a net that comes to rest at that number. Every launch in the net and the nets inside it counts.
- **Real time** — `run_indefinitely(ctx)` runs until `ctx.stop` is set, waiting for input when nothing can fire; `pace=0.1` puts at least a tenth of a second between the starts of two rounds.

The `RunContext` and `Runner` docstrings say the rest.

### Testing a net

A test on a clock that stands still never sleeps: a run given `until` moves the clock to each instant something is due.

```python whole
import asyncio
from datetime import datetime, timedelta, timezone
from petritype import Arcs, Clock, NetOperations, Place, RunContext, Runner, Timings, Transition

NINE = datetime(2026, 1, 5, 9, tzinfo=timezone.utc)

def test_a_sample_is_taken_every_five_minutes():
    net = NetOperations.build([
        Transition("Sample", lambda: 20.5, timing=Timings.every(timedelta(minutes=5)), outputs=[Arcs.output("level", "Levels")]),
        Place("Levels", float),
    ], clock=Clock.simulated(NINE))
    NetOperations.check_kept_answers(net)
    asyncio.run(Runner.run(RunContext(net=net), until=NINE + timedelta(minutes=15)))
    assert net.place("Levels").tokens == [20.5, 20.5, 20.5]   # 09:05, 09:10 and 09:15
```

`check_kept_answers` raises `KeptAnswerError` where a guard, a filter, a key, a priority or a binding function reads what the net does not hold and no transition declares. `NetOperations.set_clock` gives a built net another clock and `set_clock_rate` lets a simulated one run; `next_due` tells the next instant anything is due, and `recheck_in` how long until external state is read again. A clock may name its source of real time: `Clock.real(ManualTime(NINE))` takes it, for real-time limits too, from one the test moves with `move_on` in place of the machine's, `RealTime()`. A binding function is tested by calling it with a `Candidates(tokens, level)`, its `Level` made by hand.

## Net protocol — run a net as a process

```bash
python -m petritype.runner --module your.nets            # serve on stdin/stdout
python -m petritype.runner --describe --module your.nets # list the nets it carries
```

`petritype.runner` serves the nets a module declares with `@petri_net` over the [net protocol](https://github.com/olenive/petritype/blob/main/PROTOCOL.md): newline-delimited JSON on stdin and stdout, the same protocol the Rust library's `petritype-runner` speaks, so a host or a viewer drives either runtime the same way. It loads, reads, fires, steps, runs, writes to and queries a net, nets inside it included, and tells every change as a notification. A `print` in a transition function goes to stderr; stdout belongs to the protocol. No extra is needed. Both runtimes are checked by replaying the recorded transcripts under `tests/protocol/`.

## When to use this

Petritype suits stateful data processing where stages hold data in different forms, which the typed places make explicit; where outcomes are hard to predict, and the net shows the branching that conditionals hide; and where a complex process must be reasoned about, since the net is both the implementation and the documentation. It has been particularly useful for processes with many calls to stateful external data sources, where not all paths can be known in advance.

It suits less well a straightforward chain of pure functions, where a net adds complexity without benefit; processing where the order of changes to shared state matters and is hard to control, since each firing changes the net in place; and work where cycles, deadlocks and endless loops, all possible in Petri nets, would be hard to debug.

## Background: What is a Petri Net?

A [Petri net](https://en.wikipedia.org/wiki/Petri_net) is a bipartite directed graph, developed by Carl Adam Petri in 1962 and applied since in chemistry, logistics, manufacturing and protocol verification, for its formal analysis and its picture of concurrency, synchronisation and contention. In the textbook a transition is enabled when each of its input places holds at least as many tokens as its arc's weight.

In the literature's terms petritype builds *coloured Petri nets*: a token's value is its colour and a place's type its colour set, with a transition's function in place of arc expressions. A place is a bag: the order of arrival only settles which choice of tokens fires, the oldest. The net is run as the program itself, with no state-space analysis. A token that carries a net of its own is what the literature calls *nets within nets*, or object nets, and a subnet place is nearest to the *substitution place* of hierarchical coloured nets, but that the inside is a net of its own, with its own stepping. A token's display colour is something else.

## Not built yet

- **Quantitative places**, planned for both libraries: a place that holds a whole or real number in place of a bag of tokens, and arcs that each move a fixed amount or one the binding function gives at launch.

## Installation

```bash
pip install petritype   # or, with uv: uv add petritype
```

Requires Python 3.12+. The base install needs `pydantic` alone; optional features live behind extras:

| Extra | Provides | Install |
| --- | --- | --- |
| `viz` | Graphviz rendering (`petritype.plotting`: `rustworkx` + `pillow`) | `pip install 'petritype[viz]'` |
| `marimo` | Interactive notebook controls (`petritype.marimo_controls`) | `pip install 'petritype[marimo]'` |
| `examples` | Dependencies for running the example notebooks (see [Examples](#examples)) | `pip install 'petritype[examples]'` |

The package ships `py.typed`, so your type checker reads its annotations; CI checks code written against the public API with pyright.

## Examples

The notebooks in [`examples/`](https://github.com/olenive/petritype/tree/main/examples):

| Shows | Notebook |
| --- | --- |
| Statistics of a time series | `examples/time_series_stats/stats_net.py` |
| A state machine: a character moves between rooms, sent on by placement functions | `examples/toy/state_machines/01_rooms.py` |
| Results routed by their type | `examples/illustrations/hypothetical_web_scrape.py` |
| What a returned list becomes, an empty one included | `examples/special_cases/returning_empty_list.py` |
| Arcs that take all, a guard, and tokens passed back | `examples/toy/match_up_tokens/01_match_lengths.py` |
| A timed transition on a simulated clock, and priorities | `examples/toy/interactive_traffic_monitor_notebook.py` |
| A survey arc: orders priced with whatever promotions are running, none included | `examples/arcs_on_empty_places/shop_day.py` |
| A reset arc, a firing that waits for its launch, and declared controls: a traffic light | `examples/arcs_on_empty_places/traffic_light_junction.py` |
| Nets as tokens: a city whose vehicles' cabins are nets | `examples/tokens_as_nets/transit_journey.py` |
| Subnet places: heroes enter two levels, built from one template, through ports | `examples/subnet_places/levels_journey.py` |
| Groups: a hiker's walking, eating and resting | `examples/groups/hike_day.py` |
| Token keys: species drawn through a filter | `examples/token_view_filtering/wildlife_filter.py` |
| Sequential and concurrent runs | `examples/execution_modes/` |
| A run with controls: a parcel sorter | `examples/interactive/parcel_sorter.py` |

Nets under `tests/protocol_nets/`, which the recorded transcripts drive, show what no notebook does: binding functions (`depot.py`), tries (`workshop.py`), a place's limits and batch firing (`kiln.py`), and inhibitor arcs, weights and arcs sharing a place (`kitchen.py`).

The notebooks are not in the pip package; run them from a clone:

```bash
git clone https://github.com/olenive/petritype
cd petritype
uv run --extra examples marimo edit <path>   # e.g. examples/toy/state_machines/01_rooms.py
```

## Housekeeping

For working in a clone. `just housekeeping` reports free disk space, the size of build folders and caches, and newer dependency versions, and changes nothing. `just bench` measures what one firing of a small net costs; no gate runs it.
