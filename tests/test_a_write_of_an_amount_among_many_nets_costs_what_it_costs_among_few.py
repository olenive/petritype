"""A write to a quantitative place of one net among many costs what it costs among few: the
calls it makes in the library's own code are counted (``counting_calls``), as
``test_one_net_among_many_costs_what_it_costs_among_few`` counts those of a write of tokens."""

import pytest

from counting_calls import library_calls
from petritype import NestedNets, Net, NetOperations, Place, QuantitativePlace

pytestmark = pytest.mark.counts_calls


def yard(size: int) -> Net:
    return NetOperations.build([Place("Vats", Net, [
        NetOperations.build([QuantitativePlace("Vat", "real", 1.0, port=True)]) for _ in range(size)
    ], nested=True, stepping="passive")], exposed=True, record_events=True)


@pytest.mark.parametrize("write", [NestedNets.add_amount, NestedNets.remove_amount, NestedNets.set_amount])
def test_a_write_among_many_nets_makes_the_calls_it_makes_among_few(write):
    def calls(size: int, at: int) -> int:
        net = yard(size)
        inner = net.place("Vats").tokens[at]
        write(inner, "Vat", 0.25)
        with library_calls() as count:
            write(inner, "Vat", 0.25)
        assert len(net.drain_events()) in (2, 4)
        return count.calls

    few = calls(3, 1)
    assert [calls(1000, at) for at in (0, 500, 999)] == [few] * 3
