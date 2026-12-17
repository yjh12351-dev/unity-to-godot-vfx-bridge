shader_type particles;
render_mode disable_force, disable_velocity;

// One row per immutable birth slot; no integration with wall time.
uniform sampler2D state_map : filter_nearest, repeat_disable;

void process() {
    int row = int(INDEX);
    vec4 col_x = texelFetch(state_map, ivec2(0, row), 0);
    vec4 col_y = texelFetch(state_map, ivec2(1, row), 0);
    vec4 origin = texelFetch(state_map, ivec2(2, row), 0);
    vec4 style = texelFetch(state_map, ivec2(3, row), 0);
    if (style.w < 0.5) {
        TRANSFORM = mat4(1.0);
        CUSTOM = vec4(0.0);
    } else {
        TRANSFORM = mat4(vec4(col_x.xyz, 0.0), vec4(col_y.xyz, 0.0),
                         vec4(0.0, 0.0, 1.0, 0.0), vec4(origin.xyz, 1.0));
        CUSTOM = style;
    }
}
