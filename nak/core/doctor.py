"""nak doctor: health checks. Also the local snapshot each apply leaves behind.

    report = doctor.run(st, mode="full" | "quick" | "ci")

Snapshot (~/.local/state/nak/snapshot.json, never committed): written after every
apply and undo. It records the repo commit, the profile, what nak linked in each agent's
skills folder and the hash of every agent file nak wrote. Each agent's CLI version is
recorded by a full `nak doctor` (running every CLI on each apply would be too slow).
`nak doctor` compares the machine with it to find drift since the last apply.

Checks, each "ok", "warn" or "error" (any error: exit 1):
  repo          targets.toml, skills, profiles, builtins/roles/hooks/permissions load
  plan          everything applied; conflicts
  drift         nak's links and files unchanged since the last apply (snapshot)
  agents        installed / signed in; CLI version changed since the snapshot   (not quick)
  prompt        no setting that replaces an agent's built-in system prompt is set
  vendor        every vendor skill matches skills.lock, nothing blocks its audit
  usage         active skills not loaded for 60 days (from log-skill-use)
  mcp           servers that need a one-time sign-in in each agent (url without token_env)
  plugins       plugin skills that share a name with one of the kit's skills
  ci            (ci only) each installed agent lists the skills nak linked, without signing in
"""
from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import tomllib
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from nak.core import paths
from nak.core.state import State

UNUSED_DAYS = 60


@dataclass(frozen=True)
class Check:
    name: str
    level: str          # ok | warn | error
    message: str

    def to_dict(self) -> dict:
        return asdict(self)


# ---------------------------------------------------------------- snapshot

def snapshot_file() -> Path:
    return paths.home() / ".local" / "state" / "nak" / "snapshot.json"


def _sha(p: Path) -> str | None:
    try:
        return hashlib.sha256(p.read_bytes()).hexdigest()
    except OSError:
        return None


def _git_commit(repo: Path) -> str | None:
    try:
        r = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True,
                           stdin=subprocess.DEVNULL, timeout=10)
        return (r.stdout.strip() or None) if r.returncode == 0 else None
    except (OSError, subprocess.TimeoutExpired):
        return None


def versions(st: State, timeout: float = 15) -> dict[str, str | None]:
    """Each agent's `<cli> --version` (None: not installed or no answer), in parallel."""
    from concurrent.futures import ThreadPoolExecutor

    def one(agent):
        exe = shutil.which(agent.cli)
        if exe is None:
            return None
        try:
            r = subprocess.run([exe, "--version"], capture_output=True, text=True, encoding="utf-8",
                               errors="replace", stdin=subprocess.DEVNULL, timeout=timeout)
            return (r.stdout or r.stderr).strip().splitlines()[0][:80] if (r.stdout or r.stderr).strip() else None
        except (OSError, subprocess.TimeoutExpired):
            return None
    with ThreadPoolExecutor(max_workers=max(1, len(st.agents))) as pool:
        futures = {a: pool.submit(one, ag) for a, ag in st.agents.items()}
        return {a: f.result() for a, f in futures.items()}


def take_snapshot(st: State, with_versions: bool = True) -> dict:
    from nak.core import plan as planmod
    linked = {}
    for a, agent in st.agents.items():
        f = agent.skills
        linked[a] = sorted(c.name for c in f.iterdir() if planmod.read_entry(c, st.repo).owned) if f.is_dir() else []
    owned_files = {k: _sha(Path(k)) for k in files_written()}
    snap = {"time": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "host": platform.node(),
            "os": platform.platform(), "repo": str(st.repo), "commit": _git_commit(st.repo), "profile": st.profile,
            "linked": linked, "files": owned_files,
            "versions": versions(st) if with_versions else (read_snapshot() or {}).get("versions", {})}
    f = snapshot_file()
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(snap, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, f)
    return snap


def files_written() -> list[str]:
    """Agent files nak wrote parts of (owned.json) or generated (their markers)."""
    from nak.core import files as filesmod
    return sorted(k for k in filesmod.read_owned())


