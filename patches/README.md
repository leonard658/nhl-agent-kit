# patches/

Small local changes to downloaded skills in `vendor/`, kept as patch files so the vendor copy stays untouched and updates stay clean.

## What goes here

`<skill>.patch`, a unified diff against `vendor/<owner>/<skill>/`, referenced from that skill's `patch` field in `skills.lock`.

## How nak uses it

After `nak update` copies a new upstream version into `vendor/`, it reapplies the patch. If the patch no longer applies, the update stops and shows the conflict.

## Rules

- Keep patches small. If one keeps breaking or grows large, fork the skill into `core/` and delete the patch and lock entry.
- Make a patch with: `git diff --no-index vendor/<owner>/<skill> /tmp/<skill>-edited > patches/<skill>.patch`.
