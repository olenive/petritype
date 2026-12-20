"""A transition function's arguments agree with its transition's input arcs and
constants when the net is built, as in the Rust library, where the transition
function's type is fixed by its arcs. A transition function is handed, by keyword,
the tokens of each input arc that takes or reads under the arc's name, the
transition's constants, the net's parameters it names and its firing as ``firing``.
Refused: an argument with no default that none of these supplies, a positional-only
one included; an arc that takes or reads, or a constant, under a name no argument
receives, unless the transition function accepts any keyword; and an input arc named
as a constant, or a constant named as a net parameter, whatever the signature. An
argument with a default needs nothing. The signature is read as Python reads it, of
a ``functools.partial``, a callable object and an async function too; a transition
function whose signature cannot be read is not checked, and a mismatch fails its
firing."""

import asyncio
import functools
import inspect
import re
from typing import Any, Callable

import pytest

from petritype import Arcs, FiringInfo, NetOperations, Place, Transition, TransitionFailedError
from firing_helpers import fire_and_land

ARGUMENT_REFUSED = (
    "transition 'Pack': the transition function's argument 'label' has no default, and nothing supplies it: a "
    "transition function is handed, by keyword, the tokens of each input arc that takes or reads, under the arc's name, "
    "the transition's constants, the net's parameters it names and its firing as 'firing'. Take or read a place under "
    "the name 'label', declare a constant or a net parameter of that name, or give the argument a default"
)
ARC_REFUSED = (
    "input arc 'label' from place 'Labels' to transition 'Pack': the arc hands the transition function its tokens under "
    "the name 'label', but the transition function has no argument 'label'. Give the function that argument, name the "
    "arc as one of its arguments, or have the function accept any keyword with **kwargs"
)

PARCEL = Arcs.take("parcel", "Parcels")
LABEL = Arcs.take("label", "Labels")


def packing(function: Callable, inputs: list, params: Any = None, **transition: Any):
    """A net whose ``Pack`` runs ``function`` with ``inputs``, from ``Parcels``
    (holding ``"box"``) and ``Labels`` (holding ``"fragile"``), into ``Packed``."""
    return NetOperations.build([
        Place("Parcels", str, ["box"]), Place("Labels", str, ["fragile"]), Place("Packed", str),
        Transition("Pack", function, inputs=inputs, outputs=[Arcs.output("packed", "Packed")], **transition),
    ], params=params, exposed=True)


def packed(net) -> list:
    """What ``Pack`` lands, once it has fired."""
    asyncio.run(fire_and_land(net))
    return net.place("Packed").tokens


def pack(parcel: str, label: str) -> str:
    return f"{parcel} {label}"


def pack_parcel(parcel: str) -> str:
    return parcel


