# Architecture and evidence model

## Two paths, two different questions

```mermaid
flowchart TD
  F[Force Text prefab and dependencies] --> I[Shuriken IR]
  I --> Q{Unresolved contracts?}
  Q -->|Yes| X[Blocked report, no scene]
  Q -->|No| G[Editable Godot GPU particles]
  F --> U[Unity Shuriken reference]
  A[Authored control recipe] --> B[Shared deterministic births]
  B --> P[Godot MultiMesh control]
  B --> R[Unity URP control]
  U --> N[Native pair per case]
  G --> N
  R --> N
  P --> N
  N --> H[Health and alignment]
  H --> D[Versioned evidence and review]
  L[Inputs, export, relocation and scan] --> D
```

**Shuriken conversion** asks how a Unity particle system behaves after conversion. The `SmokeBurst_CC0` and `SparkFlipbook_CC0` prefabs contain serialized `ParticleSystem` and `ParticleSystemRenderer` objects. Each engine simulates its own particles. The Unity reference is the authored prefab, not a copy of the Godot particle state. Matching seeds do not imply matching random number streams or birth positions.

**Deterministic controls** ask whether the players draw the same scheduled particles. `FlameCone_CC0` and `MagicRing_CC0` share a birth table compiled by `core.particles`. The engines independently evaluate motion, size, rotation, corners and shading. Unity submits a draw per visible particle after transparent rendering. Godot batches by layer. These controls do not demonstrate arbitrary prefab conversion. Neither path uses the other engine's screenshots as a particle source.

## One-way conversion

1. `vfx_ir_bridge.converter.convert` accepts one flattened text prefab under an explicitly selected Assets root. `unity_yaml.py` reads objects in file order; `unity_assets.py` resolves GUIDs under that root. The optional URP package root is only used to identify supported unlit shaders. Input scripts are never run. Duplicate YAML fields, ambiguous ownership, unsafe links and malformed graphs are rejected.
2. `core/ir_schema.json` version 1 includes the optional `source.profile = unity_shuriken`. `layer_0`, `layer_1`, etc. follow ParticleSystem document order, not renderer order. Canonical space is right-handed, Y up, metres, seconds, linear RGB. Reflect Z for positions and linear vectors, and reflect X/Y for angular vectors and the quaternion imaginary part. Non-particle ancestors fold into local transforms unless shear prevents a faithful decomposition. Parent and event graphs are checked separately.
3. `shuriken_curves.py` resolves constants, supported ranges and clipped lifetime curves. It records reductions such as a sampled Hermite span or an upper envelope. The source analysis and Godot emitter both contribute to `approximations`. These describe implemented deviations. A `runtime_contracts` item instead identifies missing behavior or data. A binding name alone is insufficient. The CLI does not invent a host and will not emit a partially simulated scene. A prefab with no standalone system gets a refusal report without an IR. Invalid data can fail before a report exists.
4. Source textures use digest paths. PNG and JPEG retain their bytes; TGA becomes PNG. Static OBJ or self-contained GLB renderer geometry is decoded and serialized as geometry-only OBJ. Digests cover the staged bytes. Model importer overrides, source materials, animation and mesh-surface emission are not reconstructed. A hash does not license content or remove image metadata.
5. `native_emitter.py` creates an editable `Node3D` tree with `GPUParticles3D`, a full quaternion per node, `ParticleProcessMaterial`, curves, gradients and specialized spatial shaders. Billboards and stretched layers use `QuadMesh`. Seeds are fixed to the IR value, at 60 Hz with interpolation disabled. Delays or compound schedules may attach `emission_schedule.gd`; the scheduler is not a replacement particle renderer. Birth and Death links use a relative `NodePath`. One outgoing link and one owner per child are supported. Cold-start timing, capacity and lost events require direct observation.
6. The converter stages everything beside a new output directory. `conversion_report.json` records the prefab hash, canonical IR digest, layer paths in `nodes`, mapping details and a file inventory excluding itself. The bundle is movable as a unit. `verify_bundle` reproduces the scene and report in a temporary tree from the staged inputs. It checks consistency, not authenticity or the behavior of the original project. Keep a pristine copy; editor import files and deliberate edits change the inventory. `--godot` loads the bundle under a subdirectory of a temporary project and checks imported textures and particle bindings. The diagnostic host does not ship in a normal conversion.

