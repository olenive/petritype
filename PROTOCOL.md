# The petritype net protocol

Status: **protocol version 4**, since 2026-12-18; §10 says how it differs
from version 3 and where the earlier texts are, and `CHANGELOG.md` how it
came to be. Both runners implement it, the Rust one (`petritype-runner`, in
`../petritype-rs`) and the Python one (`python -m petritype.runner`,
`DESIGN_RUNNER.md`), and both replay the shared transcripts of §11; the Bevy
visualiser (`../petritype-bevy`) hosts either as a net process. This file is
the single source of truth for the protocol; the other repositories link
here and do not restate the shapes:

- library side (Python): [`DESIGN_RUNNER.md`](DESIGN_RUNNER.md)
- library side (Rust): `../petritype-rs/DESIGN.md` §19
- server: `../petritype-server/dev-docs/RUNTIMES_AND_PROTOCOL.md`
- viewers: `../petritype-bevy/DESIGN.md`,
  `../petrivelte/implementation_docs/PROTOCOL_V1_FRONTEND.md`

Canonical URL: <https://github.com/olenive/petritype/blob/main/PROTOCOL.md>.

---

## 1. What it is for

A Petri net is written in one language: its transition functions are code. The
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
  refuses at build an empty name of anything a net declares, of a place,
  transition, group, parameter or control since 2026-11-28), and none has a
  special meaning: a reference
  to something inside another thing is structured, a port place by the pair
  of its subnet place and its own name (§12.7), an inner net by a list of
  steps (§12.1).
- **Token ids are strings holding a decimal integer**, for example `"17"`.
  Within one generation of a net (§4) an id is handed out once and never
  given to another token, so a viewer may key animations, caches and
  selections by it. A token keeps its id while it rests in a place, when a
  failed firing puts it back, and when a firing passes it on to a place of
  the same net (since 2026-12-04); passed on into another net it takes an id of
  that net. The first id of a generation is the runtime's choice (the Rust
  runner starts at `"0"`, the Python runner at `"1"`); nothing may depend on
  it. Strings rather than numbers because a JavaScript number loses
  precision above 2^53 and a Rust `TokenId` is a `u64`; the runner converts
  at the boundary. A reader treats the id as opaque and compares it as a
  string. A place lists its tokens in order of arrival, which a token passed
  on joins as the newest, or, passed on to the place it was taken from, where
  it stood (since 2026-12-05), so ids need not rise along a place. Ids are per
  net: a port place's tokens carry the ids of its subnet, which mints them
  (§12.7).
- **Times** are ISO 8601 strings in UTC (`"2026-10-03T09:15:02.413Z"`);
  durations are `duration_ms` as a JSON number.
- **Amounts.** The number of a quantitative place (§5.1), whole or real, is
  a JSON number of the place's kind: a whole one an integer, a real one the
  shortest decimal text that reads back to exactly the same 64-bit float. A
  real is read as the float nearest to its text, however it is spelt: `2`,
  `2.0` and `2e0` are one number, and so are `1e-7` and `1e-07`. Nothing may
  depend on the spelling, and two texts are compared as numbers.
- **A real that is not a number.** A token that is a real, or a real within
  a token, may be a NaN or an infinity, for which JSON has no number. Its
  JSON value is then the text `"NaN"`, `"Infinity"` or `"-Infinity"`, read as
  that number where a real is asked for and as a text where a text is.
  Amounts, limits, keys, parameters and times are always finite.
- **Unknown fields are ignored and unknown notifications are skipped.** That
  is what lets a version grow without a bump (§10). A saved net (§12.5) is
  the exception: an unknown key is refused, and so is one left out.
- Optional fields are marked `?` below and are omitted, never `null`, unless
  stated otherwise. That is what a runtime writes; what it reads is more
  forgiving: `null` for an optional field of a request counts as the field's
  absence, so `query {filter: null}` is `query {}` and `get_state
  {token_limit: null}` is `get_state {}` (since 2026-10-12).
- A reader refuses a message that lacks a field this version always sends,
  naming the field, and reads a missing optional field as absent (since
  2026-12-07).

## 3. Framing (net process, stdin and stdout)

One JSON object per line, UTF-8, no newline inside an object. Three kinds,
told apart by their keys:

| kind | shape | direction |
|---|---|---|
| request | `{"id": string, "method": string, "params"?: object}` | host to net process |
| response | `{"id": string, "result": object}` or `{"id": string, "error": {"message": string, "code": string, "data"?: object}}` | net process to host |
| notification | `{"method": string, "params": object}` | net process to host |

- The request `id` is chosen by the host and echoed in the response. Requests
  are answered in the order they arrive, except a `fire`, `step` or `launch`
  that waits for its firings (§6.3). A request
  without `params`, or with `params: null`, has the params `{}`.
- **Every notification a request causes up to its answer is written before
  the answer.** A `fire` or `step` answers at launch, so the landing of a
  firing whose function runs on is told after it unless the request asked
  to `wait` (§6.3).
- **stdout belongs to the protocol.** User code in transition functions prints;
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
- A line that holds a whole number of more digits than the runtime reads, 4,300
  in the Python runner, is `invalid_params`, answered with its `id` (since
  2026-12-29).
- When stdin reaches end of file the net process exits at once, abandoning
  the transition functions still running; an inline one holds the runner
  until its firing lands (§6.3).

### Error codes

`error.code` is one of a closed set, so a host can map it to an HTTP status
without parsing `message`:

| code | meaning |
|---|---|
| `unknown_method` | no such method |
| `invalid_params` | params missing or of the wrong shape |
| `overtaken` | a driving request from a viewer that has had one of the same or a higher number applied; nothing changes, and `data` says which (§6.7) |
| `not_loaded` | the method needs a loaded net |
| `unknown_net` | `load` named a net this process does not carry, or a `path` or `nested_id` (§12.1) names no live inner net |
| `load_failed` | the factory raised or the net did not build |
| `unknown_place`, `unknown_transition`, `unknown_token` | a name or id that does not exist now, in a request or in the command a press gives (§6.6) |
| `unknown_control` | `press` named a control the net does not declare (§6.6) |
| `not_serializable` | the place has no JSON form, so a token cannot be injected or shown as JSON |
| `invalid_token` | a token given may not stand in the place: the JSON did not decode to its type, a press's command carries one not of it (§6.6), a key of it cannot be read, or a net it carries may not enter |
| `quantitative_place` | an act on tokens at a quantitative place, which holds a number (§5.1): an `inject` of a token, a press's command, or a request for tokens that names it (§13.3); told alone |
| `encapsulated_net` | `inject` named a place of an encapsulated net that is not one of its ports, a port pair of one of its subnet places included, or any place of a net inside an encapsulated net (§12.7) |
| `held_by_firing` | a change addressed into a net a firing holds, a subnet held by a firing at one of its ports included: an `inject`, a `launch`, a `cancel` (§12.3) or a press's command (§6.6) |
| `place_full` | a request's write would take a place over its capacity (§5.1): an `inject` or a press's command (§6.6); nothing changes |
| `below_minimum` | a request's write would leave fewer tokens present than before and fewer than the place's minimum (§5.1): a press's command (§6.6); nothing changes |
| `within_tolerance` | an amount added or removed is no more than its place's absolute tolerance, or too small to change its number, and so nothing there (§6.4) |
| `amount_being_read` | a write would leave a quantitative place less than a firing reads there, or would set its number while one reads it (§6.4); or a `fire` or press of a transition whose take waits for such a read to end (§5.2) |
| `function_still_running` | a launch (`fire`, `step`, `launch`, `start`, a `press` that fires or launches) while a function the engine abandoned has not returned (§6.3); the message names each such function, where it is and why it was abandoned: its firing ran out of time, passed its deadline or was cancelled |
| `net_held` | a launch in a net held still: a `launch` addressed to a net inside (§12.3) |
| `not_enabled` | a `fire` or press of a transition that is not enabled, a place's limit holding it back included (§5.2), the `message` saying why where one reason is plain; a `launch` or a launch control's press of a reservation whose transition is switched off (§6.3) |
| `not_due` | a `fire` or press of a timed transition enabled and not yet due, the `message` naming it, its net, the instant it is due and the clock's reading (§6.3) |
| `outranked` | a `fire` or press of a transition a transition of higher priority holds back (§5.2) |
| `tokens_being_read`, `carrier_busy` | a `fire` or press of a transition that waits for a free token: one a firing reads, a subnet that it or a firing it waits for reads whole (§12.3, `tokens_being_read`), or one carrying a net with a firing in flight, unless the arc moves it (§5.2), or, to an arc that does not pass on every token it takes or cancel what is reserved, one reserved or between tries; `tokens_being_read` also a press's command that removes or replaces a token a firing reads, and `carrier_busy` one that would send away or bring in a token whose net has a firing reserved, in flight or between tries, at any depth (§6.6) |
| `waiting_for_thread` | a `fire`, a `launch` or a press whose transition function does not fit the thread limit, or needs a thread while the system refuses one (§6.3) |
| `thread_unavailable` | the system refused a thread, no call counting (§6.3); a notification of the same name tells a due try refused one where no answer does (§7.2) |
| `no_spawner` | a launch of an async transition function that no executor takes: the runtime was handed none, or its executor refused the task; nothing was taken (§6.3) |
| `wait_would_block` | a request that would wait for an async transition function whose executor runs tasks only on the runtime's own thread, a `fire`, `step` or `launch` with `wait` among them; nothing changes (§6.3) |
| `not_reserved` | a `launch` or a `cancel`, or a press of a launch or cancel control, when nothing is reserved for the transition, the firing named is not reserved, or the transition does not wait for its launch (§6.3) |
| `clock_not_simulated` | `advance` or `set_clock_rate` on a real clock (§6.3) |
| `due_first` | `advance` on a clock that stands still while something due has not happened, or past the next time something is due; `message` names what, its net and the instant, and `data` each other thing it would pass (§6.3) |
| `net_function_failed` | a guard, filter, binding function, priority, timing or selector, or a copy of a token, failed, or an observer the program attached, whatever it raised where the request's own change was made; `message` says what the request had done, told before the answer: before any launch, after how many, or after the cancel (§6.3) |
| `key_failed` | the request's change was made: the change, or the end of a firing the answer waits for, stands and was told, but a key of a token whose net it changed could not be worked out again, and the token rests without keys; `data` names it (§13.1) |
| `unsupported` | this runtime cannot do this (for example `set_param` in a runtime without it) |
| `internal` | anything else; `message` says what; the request's change, where it was made, stands and was told |

A code is the name of its reason in every library, each in its language's
spelling: `place_full` is `PlaceFullError` in Python. A reason that has no code
of its own, answered `invalid_params` where a request meets it, has one name too:

| reason | meaning |
|---|---|
| `before_now` | a clock asked to go to, or a run until, an instant before the clock's reading (§6.3) |
| `nothing_due` | `advance` to the next time anything is due, with nothing due (§6.3) |
| `built_otherwise` | a saved net was built with other values of its parameters than the net it would go into; no request loads one |

A write is an `inject`, a `remove_amount`, a `set_amount`, or the command a
press gives (§6.6) that puts, replaces or removes tokens, writes an amount,
sets a parameter or moves a switch. One refused
for several reasons at once tells them all (since 2026-12-24): `code` is the
first's, `data` is `{"also": [{code, message}, ...]}`, the others, and
`message` says each after its own words. `data` is absent where there is one
reason. An `advance` that would pass several things due tells them so too
(§6.3). A write's reasons come in this order, from what never changes to what
soon does:

1. what the request names does not exist, or is of the wrong shape, a place
   whose tokens have no JSON form, and an act on tokens at a quantitative
   place, included: told alone;
2. what is given cannot stand in the place: a token that does not decode or
   is of another type, then a key that cannot be read, then a net it carries
   that may not enter, one with a quantitative place that an arc's `reaches`
   names included, `invalid_token`; a parameter's value of another kind,
   or one that has no JSON form it reads back from, and an amount that is no
   number the place takes, `invalid_params`; an amount within the place's
   absolute tolerance, or too small to change its number,
   `within_tolerance`, told in place of what the place's limits and reads
   would say;
3. the net's definition does not let the write in, `encapsulated_net`: the
   place is not a port, then each encapsulated net around, the nearest first;
4. the place as it stands: a token it does not hold, `unknown_token`, or else
   `place_full` or `below_minimum`;
5. what a firing holds: the net, then a subnet, `held_by_firing`; a token,
   `tokens_being_read`; an amount, `amount_being_read`; a net a token carries, one that would enter before one
   that would leave, `carrier_busy`.

A reason leaves out only what it makes meaningless: a token of another type
is told for its type alone, whatever it carries, and one the place does not
hold has no reader. Each reason is told as often as it holds, by token and by
firing, in the order they stand; the `message` says the first three of a kind
and how many more. A `message` in `also` is the reason alone, naming no act.

```json error
{"id": "9", "error": {
  "code": "below_minimum",
  "message": "a press of 'remove' is refused: place 'Reference' keeps 1, and it would be left with 0 of the 1 present; also, firing 3 of transition 'Read' reads token 7, until it lands",
  "data": {"also": [
    {"code": "tokens_being_read",
     "message": "firing 3 of transition 'Read' reads token 7, until it lands"}]}}}
```

A write a transition function makes into a net it took goes by the same order
(since 2026-12-24): refused for several reasons, it fails
its firing's try, and the `error` of the `failed` or `try_failed`, the log
entry and an `execution_stopped` tell them all in one such sentence, with no
`data`. What its arc's reach does not allow is of the third kind; a token it
removed already is of the fourth.

An error's `message`, the text of a `failed`, a log entry and an
`execution_stopped`, and a `waiting`'s `words` (§5) are for people. Where they
name a net they name it as a request addresses it: the loaded net by the name `load` gave it
(`net 'controls'`), an inner net by its template and nested id
(`net 'Cabin' (nested_id 17)`) or by its nested id alone
(`the net with nested_id 17`), and a net that is not loaded, one a factory
built say, by its template (`net 'Cabin' (not loaded)`) or as
`a net that is not loaded`. So is a net that an error or a panic of the
program's names in the library's words, where the runner can tell which net
it is (since 2026-12-23). Half a character in an error's text, a surrogate
alone, which UTF-8 cannot write, is written out as `\ud83d` (since 2026-12-24).

A host that meets a code it does not know treats the response as a failed
request with that code, keeping the code as written and reading the rest of
the response, as it treats any error, and may map the code as it maps
`internal`. The Rust runner's `protocol` types keep such a code as
`ErrorCode::Other` from 0.3.0; a client built on 0.2.x fails to read the
response.

## 4. Identity over time: generations and stamps

- **`generation`** (integer) counts loads and resets of the net in this
  process, starting at 1 on the first `load`. Token ids are unique within a
  generation. A reset rebuilds the net from its factory, and a Rust net
  rebuilt from its builder numbers its tokens from the start again; rather
  than ask every runtime to offset its ids, the protocol says so out loud. A
  viewer that sees the generation change drops every token it holds and
  refetches state.
- **`marking_stamp`** (integer) counts the changes of what a net holds:
  its tokens and who holds each, its firings, its switches and parameters,
  and whether a firing holds the net itself (§12.3). Each change is one
  state notification (§7.1) on the net's own stream, which raises it by
  **exactly one** and is stamped with it, so a viewer holding stamp *v*
  expects the next at *v + 1*; anything else is a gap, and the viewer
  refetches `get_state`. Every response that reads state says which stamp
  it reflects; a request that changes nothing does not move it. It never
  decreases during the life of a net process: `load` and `reset` keep it,
  and `reloaded` (§7.2) carries it and means "refetch". A firing moves it at
  each of its lines (§6.3): its `reserved`, when it waits for its launch,
  its `launched`, the `try_failed` and `try_launched` of each further try,
  its `landed` or `failed`, and the `function_returned` of a function
  abandoned. A port place is in the
  markings of two nets, its subnet and the net around it, so a change of
  it raises both stamps by one, told by one notification that carries
  both (§12.7). Nothing compares stamps across runtimes.
- **Readings** move no stamp. A state shows five kinds: what is worked
  out from the net and its surroundings, every entry of a transition that
  `enabled` tells (§5.2), told by `enabled`; what belongs to the whole tree
  and every net's state shows, the clock and `next_due`, `threads` and
  `running`, told by the loaded net's `clock` and `enabled` and by the
  `running` every line carries; what a token that carries nets
  shows of them, its `label`, its `keys` and the `count` and `marking_stamp`
  of `nets[]` and `subnet`, right as of the token's own last line, which a reader that wants
  fresh reads again; that a firing's cancel was asked, `cancel_asked` (§5.2),
  which no notification tells as it is asked; and what the net waits for,
  `waiting` (§5), worked out from the net and the nets inside it as the state
  is read, and told otherwise only by an `execution_stopped` or an `idle`
  (§7.2). In a net inside, `waiting_for_thread` is
  right as of that net's last `enabled`; the loaded net's `threads` always
  tells what is in use and whether the system refuses a thread, from which a
  reader works out which firable transitions wait (§5.2).
- **`running`** (boolean) says whether the net process is executing on its
  own (after `start`, until `stop` or quiescence).
- **`running_stamp`** (integer) stands beside `running` wherever that is
  told. It counts from 0 and rises by one each time `running` changes,
  whatever changed it: a `start`, a `stop`, a run that ends by itself or on
  a failure, a `reset` or a `load` that ends one. It counts no requests: a
  `stop` of a net at rest leaves it. Lines may arrive out of order (§9), so
  a reader keeps the `running` of the highest `running_stamp` it has read;
  two lines with the same stamp say the same `running`. Of a line with a
  lower one it ignores `running` alone: `marking_stamp` orders the rest,
  and does not order `running`, since a `start` and a `stop` change no
  marking. Like `marking_stamp` it goes on through `load` and `reset`; a
  new net process starts both at 0 (§9.1, rule 7).

## 5. The state shape

`get_state` returns the following, here from the Python runner with the
`words` of `waiting` cut short:

```json State
{
  "protocol_version": 4,
  "runtime": "python",
  "net": "parcel-office",
  "generation": 1,
  "marking_stamp": 5,
  "running": false, "running_stamp": 0,
  "clock": {"kind": "simulated", "now": "2026-12-08T10:00:01.300Z", "rate": 1},
  "topology": {
    "places": [{"name": "Receiving", "type_name": "Parcel", "serializable": true},
               {"name": "Rates", "type_name": "Rates", "serializable": true},
               {"name": "Sorting", "type_name": "Parcel", "serializable": true}],
    "transitions": [
      {"name": "Sort",
       "detail": {"function_name": "sort", "signature": "(parcel: Parcel, rates: Rates) -> PassOn[Parcel]"},
       "runs": "thread", "waits_for_launch": false, "real_time_limit": 300.0, "auto_concurrency": 1,
       "per_thread": 1, "priority": 0.0, "tries": 1, "switched_off_when_failed": false},
      {"name": "Weigh", "detail": {"function_name": "weigh", "signature": "(parcel: Parcel) -> PassOn[Parcel]"},
       "runs": "thread", "waits_for_launch": false, "real_time_limit": 0.5, "auto_concurrency": 1,
       "per_thread": 1, "priority": 0.0, "tries": 1, "switched_off_when_failed": false}
    ],
    "arcs": [
      {"name": "parcel", "place": "Receiving", "transition": "Sort", "direction": "in", "does": "take"},
      {"name": "rates", "place": "Rates", "transition": "Sort", "direction": "in", "does": "read"},
      {"name": "parcel", "place": "Sorting", "transition": "Sort", "direction": "out",
       "count": {"as_many_as": "parcel"}, "passes_on": "parcel"},
      {"name": "parcel", "place": "Receiving", "transition": "Weigh", "direction": "in", "does": "take"},
      {"name": "parcel", "place": "Sorting", "transition": "Weigh", "direction": "out",
       "count": {"as_many_as": "parcel"}, "passes_on": "parcel"}
    ],
    "tie_break": "first_declared"
  },
  "transitions": {
    "Sort": {"switched_on": true, "enabled": false, "enabling_degree": 0, "waiting_for_free_token": false,
             "firable": false, "waiting_for_thread": false, "reserved": [],
             "in_flight": [{"firing": 2, "launched_at": "2026-12-08T10:00:00.284Z",
                            "tokens": [{"arc": "parcel", "place": "Receiving", "does": "take", "id": "2",
                                        "label": "{\"id\":2}"},
                                       {"arc": "rates", "place": "Rates", "does": "read", "id": "4",
                                        "label": "{\"zone\":7}",
                                        "held_by": [{"firing": 2, "transition": "Sort"}]}]}],
             "between_tries": [], "counts": {"reserved": 2, "launched": 2, "landed": 1, "failed": 0}},
    "Weigh": {"switched_on": true, "enabled": true, "enabling_degree": 0, "waiting_for_free_token": true,
              "firable": true, "waiting_for_thread": false, "reserved": [], "in_flight": [], "between_tries": [],
              "counts": {"reserved": 1, "launched": 1, "landed": 0, "failed": 1}, "priority": 0.0}
  },
  "marking": {
    "places": {
      "Receiving": {"count": 1, "tokens": [{"id": "3", "label": "{\"id\":3}", "fill": "#d94f4f",
                                            "held_by": [{"firing": 3, "transition": "Weigh"}]}]},
      "Rates": {"count": 1, "tokens": [{"id": "4", "label": "{\"zone\":7}",
                                        "held_by": [{"firing": 2, "transition": "Sort"}]}]},
      "Sorting": {"count": 1, "tokens": [{"id": "1", "label": "{\"id\":1}"}]}
    }
  },
  "progress": {
    "counts": {"reserved": 3, "launched": 3, "landed": 1, "failed": 1}, "last_landed": "Sort",
    "last_progress_at": "2026-12-08T10:00:00.003Z"
  },
  "abandoned": [{"firing": 3, "transition": "Weigh", "kind": "timed_out", "launched_at": "2026-12-08T10:00:00.284Z"}],
  "threads": {"limit": 4, "in_use": [[1, 2]]},
  "waiting": {"kind": "free_token", "words": "transition 'Weigh' waits for a free token: ...",
              "transition": "Weigh", "token": {"place": "Receiving", "id": "3"}, "use": "take",
              "holder": {"firing": 3, "transition": "Weigh", "state": "keeps"}}
}
```

`clock` is the clock the net goes by, the loaded net's for every net inside
it (§6.2): `{"kind": "real", "now", "next_due"?}` or `{"kind": "simulated", "now",
"rate", "next_due"?}`, `now` its reading, `rate` a number, a whole one written without
a fraction (`0`, `60`), and `next_due` the earliest instant anything is due in the
loaded net's tree (§6.3), absent when nothing is; it may be the reading or before it,
for something due that has not happened. The next try and the deadline of a firing
whose cancel was asked are due nowhere (§6.3). Every instant a state or a notification
tells of a net (`reserved_at`, `launched_at`, `due_at`, `deadline_at`,
`enabled_since`, `due`, `next_due`, `last_progress_at`, `idle_since`, a log entry's
`started_at`) is on that clock; a `duration_ms` is real time.

`waiting`, absent where nothing waits, is what the net waits for, as its
library answers it (since 2026-12-21), a reading (§4). It is absent where a
run that went on would launch something (since 2026-12-22): in the net, or in a
net its deep step enters (§12.3), a net held still counted free where the next
step of the net around would let it go, or a try due in any net of the tree no
firing holds still, a driven one included, unless all of it waits for a
thread as below; a net a firing holds launches nothing, so its own state says
what is due there, or which firing holds back what is enabled or reserved
there; and where none of these holds. For a net inside that a firing holds
itself, with something enabled in it, or a firing reserved in it or a net
inside it whose cancel was not asked, it is `held`, without a `token`, before
any other, since neither launches until that firing lets go (since
2026-12-23). Else it is the first that holds, in this order:

| `kind` | the net waits for | fields beside `kind` and `words` |
|---|---|---|
| `launch` | a firing reserved, here or in a net inside, the first in walk order whose cancel was not asked (§5.2), to be launched (§6.3) | `firing`, `transition`, `path?`, `nested_id?`; `clock?`, a `clock` object of what it waits for on the clock beside the reservation |
| `thread` | in a net inside only, nothing in flight in it or a net inside it: all it would launch, a try due among it, waits for a thread that a firing outside it has (since 2026-12-22). A `clock` object that names what was due by a run's `until`, or what is due in a net held, goes before it | `transition`; `firing?`, for a try; `path?`, `nested_id?`; `holder`, `{firing, transition, path?, nested_id?, state, cancel_asked?}`, the first firing in walk order that has a thread, `state` `"in_flight"` |
| `clock` | nothing in flight in the tree, and something a run wakes for due later: a timed transition here or in a net a deep step enters, enabled and not yet due; the next try, or the deadline, of a firing between tries in any net of the tree no firing holds still, a driven one included; or, where it comes sooner, a transition that reads external state asked again in a net a deep step enters. The first due; of things due at one instant, the one a run does first. Before any of these, whatever is in flight, something due by `now` in a net a firing holds (§12.3), or a subnet one holds at a port, which waits until that firing lets go: the first timed transition, try, or deadline of a firing between tries or in flight (in flight since 2026-12-29, unless its function returned in time), but no deadline in a net held at a port alone, which fails its firing at the next call (since 2026-12-22) | `at`; `what`, what is due: `"fire"`, `"recheck"`, `"try"` or `"deadline"`; `transition`; `firing?`, for a try or a deadline; `path?`, `nested_id?`; `switched_off`, true for the deadline of a firing between tries whose transition is switched off; `holder?`, present exactly where the net at `path` is held so, the first firing that holds it, `{firing, transition, path?, nested_id?, state, cancel_asked?}`, `state` `"reads"` or `"keeps"` its token, or `"in_flight"`, `"reserved"` or `"between_tries"`, having taken the token or having an arc on the port |
| `switch` | a firing between tries whose transition is switched off, with no deadline (§6.3) | `firing`, `transition`, `path?`, `nested_id?` |
| `free_token` | a transition kept enabled, here or in a net a deep step enters, every binding of which fits a token in use (§5.2) | `transition`, `path?`, `nested_id?`; `token`, `{place, port?, id}`, the first token in use, at a place of that net; `use`, what the transition would do with it: `"take"`, `"read"`, `"handed"`, its reset arc's filter over all would be handed it, or `"at_place"`, another token at one of its places; `holder`, `{firing?, transition, path?, nested_id?, state, cancel_asked?}`, the firing that holds it, `state` `"reads"`, `"keeps"` (its function abandoned, §6.3), `"in_flight"`, `"reserved"` or `"between_tries"` (in a net the token carries, at any depth). Where what other firings read of an amount leaves too little to take, `amount`, `{place, port?, amount}`, what it would take, stands in place of `token`, `use` is `"take"`, and `holder` is the firing that reads the most, the lowest id of several. Where a transition waits for a subnet that a read arc reads whole (§12.3, since 2026-12-31), `token` is `{place}`, the subnet place alone. `use` is `"read"` where the transition reads the subnet, and `holder` is then the firing in flight there, or the one that takes from a port of it or puts into one, with its own `state`; it is `"change"` where the transition would do that itself, and `holder` is a firing that reads the subnet, or one whose abandoned function still reads it, `state` `"keeps"` |
| `held` | a net a token carries has something enabled, at any depth, and is held still by a firing that reads the token or whose abandoned function keeps it (§12.3), or a subnet has something enabled and is held still by an abandoned function that read it whole (`token` is then `{place}`, the subnet place alone); or, `token` absent, the first answer of all, in a net inside only: the net whose state it is has something enabled, or a firing reserved as `launch` names one, and is itself held, by a firing that holds a token it is carried by, at any depth, or has an arc on a port of a subnet it is or is inside, so that nothing launches there until that firing lets go (since 2026-12-23) | `path?`, `nested_id?` of the net the token is in, or of the net held; `token?`, `{place, id}`; `holder` as above, `state` `"reads"` or `"keeps"`, and for the net held itself `"in_flight"`, `"reserved"` or `"between_tries"` too, the first of several to take hold (§12.3), as `clock` names it too |

A `path` and `nested_id` (§12.1) name the net they are about, from the loaded
net down whichever net's state carries them, and are absent for the loaded
net. `at` is an instant written as every time is; it is at or before `now`
where a run given `until` stopped with something due that it had not brought
about (§6.3), and where `holder` says who holds its net. There the `clock`
kind may stand beside a firing in flight, and the `path` of a net whose token
that firing took says where it was taken from. A token's `id` is a string (§2), and a holder's `firing` is absent
where none is listed; its `cancel_asked` is `true` once that firing's cancel was
asked (§5.2). `words` says it for people, in the runtime's own words,
which end where it is, innermost first, and name nothing the fields do not.

