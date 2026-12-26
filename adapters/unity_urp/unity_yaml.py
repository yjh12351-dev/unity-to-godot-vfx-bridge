"""Read bounded Unity Force Text particle systems without executing project code."""
from __future__ import annotations

from copy import deepcopy
from hashlib import sha256
import math
from pathlib import Path
import re

import numpy as np

from core.adapter_base import effective_layer_end_times
from core.transforms import change_basis, quat_matrix, quaternion_in_basis, unit
from core.validation import validate
from vfx_ir_bridge.uberfx import normalize_uberfx_material
from .shuriken_curves import appearance, bounds, curve, gradient, motion, scalar
from .unity_assets import (Assets, MAX_YAML_BYTES, _check_link, documents, file_id, parse_material, reference_kind,
                           read_limited, safe_path)


SHAPES = {0: 'sphere', 1: 'sphere', 2: 'hemisphere', 3: 'hemisphere', 4: 'cone', 5: 'box',
          6: 'mesh', 7: 'cone', 8: 'cone', 9: 'cone', 10: 'circle', 11: 'circle',
          12: 'edge', 13: 'mesh', 14: 'mesh', 15: 'box', 16: 'box'}
UNSUPPORTED_SHAPES = {
    7: 'Cone shell sampling is not represented by the IR',
    8: 'Cone volume sampling is not represented by the IR',
    9: 'Cone volume shell sampling is not represented by the IR',
    15: 'Box shell sampling is not represented by the IR',
    16: 'Box edge sampling is not represented by the IR',
}

MODES = ('random', 'loop', 'ping_pong', 'burst_spread')
MODULES = {'InitialModule', 'ShapeModule', 'EmissionModule', 'SizeModule', 'ColorModule', 'UVModule',
           'SubModule', 'CustomDataModule', 'ClampVelocityModule', 'LimitVelocityModule', 'VelocityModule', 'ForceModule',
           'RotationModule', 'NoiseModule', 'TrailModule'}


def _finite_float(value, default=0.0):
    try:
        num = float(value)
    except (TypeError, ValueError):
        return float(default)
    return num if math.isfinite(num) else float(default)


def _vec(obj, default=0):
    return [_finite_float(obj.get(k, default), default) for k in 'xyz']


def _shape(module, loss):
    if not module.get('enabled'):
        module = {}
    code = int(module.get('type', module.get('shapeType', 0)))
    kind = SHAPES.get(code, 'point') if module else 'point'
    if code not in SHAPES:
        loss('Unsupported shape requires an emission sampler', 'unsupported_module')
    if kind == 'mesh':
        loss('Shape requires a mesh sampler', 'target_mesh')
    if code in UNSUPPORTED_SHAPES:
        loss(UNSUPPORTED_SHAPES[code], 'unsupported_module')
    if code in (8, 9, 15, 16):
        loss('Cone volume depth or box boundary sampling is omitted')

    if any(module.get(k) for k in ('randomDirectionAmount', 'sphericalDirectionAmount', 'randomPositionAmount')):
        loss('Shape direction and position randomization are omitted')
    if file_id(module.get('m_Texture')):
        loss('Shape texture sampling is unsupported', 'external_resource')
    radius = module.get('radius', 0)
    arc = module.get('arc', 360)
    drive = radius if kind == 'edge' else arc
    drive = drive if isinstance(drive, dict) else {}
    prefix = 'radius' if kind == 'edge' else 'arc'
    mode = int(drive.get('mode', module.get(prefix + 'Mode', 0)))
    if not 0 <= mode < len(MODES):
        raise ValueError('Invalid shape mode')
    speed = drive.get('speed', module.get(prefix + 'Speed', 1))
    radius_val = _finite_float(radius.get('value', radius.get('scalar', 0)) if isinstance(radius, dict) else radius, 0.0)
    arc_val = _finite_float(arc.get('value', 360) if isinstance(arc, dict) else arc, 360.0)
    angle_val = _finite_float(module.get('angle', 0), 0.0)
    shape = dict(kind=kind, forward_z=-1, radius_m=max(0.0, radius_val),
                 arc_deg=max(0.0, min(360.0, arc_val)),
                 mode=MODES[mode], angle_deg=max(0.0, min(90.0, angle_val)),
                 spread=max(0.0, min(1.0, _finite_float(drive.get('spread', module.get(prefix + 'Spread', 0)), 0.0))),
                 align_to_direction=bool(module.get('alignToDirection', module.get('m_AlignToDirection', 0))))
    if isinstance(speed, dict) and speed.get('minMaxState'):
        shape.update(cycles_per_s=1, speed_curve=curve(speed, loss, 'Shape speed'))
    else:
        shape['cycles_per_s'] = scalar(speed, 1, loss, 'Shape speed')
    if kind in ('sphere', 'hemisphere', 'cone', 'circle'):
        rt = _finite_float(module.get('radiusThickness', 0 if code in (1, 3, 7, 9, 11) else 1), 1.0)
        shape['radius_thickness'] = max(0.0, min(1.0, rt))
    scale = _vec(module.get('m_Scale', module.get('box', {})), 1)
    if kind == 'box':
        shape['box_size_m'] = scale
    elif scale != [1, 1, 1]:
        shape['radius_m'] *= abs(scale[0])
        if len(set(scale)) > 1 or scale[0] < 0:
            loss('Nonuniform or reflected shape scale reduced to absolute X scale')
    if module:
        shape['rotation_deg'] = (-change_basis(_vec(module.get('m_Rotation', {})))).tolist()
        shape['offset_m'] = change_basis(_vec(module.get('m_Position', {}))).tolist()
    return shape


