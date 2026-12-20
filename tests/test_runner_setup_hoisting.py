"""Per-entry-point setup in the Runner loops.

Every Runner entry point builds the adjacency maps once at entry, then fires on
those maps: an N-firing sequential run pays the setup cost once, not N times. No
entry point sweeps the marking: a token is checked where it enters.
"""

import asyncio

import pytest

from petritype.core.net_components import (
    Arcs,
    Counts,
    FiringCounts,
    NetOperations,
    Transition,
    Place,
    MapPlaceNames,
)
from petritype.runtime import ExecutionMode, RunContext, Runner, SetTokens


def _chain_net(n_transitions: int, tokens: list[int]):
    """P0 -T1-> P1 -T2-> ... -Tn-> Pn, each transition passing its token through;
    P0 is the chain's port, where its input comes in."""

    def passthrough():
        async def function(x: int) -> int:
            return x

        return function

    components = [Place('P0', int, list(tokens), port=True)]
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


def _count_map_builds(monkeypatch) -> dict:
    """Wrap MapPlaceNames.to_places with a call counter — the proxy for
    how many times the per-run setup (maps + validation) was done."""
    calls = {'count': 0}
    original = MapPlaceNames.to_places

    def counting(net):
        calls['count'] += 1
        return original(net)

    monkeypatch.setattr(MapPlaceNames, 'to_places', counting)
    return calls


class TestSetupHoistedOncePerRun:
    @pytest.mark.asyncio
    async def test_sequential_run_builds_maps_once(self, monkeypatch):
        ctx = RunContext(net=_chain_net(10, [1]))
        calls = _count_map_builds(monkeypatch)
        summary = await Runner.run(ctx)
        assert summary.counts == Counts(reserved=10, launched=10, landed=10)
        assert calls['count'] == 1

    @pytest.mark.asyncio
    async def test_concurrent_run_builds_maps_once(self, monkeypatch):
        ctx = RunContext(net=_chain_net(10, [1]), mode=ExecutionMode.CONCURRENT)
        calls = _count_map_builds(monkeypatch)
        summary = await Runner.run(ctx)
        assert summary.counts == Counts(reserved=10, launched=10, landed=10)
        assert calls['count'] == 1

    @pytest.mark.asyncio
    async def test_set_tokens_mid_run_lands_on_the_hoisted_maps(self):
        # SetTokens rebinds place.tokens on the node object the hoisted maps
        # reference, so a replacement enqueued mid-run is consumed without any
        # map rebuild.
        net = _chain_net(1, [1])
        inbox = asyncio.Queue()
        injected = {'done': False}

        def refill(_event, _path, g):
            if not injected['done'] and FiringCounts.of_transition(g, 'T1').landed == 1:
                injected['done'] = True
                inbox.put_nowait(SetTokens('P0', [5]))

        NetOperations.observe(net, refill)
        ctx = RunContext(net=net, inbox=inbox)
        summary = await Runner.run(ctx)
        assert summary.transition_counts == {'T1': Counts(reserved=2, launched=2, landed=2)}
        assert net.place_named('P1').tokens == [1, 5]


class TestTheMarkingCannotBeCorrupted:
    """Construction rejects bad initial tokens, and a place's list is read-only
    afterwards, so no entry point sweeps the marking before it fires."""

    @pytest.mark.asyncio
    async def test_a_caller_cannot_put_a_mistyped_token_and_a_run_fires_as_built(self):
        net = _chain_net(1, [1])
        with pytest.raises(TypeError, match='P0'):
            net.place_named('P0').tokens.append('rogue')  # int place
        summary = await Runner.run(RunContext(net=net, mode=ExecutionMode.CONCURRENT))
        assert summary.transition_counts == {'T1': Counts(reserved=1, launched=1, landed=1)}
        assert net.place_named('P1').tokens == [1]
