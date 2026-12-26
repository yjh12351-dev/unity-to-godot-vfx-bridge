// Unified screen-space refraction shader for VFX-IR v1.1.
// Uniform vocabulary aligns with vfx_uberfxsg.gdshader with zero unused uniforms.
shader_type spatial;
render_mode unshaded, cull_disabled, fog_disabled, shadows_disabled, blend_mix, depth_draw_never;

uniform sampler2D screen_texture : hint_screen_texture, repeat_disable, filter_linear_mipmap;
uniform sampler2D depth_texture : hint_depth_texture, repeat_disable, filter_nearest;
uniform sampler2D main_texture : source_color, hint_default_white, filter_linear, repeat_enable;
uniform sampler2D detail_noise : hint_default_white, filter_linear, repeat_enable;
uniform sampler2D alpha_override_texture : source_color, hint_default_white, filter_linear, repeat_enable;
uniform sampler2D flow_texture : hint_default_white, filter_linear, repeat_enable;

uniform vec2 main_uv_tile = vec2(1.0);
uniform vec2 main_uv_offset = vec2(0.0);
uniform vec2 scroll_speed = vec2(0.0);
uniform vec2 detail_uv_tile = vec2(1.0);
uniform vec2 detail_uv_offset = vec2(0.0);
uniform vec2 detail_scroll_speed = vec2(0.0);
uniform vec2 alpha_override_uv_tile = vec2(1.0);
uniform vec2 alpha_override_uv_offset = vec2(0.0);
uniform vec2 alpha_override_scroll_speed = vec2(0.0);

uniform vec2 atlas = vec2(1.0);
uniform float cycles = 1.0;
uniform float start_frame = 0.0;
uniform float flipbook_enabled = 0.0;

uniform float detail_noise_enabled = 0.0;
uniform float alpha_override_enabled = 0.0;
uniform float flow_enabled = 0.0;
uniform float straight_white_alpha = 0.0;
uniform float alpha_override_channel = 3.0;
uniform float dissolve_channel = 0.0;
uniform float distortion_strength = 0.0;
uniform float distortion_chromatic = 0.35;
uniform float billboard_radial_feather = 0.0;

uniform float dissolve_amount = 0.0;
uniform float dissolve_softness = 0.08;
uniform float dissolve_dynamic = 0.0;
uniform float custom_data_dissolve = 0.0;
uniform float dissolve_fade_start = 0.0;
uniform float dissolve_fade_end = 1.0;
uniform float arc_sweep_enabled = 0.0;
uniform float arc_head_speed = 3.2;
uniform float arc_tail_start = 0.14;
uniform float arc_tail_speed = 1.15;
uniform float arc_softness = 0.14;

uniform int refract_mode : hint_enum("Radial", "Directional", "Flow", "Glitch", "Glass") = 0;
uniform float refract_strength : hint_range(0.0, 0.5) = 0.05;
uniform float rim_energy : hint_range(0.0, 10.0) = 0.3;
uniform float depth_reject_enabled = 1.0;

uniform float opacity = 1.0;
uniform float intensity = 1.0;
uniform float lifetime = 1.0;
uniform float life_progress = -1.0;
uniform float texture_premultiplied = 0.0;
uniform int alignment : hint_enum("Mesh/Local", "View", "Velocity", "Vertical", "Horizontal", "World", "Facing") = 1;
uniform vec3 pivot = vec3(0.0);
uniform vec3 mesh_size = vec3(1.0);

varying flat float particle_phase;
varying flat float particle_life;
varying flat float particle_custom;
varying flat float particle_seconds;

float vfx_safe_pow(float base_value, float exponent_value) {
    return pow(max(base_value, 0.0001), exponent_value);
}

float vfx_luma_mask(vec4 sample_rgba, float use_luma) {
    float luma = dot(sample_rgba.rgb, vec3(0.299, 0.587, 0.114));
    return mix(sample_rgba.a, luma * sample_rgba.a, clamp(use_luma, 0.0, 1.0));
}

