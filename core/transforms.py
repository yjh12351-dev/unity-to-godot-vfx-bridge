"""Deterministic, engine-independent sampling in a right-handed, Y-up frame.

Matrices store rows and act on column vectors. Time is in seconds. The phase
model is an explicit portable convention, not an emulation of a vendor RNG.
"""
from __future__ import annotations

import bisect
import hashlib
import math
import numpy as np

REFLECT_Z = np.diag([1., 1., -1.])
# UE5 left-handed Z-up (+X forward, +Y right, +Z up) -> IR right-handed Y-up (+X right, +Y up, -Z forward).
BASIS_UE5 = np.array([[0.0, 1.0, 0.0], [0.0, 0.0, 1.0], [-1.0, 0.0, 0.0]], dtype=float)
UE_CM_TO_M = 0.01


def change_basis(value, basis=REFLECT_Z):
    b, v = np.asarray(basis, float), np.asarray(value, float)
    if not np.allclose(b.T @ b, np.eye(3)):
        raise ValueError('An orthonormal basis is required')
    return b @ v @ b.T if v.shape == (3, 3) else b @ v


def unit(v):
    n = np.linalg.norm(v)
    if not np.isfinite(n) or n < 1e-10:
        raise ValueError('Undefined direction')
    return np.asarray(v, float) / n


def angular_in_basis(value, basis=REFLECT_Z):
    """Angular velocity is axial: reflection reverses X/Y spin, not Z spin."""
    return np.linalg.det(basis) * change_basis(value, basis)


def flipbook_frame(material, age):
    """Row-major, top-left grid. Hold the last texel just before a cycle wraps."""
    if not math.isfinite(age):
        raise ValueError('Invalid age')
    grid = material['atlas']
    total = math.prod(grid)
    if len(grid) != 2 or any(type(n) is not int or n < 1 for n in grid):
        raise ValueError('Positive integer tile counts required')
    book = material['flipbook']
    u = (book['start'] + curve(book['frame'], age) * book['cycles']) % 1
    return min(total-1, math.floor(u * total))


def unity_uv(uv, material, seconds=0.):
    """Apply Unity's transform in bottom-left space and return Godot top-left UVs."""
    scale = np.array(material.get('uv_scale', [1, 1]))
    offset = np.array(material.get('uv_offset', [0, 0]))
    scroll = np.array(material.get('uv_scroll', [0, 0]))
    u, v = np.array([uv[0], 1.-uv[1]]) * scale + offset + scroll * seconds
    return np.array([u, 1.-v])


def motion_at(layer, age, world_rotation=None):
    """Evaluate IR inputs in world space; this is not an engine simulation.

    Acceleration includes gravity once. Directional vectors use rotation, not
    parent scale. A caller with a hierarchy supplies the composed rotation.
    """
    if not math.isfinite(age):
        raise ValueError('Invalid particle age')
    m = layer.get('motion', {})
    curves = m.get('curves', {})
    def value(key, default):
        return curve(curves[key], age) if key in curves else default
    rotation = quat_matrix(layer['rotation_xyzw']) if world_rotation is None else np.asarray(world_rotation, float)
    def vector(field, prefix, space):
        values = m.get(field, [0, 0, 0])
        result = np.array([value(prefix+'_'+axis, x) for x, axis in zip(values, 'xyz')])
        return rotation @ result if m.get(space, 'local') == 'local' else result
    gravity = np.array(layer['emission'].get('acceleration_mps2', [0,0,0]), float)
    if 'gravity_modifier' in m or 'gravity' in curves:
        gravity = np.array([0, -9.81 * value('gravity', m.get('gravity_modifier', 0)), 0])
    return dict(linear_mps=vector('linear_mps','linear','velocity_space'),
                radial_mps=value('radial', m.get('radial_mps', 0)),
                orbital_rad_s=vector('orbital_rad_s','orbital','velocity_space'),
                angular_rad_s=vector('angular_rad_s','angular','rotation_space'),
                acceleration_mps2=gravity + vector('force_mps2','force','force_space'),
                limit_mps=value('limit', m.get('limit_mps')), dampen=m.get('dampen', 0))


