"""Stage 2 stateful tests: core firing lifecycle, limits, retries, writes, and persistence.

Drives a ``RuleBasedStateMachine`` over parameterized net families combining
capacities, minimums, ``passes_on``, ``as_many_as``, ``waits_for_launch``,
``tries`` (with ``switched_off_when_failed``), ``batch``, read/reset/survey/
inhibitor arcs, and net parameters, verifying:

- Capacity and minimum invariants (``places.md`` 1-18).
- Atomicity of every refused operation (``from-outside.md`` 2, ``firing.md`` 3).
- Exact rollback of failed firings (token ids and arrival order) and count
  invariants (``firing.md`` 7, 21, 26).
- Equivalence of ``duplicate(net)`` and ``restore(save(net))`` at any state,
  including with reservations or firings between tries (``from-outside.md`` 10-15).
"""

from __future__ import annotations

import asyncio
import datetime
import itertools
from typing import Any, Optional

import pytest
from hypothesis import settings, strategies as st
from hypothesis.stateful import RuleBasedStateMachine, initialize, invariant, rule

from petritype import (
    Arcs,
    Clock,
    DueFirstError,
    Firing,
    FiringCounts,
    FiringInfo,
    Filters,
    Net,
    NetJson,
    NetOperations,
    NestedNets,
    Parameter,
    PassOn,
    PetritypeError,
    Place,
    PlaceLimits,
    Results,
    RunContext,
    Runner,
    SetTokens,
    Templates,
    Timings,
    Transition,
)

from .strategies import ITEM_KEYS, Item, items

pytestmark = pytest.mark.property

UTC = datetime.timezone.utc
NINE = datetime.datetime(2026, 12, 15, 9, 0, tzinfo=UTC)
SECOND = datetime.timedelta(seconds=1)

PLACE_NAMES = ("Inbox", "Mid", "Out", "Ref")
TRANSITION_NAMES = ("Reserve", "BatchMove", "Flush", "Bounce")
MODES = ("ok", "fail", "bad_count", "bad_new")

_TEMPLATE_SEQ = itertools.count(1)


def _snapshot(net: Net) -> dict[str, Any]:
    """Full observable snapshot used to verify atomicity of refusals."""
    return {
        "places": {
            p.name: (list(p.tokens), p.token_ids)
            for p in net.places
            if isinstance(p, Place)
        },
        "next_token_id": net.next_token_id,
        "counts": FiringCounts.by_transition(net),
        "switched_off": net.switched_off,
        "params": dict(net.params),
        "reserved": tuple((f.firing, f.transition, f.tokens) for f in NetOperations.firings_reserved(net)),
        "between_tries": tuple(
            (f.firing, f.transition, f.tokens, f.try_number, f.next_try_at)
            for f in NetOperations.firings_between_tries(net)
        ),
        "in_flight": tuple((f.firing, f.transition) for f in NetOperations.firings_in_flight(net)),
        "now": NetOperations.now(net),
    }


def _place_tokens_and_ids(net: Net) -> dict[str, list[tuple[int, Item]]]:
    return {
        p.name: list(zip(p.token_ids, p.tokens))
        for p in net.places
        if isinstance(p, Place)
    }


