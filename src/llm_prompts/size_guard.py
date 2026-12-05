"""Measures installed-artifact sizes against `size_limits.py`'s thresholds.

Rules that need `herdr` are measured as if it is on PATH.

Every measurement replicates the render-vs-linked dispatch `install.py` itself
uses (`_collect_content_srcs`'s `agent_specific` flag): shared sources are
rendered with variables substituted, agent-specific sources are only stripped
of their gating keys. Calling a per-target render function directly, or
re-implementing that dispatch, understates measurements and is exactly the
class of bug this guard exists to catch.
"""

from __future__ import annotations

import contextlib
import fnmatch
import hashlib
import io
import json
import re
import shutil
import tempfile
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path

from jinja2 import TemplateError

from .install import (
    AGENT_CLASSES,
    _Agent,
    _agent_source_dirs,
    _builtin_skill_vars,
    _collect_content_srcs,
    _discover_overlay_paths,
    _expand_agent_variants,
    _expanded_definition,
    _linked_content,
    _passes_gate,
    _pi_agent_dialect,
    _pi_definitions,
    _PiRuleBundle,
    _rendered_content,
    _resolve_priority_sources,
    _skill_layers,
    _skill_part_files,
    _targets_agent,
    assume_commands,
    content_subdirs,
    prompts_dir,
)
from .prompt_lint import (
    MAX_SENTENCE_WORDS,
    MIN_REPEATED_WORDS,
    lint_line,
    sentences,
    word_count,
)
from .render_template import (
    MEASURED_SKILL_DIR,
    _read_text,
    find_unreplaced_variables,
    parse_frontmatter,
    render_skill_part,
    resolve_frontmatter,
    split_frontmatter,
    substitute_variables,
)
from .size_limits import (
    AGENT_DESCRIPTION_CHARS,
    COLLECTION_BYTES,
    COLLECTION_CEILING_METRICS,
    COLLECTION_SCHEDULE,
    DECLARABLE_METRICS,
    FINALS,
    FRONTMATTER_VALID,
    LINE_METRICS,
    NO_LAZY_CONTINUATIONS,
    NO_LONG_LINES,
    NO_UNSUBSTITUTED_PLACEHOLDERS,
    PI_ROLE_PROMPT_BYTES,
    PROMPT_LINT,
    RULE_BYTES,
    RULE_LINES,
    SCHEDULES,
    SKILL_BODY_BYTES,
    SKILL_DESCRIPTION_CHARS,
    TEMPLATE_RENDERS,
    UNITS,
    WORKFLOW_BYTES,
    WORKFLOW_LINES,
)

CHECKED_TARGETS: tuple[str, ...] = tuple(AGENT_CLASSES)
ALLOWANCES_FILENAME = "size_allowances.json"
_LIST_ITEM = re.compile(r"\s*(?:[-*+]|\d+[.)])\s")
_FENCE = re.compile(r"`{3,}|~{3,}")
_CODE_INDENT = 4
_TAB_STOP = 4
_BLOCK_START = re.compile(r"[#|><]|\{[%#]|([-*_])(?:[ \t]*\1){2,}[ \t]*$")
_FIXES = {
    NO_LONG_LINES: "wrap the line",
    NO_LAZY_CONTINUATIONS: "indent the line under its list item",
    PROMPT_LINT: "reword the line",
    NO_UNSUBSTITUTED_PLACEHOLDERS: "replace or escape the variable",
    FRONTMATTER_VALID: "fix the frontmatter",
    TEMPLATE_RENDERS: "fix the template syntax",
}


@dataclass(frozen=True)
class Artifact:
    """One measured value for one installed artifact.

    Args:
        metric: Metric identifier from `size_limits.py`.
        target: Render target this measurement is for.
        dest_name: Installed destination filename or skill/agent name.
        value: Measured value - an int for size metrics, a bool for the
            unconditional frontmatter/placeholder checks.
        source: Source file path, for failure reporting.
        allowance: Declared per-artifact ceiling from the owning root's
            `size_allowances.json`, or None if undeclared.
        lines: Line numbers the value was measured at.
        names: Unreplaced variable names a placeholder check found.
    """

    metric: str
    target: str
    dest_name: str
    value: int | bool
    source: Path
    allowance: int | None = None
    lines: tuple[int, ...] = ()
    names: tuple[str, ...] = ()


@dataclass(frozen=True)
class Violation:
    """One artifact that failed its metric's ceiling.

    `cut_to` is the size that ends the failure, where it differs from
    `threshold` (an edit only has to stop growing an already-oversized file).
    """

    metric: str
    target: str
    dest_name: str
    actual: int | bool
    threshold: int | bool
    source: Path
    lines: tuple[int, ...] = ()
    cut_to: int | None = None
    names: tuple[str, ...] = ()


@dataclass(frozen=True)
class CheckResult:
    """Outcome of a full `check()` run."""

    passed: bool
    artifacts: list[Artifact]
    violations: list[Violation]
    report: str
    declaration_errors: list[str] = field(default_factory=list)
    stale: list[str] = field(default_factory=list)


MEASURED_AS_PRESENT = ("herdr",)


def _own_root_dir() -> Path:
    """Return this package's own prompts directory.

    Variables are always resolved from here, regardless of which `roots` are
    being scanned - an overlay's own prompts directory never ships its own
    `vars.json`, matching how `install.main()` renders overlay content with
    the consuming package's variables.

    Returns:
        Path to `llm_prompts`'s own `prompts` directory.
    """
    return prompts_dir("llm_prompts")


def _own_vars_path(target: str, vars_root: Path | None = None) -> Path:
    """Return the variables JSON path for a target.

    Args:
        target: Render target.
        vars_root: Prompts directory to read variables from, instead of this
            package's own.
    """
    return (vars_root or _own_root_dir()) / target / "vars.json"


