extends GPUParticles3D
## Only attached for timed starts and schedules outside the native emission cycle.
@export var delay_seconds := 0.0
@export var cycle_seconds := 1.0
@export var repeat_cycle := false
@export var burst_times: PackedFloat32Array
@export var burst_counts: PackedInt32Array
@export var rate := 0.0
@export var autoplay := true
var elapsed := 0.0
var burst := 0
var issued := 0

func _ready() -> void:
    set_process(autoplay)
    if autoplay:
        start_schedule()

func start_schedule() -> void:
    elapsed = -delay_seconds
    burst = 0
    issued = 0
    set_process(true)
    _process(0.0)

func _process(delta: float) -> void:
    elapsed += delta * speed_scale
    if elapsed < 0.0:
        return
    if burst_times.is_empty() and rate <= 0.0:
        restart(true)
        set_process(false)
        return
    # A zero flags mask lets ParticleProcessMaterial initialize all attributes.
    var due := mini(roundi(rate * cycle_seconds), floori(rate * minf(elapsed, cycle_seconds)))
    var births := due - issued
    issued = due
    while burst < burst_times.size() and burst_times[burst] <= elapsed + 0.000001:
        births += burst_counts[burst]
        burst += 1
    for i in mini(amount, births):
        emit_particle(Transform3D.IDENTITY, Vector3.ZERO, Color.WHITE, Color.BLACK, 0)
    if elapsed + 0.000001 >= cycle_seconds:
        if repeat_cycle:
            elapsed = fmod(maxf(0.0, elapsed - cycle_seconds), cycle_seconds)
            burst = 0
            issued = 0
        else:
            set_process(false)
