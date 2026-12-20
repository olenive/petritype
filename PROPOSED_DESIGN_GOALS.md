# Design Goals

**What we're building:** a runtime for long-lived, observable, interactive programs
expressed as Petri nets — nets you can watch and poke *while they run*. **Not** a
pipeline runner; **not** a game.

**State is ephemeral.** A net's marking lives in memory; kill the process and it's
gone — no magic retention. What persists is the net's *definition* and the *intent*
to run it: on restart the runtime reloads and runs it again from a fresh start, not
from where it died. Persisting expensive data (downloads, trained models) is the
*net's own* job — write to disk, cache-first. The runtime won't snapshot your
marking for you.

Game-grade interaction quality is the *bar*, not the identity: if you can't render
a running net's state and respond to input promptly, it isn't done.

## A running net is a live object

- **Observable** — poll the marking, stream the log, get pushed events.
- **Interactive** — write tokens to its input places; read its output places.
- **Restartable** — desired-state persists run-intent, so after a worker reboot the
  runtime reloads and restarts the net (from a fresh marking, *not* a state restore).
- **Real-time** — it runs by itself, by rounds, as fast as the machine allows or at a
  pace, not driven by an external caller.

## Two interaction tiers

- **Tier 1 (application):** input places + output places + pace + lifecycle.
  Data-only, safe, portable. The normal way to use a net.
- **Tier 2 (operator/debug):** force-fire, change guard/selector, edit topology,
  snapshot/restore. Privileged. Only snapshot/restore exists, as the JSON save and
  restore (`NetJson.save` / `NetJson.restore`). The `Fire` command fires a named
  transition only when it is enabled, so it is not force-fire.

## Scope discipline

Build a feature when its rationale traces to "a monitoring/automation runtime needs
this." Stop when it traces to "well, it's a game" (renderers, physics, ECS, frame
timing, netcode). The tiny game is a **test vehicle** that proves the model — not
the product.

## What this file holds

The code is the source of truth: its docstrings and tests, `PROTOCOL.md` (the wire
contract shared with the Rust runtime) and `CHANGELOG.md` (what changed in each
release). This file keeps, per area, a short overview and where to look in the code,
the decisions whose reasons the code cannot hold (alternatives rejected included), and
what is not built yet, listed at the end of each area. The protocol runner has its own
file, `DESIGN_RUNNER.md`.

---

# Runner and state flow

`petritype/runtime.py` replaced the hand-rolled `while`/`for` loops the example
notebooks used to carry: one way to define a net, one `Runner`, selectable execution
modes. Its module docstring lists the layers. `petritype/marimo_controls.py` renders a
control-map as marimo widgets. Examples: `examples/execution_modes/` (one net, two
modes) and `examples/interactive/`.

## Decisions

- **Functions over data, not an object.** `Runner` is a namespace class of functions,
  like `NetOperations`. Run state lives in the `Net` (mutated in place) and a passive
  `RunContext` the caller owns. The lifecycle is the caller's: `run_indefinitely` is a
  coroutine the caller launches and cancels, and the queue, event and task are the
  caller's; the library starts only the thread each synchronous transition function
  runs on (`ThreadCapacities`).
- **Observers get the live net by reference** (zero copy); not mutating it is a
  contract. Immutable per-step snapshots were rejected as the default: a copy per step
  costs too much at high firing rates, and tokens are not guaranteed serializable. A
  serializable summary (place names, counts, labels, never raw tokens) is the concern of
  the one consumer that crosses a process boundary.
- **An observer is told every change; a net nobody observes pays nothing.** An observer
  belongs to the net and is called at each event, in order, on the thread that makes the
  change, so no step is lost; a slow one slows the run, and a renderer that wants fewer
  frames draws less often than it is told. Winding back comes from the record a net
  keeps when asked.
- **Input is commands on an inbox, taken at the start of each round.** Never a change
  from a UI callback, which could land in the middle of a round. A visualiser is the
  input surface but only produces commands, so "visualisers don't mutate the net" holds
  for interactive controls too.
- **A command's tokens are always a list.** `Extend(place, [token])`, never a bare
  token, which settles one list-valued token versus many tokens. An actual `list` is
  required (a `str` is iterable too), and each element is type-checked against the
  place.