def _agent_for(target: str, root: Path) -> _Agent:
    """Build a throwaway `_Agent` scoped to `root`, for dispatch/name lookups only.

    Only used to drive `_collect_content_srcs`'s dest-name mapping and
    agent-specific source discovery under `root` - never installed, so its
    `dirs` mapping is unused and left empty.

    Args:
        target: Target agent name.
        root: Prompts directory to scope this agent to.

    Returns:
        The target's `_Agent` subclass instance rooted at `root`.
    """
    return AGENT_CLASSES[target](name=target, root_dir=root, dirs={})


def _resolve_content_frontmatter(
    content: str,
) -> tuple[str, dict[str, str], bool]:
    """Split and resolve a content string's frontmatter, folding block scalars.

    Args:
        content: File content that may begin with a frontmatter block.

    Returns:
        A ``(body, resolved_frontmatter, frontmatter_valid)`` triple. Content
        with no frontmatter block resolves to an empty mapping and is valid.
    """
    split = split_frontmatter(content)
    if split is None:
        return content, {}, True
    frontmatter_lines, body = split
    resolved = resolve_frontmatter(frontmatter_lines)
    return body, (resolved or {}), resolved is not None


@dataclass(frozen=True)
class _LineScan:
    """What `_scan_lines` measures on one source's prose lines."""

    longest: int
    longest_line: int | None
    lazy_lines: tuple[int, ...]
    lint: dict[int, list[str]]
    sentences: tuple[tuple[int, str], ...]


def _scan_lines(content: str) -> _LineScan:
    """Measure a source's prose lines, joining wrapped lines into sentences.

    Frontmatter and lines inside ``` or ~~~ fences are skipped. A delimiter
    indented `_CODE_INDENT` or more past its list item's text is not a fence,
    and a fence ends where a line dedents out of its list item. Tabs indent
    to `_TAB_STOP`-column stops.
    Table rows (starting with ``|``) are skipped for line length and sentences.
    A lazy continuation is a column-0 prose line directly after a list item's
    line. Every other line goes through `lint_line`. A blank line, fence,
    heading or other block start ends a sentence, and a list item starts one.

    Args:
        content: Source text.
    """
    lines = content.splitlines()
    split = split_frontmatter(content)
    start = len(split[0]) + 2 if split else 0
    longest, line_number = 0, None
    lazy_lines: list[int] = []
    lint: dict[int, list[str]] = {}
    prose: list[tuple[int, str]] = []
    fence, fence_column, in_item = "", 0, False
    columns: list[int] = []
    for number, line in enumerate(lines[start:], start + 1):
        stripped = line.lstrip()
        indent = len(line[: len(line) - len(stripped)].expandtabs(_TAB_STOP))
        if fence and stripped and indent < fence_column:
            fence = ""
        if stripped and not fence:
            columns = [c for c in columns if c <= indent]
        column = fence_column if fence else (columns[-1] if columns else 0)
        delimiter = _FENCE.match(stripped) if indent - column < _CODE_INDENT else None
        if fence:
            if (
                delimiter
                and delimiter[0].startswith(fence)
                and not stripped[delimiter.end() :].strip()
            ):
                fence = ""
            continue
        if delimiter:
            fence, fence_column, in_item = delimiter[0], column, False
            prose.append((number, ""))
            continue
        if not stripped.startswith("|") and len(line) > longest:
            longest, line_number = len(line), number
        if found := lint_line(line):
            lint[number] = found
        item = _LIST_ITEM.match(line)
        if not stripped or stripped.startswith("|"):
            prose.append((number, ""))
        elif _BLOCK_START.match(line):
            prose += [(number, ""), (number, line), (number, "")]
        elif item:
            prose += [(number, ""), (number, line[item.end() :])]
        else:
            prose.append((number, line))
        if not stripped or _BLOCK_START.match(line):
            in_item = False
        elif item:
            in_item = True
            columns.append(len(line[: item.end()].expandtabs(_TAB_STOP)))
        elif in_item and line == stripped:
            lazy_lines.append(number)
    joined = tuple(sentences(prose))
    for number, sentence in joined:
        if word_count(sentence) > MAX_SENTENCE_WORDS:
            lint.setdefault(number, []).append("long-sentence")
    return _LineScan(longest, line_number, tuple(lazy_lines), lint, joined)


def _line_artifacts(target: str, dest_name: str, source: Path) -> Iterator[Artifact]:
    """Yield the source's longest prose line, lazy list continuations and lint.

    Args:
        target: Target name to record on the yielded artifacts.
        dest_name: Installed destination name.
        source: Source file path.
    """
    scan = _scan_lines(_read_text(source))
    yield Artifact(
        NO_LONG_LINES,
        target,
        dest_name,
        scan.longest,
        source,
        lines=(scan.longest_line,) if scan.longest_line else (),
    )
    yield Artifact(
        NO_LAZY_CONTINUATIONS,
        target,
        dest_name,
        len(scan.lazy_lines),
        source,
        lines=scan.lazy_lines,
    )
    yield Artifact(
        PROMPT_LINT,
        target,
        dest_name,
        not scan.lint,
        source,
        lines=tuple(sorted(scan.lint)),
        names=tuple(sorted({n for names in scan.lint.values() for n in names})),
    )


# Source globs whose files may share sentences, as each loads without the
# others: every agent role prompt with the reply format it restates, and the
# steps several skills each restate.
_COPY_GROUPS: tuple[tuple[str, ...], ...] = (
    (
        "*/agents/*.md",
        "shared/includes/team-member-tail.md",
        "shared/rules/anti-yap.md",
    ),
    ("pi/skills/pi-help/SKILL.md", "shared/rules/000-rule-sources.md"),
    (
        "shared/skills/pre-implementation/SKILL.md",
        "shared/skills/session-end/SKILL.md",
        "shared/workflows/pre-start.md",
    ),
)


def _copy_key(relative: Path) -> str:
    """Name the `_COPY_GROUPS` group `relative` is in, else `relative` itself.

    Args:
        relative: Source path relative to its prompts root.
    """
    for index, globs in enumerate(_COPY_GROUPS):
        if any(fnmatch.fnmatch(relative.as_posix(), glob) for glob in globs):
            return f"group {index}"
    return relative.as_posix()


