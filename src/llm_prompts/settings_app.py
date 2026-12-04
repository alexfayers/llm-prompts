"""The interactive settings editor behind ``llm-prompts settings``."""

from __future__ import annotations

import copy
import re
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any, ClassVar, NamedTuple

import tomlkit
from textual.app import App, ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import Horizontal, VerticalScroll
from textual.screen import Screen
from textual.widget import Widget
from textual.widgets import (
    Button,
    Collapsible,
    Footer,
    Input,
    Label,
    Select,
    Static,
    Switch,
)
from tomlkit import TOMLDocument
from tomlkit.exceptions import TOMLKitError
from tomlkit.items import Table

from .config_edit import LoadedConfig, load_doc, save_doc
from .exit_reason import ExitReason
from .settings import SETTINGS, Setting, config_problems
from .setup import config_errors, config_path
from .tool_settings import Tool, ToolSetting, shown, toml_text, value_text


def _widget_id(setting: Setting) -> str:
    return f"{setting.table}-{setting.key}"


def _table(config: dict[str, Any], name: str) -> dict[str, Any]:
    table = config.get(name)
    return table if isinstance(table, dict) else {}


Value = bool | int | None
Repos = dict[str, int]


class Field(NamedTuple):
    """One string field of a ``[[tools]]`` or ``[[plugins]]`` entry."""

    key: str
    hint: str
    is_list: bool = False
    is_table: bool = False


ENTRY_FIELDS = {
    "tools": (
        Field("name", "name"),
        Field("source", "git URL or local path"),
        Field("ref", "latest release (default)"),
        Field("test", "test command (local path only)"),
    ),
    "plugins": (
        Field("name", "name"),
        Field("source", "git URL"),
        Field("ref", "default branch (default)"),
        Field("skills", "all skills (default)", is_list=True),
        Field(
            "frontmatter_overrides",
            'none (default), e.g. skill = {key = "value"}',
            is_table=True,
        ),
    ),
}
Row = tuple[int | None, dict[str, str]]
"""An entry's index in the loaded file (None for a new one) and its field texts."""


def _field_text(entry: dict[str, Any], field: Field) -> str:
    value = entry.get(field.key)
    if value is None:
        return ""
    if field.is_list and isinstance(value, list):
        return ", ".join(map(str, value))
    if field.is_table and isinstance(value, dict):
        table = tomlkit.inline_table()
        table.update(tomlkit.item(value).unwrap())
        return table.as_string()[1:-1].strip()
    return str(value)


def _rows(config: dict[str, Any], table: str) -> list[Row] | None:
    """Return the rows of ``table``'s entries, or None when it is not a list of tables."""
    entries = config.get(table, [])
    if not isinstance(entries, list) or not all(isinstance(e, dict) for e in entries):
        return None
    return [
        (index, {field.key: _field_text(entry, field) for field in ENTRY_FIELDS[table]})
        for index, entry in enumerate(entries)
    ]


def _apply_rows(doc: TOMLDocument, table: str, rows: list[Row]) -> None:
    """Replace ``table``'s entries in ``doc`` with ``rows``, writing only changed fields."""
    # shortcut: an inline-table array (`tools = [{...}]`) is rewritten as [[tools]] tables
    # on save, losing its layout. Keep that form if users report writing it.
    old = list(doc.get(table, []))
    entries = tomlkit.aot()
    for origin, texts in rows:
        entry = tomlkit.table()
        if origin is not None and isinstance(old[origin], Table):
            entry = old[origin]
        elif origin is not None:
            entry.update(old[origin])
        for field in ENTRY_FIELDS[table]:
            text = texts[field.key].strip()
            if text == _field_text(entry, field):
                continue
            if not text:
                entry.pop(field.key, None)
            elif field.is_list:
                entry[field.key] = [s.strip() for s in text.split(",") if s.strip()]
            elif field.is_table:
                try:
                    entry[field.key] = tomlkit.parse(f"v = {{{text}}}")["v"].unwrap()
                except TOMLKitError:
                    raise ValueError(
                        f"{field.key} must be TOML key = value pairs"
                    ) from None
            else:
                entry[field.key] = text
        if origin is None:
            entry.add(tomlkit.nl())
        entries.append(entry)
    if entries:
        doc[table] = entries
    else:
        doc.pop(table, None)


