"""Unity MinMaxCurve, MinMaxGradient and motion module decoding."""
from __future__ import annotations

import math

from core.transforms import srgb_to_linear
from .unity_assets import rgba


def endpoints(values):
    values.setdefault(0, values[min(values)])
    values.setdefault(1, values[max(values)])
    return [[t, *values[t]] for t in sorted(values)]


def _mode(value):
    return int(value.get('minMaxState', 0)) if isinstance(value, dict) else 0


def _finite(value, default=0.0):
    try:
        num = float(value)
    except (TypeError, ValueError):
        return float(default)
    return num if math.isfinite(num) else float(default)


def _constant(value):
    v = _finite(value, 0.0)
    return [[0, v], [1, v]]


def curve(value, loss, field, default=1):
    """Decode a Unity MinMaxCurve and refuse ranges the IR cannot preserve."""
    obj = value if isinstance(value, dict) else {}
    mode = _mode(value)
    if mode not in (0, 1, 2, 3):
        loss(field + ' has an unknown MinMaxCurve mode', 'unsupported_module')
        mode = 0
    if mode == 2:
        # TwoCurves has no per-birth random curve selection in the IR. Keep
        # the upper curve as a deterministic diagnostic value after blocking.
        loss(field + ' uses randomized curves', 'unsupported_module')
    if mode == 3:
        # TwoConstants is representable only for consumers with explicit IR
        # lower and upper scalar fields. Other consumers must block.
        loss(field + ' uses a randomized constant range', 'unsupported_module')
        low = _finite(obj.get('minScalar', default), default)
        high = _finite(obj.get('scalar', default), default)
        return _constant(max(low, high))
    if mode == 0:
        raw_scalar = obj.get('scalar', default) if isinstance(value, dict) else default if value is None else value
        sval = _finite(raw_scalar, default)
        if isinstance(raw_scalar, (int, float)) and not math.isfinite(float(raw_scalar)):
            loss(field + ' had non-finite scalar; clamped to finite default')
        return _constant(sval)
    keys = (obj.get('maxCurve') or {}).get('m_Curve') or []
    if not keys:
        loss(field + ' has no curve keys', 'unsupported_module')
        return _constant(default)
    scale = _finite(obj.get('scalar', 1), 1.0)
    knots = sorted(keys, key=lambda k: _finite(k.get('time', 0), 0.0))
    values = {_finite(k.get('time', 0), 0.0): [_finite(k.get('value', 0), 0.0)*scale]
              for k in knots if 0 <= _finite(k.get('time', 0), 0.0) <= 1}
    if any(k.get('weightedMode') for k in knots):
        loss(field + ' treats weighted tangents as unweighted')
    sampled = False
    for left, right in zip(knots, knots[1:]):
        a, b = _finite(left.get('time', 0), 0.0), _finite(right.get('time', 0), 0.0)
        if b == a:
            loss(field + ' collapses coincident keys')
            continue
        if b < 0 or a > 1:
            continue
        y0, y1 = _finite(left.get('value', 0), 0.0), _finite(right.get('value', 0), 0.0)
        slope = (y1-y0)/(b-a)
        m0 = float(left.get('outSlope', slope))
        m1 = float(right.get('inSlope', slope))
        count = 16 if m0 != slope or m1 != slope else 1
        sampled |= count > 1
        lo, hi = max(0., a), min(1., b)
        for i in range(count+1):
            t = hi if i == count else lo+(hi-lo)*i/count
            if t in values:
                continue
            u = (t-a)/(b-a)
            y = y0
            if math.isfinite(m0) and math.isfinite(m1):
                y += (y1-y0)*u*u*(3-2*u) + (b-a)*u*(1-u)*((1-u)*m0-u*m1)
            values[t] = [_finite(scale*y, 0.0)]
    if sampled:
        loss(field + ' samples Hermite or stepped spans as piecewise linear segments')
    if not values:
        values[0] = [_finite(scale*_finite(knots[0 if _finite(knots[0].get('time', 0), 0.0) > 1 else -1].get('value', 0), 0.0), 0.0)]
    return endpoints(values)


def scalar(value, default, loss, field):
    if isinstance(value, dict) and _mode(value) in (1, 2, 3):
        loss(field + ' evaluated at the beginning of the system cycle')
    return curve(value, loss, field, default)[0][1]


