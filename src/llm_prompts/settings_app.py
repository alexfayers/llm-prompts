"""The interactive settings editor behind ``llm-prompts settings``."""

from __future__ import annotations

import copy
import dataclasses
import re
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any, ClassVar, NamedTuple

import tomlkit
from rich.text import Text
from textual.app import App, ComposeResult
from textual.binding import Binding, BindingType
from textual.screen import Screen
from textual.widgets import Input, Static, Tree
from textual.widgets.tree import TreeNode
from tomlkit import TOMLDocument
from tomlkit.exceptions import TOMLKitError
from tomlkit.items import Table

from .config_edit import LoadedConfig, load_doc, save_doc
from .exit_reason import ExitReason
from .settings import SETTINGS, Setting, config_problems
from .setup import config_errors, config_path
from .tool_settings import Tool, ToolSetting, shown, toml_text, value_text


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


def _list_text(setting: ToolSetting, items: list[Any]) -> str:
    """Return ``items`` as comma-separated TOML values, or as a TOML array when that text would not parse back to them."""
    text = ", ".join(
        item if isinstance(item, str) else toml_text(item) for item in items
    )
    try:
        return text if setting.parse(text) == items else toml_text(items)
    except ValueError:
        return toml_text(items)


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
        yield Static(
            "\n".join(self._changes) or "No changes.", id="changes", markup=False
        )
        yield Static("\n".join(self._errors), id="errors", markup=False)
        yield Static(
            "Fix these in the editor to save."
            if self._blocked
            else "ctrl+s saves. esc goes back."
            if self._changes
            else "Nothing to save. esc goes back.",
            id="hint",
            markup=False,
        )

    @property
    def _blocked(self) -> bool:
        return self._own_changed and bool(self._errors)

    def action_save(self) -> None:
        if not self._changes or self._blocked:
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


def _plain(value: object) -> str:
    return str(value).lower() if isinstance(value, bool) else str(value)


def _tool_text(setting: ToolSetting, value: Any) -> str:
    """Return the editor text of a tool setting's file value, empty for its default or a value it cannot show."""
    valid = value is not None and setting.problem(value) is None
    if setting.kind == "boolean":
        return shown(value) if valid else ""
    if setting.kind == "array":
        return _list_text(setting, value) if valid else ""
    return "" if value is None else str(value)


@dataclasses.dataclass(eq=False)
class Item:
    """What one line of the settings tree shows and edits.

    ``kind`` is group, setting, repos, repo, table, entry, field, tool or info.
    """

    kind: str
    name: str = ""
    setting: Setting | None = None
    table: str = ""
    texts: dict[str, str] = dataclasses.field(default_factory=dict)
    entry_field: Field | None = None
    tool: ToolSetting | None = None
    tool_id: str = ""
    help: str = ""

    @property
    def key(self) -> str:
        """The name the line shows before its value."""
        if self.kind == "entry":
            return self.texts["name"].strip() or f"new {self.table[:-1]}"
        return self.name


KEY_WIDTH = 30
EDITABLE = {"setting", "repo", "field", "tool"}


class SettingsTree(Tree[Item]):
    """The settings as one keyboard-driven tree."""

    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("a", "app.add", "Add"),
        Binding("d", "app.reset", "Reset or remove"),
        Binding("shift+up", "app.move(-1)", "Move up", show=False),
        Binding("shift+down", "app.move(1)", "Move down", show=False),
    ]


