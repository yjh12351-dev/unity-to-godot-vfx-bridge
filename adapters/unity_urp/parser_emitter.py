"""Unity 2022.3 / URP 14 additive profile and separate Shuriken YAML importer."""
from __future__ import annotations

from hashlib import sha256
import json
import math
import os
from pathlib import Path
import re
import shutil
import stat
import tempfile
from uuid import uuid4

from adapters._output import capture_destination, publish_capture, write_files
from adapters.unity_urp.unity_assets import safe_path
from core.adapter_base import SAMPLES, fingerprint, run_case
from core.particles import compile_particles, particles_equal

name = 'unity'
HERE = Path(__file__).resolve().parent
ASSETS = Path('Assets/Bridge')
PACKAGE = 'com.unity.render-pipelines.universal'
URP = '14.0.11'
EDITOR = '2022.3.62f1'
SCRIPTS = ('NativeSetupURP.cs', 'NativeCaseCapture.cs', 'NativeLayerProbe.cs', 'NativeCapture.cs',
           'NativeProbePolicy.cs', 'NativeShurikenCapture.cs')
SHURIKEN_CAMERA = dict(position_m=[0, 0, 6], target_m=[0, 0, 0], up=[0, 1, 0], ortho_height_m=4, pixels=512)


def is_urp14(version):
    return isinstance(version, str) and bool(re.fullmatch(r'14\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)(?:-t[1-9][0-9]*)?', version))


def _manifest(project):
    manifest = json.loads((project / 'Packages/manifest.json').read_bytes())
    if not is_urp14(manifest['dependencies'].get(PACKAGE)):
        raise ValueError('Unsupported URP version')
    return manifest

PREFAB = '''%YAML 1.1
%TAG !u! tag:unity3d.com,2011:
--- !u!1 &1000
GameObject:
  m_ObjectHideFlags: 0
  m_CorrespondingSourceObject: {fileID: 0}
  m_PrefabInstance: {fileID: 0}
  m_PrefabAsset: {fileID: 0}
  serializedVersion: 6
  m_Component:
  - component: {fileID: 4000}
  - component: {fileID: 114000}
  m_Layer: 0
  m_Name: Effect
  m_TagString: Untagged
  m_IsActive: 1
--- !u!4 &4000
Transform:
  m_ObjectHideFlags: 0
  m_GameObject: {fileID: 1000}
  serializedVersion: 2
  m_LocalRotation: {x: 0, y: 0, z: 0, w: 1}
  m_LocalPosition: {x: 0, y: 0, z: 0}
  m_LocalScale: {x: 1, y: 1, z: 1}
  m_Children: []
  m_Father: {fileID: 0}
--- !u!114 &114000
MonoBehaviour:
  m_ObjectHideFlags: 0
  m_GameObject: {fileID: 1000}
  m_Enabled: 1
  m_Script: {fileID: 11500000, guid: SCRIPT, type: 3}
  m_Name:
  m_EditorClassIdentifier:
  births: {fileID: 4900000, guid: BIRTHS, type: 3}
  lightShader: {fileID: 4800000, guid: LIGHT, type: 3}
'''
SETTINGS = '''%YAML 1.1
%TAG !u! tag:unity3d.com,2011:
--- !u!129 &1
PlayerSettings:
  m_ObjectHideFlags: 0
  serializedVersion: 26
  companyName: Bridge
  productName: BridgePreview
  m_ActiveColorSpace: 1
  usePlayerLog: 1
'''


def _guid(filename):
    return sha256(('bridge/urp14/' + filename).encode()).hexdigest()[:32]


def _prefab():
    return (PREFAB.replace('SCRIPT', _guid('NativePlayback.cs'))
            .replace('BIRTHS', _guid('particles.json')).replace('LIGHT', _guid('Light.shader')))


def emit(ir: dict, destination: Path) -> Path:
    project = Path(destination)
    particles = compile_particles(ir)
    assets = project / ASSETS
    dependencies = {PACKAGE: URP, 'com.unity.modules.particlesystem': '1.0.0',
                    'com.unity.modules.physics': '1.0.0', 'com.unity.modules.imageconversion': '1.0.0',
                    'com.unity.modules.jsonserialize': '1.0.0'}
    files = {
        project / 'Packages/manifest.json': {'dependencies': dependencies},
        project / 'ProjectSettings/ProjectVersion.txt': f'm_EditorVersion: {EDITOR}\n',
        project / 'ProjectSettings/ProjectSettings.asset': SETTINGS,
        assets / 'Effect.prefab': _prefab(), assets / 'particles.json': particles,
        project / 'recipe.json': ir,
        project / 'signature.json': {'recipe': fingerprint(ir), 'births': fingerprint(particles)},
    }
    for filename in ('Light.shader', 'NativePlayback.cs', *SCRIPTS):
        path = assets / 'Editor' / filename if filename in SCRIPTS else assets / filename
        files[path] = (HERE / filename).read_text('utf8')
    for filename, importer in [('NativePlayback.cs', 'MonoImporter'), ('particles.json', 'TextScriptImporter'),
                               ('Light.shader', 'ShaderImporter'), ('Effect.prefab', 'PrefabImporter')]:
        files[assets / (filename + '.meta')] = (
            f'fileFormatVersion: 2\nguid: {_guid(filename)}\n'
            f'{importer}:\n  externalObjects: {{}}\n  userData:\n  assetBundleName:\n  assetBundleVariant:\n')
    write_files(files)
    return project


