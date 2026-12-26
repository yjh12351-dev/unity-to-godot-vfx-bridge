"""Emit an editable Godot 4 particle scene from a validated, staged IR bundle."""
from __future__ import annotations

from graphlib import TopologicalSorter
import json
import math
from pathlib import Path
import posixpath
import re

import numpy as np

from core.transforms import curve, euler_zxy, motion_at, quat_matrix
from vfx_ir_bridge.uberfx import has_active_distortion, is_uberfxsg, normalize_uberfx_material


HERE = Path(__file__).parent
ZERO = (0, 0, 0)
EVENT = {'birth': (4, 'start'), 'death': (2, 'end'), 'collision': (3, 'collision')}
BLEND = {'alpha': 'blend_mix', 'add': 'blend_add', 'premultiplied': 'blend_premul_alpha', 'multiply': 'blend_mul'}
CULL = {'disabled': 'cull_disabled', 'back': 'cull_back', 'front': 'cull_front'}
ALIGN = {'local': 0, 'view': 1, 'velocity': 2, 'vertical': 3, 'horizontal': 4, 'world': 5, 'facing': 6}
REFRACT_MODE = {'radial': 0, 'directional': 1, 'flow': 2, 'glitch': 3, 'glass': 4}
COLLISION_MODE = {'rigid': 1, 'hide_on_contact': 2}


def _num(x):
    if isinstance(x, int):
        return str(x)
    if not math.isfinite(x):
        raise ValueError('Non-finite particle parameter')
    return format(x, '.9g')


def _values(items):
    return ', '.join(map(_num, items))


def _v(items):
    return f'Vector{len(items)}({_values(items)})'


def _constant(value):
    return [(0, value), (1, value)]


def _block(header, props):
    lines = [header]
    for name, value in props.items():
        if isinstance(value, bool):
            value = str(value).lower()
        elif not isinstance(value, str):
            value = _num(value)
        lines.append(f'{name} = {value}')
    return '\n'.join(lines)


def _godot_variant(value):
    if isinstance(value, bool):
        return 'true' if value else 'false'
    if isinstance(value, (int, float)):
        return _num(value)
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, (list, tuple)):
        return '[' + ', '.join(_godot_variant(item) for item in value) + ']'
    if isinstance(value, dict):
        items = (f'{json.dumps(str(k), ensure_ascii=False)}: {_godot_variant(v)}'
                 for k, v in sorted(value.items()))
        return '{' + ', '.join(items) + '}'
    raise ValueError(f'Unsupported Godot variant type: {type(value).__name__}')


class _Scene:
    def __init__(self, bundle, resources, *, scene_rel_path='effect.tscn', resource_prefix='', shader_dir=''):
        self.bundle = bundle
        self.assets = {a['id']: a for a in resources}
        self.external = {}
        self.resources = []
        self.nodes = ['[node name="Effect" type="Node3D"]']

        rel = str(scene_rel_path).replace('\\', '/')
        if (not re.fullmatch(r'[a-zA-Z0-9_./-]+\.tscn', rel) or rel.startswith('/') or '..' in rel.split('/')
                or not (self.bundle / rel).resolve().is_relative_to(self.bundle.resolve())):
            raise ValueError('Unsafe scene_rel_path')
        self.scene_rel_path = rel
        self.scene_dir = posixpath.dirname(rel)

        sdir = str(shader_dir).replace('\\', '/').strip('/')
        if sdir:
            if (not re.fullmatch(r'[a-zA-Z0-9_./-]+', sdir) or '..' in sdir.split('/')
                    or not (self.bundle / sdir).resolve().is_relative_to(self.bundle.resolve())):
                raise ValueError('Unsafe shader_dir')
        self.shader_dir = sdir

        prefix = str(resource_prefix)
        if prefix:
            if '\\' in prefix or '..' in prefix.split('/') or not prefix.startswith('res://'):
                raise ValueError('Unsafe resource_prefix')
            if not prefix.endswith('/'):
                prefix += '/'
        self.resource_prefix = prefix

    def ext(self, kind, uri, content=None):
        disk_uri = uri
        if content is not None and kind == 'Shader' and self.shader_dir and '/' not in uri:
            disk_uri = f'{self.shader_dir}/{uri}'
        if disk_uri not in self.external:
            path = self.bundle / disk_uri
            if (not re.fullmatch(r'[a-zA-Z0-9_./-]+', disk_uri) or disk_uri.startswith('/')
                    or '..' in disk_uri.split('/') or not path.resolve().is_relative_to(self.bundle.resolve())):
                raise ValueError('Unsafe emitter dependency')
            if content is not None:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(content, encoding='utf8', newline='\n')
            if not path.is_file():
                raise ValueError('Missing emitter dependency')
            if self.resource_prefix:
                scene_uri = self.resource_prefix + disk_uri
            elif self.scene_dir:
                scene_uri = posixpath.relpath(disk_uri, self.scene_dir)
            else:
                scene_uri = disk_uri
            self.external[disk_uri] = (kind, scene_uri, str(len(self.external) + 1))
        return f'ExtResource("{self.external[disk_uri][2]}")'

    def sub(self, kind, **props):
        key = f'{kind}_{len(self.resources) + 1}'
        self.resources.append(_block(f'[sub_resource type="{kind}" id="{key}"]', props))
        return f'SubResource("{key}")'

    def write(self):
        steps = len(self.external) + len(self.resources) + 1
        blocks = [f'[gd_scene load_steps={steps} format=3]']
        blocks.extend(f'[ext_resource type="{kind}" path="{scene_uri}" id="{key}"]'
                      for kind, scene_uri, key in self.external.values())
        dest = self.bundle / self.scene_rel_path
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text('\n\n'.join(blocks + self.resources + self.nodes) + '\n',
                        encoding='utf8', newline='\n')

    def curve(self, keys):
        # Godot stores separate left and right slopes even in linear tangent mode.
        slopes = [(b-a)/(u-t) for (t, a), (u, b) in zip(keys, keys[1:])]
        data = [f'{_v(point)}, {float(left)!r}, {float(right)!r}, 1, 1'
                for point, left, right in zip(keys, [0, *slopes], [*slopes, 0])]
        values = [v for t, v in keys]
        limits = ', '.join(repr(float(x)) for x in [min(0, *values), max(1, *values), 0, 1])
        return self.sub('Curve', _limits=f'[{limits}]', _data='[' + ', '.join(data) + ']', point_count=len(keys))

    def texture(self, keys):
        return self.sub('CurveTexture', curve=self.curve(keys))

    def xyz(self, keys):
        return self.sub('CurveXYZTexture', **{'curve_' + axis: self.curve(k) for axis, k in zip('xyz', keys)})

    def gradient(self, app):
        rgb = app.get('color_keys', [(0, 1, 1, 1), (1, 1, 1, 1)])
        times = sorted({k[0] for k in (*rgb, *app['opacity'])})
        colors = []
        for t in times:
            for axis, base in enumerate(app['color_linear'], 1):
                colors.append(base * curve([(k[0], k[axis]) for k in rgb], t))
            colors.append(curve(app['opacity'], t))
        grad = self.sub('Gradient', offsets=f'PackedFloat32Array({_values(times)})',
                        colors=f'PackedColorArray({_values(colors)})')
        return self.sub('GradientTexture1D', gradient=grad, width=256, use_hdr=True)

    def points(self, array):
        data = ', '.join(map(str, np.asarray(array, dtype='<f4').tobytes()))
        image = self.sub('Image', data='{"data": PackedByteArray(' + data + '), "format": "RGBFloat", '
                         '"height": 1, "mipmaps": false, "width": ' + str(len(array)) + '}')
        return self.sub('ImageTexture', image=image)