def _describe_rows(table: str, before: list[Row], rows: list[Row]) -> list[str]:
    """Return lines naming ``table``'s entries and which of their fields changed, never a value."""
    names = [texts["name"].strip() or "(no name)" for _, texts in rows]
    lines = [f"[[{table}]] = {', '.join(names) or 'none'}"]
    for name, (origin, texts) in zip(names, rows, strict=True):
        if origin is None:
            lines.append(f"{name}: added")
            continue
        changed = [
            key for key, text in texts.items() if text.strip() != before[origin][1][key]
        ]
        if changed:
            lines.append(f"{name}: {', '.join(changed)} changed")
    return lines


class EntriesScreen(Screen[list[Row]]):
    """Edit, add, move and remove the entries of ``[[tools]]`` or ``[[plugins]]``."""

    BINDINGS: ClassVar[list[BindingType]] = [
        ("escape", "done", "Done"),
        Binding("ctrl+s", "done", "Done", show=False),
    ]

    def __init__(self, table: str, rows: list[Row]) -> None:
        super().__init__()
        self._table = table
        self._rows = rows

    def compose(self) -> ComposeResult:
        fields = ENTRY_FIELDS[self._table]
        with VerticalScroll():
            yield Static(
                f"[[{self._table}]] entries. An empty field uses the default shown in it.",
                id="intro",
                markup=False,
            )
            for number, (_, texts) in enumerate(self._rows):
                yield Label(
                    f"{number + 1}. {texts['name'] or 'new entry'}",
                    classes="entry-title",
                    markup=False,
                )
                for field in fields:
                    with Horizontal(classes="field"):
                        yield Label(field.key, classes="key", markup=False)
                        yield Input(
                            texts[field.key],
                            placeholder=field.hint,
                            id=f"{self._table}-{number}-{field.key}",
                            compact=True,
                        )
                with Horizontal(classes="field"):
                    yield Static(classes="key")
                    yield Button(
                        "Move up", id=f"up-{number}", disabled=not number, compact=True
                    )
                    yield Button("Remove", id=f"remove-{number}", compact=True)
        with Horizontal(id="buttons"):
            yield Button(f"Add {self._table[:-1]}", id="add", compact=True)
            yield Button("Done", id="done", variant="primary", compact=True)
        yield Footer()

    def _read(self) -> None:
        for number, (_, texts) in enumerate(self._rows):
            for key in texts:
                texts[key] = self.query_one(
                    f"#{self._table}-{number}-{key}", Input
                ).value

    async def on_button_pressed(self, event: Button.Pressed) -> None:
        self._read()
        action, _, number = (event.button.id or "").partition("-")
        if action == "done":
            self.action_done()
            return
        if action == "add":
            self._rows.append(
                (None, {field.key: "" for field in ENTRY_FIELDS[self._table]})
            )
        elif action == "up":
            index = int(number)
            self._rows[index - 1], self._rows[index] = (
                self._rows[index],
                self._rows[index - 1],
            )
        elif action == "remove":
            del self._rows[int(number)]
        await self.recompose()

    def action_done(self) -> None:
        self._read()
        self.dismiss(self._rows)


def _doc_table(doc: dict[str, Any], name: str) -> dict[str, Any]:
    """Return the table called ``name`` in ``doc``, adding it when missing.

    Raises:
        TypeError: When ``name`` is not a table.
    """
    if name not in doc:
        doc[name] = tomlkit.table()
    table = doc[name]
    if not isinstance(table, dict):
        raise TypeError(f"[{name}] must be a table")
    return table


