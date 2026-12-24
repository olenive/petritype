"""``pytest --check-kept-answers`` runs the suite with every net checking what it keeps
between calls (``NetOperations.check_kept_answers``): each net is switched to check as
it is built, copied or unpickled, by a patch that lives in the tests alone. The tests
that count how often a function is asked are excused (``counts_calls``), since the check
asks each function again, and so are those whose key function reads what its token does
not hold (``reads_outside_its_token``), which the check finds.

``pytest --hold-back=functions`` or ``--hold-back=calls`` runs the suite with one side of
each race with a transition function on a thread slowed (``holding_back``)."""

import pytest

from holding_back import PLACES, hold_back
from petritype.core.net_components import Net, NetOperations


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        "--check-kept-answers", action="store_true", default=False,
        help="every net checks what it keeps against a fresh working out at every use",
    )
    parser.addoption(
        "--hold-back", choices=PLACES, default=None,
        help="slow transition functions on threads, or the calls that look at them, to find a test that races",
    )


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line(
        "markers", "counts_calls: the test counts how often a function is asked, which the check changes",
    )
    config.addinivalue_line(
        "markers", "reads_outside_its_token: a key function of the test reads what its token does not hold, "
        "which the check finds",
    )


@pytest.fixture(autouse=True)
def _one_side_is_held_back(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch):
    place = request.config.getoption("--hold-back")
    if place is not None:
        hold_back(place, monkeypatch)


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