def _visibility_aabb(layer):
    """Compute a conservative local-space bounds box for the complete particle life."""
    shape = layer['shape']
    if shape['kind'] == 'box':
        half = np.asarray(shape.get('box_size_m', [0, 0, 0]), float) / 2
    elif shape['kind'] == 'edge':
        half = np.asarray([shape['radius_m'], 0, 0], float)
    else:
        half = np.asarray([shape.get('radius_m', 0)] * 3, float)
    rotation = euler_zxy(shape.get('rotation_deg', ZERO))
    offset = np.asarray(shape.get('offset_m', ZERO), float).copy()
    collision = layer.get('collision')
    if collision is not None:
        offset[1] += float(collision.get('spawn_clearance_m', 0.04))
    extent = np.abs(rotation) @ half + np.abs(offset)

    appearance = layer['appearance']
    width, height = appearance['size_m']
    size = np.asarray([width, height, max(width, height)], float) / 2
    pivot = np.abs(np.asarray(layer['renderer'].get('pivot', ZERO), float)) * np.asarray([width, height, max(width, height)])
    extent += size + pivot
    if collision is not None and 'base_size_m' in collision:
        extent += float(collision['base_size_m'])

    emission = layer['emission']
    motion = layer.get('motion', {})
    speed = max(abs(emission.get('speed_mps', 0)), abs(emission.get('speed_min_mps', 0)))
    speed += float(np.linalg.norm(motion.get('linear_mps', ZERO))) + abs(motion.get('radial_mps', 0))
    for keys in motion.get('curves', {}).values():
        speed += max(abs(value) for _, value in keys)
    acceleration = float(np.linalg.norm(emission.get('acceleration_mps2', ZERO)))
    acceleration += float(np.linalg.norm(motion.get('force_mps2', ZERO)))
    if collision is not None:
        grav_scale = abs(float(motion.get('gravity_modifier', 0.0)))
        for _, g_val in motion.get('curves', {}).get('gravity', []):
            grav_scale = max(grav_scale, abs(float(g_val)))
        acceleration += 9.81 * grav_scale
    lifetime = emission['lifetime_s']
    distance = speed * lifetime + .5 * acceleration * lifetime * lifetime
    if collision is not None and collision['mode'] == 'rigid':
        distance *= 1.0 + 0.5 * float(collision.get('bounce', 0.0))
    if _is_trail_layer(layer['renderer']):
        _, sections, section_length, trail_width, _ = _trail_settings(layer)
        distance += sections * section_length + trail_width
    extent += distance
    extent *= max(abs(value) for value in layer.get('scale', [1, 1, 1]))
    extent = np.maximum(extent + .01, .01)
    center = np.zeros(3)
    minimum = center - extent
    size = extent * 2
    return f'AABB({_values(minimum)}, {_values(size)})'


def _shape(scene, sh, p, note):
    kind, radius = sh['kind'], sh['radius_m']
    rotation = euler_zxy(sh.get('rotation_deg', ZERO))
    forward = sh.get('forward_z', 1)
    p.update(emission_shape=0, emission_shape_offset=_v(sh.get('offset_m', ZERO)),
             direction=_v(rotation @ [0, 0, forward]), spread=0)
    if kind == 'point':
        if sh.get('launch_dir') is not None:
            ld = np.asarray(sh['launch_dir'], float)
            ln = float(np.linalg.norm(ld))
            if ln > 1e-8:
                p['direction'] = _v(rotation @ (ld / ln))
        if sh.get('launch_spread_deg') is not None:
            p['spread'] = float(sh['launch_spread_deg'])
        return
    if kind == 'mesh':
        # Reliable fallback when mesh surface emission is converted without a native surface sampler.
        radius = radius if radius > 1e-4 else 0.5
        kind = 'sphere'
        note('Mesh surface emission approximated by spherical volume sampling')
    if kind in ('box', 'edge'):
        half = np.array(sh.get('box_size_m', [1]*3)) / 2 if kind == 'box' else [radius, 0, 0]
        p.update(emission_shape=3, emission_box_extents=_v(abs(rotation) @ half))
        if kind == 'edge':
            p['direction'] = _v(rotation @ [0, 1, 0])
        if sh.get('launch_dir') is not None:
            ld = np.asarray(sh['launch_dir'], float)
            ln = float(np.linalg.norm(ld))
            if ln > 1e-8:
                p['direction'] = _v(rotation @ (ld / ln))
        if sh.get('launch_spread_deg') is not None:
            p['spread'] = float(sh['launch_spread_deg'])
        if any(sh.get('rotation_deg', ZERO)):
            note('Rotated box or edge uses its local bounding box for spawning')
    else:
        # A sphere launches along its local radius even with zero extra direction
        # randomization. A separate 180-degree cone loses this correlation.
        n = 256
        rng = np.random.default_rng(0)
        phase_rad = math.radians(float(sh.get('phase', 0.0)))
        phi = phase_rad + np.arange(n) * math.radians(sh['arc_deg']) / n
        xy = np.stack([np.cos(phi), np.sin(phi), np.zeros(n)], axis=1)
        inner = 1 - sh.get('radius_thickness', 0)
        if kind in ('sphere', 'hemisphere'):
            z = rng.uniform(-1 if kind == 'sphere' else 0, 1, n) * forward
            normals = xy * np.sqrt(1-z*z)[:, None]
            normals[:, 2] = z
            points = normals * radius * np.cbrt(rng.uniform(inner**3, 1, n))[:, None]
        else:
            a = math.radians(sh['angle_deg']) if kind == 'cone' else math.pi / 2
            normals = xy * math.sin(a) + [0, 0, forward * math.cos(a)]
            points = xy * radius * np.sqrt(rng.uniform(inner**2, 1, n))[:, None]
            tb = float(sh.get('tangential_bias', 0.0))
            if kind == 'circle' and abs(tb) > 1e-5:
                tangents = np.stack([-np.sin(phi), np.cos(phi), np.zeros(n)], axis=1)
                radial_w = max(0.0, 1.0 - abs(tb))
                normals = normals * radial_w + tangents * tb
        launch_dir = sh.get('launch_dir')
        if launch_dir is not None:
            ld = np.asarray(launch_dir, float)
            ln = float(np.linalg.norm(ld))
            if ln > 1e-8:
                ld_local = rotation.T @ (ld / ln)
                if kind == 'circle':
                    normals = normals * 0.45 + ld_local[None, :] * 0.55
                else:
                    normals = normals * 0.35 + ld_local[None, :] * 0.65
        norms_len = np.linalg.norm(normals, axis=1, keepdims=True)
        normals = np.where(norms_len > 1e-8, normals / np.maximum(norms_len, 1e-8), np.array([[0.0, 0.0, float(forward)]]))
        p.update(emission_shape=5, direction=_v([0, 0, 1]), emission_point_count=n,
                 emission_point_texture=scene.points(points @ rotation.T),
                 emission_normal_texture=scene.points(normals @ rotation.T))
        if sh.get('launch_spread_deg') is not None:
            p['spread'] = float(sh['launch_spread_deg'])
        note(f'{kind} samples 256 directed spawn points with native random selection')
    if sh['mode'] != 'random' or 'speed_curve' in sh:
        note('Phase, spacing and traversal speed use random native spawn order')


