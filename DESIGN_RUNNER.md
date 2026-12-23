# The protocol runner

`python -m petritype.runner` serves the nets a module declares with `@petri_net` over
the net protocol, [`PROTOCOL.md`](PROTOCOL.md), so that any host or viewer can run a
Python net by spawning a process. It speaks version 4 and replays the shared
transcripts of §11. This note says where the runner lives and records the decisions
behind it whose reasons the code does not hold.

## Where to look

- `petritype/runner/protocol.py`: the wire shapes as pydantic models.
- `petritype/runner/registry.py`: entries from `@petri_net` factories, `describe`,
  load parameters, the version 0 `load` form.
- `petritype/runner/translate.py`: the library's values in the wire's shapes.
- `petritype/runner/owner.py`: the state machine, which does no I/O; its module
  docstring covers launching and landing, nested nets and subnet places.
- `petritype/runner/process.py`: the command line, the stdout guard, the threads and
  exit, with the start-up order and its reasons.
- Tests: `tests/test_runner_*.py`; the shared transcripts `tests/protocol/*.json` over
  the conformance nets in `tests/protocol_nets/`, replayed by
  `tests/test_protocol_transcripts.py` and recorded with `tests/record_transcript.py`.

## Decisions

- **The protocol lives in the library.** It began as petritype-server's
  `worker/net_runner.py`. As an optional module of the library, any viewer can host a
  Python net by spawning a process, with no server, and the protocol stops being
  defined by one consumer's code. Translation for version 0 clients stays in
  petritype-server's worker, so the library carries no old shapes; the runner still
  accepts the version 0 `load {module, function, factory_params}` form.
- **Token ids and events come from the engine.** The server used to diff `id(token)`
  before and after each step, but a memory address is reused once a token is freed,
  two equal small integers share one address, and a diff cannot tell a token that
  moved from one consumed and one produced; the engine knows what it took and what it
  put. The runner tells what the engine recorded, `launched` then `landed` or
  `failed`, and predicts nothing: a single message per firing hid the time its
  transition function ran, and a prediction could differ from what the engine took.
  `record_events` is off by default, so a program that never drains does not grow a
  list for ever; the runner turns it on.
- **Layout leaves the net process.** The runner sends topology and optional position
  hints, never coordinates: every runner in every language would otherwise ship a
  layout, and the viewers have their own.
- **"Enabled" is the literature's word**, for a transition whose conditions hold, and
  "switched on" and "switched off" name its switch, in both libraries and the
  protocol.
- **Private calls into the library.** The owner launches and lands through the
  library's calls, as any program does, and takes privately what the public
  interface does not give, above all: the net's
  choice with a turn inside a net within handed back in flight (`Launching.fire` with
  `run_inside` off), since the public `fire` runs that firing within the call and
  would hold every request meanwhile; a wait for something to land without the
  recheck of a kept answer (`Flights.until_returned(net, recheck=False)`), since the
  owner wakes for a recheck at its own timer; the nets of the tree with a firing in
  flight (`Flights.tree`), through whose firings it finds the nets a firing took,
  which rest in no place, where no public walk reaches them; the keys worked out again
  once for a whole request, with those that failed (`_KeptKeys.collected`); what a call
  changed itself, told apart from what it found to land (`_OwnChange`); and the words of
  a refusal with each net named as a request addresses it (`_Refusals`).
- **Reads come from the live marking.** A transition function is handed copies, and
  the marking changes only on the owner's turn, so every read is answered at once from
  the marking as it stands, a net a firing holds included: its writes land with the
  firing, so that net is as it was at the launch.
- **The reader uses `os.read` on descriptor 0** with its own line splitting, because a
  daemon thread holding `sys.stdin`'s lock can make interpreter shutdown fatal.
- **A conformance net is the example itself** where the example is deterministic
  (`transit`, `wildlife`, `shop`, `traffic-light`, `levels`), so the two cannot drift;
  `tests/protocol_nets/parcel_distribution.py` is the Rust example, copied.
  Transcripts are recorded, never written by hand.
- **Paths are structured, never text.** Nothing in the runner builds or parses an
  address as text, so a place or a net may be named with a `/` or a leading `#`
  (`tests/protocol/15_odd_names.json`). The library's path and the wire's stay two
  types because the wire keeps a token id as a string (PROTOCOL.md §2).

## Open

- Every connection hears every event: per-connection `subscribe` is planned with the
  Rust library's operations (`../petritype-rs/dev-docs/API_OPERATIONS.md`).
- No signal handlers on Windows, and the descriptor redirect is untested there.
- `not_serializable` is covered by this library's tests (`tests/test_runner_owner.py`)
  but not by the shared transcripts: that needs a second token type in a conformance
  net, since Python decides serializability per type.
