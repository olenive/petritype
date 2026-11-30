# The petritype net protocol

Status: **protocol version 2.** Written 2026-10-03 and amended the same day
after the first implementation (§2, §4, §5.3, §6.1, §6.3, §6.5, §11), on
2026-10-04 when the Python runner moved to two-piece firings (§6.3, §7.1), and
on 2026-10-09 for nested nets (§12) and token keys, queries and filters (§13),
with what they add to §3, §5, §6, §7, §8 and §11; those additions are the
agreed wire form of `NETS_AS_TOKENS.md` R8 and `TOKEN_QUERYING_AND_FILTERING.md`
R3 (both in `Cyberpunk2020-Simulation/dev-docs/`), written before either
runtime implemented them so that both implement the same thing. On
2026-10-12 it was amended again to close eight gaps in its wording (§2, §6,
§6.4, §7.2, §11, §12.3, §12.5, §13.3, §13.4), which both runners follow, and
on 2026-10-14 it gained two input edge kinds that accept an empty place
(§5.1, §5.2, from `../petritype-rs/dev-docs/EDGES_ON_EMPTY_PLACES.md`), with
a conformance net and a transcript for them (§11). On 2026-10-16 it gained
the controls and place styles a net declares beside it, and `press`, which
runs a control (§3, §5.1, §5.3, §6.6, §7, §11, §12.3). On 2026-11-21 it
became **version 2** (§10): the address of an inner net became a list of
steps (§12.1); a place may hold a net of its own, a subnet place, which the
net around it reaches through port places (§12.7); and each place that holds
nets has a stepping rule of its own (§12.3), which replaced the deep-step
policy of a whole net and the passive setting; with what they change in §2,
§4, §5, §6, §7, §8, §11 and §13, written before either runtime implemented
them, from `../petritype-rs/dev-docs/subnet-place-spec.md`. The same day the
Python runner came to serve subnet places, which settled four points the
text had left open (§5.1, where a topology shows `port`; §12.3, a read of
the net around a subnet while a firing of the subnet on its port is in
flight; §12.7, what counts as a change of a port place; §13.2, the shape of
a port in a filter's `places`) and fixed the conformance net `levels` (§11). Later
the same day it gained groups, a label on parts of a net that only drawings read,
carried as optional fields of the topology (§5.1, §12.7), with a conformance net
and a transcript for them (§11), written before either runtime implemented them,
from `../petritype-rs/dev-docs/group-spec.md`; the version stays 2 (§10). The
Python runner came to serve them the same day, which fixed the conformance net
`groups` (§11). On 2026-11-22 the text was corrected after a host's review,
with nothing on the wire changed: it says what each runner writes for a
firing and answers while a body runs (§6, §6.3, §6.5, §7.1, §12.3, §12.4,
§12.7), gives a relay its rules (§9), lists every difference of version 2
from version 1 (§10), and closes gaps in §5.1, §11, §12.1, §12.3, §12.6 and
§12.7. Later the same day it came to say that the Rust runner reports the
real duration of a body it runs inline, from its version 0.2.0 (§6.3,
§12.4, §12.7), and the shared transcripts came to cover failed firings, a
subnet's ports seen from outside, a subnet inside a net a token carries and
names that hold any character, each new case over a conformance net of its
own, with a failure's `error` masked (§11). Later still that day the
`heartbeat` gained two optional fields, `path` and `nested_id`, which name
the inner net a body runs in, and both runners came to write them (Python
from 0.4.1, Rust from 0.2.1); the text came to say what a host can conclude
from a heartbeat and how a net is stopped during a body the Rust runner runs
inline (§3, §6, §6.3, §7.2). On 2026-11-23, with nothing on the wire
changed, it came to say what a connection's filter is: a view a client
chooses, to be sent less, which a host cannot use to keep tokens from a
client (§9.2, §13.4); that `distinct` reads every token by design (§13.3)
and takes `places` in place of a filter (§12.7); that a filter leaves what
`get_log` returns as it is (§8, §13.4); and that both runners send the
notifications of a net a hidden token carries whole (§13.4). The same day
it took to calling the edges that leave their token in its place
non-consuming edges, where it had called them read edges (§5.1). Later that
day a keyed edge's filter gained a third kind of clause, which compares a
key of the edge's token with a key of the token the same firing gets from
another input, shown in a topology as declared and refused in a client's
filter, with a conformance net and a transcript for it (§5.1, §10, §11,
§13.2, §13.5); the version stays 2 (§10). Later still that day it gained
three input edge kinds, the read edges `read`, `read_where` and
`read_all`, which hand a body tokens to look at without taking or copying
them, with a conformance net and a transcript for them (§5.1, §6.3, §7.1,
§10, §11, §12.3, §13.5), and came to say what a reader does with a clause of
a shape it does not know (§5.1); the version stays 2 (§10). At the end of
that day every net's topology came to show `port` on its port places, a net
a token carries and the loaded net among them, where only a subnet's had;
an input edge on a place whose tokens carry nets gained `reaches?`, the
ports its body reaches in those nets, a declaration that changes nothing
about how the net runs; and the text came to say what a reader does with a
field it does not know, with a conformance net and a transcript for them
(§5.1, §10, §11, §12.2, §12.7); the version stays 2 (§10). Later still that
day a net that marks a place as a port became closed to everyone outside it,
unless its definition declares it open: from outside a closed net a token is
put, taken or replaced only at its ports, an `inject` at any other place
answers the new error code `closed_net`, and the topology of a net declared
open carries the new optional field `open`, with a conformance net and a
transcript for them (§3, §5.1, §6, §6.4, §10, §11, §12.7); the version stays
2 (§10). On 2026-11-27 an edge's `reaches` stopped being a declaration alone
in the Python library, which now holds a body to the ports its edge names;
nothing on the wire changed (§5.1, §12.7). Later that day the Python library
built stage two of the rule on closed nets: every net that does not declare
itself open is closed, a net that marks no port included, and a body may not
set the parameters of a net it holds, whatever the net marks. No field or
code is new, and the conformance nets changed for it, with twelve
transcripts re-recorded (§5.1, §6.4, §10, §11, §12.5, §12.7); the version
stays 2 (§10). Later still that day a closed net came to shield the nets
inside it in the Python library: the host's program and the runner write no
place of a net inside a closed net, a subnet of it or a net one of its tokens
carries, at any depth, unless every net around it is declared open, so an
`inject` there by `path` or `nested_id` answers `closed_net`, at a port as
anywhere else. No field or code is new, and three conformance nets were
declared open for it, with five transcripts re-recorded (§3, §5.1, §6,
§6.4, §10, §11, §12.7); the version stays 2 (§10). On 2026-11-28 the Rust
library built all three, the reach, stage two and the shield, with its
conformance nets changed to match, and the Rust runner replays all nineteen
shared transcripts (§11, §12.7). Later that day it came to promise what a
reader may rely on in the order of a topology's edges, which both runners
already wrote, with a conformance net and a transcript for it (§5.1, §10,
§11, §13.5); the version stays 2 (§10). Both runners
implement it, the Rust one (`petritype-runner`, in `../petritype-rs`) and
the Python one (`python -m petritype.runner`, `DESIGN_RUNNER.md`), and both replay the
shared transcripts of §11; the Bevy visualiser (`../petritype-bevy`) hosts
either as a net process since 2026-10-04. This file is the single source of
truth for the protocol; the other repositories link here and do not
restate the shapes:

- library side (Python): [`DESIGN_RUNNER.md`](DESIGN_RUNNER.md)
- library side (Rust): `../petritype-rs/DESIGN.md` §19
- server: `../petritype-server/dev-docs/RUNTIMES_AND_PROTOCOL.md`
- viewers: `../petritype-bevy/DESIGN.md`,
  `../petrivelte/implementation_docs/PROTOCOL_V1_FRONTEND.md`

Canonical URL: <https://github.com/olenive/petritype/blob/main/PROTOCOL.md>.

---

## 1. What it is for

A Petri net is written in one language: its transition bodies are code. The
protocol lets anything that wants to watch or drive a net do so without
knowing which language that is. It has two ends:

- A **net process** hosts one net and speaks the protocol as newline-delimited
  JSON on its stdin and stdout. The Python library ships one
  (`python -m petritype.runner`); the Rust workspace ships a library that
  turns a user's binary into one (`petritype-runner`).
- A **host** spawns a net process and talks to it. petritype-server's worker
  is a host; so is the Bevy visualiser when it runs a net process itself.
  A host may relay the same shapes onward over HTTP and server-sent events
  (§9), which is how a browser, or a remote Bevy, sees a net it did not
  spawn.

A viewer that speaks the protocol does not care which runtime is behind it.
Moving a net between languages, composing nets across languages, and WASM
are out of scope.

## 2. Conventions

- **Places and transitions are addressed by name.** Names are unique within a
  net (both libraries enforce it at build time). Names are what a user, a
  saved file and a URL know, and they survive a change of declaration order.
  A name may hold any character, and at least one (the Python library
  refuses an empty name of a place, transition, group, parameter or control
  at build since 2026-11-28), and none has a special meaning: a reference
  to something inside another thing is structured, a port place by the pair
  of its subnet place and its own name (§12.7), an inner net by a list of
  steps (§12.1).
- **Token ids are strings holding a decimal integer**, for example `"17"`.
  Within one generation of a net (§4) an id is handed out once and never
  reused, so a viewer may key animations, caches and selections by it. The
  first id of a generation is the runtime's choice (the Rust runner starts
  at `"0"`, the Python runner at `"1"`); nothing may depend on it.
  Strings rather than numbers because a JavaScript number loses precision
  above 2^53 and a Rust `TokenId` is a `u64`; the runner converts at the
  boundary. A reader must treat the id as opaque and compare it as a string;
  ordering by numeric value is allowed (ids increase) but nothing should
  depend on it. Ids are per net: a port place's tokens carry the ids of its
  subnet, which mints them (§12.7).
- **Times** are ISO 8601 strings in UTC (`"2026-10-03T09:15:02.413Z"`);
  durations are `duration_ms` as a JSON number.
- **Unknown fields are ignored and unknown notifications are skipped.** That
  is what lets a version grow without a bump (§10).
- Optional fields are marked `?` below and are omitted, never `null`, unless
  stated otherwise. That is what a runtime writes; what it reads is more
  forgiving: `null` for an optional field of a request counts as the field's
  absence, so `query {filter: null}` is `query {}` and `get_state
  {token_limit: null}` is `get_state {}` (since 2026-10-12).

## 3. Framing (net process, stdin and stdout)

One JSON object per line, UTF-8, no newline inside an object. Three kinds,
told apart by their keys:

| kind | shape | direction |
|---|---|---|
| request | `{"id": string, "method": string, "params": object}` | host to net process |
| response | `{"id": string, "result": object}` or `{"id": string, "error": {"message": string, "code": string}}` | net process to host |
| notification | `{"method": string, "params": object}` | net process to host |

- The request `id` is chosen by the host and echoed in the response. Requests
  are answered in the order they arrive unless stated otherwise.
- **Every notification caused by a request is written before that request's
  response.** A host that applies notifications as they come therefore holds
  the effect of a `step` before it reads the `step` result.
- **stdout belongs to the protocol.** User code in transition bodies prints;
  the net process sends that to stderr (the Python runner swaps `sys.stdout`
  for `sys.stderr` at start; the Rust runner moves file descriptor 1). A host
  treats stderr as free text, logs it, and may relay each line to viewers as
  a `subprocess_output` event (§9). The net process never emits
  `subprocess_output` itself.
- Lines may be long (a full marking page); a host must accept lines of at
  least 16 MiB. Paged reads (§6) keep single responses well below that.
- A request line is capped (since 2026-11-28 in the Python runner): 4 MiB
  without its newline by default, another size where the runner's other
  settings are (`PETRITYPE_RUNNER_MAX_LINE_BYTES`). A longer line is
  discarded up to its newline without being read, answered with
  `invalid_params` and the `id` `""`, since none could be read, as a line that
  is not JSON is, and the process goes on serving the lines after it.
- When stdin reaches end of file the net process exits; §6.3 says when,
  for a process that is running a body.

### Error codes

`error.code` is one of a closed set, so a host can map it to an HTTP status
without parsing `message`:

| code | meaning |
|---|---|
| `unknown_method` | no such method |
| `invalid_params` | params missing or of the wrong shape |
| `not_loaded` | the method needs a loaded net |
| `unknown_net` | `load` named a net this process does not carry, or a `path` or `nested_id` (§12.1) names no live inner net |
| `load_failed` | the factory raised or the net did not build |
| `unknown_place`, `unknown_transition`, `unknown_token` | a name or id that does not exist now |
| `unknown_control` | `press` named a control the net does not declare (§6.6) |
| `not_serializable` | the place has no JSON form, so a token cannot be injected or shown as JSON |
| `invalid_token` | the JSON did not decode to the place's type |
| `closed_net` | `inject` named a place of a closed net that is not one of its ports, a port pair of one of its subnet places included (§12.7, since 2026-11-23); since 2026-11-27 in the Python library and 2026-11-28 in the Rust one, also any place of a net inside a closed net, its ports included (§12.7) |
| `unsupported` | this runtime cannot do this (for example `set_param` on a net that declares no parameters by name) |
| `internal` | anything else; `message` says what |

An error's `message`, and the text of a `failed`, a log entry and an
`execution_stopped`, are for people. Where they name a net they name it as a
request addresses it (since 2026-11-30): the loaded net by the name `load`
gave it (`net 'controls'`), an inner net by its template and nested id
(`net 'Cabin' (nested_id 17)`) or by its nested id alone
(`the net with nested_id 17`), and a net that is not loaded, one a factory
built say, by its template (`net 'Cabin' (not loaded)`) or as
`a net that is not loaded`.

A host that meets a code it does not know treats the response as a failed
request with that code, keeping the code as written and reading the rest of
the response, as it treats any error, and may map the code as it maps
`internal` (stated since 2026-11-23, when `closed_net` came). The Rust
runner's `protocol` types keep such a code as `ErrorCode::Other` from
0.3.0; a client built on 0.2.x fails to read the response.

## 4. Identity over time: generations and versions

- **`generation`** (integer) counts loads and resets of the net in this
  process, starting at 1 on the first `load`. Token ids are unique within a
  generation. A reset rebuilds the net from its factory, and a Rust net
  rebuilt from its builder numbers its tokens from the start again; rather
  than ask every runtime to offset its ids, the protocol says so out loud. A
  viewer that sees the generation change drops every token it holds and
  refetches state.
- **`marking_version`** (integer) never decreases during the life of a net
  process. It rises by **exactly one** for each state notification (§7.1)
  and is stamped on it, so a viewer holding version *v* expects the next
  state notification at *v + 1*; anything else is a gap and the viewer
  refetches `get_state`. Every response that reads state says which version
  it reflects. Requests that change nothing do not move it. `load` and
  `reset` do not reset it: the `reloaded` notification (§7.2) carries the
  current value and always means "refetch". A firing moves it once per
  state notification, so by one where a runtime reports `fired` and by two
  where it reports `launched` then `distributed` (§6.3); nothing may
  compare version numbers across runtimes. A port place is in the markings
  of two nets, its subnet and the net around it, so a change of it raises
  both nets' versions by one and is told by one notification that carries
  both new values (§12.7).
- **`running`** (boolean) says whether the net process is executing on its
  own (after `start`, until `stop` or quiescence).

## 5. The state shape

`get_state` returns:

```json
{
  "protocol_version": 2,
  "runtime": "python",
  "net": "parcel-distribution",
  "generation": 1,
  "marking_version": 42,
  "running": false,
  "topology": {
    "places": [{"name": "Receiving", "type_name": "Parcel", "serializable": true}],
    "transitions": [{"name": "Sort", "detail": {"signature": "(parcel: Parcel) -> Sorted"}}],
    "edges": [
      {"place": "Receiving", "transition": "Sort", "direction": "in", "kind": "take"},
      {"place": "Sorting", "transition": "Sort", "direction": "out", "slot": 0}
    ],
    "hints": {"positions": {"Receiving": {"x": 0, "y": 0}}}
  },
  "transitions": {
    "Sort": {"enabled": true, "fireable": true, "in_flight": false, "priority": 0.0}
  },
  "marking": {
    "places": {
      "Receiving": {"count": 8, "tokens": [{"id": "1", "label": "Parcel(id=1, ...)", "color": "#d94f4f"}]}
    }
  },
  "progress": {
    "step_count": 0, "last_fired": null, "fired_counts": {}, "last_progress_at": null
  }
}
```

### 5.1 Topology

Changes only on `load` and `reset` (a new generation), so a viewer fetches it
once per generation and lays it out.

- `places[]`: `name`; `type_name`, the runtime's own spelling of the token
  type, for display only; `serializable`, present on every place but a
  subnet place (which holds no tokens), whether tokens of this place have a
  JSON form (decides whether `inject` and `get_token` with `kind: "json"` can
  work); `nested?`, `true` when tokens of this place may hold nets of their
  own (§12); `stepping?`, present exactly on a place that holds nets (a
  nested place or a subnet place), the rule by which deep stepping fires the
  nets in it, one of `"inner_first"`, `"take_turns"`, `"outer_first"` and
  `"passive"` (§12.3); `port?`, `true` on a place that the net's definition
  marks as a port (§12.7), which makes the net closed unless it declares
  itself open (`open?`, below; since 2026-11-27 in the Python library and
  2026-11-28 in the Rust one, a net not declared open is closed whether or
  not it marks a port, and its ports are where it takes tokens from
  outside), in the net's own topology,
  whichever net it is: a subnet, whose ports the net around it reaches by
  its edges, a net a token carries, whose ports an outer edge may name in
  `reaches` (below), or the loaded net (since 2026-11-23; until then only
  a subnet's topology showed `port`, and a net that was no subnet showed
  none, whatever its definition marked). A place whose tokens carry nets declares no ports of its own: the
  nets arrive in tokens as the net runs and may differ, so each token's net
  shows its own ports when it is read by `path` or `nested_id` (§12.3), and
  an edge's `reaches` is the outer net's statement of what it reaches;
  `key_names?`, the names of the keys
  the place derives from its tokens, in declaration order, present only when
  the place declares keys (§13.1); `style?`, how a viewer draws the place,
  present only when the net declares one (since 2026-10-16). The one style so
  far is `{"fill": "token"}`, a rule the viewer evaluates: while the place
  holds exactly one token and that token has a `color` (§5.3), the place is
  filled with that colour; a firing's input or output highlight wins while it
  lasts; otherwise the theme's fill. No notification carries a style: the
  viewer already has the token's colour. `group?`, the name of the group the
  place is in, present only when it is in one (`groups?`, below; since
  2026-11-21). A subnet place, which holds a net of its own and no tokens, is
  `{name, type_name, subnet: true, ports, stepping, group?}`, with its port
  places listed in `ports` (§12.7).
- `transitions[]`: `name`; `detail?`, a free object of runtime-specific
  introspection (Python: `function_name`, `signature`, `docstring`; Rust:
  `params`, the parameter type names, and `detachable`). A viewer may show
  `detail`; it must not depend on any key in it. `group?`, the name of the
  group the transition is in, present only when it is in one (since
  2026-11-21).
- `edges[]`: `place`, `port?` (one of the place's ports, when `place` is a
  subnet place, §12.7), `transition`, `direction` (`"in"` place to transition,
  `"out"` transition to place); `kind?` for input edges, one of `"take"`,
  `"take_all"`, `"snapshot"`, `"mutate"`, `"take_where"`, `"mutate_where"`,
  `"drain"`, `"survey"`, `"read"`, `"read_where"`, `"read_all"` (a reader
  that meets another value draws a plain edge), `take_where`,
  `mutate_where` and `read_where` carrying `filter` (§13.5), whose clauses
  may compare with the token the same firing gets from another input of the
  transition (since 2026-11-23, §13.2); `slot?`
  for output edges of a transition with more than one output; `reaches?`
  (since 2026-11-23) for an input edge, of any kind, on a place whose tokens
  carry nets (a nested place, or a port of a subnet place that is nested
  itself): the names of the ports its body reaches in those tokens' nets, in
  the order the edge declares them, present only when it names one, such as
  `{"place": "Field", "transition": "Hand Over", "direction": "in", "kind":
  "mutate", "reaches": ["Orders In"]}`. `reaches` changes nothing on
  the wire, and neither runner checks, when the net is built or when the
  edge fires, that a token's net has the ports it names. Until 2026-11-27
  in the Python library and 2026-11-28 in the Rust one it was a declaration
  alone: which places of that net a body may write was the rule on closed
  nets, whatever `reaches` named (§12.7). Since then both hold a body to it:
  a body that holds a closed net writes only the ports its edge names, and a
  put or a take at any other port fails the firing, told as any failed
  firing is (`failed`, §7.1). The conformance nets name every port their
  bodies write, so the check alone changed none of their transcripts (stage
  two of the rule on closed nets, later on 2026-11-27, gave `transit`'s
  cabins ports and its edges `reaches`, §11, §12.7). A
  reader may write the names on the edge. An output edge
  has no `reaches`. A `drain` edge
  takes every token of its place, oldest first, zero or more: unlike the
  kinds before it, it does not hold its transition back while the place is
  empty, and `consumed` may list nothing from it (since 2026-10-14). A
  `survey` edge hands the body a copy of every token of its place, zero or
  more, consuming none, and likewise never holds its transition back (since
  2026-10-14). The **read edges** hand the body tokens to look at where they
  lie (since 2026-11-23): a `read` edge the front token of its place, a
  `read_where` edge the oldest token its filter keeps (§13.5), and a
  `read_all` edge every token, oldest first, zero or more. Nothing is taken
  and nothing is copied, no id changes, no notification tells of the tokens
  read, and `consumed` names none of them, so a token that carries a net
  keeps its net and that net its nested id. A `read` or `read_where` edge
  holds its transition back while its place has no such token; a `read_all`
  edge never does. A place a read edge reads is read by no other input edge
  of the same transition. A body leaves what it reads as it is: the Rust
  core lends the tokens read-only, and in Python that is the net author's
  promise, which the library cannot enforce.
  Non-consuming edges, the edges that leave their token in its place
  (`snapshot`, `survey`, `mutate`, `mutate_where`, `read`, `read_where`,
  `read_all`), are listed: they move no tokens but they are part of the net
  (this text called the first four read edges until 2026-11-23, when the
  name passed to the last three). A reader keys an edge by its endpoints:
  its place, its port if it has one, its transition and its direction. A
  transition may read one place through several consuming edges (`take`,
  `take_where`), each taking a token of its own (the Python library always;
  the Rust library since 2026-11-28, which refused it until then), so two
  entries of `edges[]` may share their endpoints, and two plain takes are the
  same on the wire: a reader draws one arrow for each entry and tells them
  apart by their position among the entries that share those endpoints.
  **The order of `edges[]`** (promised since 2026-11-28; until then this
  text called it not significant) is the same on every read of one net, after
  a `reset` and in another process that builds the net from the same
  definition. A transition's consuming entries (`take`, `take_where`,
  `take_all`, `drain`) stand in the order in which `launched.consumed`, and
  `fired`'s and `failed`'s, name the tokens they took, each entry's in turn
  (§13.5), so where entries that each take one token share a place, the
  `k`th of them took the `k`th token the firing consumed from it. That is
  all the order promises. The rest differs between the runners: the Python
  runner writes every transition's consuming entries first, then the other
  input entries by kind, then the outputs; the Rust runner writes each
  transition's entries as declared, then its outputs.
- **What a reader does with what it does not know** (since 2026-11-23). A
  reader that meets an edge whose `kind` it does not know keeps the edge,
  draws it as a plain edge and reads the rest of the topology. A reader that
  meets a clause of a shape it does not know in an edge's `filter` keeps the
  edge and its `kind`, keeps the clause as it came or leaves it out, and
  reads the rest of the topology. A reader that meets a field it does not
  know on an edge, a place, a transition, a control or the topology itself
  (`reaches` is one for an older reader) keeps the object, keeps the field as
  it came or leaves it out, and reads the rest of the topology. A reader
  never refuses a topology for a kind, a clause or a field. The Python
  runner's wire types (`petritype.runner.protocol`) read a topology this way
  from 0.5.0, keeping a field they do not know as it came,
  and the Rust runner crate's protocol types from 0.3.0;
  the types of those earlier versions refuse a whole topology that holds an
  edge kind they do not know, and the Rust ones a clause they do not know as
  well. With a field they do not know the two differ: the Python wire types
  up to and including 0.4.1 refuse a whole topology that holds one,
  `reaches` included, while the Rust ones have always ignored such a
  field, so those of 0.2.x read the rest of the topology and drop
  `reaches`, and from 0.3.0 they keep it (§10).
