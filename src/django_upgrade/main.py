from __future__ import annotations

import argparse
import gc
import re
import sys
import tomllib
from collections.abc import Generator, Sequence
from contextlib import contextmanager
from importlib import metadata
from typing import Any, cast

from tokenize_rt import (
    UNIMPORTANT_WS,
    Token,
    reversed_enumerate,
    src_to_tokens,
    tokens_to_src,
)

from django_upgrade.ast import ast_parse
from django_upgrade.data import FIXERS, Settings, visit
from django_upgrade.tokens import DEDENT

SUPPORTED_TARGET_VERSIONS = {
    (1, 7),
    (1, 8),
    (1, 9),
    (1, 10),
    (1, 11),
    (2, 0),
    (2, 1),
    (2, 2),
    (3, 0),
    (3, 1),
    (3, 2),
    (4, 0),
    (4, 1),
    (4, 2),
    (5, 0),
    (5, 1),
    (5, 2),
    (6, 0),
    (6, 1),
}


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="django-upgrade")
    parser.suggest_on_error = True
    parser.add_argument(
        "filenames", nargs="+", help="Filenames to fix, or '-' for stdin."
    )
    parser.add_argument(
        "--target-version",
        default="auto",
        choices=[
            "auto",
            *[f"{major}.{minor}" for major, minor in sorted(SUPPORTED_TARGET_VERSIONS)],
        ],
        help="The version of Django to target.",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Only output files to change, do not change files.",
    )
    parser.add_argument(
        "--exit-zero-even-if-changed",
        action="store_true",
        help="Exit with a zero return code even if files have changed.",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=metadata.version("django-upgrade"),
        help="Show the version number and exit.",
    )
    parser.add_argument(
        "--only",
        action="append",
        type=fixer_type,
        help="Run only the selected fixers.",
    )
    parser.add_argument(
        "--skip",
        action="append",
        type=fixer_type,
        help="Skip the selected fixers.",
    )
    parser.add_argument(
        "--list-fixers", nargs=0, action=ListFixersAction, help="List all fixer names."
    )

    args = parser.parse_args(argv)

    config = load_pyproject()
    settings = Settings(
        target_version=get_target_version(args.target_version, config),
        only_fixers=set(args.only) if args.only else None,
        skip_fixers=set(args.skip) if args.skip else None,
        compat_imports=get_compat_imports(config),
        choices_factory_module=get_choices_factory_module(config),
    )

    ret = 0
    with gc_threshold(250_000):
        for filename in args.filenames:
            ret |= fix_file(
                filename,
                settings,
                exit_zero_even_if_changed=args.exit_zero_even_if_changed,
                check=args.check,
            )

    return ret


@contextmanager
def gc_threshold(threshold0: int) -> Generator[None]:
    """
    Temporarily collect less often: we allocate many short-lived AST nodes and
    tokens that don't form reference cycles.
    """
    old = gc.get_threshold()
    gc.set_threshold(threshold0, *old[1:])
    try:
        yield
    finally:
        gc.set_threshold(*old)


def fixer_type(string: str) -> str:
    if string not in FIXERS:
        raise argparse.ArgumentTypeError(f"Unknown fixer: {string!r}")
    return string


class ListFixersAction(argparse.Action):
    def __call__(
        self,
        parser: argparse.ArgumentParser,
        namespace: argparse.Namespace,
        values: str | Sequence[Any] | None,
        option_string: str | None = None,
    ) -> None:
        for name in sorted(FIXERS):
            print(name)
        parser.exit()


def load_pyproject() -> dict[str, Any]:
    try:
        with open("pyproject.toml", "rb") as fp:
            return tomllib.load(fp)
    except FileNotFoundError:
        return {}