def parse(source: Path, *, strict: bool = False) -> dict:
    """Read a generated project/recipe, or one plain-text particle prefab with adjacent materials."""
    path = Path(source)
    if path.suffix.lower() == '.prefab':
        if path.name == 'Effect.prefab' and path.parent.parts[-2:] == ASSETS.parts and (path.parents[2] / 'recipe.json').is_file():
            return parse(path.parents[2], strict=strict)
        from .unity_yaml import parse_prefab
        return parse_prefab(path, strict=strict)
    if path.suffix.lower() == '.mat':
        raise ValueError('A material has no emitter. Use parse_material(path) or parse a referencing prefab.')
    project = path.parent if path.name == 'recipe.json' else path
    recipe = project / 'recipe.json'
    if not recipe.exists() and project.is_dir():
        choices = list((project / 'Assets' if (project / 'Assets').is_dir() else project).rglob('*.prefab'))
        if len(choices) != 1:
            raise ValueError('Select one text .prefab to import')
        return parse(choices[0], strict=strict)
    ir = json.loads(recipe.read_bytes())
    assets = project / ASSETS
    particles = json.loads((assets / 'particles.json').read_bytes())
    if not particles_equal(compile_particles(ir), particles) or json.loads((project / 'signature.json').read_bytes()) != {
            'recipe': fingerprint(ir), 'births': fingerprint(particles)}:
        raise ValueError('Recipe or birth events diverged')
    if (assets / 'Effect.prefab').read_text('utf8') != _prefab():
        raise ValueError('Unsupported prefab layout')
    for filename in ('NativePlayback.cs', 'particles.json', 'Light.shader'):
        if f'guid: {_guid(filename)}' not in (assets / (filename + '.meta')).read_text('utf8').splitlines():
            raise ValueError('Prefab reference changed')
    for filename in ('NativePlayback.cs', 'Light.shader', *SCRIPTS):
        target = assets / 'Editor' / filename if filename in SCRIPTS else assets / filename
        if target.read_text('utf8') != (HERE / filename).read_text('utf8'):
            raise ValueError(f'Unsupported runtime edit in {filename}')
    _manifest(project)
    return ir


def parse_material(source: Path) -> dict:
    from .unity_yaml import parse_material as read
    return read(Path(source))


def _workspace():
    base = safe_path(os.environ.get('UNITY_WORK_ROOT') or tempfile.gettempdir()).resolve()
    base.mkdir(parents=True, exist_ok=True)
    return base / f'unity-case-{uuid4().hex}'


def _stage_shuriken(project, staging, ir):
    """Copy trusted authored inputs only. Never reuse Library, logs or old captures."""
    def copy(source, target):
        info = source.lstat()
        if stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError('Linked Unity project input')
        if stat.S_ISDIR(info.st_mode):
            target.mkdir(parents=True)
            for child in source.iterdir():
                copy(child, target / child.name)
        elif stat.S_ISREG(info.st_mode):
            shutil.copyfile(source, target)
        else:
            raise ValueError('Unexpected Unity project input')

    if staging.is_relative_to(project):
        raise ValueError('Set UNITY_WORK_ROOT outside the source project')
    for folder in ('Assets', 'ProjectSettings', 'Packages'):
        copy(project / folder, staging / folder)
    _manifest(staging)
    assets = staging / ASSETS
    if sha256((assets / 'Effect.prefab').read_bytes()).hexdigest() != ir['source']['prefab_sha256']:
        raise ValueError('Unexpected Shuriken prefab digest')
    for filename in ('NativePlayback.cs', *SCRIPTS):
        path = assets / 'Editor' / filename if filename in SCRIPTS else assets / filename
        if path.read_text('utf8') != (HERE / filename).read_text('utf8'):
            raise ValueError(f'Unsupported runtime edit in {filename}')


