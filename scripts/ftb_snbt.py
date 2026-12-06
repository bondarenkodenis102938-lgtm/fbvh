"""Parser for the newline-separated SNBT dialect used by FTB mods.

FTB's formatted SNBT permits commas to be omitted between fields/items when
newlines or whitespace separate them. This parser intentionally handles both
that format and conventional comma-separated SNBT.
"""
from __future__ import annotations

import ast
import re
from typing import Any


_NUMBER_RE = re.compile(
    r"^[+-]?(?:(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)([bBsSlLfFdD])?$"
)
_INTEGER_RE = re.compile(r"^[+-]?\d+[bBsSlL]?$")
_TYPED_ARRAY_RE = re.compile(r"^[BILbili];$")


class FtbSnbtError(ValueError):
    """Raised when an FTB SNBT document is malformed."""


class _Parser:
    def __init__(self, source: str):
        self.source = source
        self.pos = 0
        self.length = len(source)

    def _skip_space_and_comments(self) -> None:
        while self.pos < self.length:
            if self.source[self.pos].isspace():
                self.pos += 1
                continue
            if self.source[self.pos] == "#":
                end = self.source.find("\n", self.pos)
                self.pos = self.length if end < 0 else end + 1
                continue
            if self.source.startswith("//", self.pos):
                end = self.source.find("\n", self.pos)
                self.pos = self.length if end < 0 else end + 1
                continue
            break

    def _peek(self) -> str | None:
        self._skip_space_and_comments()
        return self.source[self.pos] if self.pos < self.length else None

    def _take(self) -> str:
        char = self._peek()
        if char is None:
            raise FtbSnbtError("Unexpected end of input")
        self.pos += 1
        return char

    def _quoted(self) -> str:
        quote = self._take()
        start = self.pos - 1
        escaped = False
        while self.pos < self.length:
            char = self.source[self.pos]
            self.pos += 1
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == quote:
                raw = self.source[start:self.pos]
                try:
                    return ast.literal_eval(raw)
                except (SyntaxError, ValueError) as exc:
                    raise FtbSnbtError("Invalid quoted string") from exc
        raise FtbSnbtError("Unterminated quoted string")

    def _bare(self) -> str:
        self._skip_space_and_comments()
        start = self.pos
        while self.pos < self.length:
            char = self.source[self.pos]
            if char.isspace() or char in "{}[],:\"'":
                break
            self.pos += 1
        if self.pos == start:
            raise FtbSnbtError(f"Expected token at offset {self.pos}")
        return self.source[start:self.pos]

    def _scalar(self, token: str) -> Any:
        lowered = token.lower()
        if lowered == "true":
            return True
        if lowered == "false":
            return False
        if _INTEGER_RE.fullmatch(token):
            suffix = token[-1:].lower()
            number = token[:-1] if suffix and suffix in "bsl" else token
            try:
                return int(number)
            except ValueError:
                pass
        match = _NUMBER_RE.fullmatch(token)
        if match:
            suffix = token[-1:].lower()
            number = token[:-1] if suffix and suffix in "bslfd" else token
            try:
                if suffix in ("f", "d") or any(c in number.lower() for c in ".e"):
                    return float(number)
                return int(number)
            except ValueError:
                pass
        return token

    def parse_value(self) -> Any:
        char = self._peek()
        if char == "{":
            return self._compound()
        if char == "[":
            return self._list()
        if char in ("'", '"'):
            return self._quoted()
        if char is None:
            raise FtbSnbtError("Expected a value, found end of input")
        return self._scalar(self._bare())

    def _compound(self) -> dict[str, Any]:
        self._take()  # {
        result: dict[str, Any] = {}
        while True:
            char = self._peek()
            if char is None:
                raise FtbSnbtError("Unclosed compound")
            if char == "}":
                self._take()
                return result
            if char == ",":
                self._take()
                continue
            if char in ("{", "[", "]", ":"):
                raise FtbSnbtError(f"Unexpected {char!r} in compound")
            if char in ("'", '"'):
                key = self._quoted()
            else:
                key = self._bare()
            if self._take() != ":":
                raise FtbSnbtError(f"Expected ':' after key {key!r}")
            result[str(key)] = self.parse_value()
            # A comma is optional in FTB's multiline format.

    def _list(self) -> list[Any]:
        self._take()  # [
        result: list[Any] = []
        first = self._peek()
        if first is not None and first.lower() in ("b", "i", "l"):
            saved = self.pos
            token = self._bare()
            if _TYPED_ARRAY_RE.fullmatch(token):
                pass  # Typed-array marker; values follow.
            else:
                self.pos = saved
        while True:
            char = self._peek()
            if char is None:
                raise FtbSnbtError("Unclosed list")
            if char == "]":
                self._take()
                return result
            if char == ",":
                self._take()
                continue
            result.append(self.parse_value())


def parse_snbt(source: str) -> Any:
    """Parse one complete FTB SNBT value."""
    parser = _Parser(source)
    value = parser.parse_value()
    if parser._peek() is not None:
        raise FtbSnbtError(f"Unexpected trailing content at offset {parser.pos}")
    return value
