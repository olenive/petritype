"""How a model with a union of classes among its fields is written as JSON and read: each value of such a
union that is one of its models under its class's name, ``{"item": {"Refund": {"amount": 5}}}``, as a token
of such a union is at a place of its own (``JsonTypes.told_by_name``). Pydantic writes the fields alone.

Pydantic makes a class's validator and serializer from one schema (``TypeAdapter.core_schema``). For a class
with such a union, at any depth, they are made here from a copy of that schema in which each such union
is another node (``_UnionNodes``). The class, and what its own ``model_dump_json`` gives, are as they were, and a class with no
such union has none of this (``UnionSchemas.writer``)."""

from __future__ import annotations

import functools
import json
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Optional

from pydantic import BaseModel, TypeAdapter
from pydantic_core import PydanticCustomError, PydanticSerializationUnexpectedValue, SchemaSerializer, SchemaValidator, core_schema

from petritype.core.characters import JsonWords
from petritype.core.net_components import Net

# What a node of a schema holds other nodes under: one, or several in a list, or by name.
_ONE = (
    "schema", "items_schema", "keys_schema", "values_schema", "extras_schema", "extras_keys_schema",
    "lax_schema", "strict_schema", "json_schema", "python_schema",
)
_SEVERAL = ("items_schema", "choices", "fields", "steps")
# The nodes that ask a function about what another node reads.
_FUNCTIONS = ("function-before", "function-after", "function-wrap")
# Pydantic writes a NaN that a function gives as ``null`` unless told so; ``RealTexts`` gives its text.
_CONFIG = core_schema.CoreConfig(ser_json_inf_nan="constants")


@dataclass(frozen=True)
class _Union:
    """A union of a schema with two or more models among its members: ``models``, each with its node, in the
    order declared, the nodes of the ``others``, and whether ``None`` is a member (``nothing``)."""

    models: tuple[tuple[type[BaseModel], Any], ...]
    others: tuple[Any, ...]
    nothing: bool

    def twice(self) -> Optional[str]:
        """The name two of its models have, if two have one."""
        names = [model.__name__ for model, _node in self.models]
        return next((name for at, name in enumerate(names) if name in names[:at]), None)


class ClassNames:
    """Words of a union whose models are written under their names."""

    @staticmethod
    def expected(names: Sequence[str], others: Sequence[str]) -> str:
        """What a value of the union is given as: ``an object with one key, "Sale" or "Refund"``, each of
        ``names`` in the order declared, then the ``others``, in words."""
        *first, last = map(JsonWords.of, names)
        return ", or ".join([f"an object with one key, {', '.join(first)} or {last}", *others])


