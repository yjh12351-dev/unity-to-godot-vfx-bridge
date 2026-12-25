# Host Integration Contracts (VFX-IR v1.1)

This document defines the decoupled integration boundary between standalone Godot 4 VFX scenes emitted by `unity-to-godot-vfx-bridge` and a host game project (camera post-processing, hitstop, audio, and runtime particle colliders).

## 1. Scene Isolation Rule

Every emitted VFX `.tscn` scene is strictly self-contained and host-agnostic:

- Standalone effect scenes **never** instantiate or reference `Camera3D`, `CanvasLayer`, or `WorldEnvironment`.
- Effects may be instantiated directly in 3D gameplay scenes, isolated pure-black preview stages, or 2.5D card-baking viewports without modifying host rendering stacks.
- When no host listener or collider is present, emitted cues and optional collision settings execute **silently with zero runtime errors**.

---

## 2. Companion Cue Contract (`companion_events` & `CompanionCueEmitter`)

### 2.1 IR Schema (`companion_events`)

Top-level `companion_events` is an optional array of timeline cue objects in `core/ir_schema.json`:

```json
{
  "companion_events": [
    {
      "id": "impact_chroma_pulse",
      "kind": "camera_chromatic_impulse",
      "time_s": 0.1,
      "duration_s": 0.35,
      "envelope": [[0.0, 0.0], [0.25, 1.0], [1.0, 0.0]],
      "params": {
        "strength": 0.35,
        "falloff": "smooth",
        "channels": [1.0, 0.45, 0.15]
      }
    }
  ]
}
```

| Field | Type | Required | Description |
| :--- | :--- | :--- | :--- |
| `id` | `id` string | Yes | Unique cue identifier within the effect. |
| `kind` | string (`1..120`) | Yes | Semantic cue type consumed by the host adapter. |
| `time_s` | number (`>= 0`) | Yes | Start time relative to effect playback (`<= window_s`). |
| `duration_s` | number (`>= 0`) | Yes | Active window duration (`0` fires once at `time_s`). |
| `envelope` | `[[t, val], ...]` | No | Piecewise-linear normalized curve over `t in [0, 1]` (defaults to `1.0`). |
| `params` | flat object | No | Flat numbers, strings, booleans, or flat arrays of those primitives. |

### 2.2 Runtime Signal & Group Broadcast (`adapters/godot4/vfx_cue_emitter.gd`)

When `companion_events` is non-empty, `native_emitter.py` attaches a lightweight child `Node` named `CompanionCueEmitter` under the `Effect` root (never overwriting the root node or conflicting with `emission_schedule.gd`).

- **Direct signal**:
  ```gdscript
  signal vfx_cue_triggered(
      cue_id: String,
      cue_kind: String,
      world_position: Vector3,
      strength: float,
      params: Dictionary
  )
  ```
- **Scene-wide group broadcast**:
  During `[time_s, time_s + duration_s]`, `CompanionCueEmitter` evaluates `envelope` into `strength` and invokes:
  ```gdscript
  get_tree().call_group(
      "vfx_post_process_listeners",
      "on_vfx_cue",
      cue_id,
      cue_kind,
      world_position,
      strength,
      params
  )
  ```
  If no node belongs to `"vfx_post_process_listeners"`, `SceneTree.call_group` is a silent no-op.

### 2.3 Standard Cue Payloads

| `cue_kind` | Recommended `params` Keys | Intended Host Behavior |
| :--- | :--- | :--- |
| `camera_chromatic_impulse` | `strength` (float), `channels` (`[r, g, b]`), `falloff` (string) | Pulse screen-space chromatic aberration / radial blur scaled by `strength`. |
| `camera_shake` | `amplitude_m` (float), `frequency_hz` (float), `radius_m` (float) | Distance-attenuated trauma shake from `world_position`. |
| `hitstop_cue` | `time_scale` (float), `hold_s` (float) | Brief combat time-dilation window on impact frames. |

### 2.4 Reusable Godot 4 Host Adapter Example

Attach this lightweight adapter to your host camera or post-process controller:

```gdscript
extends Node
## Host-side listener for decoupled VFX-IR v1.1 companion cues.

@export var post_process_material: ShaderMaterial
@export var camera: Camera3D
var _chroma_peak := 0.0

func _ready() -> void:
    add_to_group("vfx_post_process_listeners")

func on_vfx_cue(_id: String, kind: String, world_pos: Vector3, strength: float, params: Dictionary) -> void:
    match kind:
        "camera_chromatic_impulse":
            var gain := float(params.get("strength", 1.0)) * strength
            _chroma_peak = maxf(_chroma_peak, gain)
        "camera_shake":
            if camera and camera.has_method("add_trauma"):
                var dist := camera.global_position.distance_to(world_pos)
                var falloff := clampf(1.0 - dist / maxf(float(params.get("radius_m", 12.0)), 0.01), 0.0, 1.0)
                camera.add_trauma(float(params.get("amplitude_m", 0.2)) * strength * falloff)

func _process(delta: float) -> void:
    if post_process_material:
        post_process_material.set_shader_parameter("chromatic_strength", _chroma_peak)
    _chroma_peak = move_toward(_chroma_peak, 0.0, delta * 4.0)
```

---

## 3. Optional Host Collision Contract (`collision` & `preview_only`)

Particle layers with `layer.collision` compile natively into Godot `ParticleProcessMaterial` collision settings:

- `collision.mode`: `"rigid"` (`collision_mode = 1`) or `"hide_on_contact"` (`collision_mode = 2`).
- `collision.bounce`, `collision.friction`, `collision.use_scale`, and optional `collision.base_size_m` map directly to `collision_bounce`, `collision_friction`, `collision_use_scale`, and `collision_base_size`.
- `collision.spawn_clearance_m` (default `0.04` m, max `0.20` m) is added **only** to `ParticleProcessMaterial.emission_shape_offset.y` so particles clear a `y = 0` floor collider without mutating `GPUParticles3D.position`.
- `_visibility_aabb` automatically expands to cover gravity and rigid bounce trajectories.

### Declaring the Optional Host Collider

Effects that expect a runtime floor or arena surface should declare an optional contract in `runtime_contracts`:

```json
{
  "id": "host_floor_collider",
  "layer": "BounceSparks",
  "kind": "collider",
  "status": "unverified",
  "on_missing": "preview_only",
  "detail": "Host scene provides a GPUParticlesCollision3D surface for runtime bounce."
}
```

- Because `on_missing` is `"preview_only"`, `core/validation.py` (`blocking_contracts`) and `vfx_ir_bridge/converter.py` **do not block** standalone scene emission or preview inspection.
- In a gameplay scene, the host provides one or more `GPUParticlesCollision3D` nodes (such as `GPUParticlesCollisionBox3D` or `GPUParticlesCollisionHeightField3D`) aligned with the arena floor and matching the particle node's `collision_mask`.
- Without a host `GPUParticlesCollision3D`, the particles simulate cleanly under gravity with zero errors.
