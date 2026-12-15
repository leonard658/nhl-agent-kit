# patches/

Small local changes to downloaded skills in `vendor/`, kept as patch files so the vendor copy stays untouched and updates stay clean.

## What goes here

`<skill>.patch`, a unified diff against `vendor/<owner>/<skill>/` with paths relative to that folder (`a/SKILL.md`, `b/SKILL.md`), referenced from that skill's `patch` field in `skills.lock`. nak applies it with `git apply -p1` inside the new version's folder.

## How nak uses it

After `nak update` copies a new upstream version into `vendor/`, it reapplies the patch. If the patch no longer applies, the update stops and shows the conflict.

## Rules

- Keep patches small. If one keeps breaking or grows large, `nak fork` the skill into `core/`.
- Make or change a patch with `nak patch <skill>`: edit the copy it makes, then `nak patch <skill> --save`. It writes the patch against upstream's own files, updates `vendor/` and `skills.lock`, and commits. Don't write or edit patch files by hand.
- `nak patch <skill> --remove` drops a patch; `nak fork <skill>` replaces a patch that grew too big.
