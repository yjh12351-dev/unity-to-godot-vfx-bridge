"""Cross-field invariants shared by importers, renderers and CI."""
from __future__ import annotations
from hashlib import sha256
import json
import math
from pathlib import Path
from graphlib import TopologicalSorter, CycleError
import numpy as np
from jsonschema import Draft202012Validator
from .adapter_base import effective_layer_end_times, resolve_contracts
from .transforms import curve, unit

SCHEMA = json.loads(Path(__file__).with_name('ir_schema.json').read_bytes())
VALIDATOR = Draft202012Validator(SCHEMA)


def indexed(entries):
    table = {x['id']: x for x in entries}
    if len(table) != len(entries):
        raise ValueError('Duplicate ID')
    return table


def validate(ir, root=None, bindings=None, require_complete=True, *, check_files=True):
    """Only an importer without a staging directory can omit file IO during analysis."""
    if not check_files and require_complete:
        raise ValueError('Complete validation requires asset checks')
    json.dumps(ir, allow_nan=False)
    VALIDATOR.validate(ir)
    layers = indexed(ir['layers'])
    assets = indexed(ir['resources'])
    contracts = indexed(ir['runtime_contracts'])
    cam = ir['camera']
    unit(np.cross(unit(np.subtract(cam['target_m'], cam['position_m'])), cam['up']))
    if 'source' in ir:
        source = ir['source']
        if (set(source['mapped_modules']) != set(layers)
                or any(row['layer'] not in layers for row in source['approximations'])):
            raise ValueError('Source analysis references unknown layer')
    for asset in assets.values():
        if any(part in ('', '.', '..') for part in asset['uri'].split('/')):
            raise ValueError('Nonportable resource URI')
        if not check_files:
            continue
        if not root:
            raise ValueError('Missing resource base')
        base = Path(root).resolve()
        path = (base/asset['uri']).resolve()
        if '..' in Path(asset['uri']).parts or not path.is_relative_to(base) or not path.is_file():
            raise ValueError(f"Unresolved asset {asset['id']}")
        if sha256(path.read_bytes()).hexdigest() != asset['sha256']:
            raise ValueError(f"Unexpected asset bytes for {asset['id']}")
    requirements = set()
    for c in contracts.values():
        if c['layer'] not in layers:
            raise ValueError('Contract references unknown layer')
        requirements.add((c['layer'], c['kind']))
    parents, events = {}, {}
    for name, layer in layers.items():
        parents[name] = [layer['parent']] if 'parent' in layer else []
        events[name] = [e['layer'] for e in layer['sub_emitters']]
        if not set(parents[name]+events[name]).issubset(layers):
            raise ValueError(f'{name}: unresolved layer')
        if not math.isclose(np.linalg.norm(layer['rotation_xyzw']), 1., abs_tol=1e-5) or 0 in layer['scale']:
            raise ValueError(f'{name}: invalid transform')
        appearance = layer['appearance']
        material = appearance['material']
        if 'flipbook' in material:
            if 'atlas' not in material:
                raise ValueError(f'{name}: flipbook requires an atlas')
            curve(material['flipbook']['frame'], 0)
        if 'color_keys' in appearance:
            curve([[t, r] for t, r, _, _ in appearance['color_keys']], 0)
        for keys in layer.get('motion', {}).get('curves', {}).values():
            curve(keys, 0)
        em = layer['emission']
        if em.get('lifetime_min_s', 0) > em['lifetime_s']:
            raise ValueError(f'{name}: inverted lifetime range')
        delay = em.get('delay_s', 0.0)
        if em.get('start_s', 0.0) < delay:
            raise ValueError(f'{name}: emission starts before its delay')
        bursts = em.get('bursts', [])
        if any(a['time_s'] > b['time_s'] for a, b in zip(bursts, bursts[1:])):
            raise ValueError(f'{name}: bursts are not ordered')
        duration = em.get('duration_s')
        if duration is not None:
            if any(burst['time_s'] > duration for burst in bursts):
                raise ValueError(f'{name}: burst is outside the emission duration')
            if em.get('start_s', 0.0) + em.get('span_s', 0.0) > delay + duration + 1e-9:
                raise ValueError(f'{name}: emission span exceeds its duration')
        if em.get('loop') and duration is None:
            raise ValueError(f'{name}: looping emission needs a finite duration')
        for key in ('opacity', 'size'):
            curve(appearance[key], 0)
            if any(y < 0 or (key == 'opacity' and y > 1) for _, y in appearance[key]):
                raise ValueError(f'{name}: invalid {key} key')
        sh, renderer = layer['shape'], layer['renderer']
        if 'speed_curve' in sh:
            curve(sh['speed_curve'], 0)
        for obj in (sh, renderer, appearance['material']):
            for kind in ('mesh', 'texture', 'shader'):
                if kind in obj and assets.get(obj[kind], {}).get('kind') != kind:
                    raise ValueError(f'{name}: unresolved {kind}')
        if 'builtin_mesh' in renderer and ('mesh' in renderer or renderer['kind'] != 'mesh'):
            raise ValueError(f'{name}: ambiguous mesh binding')
        if any(o['kind']=='mesh' and 'mesh' not in o and 'builtin_mesh' not in o for o in (sh, renderer)) and (name,'target_mesh') not in requirements:
            raise ValueError(f'{name}: unbound mesh needs a contract')
        if any(e['event'] in ('collision','trigger') for e in layer['sub_emitters']) and (name,'collider') not in requirements:
            raise ValueError(f'{name}: event needs a collider contract')
        if renderer['kind']=='stretched' and not {'length_scale','velocity_scale_s'} <= renderer.keys():
            raise ValueError(f'{name}: missing stretch settings')
    for graph in (parents, events):
        try:
            list(TopologicalSorter(graph).static_order())
        except CycleError as exc:
            raise ValueError('Cyclic graph') from exc
    ends = effective_layer_end_times(ir)
    if any(math.isfinite(end) and end > ir['window_s'] + 1e-9 for end in ends.values()):
        raise ValueError('Emission or sub-emitter lifetime exceeds the simulation window')
    missing = resolve_contracts(ir, bindings)
    if missing and require_complete:
        raise ValueError('Unresolved runtime contracts: '+', '.join(c['kind'] for c in missing))
    return missing