def _emission(ps, main, gravity, loss, *, strict=False):
    mod = ps.get('EmissionModule', {})
    duration = float(ps.get('lengthInSec', 5))
    if not math.isfinite(duration) or duration <= 0:
        duration = 5.0
        loss('Nonpositive system duration defaulted to 5 seconds', 'driver')
    mod_enabled = bool(mod.get('enabled', 1))
    delay = max(0.0, scalar(ps.get('startDelay', main.get('startDelay')), 0, loss, 'Delay'))
    if mod_enabled:
        rate = max(0.0, scalar(mod.get('rateOverTime', mod.get('rate')), 0, loss, 'Rate'))
        bursts = []
        for burst in mod.get('m_Bursts', mod.get('bursts', [])) or []:
            cycles = int(burst.get('cycleCount', 1))
            time = max(0.0, _finite_float(burst.get('time', 0), 0.0))
            interval = _finite_float(burst.get('repeatInterval', 0), 0.0)
            if burst.get('probability', 1) != 1:
                loss('Burst probability needs runtime scheduling', 'driver')
            if cycles == 0 and interval > 0:
                cycles = max(1, math.ceil((duration-time)/interval))
            if cycles < 1 or cycles > 1 and interval <= 0 or cycles+len(bursts) > 4096:
                loss('Invalid or excessive burst schedule', 'driver')
                continue
            amount = burst.get('countCurve', burst.get('count', burst.get('maxCount')))
            count = round(scalar(amount, 0, loss, 'Burst count'))
            if 'countCurve' not in burst and burst.get('minCount', count) != count:
                loss('Legacy randomized burst count uses maximum count')
            if count > 50000:
                loss('Burst exceeds the particle limit', 'driver')
                continue
            if count > 0:
                for i in range(cycles):
                    when = time+i*interval
                    if when >= duration:
                        loss('Burst outside the system cycle requires a driver', 'driver')
                        break
                    bursts.append(dict(time_s=when, count=count))
        bursts.sort(key=lambda b: b['time_s'])
    else:
        rate = 0.0
        bursts = []
    start = 0 if rate or not bursts else bursts[0]['time_s']
    end = duration if rate else bursts[-1]['time_s'] if bursts else 0
    count = round(rate * duration) + sum(b['count'] for b in bursts)
    distance = mod.get('rateOverDistance')
    if (not mod_enabled or count <= 0 or scalar(distance, 0, loss, 'Distance rate')
            or isinstance(distance, dict) and distance.get('minMaxState')):
        loss('Disabled, distance-based or externally triggered emission needs a driver', 'driver')
    if count > 50000:
        loss('Total births exceed the IR count limit', 'driver')
    capacity = max(1, int(main.get('maxNumParticles', 1000)))
    if count > capacity:
        loss('System capacity may limit simultaneous live particles')
    if 'moveWithTransform' in ps:
        space = ps['moveWithTransform']
    else:
        simulation = ps.get('simulationSpace', main.get('simulationSpace', 0))
        space = {0: 1, 1: 0}.get(simulation, simulation)
    if space not in (0, 1) or file_id(ps.get('moveWithCustomTransform')):
        loss('Custom simulation space requires a host transform', 'driver')
    life_min, life = bounds(main.get('startLifetime'), 5, loss, 'Lifetime')
    if not math.isfinite(life) or life > 3600.0:
        life = min(60.0, max(duration, 10.0))
        loss('Infinite particle lifetime clamped to finite simulation lifetime')
    if not math.isfinite(life_min) or life_min > life:
        life_min = life
    if life <= 0:
        loss('Nonpositive particle lifetime clamped to 0.1s', 'driver')
        life = 0.1
    speed_min, speed = bounds(main.get('startSpeed'), 0, loss, 'Speed')
    speed = _finite_float(speed, 0.0)
    speed_min = _finite_float(speed_min, speed)
    gravity_val = _finite_float(gravity, 0.0)
    result = dict(start_s=delay+start, span_s=max(0.0, end-start), count=min(50000, max(1, count)), lifetime_s=life,
                  speed_mps=speed, acceleration_mps2=[0, -9.81*gravity_val, 0], loop=bool(ps.get('looping', 0)),
                  simulation_space='world' if space == 0 else 'local', duration_s=duration, capacity=capacity,
                  rate_per_s=rate, bursts=bursts, delay_s=delay,
                  play_on_awake=False if not mod_enabled else bool(ps.get('playOnAwake', main.get('playOnAwake', 1))))
    if not ps.get('m_Enabled', 1) or not mod_enabled:
        result['enabled'] = False
    if life_min != life:
        if life_min <= 0:
            loss('Nonpositive minimum lifetime requires per-birth visibility handling', 'driver')
        else:
            result['lifetime_min_s'] = life_min
    if speed_min != speed:
        result['speed_min_mps'] = speed_min

    sim_speed = _finite_float(ps.get('simulationSpeed', 1), 1.0)
    prewarm = bool(ps.get('prewarm', 0))
    unscaled = bool(ps.get('useUnscaledTime', 0))
    if math.isfinite(sim_speed) and sim_speed > 0 and sim_speed != 1.0:
        result['speed_scale'] = sim_speed
    if prewarm:
        result['preprocess_s'] = max(0.0, duration)
    if strict:
        if sim_speed != 1 or prewarm or unscaled:
            loss('Simulation clock or prewarm requires host evaluation', 'driver')
    else:
        if sim_speed != 1:
            loss('Simulation speed mapped to Godot GPUParticles3D.speed_scale')
        if prewarm:
            loss('Prewarm mapped to Godot GPUParticles3D.preprocess')
        if unscaled:
            loss('Unscaled simulation clock uses scaled scene time in Godot', 'driver')
    return result