def _motion(scene, layer, rotation, local, p, note):
    m = layer.get('motion', {})
    curves = m.get('curves', {})
    times = sorted({0, 1} | {t for keys in curves.values() for t, _ in keys})
    samples = [motion_at(layer, t, rotation) for t in times]
    # Gravity acts directly in simulation space. Animated velocity uses emitter axes.
    acceleration = np.array([s['acceleration_mps2'] for s in samples])
    if local:
        acceleration = acceleration @ rotation
    if any(k == 'gravity' or k.startswith('force_') for k in curves):
        note('Gravity and force curves use their lifetime-weighted mean acceleration')
    p['gravity'] = _v(np.diff(times) @ ((acceleration[:-1] + acceleration[1:]) * .5))
    for key, prop, factor in [('linear_mps', 'directional', 1), ('orbital_rad_s', 'orbit', 1/math.tau)]:
        data = np.array([s[key] for s in samples]) @ rotation * factor
        if data.any():
            p[prop + '_velocity_curve'] = scene.xyz([list(zip(times, col)) for col in data.T])
            p[prop + '_velocity_min'] = p[prop + '_velocity_max'] = 1
            if prop == 'orbit':
                note('Orbit uses Godot per-axis turns and native pivot integration')
    if 'orbital_offset_m' in m:
        offset = np.array(m['orbital_offset_m'])
        p['velocity_pivot'] = _v(rotation.T @ offset if m.get('velocity_space') == 'world' else offset)
    if 'radial' in curves:
        p['radial_velocity_curve'] = scene.texture(curves['radial'])
    p['radial_velocity_min'] = p['radial_velocity_max'] = 1 if 'radial' in curves else m.get('radial_mps', 0)
    if 'limit' in curves or 'limit_mps' in m:
        if m.get('dampen', 1) > 0:
            p['velocity_limit_curve'] = scene.texture(curves.get('limit', _constant(m.get('limit_mps', 0))))
        if 0 < m.get('dampen', 1) < 1:
            note('Velocity limit uses the native speed clamp without fractional dampening')
    if m.get('drag'):
        p['damping_min'] = p['damping_max'] = m['drag']
        note('Drag uses native speed damping')
    strength = max(map(abs, m.get('noise_strength', ZERO)))
    if strength or 'noise' in curves:
        noise = curves.get('noise', _constant(strength))
        peak = max(max(abs(v) for _, v in noise), 1e-6)
        infl = float(m.get('noise_influence', 1.0))
        p.update(turbulence_enabled=True, turbulence_noise_strength=peak,
                 turbulence_noise_scale=m.get('noise_frequency', 1),
                 turbulence_noise_speed=_v([m.get('noise_scroll', 0)]*3), turbulence_noise_speed_random=0,
                 turbulence_influence_min=infl, turbulence_influence_max=infl,
                 turbulence_influence_over_life=scene.texture([(t, abs(v)/peak) for t, v in noise]))
        note('Noise uses isotropic Godot turbulence with peak axis strength')
    initial = layer['initial_euler_deg']
    angular = np.degrees(np.array([s['angular_rad_s'] for s in samples]) @ rotation)
    if layer['renderer']['kind'] == 'mesh' or layer['renderer'].get('alignment') == 'local':
        rand_3d = np.array(layer.get('initial_euler_random_deg', ZERO), dtype=float)
        init_3d = np.array(initial, dtype=float)
        p.update(
            use_rotation_3d=True,
            rotation_3d_min=_v(init_3d - rand_3d * 0.5),
            rotation_3d_max=_v(init_3d + rand_3d * 0.5),
        )
        if angular.any():
            p['use_rotation_velocity_3d'] = True
            p['rotation_velocity_3d_min'] = p['rotation_velocity_3d_max'] = _v([1]*3)
            p['rotation_velocity_3d_curve'] = scene.xyz([list(zip(times, col)) for col in angular.T])
    else:
        angle_rand = float(layer['shape'].get('angle_random_deg', 0.0))
        p['angle_min'] = initial[2] - angle_rand * 0.5
        p['angle_max'] = initial[2] + angle_rand * 0.5
        if any(initial[:2]) or np.any(abs(angular[:, :2]) > 1e-7):
            note('Billboard spin uses the Z component only')
        if 'angular_z' in curves:
            p['angular_velocity_curve'] = scene.texture(list(zip(times, angular[:, 2])))
            p['angular_velocity_min'] = p['angular_velocity_max'] = 1
        else:
            p['angular_velocity_min'] = p['angular_velocity_max'] = angular[0, 2]


def _process(scene, layer, rotation, local, link, note):
    e, a, r = layer['emission'], layer['appearance'], layer['renderer']
    p = dict(particle_flag_inherit_emitter_scale=not local,
             initial_velocity_min=e.get('speed_min_mps', e['speed_mps']), initial_velocity_max=e['speed_mps'],
             lifetime_randomness=1-e.get('lifetime_min_s', e['lifetime_s'])/e['lifetime_s'],
             color_ramp=scene.gradient(a), scale_curve=scene.texture(a['size']))
    _shape(scene, layer['shape'], p, note)
    _motion(scene, layer, rotation, local, p, note)
    width, height = a['size_m']
    if 'size_min_m' in a:
        x, y = a['size_min_m']
        if math.isclose(x/width, y/height):
            p.update(scale_min=x/width, scale_max=1)
        else:
            p.update(use_scale_3d=True, scale_3d_min=_v([x/width, y/height, x/width]), scale_3d_max=_v([1]*3))
    if r['kind'] == 'stretched' or r.get('alignment') == 'velocity' or layer['shape']['align_to_direction']:
        p['particle_flag_align_y'] = True
        if layer['shape']['align_to_direction']:
            note('Direction alignment follows current velocity on local Y')
    if r['kind'] == 'stretched':
        speed = max(abs(e['speed_mps']), abs(e.get('speed_min_mps', 0)), 1) + e['lifetime_s'] * 10
        length = r.get('length_scale', 1)
        tip = length + speed * r.get('velocity_scale_s', 0) / height
        p.update(scale_over_velocity_min=0, scale_over_velocity_max=speed,
                 scale_over_velocity_curve=scene.xyz([_constant(1), [(0, length), (1, tip)], _constant(1)]))
        note('Velocity stretch uses a bounded speed ramp multiplied by current size')
    book = a['material'].get('flipbook')
    if book:
        if float(book.get('cycles', 1.0)) <= 1e-5:
            p.update(anim_offset_min=0.0, anim_offset_max=1.0)
        else:
            p.update(anim_offset_min=1, anim_offset_max=1, anim_offset_curve=scene.texture(book['frame']))
    if link:
        mode, when = EVENT[link['event']]
        p.update(sub_emitter_mode=mode, sub_emitter_keep_velocity=link.get('inherit_velocity', False))
        p['sub_emitter_amount_at_' + when] = link.get('count', 1)
    if 'collision' in layer:
        col = layer['collision']
        p['collision_mode'] = COLLISION_MODE[col['mode']]
        p['collision_bounce'] = float(col['bounce'])
        p['collision_friction'] = float(col['friction'])
        p['collision_use_scale'] = bool(col.get('use_scale', True))
        if 'base_size_m' in col:
            p['collision_base_size'] = float(col['base_size_m'])
        clearance = float(col.get('spawn_clearance_m', 0.04))
        if clearance:
            offset = list(layer['shape'].get('offset_m', ZERO))
            offset[1] = float(offset[1]) + clearance
            p['emission_shape_offset'] = _v(offset)
    return scene.sub('ParticleProcessMaterial', **p)


def _is_trail_layer(renderer):
    return renderer['kind'] == 'ribbon' or 'trail' in renderer


def _trail_settings(layer):
    r = layer['renderer']
    trail = r.get('trail') or {}
    lifetime = float(trail.get('lifetime_s', min(0.3, layer['emission']['lifetime_s'])))
    sections = int(trail.get('sections', 8))
    section_length = float(trail.get('section_length_m', 0.2))
    width_m = float(trail.get('width_m', layer['appearance']['size_m'][0]))
    shape = trail.get('shape', 'ribbon')
    return lifetime, sections, section_length, width_m, shape


def _trail_mesh(scene, layer, material_ref):
    _, sections, section_length, width_m, shape = _trail_settings(layer)
    if shape == 'tube':
        return scene.sub('TubeTrailMesh', radius=width_m * 0.5, sections=sections,
                         section_length=section_length, material=material_ref)
    return scene.sub('RibbonTrailMesh', size=width_m, sections=sections,
                     section_length=section_length, material=material_ref)


