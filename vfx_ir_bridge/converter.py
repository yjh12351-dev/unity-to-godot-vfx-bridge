"""Stage a portable scene or return a machine-readable refusal, never a silent fallback."""
from __future__ import annotations

from contextlib import contextmanager
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import re
import shutil
import stat
import tempfile
import time

from adapters.unity_urp.unity_assets import (
    MAX_ASSET_BYTES, MAX_JSON_BYTES, MAX_YAML_BYTES, load_json, read_limited, safe_path,
)
from adapters.unity_urp.unity_yaml import parse_prefab, UnsupportedPrefab
from core.adapter_base import fingerprint, save_json
from core.validation import blocking_contracts, validate

REPORT = 'conversion_report.json'
ASSET = re.compile(r'assets/([0-9a-f]{64})\.(png|jpg|obj)')
DIRECTION = {
    'unity_shuriken': 'unity_shuriken_to_godot4',
    'ue5_niagara': 'ue5_niagara_to_godot4',
}


def _direction(profile):
    if profile not in DIRECTION:
        raise ValueError(f'Unsupported conversion profile: {profile}')
    return DIRECTION[profile]


MAX_BUNDLE_ENTRIES = 16_384
MAX_BUNDLE_DEPTH = 32
MAX_FILE_BYTES = 64 << 20


def _bundle_path(path):
    """Only output and verification accept an initial run of parents."""
    path = Path(path)
    if path.parts[:1] != ('..',):
        return safe_path(path)
    base = safe_path(Path.cwd())
    for i, name in enumerate(path.parts):
        if name != '..':
            if any(':' in part for part in path.parts[i:]):
                raise ValueError('Unsafe bundle path')
            return safe_path(base.joinpath(*path.parts[i:]))
        base = base.parent
    return base


def _unchanged(path, original):
    if not os.path.samestat(safe_path(path).lstat(), original):
        raise ValueError('Path changed during conversion or verification')


@contextmanager
def _temporary(prefix, parent=None):
    # Never recurse into a replacement directory during error cleanup.
    directory = safe_path(tempfile.mkdtemp(prefix=prefix, dir=parent))
    original = directory.lstat()
    try:
        yield directory
    finally:
        _unchanged(directory, original)
        shutil.rmtree(directory)


def _new_output(path, roots):
    # Compare directory identities as well as spellings (Windows short names).
    if safe_path(path).exists():
        raise FileExistsError('Choose a new output directory')
    for parent in path.parents:
        try:
            info = parent.lstat()
        except FileNotFoundError:
            continue
        if any(os.path.samestat(info, root) for root in roots):
            raise ValueError('Choose an output outside the source and URP package')


def _read(path):
    def unique(pairs):
        data = dict(pairs)
        if len(data) != len(pairs):
            raise ValueError('Duplicate JSON entry')
        return data
    return load_json(read_limited(path, MAX_JSON_BYTES), object_pairs_hook=unique)


def inventory(root):
    root = _bundle_path(root)
    result = {}
    total = entries = 0
    pending = [(root, 0)]
    while pending:
        directory, depth = pending.pop()
        before = safe_path(directory).lstat()
        if not stat.S_ISDIR(before.st_mode):
            raise ValueError('Expected a bundle directory')
        with os.scandir(directory) as children:
            for child in children:
                entries += 1
                if entries > MAX_BUNDLE_ENTRIES or depth >= MAX_BUNDLE_DEPTH:
                    raise ValueError('Bundle entry or depth limit exceeded')
                path = safe_path(child.path)
                info = path.lstat()
                if stat.S_ISDIR(info.st_mode):
                    pending.append((path, depth + 1))
                    continue
                if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                    raise ValueError('Unsupported or linked bundle entry')
                rel = path.relative_to(root).as_posix()
                limit = MAX_JSON_BYTES if path.suffix.lower() == '.json' else MAX_FILE_BYTES
                data = read_limited(path, min(limit, MAX_ASSET_BYTES - total))
                total += len(data)
                if rel != REPORT:
                    result[rel] = sha256(data).hexdigest()
                del data
        _unchanged(directory, before)
    return dict(sorted(result.items()))


