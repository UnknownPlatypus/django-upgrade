from __future__ import annotations

import ast
import re
from collections import defaultdict
from collections.abc import Sequence
from typing import cast

from tokenize_rt import NON_CODING_TOKENS, UNIMPORTANT_WS, Token, tokens_to_src

# Token name aliases
CODE = "CODE"  # Token name meaning 'replaced by us'
COMMENT = "COMMENT"
DEDENT = "DEDENT"
INDENT = "INDENT"
LOGICAL_NEWLINE = "NEWLINE"
NAME = "NAME"
OP = "OP"
PHYSICAL_NEWLINE = "NL"
STRING = "STRING"

# Basic functions


def find(tokens: list[Token], i: int, *, name: str, src: str | None = None) -> int:
    """
    Find the next token matching name and src.
    """
    while tokens[i].name != name or (src is not None and tokens[i].src != src):
        i += 1
    return i


def find_until(
    tokens: list[Token], i: int, *, end: int, name: str, src: str | None = None
) -> int | None:
    """
    Find the next token matching name and src.
    """
    while tokens[i].name != name or (src is not None and tokens[i].src != src):
        i += 1
        if i == end:
            return None
    return i


def reverse_find(
    tokens: list[Token], i: int, *, name: str, src: str | None = None
) -> int:
    """
    Find the previous token matching name and src.
    """
    while tokens[i].name != name or (src is not None and tokens[i].src != src):
        i -= 1
    return i


def consume(tokens: list[Token], i: int, *, name: str, src: str | None = None) -> int:
    """
    Move past any tokens matching name and src.
    """
    while tokens[i + 1].name == name and (src is None or tokens[i + 1].src == src):
        i += 1
    return i


def reverse_consume(
    tokens: list[Token], i: int, *, name: str, src: str | None = None
) -> int:
    """
    Rewind past any tokens matching name and src.
    """
    while tokens[i - 1].name == name and (src is None or tokens[i - 1].src == src):
        i -= 1
    return i


def find_first_token(
    tokens: list[Token], i: int, *, node: ast.expr | ast.keyword | ast.stmt
) -> int:
    """
    Find the first token corresponding to the given ast node.
    """
    while tokens[i].line is None or tokens[i].line < node.lineno:
        i += 1
    while (
        tokens[i].utf8_byte_offset is None
        or tokens[i].utf8_byte_offset < node.col_offset
    ):
        i += 1
    return i


def find_last_token(
    tokens: list[Token], i: int, *, node: ast.expr | ast.keyword | ast.stmt
) -> int:
    """
    Find the last token corresponding to the given ast node.
    """
    while tokens[i].line is None or tokens[i].line < node.end_lineno:
        i += 1
    while (
        tokens[i].utf8_byte_offset is None
        or tokens[i].utf8_byte_offset < node.end_col_offset
    ):
        i += 1
    return i - 1


def find_first_token_at_line(
    tokens: list[Token],
    i: int,
    *,
    line: int,
) -> int:
    """
    Find the first token corresponding to the given line number.
    """
    while tokens[i].line is None or tokens[i].line < line:
        i += 1
    return i


def reverse_consume_non_semantic_elements(tokens: list[Token], i: int) -> int:
    """Rewind past any non-semantic tokens (PHYSICAL_NEWLINE, COMMENTS, ...)"""
    while tokens[i - 1].name in NON_CODING_TOKENS:
        i -= 1
    return i


def extract_indent(tokens: list[Token], i: int) -> tuple[int, str]:
    """
    If the previous token is an indent, return its position and the
    indentation string. Otherwise return the current position and "".
    """
    if i > 0 and tokens[i - 1].name in (INDENT, UNIMPORTANT_WS):
        i -= 1
        indent = tokens[i].src
    else:
        indent = ""
    return (i, indent)


def alone_on_line(tokens: list[Token], start_idx: int, end_idx: int) -> bool:
    """
    Return if the given set of tokens is on its own physical line.
    """
    # no types for tokenize-rt
    return (  # type: ignore [no-any-return]
        tokens[start_idx - 2].name == PHYSICAL_NEWLINE
        and tokens[start_idx - 1].name == UNIMPORTANT_WS
        and tokens[end_idx + 1].name == PHYSICAL_NEWLINE
    )


# More complex mini-parsers