def _draw_uberfx(scene, layer, note):
    a, r = layer['appearance'], layer['renderer']
    mat = normalize_uberfx_material(a['material'])
    width, height = a['size_m']
    is_trail = _is_trail_layer(r)
    is_mesh = r['kind'] == 'mesh'
    mesh = None
    if not is_trail:
        if not is_mesh:
            mesh = scene.sub('QuadMesh', size=_v([width, height]))
        elif 'mesh' in r:
            from .mesh_asset import export_mesh
            asset = scene.assets[r['mesh']]
            uri = 'assets/' + asset['id'] + '.obj'
            if (asset.get('sha256') and asset['uri'] == 'assets/' + asset['sha256'] + '.obj'):
                uri = asset['uri']
            elif uri not in scene.external:
                source, dest = scene.bundle / asset['uri'], scene.bundle / uri
                if not source.resolve().is_relative_to(scene.bundle.resolve()) or not dest.resolve().is_relative_to(scene.bundle.resolve()):
                    raise ValueError('Unsafe mesh path')
                dest.parent.mkdir(parents=True, exist_ok=True)
                export_mesh(source, dest)
            mesh = scene.ext('Mesh', uri)
        else:
            kind = r.get('builtin_mesh', 'quad')
            mesh = scene.sub({'cube': 'BoxMesh', 'sphere': 'SphereMesh', 'capsule': 'CapsuleMesh',
                              'cylinder': 'CylinderMesh', 'plane': 'PlaneMesh', 'quad': 'QuadMesh'}[kind])

    blend = mat['blend']
    cull = mat.get('cull', 'disabled')
    depth = 'depth_draw_always' if r['depth_write'] else 'depth_draw_never'
    shader = (HERE / 'vfx_uberfxsg.gdshader').read_text('utf8')
    shader = shader.replace('blend_mix', BLEND[blend]).replace('depth_draw_never', depth)
    if cull in ('back', 'front'):
        shader = shader.replace('cull_disabled', CULL[cull])
    align = 'local' if (is_mesh or is_trail) else r.get('alignment', 'view')
    if not is_mesh and not is_trail and (r['kind'] == 'stretched' or layer['shape']['align_to_direction']):
        align = 'velocity'
    params_raw = mat.get('parameters') if isinstance(mat.get('parameters'), dict) else {}

    def number(name, default=0.0):
        value = params_raw.get(name, default)
        return float(value[0] if isinstance(value, (list, tuple)) and value else value)

    def vector(name, default):
        value = params_raw.get(name, default)
        if not isinstance(value, (list, tuple)) or len(value) < 2:
            return _v(default)
        return _v(value[:2])

    fade = params_raw.get('dissolve_fade_range', (0.0, 1.0))
    if not isinstance(fade, (list, tuple)) or len(fade) < 2:
        fade = (0.0, 1.0)
    params = dict(
        alignment=ALIGN[align],
        lifetime=layer['emission']['lifetime_s'],
        mesh_size=_v([width, height, width] if is_mesh else [1, 1, 1]),
        pivot=_v(r['pivot'] if is_mesh else np.array(r['pivot']) * [width, height, 1]),
        main_uv_tile=vector('main_uv_tile', (1.0, 1.0)),
        main_uv_offset=vector('main_uv_offset', (0.0, 0.0)),
        scroll_speed=vector('scroll_speed', (0.0, 0.0)),
        detail_uv_tile=vector('detail_uv_tile', (1.0, 1.0)),
        detail_uv_offset=vector('detail_uv_offset', (0.0, 0.0)),
        detail_scroll_speed=vector('detail_scroll_speed', (0.0, 0.0)),
        alpha_override_uv_tile=vector('alpha_override_uv_tile', (1.0, 1.0)),
        alpha_override_uv_offset=vector('alpha_override_uv_offset', (0.0, 0.0)),
        alpha_override_scroll_speed=vector('alpha_override_scroll_speed', (0.0, 0.0)),
        dissolve_amount=number('dissolve_amount', float(mat.get('dissolve', 0.0))),
        dissolve_softness=number('dissolve_softness', 0.08),
        dissolve_fade_start=float(fade[0]),
        dissolve_fade_end=float(fade[1]),
        dissolve_dynamic=number('dissolve_dynamic', 0.0),
        custom_data_dissolve=number('custom_data_dissolve', 0.0),
        dissolve_channel=number('dissolve_channel', 0.0),
        alpha_override_channel=number('alpha_override_channel', 3.0),
        alpha_override_enabled=number('alpha_override_enabled', 1.0 if mat.get('alpha_override') else 0.0),
        detail_noise_enabled=number('detail_noise_enabled', 1.0 if mat.get('detail_noise') else 0.0),
        distortion_strength=number('distortion_strength', 0.0),

        distortion_chromatic=number('distortion_chromatic', 0.22),
        straight_white_alpha=1.0 if mat.get('straight_white_alpha') else number('straight_white_alpha', 0.0),
        billboard_radial_feather=number('billboard_radial_feather', 0.0),
        src_alpha=1.0 if mat.get('src_alpha', True) else 0.0,
        texture_premultiplied=1.0 if mat.get('texture_premultiplied', False) else 0.0,
        material_premultiplied_output=1.0 if blend == 'premultiplied' else 0.0,
        multiply_output=1.0 if blend == 'multiply' else 0.0,
        atlas=_v(mat.get('atlas', [1, 1])),
        flipbook_enabled=1.0 if 'flipbook' in mat else 0.0,
        core_hot_boost=number('core_hot_boost', 0.0),
        core_power=number('core_power', 2.4),
        arc_sweep_enabled=number('arc_sweep_enabled', 0.0),
        arc_head_speed=number('arc_head_speed', 3.2),
        arc_tail_start=number('arc_tail_start', 0.14),
        arc_tail_speed=number('arc_tail_speed', 1.15),
        arc_softness=number('arc_softness', 0.14),
        arc_radial_boost=number('arc_radial_boost', 0.0),
    )
    if 'intensity' in params_raw and abs(number('intensity', 1.0) - 1.0) > 1e-5:
        params['intensity'] = number('intensity', 1.0)
    if is_mesh and number('fresnel_power', 0.0) > 1e-4:
        params['fresnel_power'] = number('fresnel_power', 0.0)
        params['fresnel_intensity'] = number('fresnel_intensity', 1.0)
        params['fresnel_invert'] = number('fresnel_invert', 0.0)
    if isinstance(params_raw.get('outer_tint_color'), (list, tuple)) and len(params_raw['outer_tint_color']) >= 3:
        ot = list(params_raw['outer_tint_color'])
        if len(ot) == 3:
            ot.append(1.0)
        params['outer_tint_color'] = f'Color({_values(ot[:4])})'
    if 'flipbook' in mat:
        params.update(cycles=mat['flipbook']['cycles'], start_frame=mat['flipbook']['start'])
    if 'uv_scroll' in mat and not any(params_raw.get('scroll_speed') or (0.0, 0.0)):
        params['scroll_speed'] = _v(mat['uv_scroll'])
    if 'texture' not in mat:
        raise ValueError(f'{layer["id"]}: UberFXSG material has no main texture')
    main = scene.assets[mat['texture']]
    params['main_texture'] = scene.ext('Texture2D', main['uri'])
    slot_assets = {'main_texture': main}
    for slot, uniform in (('detail_noise', 'detail_noise'), ('alpha_override', 'alpha_override_texture'), ('flow', 'flow_texture')):
        asset_id = mat.get(slot, mat['texture'])
        asset = scene.assets[asset_id]
        params[uniform] = scene.ext('Texture2D', asset['uri'])
        slot_assets[uniform] = asset
    for uniform, asset in slot_assets.items():
        if asset['encoding'] != 'srgb':
            shader = shader.replace(f'uniform sampler2D {uniform} : source_color,',
                                    f'uniform sampler2D {uniform} :')
    encodings = tuple(asset['encoding'] for asset in slot_assets.values())
    encoding = encodings[0] if len(set(encodings)) == 1 else '_'.join(encodings)
    cull_tag = f'_cull{cull}' if cull in ('back', 'front') else ''
    filename = f'vfx_uberfxsg_{blend}_{int(r["depth_write"])}_{encoding}{cull_tag}.gdshader'
    raw_priority = mat.get('render_priority', r['priority'])
    priority = min(127, max(-128, int(raw_priority)))
    if priority != raw_priority:
        note('Render priority clamped to Godot range')
    if not has_active_distortion(mat):
        params['distortion_strength'] = 0.0
    material = scene.sub('ShaderMaterial', render_priority=priority, shader=scene.ext('Shader', filename, shader),
                         **{'shader_parameter/' + k: v for k, v in params.items()})
    if is_trail:
        mesh = _trail_mesh(scene, layer, material)
    return mesh, material


