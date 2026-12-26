"""CLI and bundle regression cases. All outputs are disposable; no editor required."""
from contextlib import redirect_stdout, redirect_stderr
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
import tempfile
import unittest

from adapters.unity_urp.parser_emitter import PACKAGE
from scripts.author_shuriken import build, NATIVE_CASES
from vfx_ir_bridge.__main__ import main
from vfx_ir_bridge.converter import convert, verify_bundle, inventory


class ConversionTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.project = self.root / 'source'
        self.assets = self.project / 'Assets'
        self.prefab = build(NATIVE_CASES[1], self.project)
        self.out = self.root / 'bundle'

    def cli(self, *args):
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main(list(map(str, args)))
        return code, json.loads(err.getvalue() if code == 1 else out.getvalue())

    def test_conversion_is_deterministic_and_does_not_edit_source(self):
        before = inventory(self.project)
        code, result = self.cli('convert', self.prefab, '--unity-root', self.assets, '-o', self.out)
        self.assertEqual((code, result['status'], result['layers']), (0, 'converted', 2))
        self.assertEqual(self.cli('verify', self.out)[0], 0)
        other = self.root / 'other'
        report = convert(self.prefab, self.assets, other)
        self.assertEqual(inventory(self.out), inventory(other))
        self.assertEqual(report, json.loads((self.out / 'conversion_report.json').read_bytes()))
        self.assertEqual(report['nodes']['layer_1'], 'layer_0/layer_1')
        self.assertNotIn(str(self.root), json.dumps(report))
        with self.assertRaises(FileExistsError):
            convert(self.prefab, self.assets, self.out)
        with self.assertRaises(ValueError):
            convert(self.prefab, self.assets, self.assets / 'output')
        self.assertEqual(before, inventory(self.project))

    def test_unresolved_driver_and_graph_do_not_create_scenes(self):
        content = self.prefab.read_bytes()
        # Default reliable mode converts sibling MonoBehaviour with warnings and runnable scene.
        self.prefab.write_bytes(content + b'\n--- !u!114 &998\nMonoBehaviour: {m_Enabled: 1}\n')
        rel_dest = self.out / 'driver_reliable'
        code, result = self.cli('convert', self.prefab, '--unity-root', self.assets, '-o', rel_dest)
        self.assertEqual((code, result['status']), (0, 'ok_with_warnings'))
        self.assertTrue((rel_dest / 'effect.tscn').is_file())
        self.assertEqual(self.cli('verify', rel_dest)[0], 0)

        # Explicit --strict preserves fail-closed blocking; VFX Graph-only always blocks.
        for name, data, extra in [
            ('driver', content + b'\n--- !u!114 &998\nMonoBehaviour: {m_Enabled: 1}\n', ('--strict',)),
            ('graph', b'--- !u!2083052967 &1\nVisualEffect: {m_Enabled: 1}\n', ()),
        ]:
            self.prefab.write_bytes(data)
            dest = self.out / name
            code, result = self.cli('convert', self.prefab, '--unity-root', self.assets, *extra, '-o', dest)
            self.assertEqual((code, result['status']), (2, 'blocked'))
            self.assertTrue(result['runtime_contracts'])
            self.assertFalse((dest / 'effect.tscn').exists())
            self.assertEqual(self.cli('verify', dest)[0], 2)
            (dest / 'extra.gd').write_bytes(b'not part of a blocked bundle')
            with self.assertRaises(ValueError):
                verify_bundle(dest)

    def test_rehashing_an_edited_scene_does_not_bypass_regeneration(self):
        report = convert(self.prefab, self.assets, self.out)
        scene = self.out / 'effect.tscn'
        scene.write_bytes(scene.read_bytes() + b'\n; changed\n')
        report['files_sha256']['effect.tscn'] = sha256(scene.read_bytes()).hexdigest()
        (self.out / 'conversion_report.json').write_text(json.dumps(report), encoding='utf8')
        with self.assertRaisesRegex(ValueError, 'Regenerated'):
            verify_bundle(self.out)

    def test_only_explicit_urp14_package_provides_shader_guid(self):
        package = self.root / 'package'
        shader = package / 'Shaders/Particles/ParticlesUnlit.shader'
        shader.parent.mkdir(parents=True)
        shader.write_text('Shader "Universal Render Pipeline/Particles/Unlit" {}', encoding='utf8')
        meta = self.prefab.parent / 'ParticlesUnlit.shader.meta'
        meta.rename(shader.with_suffix('.shader.meta'))
        manifest = package / 'package.json'
        manifest.write_text(json.dumps(dict(name=PACKAGE, version='14.2.0-t1')), encoding='utf8')
        self.assertEqual(convert(self.prefab, self.assets, self.out, strict=True)['status'], 'blocked')
        rel = convert(self.prefab, self.assets, self.root / 'reliable_no_urp')
        self.assertEqual(rel['status'], 'ok_with_warnings')
        self.assertTrue((self.root / 'reliable_no_urp' / 'effect.tscn').is_file())
        result = convert(self.prefab, self.assets, self.root / 'resolved', urp_root=package)
        self.assertEqual(result['status'], 'converted')
        self.assertTrue(any('URP unlit' in row['detail'] for row in result['approximations']))
        manifest.write_text(json.dumps(dict(name=PACKAGE, version='15.0.0')), encoding='utf8')
        with self.assertRaisesRegex(ValueError, '14'):
            convert(self.prefab, self.assets, self.root / 'incompatible', urp_root=package)

    def test_duplicate_yaml_fields_fail_without_output(self):
        self.prefab.write_text('--- !u!198 &1\nParticleSystem:\n  randomSeed: 1\n  randomSeed: 2\n', encoding='utf8')
        self.assertEqual(self.cli('convert', self.prefab, '--unity-root', self.assets, '-o', self.out)[0], 1)
        self.assertFalse(self.out.exists())
