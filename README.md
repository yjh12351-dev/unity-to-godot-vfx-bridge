# VFX-IR Bridge

[![CI](https://github.com/yjh12351-dev/unity-to-godot-vfx-bridge/actions/workflows/ci.yml/badge.svg)](https://github.com/yjh12351-dev/unity-to-godot-vfx-bridge/actions/workflows/ci.yml)
[![Latest Release](https://img.shields.io/github/v/release/yjh12351-dev/unity-to-godot-vfx-bridge?label=Release)](https://github.com/yjh12351-dev/unity-to-godot-vfx-bridge/releases/latest)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Demos: CC0 1.0](https://img.shields.io/badge/Demos-CC0%201.0-lightgrey.svg)](examples/cc0-demo-vfx/README.md)
[![Python 3.11–3.13](https://img.shields.io/badge/Python-3.11%E2%80%933.13-3776AB.svg)](requirements.txt)

[简体中文](README_CN.md) · [Download Latest Release](https://github.com/yjh12351-dev/unity-to-godot-vfx-bridge/releases/latest) · [Mapping Matrix](docs/engine_mapping_matrix.md) · [Architecture](docs/architecture.md) · [Verification Policy](docs/verification_policy.md) · [Troubleshooting](docs/troubleshooting.md)

**Offline converter from Unity 2022.3 Force Text Shuriken prefabs into native, editable Godot 4 `GPUParticles3D` scenes (VFX-IR v1.1)** — reads YAML/materials/shaders/FBX/textures purely as data, never launches Unity, converts reliably by default with transparent per-layer diagnostics (`warnings` + `shader_translation_hints`), and offers an explicit `--strict` fail-closed gate for CI auditing.

![MagicRing_CC0 Unity vs Godot comparison](examples/cc0-demo-vfx/MagicRing_CC0/evidence/comparison.png)
*`MagicRing_CC0` deterministic procedural control — Godot 4.7.2 Forward+ vs Unity/Tuanjie 2022.3.62t19 Direct3D11 (`L1–L5 all pass`, `mask_iou >= 0.9956`, `aabb_iou >= 0.999999`, `color_error <= 0.0014`). See [real Shuriken conversions](#real-shuriken-conversions) below.*

## What's New in Reliable Unity → VFX-IR v1.1

- **Default reliable offline mode + explicit `--strict` gate**: Real Unity prefabs (custom `.shader`/`.shadergraph`, multi-slot masks/noise, sibling `MonoBehaviour`/`Animator`, `m_Parent` variants, `CustomDataModule`, `simulationSpeed`/`prewarm`) now convert cleanly to runnable `effect.tscn` (`status: "converted"` or `"ok_with_warnings"`, exit `0`) with per-layer `shader_translation_hints` and `warnings` in `conversion_report.json`. Pass `--strict` (`strict=True`) to restore fail-closed contract blocking (`exit 2`, omits `effect.tscn`).
- **Static `.shader` / `.shadergraph` & `m_Parent` analysis (zero HLSL execution)**: Statically parses `Blend`, `Cull`, `ZWrite`, legacy `2.0 * _TintColor`, `.shadergraph` alpha modes, and `m_Parent` inheritance chains; preserves linear HDR colors (>1.0) and auto-enables luma alpha (`straight_white_alpha`) on opaque RGB textures.
- **Direct VFX-IR v1.1 + Godot 4 primitives**: Auto-routes `GrabPass`/`_CameraOpaqueTexture` distortion discs to `vfx_refract.gdshader` (`render_priority <= -2`), maps Fresnel/rim shield parameters cleanly to `vfx_uber.gdshader` / `vfx_uberfxsg.gdshader` (with HDR `EMISSION`), converts `TrailModule` (+ `m_Materials[1]`) to Godot 4 `RibbonTrailMesh` trail layers, and maps `simulationSpeed`/`prewarm` to `speed_scale`/`preprocess`.
- **Pure-Python static `.fbx` loader + `.fbx.meta` normalization**: Reads FBX 7.x Binary and ASCII meshes (`Vertices`, `PolygonVertexIndex`, UVs, normals, `Model` TRS, `UnitScaleFactor`, Z-up rotation) and applies Unity `.fbx.meta` `globalScale`/`useFileScale`/`fileScale` into accurate metre-scale OBJ geometry with zero external binaries.

## What's New in `v0.4.0`

- **`UberFXSG`-contract ShaderGraph support**: independent Godot 4 `.gdshader` rewrite supporting 4 texture slots (`main_texture`, `detail_noise`, `alpha_override`, `flow`), dual UV scrolling, flow distortion, radial feathering, and finite dissolve parameters. `CustomDataModule` curves, components, and modes are explicitly blocked until a per-particle writer is available.
- **2 new original CC0 Shuriken demos (6 total)**: `PlasmaRing_CC0` (Circle `BurstSpread` + velocity-stretched rays, dual-engine comparison) and `ArcaneDissolve_CC0` (full 4-slot `UberFXSG` flow-distortion material, Godot 4.7.2 Forward+ capture).
- **Cross-platform CI & hardening**: GitHub Actions covers Linux and Windows across Python 3.11–3.13 with offline unit tests, 6 CC0 rebuild checks, full-tree sanitization, C# probe-policy tests, and pinned Godot headless import/load smoke checks.

## Quickstart

**Requirements:** Python 3.11–3.13 (Windows & Linux CI verified on Python 3.11–3.12) · Output targets **Godot 4.x** (tested on **Godot 4.7.2 Forward+**).

> Prefer no-git setup? Download the latest bundle from **[Releases (`v0.4.0` zip)](https://github.com/yjh12351-dev/unity-to-godot-vfx-bridge/releases/latest)**, extract it, and skip the `git clone` line.

```sh
git clone https://github.com/yjh12351-dev/unity-to-godot-vfx-bridge.git
cd unity-to-godot-vfx-bridge
python -B -m pip install -r requirements.txt

# Convert a standard URP Unlit Shuriken prefab
python -B -m vfx_ir_bridge convert examples/cc0-demo-vfx/SmokeBurst_CC0/unity/Assets/Bridge/Effect.prefab --unity-root examples/cc0-demo-vfx/SmokeBurst_CC0/unity/Assets --name MySmoke --to godot -o ../my-smoke
python -B -m vfx_ir_bridge verify ../my-smoke

# Or convert the v0.4.0 UberFXSG 4-slot dissolve + flow-distortion prefab
python -B -m vfx_ir_bridge convert examples/cc0-demo-vfx/ArcaneDissolve_CC0/unity/Assets/Bridge/Effect.prefab --unity-root examples/cc0-demo-vfx/ArcaneDissolve_CC0/unity/Assets --name MyArcane --to godot -o ../my-arcane
python -B -m vfx_ir_bridge verify ../my-arcane
```

Copy the entire output directory (`effect.tscn`, `assets/`, generated `.gdshader` files) into your Godot 4 project and edit the `GPUParticles3D` nodes directly. For Unity prefabs using package-owned URP Unlit shaders, pass `--urp-root <local-urp-14-package-dir>`.

## For AI Agents

- **Entry & sanity check:** run `python -B -m unittest discover -s tests -q` (130 offline tests) or `python -B -m vfx_ir_bridge convert ...` + `verify <bundle>` directly from the repo root.
- **Exit-code contract:** `0` = converted (`converted` or `ok_with_warnings` in default reliable mode) · `2` = blocked (zero convertible `ParticleSystem` layers, or unresolved contracts under `--strict`) · `1` = invalid input or I/O error.
- **Diagnostics:** always inspect `conversion_report.json` (`warnings`, `approximations`, `shader_translation_hints`, `runtime_contracts`) to see which Godot shader primitive (`unity`, `uberfxsg`, `refraction`, `parallax_decal`, `fresnel`, `trail`) was emitted and what remains approximated.
- **Reference docs:** [Mapping Matrix](docs/engine_mapping_matrix.md) · [Shader Porting Guide](adapters/prompts/shader_translation.md) · [Verification Policy](docs/verification_policy.md).

## Visual Comparison & Fresh GPU Evidence

Measured on **Godot 4.7.2 Forward+** vs **Unity/Tuanjie 2022.3.62t19 (URP 14.2.0-t1, Direct3D11)** at `0.10 / 0.30 / 0.60 / 1.00 / 1.60 / 2.80 / 5.00 s` (fixed seed `5237`, full receipts in [review-index.json](examples/cc0-demo-vfx/review-index.json)):

### Real Shuriken Conversions

**SmokeBurst_CC0** — Dual independent layers (alpha smoke + additive embers). L1/L2/L4/L5 pass (`energy_error <= 0.011`, `coverage_error <= 0.058`, `mask_iou` up to `0.834`); strict L3 AABB IoU (`~0.62` vs `0.90` gate) remains honestly flagged due to 16-particle cross-engine PRNG sampling.

![SmokeBurst_CC0 Unity vs Godot comparison](examples/cc0-demo-vfx/SmokeBurst_CC0/evidence/comparison.png)

**SparkFlipbook_CC0** — 4-cell flipbook atlas + Death sub-emitter (`layer_1 = 32` live at `1.60 s`). Fresh **Godot 4.7.2 Forward+** capture passes L2/L4/L5 cleanly; Unity/Tuanjie offscreen child-renderer capture at `1.60 s` is currently tracked as a known L2 issue (`L3 blocked`).

![SparkFlipbook_CC0 Godot 4.7.2 GPU preview](examples/cc0-demo-vfx/SparkFlipbook_CC0/evidence/godot-strip.png)

**PlasmaRing_CC0** — Circle `BurstSpread` shockwave halo + 16 velocity-aligned stretched plasma rays (URP Unlit). L1/L2/L4/L5 pass on both engines (`mask_iou` up to `0.898`, `aabb_iou` up to `0.901` at `1.60 s`); strict L3 remains flagged where velocity-stretched ray lengths diverge across engines.

![PlasmaRing_CC0 Unity vs Godot comparison](examples/cc0-demo-vfx/PlasmaRing_CC0/evidence/comparison.png)

**ArcaneDissolve_CC0** — Full **`UberFXSG`-contract ShaderGraph** template showcase: 4 procedural CC0 texture slots (`_MainTex`, `_DetailNoise`, `_AlphaOverride`, `_Flow`), dual UV scrolling, flow distortion, and `CustomDataModule` dynamic dissolve into violet fragments at `1.60 s`. **Godot 4.7.2 Forward+** passes L1/L2(Godot)/L4(cold PCK)/L5 with zero shader errors (the CC0 repo ships a metadata-only `.shadergraph` stub without third-party graph source, so Unity-side capture stays blocked).

![ArcaneDissolve_CC0 Godot 4.7.2 GPU preview](examples/cc0-demo-vfx/ArcaneDissolve_CC0/evidence/godot-strip.png)

### Deterministic Procedural Controls

**FlameCone_CC0** — 9-layer procedural flame & ground ripple. **L1–L5 all pass** (`mask_iou >= 0.9966`, `aabb_iou >= 0.999999`, `color_error <= 0.0010`).

![FlameCone_CC0 Unity vs Godot comparison](examples/cc0-demo-vfx/FlameCone_CC0/evidence/comparison.png)

**MagicRing_CC0** — 9-layer concentric ring & spiral dissolve. **L1–L5 all pass** (`mask_iou >= 0.9956`, `aabb_iou >= 0.999999`, `color_error <= 0.0014`) — shown in the hero comparison above.

## Supported vs Blocked Features

| Category | Supported (Converts to Native Godot 4) | Explicitly Blocked (`exit 2`, `runtime_contracts`) |
|---|---|---|
| **Emitters & Timing** | Force Text Shuriken `ParticleSystem`, bursts, rate-over-time, duration/delay/loop, Birth & Death sub-emitters | VFX Graph, script/animation/timeline drivers, prewarm/custom clocks, cyclic or ambiguous sub-emitter graphs |
| **Shapes & Motion** | Sphere, Hemisphere, Cone, Circle (`BurstSpread`), Edge, Box, Point; velocity, gravity, angular rotation, size/color curves, `CustomData` dissolve (with `UberFXSG` template) | SkinnedMesh/Mesh surface emission, Collision/Trigger modules, `CustomData` on non-`UberFXSG` shaders, external force fields |
| **Materials & Rendering** | URP Unlit / `Particles/Unlit` (alpha & additive), **`UberFXSG`-contract ShaderGraph** (independent Godot `.gdshader` rewrite: 4 texture slots, dual UV scroll, flow distortion, dynamic dissolve, radial feather), 2D flipbook atlases, billboard & stretched billboards | Arbitrary/unknown ShaderGraph assets, custom HLSL/CG shaders, unrecognized extra texture channels, custom vertex streams, unsupported FBX meshes |
| **Outputs & Safety** | Editable `effect.tscn` (`GPUParticles3D` + `.gdshader`), `ir.json`, `conversion_report.json`, deterministic `verify` | Zero silent layer drops; corrupted `.meta` files only fail if actually referenced by the target prefab |

See [Mapping Matrix](docs/engine_mapping_matrix.md) for the complete module-by-module specification.

## CLI Reference

| Command | Purpose |
|---|---|
| `python -B -m vfx_ir_bridge convert <Effect.prefab> --unity-root <Assets> --name <Name> --to godot [--strict] -o <out>` | Convert a Force Text Shuriken prefab into a standalone Godot 4 bundle (`0`=converted/ok_with_warnings, `2`=blocked under `--strict` or zero particle systems, `1`=error) |
| `python -B -m vfx_ir_bridge verify <bundle> [--godot]` | Validate IR schema, hashes, resource closure, deterministic regeneration, and optional Godot 4 load |
| `python -B -m scripts.check_examples [--new-root <dir>]` | Rebuild and verify all six CC0 example projects (or export editable copies to an external folder) |
| `python -B -m unittest discover -s tests -q` | Run the offline test suite (130 tests) |
| `python -B scripts/sanitize_check.py` | Verify zero credentials, zero absolute paths, and intact PNG provenance |

## Documentation & License

- [Architecture](docs/architecture.md) · [Mapping Matrix](docs/engine_mapping_matrix.md) · [Migration Methodology](docs/unity_to_godot_methodology.md)
- [Verification Policy & L1–L5 Gates](docs/verification_policy.md) · [Shader Porting Guide](adapters/prompts/shader_translation.md) · [Troubleshooting](docs/troubleshooting.md)
- **Tooling & code:** [MIT License](LICENSE) · **Six original demo effects & renders:** [CC0 1.0 Universal](examples/cc0-demo-vfx/README.md)