`abandoned` lists the net's own firings whose functions the engine abandoned
and which have not yet been told returned, each as `{firing, transition, kind,
launched_at, generation?}`: `kind`, why the firing failed, `"timed_out"`,
`"deadline_passed"` or `"cancelled"`; `launched_at`, when it launched, written as every time is;
`generation` for a firing of an earlier generation (§6.3). It is empty
otherwise. The state of a net that a firing holds through a token carrying
it directly carries `held_by` (§12.3), and so does that of a subnet that an
abandoned function keeps. `threads` is the loaded net's
(§6.3): `limit`, the thread limit `load` set, and `in_use`, the threads in
use, `[per_thread, count]` pairs in ascending `per_thread`, `count` the calls
on threads of transition functions whose transitions declare that
`per_thread`, above 0, counted over the loaded net and every net inside it;
`[]` when none counts. A call counts from its
firing's `launched`, or its try's `try_launched`, to its `landed`, `failed`
or `try_failed`, however early its function returned, and an abandoned one
(§6.3) on to its `function_returned`, so `in_use` changes only with those
lines. `refused`, `true`, is sent only while the system refuses a thread in
the tree (since 2026-12-21): from a launch it refused a thread while a call
counted, which may tell nothing else, to the `landed`, `failed` or
`try_failed` that next ends a try on a thread. While it holds, every firable
transition whose function needs a thread waits for one, whatever `in_use`.
Every net's state shows `threads`.

### 5.1 Topology

Changes only on `load` and `reset` (a new generation), so a viewer fetches it
once per generation and lays it out.

- `places[]`: `name`; `type_name`, the runtime's own spelling of the token
  type, for display only; `serializable`, present on every place but a
  subnet place (which holds no tokens), whether tokens of this place have a
  JSON form (decides whether `inject` and `get_token` with `kind: "json"` can
  work); `nested?`, `true` when tokens of this place may hold nets of their
  own (§12); `autonomous?`, present exactly on a place that holds nets (a
  nested place or a subnet place), `true` where its nets launch in turn with
  the net around them and `false` where they are driven, fired by the program
  alone (§12.3); `port?`, `true` on a place that the net's definition
  marks as a port (§12.7), where a net not declared exposed takes tokens from
  outside (`exposed?`, below), in the net's own topology, whichever net it
  is: a subnet, whose ports the net around it reaches by its arcs, a net a
  token carries, whose ports an outer arc may name in `reaches` (below), or
  the loaded net. A place whose tokens carry nets declares no ports of its
  own: the nets arrive in tokens as the net runs and may differ, so each
  token's net shows its own ports when it is read by `path` or `nested_id`
  (§12.3), and an arc's `reaches` is the outer net's statement of what it
  reaches; `capacity?`, the most tokens the place may hold, present exactly
  when it declares one, and `minimum?`, how many tokens a token leaving it
  must leave behind, present exactly when it declares one above 0, both whole
  numbers fixed with the definition (a port listed in its subnet place's
  `ports` carries them too; a reader refuses a capacity of 0);
  `keys?`, the keys the place derives from its tokens, each
  `{name, kind}`, in declaration order, present only when the place
  declares keys or shows one of the library's (§13.1); `style?`, how a viewer draws the place, present
  only when the net declares one. The one style so far is `{"fill":
  "token"}`, a rule the viewer evaluates: while the place
  holds exactly one token and that token has a `fill` (§5.3), the place is
  filled with that colour; a firing's input or output highlight wins while it
  lasts; otherwise the theme's fill. No notification carries a style: the
  viewer already has the token's colour. `group?`, the name of the group the
  place is in, present only when it is in one (`groups?`, below; since
  2026-11-21). A subnet place, which holds a net of its own and no tokens, is
  `{name, type_name, subnet: true, ports, autonomous, group?}`, with its port
  places listed in `ports` (§12.7). A **quantitative place**, which holds one
  number in place of tokens (`rules/quantitative-places.md`), is `{name,
  quantity, port?, capacity?, minimum?, absolute_tolerance?,
  relative_tolerance?, group?}`: `quantity`, the kind of its number,
  `"whole"` or `"real"`; `capacity`, where declared, and `minimum`, where
  it is other than 0; and `absolute_tolerance` and `relative_tolerance`,
  both on every real place, declared or not, and neither on a whole one,
  each in numbers of that kind (§2). Its capacity may be 0, and
  either limit below 0. It carries nothing that goes with tokens. A reader
  refuses one whose limits contradict each other. `Vat`, with a real number,
  beside a place of whole ones:

  ```json TopologyQuantitativePlace
  {"name": "Vat", "quantity": "real", "capacity": 10.0, "minimum": 0.5, "absolute_tolerance": 0.001, "relative_tolerance": 1e-09}
  {"name": "Till", "quantity": "whole", "port": true, "minimum": -20}
  ```
- `transitions[]`: `name`; `detail?`, a free object of runtime-specific
  introspection (Python: `function_name`, `signature`, `docstring`; Rust:
  `params`, the parameter type names). A viewer may show
  `detail`; it must not depend on any key in it. `group?`, the name of the
  group the transition is in, present only when it is in one (since
  2026-11-21). `binding_function?`, the transition's binding function,
  present only when it has one, in a filter's shape (§13.5):
  `{"function": "declaration_order", "arcs": ["a", "b"]}` or `even_shares`
  alike, `[]` naming none, so every arc of all; `{"function":
  "as_much_as_fits", "arc": "a"}`, or `"amount": "extent"` in place of
  `arc`; `{"function": "cut_to_limits",
  "binding_function": {"function": "heaviest_two"}}`; or a designer's by its
  name alone, `{"function": "heaviest_two"}`. `guard?`, the transition's guard,
  present only when it has one, in a filter's shape (§13.5):
  `{"function": "same_key", "arcs":
  [{"arc", "key"}, {"arc", "key"}]}`, `{"function": "all_of", "guards":
  [...]}`, or a designer's guard by its name alone, `{"function": "fits"}`,
  what it reads not listed. `placement_function?`, present only when it has
  one, its name alone in a function's shape, `{"function": "interleave"}`:
  the function that answers, from what the transition function returned,
  an ordered list of output arcs and tokens, the order in which they land
  (§6.3). `runs`, how its transition function runs: `"thread"`, on a thread
  of its own; `"inline"`, on the
  engine's own thread; `"async"`, as a task of the runtime's executor
  (§6.3); or `"none"`, where it has none and only moves amounts: its firing
  takes no thread and lands as an inline one does, it cannot fail, so its
  `tries` is 1 and `switched_off_when_failed` `false`, and it carries no
  `detail` and no `real_time_limit`; `waits_for_launch`, whether a firing
  chosen for it is reserved and waits for a `launch` (§6.3); `real_time_limit`,
  the seconds of real time one of its firings may take, its own or its net's (§6.3);
  `auto_concurrency`, the most of its firings that may be reserved, in flight
  or between tries at once, a
  whole number, at least 1, 1 by default: above 1 no order is promised between
  them, and two may read one token; `per_thread`, how many calls of its
  transition function count as one thread against the thread limit, each
  running on a thread of its own, a whole number, at least 1, 1 by default and
  always 1 for a function on no thread; and `priority`, a finite number, `0.0` by default, or
  the name of its priority function as a string (§5.2). All six on every
  transition, but for the `real_time_limit` of one with no transition function (Python since 2026-12-06 and 2026-12-07). `reads_external_state?`
  on a transition whose guard, a filter, its priority or its binding
  function reads what the net does not hold, so the net asks it again
  rather than keeping its answer:
  `{}` for the mark alone, with `recheck_every`, seconds as a number, and
  `what`, a short text, when stated: `{"recheck_every": 1.5, "what": "the
  clock"}`. Absent on any other. `timing?`, on a timed transition, when it is
  due once enabled, and `net_time_deadline?`, on one that declares it, by when
  each firing must land after its launch, each in a filter's shape:
  `{"function": "after", "length": 300.0}`; `{"function": "every", "length",
  "anchor"?}`, `anchor` an instant, present only when given; `{"function":
  "daily_at", "time": "08:00", "utc_offset": "+01:00"}`, the texts as declared;
  or a designer's by its name alone, `{"function": "rested"}`. A length is
  seconds as a number. An argument that is a net parameter is `{"parameter":
  name}` in its place. `tries`, how many times a firing's function may be
  started, a whole number, 1 or more, and `switched_off_when_failed`, whether a
  failure that is not a cancel switches the transition off, each its own, else
  its net's, else 1 and `false`, on every transition (since 2026-12-14);
  `wait_between_tries?`, on one whose `tries` is above 1, in a timing's shape,
  the standard timings or `{"function": "doubling", "length"}` (the length times
  2 to the power of the number of the try that failed less 1), a designer's by
  its name, `{"function": "doubling", "length": 1.0}` where none is declared
  (§6.3). `batch_at_least?` and `batch_at_most?` are on a batch transition,
  whose one firing does it several times, its `times` (§5.2), and on no other:
  the fewest times, a whole number from 1 to 2^63 - 1, and the most, such a
  number or `"any"`. A reader refuses one without the other, any other bound,
  and a least above a numeric most (since 2026-12-14).
