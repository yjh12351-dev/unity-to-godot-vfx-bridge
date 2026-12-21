"""Stage a portable scene or return a machine-readable refusal, never a silent fallback."""
from __future__ import annotations

from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shutil
import stat
import tempfile
import time

from adapters.unity_urp.unity_assets import safe_path
from adapters.unity_urp.unity_yaml import parse_prefab, UnsupportedPrefab
from core.adapter_base import fingerprint, save_json
from core.validation import validate

REPORT = 'conversion_report.json'
ASSET = re.compile(r'assets/([0-9a-f]{64})\.(png|jpg|obj)')


def _read(path):
    def unique(pairs):
        data = dict(pairs)
        if len(data) != len(pairs):
            raise ValueError('Duplicate JSON entry')
        return data
    return json.loads(path.read_bytes(), object_pairs_hook=unique)


def _reject_link(path):
    info = path.lstat()
    if stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise ValueError('Linked assets or output are not portable')


def inventory(root):
    result = {}
    pending = [root]
    while pending:
        path = pending.pop()
        _reject_link(path)
        if path.is_dir():
            pending.extend(path.iterdir())
        elif path.is_file():
            rel = path.relative_to(root).as_posix()
            if rel != REPORT:
                result[rel] = sha256(path.read_bytes()).hexdigest()
        else:
            raise ValueError('Unsupported bundle entry')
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
    approx = source['approximations'] + rendered.get('approximations', [])
    return dict(format=1, direction='unity_shuriken_to_godot4', status='blocked' if issues else 'converted',
                effect=ir['id'], scene=None if issues else 'effect.tscn', ir_digest=fingerprint(ir),
                prefab_sha256=source['prefab_sha256'], mapped_modules=source['mapped_modules'],
                native_properties=rendered.get('mapped', {}), nodes=rendered.get('nodes', {}),
                approximations=approx, runtime_contracts=issues, assets=ir['resources'],
                files_sha256=inventory(folder),
                scope='Conversion only. No native comparison, rights clearance or visual approval.')


def _dependencies(folder):
    text = (folder / 'effect.tscn').read_text('utf8')
    if not re.search(r'^\[node [^\n]*type="Node3D"', text, re.M):
        raise ValueError('Missing native scene root')
    refs = re.findall(r'^\[ext_resource [^\n]*?path="([^"]+)"', text, re.M)
    for ref in refs:
        if ':' in ref or '\\' in ref or ref.startswith('/') or '..' in ref.split('/'):
            raise ValueError('Non-relocatable scene reference')
        if not (folder / ref).is_file():
            raise ValueError('Missing scene dependency')
    return len(refs)


def _emit(ir, folder):
    from adapters.godot4.native_emitter import emit_native
    # Canonicalize before scene emission, including order-dependent mapping diagnostics.
    ir = json.loads(json.dumps(ir, sort_keys=True, allow_nan=False))
    _sources(ir)
    validate(ir, folder, require_complete=False)
    rendered = {}
    if not ir['runtime_contracts']:
        rendered = emit_native(ir, folder)
        for row in rendered.get('contracts', []):
            ir['runtime_contracts'].append(dict(id='export_gap_'+str(len(ir['runtime_contracts'])),
                layer=row['layer'], kind=row['kind'], detail=row['detail'], status='unverified', on_missing='block'))
        if ir['runtime_contracts']:
            (folder / 'effect.tscn').unlink(missing_ok=True)
        else:
            ids = {x['id'] for x in ir['layers']}
            if set(rendered['nodes']) != ids or len(set(rendered['nodes'].values())) != len(ids):
                raise ValueError('Native layer coverage mismatch')
            _dependencies(folder)
    validate(ir, folder, require_complete=False)
    save_json(folder / 'ir.json', ir)
    report = _report(ir, folder, rendered)
    save_json(folder / REPORT, report)
    return report