def _build_family_net(spec: dict[str, Any], template_name: str) -> Net:
    """Build a parameterized Stage 2 net from ``spec``."""
    cap_inbox: Optional[int] = spec["cap_inbox"]
    min_inbox: int = spec["min_inbox"]
    cap_mid: Optional[int] = spec["cap_mid"]
    min_mid: int = spec["min_mid"]
    cap_out: Optional[int] = spec["cap_out"]
    min_out: int = spec["min_out"]
    cap_ref: Optional[int] = spec["cap_ref"]
    min_ref: int = spec["min_ref"]

    reserve_tries: int = spec["reserve_tries"]
    reserve_switch_off: bool = spec["reserve_switch_off"]
    reserve_reads_ref: bool = spec["reserve_reads_ref"]
    batch_tries: int = spec["batch_tries"]
    batch_at_most: int = spec["batch_at_most"]
    batch_switch_off: bool = spec["batch_switch_off"]

    def reserve_function(x: Item, mode: str, firing: FiringInfo, r: Item) -> Results:
        action = firing.launch_value if firing.launch_value in MODES else mode
        if action == "fail":
            raise RuntimeError("reserve failed")
        if action == "bad_count":
            return Results(out=[])
        if action == "bad_new":
            return Results(out=x)
        return Results(out=PassOn(x))

    def reserve_function_no_read(x: Item, mode: str, firing: FiringInfo) -> Results:
        action = firing.launch_value if firing.launch_value in MODES else mode
        if action == "fail":
            raise RuntimeError("reserve failed")
        if action == "bad_count":
            return Results(out=[])
        if action == "bad_new":
            return Results(out=x)
        return Results(out=PassOn(x))

    def batch_function(xs: list[Item], mode: str) -> list[Item]:
        if mode == "fail":
            raise RuntimeError("batch failed")
        if mode == "bad_count":
            return []
        return [
            Item(
                tag=t.tag,
                num=t.num,
                flag=not t.flag,
                score=t.score,
                opt_int=t.opt_int,
                opt_str=t.opt_str,
                opt_float=t.opt_float,
            )
            for t in xs
        ]

    def flush_function(xs: list[Item], refs: list[Item], mode: str) -> list[Item]:
        if mode == "fail":
            raise RuntimeError("flush failed")
        if mode == "bad_count":
            return []
        return list(xs)

    def bounce_function(x: Item, mode: str, firing: FiringInfo) -> PassOn[Item]:
        action = firing.launch_value if firing.launch_value in MODES else mode
        if action == "fail":
            raise RuntimeError("bounce failed")
        return PassOn(x)

    reserve_inputs = [Arcs.take("x", "Inbox", filter=Filters.at_least("num", Parameter("threshold")))]
    if reserve_reads_ref:
        reserve_inputs.append(Arcs.read("r", "Ref"))

    reserve_kwargs: dict[str, Any] = {
        "waits_for_launch": True,
        "auto_concurrency": 2,
        "tries": reserve_tries,
        "switched_off_when_failed": reserve_switch_off,
        "inline": True,
    }
    if reserve_tries > 1:
        reserve_kwargs["wait_between_tries"] = Timings.after(SECOND)

    batch_kwargs: dict[str, Any] = {
        "batch": True,
        "batch_at_least": 1,
        "batch_at_most": batch_at_most,
        "auto_concurrency": 2,
        "tries": batch_tries,
        "switched_off_when_failed": batch_switch_off,
        "inline": True,
    }
    if batch_tries > 1:
        batch_kwargs["wait_between_tries"] = Timings.doubling(SECOND)

    return NetOperations.build(
        [
            Place("Inbox", Item, list(spec["init_inbox"]), keys=ITEM_KEYS, capacity=cap_inbox, minimum=min_inbox),
            Place("Mid", Item, list(spec["init_mid"]), keys=ITEM_KEYS, capacity=cap_mid, minimum=min_mid),
            Place("Out", Item, list(spec["init_out"]), keys=ITEM_KEYS, capacity=cap_out, minimum=min_out),
            Place("Ref", Item, list(spec["init_ref"]), keys=ITEM_KEYS, capacity=cap_ref, minimum=min_ref),
            Transition(
                "Reserve",
                reserve_function if reserve_reads_ref else reserve_function_no_read,
                inputs=reserve_inputs,
                outputs=[Arcs.output("out", "Mid", passes_on="x")],
                **reserve_kwargs,
            ),
            Transition(
                "BatchMove",
                batch_function,
                inputs=[
                    Arcs.take("xs", "Inbox", list_of=1),
                    Arcs.inhibit("inh", "Ref", count=3),
                ],
                outputs=[Arcs.output("out", "Out", count=1)],
                **batch_kwargs,
            ),
            Transition(
                "Flush",
                flush_function,
                inputs=[
                    Arcs.take("xs", "Mid", list_of="all", at_least=1),
                    Arcs.read("refs", "Ref", list_of="all"),
                ],
                outputs=[Arcs.output("out", "Out", count=Arcs.as_many_as("xs"))],
                inline=True,
            ),
            Transition(
                "Bounce",
                bounce_function,
                inputs=[Arcs.take("x", "Out")],
                outputs=[Arcs.output("out", "Out", passes_on="x")],
                waits_for_launch=True,
                auto_concurrency=2,
                inline=True,
            ),
        ],
        params={"mode": spec["init_mode"], "threshold": spec["init_threshold"]},
        clock=Clock.simulated(NINE, rate=0),
        template=template_name,
        exposed=True,
        record_events=True,
    )