def _render(renderer, assets, depth, loss, *, strict=False, trail_only=False):
    mode = renderer.get('m_RenderMode', 0)
    align = {2: 'horizontal', 3: 'vertical'}.get(mode)
    if not align:
        align = {0: 'view', 1: 'world', 2: 'local', 3: 'facing', 4: 'velocity'}.get(renderer.get('m_RenderAlignment', 0))
    renderer_enabled = bool(renderer) and bool(renderer.get('m_Enabled', 1))
    sort_bias = -_finite_float(renderer.get('m_SortingFudge', 0), 0.0)
    if mode == 5 and trail_only:
        res = dict(kind='ribbon', alignment='local',
                   pivot=[0.0, 0.0, 0.0],
                   priority=int(renderer.get('m_SortingOrder', 0)), depth_write=depth,
                   sort_bias_m=sort_bias)
        if not renderer_enabled:
            res['enabled'] = False
        return res
    if mode == 5 and not strict:
        loss('Renderer mode is None; emitting invisible GPUParticles3D without draw pass', 'unsupported_module')
        return dict(kind='none', alignment='view',
                    pivot=[0.0, 0.0, 0.0],
                    priority=int(renderer.get('m_SortingOrder', 0)), depth_write=depth,
                    sort_bias_m=sort_bias, enabled=False)
    if mode not in range(5) or not align:
        loss('Disabled or unsupported renderer mode or alignment', 'unsupported_module')
    result = dict(kind={1: 'stretched', 4: 'mesh'}.get(mode, 'billboard'), alignment=align or 'view',
                  pivot=change_basis(_vec(renderer.get('m_Pivot', {}))).tolist(),
                  priority=int(renderer.get('m_SortingOrder', 0)), depth_write=depth,
                  sort_bias_m=sort_bias)
    if not renderer_enabled:
        result['enabled'] = False
    if mode == 1:
        result.update(length_scale=max(0.0, _finite_float(renderer.get('m_LengthScale', 1), 1.0)),
                      velocity_scale_s=max(0.0, _finite_float(renderer.get('m_VelocityScale', 0), 0.0)))
        if renderer.get('m_CameraVelocityScale') or renderer.get('m_FreeformStretching'):
            loss('Camera velocity and freeform stretching are omitted')
    if mode == 4:
        meshes = renderer.get('m_Meshes') or [renderer.get('m_Mesh')]
        assets.mesh(result, meshes[0], loss, strict=strict)
        if any(file_id(m) for m in [*meshes[1:], *(renderer.get('m_Mesh'+k) for k in '123')]):
            loss('Multiple meshes require per-particle selection', 'target_mesh')
    if renderer.get('m_SortMode') or renderer.get('m_SortingLayerID') or result['sort_bias_m']:
        loss('Sorting uses relative order and reflected distance bias only')
    if renderer.get('m_UseCustomVertexStreams'):
        loss('Custom vertex streams require shader input binding', 'external_resource')
    return result


