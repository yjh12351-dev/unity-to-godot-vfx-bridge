# VFX-IR Bridge · 0.3.0 candidate

[简体中文](README_CN.md) · [Architecture](docs/architecture.md) · [Mapping matrix](docs/engine_mapping_matrix.md) · [Troubleshooting](docs/troubleshooting.md)

Convert a **Unity 2022.3 Force Text Shuriken prefab** into an **editable Godot 4 particle scene**. The converter runs offline, reads the prefab and its dependencies as data, and never launches Unity. This is a one-way subset converter, not a Unity project importer, shader compiler or round-trip format.

**Verification status:** This candidate awaits a fresh four-case run. The [preview strips](examples/cc0-demo-vfx/README.md) are from earlier Godot 4.7.2 runs, not a result for this archive. There are no current Unity captures, alignment scores or human approvals. See the [decision index](examples/cc0-demo-vfx/review-index.json).

## Convert a bundled prefab

Use Python 3.11–3.13 with the dependencies in [requirements.txt](requirements.txt). Run from an unpacked source root. Keep the environment, scratch space and output outside it. If needed, install the dependencies in that separate environment with `python -B -m pip install -r requirements.txt`.

```sh
git clone https://github.com/yjh12351-dev/unity-to-godot-vfx-bridge.git
cd unity-to-godot-vfx-bridge
python -B -m pip install -r requirements.txt

python -B -m vfx_ir_bridge convert examples/cc0-demo-vfx/SmokeBurst_CC0/unity/Assets/Bridge/Effect.prefab --unity-root examples/cc0-demo-vfx/SmokeBurst_CC0/unity/Assets --name MySmoke --to godot -o ../my-smoke
python -B -m vfx_ir_bridge verify ../my-smoke
```

`--unity-root` means **the Assets folder**, not the project root. Use a new output directory. To try your own effect, choose a flattened text prefab, keep its materials, textures and `.meta` files under the same Assets tree, and replace both source paths. For package-owned URP unlit shaders add `--urp-root <local-package-directory>` pointing to the specific installed URP 14 package containing `package.json`. The converter uses shader metadata for identification, not shader execution. No package is downloaded. Use only assets you have rights to process.

|Result|What to do|
|---|---|
|`converted` · exit 0|Keep `effect.tscn`, `assets/` if present, generated shaders and any timing script together. Copy the **whole directory** into a Godot project, open `effect.tscn` and edit the particle nodes. Add a camera in the host scene.|
|`blocked` · exit 2|Read `runtime_contracts` in `conversion_report.json`. There is no playable scene. A non-Shuriken source may produce only a report. Resolve the dependency or simplify the source and convert to a new directory.|
|`fail` · exit 1|Check the input format, conflicting GUIDs, path boundaries, output location and limits. Invalid command syntax also exits 2.|

`ir.json` describes the effect. `conversion_report.json` lists source modules, native properties, layer-to-node paths, resource hashes and **approximations**. These include shape sampling, random ranges, gradient interpolation, motion integration and child timing. Scripts, VFX Graph, unsupported shaders, unresolved meshes, collision hosts and ambiguous sub-emitters cannot be silently substituted. See [supported mappings](docs/engine_mapping_matrix.md). Images may retain source metadata; generated bundles are not automatically cleared for redistribution.

`verify <bundle>` checks a **clean conversion** against the IR, hashes, dependency closure and regenerated scene. Do this before importing or editing. It does not reread the Unity project or measure visual fidelity. Add `--godot` to import and load a disposable copy with a configured Godot editor. That checks layer and texture bindings, not rendered pixels. The example `godot/` directories include extra preview files; use `scripts.check_examples` for those, not the clean-bundle command.

## Four original examples

|Case|Input and purpose|
|---|---|
|[SmokeBurst_CC0](examples/cc0-demo-vfx/SmokeBurst_CC0/godot/conversion_report.json)|Shuriken smoke and independent embers. Alpha and additive materials, two textures.|
|[SparkFlipbook_CC0](examples/cc0-demo-vfx/SparkFlipbook_CC0/godot/conversion_report.json)|Shuriken sparks with a four-cell flipbook and a Death child. Check child population near 1.6 s.|
|[FlameCone_CC0](examples/cc0-demo-vfx/FlameCone_CC0/ir.json)|Deterministic additive control with a shared birth list, not a Shuriken import.|
|[MagicRing_CC0](examples/cc0-demo-vfx/MagicRing_CC0/ir.json)|Deterministic ring and dissolve control, not a Shuriken import.|

```sh
python -B -m scripts.check_examples
python -B -m scripts.check_examples --new-root ../bridge-preview
```

The first command regenerates and checks the four authored pairs without opening an editor. The second creates editable copies under a new external directory. Open a copy of `godot/project.godot` and press Play. In a trusted Unity project copy, restore the packages and select **Bridge → Instantiate preview and camera**. Never open editors directly in the unpacked candidate.

## Measure the authored cases

Use a clean, writable **copy** without editor caches, version-control internals or a virtual environment. Configure `GODOT_BIN` for Godot **4.7.2** Forward+ with a GPU session and matching Windows Desktop export support, `UNITY_EDITOR` for a licensed **2022.3** Editor and `UNITY_WORK_ROOT` for external scratch. The authored manifest requests **URP 14.0.11**. Set `VFX_URP_VERSION` only to request a specific supported 14.x package in disposable projects. Receipts record the resolved `urp_version`. Tuanjie 2022.3.62t19 with 14.2.0-t1 was the subject of an earlier targeted compatibility check, not a full candidate run or a guarantee for all 14.x packages.

```sh
python -B -m unittest discover -s tests -q
python -B -m vfx_ir_bridge verify --case all --timeout 300
python -B scripts/sanitize_check.py
```

Tests include optional Godot and standalone C# checks when available. `verify --case all` writes fresh `evidence/` files, PNG provenance, a scan receipt and the review index. Supply a single case name to narrow the run. Use one writer only. The timeout applies per process. Exit 0 means all measured gates passed, 1 means a failure and 2 means blocked or invalid arguments. If preflight stops, do not treat an older report as a new result. `python -B -m verifier.run_all --case all --refine 0` is the equivalent lower-level command.

- **L1:** IR, contracts and reproducible inputs. **L2:** two independent runs per engine at 100, 300, 600, 1000, 1600, 2800 and 5000 ms. The last two samples must clear.
- **L3:** layer and whole-effect geometry, counts and pixels, only after both engines are healthy. **L4:** Godot budget and cold pack load. **L5:** Unicode relocation and a scan including all PNGs. These are separate outcomes.
- Use `VFX_PRIVATE_TERMS` or `--private-terms` for an external UTF-8 policy file. Keep the file outside the tree. The public rules alone do not establish release eligibility. [Packaging scan](examples/cc0-demo-vfx/sanitize-report.json) is not L5 by itself.
- `python -B -m verifier.review --help` describes the named, version-bound human review step. Only a reviewer who inspected the evidence should use it. `native_verified` means L1–L3 and playback, not delivery. `eligible_for_release_review` additionally requires a current visual acceptance, non-approximate evidence, L4/L5 and a private scan. Neither flag authorizes publication.

[Migration methodology](docs/unity_to_godot_methodology.md) · [Shader porting guide](adapters/prompts/shader_translation.md) · [MIT infrastructure](LICENSE) · [CC0 artwork and provenance](examples/cc0-demo-vfx/README.md)
