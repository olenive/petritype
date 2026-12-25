"""Every shipped module may only import the third-party packages its extra provides.

ci.yml import-smokes a base install, but that only catches *import-time*
violations: a lazy `import rustworkx` inside a function body ships happily and
fails at runtime for a base user. This walks the AST instead, so imports nested
in functions, methods and `if` blocks are caught too, and it runs locally.

The map below is the dependency contract. Widening an entry is a deliberate act:
it means that module now needs an extra it did not before.
"""

import ast
import sys
from pathlib import Path

import pytest

PACKAGE_ROOT = Path(__file__).resolve().parent.parent / "petritype"

# module path (relative to petritype/) -> third-party roots it may import
EXTRA_DEPENDENCIES = {
    "plotting": {"rustworkx", "PIL"},
    "marimo_controls.py": {"marimo"},
}
# pydantic_core is pydantic's own core, which pydantic installs and pins; a type of the
# library's own that pydantic validates (``Shared``) writes its schema in it.
BASE_DEPENDENCIES = {"pydantic", "pydantic_core"}
# What a module may import for a type checker alone, inside ``if TYPE_CHECKING:``, and
# never when run. typing_extensions is what pydantic itself requires on every Python; a
# type checker reads it for the default of ``Level``'s type parameter.
TYPE_CHECKING_ONLY = {"typing_extensions"}


def _is_type_checking(test: ast.expr) -> bool:
    """Whether an ``if`` asks ``TYPE_CHECKING`` or ``typing.TYPE_CHECKING``."""
    if isinstance(test, ast.Name):
        return test.id == "TYPE_CHECKING"
    return isinstance(test, ast.Attribute) and test.attr == "TYPE_CHECKING"


def _roots_of(source: str) -> tuple[set[str], set[str]]:
    """The top-level third-party module names a source imports, in two sets: those it
    imports when run, anywhere, function bodies included; and those it imports only
    inside the body of an ``if TYPE_CHECKING:``, which never runs."""
    when_run: set[str] = set()
    for_a_checker: set[str] = set()

    def visit(node: ast.AST, checking: bool) -> None:
        roots = for_a_checker if checking else when_run
        if isinstance(node, ast.Import):
            roots.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            if not node.level and node.module:      # a relative import is internal
                roots.add(node.module.split(".")[0])
        if isinstance(node, ast.If) and _is_type_checking(node.test):
            for child in node.body:
                visit(child, True)
            for child in node.orelse:
                visit(child, checking)
            return
        for child in ast.iter_child_nodes(node):
            visit(child, checking)

    visit(ast.parse(source), False)

    def third_party(roots: set[str]) -> set[str]:
        return {r for r in roots if r != "petritype" and r not in sys.stdlib_module_names}

    return third_party(when_run), third_party(for_a_checker) - third_party(when_run)


def _third_party_roots(path: Path) -> set[str]:
    """Every third-party module name the file imports when run, with those it imports for
    a type checker alone and that are not allowed there."""
    when_run, for_a_checker = _roots_of(path.read_text(encoding="utf-8"))
    return when_run | (for_a_checker - TYPE_CHECKING_ONLY)


def _allowed_for(path: Path) -> set[str]:
    relative = path.relative_to(PACKAGE_ROOT)
    allowed = set(BASE_DEPENDENCIES)
    for key, extra in EXTRA_DEPENDENCIES.items():
        if relative.parts[0] == key or relative.as_posix() == key:
            allowed |= extra
    return allowed


ALL_MODULES = sorted(PACKAGE_ROOT.rglob("*.py"))


def test_the_package_has_modules_to_check():
    """Guards against the glob silently matching nothing."""
    assert len(ALL_MODULES) > 10


@pytest.mark.parametrize("path", ALL_MODULES, ids=lambda p: str(p.name))
def test_module_only_imports_what_its_extra_provides(path):
    allowed = _allowed_for(path)
    used = _third_party_roots(path)
    forbidden = used - allowed
    assert not forbidden, (
        f"{path.relative_to(PACKAGE_ROOT)} imports {sorted(forbidden)}, which the "
        f"base install does not provide. Allowed here: {sorted(allowed)}. "
        "Either move the module behind an extra or add the dependency to the map."
    )


def test_core_never_reaches_for_an_extra():
    """The headline invariant, stated once so a failure reads clearly."""
    offenders = {}
    for path in PACKAGE_ROOT.rglob("*.py"):
        relative = path.relative_to(PACKAGE_ROOT)
        if relative.parts[0] in ("plotting",) or relative.as_posix() == "marimo_controls.py":
            continue
        extra_only = _third_party_roots(path) - BASE_DEPENDENCIES
        if extra_only:
            offenders[relative.as_posix()] = sorted(extra_only)
    assert not offenders, f"base install would break for: {offenders}"


def test_an_import_for_a_type_checker_alone_is_told_apart_from_one_made_when_run():
    """``typing_extensions`` is allowed inside ``if TYPE_CHECKING:`` and nowhere else:
    the same import in the ``else``, at the top of a module or in a function runs."""
    guarded = "import typing\nif typing.TYPE_CHECKING:\n    from typing_extensions import TypeVar\n"
    assert _roots_of(guarded) == (set(), {"typing_extensions"})
    for runs in (
        "from typing_extensions import TypeVar\n",
        "def f():\n    import typing_extensions\n",
        "from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n    pass\nelse:\n    import typing_extensions\n",
        "import typing\nif typing.TYPE_CHECKING:\n    import typing_extensions\nimport typing_extensions\n",
    ):
        assert _roots_of(runs)[0] == {"typing_extensions"}, runs


def test_no_module_imports_typing_extensions_when_run():
    """The base install declares pydantic alone, so nothing of the library may need
    typing_extensions when run, though pydantic brings it."""
    offenders = [
        str(path.relative_to(PACKAGE_ROOT))
        for path in ALL_MODULES
        if _roots_of(path.read_text(encoding="utf-8"))[0] & TYPE_CHECKING_ONLY
    ]
    assert offenders == []