def _mesh_pass(scene, layer):
    a, r = layer['appearance'], layer['renderer']
    width, height = a['size_m']
    is_mesh = r['kind'] == 'mesh'
    if not is_mesh:
        return scene.sub('QuadMesh', size=_v([width, height])), is_mesh
    if 'mesh' in r:
        from .mesh_asset import export_mesh
        asset = scene.assets[r['mesh']]
        uri = 'assets/' + asset['id'] + '.obj'
        if (asset.get('sha256') and asset['uri'] == 'assets/' + asset['sha256'] + '.obj'):
            uri = asset['uri']
        elif uri not in scene.external:
            source, dest = scene.bundle / asset['uri'], scene.bundle / uri
            if not source.resolve().is_relative_to(scene.bundle.resolve()) or not dest.resolve().is_relative_to(scene.bundle.resolve()):
                raise ValueError('Unsafe mesh path')
            dest.parent.mkdir(parents=True, exist_ok=True)
            export_mesh(source, dest)
        return scene.ext('Mesh', uri), is_mesh
    kind = r.get('builtin_mesh', 'quad')
    return scene.sub({'cube': 'BoxMesh', 'sphere': 'SphereMesh', 'capsule': 'CapsuleMesh',
                      'cylinder': 'CylinderMesh', 'plane': 'PlaneMesh', 'quad': 'QuadMesh'}[kind]), is_mesh


def _refraction_priorities(order, layers):
    entries = []
    for idx, k in enumerate(order):
        mat = layers[k]['appearance']['material']
        if mat.get('refraction'):
            raw = int(mat.get('render_priority', layers[k]['renderer']['priority']))
            entries.append((raw, idx, k))
    entries.sort()
    assigned = {}
    prev = None
    total = len(entries)
    for rank, (raw, _, k) in enumerate(entries):
        cap = max(-128, -2 - (total - 1 - rank))
        prio = max(-128, min(raw, cap))
        if prev is not None and prio <= prev:
            prio = min(-2, prev + 1)
        assigned[k] = prio
        prev = prio
    return assigned


def _parallax_priorities(order, layers, *, max_priority=-3):
    entries = []
    for idx, k in enumerate(order):
        mat = layers[k]['appearance']['material']
        if mat.get('parallax_decal'):
            raw = int(mat.get('render_priority', layers[k]['renderer']['priority']))
            entries.append((raw, idx, k))
    entries.sort()
    assigned = {}
    prev = None
    total = len(entries)
    top = min(-3, int(max_priority))
    for rank, (raw, _, k) in enumerate(entries):
        cap = max(-128, top - (total - 1 - rank))
        prio = max(-128, min(raw, cap))
        if prev is not None and prio <= prev:
            prio = min(top, prev + 1)
        assigned[k] = prio
        prev = prio
    return assigned


def _draw_parallax_decal(scene, layer, note, priority):
    a, r = layer['appearance'], layer['renderer']
    mat = a['material']
    decal = mat['parallax_decal']
    width, height = a['size_m']
    is_trail = _is_trail_layer(r)
    is_mesh = r['kind'] == 'mesh'
    mesh = None if is_trail else _mesh_pass(scene, layer)[0]

    depth = 'depth_draw_always' if r['depth_write'] else 'depth_draw_never'
    shader = (HERE / 'vfx_ground_crack_parallax.gdshader').read_text('utf8')
    shader = shader.replace('depth_draw_never', depth)

    align = 'local' if (is_mesh or is_trail) else r.get('alignment', 'horizontal')
    params_raw = mat.get('parameters') if isinstance(mat.get('parameters'), dict) else {}

    def number(name, default=0.0):
        value = params_raw.get(name, default)
        return float(value[0] if isinstance(value, (list, tuple)) and value else value)

    def vector(name, default):
        value = params_raw.get(name, default)
        if not isinstance(value, (list, tuple)) or len(value) < 2:
            return _v(default)
        return _v(value[:2])

    fade = params_raw.get('dissolve_fade_range', (0.0, 1.0))
    if not isinstance(fade, (list, tuple)) or len(fade) < 2:
        fade = (0.0, 1.0)

    ref = max(min(width, height), 1e-4)
    params = dict(
        parallax_depth=float(decal['parallax_depth']),
        parallax_uv_scale=_v([ref / max(width, 1e-4), ref / max(height, 1e-4)]),
        view_push_m=float(decal.get('view_push_m', 0.018)),
        soft_depth_range_m=float(decal.get('soft_depth_range_m', 0.04)),
        trench_glow_intensity=float(decal.get('trench_glow_intensity', 2.5)),
        cavity_darken=float(decal.get('cavity_darken', 0.65)),
        channel_packed_rgb=1.0 if decal.get('channel_packed_rgb', True) else 0.0,
        alignment=ALIGN[align],
        lifetime=layer['emission']['lifetime_s'],
        mesh_size=_v([width, height, width] if is_mesh else [1, 1, 1]),
        pivot=_v(r['pivot'] if is_mesh else np.array(r['pivot']) * [width, height, 1]),
        main_uv_tile=vector('main_uv_tile', tuple(mat.get('uv_scale', (1.0, 1.0)))),
        main_uv_offset=vector('main_uv_offset', tuple(mat.get('uv_offset', (0.0, 0.0)))),
        scroll_speed=vector('scroll_speed', tuple(mat.get('uv_scroll', (0.0, 0.0)))),
        detail_uv_tile=vector('detail_uv_tile', (1.0, 1.0)),
        detail_uv_offset=vector('detail_uv_offset', (0.0, 0.0)),
        detail_scroll_speed=vector('detail_scroll_speed', (0.0, 0.0)),
        alpha_override_uv_tile=vector('alpha_override_uv_tile', (1.0, 1.0)),
        alpha_override_uv_offset=vector('alpha_override_uv_offset', (0.0, 0.0)),
        alpha_override_scroll_speed=vector('alpha_override_scroll_speed', (0.0, 0.0)),
        dissolve_amount=number('dissolve_amount', float(mat.get('dissolve', 0.0))),
        dissolve_softness=number('dissolve_softness', 0.08),
        dissolve_fade_start=float(fade[0]),
        dissolve_fade_end=float(fade[1]),
        dissolve_dynamic=number('dissolve_dynamic', 0.0),
        custom_data_dissolve=number('custom_data_dissolve', 0.0),
        dissolve_channel=number('dissolve_channel', 0.0),
        alpha_override_channel=number('alpha_override_channel', 3.0),
        detail_noise_enabled=number('detail_noise_enabled', 1.0 if mat.get('detail_noise') else 0.0),
        alpha_override_enabled=number('alpha_override_enabled', 1.0 if mat.get('alpha_override') else 0.0),
    )

    encodings = []
    for slot, uniform, has_srgb in (
        ('texture', 'main_texture', True),
        ('detail_noise', 'detail_noise', False),
        ('alpha_override', 'alpha_override_texture', True),
    ):
        asset_id = mat.get(slot)
        if not asset_id:
            continue
        asset = scene.assets[asset_id]
        params[uniform] = scene.ext('Texture2D', asset['uri'])
        if has_srgb:
            encodings.append(asset['encoding'])
            if asset['encoding'] != 'srgb':
                shader = shader.replace(f'uniform sampler2D {uniform} : source_color, ',
                                        f'uniform sampler2D {uniform} : ')
    if not encodings:
        encoding = 'srgb'
    else:
        encoding = encodings[0] if len(set(encodings)) == 1 else '_'.join(encodings)
    filename = f'vfx_ground_crack_parallax_{int(r["depth_write"])}_{encoding}.gdshader'
    raw_priority = int(mat.get('render_priority', r['priority']))
    if priority != raw_priority:
        note('Parallax decal render priority adjusted to draw beneath refraction and glow layers')
    material = scene.sub('ShaderMaterial', render_priority=priority, shader=scene.ext('Shader', filename, shader),
                         **{'shader_parameter/' + k: v for k, v in params.items()})
    if is_trail:
        mesh = _trail_mesh(scene, layer, material)
    return mesh, material