def _edited(
    loaded: LoadedConfig,
    edits: dict[Setting, Value],
    repos: Repos | None,
    entries: dict[str, list[Row]],
) -> TOMLDocument:
    """Return a copy of the loaded document with each edit applied.

    A setting edited to None is removed. ``repos``, when given, replaces
    ``reviews.repos``. ``entries`` replaces the rows of each table it names.

    Raises:
        TypeError: When an edited table is not a table.
    """
    doc = tomlkit.parse(loaded.text or "")
    for setting, new in edits.items():
        table = _doc_table(doc, setting.table)
        if new is None:
            table.pop(setting.key, None)
        else:
            table[setting.key] = new
    if repos is not None:
        reviews = _doc_table(doc, "reviews")
        if not repos:
            reviews.pop("repos", None)
        else:
            limits = _doc_table(reviews, "repos")
            for scope in [scope for scope in limits if scope not in repos]:
                del limits[scope]
            for scope, limit in repos.items():
                if limits.get(scope) != limit:
                    limits[scope] = limit
    for name, rows in entries.items():
        _apply_rows(doc, name, rows)
    return doc


def _repos_text(config: dict[str, Any]) -> str:
    repos = _table(config, "reviews").get("repos")
    if not isinstance(repos, dict):
        return ""
    return ", ".join(f"{scope}={limit}" for scope, limit in repos.items())


def _parse_repos(text: str) -> Repos:
    """Return the scope=number pairs in ``text``.

    Raises:
        ValueError: When a pair has no scope or its limit is not a whole number.
    """
    repos: Repos = {}
    for pair in filter(None, (part.strip() for part in text.split(","))):
        scope, _, limit = pair.rpartition("=")
        try:
            if not scope.strip():
                raise ValueError
            repos[scope.strip()] = int(limit)
        except ValueError:
            raise ValueError("reviews.repos must be scope=number pairs") from None
    return repos


def _describe(setting: Setting, value: Value) -> str:
    shown = setting.default if value is None else value
    text = str(shown).lower() if isinstance(shown, bool) else str(shown)
    return f"{setting.table}.{setting.key} = {text}" + (
        " (default)" if value is None else ""
    )


_ENTRY_FIELDS = {
    "frontmatter_overrides": "frontmatter_overrides",
    "source": "source",
    "path": "source",
    "name": "name",
}


def _entry_problems(table: str, entries: Any) -> list[str]:
    """Return the problems in an array of tables, naming each entry and field but never a value."""
    if not isinstance(entries, list):
        return [f"[[{table}]] must be a list of tables"]
    baseline = set(config_errors({"tools": []}))
    problems: list[str] = []
    for number, entry in enumerate(entries, start=1):
        if not isinstance(entry, dict):
            problems.append(f"[[{table}]] entry {number} must be a table")
            continue
        alone = (
            {"tools": [entry]} if table == "tools" else {"tools": [], table: [entry]}
        )
        for error in config_errors(alone):
            if error in baseline:
                continue
            head = re.sub(r"^\[[^\]]*\] ", "", error).partition(": ")[0].lower()
            field = next((f for word, f in _ENTRY_FIELDS.items() if word in head), None)
            problem = f"[[{table}]] entry {number}" + (
                f": {field} is invalid" if field else " is invalid"
            )
            if problem not in problems:
                problems.append(problem)
    return problems


def _problems_without_values(config: dict[str, Any]) -> list[str]:
    """Return the config's problems, naming each invalid field and rule but never a value."""
    tools = config.get("tools", [])
    problems = [] if tools else config_errors({})
    problems += _entry_problems("tools", tools) + _entry_problems(
        "plugins", config.get("plugins", [])
    )
    entry_errors = set(config_errors(config))
    for problem in config_problems(config):
        if problem in entry_errors:
            continue
        rule, got, _ = problem.partition(", got ")
        if problem.startswith("["):
            problems.append(problem)
        elif got:
            problems.append(rule)
        else:
            problems.append(f"{problem.partition(' ')[0]} is invalid")
    return problems


LoadedTool = tuple[Tool, LoadedConfig] | str
"""A tool and its loaded config file, or the line shown in place of its settings."""


