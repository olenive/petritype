"""The three counts of a net's firings (``FiringCounts``).

Each transition has three: launched, when a firing's tokens are taken; landed, when
its outputs are placed; failed, when it fails. A net's counts are the sums over its
own transitions, and in flight is launched less the other two. A firing inside a net
within the net is counted by that net alone. A reset starts them at zero, a deep copy
and a pickle keep them, and a save keeps landed and failed. A run's summary gives the
three for that run at every depth, the launches being the ones the fuse and
``stop_after_n_firings`` count, in every way of running.

They replace ``Net.step_count`` and ``Net.fired_counts``, which counted landings only,
the outer net's and the inner nets' together.
"""

import asyncio
import copy
import pickle

import pytest

import petritype
from petritype import Counts, FiringCounts, NetJson, SubnetPlace, Templates, petri_net
from petritype.core.net_components import (
    Arcs,
    Net,
    NetOperations,
    Place,
    Transition,
    TransitionFailedError,
)
from petritype.runner.owner import Owner
from petritype.runner.registry import Registry
from petritype.runtime import ExecutionMode, Fire, RunContext, Runner, TooManyFiringsError, _tally
from firing_helpers import fire_and_land, land_in_flight
from saved_form_helpers import saved_form


def increment(x: int) -> int:
    return x + 1


def refuse(x: int) -> int:
    raise RuntimeError(f"no {x}")


def _make_increment_net(initial_tokens: list[int], template=None) -> Net:
    """``Input → Inc → Output``: each firing moves one int along."""
    return NetOperations.build([
        Place("Input", int, list(initial_tokens)),
        Transition("Inc", increment, inputs=[Arcs.take("x", "Input")], outputs=[Arcs.output("output", "Output")]),
        Place("Output", int),
    ], template=template)


def _two_lanes(good: list[int], bad: list[int], template=None) -> Net:
    """Two transitions: ``Inc`` lands, ``Refuse`` fails."""
    return NetOperations.build([
        Place("Good", int, list(good)),
        Transition("Inc", increment, inputs=[Arcs.take("x", "Good")], outputs=[Arcs.output("output", "Done")]),
        Place("Bad", int, list(bad)),
        Transition("Refuse", refuse, inputs=[Arcs.take("x", "Bad")], outputs=[Arcs.output("output", "Done")]),
        Place("Done", int),
    ], template=template)


def _carrying(inner: list[int], outer: list[int], inner_net=None) -> Net:
    """A net that carries a net: ``Input → Inc → Output`` of its own, and in
    ``Makers`` one net, by default the same with ``inner`` in its ``Input``."""
    return NetOperations.build([
        Place("Input", int, list(outer)),
        Transition("Inc", increment, inputs=[Arcs.take("x", "Input")], outputs=[Arcs.output("output", "Output")]),
        Place("Output", int),
        Place("Makers", Net, [inner_net if inner_net is not None else _make_increment_net(inner)], nested=True),
    ])


async def _run_dry(net: Net) -> None:
    """Fire ``net`` until nothing is enabled."""
    await fire_and_land(net, times=None)


def _fire_all_failures_kept(net: Net) -> None:
    """Fire one at a time until nothing is enabled, keeping on past a failure."""
    while True:
        try:
            fired = asyncio.run(fire_and_land(net, times=1))
        except TransitionFailedError:
            NetOperations.switch_off(net, "Refuse")
            continue
        if not fired:
            return


class TestTheOldCountersAreGone:

    def test_neither_the_net_nor_the_runtime_offers_them(self):
        net = _make_increment_net([1])
        assert not hasattr(net, "step_count")
        assert not hasattr(net, "fired_counts")
        assert not hasattr(petritype, "fired_since")
        assert "fired_since" not in petritype.__all__
        assert {"Counts", "FiringCounts"} <= set(petritype.__all__)


