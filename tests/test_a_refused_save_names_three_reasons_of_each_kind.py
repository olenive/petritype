"""Of the reasons a save is refused for, the words name three of each kind and how many more
of it there are, a subnet's reasons among them, as a refused load's do: a reason of another
kind is never hidden behind many of one (rules/from-outside.md 2, 13)."""

import pytest

from petritype import Net, NetJson, NetOperations, Place, SubnetPlace, Templates

HALF = "will not encode as JSON: it holds half a character"
NO_TEMPLATE = "holds a net built without a template, so the net cannot be saved"


def notes(name: str, many: int) -> Place:
    """A place with ``many`` tokens no save writes."""
    return Place(name, str, ["\ud800"] * many)


def plain() -> Net:
    return NetOperations.build([Place("Seats", str)])


@pytest.fixture
def garage():
    """A template whose net holds, for ``bad``, that many tokens no save writes, and a
    subnet no template built."""
    Templates.register("Garage", lambda bad: NetOperations.build([notes("Notes", bad), SubnetPlace("Pit", plain())]))
    yield lambda bad: Templates.build("Garage", {"bad": bad})
    Templates.forget("Garage")


SAVES = {
    "save": NetJson.save, "export_marking": NetJson.export_marking, "the net's own": lambda net: net.export_marking(),
    "model_dump_json": lambda net: net.model_dump_json(),
}


def said(net: Net, save=NetJson.save, error: type[Exception] = ValueError) -> list[str]:
    with pytest.raises(error) as refused:
        save(net)
    return str(refused.value).split("; also, ")


@pytest.mark.parametrize("save", SAVES.values(), ids=SAVES)
def test_four_tokens_do_not_hide_a_subnet_no_template_built(save):
    told = said(NetOperations.build([notes("Notes", 4), SubnetPlace("Shed", plain())]), save)
    assert len(told) == 4
    assert told[0].endswith(f"token 1 of 'Notes' {HALF}") and told[2] == f"token 3 of 'Notes' {HALF}, and 1 more"
    assert told[3].endswith(f"subnet place 'Shed' {NO_TEMPLATE}")


def test_nor_a_place_whose_type_has_no_json_form():
    told = said(NetOperations.build([notes("Notes", 4), Place("Tools", set)]))
    assert told[3:] == ["place 'Tools' (<class 'set'>) has no JSON form, so the marking cannot be saved"]


def test_each_kind_says_its_own_more():
    sheds = [SubnetPlace(f"Shed {number}", plain()) for number in range(5)]
    told = said(NetOperations.build([notes("Notes", 4), *sheds]))
    assert len(told) == 6
    assert told[2].endswith(", and 1 more") and told[5] == f"subnet place 'Shed 2' {NO_TEMPLATE}, and 2 more"


def test_a_subnet_s_reasons_are_told_among_the_others_each_naming_its_subnet_place(garage):
    net = NetOperations.build([notes("Notes", 2), SubnetPlace("North", garage(2)), SubnetPlace("South", garage(1))])
    assert said(net) == [
        f"token 1 of 'Notes' {HALF}", f"token 2 of 'Notes' {HALF}",
        f"in subnet place 'North': token 1 of 'Notes' {HALF}, and 2 more",
        f"in subnet place 'North': subnet place 'Pit' {NO_TEMPLATE}",
        f"in subnet place 'South': subnet place 'Pit' {NO_TEMPLATE}",
    ]


def test_a_subnet_s_reason_that_leads_names_its_subnet_place(garage):
    around = NetOperations.build([SubnetPlace("Home", garage(0))], template="Street")
    told = said(NetOperations.build([SubnetPlace("Town", around)]), error=TypeError)
    assert told == [f"in subnet place 'Town': in subnet place 'Home': subnet place 'Pit' {NO_TEMPLATE}"]
