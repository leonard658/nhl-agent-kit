"""The nak TUI: Agents, Skills, Roles, Hooks, MCP, Plugins, Built-ins, Profiles, Updates,
Deprecated, History, Context and Launch tabs on nak.core.ops.

First iteration, kept plain on purpose (stock widgets, default theme). Everything it
changes goes through ops: skill toggles become pending changes (ops.preview) that `a`
applies (ops.apply_changes) and `esc` discards; the plan panel at the bottom always shows
what `a` would do. It refreshes when ops.fingerprint() changes. Hook and MCP toggles edit
hooks.yaml / mcp.yaml straight away (as `nak enable --hook`), then show in the plan.
`n` scaffolds a new skill, hook or MCP server, or hands the terminal to an agent to
write it (nak author); `p` / `P` / `f` patch and fork a downloaded skill. Roles, Plugins and
Built-ins are read-only views; Updates takes a new vendor version after its diff, audit and
tests; Deprecated restores (`d` on Skills deprecates). Nothing here deletes a skill.
"""
from __future__ import annotations

import contextlib

from textual import on, work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.css.query import NoMatches
from textual.screen import ModalScreen
from textual.widgets import (Button, DataTable, Footer, Header, Input, Label, Select,
                             SelectionList, Static, TabbedContent, TabPane, TextArea)

from nak.core import ops, report
from nak.core.errors import CoreError
from nak.core.ops import Change

POLL_SECONDS = 2.0
ALL = "__all__"                       # the Skills table's "every agent" column key


def plan_lines(plan) -> list[str]:
    """A plan as short lines: + link, - link, ~ update, ! conflict, one per skill and action."""
    groups: dict[tuple[str, str], list[str]] = {}
    for s in plan.steps:
        groups.setdefault((s.action, s.name), []).extend(s.agents)
    sign = {"create": "+ link  ", "remove": "- link  ", "update": "~ update", "conflict": "! skip  "}
    out = [f"{sign.get(a, a)} {name} → {', '.join(agents)}" for (a, name), agents in groups.items()]
    for f in plan.files:
        if f.kind != "nak":
            out.append(f"~ file    {f.path.name} → {', '.join(f.agents)} (restart: new sessions)")
    out += [f"! skip    {c.path.name}: {c.message}" for c in plan.file_conflicts]
    out += [f"{'+' if c.action == 'add' else '-' if c.action == 'remove' else '~'} {c.kind:<7} {c.name} → {c.agent}"
            for c in plan.commands]
    out += [f"! skip    {c.kind} {c.name}: {c.message}" for c in plan.cmd_conflicts]
    return out


# ---------------------------------------------------------------- small screens

class TextScreen(ModalScreen):
    """Read-only text (a SKILL.md). esc closes."""
    BINDINGS = [Binding("escape", "dismiss", "Close")]

    def __init__(self, title: str, text: str):
        super().__init__()
        self._title, self._text = title, text

    def compose(self) -> ComposeResult:
        with Vertical(id="text-box"):
            yield Label(self._title, markup=False)
            yield TextArea(self._text, read_only=True, id="text")
            yield Label("esc closes")


class AskScreen(ModalScreen[str | None]):
    """One line of input. enter returns it, esc returns None."""
    BINDINGS = [Binding("escape", "cancel", "Cancel")]

    def __init__(self, prompt: str):
        super().__init__()
        self._prompt = prompt

    def compose(self) -> ComposeResult:
        with Vertical(id="ask-box"):
            yield Label(self._prompt)
            yield Input(id="answer")

    @on(Input.Submitted)
    def _done(self, event: Input.Submitted):
        self.dismiss(event.value.strip() or None)

    def action_cancel(self):
        self.dismiss(None)


class ConfirmScreen(ModalScreen[bool]):
    """Text to read (a diff and its audit), then y to go ahead, n or esc to cancel."""
    BINDINGS = [Binding("y", "yes", "Yes"), Binding("n", "no", "No"), Binding("escape", "no", "Cancel")]

    def __init__(self, title: str, text: str, question: str):
        super().__init__()
        self._title, self._text, self._q = title, text, question

    def compose(self) -> ComposeResult:
        with Vertical(id="text-box"):
            yield Label(self._title, markup=False)
            yield TextArea(self._text, read_only=True, id="text")
            yield Label(f"{self._q}  y yes, n no", markup=False)

    def action_yes(self):
        self.dismiss(True)

    def action_no(self):
        self.dismiss(False)


class ChoiceScreen(ModalScreen[str | None]):
    """A question with a few buttons; returns the pressed button's key, esc returns None."""
    BINDINGS = [Binding("escape", "cancel", "Cancel")]

    def __init__(self, question: str, choices: list[tuple[str, str]]):
        super().__init__()
        self._q, self._choices = question, choices

    def compose(self) -> ComposeResult:
        with Vertical(id="ask-box"):
            yield Label(self._q, markup=False)
            with Horizontal(classes="buttons"):
                for key, label in self._choices:
                    yield Button(label, id=f"choice-{key}")

    @on(Button.Pressed)
    def _pick(self, event: Button.Pressed):
        self.dismiss(event.button.id.removeprefix("choice-"))

    def action_cancel(self):
        self.dismiss(None)


NEW_KINDS = (("skill", "skill"), ("hook", "hook"), ("mcp", "MCP server"))


