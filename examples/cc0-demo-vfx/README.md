# Original demo effects · CC0 1.0 Universal

To the extent possible under law, the authors waive all copyright and related or neighboring rights to the four original visual works below under [CC0 1.0 Universal](https://creativecommons.org/publicdomain/zero/1.0/legalcode). This covers their numeric recipes, original textures, authored prefab and effect layouts, material values, procedural visual shaders, generated birth lists, original rendered imagery and the two authoring scripts [author_examples.py](../../scripts/author_examples.py) and [author_shuriken.py](../../scripts/author_shuriken.py). Attribution is not required.

Bridge infrastructure, including the editor and runtime scripts copied into example projects, is [MIT-licensed](../../LICENSE). Unity and Godot binaries, packages and third-party artwork are not included. Their licenses and trademarks are unaffected. The dedication does not apply to user inputs.

## Historical Godot previews

These strips are from earlier Godot 4.7.2 Forward+ runs, **not fresh evidence for this candidate**. The two final dark cells are decay samples at 2.8 and 5 seconds. No image is a Unity capture. The first two examples use actual Force Text Shuriken inputs. The last two are procedural controls for testing the shared deterministic schedule.

### SmokeBurst_CC0 · independent layers

Soft smoke from an analytic alpha field and separate glowing embers. The PNGs are generated from numbers, not photographs. [Prefab](SmokeBurst_CC0/unity/Assets/Bridge/Effect.prefab) · [Editable scene](SmokeBurst_CC0/godot/effect.tscn) · [Conversion notes](SmokeBurst_CC0/godot/conversion_report.json) · [Current status](SmokeBurst_CC0/evidence/report.json)

![Smoke and embers, historical Godot preview](SmokeBurst_CC0/preview/godot-strip.png)

### SparkFlipbook_CC0 · Death event

Four cells generated from rotating streaks, a halo and a cross-shaped highlight. A dying spark can trigger a glint. The diagnostic must observe the child independently of the parent. [Prefab](SparkFlipbook_CC0/unity/Assets/Bridge/Effect.prefab) · [Editable scene](SparkFlipbook_CC0/godot/effect.tscn) · [Conversion notes](SparkFlipbook_CC0/godot/conversion_report.json) · [Current status](SparkFlipbook_CC0/evidence/report.json)

![Four-cell spark animation, historical Godot preview](SparkFlipbook_CC0/preview/godot-strip.png)

### FlameCone_CC0 · deterministic control

Nine procedural layers including a flame, an edge burst, cinders and a contact ripple. [Recipe](FlameCone_CC0/ir.json) · [Current status](FlameCone_CC0/evidence/report.json)

![Procedural flame, historical Godot preview](FlameCone_CC0/preview/godot-strip.png)

### MagicRing_CC0 · deterministic control

Nine layers of polar ticks, interrupted concentric strokes, rotating filigree, points and dissolve. No external glyphs or ornament. [Recipe](MagicRing_CC0/ir.json) · [Current status](MagicRing_CC0/evidence/report.json)

![Procedural ring, historical Godot preview](MagicRing_CC0/preview/godot-strip.png)

## What the files mean

- `preview/receipt.json` wraps an older report verbatim as JSON data. Its embedded paths, project counts, version identifiers and policy receipts refer to the original run. The original `evidence/` prefix in that record now corresponds to `preview/`. It is not a current review input. `preview/batching.json`, if present, compares Godot paths only.
- `evidence/report.json` starts blocked. A fresh `verify --case all` in a working copy produces new evidence. Compare `evidence/godot/` and `evidence/unity/` only when the current report identifies two healthy captures. `comparison.png` requires both. The [decision index](review-index.json) is separate from the historical reports.
- [provenance.json](provenance.json) lists every PNG by release-relative path and SHA-256, including repeated content. The two white 32×32 textures are deliberate import controls. The same spark atlas is shared by the two Shuriken examples. A hash identifies bytes, not rights.
- [check_examples.py](../../scripts/check_examples.py) rebuilds the project pairs and checks inventories. Use a new external folder for editable previews. See the [conversion quick start](../../README.md).
