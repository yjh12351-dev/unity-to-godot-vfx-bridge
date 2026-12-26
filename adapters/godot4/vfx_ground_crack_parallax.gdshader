// Horizontal parallax ground-crack decal shader for VFX-IR v1.1.
// Supports 3D scenes, pure-black capture stages, and 2.5D card baking with zero dead uniforms.
shader_type spatial;
render_mode unshaded, cull_disabled, fog_disabled, shadows_disabled, blend_mix, depth_draw_never;

uniform sampler2D depth_texture : hint_depth_texture, repeat_disable, filter_nearest;
uniform sampler2D main_texture : source_color, hint_default_white, filter_linear, repeat_enable;
uniform sampler2D detail_noise : hint_default_white, filter_linear, repeat_enable;
uniform sampler2D alpha_override_texture : source_color, hint_default_white, filter_linear, repeat_enable;

uniform vec2 main_uv_tile = vec2(1.0);
uniform vec2 main_uv_offset = vec2(0.0);
uniform vec2 scroll_speed = vec2(0.0);
uniform vec2 detail_uv_tile = vec2(1.0);
uniform vec2 detail_uv_offset = vec2(0.0);
uniform vec2 detail_scroll_speed = vec2(0.0);
uniform vec2 alpha_override_uv_tile = vec2(1.0);
uniform vec2 alpha_override_uv_offset = vec2(0.0);
uniform vec2 alpha_override_scroll_speed = vec2(0.0);

uniform float detail_noise_enabled = 0.0;
uniform float alpha_override_enabled = 0.0;
uniform float alpha_override_channel = 3.0;
uniform float dissolve_channel = 0.0;

uniform float dissolve_amount = 0.0;
uniform float dissolve_softness = 0.08;
uniform float dissolve_dynamic = 0.0;
uniform float custom_data_dissolve = 0.0;
uniform float dissolve_fade_start = 0.0;
uniform float dissolve_fade_end = 1.0;

uniform float parallax_depth : hint_range(0.0, 0.5) = 0.08;
uniform vec2 parallax_uv_scale = vec2(1.0, 1.0);
uniform float view_push_m : hint_range(0.0, 0.1) = 0.018;
uniform float soft_depth_range_m : hint_range(0.0, 0.5) = 0.04;
uniform float trench_glow_intensity : hint_range(0.0, 20.0) = 2.5;
uniform float cavity_darken : hint_range(0.0, 1.0) = 0.65;
uniform float channel_packed_rgb = 1.0;

uniform float opacity = 1.0;
uniform float intensity = 1.0;
uniform float lifetime = 1.0;
uniform float life_progress = -1.0;
uniform int alignment : hint_enum("Mesh/Local", "View", "Velocity", "Vertical", "Horizontal", "World", "Facing") = 4;
uniform vec3 pivot = vec3(0.0);
uniform vec3 mesh_size = vec3(1.0);

varying flat float particle_life;
varying flat float particle_custom;
varying flat float particle_seconds;
varying vec3 view_ts;

float vfx_safe_pow(float base_value, float exponent_value) {
    return pow(max(base_value, 0.0001), exponent_value);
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

void vertex() {
    particle_life = clamp(INSTANCE_CUSTOM.y, 0.0, 1.0);
    particle_custom = INSTANCE_CUSTOM.w;
    particle_seconds = particle_life * lifetime;

    VERTEX = (VERTEX + pivot) * mesh_size;

    vec3 tangent_world;
    vec3 bitangent_world;
    vec3 normal_world;
    vec3 world_pos;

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
        mat4 world_mat = mat4(
            vec4(right * scale.x, 0.0),
            vec4(up * scale.y, 0.0),
            vec4(z_axis * scale.z, 0.0),
            MODEL_MATRIX[3]
        );
        world_pos = (world_mat * vec4(VERTEX, 1.0)).xyz;
        vec3 to_cam_world = vfx_safe_unit(INV_VIEW_MATRIX[3].xyz - world_pos, vec3(0.0, 1.0, 0.0));
        world_mat[3].xyz += to_cam_world * view_push_m;
        MODELVIEW_MATRIX = VIEW_MATRIX * world_mat;
        tangent_world = vfx_safe_unit(right, vec3(1.0, 0.0, 0.0));
        bitangent_world = vfx_safe_unit(-up, vec3(0.0, 0.0, 1.0));
        normal_world = vfx_safe_unit(z_axis, vec3(0.0, 1.0, 0.0));
        view_ts = vec3(dot(to_cam_world, tangent_world), dot(to_cam_world, bitangent_world), dot(to_cam_world, normal_world));
    } else {
        world_pos = (MODEL_MATRIX * vec4(VERTEX, 1.0)).xyz;
        vec3 to_cam_world = vfx_safe_unit(INV_VIEW_MATRIX[3].xyz - world_pos, vec3(0.0, 1.0, 0.0));
        vec3 inv_scale = vec3(
            1.0 / max(length(MODEL_MATRIX[0].xyz), 0.0001),
            1.0 / max(length(MODEL_MATRIX[1].xyz), 0.0001),
            1.0 / max(length(MODEL_MATRIX[2].xyz), 0.0001)
        );
        vec3 push_local = (transpose(mat3(MODEL_MATRIX)) * to_cam_world) * (inv_scale * inv_scale) * view_push_m;
        VERTEX += push_local;
        tangent_world = vfx_safe_unit(MODEL_MATRIX[0].xyz, vec3(1.0, 0.0, 0.0));
        bitangent_world = vfx_safe_unit(-MODEL_MATRIX[1].xyz, vec3(0.0, 0.0, 1.0));
        normal_world = vfx_safe_unit(MODEL_MATRIX[2].xyz, vec3(0.0, 1.0, 0.0));
        view_ts = vec3(dot(to_cam_world, tangent_world), dot(to_cam_world, bitangent_world), dot(to_cam_world, normal_world));
    }
}