class _Nodes:
    """Functions of the nodes of a pydantic schema. ``known`` are its definitions, by their references."""

    @staticmethod
    def definitions(schema: Any) -> tuple[Any, dict[str, Any]]:
        """The node a schema is of, and its definitions."""
        if schema["type"] != "definitions":
            return schema, {}
        return schema["schema"], {each["ref"]: each for each in schema["definitions"]}

    @staticmethod
    def meant(node: Any, known: Mapping[str, Any]) -> Any:
        """``node``, or the definition it refers to."""
        while node["type"] == "definition-ref" and "serialization" not in node:
            node = known[node["schema_ref"]]
        return node

    @staticmethod
    def model(node: Any, known: Mapping[str, Any]) -> Optional[Any]:
        """The node of the model that ``node`` reads, a validator of the program's around it or not, which
        is written as its class is; ``None`` where it reads none, a ``Net``, or one that a field writes in
        a way of its own."""
        node = _Nodes.meant(node, known)
        while node["type"] in _FUNCTIONS and "serialization" not in node:
            node = _Nodes.meant(node["schema"], known)
        if node["type"] != "model" or issubclass(node["cls"], Net):
            return None
        own = node.get("serialization")
        return node if own is None or own == UnionSchemas.node(node["cls"]).get("serialization") else None

    @staticmethod
    def union(node: Any, known: Mapping[str, Any]) -> Optional[_Union]:
        """``node`` as a union of two or more models, or ``None`` where it is none."""
        if node["type"] not in ("union", "tagged-union"):
            return None
        models: dict[type[BaseModel], Any] = {}
        others: list[Any] = []
        nothing = False
        for member in _Nodes._members(node, known):
            model = _Nodes.model(member, known)
            if member["type"] == "none":
                nothing = True
            elif model is None:
                others.append(member)
            else:
                models.setdefault(model["cls"], member)
        return _Union(tuple(models.items()), tuple(others), nothing) if len(models) > 1 else None

    @staticmethod
    def _members(node: Any, known: Mapping[str, Any]) -> Iterator[Any]:
        """The members of ``node``, a union or not, those of each union among them included."""
        meant = _Nodes.meant(node, known)
        if "serialization" not in meant:
            if meant["type"] in ("union", "tagged-union"):
                choices = meant["choices"]
                for each in choices.values() if isinstance(choices, dict) else choices:
                    yield from _Nodes._members(each[0] if isinstance(each, tuple) else each, known)
                return
            if meant["type"] == "nullable":
                yield {"type": "none"}
                yield from _Nodes._members(meant["schema"], known)
                return
        yield node

    @staticmethod
    def writes_itself(node: Any) -> bool:
        """Whether a function of the program's, or a format, writes what ``node`` reads, without asking
        pydantic for it."""
        return "serialization" in node and node["serialization"]["type"] != "function-wrap"

    @staticmethod
    def within(node: Any) -> Iterator[Any]:
        """The nodes that ``node`` holds."""
        for key in _ONE:
            if isinstance(node.get(key), dict):
                yield node[key]
        for key in _SEVERAL:
            several = node.get(key)
            if isinstance(several, (list, dict)) and not (isinstance(several, dict) and "type" in several and key != "fields"):
                for each in several.values() if isinstance(several, dict) else several:
                    each = each[0] if isinstance(each, tuple) else each
                    if isinstance(each, dict):  # a dataclass says its fields as names too
                        yield each

    @staticmethod
    def unions(node: Any, known: Mapping[str, Any]) -> Iterator[_Union]:
        """Each union of two or more models in ``node``, at any depth, but not in a net, nor in what the
        program writes itself."""
        seen: set[int] = set()
        nodes = [node]
        while nodes:
            node = _Nodes.meant(nodes.pop(), known)
            if id(node) in seen or _Nodes.writes_itself(node) or (node["type"] == "model" and issubclass(node["cls"], Net)):
                continue
            seen.add(id(node))
            found = _Nodes.union(node, known)
            if found is not None:
                yield found
            nodes += _Nodes.within(node)

    @staticmethod
    def words(node: Any, known: Mapping[str, Any]) -> str:
        """The type that ``node`` reads, in words, as an annotation spells it where it can."""
        node = _Nodes.meant(node, known)
        kind = node["type"]
        if kind in ("model", "dataclass"):
            return node["cls"].__name__
        if kind == "literal":
            return f"Literal[{', '.join(map(repr, node['expected']))}]"
        if kind in ("list", "set", "frozenset"):
            return f"{kind}[{_Nodes.words(node['items_schema'], known)}]" if "items_schema" in node else kind
        if kind == "dict" and "keys_schema" in node and "values_schema" in node:
            return f"dict[{_Nodes.words(node['keys_schema'], known)}, {_Nodes.words(node['values_schema'], known)}]"
        return _Nodes.words(node["schema"], known) if kind in _FUNCTIONS else kind