def quaternion_in_basis(q, basis=REFLECT_Z):
    # Rotation axes are axial vectors. Reflections flip their handedness.
    x, y, z, w = unit(q)
    return np.r_[np.linalg.det(basis)*change_basis([x, y, z], basis), w]


def ue_cm_to_ir_m(vec_cm):
    """Convert a UE5 centimetre position or linear velocity to IR metres."""
    return change_basis(vec_cm, BASIS_UE5) * UE_CM_TO_M


def ue_dir_to_ir(vec):
    """Convert a UE5 direction vector to the IR right-handed Y-up frame."""
    return change_basis(vec, BASIS_UE5)


def ue_quat_to_ir(q_xyzw):
    """Convert a UE5 xyzw quaternion to the IR frame, preserving matrix similarity."""
    return quaternion_in_basis(q_xyzw, BASIS_UE5)


def ue_angular_to_ir(w_rad):
    """Convert a UE5 angular velocity (rad/s) to the IR frame with axial reflection."""
    return angular_in_basis(w_rad, BASIS_UE5)


def ue_mesh_triangle_winding(indices):
    """Flip triangle winding (a, b, c) -> (a, c, b) to compensate for det(BASIS_UE5) == -1."""
    items = list(indices)
    if not items:
        return []
    first = items[0]
    if isinstance(first, (tuple, list, np.ndarray)):
        result = []
        for tri in items:
            if len(tri) != 3:
                raise ValueError('Expected 3 indices per triangle')
            a, b, c = tri
            result.append((a, c, b))
        return result
    if len(items) % 3 != 0:
        raise ValueError('Flat triangle index buffer length must be a multiple of 3')
    flipped = []
    for i in range(0, len(items), 3):
        flipped.extend((items[i], items[i + 2], items[i + 1]))
    return flipped


def ue_uv_to_ir(u, v):
    """Flip UE5 top-left V coordinate into OBJ/IR bottom-left V space: (u, 1 - v)."""
    uf, vf = float(u), float(v)
    if not (math.isfinite(uf) and math.isfinite(vf)):
        raise ValueError('Non-finite UV coordinate')
    return (uf, 1.0 - vf)


def quat_matrix(q):
    x, y, z, w = unit(q)
    return np.array([[1-2*(y*y+z*z), 2*(x*y-z*w), 2*(x*z+y*w)],
                     [2*(x*y+z*w), 1-2*(x*x+z*z), 2*(y*z-x*w)],
                     [2*(x*z-y*w), 2*(y*z+x*w), 1-2*(x*x+y*y)]])


def euler_zxy(degrees):
    """Extrinsic Z then X then Y, expressed in the current frame."""
    x, y, z = np.radians(degrees) / 2
    c, s = math.cos, math.sin
    return (quat_matrix([0, s(y), 0, c(y)]) @ quat_matrix([s(x), 0, 0, c(x)])
            @ quat_matrix([0, 0, s(z), c(z)]))


def aim(direction, reference=(0, 1, 0)):
    """Orient local +Z. Use a repeatable tangent for vertical directions."""
    z = unit(direction)
    if abs(np.dot(z, unit(reference))) > .99999:
        # Avoid a discontinuous quarter-turn from roundoff near a vertical axis.
        reference = (1, 0, 0) if abs(z[0]) < .9 else (0, 0, 1)
    x = unit(np.cross(reference, z))
    return np.column_stack((x, np.cross(z, x), z))


