"""
Rewrite `models.TextChoices` / `models.IntegerChoices` base classes,
to classes from the `choices-factory-module` configured in pyproject.toml,
adding the import if necessary.
"""

from __future__ import annotations

import ast
from collections.abc import Iterable, MutableMapping
from functools import partial
from typing import TypeGuard
from weakref import WeakKeyDictionary

from tokenize_rt import Offset, Token

from django_upgrade.ast import (
    ast_start_offset,
    get_module_names,
    is_rewritable_import_from,
)
from django_upgrade.data import Fixer, State, TokenFunc
from django_upgrade.tokens import OP, extract_indent, find, insert

fixer = Fixer(
    __name__,
    min_version=(0, 0),
    # Skip migrations to avoid making frozen files depend on current code.
    condition=lambda state: (
        state.settings.choices_factory_module is not None
        and not state.looks_like_migrations_file
    ),
)

CHOICES_NAMES = frozenset(("TextChoices", "IntegerChoices"))


def _is_models_choices_base(node: ast.expr) -> TypeGuard[ast.Attribute]:
    return (
        isinstance(node, ast.Attribute)
        and node.attr in CHOICES_NAMES
        and isinstance(node.value, ast.Name)
        and node.value.id == "models"
    )


class Details:
    __slots__ = (
        "first_import_node",
        "rewritable_names",
        "insert_names",
        "insert_scheduled",
    )

    def __init__(self) -> None:
        self.first_import_node: ast.Import | ast.ImportFrom | None = None
        self.rewritable_names: set[str] = set()
        self.insert_names: set[str] = set()
        self.insert_scheduled = False


details_cache: MutableMapping[State, Details] = WeakKeyDictionary()


def get_details(state: State, module: ast.AST) -> Details:
    assert isinstance(module, ast.Module)
    try:
        return details_cache[state]
    except KeyError:
        pass

    details = Details()

    imported_names: set[str] = set()
    for node in module.body:
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            if isinstance(node, ast.ImportFrom) and node.module == "__future__":
                continue
            if details.first_import_node is None:
                details.first_import_node = node
            if (
                isinstance(node, ast.ImportFrom)
                and node.module == state.settings.choices_factory_module
                and is_rewritable_import_from(node)
            ):
                imported_names.update(
                    alias.name for alias in node.names if alias.asname is None
                )

    # `nested_imported_names` are the same names imported outside the module scope,
    # typically in an `if TYPE_CHECKING:` block. They are not runtime bindings, so a
    # top level import is still needed, but they are the same objects, not a collision.
    nested_imported_names: set[str] = set()
    used_names: set[str] = set()
    for sub_node in ast.walk(module):
        if isinstance(sub_node, ast.ClassDef):
            used_names.update(
                base.attr for base in sub_node.bases if _is_models_choices_base(base)
            )
        elif (
            isinstance(sub_node, ast.ImportFrom)
            and sub_node.module == state.settings.choices_factory_module
            and is_rewritable_import_from(sub_node)
        ):
            nested_imported_names.update(
                alias.name for alias in sub_node.names if alias.asname is None
            )

    module_names = get_module_names(module)
    for name in used_names:
        if name in imported_names:
            details.rewritable_names.add(name)
        elif name not in module_names or name in nested_imported_names:
            details.rewritable_names.add(name)
            details.insert_names.add(name)

    details_cache[state] = details
    return details


@fixer.register(ast.ClassDef)
def visit_ClassDef(
    state: State,
    node: ast.ClassDef,
    parents: tuple[ast.AST, ...],
) -> Iterable[tuple[Offset, TokenFunc]]:
    if (
        any(_is_models_choices_base(base) for base in node.bases)
        and (
            "models" in state.from_imports["django.db"]
            or "models" in state.from_imports["django.contrib.gis.db"]
        )
        and (details := get_details(state, parents[0])).first_import_node is not None
    ):
        for base in node.bases:
            if _is_models_choices_base(base) and base.attr in details.rewritable_names:
                yield ast_start_offset(base), remove_models_prefix
                if details.insert_names and not details.insert_scheduled:
                    details.insert_scheduled = True
                    assert state.settings.choices_factory_module is not None
                    yield (
                        ast_start_offset(details.first_import_node),
                        partial(
                            add_import,
                            module=state.settings.choices_factory_module,
                            names=sorted(details.insert_names),
                        ),
                    )


def remove_models_prefix(tokens: list[Token], i: int) -> None:
    j = find(tokens, i, name=OP, src=".")
    del tokens[i : j + 1]


def add_import(tokens: list[Token], i: int, *, module: str, names: list[str]) -> None:
    j, indent = extract_indent(tokens, i)
    insert(tokens, j, new_src=f"{indent}from {module} import {', '.join(names)}\n")