class _UnionNodes:
    """Functions that copy a schema with each union of two or more models in it written and read by name.

    Pydantic takes the validator and the serializer that a class has for a model within another schema,
    whatever that schema says of it. So a model with such a union in it is a node there that asks its
    class's own of ``UnionSchemas``, and only the schema of the class itself says its fields."""

    @staticmethod
    def copy(node: Any, known: Mapping[str, Any]) -> Any:
        """``node`` so, or ``node`` itself where nothing in it changes."""
        if _Nodes.writes_itself(node) or node["type"] == "definition-ref":
            return node
        if "serialization" in node:
            around = dict(node["serialization"])
            bare = {key: value for key, value in node.items() if key != "serialization"}
            changed = _UnionNodes.copy(bare, known)
            if changed is bare:
                return node
            return {**changed, "serialization": {**around, "schema": {**changed, "ref": None} if "ref" in changed else changed}}
        if node["type"] == "model":
            return node if issubclass(node["cls"], Net) or not UnionSchemas.has_unions(node["cls"]) else _UnionNodes._asked(node)
        union = _Nodes.union(node, known)
        if union is not None:
            return _UnionNodes._by_name(node, union, known)
        if node["type"] == "nullable":
            union = _Nodes.union(_Nodes.meant(node["schema"], known), known)
            if union is not None:
                return {**node, "schema": _UnionNodes._by_name({}, union, known, or_null=True)}
        return _UnionNodes._within(node, known)

    @staticmethod
    def _within(node: Any, known: Mapping[str, Any]) -> Any:
        """``node`` with a copy of each node it holds, or ``node`` itself where none changes."""
        changed = {}
        for key in _ONE:
            if isinstance(node.get(key), dict):
                changed[key] = _UnionNodes.copy(node[key], known)
        for key in _SEVERAL:
            several = node.get(key)
            if key in changed or not isinstance(several, (list, dict)):
                continue

            def each(held: Any) -> Any:
                if isinstance(held, tuple):
                    return (_UnionNodes.copy(held[0], known), *held[1:])
                return _UnionNodes.copy(held, known) if isinstance(held, dict) else held

            if isinstance(several, dict):
                copied: Any = {name: each(held) for name, held in several.items()}
                same = all(copied[name] is held for name, held in several.items())
            else:
                copied = [each(held) for held in several]
                same = all(one is held or (isinstance(held, tuple) and one[0] is held[0]) for one, held in zip(copied, several))
            changed[key] = several if same else copied
        if all(changed[key] is node[key] for key in changed):
            return node
        # Of a dataclass of pydantic's own too, pydantic takes what the class has, but not of one that says this.
        own = {"generic_origin": node["cls"]} if node["type"] == "dataclass" else {}
        return {**node, **changed, **own}

    @staticmethod
    def _asked(node: Any) -> Any:
        """The node that reads and writes a model as its class's own validator and serializer do."""
        model = node["cls"]

        def read(given: Any, info: Any) -> Any:
            return _UnionNodes._read(model, given, info.context)

        read.__name__ = read.__qualname__ = model.__name__  # by which pydantic says where a value is wrong
        return {
            **({"ref": node["ref"]} if "ref" in node else {}),
            **core_schema.with_info_plain_validator_function(
                read,
                serialization=core_schema.plain_serializer_function_ser_schema(
                    lambda value, info: _UnionNodes._written(model, value, info), info_arg=True,
                ),
            ),
        }

    @staticmethod
    def _read(model: type[BaseModel], given: Any, context: Any) -> Any:
        """The ``model`` that ``given``, read from JSON, gives, or itself, where a validator of the program's made
        it one."""
        fields = UnionSchemas.fields(model).validator
        try:
            text = json.dumps(given)
        except (TypeError, ValueError):  # a validator before it gave what JSON does not hold
            return fields.validate_python(given, strict=True, context=context)
        return fields.validate_json(text, strict=True, context=context)

    @staticmethod
    def _written(model: type[BaseModel], value: Any, info: Any) -> Any:
        """``value`` as ``model`` is written; pydantic's own refusal, which a union around it takes for no
        value of this member, where it is none."""
        if not isinstance(value, model):
            raise PydanticSerializationUnexpectedValue(f"Expected `{model.__name__}`")
        return UnionSchemas.serializer(model).to_python(value, mode=info.mode, by_alias=info.by_alias, context=info.context)

    @staticmethod
    def _by_name(node: Any, union: _Union, known: Mapping[str, Any], or_null: bool = False) -> Any:
        """The node of ``union`` in the place of ``node``. ``or_null``: a node around it takes ``null``."""
        twice = union.twice()
        if twice is not None:
            raise ValueError(UnionSchemas.named_twice(twice))
        models = {model: model.__name__ for model, _node in union.models}
        others = [_Nodes.words(each, known) for each in union.others] + (["null"] if or_null or union.nothing else [])
        expected = ClassNames.expected([*models.values()], others)
        named = {*models.values()}
        # Where pydantic says what is wrong, it names each member it tried.
        classes = " | ".join(models.values())
        any_other = " | ".join([classes, *others])

        def tag(given: Any) -> str:
            name = next(iter(given)) if isinstance(given, dict) and len(given) == 1 else None
            return name if name in named else any_other

        def unnamed(given: Any) -> Any:
            if type(given) in models:  # which a validator of the program's made of it
                return given
            raise PydanticCustomError("class_name", "{said}", {"said": f"expected {expected}, got {JsonWords.of(given)}"})

        def write(value: Any, handler: Callable[[Any], Any], info: Any) -> Any:
            nearest = next((each for each in type(value).__mro__ if each in models), None)
            return handler(value) if nearest is None else {models[nearest]: _UnionNodes._written(nearest, value, info)}

        rest = [_UnionNodes.copy(each, known) for each in (*union.others, *([{"type": "none"}] if union.nothing else []))]
        choices: dict[Any, Any] = {
            model.__name__: _UnionNodes._under(model.__name__, _UnionNodes.copy(member, known)) for model, member in union.models
        }
        choices[any_other] = core_schema.union_schema(
            [(core_schema.no_info_plain_validator_function(unnamed), classes), *([(core_schema.union_schema(rest), "another type")] if rest else [])],
            mode="left_to_right",
        )
        return {
            **{key: node[key] for key in ("ref", "metadata") if key in node},
            **core_schema.tagged_union_schema(
                choices, tag,
                serialization=core_schema.wrap_serializer_function_ser_schema(
                    write, info_arg=True, schema=core_schema.union_schema(rest) if rest else core_schema.any_schema(),
                ),
            ),
        }

    @staticmethod
    def _under(name: str, member: Any) -> Any:
        """The node that reads ``member`` from an object with the one key ``name``."""
        return core_schema.no_info_after_validator_function(
            lambda given: given[name],
            core_schema.typed_dict_schema({name: core_schema.typed_dict_field(member)}, extra_behavior="forbid"),
        )


