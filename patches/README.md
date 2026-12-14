# patches/

Small local changes to downloaded skills in `vendor/`, kept as patch files so the vendor copy stays untouched and updates stay clean.

## What goes here

`<skill>.patch`, a unified diff against `vendor/<owner>/<skill>/` with paths relative to that folder (`a/SKILL.md`, `b/SKILL.md`), referenced from that skill's `patch` field in `skills.lock`. nak applies it with `git apply -p1` inside the new version's folder.

## How nak uses it

After `nak update` copies a new upstream version into `vendor/`, it reapplies the patch. If the patch no longer applies, the update stops and shows the conflict.

## Rules

- Keep patches small. If one keeps breaking or grows large, fork the skill into `core/` and delete the patch and lock entry.
- Make a patch: edit the files in `vendor/<owner>/<skill>/`, run `git diff --relative=vendor/<owner>/<skill> > patches/<skill>.patch`, then `git checkout vendor/<owner>/<skill>` so `vendor/` stays as upstream ships it. Add `patch = "patches/<skill>.patch"` to its `skills.lock` entry and run `nak update <skill>` to take it.
