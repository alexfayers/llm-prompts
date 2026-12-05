"""Render templates with variable substitution and frontmatter transformation."""

from __future__ import annotations

import argparse
import contextlib
import glob
import io
import json
import os
import re
import shutil
import sys
from functools import cache
from pathlib import Path
from typing import TYPE_CHECKING

from cline_hooks.plugins.file_structure import MAX_FILES_PER_FOLDER
from jinja2 import BaseLoader, Environment, FileSystemLoader, Template, Undefined

from ..home import user_home
from ..tools import repos

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence


_READ_CACHE: dict[tuple[Path, int, int], str] = {}


def clear_read_cache() -> None:
    """Forget every file content cached by `_read_text`."""
    _READ_CACHE.clear()


def _read_text(path: Path) -> str:
    """Read UTF-8 text from disk, reusing content for an unchanged file.

    Args:
        path: Path to read.

    Returns:
        File content.
    """
    stat = path.stat()
    key = (path, stat.st_mtime_ns, stat.st_size)
    if key not in _READ_CACHE:
        _READ_CACHE[key] = path.read_text(encoding="utf-8")
    return _READ_CACHE[key]


def load_vars(vars_path: Path) -> dict[str, str]:
    """Load a target's variables JSON merged over the shared variables.

    Args:
        vars_path: Target variables JSON path.

    Returns:
        Shared variables (if present) overridden by the target's own.
    """
    shared_path = vars_path.parent.parent / "shared" / "vars.json"
    shared: dict[str, str] = (
        json.loads(_read_text(shared_path)) if shared_path.exists() else {}
    )
    return {**shared, **json.loads(_read_text(vars_path))}


def parse_frontmatter(content: str) -> tuple[str, dict[str, str]]:
    """Extract YAML frontmatter and body from content.

    Args:
        content: Template content that may include frontmatter.

    Returns:
        Tuple containing body and parsed frontmatter.
    """
    frontmatter_match = re.match(r"^---\n(.*?)\n---\n?", content, re.DOTALL)

    if not frontmatter_match:
        return content, {}

    body = content[frontmatter_match.end() :].lstrip("\n")
    frontmatter_text = frontmatter_match.group(1)

    frontmatter_dict = {}
    for line in frontmatter_text.splitlines():
        if ": " not in line:
            continue
        key, _, value = line.partition(": ")
        frontmatter_dict[key.strip()] = value.strip().strip("'\"")

    return body, frontmatter_dict


def split_frontmatter(content: str) -> tuple[list[str], str] | None:
    """Split content into its frontmatter lines and verbatim body.

    Args:
        content: File content that may begin with a ``---`` frontmatter block.

    Returns:
        A ``(frontmatter_lines, body)`` pair, or ``None`` when no block is
        present. The body is returned verbatim (no leading-newline stripping).
    """
    match = re.match(r"^---\n(.*?)\n---\n?", content, re.DOTALL)
    if not match:
        return None
    return match.group(1).splitlines(), content[match.end() :]


_BLOCK_SCALAR_INDICATOR = re.compile(r"[>|][+-]?")


def resolve_frontmatter(frontmatter_lines: list[str]) -> dict[str, str] | None:
    """Resolve flat frontmatter lines into key/value strings, folding block scalars.

    Uses the same flat frontmatter model as :func:`parse_frontmatter`, but also
    folds ``>``/``|`` block-scalar values the way YAML would, instead of only
    returning their indicator line. A value line whose indicator carries
    trailing content beyond the bare ``>``/``>-``/``>+``/``|``/``|-``/``|+``
    marker - the shape of a suffix mistakenly appended onto the indicator
    itself, rather than as a continuation line - is malformed and fails the
    whole block.

    Args:
        frontmatter_lines: Frontmatter lines, as returned by split_frontmatter.

    Returns:
        Mapping of key to resolved value, or None if any value is malformed.
    """
    resolved: dict[str, str] = {}
    lines = frontmatter_lines
    i = 0
    while i < len(lines):
        key, _, raw_value = lines[i].partition(": ")
        key = key.strip()
        raw_value = raw_value.strip()
        i += 1
        if not raw_value or raw_value[0] not in ">|":
            resolved[key] = raw_value.strip("'\"")
            continue
        if not _BLOCK_SCALAR_INDICATOR.fullmatch(raw_value):
            return None

        block_lines: list[str] = []
        indent = None
        while i < len(lines) and (not lines[i].strip() or lines[i][:1] in " \t"):
            if lines[i].strip():
                if indent is None:
                    indent = len(lines[i]) - len(lines[i].lstrip())
                block_lines.append(lines[i][indent:])
            else:
                block_lines.append("")
            i += 1
        resolved[key] = ("\n" if raw_value[0] == "|" else " ").join(block_lines)
    return resolved


