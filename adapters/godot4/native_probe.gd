extends Node3D
## Disposable preview host only. The editable scene has neither this camera nor the diagnostic pass.
const TIMES := [100, 300, 600, 1000, 1600, 2800, 5000]
const SLOT_SHADER = preload("res://slot_probe.gdshader")
const FPS := 60
var effect: Node3D
var ir: Dictionary
var bindings: Dictionary
var debug_view: SubViewport
var slots := {}
var instances := []
var materials := []
var total_slots := 0
var camera: Camera3D

func _exit_tree() -> void:
    for rid in instances:
        RenderingServer.free_rid(rid)
    instances.clear()

func fail(message: String) -> void:
    push_error(message)
    get_tree().quit(3)

func setup_camera(target: Node) -> Camera3D:
    var cam := Camera3D.new()
    cam.projection = Camera3D.PROJECTION_ORTHOGONAL
    cam.size = ir.camera.ortho_height_m
    cam.environment = Environment.new()
    cam.environment.background_mode = Environment.BG_COLOR
    cam.environment.background_color = Color.BLACK
    cam.environment.tonemap_mode = Environment.TONE_MAPPER_LINEAR
    target.add_child(cam)
    var pos: Array = ir.camera.position_m
    var look: Array = ir.camera.target_m
    var up: Array = ir.camera.up
    cam.look_at_from_position(Vector3(pos[0],pos[1],pos[2]),Vector3(look[0],look[1],look[2]),Vector3(up[0],up[1],up[2]))
    cam.current = true
    return cam

func _ready() -> void:
    ir = JSON.parse_string(FileAccess.get_file_as_string("res://ir.json"))
    var report: Dictionary = JSON.parse_string(FileAccess.get_file_as_string("res://conversion_report.json"))
    bindings = report.nodes
    camera = setup_camera(self)
    effect = load("res://effect.tscn").instantiate()
    add_child(effect)
    var args := OS.get_cmdline_user_args()
    if "--smoke" in args:
        var textures := 0
        for asset in ir.resources:
            if asset.kind == "texture":
                var tex := load("res://" + str(asset.uri)) as Texture2D
                if not (tex is CompressedTexture2D) or tex.get_width() < 1 or tex.get_height() < 1:
                    fail("Missing imported texture")
                    return
                textures += 1
        for key in bindings:
            var node := effect.get_node(NodePath(bindings[key])) as GPUParticles3D
            if not node or not (node.process_material is ParticleProcessMaterial) or not node.draw_pass_1:
                fail("Invalid editable layer")
                return
        print("NATIVE_PACK_OK TEXTURES ", textures, " SYSTEMS ", bindings.size())
        get_tree().quit()
        return
    if "--capture" in args:
        if not add_probe():
            fail("Invalid diagnostic binding")
            return
        sample(args[args.find("--capture")+1])

func add_probe() -> bool:
    # Draw the same particle RIDs again with a diagnostic material in a separate
    # world. No scene edits, second simulation, CPU spawn forecast or visibility AABB.
    debug_view = SubViewport.new()
    debug_view.size = Vector2i(512,512)
    debug_view.own_world_3d = true
    debug_view.render_target_update_mode = SubViewport.UPDATE_ALWAYS
    add_child(debug_view)
    setup_camera(debug_view)
    for key in bindings:
        var gpu := effect.get_node(NodePath(bindings[key])) as GPUParticles3D
        if not gpu or not gpu.use_fixed_seed or gpu.draw_passes != 1 or not (gpu.draw_pass_1 is QuadMesh):
            return false
        slots[key] = [total_slots, gpu.amount]
        var material := ShaderMaterial.new()
        material.shader = SLOT_SHADER
        material.set_shader_parameter("slot_offset", total_slots)
        materials.append(material)
        var rid := RenderingServer.instance_create2(gpu.get_base(),debug_view.find_world_3d().scenario)
        RenderingServer.instance_set_transform(rid, gpu.global_transform)
        RenderingServer.instance_geometry_set_material_override(rid,material.get_rid())
        RenderingServer.instance_geometry_set_cast_shadows_setting(rid, RenderingServer.SHADOW_CASTING_SETTING_OFF)
        instances.append(rid)
        total_slots += gpu.amount
    return total_slots > 0 and total_slots <= 65536

func box(bounds: AABB) -> Array:
    return [bounds.position.x,bounds.position.y,bounds.position.z,bounds.end.x,bounds.end.y,bounds.end.z]

func read_slots() -> Dictionary:
    var image := debug_view.get_texture().get_image()
    var layers := {}
    var counts := {}
    var total := AABB()
    var count := 0
    for key in slots:
        var first: int = slots[key][0]
        var layer := AABB()
        var amount := 0
        for i in range(first, first + int(slots[key][1])):
            var x := (i % 128)*4
            var y := i >> 7
            var c := image.get_pixel(x,y)
            if c.r8 == 0 and c.g8 == 0 and c.b8 == 0:
                continue
            var p := Vector3i.ZERO
            for part in 4:
                c = image.get_pixel(x+part,y)
                p.x |= (c.r8 >> 2) << (part * 6)
                p.y |= (c.g8 >> 2) << (part * 6)
                p.z |= (c.b8 >> 2) << (part * 6)
            var center := Vector3(p)/65536.0 - Vector3.ONE*128.0
            if center.abs()[center.abs().max_axis_index()] >= 127.99:
                fail("Out-of-range particle center")
                return {}
            layer = layer.expand(center) if amount > 0 else AABB(center,Vector3.ZERO)
            total = total.expand(center) if count > 0 else AABB(center,Vector3.ZERO)
            amount += 1
            count += 1
        counts[key] = amount
        if amount > 0:
            layers[key] = box(layer)
    return {"count":count,"counts":counts,"aabb":box(total) if count else null,"layers":layers}

func sample(output: String) -> void:
    var frames := []
    var peak := 0
    var max_draws := 0
    for tick in range(1, 5*FPS+1):
        await RenderingServer.frame_post_draw
        var ms := roundi(tick*1000.0/FPS)
        var draws := get_viewport().get_render_info(Viewport.RENDER_INFO_TYPE_VISIBLE,Viewport.RENDER_INFO_DRAW_CALLS_IN_FRAME)
        max_draws = maxi(max_draws, draws)
        var frame := read_slots()
        if frame.is_empty():
            return
        peak = maxi(peak,frame.count)
        if ms not in TIMES:
            continue
        frame.ms = ms
        frame.draw_calls = draws
        var image := get_viewport().get_texture().get_image()
        if image.get_size() != Vector2i(512,512) or image.save_png(output.path_join(str(ms)+".png")) != OK:
            fail("Capture write error")
            return
        frames.append(frame)
    var info := {"engine":"godot","profile":"unity_shuriken","version":Engine.get_version_info().string,
        "backend":RenderingServer.get_current_rendering_method(),"geometry":"GPUParticles3D",
        "bounds_method":"particle_centers","counter_method":"gpu_slot_diagnostic","slot_capacity":total_slots,
        "tick_hz":FPS,"ticks":5*FPS,"tick_peak_live":peak,"tick_peak_draw_calls":max_draws,
        "seed":ir.seed,"camera":ir.camera,"window_s":ir.window_s,"frames":frames}
    var file := FileAccess.open(output.path_join("capture.json"),FileAccess.WRITE)
    file.store_string(JSON.stringify(info,"  "))
    file.close()
    get_tree().quit()
