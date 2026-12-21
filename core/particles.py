"""Compile portable birth events. Motion, shading and bounds run inside each editor."""
import math
from .transforms import birth, random_unit
from .validation import validate

PATTERNS = ('flame', 'halo', 'ember', 'star', 'ring', 'orbit', 'sigil', 'spark')


def compile_particles(ir):
    validate(ir)
    if 'source' in ir or any('motion' in layer for layer in ir['layers']):
        raise ValueError('Shuriken layers require the editable native particle emitter')
    out = {k: ir[k] for k in ('id', 'seed', 'window_s', 'camera')}
    out['particles'] = particles = []
    cam = ir['camera']
    if cam['position_m'] != [0,0,6] or cam['target_m'] != [0,0,0] or cam['up'] != [0,1,0]:
        raise ValueError('This fixed-view procedural profile requires an axial camera')
    if sum(layer['emission']['count'] for layer in ir['layers']) > 50000:
        raise ValueError('Birth event budget exceeded')
    for layer in ir['layers']:
        app, e, ren = layer['appearance'], layer['emission'], layer['renderer']
        mat = app['material']
        if (layer.get('parent') or layer['sub_emitters'] or e.get('loop') or mat['blend'] != 'add'
                or mat['pattern'] not in PATTERNS or ren['kind'] != 'billboard'
                or ren['depth_write'] or any(k in mat for k in ('texture', 'shader','atlas'))
                or ren['sort_bias_m'] or ren['priority'] or layer['initial_euler_deg'][:2] != [0,0]
                or layer['shape']['align_to_direction'] or layer['scale'] != [1,1,1]):
            raise ValueError('Layer requires a renderer beyond the procedural billboard profile')
        params = mat.get('parameters', {})
        if set(params) - {'spin', 'jitter', 'twist', 'vary_speed', 'radial'}:
            raise ValueError('Unsupported procedural parameter')
        def keys(name):
            return [dict(t=t, v=v) for t,v in app[name]]
        for i in range(e['count']):
            def rnd(channel):
                return random_unit(ir['seed'], layer['id'], i, channel)
            t, pos, v, _ = birth(layer, i, ir['seed'])
            angle = math.radians(layer['initial_euler_deg'][2])
            if params.get('radial'):
                angle += math.atan2(v[1], v[0]) - math.pi/2
            angle += (rnd(3)-.5)*params.get('twist', 0)
            scale = 1 + (rnd(4)-.5)*params.get('jitter', 0)
            v *= 1 + (rnd(5)-.5)*params.get('vary_speed', 0)
            if scale <= 0:
                raise ValueError('Invalid jitter range')
            particles.append(dict(layer=layer['id'], pattern=mat['pattern'], start=t, life=e['lifetime_s'],
                                  position=pos.tolist(), velocity=v.tolist(), gravity=e.get('acceleration_mps2',[0,0,0]),
                                  angle=angle, spin=params.get('spin',0), width=app['size_m'][0]*scale,
                                  height=app['size_m'][1]*scale, pivot=ren['pivot'], color=app['color_linear'],
                                  opacity=keys('opacity'), size=keys('size'), phase=rnd(2)*math.tau))
    return out


def round_floats(value, digits=12):
    """Canonicalize float precision across OS libm implementations (1-ULP trig drift)."""
    if isinstance(value, float):
        rounded = round(value, digits)
        return 0.0 if rounded == 0.0 else rounded
    if isinstance(value, list):
        return [round_floats(item, digits) for item in value]
    if isinstance(value, dict):
        return {k: round_floats(v, digits) for k, v in value.items()}
    return value


def particles_equal(a, b, digits=12):
    return round_floats(a, digits) == round_floats(b, digits)
