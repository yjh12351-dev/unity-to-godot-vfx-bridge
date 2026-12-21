"""Rebuild audited demo projects and check every authored file without running an editor."""
from __future__ import annotations

import argparse
from hashlib import sha256
import json
from pathlib import Path
import tempfile

from PIL import Image

from adapters.godot4 import parser_emitter as godot
from adapters.unity_urp import parser_emitter as unity
from core.adapter_base import fingerprint, save_json
from core.particles import round_floats
from scripts.author_examples import SAMPLES, make
from scripts.author_shuriken import build, NATIVE_CASES
from adapters.godot4.native_capture import attach_host
from vfx_ir_bridge.converter import convert, verify_bundle
from scripts.sync_shader import translated

CASES = ('FlameCone_CC0', 'MagicRing_CC0', *NATIVE_CASES)
ROOT = SAMPLES.parents[1]


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def generate(name, target):
    if name in NATIVE_CASES:
        source = build(name, target / 'unity')
        scene = target / 'godot'
        report = convert(source, target / 'unity/Assets', scene, name=name)
        if report['status'] != 'converted':
            raise ValueError('Unresolved dependencies in authored prefab')
        ir = json.loads((scene / 'ir.json').read_bytes())
        save_json(target / 'ir.json', ir)
        attach_host(scene)
        return ir
    ir = make(name)
    save_json(target / 'ir.json', ir)
    for adapter in (godot, unity):
        adapter.emit(ir, target / adapter.name)
    return ir


def _inventory(directory):
    result = {}
    for path in directory.rglob('*'):
        if path.is_file():
            rel = path.relative_to(directory).as_posix()
            raw = path.read_bytes()
            if path.suffix.lower() == '.png':
                # Compare decoded pixel payloads so zlib implementation differences
                # across OSes never invalidate identical PNG imagery.
                with Image.open(path) as img:
                    img.load()
                    raw = f'{img.mode}:{img.width}x{img.height}:'.encode('ascii') + img.tobytes()
            elif path.name == 'particles.json':
                # Normalize 1-ULP trig drift between platform math libraries.
                raw = json.dumps(round_floats(json.loads(raw)), sort_keys=True, separators=(',', ':')).encode('utf-8')
            elif path.name == 'signature.json':
                # Verify signature.json binds the companion particles.json without failing on 1-ULP hash drift.
                sig = json.loads(raw)
                companion = directory / 'Assets/Bridge/particles.json'
                if companion.is_file() and sig.get('births') == fingerprint(json.loads(companion.read_bytes())):
                    sig = {'recipe': sig.get('recipe'), 'births_bound': True}
                raw = json.dumps(sig, sort_keys=True, separators=(',', ':')).encode('utf-8')
            else:
                # Text files from a checkout with CRLF are equivalent.
                raw = raw.replace(b'\r\n', b'\n')
            result[rel] = sha256(raw).hexdigest()
    return result


def check(name, case_dir):
    if translated() != (unity.HERE / 'Light.shader').read_text('utf8'):
        raise ValueError('Scalar fields are out of sync')
    with tempfile.TemporaryDirectory(prefix='author-') as tmp:
        root = Path(tmp)
        ir = generate(name, root)
        if json.loads((case_dir / 'ir.json').read_bytes()) != ir:
            raise ValueError('IR differs from the authored recipe')
        counts = {}
        for adapter in (godot, unity):
            tree = case_dir / adapter.name
            source = _inventory(root / adapter.name)
            actual = _inventory(tree)
            if actual != source:
                diff = sorted(k for k in (actual.keys() | source.keys()) if actual.get(k) != source.get(k))
                raise ValueError(f'Unrecognized project files ({name}/{adapter.name}): {diff[:8]}')
            if name in NATIVE_CASES:
                if adapter is godot and verify_bundle(tree, preview=True)['status'] != 'pass':
                    raise ValueError('Invalid conversion')
            elif adapter.parse(tree) != ir:
                raise ValueError('Unexpected project recipe')
            counts[adapter.name] = len(source)
        return counts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--new-root', type=Path, help='Create all four pairs of projects in a new external directory')
    args = parser.parse_args()
    root = SAMPLES
    if args.new_root:
        root = args.new_root.resolve()
        if root.is_relative_to(ROOT) or root.exists():
            parser.error('Choose a new directory outside the release tree.')
        root.mkdir(parents=True)
    for name in CASES:
        if args.new_root:
            generate(name, root / name)
        print(name, check(name, root / name))


if __name__ == '__main__':
    main()
