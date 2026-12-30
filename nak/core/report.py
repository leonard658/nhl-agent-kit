"""Text forms of core results that both front-ends show (the CLI prints them, the TUI
puts them in its screens), kept in one place so the two can't drift."""
from __future__ import annotations


def audit_text(reports) -> str:
    out = []
    for r in reports:
        out.append(f"audit {r['skill']} ({r['path']})")
        for f in r["findings"]:
            where = f"{f['file']}:{f['line']}" if f["line"] else f["file"]
            line = f"  {f['level'].upper():<8} {f['code']:<15} {where}  {f['message']}"
            if f["text"]:
                line += "\n" + " " * 27 + f["text"]
            out.append(line.rstrip())
        c = r["counts"]
        out.append(f"  {c['block']} block, {c['confirm']} to confirm, {c['info']} info"
                   + ("  -> BLOCKED" if r["blocked"] else ""))
    return "\n".join(out) or "nothing to audit"


def test_text(d) -> str:
    out = [f"nak test {d['skill']}"]
    for a, s in d["agents"].items():
        if s["status"] != "ran":
            out.append(f"  {a}: skipped ({s['detail']})")
    for c in d["cases"]:
        mark = {"passed": "PASS", "failed": "FAIL", "skipped": "SKIP"}[c["status"]]
        prompt = c["prompt"] if len(c["prompt"]) <= 50 else c["prompt"][:47] + "..."
        out.append(f"  {mark}  {c['agent']:<12} {c['kind']:<19} {prompt!r}  {c['detail']}")
    if d["passed"] is None:
        out.append("no tests ran (no agent installed and signed in)")
    else:
        out.append(f"{d['ran'] - d['failed']}/{d['ran']} passed" + (f"; event streams in {d['logs']}" if d["logs"] else ""))
    return "\n".join(out)


def candidate_text(c) -> str:
    d = c.to_dict()
    e = d["entry"]
    out = [f"{d['kind']} {d['skill']}: {e['source']} {e['path']} at {e['ref'][:12]} -> {d['dest']}"]
    if d["kind"] == "patch":
        out = [f"patch {d['skill']}: {d['patch']} {'written' if d['patch_text'] else 'removed'}; "
               f"{d['dest']} becomes upstream ({e['ref'][:12]}) plus the patch"]
        out += ["", "--- change to vendor/ (what agents will see)"] + (d["diff"] or ["(no changes)"])
        out += ["", "--- audit"] + audit_text([{"skill": d["skill"], "path": d["dest"], "findings": d["findings"],
                                                "counts": d["counts"], "blocked": d["blocked"]}]).splitlines()[1:]
        return "\n".join(out)
    if d["old"]:
        out[0] += f" (now {d['old']['ref'][:12]})"
    if e.get("agents"):
        out.append(f"only for: {', '.join(e['agents'])}")
    out += ["", "--- diff"] + (d["diff"] or ["(no changes)"])
    out += ["", "--- audit"] + audit_text([{"skill": d["skill"], "path": d["dest"], "findings": d["findings"],
                                            "counts": d["counts"], "blocked": d["blocked"]}]).splitlines()[1:]
    if d["tests"] is not None:
        out += ["", "--- tests (the new version, in the real agents)"]
        if "note" in d["tests"]:
            out.append(d["tests"]["note"])
        else:
            out += test_text({**d["tests"], "skill": d["skill"]}).splitlines()[1:]
    return "\n".join(out)


def contents_text(d: dict) -> str:
    """A session's contents (ops.session_contents), the profile's skills first."""
    out = []
    for g in d["groups"]:
        count = "" if g["items"] and g["items"][0].startswith("(") else f" ({len(g['items'])})"
        out += [g["title"] + count, "  " + (", ".join(g["items"]) or "none"), ""]
    return "\n".join(out + [f"Note: {n}" for n in d["notes"]])
