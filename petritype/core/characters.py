"""Text that can be saved and sent, and values as a sentence writes them. A Python string may hold half a character, a
surrogate alone (``"\\ud800"``), which cannot be written as UTF-8."""

import json
from collections.abc import Callable, Sequence
from typing import Any, Optional


class HalfCharacterError(ValueError):
    """What is to be written, or was given, holds half a character. The error UTF-8 gives is
    its cause."""


class Characters:
    """Functions that find half a character in text, and judge a name and other text."""

    @staticmethod
    def holds_half_a_character(text: str) -> bool:
        if text.isascii():  # noted in the string, so asked at no cost for its length
            return False
        try:
            text.encode()
        except UnicodeEncodeError:
            return True
        return False

    @staticmethod
    def escaped(text: str) -> str:
        """``text`` with each half of a character written out, ``\\ud83d``, and all else as it is."""
        return text.encode(errors="backslashreplace").decode() if Characters.holds_half_a_character(text) else text

    @staticmethod
    def half_at(
        value: Any, members: Callable[[Any], Sequence[tuple[Any, Any]]] = lambda _item: (),
    ) -> Optional[tuple[tuple[Any, ...], str]]:
        """The first text of ``value``, plain JSON nested to any depth, that holds half a
        character, a key of an object included, with the path to it; ``None`` where there
        is none. ``members`` gives what anything else in it holds, by name, or nothing."""
        if isinstance(value, (dict, list)):
            try:  # one pass at the speed of ``json``, for all but what holds one
                if not Characters.holds_half_a_character(json.dumps(value, ensure_ascii=False)):
                    return None
            except (TypeError, ValueError, RecursionError):  # no plain JSON
                pass
        stack: list[tuple[Any, Any]] = [(value, None)]  # with its path, as (the path before, the last step)
        while stack:
            item, path = stack.pop()
            if isinstance(item, str):
                if Characters.holds_half_a_character(item):
                    return Characters._steps(path), item
            elif isinstance(item, dict):
                for key in item:
                    for text in key if isinstance(key, tuple) else (key,):
                        if isinstance(text, str) and Characters.holds_half_a_character(text):
                            return Characters._steps((path, key)), text
                stack.extend([(member, (path, key)) for key, member in reversed(item.items())])
            elif isinstance(item, list):
                stack.extend([(item[at], (path, at)) for at in range(len(item) - 1, -1, -1)])
            else:
                stack.extend([(member, (path, name)) for name, member in reversed(members(item))])
        return None

    @staticmethod
    def _steps(path: Any) -> tuple[Any, ...]:
        steps = []
        while path is not None:
            path, step = path
            steps.append(step)
        return tuple(reversed(steps))

    @staticmethod
    def path_words(steps: tuple[Any, ...]) -> str:
        """A path as a sentence writes it: ``['a'][1]``."""
        return "".join([f"[{step!r}]" for step in steps])

    @staticmethod
    def half_in_json(value: Any) -> Optional[str]:
        """The path ``half_at`` finds in ``value``, in words, or ``None``."""
        found = Characters.half_at(value)
        return None if found is None else Characters.path_words(found[0])

    @staticmethod
    def ensure_whole(
        value: Any, what: str, members: Callable[[Any], Sequence[tuple[Any, Any]]] = lambda _item: (),
    ) -> None:
        """``HalfCharacterError`` where ``value``, plain JSON, holds half a character, saying
        where: ``what`` is the thing it is, for the message, and ``members`` as for ``half_at``."""
        found = Characters.half_at(value, members)
        if found is None:
            return
        steps, text = found
        try:
            text.encode()
        except UnicodeEncodeError as error:
            at = f" at {Characters.path_words(steps)}" if steps else ""
            raise HalfCharacterError(f"{what} holds half a character{at}") from error

    @staticmethod
    def half_behind(error: Optional[BaseException]) -> bool:
        """Whether ``error`` is a ``HalfCharacterError`` or was raised from one, at any remove."""
        while error is not None and not isinstance(error, HalfCharacterError):
            error = error.__cause__ or error.__context__
        return error is not None

    @staticmethod
    def shown_half(text: Any) -> Optional[str]:
        """``text`` as a refusal of it says, ``'a\\ud83d', which holds half a character``, cut to
        a readable length, or ``None`` where it holds none. What is no text is judged elsewhere."""
        if not isinstance(text, str) or not Characters.holds_half_a_character(text):
            return None
        shown = repr(text)
        return f"{shown if len(shown) <= 80 else shown[:77] + '...'}, which holds half a character"

    @staticmethod
    def unfit_text(text: Any, what: str) -> Optional[str]:
        """Why ``text`` cannot be ``what``, text of a net's definition or of a request, or
        ``None``: it holds half a character."""
        shown = Characters.shown_half(text)
        return None if shown is None else f"{what} is {shown}"

    @staticmethod
    def unfit_name(name: Any, what: str) -> Optional[str]:
        """Why ``name`` cannot name ``what``, or ``None``: it is empty, or holds half a
        character. A name may hold any whole character, and at least one."""
        if name == "":
            return f"{what} is named by the empty string; a name holds at least one character"
        if isinstance(name, str) and Characters.holds_half_a_character(name):
            return f"{what} is named {name!r}, which holds half a character"
        return None


class JsonWords:
    """A value of the net, of a request or of a saved form as a sentence for people writes it."""

    @staticmethod
    def of(value: Any) -> str:
        """``value`` as the wire writes it, in JSON's words: ``true``, ``null``, ``"red"``;
        as Python writes it where it has no JSON form."""
        try:
            words = json.dumps(value, ensure_ascii=False, allow_nan=False)
        except (TypeError, ValueError, RecursionError):
            return repr(value)
        return json.dumps(value) if Characters.holds_half_a_character(words) else words