def _repeat_artifacts(
    root: Path, source: Path | None = None, content: str | None = None
) -> Iterator[Artifact]:
    """Yield a repeated-sentence lint per source, or only for `source`.

    A sentence of `MIN_REPEATED_WORDS` or more prose words repeats when another
    source under `root` holds it too, unless both are in one `_COPY_GROUPS`
    group. Case and spacing are ignored.

    Args:
        root: Prompts directory to compare sources across.
        source: The one source to measure, if not all of them.
        content: `source`'s hypothetical text.
    """
    found: dict[str, set[str]] = {}
    scanned: dict[Path, list[tuple[int, str]]] = {}
    md_files = {path for path in root.rglob("*.md") if path.is_file()}
    for path in sorted(md_files | ({source} if source else set())):
        text = content if path == source and content is not None else _read_text(path)
        relative = path.relative_to(root)
        keyed = [
            (number, " ".join(sentence.lower().split()))
            for number, sentence in _scan_lines(text).sentences
            if word_count(sentence) >= MIN_REPEATED_WORDS
        ]
        scanned[path] = keyed
        for _, key in keyed:
            found.setdefault(key, set()).add(_copy_key(relative))
    for path, keyed in scanned.items():
        if source is not None and path != source:
            continue
        relative = path.relative_to(root)
        lines = tuple(sorted({number for number, key in keyed if len(found[key]) > 1}))
        yield Artifact(
            PROMPT_LINT,
            relative.parts[0],
            relative.as_posix(),
            not lines,
            path,
            lines=lines,
            names=("repeated-sentence",) * bool(lines),
        )


def _without_foreign_line_checks(
    artifacts: Iterable[Artifact], root: Path
) -> Iterator[Artifact]:
    """Drop `_line_artifacts` metrics unless `root` is this package's own.

    Args:
        artifacts: Artifacts measured under `root`.
        root: Prompts directory the artifacts were measured from.
    """
    own = root.resolve() == _own_root_dir().resolve()
    return (a for a in artifacts if own or a.metric not in LINE_METRICS)


def _common_artifacts(
    content: str, metric_prefix_target: str, dest_name: str, source: Path
) -> Iterator[Artifact]:
    """Yield the unconditional frontmatter-validity/placeholder checks for content.

    Args:
        content: Fully rendered/substituted/linked content, as installed.
        metric_prefix_target: Target name to record on the yielded artifacts.
        dest_name: Installed destination name.
        source: Source file path.
    """
    _, _, frontmatter_valid = _resolve_content_frontmatter(content)
    yield Artifact(
        FRONTMATTER_VALID, metric_prefix_target, dest_name, frontmatter_valid, source
    )
    yield from _line_artifacts(metric_prefix_target, dest_name, source)
    yield _placeholder_artifact(content, metric_prefix_target, dest_name, source)


def _placeholder_artifact(
    content: str, target: str, dest_name: str, source: Path
) -> Artifact:
    """Measure whether rendered content has no unreplaced `{{VAR}}` left."""
    names = tuple(dict.fromkeys(find_unreplaced_variables(content)))
    return Artifact(
        NO_UNSUBSTITUTED_PLACEHOLDERS, target, dest_name, not names, source, names=names
    )


def _declared_allowances(root: Path) -> tuple[dict[str, dict[str, int]], list[str]]:
    """Load and validate one root's declared per-artifact size allowances.

    Args:
        root: Prompts directory whose `size_allowances.json` to load.

    Returns:
        A ``(allowances, errors)`` pair. `allowances` maps metric to
        dest_name to ceiling; a metric with any error contributes no
        allowances. `errors` are human-readable lines naming the file.
    """
    path = root / ALLOWANCES_FILENAME
    if not path.is_file():
        return {}, []

    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        return {}, [f"{path}: could not parse JSON: {e}"]

    allowances: dict[str, dict[str, int]] = {}
    errors: list[str] = []
    for metric, entries in raw.items():
        if metric not in DECLARABLE_METRICS:
            errors.append(f"{path}: unknown metric '{metric}'")
            continue
        if not isinstance(entries, dict):
            errors.append(f"{path}: '{metric}' must map dest names to ceilings")
            continue
        metric_errors = []
        resolved: dict[str, int] = {}
        for dest_name, ceiling in entries.items():
            if (
                isinstance(ceiling, bool)
                or not isinstance(ceiling, int)
                or ceiling <= 0
            ):
                metric_errors.append(
                    f"{path}: '{metric}.{dest_name}' must be a positive int, "
                    f"got {ceiling!r}"
                )
                continue
            resolved[dest_name] = ceiling
        if metric_errors:
            errors.extend(metric_errors)
            continue
        allowances[metric] = resolved
    return allowances, errors


def _iter_rendered_kind_artifacts(
    root: Path,
    target: str,
    subdir: str,
    bytes_metric: str,
    lines_metric: str,
    allowances: dict[str, dict[str, int]],
    vars_root: Path | None = None,
) -> Iterator[Artifact]:
    """Yield size/validity artifacts for one rules/workflows subdir.

    Replicates `_collect_content_srcs`'s dispatch exactly: shared sources are
    rendered with variables substituted, agent-specific sources are only
    stripped of gating keys.

    Args:
        root: Prompts directory being scanned.
        target: Render target.
        subdir: Content subdirectory (``"rules"`` or ``"workflows"``).
        bytes_metric: Metric identifier for the byte-count measurement.
        lines_metric: Metric identifier for the line-count measurement.
        allowances: This root's declared per-artifact ceilings.
        vars_root: Prompts directory to read variables from, instead of this
            package's own.
    """
    agent = _agent_for(target, root)
    shared_src = root / "shared" / subdir
    vars_path = _own_vars_path(target, vars_root)

    for dest_name, src, agent_specific in _collect_content_srcs(
        agent, subdir, shared_src, [], []
    ):
        try:
            content = (
                _linked_content(src)
                if agent_specific
                else _rendered_content(src, vars_path, target)
            )
        except TemplateError:
            yield Artifact(TEMPLATE_RENDERS, target, dest_name, False, src)
            continue
        yield Artifact(
            bytes_metric,
            target,
            dest_name,
            len(content.encode()),
            src,
            allowances.get(bytes_metric, {}).get(dest_name),
        )
        yield Artifact(
            lines_metric,
            target,
            dest_name,
            len(content.splitlines()),
            src,
            allowances.get(lines_metric, {}).get(dest_name),
        )
        yield from _common_artifacts(content, target, dest_name, src)