class NewScreen(ModalScreen[dict | None]):
    """A new skill, hook or MCP server: the fields nak new needs, then Scaffold (nak new)
    or Draft with agent (nak author). Returns {"how", "kind", "name", ...} or None."""
    BINDINGS = [Binding("escape", "cancel", "Cancel")]

    def __init__(self, kind: str = "skill", agents: list[str] | None = None):
        super().__init__()
        self._kind, self._agents = kind, agents or ["claude"]

    def compose(self) -> ComposeResult:
        from nak.core.hooks import EVENTS
        with Vertical(id="new-box"):
            yield Label("New skill, hook or MCP server")
            yield Select([(label, k) for k, label in NEW_KINDS], value=self._kind, allow_blank=False, id="new-kind")
            yield Input(placeholder="name (lowercase-with-hyphens)", id="new-name")
            yield Input(placeholder="skill: description / hook: what it enforces / MCP: comment", id="new-about")
            yield Input(placeholder="skill: group folder, optional (frontend or frontend/react)", id="new-group")
            yield Label("hook event")
            yield Select([(e, e) for e in EVENTS], value=EVENTS[0], allow_blank=False, id="new-event")
            yield Input(placeholder="MCP server: https://... URL, or the command with its arguments", id="new-server")
            yield Label("agent to draft with")
            yield Select([(a, a) for a in self._agents], value=self._agents[0], allow_blank=False, id="new-agent")
            with Horizontal(classes="buttons"):
                yield Button("Scaffold", id="new-scaffold", variant="primary")
                yield Button("Draft with agent", id="new-draft")
            yield Label("esc cancels. Scaffold writes the files (nak new); Draft starts the agent to write them with you.")

    def values(self) -> dict:
        def get(q):
            return self.query_one(q).value
        return {"kind": get("#new-kind"), "name": get("#new-name").strip(), "about": get("#new-about").strip(),
                "group": get("#new-group").strip(),
                "event": get("#new-event"), "server": get("#new-server").strip(), "agent": get("#new-agent")}

    @on(Button.Pressed, "#new-scaffold")
    def _scaffold(self):
        self.dismiss({"how": "scaffold", **self.values()})

    @on(Button.Pressed, "#new-draft")
    def _draft(self):
        self.dismiss({"how": "draft", **self.values()})

    def action_cancel(self):
        self.dismiss(None)


# ---------------------------------------------------------------- tables with their own keys

class SkillsTable(DataTable):
    BINDINGS = [Binding("space", "app.toggle", "Toggle"), Binding("enter", "app.show_skill", "Show SKILL.md"),
                Binding("p", "app.patch", "Patch (vendor)"), Binding("P", "app.patch_save", "Save patch"),
                Binding("f", "app.fork", "Fork (vendor)"), Binding("d", "app.deprecate_skill", "Deprecate")]


class EntriesTable(DataTable):
    """Hooks and MCP tabs: one row per hooks.yaml / mcp.yaml entry."""
    BINDINGS = [Binding("space", "app.toggle_entry", "On / off"), Binding("enter", "app.show_entry", "Details")]


class ProfilesTable(DataTable):
    BINDINGS = [Binding("enter", "app.switch_profile", "Switch to"),
                Binding("s", "app.save_profile", "Save current set")]


class HistoryTable(DataTable):
    BINDINGS = [Binding("u", "app.undo", "Undo last apply")]


class RolesTable(DataTable):
    BINDINGS = [Binding("enter", "app.show_role", "Show role and what each agent gets")]


class PluginsTable(DataTable):
    BINDINGS = [Binding("enter", "app.show_plugin", "Show commands")]


class UpdatesTable(DataTable):
    BINDINGS = [Binding("enter", "app.update_skill", "Check update (diff, audit, tests)"),
                Binding("t", "app.toggle_update_tests", "Tests on / off"),
                Binding("d", "app.deprecate_update", "Deprecate (gone upstream)")]


class DeprecatedTable(DataTable):
    BINDINGS = [Binding("u", "app.restore_skill", "Restore")]


# ---------------------------------------------------------------- the app