float vfx_channel(vec4 value, float channel) {
    if (channel < 0.5) {
        return value.r;
    }
    if (channel < 1.5) {
        return value.g;
    }
    if (channel < 2.5) {
        return value.b;
    }
    return value.a;
}

vec3 vfx_safe_unit(vec3 value, vec3 fallback) {
    float length_squared = dot(value, value);
    return length_squared > 0.00000001 ? value * inversesqrt(length_squared) : fallback;
}

vec2 vfx_safe_unit2(vec2 value, vec2 fallback) {
    float length_squared = dot(value, value);
    return length_squared > 0.00000001 ? value * inversesqrt(length_squared) : fallback;
}

vec2 vfx_flipbook_uv(vec2 uv, float frame, vec2 grid) {
    float safe_columns = max(grid.x, 1.0);
    float safe_rows = max(grid.y, 1.0);
    vec2 cell = vec2(mod(frame, safe_columns), floor(frame / safe_columns));
    vec2 cell_uv = clamp(fract(uv), vec2(0.003), vec2(0.997));
    return (cell + cell_uv) / vec2(safe_columns, safe_rows);
}

void vertex() {
    particle_phase = INSTANCE_CUSTOM.z;
    particle_life = clamp(INSTANCE_CUSTOM.y, 0.0, 1.0);
    particle_custom = INSTANCE_CUSTOM.w;
    particle_seconds = particle_life * lifetime;

    VERTEX = (VERTEX + pivot) * mesh_size;
    if (alignment != 0) {
        vec3 scale = vec3(length(MODEL_MATRIX[0].xyz), length(MODEL_MATRIX[1].xyz), length(MODEL_MATRIX[2].xyz));
        vec3 x_axis = INV_VIEW_MATRIX[0].xyz;
        vec3 y_axis = INV_VIEW_MATRIX[1].xyz;
        vec3 z_axis = INV_VIEW_MATRIX[2].xyz;
        if (alignment == 2) {
            vec3 velocity_axis = MODEL_MATRIX[1].xyz;
            y_axis = vfx_safe_unit(velocity_axis - z_axis * dot(z_axis, velocity_axis), y_axis);
            x_axis = cross(y_axis, z_axis);
        } else if (alignment == 3 || alignment == 6) {
            if (alignment == 6) {
                z_axis = vfx_safe_unit(INV_VIEW_MATRIX[3].xyz - MODEL_MATRIX[3].xyz, z_axis);
            } else {
                y_axis = vec3(0.0, 1.0, 0.0);
            }
            x_axis = vfx_safe_unit(cross(y_axis, z_axis), x_axis);
            z_axis = vfx_safe_unit(cross(x_axis, y_axis), z_axis);
            y_axis = cross(z_axis, x_axis);
        } else if (alignment == 4 || alignment == 5) {
            x_axis = vec3(1.0, 0.0, 0.0);
            y_axis = alignment == 4 ? vec3(0.0, 0.0, -1.0) : vec3(0.0, 1.0, 0.0);
            z_axis = cross(x_axis, y_axis);
        }
        float angle = INSTANCE_CUSTOM.x;
        vec3 right = x_axis * cos(angle) + y_axis * sin(angle);
        vec3 up = y_axis * cos(angle) - x_axis * sin(angle);
        MODELVIEW_MATRIX = VIEW_MATRIX * mat4(
            vec4(right * scale.x, 0.0),
            vec4(up * scale.y, 0.0),
            vec4(z_axis * scale.z, 0.0),
            MODEL_MATRIX[3]
        );
    }
}