- `open?`: `true` when the net's definition declares it open, absent
  otherwise (since 2026-11-23). A net that marks at least one place as a port
  (`port?`, above) and does not declare itself open is **closed**: from
  outside it, a body of the net around it, the host's program or the runner's
  requests, a token is put, taken or replaced only at its ports (§12.7). A net
  declared open lets anyone outside write to any of its places, ports or not.
  Until stage two of the rule a net that marked no port was open whether or
  not it said so, and a reader knew a net was closed when its topology showed
  a `port` and no `open` (§12.7). Stage two came to the Python library on
  2026-11-27 and to the Rust library on 2026-11-28: a net is closed unless
  its topology shows `open`, a net that marks no port taking no token from
  outside at all, so a reader knows a net is open by `open` alone.
  Each net's own topology carries its own `open`: a net a token carries or
  a subnet shows its own when it is read by `path` or `nested_id` (§12.3),
  and the topology of the net around it says nothing of it. Since
  2026-11-27 in the Python library and 2026-11-28 in the Rust one, a closed
  net also shields the nets inside it from the host's program and the
  runner (§12.7), so a reader who
  wants to know whether they may write a net inside others reads the `open`
  of every net around it as well, from the loaded net down: they may only
  when each of those shows `open` and the net's own rule lets the write
  land. A body of the net around is not affected.
- `hints?`: `{"positions": {name: {"x": number, "y": number}}}`. Position
  hints an author or a runtime may supply. **Layout belongs to the viewer**: a
  viewer may honour hints (pinning those nodes) and must work without them.
  No runtime is required to compute a layout.
- `groups?`: the names of the net's groups, in the order its definition
  declares them, absent when it declares none (since 2026-11-21). A listed
  group may have no member, and what the order is depends on the library
  that defines the net: the Rust core declares each group on its own and
  lists every declared group in declaration order, an empty one included; the
  Python library has a group only from its first mention by a node, reading
  the places in declaration order (subnet places among them) and then the
  transitions, so each group it lists has a member. A group is
  a named set of places and transitions of one net, set in the net's
  definition, that only drawings read. It has no effect on how the net runs:
  firing, stepping, token ids, saving and every notification are those of
  the same net with no groups. A place, a subnet place or a transition is in
  at most one group, named by its `group?`, and may be in none; a group holds
  no group; a group's name is unique among its net's groups and may hold any
  character, and a node keeps its own name whatever group it is in. A viewer
  may draw groups, as a frame around each group's members or as one box that
  stands for them, and may ignore them. Since 2026-11-28 the Graphviz drawings
  of both libraries draw such a frame dotted, where it was dashed, and the
  places of a net declared open (`open?`, above) dashed, its ports apart, so
  that the two are not confused; a port (`port?`, above) they draw with one
  dotted ring, where it had a second ring, in an open net as in a closed one,
  so that nothing that is not a nested net looks nested. Each net's own
  topology carries its own groups: an inner net read by `path` or
  `nested_id` (§12.3), a subnet
  or a net a token carries, shows the groups its own definition declares,
  and the topology of the net around it shows none of them. A port listed in
  a subnet place's `ports` carries no `group`, since any group it is in is
  its subnet's (§12.7). Nothing else names a group: no request, no
  notification, no marking entry and no log entry.
- `controls?`: the controls the net declares, in declaration order, absent
  when it declares none (since 2026-10-16). A net declares as data the
  buttons it wants; a viewer renders them with widgets it already has, never
  naming a net, and a press runs the control in the runtime that owns the
  net, with code written beside the net (`press`, §6.6). A control is
  `{name, label, kind, node?, action?, config?}`:
  - `name` is unique within the net and is what `press` names; `label` is
    shown.
  - `kind` is the widget, one of `"button"`, `"toggle"`, `"slider"`,
    `"select"`, `"text"`, and fixes the value a press carries: a `button`
    none; a `toggle` a boolean; a `slider` a number within `config.start`
    and `config.stop` (in steps of `config.step`); a `select` one of
    `config.options` (strings); a `text` a string.
  - `config?` is `{value?, options?, start?, stop?, step?, placeholder?}` by
    kind, absent when empty: `value` is the initial value of a kind that has
    one (`toggle`, `slider`, `select`) and absent for the others;
    `placeholder` is a `text`'s hint shown while it is empty. Other keys are a
    runtime's own (a notebook's button `kind`), and a viewer ignores them.
  - `node?` names the place or transition the control acts on, by its name
    in the net; a port place is named only by a pair (§12.7), so a control's
    node is one of the net's own places or transitions. It is for the
    viewer, which may light the node while the control is hovered.
  - `action?` says what kind of thing a press does, for the viewer's lighting
    rule only: `"fire"` is lit while `node` is fireable; `"enable"` is a
    toggle whose state is `node`'s `enabled` switch; `"inject"`, and a control
    without an action, is always lit. A viewer never executes an action.
- `assets?` is reserved for a second round: a table of images a net declares
  once, which a token's `image?` names (§5.3).

### 5.2 Transition state

`transitions` maps each name to:

- `enabled`: the on/off switch set by `enable` and `disable`. Not whether the
  transition can fire now.
- `fireable`: enabled, not in flight, every input place non-empty (but one
  read through a `drain` or `survey` edge, §5.1), guard passes. Both
  libraries use this vocabulary: "fireable" for can-fire-now, "enabled" for
  the switch. petritype-server's engine still says "enabled" for fireable
  until it moves to the library runner.
- `in_flight`: its body is running.
- `priority?`: the current score the default selector would use, if the
  runtime can compute it cheaply and safely; omitted if computing it raised,
  and for a score that is NaN or an infinity, which JSON cannot carry (both
  runners since 2026-11-28; the Rust runner sent `0.0` and `null` until
  then). A NaN score is an error for whatever asks the net to choose: a
  `step` that meets one is answered `internal` and nothing fires.

Kept apart from the topology because it changes on every firing.

### 5.3 Marking

`marking.places` maps each place name to `count` (the true number of tokens)
and `tokens`, the oldest tokens first, **capped** (default 200 per place;
`get_state {token_limit}` changes it, `get_place_tokens` pages the rest). A
viewer reads sizes from `count`, never from `tokens.length`. Under a
connection filter (§13.4) a place also reports `matching`, the number of its
tokens the filter lets through, and `tokens` holds only those. A subnet
place maps to `{subnet, ports}` instead: its subnet's entry, and each port's
`count` and `tokens` as a place has them (§12.7).

A token is `{id, label, color?, type_name?, keys?, nets?}`:

- `label`: short display text chosen by the runtime, at most 1000
  characters counted as Unicode scalar values, *including* any truncation
  marker the runtime appends (both runners append `...`, so a cut label is
  997 characters of text plus the marker). Python: the pydantic JSON dump
  or `repr` (since 2026-11-27 `repr` also for a model that holds a NaN or
  an infinity, which the dump would show as `null`); Rust: the place's
  `Debug`. The full value is `get_token` (§6.5).
- `color?`: a CSS hex colour (`"#rrggbb"`), when the runtime has one for this
  token (Python: a `.color` attribute; Rust: the style its place is declared
  with, since 2026-10-16).
- `type_name?`: only when it differs from the place's `type_name` (a Python
  place may hold subclasses).
- `keys?`: `{name: value}`, the token's keys, only when its place declares
  keys (§13.1).
- `nets?`: `[{name, nested_id, path, template?, count}]`, the nets the token
  holds, only when it holds some (§12.2).
- `glyph?` is reserved for a second round: one grapheme the viewer draws on
  the token, a field of token entries and `added`.
- `image?` is reserved likewise: the name of an image in `topology.assets?`
  (§5.1) that the viewer draws for the token, a field of token entries and
  `added`; how `produced` carries it and `glyph` is decided when they are
  built.

### 5.4 Progress

`step_count` (completed firings since load or reset), `last_fired` (name or
`null`), `fired_counts` (name to count), `last_progress_at` (time of the last
completed firing, or `null`). Kept by the runner where the core does not keep
it. Progress is per net: a net's progress counts the firings of its own
transitions and names them by their own names, and a firing in an inner net
is counted in that net's progress, read by addressing it (§12.3). A firing
that fails counts in none of the four.

## 6. Methods

| method | params | result | notes |
|---|---|---|---|
| `describe` | `{}` | Describe (§6.1) | allowed before `load` |
| `load` | `{net, params?}` | `{status: "loaded", generation, marking_version}` | emits `load_progress`; `reloaded` |
| `get_state` | `{token_limit?, path?, nested_id?}` | State (§5), plus `path`, `nested_id`, `template?` for an inner net | answered while a body runs, as §6.3 says |
| `get_place_tokens` | `{place, port?, offset?, limit?, path?, nested_id?}` | `{place, port?, marking_version, count, matching?, offset, limit, tokens, has_more, path?, nested_id?}` | `limit` clamped to 1..1000, default 200 |
| `get_token` | `{id, path?, nested_id?}` | `{id, place, type_name, kind: "json", value, path?, nested_id?, nets?}` or `{..., kind: "text", text, ...}` | live tokens only |
| `step` | `{}` | `{fired: bool, transition?, failed?, path?, nested_id?, marking_version, running}` | one firing, sequential semantics (§6.3); `path` when it was in an inner net (§12.3) |
| `start` | `{}` | `{status: "started", marking_version, running}` | |
| `stop` | `{}` | `{status: "stopped", marking_version, running}` | lets the body in flight finish, and the net fires nothing more on its own; a Rust process answers it once a body it runs inline lands (§6.3) |
| `reset` | `{}` | `{status: "reset", generation, marking_version}` | same factory, same params |
| `inject` | `{place, port?, token, path?, nested_id?}` | `{status: "injected", id, marking_version, path?, nested_id?}` | emits `added`; `port` for a port place (§12.7); `path` and `nested_id` for an inner net (§12.3); `closed_net` at a place of a closed net that is not one of its ports, and since 2026-11-27 in the Python library and 2026-11-28 in the Rust one at any place of a net inside a closed net (§6.4) |
| `enable` / `disable` | `{transition}` | `{marking_version}` | emits `toggled` if it changed |
| `set_param` | `{param, value, transition?}` | `{marking_version}` | optional; `unsupported` otherwise |
| `press` | `{control, value?}` | `{status: "pressed" \| "nothing", reason?, marking_version}` | runs a control the net declares (§6.6); emits the events of whatever it did |
| `get_log` | `{after?, limit?, path?, nested_id?}` | `{entries}` (§8) | |
| `query` | `{filter?, token_limit?, path?, nested_id?}` | `{marking_version, count, matches}` (§13.3) | answered while a body runs, as §6.3 says |
| `distinct` | `{key, places?, path?, nested_id?}` | `{marking_version, key, values}` (§13.3) | |
| `set_filter` | `{filter?, path?, nested_id?}` | `{marking_version}` | the connection's projection (§13.4) |
| `shutdown` | `{}` | `{status: "ok"}` | then the process exits, abandoning a body still running; a Rust process answers it once a body it runs inline lands (§6.3) |

`path` and `nested_id` name an inner net (§12.1); a method that takes them
acts on that net instead of the outer one. Without either, a method acts on
the outer net, as before. `port` beside `place` names a port place of the
subnet place `place` (§12.7).

### 6.1 `describe`

```json
{
  "protocol_version": 2,
  "runtime": "rust",
  "runtime_version": "0.2.0",
  "nets": [
    {
      "name": "parcel-distribution",
      "description": "Sort and dispatch parcels",
      "mode": "manual",
      "params": [{"name": "trucks", "type_name": "u32", "required": false, "default": 2}]
    }
  ]
}
```

- `nets[].mode?` and `schedule?` are the hosting hints Python's
  `@petri_net(mode=..., schedule=...)` already declares (`"manual"`,
  `"24/7"`, `"batch"`, `"cron"`). A host that schedules uses them; a viewer
  ignores them. Like every optional field they are omitted when absent,
  never `null` (§2); `description?` likewise.
- `params[].default?` is a JSON value, present only when the default has
  one.
- A net process may also answer `describe` without a stdin session: a Rust
  runner binary prints the same object as one line for `--describe` and
  exits; the Python runner does the same for
  `python -m petritype.runner --describe --module <module> ...`. This is how
  a build step discovers what a binary carries.

### 6.2 `load`

`{net, params}` names a net from `describe` and its factory parameters as a
JSON object. The Python runner also accepts the version 0 form
`{module, function, factory_params}`, so a host can move to the runner
before it moves to `describe`.

### 6.3 Execution

- `step` drains pending input, then fires at most one transition, chosen by
  the net's own selector, or, where places hold nets, by one deep step
  (§12.3). `fired: false` with no `transition` means nothing was
  fireable. `fired: true` with `transition` means a transition was
  chosen and its firing landed, successfully or not: when the body failed
  the response also carries `failed: true`, and follows the `failed`
  notification. Its response is written when the firing is complete (after
  `fired`, `distributed` or `failed`), so a caller waiting on `step` waits
  for the body. `step` is the one request answered out of order (with a
  `press` that fires, §6.6): `get_state`, `get_place_tokens`, `get_token`,
  `get_log`, `query`, `distinct` and `stop` that arrive while its body runs
  off the request thread (below) are answered before it.
- `start` runs on the net process's own clock until `stop`. A net whose
  `mode` is `"24/7"` idles when nothing is fireable (emitting `idle` once
  per idle spell) and keeps polling; any other net stops at quiescence and
  emits `execution_stopped {reason: "no_fireable_transitions"}` (version 0 spelt
  this `no_enabled_transitions`; the server's translation maps it).
- The runtime picks its driver. Both fire one transition at a time, and
  neither starts a firing while another is in flight. The Python runner
  runs every body off its request thread and reports `launched` then
  `distributed` (since 2026-10-04), with the body's real `duration_ms`. The
  Rust runner does the same for an outer body it can detach, and runs every
  other body inside the request or tick that fires it, reporting the firing
  in one piece: an outer body it cannot detach (one with a `mutate` or
  `mutate_where` edge, or, since 2026-11-23, a `read`, `read_where` or
  `read_all` edge, whose tokens it lends where they lie) as its `mutated`
  lines, if it has any, then one `fired`, and a firing inside an inner net
  as one `nested` around `fired` (§12.4). Both of these
  carry the body's real `duration_ms`, which Rust builds before 0.2.0 wrote
  as 0.0; a firing whose body the runner did not run itself, one made by a
  host program's own code or by a body inside the nets of its tokens, is
  still written with 0.0. Such a firing that fails is its `failed` with no
  `launched` before it. The same firing therefore moves a net's
  version by two in one runner and by one in the other (§4), and a host
  and a viewer accept both shapes (until 2026-11-22 this text said that
  neither current runner wrote `fired`).
- **Reads while a body runs.** While a body runs off the request thread,
  `get_state`, `get_place_tokens`, `get_token`, `get_log`, `query`,
  `distinct` and `stop` are answered at once, a read from the marking as
  the firing's `launched` left it, except the reads that §6.5 and §12.3
  hold for the landing, and so are `describe` and `shutdown`; every other
  request waits for the landing. While a body runs inside the request or
  tick that fires it, an inline body, which only the Rust runner runs, that
  runner reads no request until the body lands: every request, reads,
  `stop` and `shutdown` included, is answered after it. A host that talks
  to a Rust process therefore lets a read wait for as long as such a body
  runs (since 2026-11-22; until then this text said that reads were
  answered while any body ran).
- **What a heartbeat tells a host.** The `heartbeat` (§7.2) names the body
  that runs and when it started, and, for a body in an inner net, that
  net's `path` and `nested_id`. The Python runner names every body it runs,
  and from its version 0.4.1 gives the net of one in an inner net; before,
  it named such a body without its net. The Rust runner names a body it
  detaches and an outer body with a mutate or a read edge, which it runs
  inline, and
  from its version 0.2.1 a body in an inner net too, with `path` and
  `nested_id`; earlier Rust builds named no body while an inner one ran.
  So a heartbeat that names a body means the process is busy in that body
  since `step_started_at`, however long a read has waited, and a process
  whose heartbeats name no body while it answers nothing is the one to
  suspect. No heartbeat can tell a long body from one that never returns.
  Two kinds of firing are named by no heartbeat: one that a control's
  `press` makes in a Rust process, and, in either runner, one that a body
  makes inside the nets of its own tokens, for which the heartbeat names
  the body that runs, the enclosing one (stated since 2026-11-22; until
  then this text said only that a Rust heartbeat named no inner body).
- **Stopping a net during an inline body.** A `stop` or `shutdown` sent
  while a Rust process runs an inline body is read when that body lands.
  From Rust 0.2.1 such a `stop` is answered when that one body lands, and
  the net fires nothing more before the answer; before 0.2.1 a running net
  could start further firings before it answered. A host that must stop
  such a net sooner ends the process. Closing the process's input (§3)
  ends a Python process at once, abandoning the body that runs, and a Rust
  process when the inline body lands (stated since 2026-11-22).
- A failing body emits `failed`; whether execution goes on is the runtime's
  policy and is reported by `execution_stopped` when it stops, with
  `reason: "transition_failed"` and the failure's `error_type` and `message`
  (both runners stop).
- When places hold nets, the nets of their tokens or a subnet, "one firing"
  may be a firing inside one of them: `step` and each firing of a running
  net make one deep step of the outer net, which tries the nets in each such
  place before the outer net's own choice, in turn with it, or after it, as
  that place's stepping rule says (inner first unless the net's definition
  gives the place another rule, §12.3). `no_fireable_transitions` means
  that nothing is fireable in the outer net or in any net that deep
  stepping reaches.

### 6.4 Input

- `inject {place, token}` decodes `token` (plain JSON) into the place's type
  and appends it. Rust decodes with the place's `from_json`, which needs a
  place marked `serializable` (`not_serializable` otherwise); Python with
  pydantic in strict JSON mode for models and exact JSON types for scalars.
  **Decoding is strict in both runtimes**, with JSON's own types as the
  rule: a number spelt as a string, a string given as a number, a float for
  an integer, or a boolean for a number is `invalid_token`; an integer for a
  float field and an ISO 8601 string for a date-time are accepted, since
  JSON has no other way to carry them. Parameter values (`load`,
  `set_param`) follow the same rule, answering `invalid_params`. The shared
  transcripts check it. A port place takes `inject {place, port, token}` on
  the net around its subnet, or `inject {place, token}` addressed to the
  subnet (§12.7); whether either lands is the rule on closed nets, below.
- `inject` comes from outside every net (since 2026-11-23, §12.7). Into a
  closed net, the loaded net or an inner net addressed by `path` or
  `nested_id`, it lands only at one of the net's ports; at any other place,
  and at a port pair of one of its subnet places, which is never one of its
  own ports, it answers `closed_net`, and nothing is added or told. Into an
  open net it lands at any place, and until stage two a net that marked no
  port was open. Since 2026-11-27 in the Python library and 2026-11-28 in the Rust one, a
  net that marks no port is closed unless it declares itself open, so an
  `inject` into it answers `closed_net` wherever it is addressed (§12.7,
  stage two). Since later on 2026-11-27 in the Python library, and since
  2026-11-28 in the Rust one, an `inject` addressed by `path` or `nested_id`
  to a net inside a closed net, at any depth, is refused as well: a closed
  net shields the nets inside it (§12.7), so the `inject` answers
  `closed_net` at a port as at any other place, an open net's places
  included, and nothing is added or told. Into a net all of whose
  surrounding nets, up to the loaded net, are declared open, it is judged by
  the net's own rule, as above. A client that does not know `closed_net`
  treats the answer as a failed request (§3). A control's `press` is the net's
  own, and what it does lands at any place of its net (§6.6).
- A parameter value decodes by its declared type: Rust's by the type
  registered for the parameter's wire name, Python's by the annotation of the
  factory parameter of that name, or, for one the factory does not annotate,
  by the JSON type of its current value. So a parameter declared
  `destination: str | None = None` takes a string or `null` in either order
  and refuses a number, and an override can be cleared over the wire (since
  2026-10-12).
- `enable` and `disable` set the switch. Both libraries have it.
- `set_param` is optional. With `transition`, Python sets one keyword
  argument of that transition; without, both runtimes set a net-wide
  parameter by its declared name (Rust ignores `transition`; Python's net
  parameters are `ExecutableGraph.params`, since 2026-10-09). A runtime
  that cannot answers `unsupported`. A name the net does not declare is
  `invalid_params`, never `unsupported` and never an `unknown_*` code.

### 6.5 Reading one token

`get_token {id}` answers `kind: "json"` with `value` exactly when the
token's place is `serializable` (§5.1), and `kind: "text"` with `text`
otherwise. `text` is the runtime's full rendering of the token (Python:
`repr`; Rust: `Debug`), never truncated: `label` (§5.3) is the short form,
this is the long one. A host that wants JSON for a place that has none gets
`kind: "text"`, not an error; `not_serializable` is for `inject`. A token
that holds a NaN or an infinity has no JSON form either, in a serializable
place too: `get_token` answers `kind: "text"` for it, a `query` match leaves
out `json`, and a save refuses it (the Python runner since 2026-11-27, the
Rust runner since 2026-11-28, which sent `null` for the number until then).

While a body runs off the request thread (§6.3), `get_token` is answered at
once from the marking as the firing's `launched` left it: a token the
firing took is in no place, and is `unknown_token`. In the Python runner,
which runs every body so, a `get_token` waits for the landing in two cases
(stated here since 2026-11-22): a token the body was handed through a mutate
edge, whose full value is what the body may be changing; and, while a body
in an inner net runs, a token that holds that net, at any level up to the
outer net, whose rendering the body is changing (§12.3). The Rust runner
runs both kinds of body inside the request or tick that fires them, and
answers nothing until they land (§6.3).

### 6.6 Pressing a control

`press {control, value?}` runs one of the controls the net declares
(`topology.controls`, §5.1), since 2026-10-16. The runtime that owns the net
executes it with the code written beside the net; the viewer names the control
and carries the value, nothing more.

- `control` names the control; a name the net does not declare is
  `unknown_control`.
- `value` must match the control's `kind`: absent for a `button` (a `null`
  counts as absent, §2); a boolean for a `toggle`; a number for a `slider`,
  within `config.start` and `config.stop`; one of `config.options` for a
  `select`; a string for a `text`. Anything else, an option not listed and a
  number out of range included, is `invalid_params`, and nothing runs.
- The answer is `status: "pressed"` when the control applied something, and
  `"nothing"` with a `reason` when it chose not to: it gave nothing to do, or
  a `fire` control found its transition not fireable (`"Change is not
  fireable"`). A control whose code raises is `internal`.
- A control that fires a transition fires it as `step` does (§6.3), the
  transition chosen by the control rather than by the net's selector: its
  `launched` and `distributed` (or `failed`), progress and `fireable` follow,
  and the answer is written when the firing is complete. Any other control's
  effects are the events of the change it made, as for `inject`, `enable` or
  `set_param`.
- Controls belong to the outer net: `press` acts on the outer net only, and a
  `path` or `nested_id` is `invalid_params` (§12.3).
- A control is the net's own, so what a press does is done from inside the
  net: a control that injects into a place of a closed net that is not one
  of its ports lands, where an `inject` would answer `closed_net` (§12.7,
  since 2026-11-23).

## 7. Notifications

Every notification carries `marking_version` (after the change, if it made
one) and `running`. A `press` (§6.6) has no notification of its own: its
effects arrive as the usual notifications, and its answer carries the
`marking_version` after them.

### 7.1 State notifications (each raises `marking_version` by one)