def _load_tool(tool: Tool | str) -> LoadedTool:
    if isinstance(tool, str):
        return tool
    try:
        return tool, load_doc(tool.config_file)
    except ExitReason as error:
        return f"{tool.name}: {error.code}"
    except (OSError, UnicodeDecodeError):
        return f"{tool.name}: {tool.config_file} cannot be read"


def _tool_widget(
    setting: ToolSetting, value: Any, widget_id: str
) -> Select[str] | Input:
    valid = value is not None and setting.problem(value) is None
    if setting.kind == "boolean":
        return Select(
            [("true", "true"), ("false", "false")],
            prompt=f"default: {shown(setting.default)}",
            value=shown(value) if valid else Select.NULL,
            id=widget_id,
            compact=True,
        )
    if setting.kind == "array":
        text = _list_text(setting, value) if valid else ""
    else:
        text = "" if value is None else str(value)
    return Input(
        text,
        placeholder=f"default: {shown(setting.default)}",
        type="integer"
        if setting.kind == "integer"
        else "number"
        if setting.kind == "number"
        else "text",
        id=widget_id,
        compact=True,
    )


def _list_text(setting: ToolSetting, items: list[Any]) -> str:
    """Return ``items`` as comma-separated TOML values, or as a TOML array when that text would not parse back to them."""
    text = ", ".join(
        item if isinstance(item, str) else toml_text(item) for item in items
    )
    try:
        return text if setting.parse(text) == items else toml_text(items)
    except ValueError:
        return toml_text(items)


def _on_off(value: bool) -> str:
    return "on" if value else "off"


def _row(
    key: str, widget: Widget, description: str, problem: str = ""
) -> ComposeResult:
    """Yield one setting's row: an edit mark, its key and its widget, then its description and any file problem."""
    with Horizontal(classes="row"):
        yield Static(" ", id=f"mark-{widget.id}", classes="mark")
        yield Label(key, classes="key -invalid" if problem else "key", markup=False)
        yield widget
        if isinstance(widget, Switch):
            yield Static(
                _on_off(widget.value), id=f"state-{widget.id}", classes="state"
            )
    if problem:
        yield Static(f"Invalid in the file: {problem}", classes="problem", markup=False)
    if description:
        yield Static(description, classes="desc", markup=False)


class ReviewScreen(Screen[None]):
    """Show the edited settings and save them, unless the edited config has errors."""

    BINDINGS: ClassVar[list[BindingType]] = [
        ("escape", "app.pop_screen", "Back"),
        ("ctrl+s", "save", "Save"),
    ]

    def __init__(
        self,
        loaded: LoadedConfig,
        changes: list[str],
        doc: TOMLDocument,
        tool_saves: list[tuple[Path, LoadedConfig]],
        saved: Callable[[Path, LoadedConfig], None],
    ) -> None:
        super().__init__()
        self._saved = saved
        self._changes = changes
        self._errors = _problems_without_values(doc.unwrap())
        self._own_changed = doc != loaded.doc
        self._pending = [
            *tool_saves,
            *(
                [(config_path(), LoadedConfig(doc, loaded.text))]
                if self._own_changed
                else []
            ),
        ]

    def compose(self) -> ComposeResult:
        with VerticalScroll():
            yield Static(
                "\n".join(self._changes) or "No changes.", id="changes", markup=False
            )
            yield Static("\n".join(self._errors), id="errors", markup=False)
        with Horizontal(id="buttons"):
            yield Button(
                "Save",
                id="save",
                variant="primary",
                disabled=not self._changes
                or (self._own_changed and bool(self._errors)),
                compact=True,
            )
            yield Button("Back", id="back", compact=True)
        yield Footer()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "back":
            self.app.pop_screen()
        else:
            self.action_save()

    def action_save(self) -> None:
        if self.query_one("#save", Button).disabled:
            return
        while self._pending:
            path, edited = self._pending[0]
            try:
                save_doc(edited, path)
            except ExitReason as error:
                self.query_one("#errors", Static).update(str(error.code))
                return
            except OSError as error:
                self.query_one("#errors", Static).update(
                    f"Could not save {path}: {error.strerror or type(error).__name__}"
                )
                return
            self._saved(*self._pending.pop(0))
        self.app.exit(True)


