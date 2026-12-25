extends Node
## Decoupled companion cue broadcaster for VFX-IR v1.1 scenes.
## Emits timeline cues via signal and the "vfx_post_process_listeners" group
## without coupling to any camera, viewport, or environment node.

signal vfx_cue_triggered(cue_id: String, cue_kind: String, world_position: Vector3, strength: float, params: Dictionary)

@export var cues: Array = []
@export var autoplay: bool = true
@export var loop: bool = false
@export var cycle_seconds: float = 0.0

var elapsed: float = 0.0
var _fired_instant: Dictionary = {}

func _ready() -> void:
    set_process(autoplay and not cues.is_empty())
    if autoplay and not cues.is_empty():
        start_cues()

func start_cues() -> void:
    elapsed = 0.0
    _fired_instant.clear()
    set_process(not cues.is_empty())
    if not cues.is_empty():
        _evaluate_cues(0.0)

func _world_position() -> Vector3:
    var parent := get_parent()
    if parent is Node3D:
        return parent.global_position if parent.is_inside_tree() else parent.position
    return Vector3.ZERO

func _sample_envelope(envelope: Array, u: float) -> float:
    if envelope.size() < 2:
        return 1.0
    var clamped := clampf(u, 0.0, 1.0)
    for i in range(envelope.size() - 1):
        var a: Array = envelope[i]
        var b: Array = envelope[i + 1]
        var t0 := float(a[0])
        var t1 := float(b[0])
        if clamped <= t1 or i == envelope.size() - 2:
            var span := maxf(t1 - t0, 0.000001)
            return lerpf(float(a[1]), float(b[1]), clampf((clamped - t0) / span, 0.0, 1.0))
    return float(envelope[envelope.size() - 1][1])

func _emit_cue(cue_id: String, cue_kind: String, pos: Vector3, strength: float, params: Dictionary) -> void:
    vfx_cue_triggered.emit(cue_id, cue_kind, pos, strength, params)
    if is_inside_tree():
        var tree := get_tree()
        if tree != null:
            tree.call_group("vfx_post_process_listeners", "on_vfx_cue", cue_id, cue_kind, pos, strength, params)

func _evaluate_cues(t: float) -> bool:
    var pos := _world_position()
    var any_pending := false
    for cue_variant in cues:
        if not (cue_variant is Dictionary):
            continue
        var cue: Dictionary = cue_variant
        var cue_id := str(cue.get("id", ""))
        var cue_kind := str(cue.get("kind", ""))
        var start_s := float(cue.get("time_s", 0.0))
        var duration_s := float(cue.get("duration_s", 0.0))
        var end_s := start_s + duration_s
        var params: Dictionary = cue.get("params", {}) if cue.get("params") is Dictionary else {}
        if duration_s <= 0.0:
            if t < start_s:
                any_pending = true
            elif not _fired_instant.has(cue_id):
                _fired_instant[cue_id] = true
                var strength := 1.0
                if cue.has("envelope") and cue["envelope"] is Array:
                    strength = _sample_envelope(cue["envelope"], 0.0)
                _emit_cue(cue_id, cue_kind, pos, strength, params)
        else:
            if t < end_s + 0.000001:
                any_pending = true
            if t >= start_s - 0.000001 and t <= end_s + 0.000001:
                var u := clampf((t - start_s) / duration_s, 0.0, 1.0)
                var strength := 1.0
                if cue.has("envelope") and cue["envelope"] is Array:
                    strength = _sample_envelope(cue["envelope"], u)
                _emit_cue(cue_id, cue_kind, pos, strength, params)
    return any_pending

func _process(delta: float) -> void:
    elapsed += delta
    var any_pending := _evaluate_cues(elapsed)
    if loop and cycle_seconds > 0.0 and elapsed >= cycle_seconds:
        elapsed = fmod(elapsed, cycle_seconds)
        _fired_instant.clear()
        return
    if not loop and not any_pending:
        set_process(false)