def frontmatter_list(value: str) -> list[str]:
    """Split a flat frontmatter list such as ``[a, b]`` into its items."""
    return [n.strip().strip("'\"") for n in value.strip("[]").split(",") if n.strip()]


def strip_gating_keys(content: str, keys: set[str]) -> str:
    """Remove gating frontmatter keys from content, preserving other keys verbatim.

    Uses the same flat frontmatter model as :func:`parse_frontmatter`. Lines whose
    key is in ``keys`` are dropped; all other lines are kept exactly as written. If
    no keys remain, the entire frontmatter block is removed.

    Args:
        content: File content that may begin with a frontmatter block.
        keys: Frontmatter keys to strip.

    Returns:
        Content with the named gating keys removed from its frontmatter.
    """
    split = split_frontmatter(content)
    if split is None:
        return content
    frontmatter_lines, body = split
    kept = [
        line
        for line in frontmatter_lines
        if line.partition(": ")[0].strip() not in keys
    ]
    if not kept:
        return body
    return "---\n" + "\n".join(kept) + "\n---\n" + body


class _PlaceholderUndefined(Undefined):
    """Undefined variable that renders back as its own ``{{NAME}}`` placeholder."""

    def __str__(self) -> str:
        return "{{" + str(self._undefined_name) + "}}"


CORE_PREFIX = "core:"
"""Template-name prefix that resolves in the core prompt root only."""


class _PromptRootLoader(BaseLoader):
    """Load templates by path under the prompt roots, overlays before core.

    A name starting with ``core:`` skips the overlays, so an overlay file can
    extend or include the core file it overrides.
    """

    def get_source(
        self, environment: Environment, template: str
    ) -> tuple[str, str, Callable[[], bool]]:
        from ..install import _discover_overlay_paths, prompts_dir

        core = prompts_dir("llm_prompts")
        if template.startswith(CORE_PREFIX):
            roots = [core]
            template = template.removeprefix(CORE_PREFIX)
        else:
            with contextlib.redirect_stderr(io.StringIO()):
                roots = [*_discover_overlay_paths(), core]
        return FileSystemLoader(roots).get_source(environment, template)


_JINJA_ENV = Environment(
    loader=_PromptRootLoader(),
    cache_size=0,
    undefined=_PlaceholderUndefined,
    autoescape=False,
    keep_trailing_newline=True,
    trim_blocks=True,
    lstrip_blocks=True,
)


@cache
def _compile_template(content: str) -> Template:
    """Compile ``content`` as a Jinja template.

    Args:
        content: Template source.

    Returns:
        The compiled template.
    """
    return _JINJA_ENV.from_string(content)


def _has_command(name: str) -> bool:
    """Report whether ``name`` resolves to an executable on PATH.

    Args:
        name: Command name to look up.

    Returns:
        True when the command is on PATH.
    """
    return shutil.which(name) is not None


_TRUTHY_ENV_VALUES = frozenset({"1", "true", "yes", "on"})


def env_set(name: str) -> bool:
    """Check whether an env var is turned on in the process env or Claude Code settings.

    Args:
        name: Environment variable name.

    Returns:
        True if the variable's value in ``os.environ``, else in the ``env``
        block of ``~/.claude/settings.json``, is one Claude Code reads as on.
    """
    value = os.environ.get(name)
    if not value:
        settings_path = user_home() / ".claude" / "settings.json"
        try:
            value = json.loads(_read_text(settings_path)).get("env", {}).get(name)
        except (json.JSONDecodeError, OSError):
            return False
    return str(value).strip().lower() in _TRUTHY_ENV_VALUES


