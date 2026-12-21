extends Node3D
## Deterministic billboard profile. Physics time is explicit and can be scrubbed.

const LIGHT = preload("res://light.gdshader")
const PROCESS = preload("res://particle_process.tres")
var use_particles := false
var state_maps := {}
var state_textures := {}
const PATTERNS = ["flame", "halo", "ember", "star", "ring", "orbit", "sigil", "spark"]
const TIMES = [100, 300, 600, 1000, 1600, 2800, 5000]
var recipe: Dictionary
var groups := {}
var clock := 0.0
var capturing := false
var ramp: Texture2D

func v3(x: Array) -> Vector3:
    return Vector3(x[0], x[1], x[2])

func sample_curve(keys: Array, u: float) -> float:
    for i in range(1, keys.size()):
        if u <= keys[i].t:
            var a: Dictionary = keys[i-1]
            var b: Dictionary = keys[i]
            return lerpf(a.v, b.v, (u-a.t)/(b.t-a.t))
    return keys.back().v

func particle_visibility_aabb() -> AABB:
    var lower := Vector3(INF, INF, INF)
    var upper := Vector3(-INF, -INF, -INF)
    for p in recipe.particles:
        var life := float(p.life)
        var size_scale: float = 1.0
        for key in p.size:
            size_scale = maxf(size_scale, abs(float(key.v)))
        var half_width: float = abs(float(p.width)) * size_scale * 0.5
        var half_height: float = abs(float(p.height)) * size_scale * 0.5
        var pivot_x: float = abs(float(p.pivot[0])) * abs(float(p.width)) * size_scale
        var pivot_y: float = abs(float(p.pivot[1])) * abs(float(p.height)) * size_scale
        var pivot_z: float = abs(float(p.pivot[2]))
        var radius: float = Vector3(half_width + pivot_x, half_height + pivot_y, pivot_z).length()
        var velocity: Vector3 = v3(p.velocity)
        var gravity: Vector3 = v3(p.gravity)
        var ages: Array[float] = [0.0, life]
        for axis in 3:
            if not is_zero_approx(gravity[axis]):
                var apex: float = -velocity[axis] / gravity[axis]
                if apex > 0.0 and apex < life:
                    ages.append(apex)
        for age in ages:
            var point: Vector3 = v3(p.position) + age * velocity + 0.5 * age * age * gravity
            lower = lower.min(point - Vector3.ONE * radius)
            upper = upper.max(point + Vector3.ONE * radius)
    if lower.x == INF:
        return AABB(Vector3(-1,-1,-1), Vector3(2,2,2))
    return AABB(lower - Vector3.ONE * 0.01, upper - lower + Vector3.ONE * 0.02)

func _ready() -> void:
    recipe = JSON.parse_string(FileAccess.get_file_as_string("res://particles.json"))
    ramp = load("res://texture.png") as Texture2D
    if not ramp or ramp.get_width() != 32 or ramp.get_height() != 32:
        push_error("Texture import failed")
        get_tree().quit(2)
        return
    var camera := Camera3D.new()
    camera.projection = Camera3D.PROJECTION_ORTHOGONAL
    camera.size = recipe.camera.ortho_height_m
    add_child(camera)
    camera.look_at_from_position(v3(recipe.camera.position_m), v3(recipe.camera.target_m), v3(recipe.camera.up))
    camera.current = true
    var env := Environment.new()
    env.background_mode = Environment.BG_COLOR
    env.background_color = Color.BLACK
    env.tonemap_mode = Environment.TONE_MAPPER_LINEAR
    camera.environment = env
    var quad := QuadMesh.new()
    quad.size = Vector2.ONE
    var args := OS.get_cmdline_user_args()
    use_particles = "--particle-probe" in args
    var capacities := {}
    for p in recipe.particles:
        capacities[p.layer] = capacities.get(p.layer, 0) + 1
    for particle in recipe.particles:
        if groups.has(particle.layer):
            continue
        var node: GeometryInstance3D
        if use_particles:
            var emitter := GPUParticles3D.new()
            emitter.emitting = false
            emitter.amount = capacities[particle.layer]
            emitter.lifetime = 60.0
            emitter.explosiveness = 1.0
            emitter.fixed_fps = 0
            emitter.local_coords = true
            emitter.visibility_aabb = particle_visibility_aabb()
            emitter.draw_pass_1 = quad
            var pixels := Image.create(4,emitter.amount,false,Image.FORMAT_RGBAF)
            pixels.fill(Color(0,0,0,0))
            var state := ImageTexture.create_from_image(pixels)
            var process_material := PROCESS.duplicate() as ShaderMaterial
            process_material.set_shader_parameter("state_map",state)
            emitter.process_material = process_material
            state_maps[particle.layer] = pixels
            state_textures[particle.layer] = state
            emitter.emitting = true
            node = emitter
        else:
            var instance := MultiMeshInstance3D.new()
            var batch := MultiMesh.new()
            batch.transform_format = MultiMesh.TRANSFORM_3D
            batch.use_custom_data = true
            batch.mesh = quad
            batch.instance_count = capacities[particle.layer]
            batch.visible_instance_count = 0
            instance.multimesh = batch
            node = instance
        node.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
        var material := ShaderMaterial.new()
        material.shader = LIGHT
        material.set_shader_parameter("tint",Vector4(particle.color[0],particle.color[1],particle.color[2],1))
        material.set_shader_parameter("pattern", float(PATTERNS.find(particle.pattern)))
        material.set_shader_parameter("ramp_tex", ramp)
        node.material_override = material
        add_child(node)
        groups[particle.layer] = node
    if "--capture" in args:
        capturing = true
        capture.call_deferred(args[args.find("--capture")+1])
    elif "--smoke" in args:
        capturing = true
        var record := seek(0.6)
        print("TEXTURE_OK ", ramp.get_class(), " ", ramp.get_width(), " LIVE ", record.count)
        get_tree().quit(0 if record.count > 0 and ramp is CompressedTexture2D else 3)