def curve(keys, u):
    if len(keys) < 2 or keys[0][0] != 0 or keys[-1][0] != 1 or any(
            a[0] >= b[0] for a, b in zip(keys, keys[1:])):
        raise ValueError('Expected strictly increasing curve over [0,1]')
    if not all(math.isfinite(v) for pair in keys for v in pair):
        raise ValueError('Non-finite curve')
    u = max(0., min(u, 1.))
    i = min(len(keys) - 2, bisect.bisect_right([k[0] for k in keys], u) - 1)
    (t0, a), (t1, b) = keys[i:i+2]
    return a + (b-a)*(u-t0)/(t1-t0)


def resample(keys, count):
    if count < 2:
        raise ValueError('Two endpoints required')
    return [curve(keys, i/(count-1)) for i in range(count)]


def phase_integral(keys, u):
    """Integrate a piecewise-linear speed curve. Hold final speed after u=1."""
    if u < 0:
        raise ValueError('Negative elapsed time')
    knots = [0] + [x for x, _ in keys if 0 < x < u] + [u]
    return sum((b-a)*(curve(keys, a)+curve(keys, b))*.5 for a, b in zip(knots, knots[1:]))


def random_unit(seed, layer, index, channel=0):
    key = f'{seed}/{layer}/{index}/{channel}'.encode()
    return int.from_bytes(hashlib.sha256(key).digest()[:6], 'big') / 2**48


def phase(shape, seconds, index, count, random_value, duration=1.):
    """Open Edge includes endpoints. Closed arcs avoid duplicate seam particles."""
    if not (0 <= index < count and 0 <= random_value < 1 and duration > 0 and seconds >= 0):
        raise ValueError('Invalid phase inputs')
    mode = shape['mode']
    if mode == 'random':
        u = random_value
    elif mode == 'burst_spread':
        closed = shape['kind'] != 'edge' and shape['arc_deg'] == 360
        u = index / max(1, count - int(not closed)) if count > 1 else (0 if closed else .5)
    elif mode in ('loop', 'ping_pong'):
        t = seconds
        if 'speed_curve' in shape:
            t = duration * phase_integral(shape['speed_curve'], seconds/duration)
        f = shape.get('phase', 0) + t * shape['cycles_per_s']
        u = f % 1 if mode == 'loop' else 1 - abs((f % 2) - 1)
    else:
        raise ValueError(f'Unknown radius mode {mode}')
    step = shape['spread']
    if step and mode != 'random':
        u = min(1., math.floor(u/step + 1e-10)*step)
    return u


def sample_shape(shape, u, radial=.5, depth=.5):
    """Return local emission position and direction before any initial speed."""
    if shape.get('forward_z', 1) == -1:
        canonical = dict(shape, forward_z=1)
        pos, direction = sample_shape(canonical, u, radial, depth)
        return REFLECT_Z @ pos, REFLECT_Z @ direction
    r, kind = shape['radius_m'], shape['kind']
    theta = math.radians(shape['arc_deg']*u)
    xy = np.array([math.cos(theta), math.sin(theta), 0.])
    if kind == 'point':
        return np.zeros(3), np.array([0., 0., 1.])
    if kind == 'edge':
        return np.array([(2*u-1)*r, 0., 0.]), np.array([0., 1., 0.])
    if kind == 'box':
        half = np.asarray(shape.get('box_size_m', [2*r, 2*r, 2*r]), float) / 2
        return (2*np.asarray([u, radial, depth])-1)*half, np.array([0., 0., 1.])
    if kind == 'circle':
        inner = max(0., 1-shape.get('radius_thickness', 0.))
        distance = math.sqrt(inner*inner + (1-inner*inner)*depth)
        return r*distance*xy, xy
    if kind in ('sphere', 'hemisphere'):
        z = radial if kind == 'hemisphere' else 2*radial - 1
        direction = xy*math.sqrt(max(0., 1-z*z)) + [0., 0., z]
        inner = max(0., 1-shape.get('radius_thickness', 0.))
        distance = (inner**3 + (1-inner**3)*depth) ** (1/3)
        return r*distance*direction, direction
    if kind == 'cone':
        a = math.radians(shape['angle_deg'])
        return r*xy, xy*math.sin(a) + [0., 0., math.cos(a)]
    raise ValueError('A mesh surface sampler requires a bound target')