- **`strict`** on `RunContext`: drop and log malformed input by default (right for a
  live net), raise under `strict=True` (right for tests and CI).
- **A net's structure is fixed once built**: another topology is another net
  (`NetOperations.build`). So the lookups by name and the firing maps are worked out
  once and kept, and so is what a change can reach (`KeptAnswers`).
- **Earlier wins.** Tokens are taken first in, first out, so `Extend` order is
  processing order and matches the list-mode path (the prototype's last-in-first-out
  `pop()` was an accident). Among the transitions a priority leaves firable (`Firable`),
  the net's selector chooses, else its tie-break, first declared by default; both are
  fixed when the net is built (`petritype/core/priorities.py`).
- **Non-consuming arcs model parameters, toggles and guard state as places** you write a
  token to, so each is a visible node you can poke, with no mechanism of its own.
- **Controls stay off the net.** A control-map `{name: ControlSpec}` is authored by the
  app and kept beside the net, so `Net` stays pure data. The panel is keyed by node
  name, so it needs no renderer change.
- **Responsiveness has two independent axes**, often both called concurrency: where a
  transition function runs (inline, or offloaded to a thread: no change to Petri-net
  semantics), and how many transitions are in flight (sequential or concurrent: a
  semantic change). A slow function needs the first; it needs the second only if the
  rest of the net must keep firing meanwhile.
- **Offload is a thread and nothing more.** A synchronous transition function runs on a
  thread unless its transition declares it `inline`; an async one runs on the event
  loop. `async` does not help CPU-bound work that never awaits. A thread covers blocking
  I/O and native compute that releases the GIL (NumPy, PyTorch), which is most real
  work, with no pickling and no assumption about token types. A function that needs a
  separate process brings its own pool and pickles only what it knows is picklable
  (approach A): the engine never owns a process pool or pickles a token, since tokens
  may not be picklable and the author is the one who knows their data. A net-level "all
  tokens picklable" contract for engine-managed process offload (approach B) is left
  out: free-threaded CPython (3.13+) may remove the need for process pools. Offload
  composes with both modes.

## Concurrent mode

`SEQUENTIAL` is the default; `CONCURRENT` is opt-in through `RunContext.mode`, one
definition and two run modes. Both launch and land through the engine; concurrent mode
only orchestrates firings differently (`Runner._concurrent_rounds`). Independent
branches overlap: in `examples/execution_modes/` sequential takes about the sum of the
branch durations, concurrent about the longest.

**Readers share, takers are alone** (`HeldTokens`): an arc that takes passes over a
token being read for the oldest free one, and a read holds its tokens, shared, until its
firing lands.

- **Why.** Taking the oldest free token is what a bag requires. Head-of-line waiting,
  the rule it replaced, let one long read of the front token stop every taker. Barring
  new readers from a token a taker waits for was rejected: it overrode the selector and
  made a concurrent run differ from one firing at a time. A taker that must not be
  overtaken is given a higher priority.
- **No lock deadlock.** A firing's tokens are chosen all at once before it launches, and
  nothing is held while a transition waits.
- **Ordering.** A round launches maximal steps (`NetOperations.step`), each choosing
  among the transitions firable as it starts by the net's selector or tie-break, so
  priorities and the selector apply in concurrent mode as in sequential.
- **Inner nets** fire inline beside outer firings in flight, with the exceptions the
  `petritype/runtime.py` module docstring lists: a transition function may run on a
  thread while the loop fires inline.

**The limit of the guarantee.** A place's list, a net's parameters and its switches
are read-only to everyone, but Python has no ownership model: a transition function, a
guard, an observer or the program can change a token object in place at any time, and
a transition function can keep a reference to a token after it returns. A user who does so takes responsibility
for it (README, encapsulated nets, "What Python cannot catch").

**Trades accepted, and why sequential stays the default.**

- No deterministic replay: completion order depends on the wall clock. The counts
  still count every firing, but their order is not reproducible.
- A failed firing fails the run with `TransitionFailedError`, as in sequential mode,
  and its tokens go back where they were, as do those of peers that fail as they land.