def read_snapshot() -> dict | None:
    try:
        return json.loads(snapshot_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


# ---------------------------------------------------------------- checks

def _repo_checks(st: State, out: list[Check]):
    for p in st.problems:
        out.append(Check("repo", "error" if p.level == "error" else "warn", p.message))
    if not st.problems:
        out.append(Check("repo", "ok", f"repo reads cleanly ({len(st.skills)} skills, profile {st.profile})"))


def _plan_checks(st: State, out: list[Check]):
    from nak.core import plan as planmod
    try:
        p = planmod.build(st)
    except Exception as e:                                   # a broken input is reported, not raised
        out.append(Check("plan", "error", f"can't build the plan: {e}"))
        return
    for e in p.errors:
        if e not in st.errors:
            out.append(Check("plan", "error", e.message))
    for w in p.warnings:
        out.append(Check("plan", "warn", w.message))
    if p.count:
        out.append(Check("plan", "warn", f"{p.count} change(s) not applied on this machine; nak plan shows them, "
                                         "nak apply applies them"))
    for c in p.conflicts:
        out.append(Check("plan", "warn", f"{c.path}: {c.reason}"))
    for c in p.file_conflicts:
        out.append(Check("plan", "warn", f"{c.path}: {c.message}"))
    if not p.count and not p.conflicts and not p.file_conflicts and not p.errors:
        out.append(Check("plan", "ok", "everything in the repo is applied"))


def _drift_checks(st: State, snap: dict | None, out: list[Check]):
    from nak.core import plan as planmod
    if snap is None:
        out.append(Check("drift", "warn", "no snapshot yet (it's written by nak apply)"))
        return
    found = False
    for a, names in (snap.get("linked") or {}).items():
        agent = st.agents.get(a)
        if agent is None:
            continue
        f = agent.skills
        now = sorted(c.name for c in f.iterdir() if planmod.read_entry(c, st.repo).owned) if f.is_dir() else []
        gone = sorted(set(names) - set(now))
        if gone:
            found = True
            out.append(Check("drift", "warn", f"{agent.name}: {', '.join(gone)} removed from {f} outside nak "
                                              "since the last apply (nak apply puts them back)"))
    for path, sha in (snap.get("files") or {}).items():
        cur = _sha(Path(path))
        if cur != sha:
            found = True
            out.append(Check("drift", "warn", f"{path} changed since the last apply"
                                              + (" (deleted)" if cur is None else "")))
    if not found:
        out.append(Check("drift", "ok", f"nothing changed since the last apply ({snap.get('time')})"))


def _agent_checks(st: State, snap: dict | None, out: list[Check]):
    from nak.core import status as statusmod
    found = statusmod.all_status(st.agents)
    vers = versions(st)
    for a, s in found.items():
        name = st.agents[a].name
        if not s.installed:
            out.append(Check("agents", "warn", f"{name}: not installed (skills are linked for it anyway)"))
            continue
        level = "ok" if s.signed_in else "warn"
        out.append(Check("agents", level, f"{name}: {s.state}" + (f" ({vers[a]})" if vers.get(a) else "")))
        old = (snap or {}).get("versions", {}).get(a)
        if old and vers.get(a) and old != vers[a]:
            out.append(Check("agents", "warn", f"{name} changed from {old} to {vers[a]} since nak doctor last ran: "
                                               "agents move folders on upgrades; nak doctor --ci re-checks them"))
    if snap is not None:                                    # remember these versions for next time
        snap["versions"] = vers
        f = snapshot_file()
        f.write_text(json.dumps(snap, indent=2) + "\n", encoding="utf-8")


PROMPT_KEYS_JSON = ("outputStyle", "systemPrompt", "customSystemPrompt")
PROMPT_KEYS_TOML = ("instructions", "model_instructions_file", "experimental_instructions_file")


def _prompt_checks(st: State, out: list[Check]):
    found = False
    for a, agent in st.agents.items():
        f = agent.paths.get("settings")
        if f is None or not f.is_file():
            continue
        try:
            if f.suffix == ".json":
                data = json.loads(f.read_text(encoding="utf-8-sig"))
                keys = [k for k in PROMPT_KEYS_JSON if isinstance(data, dict) and data.get(k)]
            else:
                data = tomllib.loads(f.read_text(encoding="utf-8"))
                keys = [k for k in PROMPT_KEYS_TOML if data.get(k)]
        except (ValueError, tomllib.TOMLDecodeError):
            continue
        for k in keys:
            found = True
            out.append(Check("prompt", "warn", f"{agent.name}: {k} is set in {f}; it replaces or edits the agent's "
                                               "built-in system prompt (nak never sets it)"))
    if not found:
        out.append(Check("prompt", "ok", "no setting replaces an agent's built-in system prompt"))


def _vendor_checks(st: State, out: list[Check]):
    from nak.core import ops
    try:
        d = ops.audit(vendor_all=True)
    except Exception as e:
        out.append(Check("vendor", "error", f"can't audit vendor/: {e}"))
        return
    bad = [r for r in d["reports"] if r["blocked"]]
    for r in bad:
        codes = sorted({f["code"] for f in r["findings"] if f["level"] == "block"})
        out.append(Check("vendor", "error", f"{r['skill']} ({r['path']}): {', '.join(codes)}; nak audit {r['skill']}"))
    if not bad:
        out.append(Check("vendor", "ok", f"{len(d['reports'])} vendor skill(s) match skills.lock"))


def _usage_checks(st: State, out: list[Check], now: datetime | None = None):
    f = paths.home() / ".local" / "state" / "nak" / "usage.jsonl"
    now = now or datetime.now(timezone.utc)
    if not f.is_file():
        out.append(Check("usage", "ok", "no skill usage logged yet (log-skill-use, Claude Code only)"))
        return
    last: dict[str, datetime] = {}
    first = None
    for line in f.read_text(encoding="utf-8").splitlines():
        try:
            e = json.loads(line)
            t = datetime.strptime(e["time"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        except (ValueError, KeyError, TypeError):
            continue
        first = t if first is None or t < first else first
        last[e["skill"]] = max(t, last.get(e["skill"], t))
    if first is None or now - first < timedelta(days=UNUSED_DAYS):
        out.append(Check("usage", "ok", f"usage log is younger than {UNUSED_DAYS} days; too early to call anything unused"))
        return
    cutoff = now - timedelta(days=UNUSED_DAYS)
    active = sorted({s.name for skills in st.active.values() for s in skills})
    unused = [n for n in active if n not in last or last[n] < cutoff]
    if unused:
        out.append(Check("usage", "warn", f"active but not loaded for {UNUSED_DAYS} days: {', '.join(unused)} "
                                          "(candidates to drop from a profile, or nak deprecate)"))
    else:
        out.append(Check("usage", "ok", f"every active skill was loaded in the last {UNUSED_DAYS} days"))


def _mcp_checks(st: State, out: list[Check]):
    from nak.core import mcp
    servers = [s for s in mcp.load_servers(st.repo, []) if s.enabled and s.url and not s.token_env]
    if servers:
        names = ", ".join(s.name for s in servers)
        out.append(Check("mcp", "ok", f"sign in once per agent for {names} (Claude Code: /mcp; Codex: codex mcp login "
                                      "<name>; Antigravity: its MCP servers panel); sign-ins aren't synced"))
    else:
        out.append(Check("mcp", "ok", "no MCP server needs a sign-in"))


def _plugin_skill_names(root: Path) -> dict[str, str]:
    """skill name -> where, for every plugin skill under root (any depth: plugin caches nest)."""
    found = {}
    if root.is_dir():
        for md in root.glob("**/skills/*/SKILL.md"):
            found.setdefault(md.parent.name, str(md.parent))
    return found


def _plugin_checks(st: State, out: list[Check]):
    from nak.core import plugins as pl
    roots = {"Claude Code": pl._claude_dir() / "plugins",
             "Codex": paths.home() / ".codex" / "plugins",
             "Antigravity": paths.home() / ".gemini" / "config" / "plugins"}
    clashes = []
    for agent, root in roots.items():
        for name, where in sorted(_plugin_skill_names(root).items()):
            if name in st.skills:
                clashes.append(f"{agent} plugin skill {name} ({where}) has the same name as the kit's {name}")
    for c in clashes:
        out.append(Check("plugins", "warn", c + "; keep one (each capability from one place)"))
    if not clashes:
        out.append(Check("plugins", "ok", "no plugin skill clashes with the kit's skills"))


# ---------------------------------------------------------------- ci: agents list nak's links

def _claude_lists(cwd: Path, env: dict) -> list[str] | None:
    exe = shutil.which("claude", path=env.get("PATH"))
    if exe is None:
        return None
    r = subprocess.run([exe, "-p", "hi", "--output-format", "stream-json", "--verbose", "--max-turns", "1"],
                       cwd=cwd, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace",
                       stdin=subprocess.DEVNULL, timeout=120)
    for line in r.stdout.splitlines():
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if e.get("type") == "system" and e.get("subtype") == "init":
            return e.get("skills") or []
    return []


def _codex_lists(cwd: Path, env: dict) -> list[str] | None:
    exe = shutil.which("codex", path=env.get("PATH"))
    if exe is None:
        return None
    r = subprocess.run([exe, "debug", "prompt-input", "hi"], cwd=cwd, env=env, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL, timeout=120)
    return re.findall(r"^- ([\w.-]+): .*?\(file: ", r.stdout.replace("\\n", "\n"), re.M)


def _ci_checks(st: State, out: list[Check]):
    import tempfile
    cwd = Path(tempfile.mkdtemp(prefix="nak-doctor-"))
    env = dict(os.environ)
    try:
        listers = {"claude": lambda: _claude_lists(cwd, env),
                   "codex": lambda: _codex_lists(cwd, env)}
        for a, agent in st.agents.items():
            want = sorted(s.name for s in st.active[a])
            if a not in listers:
                out.append(Check("ci", "warn", f"{agent.name}: no way to list its skills without signing in; skipped"))
                continue
            try:
                seen = listers[a]()
            except (OSError, subprocess.TimeoutExpired) as e:
                out.append(Check("ci", "error", f"{agent.name}: listing its skills failed: {e}"))
                continue
            if seen is None:
                out.append(Check("ci", "warn", f"{agent.name}: not installed; skipped"))
                continue
            missing = [n for n in want if n not in seen]
            if missing:
                out.append(Check("ci", "error", f"{agent.name} doesn't list {', '.join(missing)} although nak linked "
                                                f"them into {agent.skills}: did it move its skills folder?"))
            else:
                out.append(Check("ci", "ok", f"{agent.name} lists all {len(want)} linked skill(s)"))
    finally:
        shutil.rmtree(cwd, ignore_errors=True)


# ---------------------------------------------------------------- entry point

def run(st: State, mode: str = "full") -> dict:
    out: list[Check] = []
    snap = read_snapshot()
    _repo_checks(st, out)
    _plan_checks(st, out)
    _drift_checks(st, snap, out)
    if mode != "quick":
        _agent_checks(st, snap, out)
    _prompt_checks(st, out)
    _vendor_checks(st, out)
    _usage_checks(st, out)
    _mcp_checks(st, out)
    _plugin_checks(st, out)
    if mode == "ci":
        _ci_checks(st, out)
    levels = {c.level for c in out}
    return {"mode": mode, "checks": [c.to_dict() for c in out], "snapshot": snap is not None,
            "ok": "error" not in levels, "warnings": sum(1 for c in out if c.level == "warn"),
            "errors": sum(1 for c in out if c.level == "error")}