func _process(delta: float) -> void:
    if not capturing:
        clock = fmod(clock+delta, 2.72)
        seek(clock)

func bounds(points: Array) -> Variant:
    if points.is_empty():
        return null
    var b := AABB(points[0], Vector3.ZERO)
    for point in points:
        b = b.expand(point)
    return [b.position.x, b.position.y, b.position.z, b.end.x, b.end.y, b.end.z]

func seek(seconds: float) -> Dictionary:
    var points := []
    var layers := {}
    var live := 0
    var slots := {}
    for key in groups:
        slots[key] = 0
        if use_particles:
            state_maps[key].fill(Color(0,0,0,0))
        groups[key].material_override.set_shader_parameter("seconds",seconds)
    for p in recipe.particles:
        var dt := seconds-float(p.start)
        if dt < 0 or dt >= p.life:
            continue
        live += 1
        var age := dt/float(p.life)
        var k := sample_curve(p.size, age)
        var basis3 := Basis(Vector3.BACK, p.angle+p.spin*dt) * Basis.from_scale(Vector3(k*p.width,k*p.height,1))
        var xyz := v3(p.position)+dt*v3(p.velocity)+0.5*dt*dt*v3(p.gravity)
        var model := Transform3D(basis3, xyz + basis3*v3(p.pivot))
        var slot: int = slots[p.layer]
        var style := Color(age,p.phase,sample_curve(p.opacity,age),1.0)
        if use_particles:
            var img: Image = state_maps[p.layer]
            var o := model.origin
            img.set_pixel(0,slot,Color(basis3.x.x,basis3.x.y,basis3.x.z,0))
            img.set_pixel(1,slot,Color(basis3.y.x,basis3.y.y,basis3.y.z,0))
            img.set_pixel(2,slot,Color(o.x,o.y,o.z,1))
            img.set_pixel(3,slot,style)
        else:
            var batch: MultiMesh = groups[p.layer].multimesh
            batch.set_instance_transform(slot,model)
            batch.set_instance_custom_data(slot,style)
        slots[p.layer] = slot+1
        if not layers.has(p.layer):
            layers[p.layer] = []
        for x in [-.5,.5]:
            for y in [-.5,.5]:
                var corner: Vector3 = global_transform * model * Vector3(x,y,0)
                layers[p.layer].append(corner)
                points.append(corner)
    for key in groups:
        if use_particles:
            state_textures[key].update(state_maps[key])
        else:
            groups[key].multimesh.visible_instance_count = slots[key]
        groups[key].visible = slots[key] > 0
    for key in layers:
        layers[key] = bounds(layers[key])
    return {"count":live,"aabb":bounds(points),"layers":layers}

func capture(output: String) -> void:
    var frames := []
    for ms in TIMES:
        if ms > recipe.window_s * 1000.0:
            push_error("Outside simulated window")
            get_tree().quit(4)
            return
        var frame := seek(ms * .001)
        frame.ms = ms
        for settle in 4:
            await RenderingServer.frame_post_draw
        frame.draw_calls = get_viewport().get_render_info(Viewport.RENDER_INFO_TYPE_VISIBLE, Viewport.RENDER_INFO_DRAW_CALLS_IN_FRAME)
        var image := get_viewport().get_texture().get_image()
        if image.get_width() != recipe.camera.pixels or image.get_height() != recipe.camera.pixels or image.save_png(output.path_join(str(ms)+".png")) != OK:
            push_error("Invalid capture")
            get_tree().quit(5)
            return
        frames.append(frame)
    var info := {"engine":"godot", "version":Engine.get_version_info().string,
        "backend":RenderingServer.get_current_rendering_method(), "seed":recipe.seed,
        "camera":recipe.camera,"window_s":recipe.window_s,"frames":frames,
        "geometry":"GPUParticles3D" if use_particles else "MultiMeshInstance3D",
        "texture_type":ramp.get_class(),"texture_size":ramp.get_width()}
    var file := FileAccess.open(output.path_join("capture.json"),FileAccess.WRITE)
    file.store_string(JSON.stringify(info,"  "))
    file.close()
    get_tree().quit()