def _iter_skill_artifacts(
    root: Path,
    target: str,
    allowances: dict[str, dict[str, int]],
    vars_root: Path | None = None,
) -> Iterator[Artifact]:
    """Yield size/validity artifacts for shared and per-target skills.

    Skills never split by shared-vs-agent-specific the way rules/workflows do
    - every skill's `SKILL.md` is substituted (never rendered), matching
    `_materialize_builtin_skill`. Each installed sibling `*.md` part, from any
    layer, is measured rendered like `SKILL.md`.

    Args:
        root: Prompts directory being scanned.
        target: Render target.
        allowances: This root's declared per-artifact ceilings.
        vars_root: Prompts directory to read variables from, instead of this
            package's own.
    """
    candidate_dirs = [root / "shared" / "skills", root / target / "skills"]
    variables = {
        **_builtin_skill_vars(_own_vars_path(target, vars_root)),
        "SKILL_DIR": MEASURED_SKILL_DIR,
    }

    def gate(skill_dir: Path) -> bool:
        skill_md = skill_dir / "SKILL.md"
        if not skill_md.is_file():
            return False
        if not _passes_gate(skill_md):
            return False
        return _targets_agent(skill_md, target)

    resolved = _resolve_priority_sources(
        candidate_dirs,
        lambda d: [p for p in sorted(d.iterdir()) if p.is_dir()],
        lambda p: p.name,
        gate,
    )
    for name, skill_dir in resolved:
        skill_md = skill_dir / "SKILL.md"
        try:
            substituted = substitute_variables(_read_text(skill_md), variables)
        except TemplateError:
            yield Artifact(TEMPLATE_RENDERS, target, name, False, skill_md)
            continue
        # `parse_frontmatter`'s body drops the blank line separating it from
        # the frontmatter block, matching what the metric intends to measure.
        body, _ = parse_frontmatter(substituted)
        _, frontmatter, _ = _resolve_content_frontmatter(substituted)
        yield Artifact(
            SKILL_BODY_BYTES,
            target,
            name,
            len(body.encode()),
            skill_md,
            allowances.get(SKILL_BODY_BYTES, {}).get(name),
        )
        yield Artifact(
            SKILL_DESCRIPTION_CHARS,
            target,
            name,
            len(frontmatter.get("description", "")),
            skill_md,
            allowances.get(SKILL_DESCRIPTION_CHARS, {}).get(name),
        )
        yield from _common_artifacts(substituted, target, name, skill_md)
    skill_names = sorted(
        {
            skill_dir.name
            for candidate in candidate_dirs
            if candidate.is_dir()
            for skill_dir in candidate.iterdir()
            if skill_dir.is_dir()
        }
    )
    for name in skill_names:
        for part in _skill_part_files(_skill_layers(candidate_dirs, name, gate)):
            yield from _iter_part_artifacts(
                part, target, f"{name}/{part.name}", allowances, variables
            )


def _iter_part_artifacts(
    part: Path,
    target: str,
    dest_name: str,
    allowances: dict[str, dict[str, int]],
    variables: dict[str, str],
) -> Iterator[Artifact]:
    """Yield size/validity artifacts for one skill part file, rendered.

    Args:
        part: Part file beside its skill's `SKILL.md`.
        target: Render target.
        dest_name: Installed name, ``<skill>/<part>.md``.
        allowances: This root's declared per-artifact ceilings.
        variables: Variables the part is rendered with.
    """
    try:
        content = render_skill_part(_read_text(part), variables)
    except TemplateError:
        yield Artifact(TEMPLATE_RENDERS, target, dest_name, False, part)
        return
    yield Artifact(
        SKILL_BODY_BYTES,
        target,
        dest_name,
        len(content.encode()),
        part,
        allowances.get(SKILL_BODY_BYTES, {}).get(dest_name),
    )
    yield _placeholder_artifact(content, target, dest_name, part)
    yield from _line_artifacts(target, dest_name, part)


def _iter_agent_artifacts(
    root: Path,
    target: str,
    allowances: dict[str, dict[str, int]],
    vars_root: Path | None = None,
) -> Iterator[Artifact]:
    """Yield post-expansion description/validity artifacts for claude-code agents.

    For pi, yields only the line checks of each agent source pi installs.

    Each source is substituted with the target's variables, matching
    `_install_agents`. A `generate_variants` source is measured once per
    generated variant, since that is what actually gets installed.

    Args:
        root: Prompts directory being scanned.
        target: Render target.
        allowances: This root's declared per-artifact ceilings.
        vars_root: Prompts directory to read variables from, instead of this
            package's own.
    """
    if target == "pi":
        for agents_dir in _agent_source_dirs(root, [], target):
            for src in sorted(agents_dir.glob("*.md")):
                yield from _line_artifacts(target, src.name, src)
    if target != "claude-code":
        return
    sources = [
        src
        for agents_dir in _agent_source_dirs(root, [], target)
        for src in sorted(agents_dir.glob("*.md"))
    ]
    variables = _builtin_skill_vars(_own_vars_path(target, vars_root))
    for src in sources:
        try:
            rendered = substitute_variables(_read_text(src), variables)
        except TemplateError:
            yield Artifact(TEMPLATE_RENDERS, target, src.name, False, src)
            continue
        _, base_frontmatter = parse_frontmatter(rendered)
        variants = (
            _expand_agent_variants(src, variables=variables)
            if "generate_variants" in base_frontmatter
            else [(src.name, rendered)]
        )
        for name, content in variants:
            _, frontmatter, valid = _resolve_content_frontmatter(content)
            yield Artifact(
                AGENT_DESCRIPTION_CHARS,
                target,
                name,
                len(frontmatter.get("description", "")) if valid else 0,
                src,
                allowances.get(AGENT_DESCRIPTION_CHARS, {}).get(name),
            )
            yield from _common_artifacts(content, target, name, src)