- The drawing blurs: several transitions are lit at once. A firing's inputs are gone
  from their places until it lands; the cue is `net.in_flight`, drawn gold.

## Open / not yet implemented

Not built:

- `Runner.read_only(net)`, a deep read-only view for untrusted visualisers, and a
  serializing observer that projects the net to a small renderable summary at a process
  boundary. (The protocol runner serves a serializable view of a net to other
  processes, `DESIGN_RUNNER.md`, but not as an observer.)
- Tier 2 beyond the JSON save and restore: force-fire, and changing a guard, the
  selector or the topology of a built net, each of which means building a new net.
  An edit would bring a `structure_version` for bandwidth caching and a check to call
  after it.
- Pixel-on-node controls, once the renderer emits node coordinates (today's panel is
  keyed by node name).
- A reserved-token holding area in the drawing showing a firing's inputs while it is in
  flight (today's cue is the in-flight highlight; `NetOperations.firings_in_flight` has
  the tokens).
- Rollback or an error place for a failed firing. Expected failures are the transition
  function's to catch and route to an error place by its return type.
- `Append(place, token)` as sugar for `Extend(place, [token])`.
- A `deque` for a place's tokens, only if profiling asks.
- Engine-managed process offload (approach B, above), to revisit once free-threaded
  CPython is usable.
- `examples/interactive/parcel_sorter.py` is checked headless only; its timer and widgets
  are to be confirmed in `marimo edit`.

---

# Nets as tokens