def get_target_version(string: str, config: dict[str, Any]) -> tuple[int, int]:
    default = (2, 2)
    if string != "auto":
        return cast(
            tuple[int, int],
            tuple(int(x) for x in string.split(".", 1)),
        )

    if not config:
        return default

    deps = config.get("project", {}).get("dependencies", [])
    for dep in deps:
        match = re.fullmatch(
            r"""
            django
            \s*
            (
                \[[^]]+\]
                \s*
            )?
            (?:==|~=|>=)
            \s*
            (
                (?P<major>[0-9]+)
                (
                    \.
                    (?P<minor>[0-9]+)
                )?
                (
                    (?:a|b|rc)
                    [0-9]+
                |
                    \.
                    [0-9]+
                |
                )
            )
            (
                \s*,\s*
                (<|<=)
                \s*
                [0-9]+
                (
                    \.
                    [0-9]+
                    (
                        \.
                        [0-9]+
                    )?
                )?
            )?
            """,
            dep.lower(),
            re.VERBOSE,
        )
        if match:
            major = int(match["major"])
            minor = int(match["minor"] or 0)
            if (major, minor) in SUPPORTED_TARGET_VERSIONS:
                print(
                    f"Detected Django version from pyproject.toml: {major}.{minor}",
                    file=sys.stderr,
                )
                return (major, minor)

    return default


def get_compat_imports(config: dict[str, Any]) -> dict[str, dict[str, str]]:
    if not config:
        return {}

    raw = config.get("tool", {}).get("django-upgrade", {}).get("compat-imports", {})
    if not raw:
        return {}

    result: dict[str, dict[str, str]] = {}
    for key, new_module in raw.items():
        if "." not in key:
            raise SystemExit(
                f"django-upgrade: invalid compat-import key {key!r}:"
                " must be 'module.Name'"
            )
        old_module, _, name = key.rpartition(".")
        result.setdefault(old_module, {})[name] = new_module

    return result


def get_choices_factory_module(config: dict[str, Any]) -> str | None:
    if not config:
        return None

    raw = config.get("tool", {}).get("django-upgrade", {}).get("choices-factory-module")
    if raw is None:
        return None

    if not isinstance(raw, str) or "." not in raw:
        raise SystemExit(
            f"django-upgrade: invalid choices-factory-module {raw!r}:"
            " must be a dotted module path"
        )
    return raw


def fix_file(
    filename: str,
    settings: Settings,
    exit_zero_even_if_changed: bool,
    check: bool,
) -> int:
    if filename == "-":
        contents_bytes = sys.stdin.buffer.read()
    else:
        with open(filename, "rb") as fb:
            contents_bytes = fb.read()

    try:
        contents_text_orig = contents_text = contents_bytes.decode()
    except UnicodeDecodeError:
        print(f"{filename} is non-utf-8 (not supported)", file=sys.stderr)
        return 1

    contents_text = apply_fixers(contents_text, settings, filename)

    returncode = 0
    if contents_text != contents_text_orig:
        if check:
            display_name = "stdin" if filename == "-" else filename
            print(f"Would rewrite {display_name}", file=sys.stderr)
            returncode = 1
        else:
            if filename == "-":
                print(contents_text, end="")
            else:
                print(f"Rewriting {filename}", file=sys.stderr)
                with open(filename, "w", encoding="UTF-8", newline="") as f:
                    f.write(contents_text)
                if not exit_zero_even_if_changed:
                    returncode = 1
    else:
        if filename == "-" and not check:
            print(contents_text, end="")

    return returncode


def apply_fixers(contents_text: str, settings: Settings, filename: str) -> str:
    try:
        ast_obj = ast_parse(contents_text)
    except SyntaxError:
        return contents_text

    callbacks = visit(ast_obj, settings, filename)

    if not callbacks:
        return contents_text

    tokens = src_to_tokens(contents_text)

    fixup_dedent_tokens(tokens)

    for i, token in reversed_enumerate(tokens):
        if not token.src:
            continue
        # though this is a defaultdict, by using `.get()` this function's
        # self time is almost 50% faster
        for callback in callbacks.get(token.offset, ()):
            callback(tokens, i)

    # no types for tokenize-rt
    return tokens_to_src(tokens)  # type: ignore [no-any-return]


def fixup_dedent_tokens(tokens: list[Token]) -> None:
    """For whatever reason the DEDENT / UNIMPORTANT_WS tokens are misordered

    | if True:
    |     if True:
    |         pass
    |     else:
    |^    ^- DEDENT
    |+----UNIMPORTANT_WS
    """
    for i, token in enumerate(tokens):
        if token.name == UNIMPORTANT_WS and tokens[i + 1].name == DEDENT:
            tokens[i], tokens[i + 1] = tokens[i + 1], token