## Native measurements for the four authored cases

- **L1** checks schema, contracts, resource closure, timing and the generated project pairs. Shuriken cases additionally check the hosted conversion; controls check the deterministic births. Arbitrary user bundles do not enter the demo evidence index.
- **L2** uses two fresh captures per engine with seven points inside a 5.1 s window: 100, 300, 600, 1000, 1600, 2800 and 5000 ms. Use a 512×512 orthographic view spanning 4 m, a black background and linear rendering. Check camera, IR, seeds, clock, shader diagnostics, PNG hashes, metadata and repeatability on the same machine. The first five samples must be active. At both tails the particle count and visible pixels must clear. A GPU system may still submit an empty draw. A setup marker is not a capture.
- **Shuriken evidence:** `Bridge.NativeShurikenCapture.Run` identifies systems by prefab file ID and samples only independent roots with an explicit clock. It reports `GetParticles` centers, per-layer counts including zeros, active renderers (not draw calls) and a particle contribution check. The Godot host reads a second viewport using the same particle RIDs, encoding centers into four texels per GPU slot. This diagnostic is for the authored single-quad layers only. It is neither a second simulation nor the visibility AABB. A zero-scale slot may be undetectable; a measured center is not proof of an individually visible pixel. All layers must be observed. The controls instead use submitted quad bounds including transparent corners.
- **L3** requires two healthy captures. Compare per-layer counts where available, world and layer bounds, mask overlap, coverage, linear Rec.709 energy and centroid, and union-mask sRGB channel errors. Bounds use a symmetric 1 mm floor; display masks use max channel above 3/255. Empty/empty IoU is undefined, not a perfect match. Thresholds in `gate_visual_align.py` apply to individual samples, not just averages. Only the deterministic controls support isolated linear-gain trials; no trial replaces the baseline or approves itself.
- **L4** checks a 16-draw target budget and an independent pack load. Native cases measure 300 ticks, a 128-slot allocation limit and imported texture and particle-system counts. Controls use the full overlap peak (128 live events maximum) and a second Godot `GPUParticles3D` path fed by a pose texture, not display pixels. That path must reproduce submitted poses and remain within one display-channel step of MultiMesh. No result here is a frame-time benchmark.
- **L5** copies the case into a Unicode directory, resolves resources and GUIDs, and scans the full tree including hidden files and image provenance. A clean packaging scan alone does not demonstrate relocation, remote execution or rights clearance.

## Evidence lifecycle

`preview/` stores historical Godot material. Its archived report describes an earlier tree. `evidence/report.json` starts with `scope = awaiting_native_verification`. A fresh run uses isolated directories; old raw files are not substituted for a missing engine. Consult the latest run status, not the mere presence of a PNG. The controller writes `comparison.png` only for a healthy pair and updates `provenance.json` for admitted images. Use `--case all` after shared changes. A failed preflight can leave previous reports on disk.

The controller is single-writer. It binds each report except its own digest, all five gate receipts, capture repetitions, scan mode, private policy bytes and the input inventory into the evidence identity. The four active case reports, review index and aggregate scan receipt are scanned but excluded from the inventory hash to avoid recursion. A single-case run invalidates other active decisions if their shared inputs change. Public scan reports disclose counts and categories only.

`verifier.review` requires a current run, the same external policy, a public alias and the exact inspected version. It rechecks project regeneration, relocation, capture metrics and the export receipt, then scans a disposable tree containing the proposed decision. It does not perform another export or authenticate the reviewer. Hashes do not protect against a writer replacing all records. Keep authoritative originals separate.

`playable` is based on Godot health. A playable result can remain `approximate` due to a known conversion loss or absent alignment. `visual_accepted` requires an explicit human decision on the same version with valid input and delivery checks. `native_verified` requires playback, complete contracts, a valid window and L1–L3; later delivery failures do not erase that comparison. `eligible_for_release_review` also requires current visual acceptance, no approximation, L4/L5 and a private scan. It does not authorize publishing.
