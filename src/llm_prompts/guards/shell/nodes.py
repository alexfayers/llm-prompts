"""Parsing a shell line into bashlex nodes, heredoc bodies included."""

from __future__ import annotations

import re
from typing import Any, cast

HEREDOC_BODY = re.compile(
    r"(?P<op><<(?P<dash>-)?\s*(?P<escape>\\?)(?P<quote>['\"]?)(?P<word>\w+)(?P=quote))"
    r"(?P<rest>[^\n]*\n).*?^(?(dash)\t*)(?P=word)$",
    re.DOTALL | re.MULTILINE,
)


def shell_nodes(line: str) -> list[Any] | None:
    """Return the bashlex nodes of a shell line, or None where it does not parse.

    Where the line does not parse as it is, the literal body of each heredoc whose delimiter is quoted is left out, and the result counts only where each such delimiter ends its word and starts a heredoc redirect, and the rest of its line holds no quote, backtick, `$(` or line continuation.
    """
    import bashlex  # type: ignore[import-untyped]
    import bashlex.ast  # type: ignore[import-untyped]
    import bashlex.errors  # type: ignore[import-untyped]

    try:
        return cast("list[Any]", bashlex.parse(line))
    except (bashlex.errors.ParsingError, IndexError):
        pass
    text, rewritten, end = "", set(), 0
    for m in HEREDOC_BODY.finditer(line):
        if m["escape"] or m["quote"]:
            if not re.match(r"[\s;&|<>()]", m["rest"]) or re.search(
                r"['\"`]|\$\(|\\\n", m["rest"]
            ):
                return None
            text += line[end : m.start()]
            rewritten.add(len(text))
            text += f"<<{m['word']}{m['rest']}{m['word']}"
            end = m.end()
    try:
        nodes = bashlex.parse(text + line[end:]) if rewritten else None
    except (bashlex.errors.ParsingError, IndexError):
        return None
    redirects: set[int] = set()

    class Collect(bashlex.ast.nodevisitor):  # type: ignore[misc]
        def visitnode(self, n: Any) -> None:
            if n.kind == "redirect" and n.type == "<<":
                redirects.add(n.pos[0])

    for node in nodes or []:
        Collect().visit(node)
    return cast("list[Any]", nodes) if nodes and rewritten <= redirects else None
