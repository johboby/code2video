from __future__ import annotations

from pygments import lex
from pygments.lexers import get_lexer_by_name, guess_lexer_for_filename
from pygments.lexers.python import PythonLexer
from pygments.token import Token
from pygments.util import ClassNotFound

from .themes import Theme


def pick_lexer(path: str, code: str, language: str | None = None):
    if language:
        try:
            return get_lexer_by_name(language)
        except ClassNotFound:
            pass
    try:
        return guess_lexer_for_filename(path, code)
    except ClassNotFound:
        return PythonLexer()


def color_for(ttype, theme: Theme) -> tuple:
    if ttype in Token.Comment:
        return theme.comment
    if ttype in Token.Keyword:
        return theme.keyword
    if ttype in Token.String:
        return theme.string
    if ttype in Token.Number:
        return theme.number
    if ttype in Token.Name.Decorator:
        return theme.accent2
    if ttype in Token.Name.Function or ttype in Token.Name.Method:
        return theme.func
    if ttype in Token.Name.Builtin:
        return theme.builtin
    if ttype in Token.Operator:
        return theme.operator
    if ttype in Token.Name.Namespace:
        return theme.accent
    return theme.fg


def highlight_lines(code: str, path: str, theme: Theme, language: str | None = None):
    """把源码转成 [[(text, color), ...], ...]，保留原始缩进与空行。"""
    lexer = pick_lexer(path, code, language)
    lines: list[list[tuple[str, tuple]]] = [[]]
    for ttype, value in lex(code, lexer):
        color = color_for(ttype, theme)
        parts = value.split("\n")
        for i, part in enumerate(parts):
            if i > 0:
                lines.append([])
            if part:
                lines[-1].append((part, color))
    while lines and not lines[-1]:
        lines.pop()
    return lines, getattr(lexer, "name", "Python")