def birth(layer, index, seed, parent=None):
    """Compose parent and local bases before sizing. Keep shear in the result."""
    e, sh = layer['emission'], layer['shape']
    count = e['count']
    elapsed = index*e['span_s']/max(1, count-1)
    u = phase(sh, elapsed, index, count, random_unit(seed, layer['id'], index), e['span_s'] or 1.)
    pos, d = sample_shape(sh, u, random_unit(seed, layer['id'], index, 1),
                          random_unit(seed, layer['id'], index, 2))
    parent = np.eye(4) if parent is None else np.asarray(parent, float)
    basis = parent[:3, :3] @ quat_matrix(layer['rotation_xyzw']) @ np.diag(layer['scale'])
    origin = parent[:3, 3] + parent[:3, :3] @ layer['origin_m']
    spin = euler_zxy(layer['initial_euler_deg'])
    # Zero speed keeps the shape direction. A negative speed reverses motion only.
    if sh['align_to_direction']:
        spin = aim(d) @ spin
    return (e['start_s']+elapsed, origin + basis @ pos, basis @ d * e['speed_mps'], basis @ spin)


def stretch(size, velocity, camera_axis, length_scale, velocity_scale_s):
    normal = unit(camera_axis)
    v = np.asarray(velocity, float)
    projected = v - normal*np.dot(normal, v)
    height = size[1]*length_scale + np.linalg.norm(v)*velocity_scale_s
    up = unit(projected) if np.linalg.norm(projected) > 1e-8 else aim(normal)[:, 1]
    return np.column_stack((unit(np.cross(up, normal))*size[0], up*height, normal))


def pivot_center(anchor, sized_basis, pivot):
    """Pivot means anchor-to-center in local, signed full-size units."""
    return np.asarray(anchor) + np.asarray(sized_basis) @ pivot


def srgb_to_linear(x):
    return x/12.92 if x <= .04045 else ((x+.055)/1.055)**2.4


def linear_to_srgb(x):
    return x*12.92 if x <= .0031308 else 1.055*x**(1/2.4)-.055


def normalize_blend(src, dst):
    return {('one', 'one'): 'add', ('src_alpha', 'one'): 'add', ('src_alpha', 'one_minus_src_alpha'): 'alpha',
            ('one', 'one_minus_src_alpha'): 'premultiplied', ('dst_color', 'zero'): 'multiply'}[(src, dst)]


def transparent_order(layers, minimum=-128, maximum=127):
    """Map relative order to signed priority buckets; never truncate or fold distance bias."""
    priorities = sorted({layer['renderer']['priority'] for layer in layers})
    if len(priorities) > maximum - minimum + 1:
        raise ValueError('Insufficient distinct transparent priorities')
    if not priorities:
        return {}
    if priorities[0] >= minimum and priorities[-1] <= maximum:
        mapping = {p:p for p in priorities}
    else:
        first = max(minimum, min(-(len(priorities)//2), maximum-len(priorities)+1))
        mapping = {p:first+i for i,p in enumerate(priorities)}
    return {layer['id']: dict(render_priority=mapping[layer['renderer']['priority']],
                              sorting_offset=layer['renderer']['sort_bias_m'],
                              depth_write=layer['renderer']['depth_write']) for layer in layers}


def atlas_uv(uv, tile, grid, pixels):
    """Clamp an individual frame to texel centers at base level."""
    if not 0 <= tile < math.prod(grid) or any(g < 1 or p < g for p, g in zip(pixels, grid)):
        raise ValueError('Invalid atlas')
    cell = np.array([tile % grid[0], tile // grid[0]])
    margin = .5 / np.asarray(pixels)
    return np.clip((cell+np.asarray(uv))/grid, cell/grid+margin, (cell+1)/grid-margin)