def _owner(obj):
    return file_id(obj.get('m_GameObject'))


def _transform(go, by_owner, by_id, parents, objects, loss):
    """Fold non-particle parents into local TRS and detect unrepresentable shear."""
    position = np.zeros(3)
    basis = np.eye(3)
    rotation = np.array([0., 0., 0., 1.])
    result, visited = {}, set()
    node = by_owner.get(go)
    if not node:
        loss('Missing local transform', 'driver')
    while node:
        owner = _owner(node)
        if owner in visited:
            raise ValueError('Cyclic transform hierarchy')
        visited.add(owner)
        if owner not in objects or not objects[owner].get('m_IsActive', 1):
            loss('Missing or inactive object in hierarchy', 'driver')
        local = node.get('m_LocalRotation', {})
        q = quaternion_in_basis([local.get(k, int(k == 'w')) for k in 'xyzw'])
        mat = quat_matrix(q) @ np.diag(_vec(node.get('m_LocalScale', {}), 1))
        position = mat @ position + change_basis(_vec(node.get('m_LocalPosition', {})))
        basis = mat @ basis
        a, b = q[:3], rotation[:3]
        rotation = unit(np.r_[q[3]*b + rotation[3]*a + np.cross(a, b), q[3]*rotation[3] - a @ b])
        father = file_id(node.get('m_Father'))
        if not father:
            break
        node = by_id.get(father)
        if not node:
            loss('Missing transform ancestor', 'driver')
        elif _owner(node) in parents:
            result['parent'] = parents[_owner(node)]
            break
    stretch = quat_matrix(rotation).T @ basis
    scale = np.diag(stretch)
    if not np.allclose(stretch, np.diag(scale), atol=1e-7):
        loss('Ancestor scale and rotation introduce shear unavailable in layer TRS', 'orientation_probe')
        scale = np.linalg.norm(basis, axis=0)
    scale = [float(s) if abs(float(s)) > 1e-8 else 1.0 for s in scale]
    result.update(origin_m=position.tolist(), scale=scale, rotation_xyzw=rotation.tolist())
    return result


def _sub_emitters(ps, ids, layers, loss):
    sub = ps.get('SubModule', {})
    events = []
    if not sub.get('enabled'):
        return events
    rows = sub.get('subEmitters') or sub.get('m_Emitters') or []
    if isinstance(rows, dict):
        rows = rows.get('m_Emitters') or []
    if not rows:
        loss('Sub-emitter list missing or unsupported', 'driver')
    for event in rows:
        ref = event.get('emitter', event.get('subEmitter', event.get('m_Emitter')))
        trigger = {0: 'birth', 1: 'collision', 2: 'death', 3: 'trigger'}.get(event.get('type', event.get('m_Type')))
        if not trigger or reference_kind(ref, ids) != 'local':
            loss('Manual or unresolved sub-emitter requires host scheduling', 'driver')
            continue
        target = ids[file_id(ref)]
        emission = layers[target]['emission']
        entry = dict(layer=target, event=trigger,
                     probability=max(0.0, min(1.0, float(event.get('emitProbability', event.get('probability', event.get('m_EmitProbability', 1)))))))
        if 'inheritVelocity' in event:
            entry['inherit_velocity'] = bool(event['inheritVelocity'])
        bursts = emission['bursts']
        if len(bursts) == 1 and not emission['rate_per_s']:
            entry['count'] = bursts[0]['count']
        else:
            loss('Sub-emitter target needs a single burst', 'driver')
        if event.get('properties', event.get('m_Properties', 0)):
            loss('Sub-emitter property inheritance needs parent particle state', 'unsupported_module')
        if trigger in ('collision', 'trigger'):
            loss('Contact events require a collider', 'collider')
        events.append(entry)
    return events