void fragment() {
    float progress = life_progress >= 0.0
        ? clamp(life_progress, 0.0, 1.0)
        : clamp(max(particle_life, 1.0 - COLOR.a), 0.0, 1.0);

    vec2 base_uv = UV * main_uv_tile + main_uv_offset + scroll_speed * particle_seconds;
    vec2 detail_uv = UV * detail_uv_tile + detail_uv_offset + detail_scroll_speed * particle_seconds;
    vec2 alpha_uv = UV * alpha_override_uv_tile + alpha_override_uv_offset + alpha_override_scroll_speed * particle_seconds;

    if (flipbook_enabled > 0.5 && atlas.x * atlas.y > 1.0) {
        float frames = max(atlas.x * atlas.y, 1.0);
        float phase_u = cycles > 0.0001 ? (start_frame + cycles * particle_phase) : (start_frame + particle_phase);
        float frame = floor(fract(phase_u) * frames);
        base_uv = vfx_flipbook_uv(clamp(UV, vec2(0.003), vec2(0.997)), frame, atlas);
    }

    vec2 flow_vec = vec2(0.0);
    if (flow_enabled > 0.5) {
        flow_vec = texture(flow_texture, detail_uv).rg * 2.0 - vec2(1.0);
    }
    if (distortion_strength > 0.0001) {
        base_uv += flow_vec * distortion_strength;
    }

    vec4 base_sample = texture(main_texture, base_uv);
    vec3 base_rgb = base_sample.rgb;
    if (texture_premultiplied > 0.5) {
        base_rgb /= max(base_sample.a, 0.00001);
    }
    vec4 detail_sample = texture(detail_noise, detail_uv);
    float detail_field = detail_noise_enabled > 0.5 ? vfx_channel(detail_sample, dissolve_channel) : base_sample.r;

    float dissolve_mask = 1.0;
    if (dissolve_dynamic > 0.5 || custom_data_dissolve > 0.5 || dissolve_amount > 0.0001) {
        float dynamic_progress = max(progress, 1.0 - COLOR.a);
        if (custom_data_dissolve > 0.5 && particle_custom > 0.001 && particle_custom < 0.999) {
            dynamic_progress = clamp(max(dynamic_progress, particle_custom), 0.0, 1.0);
        }
        float effective_amount = dissolve_amount;
        if (max(dissolve_dynamic, custom_data_dissolve) > 0.5) {
            float ramp = clamp((dynamic_progress - dissolve_fade_start) / max(dissolve_fade_end - dissolve_fade_start, 0.001), 0.0, 1.0);
            effective_amount = clamp(max(dissolve_amount, ramp), 0.0, 1.0);
        }
        float edge_width = max(dissolve_softness, 0.0001);
        dissolve_mask = smoothstep(effective_amount - edge_width, effective_amount + edge_width, detail_field);
    }

    float base_alpha = vfx_luma_mask(base_sample, straight_white_alpha);
    float override_alpha = 1.0;
    if (alpha_override_enabled > 0.5) {
        override_alpha = vfx_channel(texture(alpha_override_texture, alpha_uv), alpha_override_channel);
    }

    float life_fade = clamp(COLOR.a, 0.0, 1.0);
    float shape_signal = vfx_safe_pow(clamp(base_alpha * override_alpha, 0.0, 1.0), 0.75);
    if (arc_sweep_enabled > 0.5) {
        float sweep_t = life_progress >= 0.0 ? clamp(life_progress, 0.0, 1.0) : particle_life;
        float head_pos = clamp(sweep_t * arc_head_speed, 0.0, 1.35);
        float tail_pos = clamp((sweep_t - arc_tail_start) * arc_tail_speed, -0.35, 1.25);
        float soft = max(arc_softness, 0.02);
        float head_mask = 1.0 - smoothstep(head_pos - soft * 0.55, head_pos + soft * 0.25, UV.x);
        float tail_mask = smoothstep(tail_pos - soft, tail_pos + soft, UV.x + (detail_field - 0.5) * 0.24);
        float seam_taper = smoothstep(0.0, 0.07, UV.x) * (1.0 - smoothstep(0.91, 1.0, UV.x));
        shape_signal *= clamp(head_mask * tail_mask * seam_taper, 0.0, 1.0);
    }
    float mask = clamp(shape_signal * life_fade * opacity * dissolve_mask, 0.0, 1.0);
    if (billboard_radial_feather > 0.0) {
        float radial = length(UV - vec2(0.5)) * 2.0;
        mask *= mix(1.0, 1.0 - smoothstep(0.42, 0.96, radial), clamp(billboard_radial_feather, 0.0, 1.0));
    }

    vec2 warp_dir = vec2(0.0, 1.0);
    float fresnel_boost = 1.0;
    if (refract_mode == 0) {
        // Radial shockwave lens push.
        vec2 out_dir = vfx_safe_unit2(UV - vec2(0.5), vec2(0.0, 1.0));
        warp_dir = flow_enabled > 0.5 ? vfx_safe_unit2(mix(out_dir, flow_vec, 0.28), out_dir) : out_dir;
    } else if (refract_mode == 1) {
        // Directional shear across background.
        vec2 scroll_dir = vfx_safe_unit2(scroll_speed, vec2(0.88, -0.47));
        warp_dir = vfx_safe_unit2(scroll_dir + flow_vec * 0.65, scroll_dir);
    } else if (refract_mode == 2) {
        // Flow-map driven fluid distortion.
        warp_dir = flow_enabled > 0.5 ? flow_vec : (detail_sample.rg * 2.0 - vec2(1.0));
    } else if (refract_mode == 3) {
        // Banded horizontal RGB glitch tears.
        float band = floor(UV.y * 16.0) / 16.0;
        float jitter = fract(sin(dot(vec2(band, floor(particle_seconds * 14.0)), vec2(127.1, 311.7))) * 43758.5453) * 2.0 - 1.0;
        float sign_dir = jitter >= 0.0 ? 1.0 : -1.0;
        warp_dir = vec2(sign_dir * (0.65 + abs(jitter) * 0.85), flow_vec.y * 0.12);
    } else {
        // Glass Fresnel normal refraction.
        vec3 n_view = vfx_safe_unit(NORMAL, vec3(0.0, 0.0, 1.0));
        warp_dir = vec2(n_view.x, -n_view.y) + flow_vec * 0.25;
        float ndotv = clamp(abs(dot(n_view, VIEW)), 0.0, 1.0);
        fresnel_boost = 1.0 + vfx_safe_pow(1.0 - ndotv, 2.0);
    }

    vec2 uv_shift = warp_dir * refract_strength * mask;
    vec2 chroma_shift = uv_shift * distortion_chromatic;
    vec2 uv_g = clamp(SCREEN_UV + uv_shift, vec2(0.002), vec2(0.998));

    if (depth_reject_enabled > 0.5) {
        float scene_d = texture(depth_texture, uv_g).r;
        // Godot 4 Vulkan Reverse-Z: larger depth means closer to the camera (foreground).
        if (scene_d > FRAGCOORD.z + 0.0002) {
            float fg_reject = 1.0 - smoothstep(FRAGCOORD.z + 0.0002, FRAGCOORD.z + 0.0020, scene_d);
            uv_shift *= fg_reject;
            chroma_shift *= fg_reject;
            uv_g = clamp(SCREEN_UV + uv_shift, vec2(0.002), vec2(0.998));
        }
    }

    vec2 uv_r = clamp(SCREEN_UV + uv_shift + chroma_shift, vec2(0.002), vec2(0.998));
    vec2 uv_b = clamp(SCREEN_UV + uv_shift - chroma_shift, vec2(0.002), vec2(0.998));

    vec3 refracted = vec3(
        texture(screen_texture, uv_r).r,
        texture(screen_texture, uv_g).g,
        texture(screen_texture, uv_b).b
    );

    vec3 rim_rgb = base_rgb * COLOR.rgb * intensity * rim_energy * fresnel_boost * mask;
    ALBEDO = refracted + rim_rgb;
    ALPHA = clamp(smoothstep(0.01, 0.45, mask), 0.0, 0.92);
}
