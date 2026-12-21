# Design Goals

**What we're building:** a runtime for long-lived, observable, interactive programs
expressed as Petri nets — nets you can watch and poke *while they run*. **Not** a
pipeline runner; **not** a game.

**State is ephemeral.** A net's marking lives in memory; kill the process and it's
gone. What persists is the net's *definition* and the *intent* to run it: on restart
the net runs again from a fresh start, not from where it died. Persisting expensive
data (downloads, trained models) is the *net's own* job — write to disk, cache-first.
The runtime saves a marking only when the program asks (`NetJson.save`).

Game-grade interaction quality is the *bar*, not the identity: if you can't render
a running net's state and respond to input promptly, it isn't done.

## A running net is a live object

- **Observable** — poll the marking, stream the log, get pushed events.
- **Interactive** — write tokens to its input places; read its output places.
- **Restartable** — after a worker reboot the host reloads the net and runs it from a
  fresh marking, not a restored state.
- **Real-time** — it runs by itself, by rounds, as fast as the machine allows or at a
  pace, not driven by an external caller.

## Two interaction tiers

- **Tier 1 (application):** input places, output places, pace and lifecycle.
  Data-only, safe, portable. The normal way to use a net.
- **Tier 2 (operator/debug):** force-fire, change a guard or the selector, edit the
  topology, snapshot and restore. Privileged. Only snapshot and restore exist, as
  `NetJson.save` and `NetJson.restore`; the `Fire` command fires a named transition
  only when it is enabled, so it is not force-fire.

## Scope discipline

Build a feature when its rationale traces to "a monitoring/automation runtime needs
this." Stop when it traces to "well, it's a game" (renderers, physics, ECS, frame
timing, netcode). The tiny game is a **test vehicle** that proves the model — not
the product.

## What this file holds

The code is the source of truth, with `rules/`, `PROTOCOL.md` and `CHANGELOG.md`.
This file keeps, per area, the decisions whose reasons the code cannot hold and what
is not built yet. The protocol runner has its own file, `DESIGN_RUNNER.md`.

---

# Runner and state flow

`petritype/runtime.py` replaced the hand-rolled loops the example notebooks used to
carry: one way to define a net, one `Runner`, two execution modes.

## Decisions

- **Functions over data, not an object.** `Runner` is a namespace class of functions,
  like `NetOperations`. Run state lives in the `Net` and in a passive `RunContext` the
  caller owns, and so does the lifecycle: `run_indefinitely` is a coroutine the caller
  launches and cancels, with the caller's queue and event. The library starts only the
  thread each synchronous transition function runs on.
- **Observers get the live net by reference.** Not changing it is a contract.
  Immutable snapshots per step were rejected as the default: a copy per step costs too
  much at high firing rates, and tokens need not be serializable. A serializable
  summary is the concern of the one consumer that crosses a process boundary.
- **An observer is told every change; a net nobody observes pays nothing.** Called at
  each event, in order, on the thread that makes the change, so no step is lost; a
  renderer that wants fewer frames draws less often than it is told. Winding back
  comes from the record a net keeps when asked.
- **Input is commands on an inbox, taken by each round**, never a change from a UI
  callback, which could land in the middle of a round. A visualiser only produces
  commands, so "visualisers don't change the net" holds for controls too.
- **A command's tokens are always a list.** `Extend(place, [token])`, never a bare
  token, which settles one list-valued token against many tokens. An actual `list` is
  required, since a `str` is iterable too.
- **`strict`** on `RunContext`: drop and log malformed input by default, right for a
  live net; raise under `strict=True`, right for tests and CI.
- **A net's structure is fixed once built**: another topology is another net. So the
  lookups by name and what a change can reach are worked out once and kept.