def _iter_pi_role_artifacts(
    roots: Sequence[Path], vars_root: Path | None = None
) -> Iterator[Artifact]:
    """Yield the expanded prompt size of each pi agent definition and the lead.

    Measures the resolved installation union: the global ``AGENTS.md`` as the
    ``lead`` artifact, and each generated definition with its rule references
    expanded.

    Args:
        roots: Prompts directories, this package's own first, then overlays.
        vars_root: Prompts directory to read variables from, instead of this
            package's own.
    """
    if not roots:
        return
    root, overlays = roots[0], list(roots[1:])
    allowances = _declared_allowances(root)[0].get(PI_ROLE_PROMPT_BYTES, {})
    vars_path = _own_vars_path("pi", vars_root)
    bundle = _PiRuleBundle.build(_agent_for("pi", root), overlays, vars_path=vars_path)
    for src, _ in (*bundle.failures, *bundle.selector_errors):
        yield Artifact(TEMPLATE_RENDERS, "pi", src.name, False, src)
    yield Artifact(
        PI_ROLE_PROMPT_BYTES,
        "pi",
        "lead",
        len(bundle.lead_text().encode()),
        root,
        allowances.get("lead"),
    )
    definitions, failed = _pi_definitions(
        _agent_source_dirs(root, overlays, "pi"),
        bundle,
        _pi_agent_dialect(root, overlays, strict_skills=False),
        _builtin_skill_vars(vars_path),
    )
    for src in failed:
        yield Artifact(TEMPLATE_RENDERS, "pi", src.name, False, src)
    for name, src, content in definitions:
        try:
            expanded = _expanded_definition(content, bundle.texts)
        except ValueError:
            yield Artifact(TEMPLATE_RENDERS, "pi", name, False, src)
            continue
        yield Artifact(
            PI_ROLE_PROMPT_BYTES,
            "pi",
            name,
            len(expanded.encode()),
            src,
            allowances.get(name),
        )


def iter_artifacts(
    roots: Iterable[Path],
    targets: tuple[str, ...] = CHECKED_TARGETS,
    vars_root: Path | None = None,
) -> Iterator[Artifact]:
    """Measure every checked artifact under `roots` for `targets`.

    Args:
        roots: Prompts directories to scan - forward from owned source dirs,
            never derived from an installed destination. Passing a single
            overlay's own prompts directory scopes the scan to just its files.
        targets: Render targets to check.
        vars_root: Prompts directory to read variables from, instead of this
            package's own.

    Yields:
        One `Artifact` per (metric, target, destination) measurement.
    """
    for root in roots:
        yield from _without_foreign_line_checks(
            _iter_root_artifacts(root, targets, vars_root), root
        )


def _iter_root_artifacts(
    root: Path, targets: tuple[str, ...], vars_root: Path | None
) -> Iterator[Artifact]:
    """Measure every checked artifact under one root for `targets`.

    Args:
        root: Prompts directory to scan.
        targets: Render targets to check.
        vars_root: Prompts directory to read variables from, instead of this
            package's own.
    """
    allowances, _ = _declared_allowances(root)
    for target in targets:
        yield from _iter_rendered_kind_artifacts(
            root, target, "rules", RULE_BYTES, RULE_LINES, allowances, vars_root
        )
        if "workflows" in content_subdirs(target):
            yield from _iter_rendered_kind_artifacts(
                root,
                target,
                "workflows",
                WORKFLOW_BYTES,
                WORKFLOW_LINES,
                allowances,
                vars_root,
            )
        yield from _iter_skill_artifacts(root, target, allowances, vars_root)
        yield from _iter_agent_artifacts(root, target, allowances, vars_root)
    yield from _repeat_artifacts(root)


def ceiling_for(artifact: Artifact) -> int | None:
    """Return the ceiling in force for an artifact.

    A numeric artifact's ceiling is its metric's final, tightened further by
    its metric's active schedule step if that step gates this name, then
    replaced outright by a declared allowance if one applies.
    `collection_bytes` has no per-name final: its base is the collection
    schedule's active step, not `FINALS`.

    Args:
        artifact: A measured artifact.

    Returns:
        The byte/line/char ceiling, or None for a bool artifact.
    """
    if artifact.metric not in FINALS:
        return None
    if artifact.allowance is not None:
        return artifact.allowance
    if artifact.metric in COLLECTION_CEILING_METRICS:
        return COLLECTION_SCHEDULE.active_threshold()
    ceiling = FINALS[artifact.metric]
    schedule = SCHEDULES.get(artifact.metric)
    active_threshold = (
        schedule.active_threshold_for(artifact.dest_name) if schedule else None
    )
    if active_threshold is not None:
        ceiling = min(ceiling, active_threshold)
    return ceiling


def evaluate(artifacts: Iterable[Artifact]) -> list[Violation]:
    """Check measured artifacts against finals, schedules and allowances.

    A numeric artifact's ceiling is its metric's final, tightened further by
    its metric's active schedule step if that step gates this name, then
    replaced outright by a declared allowance if one applies. A bool artifact
    must simply be True.

    Args:
        artifacts: Measured artifacts, e.g. from `iter_artifacts`.

    Returns:
        Violations for every artifact that exceeded its ceiling.
    """
    violations: list[Violation] = []
    for artifact in artifacts:
        if artifact.metric not in FINALS:
            if artifact.value is not True:
                violations.append(
                    Violation(
                        artifact.metric,
                        artifact.target,
                        artifact.dest_name,
                        artifact.value,
                        True,
                        artifact.source,
                        artifact.lines,
                        names=artifact.names,
                    )
                )
            continue

        ceiling = ceiling_for(artifact)
        assert ceiling is not None

        if artifact.value > ceiling:
            violations.append(
                Violation(
                    artifact.metric,
                    artifact.target,
                    artifact.dest_name,
                    artifact.value,
                    ceiling,
                    artifact.source,
                    artifact.lines,
                )
            )
    return violations


