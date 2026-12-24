"""Tests for the two firing limits and the `max_transitions` deprecation.

A limit: `Runner.run(ctx, stop_after_n_firings=N)` always returns a `RunSummary`;
`quiesced` distinguishes "nothing left to fire" from "the limit stopped this
call". Safety: `RunContext.error_after_n_firings` is a run-wide fuse checked
*before* firing/launching, so `TooManyFiringsError` means the net attempted
firing n+1 — firing exactly n and quiescing is not an error.
"""

import pytest
from pydantic import ValidationError

from petritype.core.net_components import (
    Arcs,
    Counts,
    FiringCounts,
    NetOperations,
    Transition,
    Place,
)
from petritype.runtime import (
    ExecutionMode,
    RunContext,
    Runner,
    RunSummary,
    TooManyFiringsError,
)
from firing_helpers import run_one


def _chain_net(n_transitions: int, tokens: list[int]):
    """P0 -T1-> P1 -T2-> ... -Tn-> Pn, each transition passing its token through."""

    def passthrough():
        async def function(x: int) -> int:
            return x

        return function

    components = [Place('P0', int, list(tokens))]
    for i in range(1, n_transitions + 1):
        components += [
            Transition(
                f'T{i}', passthrough(),
                inputs=[Arcs.take('x', f'P{i - 1}')],
                outputs=[Arcs.output(f"p{i}", f'P{i}')],
            ),
            Place(f'P{i}', int),
        ]
    return NetOperations.build(components)


class TestStopAfterNFirings:
    @pytest.mark.asyncio
    async def test_sequential_stop_reports_not_quiesced_and_resumes(self):
        net = _chain_net(3, [1])
        ctx = RunContext(net=net)
        first = await Runner.run(ctx, stop_after_n_firings=2)
        assert first.quiesced is False
        assert first.counts == Counts(reserved=2, launched=2, landed=2)
        once = Counts(reserved=1, launched=1, landed=1)
        assert first.transition_counts == {'T1': once, 'T2': once}
        second = await Runner.run(ctx, stop_after_n_firings=2)
        assert second.quiesced is True
        assert second.counts == Counts(reserved=1, launched=1, landed=1)
        assert second.transition_counts == {'T3': Counts(reserved=1, launched=1, landed=1)}
        assert net.place_named('P3').tokens == [1]

    @pytest.mark.asyncio
    async def test_unbounded_run_quiesces(self):
        summary = await Runner.run(RunContext(net=_chain_net(3, [1])))
        assert summary.quiesced is True
        assert summary.counts == Counts(reserved=3, launched=3, landed=3)

    @pytest.mark.asyncio
    async def test_stop_exactly_at_quiescence_is_honestly_unknown(self):
        # fired == stop_after_n_firings cannot distinguish cut-off from completion,
        # so the summary says False; the next call proves quiescence with 0 firings.
        net = _chain_net(3, [1])
        ctx = RunContext(net=net)
        first = await Runner.run(ctx, stop_after_n_firings=3)
        assert first.counts == Counts(reserved=3, launched=3, landed=3)
        assert first.quiesced is False
        second = await Runner.run(ctx)
        assert second.quiesced is True
        assert second.counts == Counts()
        assert second.transition_counts == {}

    @pytest.mark.asyncio
    async def test_concurrent_stop_caps_launches_and_resumes(self):
        net = _chain_net(3, [1])
        ctx = RunContext(net=net, mode=ExecutionMode.CONCURRENT)
        first = await Runner.run(ctx, stop_after_n_firings=2)
        assert first.quiesced is False
        assert first.counts == Counts(reserved=2, launched=2, landed=2)
        assert net.in_flight == set()  # capped launches still finish and deposit
        second = await Runner.run(ctx)
        assert second.quiesced is True
        assert net.place_named('P3').tokens == [1]

    @pytest.mark.asyncio
    async def test_paced_totals_match_unbounded_run(self):
        ctx = RunContext(net=_chain_net(3, [1, 2]))
        totals: dict[str, Counts] = {}
        while True:
            summary = await Runner.run(ctx, stop_after_n_firings=1)
            for name, counts in summary.transition_counts.items():
                total = totals.get(name, Counts())
                totals[name] = Counts(
                    reserved=total.reserved + counts.reserved,
                    launched=total.launched + counts.launched,
                    landed=total.landed + counts.landed,
                    failed=total.failed + counts.failed,
                )
            if summary.quiesced:
                break
        reference = await Runner.run(RunContext(net=_chain_net(3, [1, 2])))
        twice = Counts(reserved=2, launched=2, landed=2)
        assert totals == reference.transition_counts == {'T1': twice, 'T2': twice, 'T3': twice}

    @pytest.mark.asyncio
    async def test_stop_after_zero_fires_nothing(self):
        summary = await Runner.run(
            RunContext(net=_chain_net(1, [1])), stop_after_n_firings=0
        )
        assert summary.counts == Counts()
        assert summary.quiesced is False