def _extract_custom_data_dissolve_range(custom_data: dict) -> tuple[float, float] | None:
    """Inspect CustomDataModule vector streams for a normalized [0..1] dissolve ramp."""
    for idx in range(4):
        for prefix in (f'vector0_{idx}', f'vector1_{idx}'):
            curve_obj = custom_data.get(prefix)
            if not isinstance(curve_obj, dict) or curve_obj.get('minMaxState') not in (1, 2):
                continue
            knots = (curve_obj.get('maxCurve') or {}).get('m_Curve') or []
            if len(knots) < 2:
                continue
            times = sorted((float(k.get('time', 0.0)), float(k.get('value', 0.0))) for k in knots)
            start_t = max(0.0, min(1.0, times[0][0]))
            end_t = max(start_t + 0.05, min(1.0, times[-1][0]))
            return (round(start_t, 4), round(min(1.0, end_t), 4))
    return None


def _build_trail_layer(
    trail_id: str,
    ps: dict,
    renderer: dict,
    base_layer: dict,
    assets: Assets,
    local: dict,
    loss,
    *,
    strict: bool,
) -> dict:
    """Build a VFX-IR v1.1 ribbon trail layer from Unity Shuriken TrailModule."""
    trail = ps.get('TrailModule', {})
    ratio = max(0.01, min(1.0, float(trail.get('ratio', 1.0))))
    lifetime_mult = max(0.05, scalar(trail.get('lifetime'), 1.0, loss, 'Trail lifetime'))
    particle_life = float(base_layer['emission']['lifetime_s'])
    trail_lifetime_s = max(0.05, particle_life * lifetime_mult)
    min_vdist = max(0.02, float(trail.get('minVertexDistance', 0.2)))
    width_mult = max(0.005, scalar(trail.get('widthOverTrail'), 1.0, loss, 'Trail width'))
    size_affects_width = bool(trail.get('sizeAffectsWidth', 1))
    base_width = float(base_layer['appearance']['size_m'][0])
    width_m = max(0.005, base_width * width_mult if size_affects_width else width_mult)

    speed_est = max(abs(float(base_layer['emission'].get('speed_mps', 1.0))), 1.0)
    est_length = max(min_vdist * 4.0, speed_est * trail_lifetime_s)
    sections = max(4, min(32, int(round(est_length / min_vdist))))
    section_length_m = max(0.02, min(2.0, min_vdist))

    slots = renderer.get('m_Materials') or []
    has_trail_mat = len(slots) > 1 and bool(file_id(slots[1]))
    if has_trail_mat:
        trail_summary, trail_profile = assets.material(
            slots, local, loss, strict=strict, allow_trail_slot=True, slot_index=1
        )
        if trail_profile.get('pattern') == 'uberfxsg':
            trail_profile = normalize_uberfx_material(trail_profile, custom_data_dissolve=False)
    else:
        trail_profile = deepcopy(base_layer['appearance']['material'])
        trail_summary = dict(
            depth_write=base_layer['renderer']['depth_write'],
            color_linear=list(base_layer['appearance']['color_linear']),
            alpha=1.0,
        )

    trail_app = deepcopy(base_layer['appearance'])
    trail_app['material'] = trail_profile
    trail_app['size_m'] = [width_m, width_m]
    trail_app.pop('size_min_m', None)

    inherit_color = bool(trail.get('inheritParticleColor', 1))
    if not inherit_color:
        trail_app['color_linear'] = list(trail_summary['color_linear'])
    elif has_trail_mat:
        trail_app['color_linear'] = [
            a * b for a, b in zip(base_layer['appearance']['color_linear'], trail_summary['color_linear'])
        ]

    for grad_key in ('colorOverTrail', 'colorOverLifetime'):
        gobj = trail.get(grad_key)
        if isinstance(gobj, dict) and (gobj.get('maxGradient') or gobj.get('m_NumColorKeys')):
            rgb, alpha = gradient(gobj, loss, 'Trail color')
            trail_app['color_keys'] = rgb
            trail_app['opacity'] = [[t, max(0.0, min(1.0, trail_summary['alpha'] * y))] for t, y in alpha]
            break

    trail_em = deepcopy(base_layer['emission'])
    world_space = bool(trail.get('worldSpace', 1))
    trail_em['simulation_space'] = 'world' if world_space else 'local'
    if ratio < 0.999:
        trail_em['count'] = max(1, int(round(trail_em['count'] * ratio)))
        trail_em['rate_per_s'] = trail_em.get('rate_per_s', 0) * ratio
        trail_em['bursts'] = [
            dict(time_s=b['time_s'], count=max(1, int(round(b['count'] * ratio))))
            for b in trail_em.get('bursts', [])
        ]

    trail_renderer = dict(
        kind='ribbon',
        alignment='local',
        pivot=[0.0, 0.0, 0.0],
        priority=base_layer['renderer']['priority'],
        sort_bias_m=base_layer['renderer']['sort_bias_m'],
        depth_write=bool(trail_summary['depth_write']),
        trail=dict(
            lifetime_s=round(trail_lifetime_s, 5),
            sections=sections,
            section_length_m=round(section_length_m, 5),
            width_m=round(width_m, 5),
            shape='ribbon',
        ),
    )

    companion = dict(
        id=trail_id,
        origin_m=list(base_layer['origin_m']),
        scale=list(base_layer['scale']),
        rotation_xyzw=list(base_layer['rotation_xyzw']),
        initial_euler_deg=list(base_layer['initial_euler_deg']),
        shape=deepcopy(base_layer['shape']),
        motion=deepcopy(base_layer['motion']),
        emission=trail_em,
        appearance=trail_app,
        renderer=trail_renderer,
        sub_emitters=[],
    )
    if 'parent' in base_layer:
        companion['parent'] = base_layer['parent']
    loss('TrailModule mapped to Godot 4 RibbonTrailMesh trail layer')
    return companion


