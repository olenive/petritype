# The protocol runner and the library changes behind it

`python -m petritype.runner` serves the nets a module declares with `@petri_net`
over the net protocol, newline-delimited JSON on stdin and stdout, so that any host
or viewer can run a Python net by spawning a process. The protocol itself is
[`PROTOCOL.md`](PROTOCOL.md)
(<https://github.com/olenive/petritype/blob/main/PROTOCOL.md>); the runner speaks
version 4 and replays the shared transcripts of §11. What changed
in each release is in `CHANGELOG.md`.

This note says where the runner lives in the code and records the decisions behind
it, and behind the library changes it needed, whose reasons the code does not hold.
House conventions apply: namespace classes of functions, passive dataclasses and
pydantic models for state, flat `tests/test_*.py`.

## Where to look

- `petritype/runner/protocol.py`: the wire shapes as pydantic models.
- `petritype/runner/registry.py`: entries from `@petri_net` factories, `describe`,
  load parameters, the version 0 `load` form.
- `petritype/runner/translate.py`: type names, labels and colours, JSON forms, transition
  detail, topology, filters, paths, controls.
- `petritype/runner/owner.py`: the state machine. Its module docstring covers nested
  nets, subnet places and the reads while a firing is in flight.
- `petritype/runner/process.py`: the command line, the stdout guard, the threads and
  exit, with the start-up order and its reasons in the module docstring.
- Tests: `tests/test_runner_*.py`; the shared transcripts `tests/protocol/*.json` over
  the conformance nets in `tests/protocol_nets/`, replayed by
  `tests/test_protocol_transcripts.py` (through `Owner` and over pipes) and recorded
  with `tests/record_transcript.py`.
- What the runner needs of the library: token ids (`TokenIds`) and events
  (`petritype/core/events.py`), below.

## Decisions

### The net-process protocol lives in the library

The NDJSON protocol that petritype-server's `worker/net_runner.py` spoke became this
optional module, which petritype-server imports instead of owning a copy. Why: any
viewer can then host a Python net by spawning a process, with no server (the Bevy
visualiser was the first; a test harness or a notebook can be next), and the protocol
stops being defined by one consumer's code. Translation for version 0 clients lives in
petritype-server's worker, so the library never carries the old shapes; the runner
still accepts the version 0 `load {module, function, factory_params}` form.

### Token ids and events

`Net` gives every token a monotonic integer id when it enters a place and,
with `record_events=True`, reports per firing which ids were consumed from which places
and which were produced into which, matching the Rust crate's `TokenId` and `Event`.
Why in the library: one source of truth. The server used to diff `id(token)` before and
after each step, but a memory address is reused once a token is freed, two equal small
integers share one address, and a diff cannot tell a token that moved from one consumed
and one produced. The engine knows exactly what it took and what it put.

- The ids sit in a private list beside the place's tokens, which a program reads as a
  `ReadOnlyTokens` and changes only through the library, so the two stay in step.
- `record_events` is off by default, so a program that never drains does not grow a
  list for ever; the runner turns it on. A net that keeps no record and has no
  observer makes no event at all, so the runner's record is what
  keeps its nets observed, and until stage 8's `subscribe` every connection hears
  every event.
- The engine records both moments of a firing, `Launched` as it takes the tokens and
  `Landed` or `Failed` as it ends, each with the firing's id, counted per net, and names
  each landing in the net's `last_landed`. The runner tells exactly
  that, `launched` then `landed` or `failed`, and `progress.last_landed`, and predicts
  nothing: one piece hid the time the transition function ran, and a prediction could
  differ from what the engine took.
- `Switched` and `ParamChanged` come from the runtime's command application, which
  changes the net's own switches, its one set, and its parameters.

### Layout leaves the net process

The runner sends topology and optional position hints, never coordinates it computed,
and grandalf is a dependency of neither the library nor the runner. Why: every runner in
every language would otherwise have to ship a layout, and the viewers have their own.

### "Enabled" for can-fire-now, "switched on" for the switch

"Enabled" is the literature's word for a transition whose conditions hold
(`NetCheck.transition_is_enabled`), its enabling degree how many more firings it
could start (`EnablingDegrees`), and "firable" an enabled one that nothing of higher
priority holds back (`Firable`); a transition's on/off switch is "switched
on" / "switched off" (`SwitchOn`, `SwitchOff`, `switched_on` on the wire). The same in
both libraries and the protocol. The owner chooses among the firable transitions that
can launch, and refuses a press of an outranked one `outranked`.

### The owner does no I/O

`Owner` turns each request, each transition function's return and each abandoned one's
into the lines to write. It reads the time only from the loaded net's clock, as the Rust
runner's owner does, so the whole protocol is tested by feeding it inputs, and the process
layer and the transcript harness drive it the same way. A started net with nothing to fire
waits for one of those inputs, and on a clock that moves for one timer at the next instant
something comes due; the heartbeat only tells the state.

### The owner launches through the library and lands on its own turn

It launches with `NetOperations.fire` naming a transition and `NetOperations.step`,
lands with `NetOperations.catch_up` and cancels at `reset` and `load` with
`NetOperations.cancel_in_flight`, so the net changes only inside its calls, as for any
program; for each firing it launches it hands the caller a wait that changes nothing,
and the caller hands the landing back. It takes four things from the library privately:
the net's choice with a turn inside a net within handed back in flight (`Launching.fire`
with `run_inside` off), since the public `fire` runs that firing within the call and
would hold every request meanwhile; a launch judged in the loaded net's tree
(`Launching.launch` with `within`), since the public `launch` on a net inside judges that
net's own tree alone, by its abandoned functions and its calls on threads; that wait
without the recheck of a kept answer (`Flights.until_returned`), since only a started
net on a clock that moves wakes for one, or for a due instant or its `until`, at the
owner's timer; and the nets with a firing in flight (`Flights.tree`), since a net a
firing took rests in no place, where no public walk reaches it.