A token may hold Petri nets of its own; the net holding the token runs them, observes
them and saves them through the boundary. Decided from
`Cyberpunk2020-Simulation/dev-docs/NETS_AS_TOKENS.md` (the consumer's proposal; its "As
built (Python)" section records what differs). Wire side: PROTOCOL.md §12.

Where to look: `NestedNets` and `NetParams` in
`petritype/core/net_components.py` (short import `petritype/core/nested.py`),
`Nested`, `PathStep` and `InnerFiring` in `petritype/core/events.py`, and `JsonForm`,
`Templates` and `NetJson` in `petritype/core/serialisation.py`. Example:
`examples/tokens_as_nets/transit.py` with its notebook `transit_journey.py`. Tests:
`tests/test_nested_nets.py`, `tests/test_nested_serialisation.py`,
`tests/test_stepping_rules.py`.

## Decisions

- **The token is the whole coupling** (R10). No shared place, and no inner transition
  sees the outer net. An outer transition function reaches into the nets of the tokens
  its firing holds with `NestedNets.put` and `take`, at the ports its arc names; a guard
  is handed the token and reads the inner marking through it.
- **A net counts its own firings**: an inner firing is counted by the net it fires in,
  as the protocol runner's progress is (PROTOCOL.md §5.4), and against the run's fuse
  and `stop_after_n_firings` as a launch.
- **A stepping rule per place, not per net**: `stepping=` on a nested place, default
  `"inner_first"`. It replaced the net-wide `deep_policy` and
  `passive=True`, removed in 0.4.0; the rule and what it replaced are in
  `../petritype-rs/dev-docs/subnet-place-spec.md` §1.3 (and its principle in §0). The
  transit city states `"outer_first"`, the order its guards were written for.
- **Inner events are wrapped in one `Nested` record**, not a path field on every record
  (the reason is in `petritype/core/events.py`).
- **A transition function's writes into a net it holds land with its firing**
  (`CarriedWrites`), so a failed firing leaves that net as it was.
- **A transition function changes no other net of its own tree**: not its own net, a
  net around it or any net inside those, nor one of the tree of a function whose call
  launched its firing. Every change is refused with `ReadOnlyError` before the rules
  below, and fails the firing. A net then changes only inside the program's own calls,
  the order of events does not depend on timing, and the drawing shows every way a
  transition reaches a net; a function hands a result on through an arc or a port. A
  net of another tree, one the function built or one no place holds, is the program's
  business. The Rust library cannot
  express such a write.
- **Every net is encapsulated unless it declares itself exposed, and `reaches` is
  enforced.** The code and the drawing of a net must not disagree, so every way tokens
  enter a net from outside is a port on its drawing, and every way a transition function
  reaches into a token's net is named on its arc. Hence a top-level net is encapsulated
  too, a function writes no port of a net inside the one it holds, which no arc could name, and the
  knobs and whole-state loads of a held net stay with the program. `reaches` stays an
  upper bound, since nets arrive in tokens as the net runs and need not have every port
  named.
- **An encapsulated net shields the nets inside it.** The program and the runner write
  no place of a net inside an encapsulated net, a subnet or a net a token carries, at any
  depth, its ports included, unless every net around it is declared exposed; the inner
  net's own rule applies on top. The drawing of an encapsulated net must show every way a
  token comes into it from outside, and addressing the inner net skipped it: in the
  example it was decided on, a pot put into a workshop's kiln through
  `NestedNets.subnet_scope` or an inject by path skipped the workshop's drawn route
  `Yard -> Inspect and Load -> Hatch`. `exposed` is the override, chosen over a new way
  to expose an inner port because it already exists in the API, on the wire and on the
  drawing. It is coarse, since it exposes the outer net's own places too; the fine way is
  a port on the outer net and a transition that carries the token in. A transition
  function is judged by the same rule at a net of another tree, and at any net inside an
  encapsulated net it holds, an exposed one included. The net a function holds is where
  the looking stops, the function being on that net's side of whatever is around it. A net keeps a note of the net
  and place it was last seen at rest in, checked against that place, rather than a
  reference to the net around, so that no net keeps the one around it alive.
- **The knobs of a net inside an encapsulated net stay with the program**, since a
  parameter puts no token anywhere.
- **A question changes no net**: a guard, a priority, a key function and a selector are
  refused every change to every net, their own and one they built included. A
  placement function, which runs with the transition function, reads no net and changes
  none. Stricter than holding a guard to an arc's `reaches`, and simpler: a drawing shows a guard as a condition, so
  there is no reach to permit. The second reason is the engine's own: these run between
  binding a firing and making it, where a moved token could already be promised. A
  refusal fails whatever asked rather than reading as "cannot fire", which would hide
  it, in the protocol runner too, which answers it `internal`.
- **Net parameters** (`net.params`) exist because the inner nets needed them and the
  Rust port already had net-wide parameters, so a saved net and a `set_param` without a
  transition mean the same in both runtimes.
- **Templates are a process-wide registry by name**: Python has no builder to hang a
  template on, and a token restored from JSON knows its template by name alone.
- **Every copy of a net is a new net**: a deep copy mints a new `net_id`, so a duplicate is
  told apart from its original. A copy that must share no Python
  objects at all is `NetJson.restore(NetJson.save(net))`.
- **Sink transitions fire.** A transition with no output arc returns `None` and
  deposits nothing; the transit example needed it.
- **An example runs its process on its own**, by plain stepping, never a net plus a
  script that makes it work. The transit net's first form needed `Alight`, `Depart` and
  `Arrive` held back and fired by hand, and under plain stepping it ping-ponged
  `Alight Depot` / `Board Depot` for ever; a vehicle's state is where the door tokens in
  its cabin are (the module docstring).
- **Where the transit example departs from the proposal**: built as worded, the cabin
  ping-pongs between `Go To Door` and `Sit` and never reaches "three at the door,
  announcement cleared", so passengers at the door are not re-seated and the announcement
  stands until the last passenger has alighted; and one `Go To Door` drawing from either
  of two places is two transitions, since an input arc draws from one place.

## Subnet places

A place may hold a net of its own for the whole life of the net around it, reached only
through the subnet's port places (from
`../petritype-rs/dev-docs/subnet-place-spec.md` §1 and §5; wire side PROTOCOL.md §12.7).
Where to look: `SubnetPlace` and `Port`, `NestedNets.held_subnets` and `subnet_scope`;
example `examples/subnet_places/levels.py`; tests `tests/test_subnet_places.py`.

- **One place, two views, and nothing moves.** The outer net's maps key a port by its
  `Port` pair and point at the subnet's own `Place`, so both nets use one token
  list and one id list. The Rust core tried moving a port's queue into the outer net for
  the length of a firing and gave it up; Python never moves it.

## Open / not yet implemented