def bounds(value, default, loss, field):
    mode = _mode(value)
    if isinstance(value, dict) and mode == 3:
        raw_lo = value.get('minScalar', default)
        raw_hi = value.get('scalar', default)
        lo = float(raw_lo) if isinstance(raw_lo, (int, float)) else _finite(raw_lo, default)
        hi = float(raw_hi) if isinstance(raw_hi, (int, float)) else _finite(raw_hi, default)
        if not (math.isfinite(lo) and math.isfinite(hi)):
            if field == 'Lifetime':
                return lo, hi
            loss(field + ' had non-finite bounds; clamped to finite default')
            lo, hi = _finite(lo, default), _finite(hi, default)
        pair = (lo, hi)
        return min(pair), max(pair)
    if isinstance(value, dict) and mode == 0 and field == 'Lifetime':
        raw_hi = value.get('scalar', default)
        if isinstance(raw_hi, (int, float)) and not math.isfinite(float(raw_hi)):
            val = float(raw_hi)
            return val, val
    elif field == 'Lifetime' and isinstance(value, (int, float)) and not math.isfinite(float(value)):
        val = float(value)
        return val, val
    if isinstance(value, dict) and mode == 2:
        loss(field + ' uses randomized curves', 'unsupported_module')
    result = scalar(value, default, loss, field)
    return result, result


def gradient(obj, loss, field):
    state = obj.get('minMaxState', 1 if 'maxGradient' in obj else 0)
    if state not in (0, 1):
        loss(field + ' uses the upper color or gradient of a randomized selection')
    grad = obj.get('maxGradient', obj) if state in (1, 3, 4) or 'm_NumColorKeys' in obj else {}
    if grad.get('m_Mode'):
        loss(field + ' approximates fixed or perceptual blending with linear interpolation')
    rgb, alpha = {}, {}
    for values, prefix, key in ((rgb, 'ctime', 'Color'), (alpha, 'atime', 'Alpha')):
        for i in range(int(grad.get(f'm_Num{key}Keys', 0))):
            color = rgba(grad[f'key{i}'])
            t = max(0.0, min(1.0, _finite(grad[f'{prefix}{i}'], 0.0) / 65535))
            values[t] = [srgb_to_linear(max(0.0, _finite(v, 0.0))) for v in color[:3]] if key == 'Color' else [max(0.0, min(1.0, _finite(color[3], 1.0)))]
    color = rgba(obj.get('maxColor', obj)) if not grad else [1]*4
    return (endpoints(rgb or {0: [srgb_to_linear(max(0.0, _finite(v, 0.0))) for v in color[:3]]}),
            endpoints(alpha or {0: [max(0.0, min(1.0, _finite(color[3], 1.0)))]}))


def appearance(ps, main, summary, profile, loss):
    rgb, alpha = gradient(main.get('startColor', {}), loss, 'Start color')
    if len(rgb) > 2 or rgb[0][1:] != rgb[-1][1:] or len(alpha) > 2 or alpha[0][1] != alpha[-1][1]:
        loss('Start color gradient evaluated at the beginning of the system cycle')
    tint = [a*b for a, b in zip(summary['color_linear'], rgb[0][1:])]
    opacity = summary['alpha'] * alpha[0][1]
    app = dict(material=profile, color_linear=tint)
    color = ps.get('ColorModule', {})
    fade = [[0, 1], [1, 1]]
    if color.get('enabled'):
        app['color_keys'], fade = gradient(color.get('gradient', {}), loss, 'Lifetime color')
        loss('Gradient keys assume sRGB colors and linear-light interpolation')
    app['opacity'] = [[t, opacity*y] for t, y in fade]
    x = bounds(main.get('startSize', main.get('startSizeX')), 1, loss, 'Width')
    y = bounds(main.get('startSizeY'), x[1], loss, 'Height') if main.get('size3D') else x
    if main.get('size3D') and 'startSizeZ' in main:
        loss('Start size Z cannot be represented separately')
    if min(*x, *y) <= 0:
        loss('Zero or negative dimensions require visibility or mirror logic', 'unsupported_module')
        x, y = (tuple(max(v, 1e-6) for v in axis) for axis in (x, y))
    app['size_m'] = [x[1], y[1]]
    if x[0] != x[1] or y[0] != y[1]:
        app['size_min_m'] = [x[0], y[0]]
    size = ps.get('SizeModule', {})
    app['size'] = curve(size.get('curve', size.get('x')) if size.get('enabled') else 1, loss, 'Size')
    if any(v < 0 for t, v in app['size']):
        loss('Negative size samples clamped to zero')
        app['size'] = [[t, max(0, v)] for t, v in app['size']]
    if size.get('enabled') and size.get('separateAxes'):
        loss('Separate size axes use only the first curve')
    sheet = ps.get('UVModule', {})
    if sheet.get('enabled'):
        if sheet.get('mode') or sheet.get('animationType') or sheet.get('timeMode'):
            loss('Only whole-sheet lifetime grid animation is supported', 'unsupported_module')
        profile['atlas'] = [int(sheet.get('tiles'+k, sheet.get('numTiles'+k, 1))) for k in 'XY']
        frame = sheet.get('frameOverTime', sheet.get('frame'))
        if frame is None:
            loss('Missing frame curve assumes one normalized sheet traversal')
        profile['flipbook'] = dict(cycles=scalar(sheet.get('cycles', sheet.get('cycleCount')), 1, loss, 'Sheet cycles'),
                                   start=scalar(sheet.get('startFrame'), 0, loss, 'Start frame'),
                                   frame=curve(frame, loss, 'Frame') if frame is not None else [[0, 0], [1, 1]])
    return app