def _collection_state_lines(artifacts: Iterable[Artifact]) -> list[str]:
    """Build one visibility line per target for the collection total.

    `collection_bytes` has no live final to compress towards - `FINALS` records
    its terminal step's target - so it reports its active ceiling rather than
    the per-file compression progress the rest of the parked-state report
    describes.

    Args:
        artifacts: Every measured artifact from a `check()` run.

    Returns:
        One formatted line per collection artifact, in measurement order.
    """
    artifacts = list(artifacts)
    lines = [
        f"{artifact.metric} {artifact.target} current {artifact.value:,} "
        f"ceiling {ceiling_for(artifact):,} "
        f"({COLLECTION_SCHEDULE.active_step})"
        for artifact in artifacts
        if artifact.metric == COLLECTION_BYTES
    ]
    role_artifacts = [a for a in artifacts if a.metric == PI_ROLE_PROMPT_BYTES]
    if role_artifacts:
        largest = max(role_artifacts, key=lambda a: int(a.value))
        lines.append(
            f"{largest.metric} {largest.target} largest {largest.dest_name} "
            f"current {largest.value:,} ceiling {ceiling_for(largest):,} "
            f"({COLLECTION_SCHEDULE.active_step})"
        )
    return lines


def parked_state_lines(artifacts: Iterable[Artifact]) -> list[str]:
    """Build one visibility line per metric with artifacts still over final.

    A guard that only speaks when it fails cannot report a parked schedule -
    this is the line both `install.main()`'s pre-flight and `llm-prompts
    check` print on every passing run, so the schedule's current position is
    always visible, not just its violations. A declared allowance covering an
    artifact takes it out of this report - it is not awaiting compression.

    Args:
        artifacts: Every measured artifact from a `check()` run.

    Returns:
        One formatted line per over-final metric, sorted by metric name.
    """
    artifacts = list(artifacts)
    over_final: dict[str, list[int]] = {}
    for artifact in artifacts:
        if artifact.metric in COLLECTION_CEILING_METRICS:
            continue
        final = FINALS.get(artifact.metric)
        if (
            final is not None
            and isinstance(artifact.value, int)
            and artifact.value > final
            and artifact.allowance is None
        ):
            over_final.setdefault(artifact.metric, []).append(artifact.value)

    lines = []
    for metric in sorted(over_final):
        values = over_final[metric]
        final = FINALS[metric]
        unit = UNITS.get(metric, "")
        lines.append(
            f"{metric} current {max(values):,} final {final:,} {unit} - "
            f"{len(values)} files awaiting compression"
        )
    lines.extend(_collection_state_lines(artifacts))
    return lines


def stale_allowance_lines(
    roots: Iterable[Path], artifacts: Iterable[Artifact]
) -> list[str]:
    """Report declared allowances that matched no artifact under their own root.

    Args:
        roots: Prompts directories that were scanned.
        artifacts: Every measured artifact from a `check()` run.

    Returns:
        One non-fatal line per stale (root, metric, dest_name) declaration,
        naming the metric, the name, and the declaring file.
    """
    measured_by_root: dict[Path, set[tuple[str, str]]] = {}
    for artifact in artifacts:
        for root in roots:
            if artifact.source.is_relative_to(root):
                measured_by_root.setdefault(root, set()).add(
                    (artifact.metric, artifact.dest_name)
                )
                break

    lines = []
    for root in roots:
        allowances, _ = _declared_allowances(root)
        measured = measured_by_root.get(root, set())
        path = root / ALLOWANCES_FILENAME
        for metric in sorted(allowances):
            for dest_name in sorted(allowances[metric]):
                if (metric, dest_name) not in measured:
                    lines.append(
                        f"{path}: allowance for '{metric}.{dest_name}' matches no "
                        "measured artifact - remove it."
                    )
    return lines


def format_report(violations: list[Violation], errors: list[str] | None = None) -> str:
    """Format violations and declaration errors into a human-readable report.

    Args:
        violations: Violations from `evaluate`.
        errors: Declaration errors from `_declared_allowances`, if any.

    Returns:
        Declaration errors first under their own header, then a report line
        per size violation naming the file, metric, actual value, threshold,
        and the compress-not-split remedy with the amount to cut, and one line
        per failed pass/fail check and source listing its targets and any
        unreplaced variables. A pass message if both are empty.
    """
    errors = errors or []
    if not violations and not errors:
        return "All prompt-size checks passed."
    lines = []
    if errors:
        lines.append("Prompt-size allowance declarations invalid:")
        lines.extend(f"  {e}" for e in errors)
    if violations:
        lines.append("Prompt-size guard failed:")
        groups: dict[object, list[Violation]] = {}
        for v in violations:
            key = (
                v
                if v.metric in FINALS
                else (v.metric, v.dest_name, v.source, v.names, v.lines)
            )
            groups.setdefault(key, []).append(v)
        for group in groups.values():
            v = group[0]
            unit = UNITS.get(v.metric, "")
            at_line = (
                f" at line{'s' * (len(v.lines) > 1)} {', '.join(map(str, v.lines))}"
                if v.lines
                else ""
            )
            fix = _FIXES.get(v.metric, "compress, don't split")
            if v.metric in FINALS:
                detail = f"actual {v.actual} > threshold {v.threshold} {unit}"
                if v.metric not in _FIXES:
                    fix = f"cut {v.actual - (v.cut_to or v.threshold)} {unit}, {fix}"
            elif v.metric == PROMPT_LINT:
                detail = "found " + ", ".join(v.names)
            elif v.names:
                detail = "unreplaced " + ", ".join(f"{{{{{n}}}}}" for n in v.names)
            else:
                detail = "check failed"
            targets = ", ".join(dict.fromkeys(g.target for g in group))
            lines.append(
                f"  [{v.metric}] {v.dest_name} ({targets}): {detail}{at_line} "
                f"({v.source}) - {fix}."
            )
    return "\n".join(lines)