class TestEachTransitionHasThreeCounts:

    def test_a_fresh_net_has_none(self):
        net = _make_increment_net([1, 2, 3])
        assert FiringCounts.of_net(net) == Counts()
        assert FiringCounts.of_transition(net, "Inc") == Counts(reserved=0, launched=0, landed=0, failed=0)
        assert FiringCounts.by_transition(net) == {"Inc": Counts()}

    def test_a_name_that_is_no_transition_is_refused(self):
        with pytest.raises(KeyError, match="no transition 'Nope'"):
            FiringCounts.of_transition(_make_increment_net([]), "Nope")

    def test_a_landing_counts_launched_and_landed(self):
        net = _make_increment_net([1, 2, 3])
        fired = asyncio.run(fire_and_land(net, times=3))
        updated = net
        assert fired == 3
        assert FiringCounts.of_transition(updated, "Inc") == Counts(reserved=3, launched=3, landed=3, failed=0)

    def test_a_failure_counts_launched_and_failed(self):
        net = _two_lanes(good=[], bad=[7])
        with pytest.raises(TransitionFailedError):
            asyncio.run(fire_and_land(net))
        assert FiringCounts.of_transition(net, "Refuse") == Counts(reserved=1, launched=1, landed=0, failed=1)
        assert FiringCounts.of_transition(net, "Inc") == Counts()

    def test_the_net_counts_are_the_sums_over_its_transitions(self):
        net = _two_lanes(good=[1, 2], bad=[3])
        _fire_all_failures_kept(net)
        assert FiringCounts.by_transition(net) == {
            "Inc": Counts(reserved=2, launched=2, landed=2, failed=0),
            "Refuse": Counts(reserved=1, launched=1, landed=0, failed=1),
        }
        assert FiringCounts.of_net(net) == Counts(reserved=3, launched=3, landed=2, failed=1)
        assert FiringCounts.of_net(net).unended == 0

    def test_unended_is_reserved_less_landed_and_failed_while_a_transition_function_runs(self):
        """The program reads the counts while the transition function is held open:
        a transition function reads no net of its tree."""
        release = asyncio.Event()

        async def look(x: int) -> int:
            await release.wait()
            return x

        net = NetOperations.build([
            Place("In", int, [1]),
            Transition("Look", look, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("out", "Out")]),
            Place("Out", int),
        ])

        async def go() -> Counts:
            firing = await NetOperations.fire(net)
            assert firing is not None and not firing.ended
            seen = FiringCounts.of_transition(net, "Look")
            assert FiringCounts.in_flight(net, "Look") == 1
            release.set()
            [outcome] = await NetOperations.wait(net, [firing])
            assert outcome.landed
            return seen

        seen = asyncio.run(go())
        assert seen == Counts(reserved=1, launched=1, landed=0, failed=0)
        assert seen.unended == 1
        assert FiringCounts.of_net(net) == Counts(reserved=1, launched=1, landed=1)

    @pytest.mark.parametrize("mode", [ExecutionMode.SEQUENTIAL, ExecutionMode.CONCURRENT])
    def test_every_way_of_running_counts(self, mode):
        net = _two_lanes(good=[1, 2], bad=[3])
        ctx = RunContext(net=net, mode=mode)
        with pytest.raises(TransitionFailedError):
            asyncio.run(Runner.run(ctx))
        counts = FiringCounts.of_net(net)
        assert counts.failed == 1
        assert counts.launched == counts.landed + counts.failed

    def test_the_counts_go_on_across_calls(self):
        net = _make_increment_net([1, 2, 3, 4])
        asyncio.run(fire_and_land(net, times=1))
        assert FiringCounts.of_net(net).landed == 1
        asyncio.run(fire_and_land(net, times=2))
        assert FiringCounts.of_net(net) == Counts(reserved=3, launched=3, landed=3)

    def test_no_enabled_transition_counts_nothing(self):
        net = _make_increment_net([])
        fired = asyncio.run(fire_and_land(net, times=5))
        updated = net
        assert fired == 0
        assert FiringCounts.of_net(updated) == Counts()

    def test_the_counts_go_on_while_last_landed_names_only_the_last(self):
        net = _make_increment_net([1, 2, 3, 4, 5])
        fired = asyncio.run(fire_and_land(net, times=5))
        assert fired == 5
        assert FiringCounts.of_net(net).landed == 5
        assert net.last_landed == "Inc"


class TestANetCountsItsOwnTransitionsOnly:

    def test_a_firing_inside_a_net_within_it_is_counted_there(self):
        inner = _make_increment_net([1])
        outer = NetOperations.build([Place("Makers", Net, [inner], nested=True)])
        asyncio.run(fire_and_land(outer, times=None))
        assert FiringCounts.of_net(inner) == Counts(reserved=1, launched=1, landed=1)
        assert FiringCounts.of_net(outer) == Counts()
        assert FiringCounts.by_transition(outer) == {}

    def test_a_subnets_firing_is_counted_by_the_subnet(self):
        subnet = _make_increment_net([1, 2])
        outer = NetOperations.build([SubnetPlace("Level", subnet)])
        ctx = RunContext(net=outer)
        summary = asyncio.run(Runner.run(ctx))
        assert FiringCounts.of_net(subnet) == Counts(reserved=2, launched=2, landed=2)
        assert FiringCounts.of_net(outer) == Counts()
        assert summary.transition_counts == {}
        # Inner firings are the run's: its summary and the fuse count them.
        assert summary.counts == Counts(reserved=2, launched=2, landed=2)
        assert ctx.n_launched == 2


