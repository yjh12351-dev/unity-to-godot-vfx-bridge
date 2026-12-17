"""Synthetic rejection fixtures stay in temporary directories outside the source tree."""
from hashlib import sha256
import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from urllib.parse import quote

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from adapters.godot4 import parser_emitter as godot
from adapters.unity_urp import parser_emitter as unity
from scripts.sanitize_check import scan
from verifier.verify_runtime import relocate, run

DEMOS = Path('examples/cc0-demo-vfx')


class ScanTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / 'tree'
        self.root.mkdir()
        self.rules = self.root.parent / 'rules.txt'
        self.marker = 'SampleCanary'
        self.rules.write_text(self.marker, encoding='utf-8')

    def test_path_and_content_redaction(self):
        hidden = self.root / '.cache' / 'sample-canary'
        hidden.mkdir(parents=True)
        (hidden / 'notes.md').write_text(self.marker, encoding='utf-8')
        result = scan(self.root, self.rules)
        self.assertEqual(result['status'], 'fail')
        self.assertGreaterEqual(result['findings']['private_identifier'], 2)
        self.assertNotIn(self.marker.lower(), json.dumps(result).lower())
        self.assertNotIn(str(self.root), json.dumps(result))

    def test_invalid_rules_never_pass(self):
        path = self.root / 'readme.md'
        path.write_text('Clean', encoding='utf-8')
        self.assertEqual(scan(self.root)['status'], 'pass')
        self.rules.write_bytes(b'')
        self.assertEqual(scan(self.root, self.rules)['status'], 'fail')
        self.rules.unlink()
        self.assertEqual(scan(self.root, self.rules)['status'], 'fail')
        self.assertEqual(scan(self.root, path)['status'], 'fail')

    def test_binary_and_external_assets(self):
        for name, data in [('other.bin', b'plain'), ('sample.txt', b'\x00\x01'),
                           ('other.jpg', b'fake'), ('photo.png', b'fake')]:
            path = self.root / name
            path.write_bytes(data)
            self.assertEqual(scan(self.root)['status'], 'fail')
            path.unlink()
        (self.root / 'wide.dat').write_bytes(self.marker.encode('utf-16-le'))
        self.assertIn('private_identifier', scan(self.root, self.rules)['findings'])

    def test_denied_digest_and_unexpected_text_assets(self):
        sample = self.root / 'example.txt'
        sample.write_bytes(b'synthetic fixture')
        self.rules.write_text(sha256(sample.read_bytes()).hexdigest(), encoding='utf-8')
        self.assertIn('private_asset', scan(self.root, self.rules)['findings'])
        sample.rename(self.root / 'example.prefab')
        self.assertIn('unexpected_asset', scan(self.root)['findings'])

    def test_secrets_and_absolute_references(self):
        path = self.root / 'notes.md'
        drive = 'Q' + ':' + '/folder/item'
        for value in [drive, drive.replace('/', '\\'), quote(drive, safe=''),
                      '/' + 'home' + '/reader/sample', 'api' + '_key=' + 'x'*20,
                      'ey' + 'Jabcdef.abcdef.abcdef', 'gh' + 'p_' + 'x'*36,
                      '-----' + 'BEGIN PRIVATE KEY-----']:
            path.write_text(value, encoding='utf-8')
            result = scan(self.root)
            self.assertEqual(result['status'], 'fail')
            self.assertNotIn(value, json.dumps(result))

    def test_image_scope_integrity_and_manifest_closure(self):
        case = self.root / DEMOS / 'FlameCone_CC0'
        path = case / 'godot/texture.png'
        path.parent.mkdir(parents=True)
        Image.new('RGB', (32, 32), 'white').save(path)
        manifest = case.parent / 'provenance.json'

        def declare(image):
            entries = {image.relative_to(self.root).as_posix(): sha256(image.read_bytes()).hexdigest()}
            manifest.write_text(json.dumps({'files': entries}), encoding='utf-8')

        self.assertEqual(scan(self.root)['status'], 'fail')
        declare(path)
        self.assertEqual(scan(self.root)['status'], 'pass')
        Image.new('RGB', (32, 32), 'blue').save(path)
        self.assertIn('provenance_mismatch', scan(self.root)['findings'])
        declare(path)
        self.assertIn('invalid_image', scan(self.root)['findings'])
        for name in ['evidence/godot/100.png', 'evidence/unity/5000.png',
                     'evidence/comparison.png', 'evidence/godot-strip.png', 'other.png']:
            target = case / name
            target.parent.mkdir(parents=True, exist_ok=True)
            path = path.rename(target)
            declare(path)
            self.assertEqual(scan(self.root)['status'], 'fail' if name == 'other.png' else 'pass')
        path.unlink()
        self.assertEqual(scan(self.root)['status'], 'fail')
        manifest.write_text('{"files":{},"files":{}}', encoding='utf-8')
        self.assertIn('invalid_manifest', scan(self.root)['findings'])

    def test_report_cli_and_exit_status(self):
        (self.root / 'notes.txt').write_text(self.marker, encoding='utf-8')
        report = self.root.parent / 'report.json'
        proc = subprocess.run([sys.executable, '-B', str(ROOT / 'scripts/sanitize_check.py'),
                               '--root', str(self.root), '--private-terms', str(self.rules),
                               '--report', str(report)], capture_output=True, text=True, timeout=15)
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(json.loads(proc.stdout), json.loads(report.read_bytes()))
        self.assertNotIn(self.marker, proc.stdout + proc.stderr)


class RuntimeTests(unittest.TestCase):
    def test_first_mapping_wins(self):
        target = 'new/\u03bb'
        self.assertEqual(relocate('old/root/a', 'old/root', target), target + '/a')
        self.assertEqual(relocate('old%20root/a', 'old root', target), quote(target) + '/a')

    def test_both_portable_projects_and_dangling_references(self):
        for name in ('FlameCone_CC0', 'MagicRing_CC0'):
            with self.subTest(case=name), TemporaryDirectory() as tmp:
                root = Path(tmp)
                shutil.copyfile(ROOT / DEMOS / name / 'ir.json', root / 'ir.json')
                ir = json.loads((root / 'ir.json').read_bytes())
                godot.emit(ir, root / 'godot')
                unity.emit(ir, root / 'unity')
                result = run(ir, root)
                self.assertEqual(result['status'], 'pass', result)
                self.assertTrue(result['relocate'] and result['godot'] and result['unity'])
                for engine, relative in [('godot', 'texture.png'), ('unity', 'Assets/Bridge/Light.shader.meta')]:
                    path = root / engine / relative
                    data = path.read_bytes()
                    path.unlink()
                    self.assertEqual(run(ir, root)['failed_stage'], engine)
                    path.write_bytes(data)
                script = root / 'godot/capture_godot_vfx.gd'
                with script.open('a', encoding='utf-8') as stream:
                    stream.write('\nvar extra = preload("res://missing.gd")\n')
                self.assertEqual(run(ir, root)['failed_stage'], 'godot')
                ir['resources'] = [{'uri': '../outside', 'sha256': '0'*64}]
                (root / 'ir.json').write_text(json.dumps(ir), encoding='utf-8')
                self.assertEqual(run(ir, root)['failed_stage'], 'resources')


if __name__ == '__main__':
    unittest.main()