def _draw_refract(scene, layer, note, priority):
    a, r = layer['appearance'], layer['renderer']
    mat = a['material']
    refrac = mat['refraction']
    width, height = a['size_m']
    is_trail = _is_trail_layer(r)
    is_mesh = r['kind'] == 'mesh'
    mesh = None if is_trail else _mesh_pass(scene, layer)[0]

    depth = 'depth_draw_always' if r['depth_write'] else 'depth_draw_never'
    shader = (HERE / 'vfx_refract.gdshader').read_text('utf8')
    shader = shader.replace('depth_draw_never', depth)

    align = 'local' if (is_mesh or is_trail) else r.get('alignment', 'view')
    if not is_mesh and not is_trail and (r['kind'] == 'stretched' or layer['shape']['align_to_direction']):
        align = 'velocity'
    params_raw = mat.get('parameters') if isinstance(mat.get('parameters'), dict) else {}

    def number(name, default=0.0):
        value = params_raw.get(name, default)
        return float(value[0] if isinstance(value, (list, tuple)) and value else value)

    def vector(name, default):
        value = params_raw.get(name, default)
        if not isinstance(value, (list, tuple)) or len(value) < 2:
            return _v(default)
        return _v(value[:2])

    fade = params_raw.get('dissolve_fade_range', (0.0, 1.0))
    if not isinstance(fade, (list, tuple)) or len(fade) < 2:
        fade = (0.0, 1.0)

    params = dict(
        refract_mode=REFRACT_MODE[refrac['mode']],
        refract_strength=float(refrac['strength']),
        distortion_chromatic=float(refrac.get('chromatic_aberration', number('distortion_chromatic', 0.35))),
        rim_energy=float(refrac.get('rim_energy', 0.3)),
        depth_reject_enabled=1.0 if refrac.get('depth_reject', True) else 0.0,
        alignment=ALIGN[align],
        lifetime=layer['emission']['lifetime_s'],
        mesh_size=_v([width, height, width] if is_mesh else [1, 1, 1]),
        pivot=_v(r['pivot'] if is_mesh else np.array(r['pivot']) * [width, height, 1]),
        main_uv_tile=vector('main_uv_tile', tuple(mat.get('uv_scale', (1.0, 1.0)))),
        main_uv_offset=vector('main_uv_offset', tuple(mat.get('uv_offset', (0.0, 0.0)))),
        scroll_speed=vector('scroll_speed', tuple(mat.get('uv_scroll', (0.0, 0.0)))),
        detail_uv_tile=vector('detail_uv_tile', (1.0, 1.0)),
        detail_uv_offset=vector('detail_uv_offset', (0.0, 0.0)),
        detail_scroll_speed=vector('detail_scroll_speed', (0.0, 0.0)),
        alpha_override_uv_tile=vector('alpha_override_uv_tile', (1.0, 1.0)),
        alpha_override_uv_offset=vector('alpha_override_uv_offset', (0.0, 0.0)),
        alpha_override_scroll_speed=vector('alpha_override_scroll_speed', (0.0, 0.0)),
        dissolve_amount=number('dissolve_amount', float(mat.get('dissolve', 0.0))),
        dissolve_softness=number('dissolve_softness', 0.08),
        dissolve_fade_start=float(fade[0]),
        dissolve_fade_end=float(fade[1]),
        dissolve_dynamic=number('dissolve_dynamic', 0.0),
        custom_data_dissolve=number('custom_data_dissolve', 0.0),
        dissolve_channel=number('dissolve_channel', 0.0),
        alpha_override_channel=number('alpha_override_channel', 3.0),
        detail_noise_enabled=number('detail_noise_enabled', 1.0 if mat.get('detail_noise') else 0.0),
        alpha_override_enabled=number('alpha_override_enabled', 1.0 if mat.get('alpha_override') else 0.0),
        flow_enabled=1.0 if mat.get('flow') else 0.0,
        distortion_strength=number('distortion_strength', 0.0) if mat.get('flow') else 0.0,
        straight_white_alpha=1.0 if mat.get('straight_white_alpha') else number('straight_white_alpha', 0.0),
        billboard_radial_feather=number('billboard_radial_feather', 0.0),
        texture_premultiplied=1.0 if mat.get('texture_premultiplied', False) else 0.0,
        atlas=_v(mat.get('atlas', [1, 1])),
        flipbook_enabled=1.0 if 'flipbook' in mat else 0.0,
        arc_sweep_enabled=number('arc_sweep_enabled', 0.0),
        arc_head_speed=number('arc_head_speed', 3.2),
        arc_tail_start=number('arc_tail_start', 0.14),
        arc_tail_speed=number('arc_tail_speed', 1.15),
        arc_softness=number('arc_softness', 0.14),
    )
    if 'flipbook' in mat:
        params.update(cycles=mat['flipbook']['cycles'], start_frame=mat['flipbook']['start'])

    encodings = []
    for slot, uniform, has_srgb in (
        ('texture', 'main_texture', True),
        ('detail_noise', 'detail_noise', False),
        ('alpha_override', 'alpha_override_texture', True),
        ('flow', 'flow_texture', False),
    ):
        asset_id = mat.get(slot)
        if not asset_id:
            continue
        asset = scene.assets[asset_id]
        params[uniform] = scene.ext('Texture2D', asset['uri'])
        if has_srgb:
            encodings.append(asset['encoding'])
            if asset['encoding'] != 'srgb':
                shader = shader.replace(f'uniform sampler2D {uniform} : source_color, ',
                                        f'uniform sampler2D {uniform} : ')
    if not encodings:
        encoding = 'srgb'
    else:
        encoding = encodings[0] if len(set(encodings)) == 1 else '_'.join(encodings)
    filename = f'vfx_refract_{int(r["depth_write"])}_{encoding}.gdshader'
    raw_priority = int(mat.get('render_priority', r['priority']))
    if priority != raw_priority:
        note('Refraction render priority adjusted to draw before additive glow layers')
    material = scene.sub('ShaderMaterial', render_priority=priority, shader=scene.ext('Shader', filename, shader),
                         **{'shader_parameter/' + k: v for k, v in params.items()})
    if is_trail:
        mesh = _trail_mesh(scene, layer, material)
    return mesh, material