class TestCopiesSavesAndResets:

    def test_a_deep_copy_and_a_pickle_keep_the_counts(self):
        net = _two_lanes(good=[1, 2], bad=[3])
        _fire_all_failures_kept(net)
        expected = FiringCounts.by_transition(net)
        assert FiringCounts.by_transition(copy.deepcopy(net)) == expected
        assert FiringCounts.by_transition(pickle.loads(pickle.dumps(net))) == expected

    def test_a_copy_counts_on_its_own(self):
        net = _make_increment_net([1, 2])
        asyncio.run(fire_and_land(net))
        duplicate = copy.deepcopy(net)
        asyncio.run(fire_and_land(duplicate))
        assert FiringCounts.of_net(duplicate) == Counts(reserved=2, launched=2, landed=2)
        assert FiringCounts.of_net(net) == Counts(reserved=1, launched=1, landed=1)

    def test_a_save_keeps_landed_and_failed_and_a_restore_has_launched_their_sum(self):
        try:
            Templates.register("Two Lanes", lambda: _two_lanes(good=[1, 2], bad=[3]))
            net = Templates.build("Two Lanes")
            _fire_all_failures_kept(net)
            saved = NetJson.save(net)
            assert saved["counts"] == {"Inc": {"landed": 2, "failed": 0}, "Refuse": {"landed": 0, "failed": 1}}
            restored = NetJson.restore(saved)
            assert FiringCounts.by_transition(restored) == {
                "Inc": Counts(reserved=2, launched=2, landed=2, failed=0),
                "Refuse": Counts(reserved=1, launched=1, landed=0, failed=1),
            }
            # The JSON form of a net is its saved form.
            assert Net.model_validate(net.model_dump(mode="json")).template == "Two Lanes"
            assert FiringCounts.of_net(Net.model_validate(net.model_dump(mode="json"))) == Counts(
                reserved=3, launched=3, landed=2, failed=1,
            )
        finally:
            Templates.forget("Two Lanes")

    def test_a_transition_with_no_firings_is_left_out_of_a_save(self):
        try:
            Templates.register("Increments", lambda: _make_increment_net([1]))
            assert NetJson.save(Templates.build("Increments"))["counts"] == {}
        finally:
            Templates.forget("Increments")

    def test_a_save_without_counts_loads_with_none_and_replaces_those_there(self):
        net = _make_increment_net([1, 2])
        asyncio.run(_run_dry(net))
        assert FiringCounts.of_net(net) == Counts(reserved=2, launched=2, landed=2)
        NetJson.load_into(net, saved_form(net, {"Input": [5]}))
        assert FiringCounts.of_net(net) == Counts()
        NetJson.load_into(net, saved_form(net, {}, counts={"Inc": {"landed": 4, "failed": 1}}))
        assert FiringCounts.of_transition(net, "Inc") == Counts(reserved=5, launched=5, landed=4, failed=1)

    @pytest.mark.parametrize("counts, error", [
        ({"Nope": {"landed": 1, "failed": 0}}, KeyError),
        ({"Inc": {"landed": 1}}, TypeError),
        ({"Inc": {"landed": -1, "failed": 0}}, TypeError),
        ({"Inc": {"landed": True, "failed": 0}}, TypeError),
        ({"Inc": {"landed": 1, "failed": 0, "launched": 1}}, TypeError),
        ([1], TypeError),
    ])
    def test_a_save_whose_counts_do_not_fit_is_refused_with_nothing_changed(self, counts, error):
        net = _make_increment_net([1])
        asyncio.run(_run_dry(net))
        with pytest.raises(error):
            NetJson.load_into(net, saved_form(net, {"Input": [9]}, counts=counts))
        assert FiringCounts.of_net(net) == Counts(reserved=1, launched=1, landed=1)
        assert net.place_named("Input").tokens == []