- **Earlier wins.** Tokens are taken first in, first out, so `Extend` order is
  processing order (the prototype's last-in-first-out `pop()` was an accident).
- **Arcs that leave their tokens model parameters, toggles and guard state as
  places** you write a token to, so each is a visible node you can poke, with no
  mechanism of its own.
- **Controls stay off the net.** A control-map `{name: ControlSpec}` is kept beside
  the net, so `Net` stays pure data; the panel is keyed by node name, so it needs no
  renderer change.
- **Responsiveness has two independent axes**, often both called concurrency: where a
  transition function runs (inline or on a thread, no change to the net's semantics),
  and how many transitions are in flight (sequential or concurrent, a change to the
  semantics). A slow function needs the first; it needs the second only if the rest of
  the net must keep firing meanwhile.
- **Offload is a thread and nothing more.** A thread covers blocking I/O and native
  compute that releases the GIL (NumPy, PyTorch), which is most real work, with no
  pickling and no assumption about token types; `async` does not help CPU-bound work
  that never awaits. A function that needs a separate process brings its own pool and
  pickles only what it knows is picklable (approach A): the engine never owns a process
  pool or pickles a token, since tokens may not be picklable and the author knows the
  data. A net-level "all tokens picklable" contract for engine-managed process offload
  (approach B) is left out: free-threaded CPython may remove the need for process pools.

## Concurrent mode

`SEQUENTIAL` stays the default; `CONCURRENT` is opt-in through `RunContext.mode`.

- **Readers share, takers are alone**, and a taker passes over a token being read for
  the oldest free one, as a bag requires. Head-of-line waiting, the rule it replaced,
  let one long read of the front token stop every taker. Barring new readers from a
  token a taker waits for was rejected: it overrode the selector and made a concurrent
  run differ from one firing at a time. A taker that must not be overtaken is given a
  higher priority.
- **No lock deadlock**: a firing's tokens are chosen all at once before it launches,
  and nothing is held while a transition waits.
- **Why sequential stays the default.** Concurrent mode has no deterministic replay,
  since the order firings end in depends on the wall clock, and its drawing blurs, with
  several transitions lit at once and a firing's inputs out of their places until it
  lands (the cue is `net.in_flight`, drawn gold).
- **The limit of the guarantee.** A place's tokens, a net's parameters and its switches
  are read-only, but Python has no ownership model: a transition function, a guard, an
  observer or the program can change a token object in place, and a transition
  function can keep a reference to a token after it returns. Whoever does so takes
  responsibility for it.

## Not built yet

- `Runner.read_only(net)`, a deep read-only view for untrusted visualisers, and a
  serializing observer that projects the net to a small renderable summary at a
  process boundary. (The protocol runner serves a serializable view to other
  processes, but not as an observer.)
- Tier 2 beyond saving and restoring: force-fire, and changing a guard, the selector or
  the topology of a built net, each of which now means building a new net. An edit
  would bring a `structure_version` for bandwidth caching and a check to call after it.
- Pixel-on-node controls, once the renderer emits node coordinates.
- A holding area in the drawing showing a firing's inputs while it is in flight
  (`NetOperations.firings_in_flight` has the tokens).
- Undoing a failed firing's side effects, or an error place for it. Expected failures
  are the transition function's to catch and route to an error place by its return
  type.
- `Append(place, token)` as sugar for `Extend(place, [token])`.
- A `deque` for a place's tokens, only if profiling asks.
- Engine-managed process offload (approach B), to revisit once free-threaded CPython
  is usable.
- `examples/interactive/parcel_sorter.py` is checked headless only; its timer and
  widgets are to be confirmed in `marimo edit`.

---

# Nets inside nets

A token may hold Petri nets of its own, and a subnet place holds one net for the life
of the net around it. Decided from the Cyberpunk2020-Simulation game's proposal,
`dev-docs/NETS_AS_TOKENS.md` there, whose "As built (Python)" section records what
differs; the rules are in `rules/nets-inside-nets.md`, the wire in PROTOCOL.md §12, and
the reasons for subnet places in `../petritype-rs/dev-docs/subnet-place-concept.md`.

## Decisions

- **The token is the whole coupling.** No shared place, and no inner transition sees
  the outer net. An outer transition function reaches into the nets of the tokens its
  firing holds, at the places its arc names; a guard reads the inner marking through
  the token.
- **A net counts its own firings**, as the protocol runner's progress does (PROTOCOL.md
  §5.4), and an inner firing counts against a run's fuse and `stop_after_n_firings` as
  a launch.
- **A stepping rule per place, not per net**, `"inner_first"` by default. It replaced
  the net-wide `deep_policy` and `passive=True`, removed in 0.4.0. The transit city
  states `"outer_first"`, the order its guards were written for.
- **A transition function changes no net of its own tree** but the nets carried by
  the tokens its firing took, where its writes land with the firing. A net then changes only inside the
  program's own calls, the order of events does not depend on timing, and the drawing
  shows every way a transition reaches a net. The Rust library cannot express such a
  write.
- **Every net is encapsulated unless it declares itself exposed, and `reaches` is
  enforced**, so that the code and the drawing of a net cannot disagree: every way
  tokens enter a net from outside is a port on its drawing, and every way a transition
  function reaches into a token's net is named on its arc. Hence a top-level net is
  encapsulated too, a function writes no port of a net inside the one it holds, which
  no arc could name, and the knobs and whole-state loads of a held net stay with the
  program. `reaches` stays an upper bound, since nets arrive in tokens as the net runs.
- **An encapsulated net shields the nets inside it.** Addressing an inner net skipped
  the outer net's drawn route: in the example it was decided on, a pot put into a
  workshop's kiln through `NestedNets.subnet_scope` or an inject by path skipped
  `Yard -> Inspect and Load -> Hatch`. `exposed` is the override, chosen over a new way
  to expose an inner port because it already exists in the API, on the wire and on the
  drawing; it is coarse, and the fine way is a port on the outer net and a transition
  that carries the token in. A net keeps a note of the net and place it was last seen
  at rest in, rather than a reference to the net around, so that no net keeps the one
  around it alive.
- **The knobs of a net inside an encapsulated net stay with the program**, since a
  parameter puts no token anywhere.
- **A question changes no net**: stricter than holding a guard to an arc's `reaches`,
  and simpler, since a drawing shows a guard as a condition, with no reach to permit;
  and these functions run between binding a firing and making it. A refusal fails
  whatever asked rather than reading as "cannot fire", which would hide it.
- **Net parameters** exist because the inner nets needed them and the Rust library
  already had net-wide parameters, so a saved net and a `set_param` mean the same in
  both runtimes.
- **Templates are a process-wide registry by name**: Python has no builder to hang a
  template on, and a token restored from JSON knows its template by name alone.
- **Every copy of a net is a new net** with a new `net_id`, so a duplicate is told
  apart from its original. A copy that must share no Python objects at all is
  `NetJson.restore(NetJson.save(net))`.
- **Sink transitions fire**, depositing nothing; the transit example needed it.
- **An example runs its process on its own**, by plain stepping, never a net plus a
  script that makes it work. The transit net's first form needed `Alight`, `Depart` and
  `Arrive` fired by hand, and under plain stepping ping-ponged `Alight Depot` /
  `Board Depot` for ever; a vehicle's state is where the door tokens in its cabin are.
- **Where the transit example departs from the proposal**: built as worded, the cabin
  ping-pongs between `Go To Door` and `Sit` and never reaches "three at the door,
  announcement cleared", so passengers at the door are not re-seated and the
  announcement stands until the last passenger has alighted; and one `Go To Door`
  drawing from either of two places is two transitions.
- **A subnet's port is one place with two views, and nothing moves.** The outer net's
  maps key a port by its `Port` pair and point at the subnet's own `Place`. The Rust
  core tried moving a port's queue into the outer net for the length of a firing and
  gave it up.

## Not built yet

- A transition function that writes from a thread it starts itself is judged as the
  program is, its writes into its own tree landing at once, since its firing is known
  only in the function's own context, which such a thread does not carry.

---

# Groups

A group is a named set of places and transitions of one net that only drawings read;
the reasons, shared with the Rust library, are in
`../petritype-rs/dev-docs/subnet-place-concept.md`. It replaced the viewer's clusters
by name prefix: no character in a name has a meaning, so nothing is found by splitting
one. A net whose rules all take from and put back into one shared place cannot be split
into subnets without moving those rules into the net around them, so it stays flat and
is read by gathering its parts under names:

| | Group | Subnet place |
|---|---|---|
| What it is | a label on parts of one net | a separate net held by a place |
| Token logic | the flat net's, unchanged | its own net, its own ids and turns |
| Shared places | yes, freely | no, only ports |
| What it is for | reading a large flat net | a part that is really separate |

The build errors decided for groups cannot arise in Python: a node names one group, a
group is its name, there are no group handles to bring from another net, and an outer
net has no node for a port to put in a group. Closing a group in a drawing is the
viewer's.

---

# Token keys, queries and filters

Decided from the Cyberpunk2020-Simulation game's proposal,
`dev-docs/TOKEN_QUERYING_AND_FILTERING.md` there, whose "As built (Python)" section
records what differs. One mechanism, keys a place works out from each token, gives
queries, viewer filtering, the protocol's projections and keyed arcs.

- **No index.** The proposal asks for an index per key and value, kept in step as
  tokens move. Not built: Python's tokens are plain objects in plain lists, moved by
  the engine at several points, and a scan is cheap at this library's net sizes. Open:
  an index behind the same `Query` functions, only if profiling asks.
- **A keyed arc takes only the token it needs**, so the other tokens are never removed
  and re-added and keep their ids. It replaced take-all-and-put-back.
- **A filtered drawing says how many tokens it hides**, so a hidden token is never
  mistaken for an absent one (the proposal's rule for the Bevy viewer, applied to the
  Graphviz renderer).

---

# Input arcs that accept an empty place

A reset arc and a survey arc take or read every token of their place, zero or more.
Decided from the Cyberpunk2020-Simulation game's proposal, revised after the owner's
review; `../petritype-rs/DESIGN.md` §4.4, "Arcs on empty places", has its reasons.

- **Why.** Every other input arc holds its transition back until its place has a
  token. That is right for a token the transition works *on*, and wrong for a place it
  only needs to *look at* when something is there ("every promotion running", where
  none is a good answer), which needed an "empty twin" transition guarded on the place
  being empty, one more per such place.
- **An aggregate stays one token holding a list.** These arcs are for members that
  must be tokens of their own.
- **One mechanic per example.** The proposal's shop, which priced orders with the
  promotions running and drained them all at the close, was split into the shop and
  the traffic light, since "draining promotions" read badly.