def _setting(name: str) -> bool | int | float:
    """Return a ``config.toml`` setting, or its default when the file leaves it out.

    Args:
        name: The setting as ``table.key``.

    Returns:
        The setting's value.
    """
    from ..config.settings import configured

    return configured(name)


_JINJA_ENV.globals["has_command"] = _has_command
_JINJA_ENV.globals["setting"] = _setting
_JINJA_ENV.globals["env_set"] = env_set
_JINJA_ENV.globals["max_files_per_folder"] = MAX_FILES_PER_FOLDER
_JINJA_ENV.globals["repo_url"] = repos.repo_url
_JINJA_ENV.globals["ci_url"] = repos.ci_url
_JINJA_ENV.globals["ci_repo"] = repos.CI_REPO


def substitute_variables(content: str, variables: dict[str, str]) -> str:
    """Render ``content`` as a Jinja template with ``variables``.

    Args:
        content: Input content containing ``{{NAME}}`` placeholders and
            optional Jinja block tags.
        variables: Mapping of variable names to replacement values.

    Returns:
        Rendered content. Unknown variables stay as ``{{NAME}}``.

    Raises:
        jinja2.TemplateSyntaxError: If ``content`` is not a valid template.
    """
    return _compile_template(content).render(variables)


MEASURED_SKILL_DIR = "<skill-dir>"
"""Stand-in for ``{{SKILL_DIR}}`` when measuring a skill, whose installed path varies."""


def render_skill_part(part: str, variables: dict[str, str]) -> str:
    """Render a skill part, keeping its final newline.

    Args:
        part: Part source text.
        variables: Variables to substitute.

    Returns:
        Rendered part, ending in a newline when ``part`` does.
    """
    rendered = substitute_variables(part, variables)
    if part.endswith("\n") and not rendered.endswith("\n"):
        return rendered + "\n"
    return rendered


def find_unreplaced_variables(content: str) -> list[str]:
    """Find any {{VAR}} placeholders remaining after substitution.

    Args:
        content: Content after variable substitution.

    Returns:
        List of unreplaced variable names.
    """
    return re.findall(r"\{\{(\w+)\}\}", content)


def normalize_whitespace(content: str) -> str:
    """Collapse excessive blank lines to maximum of two.

    Args:
        content: Input text to normalize.

    Returns:
        Normalized content with a trailing newline.
    """
    return re.sub(r"\n{3,}", "\n\n", content).strip() + "\n"


CLAUDE_CODE_PATHS = "claude_code_paths"


def _scoped_paths(
    frontmatter: dict[str, str], override_key: str | None = None
) -> list[str]:
    """Return the glob patterns scoping a rule, honouring a target override.

    Args:
        frontmatter: Parsed frontmatter key-value pairs.
        override_key: Target-specific key that wins over ``paths`` when set.

    Returns:
        Stripped, non-empty glob patterns in source order.
    """
    raw = frontmatter.get("paths", "")
    if override_key is not None:
        raw = frontmatter.get(override_key, raw)
    return [p.strip() for p in raw.split(",") if p.strip()]


def render_for_kiro(body: str, frontmatter: dict[str, str]) -> str:
    """Render template for Kiro.

    Args:
        body: Template body.
        frontmatter: Parsed frontmatter key-value pairs.

    Returns:
        Kiro-formatted content, with inclusion-mode frontmatter when
        ``kiro_inclusion`` is set or ``paths`` scopes the rule, otherwise the
        normalized body only.
    """
    patterns = _scoped_paths(frontmatter, "kiro_file_match_pattern")
    inclusion = frontmatter.get("kiro_inclusion") or ("fileMatch" if patterns else None)
    if not inclusion:
        return normalize_whitespace(body)

    new_frontmatter = ["---", f"inclusion: {inclusion}"]
    if inclusion == "fileMatch" and patterns:
        if len(patterns) == 1:
            new_frontmatter.append(f"fileMatchPattern: '{patterns[0]}'")
        else:
            joined = ", ".join(f"'{p}'" for p in patterns)
            new_frontmatter.append(f"fileMatchPattern: [{joined}]")
    if inclusion == "auto":
        if "name" in frontmatter:
            new_frontmatter.append(f"name: {frontmatter['name']}")
        if "description" in frontmatter:
            new_frontmatter.append(f"description: {frontmatter['description']}")
    new_frontmatter.append("---")
    output = "\n".join(new_frontmatter) + "\n\n" + body
    return normalize_whitespace(output)


