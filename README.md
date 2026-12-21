# Petritype

Typed, executable, visual Petri nets in Python.

Petritype turns [Petri nets](https://en.wikipedia.org/wiki/Petri_net) into a practical tool for building and visualising data processing pipelines. Places are typed containers, transitions are real Python functions, and tokens are your actual data — Pydantic models, dataclasses, primitives, whatever you need. Types are enforced at runtime, so wiring errors surface immediately rather than silently propagating.

*Early stage — contributions and feedback welcome.*

**What changed.** This release is a breaking rework: most of its changes can break a working program. [`CHANGELOG.md`](https://github.com/olenive/petritype/blob/main/CHANGELOG.md) lists each, with what a program changes and why. How a net behaves is set out in short numbered rules in [`rules/`](https://github.com/olenive/petritype/tree/main/rules), in the same words as the Rust library.

<p align="center"><img src="https://raw.githubusercontent.com/olenive/petritype/main/images/docs/illustrations/readme_example/animation.gif" alt="Pipeline animation" width="380"></p>

**Contents:** [Core Idea](#core-idea) · [Quickstart](#quickstart) · [Key Features](#key-features) ([Arcs](#arcs), [Batch firing](#batch-firing), [Nets as tokens](#nets-as-tokens), [Subnet places](#subnet-places), [Encapsulated nets](#encapsulated-nets), [Token keys](#token-keys-and-queries)) · [Runtime](#runtime--observable-interactive-nets) · [Net protocol](#net-protocol--run-a-net-as-a-process) · [Not built yet](#not-built-yet) · [Installation](#installation) · [Examples](#examples)

## Core Idea

A Petri net has two kinds of nodes connected by directed arcs:

- **Places** (blue ovals) — typed containers that hold tokens
- **Transitions** (green rectangles) — functions that consume tokens from input places and produce tokens into output places

A transition is **enabled** when it is switched on, a **binding** exists (a choice of tokens for its input [arcs](#arcs), as many as each needs, that their filters and its [guard](#guards-priorities-and-transition-selectors) accept, while each inhibitor arc finds fewer than its count), its firing fits its places' [limits](#a-places-limits), and fewer of its firings are reserved or in flight than its auto-concurrency, 1 unless declared. When it fires, it consumes the tokens its input arcs take, calls its function, and puts its result along its output arcs, by arc name or by type. The tokens across all places, the marking, are the live state of the system.

Petritype adds a type system on top of this: each place declares the Python type it accepts, and every token is checked against that type. This means the net itself encodes the shape of your data pipeline — what types flow where, what each function expects, and where different outcomes end up.

## Quickstart

```python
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

`build` takes the places and the transitions, each transition with its function, its **transition function**, and its arcs: an input names the function's argument and its place, an output names its result and its place. `fire` launches one transition, the net's choice or the one named, and returns at launch; its function runs on a thread, and the next call on the net lands its result. `step` launches a maximal step, every firing that can start now; `wait` lands the firings it is given, and `catch_up` lands whatever has returned without blocking. Every library name this README uses is imported from the top-level `petritype` package, as above; only the drawing modules, which need the `viz` extra, are imported by their own path.

## Key Features

### Runtime type checking

Places declare types. Tokens are validated on entry. If a transition returns a `str` but the output place expects `int`, you get an immediate error — not a silent downstream failure.

```python
Place('Scores', float, [0.95, 0.87])   # only accepts float tokens
Place('Labels', str, ['cat', 'dog'])     # only accepts str tokens
```

A result goes along the output arc it names ([`Results`](#what-a-transition-function-returns)), or otherwise by type, along the one output arc whose place it fits.

### Static structure checks

For pipeline-shaped nets you can prove termination before running anything: `build(..., expect_acyclic=True)` (or `NetCheck.assert_acyclic(net)`) rejects token cycles at build time, naming the offending path (`P1 → T1 → P2 → T2 → P1`). Acyclicity alone is not termination — a *source* transition that consumes no tokens fires forever in a perfectly acyclic net — so pair it with `NetCheck.assert_no_source_transitions(net)`; a net that passes both provably quiesces. Nets that are cyclic or source-fed on purpose get run-time bounds instead (`error_after_n_firings`).

### Failure semantics

If a transition function raises, the firing fails, its outcome a `TransitionFailedError` (a run raises it), and every token it took is back in its place with its id, where it was among the others. A firing that fails as it launches, or as it lands, fails the same way: landing is all or nothing, every output checked (its type, its nets, its keys) before any token lands, and the error it met is the cause. The function is handed copies of what it takes or reads unless their type is frozen (numbers, text, tuples and frozen sets of frozen things, frozen dataclasses and frozen pydantic models of frozen fields), a copy sharing the nets its token carries, so a change it made before failing is not in the place. The tokens taken ride along on the error, and so does a second failure of the same firing, told after the first:

```python
firing = await NetOperations.fire(net, 'Charge Card', wait=True)
e = firing.outcome.error   # a TransitionFailedError, or None when it landed
e.transition_name          # 'Charge Card'
e.consumed                 # {'order': <the token taken, now back in its place>}
e.__cause__                # the original exception
e.later                    # None, or a LaterFailure: its kind and its original error
```

Putting tokens back undoes nothing else, but what a transition function that took a token writes into the net it carries lands only with the firing, so that net is left as it was; it changes no other net of its tree, and what it does outside the tree stays done. *Expected* failures are the function's job: catch them and return an error token, and type-based routing (e.g. `-> Receipt | FailedOrder`) delivers it to an error-handling place.

A transition, or its net for each transition that does not, may declare `tries`, how many times a firing's function may be started, and `wait_between_tries`, a timing handed when the try was found failed and its number (`Timings.after`, `every`, `daily_at`, `Timings.doubling(timedelta(seconds=1))`, the default, or `Timings.wait_function(f)`). A try whose function fails, or whose real-time limit is reached, leaves nothing behind and the same firing, holding its tokens, waits between tries (`TryFailed`) until a call that lands, on any net of its tree, finds its next try due (`TryLaunched`), the earliest due in the tree launching first; its last failure is its `Failed`. `switched_off_when_failed=True` switches the transition off when a firing of it fails, a cancel excepted, and that failure ends no run:

```python
Transition("Charge", charge, tries=3, switched_off_when_failed=True, inputs=[...], outputs=[...])
```

Large data is shared, by the token's type. A field annotated `Shared[...]` holds one value, read as `.value`, that is never copied: it counts as frozen, so a frozen token is handed over as itself, and a token that is copied shares the field with the original. It suits a data frame, an array or a trained model, and a lock or a client, which cannot be copied at all; a transition function runs on a thread, so a client that firings in flight at once share must be safe to use from several threads:

```python
from petritype import Shared

class Batch(BaseModel, frozen=True):
    name: str
    frame: Shared[pd.DataFrame]      # handed over as itself, never copied

def summarise(batch: Batch) -> Summary:
    return Summary(name=batch.name, rows=len(batch.frame.value))
```

That a transition function leaves a shared value unchanged is your word, which the library cannot check: changing one is bad practice and at your own risk, as in a guard or a filter, and a failed firing puts the token back with the value as the function left it. In a pydantic model a `Shared` needs no `arbitrary_types_allowed` and dumps as what it holds, so a model that shares a value JSON cannot hold has no JSON form.

All library-specific exceptions (`TransitionFailedError`, `EncapsulatedNetError`, `UndeclaredReachError`, `HeldByFiringError`, `ReadOnlyError`, `SubnetHeldError`, `TooManyFiringsError`, `TimedOutError`, `DeadlinePassedError`, `FunctionStillRunningError`, `ThreadUnavailableError` and the refusals below) inherit from `PetritypeError` as well as their standard `ValueError`, `LookupError` or `RuntimeError` base, so callers can catch `PetritypeError` cleanly without catching unrelated Python errors.

### Async execution

Transition functions can be `async`, a coroutine function or a callable object whose `__call__` is one, and run as a task of the event loop running at their launch; an async generator function is refused. A synchronous one runs on a thread of its own, so it never blocks the loop, unless its transition declares `Transition(..., inline=True)`, which runs it on the engine's own thread; an async one cannot be declared inline.

```python
async def fetch(url: str) -> str:
    async with aiohttp.ClientSession() as session:
        async with session.get(url) as resp:
            return await resp.text()

Transition('Fetch', fetch, inputs=[Arcs.take('url', 'URLs')], outputs=[Arcs.output('page', 'Pages')])
```

### Launching and landing

A firing has two moments, its launch and its landing. `fire` and `step` return at launch with a `Firing` for each firing (its `id`, `transition`, `path` and, once it has ended, its `outcome`); the net changes only inside a call on it, so a transition function's result waits with the net until a call lands it. No thread of the library's own lands anything, so a program may `fire` under one `asyncio.run` and `wait` under another.

```python
firing = await NetOperations.fire(net, 'Double')     # by name, or the net's choice with none
firings = await NetOperations.step(net)              # a maximal step of the net's own transitions
outcomes = await NetOperations.wait(net, [firing, *firings])   # each landed, or failed with a kind and an error; None if reserved
ended = await NetOperations.catch_up(net)            # what has returned, without blocking: for a frame loop
await NetOperations.until_returned(net)              # woken, landing nothing, once there is something to land
cancelled = await NetOperations.cancel_in_flight(net)   # land what has returned, cancel the rest
```

`wait=True` makes `fire` or `step` return once its firings have ended, and `threads=n` states the thread limit the call is judged by, in force in the whole tree until another call states one; left out, the call judges by the one in force, 16 where none was ever stated. A firing by name that cannot launch now is refused with the first reason that applies, and nothing changes: `UnknownTransitionError`, `FunctionStillRunningError`, `NetHeldError`, `NotEnabledError` (switched off, its auto-concurrency reached, no binding), `OutrankedError`, `TokensBeingReadError` or `CarrierBusyError`, `WaitingForThreadError`. The net's choice and a step are refused only for what stops the whole net: an abandoned function still running, or the net held still.

### Guards, priorities, and transition selectors

The engine searches for a [binding](#core-idea): arcs in declaration order, each arc's candidates oldest first, and the first whole choice that passes fires, so runs repeat. Arcs that take from one place go back: a token an earlier arc chose is no candidate for a later one, so a take filtered to electricians and a take filtered to supervisors find an electrician who is no supervisor even when an older one is both.

- **`guard`** — a condition across a transition's arcs, made by `Guards`, never a bare function. A designer's guard, `Guards.function(fits)`, names as its arguments the input arcs and net parameters it asks for, some or all: an arc hands it what it hands the transition function, one token or, where it declares `list_of`, a list; a parameter its value. It is never handed the net. `Guards.same_key(("parcel", "zone"), ("van", "zone"))` pairs two arcs by a key of each, looked up rather than searched, and `Guards.all_of(...)` joins guards. A guard gives the same answer for the same inputs and changes no net ([below](#questions-change-no-net)); how often it is asked is not promised. A condition on one arc's tokens is that arc's filter, and a count of a place's tokens an arc: an inhibitor arc, a weight or a least.
- **`priority`** — a finite number, 0 by default, or `Priorities.function(f)`, named and handed its arcs' tokens and net parameters as a guard is. It holds lower transitions back: a transition is **firable** when it is enabled and no transition of higher priority in its net is firable or has a firing in flight, in every way of running. One that waits for a free token is firable and holds lower ones back, so a taker that readers must not overtake is given a higher priority. `Firable.of_net(net)` says where each transition stands, `NetOperations.outranked_by(net, t)` what holds it back and `NetOperations.priority_failed(net, t)` whether its priority function failed. A `Fire` of an outranked transition is refused with `OutrankedError`.
- **`timing`** — when a transition is due on its net's clock, made by `Timings`: `after(length)`, `every(length)`, `daily_at("08:00", "+01:00")` or `Timings.function(f)`, handed the instant the transition became enabled. It is firable once the clock reads that instant; a firing by name before then is refused with `NotDueError`, and a firing tells the instant it was due as `due_at`.
- **`net_time_deadline`** — by when each firing must have landed on its net's clock, made by the same `Timings`, handed the firing's launch: `Timings.after(timedelta(minutes=5))` is "within five minutes". A firing not landed by then fails, of kind `"deadline_passed"`, and tells `deadline_at`.
- **`transition_selector`** — the net's one selector, given at build: `Selectors.function(f)`, handed the names of the transitions that are firable and can launch now, which share one priority, and the parameters it asks for; it answers one name. Without one, `tie_break` chooses: `"first_declared"` (default) runs a FIFO pipeline in batches, every token through stage one before any reaches stage two, while `"last_declared"` lets each token flow through before the next enters, and `"round_robin"` takes them in turn, each pick the first one declared after the last. Both are fixed when the net is built: the topology sends them and the drawing writes one line under a net that departs from the default, `ties: round robin` or `selector: cheapest`.

```python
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

The drawing writes, under its transition's name, its auto-concurrency (`×3`, when above 1), its [batch](#batch-firing) (`batch 5..10`), its `per_thread` (`10 per thread`, when not 1), a priority other than 0 (`priority 5`, or `priority urgency` for a function), a timing (`every 10s`, `daily at 08:00 +01:00`), a deadline (`lands by after 5min`), each length as `Timings.length_words` writes it, a guard in brackets, `[parcel.zone = van.zone and fits]`, `waits for launch`, its tries (`tries 3, waits 1s doubling`) and `switched off when failed`; the protocol runner's topology carries the priority and the guard.

#### Questions change no net

The library calls several kinds of function of yours to decide what fires and when: a transition's `guard`, `priority` and `timing`, an arc's filter, a place's key functions (`keys`) and the net's selector. Each answers a question. A guard, a filter, a key function, a priority and a selector are handed the tokens themselves, never copies, since they are asked far more often than a transition function runs: changing a token in one is bad practice and at your own risk, and a frozen token type rules it out. While one runs, every change to every net is refused with `ReadOnlyError`: `NestedNets.put` and `NestedNets.take`, setting a parameter (`NestedNets.set_param`), and loading a marking or a saved form. This holds on the function's own net and on any other, exposed or encapsulated, at a port or anywhere else, a net the function built itself included. Reading is not restricted.

There are two reasons. A drawing shows a guard as a condition and a key as a label, so a write from one is a change the drawing does not show. And the library asks between binding a firing and making it, so a token moved meanwhile is one the binding may already have promised to a firing.

**What a net keeps between calls.** A net keeps what it last worked out for each transition, and asks a guard, a filter or a priority again only where a change can reach, a token's keys being kept with it ([token keys](#token-keys-and-queries)): a token arriving in, leaving or replaced in a place asks the transitions on that place, a parameter set those whose guard, filter or priority names it, and a change in a net a token carries the transitions on that token's place in each net around. So a guard, a filter and a priority depend only on the tokens they are handed and the parameters they name, and a key function only on its token. A guard, a filter or a priority that reads anything else, such as a lock inside a token changed without the net knowing, marks its transition `reads_external_state=ExternalState(what="the lock", recheck_every=timedelta(seconds=1))`: it is then asked again at every choice and reading, the mark is drawn, and a run that never ends wakes once `recheck_every` has passed on the net's clock. Where the outside state can be a parameter or a token instead, that is the better way, and a cadence or a delay is a timed transition (`timing`): it is then drawn and followed exactly. `NetOperations.check_kept_answers(net)` has a net check what it keeps against a fresh working out at every use, for tests; it finds such a function left unmarked (`KeptAnswerError`).

Whatever asked fails with the error, also when the function caught it: a sequential step or a concurrent run raises it, and a query raises it. The [protocol runner](#net-protocol--run-a-net-as-a-process) answers a step that meets it `internal`, as it does any guard or filter that raises. Make the change in a transition function, or from the program between firings. A place's tokens, `params` and `switched_off` are read-only to everyone ([encapsulated nets](#encapsulated-nets), "What Python cannot catch").

### Visualisation

> Needs the `viz` extra: `pip install 'petritype[viz]'`, plus the Graphviz `dot`
> binary on your PATH (`brew install graphviz` / `apt install graphviz`).

Built-in Graphviz rendering shows the net structure, types, and current token state — each input arc by its head, its line and its tail ([arcs](#arcs)) — and, in concurrent runs, transitions highlighted while their firings are in flight. The example notebooks (marimo) step through and animate execution live.

```python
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

### What a transition function returns

A transition function gives its result by output arc name with `Results`; a name that is not a Python identifier is given as `Results(**{"odd name": value})`. An arc left out, or given `None` or an empty list, gets no token, which its arc must allow ([arcs](#arcs)), but `None` along an arc that must carry a token into a place that admits `None` is that token:

```python
from petritype import Placement, Results

def price(order: Order, promotions: list[Promotion]) -> Results:
    savings = [saving(p, order) for p in promotions if applies(p, order)]
    return Results(priced=receipt(order, savings), savings=savings)

Transition("Price", price, inputs=[Arcs.take("order", "Orders"), Arcs.read("promotions", "Promotions", list_of="all")],
           outputs=[Arcs.output("priced", "Priced"), Arcs.output("savings", "Savings", at_least=0, at_most="any")])
```

Anything else it returns goes by type, along the one output arc whose place it fits. A value that fits more than one is refused, as the firing lands, or at build where the return annotation shows it, and a tuple is always one token. `None` gives no arc a token, and a sink returns it, but along an arc that must carry a token into a place that admits `None` it is that token; such a function is refused when the net is built unless its return is annotated, and one annotated to exclude `None` fails the firing that returns it. For routing of your own, a placement function is handed what the transition function returned and answers a `Placement`, an ordered list of output arc names and tokens in the order they land, so two arcs into one place may be interleaved; each arc it may leave out declares `0..1`:

```python
def route_result(result) -> Placement:
    return Placement([("approved" if result.score > 0.9 else "needs_review", result)])

Transition('Classify', classify, placement_function=route_result,
           inputs=[Arcs.take('item', 'Items')],
           outputs=[Arcs.output('approved', 'Approved', at_least=0, at_most=1),
                    Arcs.output('needs_review', 'Needs Review', at_least=0, at_most=1)])
```

It runs right after the transition function returns, where that ran, as one with it: the real-time limit counts both, a slow one is abandoned as the transition function is, it is asked again at each try, and what it raises fails the firing as the transition function raising would, of kind `placement_function`. It is handed the result alone; one that asks for more is refused when the net is built. It reads no net and changes none (`NotCarriedError`, `ReadOnlyError`). What it answers is checked as the firing lands, and only it may answer a `Placement`. It goes by its own name, drawn in the box as `placement route_result` and listed on the wire; a lambda, a partial or a callable object is named by `Placements.function(f, name="...")`.

One object named for two arcs lands as itself along the first and as a deep copy along each other, unless its type is frozen; what a `Shared` field holds is shared by the copies.

### Passing a token on

A transition function that sends on a token it took, unchanged, says so with `PassOn`, along an output arc that names the input arc whose tokens it passes on. The token keeps its id and lands as the newest of its place, or, sent back to the place it was taken from, where it stood; anything else the function returns is a new token with a new id:

```python
from petritype import PassOn

def sort(parcel: Parcel) -> PassOn[Parcel]:
    return PassOn(parcel)

Transition("Sort", sort, inputs=[Arcs.take("parcel", "Receiving")],
           outputs=[Arcs.output("parcel", "Sorted", passes_on="parcel")])
```

`PassOn` goes wherever a result holds a token: alone, as a value of `Results`, or as an element of a list. Every token along an arc that passes on is one its input arc took, passed on, and no token is passed on along any other arc: a firing that does otherwise fails. Through a port into another net the token takes an id of that net. Where the function was handed a copy and its class defines `==`, a copy it changed fails the firing, so a change is never lost silently: a changed token is a new one. A token that is neither frozen nor has an `==` other than `object`'s cannot be passed on, at build where the return annotation says so and as the firing lands otherwise: define `__eq__`, make the type frozen, or put its data in a `Shared` field. Passing on what the firing did not take, or one token twice, fails the firing too.

### Arcs

A transition declares its arcs, `inputs` and `outputs`, in order, each named: an input by the transition function's argument, an output by the name its result goes along ([what a transition function returns](#what-a-transition-function-returns)). `Arcs` makes them:

```python
from petritype import Arcs, Filters

Transition("Cook", cook,
           inputs=[Arcs.take("eggs", "Eggs", list_of=3),                   # the three oldest eggs, as a list
                   Arcs.read("staff", "Staff", list_of="all", at_least=1), # every member of staff; one at least
                   Arcs.inhibit("urgent", "Orders", count=2,               # while fewer than two urgent orders wait
                                filter=Filters.equal("priority", "urgent"))],
           outputs=[Arcs.output("omelette", "Omelettes")])
```

An input arc declares what it does (`take`, `read` or `inhibit`), how many (one token unless an arc that takes or reads declares `list_of`: a number, the arc weight, or `"all"` with an `at_least`; an inhibitor arc's `count`), which tokens (`filter`), and, on an arc that takes from a place of nets, the places its transition function `reaches` and whether it `cancels_reserved`: an arc that takes waits for a token whose net has a firing reserved unless it passes every token on, and one that declares `cancels_reserved=True` takes it, every firing reserved in the nets of the tokens it took being cancelled as its firing lands. The literature's names follow: an **arc** takes a number, a **reset arc** takes all, a **read arc** reads a number, a **survey arc** reads all, and an **inhibitor arc** enables its transition only while fewer than `count` tokens its filter accepts are in its place. An arc that declares `list_of`, a 1 included, hands the function a list, and one that declares none the token itself; a guard and a priority are handed the same. Whatever only counts tokens reads the weight, 1 where none is declared (`Arcs.weight`). `list_of` is never read off the annotation; the function's annotation must agree with it, checked when the net is built: the place's type, or none, without it, and `list[T]` with it. An inhibitor arc hands the function nothing, and a function with an argument by its name is refused. A name given twice in one direction, or an input named as a net parameter, is refused.

| Input | Hands the function | Enabled while there are | In flight | Drawn |
| --- | --- | --- | --- | --- |
| `Arcs.take(name, place)` | the oldest token, taken | one | the token is out of its place | solid arrow |
| `Arcs.take(..., list_of=n)` | the n oldest, taken, as a list, a 1 included | n | the tokens are out of their place | solid, `n` at the place |
| `Arcs.take(..., list_of="all", at_least=n)` | every token, taken, possibly `[]` | n | the tokens are out of their place | solid, a square at the place |
| `Arcs.read(name, place)` | the oldest token, left in place | one | the token is held, shared | dotted grey arrow |
| `Arcs.read(..., list_of=n)` | the n oldest, as a list, a 1 included | n | the tokens are held, shared | dotted, `n` at the place |
| `Arcs.read(..., list_of="all", at_least=n)` | every token, possibly `[]` | n | the tokens handed over are held, shared | dotted, a square at the place |
| `Arcs.inhibit(name, place, count=n)` | nothing | fewer than n (1 by default) | nothing is held | dotted grey, a small circle at the transition |

A `filter` makes an arc **keyed**: it takes, reads or counts only the tokens the filter keeps, the oldest first ([token keys](#token-keys-and-queries)); on an arc of `"all"` the least counts those, and the arc takes or holds only them. Input arcs of one transition may share a place, each with tokens of its own: the arcs of a number choose first, then a reset arc, then a survey arc, whatever the order declared; two reset arcs, or two survey arcs, on one place are refused when the net is built. An inhibitor arc counts every token in its place, those the firing would take or read included, but not one out with a firing in flight.

An output arc carries one token for each firing unless it declares otherwise: `count=n`, exactly n; `at_least` and `at_most`, a range for a function that decides how many, the least 0 unless given and the most a number or `"any"`; and `passes_on`, the input arc whose tokens it passes on, as many as that arc took unless a count or a range says otherwise. In place of a number, `Arcs.as_many_as("parcels")` is as many as that input arc took, so a function that splits what it took declares it:

```python
Transition("Dispatch Truck", dispatch_truck,
           inputs=[Arcs.take("parcels", "Staging Area", list_of="all", at_least=2)],
           outputs=[Arcs.output("dispatched", "Dispatched", passes_on="parcels", at_least=0),  # some passed on
                    Arcs.output("left", "Staging Area", at_most=Arcs.as_many_as("parcels"))])  # the rest, new
```

| Output | Each firing produces along it | Drawn at the place |
| --- | --- | --- |
| `Arcs.output(name, place)` | one new token | nothing |
| `Arcs.output(..., count=n)` | n | `n` |
| `Arcs.output(..., at_least=0, at_most=1)` | none or one | `0..1` |
| `Arcs.output(..., at_least=1, at_most="any")` | one or more | `1..any` |
| `Arcs.output(..., count=Arcs.as_many_as("parcels"))` | as many as `parcels` took | `as many as parcels` |
| `Arcs.output(..., passes_on="parcels")` | every token `parcels` took, passed on | `passes on parcels` |
| `Arcs.output(..., passes_on="parcels", at_least=0)` | some of them, passed on | `passes on parcels`, `0..as many as parcels` |

Output arcs of one transition may share a place where each carries something else, one of new tokens and one passing on each input arc; their tokens arrive in the order declared, and the drawing writes each arc's name.

What an arc declares is checked when its net is built, the transition function's return annotation included where it tells: `T` or `PassOn[T]` says one token, `Optional[T]` none or one, `list[T]` at a place of `T` several, and `PassOn` passed on. A firing that produces a number its arc does not allow fails as it lands, its tokens put back, naming the transition and the arc. `Arcs.allows(arc, took)` gives the least and the most an arc allows.

To change a token, take it and put a new one back along an output arc to its place; a function that writes only into the net a token carries takes it with its reach and [passes it on](#passing-a-token-on) back.

The drawing puts no words on an input arc but `cancels reserved` and, on an arc that takes or reads beside another of its transition that takes or reads at its place, its name. Its head says what it does (an arrowhead, or a small circle for an inhibitor arc); its line whether tokens stay and whether it has a filter (solid black for an arc that takes, dotted grey for one whose tokens stay, dashed for a filter, a dash and a dot by turns for a filter on an arc whose tokens stay); its tail, at the place, how many (nothing for one token, a number wherever `list_of` is declared, so a number says the function is handed a list, and for an inhibitor arc's count above 1, a square for all, hollow for a least of 0 and filled for more, a least above 1 written beside it), with `cancels reserved` on a line above for an arc that declares it. Its filter is in its tooltip. An arc's reach is drawn as arrows to and from cells on its place ([nets as tokens](#nets-as-tokens)). An output arc writes at its head what it declares, as the table above shows.

A take and a read hand the transition function copies unless the tokens are frozen ([failure semantics](#failure-semantics)), so a change it makes to what it reads never reaches the place; a copy shares the nets its token carries, which are never copied. A read arc hands over the net a token carries itself, to read only. A transition whose only taking arc is a reset arc with no least consumes nothing on an empty place, so `assert_no_source_transitions` counts it as a source. Worked examples: `tests/protocol_nets/kitchen.py` (an inhibitor arc, weights and leasts, and arcs sharing a place), `examples/arcs_on_empty_places/shop.py` (a survey arc), `examples/arcs_on_empty_places/traffic_light.py` (a reset arc), `tests/protocol_nets/roll_call.py` (the read arcs on a place of nets).

### A place's limits

A place may declare a `capacity`, the most tokens it may hold, and a `minimum`, how many a token leaving it must leave behind: `Place("Truck", Parcel, capacity=12, minimum=2)`. Both are fixed with the definition; a place may start below its minimum, and then only fills. Against its capacity a place holds its tokens, those firings reserved or in flight took from it, and the room such a firing reserved for the mosts its output arcs there may carry beyond its own tokens out of the place, so a failed firing's tokens always fit back. A transition is enabled only if its firing fits: room for its output arcs' mosts in each place, and each place it takes from keeping its minimum. An arc that takes all takes the oldest tokens that may leave and that its firing has room for, and a firing that took fewer than its filter accepted tells it (`LeftBehind`). A refusal to fire says which limit holds a transition back: `no room in place 'Truck': it has room for 1 and the firing needs 2`, or `place 'Stock' keeps 2: 2 are present and the firing would take 1`. A write from outside a firing that would break a limit is refused whole: `PlaceFullError`, `BelowMinimumError`; a load restores a marking below a minimum, never over a capacity. `PlaceLimits.holding(net, place)` reads what a place holds, and each firing its `room_reserved`. A limit no firing could ever meet is refused when the net is built: an output arc into a place with a capacity whose most is `"any"`, or output arcs into it whose mosts, each a fixed number or as many as an arc that takes a fixed number, or all with a least, are above the capacity together; the fixed numbers one transition takes from a place, or a least it takes all with, above the capacity less the minimum; and a number or a least an arc reads above the capacity. An inhibitor arc is not judged. The drawing writes `capacity 12` and `keeps 2` under the place's name, and, while firings hold there, `3 here, 1 out, 1 coming`.

### Batch firing

A transition may declare that it fires in batches: `batch=True`, a least `batch_at_least` (1 unless declared) or a most `batch_at_most` (any unless declared), either bound alone declaring it, each a whole number of 1 or more. One firing then does its transition several times, its `times`: as many as the search finds a binding, each with what the earlier times take set aside and their room reserved, up to the most; below the least it is not enabled. It is one firing, with one id, one call of its transition function, one landing or failure and one real-time limit, and it counts once against auto-concurrency; a failed try tries the whole again. Each arc that takes declares `list_of` and hands the function that many for each time, the first time's tokens first; a read arc reads once for the whole firing; an output arc's numbers are for one time, and the function gives a list along each:

```python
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

Refused when a batch transition is built: an arc that takes all, a reach entry, an arc that takes one token with no list, and no arc that takes a number. A transition function that asks for its firing reads `firing.times`, and the drawing writes `batch`, or `batch 2..3` with a bound, in the transition's box, its arcs' numbers for one time.

### Nets as tokens

A token can hold Petri nets of its own. Declare the place `nested=True`; each token is then a `Net` or any object with a `__petritype_nets__()` method naming the nets it holds. The outer net runs the inner nets as part of running itself, one firing at a time anywhere in the tree, in the order the place's **stepping rule** gives: `stepping="inner_first"` (the default) lets the place's nets come to rest before the outer net fires, `"take_turns"` has them and the outer net fire in turn, so an outer net that can always fire starves none of them, `"outer_first"` lets them fire only when the outer net has nothing to fire, and `"passive"` leaves them to the program, which steps them. Each level follows the rules of its own places. The outer net gathers the inner nets' events into its own log as `Nested` records carrying the path to the net they happened in, a tuple of `PathStep(place, token, net)`, tells a firing inside as an `InnerFiring(path, transition)`, and lets its transition functions reach inside the tokens their firings hold:

```python
from petritype import NestedNets, PassOn

class Vehicle(BaseModel):
    name: str
    cabin: Net                       # an inner net, built from a template
    def __petritype_nets__(self):
        return {"cabin": self.cabin}

def board(passenger: str, vehicle: Vehicle) -> PassOn[Vehicle]:
    NestedNets.put(vehicle.cabin, "Door", [passenger])   # the only way in: through the token, at a port
    return PassOn(vehicle)                               # back where it stood, with its id

Place("Depot", Vehicle, [bus], nested=True, stepping="outer_first")
Transition("Board Depot", board,
           inputs=[Arcs.take("passenger", "Platform"),
                   Arcs.take("vehicle", "Depot", reaches=("Door",))],   # the cabin marks "Door" port=True
           outputs=[Arcs.output("vehicle", "Depot", passes_on="vehicle")])
```

Inner nets never touch the outer net. A net also carries **net parameters** (`build(..., params={"seats": 2})`), handed to a guard or a transition function that declares an argument of the same name. A transition function may read them but not set them on a net it holds (`HeldByFiringError`, [encapsulated nets](#encapsulated-nets)). `examples/tokens_as_nets/transit.py` is the worked example: buses and ferries whose cabins are nets, each carrying its state as where its door tokens are, in its cabin's `Doors Open` or `Doors Closed`, which the city's guards read from the vehicle they are handed, so the net runs its journey on its own.

A token's net marks places as **ports**, `Place("Orders In", str, port=True)`, as a [subnet](#subnet-places) does, to say where the net around it may reach in: every net not declared exposed is [encapsulated](#encapsulated-nets), shut to writes from outside at its other places. An arc that takes from the place of such tokens names in its `reaches` every place of their nets its transition function changes, a port of an encapsulated net or any place of an exposed one, and the function passes the token on back along an output arc to the place. An entry states, for each net taken, what the function puts there in an output arc's words (`count`, `at_least`, `at_most`, a least alone having any for its most, and `passes_on` for a token the firing took that the function moves there) and what it removes there in an input arc's words (`removes`, or `removes_at_least` and `removes_at_most`, a number or `"any"`). A name alone puts any number and removes none; an entry that states a removal and no put puts none:

```python
Arcs.take("unit", "Field", reaches=("Orders In",))                                  # hands the unit an order
Arcs.take("unit", "Field", reaches=(Arcs.reach("Shots Out", removes_at_least=1),))  # collects its shots
Arcs.take("taxi", "Rank", reaches=[Arcs.reach("Driver", count=1, removes=1)])       # swaps its driver
```

`reaches` is enforced, so that the code and the drawing cannot disagree. A change at a place the arc does not name raises `UndeclaredReachError`, naming the transition, the arc, the net and the place, and fails the firing as any refusal does. A put beyond an entry's most, a put where it states no put beside its removal, a removal where it states none and a removal beyond its most are refused as they are made; a firing whose function put or removed fewer than an entry's least or other than its exact number, put a new token where it passes on, or a token passed on where it does not, fails as it lands, kind `result`. A transition function writes only in the net its own token carries: a write at any place of a net inside that one is refused too (`deeper`); put the token at a place of the held net and let a transition of that net move it on. Reading is not restricted, and naming a place the net lacks is no error. One writing a net of another tree, one it built say, writes any port. So do the program and the runner, at a net that rests inside no encapsulated net ([encapsulated nets](#encapsulated-nets)). The build refuses `reaches` on an arc that does not take, on a place that holds no nets, a place named twice, an empty name, what an output arc may not declare but a least alone, a removal in no input arc's form or as many as an arc took, and an entry whose number follows an input arc on an arc that takes other than one token; a most of 0 for what is put is refused with what to write instead. The renderer draws the place that holds the nets as a box with a cell for each place reached, with an arrow from the transition into the cell for what its function puts and one out of it for what it removes, each writing its number as an arc would, and the [protocol runner](#net-protocol--run-a-net-as-a-process) shows `port` in the token's net's own topology and each entry in `reaches` on the arc. `tests/protocol_nets/trays.py` is a small net that uses both.

The tokens an entry removes at the least must be there as the firing begins, those no firing of the carried net reserved or reads, or the token is passed over, as its filter would refuse it. Into a place with a [capacity](#a-places-limits) an entry declares a most, a number or as many as an input arc took: a firing reserves room for it less the least the entry removes in that place of each net its token carries as it takes the token, so a full place whose entry puts 1 and removes 1 has its token swapped, and a token whose net has too little room is passed over, as its filter would, and with none that fits the refusal says `no room in place 'Bays' of net 'Garage': ...`. The function removes first: a put that would take the place over its capacity as it is made is refused. An arc that takes all whose number an entry follows takes no more than that room plus the least removed. The room shows as `coming` in the carried net's place, and in the firing's `room_reserved` under a `CarriedPlace(path, place)`. A net arriving where an arc reaches one of its places with a capacity and no most for what it puts is refused, by every path, the initial marking included.

A transition function that **takes** a token that carries a net is handed a copy that shares the net. What it puts into and takes from the places its arc reaches lands as the firing lands, all or nothing with its outputs: the function does not see its own writes, and a failed firing leaves the net untouched. A token the firing took goes into a place by being passed on there, `NestedNets.put(garage, "Bays", [PassOn(bus)])`, its entry declaring `passes_on`, and takes an id of that net. To change the carrier's own data, return a changed copy: a new token, which carries the net on. One that only **reads** the token only reads the net, and none fires or steps a net its firing took or read.

A token is in one place, so a net is carried by one token alone. A put, a replacement, an `Extend`, `SetTokens` or `Replace`, or a build that would give a place a token whose net rests in a place already, that place included, or that a firing holds, is refused with `ValueError`, nothing changed, and so is one that gives a net twice; a firing whose new token carries such a net fails. A `SetTokens` or a replacement may give back a net of the tokens it takes out. Take the net out of its place first, or use a copy, `NestedNets.duplicate(token)`.

A renderer marks a token that holds nets with its inner nets' names and token counts (`Vehicle(name='Bus 1', ...) ⊂ cabin: 3`) rather than printing the net; to draw the net inside, render `vehicle.cabin` like any other net.

Any net whose places all have a JSON form (pydantic models, scalars, nets) can be **saved and loaded**: `net.export_marking()` / `net.import_marking(...)` for the marking alone, `NetJson.save(net)` / `NetJson.restore(saved)` for the whole net (`{template, marking, params, switched_on, counts}`), rebuilt through a template registered with `@Templates.template("Cabin")`. A nested token's JSON form carries its inner nets in that saved form, so a vehicle can be written to disk, injected over the protocol and restored, cabin and all. A save holds only landed work, at any moment: a token a firing reserved or in flight took is written where it was, a net it carries as it was before the firing wrote into it, and after a restore the firing's transition may fire again.

### Subnet places

A place can hold a net of its own for the whole life of the net around it: a **subnet place** holds one **subnet**. The subnet is a separate net, with its own marking, ids, parameters and log, and the net around it reaches it only through its **port places**, the places the subnet's definition marks `port=True`. An arc names a port by the pair, `Port("Level 1", "Lobby")`, where it would name a place, and every arc kind, every way of choosing an output, guards, keyed arcs and queries then treat it as a place of the outer net. An encapsulated outer net shields its subnets ([encapsulated nets](#encapsulated-nets)): a token from outside comes in at one of the outer net's own ports, and a transition of the outer net carries it on into the subnet, as `Enter` below carries a hero from the world's door into level 1's lobby. Input from outside reaches a subnet's port directly only when the outer net, and every net around it, is declared exposed: by the pair, or by addressing the subnet, whose port it is (`with NestedNets.subnet_scope(world, "Level 1") as level: NestedNets.put(level, "Lobby", [hero])`, or an `inject` by `path`):

```python
from petritype import Port, SubnetPlace

@Templates.template("Level")
def level(reward: int = 1) -> Net:
    return NetOperations.build([
        Place("Lobby", Hero, port=True),          # reached from outside
        Place("Arena", Hero),                     # the level's own
        Place("Exit Hall", Hero, port=True),
        ...
    ], params={"reward": reward}, template="Level")

SubnetPlace("Level 1", level(reward=1))               # stepping="inner_first" by default
Transition("Enter", moves, inputs=[Arcs.take("hero", "Door")],
           outputs=[Arcs.output("hero", Port("Level 1", "Lobby"), passes_on="hero")])
Transition("Climb", climb, inputs=[Arcs.take("hero", Port("Level 1", "Exit Hall"))], outputs=[...])
```

A port keeps one list of tokens, in the subnet, which both nets use, and its ids are the subnet's whichever net puts a token there. A change is told once, by the net through which it was made: the outer net's firing names the port by its pair, the subnet's firing names the place by its own name and reaches the outer log as a `Nested` record whose path step names the subnet place alone, `PathStep("Level 1")`. The subnet is one net at its place's position in a deep step, under the place's stepping rule, and while a firing of the outer net with an arc other than an inhibitor arc on one of its ports is reserved or in flight it takes no turn. `net.subnet("Level 1")` reads a subnet; `with NestedNets.subnet_scope(net, "Level 1") as level:` steps or changes it from the program. While such a firing is reserved or in flight, a scope, and every fire, step, run, launch, cancel, write, setting, press or load of the subnet or a net inside it, through any handle, is refused with `SubnetHeldError`, a `HeldByFiringError`; a wait or a catch-up on its own handle still lands a firing it already had in flight. A subnet built through a template is saved, restored and copied with the net around it, its subnet place's entry in the marking being a list of one, the subnet in its saved form; built without one it runs, and the outer net cannot be saved. Subnets nest to any depth, and a port may hold tokens that carry nets. The Graphviz drawing shows a subnet place closed, as one rounded box with a cell per port giving the port's name and count, an arc ending at its port's cell; in the subnet's own drawing a port has one dotted ring, as it has in the drawing of any net that marks ports. `examples/subnet_places/levels.py` is the worked example: heroes entering two levels built from one template through one port and leaving through another, each level's `Fight` adding its reward, which the [protocol runner](#net-protocol--run-a-net-as-a-process) serves as `levels`, a shared conformance net too.

### Encapsulated nets

Every net is **encapsulated** unless its definition declares it exposed: from outside it, tokens are put, taken and replaced only at its ports, the places it marks `port=True`. A net that marks no port takes nothing from outside, so a place that is written from outside, by the program, a transition function of the net around it or the runner, is marked as a port, and the drawing shows it as one: a port has one dotted outline in the drawing of its own net. The drawing of a net declared exposed, which takes tokens in at any place, gives each of its places that is not a port a dashed outline; a port of an exposed net stays dotted, never dashed as well. A subnet place's box is drawn as before, and the subnet's own drawing shows its ports and whether it is exposed. The marks are few and quiet on purpose: the activations, the outlines of the last firing, and the tokens moving are what should catch the eye, and nothing is drawn as if nested unless it is a nested net. The dots and the dashes are the keywords `dotted` and `dashed` added to the place's Graphviz `style`, so a place stays filled and a `fillcolor`, `color` or `penwidth` of your own still applies; an attribute function of your own that sets `style` outright replaces them, and one that adds its keyword with `NodeLabel.add_style(attrs, "bold")` keeps them.

An encapsulated net also **shields the nets inside it**, its [subnets](#subnet-places) and the nets its tokens carry, at any depth: the program and the runner write no place of theirs, a port included, unless every net around is declared exposed. So the drawing of an encapsulated net shows every way a token comes into it from outside, the nets inside it included: a hero reaches level 1's lobby by the world's `Enter`, the route the world draws, and not by addressing the level. A transition function writes in no net inside the net its token carries ([nets as tokens](#nets-as-tokens)), and at a net of another tree it is refused as the program is. Which net a net is inside is where the engine last saw it come to rest, a place that still holds it: a net the program took out of its place, or a firing moved elsewhere, is judged by where it is now, and one a firing in flight holds counts as inside the net it was taken from until the firing lands.

**Who is outside.** A transition function of the net around it, by any arc; the program and its drivers; and the [protocol runner](#net-protocol--run-a-net-as-a-process)'s requests. Inside are the net's own transitions, the controls it declares, the tokens its definition starts it with, and the engine's own moves (a firing's inputs and outputs, a failed firing's tokens put back, a deep step). A guard, a priority, a timing, a key function and a selector write nowhere, inside or outside ([questions change no net](#questions-change-no-net)), nor does a placement function ([what a transition function returns](#what-a-transition-function-returns)).

**A transition function changes no net of its own tree** but the nets a token its firing took carries, where what it writes lands with the firing. Its tree is the net its transition is in, every net around that, and every net inside any of those; a function whose firing another function launched is held to that function's tree too. Every change it asks of such a net is refused with `ReadOnlyError`, naming the net and the transition, before any rule below: a put, take, removal or replacement, a parameter, a switch, `record_events`, a `fire`, `step`, `wait`, `catch_up`, cancellation, turn or run, a load, draining its events, moving its cursor, a control, a `subnet_scope`. Nothing changes, and the firing fails with the error, its tokens back, also when the function caught it. So a net changes only inside the program's own calls, the order of events does not depend on timing, and the drawing shows every way a transition reaches a net: a function hands a result on through an output arc, or a port of a net its firing took. Nor does it read such a net but those a token its firing took or read carries, and the nets inside them: every reading the library offers, a place's tokens, the marking, what is enabled, the firings in flight, a saved form, a copy or a drawing, is refused with `NotCarriedError`, and the firing fails alike. A function is handed its tokens through its arcs, its parameters by name and its firing by `firing`; a plain attribute (`net.places`) and a thread the function starts itself are beyond the check. A net the function built, which it may fill and run to the end, and a net no place holds are in trees of their own: the program's business.

**How to tell a net is encapsulated.** It does not declare itself exposed: `net.is_encapsulated` is `not net.exposed`. On the wire its topology shows no `exposed` (PROTOCOL.md §5.1).

**What a refusal is.** A write from outside at a place that is not a port raises `EncapsulatedNetError`: from `NestedNets.put` and `NestedNets.take`, from the runtime's `Extend` and `SetTokens` (raised out of the run by every `RunContext`, strict or not, since a place that is not a port is a matter of the net's definition and not of the input), and as `encapsulated_net` from the runner's `inject`, at the top level and by path. A write at `Port(subnet place, port)` belongs to the net around the subnet: an encapsulated net refuses it, an exposed one lets it land. A write by the program or the runner at a net inside an encapsulated net is refused at every place, its ports included, whichever way it is addressed: through `NestedNets.subnet_scope` or `net.subnet(...)`, through the token that carries it, by a `RunContext` on it, or by an `inject` by `path` or `nested_id`. The error's `around` then names the nearest encapsulated net around, and its message says to come in through that net's ports or to declare it exposed; at a place the inner net itself would refuse, the refusal is the inner net's own. In a transition function the error fails the firing, as any failure does: the tokens it took go back, its writes into a net it took never land, and what else the function did stays done. The message names the net, the place and the act. A function that holds the net is refused a port too, and any place of an exposed net, when the arc that handed it the net does not name the place in its [`reaches`](#nets-as-tokens): the error is then `UndeclaredReachError`, and its message says what to name. A function is judged by its arc's reach, not by the nets around the net it writes.

**Three ways to make a refused write land**, in the order to prefer them:

1. Start the net with the token in its definition, as a seed or a template's token, when the program only seeded it after building it: `Place("Ledger", str, ["Opening entry"])`, or a template that takes what it starts with.
2. Mark the place as a port, when tokens genuinely arrive there from outside: `Place("Ledger", str, port=True)`, and name it in the `reaches` of each arc whose transition function writes it. For a net inside an encapsulated net, the port goes on the encapsulated net around it, with a transition that carries the token in, an output `Arcs.output("hero", Port("Level 1", "Lobby"), passes_on="hero")`, or a transition function whose arc names the inner net's port in its `reaches`.
3. Declare the net exposed: `build([...], exposed=True)`, read as `net.exposed`, only for a net meant to be written anywhere from outside. An exposed net lets anyone outside write to any of its places. It exposes that net's own places only: each net inside it keeps its own rule, which the program meets there once every net around is exposed. To reach a net inside an encapsulated net this way, every net around it is declared exposed, which exposes their own places too.

```python
post = NetOperations.build([
    Place("Inbox", str, port=True),   # written from outside
    Place("Ledger", str),             # the post's own
])
NestedNets.put(post, "Inbox", ["Dear Ada"])   # lands
NestedNets.put(post, "Ledger", ["IOU"])       # EncapsulatedNetError
```

**Knobs and firing by name stay with the program and the runner.** Setting a parameter, a transition's switch or a stepping rule, and firing a transition by name (`Fire`), stay with the program, its drivers and the runner on every net. A transition function of the net around a net may not use them while it holds the net, on any net, encapsulated or declared exposed alike, since `exposed` exposes the places and not the knobs: `HeldByFiringError` fails its firing. Nor may it load a marking or a saved form into a net it holds, drain its events, move its tie-break cursor without firing it (calling the default selector or `forget_cursors` on it) or press one of its controls, nor drive it with a `RunContext` that switches transitions off. Give such a setting to a transition of the net's own, or leave it to the program.

**What stays allowed.** Reading, for everyone; stepping, by the program (a transition function whose firing took or read the token steps no net it carries, which fires on its own turn); the whole-state acts, `import_marking`, `NetJson.load_into` and `restore`, `NestedNets.duplicate`, saving, and the runner's `load` and `reset`, for the program and the runner (a load while a firing is reserved or in flight in the net or any net inside it, or of the net around it at its ports, is refused with `HeldByFiringError`); and a net's own controls, `apply_control` and the runner's `press`, pressed by the program or a viewer, whose commands land at any place, though not while a firing holds the net: the press is then refused with `HeldByFiringError` until the firing lands, as a knob is. Loading is the one whole-state act an encapsulated net shields the nets inside it from: `import_marking` or `NetJson.load_into` on a net inside an encapsulated net writes every place of it, so it is refused as a put there is, with `EncapsulatedNetError`, its `place` `None`; load the net around as a whole, which loads the nets inside it, or declare the net around exposed. The knobs of a net inside an encapsulated net stay with the program as on any other net, a parameter putting no token anywhere.

**What Python cannot catch.** A place's tokens (a `ReadOnlyTokens`, typed a `Sequence`), a net's `params` (a `ReadOnlyParams`, typed a `Mapping`) and its `switched_off` (a frozenset) are read-only to a program and a transition function alike, so the rule holds through the library's own functions, the runtime's commands and the runner; a transition's constants are read-only too. What the engine relies on is fixed when a net is built: its places and transitions, a place's name, type, `nested`, keys and `port`, a subnet place's subnet. A place belongs to the one net built with it; build another from a copy, `place.model_copy()`. A token object changed in place, its own fields set, is not seen: change a token by replacing it through the library, `NestedNets.replace(net, place, token_id, token)`, which keeps its id and tells `Mutated`, or remove one with `NestedNets.remove(net, place, token_id)`. For a transition function there is one more check: when it returns, the plain dicts, lists, tuples and sets inside `params` of each net it held, the stepping rules of its places and its transitions are compared with what they were when it was handed the net, so a function that appends to a list in `params` fails too. A change inside any other object in `params` (a dataclass, a numpy array) goes unseen.

### Groups

A large flat net reads better with its parts gathered under names. A **group** is a named set of places and transitions of one net, set in the net's definition with `group=` on the node, that only drawings read: it changes nothing about how the net runs.

```python
Place("Energy", Energy, [Energy(level=3)])               # every concern's: in no group
Place("Trail", str, ["Leg 1", "Leg 2"], group="Walk")
Transition("Walk", walk, group="Walk", inputs=[...])
SubnetPlace("Level 1", build_level(), group="Dungeon")       # a subnet place may be in one too
```

A group exists from its first mention, and `net.groups` lists the groups in that order, reading the places in declaration order and then the transitions; `node.group` is the group a node is in, or `None`. A node is in one group or none, a group holds no group, a name may hold any character, and a node keeps its own name. A subnet, or a net a token carries, has groups of its own, given on its own nodes, and a port's group is its subnet's. Groups are part of the definition: a copy or a template carries them, and a saved net never mentions them, so a net fires, steps, numbers its tokens and saves exactly as it would with no groups. The Graphviz drawing frames each group with a dotted line titled with its name (`SimpleGraphvizVisualization.graph`, or `RustworkxToGraphviz.draw` with attributes of your own), and the [protocol runner](#net-protocol--run-a-net-as-a-process) lists a net's groups in its topology, for a viewer to draw. A group is a label on parts of one net whose places it shares freely; a part that is really separate, with its own tokens and turns and reached only through ports, is a subnet place. `examples/groups/hike.py` is the worked example: a hiker whose walking, eating and resting all read and change one store of energy, each concern a group and the energy in none.

### Token keys and queries

A place can declare **keys**, named values worked out from each token, and a net can then be asked for the tokens a filter accepts, with their places, ids, keys and values:

```python
from petritype import Filters, Key, Parameter, Query

Place("Dock", Parcel, [...], keys=("weight", "zone", "courier"))            # fields, of their annotated kinds
Place("Dock", Parcel, [...], keys={"zone": Key(lambda p: p.zone, kind=int)})

Query.matches(net, Filters.greater_than("weight", Parameter("limit")))       # every parcel over the limit
Query.matches(net, Filters.absent("courier"), places=["Dock"])               # in Dock, with no courier
Query.distinct(net, "courier")                                               # ['Ada', 'Ben', ...]
```

A key is one of four kinds: a string, a whole number, true or false (`str`, `int`, `bool`), or a number with a fraction (`float`), read from the field's annotation, from a key function's return annotation, or declared outright with `Key`; a key whose kind cannot be known is refused when its place is built. An `Optional` annotation, or `Key(..., optional=True)`, declares a key that may be absent: a token with no value for it has it left out of its keys. A token whose key is of another kind, or a fraction that is not finite, fails the firing that lands it and is refused by an inject. A token's keys are worked out once, as it lands, and kept with it: an arc's filter, a query, the wire and a drawing read them and ask no key function. They are worked out again when the token is replaced, and at the first read after a net it carries changed, at any depth; a key function that reads anything else, or a token changed in place, is seen as it was when the token landed.

A **filter** is a function, made by `Filters`. The standard ones compare a key with a fixed value or a net parameter (`equal`, `not_equal`, `less_than`, `at_most`, `greater_than`, `at_least`), with a set of values (`one_of`), join several (`all_of`), or ask whether the token has the key at all (`absent`, `present`). A missing key is equal to nothing and has no order, so only `not_equal` and `absent` accept a token without it. A key with a fraction is compared by order only, and a key that is true or false has no order: what a standard filter cannot ask of its arc's place, a key the place does not declare, a value of another kind or a parameter the net lacks, is refused when the net is built. A designer's own filter is a named function of one token, `Filters.function(even_zone)` (a lambda takes `name=`), and on an arc of `list_of="all"` a filter over all, `Filters.over_all(two_heaviest)`, is handed every token free to the arc and returns the ones to use. An arc's filter is always one of these, never a bare function. A filter makes an arc **keyed**: `Arcs.take("parcel", "Dock", filter=Filters.function(even_zone))` takes the oldest token it accepts (or, where a guard or another arc on the place refuses that one, the next) and leaves every other where it is, with its id. A renderer given a filter (`RustworkxToGraphviz.activation_coloured_attr_functions(net, filter=...)`) lists only the kept tokens, heads each place with `matching / count` and says how many it hides. The standard filters drive the net protocol's `query` and per-connection projections (`set_filter`). `tests/protocol_nets/depot.py` uses every form, and `examples/token_view_filtering/wildlife.py` is the worked example of queries.

A transition pairs two of its inputs by a key of each with the guard `same_key`:

```python
Transition("Load", load, guard=Guards.same_key(("order", "courier"), ("courier", "name")),
           inputs=[Arcs.take("order", "Orders"), Arcs.take("courier", "Couriers")],
           outputs=[Arcs.output("order", "Loaded", passes_on="order"), Arcs.output("courier", "Couriers")])
```

`Load` takes an order and the courier whose `name` is the order's `courier` key, and puts back a courier with one more parcel: the oldest order that has a courier fires, with the oldest such courier, looked up by the key, and an order whose courier is not there, or that has none, waits without holding back the orders behind it. Both arcs give one token, neither declaring `list_of`, a key with a fraction and keys of two kinds are refused, and several arcs may be paired with one; the build refuses anything else, naming the transition and the arcs. `tests/protocol_nets/couriers.py` uses it.

### Decorator for registration

Mark functions as Petri net factories with execution mode metadata, useful for discovery and orchestration tooling.

```python
from petritype import petri_net

@petri_net(name="data-pipeline", mode="batch")
def data_pipeline() -> Net:
    return NetOperations.build([...])

@petri_net(name="health-check", mode="cron", schedule="*/5 * * * *")
def health_check() -> Net:
    return NetOperations.build([...])
```

Modes: `manual` (default), `24/7` (continuous; auto-restarting on failure is a host/supervisor responsibility), `batch` (run once), `cron` (scheduled).

A net can also declare, beside it, the controls a viewer shows for it and how its places are drawn. The traffic light (`examples/arcs_on_empty_places/traffic_light.py`) declares four controls and fills its light with the light's colour:

```python
from petritype import ControlSpec, PlaceStyle

@petri_net(
    name="traffic-light",
    controls={
        "car": ControlSpec.inject("Waiting", car, "+ Car", kind="text", config={"placeholder": "name"}),
        "change": ControlSpec.fire("Change", "Change"),
        "hold": ControlSpec.fire("Hold", "Hold"),
        "release": ControlSpec.launch("Hold", "Release", kind="select", config={"options": list(REASONS), "value": "parade"}),
    },
    place_styles={"Light": PlaceStyle(fill="token")},
)
def traffic_light() -> Net:
    return build_traffic_light()
```

The [protocol runner](#net-protocol--run-a-net-as-a-process) serves them in the topology, as `topology.controls` and `places[].style`, and runs a control when a viewer sends `press` (PROTOCOL.md §5.1, §6.6), so a viewer draws the buttons without knowing the net and the code stays with it: `car` adds the car `car(name, net)` makes (the name typed, or `Car N` read off the marking), `change` fires `Change` when it can (the `Fire` command), `hold` fires `Hold`, which waits for its launch and so is reserved, and `release` launches that reservation with the reason chosen (the `Launch` command). Beside `ControlSpec.inject` and `ControlSpec.fire`, `ControlSpec.switch(transition, label)` makes a toggle that switches a transition on and off (`SwitchOn` / `SwitchOff`). A token's `.fill` is its colour on the wire, and `PlaceStyle(fill="token")` fills a place with the colour of its one token; the light's token is a `Colour`, a `str` whose `fill` is the lamp's hex. A subclass of a JSON scalar is serializable with its scalar's JSON form, so a `Colour` travels as `"red"`. The same control-map renders in a marimo notebook through `petritype.marimo_controls`.

## Runtime — observable, interactive nets

Beyond running a net to completion, `petritype.runtime` turns a net into a **live object you can watch and poke while it runs** — for monitoring, real-time simulations, or interactive tools. The net is the single source of truth; a `Runner` (a set of functions, no objects to construct) drives it via a passive `RunContext` the caller owns.

```python
from petritype import Runner, RunContext, ExecutionMode, Extend, NetOperations

watching = NetOperations.observe(net, render)   # render(event, path, net), at every change
ctx = RunContext(net=net, mode=ExecutionMode.CONCURRENT)
await Runner.run_to_completion(ctx)   # or Runner.run_indefinitely(ctx)
NetOperations.unobserve(net, watching)
```

- **Rounds** — a run goes by rounds. A round takes the input that has arrived, launches step after step, and lands every firing whose transition function has returned, its own net's in the order launched, then each net inside in walk order, and then launches the tries due, the earliest due first. A run lands every firing in flight in its net and the nets inside it, whoever launched it, the nets of passive places included. A firing that fails anywhere in that tree while the run goes ends it, whoever landed it; a cancelled one ends nothing. Nothing lands while it launches: an inline function runs as it launches and lands with the others, so a net that can always fire makes one move a round. A round that changed anything is followed by the next at once; otherwise the run waits, blocked, for a function to return, input, a real-time limit or a stop, never on a timer. In sequential mode a round is one firing.
- **One definition, two execution modes** — `SEQUENTIAL` fires one transition fully before the next; `CONCURRENT` runs the functions of non-conflicting transitions as overlapping tasks (wall-clock ≈ max instead of sum). Selected by `RunContext.mode` — the only line that changes. In `CONCURRENT` mode:
  - **Readers share, takers are alone.** Any number of firings may read one token at once, and a firing that takes a token needs it alone. A read or survey arc holds the tokens it was handed, shared, until its firing lands; tokens that arrive later are free. An arc that takes passes over a token being read for the oldest free one its filter accepts, and a reset arc waits while one it accepts is read, so the place keeps none of them once it fires. A transition that fits only tokens being read is enabled and launches once one is free; give it a higher priority to hold the readers back meanwhile. A firing's tokens are chosen all at once before it launches and nothing is held while it waits, so firings cannot deadlock. In both modes every arc passes over a token whose net, at any depth, has a firing in flight, as when the program steps a net in a passive place, and a transition that can launch so counts as enabled.
  - **Nothing else changes a token being read.** Until the firing lands, the program, its drivers and other transition functions are refused, with `HeldByFiringError` naming the firing, a removal or replacement of the token (`SetTokens`, `Remove`, `Replace`, `NestedNets.take`), a write into or a run of a net it carries; a firing by name of a transition that fits only tokens being read is refused with `TokensBeingReadError`; deep stepping passes over such a net. A net whose token a firing has taken is refused the same until it lands. This holds in sequential mode too, while an async transition function runs.
  - **A step is a maximal step** (`NetOperations.step`): the transitions firable when it starts, at the priority fixed then, launch one at a time while their functions can start, the selector or tie-break asked again after each launch, a timed one once; one a launch enables launches in the next step, at once, and a timed one launched in a round is launched again only in a later round.
  - **Auto-concurrency** — `Transition(..., auto_concurrency=n)`, 1 by default, lets up to n firings of one transition be reserved or in flight at once, in no promised order; two of them may read one token. `EnablingDegrees.of(net, transition)` says how many more it could start now, its enabling degree, and whether it is waiting for a free token: enabled, with degree 0, because every token it fits is in use.
  - **What the holds cannot cover** — Python cannot stop a transition function, guard, observer or the program from changing a token object in place, and a transition function can keep a reference to a token after it returns; a place's list, `params` and `switched_off` are read-only to all of them ([encapsulated nets](#encapsulated-nets), "What Python cannot catch").
- **The real-time limit** — every firing ends in a known time. A transition's `real_time_limit` is the seconds of real time one of its firings may take from its launch: its own `Transition(..., real_time_limit=N)`, else its net's `build(..., real_time_limit=N)`, else five minutes; it is above zero and finite. A firing whose function has not returned when the real time since its launch reaches it fails, `Failed` of kind `"timed_out"`, its tokens back, and the run stops as on any failure, raising `TransitionFailedError` whose cause is a `TimedOutError`. An async transition function is cancelled; an inline one's limit is checked when it returns, its late result refused. One on a thread cannot be stopped: it is abandoned and runs on, or never runs if its thread has not yet called it, what it returns going nowhere and any reading of a net of its tree refused with `NotCarriedError`, since it holds nothing. From the moment the limit passes, noticed or not, any change a function tries to a net of its tree is refused with `ReadOnlyError`, saying why, and is not told; a net it built stays its own, though no net of its tree, the one it was handed included, may be put into it, a token being in one place. Until it returns, nothing in its net, the nets around it or the nets inside them launches (`FunctionStillRunningError`, also after a cancelled run whose function has not returned); reading, saving and putting tokens in still work, `AbandonedFunctions.of(net)` lists them, each with why (`kind`) and since when (`launched_at`), and `FunctionReturned` is recorded by the next call on the net once each returns, with any `error` it raised once abandoned, which is logged as a warning too. Until then every token such a firing was handed is in use, as a token being read is, though back in its place. A transition function asks for its firing with an argument named `firing`, as for a parameter: a `FiringInfo` with its `id`, its `real_time_left`, whether it was `abandoned`, its `launch_value` and `launched_at`, the instant of its launch on the net's clock, so it can give its own calls a shorter timeout or end itself once let go of. With `firing.note("a casualty at hub 2")` it hands back what the firing meant: told only if the firing lands, as `Landed.note`, on its outcome (`FiringOutcome.note`) and on the wire; data that nothing in a net reads and no save holds.
- **Ending a run** — when a concurrent run ends on an error (a firing failed, a guard raised, the fuse) or is stopped, the other firings in flight did nothing wrong: they finish and land, their outputs deposited and their events recorded, each by its own real-time limit at the latest, before the error goes on; a stop raises the first that failed. A peer that fails as it lands is told in a note on the error, which stays the first failure. A cancelled run cancels the firings in flight at once, giving each async function a turn of the loop to stop: every firing it cancels fails as cancelled, whoever lands it, but with the failure its function came to before the cancel where it had, and by its real-time limit or deadline where that had passed, unnoticed, what it took back where it was, and a function that does not stop is abandoned, as above, and named in a note.
- **Observation** — an observer belongs to the net: `NetOperations.observe(net, observer)` attaches it at any time, a run going or not, and hands back what `NetOperations.unobserve(net, it)` takes. It is called at every change, in order, within the call that makes it and on its thread, never a transition function's: each input applied, each launch, each landing or failure, a press, a put, a parameter set, a switch, a `fire` or `step` asked from outside. Each call is `observer(event, path, net)`: the event (`Launched`, `Landed`, `Added` and the rest), the way down to the net it happened in, `()` for the net itself, and that net, live, as the event left it. At a launch `net.in_flight` names the firing and its tokens are out of their places; at its landing it is out of flight and its outputs are in. With `inside` (the default) it is called for the nets inside the net too, at any depth, nets that arrive later included; `inside=False` keeps to the net's own events. A net that arrives inside an observed net holding changes never told is told as it is, one `Added` per token at every depth, or, told before, that its places are to be read again. It is a plain function, called and not awaited, so a slow one slows the run. It only reads: Python cannot stop one changing the net, and nothing guards against it. One that raises never disturbs the change it was told of: the change is finished whole, the record holds the event and every other observer is called. By default the net carries on, the failure logged at error level each time and counted (`net.observer_failures`, so a viewer can say that what it shows may be wrong); one attached with `stop_on_failure=True` has its error go on out of the call once the change is whole, and a run lands what is in flight and ends with it. A failing observer stays attached. A net nothing observes makes no event at all. To know *what fired since you last looked*, snapshot `FiringCounts.by_transition(net)`, each transition's reserved, launched, landed and failed, and compare it later.
- **Interactive input** — write to a running net by putting typed commands on `RunContext.inbox`, taken at the start of each round, and waking a run that waits: `Extend` / `SetTokens` / `Remove` / `Replace` (places; the last two change one token by its id, `Place.token_ids`), `SwitchOn` / `SwitchOff` / `Fire` (transitions: the switches are the net's own `switched_off`, which a save keeps and `NetOperations.switch_on` and `switch_off` change between runs; `Fire` launches one now, or is refused with the reason, logged at warning level or raised under `strict`), `SetParam` (the net's own parameters). Each is applied whole or refused whole. A transition's constants (`kwargs`) are fixed when the net is built and read-only, and a transition function is handed its own copy of each at each firing: a value that changes on a running net is a net parameter, or travels in a token. A UI only ever *produces commands* — the runner is the only thing that mutates the net. The program is outside the net, which is [encapsulated](#encapsulated-nets) unless it declares itself exposed, so `Extend` and `SetTokens` land only at the places it marks `port=True` (`Place("Inbox", Parcel, port=True)`); a command a control of the net gives through `apply_control` is the net's own and lands anywhere.
- **Waiting for a launch** — `Transition(..., waits_for_launch=True)`: a firing chosen for it is reserved, its tokens taken and held, and waits for someone to launch it while its transition is switched on: `NetOperations.launch(net, "Approve", value=True)`, the `Launch` command, or a `ControlSpec.launch` control. Only then is its thread taken, its parameters read and its real-time limit started; its transition function reads the value as `firing.launch_value`. `NetOperations.cancel(net, "Approve")`, the `Cancel` command or a `ControlSpec.cancel` control fails it as cancelled instead, its tokens back, switched on or off. A reservation is at rest: it outranks nothing, no wait waits on it, a run with only reservations left ends saying so, and `NetOperations.firings_reserved(net)` lists them. A copy treats it as never made, its tokens back in their places.
- **A net's clock** — a tree of nets goes by one clock, chosen when the outermost net is built: the time of day unless given `clock=Clock.simulated(start)`, which stands still until a run or `NetOperations.advance` moves it, or runs at a `rate`. Timed transitions, deadlines and rechecks fall due on it, and every instant a net tells is read from it; the real-time limit stays real time. On a clock that stands still a net that waits for the clock is at rest, and `Runner.run(ctx, until=instant)` moves the clock to each due instant up to `instant` and ends there; on one that moves a run sleeps until the next due instant. A test gives a net a simulated clock, or a `ManualTime` source it moves by hand, and never sleeps. The traffic monitor (`examples/toy/interactive_traffic_monitor.py`) samples every five minutes:

  ```python
  net = NetOperations.build([..., Transition("AutoSample", sample, timing=Timings.every(timedelta(minutes=5)), outputs=[...])],
                            clock=Clock.simulated(NINE))   # NINE: 09:00 UTC
  await Runner.run(RunContext(net=net), until=NINE + timedelta(minutes=15))   # samples due at 09:05, 09:10 and 09:15
  ```
- **Real-time** — `run_indefinitely(ctx)` runs the net by rounds until `ctx.stop` is set, waiting for input when nothing can fire, so you can inject input live. With no `pace` a net that never rests runs as fast as the machine allows; `pace=0.1` makes it at least a tenth of a second from the start of one round to the start of the next, without changing their order.
- **Limits** — `Runner.run(ctx, stop_after_n_firings=N)` is a limit on the firings launched while it goes on, a `Fire` or a `Launch` given as input among them: it always returns a `RunSummary`, whose `counts` are what the run reserved, launched, landed and failed at every depth, as the limit counts them, and whose `quiesced` flag tells "stopped by the limit, call again to continue" from "nothing left to fire". A run that can fire nothing while a transition is enabled, every token it fits being in use (a carried net with a firing the program drives, say), is not quiescent: `quiesced` is false and `waiting` says what the net waits for, as `NetOperations.waiting(net)` tells it at any time: a typed answer (`Waiting`) naming the transition and the firing that holds its tokens, with words for people. `RunContext.error_after_n_firings` is a run-wide fuse for nets that should quiesce quickly: `TooManyFiringsError` is raised *before* the net fires past it (a net that fires exactly n and quiesces is fine).
- **Threads** — a synchronous transition function runs on a daemon thread started for its firing, so it never freezes the loop and calls in flight at once overlap in concurrent mode; handing a call to a thread costs some tens of microseconds a firing, which `inline=True` saves for a quick function that is known to return. A call may state the thread limit, `threads=n` on `fire`, `step` and `launch` and `RunContext(..., threads=n)` for a run, which is then in force in the whole tree, the outermost net and every net inside it, until another is stated; a call that states none, a `catch_up`, `wait` or `cancel` among them, judges by the one in force, 16 on every machine where none was ever stated in the tree; a net taken out of its tree with its token forms a tree of its own, where none has been stated. Each call on a thread anywhere in the tree uses `1 / per_thread` of a thread of the limit (`Transition(..., per_thread=10)` for a function that mostly waits) from the launch of its try until its firing lands or fails or the try fails, however early the function returns, and an abandoned one until its return is told; an inline or async one uses none. Every launch in the tree, by a call on any net of it, a `Fire` command and a try due included, waits until its call fits, its transition waiting for a thread with its tokens in place and holding lower ones back. Every call that can launch, a `fire`, `step`, `launch`, `cancel`, `wait` or `catch_up` on any net of the tree and a run's round, first lands what has returned anywhere in the tree, from the outermost net down, so no thread a result already back holds is refused. In standard Python one thread runs Python code at a time whatever the limit, so threads overlap functions that wait. The thread is had before the firing takes any token: where none can be had the launch is refused with `ThreadUnavailableError`, nothing taken and no firing recorded, and a run stops on it unless a call counts, in which case it waits for a firing to land or fail.
- **Control-map** — bind UI widgets to nodes declaratively with `{name: ControlSpec}`, kept off the net; a control's function reads the net, changes nothing (asked as a guard is) and gives one command or `None`; `petritype.marimo_controls` renders them and feeds their values to the inbox (needs the `marimo` extra: `pip install 'petritype[marimo]'`).
- **Token ids and events** — every token carries a stable integer id (`place.token_ids`, handed out once and never reused), and with `record_events=True`, switched on and off at any time, the net keeps the events it tells its observers, `Launched`, `Landed`, `Failed`, `Added`, `Removed`, `Switched`, `ParamChanged` and the rest, for `net.drain_events()`: each firing as it takes its tokens and as it lands or fails, with its id, what it took, read and produced, by id, in both execution modes. Off by default: a net that keeps no record and has no observer makes no event. A net inside another keeps its own switch: the record of a net around it gathers its events while that record is on, whatever its own.

Runnable examples: `examples/execution_modes/` (sequential vs concurrent, animated) and `examples/interactive/` (a parcel sorter on a timer with a control-map). Open the sorter with `uv run --extra examples marimo edit examples/interactive/parcel_sorter.py`, and any other notebook by its path.

## Net protocol — run a net as a process

```bash
python -m petritype.runner --module your.nets            # serve on stdin/stdout
python -m petritype.runner --describe --module your.nets # list the nets it carries
```

`petritype.runner` serves the nets a module declares with `@petri_net` over the
[net protocol](https://github.com/olenive/petritype/blob/main/PROTOCOL.md): newline-delimited JSON on stdin and stdout, the
same protocol the Rust port's `petritype-runner` speaks. A host or viewer —
petritype-server, the Bevy visualiser, a test harness — therefore drives
either runtime the same way:
`describe`, `load`, `get_state`, `get_place_tokens`, `get_token`, `fire`, `step`, `launch` and `cancel` (a firing reserved), `start`, `stop`, `reset`, `inject`, `switch_on`, `switch_off`, `set_param`, `press`, `advance` and `set_clock_rate` (a simulated clock), `get_log`, `query`, `distinct`, `set_filter`, `shutdown`,
with `launched`, `landed`, `added`, `switched` and the other notifications as the
net changes. `fire` and `step` answer at launch, or with `"wait": true` once their
firings have ended; the runner holds any number of firings in flight within the
thread limit `load` states, and answers every other request meanwhile. Inner nets of nested tokens are addressed by `path`, a list of
steps from the loaded net down (`[{"place": "Depot", "token": "17", "net":
"cabin"}]`), or by their stable `nested_id`, each with its own versions,
progress and log view, their events wrapped in `nested` notifications. A
subnet is one more inner net, its path step the subnet place alone
(`[{"place": "Level 1"}]`); the net around it names a port with `port` beside
`place` (`{"place": "Level 1", "port": "Lobby"}`), and a change of a port moves
the versions of both nets that see it (PROTOCOL.md §12.7). An `inject` lands
only at a port of the net it is addressed to, every net not declared exposed being
[encapsulated](#encapsulated-nets), and in an inner net only when every net around it is
declared exposed, an encapsulated net shielding the nets inside it; elsewhere it answers
`encapsulated_net`. So a subnet's port takes an inject addressed to the subnet by
`path` only inside an exposed net. Each net's topology
lists its own [groups](#groups) as `groups`, with `group` on each member, and
marks its own port places `port: true`, whichever net it is, and an arc carries
the places it reaches, with what it puts and removes there, as `reaches` (PROTOCOL.md §5.1). A
`print` in a transition function goes to stderr; stdout belongs to the protocol. No extra is needed: the runner is the standard library plus
`pydantic`. Conformance is checked by the recorded transcripts under
`tests/protocol/`, which are written to run against both runtimes.

## When to Use This

Petritype is useful when you have stateful data processing where:

1. **Data flows through multiple stages with different representations** — the typed places make the shape of each stage explicit.
2. **Outcomes are not easily predictable** — different result types route to different places, making branching logic visible in the net rather than hidden in conditionals.
3. **You need to reason about complex processes** — the net is both the implementation and the documentation.

It has been particularly useful for processes involving many calls to stateful external data sources, where the data flow paths depend on responses and not all paths can be known in advance.

## When Not to Use This

1. **Simple pipelines** — if your processing is a straightforward chain of pure functions, the Petri net overhead adds complexity without benefit.
2. **Order-sensitive processing with shared state** — each transition firing mutates the net in place. If the order matters and is hard to control, this can be a source of bugs.
3. **Complex net dynamics** — cycles, deadlocks, and infinite loops are all possible in Petri nets and can be difficult to debug. Use the formalism with care.

## Background: What is a Petri Net?

A [Petri net](https://en.wikipedia.org/wiki/Petri_net) is a bipartite directed graph used to model concurrent processes. It was originally developed by Carl Adam Petri in 1962 and has been applied across chemistry, logistics, manufacturing, protocol verification, and many other fields.

The net has two types of nodes — **places** and **transitions** — connected by directed arcs. Places hold **tokens** representing the state of the system. In the textbook a transition is enabled when each of its input places holds at least as many tokens as its arc's weight, and firing it consumes them and adds tokens to its output places; petritype's own rule is in the [core idea](#core-idea).

What makes Petri nets powerful is that they can model concurrency, synchronisation, and resource contention in a way that is both formally analysable and visually intuitive.

Petritype builds on this foundation by making places typed (so tokens must match a declared Python type) and making transitions executable (so they call real functions). The result is a system where the Petri net is not just a model of your process — it *is* your process.

In the literature's terms petritype builds *coloured Petri nets*: a token's value is its colour and the type a place holds is its colour set, with guards as guards and a transition's function in place of arc expressions. A place is a bag, as in the textbook: a transition is enabled when some choice of its tokens will do, and the order of arrival only settles which choice fires, the oldest. One thing differs: the net is run as the program itself, with no state-space analysis. A token that carries a net of its own ([Nets as tokens](#nets-as-tokens)) is what the literature calls *nets within nets*, or object nets. A place that holds a net reached through port places ([Subnet places](#subnet-places)) is nearest to the *substitution place* of the hierarchical coloured nets, with the difference that the inside is a net of its own, with its own stepping. Colour in that sense has nothing to do with the display colour a token may be given.

## Not built yet

- **Quantitative places**, planned for both libraries: a place that holds a whole or real number in place of a bag of tokens, arcs that move an amount, and a transition's **amounts function**, which gives at its launch the amounts its arcs move.

## Installation

```bash
pip install petritype
```

Or with [uv](https://docs.astral.sh/uv/):

```bash
uv add petritype
```

Requires Python 3.12+. The base install is deliberately light — `pydantic` only.
Optional features live behind extras:

| Extra | Provides | Install |
| --- | --- | --- |
| `viz` | Graphviz rendering (`petritype.plotting`: `rustworkx` + `pillow`) | `pip install 'petritype[viz]'` |
| `marimo` | Interactive notebook controls (`petritype.marimo_controls`) | `pip install 'petritype[marimo]'` |
| `examples` | Dependencies for running the example notebooks (see [Examples](#examples)) | `pip install 'petritype[examples]'` |

The `viz` extra also needs the Graphviz `dot` binary on your PATH
(`brew install graphviz` / `apt install graphviz`).

The package is typed: it ships `py.typed`, so your type checker reads its annotations.
CI type-checks code written against the public API, as this README uses it, with pyright in its standard mode.

## Examples

See the [`examples/`](https://github.com/olenive/petritype/tree/main/examples) directory:

- **Time Series** (`examples/time_series_stats/stats_net.py`) — statistical processing of time series data
- **Rooms** (`examples/toy/state_machines/01_rooms.py`) — a state machine: a character moves between rooms, which are the places, and each room's way out is a transition whose placement function sends the character to the room a **Go to** button names (a `SetParam` command)
- **Transit** (`examples/tokens_as_nets/transit_journey.py`) — nets as tokens: a city whose vehicles hold cabins that are nets of their own, running its journey under plain stepping (each vehicle's state is where its door tokens are, in its cabin's `Doors Open` or `Doors Closed`, which the city's guards read), with the followed bus's cabin drawn beside the city
- **Levels** (`examples/subnet_places/levels_journey.py`): subnet places, a world with two levels built from one template, heroes entering each level through its `Lobby` port and leaving through its `Exit Hall` port, the world drawn with each level closed and, below it, each level's own net
- **Hike** (`examples/groups/hike_day.py`): groups, a hiker's day in which walking, eating and resting each take one store of energy and put back a new one, each concern drawn as a dotted frame titled with its name and the shared energy outside them
- **Wildlife** (`examples/token_view_filtering/wildlife_filter.py`) — token keys: species across habitats, drawn through a filter picked from tabs built with `Query.distinct`, with a keyed-arc migration
- **Shop** (`examples/arcs_on_empty_places/shop_day.py`) — an arc that accepts an empty place: switch promotions on and off and place orders, and each order is priced with whatever promotions are running through a survey arc, its receipt showing what each one took off. The example day also plays by itself
- **Traffic light** (`examples/arcs_on_empty_places/traffic_light_junction.py`) — the arc that takes every token, zero or more: cars wait at a light that cycles red, green and amber (one place, whose token is its colour). `Change` cycles the light by itself, and `Go` drains every car waiting past the light while it is green, reading the light and guarded on green and someone waiting, so a car arriving at green goes straight through; `Hold`, which waits for its launch, holds the light until it is released with a reason. Cars arrive on a schedule or by hand

The notebooks live in the repository, not in the pip package, so run them from a
clone. Each opens with the same command, given its path from the list above:

```bash
git clone https://github.com/olenive/petritype
cd petritype
uv run --extra examples marimo edit <path>   # e.g. examples/toy/state_machines/01_rooms.py
```

## Housekeeping

For working in a clone. `just housekeeping` prints one line per check: the free space on the
disk, the size of `.venv`, of `dist` and of the caches in the checkout, Time Machine's local
snapshots, and the newer versions of the dependencies that `uv lock --upgrade --dry-run` finds
within the requirements. It deletes and changes nothing; should the dry run touch `uv.lock`,
it puts the file back byte for byte. It exits with 1 when something needs attention and with 0
otherwise, so a scheduled run can stay quiet until then. `--offline` skips the dependency
check, which needs the network.

The limits are in the recipe: attention below 50 GB free and above 2 GB of build folders.
Pass one again to change it for a run, as in `just housekeeping --python-limit-gb 4`, or edit
the recipe in the `Justfile` to change it for good. Time Machine snapshots are yours to delete:
the report prints the command when it counts some. The recipe runs `scripts/housekeeping.py`,
which needs Python 3.9 or newer and nothing else; petritype-rs uses the same file, which there
also measures and cleans cargo build output.

`just bench` measures what one firing of a small net costs, case by case: a measurement, which
no gate runs.