class TestWhatIsRefused:

    def test_an_argument_nothing_supplies(self):
        with pytest.raises(TypeError, match=re.escape(ARGUMENT_REFUSED)):
            packing(pack, [PARCEL])

    def test_an_arc_that_takes_under_a_name_no_argument_receives(self):
        with pytest.raises(TypeError, match=re.escape(ARC_REFUSED)):
            packing(pack_parcel, [PARCEL, LABEL])

    def test_an_arc_that_reads_under_a_name_no_argument_receives(self):
        with pytest.raises(TypeError, match=re.escape(ARC_REFUSED)):
            packing(pack_parcel, [PARCEL, Arcs.read("label", "Labels")])

    def test_a_keyword_only_argument_nothing_supplies(self):
        def function(parcel: str, *, label: str) -> str:
            return parcel

        with pytest.raises(TypeError, match=re.escape(ARGUMENT_REFUSED)):
            packing(function, [PARCEL])

    def test_an_arc_named_as_a_positional_only_argument_since_a_transition_function_is_handed_its_tokens_by_keyword(self):
        def function(parcel: str, label: str, /) -> str:
            return parcel

        with pytest.raises(TypeError, match=re.escape(
            "input arc 'parcel' from place 'Parcels' to transition 'Pack': the transition function's argument 'parcel' "
            "is positional-only, but the arc hands the transition function its tokens by keyword. Make the argument one "
            "given by keyword, or wrap the function in one whose argument is"
        )):
            packing(function, [PARCEL, LABEL])

    def test_a_positional_only_argument_with_no_default(self):
        def function(label: str, /, parcel: str) -> str:
            return parcel

        with pytest.raises(TypeError, match=re.escape(
            "transition 'Pack': the transition function's argument 'label' is positional-only and has no default, so "
            "nothing supplies it: a transition function is handed everything by keyword. Make the argument one given by "
            "keyword, or give it a default"
        )):
            packing(function, [PARCEL])

    def test_an_argument_an_inhibitor_arc_is_named_as_keeps_the_inhibitor_arcs_words(self):
        with pytest.raises(TypeError, match="inhibitor arc 'label' from place 'Labels' to transition 'Pack': the "
                                            "transition function has an argument 'label', but an inhibitor arc hands "
                                            "it nothing and its name is no argument"):
            packing(pack, [PARCEL, Arcs.inhibit("label", "Labels")])

    def test_a_constant_no_argument_receives(self):
        with pytest.raises(TypeError, match=re.escape(
            "the constant 'label' of transition 'Pack': the transition hands its transition function the constant under "
            "the name 'label', but the transition function has no argument 'label'. Give the function that argument, "
            "name the constant as one of its arguments, or have the function accept any keyword with **kwargs"
        )):
            packing(pack_parcel, [PARCEL], kwargs={"label": "fragile"})

    def test_a_constant_named_as_a_positional_only_argument(self):
        def function(label: str = "plain", /, *, parcel: str) -> str:
            return parcel

        with pytest.raises(TypeError, match=re.escape(
            "the constant 'label' of transition 'Pack': the transition function's argument 'label' is positional-only, "
            "but the transition hands its transition function the constant by keyword. Make the argument one given by "
            "keyword, or wrap the function in one whose argument is"
        )):
            packing(function, [PARCEL], kwargs={"label": "fragile"})

    def test_an_arc_named_as_a_constant(self):
        """Before, the net built, and each firing raised a ``ValueError`` out of
        ``fire`` as the arc's token and the constant were merged, the firing left in
        flight with its token taken."""
        with pytest.raises(ValueError, match=re.escape(
            "input arc 'label' of transition 'Pack' is named as its constant 'label' is; the transition function takes "
            "one argument by that name. Name the arc or the constant otherwise"
        )):
            packing(pack, [PARCEL, LABEL], kwargs={"label": "fragile"})

    def test_an_inhibitor_arc_named_as_a_constant(self):
        def function(parcel: str, **rest: str) -> str:
            return parcel

        with pytest.raises(ValueError, match=re.escape(
            "input arc 'label' of transition 'Pack' is named as its constant 'label' is; the transition function takes "
            "one argument by that name. Name the arc or the constant otherwise"
        )):
            packing(function, [PARCEL, Arcs.inhibit("label", "Labels")], kwargs={"label": "fragile"})

    def test_a_constant_named_as_a_net_parameter(self):
        """Before, the net built and the constant was handed, the parameter never
        reaching the transition function."""
        with pytest.raises(ValueError, match=re.escape(
            "the constant 'label' of transition 'Pack' is named as the net parameter 'label' is; the transition "
            "function takes one argument by that name. Name the constant or the parameter otherwise"
        )):
            packing(pack, [PARCEL], params={"label": "by air"}, kwargs={"label": "fragile"})

    def test_a_constant_named_as_a_net_parameter_whatever_keywords_the_transition_function_accepts(self):
        def function(parcel: str, **rest: str) -> str:
            return parcel

        with pytest.raises(ValueError, match="is named as the net parameter 'label' is"):
            packing(function, [PARCEL], params={"label": "by air"}, kwargs={"label": "fragile"})

    def test_the_net_refuses_it_where_the_transition_alone_is_built(self):
        transition = Transition("Pack", pack, inputs=[PARCEL], outputs=[Arcs.output("packed", "Packed")])
        assert transition.inputs == (PARCEL,), "a net parameter of the net it is built into may supply 'label'"
        with pytest.raises(TypeError, match=re.escape(ARGUMENT_REFUSED)):
            NetOperations.build([Place("Parcels", str), Place("Packed", str), transition])


