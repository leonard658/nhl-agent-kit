"""The nak TUI: Launch, Agents, Skills, Roles, Hooks, MCP, Plugins, Built-ins, Profiles,
Updates, Deprecated, History and Context tabs on nak.core.ops.

Kept plain on purpose (stock widgets, default theme). It opens on Launch: pick an agent and
a profile, Start. A profile is the only thing that decides which skills are on, so space on
the Skills tab edits this machine's profile file. Hook and MCP toggles edit hooks.yaml /
mcp.yaml. Nothing reaches an agent's folder until `a` shows the plan and `y` applies it
(ops.apply_shown); the line at the bottom says when something is waiting. It refreshes when
ops.fingerprint() changes. `n` scaffolds a new skill, hook or MCP server, or hands the
terminal to an agent to write it (nak author); `p` / `P` / `f` patch and fork a downloaded
skill. Roles, Plugins and Built-ins are read-only views; Updates takes a new vendor version
after its diff, audit and tests; Deprecated restores (`d` on Skills deprecates). Nothing here
deletes a skill.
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
                             Static, TabbedContent, TabPane, TextArea)

from nak.core import ops, report
from nak.core.errors import CoreError

POLL_SECONDS = 2.0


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
    BINDINGS = [Binding("space", "app.toggle", "In / out of profile"), Binding("enter", "app.show_skill", "Show SKILL.md"),
                Binding("p", "app.patch", "Patch (vendor)"), Binding("P", "app.patch_save", "Save patch"),
                Binding("f", "app.fork", "Fork (vendor)"), Binding("d", "app.deprecate_skill", "Deprecate")]


class EntriesTable(DataTable):
    """Hooks and MCP tabs: one row per hooks.yaml / mcp.yaml entry."""
    BINDINGS = [Binding("space", "app.toggle_entry", "On / off"), Binding("enter", "app.show_entry", "Details")]


class ProfilesTable(DataTable):
    BINDINGS = [Binding("enter", "app.switch_profile", "Switch to"),
                Binding("s", "app.save_profile", "Copy current to new")]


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
    TabbedContent { height: 1fr; }
    #plan { height: 1; padding: 0 1; }
    #status { height: 1; padding: 0 1; }
    #filter { margin: 0 0 1 0; }
    #text-box, #ask-box, #new-box { width: 90%; height: 80%; border: thick $primary; background: $surface; padding: 1; }
    #ask-box, #new-box { height: auto; }
    .buttons { height: auto; }
    #launch-left { width: 40; }
    #launch-info { height: auto; padding: 1 0; }
    #launch-contents { height: 1fr; }
    """
    BINDINGS = [
        Binding("a", "apply", "Review and apply"),
        Binding("escape", "leave_search", "Leave search", show=False),
        Binding("slash", "search", "Search skills"),
        Binding("n", "new", "New skill / hook / MCP"),
        Binding("r", "refresh", "Refresh"),
        Binding("q", "quit", "Quit"),
    ]

    def __init__(self, poll: float | None = POLL_SECONDS, mode: str = "auto"):
        super().__init__()
        self.plan = None                       # what `a` would apply; None if it can't be worked out
        self.filter = ""
        self.fp = ""
        self.poll = poll
        self.mode = mode                       # link mode for applies, as nak apply --mode
        self.hand_over = self.suspend          # tests replace it (headless can't suspend)
        self.last_launch: dict | None = None
        self.search_opens = False              # / is opening the Skills tab
        self.agent_states: dict[str, str] = {} # agent -> installed / signed in, once checked
        self.setup: dict | None = None         # what the chosen agent needs first (ops.launch_setup)
        self.contents_for: tuple | None = None # (agent, profile, fingerprint) the Launch list is for
        self.launch_ready = False              # the Launch choices were filled once
        self.outdated_rows: list[dict] | None = None   # None: not checked yet (it fetches upstream)
        self.update_tests = False              # run nak test on an update's new version (starts real agents)

    # ---- layout

    def compose(self) -> ComposeResult:
        yield Header()
        with TabbedContent(initial="launch"):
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
                    yield TextArea("", read_only=True, id="launch-contents")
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
        """Re-read everything from ops."""
        self.fp = ops.fingerprint()
        try:
            self.state = ops.load()
        except CoreError as e:
            self.fail(e)
            return
        self.refresh_plan()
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

    def refresh_plan(self):
        """One line: what's waiting. `a` shows the whole plan."""
        line = self.query_one("#plan", Static)
        try:
            self.plan = ops.make_plan(self.mode)[1]
        except CoreError as e:
            self.plan = None
            line.update(f"Can't work out the plan: [{e.code}] {e.message}")
            return
        p, n = self.plan, self.plan.count
        if p.errors:
            line.update(f"Can't apply: {p.errors[0].message}" + (" (a shows all)" if len(p.errors) > 1 else ""))
        elif n:
            line.update(f"{n} change{'s' if n != 1 else ''} not applied to your agents: a reviews")
        else:
            line.update("Everything is applied" + (" (a shows what was skipped)" if plan_lines(p) else ""))

    def fill_skills(self):
        t = self.query_one("#skills-table", DataTable)
        row = t.cursor_coordinate
        t.clear(columns=True)
        st = self.state
        for label, key in (("skill", "skill"), ("group", "group"), (f"in {st.profile}", "on"),
                           ("agents", "agents"), ("description", "description")):
            t.add_column(label, key=key)
        on = {s.name for skills in st.active.values() for s in skills}
        for name in sorted(st.skills):
            s = st.skills[name]
            if self.filter and self.filter.lower() not in f"{name} {s.group or ''} {s.description}".lower():
                continue
            agents = [a for a in st.agents if s.available_to(a)]
            t.add_row(name, s.group or "", "on" if name in on else "off",
                      "all" if len(agents) == len(st.agents) else ", ".join(agents), s.description[:60], key=name)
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
        self.agent_states = {r["id"]: r["state"] for r in rows}
        t = self.main("#agents-table", DataTable)
        t.clear()
        for r in rows:
            t.add_row(r["name"], r["state"], f"{r['linked']} / {r['active']}", r["skills_folder"], key=r["id"])
        if self.setup:
            self.check_launch()                             # its checklist shows the sign-in state

    FOCUS = {"agents": "#agents-table", "skills": "#skills-table", "hooks": "#hooks-table", "mcp": "#mcp-table",
             "profiles": "#profiles-table", "roles": "#roles-table", "plugins": "#plugins-table",
             "builtins": "#builtins-table", "updates": "#updates-table", "deprecated": "#deprecated-table",
             "history": "#history-table", "context": "#context-table", "launch": "#launch-start"}

    @on(TabbedContent.TabActivated)
    def _tab_opened(self, event: TabbedContent.TabActivated):
        """Each tab's keys work as soon as it opens: focus its main widget. Updates checks
        upstream the first time it opens (r checks again)."""
        target = self.FOCUS.get(event.pane.id)
        if event.pane.id == "skills" and self.search_opens:
            target, self.search_opens = "#filter", False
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
            self.say(f"{r['dest']} written, skills.lock updated; {r['commit_note']}. a reviews and applies it.")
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
            self.say(f"Moved {d['from']} to {d['to']}. a reviews and applies it. Commit the change.")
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
            self.say(f"{name} is back at {d['to']}{back}. a reviews and applies it. Commit the change.")
            self.reload()
        self.push_screen(ConfirmScreen(f"restore {name}", f"{name} moves from deprecated/ back to where it was.",
                                       f"Restore {name}?"), done)

    # ---- skills

    def _cell(self):
        t = self.query_one("#skills-table", DataTable)
        if not t.row_count:
            return None, None
        row_key, col_key = t.coordinate_to_cell_key(t.cursor_coordinate)
        return row_key.value, col_key.value

    def action_toggle(self):
        """Put the skill in this machine's profile file, or take it out."""
        name, _ = self._cell()
        if name is None:
            return
        on = not any(s.name == name for skills in self.state.active.values() for s in skills)
        try:
            d = ops.set_in_profile(name, on)
        except CoreError as e:
            self.fail(e)
            return
        self.reload()
        self.say(f"{name} is now {'in' if on else 'out of'} {d['file']} (space again reverts). Commit it to share it.")

    def action_leave_search(self):
        if isinstance(self.focused, Input):
            self.query_one("#skills-table").focus()

    def action_apply(self):
        """Show the plan; y applies exactly what was shown."""
        plan = self.plan
        if plan is None:
            self.say("Nothing to apply: the plan can't be worked out.")
            return
        lines = plan_lines(plan)
        if plan.errors:
            self.push_screen(TextScreen("Can't apply: fix these first", "\n".join(e.message for e in plan.errors)))
            return
        if not plan.count:
            if lines:
                self.push_screen(TextScreen("Nothing to apply; skipped:", "\n".join(lines)))
            else:
                self.say("Nothing to apply.")
            return

        def done(yes):
            if not yes:
                self.say("Cancelled; nothing changed.")
                return
            try:
                rec = ops.apply_shown(plan)
            except CoreError as e:
                self.fail(e)
                self.reload()
                return
            n = len(rec.get("steps", []))
            was = self.setup
            self.reload()
            self.say(f"Applied: {n} step{'s' if n != 1 else ''} (nak undo, or u in History, reverts it)."
                     + (f" {was['agent']} is ready: Start." if was and not self.setup else ""))
            self.load_agents()
        n = plan.count
        self.push_screen(ConfirmScreen(f"{n} change{'s' if n != 1 else ''} to your agents' folders",
                                       "\n".join(lines), "Apply?"), done)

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
        tabs = self.query_one(TabbedContent)
        self.search_opens = tabs.active != "skills"         # else opening the tab would focus its table
        tabs.active = "skills"
        self.query_one("#filter", Input).focus()

    @on(Input.Changed, "#filter")
    def _filter(self, event: Input.Changed):
        self.filter = event.value.strip()
        self.fill_skills()

    @on(Input.Submitted, "#filter")
    def _filter_done(self, event):
        self.query_one("#skills-table").focus()

    def action_refresh(self):
        self.contents_for = None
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
                 "a reviews and applies it. Commit the file to share it.")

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
                msg = f"Added {d['name']} to mcp.yaml. a reviews and applies it."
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
            self.say(f"{r['to']} is yours now; {r['commit_note']}. a reviews and applies it.")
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
                 + ". a reviews and applies it.")

    def action_save_profile(self):
        def done(name):
            if not name:
                return
            try:
                d = ops.save_profile(name)
            except CoreError as e:
                self.fail(e)
                return
            self.say(f"Saved profiles/{name}.txt ({len(d['skills'])} skills). Commit it to share it.")
            self.reload()
        self.push_screen(AskScreen("Copy the current profile to a new one (name):"), done)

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
        if not self.launch_ready:                           # first fill: what was started last time
            last = ops.last_launch()
            a, p = last.get("agent"), last.get("profile")
            self.launch_ready = True
        with self.prevent(Select.Changed):
            agent_sel.set_options([(x, x) for x in agents])
            prof_sel.set_options([(x, x) for x in profiles])
            agent_sel.value = a if a in agents else agents[0]
            prof_sel.value = p if p in profiles else (self.state.profile if self.state.profile in profiles else profiles[0])
        self.check_launch()

    def check_launch(self) -> dict | None:
        """Dry run: say what the session gets, or grey out Start with the reason."""
        info = self.query_one("#launch-info", Static)
        start = self.query_one("#launch-start", Button)
        agent, profile = self.query_one("#launch-agent", Select).value, self.query_one("#launch-profile", Select).value
        try:
            d = ops.run(agent, profile, dry_run=True)
        except CoreError as e:
            self.contents_for = None
            self._show_setup(agent, profile, e)
            return None
        self.setup = None
        start.label, start.disabled = "Start", False
        skills = sorted(d["add"] + d["keep"])
        info.update("\n".join([f"Skills from {profile}: {', '.join(skills) or 'none'}",
                               *(f"Warning: {w}" for w in d["warnings"])]))
        key = (agent, profile, self.fp)
        if key != self.contents_for:
            self.contents_for = key
            self.query_one("#launch-contents", TextArea).text = f"Asking {agent} what this session would have…"
            self.load_contents(key)
        return d

    def _show_setup(self, agent: str, profile: str, error: CoreError):
        """The agent can't start with this profile yet: a checklist, and Start becomes Set up."""
        info, start = self.query_one("#launch-info", Static), self.query_one("#launch-start", Button)
        text = self.query_one("#launch-contents", TextArea)
        try:
            d = ops.launch_setup(agent, profile)
        except CoreError:                                   # a broken profile: the first error says it
            d = None
        self.setup = d if d and d["fixable"] else None
        start.label, start.disabled = ("Set up" if self.setup else "Start"), self.setup is None
        if self.setup is None:
            info.update(f"Can't start: {d['reason'] if d else error.message}")
            text.text = ""
            return
        info.update(f"{agent} isn't ready for {profile} yet. Set up walks you through it.")
        state = self.agent_states.get(agent)
        steps = [(s["done"], s["text"]) for s in d["steps"]]
        if state:
            steps.insert(0, (state == "signed in", f"{agent} is installed and signed in (now: {state})"))
        text.text = "\n".join([
            f"What {agent} needs before it can start with {profile}", "",
            *(f"  [{'x' if done else ' '}] {i}. {t}" for i, (done, t) in enumerate(steps, 1)), "",
            *([*d["after"], ""] if d["after"] else []),
            f"Why: {agent} can't load a profile for one session only, so the profile has to be in its skills folder. "
            "Sessions you start without nak use that folder too.", "",
            "Set up asks before each change. u in History undoes an apply."])

    def set_up(self):
        """The next undone step: switch this machine's profile, then review and apply the plan.
        Stopping half way is fine; the checklist shows what's left."""
        d = self.setup
        if d["steps"][0]["done"]:
            self.action_apply()
            return

        def switched(yes):
            if not yes:
                self.say("Cancelled; nothing changed.")
                return
            try:
                ops.set_profile(d["profile"])
            except CoreError as e:
                self.fail(e)
                return
            self.reload()
            self.say(f"Profile is now {d['profile']}. Next: review and apply.")
            self.action_apply()
        self.push_screen(ConfirmScreen(
            f"Set up {d['agent']}, step 1 of 2: this machine's profile",
            f"Make {d['profile']} this machine's profile.\n\nIt applies to every agent here, not only {d['agent']}: "
            "once applied, sessions you start without nak get its skills too.\n\n"
            "Step 2 shows the plan before any agent's folder changes.", f"Switch to {d['profile']}?"), switched)

    @work(thread=True, exclusive=True, group="contents")
    def load_contents(self, key: tuple):
        """The agent lists its own tools and skills; takes a few seconds, so off the UI thread."""
        try:
            text = report.contents_text(ops.session_contents(key[0], key[1]))
        except CoreError as e:
            text = f"[{e.code}] {e.message}"
        self.from_worker(self._show_contents, key, text)

    def _show_contents(self, key: tuple, text: str):
        if key == self.contents_for:                        # another choice was made meanwhile
            self.main("#launch-contents", TextArea).text = text

    @on(Select.Changed, "#launch-agent")
    @on(Select.Changed, "#launch-profile")
    def _launch_changed(self, event):
        self.check_launch()

    @on(Button.Pressed, "#launch-start")
    def action_launch(self):
        d = self.check_launch()
        if d is None:
            if self.setup:
                self.set_up()
            return
        try:
            with self.hand_over():
                out = ops.run(d["agent"], d["profile"])
        except CoreError as e:
            self.fail(e)
            return
        self.last_launch = out
        self.say(f"{d['agent']} exited with code {out['exit_code']}.")
        self.reload()


def main() -> int:
    NakApp().run()
    return 0