- `arcs[]`: each arc's `name`, as its transition declares it (an input's is
  what the transition function is handed its tokens as, an output's names
  its result); `place`; `port?`, one of the place's ports when `place` is a
  subnet place, and absent on a read arc that reads the whole subnet (§12.7); `transition`; and `direction`, `"in"` place to
  transition or `"out"` transition to place. No two arcs of one transition
  in one direction share a name, so a reader keys an arc by its transition,
  its direction and its name. An input arc also carries:
  - `does`: `"take"` takes the tokens; `"read"` hands them to the function
    to look at where they lie; `"inhibit"` hands over nothing and enables its
    transition only while fewer than `count` tokens the filter keeps are in
    its place. A reader keeps any other word as it came.
  - `list_of?`, on an arc that takes or reads, present where it declares
    one: a number, the arc weight, 1 or more, the oldest tokens the filter
    keeps, and the transition waits for that many; or `"all"`, every token
    the filter keeps that may leave, oldest first, zero or more: none below
    its place's `minimum`, and no more than an output arc taking its number
    from it has room for (`left_behind`, §5.2). The function gets them as
    a list, a 1 included. An arc without it gets one token, as itself, and
    counts as 1 wherever a number of tokens is read. A drawing writes the
    number wherever `list_of` is present.
  - `count`, on an `"inhibit"` arc: the number of tokens that holds the
    transition back, 1 or more.
  - `at_least`, present exactly when `list_of` is `"all"`: how many of those
    tokens hold the transition back until they are there, 0 or more.
  - `at_most?`, on an arc that takes `"all"` and declares one: the most
    tokens one firing moves through it, 1 or more; the rest stay in the
    place. On such an arc it and `at_least` may each be a net parameter,
    `{"parameter": name}`. A reader refuses either form on any other input
    arc, and a least above a most where both are numbers.
  - `filter?`: which tokens the arc is given, or for `"inhibit"` counts: a
    filter function with its arguments (§13.2). A filter over all is on arcs
    that take or read `"all"` alone.
  - `reaches?`, on an arc that takes from a place whose tokens carry nets
    (a nested place, or a port of a subnet place that is nested itself):
    each place its transition function changes in those tokens' nets, the
    ports of an encapsulated net or any place of an exposed one, in the
    order the arc declares them, present only when it names one (a function
    that reads a token only reads its net). An entry is `{"place"}` with,
    where it declares them, how many tokens the function puts there for
    each net taken,
    in an output arc's forms (below), `passes_on`, the input arc whose
    tokens it moves there, and how many it removes there: `"removes"`, a
    number of 1 or more, or `"removes_at_least"` and `"removes_at_most"`, a
    number of 1 or more or `"any"`, a least alone having `"removes_at_most":
    "any"`. `{"place": "Seats", "at_least": 0, "at_most": 4}`, `{"place":
    "Bays", "count": {"as_many_as": "bus"}, "passes_on": "bus"}`,
    `{"place": "Driver", "count": 1, "removes": 1}`, `{"place": "Log",
    "removes_at_least": 0, "removes_at_most": 2}`. An entry that declares
    nothing is the place alone, which puts any number and removes none; one
    with a removal and no put puts none; one with no removal carries none of
    the three and removes none. A least alone for what is put has `"at_most":
    "any"`; a most of 0 for what is put is never sent, and a reader refuses
    it. A function that holds a net changes only the places its arc names, puts
    and removes no more than an entry allows, and a firing that does
    otherwise fails, told as any failed firing is (`failed`, §7.1). Neither
    runner checks, when the net is built or when the arc fires, that a
    token's net has the places it names.
  - `cancels_reserved?`, `true` on an arc that takes from such a place and
    declares that it cancels what is reserved in the nets its tokens carry,
    absent otherwise: it takes a token whose net has a firing reserved, and
    as its firing lands each firing reserved in those nets, at any depth, is
    cancelled (§12.6). A reader refuses it on an arc that reads or
    inhibits and on an output arc.
  - `chosen_by?`, `"binding_function"` on an arc that takes whose tokens
    its transition's binding function chooses (§13.5), absent otherwise;
    refused as `cancels_reserved` is.

  An arc on a quantitative place, a port included, carries `amount`, and
  none of `list_of`, `count`, `filter`, `reaches`, `cancels_reserved`,
  `chosen_by` and `passes_on`:
  - a number above 0, what each firing takes, reads or puts, or, on an
    `"inhibit"` arc, the amount that holds the transition back once it is
    present; of one time, on a batch transition;
  - a name, on an arc that takes or puts: the transition's binding function
    gives the amount of that name at each firing, and arcs that share it move
    the same. `at_least?` and `at_most?`, where declared, are the least and
    the most one firing may move through the arc, each a number or a net
    parameter, `{"parameter": name}`;
  - `"all"`, on an arc that reads: a survey, which holds nothing, with
    `at_least?`, the least it hands, a number that may be below 0.

  An output arc there without `amount` leaves it to the transition function,
  within `at_least` and `at_most`, both always sent, each a number or a net
  parameter, the most perhaps `"any"`. `recheck_limits_when_landing?`, `true`
  where declared, is on one that reads either from a net parameter: its limits
  are checked again as a firing lands. A reader refuses an arc there that
  carries none of these, or beside them what goes with tokens or a limit not
  named here, a number not of the place's kind, a fixed amount or a most of
  0 or less, a least above a most, `recheck_limits_when_landing` on any other
  arc, and an `amount` on an arc whose place holds tokens.

  ```json Arc
  {"name": "acid", "place": "Vat", "transition": "React", "direction": "in", "does": "take", "amount": "extent", "at_most": 1.0}
  {"name": "gauge", "place": "Vat", "transition": "Pump", "direction": "in", "does": "read", "amount": 0.5}
  {"name": "level", "place": "Vat", "transition": "Pump", "direction": "in", "does": "read", "amount": "all", "at_least": 2.0}
  {"name": "gas", "place": "Air", "transition": "Pump", "direction": "out", "at_least": 0.0, "at_most": {"parameter": "load"}}
  ```

  An output arc on a place of tokens carries how many tokens a firing produces along it, in one
  of two forms: `count`, a number of 1 or more, `1` where it declares
  nothing, or `{"as_many_as": "<input arc>"}`, as many as that input arc
  took; or `at_least`, 0 or more, and `at_most`, a number of 1 or more,
  `"any"` or `{"as_many_as": "<input arc>"}`. It carries `passes_on`, the
  input arc whose tokens it passes on, where it passes tokens on; one that
  only passes on carries `"count": {"as_many_as": "<that arc>"}`. A
  transition function gives its result along it by its `name`. A reader refuses a topology whose
  output arc carries neither form, both, a value of another shape, or a
  least above a numeric most, as it refuses an input arc's `list_of` or
  `count` that is no number of tokens, a `count` on an arc that takes or
  reads, and a `list_of` on any other arc
  (`slot`, the result's position, went on 2026-12-04; a reader keeps it as
  it came). From the conformance net `parcel-distribution` (§11):

  ```json Arc
  {"name": "parcels", "place": "Staging Area", "transition": "Dispatch Truck", "direction": "in", "does": "take", "list_of": "all", "at_least": 2}
  {"name": "dispatched", "place": "Dispatched", "transition": "Dispatch Truck", "direction": "out", "at_least": 0, "at_most": {"as_many_as": "parcels"}, "passes_on": "parcels"}
  {"name": "left", "place": "Staging Area", "transition": "Dispatch Truck", "direction": "out", "at_least": 0, "at_most": {"as_many_as": "parcels"}}
  ```

  The literature's names follow from `does` and `list_of`: an arc that takes
  a number is a plain arc, one that takes all with no `at_most` a **reset
  arc**, one that reads a number a **read arc**, and one that inhibits an **inhibitor arc**.
  One that reads all is a **survey arc**, Petritype's own name. An arc of `list_of` `"all"` and
  `at_least` 0 may be given no token, so `launched.tokens` may list nothing
  from it. A read arc and a survey arc take no token and make none: no id
  changes, so a token that carries a net keeps its net and that net its
  nested id, and `launched.tokens` lists the tokens read with `does:
  "read"` (§7.1). An inhibitor arc counts every token in its place, those
  its own firing would take or read included, but no token out with a
  firing in flight; it holds nothing, and no notification names it. Input
  arcs of one transition may share a place, each with tokens of its own: the
  arcs of a number choose by the search (§5.2), then an arc that takes all
  takes the tokens its filter accepts that none of them chose and that may
  leave, up to its `at_most`, then a survey arc reads every such token left,
  whatever the order declared;
  both runners refuse two arcs that take all, but two its binding function decides,
  or two survey arcs, of one transition
  on one place when the net is built. A transition function leaves what it
  reads as it is: the Rust core lends the tokens read-only, and the Python
  library hands the function a token itself only when its type is frozen
  and a copy otherwise, so a change to
  the copy never reaches the place (a value in a `Shared`, handed as
  itself, is left unchanged on the net author's word). Arcs that take
  nothing are listed: they move no tokens but they are part of the net.
  **The order of `arcs[]`** is a rule of the protocol, which both runners
  keep and the transcripts pin (§11): transition by transition as
  `transitions[]` lists them, each one's input arcs as declared with its
  inhibitor arcs after the others, then its output arcs as declared; the
  same after a `reset` and in another process that builds the net from the
  same definition. `launched.tokens` lists the tokens a firing took or read
  in this order of its input arcs, each arc's in the order taken (§13.5),
  each entry naming its arc.
- **What a reader does with what it does not know.** A reader that meets an
  arc whose `does` it does not know keeps the arc, draws it with a `?` at its
  head and reads the rest of the topology. A filter, a guard, a binding
  function or a timing whose `function` is no standard one's is a
  designer's, known by its name alone, which a reader keeps (§13.2, §13.5). A reader that meets a field it does not know on an arc, a
  place, a key, a transition, a control or the topology itself keeps the
  object, keeps the field as it came or leaves it out, and reads the rest of
  the topology. A reader refuses an arc whose `filter`, and a transition whose
  `binding_function`, `guard`, `timing` or `net_time_deadline`, has no
  `function`, or members that do not fit its function, and a
  `placement_function` with anything but its
  `function`, as it
  refuses a `count` that is no number of tokens, an output arc's or a reach
  entry's number in no form of its own, a reach entry that is no object with
  a `place`, or a field this version always sends that is missing; it never refuses a topology for a value of
  `does` or a field it does not know. The Python runner's wire types
  (`petritype.runner.protocol`) read a topology this way.
- `exposed?`: `true` when the net's definition declares it exposed, absent
  otherwise (since 2026-11-23). A net that marks at least one place as a port
  (`port?`, above) and does not declare itself exposed is **encapsulated**: from
  outside it, a transition function of the net around it, the host's program or the runner's
  requests, a token is put, taken or replaced only at its ports (§12.7). A net
  declared exposed lets anyone outside write to any of its places, ports or not.
  Until stage two of the rule a net that marked no port was exposed whether or
  not it said so, and a reader knew a net was encapsulated when its topology showed
  a `port` and no `exposed` (§12.7). Stage two came to the Python library on
  2026-11-27 and to the Rust library on 2026-11-28: a net is encapsulated unless
  its topology shows `exposed`, a net that marks no port taking no token from
  outside at all, so a reader knows a net is exposed by `exposed` alone.
  Each net's own topology carries its own `exposed`: a net a token carries or
  a subnet shows its own when it is read by `path` or `nested_id` (§12.3),
  and the topology of the net around it says nothing of it. Since
  2026-11-27 in the Python library and 2026-11-28 in the Rust one, an encapsulated
  net also shields the nets inside it from the host's program and the
  runner (§12.7), so a reader who
  wants to know whether they may write a net inside others reads the `exposed`
  of every net around it as well, from the loaded net down: they may only
  when each of those shows `exposed` and the net's own rule lets the write
  land. A transition function of the net around is not affected.
- `tie_break`: how the net chooses among the transitions it could launch, which
  share one priority, when it has no selector: `"first_declared"`,
  `"last_declared"` or `"round_robin"`. `selector?`: the name of the net's
  selector, present only when it has one, which then chooses in its place. Both
  are fixed when the net is built, and each net's topology carries its own
  (since 2026-12-07).
- `completion_criteria?` (since 2026-12-31): the net's completion criteria
  (`rules/nets-inside-nets.md` 25), in the order declared, absent when it
  declares none, each `{place, port?, at_least?, at_most?, filter?}`: the place
  it names, a port of a subnet place by the pair; one or both limits, whole
  numbers of tokens, or amounts of a quantitative place in numbers of its kind;
  and its filter, in the form of an arc's (§13.2). They say when the net is
  completed, which the key `completed` tells (§13.1). A van that has 4 parcels
  to deliver, and in whose trailer none may be left that is marked as lost:

  ```json TopologyCriterion
  {"place": "Delivered", "at_least": 4}
  {"place": "To deliver", "at_most": 0}
  {"place": "Trailer", "port": "Hold", "at_most": 0, "filter": {"function": "equal", "key": "mark", "value": "lost"}}
  ```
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
  firing, token ids, saving and every notification are those of
  the same net with no groups. A place, a subnet place or a transition is in
  at most one group, named by its `group?`, and may be in none; a group holds
  no group; a group's name is unique among its net's groups and may hold any
  character, and a node keeps its own name whatever group it is in. A viewer
  may draw groups, as a frame around each group's members or as one box that
  stands for them, and may ignore them. Since 2026-11-28 the Graphviz drawings
  of both libraries draw such a frame dotted, where it was dashed, and the
  places of a net declared exposed (`exposed?`, above) dashed, its ports apart, so
  that the two are not confused; a port (`port?`, above) they draw with one
  dotted ring, where it had a second ring, in an exposed net as in an encapsulated one,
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
    rule only: `"fire"` is lit while `node` is enabled; `"switch"` is a
    toggle whose state is `node`'s `switched_on`; `"launch"`, of any kind, is
    lit while `node` has a firing `reserved` (§5.2) and is switched on, and its
    press launches the oldest with the value its kind carries (§6.6);
    `"cancel"`, of any kind, is lit while `node` has a firing `reserved`, and
    its press cancels the oldest; a `"launch"` or `"cancel"` control's `node`
    is a transition that waits for its launch, else the `load` fails;
    `"inject"`, and a control without an action, is always lit. A viewer never
    executes an action.
- `assets?` is reserved for a second round: a table of images a net declares
  once, which a token's `image?` names (§5.3).

### 5.2 Transition state

`transitions` maps each name to:

- `switched_on`: the on/off switch set by `switch_on` and `switch_off`. Not
  whether the transition can fire now.
- `enabled`: switched on, fewer firings reserved, in flight or between tries
  than its `auto_concurrency`, fewer than each inhibitor arc's
  count in its place (§5.1), and a binding exists: a choice of tokens for
  every other input arc that the arcs' filters and the guard accept. Both
  runners search for it the same way: arcs in declaration order, but for
  arcs of `"all"` on a place another arc shares (§5.1), each arc's
  candidates oldest first (for a weight its sets of that many in order of
  age, the oldest set first, then the next in lexicographic order of
  arrival; for `"all"` the one set of every token its filter keeps, which
  must meet `at_least`), a token an earlier arc chose being no candidate for
  a later one; the first whole choice that passes is the binding, and the
  launch fires it. A place's limits count too: each place a firing takes
  from keeps its minimum, and each place with a capacity it produces into,
  in its own net or, through an arc's `reaches`, in a net its token carries,
  has room for what the firing reserves there (`held_back?`, below). There is no cap on the search. A guard or a filter that
  raises is an error, never a no: where no binding was found before it,
  `enabled` shows the transition `false` and `enabling_failed`, a `fire`,
  `step` or press that meets the error is answered `net_function_failed` and
  nothing fires, and a run stops with `execution_stopped`, reason
  `transition_failed` (§6.3); where one was, and the failure stopped the count
  of `enabling_degree`, the transition is enabled and firable as for that
  binding, with `enabling_failed` beside, and a `fire` takes that binding. A
  binding function that raises or answers an error (§13.5) does the same,
  shown `binding_failed`.
- `enabling_degree`: how many more firings it could start now. The search
  above, repeated, each firing found setting aside the tokens it would take and
  holding those it would read, as a launch does, until none is found or as many
  as `auto_concurrency` still allows; only tokens free now count. 0 when it is
  not enabled. A guard, a filter or the binding function that fails as the
  search is repeated stops the count there: the firings counted before the
  failure, 1 or more, with `enabling_failed` or `binding_failed`.
- `waiting_for_free_token`: enabled with degree 0, every binding using a
  token in use: for an arc that takes, one a firing in flight reads or one
  handed to a firing that ran out of time, or was cancelled, while its
  abandoned function runs (§6.3), and, unless every token it takes is passed
  on or it carries `cancels_reserved` (§5.1), one whose net, at any depth, has
  a firing reserved; for every arc, one
  whose net, at any depth, has a firing in flight, unless every token the arc
  takes is passed on, it declares no `reaches` and no `cancels_reserved`, and
  its transition has one try and does not wait for its launch: such an arc
  moves the token with the work inside (since 2026-12-29, §12.3); or taking a fixed amount
  that fits but for what other firings read of it. The only enabled transition
  with degree 0. Nothing launches it until a token is free.
- `firable`: enabled, due if it is timed (the clock reads its `due` or
  later), and no transition of higher priority in the net is firable or has a
  firing in flight. The firable transitions share one priority. One that waits
  for a free token is firable if nothing outranks it, and holds lower ones
  back; a timed one not yet due holds nothing back. It is the library's reading
  as the state is written: on a clock that moves a transition comes due with no
  event and no notification, so a reader that holds `due` knows from when.
- `waiting_for_thread`: firable, its tokens free, and its transition
  function does not fit the thread limit, or needs a thread while `threads`
  is `refused` (§5, §6.3), so nothing launches it until a call stops
  counting or the refusal ends. In a net inside it is a reading (§4):
  `enabled` tells it when the net's entries change for another cause, not
  when only the threads in use, or the refusal, do.
- `reserved`: its firings reserved and not launched (§6.3), in the order
  reserved, `[]` when none: each `{firing, reserved_at, due_at?, tokens,
  room_reserved?, left_behind?, times?, amounts?, cancel_asked?}`, shaped as an
  `in_flight` entry. A reservation holds its room from the moment it is made.
- `between_tries`: its firings between tries (§6.3), in the order first
  launched, `[]` when none: each an `in_flight` entry plus `try_number`, the
  tries made so far, and `next_try_at`, when the next is due, or would have
  been, where its `cancel_asked` is `true`.
- `in_flight`: its firings in flight, launched, oldest first, `[]` when none: each
  `{firing, launched_at, due_at?, deadline_at?, tokens, room_reserved?,
  left_behind?, times?, amounts?, try_number?, cancel_asked?}`,
  `try_number` the number of its try where above 1, `cancel_asked` `true` once
  its cancel was asked and it has not ended, absent otherwise (§6.3),
  `launched_at` that of its
  first, `due_at` the due instant a
  firing of a timed transition was chosen for, `deadline_at` its net-time deadline
  where its transition declares one, `times`, on a batch firing, how many times
  it does its transition, fixed at its first piece (§7.1), `tokens` every token it took or reads that
  the connection's filter keeps (§13.4), as `launched` lists them, each `{arc,
  place, port?, does}` with the token's whole entry (§5.3), a token taken as
  well as one read, a token read carrying `held_by`. A reader that joins mid-flight has from it every firing's
  id, its tokens and its launch time. A firing whose function was abandoned is
  not in flight: it is in `abandoned` (§5). Each when not empty:
  - `room_reserved?`: `[{place, port?, nested_id?, room}]`, the room it holds
    for tokens coming, beyond its own tokens out of the place, until it lands
    or fails: the places of its own net in the order of its output arcs,
    then those of the nets its taken tokens carry, by input arc, each arc's
    tokens oldest first, each token's reach entries, and each entry's nets in
    the token's order.
  - `left_behind?`: `[{arc, left, place, port?, nested_id?, limit}]`, in the
    order of the input arcs: an arc of `list_of` `"all"` that took fewer tokens
    than its filter kept, how many it left, and the place whose limit held it
    back, `limit` `"minimum"` (the arc's own place) or `"room"` (a place an
    output arc taking its number from the arc feeds, or a reach entry's).
  - `amounts?`: `[{arc, place, port?, does, amount}]`, what it moves and reads
    at quantitative places, `does` `"take"`, `"read"` or `"put"`: what it
    takes, then what it reads, then what it puts, each as declared. A survey
    and an inhibitor arc hold nothing and are not listed. A batch firing's is
    the whole, every time counted. Of an amount left to the transition
    function it is the most, for which room is kept, and nothing where that
    is `"any"`. `room_reserved` does not repeat it.

  A place of its own net is named as an arc names its place, `port` beside a
  subnet place's; a place of a net a taken token carries by that net's
  `nested_id` and its name there, with no path, since the token is in no
  place: `{"place": "Orders In", "nested_id": "17", "room": 1}`.
- `held_back?`: present exactly when it has the tokens for a firing and a
  limit alone keeps it from being enabled (switched on, below its
  `auto_concurrency`): `{limit, arc, place, port?, nested_id?}`, `limit`
  `"minimum"` with `arc` the input arc that takes from the place, or
  `"room"` with `arc` the first declared of the output arcs into it, or the input arc whose reach
  names it in a carried net, that net the one of the oldest token the arc
  would take, or `"at_most"` with `arc` the input arc for which its binding
  function answered more than the arc's own `at_most`, and that arc's place.
  Where several limits hold it back, the first in the library's order: an
  arc's own, then minimums, then room, each in arc order. No numbers: the marking and
  the topology hold them. `{"limit": "room", "arc": "lifted", "place":
  "Crane"}`. At a quantitative place it adds `asked`, the amount asked, a put
  less the transition's own take there, and
  `had`, the figure it was compared with: what the minimum leaves, the room,
  the arc's own `at_most`, there an output arc's too, or the place's number,
  which the amount is too small to change; and `also`,
  every further reason the same take does not fit, in the same form, absent
  where there is none. Its `limit` may also be `"read"`, what other firings
  read there, and in `also` `"own_read"`, what the transition itself reads.
  A shortage is told as the `"minimum"`, one of 0 included:

  ```json HeldBack
  {"limit": "minimum", "arc": "water", "place": "Vat", "asked": 4.5, "had": 4.0,
   "also": [{"limit": "read", "arc": "water", "place": "Vat", "asked": 4.5, "had": 2.0}]}
  ```

  A reader keeps a `limit` it does not know, here and in
  `left_behind`.
- `waiting_for_work_inside?` (since 2026-12-29): present exactly when it has
  no binding, and an arc of it that needs a token has the filter
  `nothing_in_flight_inside` (§13.2), which has accepted none and refused one
  for the work inside it alone: `{arc, token, holder}`, the first such arc;
  `token`, `{place, port?, id}`, the first token so refused; and `holder`, the
  firing in flight in a net that token carries, `{firing, transition, path,
  nested_id, state, cancel_asked?}`, as a `waiting` of kind `free_token` names
  one (§5), `state` `"in_flight"`. `{"arc": "player", "token": {"place":
  "Waiting", "id": "1"}, "holder": {"firing": 1, "transition": "Load", "path":
  [{"place": "Waiting", "token": "1", "net": ""}], "nested_id": "2", "state":
  "in_flight"}}`. Where another part of the filter is a designer's and the
  search for a binding did not come to the arc, it is absent.
- `failure_inside?` (since 2026-12-30): present exactly when it has no binding,
  and an arc of it is not met because the key `quiescent` or `completed` (§13.1)
  of a token is
  false only because a guard, a filter or a binding function failed in a net the
  token carries. Its filter refused the token, and accepts fewer tokens than
  the transition's arcs with that filter at the place need together, of which
  only those with a token to pair with count for an arc that `same_key` pairs; or
  it is an inhibitor arc that counts the token, and would be met if each such
  key were true. To tell this, the filter is also asked of
  tokens that the search for a binding did not come to, and where it fails of
  one, this is absent. `{key, place, port?, token, path, nested_id, transition?,
  criterion?, error_type, message}`: `key` is the key's name; `place`, `port` and `token` are the first token so
  refused or counted, of the first such arc; `path` and `nested_id` the net in
  which the function failed; `transition` its transition there, or, where it is
  the filter of a completion criterion, `criterion`, `{place, port?}`, the place
  that this names, one of the two; and
  `error_type` and `message` its error. `token` is absent where the arc reads the whole
  subnet of `place`. Where the net has another transition
  enabled or a firing under way, `quiescent` is false whatever the function says,
  and where another criterion is not met `completed` is, and this is absent. In a filter that joins several, the part that refused the
  token is the one that reads the key:

  ```json FailureInside
  {"key": "quiescent", "place": "Cars", "token": "3", "path": [{"place": "Cars", "token": "3", "net": ""}],
   "nested_id": "2", "transition": "Drain oil", "error_type": "ValueError", "message": "the clock on the wall is broken"}
  ```
- `no_completion_criteria?` (since 2026-12-31): present exactly when it has no
  binding, and an arc of it is not met because the key `completed` (§13.1) is
  absent from a token, no net of which declares completion criteria: `{place,
  port?, id?}`, the first such token of the first such arc, or, without `id`, the subnet of
  `place` that the arc reads whole. Its filter refused or
  counted the token as `failure_inside` says.
- `outranked_by?`: for an enabled transition that priority holds back, what
  holds it back: `{transition, priority}`, the transition the `outranked`
  refusal names (§6.3), the first firable one of the highest priority in
  declaration order, or, where none is firable, `{transition, priority,
  firing}`, the earliest launched firing in flight at that priority. Absent
  otherwise. Both are the library's own reading, never worked out by a
  reader.
- `enabling_failed?`: `true` when its guard or a filter raised (`enabled`,
  above): with `enabled` and `firable` false where no binding was found
  before the failure, and beside an `enabling_degree` of 1 or more, `firable`
  as for that binding, where the failure stopped the count; absent otherwise.
- `binding_failed?`: `true` when its binding function failed (`enabled`,
  above), shown as `enabling_failed` is; absent otherwise.
- `priority_failed?`: `true` when its priority function raised (below), and
  then no `outranked_by`; absent otherwise.
- `enabled_since?` and `due?`: for a timed transition enabled, since when it has
  been, the start its due instant is worked out from, and that instant (§6.3);
  absent otherwise. A changed parameter moves `due`, worked out from the same
  start.
- `timing_failed?`: `true` when its timing raised or answered no instant it can
  keep, which shows it not firable and holding nothing back, as `priority_failed`
  does; absent otherwise.
- `counts`: its firings, `{reserved, launched, landed, failed}` (§5.4).
- `priority?`: its priority, asked of its oldest binding: the one a launch
  would take, or, while it waits for a free token, the oldest counting tokens
  in use. Absent when it has no binding, and when its priority function
  raised, which shows it not firable, holding nothing back and
  `priority_failed`; a launch that meets that is answered `net_function_failed`. A firing
  keeps the priority worked out at its launch, which holds lower transitions
  back while it is in flight.

Kept apart from the topology because it changes on every firing.

### 5.3 Marking

`marking.places` maps each place name to `count` (the true number of tokens)
and `tokens`, the oldest tokens first, **capped** (default 200 per place;
`get_state {token_limit}` changes it, `get_place_tokens` pages the rest). A
viewer reads sizes from `count`, never from `tokens.length`. Under a
connection filter (§13.4) a place also reports `matching`, the number of its
tokens the filter lets through, and `tokens` holds only those. A subnet
place maps to `{subnet, ports}` instead: its subnet's entry, and each port's
`count` and `tokens` as a place has them (§12.7). A place that declares a
capacity, a port included, also reports `out`, the tokens firings reserved or
in flight took from it, and `coming`, the room they reserved in it beyond
those, both always, 0 included; no other place reports either. `count +
out + coming` is what counts against the capacity. A port counts the firings
of both nets and tells the same numbers in both nets' states.

A quantitative place maps to its **level**, `{amount, out, coming?,
reading?}`: what is present; what firings reserved, in flight or between
tries took from it; `coming`, the room they reserved in it beyond that,
present exactly where it declares a capacity; and `reading`, the most that
one of them reads there, absent where none does. Each is a number of its
kind (§2). With the place's limits (§5.1) these are all a reader needs to
show it, and every line that changes one tells the level it leaves (§7.1),
so a reader replaces the level it has and never adds or subtracts, which in
reals might end a step away. A connection's filter (§13.4) hides none of it.

```json Level
{"amount": 2.0, "out": 1.0, "coming": 0.0, "reading": 0.5}
```

A token is `{id, label, fill?, type_name?, keys?, nets?, held_by?}`:

- `label`: short display text chosen by the runtime, at most 1000
  characters counted as Unicode scalar values, *including* any truncation
  marker the runtime appends (both runners append `...`, so a cut label is
  997 characters of text plus the marker). Python: the pydantic JSON dump
  or `repr` (since 2026-11-27 `repr` also for a model that holds a NaN or
  an infinity, which the dump would show as `null`); Rust: the place's
  `Debug`. The full value is `get_token` (§6.5).
- `fill?`: a CSS hex colour (`"#rrggbb"`), when the runtime has one for this
  token (Python: a `.fill` attribute; Rust: the style its place is declared
  with, since 2026-10-16).
- `type_name?`: only when it differs from the place's `type_name` (a Python
  place may hold subclasses).
- `keys?`: `{name: value}`, the token's keys, only when its place declares
  keys or shows one of the library's (§13.1).
- `nets?`: `[{name, nested_id, path, template?, marking_stamp, count}]`, the nets the token
  holds, only when it holds some (§12.2).
- `held_by?`: the firings that hold it, so a viewer never draws it as free,
  each `{firing, transition, nested_id?, reserved?, between_tries?,
  cancel_asked?}` as a held net's `held_by` names it (§12.3), `between_tries:
  true` for a firing between tries and `cancel_asked: true` for one whose cancel
  was asked (§6.3), in the order of holders there: each firing
  reserved, between tries or in flight that reads it, and each whose abandoned function was
  handed it, read or taken and put back, until its `function_returned`
  (§6.3), of both nets at a port, whichever net lists it. Absent when it is
  free. It is on every token entry: a state, a
  `reserved` or `in_flight` entry, a page of a place, a `query` match and a `get_token`. A
  token a firing took is in no place; its firing's `reserved` or `in_flight` entry lists it.
- `glyph?` is reserved for a second round: one grapheme the viewer draws on
  the token, a field of token entries and `added`.
- `image?` is reserved likewise: the name of an image in `topology.assets?`
  (§5.1) that the viewer draws for the token, a field of token entries and
  `added`; how `produced` carries it and `glyph` is decided when they are
  built.

### 5.4 Progress

`counts`, the net's firings since load or reset, `{reserved, launched, landed,
failed}`: reserved when a firing's tokens are taken, launched when it is
launched, both at once for a transition that does not wait for its launch;
landed when its outputs are placed, failed when it fails, a cancelled firing
included, a reservation cancelled before its launch among them (§7.1). So
`reserved` is the landed, the failed, the still reserved and those in flight
together. They are the sums of its transitions'
`counts` (§5.2). `last_landed` names the transition whose firing landed
most recently, by the order of the net's `landed` notifications, and
`last_progress_at` is the time of that landing; both are `null` before any
landing, and a failed firing moves neither. Progress is per net: a net's
progress counts the firings of its own transitions and names them by their
own names, and a firing in an inner net is counted and named in that net's
progress, read by addressing it (§12.3). A reset starts the counts at zero and
clears `last_landed`; the firing ids go on (§4).

## 6. Methods

| method | params | result | notes |
|---|---|---|---|
| `describe` | `{}` | Describe (§6.1) | allowed before `load` |
| `load` | `{net, params?, threads?, clock?}` | `{status: "loaded", generation, marking_stamp}` | emits `load_progress`; cancels the firings in flight (§6.3); `reloaded` |
| `get_state` | `{token_limit?, path?, nested_id?}` | State (§5), plus `path`, `nested_id`, `template?` for an inner net | |
| `get_place_tokens` | `{place, port?, offset?, limit?, path?, nested_id?}` | `{place, port?, marking_stamp, count, matching?, offset, limit, tokens, has_more, path?, nested_id?}` | `limit` clamped to 1..1000, default 200 |
| `get_token` | `{id, path?, nested_id?}` | `{id, place, type_name, kind: "json", value, marking_stamp, path?, nested_id?, nets?, held_by?}` or `{..., kind: "text", text, ...}` | live tokens only |
| `fire` | `{transition?, wait?}` | `{firings: [F], reserved?: [F], marking_stamp}` | one firing: the transition named, or the net's choice, one deep step (§6.3, §12.3); answered at launch |
| `step` | `{wait?}` | `{firings: [F], reserved?: [F], marking_stamp}` | a maximal step of the loaded net's own transitions (§6.3); answered at launch |
| `launch` | `{transition \| firing, value?, wait?, path?, nested_id?}` | `{firings: [F], marking_stamp, path?, nested_id?}` | launches a firing reserved: the oldest of the transition named, or the one whose id is given (§6.3); answered as a named `fire` is, in a net inside too (§12.3) |
| `cancel` | `{transition \| firing, path?, nested_id?}` | `{firings: [F], marking_stamp, path?, nested_id?}` | cancels a firing reserved, named as `launch` names it; F is the firing with its end (§6.3) |
| `start` | `{until?}` | `{status: "started", marking_stamp}` | `function_still_running` while an abandoned function runs (§6.3) |
| `stop` | `{}` | `{status: "stopped", marking_stamp}` | answered at once; cancels nothing, and the net launches nothing more on its own (§6.3) |
| `reset` | `{}` | `{status: "reset", generation, marking_stamp}` | same factory, params, `threads` and clock, a simulated one back at its start; cancels the firings in flight (§6.3) |
| `inject` | `{place, port?, token, path?, nested_id?}` | `{status: "injected", id, marking_stamp, path?, nested_id?}` | emits `added`; `port` for a port place (§12.7); `path` and `nested_id` for an inner net (§12.3); `encapsulated_net` at a place of an encapsulated net that is not one of its ports, and since 2026-11-27 in the Python library and 2026-11-28 in the Rust one at any place of a net inside an encapsulated net (§6.4) |
| `inject` | `{place, port?, amount, path?, nested_id?}` | `{status: "injected", marking_stamp, path?, nested_id?}` | at a quantitative place: adds the amount; emits `amount_added` (§6.4) |
| `remove_amount` | `{place, port?, amount, path?, nested_id?}` | `{status: "removed", marking_stamp, path?, nested_id?}` | takes the amount from a quantitative place; emits `amount_removed` (§6.4) |
| `set_amount` | `{place, port?, amount, path?, nested_id?}` | `{status: "set", marking_stamp, path?, nested_id?}` | makes what is present at a quantitative place the number given; emits `amount_removed`, then `amount_added` (§6.4) |
| `switch_on` / `switch_off` | `{transition}` | `{marking_stamp}` | emits `switched` if it changed |
| `set_param` | `{param, value}` | `{marking_stamp}` | optional; `unsupported` otherwise; `invalid_params` when it names a `transition` (§6.4) |
| `press` | `{control, value?}` | `{status: "pressed" \| "nothing", reason?, firings?, reserved?, marking_stamp}` | runs a control the net declares and applies the one command its function gives (§6.6); one that fires is a `fire` of its transition, one that launches a `launch`, one that cancels a `cancel` |
| `advance` | `{to? \| by?}` | `{now}` | moves the loaded net's simulated clock; reads the tree, then emits `clock` and `enabled`; fires nothing (§6.3) |
| `set_clock_rate` | `{rate}` | `{now, rate}` | sets the rate of the loaded net's simulated clock; reads, then emits, as `advance` does (§6.3) |
| `get_log` | `{after?, limit?, path?, nested_id?}` | `{entries}` (§8) | |
| `query` | `{filter?, places?, prefix?, token_limit?, path?, nested_id?}` | `{marking_stamp, count, matches}` (§13.3) | |
| `distinct` | `{key, places?, path?, nested_id?}` | `{marking_stamp, key, values}` (§13.3) | |
| `set_filter` | `{filter?, places?, prefix?, path?, nested_id?}` | `{marking_stamp}` | the connection's projection (§13.4) |
| `shutdown` | `{}` | `{status: "ok"}` | then the process exits, abandoning the transition functions still running |

`path` and `nested_id` name an inner net (§12.1); a method that takes them
acts on that net instead of the outer one. Without either, a method acts on
the outer net, as before. `port` beside `place` names a port place of the
subnet place `place` (§12.7).

Every result but those of `describe` and `shutdown` also carries `running`
and `running_stamp` (§4), which the table leaves out. Every driving request
also takes `viewer` and `request_number` (§6.7). A `limit`, `offset`, `after`,
`token_limit` or `threads` above 2^64 - 1 is `invalid_params` (the Python
runner since 2026-12-29).

### 6.1 `describe`

```json Describe
{
  "protocol_version": 4,
  "runtime": "rust",
  "runtime_version": "0.4.0",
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
  one: a length is seconds as a number, an instant its text (§6.4).
- A net process may also answer `describe` without a stdin session: a Rust
  runner binary prints the same object as one line for `--describe` and
  exits; the Python runner does the same for
  `python -m petritype.runner --describe --module <module> ...`. This is how
  a build step discovers what a binary carries.

### 6.2 `load`

`{net, params, threads, clock}` names a net from `describe`, its factory
parameters as a JSON object, its thread limit (§6.3), a whole number of
1 or more, 16 when left out, and the clock it and every net inside it go
by: `{"kind": "real"}`, following the time of day, or
`{"kind": "simulated", "start": "<instant>", "rate"?: <number>}`, starting at
`start` and running at `rate`, a finite number, 0 or more, 0 when absent (at 0
it stands still, at 1 it runs with real time, at 60 an hour a minute); real
when left out. As at the top level (§2), a key it does not know is ignored and
`null` counts as absent. Anything else is `invalid_params`, a real clock with a
`start` or a `rate` among it. A name in `params` that the net does not declare
(§6.1) is `invalid_params`, the `message` naming each such name, as
`set_param` refuses one (§6.4); no net is built, and the one loaded before
stays. The clock is made afresh for the net the factory builds, reading the
source of real time that net's clock read, and is given to a net at rest: a
factory's net with a firing reserved or in flight is `invalid_params`. An
instant a request gives is written as the runner writes one (§2), with or
without its milliseconds, and is no earlier than 1970-01-01T00:00:00Z.
The Python runner also accepts the version 0 form `{module, function,
factory_params}`, so a host can move to the runner before it moves to
`describe`.

### 6.3 Execution

A firing has two moments, told as `launched` and then `landed` or `failed`
(§7.1). A runner holds any number of firings in flight, and handles each
request when it arrives.

- **`fire {transition?, wait?}`** launches one firing. With `transition` it
  launches that transition of the loaded net, chosen by no selector. Without,
  it launches the net's choice, one deep step (§12.3): the net offers the
  transitions that are firable (§5.2) and can launch now, which share one
  priority, and its own selector chooses one, handed their names and the
  parameters it asks for, or without one its tie-break, the first declared
  unless the net sets another; where the turn falls to a net inside, that
  net's choice. **`step {wait?}`** launches a maximal step of the loaded
  net's own transitions: those firable as it starts, at the priority level
  fixed then, chosen in turn by the selector, each as often as its
  auto-concurrency, its tokens and the thread limit allow. Nothing in
  the nets inside launches.
- **Both answer at launch**: `{"firings": [F, ...], "marking_stamp",
  "running", "running_stamp"}`, F being `{"firing": 7, "transition": "Sort"}` with `path` and
  `nested_id` for a firing in a net inside (§12.3). `firings` is empty when
  nothing could launch and nothing forbids launching. The `launched` and
  `enabled` of the launches come before the answer; `enabled` follows each
  batch, so a firing that lands within the request has its `landed` before
  it. An F carries the firing's end when it has ended as the answer is
  written: `"status": "landed"` with `produced`, and `amounts` and `note` when there is
  one, as its `landed` gave them, or `"status": "failed"` with its `kind`
  and `error`; an F of a firing under way whose cancel was asked carries
  `"cancel_asked": true` (below). An inline firing has ended before the
  answer, unless it is between tries, and its `landed` or `failed` is told
  first. A firing on a thread or a task has no status, and its landing is
  told after the answer. This is the same for a firing in a net inside. With
  `"wait": true` the answer is written once every firing the request launched
  has ended, after their lines, and each F carries its end. Other requests are
  answered meanwhile, so these answers may come out of order.
- **A firing reserved.** A firing chosen for a transition that declares
  `waits_for_launch` (§5.1), by any `fire`, `step`, press or run, is reserved:
  its tokens are taken and held as a launch holds them, it has its id, and it
  is told `reserved` (§7.1), listed under its transition's `reserved` (§5.2)
  and counted `reserved`; no thread is taken, no clock starts and its
  transition function does not start. An answer lists it under `"reserved"`, shaped as an F,
  `"firings"` listing only what launched, the key absent when nothing was
  reserved; no answer waits for it, `wait` or not. A reservation needs no
  thread, counts against its transition's `auto_concurrency`, holds no lower
  priority back until its launch, has no real-time limit, and leaves the
  nets around it at rest. **`launch {transition | firing, value?, wait?,
  path?, nested_id?}`** launches the oldest reservation of the transition
  named, or the reserved firing whose id is given, one of the two, handing it
  `value`: `null`, a boolean, a number or a string. It is answered as a named
  `fire` is, and told `launched` with no `tokens` and with `launch_value` when
  a value was given. Addressed to a net inside, it launches there (§12.3).
  Both or neither of `transition` and `firing`, a `firing` below 1 or above
  2^64 - 1, a value of another kind, and a value where there is no transition
  function to hand it to (§5.1), are `invalid_params`. Refused, the reservation
  standing, with the first that applies, the same by transition and by firing id: `held_by_firing`
  in a net inside (§12.3); `unknown_transition`; `function_still_running`;
  `net_held`; `not_reserved` when nothing is reserved for the transition, the
  firing is not reserved, or the transition does not wait for its launch;
  `not_enabled` while the firing's transition is switched off, its `message`
  saying so and that the firing stays reserved (switched on, it launches as
  if nothing had happened); `waiting_for_thread`; `thread_unavailable`;
  `no_spawner`; with `wait`, `wait_would_block`.
  **`cancel {transition | firing, path?, nested_id?}`** names a reservation as
  `launch` does and fails it as cancelled, switched on or off: told `failed`
  with `kind: "cancelled"` and its `put_back`, its room freed, counted
  `failed`. It is answered as `launch` is, F carrying its end; it takes no
  `value` and no `wait`. It is refused as `launch` is, nothing changing:
  `invalid_params`, `unknown_net`, `held_by_firing`, `unknown_transition`,
  `not_reserved`, a firing in flight or ended among those not reserved; what
  keeps a reservation from launching refuses no cancel. A `reset` or `load` cancels
  every reservation as any firing in flight.
- **A cancel asked** (since 2026-12-23). A program that hosts the runner may cancel everything
  under way in a net at once. A firing whose cancel was so asked and that has
  not ended carries `cancel_asked: true` wherever a firing is listed: under
  `reserved`, `in_flight` and `between_tries` (§5.2), in `held_by` (§5.3,
  §12.3), as the `holder` of a `waiting` (§5), in an answer's F and as a
  heartbeat's `longest` (§7.2). A firing reserved or between tries in a net
  another firing or an abandoned function holds waits so: it never launches, a
  next try included, and is told `failed`, `kind` `"cancelled"`, at the first
  call that lands once the net is let go. No request asks a cancel that leaves a
  firing so, and nothing tells the moment it was asked (§4).
- **Refusals** are errors, in this order where several apply (§3):
  `unknown_transition`; `function_still_running`; `net_held`;
  `not_enabled`, whose `message` says why where one reason is plain
  (switched off, its auto-concurrency reached, a place's limit as
  `held_back` tells it, the work inside a token it waits for as
  `waiting_for_work_inside` tells it, no binding), and after it, where
  `failure_inside` tells one, the function that failed in a net inside, and where
  `no_completion_criteria` tells one, the token whose nets declare none (§5.2);
  `not_due`, a timed
  transition enabled and not yet due, the `message` naming it, its net, the
  instant it is due and the clock's reading; `outranked`;
  `tokens_being_read` or `carrier_busy`; `waiting_for_thread`. Then
  `thread_unavailable`, when the system refused a thread with no call
  counting; `no_spawner`, when no executor takes an async transition
  function's task; `wait_would_block`, when a request with `wait` would wait
  for an async transition function whose executor runs tasks only on the
  runtime's own thread; and
  `net_function_failed`, when a guard, filter, binding function, priority,
  timing or selector, or a copy of a token, failed: `message` reads `"<act>
  met an error before any launch: <error>"`, or says what the request had
  done, later tries counted: `after 2 launches`, `after 1 reservation`,
  `after 1 launch and 1 reservation`, `after the cancel`. That is told before
  the answer, what launched landed where its function has returned. An unnamed
  `fire` and a `step` are refused only for what stops the whole net. Any other
  refusal changes nothing in the net; a `waiting_for_thread` met as the
  system refused a thread follows the `enabled` that tells that refusal (§5).
- **The thread limit.** `load` states the loaded net's `threads` (§6.2), kept
  by `reset`. The calls of transition functions on threads in the net and in
  every net inside it, whoever launched them, never use more: each uses `1 /
  per_thread` of a thread (§5.1) while it counts (§5), and an inline or async
  one none. A transition whose function does not fit waits for a thread
  (§5.2): `step` and the net's choice pass over it, a named `fire` is refused.
  Where the system refuses a thread while a call counts, that launch waits so,
  and so does every function on a thread in the tree while the refusal holds
  (§5); with none counting it is `thread_unavailable`, also for a try the
  request finds due, whose firing stays between tries. So is the answer that
  waits for that firing, whoever found the try due, a request, a wake or a
  run's turn; at a wake or a turn a running net stops on it, reason
  `transition_failed` (since 2026-12-22), and where neither tells it the
  notification `thread_unavailable` does (§7.2), and the try stays due until a
  later call lands. Every launch anywhere in the tree is judged against it, a
  try due included: `fire`, `step`, `launch`, `cancel`, a press, a wake and a
  run; the launch of an async function changes no `threads`. What had returned
  anywhere in the tree as the call began has landed by then (below), so no
  thread such a result holds refuses a launch. Each transition function runs as its
  transition's `runs` says (§5.1): the Python runner runs an async one as a
  task of its event loop, the Rust runner on the executor its host hands it. A
  runtime whose executor is its own event loop, as the Python runner's is,
  never sends `no_spawner` or `wait_would_block`. In a started net either is a
  refusal of the run's own choice, and stops it as any does:
  `execution_stopped`, reason `transition_failed`, the Rust runner's
  `error_type` `"error"`. An inline function holds the runner, which reads no
  request until its firing lands.
- **The runner lands a firing when its transition function returns**, woken by
  the return itself: it writes `landed` or `failed`, then `enabled`, then the
  answers that completes, then the stop of a run where a firing or a key
  failed. A landing judges once, as it begins, which functions have returned,
  in every net of the tree: one that returns while it goes on is landed by
  the next. A request of any kind, a read too, or a run's next turn that comes
  before that wake is handled is served after all this, on the net as it then
  is, the run's next turn after the request (since 2026-12-23). A firing out
  of time or a due try that a request's own call ends is told before its
  answer. No polling: the runner wakes for a request, the return of a
  function, an abandoned one too, the earliest real-time limit or net-time
  deadline of a firing in flight, and, while running on a clock that moves,
  with one timer for the earliest in the tree, the next instant something
  comes due: a timed transition's due instant, the instant a transition that
  reads external state is asked again (`rechecked every`, §5.1), and the run's
  `until`. On a clock that stands still those come only by `advance`, and no
  timer is set; nor is one for a net not running, but at the next try or the
  deadline of a firing between tries, on a clock that moves (Tries, below).
- **The clock.** `advance {to}` moves the loaded net's simulated clock to the
  instant `to`, `advance {by}` by `by` seconds, a number, 0 or more, and
  `advance {}` to the next time anything is due in its tree; it answers the
  new reading, `{now}`, and fires nothing. `set_clock_rate {rate}` sets its
  rate, the reading the same just before and after, and answers `{now,
  rate}`. After each that was done, a run's advance among them, the runner reads
  every net of the tree once, which asks external state again; then it tells
  `clock` (§7.2), with `next_due` as that reading leaves it, then the `enabled` of
  what changed, the loaded net's first and a net's before those inside it, then
  the answer. Both
  act on the loaded net's clock, which every net inside it goes by, and take no
  `path` or `nested_id`. `invalid_params` first for both `to` and `by`, a `to`
  that is no instant (§6.2), a `by` that is no number, and a `rate` that is no
  number. Then, in order: on a real clock either is `clock_not_simulated`; a
  `to` before the reading, a negative `by`, a move past
  9999-12-31T23:59:59.999Z, the last instant a clock keeps, and a rate that is no
  finite number, 0 or more, are `invalid_params`; on a clock that stands still, where nothing is late,
  `advance` is `due_first` while anything due has not happened, and past the
  next time anything is due, to which it may go exactly, a part of a
  millisecond counted, and to the reading itself always. It tells everything it
  would pass, as `data` tells a refused write's reasons (§3, since 2026-12-24),
  the earliest first; of one instant, a net before those inside it, and in a net
  its timed transitions, its rechecks, its deadlines, then its tries. `advance {}` with
  nothing due is `invalid_params`. What is due, in any net of the tree: a timed
  transition's due instant, until it is chosen or stops being enabled; a
  firing's net-time deadline, until the firing ends; a firing's next try,
  while its transition is switched on (Tries, below), neither once its cancel
  is asked; and the instant a
  transition that reads external state is asked again, which happens at its
  net's next choice or reading (a `fire`, a `step`, a state, an `advance`, a
  `set_clock_rate`). On a clock that moves, `advance` passes what is due.