def snapshot_sources(roots: Iterable[Path]) -> dict[Path, str]:
    """Hash every file under `roots`, to later tell which sources changed.

    Args:
        roots: Prompts directories to scan.

    Returns:
        A SHA-256 digest per resolved file path.
    """
    return {
        path.resolve(): hashlib.sha256(path.read_bytes()).hexdigest()
        for root in roots
        for path in root.rglob("*")
        if path.is_file()
    }


def split_by_change(
    violations: list[Violation], baseline: dict[Path, str] | None
) -> tuple[list[Violation], list[Violation]]:
    """Split violations by whether their source changed since `baseline`.

    Args:
        violations: Violations from a `check()` run.
        baseline: A `snapshot_sources` result taken before the change, or
            None to treat every violation as unchanged.

    Returns:
        The violations whose source is unchanged, then those whose source was
        added or modified. A directory source (collection totals) never counts
        as changed.
    """
    if baseline is None:
        return violations, []
    unchanged: list[Violation] = []
    changed: list[Violation] = []
    for v in violations:
        path = v.source.resolve()
        current = (
            hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None
        )
        (changed if current != baseline.get(path) else unchanged).append(v)
    return unchanged, changed


def resolve_skip_set(
    violations: Iterable[Violation],
) -> tuple[dict[str, frozenset[Path]], frozenset[str]]:
    """Split blocking violations into a per-target skip set and frozen agents.

    Args:
        violations: Blocking (unchanged-source) violations from a `check()`
            run, e.g. `split_by_change`'s first element.

    Returns:
        Each violating target's set of resolved `Violation.source` paths
        (`collection_bytes` violations contribute none), and the target of
        every `collection_bytes` violation.
    """
    skip_sets: dict[str, set[Path]] = {}
    frozen_agents: set[str] = set()
    for v in violations:
        if v.metric == COLLECTION_BYTES:
            frozen_agents.add(v.target)
        else:
            skip_sets.setdefault(v.target, set()).add(v.source.resolve())
    return {target: frozenset(paths) for target, paths in skip_sets.items()}, frozenset(
        frozen_agents
    )


def check(
    roots: Iterable[Path],
    targets: tuple[str, ...] = CHECKED_TARGETS,
    vars_root: Path | None = None,
) -> CheckResult:
    """Measure every checked artifact under `roots` and evaluate it.

    Args:
        roots: Prompts directories to scan.
        targets: Render targets to check.
        vars_root: Prompts directory to read variables from, instead of this
            package's own.

    Returns:
        The full check outcome: pass/fail, every measured artifact, any
        violations, declaration errors, stale allowances, and a report.
    """
    from .collection_size import collection_artifacts, evaluate_collection

    with assume_commands(*MEASURED_AS_PRESENT):
        roots = list(roots)
        declaration_errors = []
        for root in roots:
            _, errors = _declared_allowances(root)
            declaration_errors.extend(errors)
        artifacts = list(iter_artifacts(roots, targets, vars_root))
        if "pi" in targets:
            artifacts.extend(_iter_pi_role_artifacts(roots, vars_root))
        violations = evaluate(artifacts)
        collection = collection_artifacts(roots, targets, vars_root)
        artifacts.extend(collection)
        violations.extend(evaluate_collection(collection))
        stale = stale_allowance_lines(roots, artifacts)
    return CheckResult(
        passed=not violations and not declaration_errors,
        artifacts=artifacts,
        violations=violations,
        report=format_report(violations, declaration_errors),
        declaration_errors=declaration_errors,
        stale=stale,
    )


def _owning_root(source: Path) -> Path | None:
    """Return the prompts root `source` lives under, or None if ungated.

    Args:
        source: Candidate source file path.

    Returns:
        This package's own root or a discovered overlay root that is an
        ancestor of `source`, or None if `source` is under neither.
    """
    with contextlib.redirect_stderr(io.StringIO()):
        overlay_paths = _discover_overlay_paths()
    for root in (_own_root_dir(), *overlay_paths):
        if source.is_relative_to(root):
            return root
    return None


def _scoped_targets(first: str, targets: tuple[str, ...]) -> tuple[str, ...]:
    """Return which of `targets` a source at position `first` is measured under.

    A `shared` source is measured under every requested target; an
    agent-specific source is measured only under its own target, if requested.

    Args:
        first: First path component under the owning root.
        targets: Render targets requested by the caller.

    Returns:
        The subset of `targets` this source should be measured for.
    """
    if first == "shared":
        return targets
    return (first,) if first in targets else ()


def _mirror(tmp: Path, rel_parts: tuple[str, ...], content: str) -> None:
    """Write `content` into `tmp` at the position described by `rel_parts`.

    Args:
        tmp: Temporary root mirroring only one source's position.
        rel_parts: Path components relative to the owning root.
        content: Text to write.
    """
    dest = tmp.joinpath(*rel_parts)
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(content, encoding="utf-8")


_PI_ROLE_SOURCE_DIRS: tuple[str, ...] = (
    "shared/rules",
    "shared/agents",
    "pi/rules",
    "pi/agents",
    "claude-code/agents",
    "pi/agent-models.json",
    "pi/agent-additions.json",
    ALLOWANCES_FILENAME,
)


