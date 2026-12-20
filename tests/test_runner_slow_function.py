"""What ``python -m petritype.runner`` writes while a slow transition function runs,
on the ``slow-function`` net (``tests/protocol_nets/slow_function.py``).

It pins the firing told at both its moments (PROTOCOL.md §6.3, §7.1). A ``fire``
is answered at launch: the runner writes ``launched``, so the
token ``Work`` takes leaves ``In`` on the wire at once, then ``enabled`` without
``Work``, which is in flight, and with the capacity in use, then the answer; while
its function sleeps the wire carries heartbeats naming ``Work``, and a ``get_state``
is answered from the marking as it stands; when the function returns the runner lands
it, woken by the return, and writes ``landed`` and ``enabled`` with ``Work`` back.

The process is spawned with ``Runner`` from ``test_runner_process.py`` (100 ms
heartbeat, stdout read on a thread). The timings are printed (``pytest -s``).
"""

import os
import time
from pathlib import Path

from test_runner_process import Runner

ROOT = Path(__file__).resolve().parent.parent
DELAY_S = 1.0


def is_heartbeat(line: dict) -> bool:
    return line.get("method") == "heartbeat"


def test_a_python_transition_function_is_launched_at_once_and_landed_when_it_returns(monkeypatch):
    # ``tests.protocol_nets.slow_function`` is imported from the repo root.
    monkeypatch.setenv("PYTHONPATH", os.pathsep.join(filter(None, [str(ROOT), os.environ.get("PYTHONPATH")])))
    runner = Runner("--module", "tests.protocol_nets.slow_function", heartbeat_ms=100)
    try:
        describe = runner.request("describe")
        assert [net["name"] for net in describe[-1]["result"]["nets"]] == ["slow-function"]
        load = runner.request("load", {"net": "slow-function", "params": {"delay_s": DELAY_S}, "threads": 4})
        assert load[-1]["result"]["status"] == "loaded"
        before = runner.request("get_state")[-1]["result"]
        first_job = before["marking"]["places"]["In"]["tokens"][0]["id"]

        sent = time.monotonic()
        fire_id = runner.send("fire")

        # The first line after ``fire`` is ``launched``, then ``enabled`` with
        # ``Work`` at degree 0, then the answer; a heartbeat may only race ahead of
        # them, never another notification.
        lines = runner.until(lambda line: not is_heartbeat(line))
        launched_at = time.monotonic() - sent
        launched = lines[-1]
        assert launched["method"] == "launched", lines
        assert launched["params"]["transition"] == "Work"
        assert launched["params"]["firing"] == 1
        assert launched["params"]["tokens"] == [{"arc": "job", "place": "In", "id": first_job, "does": "take"}]
        assert launched["params"]["marking_version"] == before["marking_version"] + 1
        lines = runner.until(lambda line: not is_heartbeat(line))
        enabled = lines[-1]
        assert enabled["method"] == "enabled", lines
        assert enabled["params"]["transitions"] == {"Work": {
            "enabling_degree": 0, "waiting_for_free_token": False, "firable": False, "waiting_for_thread": False,
        }}
        assert enabled["params"]["capacity"] == {"threads": 4, "in_use": [[1, 1]]}
        assert enabled["params"]["marking_version"] == launched["params"]["marking_version"]
        lines = runner.until(lambda line: line.get("id") == fire_id)
        answered_at = time.monotonic() - sent
        assert all(is_heartbeat(line) for line in lines[:-1]), lines
        assert lines[-1]["result"] == {"firings": [{"firing": 1, "transition": "Work"}],
                                       "marking_version": launched["params"]["marking_version"], "running": False}

        # While the function runs: answered at once, the marking as it stands.
        state_id = runner.send("get_state")
        lines = runner.until(lambda line: line.get("id") == state_id)
        assert all(is_heartbeat(line) for line in lines[:-1]), lines
        state = lines[-1]["result"]
        assert state["marking_version"] == launched["params"]["marking_version"]
        assert state["marking"]["places"]["In"]["count"] == 1
        assert state["marking"]["places"]["Out"]["count"] == 0
        assert first_job not in [token["id"] for token in state["marking"]["places"]["In"]["tokens"]]
        assert [entry["firing"] for entry in state["transitions"]["Work"]["in_flight"]] == [1]
        assert state["transitions"]["Work"]["enabled"] is False

        # Then heartbeats naming ``Work`` until the landing: ``landed``, then ``enabled``
        # with ``Work`` back.
        lines = runner.until(lambda line: not is_heartbeat(line))
        landed_at = time.monotonic() - sent
        beats, landed = lines[:-1], lines[-1]
        assert landed["method"] == "landed", lines
        assert landed["params"]["transition"] == "Work"
        assert landed["params"]["firing"] == 1
        assert [(entry["arc"], entry["place"]) for entry in landed["params"]["produced"]] == [("job", "Out")]
        assert landed["params"]["marking_version"] == launched["params"]["marking_version"] + 1
        assert beats, "no heartbeat while the function ran"
        assert all(line["params"]["in_flight"] == 1 and line["params"]["longest"]["transition"] == "Work"
                   for line in beats), beats
        lines = runner.until(lambda line: not is_heartbeat(line))
        enabled = lines[-1]
        assert enabled["method"] == "enabled", lines
        assert enabled["params"]["transitions"] == {"Work": {
            "enabling_degree": 1, "waiting_for_free_token": False, "firable": True, "waiting_for_thread": False,
        }}
        assert enabled["params"]["capacity"] == {"threads": 4, "in_use": []}
        assert enabled["params"]["marking_version"] == landed["params"]["marking_version"]

        print(
            f"\nlaunched after {launched_at * 1000:.1f} ms, fire answered after {answered_at * 1000:.1f} ms, "
            f"landed after {landed_at * 1000:.1f} ms"
        )
        assert launched_at < 0.3 * DELAY_S, f"launched came after {launched_at:.3f}s"
        assert answered_at < 0.3 * DELAY_S, f"fire answered after {answered_at:.3f}s"
        assert landed_at >= 0.8 * DELAY_S, f"landed after {landed_at:.3f}s"

        assert runner.request("shutdown")[-1]["result"] == {"status": "ok"}
        assert runner.finish() == 0
    finally:
        runner.kill()