BRACES = {"(": ")", "[": "]", "{": "}"}
OPENING, CLOSING = frozenset(BRACES), frozenset(BRACES.values())


def parse_call_args(
    tokens: list[Token],
    i: int,
) -> tuple[list[tuple[int, int]], int]:
    """
    Given the index of the opening bracket of a function call, step through
    and parse its arguments into a list of tuples of start, end indices.
    Return this list plus the position of the token after.
    """
    args = []
    stack = [i]
    i += 1
    arg_start = i

    while stack:
        token = tokens[i]

        if len(stack) == 1 and token.src == ",":
            args.append((arg_start, i))
            arg_start = i + 1
        elif token.src in BRACES:
            stack.append(i)
        elif token.src == BRACES[tokens[stack[-1]].src]:
            stack.pop()
            # if we're at the end, append that argument, unless it contains
            # no code tokens, e.g. only a comment
            if not stack and any(
                tokens[k].name not in CALL_ARGUMENT_PREFIX_TOKENS
                for k in range(arg_start, i)
            ):
                args.append((arg_start, i))

        i += 1

    return args, i


def arg_str(tokens: list[Token], start: int, end: int) -> str:
    return tokens_to_src(tokens[start:end]).strip()  # type: ignore[no-any-return]


CALL_ARGUMENT_PREFIX_TOKENS = frozenset(
    {
        COMMENT,
        INDENT,
        PHYSICAL_NEWLINE,
        UNIMPORTANT_WS,
    }
)


def find_call_arg(
    tokens: list[Token],
    func_args: list[tuple[int, int]],
    node: ast.expr | ast.keyword,
) -> tuple[int, int]:
    for start_idx, end_idx in func_args:
        token_idx = start_idx
        while (
            token_idx < end_idx
            and tokens[token_idx].name in CALL_ARGUMENT_PREFIX_TOKENS
        ):
            token_idx += 1

        if (
            token_idx < end_idx
            and tokens[token_idx].line == node.lineno
            and tokens[token_idx].utf8_byte_offset == node.col_offset
        ):
            return start_idx, end_idx

    raise AssertionError(
        f"Could not find tokens for call argument {node!r}"
    )  # pragma: no cover


def remove_call_arg(tokens: list[Token], start_idx: int, end_idx: int) -> None:
    start_idx = reverse_consume(tokens, start_idx, name=UNIMPORTANT_WS)
    start_idx = reverse_consume(tokens, start_idx, name=INDENT)

    if tokens[start_idx - 1].name == OP and tokens[start_idx - 1].src == ",":
        start_idx -= 1
    elif tokens[end_idx].name == OP and tokens[end_idx].src == ",":
        end_idx += 1
        while tokens[end_idx].name == UNIMPORTANT_WS:
            end_idx += 1
        if tokens[end_idx].name == COMMENT:
            end_idx += 1
            assert tokens[end_idx].name == PHYSICAL_NEWLINE
            end_idx += 1
            if tokens[start_idx].name == PHYSICAL_NEWLINE:
                start_idx += 1
            else:
                while tokens[end_idx].name in (INDENT, UNIMPORTANT_WS):
                    end_idx += 1

    del tokens[start_idx:end_idx]


def find_block_start(tokens: list[Token], i: int) -> int:
    depth = 0
    while depth or tokens[i].src != ":":
        if tokens[i].src in OPENING:
            depth += 1
        elif tokens[i].src in CLOSING:
            depth -= 1
        i += 1
    return i