class TestARunsSummary:

    @pytest.mark.parametrize("mode", [ExecutionMode.SEQUENTIAL, ExecutionMode.CONCURRENT])
    def test_it_gives_the_three_counts_of_that_run(self, mode):
        net = _make_increment_net([1, 2, 3])
        asyncio.run(fire_and_land(net))  # one firing before the run
        summary = asyncio.run(Runner.run(RunContext(net=net, mode=mode)))
        assert summary.quiesced
        assert summary.counts == Counts(reserved=2, launched=2, landed=2, failed=0)
        assert summary.transition_counts == {"Inc": Counts(reserved=2, launched=2, landed=2, failed=0)}
        assert not hasattr(summary, "n_fired")
        assert not hasattr(summary, "fired")

    @pytest.mark.parametrize("mode", [ExecutionMode.SEQUENTIAL, ExecutionMode.CONCURRENT])
    def test_stop_after_n_firings_counts_launches(self, mode):
        net = _make_increment_net([1, 2, 3])
        summary = asyncio.run(Runner.run(RunContext(net=net, mode=mode), stop_after_n_firings=2))
        assert not summary.quiesced
        assert summary.counts == Counts(reserved=2, launched=2, landed=2)

    @pytest.mark.parametrize("mode", [ExecutionMode.SEQUENTIAL, ExecutionMode.CONCURRENT])
    def test_it_counts_every_depth_as_the_fuse_does_and_the_net_its_own_transitions(self, mode):
        net = _carrying(inner=[1, 2, 3], outer=[1, 2])
        inner = net.place_named("Makers").tokens[0]
        ctx = RunContext(net=net, mode=mode)
        summary = asyncio.run(Runner.run(ctx))
        assert summary.quiesced
        assert summary.counts == Counts(reserved=5, launched=5, landed=5)
        assert summary.counts.launched == ctx.n_launched, "the launches the fuse counted"
        assert FiringCounts.of_net(net) == Counts(reserved=2, launched=2, landed=2), "the outer net's own leave the inner out"
        assert FiringCounts.of_net(inner) == Counts(reserved=3, launched=3, landed=3)
        assert summary.transition_counts == {"Inc": Counts(reserved=2, launched=2, landed=2)}, "the outer net's own transitions"

    @pytest.mark.parametrize("mode", [ExecutionMode.SEQUENTIAL, ExecutionMode.CONCURRENT])
    def test_a_run_its_limit_stopped_inside_tells_the_launches_the_limit_counted(self, mode):
        net = _carrying(inner=[1, 2, 3], outer=[])
        summary = asyncio.run(Runner.run(RunContext(net=net, mode=mode), stop_after_n_firings=2))
        assert not summary.quiesced
        assert summary.counts == Counts(reserved=2, launched=2, landed=2)
        assert summary.transition_counts == {} and FiringCounts.of_net(net) == Counts()

    @pytest.mark.parametrize("mode", [ExecutionMode.SEQUENTIAL, ExecutionMode.CONCURRENT])
    def test_the_fuses_summary_counts_the_launches_it_counted(self, mode):
        net = _carrying(inner=[1, 2, 3], outer=[1, 2])
        ctx = RunContext(net=net, mode=mode, error_after_n_firings=3)
        with pytest.raises(TooManyFiringsError) as raised:
            asyncio.run(Runner.run(ctx))
        assert ctx.n_launched == 3
        summary = raised.value.summary
        assert summary is not None and summary.counts == Counts(reserved=3, launched=3, landed=3)

    @pytest.mark.parametrize("function", ["fails", "would not end"])
    def test_a_firing_in_flight_as_the_fuse_ends_a_concurrent_run_and_failing_counts_as_failed(self, function):
        async def slow(x: int) -> int:
            await asyncio.sleep(60)
            return x

        net = NetOperations.build([
            Place("In", int, [1, 2]),
            Transition("First", refuse if function == "fails" else slow,
                       inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("output", "Out")]),
            Transition("Second", increment, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("output", "Out")]),
            Place("Out", int),
        ], real_time_limit=0.05)
        ctx = RunContext(net=net, mode=ExecutionMode.CONCURRENT, threads=2, error_after_n_firings=1)
        with pytest.raises(TooManyFiringsError) as raised:
            asyncio.run(Runner.run(ctx))
        summary = raised.value.summary
        assert summary is not None and summary.counts == Counts(reserved=1, launched=1, failed=1)
        assert FiringCounts.of_net(net) == Counts(reserved=1, launched=1, failed=1)

    def test_the_runs_tally_keeps_a_failure_that_ends_a_run(self):
        ctx = RunContext(net=_carrying(inner=[], outer=[], inner_net=_two_lanes(good=[1], bad=[2])))
        with pytest.raises(TransitionFailedError):
            asyncio.run(Runner.run(ctx))
        assert _tally(ctx) == Counts(reserved=2, launched=2, landed=1, failed=1), "an inner net's landing and failure"