def _sources(ir):
    for resource in ir['resources']:
        match = ASSET.fullmatch(resource['uri'])
        if (not match or match[1] != resource['sha256'] or resource['id'] != 'asset_' + match[1]
                or resource['kind'] != ('mesh' if match[2] == 'obj' else 'texture')):
            raise ValueError('Unexpected staged asset')
        if resource['kind'] == 'mesh' and resource['encoding'] != 'data':
            raise ValueError('Unexpected mesh encoding')
    if not all(re.fullmatch(r'[A-Za-z][A-Za-z0-9_-]{0,95}', row['id'])
               for key in ('layers', 'resources') for row in ir[key]):
        raise ValueError('Invalid native identifier')
    if sum(layer['emission']['count'] for layer in ir['layers']) > 50000:
        raise ValueError('Native particle budget exceeded; split the source effect')


def _report(ir, folder, rendered):
    source = ir['source']
    issues = ir['runtime_contracts']
    blocking = blocking_contracts(issues)
    warnings = [dict(layer=c['layer'], kind=c['kind'], detail=c['detail'])
                for c in issues if c.get('on_missing') == 'preview_only']
    approx = source['approximations'] + rendered.get('approximations', [])
    if blocking:
        status = 'blocked'
    elif warnings:
        status = 'ok_with_warnings'
    else:
        status = 'converted'
    hints = {}
    raw_hints = rendered.get('shader_hints', {})
    for layer in ir['layers']:
        lid = layer['id']
        entry = dict(raw_hints.get(lid, {}))
        layer_approx = [row['detail'] for row in approx if row.get('layer') == lid]
        layer_warns = [row['detail'] for row in warnings if row.get('layer') == lid]
        if layer_approx:
            entry['approximations'] = layer_approx
        if layer_warns:
            entry['warnings'] = layer_warns
        if entry:
            hints[lid] = entry
    return dict(format=1, direction=_direction(source['profile']), status=status,
                effect=ir['id'], scene=None if blocking else 'effect.tscn', ir_digest=fingerprint(ir),
                prefab_sha256=source['prefab_sha256'], mapped_modules=source['mapped_modules'],
                native_properties=rendered.get('mapped', {}), nodes=rendered.get('nodes', {}),
                approximations=approx, warnings=warnings, shader_translation_hints=hints,
                runtime_contracts=issues, assets=ir['resources'],
                files_sha256=inventory(folder),
                scope='Conversion only. No native comparison, rights clearance or visual approval.')


def _dependencies(folder):
    text = read_limited(folder / 'effect.tscn', MAX_FILE_BYTES).decode('utf8')
    if not re.search(r'^\[node [^\n]*type="Node3D"', text, re.M):
        raise ValueError('Missing native scene root')
    refs = re.findall(r'^\[ext_resource [^\n]*?path="([^"]+)"', text, re.M)
    for ref in refs:
        if ':' in ref or '\\' in ref or ref.startswith('/') or '..' in ref.split('/'):
            raise ValueError('Non-relocatable scene reference')
        if not safe_path(folder / ref).is_file():
            raise ValueError('Missing scene dependency')
    return len(refs)