class Block:  # pragma: no cover
    """
    Adapted from pyupgrade:
    https://github.com/asottile/pyupgrade/blob/ad5d9db9a206bfd221760fd81e407bf6040c808c/pyupgrade/_token_helpers.py#L179

    Copyright (c) 2017 Anthony Sottile

    MIT Licensed
    """

    __slots__ = ("start", "colon", "block", "end", "line")

    def __init__(
        self, start: int, colon: int, block: int, end: int, line: bool
    ) -> None:
        self.start = start
        self.colon = colon
        self.block = block
        self.end = end
        self.line = line

    def _initial_indent(self, tokens: list[Token]) -> int:
        if tokens[self.start].src.isspace():
            return len(tokens[self.start].src)
        else:
            return 0

    def _minimum_indent(self, tokens: list[Token]) -> int:
        block_indent: int | None = None
        for i in range(self.block, self.end):
            if (
                tokens[i - 1].name in ("NL", "NEWLINE")
                and tokens[i].name in ("INDENT", UNIMPORTANT_WS)
                and
                # comments can have arbitrary indentation so ignore them
                tokens[i + 1].name != "COMMENT"
            ):
                token_indent = len(tokens[i].src)
                if block_indent is None:
                    block_indent = token_indent
                else:
                    block_indent = min(block_indent, token_indent)

        assert block_indent is not None
        return block_indent

    def dedent(self, tokens: list[Token]) -> None:
        if self.line:
            return
        initial_indent = self._initial_indent(tokens)
        diff = self._minimum_indent(tokens) - initial_indent
        for i in range(self.block, self.end):
            if tokens[i - 1].name in ("DEDENT", "NL", "NEWLINE") and tokens[i].name in (
                "INDENT",
                UNIMPORTANT_WS,
            ):
                # make sure we preserve *at least* the initial indent
                s = tokens[i].src
                s = s[:initial_indent] + s[initial_indent + diff :]
                tokens[i] = tokens[i]._replace(src=s)

    def replace_condition(self, tokens: list[Token], new: list[Token]) -> None:
        start = self.start
        while tokens[start].name == "UNIMPORTANT_WS":
            start += 1
        tokens[start : self.colon] = new

    def _trim_end(self, tokens: list[Token]) -> Block:
        """the tokenizer reports the end of the block at the beginning of
        the next block
        """
        i = last_token = self.end - 1
        while tokens[i].name in NON_CODING_TOKENS | {"DEDENT", "NEWLINE"}:
            # if we find an indented comment inside our block, keep it
            if (
                tokens[i].name in {"NL", "NEWLINE"}
                and tokens[i + 1].name == UNIMPORTANT_WS
                and len(tokens[i + 1].src) > self._initial_indent(tokens)
            ):
                break
            # otherwise we've found another line to remove
            elif tokens[i].name in {"NL", "NEWLINE"}:
                last_token = i
            i -= 1
        return self.__class__(
            start=self.start,
            colon=self.colon,
            block=self.block,
            end=last_token + 1,
            line=self.line,
        )

    @classmethod
    def find(
        cls,
        tokens: list[Token],
        i: int,
        trim_end: bool = False,
    ) -> Block:
        if i > 0 and tokens[i - 1].name in {"INDENT", UNIMPORTANT_WS}:
            i -= 1
        start = i
        colon = find_block_start(tokens, i)

        j = colon + 1
        while tokens[j].name != "NEWLINE" and tokens[j].name in NON_CODING_TOKENS:
            j += 1

        if tokens[j].name == "NEWLINE":  # multi line block
            block = j + 1
            while tokens[j].name != "INDENT":
                j += 1
            level = 1
            j += 1
            while level:
                level += {"INDENT": 1, "DEDENT": -1}.get(tokens[j].name, 0)
                j += 1
            ret = cls(start, colon, block, j, line=False)
            if trim_end:
                return ret._trim_end(tokens)
            else:
                return ret
        else:  # single line block
            block = j
            j = find_end(tokens, j)
            return cls(start, colon, block, j, line=True)


def find_end(tokens: list[Token], i: int) -> int:  # pragma: no cover
    while tokens[i].name not in {"NEWLINE", "ENDMARKER"}:
        i += 1

    # depending on the version of python, some will not emit
    # NEWLINE('') at the end of a file which does not end with a
    # newline (for example 3.7.0)
    if tokens[i].name == "ENDMARKER":
        i -= 1
    else:
        i += 1

    return i


# Rewriting functions


def insert(tokens: list[Token], i: int, *, new_src: str) -> None:
    """
    Insert a generated token with the given new source.
    """
    tokens.insert(i, Token(CODE, new_src))


def replace(tokens: list[Token], i: int, *, src: str) -> None:
    """
    Replace the token at position i with a generated token with the given new
    source.
    """
    tokens[i] = tokens[i]._replace(name=CODE, src=src)


def find_node(
    tokens: list[Token], i: int, *, node: ast.expr | ast.keyword | ast.stmt
) -> tuple[int, int]:
    """
    Return bounds of tokens corresponding to the given node, minus any indent.
    """
    j = find_last_token(tokens, i, node=node)
    if tokens[j + 1].name == UNIMPORTANT_WS:
        j += 1
    if tokens[j + 1].name == COMMENT:
        j += 1
    if tokens[j + 1].name == LOGICAL_NEWLINE:
        j += 1
    i, _ = extract_indent(tokens, i)
    return (i, j)