def _draw(scene, layer, note, special_priority=None):
    a, r = layer['appearance'], layer['renderer']
    mat = a['material']
    if mat.get('parallax_decal'):
        return _draw_parallax_decal(scene, layer, note, special_priority if special_priority is not None else -3)
    if mat.get('refraction'):
        return _draw_refract(scene, layer, note, special_priority if special_priority is not None else -2)
    if is_uberfxsg(mat):
        return _draw_uberfx(scene, layer, note)
    width, height = a['size_m']
    is_trail = _is_trail_layer(r)
    is_mesh = r['kind'] == 'mesh'
    mesh = None
    if not is_trail:
        if not is_mesh:
            mesh = scene.sub('QuadMesh', size=_v([width, height]))
        elif 'mesh' in r:
            from .mesh_asset import export_mesh
            asset = scene.assets[r['mesh']]
            uri = 'assets/' + asset['id'] + '.obj'
            if (asset.get('sha256') and asset['uri'] == 'assets/' + asset['sha256'] + '.obj'):
                # The converter has already emitted a geometry-only OBJ; keep its digest path.
                uri = asset['uri']
            elif uri not in scene.external:
                source, dest = scene.bundle / asset['uri'], scene.bundle / uri
                if not source.resolve().is_relative_to(scene.bundle.resolve()) or not dest.resolve().is_relative_to(scene.bundle.resolve()):
                    raise ValueError('Unsafe mesh path')
                dest.parent.mkdir(parents=True, exist_ok=True)
                export_mesh(source, dest)
            mesh = scene.ext('Mesh', uri)
        else:
            kind = r.get('builtin_mesh', 'quad')
            mesh = scene.sub({'cube': 'BoxMesh', 'sphere': 'SphereMesh', 'capsule': 'CapsuleMesh',
                              'cylinder': 'CylinderMesh', 'plane': 'PlaneMesh', 'quad': 'QuadMesh'}[kind])
    blend = mat['blend']
    cull = mat.get('cull', 'disabled')
    depth = 'depth_draw_always' if r['depth_write'] else 'depth_draw_never'
    shader = (HERE / 'vfx_uber.gdshader').read_text('utf8')
    shader = shader.replace('blend_mix', BLEND[blend]).replace('depth_draw_never', depth)
    if cull in ('back', 'front'):
        shader = shader.replace('cull_disabled', CULL[cull])
    if blend == 'add':
        shader = shader.replace(
            'ALBEDO = rgb;\n    EMISSION = rgb;\n    ALPHA = opacity;',
            'if (!src_alpha) {\n        rgb *= opacity;\n    }\n    ALBEDO = rgb;\n    EMISSION = rgb;\n    ALPHA = src_alpha ? opacity : 1.0;',
        )
    elif blend == 'premultiplied':
        shader = shader.replace(
            'ALBEDO = rgb;\n    EMISSION = rgb;',
            'rgb *= opacity;\n    ALBEDO = rgb;\n    EMISSION = rgb;',
        )
    elif blend == 'multiply':
        shader = shader.replace(
            'ALBEDO = rgb;\n    EMISSION = rgb;',
            'rgb = mix(vec3(1.0), rgb, opacity);\n    ALBEDO = rgb;\n    EMISSION = vec3(0.0);',
        )
        note('Multiply fades to white with particle opacity')
    align = 'local' if (is_mesh or is_trail) else r.get('alignment', 'view')
    if not is_mesh and not is_trail and (r['kind'] == 'stretched' or layer['shape']['align_to_direction']):
        align = 'velocity'
    params_raw = mat.get('parameters') if isinstance(mat.get('parameters'), dict) else {}
    params = dict(alignment=ALIGN[align], lifetime=layer['emission']['lifetime_s'],
                  mesh_size=_v([width, height, width] if is_mesh else [1]*3),
                  pivot=_v(r['pivot'] if is_mesh else np.array(r['pivot']) * [width, height, 1]),
                  atlas=_v(mat.get('atlas', [1, 1])), src_alpha=mat.get('src_alpha', True),
                  texture_premultiplied=mat.get('texture_premultiplied', False), dissolve=mat.get('dissolve', 0))
    if 'intensity' in params_raw and abs(float(params_raw['intensity']) - 1.0) > 1e-5:
        params['intensity'] = float(params_raw['intensity'])
    if mat.get('straight_white_alpha') or float(params_raw.get('straight_white_alpha', 0.0)) > 0.5:
        params['straight_white_alpha'] = 1.0
    if is_mesh and float(params_raw.get('fresnel_power', 0.0)) > 1e-4:
        params['fresnel_power'] = float(params_raw['fresnel_power'])
        params['fresnel_intensity'] = float(params_raw.get('fresnel_intensity', 1.0))
        params['fresnel_invert'] = float(params_raw.get('fresnel_invert', 0.0))
    for key in ('uv_scale', 'uv_offset', 'uv_scroll'):
        if key in mat:
            params[key] = _v(mat[key])
    if mat.get('uv_scroll'):
        note('UV scroll uses particle age in seconds at maximum lifetime')
    if 'flipbook' in mat:
        params.update(cycles=mat['flipbook']['cycles'], start_frame=mat['flipbook']['start'])
    encoding = 'srgb'
    if 'texture' in mat:
        texture = scene.assets[mat['texture']]
        params['main_texture'] = scene.ext('Texture2D', texture['uri'])
        encoding = texture['encoding']
        if encoding != 'srgb':
            shader = shader.replace('source_color, ', '')
    cull_tag = f'_cull{cull}' if cull in ('back', 'front') else ''
    filename = f'vfx_{blend}_{int(r["depth_write"])}_{encoding}{cull_tag}.gdshader'
    priority = min(127, max(-128, r['priority']))
    if priority != r['priority']:
        note('Render priority clamped to Godot range')
    material = scene.sub('ShaderMaterial', render_priority=priority, shader=scene.ext('Shader', filename, shader),
                         **{'shader_parameter/' + k: v for k, v in params.items()})
    if is_trail:
        mesh = _trail_mesh(scene, layer, material)
    return mesh, material


def _timing(scene, e, child, note):
    life, count, span = e['lifetime_s'], e['count'], e['span_s']
    loop, rate = e.get('loop', False), e.get('rate_per_s', 0)
    bursts = e.get('bursts', [])
    start = max(e['start_s'], e.get('delay_s', 0) + (bursts[0]['time_s'] if bursts and not rate else 0))
    capacity = min(e.get('capacity', max(count, round(life * rate)) if loop else count), 1000000)
    if e.get('capacity', count) > 1000000:
        note('Particle capacity limited to one million slots')
    if e.get('capacity', count) < count and not span:
        note('Burst clipped to particle capacity')
    duration = e.get('duration_s', span or life)
    awake = e.get('play_on_awake', True)
    timing = dict(amount=min(count, capacity), lifetime=life, one_shot=not loop, emitting=awake,
                  explosiveness=1, fixed_fps=60, interpolate=False)
    if 'speed_scale' in e and abs(float(e['speed_scale']) - 1.0) > 1e-6:
        timing['speed_scale'] = float(e['speed_scale'])
    if float(e.get('preprocess_s', 0.0)) > 1e-6:
        timing['preprocess'] = float(e['preprocess_s'])
    if child:
        if start or loop:
            note('Sub-emitter timing follows parent events without its own delay or loop')
        timing.update(amount=capacity, emitting=False, one_shot=False)
        return timing
    # GPUParticles3D spreads N births over (N-1)/N of a lifetime at explosiveness zero.
    natural = life * (count-1)/count
    custom = len(bursts) > 1 or bool(rate and bursts) or (loop and duration != life and not rate)
    if rate and not bursts and loop:
        timing.update(amount=min(capacity, max(1, round(life * rate))), explosiveness=0)
        if timing['amount'] != rate * life:
            note('Continuous rate rounds to whole live slots per lifetime and respects capacity')
    elif rate or span > natural or (span and count > capacity):
        custom = True
    elif span and natural:
        timing['explosiveness'] = 1-span/natural
    if start or custom:
        script = 'emission_schedule.gd'
        timing.update(emitting=False, script=scene.ext('Script', script, (HERE / script).read_text('utf8')),
                      autoplay=awake, delay_seconds=start)
        if custom:
            if not bursts and not rate:
                bursts = [dict(time_s=i*span/max(1, count-1), count=1) for i in range(count)] if span else [dict(time_s=0, count=count)]
            delay = e.get('delay_s', max(0, start - bursts[0]['time_s']) if bursts and not rate else start)
            if loop and 'capacity' in e:
                timing['amount'] = capacity
            timing.update(one_shot=False, delay_seconds=delay, cycle_seconds=duration,
                          repeat_cycle=loop, rate=rate,
                          burst_times='PackedFloat32Array(' + _values(b['time_s'] for b in bursts) + ')',
                          burst_counts='PackedInt32Array(' + _values(b['count'] for b in bursts) + ')')
        note('Emission schedule is quantized to scene process frames')
    return timing


def _shader_hint(layer):
    mat = layer['appearance']['material']
    r = layer['renderer']
    e = layer['emission']
    params = mat.get('parameters') if isinstance(mat.get('parameters'), dict) else {}
    non_rendered = r['kind'] == 'none' or (r.get('enabled', True) is False) or (e.get('enabled', True) is False)
    fresnel_active = r['kind'] == 'mesh' and float(params.get('fresnel_power', 0.0)) > 1e-4
    if non_rendered:
        primitive = 'none'
    elif mat.get('parallax_decal'):
        primitive = 'parallax_decal'
    elif mat.get('refraction'):
        primitive = 'refraction'
    elif _is_trail_layer(r):
        primitive = 'trail'
    elif fresnel_active:
        primitive = 'fresnel'
    elif is_uberfxsg(mat):
        primitive = 'uberfxsg'
    else:
        primitive = 'unity'
    hint = dict(
        shader_primitive=primitive,
        blend=mat['blend'],
        cull=mat.get('cull', 'disabled'),
        depth_write=bool(r['depth_write']),
    )
    if fresnel_active:
        hint['fresnel_power'] = float(params['fresnel_power'])
    if mat.get('straight_white_alpha') or float(params.get('straight_white_alpha', 0.0)) > 0.5:
        hint['straight_white_alpha'] = True
    if 'intensity' in params and abs(float(params['intensity']) - 1.0) > 1e-5:
        hint['intensity'] = float(params['intensity'])
    if mat.get('refraction'):
        hint['refraction_mode'] = mat['refraction']['mode']
    if _is_trail_layer(r):
        hint['trail_shape'] = (r.get('trail') or {}).get('shape', 'ribbon')
    return hint


