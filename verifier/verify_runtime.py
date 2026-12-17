"""L5 path closure for portable projects. No engine, network or source writes."""
from __future__ import annotations

from hashlib import sha256
import json
from pathlib import Path
import re
import shutil
import stat
import tempfile
from urllib.parse import quote, unquote

from adapters.godot4 import parser_emitter as godot
from adapters.unity_urp import parser_emitter as unity


def relocate(text: str, source: str, target: str) -> str:
    """Keep the literal mapping when a quoted ASCII source has the same key."""
    table = {}
    for separator in ('/', '\\\\', '\\', '\\/'):
        table.setdefault(source.replace('/', separator), target)
    table.setdefault(quote(source, safe='/:'), quote(target, safe='/:'))
    pattern = '|'.join(map(re.escape, sorted(table, key=len, reverse=True)))
    return re.sub(pattern, lambda match: table[match[0]], text)


def _file(root: Path, uri: str) -> Path:
    # Reject aliases even on case-insensitive hosts. The release profile uses raw paths.
    if not uri or unquote(uri) != uri or any(ch in uri for ch in '\\:\x00'):
        raise ValueError('Nonportable path')
    path = root
    for part in uri.split('/'):
        if part in ('', '.', '..') or part not in {p.name for p in path.iterdir()}:
            raise ValueError('Missing path component')
        path = path / part
    if not path.resolve(strict=True).is_relative_to(root) or not path.is_file():
        raise ValueError('Unresolved file')
    return path


def _copy_tree(source: Path, target: Path):
    info = source.lstat()
    if stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise ValueError('Linked file')
    if stat.S_ISDIR(info.st_mode):
        target.mkdir()
        for item in source.iterdir():
            _copy_tree(item, target / item.name)
    elif stat.S_ISREG(info.st_mode):
        shutil.copyfile(source, target)
    else:
        raise ValueError('Unsupported entry')


def _godot(root):
    project = _file(root, 'project.godot').read_text('utf-8')
    main = re.search(r'(?m)^run/main_scene\s*=\s*"res://([^"]+)"', project)
    if not main or main[1] != 'effect.tscn':
        raise ValueError('Missing entry scene')
    refs = set()
    for path in root.rglob('*'):
        if path.suffix in {'.godot', '.gd', '.tscn', '.tres', '.gdshader', '.cfg'}:
            text = path.read_text('utf-8')
            for uri in re.findall(r'''["']res://([^"'\n]*)["']''', text):
                _file(root, uri)
                refs.add(uri)
    if not {'capture_godot_vfx.gd', 'light.gdshader', 'particles.json', 'texture.png',
            'particle_process.tres', 'particle_state.gdshader'} <= refs:
        raise ValueError('Missing runtime dependency')
    return len(refs)


def _unity(root):
    packages = json.loads(_file(root, 'Packages/manifest.json').read_bytes())['dependencies']
    if not unity.is_urp14(packages.get(unity.PACKAGE)) or not all(
            re.fullmatch(r'\d+\.\d+\.\d+', version) for key, version in packages.items() if key != unity.PACKAGE):
        raise ValueError('Nonportable package')
    _file(root, 'ProjectSettings/ProjectSettings.asset')
    _file(root, 'ProjectSettings/ProjectVersion.txt')
    assets = root / 'Assets'
    by_guid = {}
    for meta in assets.rglob('*.meta'):
        ids = re.findall(r'(?m)^guid: ([0-9a-f]{32})$', meta.read_text('utf-8'))
        if len(ids) != 1 or ids[0] in by_guid:
            raise ValueError('Ambiguous metadata')
        by_guid[ids[0]] = _file(root, meta.relative_to(root).as_posix()[:-5])
    references = set()
    for path in assets.rglob('*'):
        if path.suffix in ('.prefab', '.mat'):
            for guid in re.findall(r'\bguid:\s*([^,}\s]+)', path.read_text('utf-8')):
                references.add(by_guid[guid])
        if path.suffix == '.cs':
            for uri in re.findall(r'"(Assets/[^"\n]+\.prefab)"', path.read_text('utf-8')):
                _file(root, uri)
        if path.suffix == '.shader':
            for uri in re.findall(r'#include\s+"([^"]+)"', path.read_text('utf-8')):
                if uri.startswith('Packages/'):
                    if uri.split('/')[1] not in packages or '..' in uri.split('/'):
                        raise ValueError('Missing package declaration')
                else:
                    _file(path.parent, uri)
    if len(references) < 3:
        raise ValueError('Incomplete prefab')
    return len(references)


def run(ir, case_dir: Path) -> dict:
    """Reopen the actual case under a fresh Unicode root and resolve both backends."""
    result = {'status': 'fail', 'relocate': False, 'resources': 0, 'godot': 0, 'unity': 0}
    stage = 'copy'
    try:
        with tempfile.TemporaryDirectory(prefix='bridge-\u03bb-') as tmp:
            root = Path(tmp).resolve() / 'case'
            if root.is_relative_to(case_dir.resolve()):
                raise ValueError('Nested destination')
            _copy_tree(case_dir, root)
            stage = 'relocate'
            new = relocate('portable/case/ir.json', 'portable/case', root.as_posix())
            if new != (root / 'ir.json').as_posix() or json.loads(Path(new).read_bytes()) != ir:
                raise ValueError('Relocation failed')
            result['relocate'] = True
            stage = 'resources'
            native = 'source' in ir
            resource_root = root / 'godot' if native else root
            for asset in ir['resources']:
                if sha256(_file(resource_root, asset['uri']).read_bytes()).hexdigest() != asset['sha256']:
                    raise ValueError('Resource digest mismatch')
                result['resources'] += 1
            for engine, check, adapter in [('godot', _godot, godot), ('unity', _unity, unity)]:
                stage = engine
                project = root / engine
                if native and engine == 'godot':
                    from vfx_ir_bridge.converter import verify_bundle
                    check_result = verify_bundle(project, preview=True)
                    if check_result['status'] != 'pass' or json.loads(_file(project, 'ir.json').read_bytes()) != ir:
                        raise ValueError('Missing or changed conversion')
                    count = check_result['files']
                elif native:
                    from adapters.unity_urp.unity_yaml import parse_prefab
                    count = check(project)
                    translated = parse_prefab(_file(project, 'Assets/Bridge/Effect.prefab'), project / 'Assets')
                    if dict(translated, id=ir['id']) != ir:
                        raise ValueError('Prefab no longer matches IR')
                else:
                    count = check(project)
                    if adapter.parse(project) != ir:
                        raise ValueError('Recipe mismatch')
                result[engine] = count
    except (OSError, ValueError, TypeError, LookupError, AttributeError, RuntimeError, ArithmeticError):
        result['failed_stage'] = stage
    else:
        result['status'] = 'pass'
    return result
