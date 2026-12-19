"""The nak TUI: Agents, Skills, Hooks, MCP, Profiles, History, Context and Launch tabs on nak.core.ops.

First iteration, kept plain on purpose (stock widgets, default theme). Everything it
changes goes through ops: skill toggles become pending changes (ops.preview) that `a`
applies (ops.apply_changes) and `esc` discards; the plan panel at the bottom always shows
what `a` would do. It refreshes when ops.fingerprint() changes. Hook and MCP toggles edit
hooks.yaml / mcp.yaml straight away (as `nak enable --hook`), then show in the plan.
`n` scaffolds a new skill, hook or MCP server, or hands the terminal to an agent to
write it (nak author); `p` / `P` / `f` patch and fork a downloaded skill.
"""
from __future__ import annotations

import contextlib

from textual import on, work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import (Button, DataTable, Footer, Header, Input, Label, Select,
                             SelectionList, Static, TabbedContent, TabPane, TextArea)

from nak.core import ops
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
                Binding("f", "app.fork", "Fork (vendor)")]


class EntriesTable(DataTable):
    """Hooks and MCP tabs: one row per hooks.yaml / mcp.yaml entry."""
    BINDINGS = [Binding("space", "app.toggle_entry", "On / off"), Binding("enter", "app.show_entry", "Details")]


class ProfilesTable(DataTable):
    BINDINGS = [Binding("enter", "app.switch_profile", "Switch to"),
                Binding("s", "app.save_profile", "Save current set")]


class HistoryTable(DataTable):
    BINDINGS = [Binding("u", "app.undo", "Undo last apply")]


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

    # ---- layout

    def compose(self) -> ComposeResult:
        yield Header()
        with TabbedContent(initial="skills"):
            with TabPane("Agents", id="agents"):
                yield DataTable(id="agents-table", cursor_type="row")
            with TabPane("Skills", id="skills"):
                yield Input(placeholder="/ to search skills", id="filter")
                yield SkillsTable(id="skills-table", cursor_type="cell")
            with TabPane("Hooks", id="hooks"):
                yield EntriesTable(id="hooks-table", cursor_type="row")
            with TabPane("MCP", id="mcp"):
                yield EntriesTable(id="mcp-table", cursor_type="row")
            with TabPane("Profiles", id="profiles"):
                yield ProfilesTable(id="profiles-table", cursor_type="row")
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
        self.reload()
        self.load_agents()
        if self.poll:
            self.set_interval(self.poll, self.check_changes)

    # ---- helpers

    def say(self, text: str):
        self.query_one("#status", Static).update(text)

    def fail(self, e: CoreError):
        self.say(f"[{e.code}] {e.message}")

    def changes(self) -> list[Change]:
        return [Change(s, on, a) for (s, a), on in self.pending.items()]

    def check_changes(self):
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
            self.call_from_thread(self.fail, e)
            return
        self.call_from_thread(self._fill_agents, rows)

    def _fill_agents(self, rows):
        t = self.query_one("#agents-table", DataTable)
        t.clear()
        for r in rows:
            t.add_row(r["name"], r["state"], f"{r['linked']} / {r['active']}", r["skills_folder"], key=r["id"])

    FOCUS = {"agents": "#agents-table", "skills": "#skills-table", "hooks": "#hooks-table", "mcp": "#mcp-table",
             "profiles": "#profiles-table",
             "history": "#history-table", "context": "#context-table", "launch": "#launch-agent"}

    @on(TabbedContent.TabActivated)
    def _tab_opened(self, event: TabbedContent.TabActivated):
        """Each tab's keys work as soon as it opens: focus its main widget."""
        target = self.FOCUS.get(event.pane.id)
        if target:
            self.query_one(target).focus()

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