def emit_native(
    ir: dict,
    bundle: Path,
    *,
    scene_rel_path: str = 'effect.tscn',
    resource_prefix: str = '',
    shader_dir: str = '',
    strict: bool = False,
) -> dict:
    """Write a Godot 4 particle scene and its dependencies. Return paths relative to Effect."""
    layers = {l['id']: l for l in ir['layers']}
    paths, rotations, children = {}, {}, set()
    active_links = {}
    result = dict(nodes=paths, mapped={}, approximations=[], contracts=[], shader_hints={})
    for name, layer in layers.items():
        if not re.fullmatch('[A-Za-z][A-Za-z0-9_-]*', name):
            raise ValueError('Invalid emitter id')
        def block(kind, detail):
            result['contracts'].append(dict(layer=name, kind=kind, detail=detail))
        if layer['shape']['kind'] == 'mesh' and strict:
            block('target_mesh', 'Mesh surface emission requires a surface sampler')
        if 'shader' in layer['appearance']['material']:
            if strict:
                block('unsupported_module', 'Custom source shader requires a material translation')
            else:
                result['approximations'].append(dict(layer=name, detail='Custom source shader approximated by native Godot shader template'))
        if len(layer['sub_emitters']) > 1:
            if strict:
                block('unsupported_module', 'GPUParticles3D supports one outgoing sub-emitter')
            else:
                result['approximations'].append(dict(layer=name, detail='Additional outgoing sub-emitters omitted; GPUParticles3D supports one'))
        chosen_link = None
        for link in layer['sub_emitters']:
            bad = False
            if link['event'] in ('collision', 'trigger'):
                if strict:
                    block('collider', 'Contact events require a collision host')
                else:
                    result['approximations'].append(dict(layer=name, detail='Contact sub-emitter skipped without collision host'))
                bad = True
            if link.get('probability', 1) != 1:
                if strict:
                    block('driver', 'Probabilistic sub-emitter requires an event driver')
                else:
                    result['approximations'].append(dict(layer=name, detail='Sub-emitter probability approximated as deterministic emit'))
            if link['layer'] in children:
                if strict:
                    block('driver', 'Shared sub-emitter requires independent event ownership')
                else:
                    result['approximations'].append(dict(layer=name, detail='Shared sub-emitter skipped; Godot requires unique child ownership'))
                bad = True
            if link.get('count', 1) > 32:
                if strict:
                    block('driver', 'Sub-emitter burst exceeds the supported native event budget')
                else:
                    result['approximations'].append(dict(layer=name, detail='Sub-emitter burst count clamped to 32 for Godot GPUParticles3D'))
            if not bad and chosen_link is None:
                chosen_link = dict(link)
                if chosen_link.get('count', 1) > 32:
                    chosen_link['count'] = 32
                children.add(chosen_link['layer'])
        if chosen_link is not None:
            active_links[name] = chosen_link
    if result['contracts']:
        return result
    order = list(TopologicalSorter({k: [l['parent']] if 'parent' in l else [] for k, l in layers.items()}).static_order())
    for k in order:
        layer = layers[k]
        parent = layer.get('parent')
        paths[k] = paths[parent] + '/' + k if parent else k
        rotations[k] = rotations.get(parent, np.eye(3)) @ quat_matrix(layer['rotation_xyzw'])
    refract_priorities = _refraction_priorities(order, layers)
    parallax_cap = min(-3, min(refract_priorities.values(), default=-2) - 1)
    parallax_priorities = _parallax_priorities(order, layers, max_priority=parallax_cap)
    bundle = Path(bundle)
    bundle.mkdir(parents=True, exist_ok=True)
    scene = _Scene(bundle, ir['resources'], scene_rel_path=scene_rel_path,
                   resource_prefix=resource_prefix, shader_dir=shader_dir)
    total_slots = 0
    for k in order:
        layer = layers[k]
        e, r, material = layer['emission'], layer['renderer'], layer['appearance']['material']
        def note(detail):
            result['approximations'].append(dict(layer=k, detail=detail))
        local = e.get('simulation_space', 'local') == 'local'
        link = active_links.get(k)
        is_trail = _is_trail_layer(r)
        renderer_disabled = r['kind'] == 'none' or (r.get('enabled', True) is False)
        system_disabled = e.get('enabled', True) is False
        non_rendered = renderer_disabled or system_disabled
        mapped = ['GPUParticles3D', 'ParticleProcessMaterial', 'GradientTexture1D', 'CurveTexture']
        if not non_rendered:
            mapped.extend(['ShaderMaterial', layer['shape']['kind'], r['kind'], material['blend'], 'transform'])
            mapped.extend(key for key in ('texture', 'atlas', 'flipbook', 'uv_scroll', 'dissolve', 'refraction', 'parallax_decal') if key in material)
        else:
            mapped.extend([layer['shape']['kind'], r['kind'], 'transform'])
        if 'collision' in layer:
            mapped.append('collision')
        mapped.extend(key for key in layer.get('motion', {}) if key not in ('curves', 'dampen'))
        if not non_rendered:
            if is_trail:
                _, _, _, _, trail_shape = _trail_settings(layer)
                mapped.append('TubeTrailMesh' if trail_shape == 'tube' else 'RibbonTrailMesh')
            elif r['kind'] != 'mesh':
                mapped.append('QuadMesh')
        if any(scale != 1 for scale in layer['scale']) and not local:
            note('World simulation uses Godot emitter scale inheritance')
        props = dict(position=_v(layer['origin_m']), quaternion=f'Quaternion({_values(layer["rotation_xyzw"])})',
                     scale=_v(layer['scale']), local_coords=local, use_fixed_seed=True, seed=ir['seed'],
                     cast_shadow=0, sorting_offset=r['sort_bias_m'], visibility_aabb=_visibility_aabb(layer))
        if is_trail and not non_rendered:
            trail_lifetime, _, _, _, _ = _trail_settings(layer)
            props['trail_enabled'] = True
            props['trail_lifetime'] = trail_lifetime
        props.update(_timing(scene, e, k in children, note))
        if non_rendered:
            # Never set visible = false on GPUParticles3D because Godot cascades visibility to children,
            # and never set draw_passes = 0 (Godot 4.x rejects p_count < 1). Omitting draw_pass_1 and
            # material_override suppresses rendering cleanly with zero engine errors while keeping children visible.
            if system_disabled or link is None:
                props['emitting'] = False
                if 'autoplay' in props:
                    props['autoplay'] = False
        total_slots += props['amount']
        if total_slots > 50000:
            raise ValueError('Total GPU slot capacity exceeds the native scene budget')
        if link:
            mapped.append('sub_emitter_' + link['event'])
            if link['event'] == 'birth':
                note('Native at-start events can miss the first tick on cold GPU startup; verify child population')
            elif link['event'] == 'death':
                note('Native at-end events may fire on adjacent ticks; check the child population and capacity')
            relative = posixpath.relpath(paths[link['layer']], paths[k])
            props['sub_emitter'] = f'NodePath("{relative}")'
        props['process_material'] = _process(scene, layer, rotations[k], local, link, note)
        if not non_rendered:
            special_prio = parallax_priorities.get(k) if material.get('parallax_decal') else refract_priorities.get(k)
            props['draw_pass_1'], props['material_override'] = _draw(scene, layer, note, special_prio)
        parent = paths.get(layer.get('parent'), '.')
        scene.nodes.append(_block(f'[node name="{k}" type="GPUParticles3D" parent="{parent}"]', props))
        result['mapped'][k] = mapped
        result['shader_hints'][k] = _shader_hint(layer)
    cues = ir.get('companion_events') or []
    if cues:
        if 'CompanionCueEmitter' in layers:
            raise ValueError('Layer ID conflicts with reserved CompanionCueEmitter node')
        cue_script = 'vfx_cue_emitter.gd'
        cue_props = dict(
            script=scene.ext('Script', cue_script, (HERE / cue_script).read_text('utf8')),
            cues=_godot_variant(cues),
            cycle_seconds=ir['window_s'],
            loop=any(l['emission'].get('loop', False) for l in ir['layers']),
        )
        scene.nodes.append(_block('[node name="CompanionCueEmitter" type="Node" parent="."]', cue_props))
    scene.write()
    return result
