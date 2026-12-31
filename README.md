# Petritype

Build, run and draw typed [Petri nets](https://en.wikipedia.org/wiki/Petri_net) in Python.

A **place** holds data. Each item is a **token**, such as an integer, a
dataclass or a Pydantic model. A **transition** runs a Python function.
**Arcs** connect the function's arguments and results to places. The
tokens in all the places form the **marking**.

In the terminology of coloured Petri nets, a token's value is its
*colour* and a place's type is its *colour set*. In the drawing,
blue ovals are places and green rectangles are transitions.

<p align="center"><img src="https://raw.githubusercontent.com/olenive/petritype/main/images/docs/illustrations/readme_example/animation.gif" alt="Tokens moving between blue places as green transitions fire" width="380"></p>

*The library is at an early stage: contributions and feedback are welcome.*

Use a net when you want to see which stages can run together, where
work is waiting or how several stages compete for a resource. For a
simple chain of pure functions, calling them directly is usually easier.
A net can deadlock or run forever. Petritype executes it without
exploring every possible state.

[Quickstart](#quickstart) · [Building a net](#building-a-net) ·
[Firing](#firing) · [Nets inside nets](#nets-inside-nets) ·
[Running a net](#runtime--observable-interactive-nets) ·
[Examples](#examples)

This README is a tour. The [rules](https://github.com/olenive/petritype/tree/main/rules)
say exactly how a net behaves, docstrings cover each name, and the
[release notes](https://github.com/olenive/petritype/blob/main/CHANGELOG.md)
put first what can break a program.

## Installation

```bash
pip install petritype   # or, with uv: uv add petritype
```

Petritype needs Python 3.12 or later. The base package depends only on
Pydantic. It includes type hints and a `py.typed` marker.

| To use | Install |
| --- | --- |
| Graphviz drawings, `petritype.plotting` | `pip install 'petritype[viz]'`, and Graphviz itself with `dot` on your PATH (`brew install graphviz` or `apt install graphviz`) |
| Notebook controls, `petritype.marimo_controls` | `pip install 'petritype[marimo]'` |
| The example notebooks | See [Examples](#examples) |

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

Each firing takes the oldest available number from `Input`, calls
`double(x=...)` and puts the result in `Output`. The loop stops when
there's nothing to fire. With `wait=True` each result lands before the
next call.

The examples below focus on individual features. They use the application
functions and data described in each section. Run examples with top-level
`await` in a notebook or inside an async function.

## Building a net

### Typed places

`Place("Scores", float, [0.95, 0.87])` checks every token on entry.
Petritype rejects `1` here because it's an integer. It also checks
function signatures and annotations when you build the net. See
[Python types and results](https://github.com/olenive/petritype/blob/main/rules/in-python.md).

Set `capacity=12` to limit a place to 12 tokens. Set `minimum=2` to
require a firing that takes tokens to leave at least two behind. A
firing reserves room for its largest allowed output, so a place can
look empty and still be full. See [place limits](https://github.com/olenive/petritype/blob/main/rules/places.md).

For pipelines, `build(..., expect_acyclic=True)` refuses token cycles
and `NetCheck.assert_no_source_transitions(net)` raises an error if a
transition can run without consuming tokens. A net that passes both
comes to rest.

### Arcs

Suppose `cook(eggs, staff)` makes one omelette. It needs three eggs and
at least one staff member. Two urgent orders put cooking on hold.

```python whole
from petritype import Arcs, Filters, Transition

Transition(
    "Cook", cook,
    inputs=[
        Arcs.take("eggs", "Eggs", list_of=3),
        Arcs.read("staff", "Staff", list_of="all", at_least=1),
        Arcs.inhibit("urgent", "Orders", count=2,
                     filter=Filters.equal("priority", "urgent")),
    ],
    outputs=[Arcs.output("omelette", "Omelettes")],
)
```

| Input | Effect | Function argument |
| --- | --- | --- |
| `take` | Removes tokens for the firing | Selected tokens |
| `read` | Keeps tokens in place for other readers | Selected tokens |
| `inhibit` | Blocks the transition at or above the count, default 1 | None |

A take or read supplies one token by default. `list_of=n` supplies a
list of exactly `n` tokens, even for `n=1`. `list_of="all"` supplies
all eligible tokens within the limits. It allows an empty list unless
you set `at_least`, and `at_most` caps what one firing takes. Each arc
can filter its own tokens.

The literature calls an arc that takes all with no `at_most` a
**reset arc**, one that reads a number a **read arc** and one that
inhibits an **inhibitor arc**.
**Survey arc** is Petritype's own name for one that reads all.

An output arc produces one new token by default. Set `count` for an
exact number or `at_least` and `at_most` for a range. For example,
`at_least=0, at_most=1` makes an output optional. Use
`count=Arcs.as_many_as("eggs")` to match an input count.
[Arc rules and symbols](https://github.com/olenive/petritype/blob/main/rules/arcs.md) cover the other forms.

### What a transition function returns

Return a value to send it to the one output whose place accepts its
type. Use `Results` to name the outputs. For custom routing, a
**placement function** receives the result and returns an ordered
`Placement`. Here `price` names two outputs and `Classify` chooses one
of two destinations for the same type.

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

Return `PassOn(token)` along an arc with `passes_on="input_name"` to
move a token unchanged. It keeps its ID within the same net. A new
result gets a new ID.

### Choosing tokens and transitions

A **binding** assigns distinct tokens to takes and reads. The engine
tries eligible tokens oldest first and backtracks if a later arc or
the **guard** rejects the choice. `Guards.function(f)` compares the
inputs and net parameters that `f` names. `Guards.same_key` pairs
tokens by key and `Guards.all_of` joins guards.

**Net parameters** are named values, declared with
`build(..., params={"limit": 5})`. A parameter is data that a save can
write and read back, handed out as a copy: only a `SetParam` changes it.
Open a live connection in a transition function, from details in
parameters. Keep secrets out: they're saved and shown.

A transition is **enabled** when it's switched on, a binding fits the
place limits and fewer of its firings are under way than its
`auto_concurrency` (default 1). It's **firable** once it's due and no
transition of higher priority in that net is firable or in flight. A
firable transition may still need a free token or thread.

- `priority` defaults to 0. A higher one goes first and holds lower ones
  back while its firing is in flight. Use `Priorities.function(f)` to
  compute a priority from the binding.
- `timing` sets the due time. Choose `Timings.after`, `every`,
  `daily_at` or `function`.
- `tie_break` defaults to `"first_declared"`. Alternatives are
  `"last_declared"` and `"round_robin"`. A custom
  `transition_selector=Selectors.function(f)` picks one offered name.

The last two are arguments of `build`.

### Binding functions

A guard tests a choice. A **binding function** makes one. Here the
function picks the two largest numbers. The engine still checks the
arc's count and delivers the selected tokens in arrival order.

```python whole
from petritype import Arcs, BindingFunctions, Candidates, NetOperations, Place, Transition

def largest_pair(nums: Candidates[int]) -> dict[str, list[int]]:
    return {"nums": sorted(nums, reverse=True)[:2]}

def add(nums: list[int]) -> int:
    return sum(nums)

net = NetOperations.build([
    Place("Numbers", int, [1, 4, 3]),
    Transition("Add", add, binding_function=BindingFunctions.function(largest_pair),
               inputs=[Arcs.take("nums", "Numbers", list_of=2)],
               outputs=[Arcs.output("total", "Totals")]),
    Place("Totals", int),
])
await NetOperations.fire(net, wait=True)
print(net.place("Totals").tokens)  # [7]
```

For takes with `list_of="all"`, `BindingFunctions.as_much_as_fits`
fills one arc. To divide limited room among arcs, use
`declaration_order` or `even_shares`. `cut_to_limits` cuts your own
function's answer down to each arc's `at_most`.
See [enabling and choice](https://github.com/olenive/petritype/blob/main/rules/enabling.md).

### Token keys and queries

Declare keys on a place to filter tokens by field. For example, with
`Place("Dock", Parcel, keys=("weight", "courier"))` you can call
`Query.matches(net, Filters.greater_than("weight", 5), places=["Dock"])`
or `Query.distinct(net, "courier")`. A filter can compare a key with
`Parameter("limit")`, a net parameter. `Key(f, kind=int)` works a key out
with your own function.

Guards, filters, keys and binding functions see the original tokens.
Keep these functions read-only: a change they ask of a net is refused
with `ReadOnlyError`. Petritype can reuse their answers.
If a guard, filter, priority or binding function reads outside state,
declare `reads_external_state=ExternalState(what="the clock")` on the
transition, replacing the description with the state you read.
See [keys and cached answers](https://github.com/olenive/petritype/blob/main/rules/nets-and-tokens.md).

## Firing

### Launching and landing

**Launch** starts the function. **Landing** applies the result. A
function can finish between calls. The next call that processes results
lands it. On a fresh copy of the Quickstart net, in an async function
or notebook, try this.

```python whole
from petritype import NetOperations

firing = await NetOperations.fire(net, "Double")
await NetOperations.wait(net, [firing])
print(net.place("Output").tokens)  # [2]
```

| To do this | Call on `NetOperations` |
| --- | --- |
| Let the net choose one transition | `fire(net)` |
| Launch a maximal step: every firing of this net that can start now | `step(net)` |
| Wait for a result without landing it | `until_returned(net)` |
| Process ready results without waiting | `catch_up(net)` |
| Finish ready work and cancel the other firings of this net and the nets inside it | `cancel_in_flight(net)` |

A named transition that can't launch is refused with an error that says
why, such as `NotEnabledError`.

With `waits_for_launch=True`, selection reserves the inputs. Call
`launch(net, "Approve", value=True)` to start the oldest reservation
or `cancel(net, "Approve")` to release it. The function reads the value
as `firing.launch_value` if it has an argument named `firing`, a
`FiringInfo` that also tells the time left.

### Failure and tries

If a firing fails, its inputs return to their old positions with their
IDs. Its outputs and writes to carried nets are discarded. External
effects, such as a payment, can persist. Make sure a repeated try is safe.

For a net whose `Charge Card` function raises an exception, inspect
the outcome after the firing ends.

```python whole
from petritype import NetOperations

firing = await NetOperations.fire(net, "Charge Card", wait=True)
error = firing.outcome.error
assert error is not None
print(error.transition_name)  # Charge Card
```

`firing.outcome.kind` says what failed. The error, a
`TransitionFailedError`, holds the tokens in `consumed`, the original
exception in `__cause__` and any second failure in `later`. Each of the
library's own errors is a `PetritypeError`.

`tries=3` allows up to three tries. The default wait between them
doubles from one second. Set your own with
`wait_between_tries=Timings.after(...)`. Between tries the firing keeps
its tokens. `cancel(net, firing=firing.id)` ends it.

A failed firing normally ends a run. `switched_off_when_failed=True`
lets the run continue with that transition off until you call
`NetOperations.switch_on(net, "Charge Card")`. For expected outcomes,
consider returning an error token to a separate place.

A synchronous function runs on its own thread unless you set
`inline=True`. The default **thread limit** is 16 across the tree of
nets. Change it with `threads=4` on `fire`, `step` or `RunContext`, or
with `ThreadLimits.set(net, 4)`. Async functions run on the current event
loop.

Each try has a `real_time_limit` (default five minutes). A
`net_time_deadline` covers all tries and waits. Both limits include
placement. A timed-out thread can keep running and block new launches
across the tree.
See [firing and tries](https://github.com/olenive/petritype/blob/main/rules/firing.md).

### Sharing large values

Petritype copies mutable tokens for transition functions. Annotate a
field `Shared[pd.DataFrame]`, say, for a value such as a large array or
client that must stay shared. Read it through `.value`. Changes to that
value survive failure, and concurrent users must be able to share it
safely.

### Batch firing

One batch firing calls the function once for several bindings. Each
take supplies a list and each output receives a list. Here three pairs
of lumps make three pots. All three use the same wheel.

```python whole
import asyncio
from petritype import Arcs, NetOperations, Place, Transition

def throw(lumps: list[str], wheel: str) -> list[str]:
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
print(len(net.place("Greenware").tokens))   # 3
```

## Nets inside nets

A token can carry a net with its own marking. Declare its place
`nested=True`, and name the token's nets in `__petritype_nets__`. A
**subnet place** keeps one net for the whole life of the net around it.
In this example, a vehicle carries a cabin, while Level 1 is a permanent
subnet. The cabin has a **port** named Door. Level 1 has a port named
Lobby. On the `vehicle` arc, `reaches=("Door",)` lets `board` put a
passenger through that port. Of the nets in its tree, a function changes
only those carried by tokens it took, at the places `reaches` names.

```python whole
from petritype import Arcs, NestedNets, Net, PassOn, Place, Port, SubnetPlace, Transition
from pydantic import BaseModel

class Vehicle(BaseModel):
    name: str
    cabin: Net
    def __petritype_nets__(self):
        return {"cabin": self.cabin}

def board(passenger: str, vehicle: Vehicle) -> PassOn[Vehicle]:
    NestedNets.put(vehicle.cabin, "Door", [passenger])
    return PassOn(vehicle)

Place("Depot", Vehicle, [Vehicle(name="Bus 7", cabin=cabin)], nested=True)
Transition("Board Depot", board,
           inputs=[Arcs.take("passenger", "Platform"),
                   Arcs.take("vehicle", "Depot", reaches=("Door",))],
           outputs=[Arcs.output("vehicle", "Depot", passes_on="vehicle")])

SubnetPlace("Level 1", level_1)
Transition("Enter", moves, inputs=[Arcs.take("hero", "Door")],
           outputs=[Arcs.output("hero", Port("Level 1", "Lobby"), passes_on="hero")])
```

A net and the nets directly inside it launch in turn: the net itself
first, then each net inside. With `autonomous=False` a place's nets are
**driven**: only your program fires them. Where one net must wait for
another, say so with an arc. To let a net inside finish first, filter on
the key `quiescent`, below. To let the net around finish first, give it a
transition of the lowest priority that puts a "go on" token into the net
inside, which that net needs.

A net rests in one place at a time. To put a copy in another, use
`NestedNets.duplicate(token)`.
A transition that only passes a token on moves it while a function runs
in the net it carries. To wait for that work, put
`filter=Filters.nothing_in_flight_inside()` on its arc.

To take a token only once its nets have finished, filter on the key
`quiescent`, which every place that holds nets gives its tokens:

```python whole
from petritype import Arcs, Filters, Net, NetOperations, Place, Query, Transition

def car(oil: int) -> Net:
    return NetOperations.build([
        Place("Oil", int, [1] * oil), Place("Drained", int),
        Transition("Drain oil", lambda oil: oil, inputs=[Arcs.take("oil", "Oil")],
                   outputs=[Arcs.output("drained", "Drained")]),
    ])

finished = Filters.equal("quiescent", True)
yard = NetOperations.build([
    Place("Cars", Net, [car(oil=1), car(oil=0)], nested=True), Place("Scrap", str),
    Transition("Crush", lambda car: "scrap", inputs=[Arcs.take("car", "Cars", filter=finished)],
               outputs=[Arcs.output("scrap", "Scrap")]),
])
print([match.token_id for match in Query.matches(yard, finished)])  # [2]
```

The key is true when no transition is enabled and no firing is under way
in the token's nets, or in any net inside them. A net that is stuck for
want of a token is quiescent too. Where the work must have succeeded, the
net can declare **completion criteria**, which say what its places hold
once it has reached its goal, and the arc filters on the key `completed`:

```python whole
from petritype import Arcs, CompletionCriterion, Filters, Net, NetOperations, Place, Transition

def van(parcels: list[str]) -> Net:
    return NetOperations.build([
        Place("To deliver", str, parcels), Place("Delivered", str),
        Transition("Deliver", lambda parcel: parcel, inputs=[Arcs.take("parcel", "To deliver")],
                   outputs=[Arcs.output("delivered", "Delivered")]),
        CompletionCriterion("Delivered", at_least=4),
        CompletionCriterion("To deliver", at_most=0),
    ])

depot = NetOperations.build([
    Place("Vans", Net, [van(["lamp"] * 4)], nested=True), Place("Parked", str),
    Transition("Park", lambda van: "parked", outputs=[Arcs.output("parked", "Parked")],
               inputs=[Arcs.take("van", "Vans", filter=Filters.equal("completed", True))]),
])
[first] = depot.place("Vans").tokens
print(NetOperations.completed(first))  # False
```

A firing under way never makes a net look completed: a parcel that a
firing took does not count for `at_least`, and still counts for
`at_most`. The key is absent from a token whose nets declare no criteria,
and completion stops nothing.
See [nets inside nets](https://github.com/olenive/petritype/blob/main/rules/nets-inside-nets.md).

A read arc that names a subnet place without a port reads the whole subnet,
and can filter on the same two keys:

```python whole
from petritype import Arcs, Filters, Net, NetOperations, Place, SubnetPlace, Transition

hold = NetOperations.build([
    Place("Hatch", str, ["tea"], port=True), Place("Crates", str),
    Transition("Stow", lambda crate: crate, inputs=[Arcs.take("crate", "Hatch")], outputs=[Arcs.output("crates", "Crates")]),
])

def sail(hold: Net, order: str) -> None:
    print(order, hold.place("Crates").tokens)  # north ['tea']

harbour = NetOperations.build([
    SubnetPlace("Hold", hold), Place("Orders", str, ["north"]),
    Transition("Sail", sail, inputs=[
        Arcs.read("hold", "Hold", filter=Filters.equal("quiescent", True)), Arcs.take("order", "Orders"),
    ]),
])
```

Nothing else changes the subnet until that firing has ended.

To group nodes in a drawing without changing execution, set
`group="Walk"` on each.

### Ports and encapsulated nets

By default, an outside caller can write only at a net's ports. An
encapsulated net also protects the nets inside it. Set `exposed=True`
in `build` to allow outside writes to all of a net's own places.

```python whole
from petritype import NestedNets, NetOperations, Place

post = NetOperations.build([
    Place("Inbox", str, port=True),
    Place("Ledger", str),
])
NestedNets.put(post, "Inbox", ["Dear Ada"])   # lands
NestedNets.put(post, "Ledger", ["IOU"])       # EncapsulatedNetError
```

A refused write changes nothing and tells every reason: the error raised
is the first, and its `also` holds the others. To change a token, use
`NestedNets.replace` rather than changing the object in place, which the
net doesn't see.

## Runtime — observable, interactive nets

A runner processes returned results, takes commands from `ctx.inbox`
and starts new work in rounds. The default `SEQUENTIAL` mode runs one
firing at a time. `CONCURRENT` overlaps compatible firings. Readers
share a token; a taker is alone.

```python whole
from petritype import ExecutionMode, NetOperations, RunContext, Runner

watching = NetOperations.observe(net, render)
ctx = RunContext(net=net, mode=ExecutionMode.CONCURRENT)
try:
    await Runner.run_to_completion(ctx)
finally:
    NetOperations.unobserve(net, watching)
```

An observer such as `render` receives each event (`Launched`, `Landed`,
`Added` and so on), its path and its net. It only reads: a change it
makes of that net's tree is refused with `ReadOnlyError`, so it queues a
command on the run's `inbox` instead. `record_events=True` keeps events
for `net.drain_events()`.

For an interactive run, supply an `asyncio.Queue` as `inbox` and an
`asyncio.Event` as `stop`, use `Runner.run_indefinitely(ctx)` and set
`stop` to finish. Queue commands: `Extend("Orders", [order])`,
`SetTokens`, `Remove`, `Replace`, `SwitchOn`, `SwitchOff`, `SetParam`,
`Fire`, `Launch` and `Cancel`. A refused one reaches observers as
`CommandRefused`, with its `refusal`, and is dropped and logged, or
raised if the context is `strict`.

`Runner.run(ctx, stop_after_n_firings=10)` limits one call. A run whose
limit is spent leaves its inbox for the next.
`RunContext.error_after_n_firings` limits each call too, and raises
before an excess launch. Both include inner nets.

### Why nothing fires

Check `TransitionStatuses.of(net, name)` for the enabling degree,
place limits, priority, due time and function errors.
`NetOperations.waiting(net)` and `RunSummary.waiting` report the
reason a net is waiting. Read `.words` for an explanation.
`RunSummary.ended_because` says why a run ended, and
`RunSummary.waits_for` names everything it waits for, each with what
holds it back.

| `kind` | The net waits for | What you can do |
| --- | --- | --- |
| `launch` | A reserved firing to be launched | `launch` or `cancel` it |
| `clock` | An instant when something is due, or a firing that holds the net where it's due already | `NetOperations.advance` a simulated clock, or wait for that firing |
| `thread` | A thread that a firing outside this net is using | Run the net again once that firing ends |
| `switch` | A transition, switched off while its firing is between tries | `switch_on` the transition or `cancel` the firing |
| `free_token` | A token, or a whole subnet, that another firing is using | Wait for that firing. If it's reserved or between tries, you can `cancel` it |
| `held` | A firing that holds a token whose net has work to do, or that holds the net you asked | The same |

### Testing a net

With a simulated clock that stands still, `until` advances the run to each
due instant without waiting five real minutes between samples. A run of
a net inside another moves the outermost net's clock, as far as
`NetOperations.set_horizon_for_runs_inside` allows.

```python whole
import asyncio
from datetime import datetime, timedelta, timezone
from petritype import Arcs, Clock, NetOperations, Place, RunContext, Runner, Timings, Transition

NINE = datetime(2026, 1, 5, 9, tzinfo=timezone.utc)

def test_a_sample_is_taken_every_five_minutes():
    net = NetOperations.build([
        Transition("Sample", lambda: 20.5,
                   timing=Timings.every(timedelta(minutes=5)),
                   outputs=[Arcs.output("level", "Levels")]),
        Place("Levels", float),
    ], clock=Clock.simulated(NINE))
    NetOperations.check_kept_answers(net)
    asyncio.run(Runner.run(RunContext(net=net), until=NINE + timedelta(minutes=15)))
    assert net.place("Levels").tokens == [20.5, 20.5, 20.5]
```

`check_kept_answers` compares cached and fresh answers during the test.
To test real-time limits, build with `clock=Clock.real(ManualTime(NINE))`
and move that time with `move_on`.
See [clocks, deadlines and waiting](https://github.com/olenive/petritype/blob/main/rules/time.md).

### Saving and loading

`net.export_marking()` saves tokens alone and `net.import_marking(...)`
replaces all. To save a net, register its factory with
`@Templates.template("Cabin")`, then `NetJson.save(net)` and
`NetJson.restore(saved)`, which hands the factory, by name, the
parameters the net was built with. Data must have a JSON form. A save
puts unfinished firings' inputs back; the live net runs on. A restored
net's firing numbers follow those ended. A save without a new
parameter, transition or place that holds nets, or of a net built otherwise, is refused.
See [writes, events and saves](https://github.com/olenive/petritype/blob/main/rules/from-outside.md).

### Visualisation

With the `viz` extra and Graphviz installed, build the graph once.
The animation loop fires the net as it draws each step.

```python fragment: it needs Graphviz, and a notebook to display in
from petritype.plotting.rustworkx_graph import RustworkxGraph
from petritype.plotting.simple_graphviz import SimpleGraphvizVisualization

pydigraph = RustworkxGraph.from_net(net)
SimpleGraphvizVisualization.graph(pydigraph)

# Step-by-step animation, inside a notebook (`display` comes from marimo/IPython)
async for step, diagram, fired in SimpleGraphvizVisualization.animate_execution_generator(
    net, pydigraph
):
    display(diagram)
```

### Declaring a net

Use `@petri_net` to make a factory discoverable. The factory supplies
the net and describes its controls for viewers and marimo notebooks.

```python whole
from petritype import ControlSpec, Net, PlaceStyle, petri_net

@petri_net(
    name="traffic-light",
    controls={
        "car": ControlSpec.inject("Waiting", car, "+ Car", kind="text",
                                  config={"placeholder": "name"}),
        "change": ControlSpec.fire("Change", "Change"),
        "release": ControlSpec.launch("Hold", "Release", kind="select",
                                      config={"options": list(REASONS), "value": "parade"}),
    },
    place_styles={"Light": PlaceStyle(fill="token")},
)
def traffic_light() -> Net:
    return build_traffic_light()
```

### Running a net as a process

```bash
python -m petritype.runner --describe --module your.nets   # list the nets
python -m petritype.runner --module your.nets              # serve them
```

The Python and Rust runners share a [JSON protocol](https://github.com/olenive/petritype/blob/main/PROTOCOL.md).
A host sends one request per line on stdin and reads replies and change
notifications on stdout. The runner sends what a transition function
prints to stderr.

## Examples

Run the notebooks from a clone.

```bash
git clone https://github.com/olenive/petritype
cd petritype
uv run --extra examples marimo edit examples/toy/state_machines/01_rooms.py
```

| Shows | Notebook |
| --- | --- |
| Statistics of a time series | [stats_net.py](https://github.com/olenive/petritype/blob/main/examples/time_series_stats/stats_net.py) |
| State machine: a character moves between rooms, sent on by placement functions | [01_rooms.py](https://github.com/olenive/petritype/blob/main/examples/toy/state_machines/01_rooms.py) |
| Results routed by their type | [hypothetical_web_scrape.py](https://github.com/olenive/petritype/blob/main/examples/illustrations/hypothetical_web_scrape.py) |
| Returning lists, including empty lists | [returning_empty_list.py](https://github.com/olenive/petritype/blob/main/examples/special_cases/returning_empty_list.py) |
| Arcs that take all, a guard, and tokens passed back | [01_match_lengths.py](https://github.com/olenive/petritype/blob/main/examples/toy/match_up_tokens/01_match_lengths.py) |
| A timed transition on a simulated clock, and priorities | [interactive_traffic_monitor_notebook.py](https://github.com/olenive/petritype/blob/main/examples/toy/interactive_traffic_monitor_notebook.py) |
| Survey arc: orders priced with or without promotions | [shop_day.py](https://github.com/olenive/petritype/blob/main/examples/arcs_on_empty_places/shop_day.py) |
| Reset arc, a firing that waits for its launch, and controls: a traffic light | [traffic_light_junction.py](https://github.com/olenive/petritype/blob/main/examples/arcs_on_empty_places/traffic_light_junction.py) |
| Nets as tokens: a city whose vehicles' cabins are nets | [transit_journey.py](https://github.com/olenive/petritype/blob/main/examples/tokens_as_nets/transit_journey.py) |
| Subnet places: heroes enter two levels, built from one template, through ports | [levels_journey.py](https://github.com/olenive/petritype/blob/main/examples/subnet_places/levels_journey.py) |
| Groups: a hiker's walking, eating and resting | [hike_day.py](https://github.com/olenive/petritype/blob/main/examples/groups/hike_day.py) |
| Token keys: species drawn through a filter | [wildlife_filter.py](https://github.com/olenive/petritype/blob/main/examples/token_view_filtering/wildlife_filter.py) |
| Sequential and concurrent runs | [execution_modes](https://github.com/olenive/petritype/tree/main/examples/execution_modes) |
| A run with controls: a parcel sorter | [parcel_sorter.py](https://github.com/olenive/petritype/blob/main/examples/interactive/parcel_sorter.py) |

More working nets in [the protocol tests](https://github.com/olenive/petritype/tree/main/tests/protocol_nets)
cover binding functions (`depot.py`), tries (`workshop.py`), place limits
and batches (`kiln.py`), and inhibitor arcs and arcs that share a place
(`kitchen.py`).

## Planned work

Both libraries plan to support quantitative places that hold a number
and move amounts along arcs.

## Working in a clone

`just housekeeping` reports disk use and dependency updates.
`just bench` measures the cost of a firing.