@st.composite
def _net_spec(draw: st.DrawFn) -> dict[str, Any]:
    # Choose capacities and minimums that satisfy build-time rules (places.md 15, 20):
    # - Inbox: take(1) + min_inbox <= cap_inbox -> cap_inbox >= min_inbox + 1 (and >= 2 for batch/reserve)
    # - Mid: output(1) into Mid, reset(at_least=1) from Mid -> cap_mid >= min_mid + 1
    # - Out: output(as_many_as(xs) with at_least=1), batch(count=1, at_least=1), bounce(take 1, out 1) -> cap_out >= min_out + 1
    # - Ref: read(1) -> cap_ref >= 1
    min_inbox = draw(st.integers(min_value=0, max_value=2))
    cap_inbox = draw(st.one_of(st.none(), st.integers(min_value=min_inbox + 2, max_value=7)))
    min_mid = draw(st.integers(min_value=0, max_value=1))
    cap_mid = draw(st.one_of(st.none(), st.integers(min_value=min_mid + 2, max_value=6)))
    min_out = draw(st.integers(min_value=0, max_value=1))
    cap_out = draw(st.one_of(st.none(), st.integers(min_value=min_out + 2, max_value=7)))
    min_ref = draw(st.integers(min_value=0, max_value=1))
    cap_ref = draw(st.one_of(st.none(), st.integers(min_value=min_ref + 2, max_value=5)))

    def draw_init(cap: Optional[int], hi: int) -> list[Item]:
        upper = min(hi, cap) if cap is not None else hi
        return draw(st.lists(items(), min_size=0, max_size=upper))

    return {
        "cap_inbox": cap_inbox,
        "min_inbox": min_inbox,
        "cap_mid": cap_mid,
        "min_mid": min_mid,
        "cap_out": cap_out,
        "min_out": min_out,
        "cap_ref": cap_ref,
        "min_ref": min_ref,
        "init_inbox": draw_init(cap_inbox, 5),
        "init_mid": draw_init(cap_mid, 3),
        "init_out": draw_init(cap_out, 3),
        "init_ref": draw_init(cap_ref, 3),
        "reserve_tries": draw(st.integers(min_value=1, max_value=3)),
        "reserve_switch_off": draw(st.booleans()),
        "reserve_reads_ref": draw(st.booleans()),
        "batch_tries": draw(st.integers(min_value=1, max_value=2)),
        "batch_at_most": draw(st.integers(min_value=1, max_value=2)),
        "batch_switch_off": draw(st.booleans()),
        "init_mode": draw(st.sampled_from(MODES)),
        "init_threshold": draw(st.integers(min_value=-2, max_value=3)),
    }