### An abandoned function's return is an input

A firing that runs out of its limit, or is cancelled, while its function still runs on a
thread fails at once, and the function is abandoned. The owner hands the caller a
coroutine for each (`Outgoing.returning`), as it hands a launch, and is told the return
through `function_returned`, so it writes `function_returned` and launches again
without a thread or a clock of its own.

### Reads come from the live marking

A transition function is handed copies of what it takes or reads and the marking
changes only on the owner's turn, so every read is answered at once from the marking as
it stands, a read into a net a firing holds included: its writes land with the firing,
so that net is as it was at the launch, and its state names who holds it (PROTOCOL.md
§12.3).

### Strict decoding at the wire

Pydantic's lax mode would coerce `"9"` to `9` at the three wire boundaries (`inject`,
`set_param`, load parameters), so they validate in strict JSON mode, for the reason
given at `JsonForm.validate`.

### The process layer

The start-up order, the writer, the heartbeat and exit are in `process.py`'s docstring
with their reasons. One reason it does not give: the reader uses `os.read` on
descriptor 0 with its own line splitting, because a daemon thread holding `sys.stdin`'s
lock can make interpreter shutdown fatal.

### Conformance nets can be replayed

A conformance net is the example itself where the example is deterministic (`transit`,
`wildlife`, `shop`, `traffic-light`); `tests/protocol_nets/parcel_distribution.py` is the
Rust example, copied. Transcripts are recorded with `tests/record_transcript.py`, not
written by hand.

### Paths are structured, never text

Nothing in the runner builds or parses an address as text, so a place or a net may be
named with a `/` or a leading `#` and still be reached by path
(`tests/protocol/15_odd_names.json`). The library's path is a tuple of its `PathStep`s
and the wire's a list of steps; they stay two types because the wire keeps a token id as
a string (PROTOCOL.md §2).

### A topology keeps the fields it does not know

Every wire model reads a field it does not know as absent (PROTOCOL.md §2); the models
a topology is read into keep it and write it back with the rest (`protocol.Tolerant`).
The recorded transcripts guard what this runner writes there.

## Open / known gaps

- No signal handlers on Windows, and the descriptor redirect is untested there.
- `not_serializable` is covered by this library's own tests
  (`tests/test_runner_owner.py`) but not by the shared transcripts: that needs a second
  token type in a conformance net, since Python decides serializability per type.
