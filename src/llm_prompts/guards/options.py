"""Option tables of the git commands the guards parse."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class OptionSpec:
    """The options of a git command, from its `-h` list."""

    short: dict[str, str]
    long: tuple[str, ...]
    value: frozenset[str] = frozenset()
    attached_value: frozenset[str] = frozenset()

    def parse(self, words: list[str]) -> tuple[set[str], list[str]] | None:
        """Return the full option names and the pathspecs of the arguments, or None where an option is unknown or ambiguous."""
        names = [*self.long, *(f"no-{name}" for name in self.long)]
        options: set[str] = set()
        pathspecs: list[str] = []
        rest = iter(words)
        for word in rest:
            if word == "--":
                pathspecs.extend(rest)
            elif word.startswith("--"):
                name, equals, _ = word[2:].partition("=")
                matches = (
                    [name]
                    if name in names
                    else [full for full in names if full.startswith(name)]
                )
                if len(matches) != 1:
                    return None
                options.add(matches[0])
                if matches[0] in self.value and not equals:
                    next(rest, None)
            elif word.startswith("-") and word != "-":
                for position, letter in enumerate(word[1:], 2):
                    if letter not in self.short:
                        return None
                    options.add(self.short[letter])
                    if self.short[letter] in self.value | self.attached_value:
                        if self.short[letter] in self.value and position == len(word):
                            next(rest, None)
                        break
            else:
                pathspecs.append(word)
        return options, pathspecs


_COMMIT_SHORT_OPTIONS = {
    "q": "quiet",
    "v": "verbose",
    "F": "file",
    "m": "message",
    "c": "reedit-message",
    "C": "reuse-message",
    "s": "signoff",
    "t": "template",
    "e": "edit",
    "S": "gpg-sign",
    "a": "all",
    "i": "include",
    "p": "patch",
    "o": "only",
    "n": "no-verify",
    "z": "null",
    "u": "untracked-files",
}
COMMIT_OPTIONS = OptionSpec(
    _COMMIT_SHORT_OPTIONS,
    (
        *_COMMIT_SHORT_OPTIONS.values(),
        *("author", "date", "fixup", "squash", "reset-author", "trailer"),
        *("cleanup", "status", "interactive", "verify", "dry-run", "short"),
        *("branch", "ahead-behind", "porcelain", "long", "amend"),
        *("post-rewrite", "pathspec-from-file", "pathspec-file-nul"),
    ),
    frozenset(
        {"file", "message", "reedit-message", "reuse-message", "template"}
        | {"author", "date", "fixup", "squash", "trailer", "cleanup"}
        | {"pathspec-from-file"}
    ),
    frozenset({"gpg-sign", "untracked-files"}),
)