- **`start {until?}`** runs the net until `stop`, one transition at a time:
  each turn is an unnamed `fire`, the next launched once the run's own last
  firing has ended and no later try of a firing of the net (Tries, below),
  whoever launched it, is in flight (since 2026-12-29). A `fire`, `step`,
  `launch` or press that arrives meanwhile is judged at once and launches
  beside the run's firing if it can; its
  refusal does not stop the run. The run stops, launching nothing more, a due
  try included (since 2026-12-22; Tries, below), when a firing anywhere in the
  tree fails while it runs, whoever launched it, the host included, or a
  choice of its own fails or is refused (`execution_stopped`, reason
  `transition_failed`, the first failure told), or a key fails as §13.1 says
  (reason `key_failed`); a firing cancelled by a `cancel`, a press or an arc
  that cancels what is reserved stops nothing. The answer of a request whose
  own call ended what stops the run, and every answer completed by what a
  turn, a wake or a request lands, come before any `execution_stopped`, with
  `running: true`. With nothing to fire and nothing in flight it is at rest,
  and says what it waits for as the library's run that ends there does (§5
  `waiting`), worked out in the reading of the turn that found nothing to
  fire: on a clock that stands still, a net whose `mode` is `"24/7"` idles
  (`idle`, once per idle spell, with `next_due` while anything is due in the
  tree and `waiting` where it waits; an `advance` wakes it), and any other
  stops, `"waiting"` with `waiting`, and `next_due` where that is the clock,
  or `"no_enabled_transitions"` where nothing waits. On a clock that moves a
  net waiting for the clock neither stops nor idles, whatever is reserved: its
  timer wakes it at the next due instant and it goes on. A turn that reserves
  is followed by the next at once. With nothing to fire and something in
  flight it waits for a landing. `until`, an instant, is the library's:
  `invalid_params` when it is no instant or before the clock's reading. On a
  clock that stands still, a run at rest advances the clock to the next
  instant something is due by `until`, a deadline excepted, each advance told
  by `clock` and `enabled` before what follows, and with nothing more due by
  then to `until`; something due by `until` that it cannot bring about stops
  it there. When the clock reads `until` the run stops, on either kind of
  clock and for a `"24/7"` net too. On a clock that moves, the turn that
  begins once the clock reads `until` is the last: it goes as any turn, but
  that what is due only after `until` neither launches nor is named, and the
  run stops as it ends, or at once where it fires nothing or an abandoned
  function holds it up, a firing the run did not launch in flight or not. For
  a firing of its own the run waits; one in flight as `until` passed leaves it
  no last turn: the run stops once that has ended, launching nothing more, a
  due try included, and so it does where the function of any firing returned
  past `until` before that turn began (since 2026-12-22). Either way it names
  what was due by `until` and did not launch, the first of it: `waiting` is
  that thing, its `at` at or before `now`, with `next_due`, or a `launch` with
  it as its `clock`. The reason is `"until_reached"` wherever the clock reads
  `until`, on either kind of clock and whatever is left due (since 2026-12-30),
  and `"waiting"` where something due stops the run before it. A due try the
  run held back so, or due only after `until`, launches once the run has
  stopped, told after `execution_stopped`, as any does in a net not running
  (Tries, below).
  `stop` is answered at once and cancels nothing: what is in flight lands, and
  the net launches nothing more on its own.
- **Why a run ended** (since 2026-12-30). The `execution_stopped` of a run that
  did not fail carries `reasons`, every reason that holds, in this order:
  `"instant_reached"`, the clock reads its `until`; `"stopped"`;
  `"launch_limit_reached"`; `"waiting"`, it waits for something that it cannot
  bring about itself; `"horizon_reached"`; `"at_rest"`, nothing is left for it
  to do, and it waits for nothing. `ended_because` is the first of them, the
  primary reason, and `reason` goes by it: `"until_reached"`, `"waiting"` or
  `"no_enabled_transitions"`. The other three are the library's: a `start` takes
  no limit on launches, runs the loaded net, which goes by no horizon, and a
  `stop` tells no `execution_stopped`. With `"waiting"` among the reasons comes
  `waits_for`, everything that the run waits for, where `waiting` (§5) is one
  answer. What is due after `now` is named only for a run given no `until`. Each
  entry is `{kind, words, path?, nested_id?, transition?, firing?, at?, what?,
  held_back_by?}`: `kind` a `waiting`'s, or `"abandoned_function"`, one that has
  not returned, or `"in_flight"`, a firing in a net that is held so that it
  cannot land; whatever has an instant, `at`, is of kind `"clock"`, with `what`
  as a `waiting` has it; `path` and `nested_id` lead from the loaded net to the
  net it is in, for `"held"` the net held. Those with an instant come first, the
  earliest first; at one instant net by net in walk order, and in one net a timed
  transition, a recheck, a deadline, then a try, each in declared order or by
  `firing`. Then come those with none, net by net: that the net is held, then by
  transition as declared, for one transition `"launch"`, `"thread"`, `"switch"`,
  `"free_token"`, `"abandoned_function"`, `"in_flight"`, then by `firing`.
  `held_back_by` lists everything known to hold an entry back, each by its
  `kind`: `"held_net"`, the firing `holder` holds its net; `"token"`, `holder`
  uses the `token`, or reads of the `amount`, that the transition would `use` so;
  `"thread"`, `holder` has it; `"not_fired_here"`, the run fires nothing new in
  its net, and `why`, `"driven"`, `"held_still"` or `"around"`; `"outranked"`,
  with `outranked_by` (§5.2); `"abandoned_function"`, that of `holder` has not
  returned; `"switched_off"`. `holder`, `token`, `amount` and `use` are as in a
  `waiting`, and `next_try_at` is when a `holder` between tries is tried again.
- **`reset` and `load` are done at once**, whatever is in flight: once what
  has returned has landed, a run ends, so every later line but a
  `load_progress` says `running: false`, and each firing still in flight is
  cancelled, told `failed` with `kind: "cancelled"` and its `put_back`, before
  `reloaded`. A function of such a firing that has not returned is abandoned,
  below.
- **The real-time limit, the net-time deadline and abandoned functions.** A
  firing's functions are its transition function and, where the transition
  has one, the placement function asked right after it returns, where it
  ran: all that follows holds for the two as one. A failure of the
  transition function, or a change it made refused as it returns, is of
  kind `transition_function`; of the placement function,
  `placement_function`; of a function the net is given, its deadline at the
  launch or its wait between tries, `net_function`; of a copy of a token as
  a later try launches, `token_copy`, and of a net parameter its function
  reads, `parameter_copy`, which only a Rust net tells. A firing that fails
  twice before it ends, its function's change refused, say, or its limit
  passed, and then the function's own failure, is told by the first,
  whenever the net looks; a limit or a cancel goes first of all, then a
  change refused, else the function's failure. The first sets `kind`, and
  `error` goes on `<first>; then <what failed>: <later>`, `<first>` less a
  full stop that ends it, what failed being its transition function, its
  placement function or its result, which could not be placed. A wait
  between tries that fails as its try fails leads, and the try follows as
  its `try_failed`, which is not told, would have said it:
  `<wait's error>; its try had failed: <try's error>`; so does a deadline
  or a cancel that ends a firing between tries, and a copy of a token that
  fails as its next try launches, the try it last failed after it as its
  `try_failed` told it. Every transition has a `real_time_limit` (§5.1). A
  firing whose function has not returned when the real time since its launch,
  or its try's, reaches it fails: `failed` of kind `timed_out`, its tokens back,
  and a running net stops. One whose function has not returned when the clock
  reads its `deadline_at` fails alike, of kind `deadline_passed`, at the
  net's next look; where both have passed, the one found first is told,
  `timed_out` where one look finds both, and a deadline at the launch fails the
  firing there, its transition function never started. A transition function on
  a thread cannot be stopped: it is abandoned, what it returns going nowhere,
  and never runs if its thread has not yet called it; an async one is stopped,
  abandoned only while its code may still run, and never runs if its task has
  not begun; an inline one, and an async one that blocks the thread the net is
  called on, are checked when they return. A `failed` whose function has not
  returned says so, `"abandoned": true`; a `timed_out`, `deadline_passed` or
  `cancelled` without it left nothing running. Until an abandoned function
  returns, its firing is listed in its net's state under `abandoned` (§5), with
  why and since when, every token it was handed, read or taken and put back, is
  in use and names it in `held_by` (§5.3), a subnet that it reads whole stays held
  (§12.3), and every launch is refused
  `function_still_running`, whichever net of the tree the firing was in, in the
  net a `reset` or `load` builds too; reads, `inject` and the switches are
  answered as ever. Its return is told by the next call on its net, which the
  runner makes as it returns: `function_returned` (§7.1), then the `enabled` its
  tokens being free brings. A function that raised or panicked once abandoned
  gives it an `error`, worded as a `failed`'s. A change a function asks once its
  limit or its `deadline_at` has passed, before the net has looked, or once its
  cancel is asked, is refused as one asked once
  abandoned; such a refusal, which it went on from, is no error, here or on its
  `failed`, nor is the runtime's own stop of an async function. A net built
  afresh counts its firings from 1, so an `abandoned` entry and a
  `function_returned` of an earlier generation carry that `generation`. After a `load` of a different net,
  a function of the old net is listed and told so under its old transition's
  name, whether or not the new net has that transition. A function of a net
  inside the old tree goes on refusing launches, and is neither listed nor told.