class TestTheFuseCountsLaunches:

    def test_a_failed_firing_spends_the_fuse_in_a_sequential_run(self):
        net = _two_lanes(good=[1], bad=[2])
        NetOperations.switch_off(net, "Inc")
        ctx = RunContext(net=net, error_after_n_firings=1)
        with pytest.raises(TransitionFailedError):
            asyncio.run(Runner.run(ctx))
        assert ctx.n_launched == 1
        NetOperations.switch_on(net, "Inc")
        # The failed firing launched, so the fuse is spent: nothing more launches.
        with pytest.raises(TooManyFiringsError):
            asyncio.run(Runner.run(ctx))
        assert FiringCounts.of_transition(net, "Inc") == Counts()

    def test_a_failed_fire_command_spends_the_fuse(self):
        net = _two_lanes(good=[1], bad=[2])
        NetOperations.switch_off(net, "Inc")

        async def go():
            ctx = RunContext(net=net, inbox=asyncio.Queue(), error_after_n_firings=1)
            ctx.inbox.put_nowait(Fire("Refuse"))
            assert Runner.drain_inbox(ctx) == 1, "launched; its failure is its outcome, as it lands"
            [failed] = await land_in_flight(net)
            assert failed.outcome is not None and isinstance(failed.outcome.error, TransitionFailedError)
            ctx.inbox.put_nowait(Fire("Refuse"))
            with pytest.raises(TooManyFiringsError):
                Runner.drain_inbox(ctx)
            return ctx

        ctx = asyncio.run(go())
        assert ctx.n_launched == 1
        assert FiringCounts.of_transition(net, "Refuse") == Counts(reserved=1, launched=1, failed=1)

    def test_a_landed_fire_command_is_tallied(self):
        net = _make_increment_net([1, 2])

        async def go():
            ctx = RunContext(net=net, inbox=asyncio.Queue())
            ctx.inbox.put_nowait(Fire("Inc"))
            assert Runner.drain_inbox(ctx) == 1
            return ctx

        assert asyncio.run(go()).n_launched == 1


# --- on the wire -------------------------------------------------------------------------------


@petri_net(name="lanes")
def lanes() -> Net:
    """Two lanes: ``Inc`` lands twice, ``Refuse`` fails once."""
    return _two_lanes(good=[1, 2], bad=[3])


class _Wire:
    """The protocol runner's owner, every launch landed at once."""

    def __init__(self):
        self.owner = Owner(Registry.from_factories([lanes]))
        self.next_id = 0

    async def send(self, method, params=None):
        self.next_id += 1
        request = {"id": str(self.next_id), "method": method}
        if params is not None:
            request["params"] = params
        out = await self.owner.handle(request)
        lines = list(out.lines)
        queue = list(out.launches)
        while queue:
            out = await self.owner.completed(await queue.pop(0).coroutine)
            lines.extend(out.lines)
            queue.extend(out.launches)
        return lines


class TestOnTheWire:

    def test_the_state_tells_the_counts_of_the_net_and_of_each_transition_and_a_reset_zeroes_them(self):
        async def go():
            wire = _Wire()
            await wire.send("load", {"net": "lanes", "params": {}})
            for _ in range(3):
                await wire.send("fire", {"wait": True})
            state = (await wire.send("get_state"))[-1]["result"]
            launched = [line for line in await wire.send("reset") if line.get("method") == "reloaded"]
            after = (await wire.send("get_state"))[-1]["result"]
            step = await wire.send("fire", {"wait": True})
            return state, launched, after, step

        state, reloaded, after, step = asyncio.run(go())
        assert state["progress"]["counts"] == {"reserved": 3, "launched": 3, "landed": 2, "failed": 1}
        assert "step_count" not in state["progress"] and "fired_counts" not in state["progress"]
        assert state["transitions"]["Inc"]["counts"] == {"reserved": 2, "launched": 2, "landed": 2, "failed": 0}
        assert state["transitions"]["Refuse"]["counts"] == {"reserved": 1, "launched": 1, "landed": 0, "failed": 1}
        assert reloaded
        assert after["progress"]["counts"] == {"reserved": 0, "launched": 0, "landed": 0, "failed": 0}
        assert all(entry["counts"] == {"reserved": 0, "launched": 0, "landed": 0, "failed": 0} for entry in after["transitions"].values())
        # The firing ids go on through the reset.
        assert [line["params"]["firing"] for line in step if line.get("method") == "launched"] == [4]
