# Verification Policy & Compliance Reference

This document holds the full multi-engine verification gates, review semantics, workspace hygiene rules, and sanitization policy for **VFX-IR Bridge**.

## Verification Gates (L1–L5)

Running the full authored benchmark suite:

```sh
python -B -m unittest discover -s tests -q
python -B -m scripts.check_examples
python -B -m vfx_ir_bridge verify --case all --timeout 300
python -B scripts/sanitize_check.py
```

The command `python -B -m vfx_ir_bridge verify --case all --timeout 300` is equivalent to `python -B -m verifier.run_all --case all --refine 0`. It runs serially (use one writer only), applies the timeout per child process, and refreshes `evidence/`, `provenance.json`, `sanitize-report.json`, and `review-index.json`.

- **Exit codes:** `0` = all measured gates passed, `1` = at least one measured gate failed, `2` = blocked prerequisites or invalid arguments. If preflight stops, older reports are never treated as new results.
- **L1 (IR & Reproducibility):** Schema validity, zero unresolved runtime contracts, and deterministic project regeneration (`scripts.check_examples`).
- **L2 (Render Health & Determinism):** Two independent runs per engine on a real GPU desktop (never `-nographics`), sampled at `100, 300, 600, 1000, 1600, 2800, 5000 ms` with fixed seed `5237`. Verifies `repeat_verified=true`, `shader_errors=0`, Unity `self_check_lit >= 50`, zero magenta fallback pixels, and clean empty tail frames at `2800 ms` and `5000 ms`.
- **L3 (Cross-Engine Visual Alignment):** Runs only when both Unity and Godot pass L2. Compares per-frame and per-layer geometry, particle counts, mask IoU, coverage, energy, color, and normalized centroid against frozen thresholds.
- **L4 (Godot Budget & Cold PCK Export):** Validates particle slot capacity, draw-call budget, texture import (`ctex_files`), and independent cold loading of an exported `.pck`. Budget pass indicates compliance with static/sampled slot and draw limits, not host framerate guarantees.
- **L5 (Portability & Sanitization):** Non-ASCII path relocation, resource closure, image provenance verification (`provenance.json`), and full-tree text/image sanitization.

## Measurement Environment & URP Baseline

- **Clean working copy:** Always run editor captures from a clean writable copy without `.godot/`, `Library/`, `.venv/`, or scratch logs inside the source tree. Keep `UNITY_WORK_ROOT`, temporary folders, and conversion outputs outside the repository root.
- **Editor configuration:**
  - `GODOT_BIN`: Godot **4.7.2** Forward+ executable with matching desktop export templates.
  - `UNITY_EDITOR`: Licensed **Unity 2022.3** Editor executable (not Hub).
  - `UNITY_WORK_ROOT`: External scratch directory for disposable Unity projects and logs.
- **URP package policy:** Authored manifests target **URP 14.0.11**. To test another supported 14.x package (such as `14.2.0-t1` on Tuanjie `2022.3.62t19`), set `VFX_URP_VERSION` explicitly so only disposable staging projects override the package version. Receipts record the actual resolved `urp_version`; compatibility results apply only to the tested editor/URP combination.
- **Inspecting editable examples:** Never open Unity or Godot editors directly inside an unpacked candidate tree. Generate external editable copies with:

```sh
python -B -m scripts.check_examples --new-root ../bridge-preview
```

Open a copy of `godot/project.godot` and press Play, or open a trusted Unity copy, restore packages, and run **Bridge → Instantiate preview and camera**.

## Review Flags & Decision Separation

`examples/cc0-demo-vfx/review-index.json` tracks technical readiness and human review independently:

- **`playable`**: Scene loads and runs in Godot.
- **`approximate`**: Conversion relies on documented IR approximations (such as sphere velocity sampling or sRGB gradient interpolation).
- **`native_verified`**: L1–L3 and playback evidence passed on fresh dual-engine captures; does not imply delivery or legal clearance.
- **`visual_accepted`**: Recorded explicitly via `python -B -m verifier.review --help` only by a human reviewer who inspected the version-bound evidence.
- **`eligible_for_release_review`**: Requires current visual acceptance, non-approximate evidence, L4/L5 pass, and a matching external private-terms scan. Neither flag authorizes publication by itself.

## Sanitization & Private Rules

- Public scanning (`python -B scripts/sanitize_check.py`) checks for credentials, absolute paths, unexpected binary/asset files, PNG integrity, and `provenance.json` closure across the entire tree.
- For internal pre-release audits against an external UTF-8 term list, set `VFX_PRIVATE_TERMS` or pass `--private-terms <external-file>` outside the repository. Never commit private term lists, private paths, editor licenses, or third-party assets.
- A standalone packaging scan (`examples/cc0-demo-vfx/sanitize-report.json`) is not a substitute for an in-run L5 gate.
- Converted outputs do not grant redistribution rights to user-supplied source textures or artwork; review source asset licenses separately.