class TestWhatSuppliesAnArgument:

    def test_an_arc_that_takes(self):
        assert packed(packing(pack, [PARCEL, LABEL])) == ["box fragile"]

    def test_an_arc_that_reads(self):
        net = packing(pack, [PARCEL, Arcs.read("label", "Labels")])
        assert packed(net) == ["box fragile"] and net.place("Labels").tokens == ["fragile"]

    def test_a_constant_of_the_transition(self):
        assert packed(packing(pack, [PARCEL], kwargs={"label": "this way up"})) == ["box this way up"]

    def test_a_net_parameter(self):
        assert packed(packing(pack, [PARCEL], params={"label": "by air"})) == ["box by air"]

    def test_the_firing(self):
        def function(parcel: str, firing: FiringInfo) -> str:
            return f"{parcel} {firing.id}"

        assert packed(packing(function, [PARCEL])) == ["box 1"]

    def test_nothing_for_an_argument_with_a_default(self):
        def function(parcel: str, label: str = "plain", *, weight: int = 1) -> str:
            return f"{parcel} {label} {weight}"

        assert packed(packing(function, [PARCEL])) == ["box plain 1"]

    def test_nothing_for_args(self):
        def function(parcel: str, *rest: str) -> str:
            return f"{parcel} {len(rest)}"

        assert packed(packing(function, [PARCEL])) == ["box 0"]

    def test_any_keyword_receives_every_arc(self):
        def function(parcel: str, **rest: str) -> str:
            return f"{parcel} {sorted(rest.items())}"

        assert packed(packing(function, [PARCEL, LABEL])) == ["box [('label', 'fragile')]"]

    def test_any_keyword_receives_every_constant(self):
        def function(parcel: str, **rest: str) -> str:
            return f"{parcel} {sorted(rest.items())}"

        assert packed(packing(function, [PARCEL], kwargs={"label": "by air"})) == ["box [('label', 'by air')]"]

    def test_an_inhibitor_arc_needs_no_argument(self):
        net = packing(pack_parcel, [PARCEL, Arcs.inhibit("held", "Labels", count=2)])
        assert packed(net) == ["box"]


class TestTheFormsOfAFunction:

    def test_a_partial_that_fixes_an_argument_by_keyword_gives_it_a_default(self):
        assert packed(packing(functools.partial(pack, label="by sea"), [PARCEL])) == ["box by sea"]

    def test_a_partial_that_fixes_none_is_checked(self):
        with pytest.raises(TypeError, match=re.escape(ARGUMENT_REFUSED)):
            packing(functools.partial(pack), [PARCEL])

    def test_a_partial_that_fixes_an_argument_by_position_receives_no_arc_by_its_name(self):
        with pytest.raises(TypeError, match=re.escape(
            "input arc 'parcel' from place 'Parcels' to transition 'Pack': the arc hands the transition function its "
            "tokens under the name 'parcel', but the transition function has no argument 'parcel'"
        )):
            packing(functools.partial(pack, "crate"), [PARCEL, LABEL])

    def test_a_callable_object_is_checked_without_self(self):
        class Packer:
            def __call__(self, parcel: str, label: str) -> str:
                return f"{parcel} {label}"

        with pytest.raises(TypeError, match=re.escape(ARGUMENT_REFUSED)):
            packing(Packer(), [PARCEL])
        with pytest.raises(TypeError, match=re.escape(
            "input arc 'self' from place 'Parcels' to transition 'Pack': the arc hands the transition function its "
            "tokens under the name 'self', but the transition function has no argument 'self'"
        )):
            packing(Packer(), [PARCEL, LABEL, Arcs.take("self", "Parcels")])
        assert packed(packing(Packer(), [PARCEL, LABEL])) == ["box fragile"]

    def test_an_async_function_is_checked(self):
        async def function(parcel: str, label: str) -> str:
            return f"{parcel} {label}"

        async def parcel_alone(parcel: str) -> str:
            return parcel

        with pytest.raises(TypeError, match=re.escape(ARGUMENT_REFUSED)):
            packing(function, [PARCEL])
        with pytest.raises(TypeError, match=re.escape(ARC_REFUSED)):
            packing(parcel_alone, [PARCEL, LABEL])
        assert packed(packing(function, [PARCEL, LABEL])) == ["box fragile"]

    def test_one_whose_signature_cannot_be_read_is_not_checked_and_fails_its_firing(self):
        with pytest.raises(ValueError):
            inspect.signature(max)
        net = packing(max, [PARCEL], kwargs={"label": "fragile"})
        with pytest.raises(TransitionFailedError):
            asyncio.run(fire_and_land(net))
        assert net.place("Parcels").tokens == ["box"] and net.place("Packed").tokens == []