@dataclass(frozen=True)
class _Made:
    """What is made of a copied schema."""

    validator: SchemaValidator
    serializer: SchemaSerializer


class UnionSchemas:
    """Functions that give what writes and reads a class, or another type, with a union of two or more
    models in its fields, each value that is one of them under its class's name."""

    @staticmethod
    def named_twice(name: str) -> str:
        """Why a type with a union in it of two models named ``name`` has no JSON form."""
        return f"two classes of a union in it are named {name}, the name by which JSON tells them apart"

    @staticmethod
    @functools.lru_cache(maxsize=None)
    def has_unions(model: type[BaseModel]) -> bool:
        """Whether a union of two or more models stands in the fields of ``model``, at any depth."""
        return any(True for _union in _Nodes.unions(*_Nodes.definitions(TypeAdapter(model).core_schema)))

    @staticmethod
    def lacking(model: type[BaseModel]) -> Optional[str]:
        """Why no JSON tells the values of ``model`` apart, in words: two models of one union in it have one
        name; ``None`` where it does."""
        if not UnionSchemas.has_unions(model):
            return None
        found = (each.twice() for each in _Nodes.unions(*_Nodes.definitions(TypeAdapter(model).core_schema)))
        name = next((name for name in found if name is not None), None)
        return None if name is None else UnionSchemas.named_twice(name)

    @staticmethod
    def node(model: type[BaseModel]) -> Any:
        """The node of ``model`` in its schema, without the validators of the program's around it."""
        node, known = _Nodes.definitions(TypeAdapter(model).core_schema)
        node = _Nodes.meant(node, known)
        while node["type"] != "model":
            node = _Nodes.meant(node["schema"], known)
        return node

    @staticmethod
    @functools.lru_cache(maxsize=None)
    def fields(model: type[BaseModel]) -> _Made:
        """What reads and writes ``model``, which has such a union, without the validators of the
        program's around it."""
        known = _Nodes.definitions(TypeAdapter(model).core_schema)[1]
        node = UnionSchemas.node(model)
        within = core_schema.definitions_schema(
            _UnionNodes.copy(node["schema"], known), [_UnionNodes.copy(each, known) for each in known.values()],
        )
        schema: Any = {**{key: value for key, value in node.items() if key != "ref"}, "schema": within}
        return _Made(SchemaValidator(schema), SchemaSerializer(schema, _CONFIG))

    @staticmethod
    @functools.lru_cache(maxsize=None)
    def serializer(model: type[BaseModel]) -> Any:
        """What writes ``model``: pydantic's own where no such union is in it."""
        return UnionSchemas.fields(model).serializer if UnionSchemas.has_unions(model) else TypeAdapter(model).serializer

    @staticmethod
    @functools.lru_cache(maxsize=None)
    def validator(model: type[BaseModel]) -> Optional[SchemaValidator]:
        """What reads ``model``, or ``None`` where no such union is in it, and pydantic's own does."""
        if not UnionSchemas.has_unions(model):
            return None
        schema = TypeAdapter(model).core_schema
        node, known = _Nodes.definitions(schema)
        return UnionSchemas.fields(model).validator if _Nodes.meant(node, known)["type"] == "model" else UnionSchemas.of_schema(schema)

    @staticmethod
    def of_schema(schema: Any) -> Optional[SchemaValidator]:
        """What reads the type of ``schema``, or ``None`` where no such union is in it."""
        node, known = _Nodes.definitions(schema)
        if not any(True for _union in _Nodes.unions(node, known)):
            return None
        return SchemaValidator(core_schema.definitions_schema(
            _UnionNodes.copy(node, known), [_UnionNodes.copy(each, known) for each in known.values()],
        ))