def _iter_pi_role_artifacts_with(
    source: Path, content: str, rel_parts: tuple[str, ...]
) -> Iterator[Artifact]:
    """Yield the pi role artifacts as if ``source`` held ``content``.

    Copies every root's rule and agent sources into a throwaway tree, writes
    ``content`` over ``source`` there, and measures that tree as the full
    installation union.

    Args:
        source: Path of the rule or agent source being measured.
        content: The file's hypothetical text.
        rel_parts: The source's path components relative to its owning root.
    """
    with contextlib.redirect_stderr(io.StringIO()):
        overlay_paths = _discover_overlay_paths()
    roots = [_own_root_dir(), *overlay_paths]
    with tempfile.TemporaryDirectory() as tmp_dir:
        mirrored: list[Path] = []
        for index, root in enumerate(roots):
            mirror = Path(tmp_dir) / str(index)
            for relative in _PI_ROLE_SOURCE_DIRS:
                original = root / relative
                if original.is_dir():
                    shutil.copytree(original, mirror / relative)
                elif original.is_file():
                    (mirror / relative).parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(original, mirror / relative)
            if source.is_relative_to(root):
                _mirror(mirror, rel_parts, content)
            mirrored.append(mirror)
        yield from _iter_pi_role_artifacts(mirrored, _own_root_dir())


def _affects_pi_roles(rel_parts: tuple[str, ...]) -> bool:
    """Report whether a source's text reaches pi's role prompts.

    Args:
        rel_parts: The source's path components relative to its owning root.

    Returns:
        True for a rule or agent source pi installs from.
    """
    return len(rel_parts) == 3 and (
        (rel_parts[0] in ("shared", "pi") and rel_parts[1] in ("rules", "agents"))
        or rel_parts[:2] == ("claude-code", "agents")
    )


def _iter_source_artifacts(
    tmp: Path,
    rel_parts: tuple[str, ...],
    content: str,
    targets: tuple[str, ...],
    allowances: dict[str, dict[str, int]],
    source: Path,
) -> Iterator[Artifact]:
    """Mirror one source file into `tmp` and yield its artifacts, per its position.

    Args:
        tmp: Temporary root mirroring only the source's position.
        rel_parts: The source's path components relative to its owning root.
        content: The file's hypothetical text.
        targets: Render targets to measure.
        allowances: The owning root's declared per-artifact ceilings.
        source: The real source path, for a skill's sibling `SKILL.md` and parts.
    """
    if len(rel_parts) == 3 and rel_parts[1] in ("rules", "workflows"):
        first, kind, _ = rel_parts
        bytes_metric, lines_metric = (
            (RULE_BYTES, RULE_LINES)
            if kind == "rules"
            else (WORKFLOW_BYTES, WORKFLOW_LINES)
        )
        _mirror(tmp, rel_parts, content)
        for target in _scoped_targets(first, targets):
            yield from _iter_rendered_kind_artifacts(
                tmp, target, kind, bytes_metric, lines_metric, allowances
            )
    elif (
        len(rel_parts) == 4
        and rel_parts[1] == "skills"
        and rel_parts[3].endswith(".md")
    ):
        first, _, skill, file_name = rel_parts
        _mirror(tmp, rel_parts, content)
        for sibling in sorted(source.parent.glob("*.md")):
            if sibling.name != file_name:
                _mirror(tmp, (*rel_parts[:3], sibling.name), _read_text(sibling))
        for target in _scoped_targets(first, targets):
            for artifact in _iter_skill_artifacts(tmp, target, allowances):
                if (
                    file_name == "SKILL.md"
                    or artifact.dest_name == f"{skill}/{file_name}"
                ):
                    yield artifact
    elif rel_parts[1:2] == ("agents",) and len(rel_parts) == 3:
        _mirror(tmp, rel_parts, content)
        scoped = _scoped_targets(rel_parts[0], targets)
        if rel_parts[0] == "claude-code" and "pi" in targets:
            scoped += ("pi",)
        for target in scoped:
            yield from _iter_agent_artifacts(tmp, target, allowances)


def check_source(
    source: Path,
    content: str,
    targets: tuple[str, ...] = CHECKED_TARGETS,
) -> CheckResult:
    """Measure one source file as if it held `content`, without a full walk.

    Mirrors `source` alone into a throwaway root, at the same position it
    occupies under its real owning root, then measures that mirror with the
    same per-kind iterators `iter_artifacts` uses. This is faithful because
    variables are always resolved from this package's own prompts directory
    (`_own_vars_path` with no `vars_root`) regardless of which root is being
    scanned - a mirrored file renders byte-identically to the same file in
    place.

    A source shadowed at install time by a higher-priority source of the same
    name is still measured here, since resolving priority would require
    scanning the sibling roots this function exists to avoid.

    Args:
        source: Path inside a prompts root - this package's own or an
            overlay's.
        content: The file's hypothetical text.
        targets: Render targets to measure.

    Returns:
        A `CheckResult` covering only `source`'s artifacts, for `targets`. A
        `source` that is not a gated artifact returns a passing, empty result.
    """
    root = _owning_root(source)
    if root is None:
        return CheckResult(True, [], [], format_report([]))
    with assume_commands(*MEASURED_AS_PRESENT):
        rel_parts = source.relative_to(root).parts
        allowances, _ = _declared_allowances(root)

        with tempfile.TemporaryDirectory() as tmp_dir:
            artifacts = list(
                _without_foreign_line_checks(
                    _iter_source_artifacts(
                        Path(tmp_dir), rel_parts, content, targets, allowances, source
                    ),
                    root,
                )
            )
        if root.resolve() == _own_root_dir().resolve() and source.suffix == ".md":
            artifacts.extend(_repeat_artifacts(root, source, content))
        if "pi" in targets and _affects_pi_roles(rel_parts):
            artifacts.extend(_iter_pi_role_artifacts_with(source, content, rel_parts))
        artifacts = [replace(a, source=source) for a in artifacts]

    violations = evaluate(artifacts)
    return CheckResult(
        passed=not violations,
        artifacts=artifacts,
        violations=violations,
        report=format_report(violations),
    )
