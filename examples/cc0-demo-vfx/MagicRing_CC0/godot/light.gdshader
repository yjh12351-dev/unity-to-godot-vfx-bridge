shader_type spatial;
render_mode unshaded, blend_add, depth_draw_never, cull_disabled, fog_disabled, shadows_disabled;

uniform sampler2D ramp_tex : filter_nearest;
uniform vec4 tint;
varying flat vec3 instance_state;
uniform float seconds;
uniform float pattern;

// CC0-1.0. Local coordinates are canonical XY, with Y up.
float stroke(float d, float w) {
    return exp(-abs(d) / w);
}
float light_field(vec2 p, float kind, float u, float t, float phi) {
    float r = length(p);
    float a = atan(p.y, p.x + 0.000001);
    float edge = 1.0 - smoothstep(0.91, 1.0, r);
    if (kind < 0.5) {
        float h = p.y * 0.5 + 0.5;
        float w = sin(13.0*h - t*8.0+phi) + 0.4*sin(27.0*h-t*13.0+phi);
        float x = p.x + (0.025 + h*h*0.15)*w;
        float plasma = 0.73 + 0.16*sin(23.0*x+7.0*h-t*7.0) + 0.08*sin(55.0*x+10.0*w-t*11.0);
        float width = 0.68*plasma*pow(max(0.0,1.0-h),0.74) * (0.65+0.35*sin(4.0*h));
        float d = abs(x)/(width+0.015);
        float tongues = 0.35*stroke(d-0.91,0.16)+0.65*exp(-d*d*1.7);
        return tongues*smoothstep(0.01,0.16,h)*(1.0-smoothstep(0.63,1.0,h))*edge;
    }
    if (kind < 1.5) {return exp(-5.5*r*r)*0.56*edge;}
    if (kind < 2.5) {return (exp(-6.0*r*r)+0.51*stroke(abs(p.x)+abs(p.y)-0.4,0.16))*edge;}
    if (kind < 3.5) {
        return (stroke(min(abs(p.x),abs(p.y)),0.023)*pow(1.0-min(r,1.0),1.3)+1.45*exp(-35.0*r*r))*edge;
    }
    float dissolve = smoothstep(-0.19,0.08,1.0-1.45*u+0.21*sin(8.0*a-t*4.0)+0.12*cos(27.0*a+27.0*r));
    float wave = 0.7+0.3*sin(3.0*a+2.0*t);
    if (kind < 4.5) {
        return dissolve*(stroke(r-0.84,0.005)+0.6*stroke(r-0.796,0.003)+0.19*stroke(r-0.84,0.045))*wave;
    }
    if (kind < 5.5) {
        float marks = smoothstep(0.80,0.99,cos(a*60.0)) * (1.0-smoothstep(0.027,0.033,abs(r-0.89)));
        float nodes = stroke(abs(r-0.84)+0.18*abs(sin(6.0*a))-0.044,0.007);
        float orbit = stroke(r-0.73,0.007)*smoothstep(-0.44,-0.33,cos(a*6.0));
        return dissolve*edge*(marks*0.93+nodes+orbit+0.33*stroke(r-0.937,0.004));
    }
    if (kind < 6.5) {
        float arc = stroke(r-0.52-0.214*sin(a*6.0),0.007);
        float diamond = stroke(r*max(abs(p.x),abs(p.y))/(r+0.00001)-0.51,0.004);
        float braid = stroke(r-0.57-0.12*cos(a*6.0),0.004);
        return edge*dissolve*(arc+0.64*diamond+0.71*braid+0.22*stroke(r-0.46,0.105))*wave;
    }
    return stroke(p.x,0.24)*pow(max(0.0,1.0-abs(p.y)),1.6)*edge;
}
void vertex() {
    instance_state = INSTANCE_CUSTOM.xyz;
}
void fragment() {
    vec2 p = vec2(UV.x*2.0-1.0, 1.0-UV.y*2.0);
    float f = light_field(p, pattern, instance_state.x, seconds, instance_state.y);
    ALBEDO = tint.rgb * instance_state.z * f * texture(ramp_tex,UV).r;
    ALPHA = 1.0;
}