def erase_node(
    tokens: list[Token], i: int, *, node: ast.expr | ast.keyword | ast.stmt
) -> None:
    """
    Erase all tokens corresponding to the given node.
    """
    i, j = find_node(tokens, i, node=node)
    if tokens[j + 1].name == OP and tokens[j + 1].src == ";":
        # Another statement follows on the same line. Erase up to and
        # including the semicolon and any following whitespace, keeping any
        # indent for the following statement.
        j += 1
        if tokens[j + 1].name == UNIMPORTANT_WS:
            j += 1
        if tokens[i].name in (INDENT, UNIMPORTANT_WS):
            i += 1
    elif tokens[i - 1].name == OP and tokens[i - 1].src == ";":
        # A previous statement sits on the same line. Blank out the
        # semicolon and any whitespace before it, and keep the trailing
        # newline and any comment. Blanking rather than erasing avoids
        # invalidating token indices before the erased node.
        tokens[i - 1] = tokens[i - 1]._replace(src="")
        if tokens[i - 2].name == UNIMPORTANT_WS:
            tokens[i - 2] = tokens[i - 2]._replace(src="")
        if tokens[j].name == LOGICAL_NEWLINE:  # pragma: no branch
            j -= 1
        if tokens[j].name == COMMENT:
            j -= 1
        if tokens[j].name == UNIMPORTANT_WS:
            j -= 1
    del tokens[i : j + 1]


def erase_decorator(tokens: list[Token], i: int, *, node: ast.Call) -> None:
    """
    Specialized version of erase_node for removing decorators, since they don't
    include the @ in their bounds.
    """
    i, j = find_node(tokens, i, node=node)
    i = reverse_find(tokens, i, name=OP, src="@")
    i = reverse_consume(tokens, i, name=INDENT)
    i = reverse_consume(tokens, i, name=UNIMPORTANT_WS)
    del tokens[i : j + 1]


def erase_def(
    tokens: list[Token],
    i: int,
    *,
    node: ast.AsyncFunctionDef | ast.FunctionDef | ast.ClassDef,
    needs_pass: bool = False,
) -> None:
    """
    Erase a decorated function or class definition entirely, including all
    decorators. If needs_pass is set, replace it with a 'pass' statement
    instead, to keep the surrounding block non-empty.
    """
    _, j = find_node(tokens, i, node=node)
    i = reverse_find(tokens, i, name=OP, src="@")
    if tokens[i - 1].name in (INDENT, UNIMPORTANT_WS):
        indent = tokens[i - 1].src
    else:
        indent = ""
    i = reverse_consume(tokens, i, name=INDENT)
    i = reverse_consume(tokens, i, name=UNIMPORTANT_WS)
    i = reverse_consume(tokens, i, name=PHYSICAL_NEWLINE)
    if needs_pass:
        tokens[i : j + 1] = [Token(CODE, f"{indent}pass\n")]
    else:
        del tokens[i : j + 1]


def find_and_replace_name(tokens: list[Token], i: int, *, name: str, new: str) -> None:
    j = find(tokens, i, name=NAME, src=name)
    tokens[j] = tokens[j]._replace(name=CODE, src=new)


def replace_argument_names(
    tokens: list[Token],
    i: int,
    *,
    node: ast.Call,
    arg_map: dict[str, str],
) -> None:
    """
    Update an ast.Call node’s keyword argument names, where arg_map maps old to
    new names.
    """
    j = find(tokens, i, name=OP, src="(")
    func_args, _ = parse_call_args(tokens, j)

    for keyword in reversed(node.keywords):
        if keyword.arg in arg_map:
            start_idx, end_idx = find_call_arg(tokens, func_args, keyword)
            for k in range(start_idx, end_idx):
                if tokens[k].src == keyword.arg:
                    tokens[k] = tokens[k]._replace(src=arg_map[keyword.arg])
                    break
            else:  # pragma: no cover
                raise AssertionError(f"{keyword.arg} argument not found")