class SettingsApp(App[bool]):
    """Edit the config file's settings, then review the change and save it."""

    TITLE = "llm-prompts settings"
    KEYS_HELP = "Enter edits, a adds, d resets, ctrl+s reviews and saves, esc quits."
    INLINE_ROWS = 12
    CSS = f"""
    Screen:inline {{ max-height: {INLINE_ROWS}; }}
    SettingsTree {{ height: 1fr; padding: 0 1; }}
    #help {{ height: auto; padding: 0 1; color: $text-muted; }}
    #help.-error {{ color: $error; }}
    """
    BINDINGS: ClassVar[list[BindingType]] = [
        ("escape", "leave", "Quit"),
        ("ctrl+s", "review", "Review and save"),
    ]

    def __init__(self, loaded: LoadedConfig, tools: Sequence[Tool | str] = ()) -> None:
        super().__init__()
        self._loaded = loaded
        self._tools = [_load_tool(tool) for tool in tools]
        config = loaded.doc.unwrap()
        self._initial_own = {
            setting: _table(config, setting.table).get(setting.key)
            for setting in SETTINGS
        }
        self._own = dict(self._initial_own)
        repos = _table(config, "reviews").get("repos")
        self._initial_repos: Repos = dict(repos) if isinstance(repos, dict) else {}
        self._repos = dict(self._initial_repos)
        self._initial_rows = {table: _rows(config, table) for table in ENTRY_FIELDS}
        self._rows = copy.deepcopy(self._initial_rows)
        self._initial_tools = {
            f"tool-{number}-{index}": _tool_text(
                setting, entry[1].doc.unwrap().get(setting.key)
            )
            for number, entry in enumerate(self._tools)
            if not isinstance(entry, str)
            for index, setting in enumerate(entry[0].settings)
        }
        self._tool_values = dict(self._initial_tools)
        self._editing: Item | None = None
        self.changed_tables: set[str] = set()

    def compose(self) -> ComposeResult:
        tree = SettingsTree("settings")
        tree.show_root = False
        tree.show_guides = False
        own = tree.root.add("", Item("group", "llm-prompts"), expand=True)
        own.add_leaf(
            Text(str(config_path()), style="dim"), Item("info", help="The config file.")
        )
        for setting in SETTINGS:
            name = f"{setting.table}.{setting.key}"
            own.add_leaf("", Item("setting", name, setting, help=setting.description))
        self._fill_repos(
            own.add(
                "",
                Item(
                    "repos",
                    "reviews.repos",
                    help="Review limits for single repos. a adds a repo.",
                ),
                expand=True,
            )
        )
        for table in ENTRY_FIELDS:
            help = f"a adds a {table[:-1]}, d removes one, shift+up and shift+down move one."
            self._fill_table(own.add("", Item("table", table, table=table, help=help)))
        for number, entry in enumerate(self._tools):
            if isinstance(entry, str):
                tree.root.add_leaf(entry, Item("info", entry))
                continue
            tool, tool_doc = entry
            values = tool_doc.doc.unwrap()
            group = tree.root.add("", Item("group", tool.name))
            group.add_leaf(
                Text(str(tool.config_file), style="dim"),
                Item("info", help="The config file."),
            )
            for index, tool_setting in enumerate(tool.settings):
                problem = (
                    tool_setting.problem(values[tool_setting.key])
                    if tool_setting.key in values
                    else None
                )
                help = tool_setting.description + (
                    f"\nInvalid in the file: {problem}" if problem else ""
                )
                if tool_setting.editable:
                    item = Item(
                        "tool",
                        tool_setting.key,
                        tool=tool_setting,
                        tool_id=f"tool-{number}-{index}",
                        help=help,
                    )
                    group.add_leaf("", item)
                else:
                    group.add_leaf(
                        f"  {tool_setting.key} = {value_text(tool_setting, values)}",
                        Item("info", tool_setting.key, help=help),
                    )
        yield tree
        yield Static(self.KEYS_HELP, id="help", markup=False)
        yield Input(id="editor", compact=True)

    def on_mount(self) -> None:
        self.query_one("#editor").display = False
        self._relabel()

    def _fill_repos(self, node: TreeNode[Item]) -> None:
        node.remove_children()
        for scope in self._repos:
            help = "Review limit for this repo. d removes it."
            node.add_leaf("", Item("repo", scope, help=help))

    def _fill_table(self, node: TreeNode[Item]) -> None:
        """Rebuild the entries of a table line, keeping open the entries that were open."""
        open_rows = [c.data.texts for c in node.children if c.data and c.is_expanded]
        node.remove_children()
        table, help = (node.data.table, node.data.help) if node.data else ("", "")
        rows = self._rows[table]
        if rows is None:
            text = f"[[{table}]] is not a list of tables. Edit it in the file."
            node.add_leaf(text, Item("info"))
            return
        for _, texts in rows:
            entry = node.add(
                "",
                Item("entry", table=table, texts=texts, help=help),
                expand=any(texts is row for row in open_rows),
            )
            for entry_field in ENTRY_FIELDS[table]:
                item = Item(
                    "field",
                    entry_field.key,
                    table=table,
                    texts=texts,
                    entry_field=entry_field,
                    help=f"Empty uses the default: {entry_field.hint}.",
                )
                entry.add_leaf("", item)

    def _text(self, item: Item) -> str:
        """Return the editor text of an editable line, empty for its default."""
        if item.setting:
            value = self._own[item.setting]
            return "" if value is None else _plain(value)
        if item.kind == "repo":
            return str(self._repos[item.name])
        if item.entry_field:
            return item.texts[item.entry_field.key]
        return self._tool_values.get(item.tool_id, "")

    def _value(self, item: Item) -> str:
        """Return the text the line shows after its key."""
        if item.kind == "repos":
            return "" if self._repos else "none"
        if item.kind == "table":
            return str(len(self._rows[item.table] or []))
        if item.kind not in EDITABLE:
            return ""
        text = self._text(item)
        if text or item.kind == "repo":
            return text
        if item.setting:
            return f"{_plain(item.setting.default)} (default)"
        if item.tool:
            return f"{shown(item.tool.default)} (default)"
        return item.entry_field.hint if item.entry_field else ""

    def _origin(self, item: Item) -> Row | None:
        rows = self._rows[item.table] or []
        return next((row for row in rows if row[1] is item.texts), None)

    def _is_edited(self, item: Item) -> bool:
        if item.kind in ("entry", "field"):
            row = self._origin(item)
            if row is None or row[0] is None:
                return item.kind == "entry" or bool(self._text(item))
            before = (self._initial_rows[item.table] or [])[row[0]][1]
            keys = [item.entry_field.key] if item.entry_field else list(before)
            return any(item.texts[key].strip() != before[key] for key in keys)
        if item.kind == "repos":
            return self._repos != self._initial_repos
        if item.kind == "table":
            return self._rows[item.table] != self._initial_rows[item.table]
        if item.kind == "repo":
            return self._initial_repos.get(item.name) != self._repos[item.name]
        if item.setting:
            return self._own[item.setting] != self._initial_own[item.setting]
        if item.tool:
            return self._tool_values[item.tool_id] != self._initial_tools[item.tool_id]
        return False

    def _removed(self) -> int:
        """Return how many repos and entries of the loaded file were removed."""
        repos = sum(scope not in self._repos for scope in self._initial_repos)
        return repos + sum(
            len(self._initial_rows[table] or [])
            - sum(origin is not None for origin, _ in self._rows[table] or [])
            for table in ENTRY_FIELDS
        )

    def _label(self, item: Item, width: int) -> Text:
        """Return the line's label, with its value starting after ``width`` columns of key."""
        value = self._value(item)
        default = value.endswith("(default)") or (
            item.entry_field is not None and not self._text(item)
        )
        text = Text(("* " if self._is_edited(item) else "  ") + f"{item.key:<{width}} ")
        text.append(value, style="dim" if default else "")
        if "Invalid in the file" in item.help:
            text.stylize("red")
        return text

    def _relabel(self) -> None:
        """Set every line's label, marking each unsaved edit and counting them in its group's line."""
        tree = self.query_one(SettingsTree)
        for group in tree.root.children:
            if group.data is None or group.data.kind != "group":
                continue
            count = self._removed() if group.data.name == "llm-prompts" else 0
            stack = [(node, KEY_WIDTH) for node in group.children]
            while stack:
                node, width = stack.pop()
                stack.extend(
                    (child, width - tree.guide_depth) for child in node.children
                )
                if node.data is not None and node.data.kind != "info":
                    node.set_label(self._label(node.data, width))
                    count += node.data.kind in EDITABLE and self._is_edited(node.data)
            title = group.data.name + (f" - {count} unsaved" if count else "")
            group.set_label(Text(title, style="bold"))

    def _cursor(self) -> TreeNode[Item] | None:
        return self.query_one(SettingsTree).cursor_node

    def _say(self, text: str, *, error: bool = False) -> None:
        help = self.query_one("#help", Static)
        help.update(text if error else f"{text}\n{self.KEYS_HELP}".strip())
        help.set_class(error, "-error")

    def on_tree_node_highlighted(self, event: Tree.NodeHighlighted[Item]) -> None:
        self._say(event.node.data.help if event.node.data else "")

    def on_tree_node_selected(self, event: Tree.NodeSelected[Item]) -> None:
        item = event.node.data
        if item is None or item.kind not in EDITABLE:
            return
        if item.setting and isinstance(item.setting.default, bool):
            value = self._own[item.setting]
            self._own[item.setting] = not (
                item.setting.default if value is None else bool(value)
            )
            self._relabel()
        elif item.tool and item.tool.kind == "boolean":
            value = self._tool_values[item.tool_id] or shown(item.tool.default)
            self._tool_values[item.tool_id] = "false" if value == "true" else "true"
            self._relabel()
        else:
            self._edit(item, self._text(item))

    def _edit(self, item: Item, text: str, placeholder: str = "") -> None:
        self._editing = item
        editor = self.query_one("#editor", Input)
        editor.value = text
        editor.placeholder = placeholder or f"{item.key}: empty uses the default"
        editor.display = True
        editor.focus()
        self._say(f"Editing {item.key}. Enter keeps it, esc cancels.")

    def _close_editor(self) -> None:
        self._editing = None
        self.query_one("#editor").display = False
        self.query_one(SettingsTree).focus()

    def _store(self, item: Item, text: str) -> None:
        """Store the editor's ``text`` in ``item``.

        Raises:
            ValueError: When the text is not a value the line takes.
        """
        if item.setting:
            try:
                self._own[item.setting] = int(text) if text else None
            except ValueError:
                raise ValueError(
                    f"{item.setting.table}.{item.setting.key} must be a whole number"
                ) from None
        elif item.kind == "repo":
            try:
                self._repos[item.name] = int(text)
            except ValueError:
                raise ValueError(f"{item.name} must be a whole number") from None
        elif item.kind == "repos":
            self._add_repo(item, text)
        elif item.entry_field:
            item.texts[item.entry_field.key] = text
        elif item.tool and text:
            name = item.tool_id.split("-")[1]
            tool = self._tools[int(name)]
            try:
                item.tool.parse(text)
            except ValueError as error:
                prefix = tool if isinstance(tool, str) else tool[0].name
                raise ValueError(f"{prefix}: {error}") from None
        if item.tool:
            self._tool_values[item.tool_id] = text

    def _add_repo(self, repos: Item, scope: str) -> None:
        """Add ``scope`` to the review limits with the global limit, and move the cursor to it.

        Raises:
            ValueError: When ``scope`` is empty or already listed.
        """
        if not scope or scope in self._repos:
            raise ValueError("Enter a repo that is not listed yet, as owner/repo")
        limit = next(s for s in SETTINGS if s.table == "reviews")
        value = self._own[limit]
        self._repos[scope] = value if isinstance(value, int) else limit.default
        node = self._find(repos)
        if node is not None:
            self._fill_repos(node)
            self.query_one(SettingsTree).move_cursor(node.children[-1])

    def _commit(self) -> bool:
        """Store the open editor's text, or show why it cannot be stored.

        Returns:
            Whether no editor is left open.
        """
        if self._editing is None:
            return True
        try:
            self._store(self._editing, self.query_one("#editor", Input).value.strip())
        except ValueError as error:
            self._say(str(error), error=True)
            return False
        self._close_editor()
        self._relabel()
        return True

    def _find(self, item: Item) -> TreeNode[Item] | None:
        stack = list(self.query_one(SettingsTree).root.children)
        while stack:
            node = stack.pop()
            if node.data is item:
                return node
            stack.extend(node.children)
        return None

    def on_input_submitted(self) -> None:
        self._commit()

    def action_leave(self) -> None:
        if self._editing is None:
            self.exit(False)
            return
        self._close_editor()
        self._say(getattr(getattr(self._cursor(), "data", None), "help", ""))

    def _table_node(self, node: TreeNode[Item] | None) -> TreeNode[Item] | None:
        while node is not None and (node.data is None or node.data.kind != "table"):
            node = node.parent
        return node

    def action_add(self) -> None:
        node = self._cursor()
        if node is None or node.data is None:
            return
        if node.data.kind in ("repos", "repo"):
            repos = node if node.data.kind == "repos" else node.parent
            if repos is not None and repos.data is not None:
                self._edit(repos.data, "", "owner/repo")
            return
        table = self._table_node(node)
        if table is None or table.data is None:
            return
        rows = self._rows[table.data.table]
        if rows is None:
            return
        rows.append((None, {f.key: "" for f in ENTRY_FIELDS[table.data.table]}))
        self._fill_table(table)
        table.expand()
        entry = table.children[-1].expand()
        self.query_one(SettingsTree).move_cursor(entry.children[0])
        self._relabel()
        if entry.children[0].data is not None:
            self._edit(entry.children[0].data, "")

    def action_reset(self) -> None:
        node = self._cursor()
        item = node.data if node else None
        if node is None or item is None:
            return
        if item.kind in ("repo", "entry"):
            if item.kind == "repo":
                del self._repos[item.name]
            elif (row := self._origin(item)) is not None:
                (self._rows[item.table] or []).remove(row)
            parent = node.parent
            index = list(parent.children).index(node) if parent else 0
            node.remove()
            rest = list(parent.children) if parent else []
            self.query_one(SettingsTree).move_cursor(
                rest[min(index, len(rest) - 1)] if rest else parent
            )
        elif item.kind in EDITABLE:
            self._store(item, "")
        self._relabel()

    def action_move(self, step: int) -> None:
        node = self._cursor()
        tree = self.query_one(SettingsTree)
        table = self._table_node(node)
        if node is None or node.data is None or node.data.kind != "entry" or not table:
            if step < 0:
                tree.action_cursor_previous_sibling()
            else:
                tree.action_cursor_next_sibling()
            return
        rows = self._rows[node.data.table] or []
        row = self._origin(node.data)
        if row is None:
            return
        index = rows.index(row)
        if not 0 <= index + step < len(rows):
            return
        rows[index], rows[index + step] = rows[index + step], rows[index]
        self._fill_table(table)
        tree.move_cursor(table.children[index + step])
        self._relabel()

    def _edits(self) -> dict[Setting, Value]:
        return {
            setting: value
            for setting, value in self._own.items()
            if value != self._initial_own[setting]
        }

    def _tool_saves(self) -> tuple[list[str], list[tuple[Path, LoadedConfig]]]:
        """Return the change lines and edited documents of the tools whose settings changed.

        Raises:
            ValueError: When an edited value is one the tool's schema does not allow.
        """
        changes: list[str] = []
        saves: list[tuple[Path, LoadedConfig]] = []
        for number, entry in enumerate(self._tools):
            if isinstance(entry, str):
                continue
            tool, loaded = entry
            doc = tomlkit.parse(loaded.text or "")
            for index, setting in enumerate(tool.settings):
                tool_id = f"tool-{number}-{index}"
                text = self._tool_values.get(tool_id, "")
                if text == self._initial_tools.get(tool_id, ""):
                    continue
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

    def action_review(self) -> None:
        if not self._commit():
            return
        try:
            edits = self._edits()
            repos = None if self._repos == self._initial_repos else self._repos
            entries = {
                table: rows
                for table, rows in self._rows.items()
                if rows is not None and rows != self._initial_rows[table]
            }
            doc = _edited(self._loaded, edits, repos, entries)
            tool_changes, tool_saves = self._tool_saves()
        except (TypeError, ValueError) as error:
            self._say(str(error), error=True)
            return
        changes = [_describe(setting, value) for setting, value in edits.items()]
        if repos is not None:
            limits = ", ".join(f"{scope}={limit}" for scope, limit in repos.items())
            changes.append(f"reviews.repos = {limits or 'none'}")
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
