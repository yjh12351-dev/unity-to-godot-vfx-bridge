// Bridge UberFXSG material template.
// The uniform names intentionally match the shared VFX shader vocabulary.
shader_type spatial;
render_mode unshaded, cull_disabled, fog_disabled, shadows_disabled, blend_mix, depth_draw_never;

uniform sampler2D main_texture : source_color, filter_linear, repeat_enable;
uniform sampler2D detail_noise : source_color, filter_linear, repeat_enable;
uniform sampler2D alpha_override_texture : source_color, filter_linear, repeat_enable;
uniform sampler2D flow_texture : source_color, filter_linear, repeat_enable;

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
uniform float straight_white_alpha = 0.0;
uniform float alpha_override_channel = 3.0;
uniform float dissolve_channel = 0.0;
uniform float distortion_strength = 0.0;
uniform float distortion_chromatic = 0.22;
uniform float billboard_radial_feather = 0.0;

uniform float dissolve_amount = 0.0;
uniform float dissolve_softness = 0.08;
uniform float dissolve_dynamic = 0.0;
uniform float custom_data_dissolve = 0.0;
uniform float dissolve_fade_start = 0.0;
uniform float dissolve_fade_end = 1.0;
uniform float dissolve_edge_gain = 1.35;
uniform vec4 dissolve_edge_color : source_color = vec4(1.0, 0.92, 0.65, 1.0);
uniform float core_hot_boost = 0.0;
uniform float core_power = 2.4;
uniform vec4 outer_tint_color : source_color = vec4(1.0, 1.0, 1.0, 0.0);
uniform float arc_sweep_enabled = 0.0;
uniform float arc_head_speed = 3.2;
uniform float arc_tail_start = 0.14;
uniform float arc_tail_speed = 1.15;
uniform float arc_softness = 0.14;
uniform float arc_radial_boost = 0.0;
uniform float fresnel_power = 0.0;
uniform float fresnel_intensity = 1.0;
uniform float fresnel_invert = 0.0;

uniform float opacity = 1.0;
uniform float intensity = 1.0;
uniform float lifetime = 1.0;
uniform float life_progress = -1.0;
uniform float src_alpha = 1.0;
uniform float texture_premultiplied = 0.0;
uniform float material_premultiplied_output = 0.0;
uniform float multiply_output = 0.0;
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

