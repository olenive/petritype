# Working here
- We are building a robust library, not a prototype: speed is not traded for technical debt.
- A change to behaviour or the public interface is agreed before it is built. When in doubt, the stricter rule.
- Commit messages: a short plain subject and a concise bulleted body in plain English. No `Co-Authored-By` line or other attribution.
- A `v*` tag publishes to PyPI.
- Mind the disk. Rust build output and Linux containers run to hundreds of GB: check free space before heavy or parallel runs (`just housekeeping`), hold subagents to the same, and remove the containers, images, worktrees and scratch copies you made as soon as you are done.

# Code
- Functional style: stateless functions, grouped in namespace classes with no `self`, each decorated `@staticmethod` (outermost) so type checkers accept calls through the class. Minimise inheritance. Pydantic `BaseModel` for data.
- Minimal mutable state: no global or module-level mutable state; pass configuration as values.
- Everything is unit tested: a change lands with tests that fail without it. Be careful not to simplify tests in a way that makes it pass but removes the actual checking of relevant functionality.
- Property tests (`tests/properties/`, marked `property`) run deterministically in `just test` (`ci` profile); `just test-properties-deep` runs deeper fuzzing. Keep them fast and deterministic (inline transition functions, `waits_for_launch`, simulated clock at rate 0), and promote any real bug Hypothesis finds to a deterministic unit test (and a shared conformance transcript when it affects `../petritype-rs`). Once both runtimes accept neutral net definitions, add cross-language differential fuzzing against `../petritype-rs` and record divergences as transcripts.
- Code and drawing cannot disagree: what a net or an arc declares is enforced, and what is enforced is drawn.
- The base install depends on `pydantic` alone; anything else sits in an extra and is reached through `petritype._optional.require`.
- Type annotations where helpful; the public interface must pass `pyright`. Library code logs with `logging.getLogger(__name__)`, never `print`.
- `uv`, not `pip`. Run from the repository root.
- Gates before hand-over: `just lint`, `just typecheck`, `just test`, `just notebooks` (`just check` adds the gallery and the build). Run the tests on Python 3.12, 3.13 and 3.14, as CI does; CI runs only on `main` and on pull requests.
- Conformance transcripts (`tests/protocol`) are shared with `../petritype-rs`: change both runtimes together, record here, copy there. `PROTOCOL.md` is the contract. Python lands on `main` first, since the Rust CI replays the transcripts from it.

# Writing
- Plain English: technical terms yes, jargon no. Say what is true rather than what is not. Name the thing, never an issue number.
- Name a concept by the Petri net literature's term where one exists, and never use a term in a sense the literature does not give it. Check before coining a name; where no term exists, use plain words.
- The code is the source of truth. Documents hold overviews, decisions with their reasons and what is still open; remove what the code now says.
- Say each thing once. Put it where a reader will look for it, and point to it from elsewhere instead of saying it again. When you touch a markdown file, remove what it says twice, what the code now says and what another document already covers.
- Write whole sentences that can be understood alone. A reader who knows the project's terms but did not follow the discussion must be able to say what the sentence means. It names who or what acts, what it does and when. If it allows or limits something, it says what follows from that.
- Make a file smaller by removing sentences it does not need, never by removing words from the sentences it does need.
  - Clipped: "The library may determine the holds in any way that produces the same holds and the same failures."
  - Clear: "This rule fixes which nets are held and which failure a step gives. It does not fix how the library works them out. Any way that gives the same holds and the same failures is allowed."
- Delete comments that only cite; keep ones that explain.

# Security
- Never open, print or copy a file that holds secrets. Stage files by name, never `git add -A`.