class NakApp(App):
    TITLE = "nak"
    CSS = """
    #plan { height: auto; max-height: 12; border: round $primary; padding: 0 1; }
    #status { height: 1; padding: 0 1; }
    #filter { margin: 0 0 1 0; }
    #text-box, #ask-box, #new-box { width: 90%; height: 80%; border: thick $primary; background: $surface; padding: 1; }
    #ask-box, #new-box { height: auto; }
    .buttons { height: auto; }
    #launch-left { width: 40; }
    #launch-skills { height: 1fr; }
    #launch-info { height: auto; padding: 1 0; }
    """
    BINDINGS = [
        Binding("a", "apply", "Apply plan"),
        Binding("escape", "discard", "Discard pending"),
        Binding("slash", "search", "Search skills"),
        Binding("n", "new", "New skill / hook / MCP"),
        Binding("r", "refresh", "Refresh"),
        Binding("q", "quit", "Quit"),
    ]

    def __init__(self, poll: float | None = POLL_SECONDS, mode: str = "auto"):
        super().__init__()
        self.pending: dict[tuple[str, str | None], bool] = {}   # (skill, agent or None) -> on
        self.preview: dict | None = None
        self.filter = ""
        self.fp = ""
        self.poll = poll
        self.mode = mode                       # link mode for applies, as nak apply --mode
        self.hand_over = self.suspend          # tests replace it (headless can't suspend)
        self.last_launch: dict | None = None
        self.outdated_rows: list[dict] | None = None   # None: not checked yet (it fetches upstream)
        self.update_tests = False              # run nak test on an update's new version (starts real agents)

    # ---- layout

    def compose(self) -> ComposeResult:
        yield Header()
        with TabbedContent(initial="skills"):
            with TabPane("Agents", id="agents"):
                yield DataTable(id="agents-table", cursor_type="row")
            with TabPane("Skills", id="skills"):
                yield Input(placeholder="/ to search skills", id="filter")
                yield SkillsTable(id="skills-table", cursor_type="cell")
            with TabPane("Roles", id="roles"):
                yield RolesTable(id="roles-table", cursor_type="row")
            with TabPane("Hooks", id="hooks"):
                yield EntriesTable(id="hooks-table", cursor_type="row")
            with TabPane("MCP", id="mcp"):
                yield EntriesTable(id="mcp-table", cursor_type="row")
            with TabPane("Plugins", id="plugins"):
                yield PluginsTable(id="plugins-table", cursor_type="row")
            with TabPane("Built-ins", id="builtins"):
                yield DataTable(id="builtins-table", cursor_type="row")
            with TabPane("Profiles", id="profiles"):
                yield ProfilesTable(id="profiles-table", cursor_type="row")
            with TabPane("Updates", id="updates"):
                yield UpdatesTable(id="updates-table", cursor_type="row")
            with TabPane("Deprecated", id="deprecated"):
                yield DeprecatedTable(id="deprecated-table", cursor_type="row")
            with TabPane("History", id="history"):
                yield HistoryTable(id="history-table", cursor_type="row")
            with TabPane("Context", id="context"):
                yield DataTable(id="context-table", cursor_type="row")
            with TabPane("Launch", id="launch"):
                with Horizontal():
                    with Vertical(id="launch-left"):
                        agents, profiles = self._launch_options()
                        yield Label("Agent")
                        yield Select([(x, x) for x in agents], id="launch-agent", allow_blank=not agents)
                        yield Label("Profile")
                        yield Select([(x, x) for x in profiles], id="launch-profile", allow_blank=not profiles)
                        yield Static("", id="launch-info", markup=False)
                        yield Button("Start", id="launch-start", variant="primary")
                    yield SelectionList(id="launch-skills")
        yield Static("", id="plan", markup=False)
        yield Static("", id="status", markup=False)
        yield Footer()

    def on_mount(self):
        self.query_one("#agents-table", DataTable).add_columns("agent", "status", "linked / active", "skills folder")
        self.query_one("#profiles-table", DataTable).add_columns("", "profile", "skills")
        self.query_one("#history-table", DataTable).add_columns("when", "status", "linked", "removed", "")
        self.query_one("#context-table", DataTable).add_columns("agent", "kind", "name", "from")
        self.query_one("#roles-table", DataTable).add_columns("role", "agents", "tools", "model", "skills", "status")
        self.query_one("#plugins-table", DataTable).add_columns("agent", "kind", "name", "status")
        self.query_one("#builtins-table", DataTable).add_columns("agent", "skill", "setting", "status")
        self.query_one("#updates-table", DataTable).add_columns("skill", "status", "pinned", "upstream", "detail")
        self.query_one("#deprecated-table", DataTable).add_columns("skill", "date", "replaced by", "reason")
        self.reload()
        self.load_agents()
        if self.poll:
            self.set_interval(self.poll, self.check_changes)

    # ---- helpers

    def main(self, selector: str, kind=None):
        """A widget on the main screen, even while a modal (a confirm, a SKILL.md) is on top:
        background workers report back whenever they finish."""
        return self.screen_stack[0].query_one(selector, kind)

    def from_worker(self, fn, *args):
        """Run fn on the UI thread with a worker's result; dropped if the app closed meanwhile."""
        def run():
            try:
                fn(*args)
            except NoMatches:
                if self.screen_stack and self.screen_stack[0].query("#status"):
                    raise                                   # the app is up: a real bug, don't hide it
        self.call_from_thread(run)

    def say(self, text: str):
        self.main("#status", Static).update(text)

    def fail(self, e: CoreError):
        self.say(f"[{e.code}] {e.message}")

    def changes(self) -> list[Change]:
        return [Change(s, on, a) for (s, a), on in self.pending.items()]

    def check_changes(self):
        if len(self.screen_stack) > 1:                      # a dialog is open; check after it closes
            return
        try:
            fp = ops.fingerprint()
        except Exception:                                   # never let polling crash the app
            return
        if fp != self.fp:
            self.reload()

    # ---- loading

    def reload(self):
        """Re-read everything from ops (keeps pending changes)."""
        self.fp = ops.fingerprint()
        try:
            self.state = ops.load()
        except CoreError as e:
            self.fail(e)
            return
        self.refresh_preview()
        self.fill_skills()
        self.fill_profiles()
        self.fill_history()
        self.fill_entries()
        self.fill_context()
        self.fill_roles()
        self.fill_plugins()
        self.fill_builtins()
        self.fill_deprecated()
        self.fill_launch_choices()

    def fill_context(self):
        """What each agent gets: the kit's skills, roles, hooks, instructions and built-in
        settings, and the current project's own items (read-only)."""
        t = self.query_one("#context-table", DataTable)
        t.clear()
        try:
            rows = ops.context()["rows"]
        except CoreError as e:
            self.fail(e)
            return
        for r in rows:
            t.add_row(r["agent"], r["kind"], r["name"], r["source"])

    def refresh_preview(self):
        plan = self.query_one("#plan", Static)
        try:
            self.preview = ops.preview(self.changes(), self.mode)
        except CoreError as e:
            self.preview = None
            plan.update(f"Pending changes can't be previewed: [{e.code}] {e.message}")
            return
        p = self.preview["plan"]
        lines = plan_lines(p)
        errs = [f"error: {e.message}" for e in p.errors]
        head = f"Plan ({len(self.pending)} pending change{'s' if len(self.pending) != 1 else ''})"
        if errs:
            plan.update("\n".join([head + ": can't apply"] + errs))
        elif lines:
            plan.update("\n".join([head + ": a applies, esc discards"] + lines))
        else:
            plan.update(head + ": nothing to apply")
        self.pending_state = ops.load(enabled=self.preview["enabled"])

    def fill_skills(self):
        t = self.query_one("#skills-table", DataTable)
        row = t.cursor_coordinate
        t.clear(columns=True)
        st = self.state
        t.add_column("skill", key="skill")
        t.add_column("group", key="group")
        t.add_column("all", key=ALL)
        for a in st.agents:
            t.add_column(a, key=a)
        t.add_column("description", key="description")
        now = {a: {s.name for s in st.active[a]} for a in st.agents}
        then = {a: {s.name for s in self.pending_state.active[a]} for a in st.agents} if self.preview else now
        for name in sorted(st.skills):
            s = st.skills[name]
            if self.filter and self.filter.lower() not in f"{name} {s.group or ''} {s.description}".lower():
                continue
            cells = []
            for a in st.agents:
                if not s.available_to(a):
                    cells.append("-")
                    continue
                cur, new = name in now[a], name in then[a]
                cells.append(("on" if new else "off") + (" *" if cur != new else ""))
            t.add_row(name, s.group or "", "", *cells, s.description[:60], key=name)
        if t.row_count:
            t.cursor_coordinate = (min(row.row, t.row_count - 1), row.column)

    def fill_profiles(self):
        t = self.query_one("#profiles-table", DataTable)
        t.clear()
        for p in ops.profiles()["profiles"]:
            t.add_row("*" if p["current"] else "", p["name"], ", ".join(p["skills"]), key=p["name"])

    def fill_history(self):
        t = self.query_one("#history-table", DataTable)
        t.clear()
        for r in ops.history()["entries"]:
            t.add_row(r["when"], r["status"], "; ".join(r["linked"]) or "-", "; ".join(r["removed"]) or "-",
                      "undo next" if r["undo_next"] else "", key=r["id"])

    @work(thread=True, exclusive=True, group="agents")
    def load_agents(self):
        """Sign-in checks run each agent's auth command, so they run off the UI thread."""
        try:
            rows = ops.agents()["agents"]
        except CoreError as e:
            self.from_worker(self.fail, e)
            return
        self.from_worker(self._fill_agents, rows)

    def _fill_agents(self, rows):
        t = self.main("#agents-table", DataTable)
        t.clear()
        for r in rows:
            t.add_row(r["name"], r["state"], f"{r['linked']} / {r['active']}", r["skills_folder"], key=r["id"])

    FOCUS = {"agents": "#agents-table", "skills": "#skills-table", "hooks": "#hooks-table", "mcp": "#mcp-table",
             "profiles": "#profiles-table", "roles": "#roles-table", "plugins": "#plugins-table",
             "builtins": "#builtins-table", "updates": "#updates-table", "deprecated": "#deprecated-table",
             "history": "#history-table", "context": "#context-table", "launch": "#launch-agent"}

    @on(TabbedContent.TabActivated)
    def _tab_opened(self, event: TabbedContent.TabActivated):
        """Each tab's keys work as soon as it opens: focus its main widget. Updates checks
        upstream the first time it opens (r checks again)."""
        target = self.FOCUS.get(event.pane.id)
        if target:
            self.query_one(target).focus()
        if event.pane.id == "updates" and self.outdated_rows is None:
            self.load_outdated()

    # ---- roles, plugins, built-ins (read-only: their files are the source, a applies them)

    def _fill(self, table_id: str, rows: list[tuple], keys: list[str] | None = None):
        t = self.main(table_id, DataTable)
        row = t.cursor_coordinate
        t.clear()
        for i, r in enumerate(rows):
            t.add_row(*r, key=keys[i] if keys else None)
        if t.row_count:
            t.cursor_coordinate = (min(row.row, t.row_count - 1), 0)

    def fill_roles(self):
        try:
            self.roles = ops.roles()["roles"]
        except CoreError as e:
            self.roles = []
            self.fail(e)
        rows = []
        for r in self.roles:
            per = r["per_agent"]
            statuses = sorted({p["status"] for p in per})
            rows.append((r["name"], ", ".join(p["agent"] for p in per),
                         ", ".join(r["tools"]) if r["tools"] is not None else "all",
                         r["model"] or "-", ", ".join(r["skills"]) or "-", ", ".join(statuses) or "-"))
        self._fill("#roles-table", rows, [r["name"] for r in self.roles])

    def action_show_role(self):
        t = self.query_one("#roles-table", DataTable)
        if not t.row_count:
            return
        name = t.coordinate_to_cell_key(t.cursor_coordinate)[0].value
        r = next((x for x in self.roles if x["name"] == name), None)
        if r is None:
            return
        lines = [f"--- {r['path']}", r["source"].rstrip("\n"), ""]
        for p in r["per_agent"]:
            limit = ("tools enforced" if p["enforced"] else
                     "tools NOT enforced (runs with the session's tools)" if r["tools"] is not None else "every tool")
            lines.append(f"--- {p['agent']}: {p['status']}; {limit}" + (f" -> {p['file']}" if p["file"] else ""))
            lines += [f"note: {n}" for n in p["notes"]]
            if p["text"]:
                lines.append(p["text"].rstrip("\n"))
            lines.append("")
        self.push_screen(TextScreen(f"role {name}", "\n".join(lines)))

    def fill_plugins(self):
        try:
            self.plugin_rows = ops.plugins()["plugins"]
        except CoreError as e:
            self.plugin_rows = []
            self.fail(e)
        self._fill("#plugins-table", [(r["agent"], r["kind"], r["name"], r["status"]) for r in self.plugin_rows],
                   [f"{r['agent']}|{r['kind']}|{r['name']}" for r in self.plugin_rows])

    def action_show_plugin(self):
        t = self.query_one("#plugins-table", DataTable)
        if not t.row_count:
            return
        key = t.coordinate_to_cell_key(t.cursor_coordinate)[0].value
        r = next((x for x in self.plugin_rows if f"{x['agent']}|{x['kind']}|{x['name']}" == key), None)
        if r is None:
            return
        why = {"installed": "installed; nothing to do",
               "pending": "declared in plugins.toml, not installed yet: the plan installs it, a applies",
               "unknown": "can't read what this agent has installed (is its CLI on PATH?)",
               "blocked": "its CLI always writes the real home, so nak won't run it here",
               "extra": "installed but not in plugins.toml; nak leaves it alone"}[r["status"]]
        text = "\n".join([f"{r['agent']} {r['kind']} {r['name']}: {why}", "",
                          "add:", *(r["add"] or ["-"]), "", "remove (nak undo):", *(r["remove"] or ["-"])])
        self.push_screen(TextScreen(f"{r['kind']} {r['name']}", text))

    def fill_builtins(self):
        try:
            d = ops.builtins()
        except CoreError as e:
            self.fail(e)
            return
        rows = [(r["agent"], r["skill"], r["setting"], r["status"]) for r in d["builtins"]]
        rows += [(a, "-", "-", "not supported (no builtins key in targets.toml)") for a in d["unsupported"]]
        self._fill("#builtins-table", rows)

    # ---- updates

    @work(thread=True, exclusive=True, group="outdated")
    def load_outdated(self):
        """nak outdated fetches every source, so it runs off the UI thread."""
        self.from_worker(self.say, "Checking upstream for downloaded skills…")
        try:
            rows = ops.outdated()["skills"]
        except CoreError as e:
            self.from_worker(self.fail, e)
            return
        self.from_worker(self._fill_outdated, rows)

    def _fill_outdated(self, rows):
        self.outdated_rows = rows
        self._fill("#updates-table", [(r["skill"], r["status"], r["ref"][:12], (r["latest"] or "-")[:12], r["detail"])
                                      for r in rows], [r["skill"] for r in rows])
        behind = sum(r["status"] == "behind" for r in rows)
        self.say(f"{len(rows)} downloaded skill{'s' if len(rows) != 1 else ''}, {behind} behind. "
                 f"enter checks one (tests {'on' if self.update_tests else 'off'}, t toggles)."
                 if rows else "No downloaded skills (skills.lock is empty).")

    def _update_row(self) -> dict | None:
        t = self.query_one("#updates-table", DataTable)
        if not t.row_count or not self.outdated_rows:
            return None
        name = t.coordinate_to_cell_key(t.cursor_coordinate)[0].value
        return next((r for r in self.outdated_rows if r["skill"] == name), None)

    def action_toggle_update_tests(self):
        self.update_tests = not self.update_tests
        self.say(f"Update checks {'run' if self.update_tests else 'skip'} nak test on the new version"
                 + (" (starts each signed-in agent)." if self.update_tests else "."))

    def action_update_skill(self):
        r = self._update_row()
        if r is None:
            return
        if r["status"] != "behind":
            self.say(f"{r['skill']} is {r['status']}; nothing to update.")
            return
        self.say(f"Checking {r['skill']}: fetch, diff, audit" + (", tests…" if self.update_tests else "…"))
        self.check_update(r["skill"], self.update_tests)

    @work(thread=True, exclusive=True, group="update")
    def check_update(self, name: str, run_tests: bool):
        try:
            c = ops.update_check(name, run_tests=run_tests)
        except CoreError as e:
            self.from_worker(self.fail, e)
            return
        self.from_worker(self._update_ready, c)

    def _update_ready(self, c):
        text = report.candidate_text(c)
        if c.note == "up to date":
            c.discard()
            self.say(f"{c.name} is up to date.")
            return
        if c.blocked:
            c.discard()
            self.push_screen(TextScreen(f"update {c.name}: blocked by the audit; nothing changed", text))
            return
        failed = bool(c.tests and c.tests.get("passed") is False)

        def take(force: bool):
            try:
                r = ops.vendor_take(c, force=force)
            except CoreError as e:
                self.fail(e)
                return
            finally:
                c.discard()
            self.say(f"{r['dest']} written, skills.lock updated; {r['commit_note']}. The plan relinks it; a applies.")
            self.reload()
            self.load_outdated()

        def forced(yes):
            if yes:
                take(True)
            else:
                c.discard()
                self.say("Cancelled; nothing changed.")

        def first(yes):
            if not yes:
                c.discard()
                self.say("Cancelled; nothing changed.")
            elif failed:
                self.push_screen(ConfirmScreen(f"update {c.name}: the new version FAILED nak test", text,
                                               "Take it anyway?"), forced)
            else:
                take(False)
        self.push_screen(ConfirmScreen(f"update {c.name}", text, f"Take {c.name} into vendor/ and commit?"), first)

    def action_deprecate_update(self):
        r = self._update_row()
        if r is None:
            return
        if r["status"] not in ("path_gone", "source_gone"):
            self.say(f"{r['skill']} is {r['status']}; d deprecates only a skill gone upstream (or use d on Skills).")
            return
        self._deprecate(r["skill"])

    # ---- deprecated (restore only: skills are never deleted)

    def fill_deprecated(self):
        try:
            rows = ops.list_skills("deprecated")["skills"]
        except CoreError as e:
            self.fail(e)
            return
        out = []
        for r in rows:
            info = r.get("deprecated") or {}
            out.append((r["name"], info.get("date") or "-", info.get("replaced_by") or "-", info.get("reason") or "-"))
        self._fill("#deprecated-table", out, [r["name"] for r in rows])

    def action_deprecate_skill(self):
        name, _ = self._cell()
        if name is not None:
            self._deprecate(name)

    def _deprecate(self, name: str):
        def done(reason):
            if not reason:
                self.say("Cancelled; nothing changed (a reason is required).")
                return
            try:
                d = ops.deprecate(name, reason)
            except CoreError as e:
                self.fail(e)
                return
            self.say(f"Moved {d['from']} to {d['to']}. The plan unlinks it; a applies. Commit the change.")
            self.reload()
        self.push_screen(AskScreen(f"Deprecate {name}: why? (goes in DEPRECATED.md; esc cancels)"), done)

    def action_restore_skill(self):
        t = self.query_one("#deprecated-table", DataTable)
        if not t.row_count:
            return
        name = t.coordinate_to_cell_key(t.cursor_coordinate)[0].value

        def done(yes):
            if not yes:
                self.say("Cancelled; nothing changed.")
                return
            try:
                d = ops.restore(name)
            except CoreError as e:
                self.fail(e)
                return
            back = f" and back in {', '.join(d['profiles'])}" if d["profiles"] else ""
            self.say(f"{name} is back at {d['to']}{back}. The plan relinks it; a applies. Commit the change.")
            self.reload()
        self.push_screen(ConfirmScreen(f"restore {name}", f"{name} moves from deprecated/ back to where it was.",
                                       f"Restore {name}?"), done)

    # ---- skills: pending toggles

    def _cell(self):
        t = self.query_one("#skills-table", DataTable)
        if not t.row_count:
            return None, None
        row_key, col_key = t.coordinate_to_cell_key(t.cursor_coordinate)
        return row_key.value, col_key.value

    def action_toggle(self):
        name, col = self._cell()
        if name is None:
            return
        s = self.state.skills[name]
        agents = [a for a in self.state.agents if s.available_to(a)]
        if col not in (ALL, *self.state.agents):
            col = ALL
        if col != ALL and col not in agents:
            self.say(f"{name} is only for {s.scope}")
            return
        cur = self.pending_state if self.preview else self.state
        on_for = [a for a in agents if any(x.name == name for x in cur.active[a])]
        if col == ALL:
            on = len(on_for) < len(agents)                 # any off -> all on; all on -> all off
            for a in agents:
                self.pending.pop((name, a), None)
            key = (name, None)
        else:
            on = col not in on_for
            key = (name, col)
            if (name, None) in self.pending:               # split "all agents" into one per agent first,
                every = self.pending.pop((name, None))     # so each entry can be judged on its own
                for a in agents:
                    self.pending[(name, a)] = every
        self.pending.pop(key, None)
        self.pending[key] = on
        self._prune_pending()
        self.refresh_preview()
        self.fill_skills()

    def _prune_pending(self):
        """Drop pending changes that ask for what's already so (toggled twice), so the
        count stays honest."""
        def already(name, agent, on):
            s = self.state.skills.get(name)
            agents = [agent] if agent else [a for a in self.state.agents if s and s.available_to(a)]
            return all(any(x.name == name for x in self.state.active[a]) == on for a in agents)
        self.pending = {k: on for k, on in self.pending.items() if not already(k[0], k[1], on)}

    def action_discard(self):
        if isinstance(self.focused, Input):
            self.query_one("#skills-table").focus()
            return
        if self.pending:
            self.pending.clear()
            self.say("Pending changes discarded.")
            self.refresh_preview()
            self.fill_skills()

    def action_apply(self):
        if self.preview is None:
            self.say("Nothing to apply: the pending changes can't be previewed.")
            return
        if self.preview["plan"].empty and self.preview["enabled"] == self.preview["base"]:
            self.say("Nothing to apply.")
            return
        try:
            out = ops.apply_changes(self.preview)
        except CoreError as e:
            self.fail(e)
            self.reload()
            return
        n = len(out["record"].get("steps", []))
        self.pending.clear()
        self.say(f"Applied: {n} step{'s' if n != 1 else ''} (nak undo, or u in History, reverts it).")
        self.reload()
        self.load_agents()

    def action_show_skill(self):
        name, _ = self._cell()
        if name is None:
            return
        try:
            d = ops.show(name)
        except CoreError as e:
            self.fail(e)
            return
        self.push_screen(TextScreen(f"{name}  ({d['path']}/SKILL.md)", d["text"]))

    def action_search(self):
        self.query_one(TabbedContent).active = "skills"
        self.query_one("#filter", Input).focus()

    @on(Input.Changed, "#filter")
    def _filter(self, event: Input.Changed):
        self.filter = event.value.strip()
        self.fill_skills()

    @on(Input.Submitted, "#filter")
    def _filter_done(self, event):
        self.query_one("#skills-table").focus()

    def action_refresh(self):
        self.reload()
        self.load_agents()
        self.say("Refreshed.")
        if self.query_one(TabbedContent).active == "updates":
            self.load_outdated()

    # ---- hooks and MCP servers

    def _entry_rows(self, kind: str) -> list[dict]:
        return ops.hook_rows()["hooks"] if kind == "hook" else ops.mcp_rows()["servers"]

    def fill_entries(self):
        for kind, table_id in (("hook", "#hooks-table"), ("mcp", "#mcp-table")):
            t = self.query_one(table_id, DataTable)
            row = t.cursor_coordinate
            t.clear(columns=True)
            try:
                rows = self._entry_rows(kind)
            except CoreError as e:
                self.fail(e)
                continue
            t.add_column("hook" if kind == "hook" else "server", key="name")
            for a in self.state.agents:
                t.add_column(a, key=a)
            t.add_column("event" if kind == "hook" else "runs", key="what")
            for r in rows:
                t.add_row(r["name"], *[r["agents"][a] for a in self.state.agents],
                          r["event"] if kind == "hook" else r["how"][:60], key=r["name"])
            if t.row_count:
                t.cursor_coordinate = (min(row.row, t.row_count - 1), 0)

    def _entry(self):
        tab = self.query_one(TabbedContent).active
        if tab not in ("hooks", "mcp"):
            return None, None
        t = self.query_one(f"#{tab}-table", DataTable)
        if not t.row_count:
            return None, None
        return ("hook" if tab == "hooks" else "mcp"), t.coordinate_to_cell_key(t.cursor_coordinate)[0].value

    def action_toggle_entry(self):
        kind, name = self._entry()
        if name is None:
            return
        cur = next((r for r in self._entry_rows(kind) if r["name"] == name), None)
        if cur is None:
            return
        try:
            d = ops.set_entry_enabled(kind, name, not cur["enabled"])
        except CoreError as e:
            self.fail(e)
            return
        self.reload()
        self.say(f"{kind} {name} is now {'on' if d['on'] else 'off'} in {d['file']} (space again reverts). "
                 "The plan shows it; a applies. Commit the file to share it.")

    def action_show_entry(self):
        import json
        kind, name = self._entry()
        if name is None:
            return
        r = next((x for x in self._entry_rows(kind) if x["name"] == name), None)
        if r is None:
            return
        text = json.dumps(r, indent=2)
        if kind == "hook":
            try:
                text += "\n\n--- " + r["script"] + "\n" + (self.state.repo / r["script"]).read_text(encoding="utf-8")
            except OSError:
                pass
        self.push_screen(TextScreen(f"{kind} {name}", text))

    # ---- new skill, hook, MCP server

    def action_new(self):
        tab = self.query_one(TabbedContent).active
        kind = {"hooks": "hook", "mcp": "mcp"}.get(tab, "skill")
        self.push_screen(NewScreen(kind, list(self.state.agents)), self._new_done)

    def _new_done(self, v: dict | None):
        if not v:
            return
        if v["how"] == "draft":
            self.hand_to_agent(v["kind"], v["name"] or None, v["agent"], v["about"] or None)
            return
        if not v["name"]:
            self.say("A name is needed to scaffold.")
            return
        try:
            if v["kind"] == "skill":
                d = ops.new_skill(v["name"], description=v["about"] or None, group=v.get("group") or None)
                msg = f"Created {d['path']}/ (SKILL.md, tests.yaml). Fill them in, then nak test {d['name']}."
            elif v["kind"] == "hook":
                d = ops.new_hook(v["name"], v["event"], about=v["about"] or None)
                msg = (f"Created {d['script']} (off). Write the check, try it with nak hook {d['name']} "
                       f"--agent claude --event {d['event']} --sample, then space on the Hooks tab turns it on.")
            else:
                d = ops.new_mcp(v["name"], about=v["about"] or None, **self._server(v["server"]))
                msg = f"Added {d['name']} to mcp.yaml. The plan shows where it goes; a applies."
        except CoreError as e:
            self.fail(e)
            return
        self.reload()
        self.say(msg)

    @staticmethod
    def _server(text: str) -> dict:
        import shlex
        if not text:
            raise CoreError("bad_server", "give the server's URL, or the command that starts it")
        if text.startswith(("http://", "https://")):
            return {"url": text}
        parts = shlex.split(text)
        return {"command": parts[0], "args": parts[1:]}

    def hand_to_agent(self, topic: str, name: str | None, agent: str, brief: str | None = None):
        """nak author: the agent gets this terminal; the TUI comes back when it exits."""
        try:
            ops.author(topic, name, agent, brief, dry_run=True)        # refuse before suspending
            with self.hand_over():
                out = ops.author(topic, name, agent, brief)
        except CoreError as e:
            self.fail(e)
            return
        self.last_launch = out
        self.say(f"{agent} exited with code {out['exit_code']}.")
        self.reload()

    # ---- patch and fork (downloaded skills)

    def _vendor_skill(self):
        name, _ = self._cell()
        if name is None:
            return None
        if self.state.skills[name].source != "vendor":
            self.say(f"{name} is your own skill: edit it in place. p / P / f are for downloaded skills (vendor/).")
            return None
        return name

    def action_patch(self):
        name = self._vendor_skill()
        if name is None:
            return

        def picked(how):
            if how == "agent":
                self.hand_to_agent("patch", name, "claude")
            elif how == "self":
                try:
                    d = ops.patch_start(name)
                except CoreError as e:
                    self.fail(e)
                    return
                self.say(f"Edit {name} in {d['path']}, then P here saves it (diff and audit first).")
        self.push_screen(ChoiceScreen(f"Patch {name}: small edits kept across upstream updates.",
                                      [("self", "I'll edit the copy"), ("agent", "Edit with agent (claude)")]), picked)

    @staticmethod
    def _findings_text(findings) -> list[str]:
        out = []
        for f in findings:
            f = f if isinstance(f, dict) else f.to_dict()
            out.append(f"{f['level'].upper():<8} {f['code']:<15} {f['file']}  {f['message']}")
        return out

    def action_patch_save(self):
        name = self._vendor_skill()
        if name is None:
            return
        try:
            c = ops.patch_check(name)
        except CoreError as e:
            self.fail(e)
            return
        if c.note == "no changes":
            c.discard()
            self.say(f"No changes to {name}; nothing to save.")
            return
        n = c.counts
        text = "\n".join([*c.diff, "", "--- audit", *self._findings_text(c.findings),
                          f"{n['block']} block, {n['confirm']} to confirm, {n['info']} info"])
        if c.blocked:
            c.discard()
            self.push_screen(TextScreen(f"patch {name}: blocked by the audit; nothing changed", text))
            return

        def done(yes):
            try:
                if yes:
                    r = ops.vendor_take(c)
                    self.say(f"{r['dest']} and skills.lock updated; {r['commit_note']}.")
                    self.reload()
                else:
                    self.say("Cancelled; nothing changed (the edited copy is kept).")
            except CoreError as e:
                self.fail(e)
            finally:
                c.discard()
        self.push_screen(ConfirmScreen(f"patch {name} -> {c.patch_rel}", text, "Save the patch and commit?"), done)

    def action_fork(self):
        name = self._vendor_skill()
        if name is None:
            return
        try:
            d = ops.fork_check(name)
        except CoreError as e:
            self.fail(e)
            return
        lines = [f"{d['from']} -> {d['to']} (from {d['source']} at {d['ref'][:12]})",
                 "Its skills.lock entry and patch go; nak update stops tracking it. The name stays.", ""]
        lines += [f"note: {x}" for x in d["notes"]]
        lines += ["--- audit", *self._findings_text(d["findings"])]
        if d["blocked"]:
            self.push_screen(TextScreen(f"fork {name}: blocked by the audit; nothing changed", "\n".join(lines)))
            return

        def done(yes):
            if not yes:
                self.say("Cancelled; nothing changed.")
                return
            try:
                r = ops.fork(d)
            except CoreError as e:
                self.fail(e)
                return
            self.say(f"{r['to']} is yours now; {r['commit_note']}. The plan relinks it; a applies.")
            self.reload()
        self.push_screen(ConfirmScreen(f"fork {name}", "\n".join(lines), f"Move {name} into {d['to']} and commit?"), done)

    # ---- profiles

    def _profile_row(self):
        t = self.query_one("#profiles-table", DataTable)
        if not t.row_count:
            return None
        return t.coordinate_to_cell_key(t.cursor_coordinate)[0].value

    def action_switch_profile(self):
        name = self._profile_row()
        if name is None:
            return
        try:
            d = ops.set_profile(name)
        except CoreError as e:
            self.fail(e)
            return
        self.reload()
        self.say(f"Profile is now {name}" + (f" (was {d['previous']})" if d["changed"] else "")
                 + ". The plan below links it; a applies.")

    def action_save_profile(self):
        def done(name):
            if not name:
                return
            try:
                d = ops.save_profile(name)
            except CoreError as e:
                self.fail(e)
                return
            note = f"; on for only some agents: {', '.join(d['differs'])}" if d["differs"] else ""
            self.say(f"Saved profiles/{name}.txt ({len(d['skills'])} skills){note}. Commit it to share it.")
            self.reload()
        self.push_screen(AskScreen("Save this machine's current set as profile (name):"), done)

    # ---- history

    def action_undo(self):
        try:
            rec = ops.undo()
        except CoreError as e:
            self.fail(e)
            return
        self.say(f"Undid the apply from {rec['id']}.")
        self.reload()
        self.load_agents()

    # ---- launch

    def _launch_options(self) -> tuple[list[str], list[str]]:
        try:
            return list(ops.load().agents), [p["name"] for p in ops.profiles()["profiles"]]
        except CoreError:
            return [], []

    def fill_launch_choices(self):
        agent_sel = self.query_one("#launch-agent", Select)
        prof_sel = self.query_one("#launch-profile", Select)
        agents, profiles = self._launch_options()
        if not agents or not profiles:
            return
        a, p = agent_sel.value, prof_sel.value
        with self.prevent(Select.Changed):
            agent_sel.set_options([(x, x) for x in agents])
            prof_sel.set_options([(x, x) for x in profiles])
            agent_sel.value = a if a in agents else agents[0]
            prof_sel.value = p if p in profiles else (self.state.profile if self.state.profile in profiles else profiles[0])
        self.fill_launch_skills()

    def _launch_base(self) -> set[str]:
        agent = self.query_one("#launch-agent", Select).value
        profile = self.query_one("#launch-profile", Select).value
        try:
            st = ops.load(profile=profile)
        except CoreError:
            return set()
        return {s.name for s in st.active.get(agent, [])}

    def fill_launch_skills(self):
        agent = self.query_one("#launch-agent", Select).value
        sl = self.query_one("#launch-skills", SelectionList)
        base = self._launch_base()
        with self.prevent(SelectionList.SelectedChanged):
            sl.clear_options()
            for name in sorted(self.state.skills):
                if self.state.skills[name].available_to(agent):
                    sl.add_option((name, name, name in base))
        self.check_launch()

    def launch_args(self) -> dict:
        agent = self.query_one("#launch-agent", Select).value
        profile = self.query_one("#launch-profile", Select).value
        ticked = set(self.query_one("#launch-skills", SelectionList).selected)
        base = self._launch_base()
        return {"agent": agent, "profile": profile,
                "with_": sorted(ticked - base), "without": sorted(base - ticked)}

    def check_launch(self) -> dict | None:
        """Dry run: say what the session gets, or grey out Start with the reason."""
        info = self.query_one("#launch-info", Static)
        start = self.query_one("#launch-start", Button)
        k = self.launch_args()
        try:
            d = ops.run(k["agent"], k["profile"], dry_run=True, with_=k["with_"], without=k["without"])
        except CoreError as e:
            start.disabled = True
            info.update(f"Can't start: {e.message}")
            return None
        start.disabled = False
        parts = [f"+{n}" for n in d["add"]] + [f"-{n}" for n in d["remove"]]
        info.update(f"{d['agent']} with {d['profile'] if d['profile'] != 'custom' else 'custom set'}: "
                    + (" ".join(parts) if parts else "same skills as every session")
                    + "\n" + " ".join(d["command"]))
        return d

    @on(Select.Changed, "#launch-agent")
    def _agent_changed(self, event):
        self.fill_launch_skills()

    @on(Select.Changed, "#launch-profile")
    def _profile_changed(self, event):
        self.fill_launch_skills()

    @on(SelectionList.SelectedChanged, "#launch-skills")
    def _ticks_changed(self, event):
        self.check_launch()

    @on(Button.Pressed, "#launch-start")
    def action_launch(self):
        if self.check_launch() is None:
            return
        k = self.launch_args()
        try:
            with self.hand_over():
                out = ops.run(k["agent"], k["profile"], with_=k["with_"], without=k["without"])
        except CoreError as e:
            self.fail(e)
            return
        self.last_launch = out
        self.say(f"{k['agent']} exited with code {out['exit_code']}.")
        self.reload()


def main() -> int:
    NakApp().run()
    return 0
