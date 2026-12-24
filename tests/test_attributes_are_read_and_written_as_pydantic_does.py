"""Reading and writing an attribute of a net, a place, a transition, a key or a subnet
place behaves as pydantic's own handling of it does, though the library reads and
writes the engine's private attributes (``_...``) straight from pydantic's store of
them (``__pydantic_private__``), which is faster.

An attribute a model does not have raises the same ``AttributeError`` in the same
words, private-looking or not. A private attribute not in the store raises pydantic's
error, from its ``KeyError``, and is kept once written. A model whose store is not
made yet, as ``__new__`` leaves it before pydantic's own construction or a copy or an
unpickling fills it, raises what pydantic raises, and gets its store at the first
write of a private attribute. Copies and pickles of a place and of a net keep their
private attributes as before.

The store is read directly only while no private attribute's default is a
descriptor, which pydantic would call in its place: none of the library's is."""

import copy
import pickle

import pytest

from petritype import Arcs, Counts, FiringCounts, Key, Net, NetOperations, Place, SubnetPlace, Transition
from petritype.core.net_components import PositionalArgsBaseModel


def echo(value: str) -> str:
    return value


def lettered(word: str) -> str:
    return word[0]


def built() -> Net:
    return NetOperations.build([
        Place("Words", str, ["ant", "bee"], keys={"letter": lettered}),
        Place("Heard", str),
        Transition("Echo", echo, inline=True, inputs=[Arcs.take("value", "Words")], outputs=[Arcs.output("o", "Heard")]),
    ])


def models() -> dict[str, object]:
    net = built()
    return {
        "Net": net,
        "Place": net.place("Words"),
        "Transition": net.transitions[0],
        "Key": Key(lettered, kind=str),
        "SubnetPlace": SubnetPlace("Level", NetOperations.build([Place("Lobby", int, port=True)])),
    }


@pytest.mark.parametrize("name", ["no_such", "_no_such", "__no_such__"])
@pytest.mark.parametrize("kind", ["Net", "Place", "Transition", "Key", "SubnetPlace"])
def test_an_attribute_a_model_does_not_have_raises_the_same_error_in_the_same_words(kind, name):
    model = models()[kind]

    with pytest.raises(AttributeError) as raised:
        getattr(model, name)

    assert str(raised.value) == f"{kind!r} object has no attribute {name!r}"
    assert (raised.value.name, raised.value.obj) == (name, model)
    assert (raised.value.__cause__, raised.value.__context__) == (None, None), "nothing chained to it"
    assert getattr(model, name, "absent") == "absent"
    assert not hasattr(model, name)


@pytest.mark.parametrize("kind, private, value", [("Net", "_gen", 3), ("Place", "_arrived", 5)])
def test_a_private_attribute_not_in_the_store_raises_pydantics_error_and_is_kept_once_written(kind, private, value):
    model = models()[kind]
    delattr(model, private)

    with pytest.raises(AttributeError) as raised:
        getattr(model, private)

    assert str(raised.value) == f"{kind!r} object has no attribute {private!r}"
    assert isinstance(raised.value.__cause__, KeyError) and raised.value.__cause__.args == (private,)
    setattr(model, private, value)
    assert getattr(model, private) == value


@pytest.mark.parametrize("model_class, private", [(Net, "_gen"), (Place, "_arrived")])
def test_a_model_whose_store_is_not_made_raises_what_pydantic_raises_and_gets_its_store_at_the_first_write(
    model_class, private,
):
    unmade = model_class.__new__(model_class)
    with pytest.raises(AttributeError) as unset:
        object.__getattribute__(unmade, "__pydantic_private__")
    with pytest.raises(AttributeError) as raised:
        getattr(unmade, private)
    assert str(raised.value) == str(unset.value), "Python's words for a slot not yet set, which vary by version"
    assert "'__pydantic_private__'" in str(raised.value)
    for name in ("no_such", "_no_such"):
        with pytest.raises(AttributeError) as unknown:
            getattr(unmade, name)
        assert str(unknown.value) == f"'{model_class.__name__}' object has no attribute {name!r}"

    setattr(unmade, private, 3)

    assert getattr(unmade, private) == 3
    assert object.__getattribute__(unmade, "__pydantic_private__") == {private: 3}

    emptied = model_class.__new__(model_class)
    object.__setattr__(emptied, "__pydantic_private__", None)
    with pytest.raises(TypeError, match="'NoneType' object is not subscriptable"):
        getattr(emptied, private)

    setattr(emptied, private, 4)

    assert getattr(emptied, private) == 4
    assert object.__getattribute__(emptied, "__pydantic_private__") == {private: 4}


@pytest.mark.asyncio
@pytest.mark.parametrize("how", ["copy", "deepcopy", "model_copy", "pickle"])
async def test_copies_and_pickles_of_a_place_and_a_net_keep_their_private_attributes(how):
    made = {
        "copy": copy.copy, "deepcopy": copy.deepcopy, "model_copy": lambda model: model.model_copy(),
        "pickle": lambda model: pickle.loads(pickle.dumps(model)),
    }[how]
    net = built()
    await NetOperations.fire(net, wait=True)
    place = net.place("Words")
    assert (list(place.tokens), place.token_ids, place._arrivals, place._arrived, place._net) == (
        ["bee"], (2,), [1], 2, net.net_id,
    )
    keys = [(token, keys) for token, keys, _carried in place._keys]

    copied = made(place)

    assert (list(copied.tokens), copied.token_ids, copied._arrivals, copied._arrived, copied._net) == (
        ["bee"], (2,), [1], 2, None,
    ), "a copy of a place belongs to no net"
    assert [(token, keys) for token, keys, _carried in copied._keys] == keys == [("bee", {"letter": "b"})]
    assert (copied._out, copied._coming) == (0, 0)

    twin = made(net)

    assert twin.net_id != net.net_id
    assert FiringCounts.of_net(twin) == Counts(reserved=1, launched=1, landed=1, failed=0)
    assert twin._next_firing_id == 2, "a copy numbers its firings on from its counts"
    assert (list(twin.place("Words").tokens), list(twin.place("Heard").tokens)) == (["bee"], ["ant"])
    assert all(each._net == twin.net_id for each in twin.places)
    assert net.place("Words")._net == net.net_id, "the net copied is as it was"


def test_no_private_attribute_of_the_librarys_models_has_a_descriptor_for_its_default():
    classes, unvisited = [Net], [PositionalArgsBaseModel]
    while unvisited:
        each = unvisited.pop()
        classes.append(each)
        unvisited.extend(each.__subclasses__())
    assert {Place, Transition, Key, SubnetPlace} <= set(classes)
    for each in classes:
        for name, attribute in each.__private_attributes__.items():
            default = attribute.default
            assert not any(hasattr(default, method) for method in ("__get__", "__set__", "__delete__")), (
                f"{each.__name__}.{name}"
            )