def _check_centers(row, ids):
    counts, layers = row.get('counts'), row.get('layers')
    if (not isinstance(counts, dict) or counts.keys() != ids
            or any(type(n) is not int or n < 0 for n in counts.values())
            or type(row.get('count')) is not int or row['count'] != sum(counts.values())):
        raise ValueError('Invalid Shuriken counts')
    live = {key for key in ids if counts[key]}
    if (not isinstance(layers, dict) or layers.keys() != live or 'draw_calls' in row
            or type(row.get('active_renderers')) is not int or row['active_renderers'] != len(live)):
        raise ValueError('Invalid Shuriken live layers')
    def box(b):
        return (isinstance(b, list) and len(b) == 6
                and all(type(x) in (float, int) and math.isfinite(x) for x in b)
                and all(b[i] <= b[i+3] for i in range(3)))
    if not all(map(box, layers.values())) or (live and not box(row.get('aabb'))):
        raise ValueError('Invalid particle centers')
    union = [(min if i < 3 else max)(b[i] for b in layers.values()) for i in range(6)] if live else None
    if row.get('aabb', False) != union:
        raise ValueError('Invalid particle center union')


def _validate_capture(data, ir, shuriken):
    backend = data.get('backend')
    if (data.get('engine') != name or not str(data.get('version', '')).startswith('2022.3.')
            or not is_urp14(data.get('urp_version')) or not isinstance(backend, str)
            or backend.strip().casefold() in ('', 'null', 'dummy', 'headless')
            or any(data.get(key) != ir[key] for key in ('seed', 'camera', 'window_s'))
            or type(data['seed']) is not int or type(data.get('shader_errors')) is not int or data['shader_errors']
            or type(data.get('self_check_lit')) is not int or not 50 <= data['self_check_lit'] <= 128**2
            or not isinstance(data.get('frames'), list) or len(data['frames']) != len(SAMPLES)
            or {'repeat_verified', 'image_sha256', 'ir_digest'} & data.keys()):
        raise ValueError('Inconsistent capture metadata')
    if shuriken and (data.get('profile') != 'unity_shuriken' or data.get('bounds_method') != 'particle_centers'):
        raise ValueError('Unexpected Shuriken profile or bounds method')
    ids = {layer['id'] for layer in ir['layers']}
    for ms, row in zip(SAMPLES, data['frames']):
        if type(row.get('ms')) is not int or row['ms'] != ms or ms > ir['window_s'] * 1000:
            raise ValueError('Invalid sample time')
        if shuriken:
            _check_centers(row, ids)
        elif type(row.get('draw_calls')) is not int or row['draw_calls'] != row.get('count'):
            raise ValueError('Incomplete light pass')
    fingerprint(data)  # Reject non-finite JSON even in diagnostics.


# Match only the warning header and the immediately following accept failure.
# Keep the localized message, stack and adjacent errors in the scan.
_PIPE_ACCEPT_WARNING = re.compile(
    r'(?m)^[ \t]*warn: Unity\.AspNetCore\.NamedPipeSupport\.NamedPipeServer\[0\][ \t]*\r?\n'
    r'[ \t]+Exception occur(?:r)?ed while accepting client connection: System\.IO\.IOException:')
_LOG_ERROR = re.compile(r'\bshader error\b|\berror CS\d+|Exception:|\bfatal error\b', re.I)


def _editor_log_has_error(text):
    return bool(_LOG_ERROR.search(_PIPE_ACCEPT_WARNING.sub('', text)))


def _capture_once(project: Path, destination: Path, timeout_s: float, shuriken_ir=None) -> Path:
    """Run one GPU editor in a disposable generated project."""
    dest = capture_destination(destination)
    editor = os.environ.get('UNITY_EDITOR')
    if not editor or not Path(editor).is_file():
        raise FileNotFoundError('Set UNITY_EDITOR to a licensed Unity 2022.3 Editor executable (URP 14)')
    if not math.isfinite(timeout_s) or timeout_s <= 0:
        raise ValueError('Positive finite timeout required')
    project = Path(project).resolve()
    shuriken = shuriken_ir is not None
    if shuriken:
        ir = shuriken_ir
        method = 'Bridge.NativeShurikenCapture.Run'
    else:
        if not (project / 'recipe.json').is_file():
            raise ValueError('NativeCapture requires a generated project. Use capture_shuriken for Shuriken.')
        ir = parse(project)
        method = 'Bridge.NativeCapture.Run'
    work = safe_path(_workspace())
    # Only claim a fresh directory. Never remove a pre-existing or replaced one.
    work.mkdir(mode=0o700)
    owned = work.lstat()
    try:
        data = _run_capture(work, project, ir, editor, method, timeout_s, shuriken)
        return publish_capture(work / 'output', dest, data)
    finally:
        if os.path.samestat(owned, safe_path(work).lstat()):
            shutil.rmtree(work)