- Python's limit: a transition function that writes from a thread it starts itself is
  judged as the program is, its writes into its own tree landing at once, since its
  firing is known only in the function's own context, which such a thread does not
  carry.

---

# Groups

Decided in `../petritype-rs/dev-docs/group-spec.md`, for both runtimes; the
wire side is PROTOCOL.md §5.1. A group is a named set of places and transitions of one
net, set in the net's definition, that only drawings read: `group=` on the nodes,
`Net.groups`, and the clusters of `RustworkxToGraphviz.dot_source`. Example:
`examples/groups/hike.py`; tests `tests/test_groups.py`. It replaces the viewer's clusters
by name prefix: no character in a name has a meaning, so nothing is found by splitting
one.

A net whose rules all take from and put back into one shared place cannot be split into subnets
without moving those rules into the net around them, which leaves the first view no
simpler. Such a net stays flat and is read by gathering its parts under names. The two
are kept apart in name, in the definition and in the picture:

| | Group | Subnet place |
|---|---|---|
| What it is | a label on parts of one net | a separate net held by a place |
| Token logic | the flat net's, unchanged | its own net, its own ids and turns |
| Shared places | yes, freely | no, only ports |
| What it is for | reading a large flat net | a part that is really separate |

None of the spec's build errors can arise in Python: a node names one group, so it is
never in two; a group is its name, so two of one name are one group; there are no group
handles to bring from another net; and an outer net has no node for a port to put in a
group. Closing a group in a drawing is the viewer's, not this library's.

---

# Token keys, queries and filters

Decided from
`Cyberpunk2020-Simulation/dev-docs/TOKEN_QUERYING_AND_FILTERING.md` (the consumer's
proposal; its "As built (Python)" section records what differs). The wire side is
PROTOCOL.md §13. A place derives *keys* from each token's value; one mechanism then gives
queries, viewer filtering, the protocol's projections and keyed input arcs. Where to
look: `petritype/core/filters.py` (`Filter`, `Filters`), `petritype/core/keys.py` (`Keys`,
`Filtering`, `Query`), `KeyedArcs` and the keyed arcs in the engine module, the `filter` argument of the Graphviz renderer. Example:
`examples/token_view_filtering/wildlife.py` with its notebook `wildlife_filter.py`.

- **No index.** The proposal asks for an index per key and value, kept in step as
  tokens are added, removed and changed. Not built: Python's tokens are plain objects in plain
  lists, moved by the engine at several points, and a scan is cheap at this library's net
  sizes.
- **A keyed arc takes only the token it needs**, the oldest one its filter keeps, so the
  other tokens are never removed and re-added and keep their ids. It replaced
  take-all-and-put-back.
- **A filtered drawing says how many tokens it hides**, so a hidden token is never
  mistaken for an absent one (the proposal's rule for the Bevy viewer, applied to the
  Graphviz renderer). The tabs and filter bar are the viewer's; a notebook builds its own
  controls from `Query.distinct`.

Open: an index per key and value, behind the same `Query` functions, only if profiling
asks for one.

---

# Input arcs that accept an empty place

Decided from the Cyberpunk2020-Simulation game's proposal, revised
after the owner's review; `../petritype-rs/DESIGN.md` §4.4, "Arcs on empty places", has
its reasons. The wire side is PROTOCOL.md §5.1.
A reset arc, `Arcs.take(..., list_of="all")`, takes every token of its place, and a
survey arc, `Arcs.read(..., list_of="all")`, reads every token, zero or more either way.
README, "Arcs"; examples `examples/arcs_on_empty_places/shop.py` (the survey) and
`traffic_light.py` (a reset arc beside a read arc); tests `tests/test_empty_place_arcs.py`.

- **Why.** Every other input arc holds its transition back until its place has a
  token. That is right for a token the transition works *on*, and wrong for a place it
  only needs to *look at* when something is there ("every promotion running", where none
  is a good answer), which used to need an "empty twin" transition guarded on the place
  being empty, one more per such place.
- **An aggregate stays one token holding a list.** These arcs are for members that must
  be tokens of their own.
- **One mechanic per example.** The proposal's net, a shop that priced orders with the
  promotions running and drained them all at the close, was split into the shop and
  the traffic light, since "draining promotions" read badly.
