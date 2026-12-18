# Troubleshooting

## Conversion before rendering

- **No `effect.tscn`:** check the exit code and `conversion_report.json`. A blocked conversion intentionally omits it. Inspect each contract by layer. Flatten variants first, preserve `.meta` files and point `--unity-root` at Assets. Do not mark a gap bound by hand or remove a behavior just to produce a pass.
- **Ambiguous asset GUID** — Resolve the conflicting `.meta` files named relative to Assets. The index checks ownership when a dependency is requested. Unrelated duplicate GUIDs do not block conversion. Unsafe paths and links are rejected during indexing.
- **Missing URP material:** package shaders are outside Assets. For `Universal Render Pipeline/Particles/Unlit` or `Universal Render Pipeline/Unlit`, use `--urp-root` with the installed package directory containing `package.json`, the shader and its `.meta`. Unsupported shader graphs, extra texture inputs and missing saved blend factors may still block conversion. `VFX_URP_VERSION` controls the editor run, not this lookup.
- **Bundle changed:** use a new output directory. Run `verify <bundle>` before editor import; imported caches, extra files and edits change the inventory. A demo's `godot/` includes a separate preview host and is checked by `python -B -m scripts.check_examples`.
- **Blank scene:** the portable scene has no camera. Check the host camera, exposure, transforms, delay and particle lifetime. Use the generated project copies for preview. On a cold GPU start, inspect Birth timing; for a Death child inspect its own counts and capacity rather than the total count. A seed does not synchronize two engines' random number generators.
- **Historical results:** `preview/` cannot be used for a new review. Run the four authored cases in a fresh writable copy. Never replace missing native images with old ones. Treat a new mismatch as a result, not a reason to relax thresholds.

## Native checks

The authored Unity projects use **2022.3 + URP 14.0.11** as their baseline. The adapter accepts a numeric 14.x.y release, optionally followed by `-t` and a positive integer without leading zeros. With `VFX_URP_VERSION=14.2.0-t1`, the launcher requests that exact package only in staging and checks the resolved `urp_version`. Use this only with an editor and local package source that can supply it. A mismatch fails; do not edit frozen manifests or disable the guard. Earlier targeted Tuanjie 2022.3.62t19 testing used a temporary relaxation of an older exact-version check. It was not a four-case, two-repeat test of this candidate.

|Symptom|Test before changing any appearance setting|
|---|---|
|Unity is missing or unlicensed|Use a licensed Unity 2022.3 Editor, not the Hub executable. Set `UNITY_EDITOR` and ensure the selected URP package is available. No credentials belong in project files. A missing editor leaves the cross-engine gates blocked.|
|Unity capture exits cleanly but log review fails|Check both editor logs. The scanner ignores only the `NamedPipeServer[0]` warning immediately followed by its client-accept `System.IO.IOException` prefix. It still checks the remainder of the message and adjacent lines for independent errors.|
|Empty Unity frame|Do not use `-nographics`. Check the GPU backend, Linear color space and all quality tiers. The fixed-seed particle self-check must light at least 50 pixels; inspect the offscreen image before debugging the effect.|
|Pink material or a silent graph error|Read `ShaderUtil.GetShaderMessages`, supported passes, missing materials and dependencies, then inspect the editor log. Successful import alone is insufficient. A null graphics device cannot validate display output.|
|Unexpected X or Y drift|Compare one layer's signed center delta, forward axis, size and pivot. Test zero velocity before changing alignment. For a reflected basis, change both sides of the rotation matrix.|
|Both tails are black but health fails|Check the simulation window and each birth/lifetime boundary. Blank frames beyond an export window do not demonstrate decay. Looping systems need a separate stop event.|
|Godot reports a black frame|Use a visible GPU session for capture. Headless mode is for import and pack smoke tests. Verify Forward+, the target viewport, shader diagnostics and the real rendered size.|
|A pack works only on the authoring machine|Load source resource URIs via `ResourceLoader` or `load`, not imported byte paths. Export the JSON dependency explicitly. Test `--main-pack` with no project, import directory or source texture beside it.|
|A restored Unicode path contains percent escapes|Register literal paths before URI alternatives. When quoting leaves the source unchanged, preserve the first mapping. Resolve longest paths first and replace once.|
|Case hangs|The watchdog kills the child process tree on timeout and allows the next case to run. Check the first import and package resolution in a disposable directory. `--timeout` is per launch, not a promise about total batch duration.|
|Scan fails before any editor starts|Use a clean source archive without version control internals, editor imports or interpreter caches. Keep the virtual environment and deny list outside it. Compare changed PNGs with the recorded hashes; do not refresh a manifest to hide a mismatch.|
|Hash drift but the same image is visible|Pin Python, Pillow, the editor, GPU driver and runtime versions. PNG encoders or repeated imports can change bytes. Check both decoded pixels and resource identity before re-authoring a baseline.|