void fragment() {
    float progress = life_progress >= 0.0
        ? clamp(life_progress, 0.0, 1.0)
        : clamp(max(particle_life, 1.0 - COLOR.a), 0.0, 1.0);

    vec2 base_uv = UV * main_uv_tile + main_uv_offset + scroll_speed * particle_seconds;
    vec2 detail_uv = UV * detail_uv_tile + detail_uv_offset + detail_scroll_speed * particle_seconds;
    vec2 alpha_uv = UV * alpha_override_uv_tile + alpha_override_uv_offset + alpha_override_scroll_speed * particle_seconds;

    // Two-layer tangent-space BumpOffset parallax for recessed glowing trenches.
    vec3 v_ts = vfx_safe_unit(view_ts, vec3(0.0, 0.0, 1.0));
    vec2 uv_trench = base_uv - (v_ts.xy / max(abs(v_ts.z), 0.28)) * parallax_depth * parallax_uv_scale;

    vec4 surface_sample = texture(main_texture, base_uv);
    vec4 trench_sample = texture(main_texture, uv_trench);

    vec4 detail_sample = texture(detail_noise, detail_uv);
    float detail_field = detail_noise_enabled > 0.5 ? vfx_channel(detail_sample, dissolve_channel) : surface_sample.r;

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

    float override_alpha = 1.0;
    if (alpha_override_enabled > 0.5) {
        override_alpha = vfx_channel(texture(alpha_override_texture, alpha_uv), alpha_override_channel);
    }

    vec3 rgb;
    float base_alpha;
    if (channel_packed_rgb > 0.5) {
        // Channel-packed ground crack: R = fine cracks, G = parallax trench glow, B = dark cavity.
        float fine_crack = clamp(surface_sample.r, 0.0, 1.0);
        float trench_glow = vfx_safe_pow(clamp(trench_sample.g, 0.0, 1.0), 1.15);
        float cavity_mask = clamp(max(surface_sample.b, trench_sample.b), 0.0, 1.0);

        vec3 surface_rgb = mix(vec3(0.05, 0.04, 0.04), COLOR.rgb * 0.45, fine_crack);
        surface_rgb *= (1.0 - cavity_darken * cavity_mask * 0.85);
        float core_hot = vfx_safe_pow(trench_glow, 2.8);
        vec3 trench_col = mix(COLOR.rgb, vec3(1.0, 0.94, 0.82) * max(COLOR.r, max(COLOR.g, COLOR.b)), core_hot * 0.55);
        vec3 glow_rgb = trench_col * trench_glow * trench_glow_intensity;
        rgb = (surface_rgb + glow_rgb) * intensity;
        base_alpha = clamp(max(max(fine_crack, cavity_mask * 0.9), trench_glow) * surface_sample.a, 0.0, 1.0);
    } else {
        float trench_weight = clamp(trench_sample.a * 0.5, 0.0, 1.0);
        vec3 blended = mix(surface_sample.rgb, trench_sample.rgb * (1.0 + trench_glow_intensity * 0.25), trench_weight);
        blended *= (1.0 - cavity_darken * (1.0 - surface_sample.a) * 0.35);
        rgb = blended * COLOR.rgb * intensity;
        base_alpha = clamp(max(surface_sample.a, trench_sample.a * 0.65), 0.0, 1.0);
    }

    // Soft depth intersection: active only when scene geometry exists in Reverse-Z depth buffer.
    // On pure-black or transparent bake backgrounds (far plane raw_depth <= 0.00001), stays 1.0.
    float depth_fade = 1.0;
    if (soft_depth_range_m > 0.0001) {
        float raw_depth = texture(depth_texture, SCREEN_UV).r;
        if (raw_depth > 0.00001) {
            vec4 scene_ndc = vec4(SCREEN_UV * 2.0 - 1.0, raw_depth, 1.0);
            vec4 scene_view = INV_PROJECTION_MATRIX * scene_ndc;
            float scene_z = -scene_view.z / max(abs(scene_view.w), 0.00001);
            float frag_z = -VERTEX.z;
            float linear_diff = max(scene_z - frag_z, 0.0);
            depth_fade = smoothstep(0.0, soft_depth_range_m, linear_diff);
        }
    }

    float life_fade = clamp(COLOR.a, 0.0, 1.0);
    float alpha = clamp(base_alpha * override_alpha * life_fade * opacity * dissolve_mask * depth_fade, 0.0, 1.0);
    ALBEDO = rgb;
    EMISSION = rgb;
    ALPHA = alpha;
}