| method | params | when |
|---|---|---|
| `fired` | `{transition, consumed: [[place, id]], produced: [[place, id, label, color?]], duration_ms}` | a firing reported in one piece, by a runtime that runs the body where it cannot observe it part-way (the Rust runner, for an outer body with a mutate or a read edge and for a firing inside an inner net, §6.3) |
| `launched` | `{transition, consumed: [[place, id]]}` | a firing reported in two pieces (the Python runner for every firing, the Rust runner for an outer body it detaches, §6.3): inputs taken, body started |
| `distributed` | `{transition, produced: [[place, id, label, color?]], duration_ms}` | the second piece: body returned, outputs placed |
| `failed` | `{transition, error, restored, consumed: [[place, id]]}` | a body failed; `restored` says whether the consumed tokens went back (same ids, front of their places) |
| `added` | `{place, port?, id, label, color?, keys?}` | a token arrived from outside (`inject`, a command) |
| `removed` | `{place, port?, id}` | a token was removed from outside (replacing a place's tokens) |
| `mutated` | `{place, port?, id, label?, keys?}` | a token changed in place (a mutate edge) |
| `hidden` | `{kind: "added" \| "removed" \| "mutated", place, port?}` | stands in for an `added`, `removed` or `mutated` about a token the connection's filter hides (§13.4) |
| `toggled` | `{transition, enabled}` | the switch changed |
| `param_changed` | `{param, transition?}` | `set_param` took effect |

A firing that mutates through a `mutate` or `mutate_where` edge emits its
`mutated`s before its
`fired` (or `distributed`, or `failed`). `fired` carries consumed and
produced so a viewer can animate tokens from place to transition to place
without diffing markings. Produced entries carry the label so a viewer can
draw a token without a fetch; `color` is a fourth element when present, and
`keys` (§13.1) a fifth when the place declares keys, in which case a token
without a colour has `null` as its fourth element (the one place the
protocol writes `null` for an absent optional, so that the fifth keeps its
position). `added` and `mutated` carry `keys` under the same condition, the
keys as they stand after the change.

Where the net names a port place of one of its subnet places (§12.7), the
first element of a `consumed` or `produced` entry is the object
`{"place": subnet place, "port": port}` in place of a place name, and
`added`, `removed`, `mutated` and `hidden` carry `port` beside `place`. A
notification that changes a port place carries, besides its own net's
`marking_version`, the new version of the net on the other side of the port:
`subnet_marking_versions` or `outer_marking_version` (§12.7).

### 7.2 Other notifications (do not move `marking_version`)

| method | params | meaning |
|---|---|---|
| `reloaded` | `{generation, reason: "load" \| "reset" \| "resync"}` | the marking was replaced wholesale; refetch state. `resync` is a runtime's way of saying "something changed that I cannot describe as events". |
| `fireable` | `{transitions: [name]}` | the fireable set after a batch of changes, sent only when it differs from the last one sent |
| `idle` | `{idle_since}` | a `"24/7"` net found nothing fireable; once per idle spell |
| `execution_stopped` | `{reason, error_type?, message?}` | the net stopped running on its own |
| `heartbeat` | `{step_started_at, executing_transition, path?, nested_id?}` | periodic while loaded: the body that runs and when it started, both `null` when no body runs; `path` and `nested_id` name the inner net the body runs in, as a `step` result names the net of its firing (§12.1, §12.3), and are absent for a body of the loaded net and when no body runs. Both runners write them, Python from 0.4.1 and Rust from 0.2.1 (since 2026-11-22; before, Python named a body in an inner net without them and Rust named no such body). What a host can conclude from a heartbeat: §6.3 |
| `load_progress` | `{step, message}` | during `load` |
| `nested` | `{path, nested_id, event: {method, params}}` | an event in an inner net, wrapping the notification that net would send (§12.4); moves the inner net's version, carried inside `event`, and moves the outer net's, carried by the wrapper, only when the event changed one of the outer net's port places (§12.7) |

A net's first `fireable` is compared with its baseline, the set as it stood
when the runtime first knew of the net: for the outer net at `load` or
`reset`, which `reloaded` already tells, and for an inner net as §12.3 says.
No `fireable` is sent for a baseline itself.

## 8. Log

`get_log {after?, limit?}` returns `{entries: [...]}` from a bounded ring the
runner keeps (at least the last 1000 firings). An entry is:

```json
{"seq": 12, "transition": "Sort", "started_at": "...", "duration_ms": 3.1,
 "outcome": "fired", "consumed": [["Receiving", "4"]], "produced": [["Sorting", "9"]]}
```

`outcome` is `"fired"` or `"failed"` (with `error` and `restored`). Entries
are keyed by **place names** and protocol token ids: no argument names, no
runtime-specific id spellings. A port place of one of the net's subnet
places is named by the object `{"place": subnet place, "port": port}`, as in
§7.1. `after` returns entries with `seq` greater than it.

The log belongs to a generation: a `load` and a `reset` each start with an
empty log, and `seq` starts again at 1.

The log is the net's own record: `get_log` returns the same entries
whatever filter the connection has, in both runners (§13.4).

The ring is one for the loaded net and every net inside it: a firing inside
an inner net (§12) is an entry too, in order with the outer firings, carrying `path` and `nested_id`
(the path as it stood when the firing happened: the place the token stood in
at the time) and the inner net's place names and token ids; `seq` is shared.
`get_log` with a `path` or `nested_id` returns only the entries of that net
and of nets inside it. A firing in the bus's cabin:

```json
{"seq": 13, "transition": "Sit", "started_at": "...", "duration_ms": 0.4,
 "outcome": "fired", "consumed": [["Door", "1"]], "produced": [["Seats", "2"]],
 "path": [{"place": "Depot", "token": "17", "net": "cabin"}], "nested_id": "3"}
```

## 9. Relayed over HTTP and server-sent events

A host that serves the net to remote viewers relays the same shapes:

- Each method is an HTTP request carrying `params`, in its body or, for a
  read, in its query string as §9.1 says, and whose JSON
  answer is `result`, or an error status carrying `{detail, reason}` with
  `reason` the protocol error code. The routes are the server's to choose;
  petritype-server's are in its design doc.
- Each notification becomes one server-sent event whose `kind` is the
  notification `method` and whose `data` is its `params`. The relay may wrap
  it in an envelope of its own (petritype-server adds `seq`, `ts`, `net_id`,
  `marking_version`, `running`) and may add events of its own, such as
  `subprocess_output {text}` for a stderr line and `stream_gap` when its
  buffer overflowed. A viewer treats `stream_gap` as a gap: refetch state
  (which states, §9.1).
- The relay does not keep §3's order between a response and the
  notifications its request caused: the HTTP answer and the event stream
  are two connections, and either may arrive first. A viewer that depends
  on that order restores it itself, by holding the answer to a
  state-changing request until the stream has reached the answer's
  `marking_version` (with a time limit, so a dead stream cannot wedge it;
  §9.1 says which net's version that is) and by treating a state
  notification at or below the version it holds as already reflected
  rather than as a gap. petritype-bevy does both.

### 9.1 A relay's rules

Since 2026-11-22, for version 2. They ask nothing new of a net process.

1. **Params on a read.** A host may serve a read as a request whose params
   travel in the query string. There a text, number or boolean param is
   written plainly, `port` included; `path` is written as the JSON text of
   its list, so the empty path is `[]`. A request whose params hold any
   other structured value, such as a `{place, port}` entry in a filter's or
   `distinct`'s `places` (§13.2), is sent with a JSON body. In a body every
   param is its JSON value.
2. **Names in a URL.** A name may hold any character (§2), so a host
   carries place, transition and net names in the query string or the
   body, never as a segment of the URL's path.
3. **Which version an answer is held for.** The hold above waits for the
   version of the net the answer is about:
   - an answer about the loaded net: the loaded net's version;
   - an answer addressed to an inner net, by `path` or `nested_id`: that
     net's version, which the stream brings inside the `nested` events for
     that net, as `event.params.marking_version`, and never on the wrapper
     or the envelope;
   - an `inject` by the pair of a port place (§12.7): the outer net's
     version; the one `added` it causes carries the subnet's version too,
     in `subnet_marking_versions`;
   - a `step` whose result carries a `path`: its `marking_version` is the
     outer net's, which that firing moves only if it touched a port place,
     so a viewer that needs the order holds the answer until the stream has
     brought the `nested` event for that inner net (the result's
     `nested_id`) that ends the firing: `fired`, `distributed` or `failed`
     for the transition the result names.

   In each case the hold keeps its time limit.
4. **The envelope.** The `marking_version` a relay puts on its envelope is
   always the loaded net's, on a `nested` event too. A viewer that follows
   inner nets reads their versions in `data`: the inner event's own
   `marking_version`, and `subnet_marking_versions` and
   `outer_marking_version` (§12.7). A `stream_gap` means refetch the loaded
   net and every inner net and subnet the viewer follows.
5. **Several versions.** A host may speak more than one protocol version and
   choose per net process from that process's `describe` (§10). It passes
   each process's messages on unchanged and never translates between
   versions.

### 9.2 What is the server's own

Three things a reader of petritype-server's relay meets are that server's
own conventions, and another relay may choose differently: each event is an
unnamed server-sent event whose data is a JSON envelope holding `kind` and
`data` beside the fields the relay adds; the relay answers `set_filter`
itself, keeping a filter per client (§13.4), rather than passing it to the
net process; and an error may carry a `reason` of the relay's own, beyond
the codes of §3, for what only the relay knows, such as a worker that is not
ready. Whichever answers `set_filter`, a filter is a view each client
chooses for itself, and a relay that must keep some tokens from a client
enforces that by its own means (§13.4).

## 10. Versioning

- `protocol_version` is an integer. **Version 2** is this document, since
  2026-11-21. **Version 1** is this document as it stood before that day,
  which is the text at the tag `v0.3.1`
  (<https://github.com/olenive/petritype/blob/v0.3.1/PROTOCOL.md>).
  **Version 0** is, retroactively, petritype-server's worker contract as it
  stood on 2026-10-03 (`petritype_server/worker/net_ipc.py` and
  `net_runner.py`); its differences from version 1 are tabulated in the
  server's design doc.
- Version 2 differs from version 1 in these points (the list completed on
  2026-11-22):
  - **Addresses** (§12.1). A `path` is a list of steps where it was text
    joined with `/`, and every name can be spelt in it. A path starts at
    the first step below the loaded net, where version 1's started with the
    loaded net's name, and the empty list `[]` names the loaded net, which
    version 1 named by its name alone.
  - **Stepping** (§5.1, §12.3). Every place that holds nets carries
    `stepping`, the default `inner_first` included, in place of `passive`,
    which version 2 never writes. Deep stepping follows each place's rule,
    inner first by default. Version 1's runtimes fired the outer net's
    choice first by default, and had an interleaved deep-step policy beside
    it, which version 2 replaced with the rules.
  - **Subnet places** (§12.7). A place may be a subnet place. Its entry in
    `topology.places` has no `serializable`, and its marking entry is
    `{subnet, ports}`, with no `count` or `tokens` of its own. The net
    around it names one of its port places with `port` beside `place` in
    edges, `added`, `removed`, `mutated` and `hidden`, in `get_place_tokens`
    and its result, in `inject` and in a match of `query`; and by the object
    `{place, port}` as the first element of a `consumed` or `produced` entry,
    of a notification or of a log entry (§7.1, §8), and as an entry of a
    filter's `places` and of `distinct`'s `places` (§13.2). A change of a
    port place moves the versions of both nets that see it, so the `nested`
    wrapper's `marking_version`, which never moved in version 1, moves when
    the inner event changed a port place of the net around it (§12.4). A
    token whose net holds a subnet place has a saved form, its subnet's
    inside the place's entry (§12.5).
  - **Reads that wait** (§12.3, §12.7). A read addressed to a subnet waits
    while a firing of the net around it that touches one of its port places
    is in flight; and while a firing of a subnet on its port is in flight,
    a read of the net around it, where the runner answers one (§6.3), is
    answered from the port as that firing's `launched` left it.
  - **Progress** (§5.4). Each of a net's four progress fields,
    `step_count`, `last_fired`, `fired_counts` and `last_progress_at`,
    counts only the firings of that net's own transitions.

  A reader of version 2 does not read version 1.
- Adding an optional field, a notification, a method or an error code does
  not change the version; readers ignore what they do not know. Removing
  anything, renaming anything, or changing what a field means does.
- A new shape of clause in a keyed edge's `filter` does not change the
  version either. The input clause of §13.2 (since 2026-11-23) is one: it
  is shown in a topology as declared, a reader that cannot read a clause
  still draws its edge as the keyed edge its `kind` names, and a clause of a
  shape the runner does not take in a client's `query` or `set_filter` was
  already `invalid_params`, params of the wrong shape (§3).
- A new edge `kind` does not change the version either: §5.1 has always
  told a reader to draw a kind it does not know as a plain edge. The read
  edges of §5.1 (`read`, `read_where`, `read_all`, since 2026-11-23) are
  three, and a `read_where` edge's `filter` is a filter of §13.2. A reader
  keeps an edge whose kind or whose clause it does not know and reads the
  rest of the topology (§5.1). A reader built on types that refuse what they
  do not know cannot read a topology that uses them: the `protocol` types
  of petritype-runner 0.2.x (Rust) refuse a whole topology that holds the
  input clause or a read kind, and the wire types of the Python runner up
  to 0.4.1 refuse one that holds a read kind. A host that reads topologies
  with such types moves to Python 0.5.0 or Rust 0.3.0, or reads the edges
  itself.
- `reaches` on an input edge (since 2026-11-23, §5.1) is a new optional
  field, so it does not change the version either, and it changes nothing
  about how a net runs. `port` on the places of every net, where only a
  subnet's showed it, does not change the version: the field was already in
  version 2 and means what it meant, a place the net's definition marks as a
  port; only the rule that withheld it from a net that is no subnet went. A
  reader built on types that refuse a field they do not know cannot read a
  topology that carries `reaches`: the wire types of the Python runner up to
  and including 0.4.1 refuse it whole. The `protocol` types of
  petritype-runner (Rust) ignore a field they do not know, so those of 0.2.x
  read such a topology and drop `reaches`, and those after 0.2.x keep it. A
  reader that marks the ports of a subnet's topology may mark the ports of
  any net's topology the same way.
- Closed nets (since 2026-11-23, §5.1, §6.4, §12.7) do not change the version
  either: they bring a new optional field, `open` on a topology, and a new
  error code, `closed_net` (§3), and change what an `inject` may do, not the
  shape or the meaning of anything already on the wire; `port` means what it
  meant, a place the net's definition marks as a port. A client whose
  `inject` a closed net refuses meets a code it may not know, which it
  treats as a failed request (§3). A reader built on types that refuse a
  field they do not know cannot read a topology that carries `open`: the
  wire types of the Python runner up to and including 0.4.1 refuse it whole,
  as they refuse `reaches`, and the Python ones after that keep it. The
  `protocol` types of petritype-runner (Rust) 0.2.x ignore it and read the
  rest of the topology, and those after 0.2.x read it.
- Stage two of the rule on closed nets (since 2026-11-27 in the Python
  library and 2026-11-28 in the Rust one, §12.7) does not change the version
  either: nothing new goes on
  the wire. What changes is what an `inject` into a net that marks no port
  does, which answers `closed_net` where it landed before unless the net
  declares itself open, and what a body may do to a net it holds. A client
  that injected into such a net meets the code it already meets at a closed
  net's other places (§3).
- A closed net's shield over the nets inside it (since 2026-11-27 in the
  Python library and 2026-11-28 in the Rust one, §12.7) does not change the
  version either: nothing new
  goes on the wire. What changes is what an `inject` by `path` or
  `nested_id` does into a net inside a closed net, which answers
  `closed_net` where it landed before at a port of that net. A client that
  injected so meets the code it already meets at a closed net's other
  places (§3).
- The order of `edges[]` that a reader may rely on (since 2026-11-28, §5.1)
  does not change the version either: both runners already wrote it, and a
  reader that keys edges by their endpoints alone reads a topology as before.
- A host learns the version from `describe` before `load`, and refuses a net
  process whose version it does not speak with a clear message. A host may
  speak several versions, choosing per net process (§9.1).

## 11. Conformance

Conformance is tested by recorded transcripts: one JSON file per scenario,
replayed through a runner without a process by a harness that owns the
runner's state machine, or over pipes against the binary. The conformance
nets below may change, and each change is dated where the net is
described.

```json
{
  "net": "parcel-distribution",
  "params": {"trucks": 2},
  "exchanges": [
    {"send": {"method": "describe", "params": {}},
     "expect": [{"id": "1", "result": {"protocol_version": 2, "runtime": "<label>", "..." : "..."}}]},
    {"send": {"method": "step", "params": {}},
     "expect": [
       {"method": "fired", "params": {"transition": "Sort", "consumed": [["Receiving", "<id>"]],
                                      "produced": [["Sorting", "<id>", "<label>"]], "duration_ms": "<ms>",
                                      "marking_version": "<version>", "running": false}},
       {"id": "2", "result": {"fired": true, "transition": "Sort", "marking_version": "<version>", "running": false}}
     ]}
  ]
}
```

- `send` is a request without its `id`; the harness assigns `"1"`, `"2"`,
  ... in order. `expect` is every line the runner must write for that
  request, responses and notifications alike, in order.
- Masks stand in any value position: `"<label>"`, `"<time>"` and `"<id>"`
  match any string; `"<ms>"` and `"<version>"` match any number
  (a boolean is not a number); `"<any>"` matches any value, objects and
  arrays included; `{"<unordered>": [...]}` matches an array holding the
  same elements in any order (for `edges[]`, §5.1), and an element
  `{"<in_order>": [...]}` of it stands for its elements, which must stand in
  the array in that order though not side by side (since 2026-11-28, for a
  transition's consuming entries, §5.1); `"<id:NAME>"` matches
  any string and binds it for the rest of the transcript, so a later
  `expect` must show the same string and a later `send` has it substituted
  whole, which is how a transcript names a runtime-assigned token id or
  nested id, a token id in a step of a path included
  (`{"place": "Depot", "token": "<id:bus>", "net": "cabin"}`, §12.1).
  Numbers compare by value (`0` matches `0.0`); an object must have exactly
  the expected keys; arrays must have the same length and match element by
  element. (Until 2026-11-21 a path was text, masked whole as `"<path>"`,
  and a `send` substituted a capture inside a longer string to spell one.)
- A transcript shared across runtimes masks every token id, those in the
  steps of a path included, every nested id, every `marking_version` and
  `outer_marking_version` and the values of `subnet_marking_versions` (§2,
  §4, §12.1, §12.7), every `type_name`, `label` and `message` (an error's
  among them), `runtime` and `runtime_version`, every `error` that is text,
  the failure's own words in a `failed` and in a log entry of a failed
  firing (the Python runner writes `"Type: message"`, the Rust runner the
  error's own text; masked since 2026-11-22), the `error_type` of an
  `execution_stopped` (the Python runner writes the exception's class, the
  Rust runner `"error"`; masked since 2026-11-29), every `duration_ms` and
  time, and sets every `detail` to `"<any>"`. It carries `color` only where both
  runtimes give the token the same colour, which the conformance nets do by
  giving hex values (`"#rrggbb"`, lowercase), never names (until 2026-10-16 a
  shared transcript used no `color`). `topology.controls` (§5.1) is the net's
  declaration and is pinned as it stands, labels included.
- Before comparing, the harness folds a firing reported in two pieces into
  one, so a transcript recorded against either runtime reads the same
  (§6.3): a `launched` and the next `distributed` of the same transition at
  the same level become one `fired {transition, consumed, produced,
  duration_ms}` that stands where the `distributed` stood, carrying
  `consumed` from the `launched` and `marking_version` and `running` from
  the `distributed`, and the versions of §12.7 from both:
  `subnet_marking_versions` holds the subnet places either piece names, with
  the `distributed`'s value for one that both name, and
  `outer_marking_version` is the `distributed`'s when it has one, else the
  `launched`'s; each is present on the `fired` when a piece has it. The
  lines between the two pieces keep their places before it, and only the
  firing's own may stand there: its inner effects
  (`nested` around `added`, `removed`, `mutated`, `param_changed` or
  `fireable`), its own `mutated`s, and, under a connection's filter, the
  `hidden`, `added` or `removed` that stand in for a mutation (§13.4).
  Inside `nested` wrappers the same fold applies per inner net: a `nested`
  around a `launched` and the next `nested` around its `distributed`, with
  the same `nested_id`, become a `nested` around a `fired` (§12.4). A
  firing that failed is not folded: its `launched` stays, and its `failed`
  follows the lines between. Both the expected and the actual lines are
  folded before they are compared, so a transcript may hold either shape.
  (Until 2026-10-12 the Python harness folded only a pair with nothing
  between; the Rust harness folded as above.)
- The format was first implemented by the Rust runner, whose own four
  transcripts (over a demo net with no Python twin) live in
  `../petritype-rs/petritype-runner/tests/protocol/`. The shared set lives
  here under `tests/protocol/` (four files as of 2026-10-03, fifteen as of
  2026-11-22, nineteen as of 2026-11-23, twenty-one as of 2026-11-29, each replayed by
  `tests/test_protocol_transcripts.py` through the runner's state machine;
  seventeen of them, `04`, `05` and `07` to `21`, are also replayed over pipes
  against `python -m petritype.runner`, the list `OVER_PIPES` there, and
  `01`, `02`, `03` and `06` in process only).
  They run
  over the **conformance net** `tests/protocol_nets/parcel_distribution.py`,
  named `parcel-distribution`, described "Sort, stage and dispatch
  parcels": places `Receiving`, `Sorting`, `Staging Area`, `Dispatched`;
  transitions `Sort`, `Stage`, `Dispatch Truck`; eight seeded parcels; a
  deterministic copy of the Rust example `petritype/examples/parcel_distribution.rs`.
  Since 2026-11-27 `Receiving` is a port, where `02` injects a parcel, since
  a net that does not declare itself open takes tokens from outside only at
  its ports (§12.7, stage two); its topology in `01` shows `port: true` on
  `Receiving`, and `02`, `03` and `04`, which pin no topology, are unchanged.
  Both runners carry it (Rust: the `petritype-runner` example binary) and
  both replay the shared set. **A shared transcript is replayed against a
  runner carrying the transcript's own net alone**, so it may pin `describe`
  in full; a runner that carries other nets too replays it with a registry
  reduced to the net the transcript names. Seventeen of them, `01`
  and `05` to `20`, send `describe` and pin it in full, so over pipes they match
  only a binary that serves their one net; the Rust example binary serves
  every conformance net and others besides, and from Rust 0.2.0 serves one
  net alone when started with `--net <name>`, which is how a host replays a
  shared transcript against it. The conformance nets live in
  `tests/protocol_nets/`, and four of them (`transit`, `wildlife`, `shop`
  and `traffic-light`) import their nets from `examples/`; the published
  package carries neither folder, so a host that replays the shared set
  through its own launcher does so from a source checkout at the release
  tag.
- Two more conformance nets came with §12 and §13 on 2026-10-09, each the
  example net of its design document built deterministically, so that the
  transcripts over them (`05_nested_nets.json`, `06_keys_query_filter.json`)
  replay against both runtimes; the Python ones are
  `tests/protocol_nets/transit.py` and `tests/protocol_nets/wildlife.py`.
  Their names, places, transitions, seeds, parameters and the guards that
  decide what fires are fixed here, since a transcript depends on them:

  **`transit`** ("Vehicles board, carry and alight passengers"), the `City`
  net of `NETS_AS_TOKENS.md` §2, redesigned on 2026-10-10 so that it runs its
  journey under plain stepping: each vehicle's state is where the door tokens
  in its cabin are, read by the outer guards and moved by an inner transition
  and by `Arrive`. Places, in this order: `Depot`, `Central`, `Harbour`,
  `Airport` (type `Vehicle`, nested, serializable, stepping `outer_first`),
  `Platform@Depot`, `Platform@Central`, `Platform@Harbour`,
  `Platform@Airport` (type `str`, passengers waiting to board), `In Transit`
  (type `Vehicle`, nested, serializable, stepping `outer_first`), `Arrived`
  (type `str`, passengers who have alighted, anywhere; an alighted
  passenger never goes back onto a platform, where it
  would board again). `Vehicle` is `{name, kind, destination, cabin}` with
  `kind` one of `"Bus"`, `"Tram"`, `"Ferry"`, `"Shuttle"`, `destination` a
  place name while in transit and `null` otherwise, and `cabin` its one inner
  net (named `cabin` whatever the kind), in the form of §12.5. Every
  template's places end, after those its passengers occupy, with
  `Announcements`, `Doors Open` and `Doors Closed` (all `str`); the last two
  are control places holding one token per door, the door's name: `Cabin` and
  `Pod` have one door, `"Front"`, and `Deck` two, `"Bow"` then `"Stern"`; a
  freshly built cabin holds every door in `Doors Open`. A door open with no
  announcement standing is boarding, a door open with an announcement
  standing is alighting, and every door closed is under way. The phase is two
  places, not one token naming it, so that the canvas shows it (it is where
  the door tokens are) and more doors are simply more tokens. Every template
  ends with the same two transitions: `Close Doors` (takes one token from
  `Doors Open` and produces it into `Doors Closed`, the door's name passing
  through; guard: `Door` is empty and `Announcements` is empty, everyone
  aboard having settled, with no condition on anybody being aboard, so an
  empty vehicle closes up and moves on rather than strand at a stop in front
  of others; it fires once per open door, so the ferry fires it twice) and
  `Clear Announcement` (consumes one announcement and produces nothing;
  guard: every place passengers occupy, `Door` included, is empty; it does
  not touch the doors). Templates: `Cabin` (Bus, Tram: places `Door`,
  `Seats`, `Standing`, `Announcements`, `Doors Open`, `Doors Closed`, all
  `str`; transitions, in this order, `Sit` (Door to Seats, guard: `Seats`
  holds fewer than `seats`, `Doors Open` is non-empty and `Announcements` is
  empty), `Stand` (Door to Standing, guard: `Seats` holds `seats` or more,
  `Doors Open` is non-empty and `Announcements` is empty), `Go To Door`
  (Seats to Door) and `Go To Door From Standing` (Standing to Door), both
  guarded by `Announcements` being non-empty (an announcement stands only
  while the doors are open: `Arrive` opens them as it puts one up, and `Close
  Doors` refuses while one stands), `Close Doors`, `Clear Announcement`;
  parameters `stopped` (`true`), `seats` (`2`), `capacity` (`6`)); `Deck`
  (Ferry: places `Door`, `Lower Deck`, `Upper Deck`, `Announcements`, `Doors
  Open`, `Doors Closed`; transitions `Go Below` (Door to Lower Deck, guard:
  `Doors Open` is non-empty and `Announcements` is empty), `Go Up` (Lower
  Deck to Upper Deck, no guard), `Go To Door` (Lower Deck to Door) and `Go To
  Door From Upper Deck` (Upper Deck to Door), both guarded by `Announcements`
  being non-empty, `Close Doors`, `Clear Announcement`; parameters `stopped`
  (`true`), `capacity` (`40`)); `Pod` (Shuttle: places `Door`, `Seats`,
  `Announcements`, `Doors Open`, `Doors Closed`; transitions `Sit`, `Go To
  Door`, `Close Doors`, `Clear Announcement`, guarded as the Cabin's;
  parameters `stopped` (`true`), `seats` (`4`), `capacity` (`4`)). `stopped`
  is kept, set by the outer net and shown to viewers, but no guard reads it
  any more: the doors replaced it. Where the design names one `Go To Door`
  drawing from either of two places, there are two transitions, since an
  input edge draws from one place. The route is a fixed loop: `Depot`,
  `Central`, `Harbour`, `Airport`, then `Depot` again. Seed: `Depot` holds
  one `Vehicle {name: "Bus 1", kind: "Bus"}` with a `Cabin` (`seats` 2)
  holding only `Doors Open: ["Front"]`; `Harbour` one `{name: "Ferry 1",
  kind: "Ferry"}` with a `Deck` holding only `Doors Open: ["Bow", "Stern"]`;
  `Platform@Depot` holds `"Ada"`, `"Bram"`, `"Cato"`, `Platform@Central`
  `"Dara"`, `"Eve"` and `Platform@Harbour` `"Finn"`, `"Gwen"`, each in that
  order; everything else is empty. Transitions, in this order: `Board Depot`,
  `Board Central`, `Board Harbour`, `Board Airport`, `Alight Depot`, `Alight
  Central`, `Alight Harbour`, `Alight Airport`, `Depart Depot`, `Depart
  Central`, `Depart Harbour`, `Depart Airport`, `Arrive`. `Board L` takes one
  passenger from `Platform@L` and mutates the front vehicle at `L`, putting
  the passenger into its inner `Door`; it produces nothing; guard: the front
  vehicle at `L` has room (the tokens in its inner places other than
  `Announcements`, `Doors Open` and `Doors Closed` number fewer than its
  `capacity`), its `Doors Open` is non-empty and its `Announcements` is
  empty. `Alight L` mutates the front vehicle at `L`, taking the oldest
  passenger out of its inner `Door` and producing it into `Arrived`; guard:
  that `Door` is non-empty and its `Announcements` is non-empty. `Depart L`
  takes the front vehicle at `L`, sets its `destination` to the net parameter
  `destination` when that is not `null` and otherwise to the stop after `L`
  on the loop, sets its inner `stopped` to `false`, and produces it into `In
  Transit`; guard: the front vehicle's `Doors Open` is empty, every door
  closed. `Arrive` takes the front vehicle of `In Transit`, sets its inner
  `stopped` to `true`, moves every token of its inner `Doors Closed` to its
  `Doors Open` in order (takes them all, then puts them back), puts `"Arrived
  at <destination>"` into its inner `Announcements`, clears its `destination`
  and produces it into the place its destination named. The doors open in
  `Arrive`'s own body: left to an inner transition, they would all be closed
  when the vehicle landed, and `Depart` would fire again before the inner net
  had a turn. Net parameter `destination` (`null`), an override of the loop:
  while it names a place every departure goes there. Its JSON type is string
  or null, and a number is refused with `invalid_params` (§6.4). It is also
  the net's one load parameter, which sets where it starts: `describe` lists
  it as not required, with default `null` (since 2026-10-12, when the Python
  factory came to declare its type by annotating it). Driven by the order of
  §12.3, under which, with every place that holds nets stepping outer
  first, the outer net's choice comes first (the first declared fireable
  transition by default), the seed tells this story: `Board Depot` three
  times, `Board Harbour` twice, the bus's `Sit`, `Sit`, `Stand` and `Close Doors`, `Depart
  Depot`, `Arrive` at Central, then for each passenger `Go To Door` (or `Go
  To Door From Standing`) and `Alight Central`, the bus's `Clear
  Announcement`, `Board Central` twice, and so on round the loop, the ferry's
  deck likewise, closing its two doors with two firings of `Close Doors`:
  after 45 firings all seven passengers are in `Arrived`, and the vehicles
  keep going round, empty. The story holds whatever the tie-break within each
  net as long as the outer net fires first, which is why the net states
  outer first on every place that holds nets (since 2026-11-21, when inner
  first became the default): under inner first the cabins would close every
  vehicle's doors before anyone boarded. The transit transcript holds
  nothing back: it steps that journey from the seed
  with every transition enabled (until 2026-10-10 it held `Alight`, `Depart`
  and `Arrive` back with `disable` and fired them as the design's script
  did). Since 2026-11-27 (stage two of the rule on closed nets, and a body
  held to its edge's `reaches`, §12.7) the cabins and the city mark ports and
  the cabins have no `stopped`: every template marks `Door`, `Announcements`,
  `Doors Open` and `Doors Closed` as ports, and no other place; the city
  marks `Depot` as its one port, where a vehicle comes into service from
  outside, as the transcript's `inject` of a shuttle does; each `Board L`
  and `Alight L` edge on `L` (a `mutate` edge) has `reaches` `["Door"]`, and
  `Arrive`'s edge on `In Transit` (a `take` edge) has `reaches` `["Doors
  Closed", "Doors Open", "Announcements"]`; no other edge has `reaches`. The
  parameter `stopped` is gone from every template, so `Cabin`'s parameters
  are `seats` (`2`) and `capacity` (`6`), `Deck`'s `capacity` (`40`) and
  `Pod`'s `seats` (`4`) and `capacity` (`4`), and `Depart L` and `Arrive`
  set no inner parameter: a body may not set the parameters of a net it
  holds. The story is the same 45 firings. `05_nested_nets.json` was
  re-recorded: its topologies show the ports and the `reaches`, its cabins'
  `params` have no `stopped`, and no `param_changed` of `stopped` is told.
  Later that day a closed net came to shield the nets inside it in the
  Python library (§12.7), and the city, which does not declare itself open,
  is closed: once all seven passengers have arrived, the transcript injects
  `"Hal"` into the bus's cabin's `Door` by the cabin's nested id, which
  landed at that port, told as the cabin's `added` and then its `fireable`
  with no transitions in `nested` lines and answered `injected` with the
  cabin's `path` and `nested_id`; it now answers `closed_net`, and nothing
  is added or told. It is the shared transcripts' case of an `inject` by
  nested id refused inside a closed net; `19_closed_nets.json` holds one
  that lands, into a net inside an open net (below). Nothing later in the transcript reads Hal or
  steps the bus, so every other line is as it was. The net is unchanged and
  stays closed; `05_nested_nets.json` was re-recorded. The Rust runner
  answers the same since 2026-11-28, when its library built the shield;
  until then its cabin, whose `Door` is a port, took Hal.

  **`wildlife`** ("Species migrate, spread and decline across habitats"),
  the net of `TOKEN_QUERYING_AND_FILTERING.md` §2, second edition
  (2026-10-13). Places, in this order, all of type `Species`, all
  serializable, each declaring the keys `species` (from `name`), `class` and
  `diet`: `Forest`, `Wetland`, `Savanna`, `Reef`, `Tundra`, `Migrating`.
  `Species` is `{name, class, diet, population, destination}` with `class`
  one of `"Bird"`, `"Mammal"`, `"Reptile"`, `"Fish"`, `diet` one of
  `"Herbivore"`, `"Carnivore"`, `"Insectivore"`, `"Omnivore"`, `population`
  an integer and `destination` a place name or `null` (set only while
  migrating). Seed, twenty tokens in place order then token order: `Forest`:
  Robin (Bird, Insectivore, 120), Fox (Mammal, Omnivore, 60), Deer (Mammal,
  Herbivore, 300), Woodpecker (Bird, Insectivore, 45); `Wetland`: Robin
  (Bird, Insectivore, 80), Heron (Bird, Carnivore, 40), Pike (Fish,
  Carnivore, 150), Otter (Mammal, Carnivore, 25); `Savanna`: Zebra (Mammal,
  Herbivore, 5000), Gecko (Reptile, Insectivore, 200), Lion (Mammal,
  Carnivore, 40), Egret (Bird, Insectivore, 1500); `Reef`: Clownfish (Fish,
  Omnivore, 300), Parrotfish (Fish, Herbivore, 400), Reef Shark (Fish,
  Carnivore, 20), Sea Turtle (Reptile, Herbivore, 80); `Tundra`: Fox
  (Mammal, Omnivore, 30), Arctic Hare (Mammal, Herbivore, 90), Lemming
  (Mammal, Herbivore, 2000), Snowy Owl (Bird, Carnivore, 15); `Migrating`
  empty. Net parameters `season` (`"Autumn"`) and `spread_threshold`
  (`200`). Transitions, in this order: `Migrate Forest Wetland`, which takes
  the oldest `Species` in `Forest` whose `class` is `Bird` (a `take_where`
  edge with the filter `class in {Bird}`), sets its `destination` to
  `"Wetland"` and produces it into `Migrating`, guarded by `season` being
  `"Autumn"`; `Migrate Tundra Wetland`, the same from `Tundra` with the same
  guard; `Settle`, which takes the front token of `Migrating`, clears its
  `destination` and produces it into the place that destination named;
  `Spread Savanna Wetland`, which mutates the oldest bird of `Savanna` (a
  `mutate_where` edge, `class in {Bird}`), leaving it half its population
  (rounding down), and produces a copy carrying the rest into `Wetland`,
  guarded by that token's population exceeding `spread_threshold`; `Decline
  Forest`, which mutates the oldest herbivore of `Forest` (`mutate_where`,
  `diet in {Herbivore}`), halving its population (rounding down), guarded by
  that population exceeding 10; and `Decline Tundra`, which mutates the
  oldest lemming of `Tundra` (`mutate_where`, `species in {Lemming}`)
  likewise, guarded by its population exceeding 100. Every guard reads the
  token its edge would take, the oldest match of the same filter in the same
  place, never the place's front token; a mutated token keeps its id and its
  place. Driven by the default selector from the seed, a run is nineteen
  firings: `Migrate Forest Wetland` twice (the robin, then the woodpecker),
  `Migrate Tundra Wetland` (the snowy owl), `Settle` three times (all three
  into `Wetland`), `Spread Savanna Wetland` three times (the egret 1500 to
  750, 375 and 187, its copies of 750, 375 and 188 into `Wetland`), `Decline
  Forest` five times (the deer 300 to 150, 75, 37, 18 and 9) and `Decline
  Tundra` five times (the lemmings 2000 to 1000, 500, 250, 125 and 62); then
  nothing is fireable. With `season` `"Summer"` the migrations are not
  fireable and the run is the other thirteen. No population reaches zero, so
  the design's "at zero the token is removed" never arises (a mutate edge
  removes nothing). Until 2026-10-13 the net had nine tokens, `season`
  `"Summer"`, `spread_threshold` `1000` and front-token mutate edges in
  `Spread Savanna Reef` and `Decline Forest`, which split whatever stood
  first in `Savanna` (the zebra) onto the reef and halved the forest's robin
  down to zero. Since 2026-11-27 the net marks ports, since a net that does
  not declare itself open takes tokens from outside only at its ports (§12.7,
  stage two): first `Forest` alone, where the transcript injects the gecko
  and the owl, and since 2026-11-28 all five habitats, `Forest`, `Wetland`,
  `Savanna`, `Reef` and `Tundra`, a species being brought in from outside at
  any of them, while `Migrating` is the net's own;
  `06_keys_query_filter.json` was re-recorded each time, its topologies
  showing `port: true` on the five habitats.
- One more conformance net came with the `drain` and `survey` kinds of §5.1
  on 2026-10-14: the example net of `EDGES_ON_EMPTY_PLACES.md` (in
  `../petritype-rs/dev-docs/`), a shop that surveyed its promotions and
  drained them at the close, so that the transcript over it
  (`07_empty_place_edges.json`) replayed against both runtimes. On 2026-10-16
  it was split in two, one mechanic each: the `shop` keeps the survey, and a
  new `traffic-light` shows the drain beside a plain read, with a transcript
  of its own (`08_traffic_light.json`). The Python nets are
  `tests/protocol_nets/shop.py` and `tests/protocol_nets/traffic_light.py`,
  which carry `examples/edges_on_empty_places/shop.py` and
  `examples/edges_on_empty_places/traffic_light.py`. Their names, places,
  transitions, guards and bodies are fixed here, since the transcripts depend
  on them:

  **`shop`** ("Price orders with whatever promotions are running"), hosted
  `manual`, with no load parameters and no net parameters. Places, in this
  order, all of type string, all serializable: `Orders` (orders waiting to be
  priced), `Promotions` (promotions running now, usually none), `Priced` (one
  per order priced), `Discounts Applied` (one per promotion applied to an
  order). Seed: every place empty. One transition, unguarded: `Price Order`,
  which takes the front of `Orders` (a `take` edge) and surveys `Promotions`
  (a `survey` edge: every promotion, oldest first, zero or more, none
  consumed), and produces the order into `Priced` (slot 0) and one
  `"{promotion} on {order}"` per promotion, oldest first, into `Discounts
  Applied` (slot 1). Its `consumed` lists the order alone. An empty
  `Promotions` does not hold it back; it is never fireable while `Orders` is
  empty, whatever `Promotions` holds. The transcript drives it with `inject`
  and `step`: `"Order 1"` is priced with no promotion running; `"10% off"`
  and `"Free shipping"` are injected, which makes nothing fireable, then
  `"Order 2"`, priced with both; then a `step` fires nothing. A final
  `get_state` and a `get_token` of each output token pin the marking:
  `Priced` `["Order 1", "Order 2"]`, `Discounts Applied` `["10% off on Order
  2", "Free shipping on Order 2"]`, `Promotions` `["10% off", "Free
  shipping"]` (the survey left them running), `Orders` empty. Until
  2026-10-16 the shop also had `Day End` (a marker token when the shop
  closed), `Expired` and a second transition, `Close Day`, which took the
  marker and drained `Promotions` into `Expired` (`"{promotion} expired"`
  each), and its description ended "and end them at the close"; the
  transcript closed the day twice, with two promotions running and with none.
  Since 2026-11-27 `Orders` and `Promotions` are ports, where the transcript
  injects, since a net that does not declare itself open takes tokens from
  outside only at its ports (§12.7, stage two); `07_empty_place_edges.json`
  was re-recorded, its topologies showing `port: true` on both.

  **`traffic-light`** ("Cars wait at a light that cycles red, green and
  amber, and all go when it turns green"), since 2026-10-16 (revised the
  same day: two transitions), hosted `manual`, with no load parameters and
  no net parameters. Places, in this order, all of type string, all
  serializable: `Light` (the light: exactly one token, whose value is its
  colour, `"red"`, `"green"` or `"amber"`, and whose `color` is the lamp's:
  red `"#ff6347"`, green `"#32cd32"`, amber `"#ffa500"`), `Waiting` (cars waiting at the
  light, oldest first: `"Car 1"`, `"Car 2"`, ...), `Passed` (every car that
  has gone past the light, in the order they went). Seed: `"red"` in
  `Light`, every other place empty. The colours go round red, green, amber
  and red again. Transitions, in this order (the order matters: at green
  with cars waiting both are fireable, and the first declared fires): `Go`,
  guard: the light is green (the front token of `Light`) and `Waiting` is
  not empty, which drains `Waiting` (a `drain` edge: every waiting car,
  oldest first, all consumed) and reads `Light` (a `snapshot` edge: the
  colour is read, not taken), and produces the cars, oldest first, into
  `Passed`, one token per car; its `consumed` lists the cars, oldest first,
  and the light's token is left as it was, with its id. `Change`, unguarded,
  which takes the light from `Light` (a `take` edge) and produces the next
  colour into `Light`: red to green, green to amber, amber to red. Bodies:
  `Go` returns the cars unchanged, a list, which its one output place takes
  as one token per car; `Change` returns the next colour; a car keeps its
  name. The guard reads the net and is not described on the wire;
  `fireable` is, and both runtimes compute it the same. `Go`'s guard needs
  someone waiting because a drain accepts an empty place: without it `Go`
  would be fireable at every green, and since a `step` fires the first
  declared, it would fire at every green taking nothing and `Change` would
  never fire (the light would stick on green); declared the other way
  round, `Change` would always win at green and no car would go. The guard
  hands the step to `Change` when nobody is waiting, so this net never fires
  a drain on an empty queue (the `shop`'s survey shows the zero case).
  `Change` is always fireable, so the light cycles by itself and the net
  never quiesces; cars come from outside, by `inject` into `Waiting`. `Go`'s
  only consuming edge is a drain, so it is structurally a source transition,
  made safe by its guard; `Change` takes from and produces into `Light`, a
  loop, so the net is cyclic. Each `Change` gives the light a fresh token;
  `Go` leaves it. The transcript drives it with `inject` and `step` from the
  seed: `Change` fires (consuming the light, `"red"`, and producing
  `"green"` into `Light`); `Change` fires (amber); `"Car 1"` and `"Car 2"`
  are injected into `Waiting`, and only `Change` is fireable, so the cars
  wait (`Go` is held by its guard); `Change` fires (red); `Change` fires
  (green), which makes `Go` and `Change` fireable; `Go` fires and drains
  both (consuming `Car 1` and `Car 2` and producing both into `Passed`; the
  light's token stays, with its id), which leaves `Change` fireable; `"Car
  3"` is injected, which makes `Go` and `Change` fireable, and `Go` fires
  (consuming `Car 3` and producing it into `Passed`); `Change` fires
  (amber). A final `get_state` and a `get_token` of each token in `Passed`
  and of the light pin the marking: `Light` `["amber"]`, `Passed` `["Car
  1", "Car 2", "Car 3"]`, `Waiting` empty. Since 2026-10-16 the net also
  declares two controls, in this order: `car`, `{name: "car", label: "+
  Car", kind: "text", node: "Waiting", action: "inject", config:
  {placeholder: "name"}}`, which adds a car to `Waiting` named as typed, or,
  given the empty string, `"Car N"` with `N` one more than the cars in
  `Waiting` and `Passed` together (read off the marking, so both runtimes name
  it alike); and `change`, `{name: "change", label: "Change", kind:
  "button", node: "Change", action: "fire"}`, which fires `Change` when it is
  fireable. `Light` has the style `{fill: "token"}`. The light's token
  entries and every `Change` firing's produced light carry its colour; cars
  carry none. Six exchanges follow the final reads: `press change` fires
  `Change` (amber to red, the produced light carrying `"#ff6347"`) and
  answers `pressed`; `press car` with `value: ""` adds `"Car 4"` to
  `Waiting`, and with `value: "Taxi"` adds `"Taxi"`, each `added` then
  `pressed`; `press car` with `value: 7` is `invalid_params`, `press nope`
  `unknown_control`, and `press change` with `value: true`
  `invalid_params`. The fireable set stays `Change` alone through them, so
  no `fireable` is sent, and the marking ends with `Light` `["red"]`,
  `Waiting` `["Car 4", "Taxi"]` and `Passed` `["Car 1", "Car 2", "Car 3"]`.
  On 2026-10-16 the light went from three places (`Red`, `Green`, `Amber`)
  to one place (with three transitions: `Turn Green`, `Pass on Green`,
  `Change`) to these two transitions, and then gained its controls and its
  colours. Since 2026-11-27 `Waiting` is a port, where the transcript
  injects cars, since a net that does not declare itself open takes tokens
  from outside only at its ports (§12.7, stage two; a `press` of `car` is
  the net's own and lands anywhere, §6.6); `08_traffic_light.json` was
  re-recorded, its topologies showing `port: true` on `Waiting`.
- Version 2 (2026-11-21) re-records the shared set: every transcript that
  carries the version pins `protocol_version` 2, and `05_nested_nets.json`
  is recorded afresh, its paths spelt as lists of steps (§12.1) and the
  `stepping` of the transit net's places pinned, so that the story above
  still holds. Two transcripts join the set, each over a conformance net that
  is fixed here when the transcript is recorded, as the nets above are:
  `09_subnet_places.json`, over a small world with two levels built from one
  template, heroes entering a level through one port place and leaving
  through another (§12.7); and `10_stepping_rules.json`, over a net whose
  places hold nets under the stepping rules of §12.3.
- The stepping rules got their conformance net and transcript on 2026-11-21,
  `10_stepping_rules.json` over `tests/protocol_nets/stepping_rules.py`. Its
  names, places, transitions, templates and seed are fixed here, since the
  transcript depends on them:

  **`stepping-rules`** ("Nets under each stepping rule take their turns"),
  hosted `manual`, with no load parameters and no net parameters. Two
  templates build its inner nets, each registered under its name, so that
  every place is serializable and a token's `nets[]` names its `template`.
  `Worker`: places `Todo` and `Done`, in this order, both of integers; one
  transition, `Work`, which takes the front of `Todo` (a `take` edge) and
  produces it unchanged into `Done`; a worker built with *n* jobs holds the
  integers `0` up to *n* less one in `Todo`, in that order, and nothing in
  `Done`. `Team`: places `Todo` and `Done` (integers) and `Helpers` (nets,
  stepping `take_turns`), in this order; one transition, `Plan`, from `Todo`
  to `Done` in the same way; built holding `0` in `Todo` and, in `Helpers`,
  one worker with two jobs. The outer net's places, in this order: `Late`
  (nets, stepping `outer_first`), `Ring` (nets, `take_turns`), `Early`
  (nets, `inner_first`), `Shelf` (nets, `passive`), then `Inbox` and
  `Outbox` (integers). A place of nets holds tokens that are each a net, so
  each token holds one inner net, named with the empty string (§12.1). Seed:
  `Late` one worker with one job, `Ring` one worker with two, `Early` one
  team, `Shelf` one worker with five, `Inbox` `0`, `1` and `2`, `Outbox`
  nothing. One outer transition, `Forward`, from `Inbox` to `Outbox` in the
  same way. No transition has a guard or a priority, and every net chooses
  by the default selector, so a net's own turn fires its first fireable
  transition. From the seed, a deep step a `step` (§12.3) fires, in this
  order: the team's `Plan` (path `[{"place": "Early", "token": t, "net":
  ""}]`, `t` the team's token id), since the inner-first team goes
  first and its own ring starts at the team; its helper's `Work` twice (path
  the team's step then `{"place": "Helpers", "token": h, "net": ""}`, `h`
  the helper's token id), the ring going on after the team and then the helper
  alone having work; then the outer net's ring, starting at the outer net:
  `Forward`, the ring worker's `Work`, `Forward`, `Work`, `Forward`; then the
  late worker's `Work`, outer first, once nothing else has a firing; and
  then nothing, so the tenth `step` answers `fired: false`, the shelf's
  worker keeping its five jobs. The transcript reads the outer state, whose
  topology shows each place's `stepping`, and the team's, addressed by path,
  whose `Helpers` shows `take_turns`; steps ten times; reads the outer state
  again; then resets and starts the net, which fires the same nine and stops
  with `execution_stopped {reason: "no_fireable_transitions"}`.
- The subnet places got their conformance net and transcript on 2026-11-21,
  `09_subnet_places.json` over `tests/protocol_nets/levels.py`. Its names,
  places, transitions, guards, template and seed are fixed here, since the
  transcript depends on them:

  **`levels`** ("Heroes enter two levels through one port and leave through
  another"), hosted `manual`, with no load parameters and no net parameters.
  Its one token type is `Hero`, `{name, fought}`, `name` a string and
  `fought` a boolean; every place of it is serializable, a hero's JSON form is
  that object, and its label is the runtime's own. The world's places, in
  this order: `Door` (`Hero`); `Level 1` and `Level 2`, subnet places, each
  holding a net the template `Level` builds, both with the default stepping
  rule, `inner_first`; and `Outside` (`Hero`). The template `Level` takes no
  parameters and builds a level holding no tokens, with places, in this
  order, `Lobby` (`Hero`, a port), `Arena` (`Hero`) and `Exit Hall` (`Hero`, a
  port), and transitions, in this order: `Walk In`, which takes the front of
  `Lobby` (a `take` edge) and produces it into `Arena` with `fought` set to
  `false`; `Fight`, which takes the front of `Arena` and produces it into
  `Arena` with `fought` set to `true`, guarded by the hero at the front of
  `Arena` having `fought` `false`; and `Win`, which takes the front of `Arena`
  and produces it unchanged into `Exit Hall`, guarded by the hero at the front
  of `Arena` having `fought` `true`. At most one of `Fight` and `Win` is
  fireable at a time. The world's transitions, in this order: `Enter`, from
  `Door` into the port `Lobby` of `Level 1`; `Climb`, from the port `Exit
  Hall` of `Level 1` into the port `Lobby` of `Level 2`; and `Leave`, from the
  port `Exit Hall` of `Level 2` into `Outside`; each takes the front of its
  place (a `take` edge) and produces the hero unchanged. Seed: `Door` holds
  one hero, `{"name": "Ada", "fought": false}`, and every other place is
  empty. No body fails, nothing has a priority, and every net chooses by the
  default selector. From the seed, a deep step a `step` (§12.3), the net fires
  `Enter`; level 1's `Walk In`, `Fight` and `Win` (path `[{"place": "Level
  1"}]`), the level being inner first; `Climb`; level 2's three; `Leave`; and
  then nothing. The transcript reads the world's state, whose topology lists
  the two subnet places with their ports and whose marking their `subnet`
  entries, then level 1's state by path and level 2's by nested id; steps
  four times, showing a firing of the world into a port (`Enter`, the pair in
  `produced` and `subnet_marking_versions`), firings of the level out of its
  port (`Walk In`, with `outer_marking_version` and the wrapper's version),
  wholly inside it (`Fight`) and into its port (`Win`, which makes `Climb`
  fireable); reads level 1's exit hall both ways, by the pair on the world and
  by its own name addressed to the level, the same token with the same id, and
  that token through the level with `get_token`; steps once more, to `Climb`,
  a firing of the world out of one level's port and into the other's, whose
  `fired` carries the versions of both levels; injects `{"name": "Bram",
  "fought": false}` into level 1's lobby by the pair on the world, and
  `{"name": "Cato", "fought": true}` into level 2's exit hall addressed to the
  level, which makes `Leave` fireable; queries the world, every match in a
  port; is refused three times, `get_place_tokens` naming `Level 1` without a
  `port` (`invalid_params`), `inject` naming the port `Arena` of `Level 1`,
  which is no port (`unknown_place`), and `get_place_tokens` naming the port
  `Lobby` of `Door`, an ordinary place (`unknown_place`); reads the log, whose
  world entries name the ports by the object; and resets. Since 2026-11-27
  the world, which marks no port and does not declare itself open, is
  closed (§12.7, stage two), and a closed net refuses a write from outside at
  the pair of a subnet's port, which is never one of its own ports: the
  `inject` of Bram by the pair on the world answers `closed_net` and adds
  nothing, while Cato's, addressed to level 2, landed at its port as before,
  so the query that follows matched two tokens where it had matched three.
  The net was unchanged; `09_subnet_places.json` was re-recorded. It was
  then the one shared transcript whose outcome depended on stage two itself:
  under the rule as it stood before, which the Rust library followed until
  2026-11-28, a world that marks no port was open and took Bram. Later that
  day a closed
  net came to shield the nets inside it in the Python library (§12.7), and
  the world stays closed: Cato's `inject`, addressed to level 2 by path, now
  answers `closed_net` too, and nothing is added or told, where it was told
  as level 2's `added` in a `nested` line, with `outer_marking_version`,
  then a `fireable` naming `Leave`, and answered `injected` with level 2's
  `path` and `nested_id`. `Leave` does not become fireable, and the query
  that follows matches one token, Ada in level 2's `Lobby`; the lines after
  it are as they were. The net is unchanged; `09_subnet_places.json` was
  re-recorded again. The Rust runner gives the same answers since
  2026-11-28, when its library built stage two and the shield.
- Groups (§5.1) got their conformance net and transcript on 2026-11-21,
  `11_groups.json` over `tests/protocol_nets/groups.py`: a net with two
  groups, a transition in each, a place in no group, and a subnet place in one
  of the groups whose subnet declares a group of its own. Its names, places,
  transitions, groups, template and seed are fixed here, since the transcript
  depends on them:

  **`groups`** ("Letters are sorted in one group and packed in another, into
  a box that seals them in a group of its own"), hosted `manual`, with no
  load parameters and no net parameters. Every place of it, in the net and in
  its subnet, holds strings and is serializable; a letter's JSON form is the
  string, and its label is the runtime's own. The net's places, in this
  order: `Inbox`, in no group; `Sorted`, in the group `Sorting`; and `Box`, a
  subnet place in the group `Packing`, holding a net the template `Box`
  builds, with the default stepping rule, `inner_first`. The net's
  transitions, in this order: `Sort`, in `Sorting`, which takes the front of
  `Inbox` (a `take` edge) and produces it unchanged into `Sorted`; and
  `Pack`, in `Packing`, which takes the front of `Sorted` and produces it
  unchanged into the port `Tray` of `Box`. The net's groups, in this order:
  `Sorting` (`Sorted` and `Sort`) and `Packing` (`Box` and `Pack`). The
  template `Box` takes no parameters and builds a net holding no tokens, with
  places, in this order, `Tray` (a port, in the group `Sealing`) and `Sealed`
  (in no group); one transition, `Seal`, in `Sealing`, which takes the front
  of `Tray` and produces it unchanged into `Sealed`; and one group, `Sealing`
  (`Tray` and `Seal`). Seed: `Inbox` holds one letter, `"Letter"`, and every
  other place is empty. No transition has a guard or a priority, no body
  fails, and every net chooses by the default selector. The transcript reads
  `describe`, whose one net is `{name: "groups", description, mode:
  "manual", params: []}`; loads the net; reads its state, whose topology
  lists `groups` `["Sorting", "Packing"]`, `group` on `Sorted`, `Box`,
  `Sort` and `Pack` and none on `Inbox`, and `Box`'s one port, `Tray`,
  without a `group`, since that group is the subnet's; reads the subnet's
  state by path `[{"place": "Box"}]`, whose `net` and `template` are `Box`
  and whose topology lists `groups` `["Sealing"]`, `group` on `Tray`, which
  carries `port: true` as well, and on `Seal`, and none on `Sealed`; steps
  once, which fires `Sort`, the box being at rest, in lines that name no
  group, after which `Pack` alone is fireable; and resets. No other
  conformance net declares a group, so no other transcript carries `groups`
  or `group`.
- Failed firings got their conformance net and transcript on 2026-11-22,
  `12_failures.json` over `tests/protocol_nets/workshop.py`: a firing that
  fails and loses its token, one that fails and gives it back, and each of
  the two for a firing that took its token from a port place of a subnet.
  Its names, places, transitions, template, load parameter and seed are
  fixed here, since the transcript depends on them:

  **`workshop`** ("Pots are glazed on a bench and unloaded from a kiln, and
  a cracked pot fails the firing that holds it"), hosted `manual`, with one
  load parameter and no net parameters. Every place of it, in the net and in
  its subnet, holds strings and is serializable; a pot's JSON form is the
  string, and its label is the runtime's own. The net's places, in this
  order: `Bench`; `Kiln`, a subnet place holding a net the template `Kiln`
  builds, with the default stepping rule, `inner_first`; and `Shelf`. The
  template `Kiln` takes no parameters and builds a net holding no tokens,
  with one place, `Hatch`, a port, and no transition. The net's transitions,
  in this order: `Glaze`, which takes the front of `Bench` (a `take` edge)
  and produces it unchanged into `Shelf`; and `Unload`, which takes the
  front of the port `Hatch` of `Kiln` and produces it unchanged into
  `Shelf`. Each body fails for a pot whose text begins with `"Cracked"` (the
  Python body raises, the Rust body returns an error) and hands any other
  pot on. The load parameter `restore`, a boolean that is not required and
  defaults to `false`, says whether a failed firing puts back what it took:
  the Python library sets that for a whole net (`restore_tokens_on_failure`)
  and the Rust core for each transition, so the Rust net gives both
  transitions the parameter's value. Seed: every place empty; the transcript
  brings each pot in with `inject`, so that at most one transition is
  fireable at a time. No transition has a guard or a priority, and every net
  chooses by the default selector. The transcript reads `describe`, whose
  one net lists the parameter as
  `{name: "restore", type_name, required: false, default: false}`; loads the
  net with no parameters; injects `"Cracked bowl"` into `Bench` and steps,
  `Glaze` failing with `restored: false`, after which the state shows the
  bowl gone; injects `"Cracked jug"` into the port by the pair and steps,
  `Unload` failing with `restored: false`, its `launched` carrying
  `subnet_marking_versions` and its `failed` none, since it put nothing back
  (§12.7), after which the port is empty; reads the log, two entries with
  `outcome: "failed"`, `produced: []`, the `error` and `restored: false`;
  loads the net again with `{"restore": true}`, generation 2; injects
  `"Cracked cup"` and then `"Plate"` into `Bench` and steps, `Glaze` failing
  with `restored: true` and no `fireable` after it, the set being the same,
  after which the state shows the cup back at the front of `Bench`, before
  the plate, with its id; disables `Glaze`, so that only `Unload` can fire
  next; injects `"Cracked vase"` by the pair and steps, `Unload` failing
  with `restored: true`, its `failed` carrying `subnet_marking_versions`,
  since it put the vase back into the port; reads the state of the net and
  of the kiln by path `[{"place": "Kiln"}]`, the vase in `Hatch` with its id
  in both; and reads the log, which starts again at `seq` 1 after the second
  `load`, two entries with `restored: true`. A failed firing is not folded
  (above), so each failure stands as its `launched` then its `failed`, the
  step's answer carrying `failed: true`. Every failure in it is a firing of
  the loaded net with no mutate edge, which both runners report in those two
  pieces; a failure inside an inner net, or of a body with a mutate or a
  read edge, is
  one `failed` from the Rust runner (§6.3) and two pieces from the Python
  runner, so no shared transcript holds one. Since 2026-11-27 `Bench` is a
  port, where the transcript injects pots, since a net that does not declare
  itself open takes tokens from outside only at its ports (§12.7, stage
  two), and the transcript brings `"Cracked jug"` and `"Cracked vase"` into
  the kiln's `Hatch` with `inject {place: "Hatch", path: [{"place":
  "Kiln"}], token}`, addressed to the kiln, whose port it is, where it named
  the pair on the workshop, which the workshop, closed, refused. Each of the
  two is now told as the kiln's `added` in a `nested` line, with
  `outer_marking_version`, and answered with the kiln's `path` and
  `nested_id`, where it was an `added` naming the pair with
  `subnet_marking_versions`; the firings are as before.
  `12_failures.json` was re-recorded, its topologies showing `port: true`
  on `Bench`. Later that day a closed net came to shield the nets inside it
  in the Python library (§12.7), which refuses an `inject` into the kiln
  while the workshop is closed, however it is addressed. So the workshop
  declares itself open, and its topology shows `open: true`; the kiln stays
  closed, and takes the two pots at `Hatch` because `Hatch` is its port.
  The transcript keeps addressing the kiln by path (by the pair on the open
  workshop they would land as well), and everything it sends and is told is
  as before. `12_failures.json` was re-recorded again, its four topologies
  of the workshop showing `open: true`.
- A subnet's port seen from
  outside got its conformance net and transcript on 2026-11-22,
  `13_ports_from_outside.json` over `tests/protocol_nets/cellar.py`: a port
  holding tokens while the net around it is read, a port's token changed by
  that net and told as `mutated`, `removed` and `hidden`, a filter and a
  `distinct` naming the port by its pair, a connection filter set on the
  subnet, and a port's tokens read and injected by the pair and read through
  the subnet. Its names, places, transition, key, template and seed are
  fixed here, since the transcript depends on them:

  **`cellar`** ("Bottles age on a rack in a cellar that the house reaches
  through its port"), hosted `manual`, with no load parameters and no net
  parameters. Its one token type is `Bottle`, `{name, years}`, `name` a
  string and `years` an integer; every place of it, in the net and in its
  subnet, holds bottles, is serializable and declares one key, `years`, the
  bottle's `years`; a bottle's JSON form is that object, and its label is
  the runtime's own. The net's places, in this order: `Table`, holding
  `{"name": "Claret", "years": 4}`; and `Cellar`, a subnet place holding a
  net the template `Cellar` builds, with the default stepping rule,
  `inner_first`. The template `Cellar` takes no parameters and builds a net
  with one place, `Rack`, a port, holding `{"name": "Rioja", "years": 0}`,
  and no transition. The net's one transition, `Age`, has one input edge, a
  `mutate` edge on the port `Rack` of `Cellar`, which hands its body the
  bottle at the front of the rack; the body adds one to that bottle's
  `years`, in place, and the transition has no output. `Age` has no guard
  and no priority, so it is fireable whenever the rack holds a bottle and
  the net never quiesces, and every net chooses by the default selector. The
  transcript reads `describe` and loads the net; reads the state, whose
  topology lists `Rack`, with its `key_names`, in the `ports` of `Cellar`,
  and whose marking shows Rioja in the port with its keys; steps, `Age`
  making Rioja 1 year old, told as a `mutated` naming the pair, with its
  keys and `subnet_marking_versions`, then the firing as a `fired` that
  consumed and produced nothing; sets the subnet's connection filter, a
  `set_filter` addressed by path `[{"place": "Cellar"}]` keeping `years` 1,
  answered with the subnet's version; injects
  `{"name": "Merlot", "years": 0}` by the pair, which the subnet's filter
  hides, told as `hidden {kind: "added", place, port}` with
  `subnet_marking_versions` and answered with the id the subnet minted;
  reads the state of the net, whose port shows `count` 2, `matching` 1 and
  Rioja alone, and the port by the pair with `get_place_tokens`, the same;
  reads Rioja through the subnet with `get_token`, and Merlot likewise,
  `unknown_token` since the subnet's filter hides it; queries the net with
  no `filter`, Claret on the table and Rioja in the port, the port projected
  by the subnet's filter; queries with the filter
  `{"places": [{"place": "Cellar", "port": "Rack"}]}`, both bottles of the
  rack, a query's own filter applying alone; asks `distinct` of `years` with
  the same `places`, `[1, 0]`, from every token of the port; steps twice,
  `Age` making Rioja 2, out of the filter's view, told as a `removed` naming
  the pair, and then 3, still hidden, told as
  `hidden {kind: "mutated", place, port}`, each with
  `subnet_marking_versions` and each before its `fired`; reads the subnet's
  state by path, its `Rack` with `count` 2, `matching` 0 and no tokens;
  clears the subnet's filter; and reads the port by the pair, Rioja at 3
  years and then Merlot at 0. `Age`'s body has a mutate edge, so the Rust
  runner reports each firing of it in one piece, its `mutated` (or the
  `removed` or `hidden` standing in for it) then `fired`, and the Python
  runner in two, with that line between them; both folds give the same lines
  (above). Since 2026-11-27 the house, which marks no port and did not
  declare itself open, was closed (§12.7, stage two) and refused a write
  from outside at the pair of the cellar's port, so the transcript injected
  Merlot with `inject {place: "Rack", path: [{"place": "Cellar"}], token}`,
  addressed to the cellar, whose port it is: the cellar's filter hid it,
  told as the cellar's `hidden {kind: "added", place}` in a `nested` line
  with `outer_marking_version`, where it was `hidden {kind: "added", place,
  port}` with `subnet_marking_versions`, and the answer carried the
  cellar's `path` and `nested_id` beside the id the cellar minted. The net
  was unchanged and so was everything after; `13_ports_from_outside.json`
  was re-recorded. Later that day a closed net came to shield the nets
  inside it in the Python library (§12.7), which refuses that `inject` too
  while the house is closed. So the house declares itself open, and its
  topology shows `open: true`; the cellar stays closed, and takes Merlot at
  `Rack` because `Rack` is its port. The transcript went back to injecting
  Merlot by the pair on the house, `inject {place: "Cellar", port: "Rack",
  token}`, told and answered as it was before 2026-11-27: `hidden {kind:
  "added", place, port}` with `subnet_marking_versions`, and an answer with
  the house's version and the id the cellar minted, without `path` or
  `nested_id`. So the shared set again holds a token added from outside and
  told by the port pair, here as the `hidden {kind: "added"}` that stands in
  for an `added` under the subnet's filter. Everything else is as it
  was; `13_ports_from_outside.json` was re-recorded again, its two
  topologies of the house showing `open: true`.
- A subnet inside a net that a token carries got its conformance net and
  transcript on 2026-11-22, `14_subnet_in_a_token.json` over
  `tests/protocol_nets/harbour.py`: the subnet's path through the token's
  step, its nested id, reading and stepping it, its path as the token moves,
  and its end when the token is consumed (§12.1, §12.6). Its names, places,
  transitions, templates and seed are fixed here, since the transcript
  depends on them:

  **`harbour`** ("A ship stows its crate in its hold, sails and is
  scrapped"), hosted `manual`, with no load parameters and no net
  parameters. The net's places, in this order: `Quay` and `Sea`, places of
  nets (nested, serializable, with the default stepping rule,
  `inner_first`). A place of nets holds tokens that are each a net, so each
  token holds one inner net, named with the empty string (§12.1). Two
  templates build its inner nets, `Ship` and `Hold`, each taking no
  parameters and each net stamped with its template's name; the transcript
  never asks for a ship's JSON form. `Ship`: places, in this order, `Deck`
  (strings, serializable), holding `"Crate"`, and `Hold`, a subnet place
  holding a net the template `Hold` builds, with the default stepping rule,
  `inner_first`; one transition, `Stow`, which takes the front of `Deck` (a
  `take` edge) and produces it unchanged into the port `Hatch` of `Hold`.
  `Hold`: places, in this order, `Hatch`, a port, and `Bay`, both of
  strings, serializable and empty; one transition, `Settle`, from `Hatch` to
  `Bay` in the same way. The net's transitions, in this order: `Sail`, which
  takes the front of `Quay` and produces it unchanged into `Sea`, the ship's
  nets going with it; and `Scrap`, which takes the front of `Sea` and has no
  output. Seed: `Quay` one ship, `Sea` nothing. No transition has a guard or
  a priority, no body fails, and every net chooses by the default selector.
  From the seed, a deep step a `step` (§12.3), the net fires the ship's
  `Stow` (path `[{"place": "Quay", "token": s, "net": ""}]`, `s` the ship's
  token id), its hold being at rest; the hold's `Settle` (path that step
  then `{"place": "Hold"}`), the hold being inner first in the ship; `Sail`,
  the ship being at rest; `Scrap`; and then nothing. The transcript reads
  `describe` and loads the net; reads the state of the net, whose ship's
  `nets[]` names its one net, template `Ship`, `count` 1; reads the ship by
  path, whose marking gives `Hold` as `{subnet, ports}` with the subnet's
  path running through the ship's step; and the hold by that path, whose
  `net` is `Hold` and `template` `Hold`; steps, `Stow` putting the crate
  into the port, its `nested` `fired` carrying `subnet_marking_versions` for
  `Hold` and its wrapper the loaded net's version, unchanged, then the
  ship's `fireable` before the hold's; reads the net, where the ship's
  `nets[]` now counts 0, since a net counts the tokens of its own places and
  the crate is in a port of its hold (§12.2, §12.7), and the ship, whose
  `Hold` counts 1 with the crate in `Hatch`; steps, `Settle` taking the
  crate out of the port, its `fired` carrying `outer_marking_version`, the
  ship's new version, and its wrapper the loaded net's, unchanged; reads the
  hold by nested id, and the ship's log by path, both inner firings with
  their paths and nested ids; steps, `Sail` taking the ship and putting it
  into `Sea` with a new token id; reads the hold's `Bay` by nested id,
  answered with the hold's new path, through `Sea` and the ship's new id,
  and the hold by its old path, `unknown_net`; steps, `Scrap` consuming the
  ship; reads the hold and the ship by nested id, each `unknown_net`; steps,
  `fired: false`; and reads the whole log, the inner firings' entries
  keeping their paths as they stood.
- Names that hold any character (§2) got their conformance net and
  transcript on 2026-11-22, `15_odd_names.json` over
  `tests/protocol_nets/odd_names.py`: places, transitions, a port, a subnet
  place and a template whose names hold a slash, a hash, a space and a
  double quote, addressed by path and carried in requests, results,
  notifications and the log. Its names, places, transitions, template and
  seed are fixed here, since the transcript depends on them. Each name is
  exactly the text between its backticks below: its quotes are the double
  quote character, the port's apostrophe is U+0027, and its spaces are
  single spaces.

  **`odd-names`** ("Every name holds a slash, a hash, a space and a double
  quote"), hosted `manual`, with no load parameters and no net parameters.
  Every place of it, in the net and in its subnet, holds strings and is
  serializable; a memo's JSON form is the string, and its label is the
  runtime's own. The net's places, in this order: `Inbox #1 / "new"`,
  holding `"Memo"`; and `Cabinet "C" #2/3`, a subnet place holding a net the
  template `Cabinet #9 / "steel"` builds, with the default stepping rule,
  `inner_first`. The template takes no parameters and builds a net holding
  no tokens, with places, in this order, `Clerk's tray #4 / "in"`, a port,
  and `Folder "D" #5/6`, and one transition, `Sort #2 / "A-Z"`, which takes
  the front of the tray (a `take` edge) and produces it unchanged into the
  folder. The net's one transition, `File it #1 / "now"`, takes the front of
  `Inbox #1 / "new"` and produces it unchanged into the port
  `Clerk's tray #4 / "in"` of `Cabinet "C" #2/3`. No transition has a guard
  or a priority, no body fails, and every net chooses by the default
  selector. The transcript reads `describe` and loads the net; reads the
  state, its names in the topology, as keys of `transitions` and of the
  marking, in the edges' `place`, `port` and `transition`, and in the
  subnet's `path` and `template`; reads the subnet by path
  `[{"place": "Cabinet \"C\" #2/3"}]`, whose `net` is the subnet place's
  name; is refused three times, a path whose step names `Cabinet "C" #2`,
  the name cut at its slash, and one naming `Cabinet 'C' #2/3`, with
  apostrophes for its quotes, each `unknown_net`, and a `path` given as the
  text `Cabinet "C" #2/3`, which is no list, `invalid_params`; steps,
  `File it #1 / "now"` putting the memo into the port, its `fired` naming
  the port by the pair and carrying `subnet_marking_versions` under the
  subnet place's name; reads the port by the pair; steps, the subnet's
  `Sort #2 / "A-Z"`, in a `nested` line whose path names the subnet place;
  reads the folder addressed to the subnet and the memo there through the
  subnet with `get_token`; disables `File it #1 / "now"`, injects `"Note"`
  into the inbox and enables it again, `toggled` naming it each time and
  `fireable` naming it at the end; reads the state, whose progress names it
  in `last_fired` and `fired_counts`; and reads the log, both firings with
  their names and the inner one with its path. Since 2026-11-27
  `Inbox #1 / "new"` is a port, where the transcript injects the note, since
  a net that does not declare itself open takes tokens from outside only at
  its ports (§12.7, stage two); `15_odd_names.json` was re-recorded, its
  topologies showing `port: true` on the inbox.
- Keyed edges that choose their token by another input (§13.2, §13.5) got
  their conformance net and transcript on 2026-11-23,
  `16_keyed_by_input.json` over `tests/protocol_nets/couriers.py`: the take
  and the mutate form of a bound edge, a source token with no match passed
  over and left where it was, a firing that fails and puts both its tokens
  back, and a client's `query` and `set_filter` with the clause refused. Its
  names, places, transitions, keys and seed are fixed here, since the
  transcript depends on them:

  **`couriers`** ("Orders are loaded onto the courier they name, and a call
  sends that courier out"), hosted `manual`, with no load parameters and no
  net parameters. Three token types, each with its object as its JSON form
  and a label of the runtime's own: `Courier`, `{name, parcels}`, `name` a
  string and `parcels` an integer; `Order`, `{item, courier}`, both
  strings; and `Call`, `{courier}`, a string. The net's places, in this
  order, all serializable: `Couriers` (`Courier`, declaring one key, `name`,
  the courier's `name`), `Orders` (`Order`, declaring one key, `courier`,
  the order's `courier`), `Calls` (`Call`, declaring one key, `courier`, the
  call's `courier`), `Loaded` (`Order`, no keys) and `On Road` (`Courier`,
  no keys). Its transitions, in this order, each declaring its source edge
  before its bound edge, so that its `consumed` lists the source first:
  `Load`, which takes the front of `Orders` (a `take` edge) and hands its
  body, live, the courier the order names (a `mutate_where` edge on
  `Couriers` whose filter is the one clause `{"key": "name", "input":
  {"place": "Orders", "key": "courier"}}`), adds one to that courier's
  `parcels`, in place, and produces the order unchanged into `Loaded`; and
  `Dispatch`, which takes the front of `Calls` (a `take` edge) and takes the
  courier the call names (a `take_where` edge on `Couriers` whose filter is
  the one clause `{"key": "name", "input": {"place": "Calls", "key":
  "courier"}}`), fails for a courier whose `parcels` is 0, naming the courier
  (the Python body raises, the Rust body returns an error), and otherwise
  produces the courier unchanged into `On Road`; the call produces nothing.
  A failed firing puts back what it took: the Python library sets that for
  a whole net (`restore_tokens_on_failure`) and the Rust core for each
  transition, so the Rust net sets it on both. Seed: `Couriers` holds
  `{"name": "Ada", "parcels": 0}`, `{"name": "Ben", "parcels": 0}` and
  `{"name": "Dot", "parcels": 0}`, `Orders` holds `{"item": "Lamp",
  "courier": "Cleo"}`, `{"item": "Book", "courier": "Ben"}` and `{"item":
  "Kite", "courier": "Ada"}`, each in that order, and every other place is
  empty. No transition has a guard or a priority, and the net chooses by the
  default selector. The transcript reads `describe`, whose one net is
  `{name: "couriers", description, mode: "manual", params: []}`, and loads
  the net; reads the state, whose topology shows both clauses on their edges
  and whose `Load` alone is fireable; steps, `Load` passing over the lamp,
  whose courier is not there, and loading the book onto Ben, told as Ben's
  `mutated` then the firing, which consumed the book; steps, `Load` loading
  the kite onto Ada, after which nothing is fireable; steps, `fired: false`;
  reads `Orders` with `get_place_tokens`, the lamp still there with the id it
  had at load; is refused twice, a `query` and then a `set_filter` whose
  filter is `{"clauses": [{"key": "name", "input": {"place": "Orders",
  "key": "courier"}}]}`, each `invalid_params`; injects `{"courier": "Ben"}`
  into `Calls`, which makes `Dispatch` fireable; steps, `Dispatch` taking the
  call and Ben, from between Ada and Dot, and producing Ben into `On Road`;
  injects `{"courier": "Dot"}` into `Calls`; steps, `Dispatch` failing with
  `restored: true`, since Dot has nothing to carry; reads the state, the call
  back at the front of `Calls` and Dot at the front of `Couriers`, before
  Ada, each with its id; injects `{"name": "Cleo", "parcels": 0}` into
  `Couriers`, which makes `Load` fireable beside `Dispatch`; and steps,
  `Load`, declared first, loading the lamp onto Cleo. `Load` has a mutate
  edge, so the Rust runner reports each firing of it in one piece and the
  Python runner in two, and both folds give the same lines (above);
  `Dispatch` has none, so its failure stands as its `launched` then its
  `failed` in both. Since 2026-11-27 `Couriers` and `Calls` are ports,
  where the transcript injects Cleo and the calls, since a net that does not
  declare itself open takes tokens from outside only at its ports (§12.7,
  stage two); `16_keyed_by_input.json` was re-recorded, its topologies
  showing `port: true` on both.
- Read edges (§5.1) got their conformance net and transcript on 2026-11-23,
  `17_read_edges.json` over `tests/protocol_nets/roll_call.py`: the three
  read kinds on a place of tokens that carry nets, each read where it lies,
  a `read_where` edge bound to another input (§13.5), and the tokens read
  keeping their ids, and their nets their nested ids, with no line telling
  of them. Its names, places, transitions, keys, template and seed are fixed
  here, since the transcript depends on them:

  **`roll-call`** ("A roll call reads the squads in the barracks without
  taking them"), hosted `manual`, with no load parameters and no net
  parameters. A squad is a net that the template `Squad` builds, which
  takes no parameters and builds a net with one place, `Members`, of
  strings, serializable, holding no tokens, and no transitions; each squad
  of the seed is built from the template and then given its members, put
  into its `Members` in order. A squad's leader is its first member, or
  `""` for a squad with none, its size is the number of its members, and a
  roll line writes a squad as `<leader> <size>`, such as `Ada 2`. The net's
  places, in this order: `Barracks`, a place of nets (nested, serializable
  through the template, with the default stepping rule, `inner_first`),
  whose tokens are squads, each holding one inner net, named with the empty
  string (§12.1), declaring one key, `leader`, the squad's leader; `Calls`
  and `Checks`, of strings, serializable; `Inspections`, of `Inspection`,
  `{leader}`, a string, with its object as its JSON form, serializable,
  declaring one key, `leader`, the inspection's `leader`; and `Roll`, of
  strings, serializable. Labels are the runtime's own. Its transitions, in
  this order, each declaring its `take` edge first and producing one string
  into `Roll`: `Call the Roll`, which takes the front of `Calls` (a `take`
  edge) and reads every squad in `Barracks` (a `read_all` edge), and
  produces the caller, then `": "`, then each squad, oldest first, joined by
  `", "`, or the caller then `": nobody"` when there is none, such as
  `"Sarge: Ada 2, Cy 1"`; `Check the Front`, which takes the front of
  `Checks` (a `take` edge) and reads the front squad (a `read` edge), and
  produces `"<checker>: <leader> <size>"`, such as `"Corporal: Ada 2"`; and
  `Inspect`, which takes the front of `Inspections` (a `take` edge) and
  reads the squad that inspection names (a `read_where` edge on `Barracks`
  whose filter is the one clause `{"key": "leader", "input": {"place":
  "Inspections", "key": "leader"}}`), and produces
  `"Inspected <leader> <size>"`, such as `"Inspected Cy 1"`. No transition
  has a guard or a priority, no body fails, and the net chooses by the
  default selector. Seed: `Barracks` holds two squads, the first with the
  members `"Ada"` and `"Ben"`, the second with `"Cy"`, and every other place
  is empty. A squad's net has no transitions, so deep stepping fires
  nothing in it. The transcript reads `describe`, whose one net is
  `{name: "roll-call", description, mode: "manual", params: []}`, and loads
  the net; reads the state, whose topology shows the `read_all`, `read` and
  `read_where` edges, the last with its clause, and whose marking shows each
  squad with its `keys` and its `nets[]` entry, template `Squad`, its nested
  id and `count` 2 and 1, and nothing fireable; injects `"Sarge"` into
  `Calls` and steps, `Call the Roll` consuming the call alone and producing
  `"Sarge: Ada 2, Cy 1"`, with no line about a squad; injects `"Corporal"`
  into `Checks` and steps, `Check the Front` producing `"Corporal: Ada 2"`;
  injects `{"leader": "Cy"}` into `Inspections` and steps, `Inspect`
  producing `"Inspected Cy 1"`; reads the state, both squads where they
  were, with the same token ids and the same nested ids, and `Roll` holding
  the three lines; and queries with the filter `{"places": ["Roll"]}`, whose
  matches' `json` pins the three lines in order. Every transition has a
  read edge, so the Rust runner reports each firing in one piece and the
  Python runner in two, and both folds give the same lines (above). Since
  2026-11-27 `Calls`, `Checks` and `Inspections` are ports, where the
  transcript injects, since a net that does not declare itself open takes
  tokens from outside only at its ports (§12.7, stage two); and the template
  `Squad` takes the squad's members, which its `Members` starts with, in
  order, where a squad was built empty and then given them, a write from
  outside at `Members`, which is no port, that a closed squad refuses. Built
  with none, as a saved squad is rebuilt before its marking is loaded
  (§12.5), it holds none; it still has no net parameters, so nothing on the
  wire shows the change. `17_read_edges.json` was re-recorded, its topology
  showing `port: true` on the three places.
- Ports on a net that a token carries, and the ports an edge reaches (§5.1,
  §12.7), got their conformance net and transcript on 2026-11-23,
  `18_ports_on_a_token.json` over `tests/protocol_nets/trays.py`: a token
  whose net marks two places as ports, that net's own topology read by path
  showing `port` on both, and outer edges that each declare the port their
  body reaches with `reaches`, which changes nothing about these firings,
  each body writing the port its edge names (§5.1). Its names, places, transitions, template, guard and seed are
  fixed here, since the transcript depends on them:

  **`trays`** ("A unit is handed an order through one tray and its shots
  are collected from another"), hosted `manual`, with no load parameters and
  no net parameters. A unit is a net that the template `Unit` builds, which
  takes no parameters and builds a net with places, in this order, `Orders
  In` and `Shots Out`, both of strings, serializable, both ports and both
  empty, and one transition, `Fire`, which takes the front of `Orders In` (a
  `take` edge) and produces `"Shot: <order>"` into `Shots Out`, such as
  `"Shot: Hold the bridge"`. The net's places, in this order: `Orders`, of
  strings, serializable; `Field`, a place of nets (nested, serializable
  through the template, with the default stepping rule, `inner_first`),
  whose tokens are units, each holding one inner net, named with the empty
  string (§12.1); and `Reports`, of strings, serializable. Labels are the
  runtime's own. Its transitions, in this order: `Hand Over`, which takes
  the front of `Orders` (a `take` edge, declared first) and hands its body,
  live, the front unit of `Field` (a `mutate` edge whose `reaches` is
  `["Orders In"]`), puts the order into the unit's `Orders In`, and has no
  output; and `Collect`, which hands its body the front unit of `Field` (a
  `mutate` edge whose `reaches` is `["Shots Out"]`), takes every shot out of
  the unit's `Shots Out`, oldest first, and produces them into `Reports` as
  a batch, with the guard that the front unit's `Shots Out` holds at least
  one shot. No transition has a priority, no body fails, and every net
  chooses by the default selector. Seed: `Field` holds one unit, built from
  the template and empty, and every other place is empty. The transcript
  reads `describe`, whose one net is `{name: "trays", description, mode:
  "manual", params: []}`, and loads the net; reads the state, whose
  topology shows `reaches` on both `mutate` edges and no ports on `Field`,
  and whose marking shows the unit with its `nets[]` entry, template `Unit`,
  its nested id and `count` 0, with nothing fireable; reads the unit by path,
  `[{"place": "Field", "token": u, "net": ""}]` with `u` the unit's token
  id, whose topology shows `port: true` on `Orders In` and on `Shots Out`,
  and its `Fire`; injects `"Hold the bridge"` into `Orders`, which makes
  `Hand Over` fireable; steps, `Hand Over` putting the order into the
  unit's `Orders In`, told as the unit's net's `added` in a `nested` line,
  then the unit's `mutated`, then the firing, which consumed the order and
  produced nothing, then the net's `fireable`, now empty, and the unit's net's,
  naming `Fire`; steps, the unit's `Fire`, its net being inner first, in a
  `nested` line, after which `Collect` is fireable; steps, `Collect` taking
  the shot out of the unit's `Shots Out`, told as the unit's net's `removed`
  in a `nested` line, then the unit's `mutated`, then the firing, which
  consumed nothing and produced the shot into `Reports`; reads the unit by
  the same path, both its trays empty; and queries with the filter
  `{"places": ["Reports"]}`, whose one match's `json` pins `"Shot: Hold the
  bridge"`. `Hand Over` and `Collect` have a mutate edge and `Fire` fires
  inside a token's net, so the Rust runner reports each firing in one piece
  and the Python runner in two, the `nested` and `mutated` lines of an outer
  firing standing between its pieces, and both folds give the same lines
  (above). Since 2026-11-27 the net's own `Orders` is a port, where the
  transcript injects the order, since a net that does not declare itself
  open takes tokens from outside only at its ports (§12.7, stage two);
  `18_ports_on_a_token.json` was re-recorded, its topology showing `port:
  true` on `Orders`.
- Closed nets (§5.1, §6.4, §12.7) got their conformance net and transcript
  on 2026-11-23, `19_closed_nets.json` over
  `tests/protocol_nets/post_office.py`: a net a token carries that marks a
  port, and so is closed, beside the same net declared open; an outer body
  that writes at the closed net's port and lands, and one that writes to its
  other place and fails; and an `inject` by path at that port that lands,
  one at the other place that is refused with `closed_net`, and the same
  `inject` into the open net, which lands (addressed by nested id since
  2026-11-27, below). Its
  names, places, transitions, templates and seed are fixed here, since the
  transcript depends on them:

  **`post-office`** ("Letters are delivered to a post's inbox, and a forgery
  written into its ledger is refused"), hosted `manual`, with no load
  parameters and no net parameters. A post is a net that the template `Post`
  or the template `Open Post` builds, each taking no parameters and building
  a net with places, in this order, `Inbox`, a port, and `Ledger`, not a
  port, both of strings, serializable and empty, and no transitions. A
  `Post` marks a port, so it is closed; an `Open Post` is the same net
  declared open. (Since 2026-11-27 a `Post` would be closed without its
  port too, as every net that does not declare itself open is, §12.7; the
  net and its transcript were unchanged by that.) The net around the posts
  declares itself open (since later on 2026-11-27, below). The net's
  places, in this order:
  `Letters` and `Forgeries`, of strings, serializable; and `Posts`, a place of nets (nested,
  serializable through the templates, with the default stepping rule,
  `inner_first`), whose tokens are posts, each holding one inner net, named
  with the empty string (§12.1). Labels are the runtime's own. Its
  transitions, in this order: `Deliver`, which takes the front of `Letters`
  (a `take` edge, declared first) and hands its body, live, the front post of
  `Posts` (a `mutate` edge whose `reaches` is `["Inbox"]`), puts the letter
  into the post's `Inbox`, and has no output; and `Forge`, which takes the
  front of `Forgeries` (a `take` edge, declared first) and the front post of
  `Posts` (a `take` edge), puts the forgery into the post's `Ledger`, and
  would produce the post into `Posts` had that landed. The net restores
  nothing on failure (the Python library's `restore_tokens_on_failure` is
  off, and the Rust core restores nothing for either transition), so a
  failed firing loses what it took. A refusal in a consuming firing costs
  what any failure costs: the tokens it took, unless the net restores them,
  and the Rust core cannot restore a token that carries a net. No transition
  has a guard or a priority, and
  every net chooses by the default selector. Seed: `Letters` holds
  `"Dear Ada"`, `Forgeries` holds `"IOU"`, and `Posts` holds a post built by
  `Post` and then one built by `Open Post`, both empty. A post has no
  transitions, so deep stepping fires nothing in it. The transcript reads
  `describe`, whose one net is `{name: "post-office", description, mode:
  "manual", params: []}`, and loads the net; reads the state, whose marking
  shows each post with its `nets[]` entry, template `Post` and then
  `Open Post`, its nested id and `count` 0, with both transitions fireable;
  reads the first post by path, `[{"place": "Posts", "token": p, "net": ""}]`
  with `p` its token id, whose topology shows `port: true` on `Inbox` and no
  `open`, and the second post likewise, whose topology shows `open: true`;
  steps, `Deliver` putting the letter into the first post's `Inbox`, told as
  that post's net's `added` in a `nested` line, then the post's `mutated`,
  then the firing, which consumed the letter and produced nothing, then
  `fireable` naming `Forge` alone; injects `"Note"` into the first post's
  `Inbox` by its path, told as the post's net's `added` in a `nested` line
  and answered `injected` with the path and the nested id; injects `"Note"`
  into the first post's `Ledger` by the same path, answered with the error
  `closed_net` and nothing told; injects `"Note"` into the second post's
  `Ledger` by its path (by its nested id since 2026-11-27, below), which
  lands, since that post is open; reads the
  first post by path, its `Inbox` holding the letter and then the note, and
  its `Ledger` empty; steps, `Forge` taking the forgery and the first post
  and failing as its body puts the forgery into the post's `Ledger`, told as
  its `launched` then its `failed` with `restored: false` and no line from
  the post's net, then `fireable`, now empty, the step's answer carrying
  `failed: true`; and reads the state, `Letters` and `Forgeries` empty and
  `Posts` holding the open post alone, its `count` 1. `Deliver` has a
  mutate edge, so the Rust runner reports its firing in one piece and the
  Python runner in two, the `nested` and `mutated` lines standing between
  the pieces, and both folds give the same lines (above); `Forge` has none,
  so its failure stands as its `launched` then its `failed` in both. Later
  on 2026-11-27 a closed net came to shield the nets inside it in the Python
  library (§12.7), the nets its tokens carry included, which refuses every
  `inject` into a post, by path or by nested id, while the net around the
  posts is closed. So the net declares itself open, and its own topology
  shows `open: true`, in the first and the last state the transcript reads;
  each post is left to its own rule, and the three injects answer as
  before: the note lands at the first post's `Inbox`, its port, is refused
  at its `Ledger` with `closed_net`, and lands at the second post's
  `Ledger`. The third names the second post by its nested id, `inject
  {place: "Ledger", nested_id, token}`, the nested id first given by the
  post's `nets[]` entry in the state the transcript reads first, where it
  named the post by path; it is told and answered as before, the `nested`
  line and the answer carrying the post's `path` and `nested_id`. So the
  shared transcripts hold an `inject` by nested id that lands, beside the
  one `05_nested_nets.json` shows refused. The first two stay by path. The
  bodies are not affected, so `Deliver` and `Forge` fire and fail as
  before. `19_closed_nets.json` was re-recorded, its two topologies of the
  net showing `open: true`.
- Stage two of the rule on closed nets (§12.7), built in the Python library
  on 2026-11-27, changed the conformance nets, each change stated above
  where its net is described: ports on `parcel-distribution`, `transit`
  (its city and every cabin template), `wildlife`, `shop`, `traffic-light`,
  `workshop`, `odd-names`, `couriers`, `roll-call` and `trays`, `reaches` on
  `transit`'s edges, `stopped` gone from `transit`'s cabins, and `roll-call`'s
  squads built with their members; `levels`, `cellar`, `stepping-rules`,
  `groups`, `harbour` and `post-office` are unchanged. No net was declared
  open for it. Twelve transcripts were re-recorded by
  `tests/record_transcript.py` from the Python runner: `01`, `05`, `06`,
  `07`, `08`, `09`, `12`, `13`, `15`, `16`, `17` and `18`, of which `09`,
  `12` and `13` changed what they send or what it answers, and the rest only
  their topologies (`05` its cabins' `params` too, and it tells no
  `param_changed` of `stopped`); `02`,
  `03`, `04`, `10`, `11`, `14` and `19` are as they were. Every transcript
  but `09` writes from outside only at ports, so it holds under the rule as
  it stood before as well, once a runtime's conformance nets make the same
  changes. (That was so until the next change, the same day.)
- A closed net's shield over the nets inside it (§12.7), built in the Python
  library later on 2026-11-27, changed three conformance nets, each change
  stated above where its net is described: `workshop`, `cellar` and
  `post-office` declare themselves open, so that their topologies show
  `open: true` and their transcripts' writes into the nets inside them still
  land; `transit` and `levels` stay closed, and every other net is
  unchanged. Five transcripts were re-recorded by
  `tests/record_transcript.py` from the Python runner: `05`, whose `inject`
  of Hal into the bus's cabin by nested id answers `closed_net`; `09`, whose
  `inject` of Cato into level 2 by path answers `closed_net`, and whose
  query after it matches one token; `13`, which went back to injecting
  Merlot by the pair on the house, as before that day, and whose topologies
  show `open: true`; `12`, whose topologies show `open: true` and nothing
  else changed; and `19`, whose topologies show `open: true` and whose
  `inject` into the open post's `Ledger` names the post by its nested id,
  where it named it by path, and lands as before. The other fourteen are as
  they were. `05` and
  `09` hold only under the shield: under the rule as it stood before, the
  cabin takes Hal at its port and level 2 takes Cato at its port (and the
  world, open there, takes Bram). The Rust library built the reach, stage
  two and the shield on 2026-11-28, and its conformance nets made the same
  changes, `workshop`, `cellar` and `post-office` declared open among them,
  so the Rust runner replays all nineteen shared transcripts, `05` and `09`
  included.
- The order of `edges[]` (§5.1) got its conformance net and transcript on
  2026-11-28, `20_edge_order.json` over `tests/protocol_nets/ballroom.py`:
  two consuming edges of one transition on one place, in both forms, the
  order of each transition's consuming entries pinned in two reads of the
  state by an `<in_order>` group, and firings, one of which fails and puts
  its tokens back, whose `consumed` names the tokens in that order. Its
  names, places, transitions, keys and seed are fixed here, since the
  transcript depends on them:

  **`ballroom`** ("A dance takes a lady and a gentleman from the floor, and
  two couples form a set"), hosted `manual`, with no load parameters and no
  net parameters. `Dancer` is `{name, role}`, both strings, with its object
  as its JSON form and a label of the runtime's own. The net's places, in
  this order, all serializable: `Floor` (`Dancer`, declaring one key,
  `role`, the dancer's `role`), `Couples` and `Sets` (strings). Its
  transitions, in this order, so that a set forms as soon as two couples
  stand: `Form a Set`, which takes two couples from `Couples` (two `take`
  edges, equal on the wire) and produces `"<first> with <second>"` into
  `Sets`; and `Dance`, which takes a lady from `Floor` (a `take_where` edge
  whose filter is the one clause `{"key": "role", "values": ["lady"]}`,
  declared first) and a gentleman (the same with `"gentleman"`), fails for
  the gentleman `Fred`, and otherwise produces `"<lady> and <gentleman>"`
  into `Couples`. A failed firing puts back what it took: the Python library
  sets that for the whole net and the Rust core for each transition, so the
  Rust net sets it on both. No transition has a guard or a priority, and the
  net chooses by the default selector. Seed: `Floor` holds, in this order,
  the gentleman `Ben`, the lady `Ada`, the gentleman `Dan`, the ladies
  `Cleo` and `Eve` and the gentleman `Fred`; the other places are empty.
  The transcript reads `describe`, whose one net is `{name: "ballroom",
  description, mode: "manual", params: []}`, and loads the net; reads the
  state, whose topology holds `Form a Set`'s two entries and `Dance`'s,
  the lady's first, each pair in an `<in_order>` group; steps, `Dance`
  taking Ada and then Ben, who stood before her; steps, `Dance` taking Cleo
  and then Dan, after which both transitions are fireable; steps, `Form a
  Set` taking the two couples in the order they came; steps, `Dance` taking
  Eve and then Fred and failing with `restored: true`, its `launched` and its
  `failed` naming them in that order; and reads the state, its topology as
  before, Eve and Fred back at the front of `Floor` and `Sets` holding the
  set. Eve is seeded before Fred, so that last read is the same whether a
  runtime puts two tokens from one place back in edge order or in the order
  they stood. No transition has a mutate or a read edge, so both runners
  report each firing in two pieces.
- `21_edge_order_running.json` (2026-11-29) runs the `ballroom` instead of
  stepping it: it loads the net, reads the state as `20` does, and sends
  `start`, after whose answer the same four firings follow in the same order,
  each naming its tokens as in `20`, then `execution_stopped` with `reason:
  "transition_failed"`. The protocol has no concurrent mode (§6.3), so each
  library holds the same order under its own concurrent driver in a unit
  test instead (Python `tests/test_edge_order.py`, Rust
  `petritype/tests/edges_sharing_a_place.rs`).

## 12. Nested nets

A token may hold Petri nets of its own: *inner nets*, held by a token of the
*outer net*, which produces, stores, moves and drops such tokens like any
other. The net process hosts the outer net; inner nets live inside its
tokens and are reached through them, so a viewer can open a token and watch
the net inside it. This is the wire side of `NETS_AS_TOKENS.md` (R8); both
runners implement it. A place may hold a net too: a *subnet place* holds one
*subnet*, an inner net that lives as long as the net that holds the place
(§12.6) and is reached from that net through its *port places* (§12.7).
What §12.1 to §12.6 say of inner nets holds for subnets too, except where
they say otherwise.

### 12.1 Addressing: paths and nested ids

An inner net is named in two ways. Every method that takes one accepts
either, as `path` or as `nested_id`; giving both is `invalid_params`;
giving neither names the outer net.

- A **path** is a list of steps, one per level of nesting, from the loaded
  net down; the empty list names the loaded net itself, as leaving `path`
  out does. A step is an object of one of two forms:

  | the net at this level | step |
  |---|---|
  | a net carried by a token | `{"place": "Depot", "token": "17", "net": "cabin"}`: the place that holds the token, the token's id (a string, §2) and the net's name within the token |
  | a subnet | `{"place": "Level 3"}`: the subnet place |

  Each step names a place of the net that the steps before it reach. The
  bus's cabin is `[{"place": "Depot", "token": "17", "net": "cabin"}]`, and
  a net one level further down is `[{"place": "Depot", "token": "17", "net":
  "cabin"}, {"place": "Door", "token": "3", "net": "luggage"}]`. A port
  place is a place of its subnet, so the net of a token in a port is reached
  through the subnet: `[{"place": "Level 3"}, {"place": "Lobby", "token":
  "4", "net": "metabolism"}]`. A token that is itself a net holds one inner
  net whose name is the empty string, so its step has `"net": ""`. Names in
  a step are compared exactly as given, whatever characters they hold. A
  `path` that is not a list, a step without `place`, a step that has one of
  `token` and `net` without the other, and a step value that is not a string
  are `invalid_params`. The rule of §2 that `null` counts as absence
  covers the top level of `params` only, so a step holding `null`, such as
  `{"place": "Depot", "token": null, "net": "cabin"}`, is `invalid_params`
  too. Other keys of a step are ignored (§2), so a port's pair used as a
  step, `{"place": "Level 3", "port": "Lobby"}`, is the step `{"place":
  "Level 3"}` and addresses the subnet. A step of the wrong form for its
  place, a token step on a subnet place or a subnet step on a place that is
  not a subnet place, names no net and is `unknown_net` (stated since
  2026-11-22). A path names a net *as the marking stands*: an
  outer token that is taken and put back gets a new token id (§2), so the
  paths to its inner nets change, while their nested ids do not. The path of
  a subnet of the loaded net, whose steps are all subnet steps, stays the
  same for as long as the subnet lives. A net a token carries may hold
  subnet places too (§12.5); a subnet there has a path that runs through the
  token's step, and so changes as the token's id does, and in both runners
  it is born with the token's net and dies with the token (§12.6). A viewer
  that shows a path as text, a breadcrumb, builds that text itself.
- A **nested id** is a string the runtime mints for each inner net when it
  comes into being, unique within a generation of the outer net and never
  reused in it, opaque to a reader (the runtimes spell it differently;
  compare it as a string, never parse it). It is the stable name of an inner
  net: it survives every move of the token that holds it. It stops resolving
  when that token is consumed without being put back (§12.6), and when the
  outer net is reloaded or reset, which mints new ids for every inner net.
  The nested id of a subnet of the loaded net resolves from the `load` or
  `reset` that built it until the next of either; that of a subnet inside a
  token's net, from when the runtime first knows of the token's net (§12.3,
  baselines) until the token is consumed without being put back.

A `path` or `nested_id` that names no live inner net is answered
`unknown_net`, and the message says which step failed, by its position in
the list counted from 0.

### 12.2 Discovering inner nets

- `topology.places[]` carries `nested: true` on a place whose tokens may hold
  nets and `subnet: true` on a subnet place (§12.7), and on both `stepping`,
  the place's stepping rule (§12.3).
- A token that holds nets carries `nets` wherever a token entry is given in
  full (`get_state`, `get_place_tokens`, `get_token`, `query`): a list, in
  the token's own order, of `{name, nested_id, path, template?, count}`: the
  net's name within the token, its nested id, its path as of now, the
  template that built it (§12.5) when the runtime knows one, and `count`,
  the number of tokens in all its own places, so a viewer can badge the
  token without a further read; the tokens of its subnets, those in their
  ports included, are not counted. A token without nets has no `nets` field. The
  positional `produced` entries and the `added` and `mutated` notifications
  carry no `nets`: a viewer that wants them reads the token.
- The place that holds such tokens says nothing of the ports their nets
  offer: the nets arrive in tokens as the net runs, and two tokens of one
  place may carry different nets. A token's net shows its own ports, `port:
  true` in its own topology, read by `path` or `nested_id` (§5.1, §12.3,
  since 2026-11-23), and an input edge on the place may name the ports its
  body reaches in them as `reaches` (§5.1, §12.7).
- A subnet place's entry in `marking.places` carries its subnet's
  `{nested_id, path, template?, count}` as `subnet` (§12.7).
- `describe` stays top level: it lists the nets a process can load, never
  their inner nets, which exist only once a net is built.

### 12.3 Reading and driving an inner net

- `get_state`, `get_place_tokens`, `get_token`, `get_log`, `inject`,
  `query`, `distinct` and `set_filter` take `path` or `nested_id` and then
  act on that inner net exactly as on the outer one: its own topology,
  transition states, marking (its own token ids, unique within the inner
  net only, so a `get_token` on an inner token must name the net), progress
  and log. The result of `get_state`, `get_place_tokens`, `get_token` and
  `inject` about an inner net carries `path` and `nested_id` (absent for
  the outer net), `inject`'s being `{status, id, marking_version, path,
  nested_id}` with the inner net's version (since 2026-10-12); the results
  of `query`, `distinct`, `get_log` and `set_filter` carry neither, as §6's
  table shows, and a log entry carries its own; the `net` of an inner `get_state` is the net's name within
  its token, or for a subnet the name of its subnet place, `template?` the
  template that built it, and `generation` the inner net's own, `1` for as
  long as it exists.
- **Versions are per net.** Each inner net has its own `marking_version`,
  stamped on its reads and raised by exactly one for each of its state
  notifications, under §4's rules. An event inside an inner net moves the
  version of the net around it only when it changes a port place, which
  that net sees too, by the rule of §12.7. The outer `nets[].count` of a
  token, like the `count` of a subnet, is a hint read with the outer state,
  not a versioned value.
- **Stepping rules.** Every place that holds nets, a nested place or a
  subnet place, has one stepping rule. The net's definition gives it, the
  topology shows it as the place's `stepping` (§5.1), and nothing on the
  wire changes it. The rule says when the nets in the place fire, measured
  against the net around them:

  | `stepping` | the nets in this place |
  |---|---|
  | `inner_first` (the default) | fire until they are at rest before the net around them fires |
  | `take_turns` | fire in turn with the net around them and with the nets of its other take-turns places |
  | `outer_first` | fire only when the net around them and its turn-takers have nothing to fire |
  | `passive` | are never entered by deep stepping; the program or a body steps them |

- **One deep step.** A deep step of a net `N` fires at most one transition,
  in `N` or in a net below it. It tries, in this order, and stops at the
  first that fires:

  1. every net in a place of `N` whose rule is `inner_first`, in walk
     order: a deep step of that net;
  2. the ring of `N`: `N` itself, then every net in a place of `N` whose
     rule is `take_turns`, in walk order. The ring starts after the member
     that fired last and goes round once. `N`'s turn is one firing chosen by
     `N`'s own selector among its fireable transitions; another member's
     turn is a deep step of that net;
  3. every net in a place of `N` whose rule is `outer_first`, in walk
     order: a deep step of that net.

  Nets in a `passive` place are never tried. While a body of `N`'s own is
  in flight, the nets of its `outer_first` places wait: until that body
  lands, `N` may still have something to fire. **Walk order** is places in
  declaration order, a place's tokens oldest first, and a token's nets in
  their declared order; a subnet place counts as one net, its subnet, at its
  place's position. A port place is a place of its subnet, so the nets of
  its tokens are reached by the subnet's deep step, under the rule the
  subnet gives that place. **The ring's cursor** is kept by each net, in
  memory only: the member that fired last is the member whose turn last
  fired something. Only a turn in the ring moves the cursor, a turn whose
  firing failed as well as one whose firing landed; a firing of a net in an
  `inner_first` or `outer_first` place leaves it where it is. The cursor
  follows the net, not its token, in both runtimes: a net whose token is
  taken and put back into a take-turns place of `N` is still in the ring,
  at its token's new position in walk order, and the ring goes on after
  it. When no member has fired yet, or that member has left the ring, its
  token consumed without being put back or put into a place that is not a
  take-turns place of `N`, the ring starts at `N` (stated since
  2026-11-22). `load` and `reset` start every ring afresh. Since the rule
  belongs to a place, it applies at every level: when a net's deep step
  comes, it follows the rules of that net's own places.
- **Driving.** Inner nets are live. Both runners' drivers make one deep step
  of the outer net at each `step` and at each firing of a running net. The
  stepping rule decides only which net fires next; within a net the
  selector, the tie-break included, is the runtime's own (Python
  `petritype.runner.owner.Owner._choose`, Rust `DESIGN.md` §6.6). The
  `step` result and the log entry of a firing in
  an inner net carry its `path` and `nested_id`; the `marking_version` of a
  `step` result is the outer net's. A net is **quiescent deep** when it and
  every net in its places whose rule is not `passive` are at rest, at every
  depth; the outer net's quiescence is that, and `execution_stopped {reason:
  "no_fireable_transitions"}` means it. A net in a `passive` place fires only
  when the program, or an outer body holding its token, steps it.
- **A firing in flight at a port.** While an outer firing that touches a
  port place (its transition has an edge on it, input or output) is in
  flight, launched and not yet `distributed` or `failed`, the subnet behind
  that port takes no turn: deep stepping skips it wherever its turn would
  come. Firing in parallel across levels is not part of this version: one
  firing at a time across the tree, except that an outer body may still be
  running on its own thread, where a runtime's driver lets it. That
  exception, and the outer-first nets' wait while a body of `N`'s own is in
  flight (above), are the library's concurrent runtime: neither net process
  starts a firing while another is in flight (§6.3), so the lines of two
  firings never interleave on the wire (stated since 2026-11-22).
- **Baselines.** An inner net's `fireable` baseline (§7.2) is taken when the
  runtime first knows of the net: at `load` for the inner nets the factory
  seeded and for every subnet of the loaded net, at the `inject` that
  carried the token, or at the landing of the outer firing that produced
  the token or put a new net in a token it was lent; a subnet inside a
  token's net is known, and its baseline
  taken, when that net is. No `fireable` is
  sent for the baseline itself; the first `nested` `fireable` for that net
  reports the first change from it. `reset` and `load` retake every
  baseline, the nets being new (since 2026-10-12).
- **Reads during a firing.** What follows is what a runner does while a
  body runs off its request thread: the Python runner for every body, the
  Rust runner for an outer body it detaches. The Rust runner runs an outer
  body with a mutate or a read edge, and every inner body, inside the request or tick
  that fires it and answers nothing until the body lands (§6.3), so with a
  Rust process every read during such a body waits for the landing (stated
  since 2026-11-22). While an outer body runs, a read addressed to an
  inner net of a token that firing took, or holds through a mutate edge, is
  answered after the landing (a token it reads through a read edge is not
  held, since the body leaves it as it is), and so is a read addressed to a subnet one of
  whose port places that firing touches; every other inner net is
  unchanged by that body, since an outer body reaches only the tokens it
  holds and an inner body only its own net, and is answered at once. A read
  held for the landing is answered as the landing leaves the marking:
  addressed by `path` through a token the firing took, it names the token
  id the landing replaced (§12.1) and is `unknown_net`; addressed by
  `nested_id`, it reaches the net wherever the landing put its token, and
  is `unknown_net` only when the landing consumed the token (§12.6). In
  the Python runner, while an inner body runs, reads of that inner net and
  of every net above it are answered at once, as §6.3 says of the outer
  net, except a `get_token` on a token that holds the firing net, at any
  level up to the outer net, which waits for the landing (§6.5); and while
  a body of a subnet runs whose firing took a token from one of the
  subnet's port places, or holds one there through a mutate edge, a read of
  the net around the subnet is answered at once, with that port as the
  firing's `launched` left it and at the version that `launched` gave the
  net (§12.7).
- `enable`, `disable`, `set_param`, `start`, `stop`, `reset`, `step` and
  `press` act on the outer net only; any of them given `path` or `nested_id`
  is `invalid_params` (`step` named here since 2026-10-12: its result names
  the net a firing was in, its request names none; `press` since 2026-10-16,
  the controls being the outer net's). An inner net's switches and
  parameters are set by the template that builds it or by an outer body
  reaching inside, and a subnet's by the template or by the program
  (§12.6).

### 12.4 Inner events

An event inside an inner net reaches the host as one `nested` notification
(§7.2) wrapping the notification the inner net would have sent on its own:

```json
{"method": "nested", "params": {
  "path": [{"place": "Depot", "token": "17", "net": "cabin"}], "nested_id": "3",
  "event": {"method": "launched", "params": {"transition": "Sit", "consumed": [["Door", "1"]],
                                             "marking_version": 4, "running": false}},
  "marking_version": 42, "running": false}}
```

`event` is the inner notification, any of §7, with the inner net's
`marking_version` and the process's `running` in its `params`. A firing in
an inner net is, from the Python runner, `nested` around `launched` then
`nested` around `distributed` (or `failed`), which a harness folds as it
folds the outer pair (§11), and from the Rust runner one `nested` around
`fired` (or `failed`), with the body's real `duration_ms` (§6.3; Rust
builds before 0.2.0 wrote 0.0): the inner net's
version moves by two in one and by one in the other for the same firing,
and a reader accepts both (since 2026-11-22; until then this text gave the
two-piece form alone). The wrapper carries the outer net's `marking_version`
and `running`. The inner event leaves the outer net's version as it was, unless
it changed a port place of one of the outer net's subnet places; then the
wrapper carries the outer net's new version (§12.7). Whatever the depth
there is one wrapper, and `path` is the full path. A reader that does not
know `nested` skips it, and sees a change of one of its port places told by
a subnet as a gap in its version, which it meets as any gap (§4). Before
each outer firing that consumes a nested token, the driver drains the inner
net's events into the outer log, so none are lost when the token is dropped
(§12.6).

Order within an outer firing: what its body did inside the tokens it holds
(the `nested` lines for the inner `added`, `removed` and `param_changed`)
comes after its `launched` and before its own `mutated`s and `distributed`
(or `failed`); the path on those lines is the token's place once the firing
has placed it (`In Transit` for a `Depart`), since that is where the net is
when the lines are written. The `fireable` of the outer net, if it changed,
precedes the `nested` `fireable` of each inner net the firing touched, and
in general the `fireable` of a net precedes those of the nets inside it.

### 12.5 Nested tokens as JSON

The JSON form of a token that holds nets (`get_token` with `kind: "json"`,
`inject`, and a saved net) is the token's own fields plus, under the name of
each inner net, that net's state:

```json
{"name": "Bus 1", "kind": "Bus", "destination": null,
 "cabin": {"template": "Cabin",
           "marking": {"Door": [], "Seats": ["Ada", "Bram"], "Standing": ["Cato"], "Announcements": [],
                       "Doors Open": ["Front"], "Doors Closed": []},
           "params": {"seats": 2, "capacity": 6},
           "enabled": {"Sit": true, "Stand": true, "Go To Door": true,
                       "Go To Door From Standing": true, "Close Doors": true, "Clear Announcement": true}}}
```

(Until 2026-11-27 the cabin's `params` began with `"stopped": true`, a
parameter the `Cabin` template no longer declares, §11.)

- `template` names the factory, registered by name with the runtime, that
  built the inner net and rebuilds it on `inject` or load. `marking` lists
  each place's tokens oldest first, each in the JSON form of its place, so
  every place of the inner net must be `serializable` for the token to have
  a JSON form (a nested place whose inner nets cannot be serialised is not
  `serializable`). `params` are the inner net's parameters by name and
  `enabled` its transition switches. Token ids are not preserved: a loaded
  inner net numbers its tokens afresh. A place missing from `marking` loads
  empty; an unknown place, an unknown template, a parameter the template
  does not declare or a token that does not decode is `invalid_token`.
- `inject` into a nested place takes this form, builds the inner nets from
  their templates and imports their markings, parameters and switches, then
  appends the token and emits `added` for it alone: the inner tokens arrived
  with it and are read with it. Its nets are known from then on (§12.3,
  baselines). An `inject` addressed to an inner net, of this form or any
  other, is answered with that net's `path`, `nested_id` and version
  (§12.3).
- An inner net may hold subnet places of its own (§12.7). In its `marking`,
  a subnet place's entry is a list of one: its subnet in this same form,
  `{template, marking, params, enabled}`. A port place's tokens are written
  once, in the subnet's `marking`. A subnet built without a template has no
  such form, so a net that holds one has none either, and a nested place
  whose tokens hold such nets is not `serializable`.

### 12.6 Lifetime

An inner net exists as long as the token that holds it. When an outer firing
consumes the token without putting it back, the inner net and its undrained
events are gone: `launched.consumed` names the token, its nested ids stop
resolving (`unknown_net`), and a viewer attached to one detaches. An outer
firing that takes the token and puts it back, the common move, keeps the
inner net and its nested id and gives the token a new id. `reset` and `load`
drop every inner net with the marking. A subnet exists as long as the net
that holds its subnet place: a subnet of the loaded net from the `load` or
`reset` that builds it until the next of either, and a subnet inside a net
a token carries as long as that net, so it is born with the token's net and
dies with the token, in both runners (stated since 2026-11-22). No
runtime changes an inner net's topology once built; no inner transition
reads or writes the net around it. That net reaches a token's nets only
through its own bodies, and a subnet of its own only through the edges on
that subnet's port places. The program that holds the nets may also read a
subnet, and step or change it, as it may a token's net; what it changes is
told by the subnet.

### 12.7 Subnet places and port places

A **subnet place** holds exactly one **subnet**, a net given when the outer
net is built, and holds no tokens of its own. The subnet is a separate net,
with its own marking, token ids, version, progress and log entries, and it
lives as long as the outer net (§12.6). The net around it reaches it only
through its **port places**: places of the subnet that the subnet's
definition marks as ports, each an ordinary place or a nested place, never a
subnet place. The outer net's edges use a port place as they use a place of
its own, with every input edge kind and every way of choosing an output, and
nothing else of the subnet can be named by the outer net. A port is named
from outside by a pair, its subnet place and its own name, never by a
combined name: place names are unique within a net, and port names within a
subnet. A token crosses between a subnet and the net around it only by a
firing of an outer transition, which consumes it and produces a new token
with a new id, as every firing does. A subnet may hold subnet places of its
own, at any depth; each level hands tokens inward by a transition of its
own. In this section the outer net is the net that holds the subnet place,
at whatever depth, and the loaded net is the one the process loaded.

- **Topology.** In the outer net's `topology.places[]`, a subnet place is
  `{name, type_name, subnet: true, ports, stepping, group?}`. `type_name` is
  the name of the template that built the subnet, or `""` when it was built
  without one. `ports` lists its port places in the subnet's declaration
  order, each with the fields that place has in the subnet's own topology
  (`name`, `type_name`, `serializable`, `nested?`, `stepping?`,
  `key_names?`, `style?`) apart from `port` and `group`: a port is drawn in
  its subnet place's box and goes where the box goes, and a group it is in
  is its subnet's, shown in the subnet's own topology (§5.1, since
  2026-11-21). `stepping` is the place's stepping rule (§12.3), and `group`
  the outer net's group the subnet place is in, when it is in one. In the
  subnet's own topology, which `get_state` addressed to the subnet returns,
  each port place carries `port: true`, as the port places of every net do
  in its own topology (§5.1). The
  outer topology lists no other place of the subnet, and an edge of the
  outer net names a port with `port` beside `place`:

  ```json
  {"places": [{"name": "Door", "type_name": "Hero", "serializable": true},
              {"name": "Level 3", "type_name": "Level", "subnet": true, "stepping": "inner_first",
               "ports": [{"name": "Lobby", "type_name": "Hero", "serializable": true},
                         {"name": "Exit Hall", "type_name": "Hero", "serializable": true}]}],
   "transitions": [{"name": "Enter"}],
   "edges": [{"place": "Door", "transition": "Enter", "direction": "in", "kind": "take"},
             {"place": "Level 3", "port": "Lobby", "transition": "Enter", "direction": "out"}]}
  ```

- **References.** Wherever the outer net names a port, `port` stands beside
  `place`, which names the subnet place: in an edge, in `added`, `removed`,
  `mutated` and `hidden`, in `get_place_tokens` and its result, in `inject`,
  and in a match of `query`. Where a place is named by position, in the
  `consumed` and `produced` entries of §7.1 and of the log (§8), a port is
  the object `{"place": "Level 3", "port": "Lobby"}` where a place of the
  net's own is its name: `[{"place": "Level 3", "port": "Lobby"}, "4",
  "Hero(name='Ada')"]`. A net names its own places by their names alone,
  its port places included, so the subnet tells a change of `Lobby` as
  `["Lobby", "4"]`. `get_place_tokens` or `inject` that names a subnet place
  without a `port` is `invalid_params`; a `port` that its subnet place does
  not have, or a `port` beside a place that is not a subnet place, is
  `unknown_place`.
- **State.** In the outer net's `get_state`, a subnet place's entry in
  `marking.places` is `{subnet, ports}`. `subnet` is
  `{nested_id, path, template?, count}`, the fields of a token's `nets[]`
  entry (§12.2) apart from `name`, where `count` is the number of tokens in
  the subnet's places, its ports included; tokens in a subnet of the subnet
  are counted in that subnet's own entry. `ports` maps each port's name to
  its `count`, `tokens` and, under a filter, `matching`, as `marking.places`
  gives them for a place (§5.3), capped by the same `token_limit`. The entry
  has no `count` or `tokens` of its own, since the place holds no tokens.
  `subnet.count` is a hint, as `nets[].count` is; the ports' counts and
  tokens are versioned with the outer net, by the rule on versions below.

  ```json
  {"places": {
    "Door": {"count": 1, "tokens": [{"id": "11", "label": "Hero(name='Ada')"}]},
    "Level 3": {"subnet": {"nested_id": "5", "path": [{"place": "Level 3"}], "template": "Level", "count": 2},
                "ports": {"Lobby": {"count": 1, "tokens": [{"id": "3", "label": "Hero(name='Bram')"}]},
                          "Exit Hall": {"count": 0, "tokens": []}}}}}
  ```

- **Requests.** `get_place_tokens` and `inject` name a port with `port`
  beside `place` on the outer net, or address the subnet (`path` or
  `nested_id`) and name the place alone: `get_place_tokens {place: "Level
  3", port: "Lobby"}` and `get_place_tokens {place: "Lobby", path:
  [{"place": "Level 3"}]}` read the same tokens, and each is answered with
  the version of the net it addressed. An `inject` by the pair is answered
  with the outer net's version and the id the subnet minted for the token,
  which is an id of the subnet: the token is read through the subnet, as
  `get_token` below says, and a `get_token` on the outer net with that id
  answers `unknown_token`, or the outer net's own token of that id when it
  has one. On the outer net, `query` and
  `distinct` cover the ports with the places, a subnet place's ports at its
  position in their `ports` order, and a match in a port is `{place, port,
  token, json?}`. In a filter's `places` (§13.2) and in `distinct`'s
  `places`, an entry names a port as `{"place": "Level 3", "port": "Lobby"}`;
  a subnet place named alone selects no tokens, since it holds none, and a
  filter's `prefix` is tested against a port's own name. `get_token` names a
  token by its id alone, and a port place's tokens carry their subnet's ids,
  which may equal ids of the outer net's own tokens, so the token of a port
  is read through its subnet: `get_token {id: "3", path: [{"place": "Level
  3"}]}`.
- **Filters** apply per net, as everywhere: a port place is filtered in its
  subnet. The connection filter (§13.4) that projects a port place's tokens
  is its subnet's, set by `set_filter` addressed to the subnet, in the reads
  and notifications of both nets; the outer net's connection filter projects
  the outer net's own places. A `query` on the outer net without a `filter`
  therefore uses, for a port, the subnet's connection filter. A `query`
  given a `filter` of its own applies that filter alone to every place it
  covers, ports included. `distinct` takes `places` in place of a filter,
  and reads every token of the places and ports it covers, whatever
  connection filter the net or its subnets have (§13.3).
- **One place, two views.** A port place's tokens appear in the states of
  both nets, with the same ids, minted by the subnet. A change of the place
  is told once, by the net through which it was made: an outer firing, or an
  `inject` or other change made through the outer net, is told by the outer
  net, naming the pair; an inner firing, or a change made through the
  subnet, is told by the subnet, naming the place alone, in a `nested`
  wrapper (§12.4). A reader that shows both nets applies a change told by
  either to both. A failed outer firing restores what it took from a port
  place as from any place (`restored`, §7.1), and its `failed` names the
  pair; a failed inner firing is told as any inner failure is. After a
  change of a port place the runtime compares the
  fireable sets of both nets with the last it sent for each, and sends a
  `fireable` for each net whose set differs, the outer net's first (§12.4).
- **Versions.** A port place is in the markings of two nets, so a change of
  it raises the `marking_version` of each by exactly one, and the one
  notification that tells it carries both new values:
  - Told by the outer net (its `launched`, `distributed`, `fired`,
    `failed`, `added`, `removed`, `mutated` or `hidden`, in a `nested`
    wrapper when the outer net is itself an inner net), the notification
    carries the outer net's new version as `marking_version`, as always, and
    `subnet_marking_versions`: an object that maps the name of each subnet
    place whose port places the change touched to its subnet's new version.
  - Told by the subnet (the same notifications, in a `nested` wrapper), the
    `event` carries the subnet's new version as `marking_version` and
    `outer_marking_version`, the outer net's new version. When the outer
    net is the loaded net, the wrapper's `marking_version` is the same new
    value; deeper down the wrapper carries the loaded net's version
    unchanged, since the loaded net does not see the place.

  Each field is present only on a notification that changed a port place
  the field covers, and one notification may carry both: an inner firing
  that takes from a port of its own net and puts into a port of a subnet of
  its own. A notification changes a port place when what it tells took a
  token from the place or put one into it: a `launched` (or `fired`) that
  took one from it, a `distributed` (or `fired`) that put one into it, a
  `failed` that put back what it took (`restored: true`), and an `added`,
  `removed` or `mutated` of a token there or the `hidden` that stands in for
  one, those a connection's filter sends when a token comes into or goes out
  of view included (§13.4). An edge that took nothing there and changed no
  token, a `snapshot` or `survey` edge or a drain on an empty port, changes
  nothing, nor does a `failed` that did not
  restore; under a filter what happened counts, not the tokens the
  notification lists. Each net moves by one per notification, however many
  tokens of its ports the change touched. A version stamped on a read of
  either net covers every change of the port place told up to that version.
  A reader that follows both nets moves each version it holds to the value
  given for that net and sees no version skipped in either. Neither field
  carries a nested id; both name nets from the net that tells the change. A
  subnet in `subnet_marking_versions` is named by its subnet place in that
  net, so its path is the telling net's path (the `nested` wrapper's, or
  `[]` for the loaded net) with `{"place": name}` added, and its nested id
  is that place's `subnet.nested_id` in the telling net's marking;
  `outer_marking_version` is the version of the net whose path is the
  wrapper's path without its last step (stated since 2026-11-22). A reader
  that follows one of the two nets and not the other sees a change told by the
  other as a gap in its own version (§4), the next value it meets being more
  than one beyond the one it holds, and refetches, as at any gap.

  For example, the loaded net `world` is at version 42 and holds the subnet
  place `Level 3`, whose subnet, nested id `"5"`, is at version 7. `Enter`
  takes a hero from `Door` and puts it into the port place `Lobby`; then the
  subnet's `Walk In` takes it from `Lobby` into `Arena`. The Python runner
  writes these four lines, shown here as one array, with the `fireable`
  lines left out:

  ```json
  [
    {"method": "launched", "params": {"transition": "Enter", "consumed": [["Door", "11"]],
                                      "marking_version": 43, "running": false}},
    {"method": "distributed", "params": {"transition": "Enter",
                                         "produced": [[{"place": "Level 3", "port": "Lobby"}, "4", "Hero(name='Ada')"]],
                                         "duration_ms": 0.2, "subnet_marking_versions": {"Level 3": 8},
                                         "marking_version": 44, "running": false}},
    {"method": "nested", "params": {
      "path": [{"place": "Level 3"}], "nested_id": "5",
      "event": {"method": "launched", "params": {"transition": "Walk In", "consumed": [["Lobby", "4"]],
                                                 "outer_marking_version": 45,
                                                 "marking_version": 9, "running": false}},
      "marking_version": 45, "running": false}},
    {"method": "nested", "params": {
      "path": [{"place": "Level 3"}], "nested_id": "5",
      "event": {"method": "distributed", "params": {"transition": "Walk In",
                                                    "produced": [["Arena", "5", "Hero(name='Ada')"]],
                                                    "duration_ms": 0.1, "marking_version": 10, "running": false}},
      "marking_version": 45, "running": false}}
  ]
  ```

  `world` goes 43, 44, 45 and the subnet 8, 9, 10, each without a skip. The
  `distributed` of `Enter` raised both, `world`'s told as its
  `marking_version` and the subnet's in `subnet_marking_versions`; the
  `launched` of `Walk In` raised both, the subnet's told as its
  `marking_version` and `world`'s as `outer_marking_version` and on the
  wrapper; the `distributed` of `Walk In` touched no port, so `world` stays
  at 45. A reader that follows `world` alone and skips `nested` next meets
  `world` at 46, sees the gap, and refetches.

  A Rust process writes three lines for the same two firings (§6.3): the
  same `launched` and `distributed` of `Enter`, then one `nested` around a
  `fired` of `Walk In`, carrying its `consumed` and `produced` together,
  the body's real `duration_ms` (0.0 from Rust builds before 0.2.0),
  `outer_marking_version` 45 and the subnet's
  `marking_version` 9, on a wrapper at 45. `world` goes 43, 44, 45 there
  too, and the subnet 8, 9.
- **Reads, events and steps** keep their shape. An event in a subnet arrives
  as `nested` with the subnet's path, `[{"place": "Level 3"}]`, and its
  nested id. A `step` that fired inside a subnet answers with that `path`
  and `nested_id`. A subnet's `fireable` baseline is taken when the runtime
  first knows of it: at `load` and at `reset` for a subnet of the loaded
  net, and with its token's net for a subnet inside one (§12.3). While an
  outer firing that touches one of the subnet's
  port places is in flight, a read addressed to the subnet waits for the
  landing and the subnet takes no turn (§12.3).
- **Ports on a net a token carries** (since 2026-11-23). A net that a token
  carries may mark places as ports too, and its own topology shows them
  (§5.1). No edge of the net around it names one, since the net arrives in a
  token as the net runs: a body handed the token, by a mutate edge for one,
  reaches into its net, and the edge may declare which ports the body
  reaches with `reaches` (§5.1), which a reader may write on the edge.
  Neither runner checks that the net has the ports an edge names, when the
  net is built or when the edge fires, so a name the net does not have goes
  unnoticed. Which places of the net a body may write is the rule on closed
  nets, below; within it, a body that holds a closed net writes only the
  ports its edge names in `reaches`, in the Python library since 2026-11-27
  and in the Rust library since 2026-11-28 (§5.1).
- **Closed nets** (since 2026-11-23). A net whose definition marks at least
  one place as a port, whether it is a subnet, a net a token carries or the
  loaded net, is **closed** unless its definition declares it open (`open?`,
  §5.1); since 2026-11-27 in the Python library and 2026-11-28 in the Rust
  one, so is every net that does not declare itself open, whether or not it marks a port (stage two,
  below). **Outside** a net are a body, guard or key function of a transition
  of the net around it, by any edge; the host's program and its drivers; and
  the runner's requests. **Inside** it are its own transitions' bodies,
  guards and keys, the controls it declares (`press`, §6.6), the tokens its
  definition starts it with, and the runtime's own moves: a firing's inputs
  and outputs, a failed firing's restore and a deep step's inner firings.
  Since 2026-11-27 in the Python library and 2026-11-28 in the Rust one,
  the host's program, its drivers and the runner's requests are outside
  every net around the net they write as well, so a closed net keeps them
  out of the nets inside it (below, the nets inside a closed net); a body is
  outside the nets it holds as before.
  From outside a closed net:
  - **Tokens** are put, taken, removed, replaced or mutated only at its
    ports. A body that writes to another of its places fails its firing, an
    ordinary failure told as `failed` with the error (§7.1), which costs what
    any failure costs: the tokens it took, unless the net restores them (the
    Rust core cannot restore a token that carries a net), and what the body
    did before the refusal stays done. A call of the host's program is refused with an
    error. The runner's `inject`, at the top level or by `path` or
    `nested_id`, answers `closed_net` and adds nothing (§6.4). The outer
    net's own edges on a subnet's ports are inside it, and land as before.
    Since 2026-11-27 the Python library, and since 2026-11-28 the Rust
    library, hold a body that holds a closed net to the ports its edge names
    in `reaches` (§5.1), and refuse a body's write at a port of a net inside
    the net it holds, carried by one of that net's tokens or a subnet of it,
    whatever its edge names: an edge names ports of the net it hands over,
    and the net it holds carries the token further in by a transition of its
    own.
  - **A port pair** names a place of the net around the subnet place, so a
    write at `{place, port}` is judged by that net's rule first, then by the
    subnet's at the port. A closed net refuses it from outside, since a port
    of a subnet place is never one of its own ports; an open one lets it
    land, the subnet's port allowing it. The net's own bodies' outputs into
    the port are inside it, and land. Addressed to the subnet by `path` or
    `nested_id` instead, a write is judged by the subnet's rule, and from
    the host's program or the runner it landed at the subnet's port even
    when the net around was closed; since 2026-11-27 in the Python library
    and 2026-11-28 in the Rust one, a closed net refuses that too (below,
    the nets inside a closed net), so from outside a closed net a token
    comes into a subnet's port only by a transition of the closed net. When
    every net around the subnet is declared open, both ways land, the
    subnet's port allowing it.
  - **Knobs and firing by name** (setting a parameter, a transition's switch
    or keywords, the tie-break, the stepping rule or a selector, and firing a
    transition by name) stay with the program, its drivers and the runner,
    on every net. A body of the net around a net that marks a port is
    refused them while it holds the net, whether the net is closed or
    declared open: `open` opens the places, not the knobs. Until stage two
    a net that marked no port kept the earlier behaviour for them, so a body
    set its parameters, as `Depart` and `Arrive` of the conformance net
    `transit` set their cabin's `stopped` (§11). Since 2026-11-27 in the
    Python library and 2026-11-28 in the Rust one (stage two, below), a body
    is refused them on every net it holds, a net that marks no port
    included, and `transit`'s cabins have no `stopped` any more (§11).
  - **Reading and stepping** are allowed for everyone, a body included: a
    body may step a net it holds, whose own transitions are inside it.
  - **Whole-state acts**, loading or importing a marking, restoring,
    forking, resetting and saving, stay allowed for the program and for the
    runner's `load` and `reset`: they replace the state as a whole and are
    how a save is loaded. Since 2026-11-27 the Python library, and since
    2026-11-28 the Rust library, refuse a body the loading of a marking or a
    saved form into a net it holds, or into a net inside one, since that
    writes every place, the ports its edge does not name among them.
  - A body that builds a new net and puts it in place of a token's net has
    made a new net, and the tokens that net's definition starts it with are
    inside it.
  - **Guards and keys change no net.** Since 2026-11-27 the Python library
    refuses a guard, a priority, a key function, a selector and the function
    that chooses a result's output places every change to every net: tokens,
    parameters and the loading of a marking, on the net the function belongs
    to or any other, closed or open, at a port or not. They decide what
    fires, between the runtime planning a firing and making it, and a net's
    drawing shows them changing nothing. Nothing on the wire changes: under
    the Python runner such a guard's transition reads as not fireable, as
    for any guard that raises, and the refusal is said on stderr. The Rust
    library holds the same rule by its types, with no check at run time: a
    guard, a priority, a key function and a selector are handed the net, or
    the token, by shared reference, so they have nothing to change it with.

  An **open** net lets anyone outside write to any of its places, ports or
  not. `open` is the net's own: it does not open the nets inside it, each of
  which keeps its own rule, a net two levels down included, however it is
  reached. Since 2026-11-27 in the Python library and 2026-11-28 in the
  Rust one, the reverse holds for the host's program and the runner: a
  closed net closes the nets inside it to them, open ones included (below). Each runtime enforces the rule in its
  library. The Rust core
  checks it in every method of a net that writes a token and marks each net
  a firing lends its body. The Python library checks it in its own
  functions, its runtime's commands and the runner, and compares, when a
  body returns, the places of each closed net the body held with what they
  held when it was handed the net, so a body that edits a place's list
  directly fails as well. A Python program that edits a place's list, a
  net's parameters or its switches directly is not caught, and neither is a
  change made inside a token object where it lies.

  **Stage two** closes every net that does not declare itself open, a net
  that marks no port included. Until 2026-11-27 this paragraph called it not
  yet built; that day the Python library built it, and the Rust library
  built it on 2026-11-28. A net whose places a body or the program writes from
  outside marks them as ports, starts with its tokens in its definition, or
  declares itself open; a net that does none of these takes nothing from
  outside, the loaded net included, so an `inject` into it answers
  `closed_net` (§6.4). A body that sets the parameters of a net it holds is
  refused on every net, since `open` opens the places, not the knobs: such
  a net gives that setting to a transition of its own, or leaves it to the
  program. The conformance nets changed for it that day, each change stated
  where the net is described (§11): `transit`'s cabins dropped `stopped`,
  which its bodies used to set; a place a transcript injects into became a
  port; and a transcript that injected by the pair of a subnet's port came
  to address the subnet, whose port it is, or to show the refusal. Later
  that day addressing the subnet was refused as well (below): `workshop` and
  `cellar` came to declare themselves open, and `cellar`'s transcript went
  back to the pair; `levels` stayed closed, and its transcript shows both
  refusals.

  **The nets inside a closed net** (since 2026-11-27 in the Python library
  and 2026-11-28 in the Rust one). A closed net shields the nets
  inside it from the host's program, its drivers and the runner: a token
  put, taken or replaced by any of them, with no body of a transition
  running, at a place of a net inside a closed net, a subnet of it or a net
  one of its tokens carries, at any depth, is refused, at a port as at any
  other place and however the net is addressed. The runner answers such an
  `inject`, by `path` or `nested_id`, with `closed_net` and adds nothing
  (§6.4). Such a write lands only when every net around the net it writes,
  from the loaded net down, is declared open, and the net's own rule lets
  it land: at its ports when it is closed, anywhere when it is open. So the
  drawing of a closed net shows every way a token comes into it from
  outside, the nets inside it included: a token reaches a subnet's port, or
  a port of a net a token carries, by a transition the closed net draws. An
  author who wants the program or the runner to write such a port declares
  every net around it open, or gives the outer net a port and a transition
  that carries the token in. A body that holds a net is held there as
  before, to its edge's `reaches` (above). Anywhere else a body is outside
  as the program is: it is refused at a net no edge handed it that is
  inside a closed net, and at every net inside a closed net it holds, an
  open one as much as a closed one, where the looking stops at the net it
  holds. Not affected are the runtime's own moves, a firing's outputs into
  a subnet's port among them, the runner's `load` and `reset`, which act
  on the loaded net as a whole, and a control's `press`, which acts on the
  loaded net from inside it (§6.6). A host's program that loads a marking
  or a saved form into a net inside a closed net is refused as for a put,
  since the load writes every place of that net; it loads the net around
  as a whole. No field or
  code is new, and the version stays 2 (§10). The conformance nets changed
  for it the same day, each change stated where the net is described (§11):
  `workshop`, `cellar` and `post-office` declare themselves open, and the
  transcripts over `transit` and `levels`, which stay closed, show an
  `inject` by nested id into a cabin and one by path into a level refused
  with `closed_net`.

## 13. Keys, queries and filters

A token may carry *keys*: named attributes a place derives from each token's
value by an extractor the net author declares. Keys are what a query filters
on, what a viewer filters by, and what a host projects with when it serves
one net to several clients that each see their own subset. This is the wire
side of `TOKEN_QUERYING_AND_FILTERING.md` (R3); both runners implement it.

### 13.1 Keys on the wire

- `topology.places[].key_names` lists the keys a place derives, in
  declaration order; it is absent for a place that declares none. (The
  design asks `describe` for them; `describe` lists nets before they are
  built, so they are in the topology, which is per built net.)
- A token entry (§5.3) carries `keys: {name: value}` when its place
  declares keys and no `keys` field otherwise. A value is a JSON string, an
  integer or a boolean, nothing else. Keys are derived from the value, so a
  mutated token may have new keys: `mutated` and `added` carry `keys` under
  the same condition, as they stand after the change, and a `produced` entry
  carries them as its fifth element (§7.1).

### 13.2 Filters

A filter is `{clauses?: [clause], places?: [place], prefix?: string}`; a
clause is `{key, values: [value]}` or `{key, param}`, or, in a keyed edge's
filter only, `{key, input: {place, port?, key}}` (since 2026-11-23). A
`places` entry is a place name, or `{place, port}` for a port place of one
of the net's subnet places, which is filtered by its own name (§12.7); other
keys of that object are ignored (§2), and an entry of any other shape is
`invalid_params`.

An **input clause**, `{key, input: {place, port?, key}}`, compares the
token's `key` with the key `input.key` of the token the same firing gets
from the place `input.place` (with `input.port` for a port place, named as
an edge names one, §12.7). It has a meaning only inside a firing, so it
appears only in the `filter` of a `take_where` or `mutate_where` edge in a
topology, shown as declared, and a client's `query` or `set_filter` whose
filter holds one is `invalid_params`. Which token it lets a firing take is
§13.5's.

- A token matches a filter when it matches every clause (AND across
  clauses) and lies in a place `places` names, if given, whose name begins
  with `prefix`, if given. It matches a clause when it has that key with one
  of the clause's `values` (OR within a clause), compared by JSON type and
  value: `1` is not `"1"` and not `true`. A token in a place that does not
  declare the clause's key matches no such clause. A `{key, param}` clause
  accepts one value, the current value of the named net parameter (keyed
  edges, §13.5). An input clause accepts, inside a firing, one value, the
  source token's `input.key`, compared by JSON type and value as above.
- A filter with no clauses and no restriction matches every token. A key no
  place declares matches nothing and is not an error; a place in `places`
  that does not exist is `unknown_place`.

### 13.3 Queries

| method | params | result |
|---|---|---|
| `query` | `{filter?, token_limit?, path?, nested_id?}` | `{marking_version, count, matches: [{place, port?, token, json?}]}` |
| `distinct` | `{key, places?, path?, nested_id?}` | `{marking_version, key, values: [value]}` |

- `query` returns the tokens matching `filter` (absent, or `null` as §2
  says: the connection's filter of §13.4, else every token), in place order
  then token order, each as `{place, port?, token, json?}`: `token` a full
  token entry (§5.3, keys included), `json` the token's JSON value where its
  place is `serializable`, and `port` present for a match in a port place,
  which the outer net's `query` covers at its subnet place's position
  (§12.7). `count` is the number of matches and `matches`
  holds the first `token_limit` of them (default 200, clamped to 1..1000, as
  `get_state`). It reflects the marking at `marking_version` and is
  answered while a body runs exactly when `get_state` is (§6.3): it is
  served from the same marking as `get_state`.
- `distinct` returns the distinct values of `key` over the tokens of the
  net, or of `places`, in order of first appearance in place order then
  token order; a key no place declares gives `[]`. It reads every token,
  whatever filter the connection has (§13.4), by design: a viewer offers
  every value to filter by, those its current filter leaves out included,
  and a connection's filter is a view the client chooses for itself
  (§13.4).

### 13.4 A filter on the connection

| method | params | result |
|---|---|---|
| `set_filter` | `{filter?, path?, nested_id?}` | `{marking_version}` |

A client may want to be sent only some of a net's tokens, such as those of
one character's view. `set_filter` sets, for this connection and the net it
names, the filter every later read and notification of that net is
projected through, `distinct` and `get_log` excepted (§13.3, §8);
`set_filter` without `filter` clears it. A connection's filter is a view
the client chooses for itself, to be sent less, and not access control: any
client may set, change or clear its own, and what a filter leaves out can
still be learned by other requests, such as `distinct`, `get_log` or a
`query` given a filter of its own. A host that must keep some tokens from
some clients enforces that itself, in front of the net process, and cannot
rely on a filter (since 2026-11-23; until then this text gave fog of war as
a use of a filter). A net process has one connection, so one filter per
net; a relay (§9) that serves several clients keeps a filter per client and
applies this same projection itself, which tokens carrying `keys` on the
wire make possible. A port place is projected through its subnet's filter,
in the reads and notifications of both nets that see it (§12.7). Under a
filter:

- `get_state` and `get_place_tokens` list only matching tokens. Each place
  reports `count`, the true number of tokens, and `matching`, the number the
  filter lets through (present only while a filter is set); `get_place_tokens`
  pages the matching tokens and `has_more` is relative to them. `get_token`
  on a token the filter hides is `unknown_token`.
- `added`, `removed` and `mutated` are sent for matching tokens only. For a
  token the filter hides the connection receives instead
  `hidden {kind, place}` (§7.1), a state notification that moves the
  version as the hidden one would have and names the place and what
  happened, so counts can be kept while nothing of the token is told. A
  token that comes to match is reported as `added` and one that stops
  matching as `removed`, although the token did not move: by a mutation
  (in place of its `mutated`), or by a change of a net parameter a clause
  names, which is followed by an `added` or `removed` for each token it
  brings into or out of view (after its `param_changed`). `count` in a read
  is the truth whenever a client doubts its own tally.
- `launched.consumed`, `failed.consumed`, `distributed.produced` and
  `fired`'s lists hold only matching tokens (a `failed` lists what its
  `launched` listed); the notification is sent even when a list comes out
  empty, since it moves the version.
- `query` without a `filter` uses the connection's; `query` with one uses
  that alone and leaves the connection's as it was. `distinct` reads every
  token, as it does with no filter set (§13.3).
- `get_log` returns the same entries as with no filter set: the log is the
  net's own record, and its entries name every token a firing consumed or
  produced, those the filter hides included, in both runners (stated here
  since 2026-11-23).
- A filter covers the one net it is set on, and each inner net has its own
  (§12.3). A filter on the loaded net leaves the `nested` notifications of
  the nets its hidden tokens carry as they are: both runners send them
  whole, while a change of a hidden token itself comes as `hidden`.
- Ids and versions are unchanged by a filter: a token has the same id on
  every connection, and the versions a filtered connection sees are the net's.

### 13.5 Keyed edges

An input edge may take, or hand over for mutation or to look at, the
oldest token *matching a filter* rather than the front token. A transition
with such an edge is fireable when the place holds a matching token (and
its guard passes); its firing takes (or mutates, or reads) the oldest
matching token and leaves every other token where it is, with its id, so
no `removed` or `added` is emitted for them. On the wire such an edge is
`kind: "take_where"`, `"mutate_where"` or, since 2026-11-23, `"read_where"`,
and carries `filter`, the filter of §13.2 as declared (a `{key, param}`
clause is shown as declared, not evaluated). `launched.consumed` names the
token taken; a `read_where` edge takes none, and no notification tells of
the token it reads (§5.1).

A keyed edge whose filter holds input clauses (§13.2) chooses its token by
another input of its transition (since 2026-11-23): it is a **bound edge**,
and the input its clauses name is its **source**. A runtime refuses, when
the net is built, a bound edge:

- whose input clauses name more than one place, or a place its transition
  does not read;
- whose source's edge gives the body every token of its place rather than
  one (a `take_all`, `drain`, `survey` or `read_all` edge, and in Python a
  snapshot or mutate edge whose argument is annotated `list[T]`), so that a
  source is a `take`, `take_where`, `snapshot`, `mutate`, `mutate_where`,
  `read` or `read_where` edge that gives one token (the read kinds since
  2026-11-23);
- whose source's edge is bound itself, so that there are no chains and no
  cycles (an edge that names its own place is its own source);
- that names a key its own place does not declare, or an input key the
  source's place does not declare;
- whose place, or whose source, its transition reads through a second edge
  (both runtimes refuse a bound edge, or its source, on a place the
  transition reads twice, and any place a read edge reads, §5.1; until
  2026-11-28 the Rust core refused every place a transition read twice).

Several edges may be bound to one source, and one filter may hold several
input clauses naming the same source, beside constant and parameter
clauses.

**Which pair fires**: for each source, the oldest source token that has a
match, with the oldest match for it. A source's candidates are its place's
tokens in queue order, for a `take_where` or `mutate_where` source only
those its own filter keeps. A candidate has a match in an edge bound to it
when the bound place holds a token that the bound edge's whole filter keeps,
each input clause reading the candidate, and its match is the oldest such
token. The first candidate with a match in every edge bound to it fires
with those matches; a candidate with none waits where it is and does not
hold back the candidates behind it, and the sources of one transition
choose independently. The transition is fireable when every source has
such a pairing, its other edges hold as for any edge, and its guard passes.
Its firing takes, copies or hands over exactly the chosen tokens, each from
where it stands, and leaves every other token where it is, with its id;
`launched.consumed` names the tokens taken in the order the transition's
consuming edges stand in `edges[]` (§5.1), a token a bound `mutate_where` edge or a
`mutate` source hands over is told as `mutated`, as for any mutate edge,
and a token a bound `read_where` edge or a `read` or `read_where` source
reads is told by nothing (§5.1). A firing that fails and puts back what it took (`restored: true`,
§7.1) puts every token it took back at the front of its place, with its id,
the source's and the bound edge's alike.
