# Original Demo Effects · CC0 1.0 Universal

To the extent possible under law, the authors waive all copyright and related or neighboring rights to the six original visual works below under [CC0 1.0 Universal](https://creativecommons.org/publicdomain/zero/1.0/legalcode). This covers their numeric recipes, original textures, authored prefab and effect layouts, material values, procedural visual shaders, generated birth lists, original rendered imagery, and the two authoring scripts [author_examples.py](../../scripts/author_examples.py) and [author_shuriken.py](../../scripts/author_shuriken.py). Attribution is not required.

Bridge infrastructure, including the editor and runtime scripts copied into example projects, is [MIT-licensed](../../LICENSE). Unity and Godot binaries, packages, and third-party artwork are not included. Their licenses and trademarks are unaffected. The dedication does not apply to user inputs.

## Fresh GPU Captures & Visual Evidence

Sampled on **Godot 4.7.2 Forward+** and **Unity/Tuanjie 2022.3.62t19 (URP 14.2.0-t1, Direct3D11)** at `0.10, 0.30, 0.60, 1.00, 1.60, 2.80, 5.00 s` (fixed seed `5237`). The final two dark cells verify clean decay with zero live particles. See [review-index.json](review-index.json) for current machine gate receipts.

### SmokeBurst_CC0 · Real Shuriken (independent layers)

Soft smoke from an analytic alpha field and separate additive embers. [Prefab](SmokeBurst_CC0/unity/Assets/Bridge/Effect.prefab) · [Editable scene](SmokeBurst_CC0/godot/effect.tscn) · [Conversion notes](SmokeBurst_CC0/godot/conversion_report.json) · [Report](SmokeBurst_CC0/evidence/report.json)

![SmokeBurst_CC0 Unity vs Godot comparison](SmokeBurst_CC0/evidence/comparison.png)

### SparkFlipbook_CC0 · Real Shuriken (4-cell flipbook + Death sub-emitter)

Four-cell spark atlas with a Death child emitter (`layer_1 = 32` live at `1.60 s` in Godot). Shown below is the fresh Godot 4.7.2 Forward+ capture; Unity/Tuanjie offscreen child capture at `1.60 s` currently triggers an L2 error (`L3 blocked`). [Prefab](SparkFlipbook_CC0/unity/Assets/Bridge/Effect.prefab) · [Editable scene](SparkFlipbook_CC0/godot/effect.tscn) · [Conversion notes](SparkFlipbook_CC0/godot/conversion_report.json) · [Report](SparkFlipbook_CC0/evidence/report.json)

![SparkFlipbook_CC0 Godot 4.7.2 capture](SparkFlipbook_CC0/evidence/godot-strip.png)

### PlasmaRing_CC0 · Real Shuriken (Circle BurstSpread + stretched velocity rays)

Concentric cyan-azure shockwave halo paired with 16 symmetrically spaced (`BurstSpread`) velocity-aligned stretched plasma streaks. Passes L1/L2/L4/L5 on both engines (`mask_iou` up to `0.898`, `aabb_iou` up to `0.901` at `1.60 s`). [Prefab](PlasmaRing_CC0/unity/Assets/Bridge/Effect.prefab) · [Editable scene](PlasmaRing_CC0/godot/effect.tscn) · [Conversion notes](PlasmaRing_CC0/godot/conversion_report.json) · [Report](PlasmaRing_CC0/evidence/report.json)

![PlasmaRing_CC0 Unity vs Godot comparison](PlasmaRing_CC0/evidence/comparison.png)

### ArcaneDissolve_CC0 · Real Shuriken (`UberFXSG` 4-slot template + `CustomData` dissolve)

Independent CC0 showcase for the `v0.4.0` `UberFXSG`-contract ShaderGraph pipeline: four procedural CC0 textures (`arcane_orb.png`, `noise_tile.png`, `radial_mask.png`, `swirl_flow.png`), dual UV scrolling, swirl flow distortion, radial feathering, and `CustomDataModule` dynamic dissolve. Passes L1/L2(Godot)/L4(cold PCK)/L5 on **Godot 4.7.2 Forward+** with zero shader errors; Unity-side capture stays blocked because only a metadata-only `.shadergraph` stub is shipped. [Prefab](ArcaneDissolve_CC0/unity/Assets/Bridge/Effect.prefab) · [Editable scene](ArcaneDissolve_CC0/godot/effect.tscn) · [Conversion notes](ArcaneDissolve_CC0/godot/conversion_report.json) · [Report](ArcaneDissolve_CC0/evidence/report.json)

![ArcaneDissolve_CC0 Godot 4.7.2 capture](ArcaneDissolve_CC0/evidence/godot-strip.png)

### FlameCone_CC0 · Deterministic control (9 layers, L1–L5 pass)

Nine procedural layers including flame tongue, crown, edge burst, cinders, and ground ripple (`mask_iou >= 0.9966`). [Recipe](FlameCone_CC0/ir.json) · [Report](FlameCone_CC0/evidence/report.json)

![FlameCone_CC0 Unity vs Godot comparison](FlameCone_CC0/evidence/comparison.png)

### MagicRing_CC0 · Deterministic control (9 layers, L1–L5 pass)

Nine layers of polar ticks, concentric strokes, rotating filigree, dust, and spiral dissolve (`mask_iou >= 0.9956`). [Recipe](MagicRing_CC0/ir.json) · [Report](MagicRing_CC0/evidence/report.json)

![MagicRing_CC0 Unity vs Godot comparison](MagicRing_CC0/evidence/comparison.png)

## File Layout

- `evidence/` holds the latest `report.json`, `refine_diagnosis.json`, engine `capture.json` files, rendered frames, and `comparison.png` / `godot-strip.png`.
- `preview/` retains historical Godot baseline snapshots for reference only; it is never used as a verification decision input.
- [provenance.json](provenance.json) records every PNG by repository-relative path and SHA-256.
- Run `python -B -m scripts.check_examples --new-root ../bridge-preview` to generate external editable copies without touching the repository tree. See [Verification Policy](../../docs/verification_policy.md) for gate details.
