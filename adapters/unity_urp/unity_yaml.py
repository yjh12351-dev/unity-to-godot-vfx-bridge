"""Read bounded Unity Force Text particle systems without executing project code."""
from __future__ import annotations

from hashlib import sha256
import math
from pathlib import Path
import re

import numpy as np

from core.adapter_base import effective_layer_end_times
from core.transforms import change_basis, quat_matrix, quaternion_in_basis, unit
from core.validation import validate
from vfx_ir_bridge.uberfx import normalize_uberfx_material
from .shuriken_curves import appearance, bounds, curve, motion, scalar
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
           'RotationModule', 'NoiseModule'}


def _vec(obj, default=0):
    return [float(obj.get(k, default)) for k in 'xyz']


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
    shape = dict(kind=kind, forward_z=-1, radius_m=float(radius.get('value', radius.get('scalar', 0)) if isinstance(radius, dict) else radius),
                 arc_deg=float(arc.get('value', 360) if isinstance(arc, dict) else arc),
                 mode=MODES[mode], angle_deg=float(module.get('angle', 0)),
                 spread=float(drive.get('spread', module.get(prefix + 'Spread', 0))),
                 align_to_direction=bool(module.get('alignToDirection', module.get('m_AlignToDirection', 0))))
    if isinstance(speed, dict) and speed.get('minMaxState'):
        shape.update(cycles_per_s=1, speed_curve=curve(speed, loss, 'Shape speed'))
    else:
        shape['cycles_per_s'] = scalar(speed, 1, loss, 'Shape speed')
    if kind in ('sphere', 'hemisphere', 'cone', 'circle'):
        shape['radius_thickness'] = float(module.get('radiusThickness', 0 if code in (1, 3, 7, 9, 11) else 1))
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


def _emission(ps, main, gravity, loss):
    mod = ps.get('EmissionModule', {})
    duration = float(ps.get('lengthInSec', 5))
    delay = scalar(ps.get('startDelay', main.get('startDelay')), 0, loss, 'Delay')
    rate = scalar(mod.get('rateOverTime', mod.get('rate')), 0, loss, 'Rate')
    bursts = []
    for burst in mod.get('m_Bursts', mod.get('bursts', [])) or []:
        cycles = int(burst.get('cycleCount', 1))
        time = float(burst.get('time', 0))
        interval = float(burst.get('repeatInterval', 0))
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
    start = 0 if rate or not bursts else bursts[0]['time_s']
    end = duration if rate else bursts[-1]['time_s'] if bursts else 0
    count = round(rate * duration) + sum(b['count'] for b in bursts)
    distance = mod.get('rateOverDistance')
    if (not mod.get('enabled', 1) or count <= 0 or scalar(distance, 0, loss, 'Distance rate')
            or isinstance(distance, dict) and distance.get('minMaxState')):
        loss('Disabled, distance-based or externally triggered emission needs a driver', 'driver')
    if count > 50000:
        loss('Total births exceed the IR count limit', 'driver')
    capacity = int(main.get('maxNumParticles', 1000))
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
    speed_min, speed = bounds(main.get('startSpeed'), 0, loss, 'Speed')
    result = dict(start_s=delay+start, span_s=end-start, count=min(50000, max(1, count)), lifetime_s=life,
                  speed_mps=speed, acceleration_mps2=[0, -9.81*gravity, 0], loop=bool(ps.get('looping', 0)),
                  simulation_space='world' if space == 0 else 'local', duration_s=duration, capacity=capacity,
                  rate_per_s=rate, bursts=bursts, delay_s=delay,
                  play_on_awake=bool(ps.get('playOnAwake', main.get('playOnAwake', 1))))
    if life_min != life:
        if life_min <= 0:
            loss('Nonpositive minimum lifetime requires per-birth visibility handling', 'driver')
        else:
            result['lifetime_min_s'] = life_min
    if speed_min != speed:
        result['speed_min_mps'] = speed_min
    return result