def _emit(ir, folder, *, strict=False):
    from adapters.godot4.native_emitter import emit_native
    # Canonicalize before scene emission, including order-dependent mapping diagnostics.
    ir = json.loads(json.dumps(ir, sort_keys=True, allow_nan=False))
    _sources(ir)
    if inventory(folder) != {asset['uri']: asset['sha256'] for asset in ir['resources']}:
        raise ValueError('Unexpected files before native emission')
    validate(ir, folder, require_complete=False)
    rendered = {}
    if not blocking_contracts(ir['runtime_contracts']):
        rendered = emit_native(ir, folder, strict=strict)
        for row in rendered.get('contracts', []):
            ir['runtime_contracts'].append(dict(id='export_gap_'+str(len(ir['runtime_contracts'])),
                layer=row['layer'], kind=row['kind'], detail=row['detail'], status='unverified',
                on_missing='block' if strict else 'preview_only'))
        if blocking_contracts(ir['runtime_contracts']):
            (folder / 'effect.tscn').unlink(missing_ok=True)
        else:
            ids = {x['id'] for x in ir['layers']}
            if set(rendered['nodes']) != ids or len(set(rendered['nodes'].values())) != len(ids):
                raise ValueError('Native layer coverage mismatch')
            _dependencies(folder)
    validate(ir, folder, require_complete=False)
    save_json(safe_path(folder / 'ir.json'), ir)
    report = _report(ir, folder, rendered)
    save_json(safe_path(folder / REPORT), report)
    return report


def convert(prefab: Path, unity_root: Path, target: Path, *, name=None, urp_root=None, strict=False):
    """Never import into the user's Unity project, merge with an old folder, or run source code."""
    prefab, base = safe_path(prefab), safe_path(unity_root)
    target = _bundle_path(target)
    if not base.is_dir() or not prefab.is_file() or prefab.suffix.lower() != '.prefab':
        raise ValueError('Expected a text prefab and its Assets directory')
    source = prefab.lstat()
    if source.st_size > MAX_YAML_BYTES:
        raise ValueError('Prefab size limit exceeded')
    if not prefab.is_relative_to(base) or target.is_relative_to(base):
        raise ValueError('The prefab must be under the given source root and the output outside it')
    if name is not None and not re.fullmatch('[A-Za-z][A-Za-z0-9_-]{0,95}', name):
        raise ValueError('Use a short ASCII effect ID')
    roots = {base: base.lstat()}
    if urp_root is not None:
        urp_root = safe_path(urp_root)
        if target.is_relative_to(urp_root):
            raise ValueError('Choose an output outside the URP package')
        roots[urp_root] = urp_root.lstat()
    _new_output(target, roots.values())
    target.parent.mkdir(parents=True, exist_ok=True)
    _new_output(target, roots.values())
    parent = target.parent.lstat()
    with _temporary('.convert-', target.parent) as tmp:
        bundle = safe_path(tmp / 'result')
        bundle.mkdir()
        staged = bundle.lstat()
        _unchanged(prefab, source)
        try:
            ir = parse_prefab(prefab, base, asset_dir=bundle, urp_root=urp_root, strict=strict)
        except UnsupportedPrefab as exc:
            gap = dict(id='no_shuriken', layer=None, kind='unsupported_module', status='missing', on_missing='block',
                       detail=str(exc))
            report = dict(format=1, direction='unity_shuriken_to_godot4', status='blocked', scene=None,
                          prefab_sha256=sha256(read_limited(prefab)).hexdigest(), mapped_modules={},
                          native_properties={}, nodes={}, approximations=[], warnings=[], shader_translation_hints={},
                          runtime_contracts=[gap], assets=[], files_sha256={})
            _unchanged(bundle, staged)
            save_json(safe_path(bundle / REPORT), report)
        else:
            _unchanged(bundle, staged)
            if name:
                ir['id'] = name
            report = _emit(ir, bundle, strict=strict)
        for attempt in range(6):
            if inventory(bundle) != report['files_sha256'] or _read(bundle / REPORT) != report:
                raise ValueError('Staged files changed during conversion')
            _unchanged(prefab, source)
            for root, original in roots.items():
                _unchanged(root, original)
            _unchanged(target.parent, parent)
            _unchanged(bundle, staged)
            _new_output(target, roots.values())
            try:
                bundle.rename(target)
                break
            except PermissionError:
                if attempt == 5:
                    raise
                time.sleep(0.05 * (attempt + 1))
    return report


