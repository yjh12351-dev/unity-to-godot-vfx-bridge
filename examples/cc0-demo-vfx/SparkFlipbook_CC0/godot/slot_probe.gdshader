shader_type spatial;
// Instrumentation for a second viewport only. Each active GPU slot writes four
// texels encoding its canonical center. Shipped particle materials are untouched.
render_mode unshaded, cull_disabled, depth_draw_never, depth_test_disabled, fog_disabled;
uniform int slot_offset = 0;
varying flat vec3 world_center;
varying flat float live;
void vertex() {
    int slot = slot_offset + INSTANCE_ID;
    vec2 tile = vec2(float(slot % 128) * 4.0, float(slot / 128));
    POSITION = vec4((tile + UV * vec2(4.0, 1.0)) / 256.0 - 1.0, 0.5, 1.0);
    world_center = MODEL_MATRIX[3].xyz;
    live = (length(MODEL_MATRIX[0].xyz) > 0.00000001 && !any(isnan(world_center)) && !any(isinf(world_center))) ? 1.0 : 0.0;
}
void fragment() {
    int shift = (int(FRAGCOORD.x) % 4) * 6;
    ivec3 packed = ivec3(round((clamp(world_center, vec3(-128.0), vec3(127.99998)) + 128.0) * 65536.0));
    vec3 code = vec3((packed >> ivec3(shift)) & ivec3(63));
    vec3 srgb = (code * 4.0 + 2.0) / 255.0;
    vec3 linear = mix(srgb / 12.92, pow((srgb + 0.055) / 1.055, vec3(2.4)), greaterThan(srgb, vec3(0.04045)));
    ALBEDO = live > 0.5 ? linear : vec3(0.0);
}