def _render(renderer, assets, depth, loss):
    mode = renderer.get('m_RenderMode', 0)
    align = {2: 'horizontal', 3: 'vertical'}.get(mode)
    if not align:
        align = {0: 'view', 1: 'world', 2: 'local', 3: 'facing', 4: 'velocity'}.get(renderer.get('m_RenderAlignment', 0))
    if mode not in range(5) or not align:
        loss('Disabled or unsupported renderer mode or alignment', 'unsupported_module')
    result = dict(kind={1: 'stretched', 4: 'mesh'}.get(mode, 'billboard'), alignment=align or 'view',
                  pivot=change_basis(_vec(renderer.get('m_Pivot', {}))).tolist(),
                  priority=int(renderer.get('m_SortingOrder', 0)), depth_write=depth,
                  sort_bias_m=-float(renderer.get('m_SortingFudge', 0)))
    if mode == 1:
        result.update(length_scale=float(renderer.get('m_LengthScale', 1)),
                      velocity_scale_s=float(renderer.get('m_VelocityScale', 0)))
        if renderer.get('m_CameraVelocityScale') or renderer.get('m_FreeformStretching'):
            loss('Camera velocity and freeform stretching are omitted')
    if mode == 4:
        meshes = renderer.get('m_Meshes') or [renderer.get('m_Mesh')]
        assets.mesh(result, meshes[0], loss)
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
    result.update(origin_m=position.tolist(), scale=scale.tolist(), rotation_xyzw=rotation.tolist())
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
                     probability=float(event.get('emitProbability', event.get('probability', event.get('m_EmitProbability', 1)))))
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


class UnsupportedPrefab(ValueError):
    """A Force Text document with no standalone particle system."""


def parse_prefab(path: Path, unity_root: Path | None = None, *, asset_dir: Path | None = None,
                 urp_root: Path | None = None) -> dict:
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
                contracts.append(dict(id=f'gap_{len(contracts)}', layer=layer_id, kind=kind, status='unverified',
                                      on_missing='block', detail=detail))
            else:
                source['approximations'].append(dict(layer=layer_id, detail=detail))
        return loss

    for ref, ps in systems:
        layer_id = ids[ref]
        loss = report(layer_id)
        go = _owner(ps)
        renderer = renderers.get(go, {})
        main = ps.get('InitialModule', {})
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
        if ps.get('simulationSpeed', 1) != 1 or ps.get('prewarm') or ps.get('useUnscaledTime'):
            loss('Simulation clock or prewarm requires host evaluation', 'driver')
        mapped = []
        for key, mod in ps.items():
            if not str(key).endswith('Module') or not isinstance(mod, dict) or not mod.get('enabled', key in ('InitialModule', 'EmissionModule')):
                continue
            if key in MODULES:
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
        summary, profile = assets.material(renderer.get('m_Materials') or [], local, loss)
        custom_data = ps.get('CustomDataModule') or {}
        custom_data_enabled = bool(custom_data.get('enabled', custom_data.get('m_Enabled', 0)))
        if custom_data_enabled and profile.get('pattern') != 'uberfxsg':
            loss('CustomDataModule requires a translated material input', 'external_resource')
        elif custom_data_enabled:
            loss('CustomDataModule curves require a per-particle custom-data writer', 'unsupported_module')
        if profile.get('pattern') == 'uberfxsg':
            profile = normalize_uberfx_material(profile, custom_data_dissolve=False)
            if profile['parameters'].get('distortion_strength', 0.0) > 1e-4 and not profile.get('flow'):
                loss('Active distortion requires a flow texture', 'external_resource')
        transform = _transform(go, by_owner, by_id, parents, objects, loss)
        if ps.get('scalingMode') and ('parent' in transform or transform['scale'] != [1, 1, 1]):
            loss('Layer TRS retains hierarchy scale without local-only or shape-only scaling modes')
        layers[layer_id] = dict(id=layer_id, **transform,
                                initial_euler_deg=angles, shape=_shape(ps.get('ShapeModule', {}), loss),
                                motion=settings, emission=_emission(ps, main, settings['gravity_modifier'], loss),
                                appearance=appearance(ps, main, summary, profile, loss),
                                renderer=_render(renderer, assets, summary['depth_write'], loss))
    children = set()
    for ref, ps in systems:
        events = _sub_emitters(ps, ids, layers, report(ids[ref]))
        layers[ids[ref]]['sub_emitters'] = events
        children.update(event['layer'] for event in events)
    for name, layer in layers.items():
        if not layer['emission']['play_on_awake'] and name not in children:
            report(name)('Playback requires an external start event', 'driver')
    window = max(e['start_s'] + e['span_s'] + e['lifetime_s'] for e in (l['emission'] for l in layers.values()))
    ir = dict(version=1, id='UnityEffect', space='RH_Y_UP_METRES_LINEAR', seed=seed if 1 <= seed <= 2147483647 else 1,
              source=source, window_s=max(5.1, window), resources=list(assets.resources.values()),
              layers=list(layers.values()), runtime_contracts=contracts,
              camera=dict(position_m=[0, 0, 6], target_m=[0, 0, 0], up=[0, 1, 0], ortho_height_m=4, pixels=512))
    ends = effective_layer_end_times(ir)
    finite_ends = [end for end in ends.values() if math.isfinite(end)]
    ir['window_s'] = max(ir['window_s'], *finite_ends) if finite_ends else ir['window_s']
    validate(ir, root=assets.destination, require_complete=False, check_files=asset_dir is not None)
    return ir