## Independent Unity diagnostics

Use a disposable copy of a Unity 2022.3 project with a supported URP 14 package and the bridge scripts. Configuration writes pipeline assets, quality levels and project color space. The three diagnostic `-executeMethod` entry points are `Bridge.NativeSetupURP.Run`, `Bridge.NativeLayerProbe.Run` and `Bridge.NativeCaseCapture.Run`. Use `-batchmode -quit -projectPath` with a working graphics device. Run only projects and scripts you trust.

- Setup: optional `NATIVE_MARKER` and `NATIVE_SELFCHECK_PNG` point to writable files outside the release tree.
- Layer: `NATIVE_PREFAB_PATH` is an asset path under `Assets`. Optional `NATIVE_EXPECTED_SHA256` checks a single prefab. Set `NATIVE_PROBE_DIR` to a fresh output directory.
- Batch: set `NATIVE_CASES` to semicolon-separated asset paths and `NATIVE_CASES_DIR` to a fresh output directory. `NATIVE_CAM_DIR` takes three comma-separated numbers, e.g. `1,1,-3`. A JSON file named by `NATIVE_OPTIONS` can override `times`, `isolate`, `layers`, `seed`, `width`, `height`, `fov`, `fixedCenter`, `center`, `axes` and `hashes`.

The general probes simulate Shuriken, measure conservative world envelopes and output TSV, CSV, diagnostics and multiple views. They do not execute an arbitrary gameplay host, verify collisions, or automatically produce L3 receipts. The controller uses `Bridge.NativeCapture.Run` for deterministic controls and `Bridge.NativeShurikenCapture.Run` for the two prefab examples, both with a fixed orthographic camera. The latter records particle-center bounds, per-system populations and `active_renderers`, not Unity draw calls. Do not feed perspective diagnostics to the orthographic verifier.

### What a batch OK means

- The primary view excludes guides. Compare the same scene with live particle renderers on and off. Count pixels with positive change above `threshold` (default 30 in any display channel), not unrelated bright meshes. Static geometry alone should not pass. `NO_VISIBLE_SAMPLE` means the peak never reached 50 such pixels or no bounds were measured. Missing dependencies or diagnosed shader errors take priority.
- By default this is an **any-sample diagnostic**, not proof that every layer is visible. For known timing, set `requiredVisible` in `NATIVE_OPTIONS`, for example `{"requiredVisible":[100,300,600,1000,1600]}`. A missed required sample fails even if another frame is bright. Use a separate batch for a delayed effect. Do not require the empty tails to light up.
- Each top-level active particle system advances once with `withChildren` enabled. A nested system, including a Death target, shares its ancestor's clock. A link between separate hierarchy roots requires host replay. Framing and capture use separate instances and must agree on per-system counts. Cycles, active/inactive parent-child conflicts, external references and multiple active parents for one child require host-specific replay instead. Count equality is not proof of identical particle poses or events.
- In the actual editor, test a dark emitter beside a bright mesh, a delayed burst, a missing required sample, nested birth/death events and a separate sibling. Inspect frame images, layer counts, `status.txt`, the TSV, the batch marker and the process exit code together. The setup marker alone is not a case result. Time-varying overlays can confound differencing; subtractive, dark, trail-only and intentional magenta effects need separate review.

### Offline decision tests

With a standalone C# compiler in a Windows developer shell, from the source root, emit the test executable **outside** the tree:

```powershell
csc /nologo /out:..\ProbePolicyTests.exe adapters\unity_urp\NativeProbePolicy.cs tests\ProbePolicyTests.cs
& ..\ProbePolicyTests.exe
```

Run the resulting program using a compatible runtime. It tests only the scheduling, threshold and status rules, **not** Unity compilation, URP or rendered pixels. Python tests also check the adapter wiring.