def convert(prefab: Path, unity_root: Path, target: Path, *, name=None, urp_root=None):
    """Never import into the user's Unity project, merge with an old folder, or run source code."""
    prefab, unity_root, target = map(Path, (prefab, unity_root, target))
    if target.exists() or target.is_symlink():
        raise FileExistsError('Choose a new output directory')
    if not unity_root.is_dir() or not prefab.is_file() or prefab.suffix.lower() != '.prefab':
        raise ValueError('Expected a text prefab and its Assets directory')
    _reject_link(unity_root)
    _reject_link(prefab)
    base = safe_path(unity_root)
    prefab_clean = safe_path(prefab)
    target_clean = safe_path(target)
    if not prefab_clean.is_relative_to(base) or target_clean.is_relative_to(base):
        raise ValueError('The prefab must be under the given source root and the output outside it')
    if name is not None and not re.fullmatch('[A-Za-z][A-Za-z0-9_-]{0,95}', name):
        raise ValueError('Use a short ASCII effect ID')
    if urp_root is not None and target_clean.is_relative_to(safe_path(urp_root)):
        raise ValueError('Choose an output outside the URP package')
    # Permit a sibling such as ../output without following junctions or symlinks.
    clean = target_clean
    # Windows Path.resolve() may canonicalize an otherwise safe temporary
    # path to an 8.3 alias.  safe_path has already rejected links and unsafe
    # components, so compare normalized absolute spellings here.
    if os.path.normcase(str(clean)) != os.path.normcase(os.path.abspath(target)):
        raise ValueError('Ambiguous output path')
    target = clean
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.convert-', dir=target.parent) as tmp:
        bundle = Path(tmp) / 'result'
        bundle.mkdir()
        try:
            ir = parse_prefab(prefab, base, asset_dir=bundle, urp_root=urp_root)
        except UnsupportedPrefab as exc:
            gap = dict(id='no_shuriken', layer=None, kind='unsupported_module', status='missing', on_missing='block',
                       detail=str(exc))
            report = dict(format=1, direction='unity_shuriken_to_godot4', status='blocked', scene=None,
                          prefab_sha256=sha256(prefab.read_bytes()).hexdigest(), mapped_modules={},
                          native_properties={}, nodes={}, approximations=[], runtime_contracts=[gap], assets=[], files_sha256={})
            save_json(bundle / REPORT, report)
        else:
            if name:
                ir['id'] = name
            report = _emit(ir, bundle)
        if target.exists() or target.is_symlink():
            raise FileExistsError('Destination changed while converting')
        for attempt in range(6):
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
    folder = Path(folder)
    seen = inventory(folder)
    report = _read(folder / REPORT)
    if report.get('format') != 1 or report.get('direction') != 'unity_shuriken_to_godot4':
        raise ValueError('Wrong bundle format')
    if report.get('status') == 'blocked':
        if (not report.get('runtime_contracts') or report.get('scene') is not None or
                (folder / 'effect.tscn').exists() or seen != report['files_sha256']):
            raise ValueError('Inconsistent blocked bundle')
        if 'ir.json' in seen:
            ir = _read(folder / 'ir.json')
            validate(ir, folder, require_complete=False)
            _sources(ir)
            expected = {'ir.json', *(asset['uri'] for asset in ir['resources'])}
            if (not ir['runtime_contracts'] or set(seen) != expected or ir.get('source', {}).get('profile') != 'unity_shuriken' or
                    fingerprint(report) != fingerprint(_report(ir, folder, {}))):
                raise ValueError('Blocked report and IR differ')
        elif seen or report['assets'] or report['nodes'] or report['mapped_modules'] or report['native_properties']:
            raise ValueError('Unsupported source must not contain generated output')
        return dict(status='blocked', runtime_contracts=report['runtime_contracts'])
    if preview:
        from adapters.godot4.native_capture import host_files
        for key, data in host_files().items():
            if seen.pop(key, None) != sha256(data).hexdigest():
                raise ValueError('Preview host mismatch')
    if seen != report['files_sha256']:
        raise ValueError('Unexpected, missing or changed bundle file')
    ir = _read(folder / 'ir.json')
    validate(ir, folder)
    _sources(ir)
    if ir.get('source', {}).get('profile') != 'unity_shuriken' or report['ir_digest'] != fingerprint(ir):
        raise ValueError('Wrong conversion profile or stale IR')
    with tempfile.TemporaryDirectory(prefix='verify-native-') as tmp:
        scratch = Path(tmp)
        for asset in ir['resources']:
            dest = scratch / asset['uri']
            dest.parent.mkdir(parents=True, exist_ok=True)
            if asset['kind'] == 'mesh':
                from adapters.godot4.mesh_asset import load_mesh
                obj = (folder / asset['uri']).read_bytes()
                if not all(line.startswith((b'v ', b'vt ', b'vn ', b'f ')) and
                           re.fullmatch(rb'[vntf0-9eE+./ -]+', line) for line in obj.splitlines()):
                    raise ValueError('Only geometry data is allowed in staged models')
                load_mesh(folder / asset['uri'])
            else:
                from adapters.unity_urp.unity_assets import _texture
                _texture(folder / asset['uri'])
            shutil.copyfile(folder / asset['uri'], dest)
        regenerated = _emit(ir, scratch)
        if fingerprint(regenerated) != fingerprint(report):
            raise ValueError('Regenerated scene or report differs')
    return dict(status='pass', checks='schema, hashes, resource closure and deterministic regeneration',
                effect=ir['id'], layers=len(ir['layers']), files=len(seen)+1, dependencies=_dependencies(folder),
                approximations=len(report['approximations']), runtime_contracts=[])