- **Tries** (since 2026-12-14). A firing whose function fails, or whose
  real-time limit is reached, while its transition's `tries` (§5.1) remain is
  the same firing trying again: `try_failed` is told, and it waits **between
  tries**, listed under `between_tries` (§5.2), as a firing reserved waits: it
  holds its tokens and room, takes no thread, counts against `auto_concurrency`,
  holds nothing of lower priority back, and is refused whatever a reservation
  is, the refusal saying that the firing is between tries. A holder a `waiting`
  names is then of `state` `"between_tries"` (§5), where it was `"reserved"`
  (since 2026-12-24).
  Its next try is due at `next_try_at`, the wait's answer for the instant the
  try was found failed and its number, an instant due as any is (`next_due`,
  `advance`'s `due_first`, a run given `until`). The first call that lands once
  it is due (`fire`, `step`, `launch`, `cancel`, a wake, a run's turn) launches
  it, whatever net of the tree the call is on: the earliest due in the tree
  first, then from the loaded net down, then the lower id, before anything
  new, told `try_launched`; one whose cancel was asked launches none, and ends as
  cancelled, so its try and its deadline are due nowhere; it waits, due, while its transition is switched
  off, while it does not fit the thread limit, while its net is held still,
  and while an abandoned function runs in the tree, launching as the runner
  tells that function's `function_returned`, and, held back by a run past its
  `until`, or by a failure that stops the run, until that run has stopped. A
  call looks for tries due once, before it launches anything of its own (since
  2026-12-22): one that comes due, or free to launch, while the call works
  waits for the next, except that a running net's turn looks again, until none
  is due, before it chooses (since 2026-12-29). The runner makes that next call
  itself, at once, on a clock that moves, as it does for one such a failure held back, for one that came due
  while its transition was switched off, once a request switches that on, and
  for a firing whose wait failed as a `set_param` changed it, its transition
  switched on or off, which fails then. But where a try of an inline firing
  fails and its next is due at that instant, the call that ran it runs the next
  straight away.
  A `launch` naming it is `not_reserved`, and one naming its transition passes
  it by; a `cancel` by its id cancels it, and one naming its transition passes
  it by. A firing cancelled, past its `deadline_at`, a deadline found passed
  between tries included, or whose result cannot be placed is never tried
  again, also where that failure is told after another, and its last try's
  failure is its `failed`. In a net held by a token (§12.3) nothing fails: a
  deadline passed there fails its firing at the first call that lands once the
  net is let go (since 2026-12-22), which the runner makes itself, at once, on
  a clock that moves. An F of a firing between
  tries carries no status. `wait: true` on a clock that stands still answers
  with it between tries, unless its try is due and waits for a thread that a
  firing in flight in the tree may give back (since 2026-12-21): then the
  answer waits until that try launches, written after its `try_launched` and
  its end, F carrying that end, as on a clock that moves, where the answer
  waits through its tries, the runner waking at each `next_try_at`, running
  or not. Where its transition
  declares `switched_off_when_failed`, a failure that is not a cancel is
  followed by `switched` off in the same change, and a running net carries on:
  no `execution_stopped`. While an abandoned function runs, a running net, and
  a `wait` whose try is due, stop or are refused `function_still_running` as
  ever, unless every such function's transition declares
  `switched_off_when_failed`, when they wait for its return; `start` is
  refused only for a function of a transition without it.
- **Reads** are answered at once from the marking as it stands, a read
  addressed into a net a firing holds included (§12.3). A token a firing took
  is in no place, and `get_token` of it is `unknown_token`.
- **The heartbeat** (§7.2) counts the firings reserved, those in flight, those
  between tries and the abandoned functions in the loaded net's tree, a held
  net's included (§12.3), and names the firing in flight launched earliest,
  from the readings a state uses, so a reader can check its picture against
  the counts and read the state again when they differ. No heartbeat can tell
  a slow transition function from one that never returns.
- A firing that fails emits `failed`; a running net stops on it with
  `execution_stopped`, `reason: "transition_failed"` and the failure's
  `error_type` and `message`. Each runner words a failure its own way: the
  Python runner's `error_type` is the exception's class and the text of a
  `failed`, a `function_returned` or a log entry `"Type: message"`, the Rust
  runner's `error_type` is `"error"`, but `"panic"` where the net's own code
  panics outside any firing and `"selection"` where the net's choice cannot
  be made, and the text the error's own.
- A `landed` carries the transition function's time as `duration_ms`. A
  transition function fires and steps no net its tokens carry: what it writes into such a net lands with its firing,
  told in `nested` lines before the firing's `landed` (§12.4).

### 6.4 Input

- `inject {place, token}` decodes `token` (plain JSON) into the place's type
  and appends it. Rust decodes with the place's `from_json`, which needs a
  place marked `serializable` (`not_serializable` otherwise); Python with
  pydantic in strict JSON mode for models and exact JSON types for scalars,
  a list element by element, a dict by text value by value, a literal of
  texts as one of them, and an optional or a union as the type in it that
  the JSON shows. A token of one of several classes, a Python union with two
  or more models among its members or a Rust enum, is written under its
  class's name, as an object with that one key, `{"Refund": {"amount": 5}}`,
  wherever a token's JSON form stands, a saved net included, and wherever in
  the token such a type stands, as a field of a class too, and read only so
  (since 2026-12-29).
  **Decoding is strict in both runtimes**, with JSON's own types as the
  rule: a number spelt as a string, a string given as a number, a float for
  an integer, or a boolean for a number is `invalid_token`; an integer for a
  float field and an ISO 8601 string for a date-time are accepted, since
  JSON has no other way to carry them. Parameter values (`load`,
  `set_param`) follow the same rule, answering `invalid_params`; a parameter
  that holds a length takes seconds as a number, 0 or more, and one that holds
  an instant an instant as the runner writes one (§6.2), and nothing else; one
  of several classes is given under its class's name, as a token is; each
  runtime decodes them to its own kinds. The shared
  transcripts check it. A port place takes `inject {place, port, token}` on
  the net around its subnet, or `inject {place, token}` addressed to the
  subnet (§12.7); whether either lands is the rule on encapsulated nets, below.
- `inject` comes from outside every net (since 2026-11-23, §12.7). Into a
  encapsulated net, the loaded net or an inner net addressed by `path` or
  `nested_id`, it lands only at one of the net's ports; at any other place,
  and at a port pair of one of its subnet places, which is never one of its
  own ports, it answers `encapsulated_net`, and nothing is added or told. Into an
  exposed net it lands at any place, and until stage two a net that marked no
  port was exposed. Since 2026-11-27 in the Python library and 2026-11-28 in the Rust one, a
  net that marks no port is encapsulated unless it declares itself exposed, so an
  `inject` into it answers `encapsulated_net` wherever it is addressed (§12.7,
  stage two). Since later on 2026-11-27 in the Python library, and since
  2026-11-28 in the Rust one, an `inject` addressed by `path` or `nested_id`
  to a net inside an encapsulated net, at any depth, is refused as well: an encapsulated
  net shields the nets inside it (§12.7), so the `inject` answers
  `encapsulated_net` at a port as at any other place, an exposed net's places
  included, and nothing is added or told. Into a net all of whose
  surrounding nets, up to the loaded net, are declared exposed, it is judged by
  the net's own rule, as above. A client that does not know `encapsulated_net`
  treats the answer as a failed request (§3). A control's `press` is the net's
  own, and what it does lands at any place of its net (§6.6).
- An `inject` into a place with no room for the token, counting what firings
  reserved or in flight hold there (§5.3), is refused `place_full`, and
  nothing is added or told. A nested token whose saved net does not fit its
  own places' limits does not decode: `invalid_token`.
- **An amount** (since 2026-12-27). At a quantitative place (§5.1) `inject
  {place, amount}` adds an amount, `remove_amount` takes one away and
  `set_amount` makes what is present the number given, where an `inject`
  could put a token and nowhere else. `amount` is a number of the place's
  kind (§2), above 0 but for a set; anything else, and any of the three at a
  place of tokens, is `invalid_params`. Each is done whole or refused whole:
  `place_full` where it is more than the room, or a set would take the place
  over its capacity with what is out and coming; `below_minimum` where it
  would leave less than before and than the minimum; `within_tolerance`;
  `amount_being_read`, a set while anything is read there included;
  `encapsulated_net` and `held_by_firing` as for a token. An `inject` with a
  `token` there is `quantitative_place`, whatever else it gives.
- An `inject` refused for several reasons, the token, the net's definition,
  the place's room or a firing that holds the net, tells them all in the
  order of §3.
- A parameter value decodes by its declared type: Rust's by the type
  registered for the parameter's wire name, Python's by the annotation of the
  factory parameter of that name, or, for one the factory does not annotate,
  by the type of the value it was built with. So a parameter declared
  `destination: str | None = None` takes a string or `null` in either order
  and refuses a number, and an override can be cleared over the wire (since
  2026-10-12).
- A parameter is data: its value has a JSON form (§12.5) that reads back as
  the same value, and one that has none is `invalid_params` (the Python
  runner since 2026-12-24). A live connection is made by a transition
  function from details held in parameters. A secret is not a parameter's
  value, since parameters are saved and shown to readers of the wire.
- `switch_on` and `switch_off` set the switch. Both libraries have it.
- `set_param` is optional. It sets a net parameter by its declared name
  (Python's are `Net.params`). A transition's constants are fixed when the
  net is built, so a request that names a `transition` is
  `invalid_params` (the Python runner since 2026-12-06; until then it set a
  keyword of that transition, and Rust ignored it). A runtime that cannot
  answers `unsupported`. A name the net does not declare is
  `invalid_params`, never `unsupported` and never an `unknown_*` code. So is
  a value with which an arc that reads a limit from the parameter would have
  none, or an `at_least` above its `at_most` (§5.1).

### 6.5 Reading one token

`get_token {id}` answers `kind: "json"` with `value` exactly when the
token's place is `serializable` (§5.1), and `kind: "text"` with `text`
otherwise. `text` is the runtime's full rendering of the token (Python:
`repr`; Rust: `Debug`), never truncated: `label` (§5.3) is the short form,
this is the long one. A host that wants JSON for a place that has none gets
`kind: "text"`, not an error; `not_serializable` is for `inject`. A token
that will not encode, in a serializable place too, has no JSON form either:
`get_token` answers `kind: "text"` for it, a `query` match leaves out `json`,
and a save refuses it. So does one with a NaN or an infinity (§2) where its
text would be read back as a text, in a field of a real or a text.

While firings are in flight, `get_token` is answered at once from the
marking as it stands (§6.3): a token a firing took is in no place, and is
`unknown_token`. The answer carries `held_by` as a token entry does (§5.3),
and the `marking_stamp` of the net the token is in, the inner net's when the
request names one.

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
- A control's function reads the net, changes nothing, and gives one
  command or none (rules/from-outside.md, rule 7): put tokens into a place,
  set a place's tokens, remove a token by its id, replace a token keeping its
  id, add, remove or set an amount, switch a transition on or off, set a parameter, fire, launch or
  cancel. The answer is `status: "pressed"` when the command was applied,
  and `"nothing"` with the `reason` `<name> has nothing to do` when it gave
  none. A function that raises, or gives what is no command, is `internal`
  with its words.
- A command is applied whole or refused whole, nothing changed, with the code
  the same refusal has elsewhere, and every reason told where a write is
  refused for several (§3): `unknown_place`, a subnet place named
  without its port `invalid_params`, `invalid_token`, `place_full`,
  `below_minimum` (§5.1), `unknown_token` for a token the place does not
  hold, one a firing took included, `tokens_being_read` for one a firing
  reads, `carrier_busy` for one that would leave, or enter, while its net has
  a firing reserved, in flight or between tries (one that would enter was
  `held_by_firing` in the Python runner before 2026-12-24), `held_by_firing`,
  `unknown_transition`, an amount as §6.4 answers it, a command for tokens at a quantitative place
  `quantitative_place`, and a parameter as `set_param` answers it. No other
  request removes or replaces a token.
- A fire is a `fire` of the transition it names, not the selector's choice:
  answered at launch with `{"status": "pressed", "firings": [F],
  "marking_stamp", "running", "running_stamp"}`, F as for `fire` (§6.3), or, on a transition that waits
  for its launch, `"firings": [], "reserved": [F]`, and refused as `fire` is.
  A launch is a `launch` and a cancel a `cancel`, of a transition's oldest
  reservation or of a firing by its id, answered and refused as a fire is,
  `not_reserved` among the refusals, a cancel with `"firings": [F]`, F with
  its end. The built-in `launch` control launches the oldest reservation of
  its node with the value its kind carries, a button's none, and `cancel`
  cancels it whatever its value. A failure is the firing's, told by
  `failed`. Any other command's effects are the events of its change, as for
  `inject`, `switch_on` or `set_param`: a removal one `removed`, a
  replacement one `mutated`.
- Controls belong to the outer net: `press` acts on the outer net only, and a
  `path` or `nested_id` is `invalid_params` (§12.3). No command addresses a
  net inside a token, or a place of a subnet but its ports.
- A control is the net's own, so its command is applied from inside the
  net: it writes at any place of an encapsulated net, where an `inject` would
  answer `encapsulated_net` (§12.7, since 2026-11-23).

### 6.7 Driving requests and their order

A **driving request** changes the net or whether it runs: `load`, `reset`,
`start`, `stop`, `fire`, `step`, `launch`, `cancel`, `inject`, `switch_on`,
`switch_off`, `set_param`, `press`, `advance`, `set_clock_rate`,
`remove_amount` and `set_amount`.

Requests sent one after another may arrive in another order, since a relay
(§9) carries each on its own. A viewer therefore numbers its driving requests
with two params, sent together:

- **`viewer`**, a string of 1 to 100 characters it chooses for itself at
  random, so that no two viewers share one. A viewer that has lost its count,
  as a page loaded again has, chooses a new one.
- **`request_number`**, a whole number from 1 to 2^53 - 1, higher at each
  driving request it sends; numbers may be left out.

One without the other, or a value of another kind, is `invalid_params`. With
neither, a request is applied as it arrives: a host that writes to one pipe
has an order already. Any other method ignores both.

The runner keeps the highest number applied from each viewer, through `load`
and `reset`. A driving request numbered at or below it is refused `overtaken`
before anything else it asks is looked at, and changes nothing. For example,
with the net at rest:

1. A viewer sends `start` with number 5 and at once `stop` with number 6. The
   `stop` arrives first and is applied: `running: false`.
2. The `start` arrives, and is refused. The net stays at rest, as the viewer
   last asked:

   ```json error
   {"id": "31", "error": {"code": "overtaken",
     "message": "request 5 of viewer 'k3v9' is overtaken: its request 6 is applied already",
     "data": {"last_applied": 6, "running": false, "running_stamp": 4}}}
   ```

3. The viewer sends `start` with number 7, which is applied: `running: true`,
   `running_stamp: 5`.

**`last_applied`** is the highest number applied from that viewer; `running`
and `running_stamp` are as in a result. A request sent once and refused so did
nothing, and may be sent again under a new number. One whose answer never came
is sent again under its own number, so that it is applied once at most;
refused with `last_applied` equal to that number, it was applied already, and
with a higher one the viewer reads the state to learn whether it was.

A request is **applied** when it is answered with a result, or with an error
that leaves its change or a launch standing: `key_failed`,
`net_function_failed` after a launch, or any error after its own change, a
reservation or a cancel among them. One that waits for its firings is applied
as it launches them. Any other refusal takes no number. A runner may forget a
viewer once 1000 others have had a request applied since.

A viewer sends `start`, `stop` and `reset` at once, whatever it still waits
for, and the highest number wins: a `reset` that a later `start` overtakes is
dropped, so a viewer that wants both waits between them. Before any other
driving request it waits for the answers to its earlier ones. Numbers order
one viewer's requests; those of two are applied as they arrive. They are no
access control.

## 7. Notifications

Every notification, one inside a `nested` too, carries `marking_stamp` (after
the change, if it made one), `running` and `running_stamp` (§4). A `press`
(§6.6) has no notification of its own: its effects arrive as the usual
notifications, and its answer carries the `marking_stamp` after them.

### 7.1 State notifications (each raises `marking_stamp` by one)

| method | params | when |
|---|---|---|
| `reserved` | `{firing, transition, reserved_at, due_at?, tokens: [{arc, place, port?, id, does}], room_reserved?, left_behind?, times?, amounts?: [{arc, place, port?, does, amount, level}]}` | a firing's first piece, for a transition that waits for its launch: its tokens taken or read, its transition function waiting for a `launch` (§6.3) |
| `launched` | `{firing, transition, launched_at, due_at?, deadline_at?, tokens?: [{arc, place, port?, id, does}], room_reserved?, left_behind?, times?, amounts?, launch_value?}` | a firing's first piece: its tokens taken or read, its transition function started; for a firing that was reserved, its launch: no `tokens`, `room_reserved`, `left_behind`, `times` or `amounts`, its `reserved` told them, and `launch_value` when the launch carried one, `false`, `0` and `""` included: a whole number without a fraction (`3`, not `3.0`), any other number as JSON writes it, a boolean and a string as themselves |
| `landed` | `{firing, transition, produced: [{arc, place, port?, id, label, fill?, keys?}], amounts?, duration_ms, note?}` | its second piece: the transition function returned, its outputs placed; `note`, a string, what the firing meant as its function handed it back, absent when there is none |
| `failed` | `{firing, transition, kind, error, put_back: [{arc, place, port?, id}], amounts?, abandoned?}` | its second piece when it failed: the tokens it took are back, same ids, each where it was among the others, and nothing it would have produced landed; `abandoned: true` when its function has not returned (§6.3); a reservation cancelled before its launch is told as any cancelled firing |
| `try_failed` | `{firing, transition, try_number, kind, error, next_try_at, abandoned?}` | a try failed and another follows (§6.3): `kind` `"transition_function"`, `"placement_function"` or `"timed_out"` and `error` as `failed` gives them, `abandoned: true` while its function has not returned; the firing keeps its tokens and room. The last try's failure is told as `failed` alone |
| `try_launched` | `{firing, transition, try_number, launched_at}` | a try after the first was launched: `try_number` 2 or more, `launched_at` this try's launch |
| `function_returned` | `{firing, transition, generation?, error?}` | the function of a failed firing, which the engine abandoned, returned (§6.3); the net's `abandoned` no longer lists it; `generation` for a firing of an earlier generation; `error`, worded as `failed`'s, only when the function raised or panicked once abandoned |
| `held` | `{held_by: [{firing, transition, nested_id?, reserved?, between_tries?, cancel_asked?}], places?: [{place, coming}]}` | who holds a net that a token carries directly changed, or the room its holder reserved in it, or an abandoned function began or ceased to keep a subnet, told on that net's own stream (§12.3): `held_by` as its state now gives it, `[]` once nothing holds it; `places`, each place whose `coming` changed with it, in the order of the firing's `room_reserved`, with the new value |
| `added` | `{place, port?, id, label, fill?, keys?, firing?}` | a token arrived from outside (`inject`, a command, a transition function's write, §12.4) |
| `removed` | `{place, port?, id, firing?}` | a token was removed from outside (replacing a place's tokens, a transition function's write) |
| `amount_added` | `{place, port?, amount, level}` | an amount arrived at a quantitative place from outside a firing (`inject`, a command, a call of the program's): `level`, what the place then holds (§5.3) |
| `amount_removed` | `{place, port?, amount, level}` | an amount was removed there from outside. A set of the number is told as what was present `amount_removed`, then the number set `amount_added`, each with the level the set leaves; either amount may then be 0 or below |
| `mutated` | `{place, port?, id, label?, keys?, firing?}` | a caller replaced a token in place, keeping its id; no firing sends it |
| `hidden` | `{kind: "added" \| "removed" \| "mutated", place, port?}` | stands in for an `added`, `removed` or `mutated` about a token the connection's filter hides (§13.4) |
| `switched` | `{transition, switched_on}` | the switch changed |
| `param_changed` | `{param}` | `set_param` took effect |

Every firing is told by its `launched` and then its `landed` or `failed`, its
`reserved` before them when it waits for its launch, alone before the
`failed` of one cancelled unlaunched, the `try_failed` and `try_launched` of
its further tries between them, and the `function_returned` of each function
abandoned (§6.3). `firing` is its id, a
whole number counted per net, each inner net and subnet on its own: 1 for
a net's first firing, the next integer at each later launch. No net uses
one twice: the count goes on through a `reset` (a runner that rebuilds its
net carries it over), and starts at 1 for a net loaded afresh and for
every inner net built new. A net restored from a save, or duplicated, goes on
from the highest number its save keeps, `highest_firing` (§12.5, since
2026-12-29), so the number of one reserved, in flight or between tries as the
save was made, which is not in it, is never given again. A reader treats it as opaque. `launched_at` is
the time of the launch, as its `in_flight` entry (§5.2) and its log entry's
`started_at` (§8) give it; `reserved_at` the time of a reservation, as its
`reserved` entry gives it. `due_at`, on a firing of a timed transition, is the
due instant it was chosen for, and `deadline_at`, where its transition declares a
net-time deadline, the instant by which it must land, worked out at its launch;
each is told wherever its entries and log entry tell the firing (§5.2, §8), and
absent otherwise. A recording masks all four as it masks every time (§11).
`times`, on a batch firing (§5.1), is how many times it does its transition,
fixed at its first piece; it is told there, in its state entries and in its log
entry, and absent otherwise.

The pieces carry the tokens so a viewer can animate them from place to
transition to place without diffing markings. `launched.tokens`, or
`reserved.tokens` for a firing that waits for its launch, lists
every token the firing took or read, each with the `arc` that did it and
what that arc `does`, `"take"` or `"read"`, input arc by input arc in the
order of `arcs[]` and each arc's in the order taken (§5.1); an arc given
no token, and an inhibitor arc, lists nothing. `landed.produced` lists
every token placed, in the order they landed (output arc by output arc as
declared, or in the order of a placement function's list), with the output
`arc` it went along, its `label`, so a viewer can draw it without a fetch, its `fill` when it has one, and its
`keys` (§13.1) when the place declares keys. `room_reserved` and
`left_behind`, each when not empty, are those of its state entry (§5.2): a
reader that follows the notifications adds a firing's room to `coming` in
each place of the firing's net it names, from its `reserved` or `launched`
until its `landed` or `failed`; a carried net's place, named by
`nested_id`, is told on that net's stream by `held` (§12.3). A token a firing passes on is
in both, under the id it had, or under its new id when it went through a
port into another net, as it is in the firing's log entry (§8). A
`landed`'s `note` is data: no part of the marking, and read by nothing in a
net; a firing that fails tells none. A `failed`'s
`kind` is `"transition_function"`, `"placement_function"` or `"net_function"`
when that function failed, `"token_copy"` or `"parameter_copy"` when a copy of
its token, or of a net parameter its function reads, failed as a later try
launched (§6.3), `"result"` when its result
could not be placed (given along an arc the transition does not have, of
the wrong type, with a key that could not be worked out, and the like),
`"timed_out"` when its transition's `real_time_limit` was reached (§6.3),
`"deadline_passed"` when the clock read its `deadline_at` before it landed, and
`"cancelled"` when it was cancelled, or its async transition function was
cancelled or let go of before that limit and that deadline. Its
`put_back` lists the tokens the firing took, each with its arc; a token it
only read never left its place and is not listed. `added` and `mutated`
carry `keys` under the same condition as `produced`, the keys as they
stand after the change. `firing` on an `added`, `removed` or `mutated` in a
net a token carries is the id of the firing whose transition function made
the write, a
firing of the net that holds the token, whose `landed` follows (§12.4);
absent on a write made by a call from outside.

`amounts`, on a firing that moves or reads an amount, are those of its state
entry (§5.2), each with `level`, what its place holds (§5.3) once the line's
change is done; two entries at one place carry the same. As the firing
`landed` they are what it moved, an amount left to the transition function
as the function gave it, 0 included; as it `failed`, what it had held, which
is given back at once, an abandoned function's too. A `duration_ms` of a
firing with no transition function is 0. `Pump`, which has
none, takes 1 of `Vat` and puts it into `Tank`, and 0.5 is then added there:

```json notification
{"method": "launched", "params": {
  "firing": 1, "transition": "Pump", "launched_at": "2026-12-27T10:00:00.000Z", "tokens": [],
  "amounts": [
    {"arc": "vat", "place": "Vat", "does": "take", "amount": 1.0, "level": {"amount": 2.0, "out": 1.0}},
    {"arc": "tank", "place": "Tank", "does": "put", "amount": 1.0, "level": {"amount": 0.5, "out": 0.0, "coming": 1.0}}],
  "marking_stamp": 1, "running": false, "running_stamp": 0}}
{"method": "landed", "params": {
  "firing": 1, "transition": "Pump", "produced": [],
  "amounts": [
    {"arc": "vat", "place": "Vat", "does": "take", "amount": 1.0, "level": {"amount": 2.0, "out": 0.0}},
    {"arc": "tank", "place": "Tank", "does": "put", "amount": 1.0, "level": {"amount": 1.5, "out": 0.0, "coming": 0.0}}],
  "duration_ms": 0.0, "marking_stamp": 2, "running": false, "running_stamp": 0}}
{"method": "amount_added", "params": {
  "place": "Tank", "amount": 0.5, "level": {"amount": 2.0, "out": 0.0, "coming": 0.0},
  "marking_stamp": 3, "running": false, "running_stamp": 0}}
```

A reader that follows the notifications keeps the marks of §5.3 itself: a
`launched` marks each token it lists with `does: "read"`; the firing's
`landed` or `failed` clears them; a `failed` with `abandoned: true` keeps
them, and marks its `put_back` too, until the `function_returned` of that
firing.

Where the net names a port place of one of its subnet places (§12.7), an
entry of `tokens`, `produced`, `put_back` or `amounts`, and an `added`, `removed`,
`amount_added`, `amount_removed`, `mutated` or `hidden`, carries `port` beside `place`, which names the
subnet place. A notification that changes a port place carries, besides
its own net's `marking_stamp`, the new stamp of the net on the other
side of the port: `subnet_marking_stamps` or `outer_marking_stamp`
(§12.7). Room a firing reserves or frees at a port, a change of who
holds a token there, and an amount moved or read there, are changes of the
port place, told so.

### 7.2 Other notifications (do not move `marking_stamp`)

| method | params | meaning |
|---|---|---|
| `reloaded` | `{generation, reason: "load" \| "reset" \| "resync"}` | the marking was replaced wholesale; refetch state. `resync` is a runtime's way of saying "something changed that I cannot describe as events". |
| `enabled` | `{transitions: {name: {enabling_degree, waiting_for_free_token, firable, waiting_for_thread, outranked_by?, held_back?, waiting_for_work_inside?, failure_inside?, no_completion_criteria?, enabling_failed?, binding_failed?, priority_failed?, enabled_since?, due?, timing_failed?}}, threads?}` | after a batch of changes, a `launched` included, for each net at any depth any of whose transitions' entries (§5.2) differs from the last one sent: those transitions, in declaration order; and, in the loaded net's, `threads` (§5), when the threads in use, or whether the system refuses a thread, differ from those last sent, also after a call that changed nothing else, `transitions` then perhaps `{}`; nothing when nothing differs. One no longer enabled is sent with 0 and `false` throughout. The nets are found by what changed them: a net the batch changed, a net around one, and a net a firing holds or let go; a net's before those of the nets inside it. A change of the threads in use, or of the refusal, alone is told by the loaded net's `threads`, not to the nets inside (§4) |
| `clock` | `{now, rate, next_due?}` | after an `advance` or a `set_clock_rate` that was done, a run's advance among them: the loaded net's clock, its reading, rate and `next_due` (§5), so that every viewer follows (§6.3) |
| `idle` | `{idle_since, next_due?, waiting?}` | a `"24/7"` net found nothing to fire; once per idle spell; `next_due` while anything is due in its tree, `waiting` what it waits for (§5), where it waits |
| `execution_stopped` | `{reason, error_type?, message?, next_due?, waiting?, ended_because?, reasons?, waits_for?, data?}` | the net stopped running on its own: `reason` `"transition_failed"`, `"key_failed"`, with `data` (§13.1), `"waiting"`, with `waiting` (§5) and, where that is the clock, `next_due`, `"no_enabled_transitions"`, nothing waiting, or `"until_reached"`, a run at its `until`, with `waiting` and `next_due` as `"waiting"` has them where something due by then had not launched. All but the first two carry `ended_because`, `reasons` and, where the run waits for anything, `waits_for` (§6.3, since 2026-12-30) |
| `key_failed` | `{data: {key, place, token, path?, nested_id?}, error_type, message}` | a key of a token could not be worked out again as a net it carries changed, and neither an answer nor a stop tells it: after the change's own lines, as §13.1 says, with `data` as the error `key_failed` carries it |
| `thread_unavailable` | `{error_type, message, firing, transition, path?, nested_id?}` | the system refused a thread, no call counting, to a due try of the firing named, which stays between tries, as the runner caught up on its own, and neither an answer nor a stop tells it (§6.3, since 2026-12-22): after the lines of what that landed, before the answers that completes; `error_type` and `message` as a stop on it gives them, `path` and `nested_id` where the firing's net is a net inside, as an F names it |
| `no_spawner` | `{error_type, message, firing, transition, path?, nested_id?}` | as `thread_unavailable`, for a due try of an async transition function that no executor takes; the Rust runner's alone (§6.3) |
| `heartbeat` | `{reserved, in_flight, between_tries, abandoned, longest?: {firing, transition, launched_at, path?, nested_id?, cancel_asked?}}` | periodic while loaded: `reserved`, the firings reserved in the loaded net and every net inside it, those between tries apart; `in_flight`, the firings in flight in the loaded net and every net inside it, one whose function has returned and that has not landed included; `between_tries`, those between tries; `abandoned`, the abandoned functions that make the tree refuse launches, each until its `function_returned`, so it agrees with the states' `abandoned` lists, and those carried over a `reset` or `load` and not listed until they return (§6.3); `longest`, the firing in flight launched earliest, absent when none is, with `path` and `nested_id` when its net is a net inside, as an F names it (§6.3). An abandoned function and a reservation are never the longest |
| `load_progress` | `{step, message}` | during `load` |
| `nested` | `{path, nested_id, event: {method, params}}` | a notification of an inner net, an event in it or a `held`, wrapped (§12.4); moves the inner net's stamp, carried inside `event`, and moves the loaded net's, carried by the wrapper, only when the event changed one of the loaded net's port places (§12.7) |

A started net's turn, and a request's own call, tell each net's `enabled` once,
after the last change they make, never after each change within them: a turn that
launches a due try and then fires something new tells one, and so does a turn
that changes the net and then ends early with a failure, before its stop. What
the runner lands or launches at a wake comes before the turn, with an `enabled`
of its own (§6.3).

A net's first `enabled` is compared with its baseline, its transitions as
they stood when the runtime first knew of the net: for the outer net at `load` or
`reset`, which `reloaded` already tells, and for an inner net as §12.3 says.
No `enabled` is sent for a baseline itself.

## 8. Log

`get_log {after?, limit?}` returns `{entries: [...]}` from a bounded ring the
runner keeps (at least the last 1000 firings). An entry is:

```json LogEntry
{"seq": 12, "firing": 12, "transition": "Sort", "started_at": "...", "duration_ms": 3.1,
 "outcome": "landed", "consumed": [{"arc": "parcel", "place": "Receiving", "id": "4"}],
 "produced": [{"arc": "parcel", "place": "Sorting", "id": "4"}]}
```

`firing` is the firing's id in its own net (§7.1), and `started_at` its
`launched_at`, or its `reserved_at` for a reservation cancelled before its
launch; `due_at?`, `deadline_at?` and `times?` follow it as its `reserved` or
`launched` told them (§7.1);
`duration_ms` is the transition function's time for a firing that landed. An entry carries no
`kind`: a failure's `error` says what it was.
`outcome` is `"landed"` (with `note` when its `landed` had one) or `"failed"`
(with `error`). `consumed` lists the
tokens the firing took and `produced` those it placed, each `{arc, place,
port?, id}` as a `failed` names the tokens it puts back (§7.1), with the
protocol's token ids; `Sort` passes its parcel on, so it keeps its id.
`amounts?`, on a firing that moved or read an amount, are those of its
`landed` or `failed` without the levels.
`after` returns entries with `seq` greater than it.

The log belongs to a generation: a `load` and a `reset` each start with an
empty log, and `seq` starts again at 1, while `firing` counts on through a
`reset` (§7.1).

The log is the net's own record: `get_log` returns the same entries
whatever filter the connection has, in both runners (§13.4).

The ring is one for the loaded net and every net inside it: a firing inside
an inner net (§12) is an entry too, in order with the outer firings, carrying `path` and `nested_id`
(the path as it stood when the firing happened: the place the token stood in
at the time) and the inner net's place names and token ids; `seq` is shared.
`get_log` with a `path` or `nested_id` returns only the entries of that net
and of nets inside it. A firing in the bus's cabin:

```json LogEntry
{"seq": 13, "firing": 1, "transition": "Sit", "started_at": "...", "duration_ms": 0.4,
 "outcome": "landed", "consumed": [{"arc": "passenger", "place": "Door", "id": "1"}],
 "produced": [{"arc": "seats", "place": "Seats", "id": "1"}],
 "path": [{"place": "Depot", "token": "17", "net": "cabin"}], "nested_id": "3"}
```

## 9. Relayed over HTTP and server-sent events

A host that serves the net to remote viewers relays the same shapes:

- Each method is an HTTP request carrying `params`, in its body or, for a
  read, in its query string as §9.1 says, and whose JSON
  answer is `result`, or an error status carrying `{detail, reason, data?}`,
  `reason` the protocol error code and `data` the error's, where it has one.
  The routes are the server's to choose; petritype-server's are in its design
  doc.
- Each notification becomes one server-sent event whose `kind` is the
  notification `method` and whose `data` is its `params`. The relay may wrap
  it in an envelope of its own (petritype-server adds `seq`, `ts`, `net_id`,
  `marking_stamp`, `running`, `running_stamp`) and may add events of its own, such as
  `subprocess_output {text}` for a stderr line and `stream_gap` when its
  buffer overflowed. A viewer treats `stream_gap` as a gap: refetch state
  (which states, §9.1).
- The relay does not keep §3's order between a response and the
  notifications its request caused: the HTTP answer and the event stream
  are two connections, and either may arrive first. A viewer that depends
  on that order restores it itself, by holding the answer to a
  state-changing request until the stream has reached the answer's
  `marking_stamp` (with a time limit, so a dead stream cannot wedge it;
  §9.1 says which net's stamp that is) and by treating a state
  notification at or below the stamp it holds as already reflected
  rather than as a gap. petritype-bevy does both.

### 9.1 A relay's rules

Since 2026-11-22. They ask nothing new of a net process.

1. **Params on a read.** A host may serve a read as a request whose params
   travel in the query string. There a text, number or boolean param is
   written plainly, `port` included; `path` is written as the JSON text of
   its list, so the empty path is `[]`. A request whose params hold any
   other structured value, such as a filter or a `{place, port}` entry in
   `places` (§13.2), is sent with a JSON body. In a body every
   param is its JSON value.
2. **Names in a URL.** A name may hold any character (§2), so a host
   carries place, transition and net names in the query string or the
   body, never as a segment of the URL's path.
3. **Which stamp an answer is held for.** The hold above waits for the
   stamp of the net the answer is about:
   - an answer about the loaded net: the loaded net's stamp;
   - an answer addressed to an inner net, by `path` or `nested_id`: that
     net's stamp, which the stream brings inside the `nested` events for
     that net, as `event.params.marking_stamp`, and never on the wrapper
     or the envelope;
   - an `inject` by the pair of a port place (§12.7): the outer net's
     stamp; the one `added` it causes carries the subnet's stamp too,
     in `subnet_marking_stamps`;
   - a `fire` whose answer names a firing in a net inside (`path`): its
     `marking_stamp` is the outer net's, which that firing moves only if
     it touched a port place, so a viewer that needs the order holds the
     answer until the stream has brought the `nested` event for that inner
     net (the F's `nested_id`) that tells of the `firing` the F names: its
     `landed` or `failed` where the F carries a `status`, and else its
     `launched`.

   In each case the hold keeps its time limit.
4. **The envelope.** The `marking_stamp` a relay puts on its envelope is
   always the loaded net's, on a `nested` event too, and a `running` there has
   its `running_stamp` beside it, as in an answer the relay makes itself
   (§9.2). A viewer that follows inner nets reads their stamps in `data`: the
   inner event's own `marking_stamp`, and `subnet_marking_stamps` and
   `outer_marking_stamp` (§12.7). A `stream_gap` means refetch the loaded
   net and every inner net and subnet the viewer follows.
5. **Several versions.** A host may speak more than one protocol version and
   choose per net process from that process's `describe` (§10). It passes
   each process's messages on unchanged and never translates between
   versions.
6. **Numbered requests.** A relay passes `params` on whole, `viewer` and
   `request_number` (§6.7) among them, and an error's `data` back. It puts no
   request in order: the runner judges them. A request of its own carries
   neither param.
7. **A new net process** starts its generation, its stamps and the numbers of
   §6.7 afresh. A relay that starts one for a net it serves sends `stream_gap`
   before the first line of it. At any `stream_gap` a viewer drops the
   generation and the stamps it holds, takes those of the states it then
   reads, and ignores the `running` and the stamps of answers to requests it
   sent before.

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

- `protocol_version` is an integer. **Version 4** is this document, since
  2026-12-18. **Version 3** is this document as it stood before that day,
  the text at the tag `v0.7.0`
  (<https://github.com/olenive/petritype/blob/v0.7.0/PROTOCOL.md>);
  **version 2** as it stood before 2026-12-01, the text at the tag `v0.6.0`
  (<https://github.com/olenive/petritype/blob/v0.6.0/PROTOCOL.md>); and
  **version 1** as it stood before 2026-11-21, the text at the tag `v0.3.1`
  (<https://github.com/olenive/petritype/blob/v0.3.1/PROTOCOL.md>).
  **Version 0** is, retroactively, petritype-server's worker contract as it
  stood on 2026-10-03 (`petritype_server/worker/net_ipc.py` and
  `net_runner.py`); its differences from version 1 are tabulated in the
  server's design doc.
- Version 4 differs from version 3 in these points: a topology's transition
  carries `runs`, `"thread"`, `"inline"` or `"async"`, in place of `inline`,
  so that a reader can tell an async transition function, which runs as a task of the
  runtime's executor and uses no thread (§5.1, §6.3), and no message carries
  `inline`; one with a placement function carries `placement_function`,
  one with a binding function `binding_function`, the arcs it decides
  `chosen_by`, and its state and `enabled` entry `binding_failed` (§5.1,
  §5.2); an arc that takes `"all"` may carry `at_most`, and either of its
  limits as `{"parameter": name}`, and `held_back`'s `limit` may be
  `"at_most"` (§5.1, §5.2); a failure's `kind` `"body"` is `"transition_function"`,
  `"placement_function"` or `"net_function"`, by the function that failed
  (§6.3, §7.1); `"token_copy"` and `"parameter_copy"` are new kinds; `function_returned` may
  carry `error` (§7.1); and the stop reasons `waiting_for_launch` and
  `waiting_for_clock` are one, `"waiting"`, which carries `waiting`, what the
  net waits for, so that `no_enabled_transitions` means that nothing does;
  `idle` and a state carry `waiting` too (§5, §6.3, §7.2); an
  `execution_stopped` says why the run ended, `ended_because`, `reasons` and
  `waits_for`, and its reason is `"until_reached"` wherever the clock reads
  `until` (§6.3); and a state's and
  `enabled`'s `capacity`, `{threads, in_use}`, is `threads`, `{limit, in_use}`,
  so that capacity means a place's alone (§5, §7.2); a net's `marking_version`
  is its `marking_stamp`, `subnet_marking_versions` `subnet_marking_stamps`
  and `outer_marking_version` `outer_marking_stamp`, so that a version is
  the protocol's or a release's alone (§4, §12.7); `running_stamp` stands
  beside `running`, and every result but those of `describe` and `shutdown`
  carries both (§4, §6, §7); an entry of `nets`, a subnet place's `subnet`
  and the answer to `get_token` carry `marking_stamp` (§6.5, §12.2, §12.7);
  a driving request may carry `viewer` and `request_number`, and is
  refused `overtaken` where a later one was applied first (§3, §6.7);
  the error of a write refused for several reasons tells the others in
  `data` (§3); a place that holds nets carries `autonomous`, true or false, in
  place of `stepping`, and its nets launch in turn with the net around them or
  are driven (§5.1, §12.3), and a saved net gives `autonomous` (§12.5); a saved
  net gives `highest_firing` and may give `built_with` (§12.5); and a net may hold quantitative places: a place's
  `quantity`, `absolute_tolerance` and `relative_tolerance`, an arc's `amount` and its limits, `runs`
  `"none"` with no `real_time_limit`, `amount` in place of the `arc` of
  `as_much_as_fits` (§5.1), a level in a marking (§5.3), `amounts` on a
  firing's entries, lines, answers and log entry (§5.2, §6.3, §7.1, §8),
  the numbers of `held_back` (§5.2), the `amount` of a `waiting` (§5), the
  lines `amount_added` and `amount_removed`, the requests `remove_amount`
  and `set_amount` and an `inject` by `amount` (§6.4), and the codes
  `quantitative_place`, `within_tolerance` and `amount_being_read` (§3). A reader of version 4 does not read version 3.
- Version 3 differs from version 2 in these points. Most are names, each
  now the Petri net literature's term or plain words:
  - `edges` and `edge`, as keys and values, are `arcs` and `arc`
    (`topology.arcs`).
  - A topology's `open` is `exposed`, and the error code `closed_net` is
    `encapsulated_net`.
  - The methods `enable` and `disable` are `switch_on` and `switch_off`; the
    notification `toggled {transition, enabled}` is `switched {transition,
    switched_on}`; `enabled`, where it tells the switch (a transition's state,
    a saved net), is `switched_on`; a control's action `"enable"` is
    `"switch"`.
  - The notification `fireable`, and every key of that name, is `enabled`; the
    reason `no_fireable_transitions` is `no_enabled_transitions`.
  - The notification `distributed` is `landed`.
  - A token's `color`, in a token entry, an `added` and a `produced` entry, is
    `fill`.
  - A topology's arc carries its `name`, and an input arc what it `does`,
    its `count` and, for a count of `"all"`, its `at_least`, in place of
    `kind` (§5.1).
  - A topology's place lists its `keys` with their kinds, in place of
    `key_names`, and a key that may be absent is `optional` (§13.1).
  - A filter is a function with its arguments, `{"function", ...}`, in
    place of `{clauses?, places?, prefix?}`: in an arc's `filter`, and in
    `query` and `set_filter`, whose `places` and `prefix` sit beside it
    (§13.2 to §13.5).
  - A failed firing always puts back what it took, each token where it was,
    so `failed` and a log entry no longer carry `restored` (§7.1, §8).
  - An output arc no longer carries `slot`: a transition function gives its
    result by the arc's name (§5.1).
  - An input arc's `does` is `"take"`, `"read"` or `"inhibit"`, never
    `"mutate"` or `"snapshot"`, and `reaches` is on an arc that takes alone
    (§5.1). No firing sends `mutated`, which stays for a caller's
    replace of a token (§7.1).
  - Every firing is told in two pieces, `launched` then `landed` or
    `failed`, each carrying `firing`, its id; `fired` is gone. Their
    tokens are objects naming their arc: `launched.tokens`, in place of
    `consumed`, lists the tokens read too; `landed.produced` holds objects
    where it held lists; `failed` lists `put_back`, in place of
    `consumed`, and adds `kind`. `enabled` follows a `launched` that
    changes the set, and a log entry carries `firing` (§7.1, §8).
  - A net's `progress` and each transition's state carry `counts`,
    `{launched, landed, failed}`, in place of `step_count` and
    `fired_counts`; a failed firing counts, a cancelled one as failed, of
    `kind` `"cancelled"`; and the JSON form of a net adds `counts`, each
    transition's landed and failed (§5.2, §5.4, §7.1, §12.5).
  - A net's `progress` carries `last_landed`, the transition whose firing
    landed most recently, in place of `last_fired` (§5.4).
  - A topology's transition carries `inline` and `real_time_limit`, a net's
    state `abandoned`; `failed` may be of `kind` `"timed_out"`;
    `function_returned` is new, and so are the errors `function_still_running`
    and `thread_unavailable` (§3, §5, §6.3, §7.1).
  - `set_param` names no `transition`, and `param_changed` carries none: a
    transition's constants are fixed when the net is built (§6.4, §7.1).
  - A topology's transition carries `auto_concurrency`, a transition's state
    `enabling_degree` and `waiting_for_free_token`, and `enabled` carries, for
    each transition whose degree or waiting changed, both, in place of the
    enabled set (§5.1, §5.2, §7.2).
  - A priority holds lower transitions back. A topology's transition carries
    `priority`; a transition's state `firable`, and its `priority` only while
    it has a binding; `enabled` carries `firable` too; a `press` of an
    outranked transition is refused `outranked` (§3, §5.1, §5.2, §6.6, §7.2).
  - A topology's transition carries `per_thread`, and a topology `tie_break`
    and, for a net with a selector, `selector` (§5.1).
  - A runner holds several firings in flight. `step` launches a maximal step
    of the loaded net's own transitions, and `fire`, new, one firing, named
    or the net's choice, as `step` did; both take `wait` and answer at launch
    with `{firings, marking_version, running}`, in place of `{fired,
    transition?, failed?, firing?, path?, nested_id?, ...}`. A press that
    fires answers `pressed` at launch with `firings`, and is refused with
    the reason where it answered `nothing` for a transition not enabled. The
    refusals `net_held`, `not_enabled`, `tokens_being_read`, `carrier_busy`,
    `waiting_for_thread` and `net_function_failed` are new, the last in
    place of `internal` for an error before launch. `load` takes `threads`;
    a state carries `capacity`, a transition's state and an `enabled` entry
    `waiting_for_thread`, and `enabled` `capacity`. No request waits for a
    landing, and `reset` and `load` cancel the firings in flight.
    `abandoned` and `function_returned` carry `generation` for a firing of an
    earlier generation (§3, §5, §6.3, §6.6, §7).
  - A `heartbeat` gives `longest`, the firing in flight launched earliest,
    with its `launched_at`, `transition`, `path?` and `nested_id?`, in place
    of `step_started_at`, `executing_transition`, `path?` and `nested_id?`,
    and counts the tree's firings in flight and abandoned functions in
    `in_flight` and `abandoned` (§7.2).
  - A transition's `in_flight` lists its firings with their tokens, and
    `launched` carries `launched_at`, which a log entry's `started_at` is; a
    token entry and a held net's state carry `held_by`, and a change
    addressed into a held net is refused `held_by_firing`; a state and an
    `enabled` entry carry `outranked_by` and `priority_failed`; `failed`
    carries `abandoned`, an `abandoned` entry `kind` and `launched_at`; a
    firing's write into a net its token carries names its `firing` (§3, §5,
    §5.2, §5.3, §7.1, §8, §12.3).
  - A firing may be reserved and launched on request: a topology's
    transition carries `waits_for_launch`, a state's transition `reserved`,
    every `counts` `reserved` first, a heartbeat `reserved` and a holder in
    `held_by` `reserved`; there are the notification `reserved`, the request
    `launch`, the error code `not_reserved` and the control action `launch`;
    the answers to `fire`, `step` and `press` list `reserved`; and `launched`
    leaves out `tokens` for a firing that was reserved and carries
    `launch_value` (§3, §5.1, §5.2, §5.3, §5.4, §6.3, §6.6, §7, §12.3).
  - A reservation is cancelled on request (2026-12-13): the request `cancel`
    and the control action `cancel`; a `launch` of a reservation whose
    transition is switched off is refused `not_enabled`, and a `launch`
    control is lit only while its node is switched on (§3, §5.1, §6.3,
    §6.6). An arc that takes may carry `cancels_reserved`, and its firing
    tells each reservation it cancels `failed` before its own `landed`
    (§5.1, §12.6).
  - A transition function may hand back a note: `landed`, a landed firing's F and its log
    entry carry `note` (§6.3, §7.1, §8).
  - A log entry's `outcome` is `"landed"` where it was `"fired"`, and its
    `consumed` and `produced` list `{arc, place, port?, id}` where they listed
    `[place, id]` (§8).
  - A place's limits and what arcs declare (2026-12-12): a topology's place
    carries `capacity` and `minimum`; an output arc its `count`, or
    `at_least` and `at_most`, and `passes_on`; an entry of `reaches` is an
    object where it was a name. A place with a capacity tells `out` and
    `coming` in its marking; a firing reserved or in flight, and its
    `reserved` or `launched`, `room_reserved` and `left_behind`; a
    transition's state and its `enabled` entry `held_back`. Room reserved or
    freed at a port moves both nets' versions. The error codes `place_full`
    and `below_minimum` are new; an `inject` into a full place, answered
    `invalid_token` before, is `place_full` (§3, §5.1, §5.2, §5.3, §6.4,
    §6.6, §7).
  - What a version counts (2026-12-13): a net's version counts who holds it,
    and readings move none. The notification `held` is new: who holds a net
    a token carries directly, and the room its holder reserved in it, told
    on that net's stream; a net deeper inside a held net no longer carries
    `held_by`. A read at a port moves the net across it, and
    `function_returned` may carry `subnet_marking_versions` or
    `outer_marking_version`. `enabled` is sent for every net whose entries
    changed, a net around one that fired among them; in a net inside,
    `waiting_for_thread` is a reading (§4, §5, §7, §12.3, §12.7).
  - What a take or a read declares (2026-12-13): an arc that takes or
    reads carries `list_of` where it declares one, a number or `"all"`, and
    neither `list_of` nor `count` where it declares none, in place of
    `count`; a reader refuses `count` on it. An inhibitor arc keeps `count`
    (§5.1).
  - Declared tries, and what follows a failure (2026-12-14): every transition
    carries `tries` and `switched_off_when_failed`, one with more than 1 try
    `wait_between_tries`; a transition's state lists `between_tries`, an
    `in_flight` entry carries `try_number`; the notifications `try_failed` and
    `try_launched` are new; a heartbeat counts `between_tries`, and a holder in
    `held_by` carries `between_tries` (§5.1, §5.2, §6.3, §7, §12.3).
  - What a reach removes (2026-12-14): an entry of `reaches` carries
    `removes`, or `removes_at_least` and `removes_at_most`, where it states a
    removal; a most of 0 for what is put is no longer sent, and a reader
    refuses it (§5.1, §12.7).
  - Batch firing (2026-12-14): a batch transition carries `batch_at_least`
    and `batch_at_most`, and a batch firing `times`, in its first piece, its
    entries under `reserved`, `in_flight` and `between_tries` and its log entry
    (§5.1, §5.2, §7.1, §8).

  A reader of version 3 does not read version 2.
- Version 2 differs from version 1 in these points (the list completed on
  2026-11-22):
  - **Addresses** (§12.1). A `path` is a list of steps where it was text
    joined with `/`, and every name can be spelt in it. A path starts at
    the first step below the loaded net, where version 1's started with the
    loaded net's name, and the empty list `[]` names the loaded net, which
    version 1 named by its name alone.
  - **Which net fires next** (§5.1, §12.3). Every place that holds nets carries
    `stepping`, a rule for when its nets fire beside the net around them.
    Version 1's runtimes fired the outer net's choice first unless told
    otherwise. Version 4 has turns, and `autonomous`, in place of the rules.
  - **Subnet places** (§12.7). A place may be a subnet place. Its entry in
    `topology.places` has no `serializable`, and its marking entry is
    `{subnet, ports}`, with no `count` or `tokens` of its own. The net
    around it names one of its port places with `port` beside `place` in
    arcs, `added`, `removed`, `mutated` and `hidden`, in `get_place_tokens`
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
- A new standard filter changes the version: a reader takes a function it
  does not know for a designer's filter, known by its name alone, and
  refuses one with arguments.
- A new value of an arc's `does` does not change the version either: §5.1
  tells a reader to draw an arc whose `does` it does not know with a `?` at
  its head and to read the rest of the topology.
- `reaches` on an input arc (since 2026-11-23, §5.1) is a new optional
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
- Encapsulated nets (since 2026-11-23, §5.1, §6.4, §12.7) do not change the version
  either: they bring a new optional field, `exposed` on a topology, and a new
  error code, `encapsulated_net` (§3), and change what an `inject` may do, not the
  shape or the meaning of anything already on the wire; `port` means what it
  meant, a place the net's definition marks as a port. A client whose
  `inject` an encapsulated net refuses meets a code it may not know, which it
  treats as a failed request (§3). A reader built on types that refuse a
  field they do not know cannot read a topology that carries `exposed`: the
  wire types of the Python runner up to and including 0.4.1 refuse it whole,
  as they refuse `reaches`, and the Python ones after that keep it. The
  `protocol` types of petritype-runner (Rust) 0.2.x ignore it and read the
  rest of the topology, and those after 0.2.x read it.
- Stage two of the rule on encapsulated nets (since 2026-11-27 in the Python
  library and 2026-11-28 in the Rust one, §12.7) does not change the version
  either: nothing new goes on
  the wire. What changes is what an `inject` into a net that marks no port
  does, which answers `encapsulated_net` where it landed before unless the net
  declares itself exposed, and what a transition function may do to a net it holds. A client
  that injected into such a net meets the code it already meets at an encapsulated
  net's other places (§3).
- An encapsulated net's shield over the nets inside it (since 2026-11-27 in the
  Python library and 2026-11-28 in the Rust one, §12.7) does not change the
  version either: nothing new
  goes on the wire. What changes is what an `inject` by `path` or
  `nested_id` does into a net inside an encapsulated net, which answers
  `encapsulated_net` where it landed before at a port of that net. A client that
  injected so meets the code it already meets at an encapsulated net's other
  places (§3).
- The order of `arcs[]` that a reader may rely on (since 2026-11-28, §5.1)
  does not change the version either: both runners already wrote it, and a
  reader that keys arcs by their endpoints alone reads a topology as before.
- A host learns the version from `describe` before `load`, and refuses a net
  process whose version it does not speak with a clear message. A host may
  speak several versions, choosing per net process (§9.1).

## 11. Conformance

Conformance is tested by recorded transcripts in `tests/protocol/`, one JSON
file per scenario, each over one conformance net. Both runtimes replay every
one, through the runner's state machine without a process and over pipes
against the runner binary. One of them, shortened:

```json partial
{
  "net": "parcel-distribution",
  "params": {},
  "exchanges": [
    {"send": {"method": "describe", "params": {}},
     "expect": [{"id": "1", "result": {"protocol_version": 4, "runtime": "<label>", "..." : "..."}}]},
    {"send": {"method": "load", "params": {"net": "parcel-distribution", "threads": 4}},
     "expect": ["..."]},
    {"send": {"method": "fire", "params": {"wait": true}},
     "expect": [
       {"method": "launched", "params": {"firing": 1, "transition": "Sort", "launched_at": "<time>",
                                         "tokens": [{"arc": "parcel", "place": "Receiving", "id": "<id:r1>", "does": "take"}],
                                         "marking_stamp": "<stamp>", "running": false, "running_stamp": 0}},
       {"method": "enabled", "params": {"transitions": {"Sort": {"enabling_degree": 0, "waiting_for_free_token": false,
                                                                 "firable": false, "waiting_for_thread": false}},
                                        "threads": {"limit": 4, "in_use": [[1, 1]]},
                                        "marking_stamp": "<stamp>", "running": false, "running_stamp": 0}},
       {"method": "landed", "params": {"firing": 1, "transition": "Sort",
                                       "produced": [{"arc": "parcel", "place": "Sorting", "id": "<id:r1>", "label": "<label>"}],
                                       "duration_ms": "<ms>", "marking_stamp": "<stamp>", "running": false, "running_stamp": 0}},
       {"method": "enabled", "params": {"transitions": {"Sort": {"enabling_degree": 1, "waiting_for_free_token": false,
                                                                 "firable": true, "waiting_for_thread": false},
                                                        "Stage": {"enabling_degree": 1, "waiting_for_free_token": false,
                                                                  "firable": true, "waiting_for_thread": false}},
                                        "threads": {"limit": 4, "in_use": []},
                                        "marking_stamp": "<stamp>", "running": false, "running_stamp": 0}},
       {"id": "3", "result": {"firings": [{"firing": 1, "transition": "Sort", "status": "landed",
                                           "produced": [{"arc": "parcel", "place": "Sorting", "id": "<id:r1>",
                                                         "label": "<label>"}]}],
                              "marking_stamp": "<stamp>", "running": false, "running_stamp": 0}}
     ]}
  ]
}
```

- `send` is a request without its `id`; the harness numbers the requests
  `"1"`, `"2"`, ... in order. `expect` is every line the runner must write for that
  request, responses and notifications alike, in order, and the harness
  compares them line by line, as written.
- Masks stand in any value position: `"<label>"`, `"<time>"` and `"<id>"`
  match any string; `"<ms>"` and `"<stamp>"` any number (a boolean is not
  a number); `"<any>"` any value. `"<id:NAME>"` matches any string and binds
  it for the rest of the transcript: a later `expect` must show the same
  string, and a later `send` has it substituted whole, which is how a
  transcript names a token id or nested id the runtime chose, in a step of a
  path too (`{"place": "Depot", "token": "<id:bus>", "net": "cabin"}`,
  §12.1). Numbers compare by value (`0` matches `0.0`); an object must have
  exactly the expected keys; arrays must have the same length and match
  element by element, a topology's `arcs[]` included (§5.1).
- A shared transcript masks what the runtimes may word or number
  differently: every token id, in the steps of a path too, every nested id,
  every `marking_stamp` and `outer_marking_stamp` and the values of
  `subnet_marking_stamps` (§2, §4, §12.1, §12.7), every `type_name`,
  `label` and `message`, `runtime` and `runtime_version`, every `error` that
  is text (a `failed`'s, a `function_returned`'s, a log entry's), the
  `error_type` of an `execution_stopped` (§6.3), the `words` of a `waiting`
  (§5) and of an entry of `waits_for` (§6.3), every `duration_ms`, and every time, a clock's `now` and `next_due`, a
  transition's `enabled_since` and `due`, a firing's `due_at` and
  `deadline_at` and a `waiting`'s `at` among them, but on a clock that stands
  still (a simulated clock at rate 0), whose instants read alike in both
  runtimes and are written as they are; every `detail` is `"<any>"`. It carries a `fill` only as a hex
  value (`"#rrggbb"`, lowercase), which both runtimes write alike, and pins
  `topology.controls` (§5.1) as the net declares it, labels included. It
  holds each `firing`, `running_stamp` and `last_applied` as a number,
  unmasked, since both runtimes count firings alike (§7.1) and change
  `running` at the same line (§4).
- **Every load states `threads`.** **A recording is exact**: no
  exchange's lines or their order depend on timing, so a `step` that launches
  several firings has inline transition functions, or one function on a
  thread with `wait`. The harness follows each firing to its landing before
  the next request, as a
  reader over pipes reads lines until no `launched` waits for its `landed`.
- **A firing that the expected lines leave in flight** has a transition
  function that returns only once a later request lets it go (`38`). The
  harness sends the next request while that function runs, and the firing's
  `landed` belongs to the exchange that expects it. A harness that waits for a
  line that never comes fails and names that line.
- **An abandoned function's return** comes after whatever the request that
  ended its firing caused, so the exchange whose `expect` holds
  `function_returned` is one whose request is answered first: the harness
  reads lines until it has as many as the exchange expects, and one that
  replays through the state machine awaits the oldest abandoned function's
  return only while the exchange's lines are fewer than expected (`12`).
- **A transcript is replayed against a runner carrying its net alone**, so
  it may pin `describe` in full; a runner that carries other nets replays it
  with its registry reduced to that net. Twenty-four pin `describe`: `01`, `05`
  to `20`, `22` to `25`, `28`, `30` and `32`. The Python harness,
  `tests/test_protocol_transcripts.py`, replays them all through the
  runner's state machine and all but `01`, `02`, `03` and `06` over pipes
  against `python -m petritype.runner` (its list `OVER_PIPES`). The Rust
  repository keeps verbatim copies, copied again whenever they are recorded
  here, and its harness replays them, and this set from a sibling checkout,
  through its runner and over pipes against the example binary of
  `petritype-runner`, which serves every conformance net, or one alone when
  started with `--net <name>`. The published package carries neither
  `tests/` nor `examples/`, so a host that replays the set through its own
  launcher does so from a source checkout at the release tag.
- Each conformance net is defined in both libraries, and the two agree on
  everything a transcript sees: names, arcs' names included, declaration
  order, seed, parameters, JSON forms, and the transitions whose functions
  pass a token on (§2), every other result being a new token, and the
  priorities. `kitchen` alone sets a selector, and `depot` alone a tie-break
  (§5.1). A change to a net changes both definitions
  and the transcripts over it, which `tests/record_transcript.py` records
  again from the Python runner.

The conformance nets, each served under its name. Python serves each from
`tests/protocol_nets/`, which imports the five defined under `examples/`.
In the Rust repository, `nets.rs` is
`petritype-runner/examples/parcel_runner/nets.rs`, which includes each
`petritype/examples/<name>/net.rs` named below and defines the other nets
in modules of their own.

| Net | Defined in | Transcripts | What it is for |
|---|---|---|---|
| `parcel-distribution` | Py `tests/protocol_nets/parcel_distribution.py`; Rs `petritype/examples/parcel_distribution/net.rs` | `01` describe, load, reads and errors; `02` `fire` with and without `wait`, a named `fire` and its refusals, inject, tokens, log; `03` switches, reset, shutdown; `04` a run | the requests every runner answers; reset arcs with a least, inhibitor arcs, two outputs, a list and an empty one, a port |
| `transit` | Py `examples/tokens_as_nets/transit.py`; Rs `petritype/examples/transit/net.rs` | `05` | nets carried by tokens: paths, nested ids, templates, a token that lets a net inside go on, `reaches`; a load parameter and `set_param`; a net injected as JSON; an `inject` refused inside an encapsulated net |
| `wildlife` | Py `examples/token_view_filtering/wildlife.py`; Rs `petritype/examples/wildlife/net.rs` | `06` | keys; filters on arcs, a parameter among them; `query`, `distinct`, a connection filter and a firing it hides; `set_param`; a priority function that reads its token and a parameter, so `set_param` changes what is firable |
| `shop` | Py `examples/arcs_on_empty_places/shop.py`; Rs `petritype/examples/shop/net.rs` | `07` | a survey arc of least 0 on a place usually empty; two outputs by name; a `"24/7"` net's `start`, `idle`, `inject` while running and `stop`; numbered requests of two viewers: overtaken, repeated, refused without taking a number, malformed, and after a `reset` |
| `traffic-light` | Py `examples/arcs_on_empty_places/traffic_light.py`; Rs `petritype/examples/traffic_light/net.rs` | `08` | a reset arc of least 0, a read arc, a guard on two arcs; controls and `press`, one that fires answered at launch and one refused; a place filled with its token's colour; `Hold`, which waits for its launch: reserved by a `fire`, a fire control and a `step` beside a launch, holding the light it reads so that a run stops `waiting` for its launch, a state says so, launched with a value by `launch` and by a launch control, each landing with a note; `not_reserved` three ways and on a press |
| `levels` | Py `examples/subnet_places/levels.py`; Rs `petritype/examples/levels/net.rs` | `09` | subnet places: arcs into and out of ports, two levels from one template with different parameters, ports named by their pair, writes refused at an encapsulated net, a run |
| `turns` | Py `tests/protocol_nets/turns.py`; Rs `nets.rs` | `10` | the turns of nets over two levels, and a driven net; registered templates |
| `groups` | Py `tests/protocol_nets/groups.py`; Rs `nets.rs` | `11` | groups in a net and in its subnet |
| `workshop` | Py `tests/protocol_nets/workshop.py`; Rs `nets.rs` | `12` | failed firings that put their tokens back, one at a subnet's port; a result that cannot be placed; a firing that runs out of its real-time limit, read from a source of real time of the net's own that the function moves once begun, its function abandoned, a step refused while it runs and its return, and a cracked pot's that raises once abandoned, its return with an `error`; a `per_thread` of 10; an exposed net; an `inject` by path; a `"24/7"` run that a host's `cancel` of its reservation leaves running and the host's `launch` that fails stops; `Ship`, an async transition function (`runs` `"async"`), launched with no change of `threads` and landing, and, for a lost pot, stopped at its real-time limit by the call that notices, its `failed` with no `abandoned`; a `reset` of a running net with a firing reserved |
| `cellar` | Py `tests/protocol_nets/cellar.py`; Rs `nets.rs` | `13` | a subnet's port seen from outside, by its pair in firings, reads, `query`, `distinct` and `inject`, through the subnet's connection filter; a reservation reading a port's token, its holder seen from the subnet, whose stamp moves at each of the reservation's lines |
| `harbour` | Py `tests/protocol_nets/harbour.py`; Rs `nets.rs` | `14` | a subnet inside a net a token carries: its path through the token, read and stepped, moving with the token and ending with it; a deep step reserving in the subnet, launched by `nested_id`; after a `reset`, the reservation moving with the ship and cancelled by `Scrap`, which declares `cancels_reserved`, told `failed` before its `landed` |
| `odd-names` | Py `tests/protocol_nets/odd_names.py`; Rs `nets.rs` | `15` | names holding a slash, a hash, a space and a double quote, wherever a name goes |
| `couriers` | Py `tests/protocol_nets/couriers.py`; Rs `nets.rs` | `16` | `same_key` on two arcs that take, an order with no match passed over, a failure putting both tokens back, filters a query refuses |
| `roll-call` | Py `tests/protocol_nets/roll_call.py`; Rs `nets.rs` | `17` | a survey arc and read arcs on a place of nets, `same_key` beside a read arc, a key from a carried net; what is read keeps its ids; a taker of higher priority than the readers, firable while it waits for a free token and holding them back, and a named `fire` it outranks; an inline transition function, so that a `step` launching two, and one launching an inline one beside one on a thread with `wait`, are told in one order |
| `trays` | Py `tests/protocol_nets/trays.py`; Rs `nets.rs` | `18` | ports on a net a token carries and the `reaches` of the arcs that take it, one that passes on, one that only removes and one that removes 1 as it passes on; inner events between a firing's pieces; room reserved in a carried net (`room_reserved` with `nested_id`, and `held` with the place's `coming`), `held_back` naming a carried net's place in the state and in `enabled`, a named `fire` held back `not_enabled`; a swap at a full place that reserves no room, and a unit passed over with no order to remove, a named `fire` then `not_enabled` with no `held_back`; an `inject` refused `place_full` at a port |
| `post-office` | Py `tests/protocol_nets/post_office.py`; Rs `nets.rs` | `19` | carried nets encapsulated and exposed: a transition function's refused write failing its firing, `inject` by path and by nested id landing or refused; a reservation taking a post, the held net told who holds it (`held`), read, and an `inject` into it refused `held_by_firing` until the launch lands; a `reset` cancelling a reservation, and a `cancel` letting the post go |
| `ballroom` | Py `tests/protocol_nets/ballroom.py`; Rs `nets.rs` | `20` stepped; `21` running until a failure stops it | the order of `arcs[]` and of `launched.tokens` for two arcs that take from one place |
| `kitchen` | Py `tests/protocol_nets/kitchen.py`; Rs `nets.rs` | `22`; `30` arcs sharing a place; `31` a placement function | inhibitor arcs (a count of 2, a filter, sharing a place), weights on a take and a read, leasts on reset and survey arcs; a named selector, `prefer_urgent`; input arcs of one transition sharing a place: a take and a read paired by `same_key`, a token never its own partner, and the enabling degree they allow; a take, a reset and a survey declared before them, with overlapping filters, the search going back for the survey's least, and a failure putting the tokens back where they stood; output arcs sharing a place: a token passed on and a new one, arriving in the order declared and held back by room for both, and two tokens passed back to their own place, each to its old position, needing no room; a batch whose survey's least limits `times`; a placement function, `soup_salad_soup`, listed by name, interleaving two arcs passed on into one place, the tokens landing and told in its order, and a placement that leaves a token out, refused as it lands, the tokens put back; a placement function that raises, `placement_function` |
| `depot` | Py `tests/protocol_nets/depot.py`; Rs `nets.rs` | `23` filters; `32` binding functions | eight standard filters, designer's filters, a filter over all, real and optional keys, a parameter in a filter changed while loaded, queries refused; the tie-break `last_declared`; a place's capacity: an arc of every token that fills it and leaves the rest (`left_behind`, `room`), `held_back` by room in the state and in `enabled`, a named `fire` held back `not_enabled`; a designer's binding function that picks two tokens beside an arc the engine picks, a token being read no candidate, a guard that sends the search on to the engine's next choice, `even_shares` into a place with a capacity, `binding_function` and `chosen_by` in the topology; a binding function and a guard that fail, `binding_failed` and `enabling_failed` in the state and in `enabled`, a named `fire` refused `net_function_failed` |
| `crew` | Py `tests/protocol_nets/crew.py`; Rs `nets.rs` | `24` | the search for a binding going back, a weight and a take on one place, an `all_of` guard of `same_key` and a designer's guard, true/false keys |
| `bakery` | Py `tests/protocol_nets/bakery.py`; Rs `nets.rs` | `25` timings; `26` a deadline; `27` runs; `37` why a run ended | on a clock that stands still: `after` a length parameter, `every` from an anchor, `daily_at`, a designer's timing, a net-time deadline by a parameter; `enabled_since`, `due`, `next_due`; `not_due`; `advance {}` and `due_first`; a timed transition above an untimed one; a parameter that moves two due instants and the step that launches them in due order; a timed transition that waits for its launch; a transition function held open until another's lets it go; a deadline at the launch, `deadline_passed`; a deadline no clock keeps, `net_function`; runs that stop `until_reached` and `waiting`, for a launch, the clock beside it, and for the clock; states that say what the net waits for |
| `kiln` | Py `tests/protocol_nets/kiln.py`; Rs `nets.rs` | `28` limits; `29` batch firing | a place's limits: a capacity, a minimum and a carried net's capacity in the topology; `inject` up to a capacity and one more `place_full`, and while a reservation holds tokens out; a reservation's `room_reserved`, `out` and `coming`, and `held_back` by room in the state and in `enabled` while it stands and after it lands; a place below its minimum filled, and `held_back` by the minimum; an arc that takes all leaving the minimum (`left_behind`); a full carried net passed over and `held_back` naming one; controls that read the shelf and give one command: `break_one`'s removal, one `removed` with the other pots keeping their ids, `nothing` on an empty shelf and `below_minimum` at the minimum, and `glaze_one`'s replacement at the minimum, `mutated` with the id kept, `nothing` once every pot is glazed; `Load`'s switch, launch and cancel controls: a reservation switched off, its `launch` by transition, by firing id and by press refused `not_enabled` while it stands with its room, launched once switched on; a `cancel` by firing id while off, its `failed`, the pots back and the room free; a press of `cancel_load`; a `cancel` with nothing reserved `not_reserved`; a list of one, `Pack`'s `pot`, `"list_of": 1`; four reservations of `Inspect` reading one pot: `break_one` then `below_minimum` with four `tokens_being_read` in `data.also`, `glaze_one` `tokens_being_read` with three, the pot glazed once they have ended; `Throw`, a batch transition of 2 to 3 times with a read arc: `not_enabled` below its least, a batch of 2, one held to 3 by its most and one held to 2 by the room in `Greenware`, each `launched` and log entry with its `times`, and none on `Load`'s; an amount left to the transition function: a quantitative place that is a port, `Glaze`, filled by an `inject` of an `amount`, and two transitions whose output arc has the net parameter `load` as its most, `Thin` without `recheck_limits_when_landing` and `Thin Rechecked` with it; `load` set between a firing's `reserved` and its `launch`: lowered below what the function gives, `Thin` lands and `Thin Rechecked` is `failed`; raised above it from a most below it, both are `failed`; raised from a most above it, `Thin Rechecked` lands |
| `scrapyard` | Py `tests/protocol_nets/scrapyard.py`; Rs `nets.rs` | `38` | requests answered while a transition function runs in a net that a token carries: a `fire` that leaves the choice to the net and launches there, the state of that net with the firing in flight, a reservation there and its `launch` by path, and an `inject`; the function let go by a transition of the outer net; the key `quiescent`, false while the net inside has work left, while only a function of it runs and while only a reservation stands there, and then true; an arc that waits for that key, a named `fire` of its transition `not_enabled` before |

`01` also asks for `nowhere`, a net no runner carries. `slow-function`
(`tests/protocol_nets/slow_function.py`), a Python runner net for watching a
slow transition function, has no transcript.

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
  outer token that a firing moves, passed on or made anew, stands in
  another place or under another id (§2), so the paths to its inner nets
  change, while their nested ids do not, and a firing in flight in one is
  told `launched` at one path and lands at another (§12.3); and a path through a token a
  firing took names no net while the token is in no place, though one
  through a token it reads does. The path of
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
  net: it survives every move of the token that holds it, and reaches the
  net while a firing holds its token, taken or read (§12.3). It stops resolving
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
  nets and `subnet: true` on a subnet place (§12.7), and on both `autonomous`
  (§12.3).
- A token that holds nets carries `nets` wherever a token entry is given in
  full (`get_state`, `get_place_tokens`, `get_token`, `query`): a list, in
  the token's own order, of `{name, nested_id, path, template?, marking_stamp, count}`: the
  net's name within the token, its nested id, its path as of now, the
  template that built it (§12.5) when the runtime knows one, its own
  `marking_stamp`, so that a viewer that holds the net knows whether to read
  it again, and `count`,
  the number of tokens in all its own places, so a viewer can badge the
  token without a further read; the tokens of its subnets, those in their
  ports included, are not counted. A token without nets has no `nets` field.
  `produced` entries and the `added` and `mutated` notifications carry no
  `nets`: a viewer that wants them reads the token.
- The place that holds such tokens says nothing of the ports their nets
  offer: the nets arrive in tokens as the net runs, and two tokens of one
  place may carry different nets. A token's net shows its own ports, `port:
  true` in its own topology, read by `path` or `nested_id` (§5.1, §12.3,
  since 2026-11-23), and an input arc on the place names the places its
  transition function changes in them, and what it puts and removes there,
  as `reaches`
  (§5.1, §12.7).
- A subnet place's entry in `marking.places` carries its subnet's
  `{nested_id, path, template?, marking_stamp, count}` as `subnet` (§12.7).
- `describe` stays top level: it lists the nets a process can load, never
  their inner nets, which exist only once a net is built.

### 12.3 Reading and driving an inner net

- `get_state`, `get_place_tokens`, `get_token`, `get_log`, `inject`,
  `launch`, `cancel`, `query`, `distinct` and `set_filter` take `path` or
  `nested_id`
  and then act on that inner net exactly as on the outer one: its own
  topology, transition states, marking (its own token ids, unique within the
  inner net only, so a `get_token` on an inner token must name the net),
  progress and log. The result of `get_state`, `get_place_tokens`,
  `get_token`, `inject`, `launch` and `cancel` about an inner net carries
  `path` and `nested_id` (absent for the outer net), `inject`'s, `launch`'s
  and `cancel`'s with the inner net's stamp, `inject`'s being `{status, id, marking_stamp, path,
  nested_id}` (since 2026-10-12); the results
  of `query`, `distinct`, `get_log` and `set_filter` carry neither, as §6's
  table shows, and a log entry carries its own; the `net` of an inner `get_state` is the net's name within
  its token, or for a subnet the name of its subnet place, `template?` the
  template that built it, and `generation` the inner net's own, `1` for as
  long as it exists.
- **Stamps are per net.** Each inner net has its own `marking_stamp`,
  stamped on its reads and raised by exactly one for each of its state
  notifications, under §4's rules. An event inside an inner net moves the
  stamp of the net around it only when it changes a port place, which
  that net sees too (§12.7). The `count` and `marking_stamp` of a token's
  `nets[]` and of a `subnet` are readings (§4).
- **Autonomous and driven nets.** Every place that holds nets, a nested place or
  a subnet place, says whether its nets are autonomous. The net's definition
  gives it, true unless it says otherwise, the program may change it, the
  topology shows it as the place's `autonomous` (§5.1), and no request changes
  it; a net injected has what its saved form gives (§12.5). An autonomous net
  launches in turn with the net around it. A net in a place whose `autonomous`
  is false is **driven**: only the program fires it, and the nets inside it.
- **Turns.** Each net `N` has a **round**, whose members are `N` itself and the
  autonomous nets directly inside it: `N` first, then those nets in **walk
  order**, which is places in declaration order, a place's tokens oldest first,
  and a token's nets in the order it gives them; a subnet place counts as one
  net, its subnet, at its place's position. A port place is a place of its
  subnet, so the nets of its tokens are members of the subnet's round.

  A deep step of `N` fires at most one transition, in `N` or in a net below it.
  It goes round the members once and stops at the first that fires. `N`'s turn
  is one firing chosen by `N`'s own selector among its firable transitions that
  can launch (§6.3); the turn of a net inside is a deep step of that net, by its
  own round. A member that can launch and reserve nothing is passed over and
  keeps its place. If `N` can launch nothing and its offer lets go of nets, at
  any depth, that were passed over because `N` held them still, the round comes
  back to them next: each member that was held itself, or in whose round such a
  net was passed over, has a turn for those nets alone, in the order of the
  round, before the members behind `N`. A net that was asked and had nothing to
  launch is not asked again. A firing in flight in `N` or in a net below it holds
  no turn back.

  The round resumes after the member that last took a turn, which each net
  keeps in memory only. A member has taken its turn once a firing was launched
  or reserved in it, also one that fails. A `step`, and a `fire` that names its
  transition, take no turn. The round follows the net, not its token: a net whose
  token moved to another autonomous place of `N` is still a member, at its
  token's new position in walk order. When no member has taken a turn, or the
  one that last did has left the round, its token consumed or its nets driven,
  the round begins with `N` itself. `load` and `reset` start every round afresh.
- **Driving.** Inner nets are live. A `fire` naming no transition, and each
  turn of a running net, make one deep step of the outer net; a `step` launches
  only the outer net's own transitions (§6.3). The turns decide only
  which net fires next; within a net the selector, the tie-break included, is
  the net's own. A `fire` whose firing is in an inner net is answered at launch,
  or with `wait` once that firing has ended, as for a firing of the outer net
  (§6.3). A running net launches nothing more until the firing it launched in
  an inner net has ended or is between tries, nor while a later try of that
  firing runs. The F and the log entry carry the firing's `path` and
  `nested_id`; the answer's
  `marking_stamp` is the outer net's. A net is **quiescent deep** when it and
  every autonomous net inside it are at rest, at every
  depth; the outer net's quiescence is that. `execution_stopped {reason:
  "no_enabled_transitions"}` means it and, besides, that the net waits for
  nothing (§5 `waiting`), and nothing else (§6.3). A driven net fires only when the program
  fires it; a transition function whose firing took or read its token steps no
  net it carries.
- **A launch inside.** A `launch` addressed to an inner net launches a
  reservation of that net, encapsulated or exposed alike, as the program
  does. Its lines are those of a firing inside, wrapped in `nested` (§12.4).
  It is answered at launch, or with `wait` once that firing has ended, its F
  carrying `path` and `nested_id`. It is judged in the loaded net's tree: an abandoned function
  anywhere there refuses it, and the loaded net's `threads` bound it.
- **A firing in flight at a port.** While an outer firing that touches a
  port place (its transition has an arc on it, input or output, other than
  an inhibitor arc, which holds nothing) is in flight, launched and not yet
  `landed` or `failed`, the subnet behind that port takes no turn: a round
  passes over it wherever its turn would come. Several firings may be in
  flight across the tree, so the lines of two firings may interleave; each
  names its firing and, inside `nested`, its net.
- **A firing that reads a whole subnet** (§12.7) holds it as a firing at a port
  does, from its reservation or its launch until it ends. Besides, nothing in the
  subnet, at any depth, lands or fails meanwhile: a deadline that passes there
  is acted on once the firing has ended. A transition that would read the subnet waits
  for a free token (§5.2) while a firing is in flight in the subnet, at any depth, which
  the library then holds still, or while a firing that takes from a port of the
  subnet or puts into one is reserved, in flight or between tries. A
  transition with such an arc on a port waits in the same way for each firing that reads
  the subnet. Firings that read the subnet, or only read at a port, go on beside one
  another.
- **A subnet that an abandoned function reads whole.** The firing, or its try, ends while its
  function runs on (§6.3). The function then keeps the subnet until its
  `function_returned`, as it keeps a token that it was handed. The state of the
  subnet carries `held_by`, which names the firing. A `held` line on the
  subnet's stream follows each `failed` or `try_failed` that says `abandoned`, and
  another follows the `function_returned`: its `held_by` is `[]` unless another
  abandoned function keeps the subnet. A change addressed into the subnet, or into a net
  inside it, is answered `held_by_firing`. A transition that takes from a port of
  the subnet, or puts into one, waits for a free token, with the firing as `holder`
  in the `state` `"keeps"` (§5).
- **A net held still.** While a transition that is firable waits for a token
  whose net has a firing in flight, that net launches nothing new, and a
  `launch` addressed to it is `net_held`. A `step`, a `fire` naming no
  transition and a turn of a running net find which nets are so held twice:
  as they make their first offer, and again after their last launch. If a
  designer's function fails in the second finding, the step, fire or turn
  fails as any other does (§6.3), and its message says how much it had
  launched, for example `after 1 launch`. The holds then stay as they were
  at the first offer, as they do after any step, fire or turn that fails.
  A `fire` by name changes no hold.
- **Baselines.** An inner net's `enabled` baseline (§7.2) is taken when the
  runtime first knows of the net: at `load` for the inner nets the factory
  seeded and for every subnet of the loaded net, at the `inject` that
  carried the token, or at the landing of the outer firing that produced
  the token; a subnet inside a token's net is known, and its baseline
  taken, when that net is. No `enabled` is
  sent for the baseline itself; the first `nested` `enabled` for that net
  reports the first change from it. `reset` and `load` retake every
  baseline, the nets being new (since 2026-10-12).
- **A held net.** A net is *held* while a token that carries it, directly or
  at any depth, is taken or read by a firing reserved, in flight or between
  tries, or kept by an abandoned function (§5.3), a firing of the net around a subnet at one of
  its ports among them. A subnet is held as a net inside a held net is, or by an
  abandoned function that read it whole (above). Otherwise it is not held so:
  a firing at one of its ports holds it still (below) and not from a read.
  A change addressed into a subnet so held, or into a net inside it, is
  answered `held_by_firing` as for any held net (since 2026-12-13).
  A held net is reached by its `nested_id`, and by a `path` only through
  tokens that stand in a place (§12.1): a `path` through a token a firing
  took is `unknown_net` for every method, and an address that names no net
  is `unknown_net` at once.
  - A read is answered at once, as every read is (§6.3). The state shows the
    net as it stands, which is as it was at the launch, since a firing's
    writes land with it (§12.4). The state of a net that the token carries
    directly says who holds it: `"held_by": [{"firing": 7, "transition":
    "Sort"}]`, each with the `nested_id` of the net whose firing it is when
    that is not the loaded net, `"reserved": true` while that firing is
    reserved, `"between_tries": true` while it is between tries, and
    `"cancel_asked": true` once its cancel was asked (§6.3); `held_by` is absent
    when nothing holds it. A net deeper
    inside, a subnet of one included, carries none (since 2026-12-13): it is
    held because a net around it is, which a reader finds along its path.
    Holders are listed by when they took their tokens, `reserved_at` for a
    firing reserved, `launched_at` otherwise, then the firing of the net
    nearer the loaded net first (the net around a subnet before the subnet,
    at a port), then by firing id. While a firing has taken the token that
    carries it, its state's `path` is where the token was taken from, and
    resolves again only once the token is back in a place. `set_filter`
    works on a held net as on any.
  - **Who holds it is told on its own stream** (since 2026-12-13). Each change
    of who holds a net that a token carries directly, and of the room its
    holder reserved in it, is one `held` line (§7.1), `nested`-wrapped, raising
    that net's stamp: when a firing takes or reads the token, at its
    `reserved` or `launched`; when its reservation is launched; when a try of it
    fails and when its next try launches, at its `try_failed` and `try_launched`;
    and when it lets the net go, at its `landed` or `failed`, or, for a function
    abandoned, at its `function_returned`. In that last case its `failed` is
    followed by a `held` if room comes back, or if the firing was between tries,
    since `held_by` then names it without `between_tries`. The
    `function_returned` of a firing that is between tries brings no `held`: the
    firing holds the net itself. A `held` follows the line of its moment and the `nested` lines
    of what the transition function wrote, one per net, in the order of the firing's tokens
    and of the nets in a token, and comes before every `enabled`. Its path is
    where the token is once that line is applied; for a token taken, where it
    was taken from. Nothing is told of a net gone with its token. The
    firing's own lines keep `room_reserved`.
  - A function that ran there as a firing took the token (§5.2) runs on
    (since 2026-12-29), its thread still in `threads`' `in_use`. What it came
    to is told once that firing has ended, after that firing's own line and at
    the path where the token then is: a `landed`, a `try_failed` or a `failed`,
    whose `error`, for a limit or a deadline passed meanwhile, says when that
    was and which firing held the net.
  - A command that would change or drive it, by either address, is
    answered `held_by_firing`, and nothing changes: an `inject`, a `launch`
    or a `cancel`, since every other such method acts on the outer net alone
    (below). The message names each holding firing by its id and
    transition, an `inject`'s the first three (§3), and says the change can be
    made once it has landed, or, for a firing at a port, once it has ended, or,
    for an abandoned function, once it has returned. Every other refusal of the `inject` leads: `invalid_params`,
    `unknown_place` and `not_serializable`, each told alone, then
    `invalid_token`, `encapsulated_net` and `place_full`, which this one
    follows in `data.also` (§3), as does one for each firing more; of a
    `launch` or a `cancel`, only `invalid_params`.
- `switch_on`, `switch_off`, `set_param`, `start`, `stop`, `reset`, `fire`,
  `step` and `press` act on the outer net only; any of them given `path` or
  `nested_id` is `invalid_params`: an answer names the net a firing was in, a
  request names none, and the controls are the outer net's. An inner net's switches and
  parameters are set by the template that builds it or by the program, a
  subnet's likewise (§12.6).

### 12.4 Inner events

An event inside an inner net reaches the host as one `nested` notification
(§7.2) wrapping the notification the inner net would have sent on its own:

```json notification
{"method": "nested", "params": {
  "path": [{"place": "Depot", "token": "17", "net": "cabin"}], "nested_id": "3",
  "event": {"method": "launched", "params": {"firing": 1, "transition": "Sit",
                                             "launched_at": "2026-12-08T10:00:04.000Z",
                                             "tokens": [{"arc": "passenger", "place": "Door", "id": "1", "does": "take"},
                                                        {"arc": "doors_open", "place": "Doors Open", "id": "2", "does": "read"}],
                                             "marking_stamp": 4, "running": false, "running_stamp": 2}},
  "marking_stamp": 42, "running": false, "running_stamp": 2}}
```

`event` is the inner notification, any of §7, with the inner net's
`marking_stamp` and the process's `running` and `running_stamp` in its `params`. A firing in
an inner net is `nested` around its `launched`, then `nested` around its
`landed` or `failed`, its `firing` counted in that net (§7.1). The wrapper
carries the outer net's `marking_stamp`, `running` and `running_stamp`. The inner event
leaves the outer
net's stamp as it was, unless it changed a port place of one of the
outer net's subnet places; then the wrapper carries the outer net's new
stamp (§12.7). Whatever the depth
there is one wrapper, and `path` is the full path. A reader that does not
know `nested` skips it, and sees a change of one of its port places told by
a subnet as a gap in its stamp, which it meets as any gap (§4).

Order within an outer firing: what its transition function did inside the tokens it holds
(the `nested` lines for the inner `added` and `removed`, each with the
outer firing's id as `firing`) lands with the firing, so it comes after its
`launched` and before its `landed` (a firing that fails leaves those nets as
they were); the path on those lines is the token's place once the firing
has placed it (`In Transit` for a `Depart`), where the net is when the lines
are written. Each line of the firing is followed by the `held` lines of the
nets it holds (§12.3). The `enabled` lines come last, a net's before those
of the nets inside it (§7.2).

### 12.5 Nested tokens as JSON

The JSON form of a token that holds nets (`get_token` with `kind: "json"`,
`inject`, and a saved net) is the token's own fields plus, under the name of
each inner net, that net's state:

```json token
{"name": "Bus 1", "kind": "Bus", "destination": null,
 "cabin": {"template": "Cabin",
           "marking": {"Door": [], "Seats": ["Ada", "Bram"], "Standing": ["Cato"], "Announcements": [],
                       "Doors Open": ["Front"], "Doors Closed": [], "Departure Signal": []},
           "params": {"seats": 2, "capacity": 6},
           "switched_on": {"Sit": true, "Stand": true, "Go To Door": true,
                           "Go To Door From Standing": true, "Close Doors": true, "Clear Announcement": true},
           "autonomous": {},
           "counts": {"Sit": {"landed": 2, "failed": 0}, "Go To Door": {"landed": 3, "failed": 1}},
           "highest_firing": 7}}
```

- `template` names the factory, registered by name with the runtime, that
  built the inner net and rebuilds it on `inject` or load. It is left out of
  a net that no template built, as `get_token` shows it; `inject` refuses
  it. `marking` lists
  each place's tokens oldest first, in the JSON form of its place, so a net
  with a place that is not `serializable` has no JSON form, nor has a token
  that holds it. Nor has a net with a token whose JSON would be read back as
  another token: the save is refused and names it. A quantitative place's entry is its number, `"Vat": 1.5`
  (§2), with what firings had taken back in it. `params` are the inner net's parameters by name, a length
  as its seconds and an instant as its text, as `set_param` takes them,
  `switched_on` its transition switches, `autonomous` whether the nets
  (§12.3) of each subnet place and each place that holds nets are, in the order
  declared, and `counts` the landed and failed firings of
  each transition that has any (§5.2); a loaded net's launched are their
  sum. A loaded net numbers its tokens afresh.
- `highest_firing` is the highest number the net has given a firing, 0 for
  none, always written, in each net by its own (since 2026-12-29). The net
  built from the form numbers its next firing one more, so a firing reserved,
  in flight or between tries at the save, which the form does not hold, has a
  number that no other firing gets; a net that lives and loads it goes on
  from the larger of that and its own next number. Left out, it is the sum of
  `counts`; no whole number from 0, or less than that sum, it is refused as
  malformed.
- `built_with`, beside `params` where one has changed since the build,
  gives every parameter the value it was built with:
  `"params": {"pumps": 3}, "built_with": {"pumps": 2}` (since 2026-12-24).
  Left out, it is `params`. The template builds with it, then `params` are
  set; a net or a subnet built otherwise refuses the form.
- A place missing from `marking` loads empty, and without `counts` every count
  is zero; nothing but those and `highest_firing` may be left out: `params`, and `built_with` where
  given, give every parameter, `switched_on` every transition and `autonomous`
  every subnet place and place that holds nets, each `{}` where there is
  none, and `marking` every subnet place (§12.7) and quantitative place. A form that leaves one
  out, an unknown name, key or template, or a value that does not decode is
  `invalid_token`. The message tells every reason, in the order of §3; told
  alone are unknown names, those left out, and a form of another template
  or a net built otherwise (since 2026-12-24).
- `inject` into a nested place takes this form, builds the inner nets, then
  appends the token and emits `added` for it alone: the inner tokens arrived
  with it and are read with it. Its nets are known from then on (§12.3,
  baselines). An `inject` addressed to an inner net, of this form or any
  other, is answered with that net's `path`, `nested_id` and stamp
  (§12.3).
- An inner net may hold subnet places of its own (§12.7). In its `marking`,
  a subnet place's entry is a list of one: its subnet in this same form,
  `{template, marking, params, built_with?, switched_on, autonomous, counts,
  highest_firing}`.
  A port place's tokens are written once, in the subnet's `marking`. A
  subnet built
  without a template has no such form, so neither has a net that holds one.

### 12.6 Lifetime

An inner net exists as long as the token that holds it. When an outer firing
consumes the token without putting it back, the inner net and its undrained
events are gone: `launched.tokens` names the token, its nested ids stop
resolving (`unknown_net`), and a viewer attached to one detaches. Where the
arc carries `cancels_reserved` (§5.1), each firing reserved in the token's
nets, at any depth, is told `failed`, kind `"cancelled"`, on its net's
stream before the firing's `landed`, its path where the token was taken
from, whether the token is consumed or passed on; nothing more is told of a
net gone with its token. An outer
firing that takes the token and passes it on, the common move, keeps the
inner net and its nested id, and the token its id (§2); one that makes a new
token carrying the net on keeps the net and its nested id and gives the token
a new id. `reset` and `load`
drop every inner net with the marking. A subnet exists as long as the net
that holds its subnet place: a subnet of the loaded net from the `load` or
`reset` that builds it until the next of either, and a subnet inside a net
a token carries as long as that net, so it is born with the token's net and
dies with the token, in both runners (stated since 2026-11-22). No
runtime changes an inner net's topology once built; no inner transition
reads or writes the net around it. That net reaches a token's nets only
through its own transition functions, and a subnet of its own only through the arcs on
that subnet's port places. The program that holds the nets may also read a
subnet, and step or change it, as it may a token's net; what it changes is
told by the subnet.

### 12.7 Subnet places and port places

A **subnet place** holds exactly one **subnet**, a net given when the outer
net is built, and holds no tokens of its own. The subnet is a separate net,
with its own marking, token ids, stamp, progress and log entries, and it
lives as long as the outer net (§12.6). The net around it reaches it only
through its **port places**: places of the subnet that the subnet's
definition marks as ports, each an ordinary place or a nested place, never a
subnet place. The outer net's arcs use a port place as they use a place of
its own, with every form of input arc and every way of choosing an output. A
read arc can also name the subnet place without a port: it reads the whole
subnet, and hands its function the subnet's net. Nothing else of the subnet can
be named by the outer net. A port is named
from outside by a pair, its subnet place and its own name, never by a
combined name: place names are unique within a net, and port names within a
subnet. A token crosses between a subnet and the net around it only by a
firing of an outer transition, and takes an id of the net it enters, passed
on or not, since ids are per net. A subnet may hold subnet places of its
own, at any depth; each level hands tokens inward by a transition of its
own. In this section the outer net is the net that holds the subnet place,
at whatever depth, and the loaded net is the one the process loaded.

- **Topology.** In the outer net's `topology.places[]`, a subnet place is
  `{name, type_name, subnet: true, ports, autonomous, group?}`. `type_name` is
  the name of the template that built the subnet, or `""` when it was built
  without one. `ports` lists its port places in the subnet's declaration
  order, each with the fields that place has in the subnet's own topology
  (§5.1) apart from `port` and `group`: a port is drawn in
  its subnet place's box and goes where the box goes, and a group it is in
  is its subnet's, shown in the subnet's own topology (§5.1, since
  2026-11-21). `autonomous` is `false` where the subnet is driven (§12.3), and `group`
  the outer net's group the subnet place is in, when it is in one. In the
  subnet's own topology, which `get_state` addressed to the subnet returns,
  each port place carries `port: true`, as the port places of every net do
  in its own topology (§5.1). The
  outer topology lists no other place of the subnet, and an arc of the
  outer net names a port with `port` beside `place`. An input arc whose `does` is
  `"read"` and whose `place` is a subnet place, with no `port` (since 2026-12-31),
  reads the whole subnet. It carries no `list_of`, and its `filter` may name
  the keys `quiescent` and `completed` (§13.1). A subnet is no token, so
  no list of a firing's tokens names it. A drawing ends the arc at the head of the
  subnet's box, where its name is. A port is named so:

  ```json Topology
  {"places": [{"name": "Door", "type_name": "Hero", "serializable": false},
              {"name": "Level 3", "type_name": "Level", "subnet": true,
               "ports": [{"name": "Lobby", "type_name": "Hero", "serializable": false},
                         {"name": "Exit Hall", "type_name": "Hero", "serializable": false}],
               "autonomous": true}],
   "transitions": [{"name": "Enter", "detail": {"function_name": "move", "signature": "(hero: Hero) -> PassOn[Hero]"},
                    "runs": "thread", "waits_for_launch": false, "real_time_limit": 300.0, "auto_concurrency": 1,
                    "per_thread": 1, "priority": 0.0, "tries": 1, "switched_off_when_failed": false}],
   "arcs": [{"name": "hero", "place": "Door", "transition": "Enter", "direction": "in", "does": "take"},
            {"name": "hero", "place": "Level 3", "port": "Lobby", "transition": "Enter", "direction": "out",
             "count": {"as_many_as": "hero"}, "passes_on": "hero"}],
   "tie_break": "first_declared"}
  ```

- **References.** Wherever the outer net names a port, `port` stands beside
  `place`, which names the subnet place: in an arc, in an entry of
  `launched.tokens`, `landed.produced` and `failed.put_back`, in an entry of
  the log's `consumed` and `produced` (§8), in `added`,
  `removed`, `mutated` and `hidden`, in `get_place_tokens` and its result,
  in `inject`, and in a match of `query`. A net
  names its own places by their names alone, its port places included, so
  the subnet tells a change of `Lobby` with `"place": "Lobby"` and logs it
  so. `get_place_tokens` or `inject` that names a subnet place
  without a `port` is `invalid_params`; a `port` that its subnet place does
  not have, or a `port` beside a place that is not a subnet place, is
  `unknown_place`.
- **State.** In the outer net's `get_state`, a subnet place's entry in
  `marking.places` is `{subnet, ports}`. `subnet` is
  `{nested_id, path, template?, marking_stamp, count}`, the fields of a token's `nets[]`
  entry (§12.2) apart from `name`, where `count` is the number of tokens in
  the subnet's places, its ports included; tokens in a subnet of the subnet
  are counted in that subnet's own entry. `ports` maps each port's name to
  its `count`, `tokens` and, under a filter, `matching`, as `marking.places`
  gives them for a place (§5.3), capped by the same `token_limit`, or to its
  level where it is a quantitative place. The entry
  has no `count` or `tokens` of its own, since the place holds no tokens.
  Its `count` and `marking_stamp` are readings, as those of `nets[]` are (§4); the ports' counts
  and tokens are stamped with the outer net, by the rule on stamps below.

  ```json Marking
  {"places": {
    "Door": {"count": 1, "tokens": [{"id": "11", "label": "Hero(name='Ada')"}]},
    "Level 3": {"subnet": {"nested_id": "5", "path": [{"place": "Level 3"}], "template": "Level", "marking_stamp": 7, "count": 2},
                "ports": {"Lobby": {"count": 1, "tokens": [{"id": "3", "label": "Hero(name='Bram')"}]},
                          "Exit Hall": {"count": 0, "tokens": []}}}}}
  ```

- **Requests.** `get_place_tokens` and `inject` name a port with `port`
  beside `place` on the outer net, or address the subnet (`path` or
  `nested_id`) and name the place alone: `get_place_tokens {place: "Level
  3", port: "Lobby"}` and `get_place_tokens {place: "Lobby", path:
  [{"place": "Level 3"}]}` read the same tokens, and each is answered with
  the stamp of the net it addressed. An `inject` by the pair is answered
  with the outer net's stamp and the id the subnet minted for the token,
  which is an id of the subnet: the token is read through the subnet, as
  `get_token` below says, and a `get_token` on the outer net with that id
  answers `unknown_token`, or the outer net's own token of that id when it
  has one. On the outer net, `query` and
  `distinct` cover the ports with the places, a subnet place's ports at its
  position in their `ports` order, and a match in a port is `{place, port,
  token, json?}`. In the `places` of `query`, `set_filter` and `distinct`
  (§13.3), an entry names a port as `{"place": "Level 3", "port": "Lobby"}`;
  a subnet place named alone selects no tokens, since it holds none, and a
  `prefix` is tested against a port's own name. `get_token` names a
  token by its id alone, and a port place's tokens carry their subnet's ids,
  which may equal ids of the outer net's own tokens, so the token of a port
  is read through its subnet: `get_token {id: "3", path: [{"place": "Level
  3"}]}`.
- **Filters** apply per net, as everywhere: a port place is filtered in its
  subnet. The connection filter (§13.4) that projects a port place's tokens
  is its subnet's, set by `set_filter` addressed to the subnet, in the reads
  and notifications of both nets; the outer net's connection filter projects
  the outer net's own places. A `query` on the outer net without a `filter`,
  `places` or `prefix` therefore uses, for a port, the subnet's connection
  filter. A `query` given any of them applies those alone to every place it
  covers, ports included. `distinct` reads every token of the places and
  ports it covers, whatever connection filter the net or its subnets have
  (§13.3).
- **One place, two views.** A port place's tokens appear in the states of
  both nets, with the same ids, minted by the subnet. A change of the place
  is told once, by the net through which it was made: an outer firing, or an
  `inject` or other change made through the outer net, is told by the outer
  net, naming the pair; an inner firing, or a change made through the
  subnet, is told by the subnet, naming the place alone, in a `nested`
  wrapper (§12.4). A reader that shows both nets applies a change told by
  either to both. A failed outer firing puts back what it took from a port
  place as from any place (§7.1), and its `failed` names the
  pair; a failed inner firing is told as any inner failure is. After a
  change of a port place the runtime compares the
  transitions of both nets with the last it sent for each, and sends an
  `enabled` for each net where one differs, the outer net's first (§12.4).
- **Stamps.** A port place is in the markings of two nets, so a change of
  it raises the `marking_stamp` of each by exactly one, and the one
  notification that tells it carries both new values:
  - Told by the outer net (its `reserved`, `launched`, `landed`, `failed`,
    `function_returned`, `added`, `removed`, `mutated` or `hidden`, in a
    `nested` wrapper when the outer net is itself an inner net), the notification
    carries the outer net's new stamp as `marking_stamp`, as always, and
    `subnet_marking_stamps`: an object that maps the name of each subnet
    place whose port places the change touched to its subnet's new stamp.
  - Told by the subnet (the same notifications, in a `nested` wrapper), the
    `event` carries the subnet's new stamp as `marking_stamp` and
    `outer_marking_stamp`, the outer net's new stamp. When the outer
    net is the loaded net, the wrapper's `marking_stamp` is the same new
    value; deeper down the wrapper carries the loaded net's stamp
    unchanged, since the loaded net does not see the place.

  Each field is present only on a notification that changed a port place
  the field covers, and one notification may carry both: an inner firing
  whose launch takes from a port of its own net and from a port of a subnet
  of its own, or whose landing puts into both. A notification changes a
  port place when what it tells took a token from the place or put one into
  it: a `reserved` or `launched` that took one from it, a `landed` that put
  one into it, a `failed`, which puts back what it took, and an `added`,
  `removed` or `mutated` of a token there or the `hidden` that stands in for
  one, those a connection's filter sends when a token comes into or goes out
  of view included (§13.4). Room counts as a token does (since 2026-12-12): a
  `reserved` or `launched` that reserves room at a port with a capacity, and
  the `landed` or `failed` that frees it, change the port place. So does a
  change of who holds a token there (since 2026-12-13): a firing that reads
  one, a survey arc's included, changes the port at its `reserved` or
  `launched`, at the launch of its reservation, and at its `landed` or
  `failed`; a function abandoned keeps what it read or took and put back
  there until its `function_returned`, which changes the port in its stead.
  An arc that touched no token there, a survey or reset arc on an empty port,
  changes nothing: what happened counts, not the tokens a notification
  lists, under a filter too. Each net moves by one per notification,
  however many tokens of its ports the change touched. The stamp on a read of
  either net covers every change of the port place told up to that stamp.
  A reader that follows both nets moves each stamp it holds to the value
  given for that net and sees no stamp skipped in either. Neither field
  carries a nested id; both name nets from the net that tells the change. A
  subnet in `subnet_marking_stamps` is named by its subnet place in that
  net, so its path is the telling net's path (the `nested` wrapper's, or
  `[]` for the loaded net) with `{"place": name}` added, and its nested id
  is that place's `subnet.nested_id` in the telling net's marking;
  `outer_marking_stamp` is the stamp of the net whose path is the
  wrapper's path without its last step (stated since 2026-11-22). A reader
  that follows one of the two nets and not the other sees a change told by the
  other as a gap in its own stamp (§4), the next value it meets being more
  than one beyond the one it holds, and refetches, as at any gap.

  For example, the loaded net `world` is at stamp 42 and holds the subnet
  place `Level 3`, whose subnet, nested id `"5"`, is at stamp 7. `Enter`
  takes a hero from `Door` and puts it into the port place `Lobby`; then the
  subnet's `Walk In` takes it from `Lobby` into `Arena`. Both runners
  write these four lines, shown here as one array, with the `enabled`
  lines left out:

  ```json notification
  [
    {"method": "launched", "params": {"firing": 3, "transition": "Enter",
                                      "launched_at": "2026-12-08T10:00:04.000Z",
                                      "tokens": [{"arc": "hero", "place": "Door", "id": "11", "does": "take"}],
                                      "marking_stamp": 43, "running": false, "running_stamp": 2}},
    {"method": "landed", "params": {"firing": 3, "transition": "Enter",
                                    "produced": [{"arc": "hero", "place": "Level 3", "port": "Lobby", "id": "4", "label": "Hero(name='Ada')"}],
                                    "duration_ms": 0.2, "subnet_marking_stamps": {"Level 3": 8},
                                    "marking_stamp": 44, "running": false, "running_stamp": 2}},
    {"method": "nested", "params": {
      "path": [{"place": "Level 3"}], "nested_id": "5",
      "event": {"method": "launched", "params": {"firing": 2, "transition": "Walk In",
                                                 "launched_at": "2026-12-08T10:00:05.000Z",
                                                 "tokens": [{"arc": "hero", "place": "Lobby", "id": "4", "does": "take"}],
                                                 "outer_marking_stamp": 45,
                                                 "marking_stamp": 9, "running": false, "running_stamp": 2}},
      "marking_stamp": 45, "running": false, "running_stamp": 2}},
    {"method": "nested", "params": {
      "path": [{"place": "Level 3"}], "nested_id": "5",
      "event": {"method": "landed", "params": {"firing": 2, "transition": "Walk In",
                                               "produced": [{"arc": "hero", "place": "Arena", "id": "4", "label": "Hero(name='Ada')"}],
                                               "duration_ms": 0.1, "marking_stamp": 10, "running": false, "running_stamp": 2}},
      "marking_stamp": 45, "running": false, "running_stamp": 2}}
  ]
  ```

  `world` goes 43, 44, 45 and the subnet 8, 9, 10, each without a skip. The
  `landed` of `Enter` raised both, `world`'s told as its
  `marking_stamp` and the subnet's in `subnet_marking_stamps`; the
  `launched` of `Walk In` raised both, the subnet's told as its
  `marking_stamp` and `world`'s as `outer_marking_stamp` and on the
  wrapper; the `landed` of `Walk In` touched no port, so `world` stays
  at 45. A reader that follows `world` alone and skips `nested` next meets
  `world` at 46, sees the gap, and refetches.
- **Reads, events and steps** keep their shape. An event in a subnet arrives
  as `nested` with the subnet's path, `[{"place": "Level 3"}]`, and its
  nested id. A `fire` whose firing was inside a subnet names it with that
  `path` and `nested_id`. A subnet's `enabled` baseline is taken when the runtime
  first knows of it: at `load` and at `reset` for a subnet of the loaded
  net, and with its token's net for a subnet inside one (§12.3). While an
  outer firing that touches one of the subnet's port places is in flight,
  the subnet takes no turn (§12.3); a read of it is answered at once.
- **Ports on a net a token carries** (since 2026-11-23). A net that a token
  carries may mark places as ports too, and its own topology shows them
  (§5.1). No arc of the net around it names one, since the net arrives in a
  token as the net runs: a transition function that takes the token reaches
  into its net, and the arc declares the places the function changes, and
  what it puts and removes there, in `reaches` (§5.1). A place there with a capacity has room
  reserved for an entry's most less the least it removes as the token is
  taken, told in `room_reserved` by the net's `nested_id` (§5.2) and on the
  net's own stream by `held`, with the place's new `coming` (§12.3); a full
  place whose entry puts 1 and removes 1 needs none. A token whose net holds
  fewer tokens there than an entry removes at the least, a token a firing of
  that net reserved or reads not counted, is passed over as its filter would,
  with no `held_back`.
  Neither runner checks that the net has the ports an arc names, when the
  net is built or when the arc fires, so a name the net does not have goes
  unnoticed until the function writes there, which is refused as it is made
  and fails the firing. Which places of the net a transition function may write is the
  rule on encapsulated nets, below; within it, a function that holds an
  encapsulated net writes only the ports its arc names in `reaches`, in the
  Python library since 2026-11-27 and in the Rust library since 2026-11-28,
  and one that holds an exposed net only the places its arc names, since
  stage 4 (§5.1).
- **Encapsulated nets** (since 2026-11-23). A net whose definition marks at least
  one place as a port, whether it is a subnet, a net a token carries or the
  loaded net, is **encapsulated** unless its definition declares it exposed (`exposed?`,
  §5.1); since 2026-11-27 in the Python library and 2026-11-28 in the Rust
  one, so is every net that does not declare itself exposed, whether or not it marks a port (stage two,
  below). **Outside** a net are a transition function, guard or key function
  of a transition of the net around it, by any arc; the host's program and
  its drivers; and the runner's requests. **Inside** it are its own
  transitions' functions, guards and keys, the controls it declares (`press`, §6.6), the tokens its
  definition starts it with, and the runtime's own moves: a firing's inputs
  and outputs, the tokens a failed firing puts back and a deep step's inner firings.
  Since 2026-11-27 in the Python library and 2026-11-28 in the Rust one,
  the host's program, its drivers and the runner's requests are outside
  every net around the net they write as well, so an encapsulated net keeps them
  out of the nets inside it (below, the nets inside an encapsulated net); a
  transition function is outside the nets it holds as before.
  From outside an encapsulated net:
  - **Tokens** are put, taken, removed or replaced only at its ports. A
    transition function that writes to another of its places fails its firing, an
    ordinary failure told as `failed` with the error (§7.1): the tokens it
    took go back, and nothing it wrote into a net it took lands (below). So
    does one that puts there a token not of the place's type, or whose key
    cannot be read (§13.1), refused as it is made and failing its try, of
    `kind` `"transition_function"`, whatever the function makes of the refusal
    (since 2026-12-24). A call of the host's program is refused with an error. The runner's `inject`, at the top level or by `path` or
    `nested_id`, answers `encapsulated_net` and adds nothing (§6.4). The outer
    net's own arcs on a subnet's ports are inside it, and land as before.
    Since 2026-11-27 the Python library, and since 2026-11-28 the Rust
    library, hold a function that holds an encapsulated net to the ports its
    arc names in `reaches` (§5.1). A function writes only in the net its own
    token carries
    (since 2026-12-05 in both): a write at any place of a net inside that one,
    a subnet or a net a token there carries, at any depth and by any route, is
    refused whatever its arc names and whether or not the nets on the way are
    exposed (Python's `deeper`, Rust's `Deeper`), naming the inner net and its
    place. What goes deeper is put at a place of the carried net and moved on
    by a transition of that net.
  - **A port pair** names a place of the net around the subnet place, so a
    write at `{place, port}` is judged by that net's rule first, then by the
    subnet's at the port. An encapsulated net refuses it from outside, since a port
    of a subnet place is never one of its own ports; an exposed one lets it
    land, the subnet's port allowing it. The outputs of the net's own
    firings into the port are inside it, and land. Addressed to the subnet by `path` or
    `nested_id` instead, a write is judged by the subnet's rule, and from
    the host's program or the runner it landed at the subnet's port even
    when the net around was encapsulated; since 2026-11-27 in the Python library
    and 2026-11-28 in the Rust one, an encapsulated net refuses that too (below,
    the nets inside an encapsulated net), so from outside an encapsulated net a token
    comes into a subnet's port only by a transition of the encapsulated net. When
    every net around the subnet is declared exposed, both ways land, the
    subnet's port allowing it.
  - **Knobs and firing by name** (setting a parameter, a transition's switch
    or whether a place's nets are autonomous, and firing a
    transition by name) stay with the program, its drivers and the runner,
    on every net. A transition function of the net around a net that marks
    a port is refused them while it holds the net, whether the net is
    encapsulated or declared exposed: `exposed` exposes the places, not the
    knobs. Since 2026-11-27 in the Python library and 2026-11-28 in the Rust
    one (stage two, below), such a function is refused them on every net it
    holds, a net that marks no port included.
  - **A net a firing took or read with its token** (since 2026-12-05 in the
    Python library, stage two's step 6 in both). The transition function is
    handed a copy of the token that shares its nets. One that took it writes
    in that net,
    and in no net inside it: at the places its arc reaches, ports of an
    encapsulated net or any place of an exposed one, each put and removal
    checked as it is made and landing
    with the firing, in order and all or nothing with its outputs: the
    function does not see its own writes, a failed firing leaves the net as it was,
    and the inner net's `added` and `removed` come with the landing. A token
    the firing took is moved into such a port by passing it on there, and
    takes an id of that net. One that only read the token reads the net
    and writes nothing there. Neither fires nor steps the net, nor a net
    inside it: a carried net fires on its own turn. A changed carrier is a
    new token, which carries the net on under a new id; a net lands in at
    most one token per firing, never one resting in a place. Reading, and
    a step by the program, stay allowed.
  - **Whole-state acts**, loading or importing a marking, restoring,
    duplicating, resetting and saving, stay allowed for the program and for the
    runner's `load` and `reset`: they replace the state as a whole and are
    how a save is loaded. Since 2026-11-27 the Python library, and since
    2026-11-28 the Rust library, refuse a transition function the loading of a marking or a
    saved form into a net it holds, or into a net inside one, since that
    writes every place, the ports its arc does not name among them.
  - A transition function that builds a new net and puts it in place of a token's net has
    made a new net, and the tokens that net's definition starts it with are
    inside it.
  - **Guards and keys change no net.** Since 2026-11-27 the Python library
    refuses the functions a net is given to decide what fires and when
    (`rules/nets-and-tokens.md` 13) every change to every net: tokens,
    parameters and the loading of a marking, on the net the function belongs
    to or any other, encapsulated or exposed, at a port or not. They decide what
    fires, between the runtime binding a firing and making it, and a net's
    drawing shows them changing nothing. A placement function, which runs with
    the transition function, is refused the same, and reading a net too
    (`rules/in-python.md` 6). Nothing on the wire changes: such a
    guard is an error, as any guard that raises is (§5.2). The Rust library
    holds the same rule by its types, with no check at run time: a guard, a
    priority, a key function and a selector are handed what they read by
    shared reference, so they have nothing to change it with.

  An **exposed** net lets anyone outside write to any of its places, ports or
  not. `exposed` is the net's own: it does not expose the nets inside it, each of
  which keeps its own rule, a net two levels down included, however it is
  reached. Since 2026-11-27 in the Python library and 2026-11-28 in the
  Rust one, the reverse holds for the host's program and the runner: a
  encapsulated net shuts the nets inside it to them, exposed ones included (below). Each runtime enforces the rule in its
  library. The Rust core
  checks it in every method of a net that writes a token and marks each net
  a firing lends its transition function. The Python library checks it in its own
  functions, its runtime's commands and the runner; a place's tokens, a net's
  parameters and its switches are read-only to a program and a transition function alike, and a
  change made inside a token object where it lies is not caught.

  **Stage two** encapsulates every net that does not declare itself exposed, a net
  that marks no port included. Until 2026-11-27 this paragraph called it not
  yet built; that day the Python library built it, and the Rust library
  built it on 2026-11-28. A net whose places a transition function or the program writes from
  outside marks them as ports, starts with its tokens in its definition, or
  declares itself exposed; a net that does none of these takes nothing from
  outside, the loaded net included, so an `inject` into it answers
  `encapsulated_net` (§6.4). A transition function that sets the parameters of a net it holds is
  refused on every net, since `exposed` exposes the places, not the knobs: such
  a net gives that setting to a transition of its own, or leaves it to the
  program.

  **The nets inside an encapsulated net** (since 2026-11-27 in the Python library
  and 2026-11-28 in the Rust one). An encapsulated net shields the nets
  inside it from the host's program, its drivers and the runner: a token
  put, taken or replaced by any of them, with no transition function
  running, at a place of a net inside an encapsulated net, a subnet of it or a net
  one of its tokens carries, at any depth, is refused, at a port as at any
  other place and however the net is addressed. The runner answers such an
  `inject`, by `path` or `nested_id`, with `encapsulated_net` and adds nothing
  (§6.4). Such a write lands only when every net around the net it writes,
  from the loaded net down, is declared exposed, and the net's own rule lets
  it land: at its ports when it is encapsulated, anywhere when it is exposed. So the
  drawing of an encapsulated net shows every way a token comes into it from
  outside, the nets inside it included: a token reaches a subnet's port, or
  a port of a net a token carries, by a transition the encapsulated net draws. An
  author who wants the program or the runner to write such a port declares
  every net around it exposed, or gives the outer net a port and a transition
  that carries the token in. A transition function that holds a net is held
  there as before, to its arc's `reaches`, and writes in no net inside it
  (above). Anywhere else it is outside as the program is: it is refused at a
  net no arc handed it that is inside an encapsulated net. It changes no net
  of the tree its net is in but a net carried by a token its firing took
  (Python refuses it; the Rust library cannot express it). Not affected are the runtime's own moves, a firing's outputs into
  a subnet's port among them, the runner's `load` and `reset`, which act
  on the loaded net as a whole, and a control's `press`, which acts on the
  loaded net from inside it (§6.6). A host's program that loads a marking
  or a saved form into a net inside an encapsulated net is refused as for a put,
  since the load writes every place of that net; it loads the net around
  as a whole. No field or code is new, so the shield did not change the
  version (§10).

## 13. Keys, queries and filters

A token may carry *keys*: named values a place derives from each token's value,
by a field or a function the net author declares. Keys are what a filter
compares, what a viewer filters by, and what a host projects with when it
serves one net to several clients that each see their own subset. Both runners
implement this section.

### 13.1 Keys on the wire

- `topology.places[].keys` lists the keys a place derives, in declaration
  order, each `{name, kind, optional?}`, such as `{"name": "years", "kind":
  "whole"}`; it is absent for a place that declares none. The kinds are
  `"string"`, `"whole"` (an integer), `"boolean"` and `"real"` (a number with
  a fraction). `optional` is `true` on a key that may be absent, and written
  only then; any other key always has a value. Keys are in the topology,
  which is per built net, since `describe` lists nets before they are built.
- A token entry (§5.3) carries `keys: {name: value}` when its place declares
  keys and no `keys` field otherwise. A value is a JSON string, an integer, a
  boolean or a finite number with a fraction, of its key's kind; a key the
  token has no value for is left out. Keys are derived from the value:
  `added` and `mutated` carry `keys` under the same condition, as they
  stand after the change, and so does a `produced` entry (§7.1).
- A token's keys are worked out again as a net it carries changes, at any
  depth, once, as the change is whole: a request's, or a landing's or a
  turn's; or by the first read before that. Those of a token a firing holds
  are worked out as a state first shows them, and one that fails there is told
  as that firing ends. Where one cannot be, its function raising or answering
  a value not of its kind, not finite or that holds half a character, the
  change stands and the token rests without keys, a token entry carrying
  `keys: {}`, until a later change gives it lawful ones. A request whose change it was, an `inject`, a `press`, a
  `fire`, `step`, `launch` or `cancel` among them, has its notifications
  written as usual and is answered `key_failed` (§3), in place of its result
  or of the answer that would wait for its firings: `data` is `{key, place,
  token, path?, nested_id?}`, the key, its place, the token's id and, for a
  place of a net inside, that net (§12.1), of the innermost of the failed keys
  that answer or notification tells; `message` names it and each other. So is
  an answer that waits for its firings, once each has ended, where a key
  failed as one of them ended, whatever ended it, in a net the key's token
  carries; a request whose call only ended that firing has its own result or
  refusal. A running net stops on a key that fails as its turn or a landing
  changes such a net, launching nothing more, after the answers §6.3 puts
  first: `execution_stopped {reason: "key_failed", error_type, message,
  data}`, `data` the same object, `error_type` and `message` the key's
  error's, each other that failed named in `message` (§6.3). Where neither an
  answer nor a stop tells a key that failed, the notification `key_failed
  {data, error_type, message}` does, these three as the stop's, after the
  change's own lines: a landing in a net not running that no request waits
  for, before the next answer; a `reset` or a `load` that ends what is in
  flight, before its `reloaded`; a request answered with an error of its own;
  and, with `running: true`, a run stopped, reason `transition_failed`, by a
  firing that failed in the same call or by its turn's choice, before the
  `execution_stopped`.

- **The library's keys, `quiescent` and `completed`** (since 2026-12-30 and
  2026-12-31). Every place that holds nets has both, and the runtime works them
  out. `quiescent` is true or false: true when no
  transition is enabled and no firing is reserved, in flight or between tries,
  and no abandoned function still running, in every net the token carries, at
  any depth. Enabled transitions do not count in a driven net
  or in any net inside it. This is judged from the token's own place and the
  places deeper down, and a driven place further out changes nothing. Where a guard, a filter or
  a binding function fails as this is worked out and its answer is needed, the
  key is false and nothing fails (`failure_inside`, §5.2).
  `completed` goes by the completion criteria of the token's nets (§5.1): true
  when every net that declares some meets them all, false when one does not, and
  absent when none declares any (`no_completion_criteria`, §5.2). A least is met
  by what is present in the place alone. A most counts what is present, what
  firings under way took from there and the most that they may still put there.
  With a filter it counts, of what is present or taken, the tokens that the filter
  accepts, and what a firing may put as if the filter accepted that: so what the
  firing took makes up for it only as far as the filter accepts it. A token that a
  firing passes back unchanged counts as that token does. A filter that fails is
  told as above. What follows holds for each of the two.
  - A filter, a `query` and `distinct` may name it at any place that holds
    nets.
  - A net's state shows it where an arc of that net has a filter that names it,
    and nowhere else: in the topology's `keys`, after those the place declares,
    `{"name": "quiescent", "kind": "boolean"}`, then
    `{"name": "completed", "kind": "boolean", "optional": true}`, and in the `keys` of each token
    entry of that place, the tokens a firing took among them. A port shows it
    in the state of the net whose own arc has the filter.
  - No line tells that it has turned: the key is as it stands when a line or an
    answer that carries it is written, and a reader that wants it after a net
    inside has changed reads the state again.
  - A net is refused at its build where a place that holds nets declares a key
    of this name, and where the guard `same_key` pairs an arc by it.

### 13.2 Filters

A filter is a function with its arguments, one object naming its `"function"`:

```json filter
{"function": "greater_than", "key": "weight", "value": 20.0}
{"function": "greater_than", "key": "weight", "parameter": "limit"}
{"function": "one_of", "key": "zone", "values": [7, 9]}
{"function": "all_of", "filters": [{"function": "present", "key": "courier"}, {"function": "at_most", "key": "weight", "parameter": "limit"}]}
{"function": "two_heaviest", "over": "all"}
{"function": "even_zone"}
```

The standard filters, which every runner has:

| `function` | members | accepts a token |
|---|---|---|
| `equal`, `not_equal`, `less_than`, `at_most`, `greater_than`, `at_least` | `key`, and `value` or `parameter` | whose `key` compares so with the fixed `value`, or with the net parameter named `parameter` as it stands |
| `one_of` | `key`, `values` (one or more) | whose `key` equals one of `values` |
| `all_of` | `filters` (one or more) | that every one of `filters` accepts |
| `absent`, `present` | `key` | that has no value, or has one, for `key` |
| `nothing_in_flight_inside` (since 2026-12-29) | none | none of whose nets has a firing in flight, at any depth; one reserved or between tries is not counted |

- Values compare by JSON type and value, `1` neither `"1"` nor `true`, a
  whole number standing for a number with a fraction; strings compare by
  code point. A missing key, and a value of another kind than the one it is
  compared with, is equal to nothing and has no order: `not_equal` accepts
  the token, `equal`, `one_of` and the four order comparisons reject it.
  `absent` and `present` may name a key that always has a value.
- `nothing_in_flight_inside` is an arc's alone, at a place that holds nets,
  joined with others by `all_of` or not: its transition waits for the work
  inside a token to end, which `waiting_for_work_inside` tells (§5.2). In a
  query (§13.3) and a connection's filter (§13.4) it is `invalid_params`. A
  drawing writes `nothing in flight inside` at the arc.
- Any other `function` is a designer's filter, which the net's author
  supplies and the wire knows by its name alone. It is handed one token and
  answers yes or no; with `"over": "all"` it is a filter over all, handed the
  tokens free to its arc, oldest first, and returns the ones to use, the
  arc's `at_least` counting those. A filter over all is only on an arc that
  takes or reads `"all"`, and never inside `all_of`.
- `value` and `parameter` never appear together. A member given as `null` is
  absent. A reader refuses a filter with no `function`, and one whose members
  do not fit its function; a designer's has none but `over`.
- A runtime refuses, when the net is built, a standard filter on an arc that
  names a key the arc's place does not declare; that asks whether a key
  that is a number with a fraction is equal (`equal`, `not_equal`, `one_of`);
  that asks for an order of a key that is true or false;
  that compares a key with a fixed value of another kind; or that names a
  parameter the net does not have, or one whose value as the net is built is
  of another kind; and `nothing_in_flight_inside` at a place that holds no
  nets.

### 13.3 Queries

| method | params | result |
|---|---|---|
| `query` | `{filter?, places?, prefix?, token_limit?, path?, nested_id?}` | `{marking_stamp, count, matches: [{place, port?, token, json?}]}` |
| `distinct` | `{key, places?, path?, nested_id?}` | `{marking_stamp, key, values: [value]}` |

- `query` returns the tokens `filter` accepts, all of them without one,
  within the places `places` names and those whose name begins with
  `prefix`, each when given. With none of the three it applies the
  connection's filter of §13.4, if one is set, and with any of them it
  applies them alone. A `places` entry is a place's name, or `{"place",
  "port"}` for a port place of one of the net's subnet places, whose own
  name `prefix` is tested against (§12.7); other keys of that object are
  ignored (§2), an entry of any other shape is `invalid_params`, and a place
  the net does not have is `unknown_place`. A quantitative place holds no
  tokens: one that `places` names is refused `quantitative_place`, here, in
  `distinct` and `set_filter`, and as the `place` of `get_place_tokens`, and
  a request that names none passes it by.
- Matches come in place order then token order, each `{place, port?, token,
  json?}`: `token` a full token entry (§5.3, keys included), `json` the
  token's JSON value where its place is `serializable`, and `port` present
  for a match in a port place, which the outer net's `query` covers at its
  subnet place's position (§12.7). `count` is the number of matches and
  `matches` holds the first `token_limit` of them (default 200, clamped to
  1..1000, as `get_state`). It reflects the marking at `marking_stamp` and
  is answered while a firing is in flight exactly when `get_state` is (§6.3).
- A place that does not declare a key the filter names contributes nothing,
  whichever standard filter names it, and a key no place declares matches
  nothing without an error. A query takes the standard filters only: a filter
  with no `function`, any other function, members that do not fit, and a filter a
  place it covers, declaring the keys it names, could not be given at build
  (§13.2) are `invalid_params`.
- `distinct` returns the distinct values of `key` over the tokens of the
  net, or of `places`, in order of first appearance in place order then
  token order; a token with no value for the key adds none, and a key no
  place declares gives `[]`. It reads every token, whatever filter the
  connection has (§13.4), by design: a viewer offers every value to filter
  by, those its current filter leaves out included.

### 13.4 A filter on the connection

| method | params | result |
|---|---|---|
| `set_filter` | `{filter?, places?, prefix?, path?, nested_id?}` | `{marking_stamp}` |

A client may want to be sent only some of a net's tokens, such as those of
one character's view. `set_filter` sets, for this connection and the net it
names, the `filter`, `places` and `prefix` every later read and notification
of that net is projected through, `distinct` and `get_log` excepted (§13.3,
§8), read and refused as a query's are; `set_filter` with none of them
clears it. A connection's filter is a view
the client chooses for itself, to be sent less, and not access control: any
client may set, change or clear its own, and what a filter leaves out can
still be learned by other requests, such as `distinct`, `get_log` or a
`query` given a filter of its own. A host that must keep some tokens from
some clients enforces that itself, in front of the net process, and cannot
rely on a filter. A net process has one connection, so one filter per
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
- While a parameter it names holds a value that cannot be compared with a
  place's key, given since the filter was set, it lets no token of that place
  through, `not_equal` too, until the value can be compared again. No set of a
  parameter is refused for a connection's filter (since 2026-12-29).
- `added`, `removed` and `mutated` are sent for matching tokens only. For a
  token the filter hides the connection receives instead
  `hidden {kind, place}` (§7.1), a state notification that moves the
  stamp as the hidden one would have and names the place and what
  happened, so counts can be kept while nothing of the token is told. A
  token that comes to match is reported as `added` and one that stops
  matching as `removed`, although the token did not move: by a caller's
  replace of it (in place of its `mutated`), or by a
  change of a net parameter a filter names, which is followed by an
  `added` or `removed` for each token it brings into or out of view (after
  its `param_changed`). A firing that takes a token in view and puts back
  a new one out of view, or the other way round, names only the one in
  view (below). `count` in a read is the truth whenever a client doubts its
  own tally.
- A filter may name `quiescent` and `completed` (§13.1). A token that comes to match, or stops
  matching, because such a key alone has turned is told by no `added` and no
  `removed`; each read lists the tokens that match as it is answered.
- `launched.tokens`, `landed.produced`, `failed.put_back` and the `tokens`
  of an `in_flight` entry (§5.2) list only the tokens the filter keeps (a
  `failed` lists what its `launched` listed of the tokens it put back); a
  notification is sent even when a list comes out empty, since it moves the
  stamp.
- `get_log` returns the same entries as with no filter set: the log is the
  net's own record, and its entries name every token a firing consumed or
  produced, those the filter hides included, in both runners.
- A filter covers the one net it is set on, and each inner net has its own
  (§12.3). A filter on the loaded net leaves the `nested` notifications of
  the nets its hidden tokens carry as they are: both runners send them
  whole, while a change of a hidden token itself comes as `hidden`.
- Ids and stamps are unchanged by a filter: a token has the same id on
  every connection, and the stamps a filtered connection sees are the net's.

### 13.5 Keyed arcs, guards and binding functions

An input arc with a `filter` is given tokens the filter accepts, oldest first
(§5.2), as many as it declares or, for `"all"`, every one, or those its filter over
all returns; an inhibitor arc counts only those. Its firing takes (or
reads) them and leaves every other token where it is, with its
id, so no `removed` or `added` is emitted for them. On the wire the arc
carries its `filter` as declared, a parameter named and not evaluated.
`launched.tokens` lists the tokens each arc took or read, each arc's
oldest first, whatever order a filter over all or a binding function
returned them in, and in a batch firing each time's so, in the order of
the times (§5.1). A designer's filter that raises, and a filter over all
that returns a token it was not handed or one token twice, is an error, as
a guard that raises is (§5.2).

A transition's **guard** is asked of each candidate binding (§5.2). It is
handed the tokens of the arcs it reads and the net's parameters it asks for,
never the net, and gives the same answer for the same inputs; how often it is
asked is not promised. On the wire (§5.1):

```json guard
{"function": "same_key", "arcs": [{"arc": "parcel", "key": "zone"}, {"arc": "van", "key": "zone"}]}
{"function": "all_of", "guards": [{"function": "same_key", "arcs": [{"arc": "parcel", "key": "zone"}, {"arc": "van", "key": "zone"}]}, {"function": "fits"}]}
{"function": "fits"}
```

- `same_key` pairs two input arcs by a key of each, compared as §13.2
  compares: a missing key never pairs, not even with another missing key. The
  arc declared later is looked up by the key of the earlier arc's token, so
  the pair chosen is the oldest token of the earlier arc that has a match,
  with its oldest match. A runtime refuses, when the net is built, a
  `same_key` that names an arc the transition does not have, an inhibitor arc,
  an arc that declares `list_of`, a 1 included, or a key its arc's place
  does not declare (on a batch transition it pairs an arc that takes with
  `list_of` 1 with another such arc, or with a read arc that declares none); keys of two kinds, or a key that is a number with a
  fraction; an arc paired on two arcs; and a chain, an
  arc paired on one arc and pairing another. Several arcs may be paired with
  one, and two keys may pair one couple through `all_of`.
- `all_of` joins one guard or more, all of which must pass; a `same_key`
  inside it still looks up, and the other guards are asked only of the pairs
  it gives.
- Any other `function` is a designer's guard, known by its name alone; the
  arcs and parameters it reads are not listed. A reader refuses a guard with
  no `function` and one whose members do not fit it: a designer's has none,
  `same_key` has `arcs` alone, two `{"arc", "key"}` objects, and `all_of`
  has `guards` alone.

A transition's **binding function** says what a firing takes before it
starts: the tokens of each input arc that takes that it decides, marked
`chosen_by` (§5.1), within the limits the arcs declare; the engine picks
the tokens of every other arc (`rules/enabling.md` 16 to 23); and each
amount that arcs name (§5.1). On the wire
(§5.1):

```json binding function
{"function": "as_much_as_fits", "arc": "parcels"}
{"function": "as_much_as_fits", "amount": "extent"}
{"function": "cut_to_limits", "binding_function": {"function": "heaviest_two"}}
{"function": "declaration_order", "arcs": ["a", "b"]}
{"function": "even_shares", "arcs": []}
{"function": "heaviest_two"}
```

| `function` | members | decides, among the free tokens, oldest first, within each arc's `at_least` and `at_most` |
|---|---|---|
| `as_much_as_fits` | `arc` or `amount` | one arc that takes all, or one amount its transition's arcs name (§5.1): the most that fits |
| `declaration_order` | `arcs` | the arcs that take all it names, every one for `[]`: in declared order, each as much as fits, leaving each later one its least |
| `even_shares` | `arcs` | the same: each its least, then one token more each in turn while one fits |
| `cut_to_limits` | `binding_function` | what the designer's function it holds decides, of whose answer it keeps the first tokens up to each arc's `at_most`, an amount cut to the smallest `at_most` of its arcs |

- Any other `function` is a designer's, known by its name alone; what it
  reads is not listed. One that raises, or answers what it may not, is an
  error, as a guard that raises is (`binding_failed`, §5.2).
- A reader refuses a binding function with no `function` and one whose
  members do not fit it: a designer's has none, `as_much_as_fits` has `arc`
  or `amount` alone, a `least` or `most` of its own being refused, since the arc carries
  its limits (§5.1), `cut_to_limits` a designer's `binding_function` alone,
  and the other two `arcs` alone, a list of names.