def remove_arg(
    tokens: list[Token],
    func_args: list[tuple[int, int]],
    func_end_idx: int,
    *,
    arg_idx: int,
) -> None:
    nb_args = len(func_args)
    start_idx, end_idx = func_args[arg_idx]

    if nb_args == 1:
        # Argument is the only node
        # Delete everything inside the parenthesis.
        func_end_idx = reverse_consume(tokens, func_end_idx - 1, name=PHYSICAL_NEWLINE)
        del tokens[start_idx:func_end_idx]

    elif arg_idx + 1 != nb_args:
        # Argument is not the last node.
        # Delete from the argument start until the next comma.
        end_idx = find(tokens, end_idx, name=OP, src=",")
        end_idx = consume(tokens, end_idx, name=UNIMPORTANT_WS)
        end_idx = consume(tokens, end_idx, name=COMMENT)
        end_idx += 1

        if arg_idx == 0:
            # Preserve comment between open paren and first argument.
            start_idx = consume(tokens, start_idx - 1, name=UNIMPORTANT_WS) + 1
            start_idx = consume(tokens, start_idx - 1, name=COMMENT) + 1
            if tokens[start_idx].name == PHYSICAL_NEWLINE:
                start_idx += 1
                start_idx = consume(tokens, start_idx - 1, name=UNIMPORTANT_WS) + 1
            if tokens[end_idx].name == PHYSICAL_NEWLINE:
                end_idx += 1
                end_idx = consume(tokens, end_idx - 1, name=UNIMPORTANT_WS) + 1

        del tokens[start_idx:end_idx]

    else:
        # Argument is the last node.
        # Delete from the previous comma to the function end.
        _, previous_end_idx = func_args[arg_idx - 1]
        start_idx = find(tokens, previous_end_idx, name=OP, src=",")
        func_end_idx = reverse_consume(tokens, func_end_idx - 1, name=PHYSICAL_NEWLINE)
        del tokens[start_idx:func_end_idx]