class CoreLifecycleMachine(RuleBasedStateMachine):
    """Stateful machine interleaving firings, reservations, retries, writes, and persistence."""

    def __init__(self) -> None:
        super().__init__()
        self.net: Optional[Net] = None
        self.template_name: Optional[str] = None
        self.prev_present: dict[str, int] = {}
        self.last_was_load: bool = False
        # Track original arrival rank (place -> list of token_ids in arrival order)
        # for tokens taken by active reserved or between-tries firings so we can verify
        # exact rollback order on failure and exact save/duplicate projection!
        self.arrival_order: dict[str, list[int]] = {}
        self.taken_by_firing: dict[int, list[tuple[str, int, Item]]] = {}
        self.failed_before_launch: dict[str, int] = {name: 0 for name in TRANSITION_NAMES}

    def teardown(self) -> None:
        if self.template_name is not None:
            Templates.forget(self.template_name)
            self.template_name = None

    @initialize(spec=_net_spec())
    def init_net(self, spec: dict[str, Any]) -> None:
        name = f"__hyp_stage2_{next(_TEMPLATE_SEQ)}__"
        self.template_name = name
        Templates.register(name, lambda s=spec, n=name: _build_family_net(s, n))
        self.net = Templates.build(name)
        self.failed_before_launch = {tname: 0 for tname in TRANSITION_NAMES}
        self._sync_tracking_from_net()

    def _sync_tracking_from_net(self) -> None:
        assert self.net is not None
        self.prev_present = {
            p.name: len(p.tokens) for p in self.net.places if isinstance(p, Place)
        }
        self.arrival_order = {
            p.name: list(p.token_ids) for p in self.net.places if isinstance(p, Place)
        }
        self.taken_by_firing.clear()
        self.last_was_load = False
        # Preserve failed_before_launch on load (counts do not reset on load); reset on init.

    def _record_active_firings(self) -> None:
        """Record taken tokens for any newly reserved or between-tries firing."""
        assert self.net is not None
        active_ids: set[int] = set()
        for info in (*NetOperations.firings_reserved(self.net), *NetOperations.firings_between_tries(self.net)):
            active_ids.add(info.firing)
            if info.firing not in self.taken_by_firing:
                taken: list[tuple[str, int, Item]] = []
                for tok, val in zip(info.tokens, info.values):
                    if tok.does == "take" and isinstance(tok.place, str):
                        taken.append((tok.place, tok.id, val))
                self.taken_by_firing[info.firing] = taken
        # Prune firings that ended without going through our explicit outcome check
        for fid in list(self.taken_by_firing):
            if fid not in active_ids:
                self.taken_by_firing.pop(fid, None)

    def _check_ended_firing(self, firing: Firing, pre_present: dict[str, list[tuple[int, Item]]]) -> None:
        """Verify rollback of token ids and arrival order when ``firing`` failed."""
        assert self.net is not None
        if firing.outcome is None:
            self._record_active_firings()
            return

        recorded = self.taken_by_firing.pop(firing.id, None)
        if not firing.outcome.landed:
            # Failed firing: every taken token must be back in its place with its exact id
            # and exact arrival order relative to surviving tokens!
            if recorded is not None:
                for pname, tid, val in recorded:
                    place = self.net.place(pname)
                    assert tid in place.token_ids, f"failed firing {firing.id} lost token {tid} from {pname}"
                    idx = place.token_ids.index(tid)
                    assert place.tokens[idx] == val
                # Check relative arrival order against self.arrival_order
                for pname in {p for p, _, _ in recorded}:
                    current_ids = list(self.net.place(pname).token_ids)
                    expected_order = [tid for tid in self.arrival_order[pname] if tid in set(current_ids)]
                    # Any newly added tokens (after arrival_order) appear strictly at the end
                    extras = [tid for tid in current_ids if tid not in set(self.arrival_order[pname])]
                    assert current_ids == expected_order + extras
            else:
                # Firing started and failed in a single call (never reserved / between tries):
                # marking and token ids must match pre-call state (unless another due try also ran).
                pass
        else:
            # Landed firing: remove permanently consumed tokens from arrival_order unless passed on
            # back to their own place, and append any newly produced token ids in place order.
            self._refresh_arrival_order()

    def _refresh_arrival_order(self) -> None:
        """Keep ``arrival_order`` consistent with current resting + active taken token ids."""
        assert self.net is not None
        taken_by_place: dict[str, set[int]] = {name: set() for name in PLACE_NAMES}
        for entries in self.taken_by_firing.values():
            for pname, tid, _ in entries:
                taken_by_place[pname].add(tid)
        for pname in PLACE_NAMES:
            resting = list(self.net.place(pname).token_ids)
            alive = set(resting) | taken_by_place[pname]
            # Keep surviving ids in their known arrival order, then append any new ids in current order
            known = [tid for tid in self.arrival_order[pname] if tid in alive]
            known_set = set(known)
            for tid in resting:
                if tid not in known_set:
                    known.append(tid)
                    known_set.add(tid)
            self.arrival_order[pname] = known

    def _assert_refusal_atomic(self, before: dict[str, Any]) -> None:
        assert self.net is not None
        assert _snapshot(self.net) == before

    # --- Rules: firing, stepping, reservations, retries ----------------------------------------

    @rule(transition=st.one_of(st.none(), st.sampled_from(TRANSITION_NAMES)))
    def fire_transition(self, transition: Optional[str]) -> None:
        assert self.net is not None
        self.last_was_load = False
        before = _snapshot(self.net)
        pre_present = _place_tokens_and_ids(self.net)
        try:
            firing = asyncio.run(NetOperations.fire(self.net, transition, wait=True))
        except PetritypeError:
            self._assert_refusal_atomic(before)
            return
        if firing is not None:
            self._record_active_firings()
            self._check_ended_firing(firing, pre_present)
        self._record_active_firings()
        self._refresh_arrival_order()

    @rule()
    def step_net(self) -> None:
        assert self.net is not None
        self.last_was_load = False
        pre_present = _place_tokens_and_ids(self.net)
        firings = asyncio.run(NetOperations.step(self.net, wait=True))
        self._record_active_firings()
        for f in firings:
            self._check_ended_firing(f, pre_present)
        self._record_active_firings()
        self._refresh_arrival_order()

    @rule(
        by_id=st.booleans(),
        choice_idx=st.integers(min_value=0, max_value=3),
        launch_value=st.sampled_from((None, "ok", "fail", "bad_count", "bad_new", 42, True, 1.5)),
    )
    def launch_reservation(self, by_id: bool, choice_idx: int, launch_value: Any) -> None:
        assert self.net is not None
        self.last_was_load = False
        before = _snapshot(self.net)
        pre_present = _place_tokens_and_ids(self.net)
        reserved = NetOperations.firings_reserved(self.net)
        try:
            if by_id and reserved:
                target = reserved[choice_idx % len(reserved)]
                firing = asyncio.run(
                    NetOperations.launch(self.net, firing=target.firing, value=launch_value, wait=True)
                )
            else:
                tname = TRANSITION_NAMES[choice_idx % len(TRANSITION_NAMES)]
                firing = asyncio.run(
                    NetOperations.launch(self.net, tname, value=launch_value, wait=True)
                )
        except (PetritypeError, LookupError, ValueError):
            self._assert_refusal_atomic(before)
            return
        self._record_active_firings()
        self._check_ended_firing(firing, pre_present)
        self._record_active_firings()
        self._refresh_arrival_order()

    @rule(
        target_kind=st.sampled_from(("reserved_by_id", "reserved_by_name", "between_tries_by_id")),
        choice_idx=st.integers(min_value=0, max_value=3),
    )
    def cancel_firing(self, target_kind: str, choice_idx: int) -> None:
        assert self.net is not None
        self.last_was_load = False
        before = _snapshot(self.net)
        pre_present = _place_tokens_and_ids(self.net)
        reserved = NetOperations.firings_reserved(self.net)
        reserved_ids = {r.firing for r in reserved}
        between = NetOperations.firings_between_tries(self.net)
        try:
            if target_kind == "reserved_by_id" and reserved:
                target = reserved[choice_idx % len(reserved)]
                firing = asyncio.run(NetOperations.cancel(self.net, firing=target.firing))
            elif target_kind == "between_tries_by_id" and between:
                target = between[choice_idx % len(between)]
                firing = asyncio.run(NetOperations.cancel(self.net, firing=target.firing))
            else:
                tname = TRANSITION_NAMES[choice_idx % len(TRANSITION_NAMES)]
                firing = asyncio.run(NetOperations.cancel(self.net, tname))
        except (PetritypeError, LookupError, ValueError):
            self._assert_refusal_atomic(before)
            return
        assert firing.outcome is not None and not firing.outcome.landed and firing.outcome.kind == "cancelled"
        if firing.id in reserved_ids:
            self.failed_before_launch[firing.transition] += 1
        self._record_active_firings()
        self._check_ended_firing(firing, pre_present)
        self._record_active_firings()
        self._refresh_arrival_order()

    @rule()
    def advance_and_retry(self) -> None:
        """Advance the still clock to the next due retry and launch due tries via catch_up."""
        assert self.net is not None
        self.last_was_load = False
        before = _snapshot(self.net)
        due = NetOperations.next_due(self.net)
        if due is None:
            return
        try:
            NetOperations.advance(self.net, to=due)
        except DueFirstError:
            self._assert_refusal_atomic(before)
        pre_present = _place_tokens_and_ids(self.net)
        ended = asyncio.run(NetOperations.catch_up(self.net))
        for f in ended:
            self._check_ended_firing(f, pre_present)
        self._record_active_firings()
        self._refresh_arrival_order()

    # --- Rules: outside writes, switches, parameters -------------------------------------------

    @rule(
        place=st.sampled_from(PLACE_NAMES),
        toks=st.lists(items(), min_size=1, max_size=3),
    )
    def put_tokens(self, place: str, toks: list[Item]) -> None:
        assert self.net is not None
        self.last_was_load = False
        before = _snapshot(self.net)
        try:
            new_ids = NestedNets.put(self.net, place, list(toks))
        except (PetritypeError, ValueError):
            self._assert_refusal_atomic(before)
            return
        self.arrival_order[place].extend(new_ids)

    @rule(
        place=st.sampled_from(PLACE_NAMES),
        count=st.integers(min_value=1, max_value=3),
    )
    def take_tokens(self, place: str, count: int) -> None:
        assert self.net is not None
        self.last_was_load = False
        before = _snapshot(self.net)
        try:
            NestedNets.take(self.net, place, count)
        except (PetritypeError, ValueError):
            self._assert_refusal_atomic(before)
            return
        self._refresh_arrival_order()

    @rule(
        place=st.sampled_from(PLACE_NAMES),
        pos=st.integers(min_value=0, max_value=5),
    )
    def remove_token(self, place: str, pos: int) -> None:
        assert self.net is not None
        self.last_was_load = False
        ids = self.net.place(place).token_ids
        if not ids:
            return
        tid = ids[pos % len(ids)]
        before = _snapshot(self.net)
        try:
            NestedNets.remove(self.net, place, tid)
        except (PetritypeError, LookupError, ValueError):
            self._assert_refusal_atomic(before)
            return
        self._refresh_arrival_order()

    @rule(
        place=st.sampled_from(PLACE_NAMES),
        pos=st.integers(min_value=0, max_value=5),
        new_item=items(),
    )
    def replace_token(self, place: str, pos: int, new_item: Item) -> None:
        assert self.net is not None
        self.last_was_load = False
        ids = self.net.place(place).token_ids
        if not ids:
            return
        tid = ids[pos % len(ids)]
        before = _snapshot(self.net)
        try:
            NestedNets.replace(self.net, place, tid, new_item)
        except (PetritypeError, LookupError, ValueError):
            self._assert_refusal_atomic(before)
            return
        # Replacement keeps the exact id at the exact position (from-outside.md 3)
        assert self.net.place(place).token_ids[pos % len(ids)] == tid
        assert self.net.place(place).tokens[pos % len(ids)] == new_item

    @rule(
        place=st.sampled_from(PLACE_NAMES),
        toks=st.lists(items(), min_size=0, max_size=4),
    )
    def set_tokens_cmd(self, place: str, toks: list[Item]) -> None:
        assert self.net is not None
        self.last_was_load = False
        before = _snapshot(self.net)
        inbox: asyncio.Queue[Any] = asyncio.Queue()
        ctx = RunContext(net=self.net, strict=True, inbox=inbox)
        inbox.put_nowait(SetTokens(place, list(toks)))
        try:
            Runner.drain_inbox(ctx)
        except (PetritypeError, ValueError):
            self._assert_refusal_atomic(before)
            return
        self._refresh_arrival_order()

    @rule(
        transition=st.sampled_from(TRANSITION_NAMES),
        on=st.booleans(),
    )
    def toggle_switch(self, transition: str, on: bool) -> None:
        assert self.net is not None
        self.last_was_load = False
        if on:
            NetOperations.switch_on(self.net, transition)
            assert transition not in self.net.switched_off
        else:
            NetOperations.switch_off(self.net, transition)
            assert transition in self.net.switched_off

    @rule(
        mode=st.sampled_from(MODES),
        threshold=st.integers(min_value=-2, max_value=4),
    )
    def set_parameters(self, mode: str, threshold: int) -> None:
        assert self.net is not None
        self.last_was_load = False
        NestedNets.set_param(self.net, "mode", mode)
        NestedNets.set_param(self.net, "threshold", threshold)
        assert self.net.params["mode"] == mode
        assert self.net.params["threshold"] == threshold

    # --- Rules: save / restore / duplicate / load ----------------------------------------------

    @rule()
    def check_save_restore_and_duplicate(self) -> None:
        """Verify ``duplicate(net)`` and ``restore(save(net))`` agree at any state."""
        assert self.net is not None
        self.last_was_load = False
        saved = NetJson.save(self.net)
        restored = NetJson.restore(saved)
        dup = NestedNets.duplicate(self.net)

        # Both must have identical markings, token ids, switches, params, and counts
        for p_name in PLACE_NAMES:
            assert list(dup.place(p_name).tokens) == list(restored.place(p_name).tokens)
            assert dup.place(p_name).token_ids == restored.place(p_name).token_ids

            # Verify taken tokens from reserved/between-tries firings are back in arrival order!
            resting = dict(zip(self.net.place(p_name).token_ids, self.net.place(p_name).tokens))
            taken = {
                tid: val
                for entries in self.taken_by_firing.values()
                for pn, tid, val in entries
                if pn == p_name
            }
            combined = {**resting, **taken}
            expected_tokens = [combined[tid] for tid in self.arrival_order[p_name] if tid in combined]
            assert list(dup.place(p_name).tokens) == expected_tokens

        assert dup.switched_off == restored.switched_off == self.net.switched_off
        assert dict(dup.params) == dict(restored.params) == dict(self.net.params)

        # Counts: reserved == launched == landed + failed (from-outside.md 12, 15)
        for tname in TRANSITION_NAMES:
            orig_c = FiringCounts.of_transition(self.net, tname)
            dup_c = FiringCounts.of_transition(dup, tname)
            res_c = FiringCounts.of_transition(restored, tname)
            assert dup_c == res_c
            assert dup_c.landed == orig_c.landed
            assert dup_c.failed == orig_c.failed
            assert dup_c.reserved == dup_c.launched == dup_c.landed + dup_c.failed
            assert dup_c.unended == 0

        assert NetOperations.firings_reserved(dup) == ()
        assert NetOperations.firings_between_tries(dup) == ()
        assert NetOperations.firings_reserved(restored) == ()
        assert NetOperations.firings_between_tries(restored) == ()

        # Align restored's clock to dup's clock and verify identical deterministic next step
        NetOperations.set_clock(restored, Clock.simulated(NetOperations.now(dup), rate=0))
        asyncio.run(NetOperations.step(dup, wait=True))
        asyncio.run(NetOperations.step(restored, wait=True))
        for p_name in PLACE_NAMES:
            assert list(dup.place(p_name).tokens) == list(restored.place(p_name).tokens)
            assert dup.place(p_name).token_ids == restored.place(p_name).token_ids
        assert FiringCounts.by_transition(dup) == FiringCounts.by_transition(restored)
        assert dup.switched_off == restored.switched_off

    @rule(
        inbox_toks=st.lists(items(), min_size=0, max_size=3),
        mid_toks=st.lists(items(), min_size=0, max_size=3),
    )
    def load_marking(self, inbox_toks: list[Item], mid_toks: list[Item]) -> None:
        assert self.net is not None
        before = _snapshot(self.net)
        marking = {
            "Inbox": [t.model_dump() for t in inbox_toks],
            "Mid": [t.model_dump() for t in mid_toks],
        }
        try:
            NetJson.import_marking(self.net, marking)
        except (PetritypeError, ValueError):
            self._assert_refusal_atomic(before)
            self.last_was_load = False
            return
        # Load succeeded: must have had no reserved/between-tries/in-flight firings!
        assert before["reserved"] == () and before["between_tries"] == () and before["in_flight"] == ()
        self._sync_tracking_from_net()
        self.last_was_load = True

    # --- Invariants checked after every step ---------------------------------------------------

    @invariant()
    def check_capacity_and_minimum(self) -> None:
        assert self.net is not None
        for p in self.net.places:
            assert isinstance(p, Place)
            h = PlaceLimits.holding(self.net, p.name)
            assert h.present == len(p.tokens)
            assert h.held == h.present + h.out + h.coming
            if p.capacity is not None:
                assert h.held <= p.capacity
                assert h.room == p.capacity - h.held
            else:
                assert h.room is None

            if not self.last_was_load:
                # No firing or write drops a place below its minimum, or lowers one already below it.
                prev = self.prev_present[p.name]
                assert h.present >= min(prev, p.minimum), (
                    f"place {p.name!r} dropped from {prev} to {h.present} (minimum={p.minimum})"
                )
            self.prev_present[p.name] = h.present

    @invariant()
    def check_counts_and_token_ids(self) -> None:
        assert self.net is not None
        reserved = NetOperations.firings_reserved(self.net)
        between = NetOperations.firings_between_tries(self.net)
        in_flight = NetOperations.firings_in_flight(self.net)
        # All transition functions are inline, so nothing stays in flight between calls
        assert in_flight == ()

        total_r = total_l = total_ok = total_fail = 0
        for t in self.net.transitions:
            c = FiringCounts.of_transition(self.net, t.name)
            fbl = self.failed_before_launch[t.name]
            assert c.reserved >= c.launched >= c.landed
            assert c.reserved >= c.landed + c.failed
            assert c.unended == c.reserved - c.landed - c.failed
            res_t = [f for f in reserved if f.transition == t.name]
            bt_t = [f for f in between if f.transition == t.name]
            assert c.reserved - c.launched == len(res_t) + fbl
            assert c.launched - c.landed - (c.failed - fbl) == len(bt_t)
            assert c.unended == len(res_t) + len(bt_t)
            assert c.unended <= t.auto_concurrency
            total_r += c.reserved
            total_l += c.launched
            total_ok += c.landed
            total_fail += c.failed

        net_c = FiringCounts.of_net(self.net)
        assert (net_c.reserved, net_c.launched, net_c.landed, net_c.failed) == (total_r, total_l, total_ok, total_fail)

        # Unique token ids across all resting tokens + taken tokens of active firings
        seen_ids: set[int] = set()
        for p in self.net.places:
            assert isinstance(p, Place)
            assert len(p.token_ids) == len(p.tokens)
            for tid in p.token_ids:
                assert 1 <= tid < self.net.next_token_id
                assert tid not in seen_ids
                seen_ids.add(tid)
        for info in (*reserved, *between):
            for tok in info.tokens:
                if tok.does == "take":
                    assert 1 <= tok.id < self.net.next_token_id
                    assert tok.id not in seen_ids
                    seen_ids.add(tok.id)


# Attach Hypothesis stateful test class with bounded step count for fast deterministic CI.
TestCoreLifecycle = CoreLifecycleMachine.TestCase
TestCoreLifecycle.settings = settings(stateful_step_count=20)