def motion(ps, main, loss):
    curves = {}

    def read(value, name, sign=1, default=0):
        keys = [[t, sign*v] for t, v in curve(value, loss, name, default)]
        if isinstance(value, dict) and value.get('minMaxState') in (1, 2):
            curves[name] = keys
        return keys[0][1]

    def vector(module, field, prefix='', angular=False):
        signs = (-1, -1, 1) if angular else (1, 1, -1)
        return [read(module.get(prefix+axis.upper() if prefix else axis), field+'_'+axis, sign)
                for axis, sign in zip('xyz', signs)]

    def space(module):
        return 'world' if module.get('inWorldSpace', module.get('worldSpace', 0)) else 'local'

    result = dict(gravity_modifier=read(main.get('gravityModifier'), 'gravity'))
    if result['gravity_modifier'] or 'gravity' in curves:
        loss('Gravity assumes project acceleration of -9.81 m/s^2 on world Y')
    velocity = ps.get('VelocityModule', {})
    if velocity.get('enabled'):
        result.update(linear_mps=vector(velocity, 'linear'), velocity_space=space(velocity),
                      orbital_rad_s=vector(velocity, 'orbital', 'orbital', True),
                      orbital_offset_m=[sign*scalar(velocity.get('orbitalOffset'+k), 0, loss, 'Orbit offset')
                                        for k, sign in zip('XYZ', (1, 1, -1))],
                      radial_mps=read(velocity.get('radial'), 'radial'))
        speed = velocity.get('speedModifier')
        if scalar(speed, 1, loss, 'Speed modifier') != 1 or isinstance(speed, dict) and speed.get('minMaxState'):
            loss('Velocity speed modifier needs a separate multiplier', 'unsupported_module')
    force = ps.get('ForceModule', {})
    if force.get('enabled'):
        result.update(force_mps2=vector(force, 'force'), force_space=space(force))
        if force.get('randomizePerFrame'):
            loss('Force randomization per frame is omitted')
    rotation = ps.get('RotationModule', {})
    if rotation.get('enabled'):
        spin = [0, 0, read(rotation.get('curve', rotation.get('z', rotation.get('angularVelocity'))), 'angular_z')]
        if rotation.get('separateAxes'):
            spin[:2] = [read(rotation.get(k), 'angular_'+k, -1) for k in 'xy']
        result['angular_rad_s'] = spin
    limit = ps.get('ClampVelocityModule', ps.get('LimitVelocityModule', {}))
    if limit.get('enabled'):
        result.update(limit_mps=read(limit.get('magnitude', limit.get('limit')), 'limit', default=1),
                      dampen=float(limit.get('dampen', 0)), drag=scalar(limit.get('drag'), 0, loss, 'Drag'))
        if limit.get('separateAxes'):
            loss('Per-axis speed limits require independent clamps', 'unsupported_module')
        if result['drag'] and (limit.get('multiplyDragByParticleSize') or limit.get('multiplyDragByParticleVelocity')):
            loss('Size or speed dependent drag reduced to uniform drag')
    noise = ps.get('NoiseModule', {})
    if noise.get('enabled'):
        strength = [read(noise.get('strength', noise.get('strengthX')), 'noise', default=1)]*3
        if noise.get('separateAxes'):
            strength[1:] = [scalar(noise.get('strength'+k), 1, loss, 'Noise strength '+k) for k in 'YZ']
        result.update(noise_strength=strength, noise_frequency=float(noise.get('frequency', .5)),
                      noise_scroll=scalar(noise.get('scrollSpeed'), 0, loss, 'Noise scroll'))
        loss('Noise captures strength, frequency and scroll only. Sampling, damping and remapping differ')
    if curves:
        result['curves'] = curves
    return result