class UnsupportedPrefab(ValueError):
    """A Force Text document with no standalone particle system."""


def parse_prefab(path: Path, unity_root: Path | None = None, *, asset_dir: Path | None = None,
                 urp_root: Path | None = None, strict: bool = False) -> dict:
    """Analyze one flattened prefab. Optionally stage portable assets below a bundle root."""
    raw_path = Path(path)
    _check_link(raw_path)
    path = safe_path(raw_path)
    root = safe_path(unity_root) if unity_root is not None else next(
        (p for p in path.parents if p.name == 'Assets'), path.parent)
    if not root.is_dir() or not path.is_relative_to(root):
        raise ValueError('Prefab outside Unity asset root')
    data = read_limited(path, MAX_YAML_BYTES)
    docs = list(documents(data))
    systems = [(ref, d) for ref, kind, d in docs if kind == 'ParticleSystem']
    kinds = {kind for _, kind, _ in docs}
    graph = bool(kinds.intersection({'VisualEffect', 'VisualEffectRenderer', 'VFXRenderer', 'VisualEffectAsset'}))
    if not systems:
        if graph:
            raise UnsupportedPrefab('VFX Graph requires graph translation. No ParticleSystem in prefab.')
        raise UnsupportedPrefab('No ParticleSystem in prefab. Flatten variants and nested prefabs first.')
    assets = Assets(root, asset_dir, urp_root=urp_root)
    renderers = {_owner(d): d for _, kind, d in docs if kind == 'ParticleSystemRenderer'}
    by_id = {ref: d for ref, kind, d in docs if kind in ('Transform', 'RectTransform')}
    by_owner = {_owner(d): d for d in by_id.values()}
    objects = {ref: d for ref, kind, d in docs if kind == 'GameObject'}
    local = {ref: d for ref, kind, d in docs if kind == 'Material'}
    ids = {ref: f'layer_{i}' for i, (ref, _) in enumerate(systems)}
    parents = {_owner(ps): ids[ref] for ref, ps in systems}
    if (len(parents) != len(ids) or len(by_id) != len(by_owner)
            or len(renderers) != sum(kind == 'ParticleSystemRenderer' for _, kind, _ in docs)):
        raise ValueError('Ambiguous particle, renderer or transform ownership')
    layers, contracts = {}, []
    source = dict(profile='unity_shuriken', prefab_sha256=sha256(data).hexdigest(), mapped_modules={}, approximations=[])
    seed = int(systems[0][1].get('randomSeed', 0))

    def report(layer_id):
        def loss(detail, kind=None):
            if kind:
                contracts.append(dict(
                    id=f'gap_{len(contracts)}',
                    layer=layer_id,
                    kind=kind,
                    status='unverified',
                    on_missing='block' if strict else 'preview_only',
                    detail=detail,
                ))
            else:
                source['approximations'].append(dict(layer=layer_id, detail=detail))
        return loss

    for ref, ps in systems:
        layer_id = ids[ref]
        loss = report(layer_id)
        go = _owner(ps)
        renderer = renderers.get(go, {})
        main = ps.get('InitialModule', {})
        trail_mod = ps.get('TrailModule') or {}
        trail_enabled = bool(trail_mod.get('enabled', 0))
        trail_only = trail_enabled and renderer.get('m_RenderMode') == 5

        if not ps.get('m_Enabled', 1) or not renderer or not renderer.get('m_Enabled', 1):
            loss('Missing or disabled particle system or renderer', 'driver')
        if kinds.intersection({'MonoBehaviour', 'Animator', 'Animation', 'PrefabInstance', 'PlayableDirector'}):
            loss('Script, animation or prefab overrides require a host', 'driver')
        if kinds.intersection({'MeshRenderer', 'SkinnedMeshRenderer', 'TrailRenderer', 'LineRenderer', 'SpriteRenderer'}):
            loss('Non-particle renderer in prefab requires a separate scene binding', 'unsupported_module')
        if graph:
            loss('VFX Graph requires graph translation', 'unsupported_module')
        if ps.get('autoRandomSeed', 1) or ps.get('randomSeed') != seed or not 1 <= seed <= 2147483647:
            loss('Automatic or per-system seeds reduced to a single replay seed')
        mapped = []
        for key, mod in ps.items():
            if not str(key).endswith('Module') or not isinstance(mod, dict) or not mod.get('enabled', key in ('InitialModule', 'EmissionModule')):
                continue
            if key in MODULES and not (strict and key == 'TrailModule'):
                mapped.append(key)
            else:
                kind = {'CollisionModule': 'collider', 'TriggerModule': 'collider',
                        'ExternalForcesModule': 'force_field'}.get(key, 'unsupported_module')
                name = key if re.fullmatch('[A-Za-z]{1,64}Module', key) else 'unknown module'
                loss(f'Enabled {name} requires native evaluation', kind)
        source['mapped_modules'][layer_id] = sorted(mapped)
        angles = [0, 0, math.degrees(scalar(main.get('startRotation', main.get('startRotationZ')), 0, loss, 'Roll'))]
        if main.get('rotation3D'):
            angles[:2] = [-math.degrees(scalar(main.get('startRotation'+k), 0, loss, 'Rotation')) for k in 'XY']
        if main.get('randomizeRotationDirection'):
            loss('Random start rotation direction omitted')
        settings = motion(ps, main, loss)
        is_none_render = (renderer.get('m_RenderMode') == 5 and not trail_only)
        mat_slots = renderer.get('m_Materials') or []
        if is_none_render and not strict and not any(file_id(s) for s in mat_slots):
            summary = dict(blend='alpha', known_blend=True, depth_write=False, color_linear=[1.0, 1.0, 1.0], alpha=1.0, textures=[])
            profile = dict(pattern='unity', blend='alpha')
        else:
            summary, profile = assets.material(
                mat_slots,
                local,
                loss,
                strict=strict,
                allow_trail_slot=trail_enabled,
            )
        renderer_spec = _render(renderer, assets, summary['depth_write'], loss, strict=strict, trail_only=trail_only)
        # Never apply 3D surface Fresnel to flat view-aligned billboards/stretched quads (1 - |N·V| == 0).
        if renderer_spec['kind'] != 'mesh' and isinstance(profile.get('parameters'), dict):
            if float(profile['parameters'].get('fresnel_power', 0.0)) > 1e-4:
                for fk in ('fresnel_power', 'fresnel_intensity', 'fresnel_invert'):
                    profile['parameters'].pop(fk, None)
                if not profile['parameters']:
                    profile.pop('parameters', None)
                loss('3D Fresnel skipped on non-mesh flat particle billboard')
        custom_data = ps.get('CustomDataModule') or {}
        custom_data_enabled = bool(custom_data.get('enabled', custom_data.get('m_Enabled', 0)))
        use_custom_dissolve = False
        if custom_data_enabled:
            if strict:
                if profile.get('pattern') != 'uberfxsg':
                    loss('CustomDataModule requires a translated material input', 'external_resource')
                else:
                    loss('CustomDataModule curves require a per-particle custom-data writer', 'unsupported_module')
            else:
                if profile.get('pattern') == 'uberfxsg':
                    use_custom_dissolve = True
                    fade_range = _extract_custom_data_dissolve_range(custom_data)
                    if fade_range:
                        profile.setdefault('parameters', {})['dissolve_fade_range'] = list(fade_range)
                    loss('CustomDataModule mapped to dynamic dissolve curve over particle lifetime')
                else:
                    loss('CustomDataModule requires a translated material input', 'external_resource')
        if profile.get('pattern') == 'uberfxsg':
            profile = normalize_uberfx_material(profile, custom_data_dissolve=use_custom_dissolve)
            if renderer_spec['kind'] != 'mesh':
                profile['parameters']['fresnel_power'] = 0.0
            if profile['parameters'].get('distortion_strength', 0.0) > 1e-4 and not profile.get('flow'):
                loss('Active distortion requires a flow texture', 'external_resource')
        transform = _transform(go, by_owner, by_id, parents, objects, loss)
        if ps.get('scalingMode') and ('parent' in transform or transform['scale'] != [1, 1, 1]):
            loss('Layer TRS retains hierarchy scale without local-only or shape-only scaling modes')
        base_layer = dict(
            id=layer_id, **transform,
            initial_euler_deg=angles, shape=_shape(ps.get('ShapeModule', {}), loss),
            motion=settings, emission=_emission(ps, main, settings['gravity_modifier'], loss, strict=strict),
            appearance=appearance(ps, main, summary, profile, loss),
            renderer=renderer_spec,
        )
        if trail_enabled and not strict:
            if trail_only:
                trail_layer = _build_trail_layer(layer_id, ps, renderer, base_layer, assets, local, loss, strict=strict)
                layers[layer_id] = trail_layer
            else:
                layers[layer_id] = base_layer
                trail_id = f'{layer_id}_trail'
                trail_loss = report(trail_id)
                layers[trail_id] = _build_trail_layer(
                    trail_id, ps, renderer, base_layer, assets, local, trail_loss, strict=strict
                )
                source['mapped_modules'][trail_id] = sorted(set(mapped) | {'TrailModule'})
        else:
            layers[layer_id] = base_layer

    children = set()
    for ref, ps in systems:
        events = _sub_emitters(ps, ids, layers, report(ids[ref]))
        layers[ids[ref]]['sub_emitters'] = events
        children.update(event['layer'] for event in events)
    for name, layer in layers.items():
        if layer['emission'].get('enabled', True) and not layer['emission']['play_on_awake'] and name not in children:
            report(name)('Playback requires an external start event', 'driver')
    window = max(
        _finite_float(e['start_s'] + e['span_s'] + e['lifetime_s'], 5.1)
        for e in (l['emission'] for l in layers.values())
    )
    if not math.isfinite(window):
        window = 60.0
    ir = dict(version=1, id='UnityEffect', space='RH_Y_UP_METRES_LINEAR', seed=seed if 1 <= seed <= 2147483647 else 1,
              source=source, window_s=max(5.1, window), resources=list(assets.resources.values()),
              layers=list(layers.values()), runtime_contracts=contracts,
              camera=dict(position_m=[0, 0, 6], target_m=[0, 0, 0], up=[0, 1, 0], ortho_height_m=4, pixels=512))
    ends = effective_layer_end_times(ir)
    finite_ends = [end for end in ends.values() if math.isfinite(end)]
    ir['window_s'] = max(ir['window_s'], *finite_ends) if finite_ends else ir['window_s']
    validate(ir, root=assets.destination, require_complete=False, check_files=asset_dir is not None)
    return ir
