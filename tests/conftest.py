"""Every test sees a system of ``SYSTEMS_NUMBER`` processors, whatever machine it runs
on, so a run whose capacity in threads is left to the system's number
(``BodyThreads.available``) has the same cap on every machine. A test of how that number
is read from the machine is marked ``reads_the_systems_number`` and reads it as the
library does. A runner started as a process of its own is not reached: a test that needs
more than one body at once there states ``threads`` in its ``load``.

``pytest --check-kept-answers`` runs the suite with every net checking what it keeps
between calls (``NetOperations.check_kept_answers``): each net is switched to check as
it is built, copied or unpickled, by a patch that lives in the tests alone. The tests
that count how often a function is asked are excused (``counts_calls``), since the check
asks each function again, and so are those whose key function reads what its token does
not hold (``reads_outside_its_token``), which the check finds."""

import pytest

from petritype.core.cpu_quota import CpuQuota
from petritype.core.net_components import BodyThreads, Net, NetOperations

# More than any test that leaves the cap to the system has bodies on threads at once, so
# each runs as it was written to, on a laptop and on a runner of 1 or 2 processors alike;
# a test about what happens at the cap states its own.
SYSTEMS_NUMBER = 8


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        "--check-kept-answers", action="store_true", default=False,
        help="every net checks what it keeps against a fresh working out at every use",
    )


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line(
        "markers", "counts_calls: the test counts how often a function is asked, which the check changes",
    )
    config.addinivalue_line(
        "markers", "reads_outside_its_token: a key function of the test reads what its token does not hold, "
        "which the check finds",
    )
    config.addinivalue_line(
        "markers", "reads_the_systems_number: the test is about how a run's default cap in threads is read from "
        "the machine, so it is not shown the fixed system every other test is",
    )


@pytest.fixture(autouse=True)
def _a_system_of_fixed_size(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch):
    if request.node.get_closest_marker("reads_the_systems_number") is None:
        monkeypatch.setattr(BodyThreads, "_counted", staticmethod(lambda: SYSTEMS_NUMBER))
        monkeypatch.setattr(CpuQuota, "of_this_process", staticmethod(lambda: None))
    yield


@pytest.fixture(autouse=True)
def _every_net_checks_what_it_keeps(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch):
    if not request.config.getoption("--check-kept-answers"):
        yield
        return
    if request.node.get_closest_marker("counts_calls") is not None:
        pytest.skip("counts how often a function is asked, which the check of what a net keeps changes")
    if request.node.get_closest_marker("reads_outside_its_token") is not None:
        pytest.skip("a key function reads what its token does not hold, which the check of what a net keeps finds")
    built, copied, unpickled = Net.model_post_init, Net.__deepcopy__, Net.__setstate__

    def checked_build(net, context, /):
        built(net, context)
        NetOperations.check_kept_answers(net)

    def checked_copy(net, memo=None):
        copy = copied(net, memo)
        NetOperations.check_kept_answers(copy)
        return copy

    def checked_unpickle(net, state):
        unpickled(net, state)
        NetOperations.check_kept_answers(net)

    monkeypatch.setattr(Net, "model_post_init", checked_build)
    monkeypatch.setattr(Net, "__deepcopy__", checked_copy)
    monkeypatch.setattr(Net, "__setstate__", checked_unpickle)
    yield