def reorder_call_kwargs(
    tokens: list[Token],
    i: int,
    *,
    node: ast.Call,
    ordered_kwargs_idx: list[int],
) -> None:
    """
    Depending on the number of args/kwargs, we might have more work
    to do to retain comments. Don't call this function if the call
    has 0 or 1 arguments, there is nothing to reorder.
    """
    open_idx = find(tokens, i, name=OP, src="(")
    start_idx = open_idx + 1
    func_args, close_idx = parse_call_args(tokens, open_idx)

    # Extract func kwargs only.
    func_kwargs = func_args[len(node.args) :]
    if node.args:
        start_idx = func_kwargs[0][0]
    # if len(ordered_kwargs_idx) != len(func_kwargs):
    #     # Needed because func_args might contain an empty last arg
    #     # if the arg list have a trailing comma.
    #     func_kwargs = func_kwargs[:-1]

    if (tokens[close_idx - 1].line - tokens[open_idx + 1].line) == 0:
        # Case 1: Call and args are on a single line.
        # This case is easier because we cannot have comments in the argument range.
        start_idx = find(tokens, start_idx, name=NAME)
        arg_strs = [arg_str(tokens, *arg) for arg in func_kwargs]
        tokens[start_idx : close_idx - 1] = [
            Token(CODE, src=", ".join(arg_strs[idx] for idx in ordered_kwargs_idx))
        ]

    elif (node.args or node.keywords)[0].lineno == node.keywords[-1].end_lineno and (
        tokens[close_idx].line - tokens[open_idx].line
    ) == 2:
        # Case 2: Call is on multiple lines but every arguments are on the same line.
        # We have this branch to preserve style, otherwise last branch would have
        # forced one argument per line.
        # 2.1 First extract starting tokens.
        start_idx = find(tokens, start_idx, name=NAME)
        func_kwargs[0] = (start_idx, func_kwargs[0][1])

        # 2.2 Then extract trailing tokens (capturing comments if they exist).
        comment_start_idx = find_until(
            tokens, func_kwargs[-1][0], end=close_idx - 1, name=COMMENT
        )
        if comment_start_idx is not None:
            tail_start_idx = reverse_consume(
                tokens, comment_start_idx, name=UNIMPORTANT_WS
            )
        else:
            tail_start_idx = (
                find_first_token_at_line(
                    tokens, func_kwargs[-1][0], line=tokens[close_idx].line
                )
                - 1
            )
        if tail_start_idx < func_kwargs[-1][1]:
            func_kwargs[-1] = (func_kwargs[-1][0], tail_start_idx)

        # 2.3 Add ordered arguments.
        arg_strs = [arg_str(tokens, *arg) for arg in func_kwargs]
        tokens[start_idx:tail_start_idx] = [
            Token(CODE, src=", ".join(arg_strs[idx] for idx in ordered_kwargs_idx))
        ]

    else:
        # Case 3: Call is on multiple lines with one arg per line.
        # 3.1 First extract starting tokens.
        if node.args:
            if node.args[-1].lineno < node.keywords[0].value.lineno:
                start_idx = find_first_token_at_line(
                    tokens, open_idx, line=node.args[-1].lineno + 1
                )
        elif node.keywords[0].value.lineno > tokens[open_idx].line:
            # Use `tokens[open_idx].line + 1` to bind comments with the first arg.
            start_idx = find_first_token_at_line(
                tokens, open_idx, line=tokens[open_idx].line + 1
            )
        func_kwargs[0] = (start_idx, func_kwargs[0][1])

        # 3.2 Use the first kwarg to determine the indent.
        _, indent = extract_indent(tokens, start_idx + 1)

        # 3.3 Then extract trailing tokens.
        last_arg_end_lineno = cast(int, node.keywords[-1].value.end_lineno)
        closing_paren_lineno = tokens[close_idx].line
        if last_arg_end_lineno < closing_paren_lineno:
            # Last argument and closing paren on different lines,
            tail_start_idx = find_first_token_at_line(
                tokens, func_kwargs[-1][0], line=last_arg_end_lineno + 1
            )
            if tail_start_idx < func_kwargs[-1][1]:
                # we might have dangling comments to capture but also need to
                # handle accurately multiline string with paren that have
                # incorrect offsets in the ast.
                paren = find_until(
                    tokens, tail_start_idx, end=func_kwargs[-1][1], name=OP, src=")"
                )
                if paren:
                    tail_start_idx = find_first_token_at_line(
                        tokens, tail_start_idx, line=tokens[paren].line + 1
                    )
                if func_kwargs[-1][1] > tail_start_idx:
                    func_kwargs[-1] = (func_kwargs[-1][0], tail_start_idx)
        else:
            # Last arg and closing paren are on the same line.
            tail_start_idx = close_idx - 1

        # 3.4 Extract every func_kwargs string value with possible trailing comments.
        arg_strs: list[str] = []  # type: ignore[no-redef]
        comment_strs: list[str] = ["" for _ in range(len(func_kwargs))]
        for i, (start, end) in enumerate(func_kwargs):
            if i != 0 and (
                comment_idx := find_until(tokens, start, end=end, name=COMMENT)
            ):
                # Capture possible trailing comments from previous arg
                if tokens[comment_idx].line == tokens[func_kwargs[i - 1][1]].line:
                    comment_start_idx = reverse_consume(
                        tokens, comment_idx, name=UNIMPORTANT_WS
                    )
                    comment_strs[i - 1] = tokens_to_src(
                        tokens[comment_start_idx : comment_idx + 1]
                    )
                    arg_strs.append(arg_str(tokens, comment_idx + 2, end))
                else:
                    arg_strs.append(arg_str(tokens, start, end))
            else:
                arg_strs.append(arg_str(tokens, start, end))

        # `parse_call_args` doesn't count a trailing comment as an argument,
        # so capture the last argument's comment separately.
        last_end = func_kwargs[-1][1]
        if (
            last_end < tail_start_idx
            and (
                comment_idx := find_until(
                    tokens, last_end, end=tail_start_idx, name=COMMENT
                )
            )
            and tokens[comment_idx].line == tokens[last_end].line
        ):
            comment_start_idx = reverse_consume(
                tokens, comment_idx, name=UNIMPORTANT_WS
            )
            comment_strs[-1] = tokens_to_src(
                tokens[comment_start_idx : comment_idx + 1]
            )

        # 3.5 Add ordered arguments.
        tokens[start_idx:tail_start_idx] = [
            Token(CODE, src=f"{indent}{arg_strs[idx]},{comment_strs[idx]}\n")
            for idx in ordered_kwargs_idx
        ]


str_repr_single_to_double = str.maketrans(
    {
        "'": '"',
        '"': '\\"',
    }
)