vec2 vfx_dissolve_dynamic(
    float field,
    float base_amount,
    float softness,
    float progress,
    float fade_start,
    float fade_end,
    float dynamic_enabled
) {
    float effective_amount = base_amount;
    if (dynamic_enabled > 0.5) {
        float ramp = clamp((progress - fade_start) / max(fade_end - fade_start, 0.001), 0.0, 1.0);
        effective_amount = clamp(max(base_amount, ramp), 0.0, 1.0);
    }
    float edge_width = max(softness, 0.0001);
    float mask = smoothstep(effective_amount - edge_width, effective_amount + edge_width, field);
    float edge_lip = smoothstep(effective_amount - edge_width, effective_amount + edge_width * 0.35, field)
        * (1.0 - smoothstep(effective_amount + edge_width * 0.35, effective_amount + edge_width * 2.2, field));
    return vec2(mask, edge_lip * step(0.01, effective_amount));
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
        MODELVIEW_MATRIX = VIEW_MATRIX * mat4(vec4(right * scale.x, 0.0), vec4(up * scale.y, 0.0), vec4(z_axis * scale.z, 0.0), MODEL_MATRIX[3]);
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

    if (distortion_strength > 0.0001) {
        vec2 flow = texture(flow_texture, detail_uv).rg * 2.0 - vec2(1.0);
        vec2 offset = flow * distortion_strength;
        base_uv += offset;
    }

    vec4 base_sample = texture(main_texture, base_uv);
    vec4 detail_sample = texture(detail_noise, detail_uv);
    float detail_field = detail_noise_enabled > 0.5
        ? vfx_channel(detail_sample, dissolve_channel)
        : max(base_sample.a, max(base_sample.r, max(base_sample.g, base_sample.b)));
    float dissolve_mask = 1.0;
    vec3 edge_rgb = vec3(0.0);
    if (dissolve_dynamic > 0.5 || custom_data_dissolve > 0.5 || dissolve_amount > 0.0001) {
        float dynamic_progress = max(progress, 1.0 - COLOR.a);
        // Godot ParticleProcessMaterial leaves unused INSTANCE_CUSTOM.w at 1.0;
        // only read it as a custom-data override when strictly within (0, 1).
        if (custom_data_dissolve > 0.5 && particle_custom > 0.001 && particle_custom < 0.999) {
            dynamic_progress = clamp(max(dynamic_progress, particle_custom), 0.0, 1.0);
        }
        vec2 dissolve_result = vfx_dissolve_dynamic(
            detail_field,
            dissolve_amount,
            dissolve_softness,
            dynamic_progress,
            dissolve_fade_start,
            dissolve_fade_end,
            max(dissolve_dynamic, custom_data_dissolve)
        );
        dissolve_mask = dissolve_result.x;
        edge_rgb = dissolve_edge_color.rgb * dissolve_result.y * dissolve_edge_gain;
    }

    float base_alpha = vfx_luma_mask(base_sample, straight_white_alpha);
    float arc_mask = 1.0;
    float arc_head_hot = 0.0;
    if (arc_sweep_enabled > 0.5) {
        float sweep_t = life_progress >= 0.0 ? clamp(life_progress, 0.0, 1.0) : particle_life;
        float head_pos = clamp(sweep_t * arc_head_speed, 0.0, 1.35);
        float tail_pos = clamp((sweep_t - arc_tail_start) * arc_tail_speed, -0.35, 1.25);
        float soft = max(arc_softness, 0.02);
        float head_mask = 1.0 - smoothstep(head_pos - soft * 0.55, head_pos + soft * 0.25, UV.x);
        float tail_noise = (detail_field - 0.5) * 0.26;
        float tail_mask = smoothstep(tail_pos - soft, tail_pos + soft, UV.x + tail_noise);
        float seam_taper = smoothstep(0.0, 0.07, UV.x) * (1.0 - smoothstep(0.91, 1.0, UV.x));
        arc_mask = clamp(head_mask * tail_mask * seam_taper, 0.0, 1.0);
        arc_head_hot = exp(-pow((UV.x - clamp(head_pos - soft * 0.35, 0.0, 1.0)) / max(soft * 1.4, 0.04), 2.0)) * arc_mask;
        if (arc_radial_boost > 0.001) {
            float outer_rim = vfx_safe_pow(clamp(UV.y, 0.0, 1.0), 6.0);
            float blade_body = smoothstep(0.14, 0.92, UV.y) * (0.25 + 0.75 * detail_field);
            float synth_blade = clamp(max(outer_rim * 0.92, blade_body * 0.62), 0.0, 1.0);
            base_alpha = clamp(max(base_alpha, synth_blade * arc_radial_boost), 0.0, 1.0);
        }
        base_alpha *= arc_mask;
    }
    float override_alpha = 1.0;
    if (alpha_override_enabled > 0.5) {
        override_alpha = vfx_channel(texture(alpha_override_texture, alpha_uv), alpha_override_channel);
    }
    float alpha = clamp(base_alpha * override_alpha * COLOR.a * opacity * dissolve_mask, 0.0, 1.0);
    if (billboard_radial_feather > 0.0) {
        float radial = length(UV - vec2(0.5)) * 2.0;
        alpha *= mix(1.0, 1.0 - smoothstep(0.42, 0.96, radial), clamp(billboard_radial_feather, 0.0, 1.0));
    }
    if (fresnel_power > 0.001) {
        vec3 n_view = vfx_safe_unit(NORMAL, vec3(0.0, 0.0, 1.0));
        float ndotv = clamp(abs(dot(n_view, VIEW)), 0.0, 1.0);
        float fresnel_term = vfx_safe_pow(1.0 - ndotv, fresnel_power);
        fresnel_term = mix(fresnel_term, 1.0 - fresnel_term, clamp(fresnel_invert, 0.0, 1.0));
        alpha = clamp(alpha * clamp(fresnel_term * fresnel_intensity, 0.0, 1.0), 0.0, 1.0);
    }

    vec3 rgb = base_sample.rgb * COLOR.rgb + edge_rgb;
    if (core_hot_boost > 0.001) {
        float peak_ch = max(COLOR.r, max(COLOR.g, COLOR.b));
        float tex_luma = dot(base_sample.rgb, vec3(0.299, 0.587, 0.114));
        float energy_field = clamp(max(tex_luma, base_alpha * 0.92) * dissolve_mask, 0.0, 1.0);
        float core_mask = clamp(vfx_safe_pow(energy_field, max(core_power, 0.5)) + arc_head_hot * 0.35, 0.0, 1.0);
        vec3 tinted_col = outer_tint_color.a > 0.001
            ? mix(COLOR.rgb, outer_tint_color.rgb * max(peak_ch, 1.0), outer_tint_color.a * (1.0 - core_mask))
            : COLOR.rgb;
        vec3 base_energy = max(base_sample.rgb, vec3(base_alpha * 0.75 * step(0.001, arc_radial_boost)));
        vec3 body_rgb = base_energy * tinted_col;
        vec3 hot_core = vec3(1.0, 0.97, 0.93) * max(peak_ch * 1.15, 1.4);
        rgb = mix(body_rgb, hot_core, clamp(core_mask * core_hot_boost, 0.0, 0.90)) + edge_rgb;
    } else if (arc_radial_boost > 0.001) {
        vec3 base_energy = max(base_sample.rgb, vec3(base_alpha * 0.75));
        rgb = base_energy * COLOR.rgb + edge_rgb;
    }
    if (texture_premultiplied > 0.5) {
        rgb /= max(base_sample.a, 0.00001);
    }
    rgb *= intensity;
    if (multiply_output > 0.5) {
        rgb = mix(vec3(1.0), rgb, alpha);
    }
    if (material_premultiplied_output > 0.5) {
        rgb *= alpha;
    }
    if (src_alpha < 0.5) {
        // Unity additive materials often ignore the output alpha blend factor,
        // but the sampled alpha still masks the sprite's RGB.
        rgb *= alpha;
    }
    ALBEDO = rgb;
    EMISSION = rgb;
    ALPHA = src_alpha < 0.5 ? 1.0 : alpha;
}
