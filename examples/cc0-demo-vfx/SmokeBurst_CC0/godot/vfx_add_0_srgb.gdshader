// CC0-1.0. The exporter specializes blend, depth and texture encoding.
shader_type spatial;
render_mode unshaded, cull_disabled, fog_disabled, shadows_disabled, blend_add, depth_draw_never;

uniform sampler2D main_texture : source_color, hint_default_white, filter_linear, repeat_enable;
uniform vec2 uv_scale = vec2(1.0);
uniform vec2 uv_offset = vec2(0.0);
uniform vec2 uv_scroll = vec2(0.0);
uniform vec2 atlas = vec2(1.0);
uniform float cycles = 1.0;
uniform float start_frame = 0.0;
uniform float dissolve : hint_range(0.0, 1.0) = 0.0;
uniform bool texture_premultiplied = false;
uniform bool src_alpha = true;
uniform int alignment : hint_enum("Mesh/Local", "View", "Velocity", "Vertical", "Horizontal", "World", "Facing") = 1;
uniform vec3 pivot = vec3(0.0);
uniform vec3 mesh_size = vec3(1.0);
uniform float lifetime = 1.0;
uniform float intensity = 1.0;
uniform float straight_white_alpha = 0.0;
uniform float fresnel_power = 0.0;
uniform float fresnel_intensity = 1.0;
uniform float fresnel_invert = 0.0;
varying flat float frame_phase;
varying flat float seconds;

vec3 safe_unit(vec3 v, vec3 fallback) {
    float d = dot(v, v);
    return d > 1e-10 ? v * inversesqrt(d) : fallback;
}

void vertex() {
    frame_phase = INSTANCE_CUSTOM.z;
    seconds = INSTANCE_CUSTOM.y * lifetime;
    VERTEX = (VERTEX + pivot) * mesh_size;
    if (alignment != 0) {
        vec3 scale = vec3(length(MODEL_MATRIX[0].xyz), length(MODEL_MATRIX[1].xyz), length(MODEL_MATRIX[2].xyz));
        vec3 x = INV_VIEW_MATRIX[0].xyz;
        vec3 y = INV_VIEW_MATRIX[1].xyz;
        vec3 z = INV_VIEW_MATRIX[2].xyz;
        if (alignment == 2) {
            vec3 v = MODEL_MATRIX[1].xyz;
            y = safe_unit(v - z * dot(z, v), y);
            x = cross(y, z);
        } else if (alignment == 3 || alignment == 6) {
            if (alignment == 6) {
                z = safe_unit(INV_VIEW_MATRIX[3].xyz - MODEL_MATRIX[3].xyz, z);
            } else {
                y = vec3(0.0, 1.0, 0.0);
            }
            x = safe_unit(cross(y, z), x);
            z = safe_unit(cross(x, y), z);
            y = cross(z, x);
        } else if (alignment == 4 || alignment == 5) {
            x = vec3(1.0, 0.0, 0.0);
            y = alignment == 4 ? vec3(0.0, 0.0, -1.0) : vec3(0.0, 1.0, 0.0);
            z = cross(x, y);
        }
        float a = INSTANCE_CUSTOM.x;
        vec3 right = x * cos(a) + y * sin(a);
        vec3 up = y * cos(a) - x * sin(a);
        MODELVIEW_MATRIX = VIEW_MATRIX * mat4(vec4(right * scale.x, 0.0), vec4(up * scale.y, 0.0), vec4(z * scale.z, 0.0), MODEL_MATRIX[3]);
    }
}

void fragment() {
    vec2 uv = vec2(UV.x, 1.0 - UV.y) * uv_scale + uv_offset + uv_scroll * seconds;
    uv.y = 1.0 - uv.y;
    float frames = atlas.x * atlas.y;
    if (frames > 1.0) {
        float tile = floor(fract(start_frame + cycles * frame_phase) * frames);
        vec2 cell = vec2(mod(tile, atlas.x), floor(tile / atlas.x));
        vec2 pad = min(vec2(0.5), 0.5 * atlas / vec2(textureSize(main_texture, 0)));
        uv = (cell + clamp(fract(uv), pad, vec2(1.0) - pad)) / atlas;
    }
    vec4 tex = texture(main_texture, uv);
    if (dissolve > 0.0 && tex.a <= dissolve) {
        discard;
    }
    vec3 rgb = tex.rgb * COLOR.rgb;
    if (texture_premultiplied) {
        rgb /= max(tex.a, 0.00001);
    }
    rgb *= intensity;
    float tex_luma = dot(tex.rgb, vec3(0.299, 0.587, 0.114));
    float base_alpha = mix(tex.a, tex_luma * tex.a, clamp(straight_white_alpha, 0.0, 1.0));
    float opacity = base_alpha * COLOR.a;
    if (fresnel_power > 0.001) {
        vec3 n_view = safe_unit(NORMAL, vec3(0.0, 0.0, 1.0));
        float ndotv = clamp(abs(dot(n_view, VIEW)), 0.0, 1.0);
        float rim = pow(max(1.0 - ndotv, 0.0001), fresnel_power);
        rim = mix(rim, 1.0 - rim, clamp(fresnel_invert, 0.0, 1.0));
        opacity *= clamp(rim * fresnel_intensity, 0.0, 1.0);
    }
    if (!src_alpha) {
        rgb *= opacity;
    }
    ALBEDO = rgb;
    EMISSION = rgb;
    ALPHA = src_alpha ? opacity : 1.0;
}