def verify_bundle(folder: Path, *, preview=False):
    """Check file closure and reproduce native output from the staged source assets."""
    folder = _bundle_path(folder)
    original = folder.lstat()
    snapshot = inventory(folder)
    seen = snapshot.copy()
    report = _read(folder / REPORT)

    def finish(**result):
        _unchanged(folder, original)
        if inventory(folder) != snapshot or _read(folder / REPORT) != report:
            raise ValueError('Bundle changed during verification')
        return result

    if report.get('format') != 1 or report.get('direction') not in DIRECTION.values():
        raise ValueError('Wrong bundle format')
    if report.get('status') == 'blocked':
        if (not report.get('runtime_contracts') or report.get('scene') is not None or
                (folder / 'effect.tscn').exists() or seen != report['files_sha256']):
            raise ValueError('Inconsistent blocked bundle')
        if 'ir.json' in seen:
            ir = _read(folder / 'ir.json')
            validate(ir, require_complete=False, check_files=False)
            _sources(ir)
            if any(seen.get(a['uri']) != a['sha256'] for a in ir['resources']):
                raise ValueError('Unexpected blocked asset digest')
            expected = {'ir.json', *(asset['uri'] for asset in ir['resources'])}
            profile = ir.get('source', {}).get('profile')
            if (not blocking_contracts(ir['runtime_contracts']) or set(seen) != expected or
                    profile not in DIRECTION or DIRECTION[profile] != report.get('direction') or
                    fingerprint(report) != fingerprint(_report(ir, folder, {}))):
                raise ValueError('Blocked report and IR differ')
        elif seen or report['assets'] or report['nodes'] or report['mapped_modules'] or report['native_properties']:
            raise ValueError('Unsupported source must not contain generated output')
        return finish(status='blocked', runtime_contracts=report['runtime_contracts'])
    if preview:
        from adapters.godot4.native_capture import host_files
        for key, data in host_files().items():
            if seen.pop(key, None) != sha256(data).hexdigest():
                raise ValueError('Preview host mismatch')
    if seen != report['files_sha256']:
        raise ValueError('Unexpected, missing or changed bundle file')
    ir = _read(folder / 'ir.json')
    validate(ir, require_complete=False, check_files=False)
    _sources(ir)
    profile = ir.get('source', {}).get('profile')
    if profile not in DIRECTION or DIRECTION[profile] != report.get('direction') or report['ir_digest'] != fingerprint(ir):
        raise ValueError('Wrong conversion profile or stale IR')
    with _temporary('verify-native-') as scratch:
        for asset in ir['resources']:
            uri = asset['uri']
            if seen.get(uri) != asset['sha256']:
                raise ValueError('Unexpected staged asset digest')
            dest = safe_path(scratch / uri)
            dest.parent.mkdir(parents=True, exist_ok=True)
            data = read_limited(folder / uri, MAX_FILE_BYTES)
            if sha256(data).hexdigest() != asset['sha256']:
                raise ValueError('Asset changed while verifying')
            with safe_path(dest).open('xb') as stream:
                stream.write(data)
            if asset['kind'] == 'mesh':
                from adapters.godot4.mesh_asset import load_mesh
                if not all(line.startswith((b'v ', b'vt ', b'vn ', b'f ')) and
                           re.fullmatch(rb'[vntf0-9eE+./ -]+', line.rstrip(b'\r\n')) for line in BytesIO(data)):
                    raise ValueError('Only geometry data is allowed in staged models')
                load_mesh(dest)
            else:
                from adapters.unity_urp.unity_assets import _texture
                _texture(dest)
        validate(ir, scratch)
        regenerated = _emit(ir, scratch)
        if fingerprint(regenerated) != fingerprint(report):
            raise ValueError('Regenerated scene or report differs')
    return finish(status='pass', checks='schema, hashes, resource closure and deterministic regeneration',
                  effect=ir['id'], layers=len(ir['layers']), files=len(seen)+1, dependencies=_dependencies(folder),
                  approximations=len(report['approximations']), runtime_contracts=report['runtime_contracts'])