def _run_capture(work, project, ir, editor, method, timeout_s, shuriken):
    staging = work / 'project'
    output = work / 'output'
    cache = safe_path(work.parent / 'unity-upm-cache')
    cache.mkdir(exist_ok=True)
    env = dict(os.environ, TEMP=str(work), TMP=str(work), TMPDIR=str(work),
               UPM_CACHE_ROOT=str(cache), UPM_NPM_CACHE_PATH=str(safe_path(cache / 'npm')),
               UPM_CACHE_PATH=str(safe_path(cache / 'packages')), UPM_GIT_LFS_CACHE_PATH=str(safe_path(cache / 'git-lfs')),
               BRIDGE_OUTPUT=str(output), BRIDGE_WINDOW_S=str(ir['window_s']))
    for key in ('NATIVE_SELFCHECK_PNG', 'NATIVE_MARKER'):
        env.pop(key, None)
    log = work / 'editor.log'
    command = [Path(editor).resolve(), '-batchmode', '-quit', '-projectPath', staging,
               '-logFile', log, '-executeMethod', method]
    try:
        if shuriken:
            _stage_shuriken(project, staging, ir)
        else:
            # Preserve the requested 14.x version while rebuilding only the trusted baseline.
            emit(ir, staging)
            manifest = _manifest(staging)
            manifest['dependencies'][PACKAGE] = _manifest(project)['dependencies'][PACKAGE]
            write_files({staging / 'Packages/manifest.json': manifest})
        requested = os.environ.get('VFX_URP_VERSION')
        if requested:
            if not is_urp14(requested):
                raise ValueError('Expected a concrete URP 14 version')
            manifest = _manifest(staging)
            manifest['dependencies'][PACKAGE] = requested
            write_files({staging / 'Packages/manifest.json': manifest})
        run_case(command, cwd=work, timeout_s=timeout_s, log=work / 'process.log', env=env)
        text = log.read_text('utf8', errors='replace')
        if _editor_log_has_error(text):
            raise RuntimeError('Unity reported an error')
        data = json.loads((output / 'capture.json').read_bytes())
        _validate_capture(data, ir, shuriken)
        if requested and data['urp_version'] != requested:
            raise ValueError('Resolved URP differs from the explicitly requested version')
        from PIL import Image
        for ms in SAMPLES:
            with Image.open(output / f'{ms}.png') as image:
                if image.format != 'PNG' or image.size != (ir['camera']['pixels'],) * 2 or image.n_frames != 1:
                    raise ValueError('Unexpected capture format')
                image.verify()
            with Image.open(output / f'{ms}.png') as image:
                image.load()
    except TimeoutError as exc:
        raise TimeoutError('Unity case timed out') from exc
    except Exception as exc:
        raise RuntimeError('Unity capture failed') from exc
    return data


def _capture_pair(project, destination, timeout_s, shuriken_ir=None):
    dest = capture_destination(destination)
    with tempfile.TemporaryDirectory(prefix='pair-') as tmp:
        receipts = []
        for tag in ('first', 'repeat'):
            path = _capture_once(project, Path(tmp) / tag, timeout_s, shuriken_ir)
            receipt = json.loads(path.read_bytes())
            receipt['image_sha256'] = {str(ms): sha256((path.parent / f'{ms}.png').read_bytes()).hexdigest()
                                       for ms in SAMPLES}
            receipts.append(receipt)
        data = receipts[0]
        data['repeat_verified'] = fingerprint(receipts[0]) == fingerprint(receipts[1])
        if shuriken_ir is not None and not data['repeat_verified']:
            raise RuntimeError('Shuriken capture metadata or PNG hashes differ between runs')
        data['ir_digest'] = fingerprint(shuriken_ir if shuriken_ir is not None else parse(project))
        return publish_capture(Path(tmp) / 'first', dest, data)


def capture(project: Path, destination: Path, timeout_s: float = 300) -> Path:
    """Two independent imports, self-checks and native renders before publishing a receipt."""
    return _capture_pair(project, destination, timeout_s)


def capture_shuriken(project: Path, destination: Path, ir: dict, timeout_s: float = 300) -> Path:
    """Run two independent GPU captures of a trusted authored Force Text project."""
    from core.validation import validate
    if validate(ir, require_complete=False, check_files=False):
        raise ValueError('Unresolved runtime contracts')
    if (ir.get('source', {}).get('profile') != 'unity_shuriken' or ir['seed'] != 5237
            or ir['camera'] != SHURIKEN_CAMERA or ir['window_s'] * 1000 < SAMPLES[-1]
            or any(layer['id'] != f'layer_{i}' for i, layer in enumerate(ir['layers']))):
        raise ValueError('Expected canonical Shuriken camera, seed, window and layer IDs')
    return _capture_pair(project, destination, timeout_s, ir)