class TestErrorAfterNFirings:
    @pytest.mark.asyncio
    async def test_sequential_fuse_raises_before_firing_n_plus_1(self):
        net = _chain_net(3, [1])
        ctx = RunContext(net=net, error_after_n_firings=2)
        with pytest.raises(TooManyFiringsError) as excinfo:
            await Runner.run(ctx)
        assert ctx.n_launched == 2
        once = Counts(reserved=1, launched=1, landed=1)
        assert FiringCounts.by_transition(net) == {'T1': once, 'T2': once, 'T3': Counts()}
        assert net.place_named('P2').tokens == [1]  # T3 never consumed anything
        summary = excinfo.value.summary
        assert summary is not None
        assert summary.quiesced is False
        assert summary.counts == Counts(reserved=2, launched=2, landed=2)
        assert summary.transition_counts == {'T1': once, 'T2': once}

    @pytest.mark.asyncio
    async def test_fuse_equal_to_quiescence_does_not_raise(self):
        ctx = RunContext(net=_chain_net(3, [1]), error_after_n_firings=3)
        summary = await Runner.run(ctx)
        assert summary.quiesced is True
        assert summary.counts == Counts(reserved=3, launched=3, landed=3)

    @pytest.mark.asyncio
    async def test_fuse_tally_spans_calls(self):
        ctx = RunContext(net=_chain_net(3, [1]), error_after_n_firings=2)
        await Runner.run(ctx, stop_after_n_firings=1)
        await Runner.run(ctx, stop_after_n_firings=1)  # spends the fuse, no attempt yet
        with pytest.raises(TooManyFiringsError):
            await Runner.run(ctx)

    @pytest.mark.asyncio
    async def test_concurrent_fuse_checks_before_launch(self):
        net = _chain_net(3, [1])
        ctx = RunContext(
            net=net, mode=ExecutionMode.CONCURRENT, error_after_n_firings=2
        )
        with pytest.raises(TooManyFiringsError) as excinfo:
            await Runner.run(ctx)
        once = Counts(reserved=1, launched=1, landed=1)
        assert FiringCounts.by_transition(net) == {'T1': once, 'T2': once, 'T3': Counts()}
        assert net.in_flight == set()
        assert excinfo.value.summary.counts == Counts(reserved=2, launched=2, landed=2)

    @pytest.mark.asyncio
    async def test_fuse_raises_out_of_run_indefinitely(self):
        # Without the fuse this net would keep firing (and the call never returns).
        ctx = RunContext(net=_chain_net(1, [1, 2, 3]), error_after_n_firings=2)
        with pytest.raises(TooManyFiringsError) as excinfo:
            await Runner.run_indefinitely(ctx)
        assert ctx.n_launched == 2
        assert excinfo.value.summary.transition_counts == {'T1': Counts(reserved=2, launched=2, landed=2)}

    @pytest.mark.asyncio
    async def test_step_past_spent_fuse_raises_before_firing(self):
        net = _chain_net(1, [1, 2])
        ctx = RunContext(net=net, error_after_n_firings=1)
        assert await run_one(ctx) == 1
        with pytest.raises(TooManyFiringsError) as excinfo:
            await run_one(ctx)
        assert FiringCounts.by_transition(net) == {'T1': Counts(reserved=1, launched=1, landed=1)}
        assert excinfo.value.summary.counts == Counts()

    @pytest.mark.asyncio
    async def test_idle_net_past_spent_fuse_does_not_raise(self):
        # The fuse blows on an *attempt*, not on being spent: a quiet net stays quiet.
        ctx = RunContext(net=_chain_net(1, [1]), error_after_n_firings=1)
        first = await Runner.run(ctx)  # fires exactly 1, quiesces
        assert first.quiesced is True
        second = await Runner.run(ctx)  # nothing enabled — spent fuse must not raise
        assert second.counts == Counts()
        assert second.quiesced is True


class TestRunSummary:
    def test_frozen(self):
        summary = RunSummary(quiesced=True, counts=Counts(), transition_counts={})
        with pytest.raises(ValidationError):
            summary.quiesced = False