def render_for_claude_code(body: str, frontmatter: dict[str, str]) -> str:
    """Render template for Claude Code.

    Args:
        body: Template body.
        frontmatter: Parsed frontmatter key-value pairs.

    Returns:
        Normalized body, prefixed with a ``paths`` block when the rule is
        scoped to specific files.
    """
    patterns = _scoped_paths(frontmatter, CLAUDE_CODE_PATHS)
    if not patterns:
        return normalize_whitespace(body)
    listed = "\n".join(f'  - "{p}"' for p in patterns)
    return normalize_whitespace(f"---\npaths:\n{listed}\n---\n\n{body}")


def render_for_codex(body: str) -> str:
    """Render template for Codex.

    Args:
        body: Template body.

    Returns:
        Normalized body content.
    """
    return normalize_whitespace(body)


def resolve_source_file(frontmatter: dict[str, str]) -> Path | None:
    """Find the newest file matching the ``source_file`` glob.

    Args:
        frontmatter: Parsed frontmatter key-value pairs.

    Returns:
        The match with the latest mtime (path breaks ties), or None when the key
        is absent or nothing matches.
    """
    matches = glob.glob(os.path.expanduser(frontmatter.get("source_file", "")))
    return max(
        map(Path, matches), key=lambda p: (p.stat().st_mtime_ns, p), default=None
    )


def substitute_template(template_path: str, variables_path: str) -> str:
    """Substitute a template file's variables, leaving its frontmatter intact.

    Args:
        template_path: Path to the template file.
        variables_path: Path to JSON file with variables.

    Returns:
        The template content after variable substitution.
    """
    template_content = _read_text(Path(template_path))
    variables = load_vars(Path(variables_path))
    variables.setdefault(
        "REPO_ROOT", str(Path(__file__).parent.parent.parent.resolve())
    )
    return substitute_variables(template_content, variables)


def render_template(template_path: str, variables_path: str, target: str) -> str:
    """Render a template file with variable substitution.

    Args:
        template_path: Path to the template file.
        variables_path: Path to JSON file with variables.
        target: Target format (`kiro`, `claude-code`, `codex`, `antigravity`, `opencode`, or `pi`).

    Returns:
        Rendered content.

    Raises:
        ValueError: If target is not a recognised format.
    """
    body, frontmatter = parse_frontmatter(
        substitute_template(template_path, variables_path)
    )
    source = resolve_source_file(frontmatter)
    if source:
        body = _read_text(source)

    # Render based on target
    if target == "kiro":
        return render_for_kiro(body, frontmatter)
    if target == "claude-code":
        return render_for_claude_code(body, frontmatter)
    if target in ("codex", "antigravity", "opencode", "pi"):
        return render_for_codex(body)
    msg = f"Unknown target format: {target}"
    raise ValueError(msg)


def build_parser() -> argparse.ArgumentParser:
    """Build a command-line argument parser.

    Returns:
        Configured argument parser.
    """
    parser = argparse.ArgumentParser(
        description="Render a template file for an agent.",
    )
    parser.add_argument("template_path", help="Path to the template file.")
    parser.add_argument("variables_path", help="Path to JSON file with variables.")
    parser.add_argument(
        "target",
        choices=[
            "kiro",
            "claude-code",
            "codex",
            "antigravity",
            "opencode",
            "pi",
        ],
        help="Output target format.",
    )
    return parser


def run_cli(argv: Sequence[str] | None = None) -> int:
    """Run the command-line interface.

    Args:
        argv: Optional argument sequence excluding program name.

    Returns:
        Process exit code.
    """
    parser = build_parser()
    args = parser.parse_args(argv)
    output = render_template(args.template_path, args.variables_path, args.target)
    sys.stdout.write(output)
    return 0


if __name__ == "__main__":
    raise SystemExit(run_cli())