class SettingsApp(App[bool]):
    """Edit the config file's settings, then review the change and save it."""

    TITLE = "llm-prompts settings"
    CSS = """
    #intro, .path, .desc { color: $text-muted; }
    .desc, .problem { padding-left: 4; }
    .problem, .key.-invalid { color: $error; }
    .row { height: auto; margin-top: 1; }
    .row .mark { width: 2; color: $accent; text-style: bold; }
    .row .key { width: 30; }
    .row Input, .row Select { width: 1fr; max-width: 48; background: $foreground 8%; }
    .row Button { background: $foreground 12%; }
    #reviews-repos { max-width: 100%; }
    .row .state { width: auto; padding-left: 1; }
    .row Switch { border: none; height: 1; padding: 0; }
    .row Switch:focus > .switch--slider { background: $accent; }
    .readonly { padding-left: 2; margin-top: 1; }
    Input > .input--placeholder, SelectCurrent > Static#label { color: $text-muted; }
    SelectCurrent.-has-value > Static#label { color: $foreground; }
    Collapsible { padding-bottom: 1; }
    .entry-title { margin-top: 1; text-style: bold; }
    .field { height: auto; padding-left: 2; }
    .field .key { width: 24; }
    .field Input { width: 1fr; background: $foreground 8%; }
    .field Button { margin-right: 2; background: $foreground 12%; }
    #errors, #input-errors { color: $error; }
    #buttons { height: auto; padding: 1 1 0 1; }
    #buttons Button { margin-right: 2; }
    """
    BINDINGS: ClassVar[list[BindingType]] = [
        ("escape", "quit", "Quit"),
        ("ctrl+s", "review", "Review and save"),
    ]

    def __init__(self, loaded: LoadedConfig, tools: Sequence[Tool | str] = ()) -> None:
        super().__init__()
        self._loaded = loaded
        self._tools = [_load_tool(tool) for tool in tools]
        config = loaded.doc.unwrap()
        self._initial_rows = {table: _rows(config, table) for table in ENTRY_FIELDS}
        self._rows = copy.deepcopy(self._initial_rows)
        self.changed_tables: set[str] = set()
        self._titles: dict[str, str] = {}
        self._initial_tools: dict[str, object] | None = None

    def compose(self) -> ComposeResult:
        config = self._loaded.doc.unwrap()
        with VerticalScroll():
            yield Static(
                "Tab moves between fields. Enter opens a group. "
                "An empty field uses its default. * marks an unsaved edit.",
                id="intro",
            )
            with self._group("group-own", "llm-prompts", collapsed=False):
                yield Static(str(config_path()), classes="path", markup=False)
                for setting in SETTINGS:
                    value = _table(config, setting.table).get(setting.key)
                    widget: Widget
                    if isinstance(setting.default, bool):
                        widget = Switch(
                            value=setting.default if value is None else bool(value),
                            id=_widget_id(setting),
                        )
                    else:
                        widget = Input(
                            "" if value is None else str(value),
                            placeholder=f"default: {setting.default}",
                            type="integer",
                            id=_widget_id(setting),
                            compact=True,
                        )
                    yield from _row(
                        f"{setting.table}.{setting.key}", widget, setting.description
                    )
                yield from _row(
                    "reviews.repos",
                    Input(
                        _repos_text(config),
                        placeholder="owner/repo=number, ...",
                        id="reviews-repos",
                        compact=True,
                    ),
                    "Review limits for single repos, as owner/repo=number pairs.",
                )
                for table in ENTRY_FIELDS:
                    rows = self._initial_rows[table]
                    with Horizontal(classes="row"):
                        yield Static(" ", classes="mark")
                        yield Label(f"[[{table}]]", classes="key", markup=False)
                        yield Button(
                            f"Edit {table} ({len(rows or [])})",
                            id=table,
                            disabled=rows is None,
                            compact=True,
                        )
            for number, entry in enumerate(self._tools):
                if isinstance(entry, str):
                    yield Label(entry, classes="readonly", markup=False)
                    continue
                tool, tool_doc = entry
                values = tool_doc.doc.unwrap()
                with self._group(
                    f"group-{number}",
                    f"{tool.name} ({len(tool.settings)} settings)",
                    collapsed=True,
                ):
                    yield Static(str(tool.config_file), classes="path", markup=False)
                    for index, tool_setting in enumerate(tool.settings):
                        if not tool_setting.editable:
                            yield Label(
                                f"{tool_setting.key} = {value_text(tool_setting, values)}",
                                classes="readonly",
                                markup=False,
                            )
                            yield Static(
                                tool_setting.description, classes="desc", markup=False
                            )
                            continue
                        problem = (
                            tool_setting.problem(values[tool_setting.key])
                            if tool_setting.key in values
                            else None
                        )
                        yield from _row(
                            tool_setting.key,
                            _tool_widget(
                                tool_setting,
                                values.get(tool_setting.key),
                                f"tool-{number}-{index}",
                            ),
                            tool_setting.description,
                            problem or "",
                        )
            yield Static(id="input-errors", markup=False)
        with Horizontal(id="buttons"):
            yield Button(
                "Review and save", id="review", variant="primary", compact=True
            )
            yield Button("Quit", id="quit", compact=True)
        yield Footer()

    def _group(self, group_id: str, title: str, *, collapsed: bool) -> Collapsible:
        self._titles[group_id] = title
        return Collapsible(title=title, collapsed=collapsed, id=group_id)

    def on_mount(self) -> None:
        self._initial = self._widget_values()
        self._initial_repos = self.query_one("#reviews-repos", Input).value
        self._initial_tools = self._tool_values()

    def _mark_edits(self) -> None:
        """Mark each widget whose value differs from the loaded one, and count the edits in its group's title."""
        if self._initial_tools is None:
            return
        initial: dict[str, object] = {
            _widget_id(setting): value for setting, value in self._initial.items()
        }
        initial["reviews-repos"] = self._initial_repos
        initial.update(self._initial_tools)
        current: dict[str, object] = {
            _widget_id(setting): value
            for setting, value in self._widget_values().items()
        }
        current["reviews-repos"] = self.query_one("#reviews-repos", Input).value
        current.update(self._tool_values())
        edits = dict.fromkeys(self._titles, 0)
        for widget_id, value in current.items():
            edited = value != initial[widget_id]
            self.query_one(f"#mark-{widget_id}", Static).update("*" if edited else " ")
            group = (
                f"group-{widget_id.split('-')[1]}"
                if widget_id.startswith("tool-")
                else "group-own"
            )
            edits[group] += edited
        for group, count in edits.items():
            self.query_one(f"#{group}", Collapsible).title = self._titles[group] + (
                f" - {count} unsaved" if count else ""
            )

    def on_input_changed(self) -> None:
        self._mark_edits()

    def on_select_changed(self) -> None:
        self._mark_edits()

    def on_switch_changed(self, event: Switch.Changed) -> None:
        self.query_one(f"#state-{event.switch.id}", Static).update(_on_off(event.value))
        self._mark_edits()

    def _tool_values(self) -> dict[str, object]:
        return {
            widget.id: widget.value
            for widget in self.query(".row Select, .row Input")
            if isinstance(widget, (Select, Input))
            and widget.id
            and widget.id.startswith("tool-")
        }

    def _tool_saves(self) -> tuple[list[str], list[tuple[Path, LoadedConfig]]]:
        """Return the change lines and edited documents of the tools whose settings changed.

        Raises:
            ValueError: When an edited value is one the tool's schema does not allow.
        """
        changes: list[str] = []
        saves: list[tuple[Path, LoadedConfig]] = []
        current = self._tool_values()
        for number, entry in enumerate(self._tools):
            if isinstance(entry, str):
                continue
            tool, loaded = entry
            doc = tomlkit.parse(loaded.text or "")
            for index, setting in enumerate(tool.settings):
                widget_id = f"tool-{number}-{index}"
                widget_value = current.get(widget_id)
                if widget_value == (self._initial_tools or {}).get(widget_id):
                    continue
                text = widget_value.strip() if isinstance(widget_value, str) else ""
                try:
                    value = setting.parse(text) if text else None
                except ValueError as error:
                    raise ValueError(f"{tool.name}: {error}") from None
                if value is None:
                    doc.pop(setting.key, None)
                    changes.append(
                        f"{tool.name} {setting.key} = {shown(setting.default)} (default)"
                    )
                else:
                    doc[setting.key] = value
                    changes.append(f"{tool.name} {setting.key} = {shown(value)}")
            if doc != loaded.doc:
                saves.append((tool.config_file, LoadedConfig(doc, loaded.text)))
        return changes, saves

    def _widget_values(self) -> dict[Setting, bool | str]:
        values: dict[Setting, bool | str] = {}
        for setting in SETTINGS:
            widget = self.query_one(f"#{_widget_id(setting)}")
            if isinstance(widget, (Switch, Input)):
                values[setting] = widget.value
        return values

    def _edits(self) -> dict[Setting, Value]:
        """Return the settings whose widgets changed, each with its new value.

        Raises:
            ValueError: When an edited number field holds text that is not an integer.
        """
        edits: dict[Setting, Value] = {}
        for setting, value in self._widget_values().items():
            if value == self._initial[setting]:
                continue
            if isinstance(value, bool):
                edits[setting] = value
                continue
            text = value.strip()
            try:
                edits[setting] = int(text) if text else None
            except ValueError:
                raise ValueError(
                    f"{setting.table}.{setting.key} must be a whole number"
                ) from None
        return edits

    def action_review(self) -> None:
        errors = self.query_one("#input-errors", Static)
        try:
            edits = self._edits()
            text = self.query_one("#reviews-repos", Input).value
            repos = None if text == self._initial_repos else _parse_repos(text)
            entries = {
                table: rows
                for table, rows in self._rows.items()
                if rows is not None and rows != self._initial_rows[table]
            }
            doc = _edited(self._loaded, edits, repos, entries)
            tool_changes, tool_saves = self._tool_saves()
        except (TypeError, ValueError) as error:
            errors.update(str(error))
            return
        errors.update("")
        changes = [_describe(setting, value) for setting, value in edits.items()]
        if repos is not None:
            shown = ", ".join(f"{scope}={limit}" for scope, limit in repos.items())
            changes.append(f"reviews.repos = {shown or 'none'}")
        for table, rows in entries.items():
            changes += _describe_rows(table, self._initial_rows[table] or [], rows)
        self.changed_tables = set(entries) | {s.table for s in edits if s.rendered}
        self.push_screen(
            ReviewScreen(
                self._loaded, changes + tool_changes, doc, tool_saves, self._tool_saved
            )
        )

    def _tool_saved(self, path: Path, edited: LoadedConfig) -> None:
        """Mark a saved tool file as loaded with its saved text, so a later save of it starts from that text."""
        text = tomlkit.dumps(edited.doc)
        self._tools = [
            (entry[0], LoadedConfig(tomlkit.parse(text), text))
            if not isinstance(entry, str) and entry[0].config_file == path
            else entry
            for entry in self._tools
        ]

    def _entries_done(self, table: str, rows: list[Row] | None) -> None:
        self._rows[table] = rows
        edited = rows != self._initial_rows[table]
        self.query_one(f"#{table}", Button).label = (
            f"Edit {table} ({len(rows or [])})" + (" *" if edited else "")
        )

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id in ENTRY_FIELDS:
            table = event.button.id
            self.push_screen(
                EntriesScreen(table, copy.deepcopy(self._rows[table] or [])),
                lambda rows: self._entries_done(table, rows),
            )
        elif event.button.id == "review":
            self.action_review()
        elif event.button.id == "quit":
            self.exit(False)