def str_repr_matching(text: str, *, match_quotes: str) -> str:
    """
    Give the repr of a string, switching it to double quotes if the string
    literal represent in match_quotes uses double quotes.
    """
    result = repr(text)
    first_quote = re.search(r'[\'"]', match_quotes)
    assert first_quote is not None
    if first_quote[0] == '"' and result[0] != '"':
        result = result.translate(str_repr_single_to_double)
    return result


def update_import_names(
    tokens: list[Token],
    i: int,
    *,
    node: ast.ImportFrom,
    name_map: dict[str, str],
) -> None:
    """
    Replace an ast.ImportFrom node’s imported names, where name_map maps old to
    new names. If a new name entry is the empty string, remove the import.
    """
    j = find(tokens, i, name=NAME, src="from")
    j = find(tokens, j, name=NAME, src="import")

    existing_unaliased_names = {
        alias.name for alias in node.names if alias.asname is None
    }

    replacements: list[tuple[int, int, list[Token]]] = []  # start, end, new tokens
    remove_all = True
    for alias_idx, alias in enumerate(node.names):
        if alias.name not in name_map:
            # Skip over
            remove_all = False
            j = find(tokens, j, name=NAME, src=alias.name)
            if alias.asname is not None:
                j = find(tokens, j, name=NAME, src="as")
                j = find(tokens, j, name=NAME, src=alias.asname)
            continue

        new_name = name_map[alias.name]
        if new_name == "" or (
            # Only deduplicate unaliased imports: an aliased import binds the
            # alias, so it must be renamed, not erased.
            alias.asname is None and new_name in existing_unaliased_names
        ):
            # Erase
            start_idx = find(tokens, j, name=NAME, src=alias.name)

            end_idx = start_idx
            if alias.asname is not None:
                end_idx = find(tokens, end_idx, name=NAME, src="as")
                end_idx = find(tokens, end_idx, name=NAME, src=alias.asname)

            if len(node.names) > 1:
                if alias_idx == 0:
                    end_idx = find(tokens, end_idx, name=OP, src=",")
                else:
                    start_idx = reverse_find(tokens, start_idx, name=OP, src=",")

            end_idx = consume(tokens, end_idx, name=UNIMPORTANT_WS)
            end_idx = consume(tokens, end_idx, name=COMMENT)

            if alone_on_line(tokens, start_idx, end_idx):
                start_idx -= 1
                end_idx += 1

            replacements.append((start_idx, end_idx, []))
            j = end_idx
        else:
            # Replace
            remove_all = False
            start_idx = find(tokens, j, name=NAME, src=alias.name)
            replacements.append(
                (
                    start_idx,
                    start_idx,
                    [tokens[start_idx]._replace(name="CODE", src=new_name)],
                )
            )
            j = start_idx

    if remove_all:
        erase_node(tokens, i, node=node)
    else:
        for start_idx, end_idx, replacement in reversed(replacements):
            tokens[start_idx : end_idx + 1] = replacement


def update_import_modules(
    tokens: list[Token],
    i: int,
    *,
    node: ast.ImportFrom,
    module_rewrites: dict[str, str],
) -> None:
    """
    Replace import names from an ast.ImportFrom with new import statements from
    elsewhere. rewrites should map import names to the new modules they should
    be imported from.
    """
    imports_to_add = defaultdict(list)
    name_map = {}
    for alias in node.names:
        name = alias.name
        if name in module_rewrites:
            name_map[name] = ""
            new_name = f"{name} as {alias.asname}" if alias.asname else name
            imports_to_add[module_rewrites[name]].append(new_name)

    j, indent = extract_indent(tokens, i)
    update_import_names(tokens, i, node=node, name_map=name_map)
    for module, names in reversed(imports_to_add.items()):
        joined_names = ", ".join(sorted(names))
        insert(tokens, j, new_src=f"{indent}from {module} import {joined_names}\n")


def delete_argument(
    i: int,
    tokens: list[Token],
    func_args: Sequence[tuple[int, int]],
) -> None:
    if i == 0:
        # delete leading whitespace before next token
        end_idx, _ = func_args[i + 1]
        while tokens[end_idx].name == "UNIMPORTANT_WS":
            end_idx += 1

        del tokens[func_args[i][0] : end_idx]
    else:
        del tokens[func_args[i - 1][1] : func_args[i][1]]
